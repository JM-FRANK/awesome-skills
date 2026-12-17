#!/usr/bin/env python3
"""Link resolvable prose figure references to their Markdown image attachments."""

import argparse
import re
from collections import defaultdict
from pathlib import Path


LABEL = r"(?:[A-Z][.\-])?\d+(?:\.\d+)*(?:[A-Za-z])?"
SEPARATOR = r"(?:\s*,\s*(?:and\s+)?|\s+(?:and|&|to)\s+|\s*[–-]\s*)"
FIGURE_AT_START = re.compile(
    rf"^\s*[*_]*(?:Figures?|Figs?)\.?\s*(?P<label>{LABEL})",
    re.IGNORECASE,
)
FIGURE_GROUP = re.compile(
    rf"\b(?P<prefix>Figures?|Figs?\.?)(?P<space>\s+)"
    rf"(?P<labels>{LABEL}(?:{SEPARATOR}{LABEL})*)",
    re.IGNORECASE,
)
LABEL_TOKEN = re.compile(LABEL)
IMAGE = re.compile(r"!\[(?P<alt>[^]]*)\]\((?P<target>attachments/[^)\s]+)(?:\s+[^)]*)?\)")
PROTECTED = re.compile(r"(`[^`]*`|\[\[[^]]+\]\]|!?\[[^]]*\]\([^)]+\)|\[@[^]]+\])")


def canonical_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def figure_label(text: str) -> str | None:
    match = FIGURE_AT_START.match(text)
    return canonical_label(match.group("label")) if match else None


def preceding_image_block(lines: list[str], caption_index: int) -> list[str]:
    targets: list[str] = []
    index = caption_index - 1
    while index >= 0:
        line = lines[index]
        if not line.strip():
            index -= 1
            continue
        images = [match.group("target") for match in IMAGE.finditer(line)]
        if not images:
            break
        targets.extend(reversed(images))
        index -= 1
    return list(reversed(targets))


def figure_targets(lines: list[str]) -> tuple[dict[str, str], set[str]]:
    candidates: dict[str, set[str]] = defaultdict(set)
    for index, line in enumerate(lines):
        for image in IMAGE.finditer(line):
            if label := figure_label(image.group("alt")):
                candidates[label].add(image.group("target"))
        if label := figure_label(line):
            preceding = preceding_image_block(lines, index)
            if preceding:
                candidates[label].add(preceding[0])
    ambiguous = {label for label, paths in candidates.items() if len(paths) != 1}
    return (
        {label: next(iter(paths)) for label, paths in candidates.items() if len(paths) == 1},
        ambiguous,
    )


def link_group(match: re.Match[str], targets: dict[str, str], unresolved: set[str]) -> str:
    prefix = match.group("prefix")
    space = match.group("space")
    values = match.group("labels")
    output: list[str] = []
    cursor = 0
    for index, label_match in enumerate(LABEL_TOKEN.finditer(values)):
        separator = values[cursor : label_match.start()]
        label = label_match.group(0)
        key = canonical_label(label)
        display = f"{prefix}{space}{label}" if index == 0 else label
        if index == 0:
            separator = ""
        target = targets.get(key)
        if target:
            output.append(f"{separator}[[{target}|{display}]]")
        else:
            output.append(f"{separator}{display}")
            unresolved.add(label)
        cursor = label_match.end()
    output.append(values[cursor:])
    return "".join(output)


def link_text(text: str, targets: dict[str, str], unresolved: set[str]) -> tuple[str, int]:
    linked = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal linked
        result = link_group(match, targets, unresolved)
        linked += result.count("[[")
        return result

    parts = PROTECTED.split(text)
    for index in range(0, len(parts), 2):
        parts[index] = FIGURE_GROUP.sub(replace, parts[index])
    return "".join(parts), linked


def is_caption(line: str) -> bool:
    match = FIGURE_AT_START.match(line)
    if not match:
        return False
    remainder = line[match.end() :].lstrip("*_ ")
    return remainder.startswith((".", ":"))


def link_figures(lines: list[str]) -> tuple[list[str], int, set[str], set[str]]:
    targets, ambiguous = figure_targets(lines)
    unresolved: set[str] = set()
    linked = 0
    in_fence = False
    in_references = False
    output = list(lines)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if line == "## References":
            in_references = True
            continue
        if in_references and line.startswith("## "):
            in_references = False
        if (
            in_fence
            or in_references
            or not stripped
            or stripped.startswith(("#", "![", "|"))
            or is_caption(line)
        ):
            continue
        output[index], count = link_text(line, targets, unresolved)
        linked += count
    return output, linked, unresolved, ambiguous


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    args = parser.parse_args()
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    output, linked, unresolved, ambiguous = link_figures(lines)
    args.paper.write_text("\n".join(output) + "\n", encoding="utf-8")
    print(
        f"linked={linked} unresolved={','.join(sorted(unresolved)) or '-'} "
        f"ambiguous={','.join(sorted(ambiguous)) or '-'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
