#!/usr/bin/env python3
"""Convert numbered PDF citations to Better BibTeX-style Pandoc citations."""

import argparse
import re
import unicodedata
from pathlib import Path

from inject_citations import SKIP_WORDS, TOKEN


REFERENCE = re.compile(r"^(?:\[(\d+)\]|(\d+)\.)\s+(.+)$")
TITLE = re.compile(r"[“\"]([^”\"]+)[”\"]")
YEAR = re.compile(r"(?<![:/\d])(?:19\d{2}|20\d{2})(?!\d)")


def reference_years(reference: str) -> list[str]:
    """Publication years cannot be inferred from identifiers or URL paths."""
    text = unicodedata.normalize("NFKC", reference)
    text = re.sub(r"https?://\S+|\b10\.\d{4,9}/[^\s)\]]+", " ", text, flags=re.I)
    text = re.sub(r"\barxiv\s*:\s*(?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?", " ", text, flags=re.I)
    return YEAR.findall(text)
CLUSTER = re.compile(r"\[\d+(?:\s*,\s*\d+)*\](?:\s*,\s*\[\d+(?:\s*,\s*\d+)*\])*")
INITIAL_AUTHOR = re.compile(
    r"^(?:(?:[A-ZÀ-ÖØ-Ý]\.(?:-[A-Za-zÀ-ÖØ-öø-ÿ]\.)?)+\s+).+\.?$"
)
AUTHOR_YEAR = re.compile(
    r"^([^,]+),\s+[A-Z](?:\.[-A-Z])*\..*?(?:\((?:19|20)\d{2}(?:,\s*[A-Za-z]+)?\)|(?:19|20)\d{2}|\(in press\))\.\s+(.+?)\.(?:\s|$)",
    re.IGNORECASE,
)


def ascii_text(text: str) -> str:
    text = text.replace("-ˇ ", "")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def author_slug(author_text: str, fallback_text: str = "") -> str:
    fallback = not author_text
    if not author_text:
        author_text = fallback_text.lstrip(" ,.").split(". ", 1)[0]
    first_author = re.split(r"\s+and\s+|,", author_text, maxsplit=1)[0]
    words = TOKEN.findall(ascii_text(first_author))
    names = [word for word in words if len(word.replace("-", "")) > 1]
    if fallback and names:
        names = names[-1:]
    return "".join(re.sub(r"[^A-Za-z0-9]", "", word) for word in names).lower() or "anon"


def unquoted_reference_parts(reference: str) -> tuple[str, str] | None:
    if match := AUTHOR_YEAR.match(reference):
        return match.group(1), match.group(2).strip()
    # Try sentence boundaries only where the entire prefix is a name list.
    # This avoids treating a period in an initial as the end of the authors.
    for boundary in re.finditer(r"\.\s+", reference):
        author_prefix = reference[:boundary.start()]
        remainder = reference[boundary.end():]
        # Some full-name bibliographies end an unquoted title with ', YEAR.'
        # followed by a URL instead of a separate venue sentence.
        title_and_venue = re.match(
            r"^(.+?)(?:\.\s+|,\s+(?=(?:19|20)\d{2}\b))(.+)$", remainder
        )
        if not title_and_venue or not YEAR.search(title_and_venue.group(2)):
            continue
        authors = re.split(r",\s*|\s+and\s+", author_prefix)
        authors = [author.strip() for author in authors if author.strip()]
        if authors and authors[-1].casefold() == "et al":
            authors.pop()
        words = [[part.rstrip(".") for part in author.split()] for author in authors]
        if words and all(len(name) >= 2 and len(name[-1]) >= 2
                         and name[-1][0].isupper()
                         and all(re.fullmatch(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", part) for part in name)
                         for name in words):
            return authors[0], title_and_venue.group(1).strip()
    segments = [segment.strip() for segment in reference.split(",")]
    author_segments = []
    while segments and INITIAL_AUTHOR.match(segments[0]):
        author_segments.append(segments.pop(0))
    if not author_segments or not segments:
        return None
    title = segments[0].strip(" .")
    return author_segments[0], title


def reference_key_details(reference: str, number: str = "") -> tuple[str, list[str]]:
    uncertain: list[str] = []
    title = TITLE.search(reference)
    if title is not None:
        author_text = reference[: title.start()].strip(" ,.")
        title_text = title.group(1)
        fallback_text = reference[title.end() :]
        if not author_text:
            uncertain.append("author-after-title")
    else:
        unquoted = None if AUTHOR_YEAR.match(reference) else re.match(
            r"^(.+?),\s+(.+?)(?=,\s+(?:vol\.|New York\b))", reference
        )
        generic = unquoted_reference_parts(reference)
        if unquoted is not None:
            author_text, title_text = unquoted.groups()
        elif generic is not None:
            author_text, title_text = generic
        elif number:
            # One unparsable entry must not stop the batch: it keeps a
            # number-based key and is reported for review downstream.
            return f"ref{number}", ["unidentified-title"]
        else:
            raise ValueError(f"cannot identify reference title: {reference}")
        fallback_text = ""
        uncertain.append("unquoted-title")
    title_words = [
        word
        for word in TOKEN.findall(ascii_text(title_text))
        if word.casefold() not in SKIP_WORDS
    ][:3]
    short_title = "".join(
        cleaned[:1].upper() + cleaned[1:]
        for word in title_words
        if (cleaned := re.sub(r"[^A-Za-z0-9]", "", word))
    )
    # Keep range punctuation: stripping an en dash turns pages 19–20 into
    # a fictitious year 1920. NFKC still normalizes full-width year digits.
    years = reference_years(reference)
    if len(title_words) < 3:
        uncertain.append("short-title")
    if not years:
        uncertain.append("missing-year")
    author = author_slug(author_text, fallback_text)
    if author == "anon":
        uncertain.append("missing-author")
    return f"{author}{short_title}{years[-1] if years else 'nd'}", uncertain


def reference_key(reference: str, number: str = "") -> str:
    return reference_key_details(reference, number)[0]


def reference_block(lines: list[str]) -> tuple[int, int, list[tuple[str, str]]]:
    headings = [
        index for index, line in enumerate(lines) if line.strip().casefold() == "## references"
    ]
    if len(headings) != 1:
        raise ValueError(f"paper must contain exactly one References section, found {len(headings)}")
    start = headings[0]
    index = start + 1
    entries: list[tuple[str, str]] = []
    while index < len(lines):
        if not lines[index].strip():
            index += 1
            continue
        if not (match := REFERENCE.match(lines[index].strip())):
            break
        entries.append((match.group(1) or match.group(2), match.group(3)))
        index += 1
    return start, index, entries


def citation_mapping(lines: list[str]) -> tuple[int, dict[str, str]]:
    start, _, entries = reference_block(lines)
    mapping = {number: reference_key(reference, number) for number, reference in entries}
    if not mapping:
        raise ValueError("References section has no numbered entries")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("generated citation keys are not unique")
    return start, mapping


def mapping_diagnostics(lines: list[str]) -> tuple[int, int, dict[str, str], dict[str, list[str]]]:
    start, end, entries = reference_block(lines)
    mapping: dict[str, str] = {}
    uncertain: dict[str, list[str]] = {}
    for number, reference in entries:
        key, reasons = reference_key_details(reference, number)
        mapping[number] = key
        if reasons:
            uncertain[number] = reasons
    if not mapping:
        raise ValueError("References section has no numbered entries")
    duplicates = sorted(key for key in set(mapping.values()) if list(mapping.values()).count(key) > 1)
    if duplicates:
        raise ValueError(f"generated citation keys are not unique: {', '.join(duplicates)}")
    return start, end, mapping, uncertain


def replace_citations(text: str, mapping: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        numbers = re.findall(r"\d+", match.group(0))
        missing = [number for number in numbers if number not in mapping]
        if missing:
            raise ValueError(f"citation has no References entry: {', '.join(missing)}")
        return "[" + "; ".join(f"@{mapping[number]}" for number in numbers) + "]"

    return CLUSTER.sub(replace, text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="inspect the mapping without editing paper.md")
    parser.add_argument("--print-map", action="store_true", help="print every number-to-key mapping")
    args = parser.parse_args()

    lines = args.paper.read_text(encoding="utf-8").splitlines()
    reference_start, reference_end, mapping, uncertain = mapping_diagnostics(lines)
    for number, key in mapping.items():
        if args.print_map or number in uncertain:
            detail = f" ({', '.join(uncertain[number])})" if number in uncertain else ""
            print(f"[{number}] -> {key}{detail}")
    if not args.dry_run:
        before = replace_citations("\n".join(lines[:reference_start]), mapping)
        references = "\n".join(lines[reference_start:reference_end])
        after = replace_citations("\n".join(lines[reference_end:]), mapping)
        sections = [before, references]
        if after:
            sections.append(after)
        args.paper.write_text("\n".join(sections) + "\n", encoding="utf-8")
    print(
        f"checked {len(mapping)} References entries; uncertain={len(uncertain)}; "
        f"mode={'dry-run' if args.dry_run else 'write'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
