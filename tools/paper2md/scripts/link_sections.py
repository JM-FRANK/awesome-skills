#!/usr/bin/env python3
"""Convert resolvable section references to Obsidian same-file heading links."""

import argparse
import re
from collections import defaultdict
from pathlib import Path


IDENTIFIER = r"\b(?:\d+(?:\.\d+)*|[IVXLCDM]+|[A-Z])\b"
SECTION_GROUP = re.compile(
    rf"\b(Sections?)\s+({IDENTIFIER}(?:\s*(?:,|and|–|-|to)\s*{IDENTIFIER})*)",
    re.IGNORECASE,
)
APPENDIX_GROUP = re.compile(
    rf"\b(Append(?:ix|ices))\s+({IDENTIFIER}(?:\s*(?:,|and|–|-|to)\s*{IDENTIFIER})*)",
    re.IGNORECASE,
)
SECTION_SYMBOL = re.compile(rf"§\s*({IDENTIFIER})", re.IGNORECASE)


def heading_identifiers(title: str) -> list[str]:
    if match := re.match(r"(?i)^APPENDIX\s+([A-Z0-9]+)\b", title):
        return [f"APPENDIX {match.group(1).upper()}"]
    if match := re.match(r"^((?:\d+\.)*\d+)\.?\s+", title):
        return [match.group(1)]
    if match := re.match(r"^([IVXLCDM]+)\.\s+", title):
        return [match.group(1).upper()]
    if match := re.match(r"^([A-Z])\.\s+", title):
        return [match.group(1)]
    return []


def heading_map(lines: list[str]) -> dict[str, str]:
    candidates: dict[str, list[str]] = defaultdict(list)
    for line in lines:
        if not (heading := re.match(r"^#{2,6}\s+(.+)$", line)):
            continue
        title = heading.group(1)
        for identifier in heading_identifiers(title):
            candidates[identifier].append(title)
    return {identifier: titles[0] for identifier, titles in candidates.items() if len(titles) == 1}


def canonical_identifier(value: str, appendix: bool = False) -> str:
    value = value.rstrip(".")
    if appendix:
        return f"APPENDIX {value.upper()}"
    return value.upper() if value.isalpha() else value


def link_group(prefix: str, values: str, headings: dict[str, str], appendix: bool = False) -> str:
    def replace(match: re.Match[str]) -> str:
        label = match.group(0)
        target = headings.get(canonical_identifier(label, appendix))
        return f"[[#{target}|{label}]]" if target else label

    return f"{prefix} {re.sub(IDENTIFIER, replace, values, flags=re.IGNORECASE)}"


def link_text(text: str, headings: dict[str, str]) -> str:
    text = APPENDIX_GROUP.sub(
        lambda match: link_group(match.group(1), match.group(2), headings, appendix=True),
        text,
    )
    text = SECTION_GROUP.sub(
        lambda match: link_group(match.group(1), match.group(2), headings),
        text,
    )
    return SECTION_SYMBOL.sub(
        lambda match: (
            f"[[#{headings[canonical_identifier(match.group(1))]}|§{match.group(1)}]]"
            if canonical_identifier(match.group(1)) in headings
            else match.group(0)
        ),
        text,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("--reference", action="append", default=[], metavar="SOURCE=LABEL")
    args = parser.parse_args()
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    headings = heading_map(lines)
    references = dict(item.split("=", 1) for item in args.reference)

    in_references = False
    for index, line in enumerate(lines):
        if line == "## References":
            in_references = True
            continue
        if in_references and line.startswith("## "):
            in_references = False
        if in_references or line.startswith("#"):
            continue

        parts = re.split(r"(\[\[[^]]+\]\])", line)
        for part_index in range(0, len(parts), 2):
            parts[part_index] = link_text(parts[part_index], headings)
        lines[index] = "".join(parts)
        lines[index] = re.sub(
            r"\[\\\[([^]]+)\\\]\]\(#[^)]+\)\{[^}]+\}",
            lambda match: references.get(match.group(1), match.group(1)),
            lines[index],
        )

    args.paper.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
