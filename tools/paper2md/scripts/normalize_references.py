#!/usr/bin/env python3
"""Normalize explicit References entries without consuming trailing paper content."""

import argparse
import re
from pathlib import Path


HEADING = re.compile(r"^##\s+References\s*$", re.IGNORECASE)
EXPLICIT = re.compile(r"^(?:\[(\d+)\]|(\d+)\.)\s+(.+)$")
BULLET = re.compile(r"^[-*+]\s+(.+)$")


def reference_entry(lines: list[str], index: int) -> tuple[str, int] | None:
    stripped = lines[index].strip()
    if match := EXPLICIT.match(stripped):
        return match.group(3), index + 1
    if not (bullet := BULLET.match(stripped)):
        return None
    content = bullet.group(1).strip()
    label = re.fullmatch(r"\[(\d+)\]", content)
    if label:
        following = index + 1
        while following < len(lines) and not lines[following].strip():
            following += 1
        if following < len(lines) and not lines[following].lstrip().startswith(("#", "-", "*", "+")):
            return lines[following].strip(), following + 1
        return None
    content = re.sub(r"^\[(?:\d+|\s*)\]\s*", "", content)
    return (content, index + 1) if content else None


def normalize(lines: list[str]) -> list[str]:
    headings = [index for index, line in enumerate(lines) if HEADING.match(line.strip())]
    if len(headings) != 1:
        return lines
    start = headings[0]
    index = start + 1
    entries: list[str] = []
    while index < len(lines):
        while index < len(lines) and not lines[index].strip():
            index += 1
        if index >= len(lines) or lines[index].startswith("## "):
            break
        parsed = reference_entry(lines, index)
        if parsed is None:
            break
        content, index = parsed
        entries.append(content)

    if not entries:
        return lines
    suffix = lines[index:]
    while suffix and not suffix[0].strip():
        suffix.pop(0)
    output = lines[:start] + ["## References", ""]
    for number, content in enumerate(entries, 1):
        output.append(f"{number}. {content}")
    if suffix:
        output.append("")
        output.extend(suffix)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    args = parser.parse_args()
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    args.paper.write_text("\n".join(normalize(lines)) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
