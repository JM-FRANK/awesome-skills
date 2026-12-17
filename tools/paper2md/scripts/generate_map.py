#!/usr/bin/env python3
"""Map Markdown lines to PDF pages using structured blocks or extracted PDF text."""

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import tomllib
import unicodedata
from pathlib import Path


CJK = re.compile(r"([\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3\uf900-\ufaff\U00020000-\U000323af])")
WORD = re.compile(r"[\w]+(?:[’'][\w]+)?", re.UNICODE)


def visible_tokens(line: str) -> list[str]:
    line = re.sub(r"!\[([^]]*)\]\([^)]+\)", r"\1", line)
    line = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line)
    line = re.sub(r"^#{1,6}\s+", "", line)
    line = re.sub(r"^[-*+]\s+", "", line)
    line = line.replace("`", "").replace("*", "").replace("_", "")
    line = CJK.sub(r" \1 ", unicodedata.normalize("NFKC", line))
    return [word.casefold() for word in WORD.findall(line)]


def pdf_page_count(pdf: Path) -> int:
    result = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True)
    match = re.search(r"^Pages:\s+(\d+)$", result.stdout, re.MULTILINE)
    if not match:
        raise RuntimeError("pdfinfo did not report a page count")
    return int(match.group(1))


def page_tokens(pdf: Path, page: int) -> list[str]:
    result = subprocess.run(
        ["pdftotext", "-f", str(page), "-l", str(page), str(pdf), "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    return visible_tokens(result.stdout)


def page_anchor_lines(pdf: Path, count: int, markdown_lines: list[list[str]]) -> list[int]:
    document_tokens: list[str] = []
    token_lines: list[int] = []
    for line_number, tokens in enumerate(markdown_lines, 1):
        document_tokens.extend(tokens)
        token_lines.extend([line_number] * len(tokens))

    anchors: list[int] = []
    lower_bound = 0
    for page in range(1, count + 1):
        tokens = page_tokens(pdf, page)
        match = difflib.SequenceMatcher(
            None,
            tokens,
            document_tokens[lower_bound:],
            autojunk=False,
        ).find_longest_match()
        if match.size == 0:
            anchors.append(anchors[-1] if anchors else 1)
            continue
        match_start = lower_bound + match.b
        center = min(len(token_lines) - 1, match_start + match.size // 2)
        anchors.append(token_lines[center])
        lower_bound = match_start
    return anchors


def page_ranges(anchors: list[int], markdown_line_count: int) -> list[dict[str, int]]:
    result: list[dict[str, int]] = []
    for index, anchor in enumerate(anchors):
        start = 1 if index == 0 else (anchors[index - 1] + anchor) // 2
        end = markdown_line_count if index == len(anchors) - 1 else (anchor + anchors[index + 1] + 1) // 2
        # One-line overlap keeps paragraphs split across physical pages searchable from both pages.
        start = max(1, start - 1)
        end = min(markdown_line_count, max(start, end + 1))
        result.append({"start": start, "end": end})
    return result


def structured_pages(parser: Path, count: int) -> list[str]:
    """Read page-local blocks, including table captions and notes, when available."""
    for path in (parser / "structured_content.json", parser / "raw/structured_content.json"):
        if not path.is_file():
            continue
        try:
            pages = json.loads(path.read_text(encoding="utf-8"))["pages"]
            if len(pages) != count or [p["page_idx"] for p in pages] != list(range(count)):
                continue
            texts = []
            for page in pages:
                parts = []
                for block in page["blocks"]:
                    if block["type"] in {"header", "footer", "page_number"}:
                        continue
                    for part in [*block.get("captions", []), block, *block.get("footnotes", [])]:
                        if isinstance(part.get("content"), str):
                            parts.append(part["content"])
                texts.append("".join(visible_tokens("\n".join(parts))))
            return texts
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return []


def matched_ranges(texts: list[str], lines: list[list[str]]) -> list[list[dict[str, int]]]:
    """Match page-unique fragments independently of column and float order."""
    # Twelve normalized characters allow matches within short captions and across table cells.
    width = 12
    owners = {}
    for page, text in enumerate(texts):
        for i in range(len(text) - width + 1):
            fragment = text[i:i + width]
            if owners.setdefault(fragment, page) != page:
                owners[fragment] = None

    # Scan across line boundaries so short table rows can match in context.
    document = "".join("".join(line) for line in lines)
    hits = [set() for _ in lines]
    offset = 0
    for index, tokens in enumerate(lines):
        end = offset + sum(map(len, tokens))
        if end > offset:
            for i in range(max(0, offset - width + 1), min(end, len(document) - width + 1)):
                page = owners.get(document[i:i + width])
                if page is not None:
                    hits[index].add(page)
        offset = end

    # Assign unmatched lines to the nearest evidence. A shared paragraph ends
    # on the later page and starts on the earlier page.
    matched = [i for i, pages in enumerate(hits) if pages]
    if not matched:
        return []
    ranges = [[] for _ in texts]
    right = 0
    for i, pages in enumerate(hits):
        if pages:
            right += 1
        else:
            before = matched[right - 1] if right else None
            after = matched[right] if right < len(matched) else None
            if before is None or (after is not None and after - i <= i - before):
                pages = {min(hits[after])}
            else:
                pages = {max(hits[before])}
        for page in pages:
            spans = ranges[page]
            if spans and spans[-1]["end"] == i:
                spans[-1]["end"] += 1
            else:
                spans.append({"start": i + 1, "end": i + 1})
    return ranges if all(ranges) else []


def map_pages(paper_dir: Path, physical_lines: list[str], count: int) -> list[dict]:
    lines = [visible_tokens(line) for line in physical_lines]
    texts = structured_pages(paper_dir.parent / "parser", count) if paper_dir.name == "bundle" else []
    ranges = matched_ranges(texts, lines) if texts else []
    if not ranges:
        anchors = page_anchor_lines(paper_dir / "paper.pdf", count, lines)
        ranges = [[span] for span in page_ranges(anchors, len(lines))]
    return [{"page": page, "lineRanges": spans} for page, spans in enumerate(ranges, 1)]


def generate_map(paper_dir: Path, pdf_path: str, markdown_path: str) -> dict:
    pdf = paper_dir / "paper.pdf"
    markdown = paper_dir / "paper.md"
    physical_lines = markdown.read_text(encoding="utf-8").splitlines()
    count = pdf_page_count(pdf)
    pages = map_pages(paper_dir, physical_lines, count)
    mapping = {
        "schemaVersion": 1,
        "mapKey": hashlib.sha256(pdf_path.encode("utf-8")).hexdigest(),
        "pdfPath": pdf_path,
        "markdownPath": markdown_path,
        "pdfPageCount": count,
        "markdownLineCount": len(physical_lines),
        "pages": pages,
    }
    (paper_dir / "paper-map.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return mapping


def relocate_map(bundle, directory):
    """Adapt Vault paths without rereading the PDF or changing page ranges."""
    path = Path(bundle) / "paper-map.json"
    mapping = json.loads(path.read_text(encoding="utf-8"))
    mapping.update(pdfPath=directory + "/paper.pdf", markdownPath=directory + "/paper.md",
                   mapKey=hashlib.sha256((directory + "/paper.pdf").encode("utf-8")).hexdigest())
    path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper_dir", type=Path)
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    args = parser.parse_args()

    settings = tomllib.loads(args.settings.read_text(encoding="utf-8"))["paths"]
    vault_root = Path(settings["vault_root"])
    if not vault_root.is_absolute():
        vault_root = (args.settings.parent / vault_root).resolve()
    paper_dir = args.paper_dir.resolve()
    pdf = paper_dir / "paper.pdf"
    markdown = paper_dir / "paper.md"
    pdf_path = (pdf.resolve().relative_to(vault_root)).as_posix()
    markdown_path = (markdown.resolve().relative_to(vault_root)).as_posix()
    generate_map(paper_dir, pdf_path, markdown_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

