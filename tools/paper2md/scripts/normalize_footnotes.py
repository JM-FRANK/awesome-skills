#!/usr/bin/env python3
"""Convert arxiv2md inline footnote artifacts into standard Markdown footnotes."""

import argparse
import re
from pathlib import Path


START = re.compile(r"\(\^(\d+)\^\d+\s+\d+\s+")


def extract(text: str) -> tuple[str, list[tuple[str, str]]]:
    footnotes: list[tuple[str, str]] = []
    cursor = 0
    output: list[str] = []
    while match := START.search(text, cursor):
        output.append(text[cursor : match.start()])
        depth = 1
        end = match.end()
        while end < len(text) and depth:
            if text[end] == "(":
                depth += 1
            elif text[end] == ")":
                depth -= 1
            end += 1
        if depth:
            output.append(text[match.start() :])
            cursor = len(text)
            break
        number = match.group(1)
        content = text[match.end() : end - 1].strip()
        output.append(f"[^{number}]")
        footnotes.append((number, content))
        cursor = end
    output.append(text[cursor:])
    return "".join(output), footnotes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paper", type=Path)
    args = parser.parse_args()
    text = args.paper.read_text(encoding="utf-8")
    text, footnotes = extract(text)
    if footnotes:
        definitions = "\n".join(f"[^{number}]: {content}" for number, content in footnotes)
        marker = "\n## References\n"
        text = text.replace(marker, f"\n{definitions}\n{marker}", 1)
    args.paper.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
