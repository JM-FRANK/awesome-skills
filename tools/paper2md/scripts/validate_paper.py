#!/usr/bin/env python3
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from normalize_numeric_citations import citation_mapping
from citation_syntax import invalid_key_line, mask_verbatim
from citation_status import citation_status_error


PAPER_INDEX_FIELDS = {
    "type",
    "title",
    "zotero-key",
    "citekey",
    "authors",
    "year",
    "item-type",
    "publication",
    "doi",
    "repository",
    "archive-id",
    "version",
    "url",
    "paper",
    "pdf",
    "tags",
    "reading-status",
    "rating",
    "created",
}


def opening_structure_error(markdown: str, pdf_text: str = "") -> str | None:
    lines = [line for line in markdown.splitlines() if line.strip()]
    if len(lines) >= 2 and lines[0].startswith("# "):
        if lines[1] == "## Abstract":
            return None
        introduction = re.fullmatch(r"## (?:1[.)]?\s+)?Introduction", lines[1])
        source_introduction = re.search(r"^\s*(?:1[.)]?\s+)?Introduction\s*$", pdf_text, re.MULTILINE | re.IGNORECASE)
        if introduction and source_introduction and not re.search(r"\bAbstract\b", pdf_text, re.IGNORECASE):
            return None
    return "Unexpected paper.md opening. Check column reading order, abstract placement and author information against the PDF."


def wikilink_target(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\[\[([^]|]+)(?:\|[^]]+)?\]\]", value.strip())
    return match.group(1) if match else None


def paper_index_error(path: Path, mapping: dict[str, object]) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        return str(error)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return "must begin with YAML frontmatter"
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        return "has unclosed YAML frontmatter"
    try:
        data = yaml.safe_load("\n".join(lines[1:end])) or {}
    except yaml.YAMLError as error:
        return f"invalid YAML: {error}"
    if not isinstance(data, dict):
        return "frontmatter must be a mapping"
    if missing := sorted(PAPER_INDEX_FIELDS - set(data)):
        return f"missing field(s): {', '.join(missing)}"
    if any(field in data for field in ("aliases", "source", "source-id", "zotero-tags")):
        return "contains a removed aliases/source/zotero-tags field"
    if data["type"] != "paper":
        return "type must be paper"
    if not isinstance(data["title"], str) or not data["title"].strip():
        return "title must be a non-empty string"
    if not isinstance(data["authors"], list) or not all(isinstance(author, str) for author in data["authors"]):
        return "authors must be a string list"
    if not isinstance(data["tags"], list) or not all(isinstance(tag, str) for tag in data["tags"]):
        return "tags must be a string list"
    if data["reading-status"] not in {"unread", "reading", "read"}:
        return "reading-status must be unread, reading, or read"
    rating = data["rating"]
    if rating is not None and (not isinstance(rating, int) or isinstance(rating, bool) or not 1 <= rating <= 5):
        return "rating must be empty or an integer from 1 to 5"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(data["created"])):
        return "created must use YYYY-MM-DD"
    if wikilink_target(data["paper"]) != mapping.get("markdownPath"):
        return "paper link must target paper-map.json markdownPath"
    if wikilink_target(data["pdf"]) != mapping.get("pdfPath"):
        return "pdf link must target paper-map.json pdfPath"
    if "translation" in data and data["translation"] not in (None, ""):
        translation_target = wikilink_target(data["translation"])
        pdf_path = str(mapping.get("pdfPath", ""))
        parent = pdf_path.rsplit("/", 1)[0] if "/" in pdf_path else ""
        target_parent, _, filename = str(translation_target or "").rpartition("/")
        if not re.fullmatch(r"translation(?:_[A-Za-z0-9-]+)?(?:\.md)?", filename):
            return "translation link must target an existing sibling translation Markdown file"
        disk_name = filename if filename.endswith(".md") else filename + ".md"
        if target_parent != parent or not (path.parent / disk_name).is_file():
            return "translation link must target an existing sibling translation Markdown file"
    return None


def malformed_math(markdown: str) -> str | None:
    in_code_fence = False
    in_display_math = False
    for line_number, line in enumerate(markdown.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue
        if "\\begin{equation}" in line or "\\end{equation}" in line:
            return f"raw equation environment on line {line_number}"
        if "$$" in line and stripped != "$$":
            return f"display-math delimiter must occupy its own line ({line_number})"
        if stripped == "$$":
            in_display_math = not in_display_math
            continue
        if in_display_math and re.search(r"(?<!\\)\$", line):
            return f"nested dollar delimiter in display math on line {line_number}"
    if in_code_fence:
        return "unclosed code fence"
    if in_display_math:
        return "unclosed display-math block"
    return None


def malformed_footnotes(markdown: str) -> str | None:
    references: set[str] = set()
    definitions: set[str] = set()
    in_code_fence = False
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue
        definition = re.match(r"^\[\^([A-Za-z0-9_-]+)\]:", line)
        if definition:
            definitions.add(definition.group(1))
            line = line[definition.end() :]
        references.update(re.findall(r"\[\^([A-Za-z0-9_-]+)\]", line))
    if missing := sorted(references - definitions):
        return f"undefined reference(s): {', '.join(missing)}"
    if unused := sorted(definitions - references):
        return f"unused definition(s): {', '.join(unused)}"
    return None


def escaped_prose_quote(markdown: str) -> int | None:
    in_code_fence = False
    for line_number, line in enumerate(markdown.splitlines(), 1):
        if line.strip().startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if not in_code_fence and r'\"' in line:
            return line_number
    return None


def bare_citation_line(markdown: str) -> int | None:
    region = reference_region(markdown)
    in_code_fence = False
    for index, line in enumerate(markdown.splitlines()):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence or (region and region[0] <= index < region[1]):
            continue
        without_bracketed = re.sub(r"\[[^]\n]*@[A-Za-z0-9][^]\n]*\]", "", line)
        if re.search(r"(?<![A-Za-z0-9])@[A-Za-z0-9]", without_bracketed):
            return index + 1
    return None


def reference_region(markdown: str) -> tuple[int, int] | None:
    lines = markdown.splitlines()
    headings = [index for index, line in enumerate(lines) if line.strip() == "## References"]
    if len(headings) != 1:
        return None
    start = headings[0]
    index = start + 1
    found = False
    while index < len(lines):
        if not lines[index].strip():
            index += 1
            continue
        if not re.match(r"^\d+\.\s+", lines[index]):
            break
        found = True
        index += 1
    return (start, index) if found else (start, start + 1)


def numeric_citation_line(markdown: str) -> int | None:
    region = reference_region(markdown)
    in_code_fence = False
    for index, line in enumerate(markdown.splitlines()):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence or (region and region[0] <= index < region[1]):
            continue
        if re.search(r"(?<![\^@])\[\d+\](?:\s*[,;–-]\s*\[\d+\])*", line):
            return index + 1
    return None


def html_tag_line(markdown: str) -> int | None:
    for line_number, line in enumerate(mask_verbatim(markdown).splitlines(), 1):
        if re.search(r"</?[A-Za-z][^>]*>", line):
            return line_number
    return None


def escaped_markup_line(markdown: str) -> int | None:
    for line_number, line in enumerate(mask_verbatim(markdown).splitlines(), 1):
        if re.search(r"&(?:lt|gt);", line):
            return line_number
    return None


def control_character(markdown: str) -> tuple[int, int] | None:
    for line_number, line in enumerate(markdown.split("\n"), 1):
        if match := re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", line):
            return line_number, ord(match.group(0))
    return None


def citation_key_error(markdown: str) -> str | None:
    """Legacy slug diagnostic, NOT authoritative BBT provenance validation.

    Real BBT keys may differ in case, suffix or title from a locally guessed
    References slug. Publication uses citation_status_error instead.
    """
    lines = markdown.splitlines()
    try:
        start, mapping = citation_mapping(lines)
    except ValueError:
        return None
    region = reference_region(markdown)
    end = region[1] if region else len(lines)
    searchable = "\n".join(lines[:start] + lines[end:])
    used = set(re.findall(r"@([A-Za-z0-9_/:+$.-]+)", searchable))
    unknown = sorted(used - set(mapping.values()))
    return f"citation key(s) not derived from References: {', '.join(unknown)}" if unknown else None


def malformed_references(markdown: str) -> str | None:
    lines = markdown.splitlines()
    headings = [
        line_number
        for line_number, line in enumerate(lines, 1)
        if line.strip() == "## References"
    ]
    if len(headings) != 1:
        return f"expected exactly one '## References' heading, found {len(headings)}"
    index = headings[0]
    while index < len(lines) and not lines[index].strip():
        index += 1
    expected = 1
    found = False
    while index < len(lines):
        line = lines[index]
        item = re.match(r"^(\d+)\.\s+", line)
        if item is None:
            break
        found = True
        if int(item.group(1)) != expected:
            return f"line {index + 1} uses {item.group(1)} but expected {expected}"
        expected += 1
        index += 1
        if index < len(lines) and not lines[index].strip():
            following = index
            while following < len(lines) and not lines[following].strip():
                following += 1
            if following < len(lines) and re.match(r"^\d+\.\s+", lines[following]):
                return f"blank line between References entries on line {index + 1}"
            break
    if not found:
        return "References section is empty"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate paper2md output directory")
    parser.add_argument("paper_dir", type=Path)
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--require-citation-status", action="store_true",
                        help="require explicit citation provenance for new publications")
    args = parser.parse_args()

    required = ["_paper-index.md", "paper.pdf", "paper.md", "paper-map.json", "attachments"]
    missing = [name for name in required if not (args.paper_dir / name).exists()]
    if missing:
        parser.error(f"missing required output: {', '.join(missing)}")

    try:
        mapping = json.loads((args.paper_dir / "paper-map.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"paper-map.json: {error}", file=sys.stderr)
        return 1

    settings = tomllib.loads(args.settings.read_text(encoding="utf-8"))["paths"]
    schema_path = Path(settings["schema"])
    if not schema_path.is_absolute():
        schema_path = (args.settings.parent / schema_path).resolve()
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema_errors = sorted(Draft202012Validator(schema).iter_errors(mapping), key=lambda error: list(error.path))
    if schema_errors:
        print(f"paper-map.json schema: {schema_errors[0].message}", file=sys.stderr)
        return 1

    if index_error := paper_index_error(args.paper_dir / "_paper-index.md", mapping):
        print(f"_paper-index.md: {index_error}", file=sys.stderr)
        return 1

    expected_map_key = hashlib.sha256(mapping.get("pdfPath", "").encode("utf-8")).hexdigest()
    if mapping.get("mapKey") != expected_map_key:
        print("mapKey does not match SHA-256(pdfPath)", file=sys.stderr)
        return 1

    pdfinfo = subprocess.run(
        ["pdfinfo", str(args.paper_dir / "paper.pdf")],
        capture_output=True,
        text=True,
        check=False,
    )
    page_match = re.search(r"^Pages:\s+(\d+)$", pdfinfo.stdout, re.MULTILINE)
    if pdfinfo.returncode != 0 or page_match is None:
        print(f"cannot read paper.pdf: {pdfinfo.stderr.strip()}", file=sys.stderr)
        return 1
    pdf_page_count = int(page_match.group(1))
    if mapping.get("pdfPageCount") != pdf_page_count:
        print(
            f"pdfPageCount does not match paper.pdf: map={mapping.get('pdfPageCount')} actual={pdf_page_count}",
            file=sys.stderr,
        )
        return 1

    pdf_parent = mapping["pdfPath"].rsplit("/", 1)[0] if "/" in mapping["pdfPath"] else ""
    markdown_parent = mapping["markdownPath"].rsplit("/", 1)[0] if "/" in mapping["markdownPath"] else ""
    if pdf_parent != markdown_parent:
        print("pdfPath and markdownPath must share a parent directory", file=sys.stderr)
        return 1
    if len(mapping["pages"]) != pdf_page_count:
        print("pages length does not match pdfPageCount", file=sys.stderr)
        return 1
    for expected_page, page in enumerate(mapping["pages"], 1):
        if page["page"] != expected_page:
            print("pages must be the ordered sequence 1..pdfPageCount", file=sys.stderr)
            return 1
        previous_end = 0
        for line_range in page["lineRanges"]:
            if not (line_range["start"] <= line_range["end"] <= mapping["markdownLineCount"]):
                print(f"page {expected_page} has an invalid line range", file=sys.stderr)
                return 1
            if previous_end and line_range["start"] <= previous_end + 1:
                print(f"page {expected_page} has overlapping or adjacent line ranges", file=sys.stderr)
                return 1
            previous_end = line_range["end"]

    markdown = (args.paper_dir / "paper.md").read_text(encoding="utf-8")
    documents = {"paper.md": markdown}
    translation_name = str(settings.get("translation_filename", "translation.md"))
    translation_path = args.paper_dir / translation_name
    if translation_path.is_file():
        translation = translation_path.read_text(encoding="utf-8")
        documents[translation_name] = translation
        source_lines = len(markdown.splitlines())
        translation_lines = len(translation.splitlines())
        if translation_lines != source_lines:
            print(
                f"{translation_name} physical line count differs from paper.md: "
                f"translation={translation_lines} paper={source_lines}",
                file=sys.stderr,
            )
            return 1
    for name, document in documents.items():
        if error := citation_status_error(args.paper_dir / name, document, require=args.require_citation_status):
            print(f"{name}: {error}", file=sys.stderr)
            return 1
    first = next((line for line in markdown.splitlines() if line.strip()), "")
    if not first.startswith("# ") or not first[2:].strip():
        print("paper.md must start with a non-empty level-one title", file=sys.stderr)
        return 1
    if opening_structure_error(markdown):
        source_text = subprocess.run(["pdftotext", "-layout", str(args.paper_dir / "paper.pdf"), "-"],
                                     capture_output=True, text=True, check=False)
        if error := opening_structure_error(markdown, source_text.stdout if source_text.returncode == 0 else ""):
            print(f"WARNING: {error}", file=sys.stderr)
    if "<table" in markdown.lower():
        print("paper.md contains an HTML table; use Markdown or an attachment image", file=sys.stderr)
        return 1
    if tag_line := html_tag_line(markdown):
        print(f"paper.md contains an HTML tag on line {tag_line}", file=sys.stderr)
        return 1
    for name, document in documents.items():
        if entity_line := escaped_markup_line(document):
            print(f"{name} contains escaped angle-bracket text on line {entity_line}; "
                  "review against PDF and use literal inline code for XML tags", file=sys.stderr)
            return 1
    if control := control_character(markdown):
        print(
            f"paper.md contains control character U+{control[1]:04X} on line {control[0]}",
            file=sys.stderr,
        )
        return 1
    if "reference-type=" in markdown:
        print("paper.md contains an unnormalized Pandoc internal reference", file=sys.stderr)
        return 1
    if math_error := malformed_math(markdown):
        print(f"paper.md contains malformed math: {math_error}", file=sys.stderr)
        return 1
    if footnote_error := malformed_footnotes(markdown):
        print(f"paper.md contains malformed footnote: {footnote_error}", file=sys.stderr)
        return 1
    if quote_line := escaped_prose_quote(markdown):
        print(f"paper.md contains an escaped quote in prose on line {quote_line}", file=sys.stderr)
        return 1
    if citation_line := invalid_key_line(markdown, reference_region(markdown)):
        print(f"paper.md contains an invalid Pandoc citation key on line {citation_line}", file=sys.stderr)
        return 1
    if citation_line := bare_citation_line(markdown):
        print(f"paper.md contains a bare Pandoc citation on line {citation_line}", file=sys.stderr)
        return 1
    if citation_line := numeric_citation_line(markdown):
        print(f"paper.md contains a numeric citation on line {citation_line}", file=sys.stderr)
        return 1
    if references_error := malformed_references(markdown):
        print(f"paper.md contains malformed numbered References: {references_error}", file=sys.stderr)
        return 1
    for image_target in re.findall(r"!\[[^\]]*\]\(([^)\s]+)", markdown):
        image_target = image_target.strip("<>")
        if not image_target.startswith("attachments/"):
            print(f"image must use attachments/: {image_target}", file=sys.stderr)
            return 1
        if not (args.paper_dir / image_target).is_file():
            print(f"missing attachment: {image_target}", file=sys.stderr)
            return 1
    for attachment_target in re.findall(r"\[\[(attachments/[^|\]#]+)(?:#[^|\]]+)?(?:\|[^\]]*)?\]\]", markdown):
        attachment_target = attachment_target.strip()
        if not (args.paper_dir / attachment_target).is_file():
            print(f"missing linked attachment: {attachment_target}", file=sys.stderr)
            return 1

    markdown_line_count = len(markdown.splitlines())
    if mapping.get("markdownLineCount") != markdown_line_count:
        print(
            "markdownLineCount does not match paper.md: "
            f"map={mapping.get('markdownLineCount')} actual={markdown_line_count}",
            file=sys.stderr,
        )
        return 1

    print(f"OK: {args.paper_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
