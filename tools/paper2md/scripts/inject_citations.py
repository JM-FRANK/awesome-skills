#!/usr/bin/env python3
"""Inject Better BibTeX-style Pandoc citations into an HTML-derived paper.md."""

import argparse
from collections import Counter
import difflib
import re
import unicodedata
from pathlib import Path
from citation_syntax import KEY


BIBITEM = re.compile(
    r"\\bibitem(?:\[[^]]*\])?\{([^}]+)\}\s*(.*?)(?=\\bibitem|\\end\{thebibliography\})",
    re.DOTALL,
)
KEY_PATTERN = r"[A-Za-z0-9_/:+$-]+(?:\.[A-Za-z0-9_/:+$-]+)*"
CITATION = re.compile(rf"\[[^]\n]*@{KEY_PATTERN}[^]\n]*\]|@{KEY_PATTERN}(?:\s*\[[^]]+\])?")
TOKEN = re.compile(r"[A-Za-z0-9]+(?:[’'][A-Za-z0-9]+)?")
SKIP_WORDS = set(
    "a ab aboard about above across after against al along amid among an and anti around as at "
    "before behind below beneath beside besides between beyond but by d da das de del dell dello "
    "dei degli della dell delle dem den der des despite die do down du during ein eine einem einen "
    "einer eines el en et except for from gli i il in inside into is l la las le les like lo los "
    "near nor of off on onto or over past per plus round save since so some sur than the through to "
    "toward towards un una unas under underneath une unlike uno unos until up upon versus via von "
    "while with within without yet zu zum".split()
)


def clean_tex(text: str) -> str:
    text = text.replace("~", " ")
    text = re.sub(r"\\['`^\"~=.]\{?([A-Za-z])\}?", r"\1", text)
    text = re.sub(r"\\href\s*\{[^{}]*\}\s*\{", "", text)
    text = re.sub(r"\\[A-Za-z]+\*?(?:\[[^]]*\])?", "", text)
    text = re.sub(r"[{}\\]", "", text)
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def bbt_key(block: str) -> str:
    pieces = block.split("\\newblock", 2)
    raw_author_text = pieces[0].strip()
    author_text = clean_tex(raw_author_text).strip()
    year_pattern = r"(?<!\d)(?:1\d{3}|20\d{2})(?!\d)"
    author_years = re.findall(year_pattern, author_text)
    author_text = re.sub(year_pattern + r".*$", "", author_text).strip()
    title_text = clean_tex(pieces[1] if len(pieces) > 1 else "untitled").strip()
    corporate = re.match(r"^\{([^}]+)\}", raw_author_text)
    if corporate:
        surname = re.sub(r"[^A-Za-z0-9]", "", clean_tex(corporate.group(1))).lower()
    else:
        first_author = re.split(r",|\band\b", author_text, maxsplit=1)[0].strip(" .")
        surname = re.sub(r"[^A-Za-z0-9]", "", TOKEN.findall(first_author)[-1]).lower()
    title_words = [word for word in TOKEN.findall(title_text) if word.casefold() not in SKIP_WORDS][:3]
    short_title = "".join(
        cleaned[:1].upper() + cleaned[1:]
        for word in title_words
        if (cleaned := re.sub(r"[^A-Za-z0-9]", "", word))
    )
    years = re.findall(year_pattern, clean_tex(block))
    year = author_years[-1] if author_years else (years[-1] if years else "nd")
    return f"{surname}{short_title}{year}"


def key_map(bbl: Path, *, source_ids: bool = False) -> dict[str, str]:
    content = bbl.read_text(encoding="utf-8", errors="replace")
    entries = BIBITEM.findall(content)
    if source_ids:
        names = [name for name, _ in entries]
        if len(names) != len(set(names)):
            raise ValueError("duplicate BBL source IDs; fix the bibliography before injection")
        if any(not KEY.fullmatch(name) or name.endswith(("+", "/", ":", "$", "-")) for name in names):
            raise ValueError("BBL source ID is not a Pandoc citation key; use an explicit CSL mapping")
        return {name: name for name in names}
    return {old: bbt_key(block) for old, block in entries}


def rewrite_keys(text: str, mapping: dict[str, str]) -> str:
    return re.sub(
        rf"@({KEY_PATTERN})",
        lambda match: "@" + mapping.get(match.group(1), match.group(1)),
        text,
    )


def bracket_bare_citations(text: str) -> str:
    output: list[str] = []
    cursor = 0
    for citation in CITATION.finditer(text):
        output.append(text[cursor : citation.start()])
        value = citation.group(0)
        if value.startswith("["):
            output.append(value)
        else:
            locator = re.fullmatch(rf"@({KEY_PATTERN})\s*\[([^]]+)\]", value)
            output.append(f"[@{locator.group(1)}, {locator.group(2)}]" if locator else f"[{value}]")
        cursor = citation.end()
    output.append(text[cursor:])
    return "".join(output)


def tokens_with_spans(text: str) -> list[tuple[str, int, int]]:
    return [(match.group(0).casefold(), match.start(), match.end()) for match in TOKEN.finditer(text)]


def without_citations(text: str) -> str:
    text = CITATION.sub(" ", text)
    text = re.sub(r"\[[^]]+\]\(#[^)]+\)(?:\{[^}]+\})?", " ", text)
    return re.sub(r"[*_`{}\\]", "", text)


def similarity(oracle: str, target: str) -> float:
    left = [token for token, _, _ in tokens_with_spans(without_citations(oracle))]
    right = [token for token, _, _ in tokens_with_spans(target)]
    if len(left) < 5 or len(right) < 5:
        return 0.0
    return difflib.SequenceMatcher(None, left, right, autojunk=False).ratio()


def find_sequence(haystack: list[str], needle: list[str], start: int = 0) -> int | None:
    for index in range(start, len(haystack) - len(needle) + 1):
        if haystack[index : index + len(needle)] == needle:
            return index
    return None


def find_anchor(haystack: list[str], source: list[str], start: int, suffix: bool) -> tuple[int, int] | None:
    for size in range(min(6, len(source)), 0, -1):
        needle = source[-size:] if suffix else source[:size]
        found = find_sequence(haystack, needle, start)
        if found is not None:
            return found, size
    return None


def inject_line(target: str, oracle: str) -> tuple[str, int]:
    citations = list(CITATION.finditer(oracle))
    if not citations:
        return target, 0
    expected = Counter(citation.group(0) for citation in citations)
    existing = Counter(citation.group(0) for citation in CITATION.finditer(target))
    if all(existing[citation] >= count for citation, count in expected.items()):
        return target, len(citations)
    oracle_tokens = [
        token
        for token in tokens_with_spans(oracle)
        if not any(citation.start() <= token[1] < citation.end() for citation in citations)
    ]
    target_citations = list(CITATION.finditer(target))
    target_spans = [
        token
        for token in tokens_with_spans(target)
        if not any(citation.start() <= token[1] < citation.end() for citation in target_citations)
    ]
    target_tokens = [token for token, _, _ in target_spans]
    replacements: list[tuple[int, int, str]] = []

    for citation_index, citation in enumerate(citations):
        previous_end = citations[citation_index - 1].end() if citation_index else 0
        next_start = citations[citation_index + 1].start() if citation_index + 1 < len(citations) else len(oracle)
        before = [
            item for item in oracle_tokens if previous_end <= item[1] and item[2] <= citation.start()
        ][-6:]
        after = [
            item for item in oracle_tokens if citation.end() <= item[1] < next_start
        ][:6]
        before_tokens = [item[0] for item in before]
        after_tokens = [item[0] for item in after]
        before_match = find_anchor(target_tokens, before_tokens, 0, suffix=True) if before_tokens else (0, 0)
        if before_match is None:
            continue
        before_at, before_size = before_match
        search_after = before_at + before_size
        after_match = find_anchor(target_tokens, after_tokens, search_after, suffix=False) if after_tokens else (len(target_tokens), 0)
        if after_match is None:
            continue
        after_at, _ = after_match
        start = target_spans[before_at + before_size - 1][2] if before_size else 0
        end = target_spans[after_at][1] if after_tokens else len(target)
        left_gap_start = before[-1][2] if before else 0
        right_gap_end = after[0][1] if after else len(oracle)
        left_gap = oracle[left_gap_start : citation.start()]
        right_gap = oracle[citation.end() : right_gap_end]
        replacement = left_gap + citation.group(0) + right_gap
        if "$$" in replacement or "\\begin{" in replacement or "\\end{" in replacement:
            continue
        replacements.append((start, end, replacement))

    ordered = sorted(replacements)
    if any(current[0] < previous[1] for previous, current in zip(ordered, ordered[1:])):
        return target, 0
    for start, end, replacement in reversed(replacements):
        target = target[:start] + replacement + target[end:]
    return target, len(replacements)


def eligible_lines(lines: list[str]) -> list[int]:
    result: list[int] = []
    in_references = False
    for index, line in enumerate(lines):
        if line == "## References":
            in_references = True
            continue
        if in_references and line.startswith("## "):
            in_references = False
        if not in_references and line and not line.startswith(("#", "![", "|", "```", "$$")):
            result.append(index)
    return result


def heading_map(lines: list[str]) -> dict[str, str]:
    headings: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^#{2,6}\s+((?:\d+\.)*\d+)\.?\s+(.+)$", line)
        if match:
            headings[match.group(1)] = line.lstrip("# ")
    return headings


def normalize_oracle_line(line: str, headings: dict[str, str]) -> str:
    def section_link(match: re.Match[str]) -> str:
        label, number = match.group(1), match.group(2).rstrip(".")
        target = headings.get(number)
        return f"[[#{target}|{label}{number}]]" if target else f"{label}{number}"

    line = re.sub(
        r"((?:[Ss]ections?|§)\s*)\[([0-9]+(?:\.[0-9]+)*\.?)\]\(#[^)]+\)\{[^}]+\}",
        section_link,
        line,
    )
    line = re.sub(r"\[([^]]+)\]\(#[^)]+\)\{[^}]+\}", r"\1", line)
    line = re.sub(r"\[([^]]+)\]\{\.[^}]+\}", r"\1", line)
    line = line.replace(r"\[\...\]", "[…]").replace(r"\...", "…")
    return line.replace(r'\"', '"').replace("---", "—")


def normalize_paper_lines(lines: list[str]) -> list[str]:
    in_code_fence = False
    in_references = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue
        if stripped == "## References":
            in_references = True
            continue
        if in_references and stripped.startswith("## "):
            in_references = False
        if in_references:
            continue
        lines[index] = bracket_bare_citations(line.replace(r'\"', '"'))
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("bbl", type=Path)
    parser.add_argument("--source-ids", action="store_true",
                        help="preserve BBL source IDs as provisional citation keys instead of inferring author/title")
    args = parser.parse_args()

    mapping = key_map(args.bbl, source_ids=args.source_ids)
    oracle_text = bracket_bare_citations(rewrite_keys(args.oracle.read_text(encoding="utf-8"), mapping))
    oracle_lines = oracle_text.splitlines()
    paper_lines = args.paper.read_text(encoding="utf-8").splitlines()
    candidates = eligible_lines(paper_lines)
    headings = heading_map(paper_lines)
    lower = 0
    injected = 0
    unmatched = 0
    skipped_table = 0

    for oracle_line in oracle_lines:
        expected = len(CITATION.findall(oracle_line))
        if expected == 0:
            continue
        table_like = (
            oracle_line.lstrip().startswith(("|", "&"))
            or oracle_line.rstrip().endswith("\\")
            or len(re.findall(r" {2,}", oracle_line)) >= 2
        )
        possible = [index for index in candidates if index >= lower]
        if not possible:
            if table_like:
                skipped_table += expected
            else:
                unmatched += expected
            continue
        scored = [(similarity(oracle_line, paper_lines[index]), index) for index in possible]
        score, target_index = max(scored)
        if score < 0.48:
            if table_like:
                skipped_table += expected
            else:
                unmatched += expected
            continue
        updated, count = inject_line(paper_lines[target_index], oracle_line)
        paper_lines[target_index] = normalize_oracle_line(updated, headings)
        injected += count
        unmatched += expected - count
        lower = target_index

    paper_lines = normalize_paper_lines(paper_lines)
    args.paper.write_text("\n".join(paper_lines) + "\n", encoding="utf-8")
    print(
        f"injected={injected} skipped_image_table={skipped_table} "
        f"unmatched={unmatched} bibliography_entries={len(mapping)}"
    )
    return 0 if unmatched == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
