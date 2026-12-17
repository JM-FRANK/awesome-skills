#!/usr/bin/env python3
"""Mechanical first pass for agent normalization; semantic decisions stay with the agent."""

import argparse
import re
from pathlib import Path


STRUCTURAL = re.compile(r"^(#{1,6} |[-*+] |\d+[.)] |\||```|\$\$|Figure:|Refer to caption:)")


def join_paragraph(lines: list[str]) -> str:
    result = ""
    for line in lines:
        text = line.strip().replace("\u00a0", " ")
        if not result:
            result = text
        elif result.endswith("-") and text[:1].islower():
            result += text
        else:
            result += " " + text
    result = re.sub(r"[ \t]+", " ", result)
    return result.replace("https://doi.org/https://doi.org/", "https://doi.org/")


def reflow(raw: str, title: str, authors: str) -> str:
    lines = raw.replace("\r\n", "\n").splitlines()
    abstract_index = next((i for i, line in enumerate(lines) if line.strip() == "## Abstract"), 0)
    lines = lines[abstract_index:]

    output = [f"# {title}", "", authors, ""]
    paragraph: list[str] = []
    in_fence = False

    def flush() -> None:
        if paragraph:
            output.append(join_paragraph(paragraph))
            paragraph.clear()

    for original in lines:
        line = original.rstrip().replace("\u00a0", " ")
        stripped = line.strip()

        if stripped.startswith("```"):
            flush()
            output.append(line)
            in_fence = not in_fence
            continue
        if in_fence:
            output.append(line)
            continue
        if not stripped:
            flush()
            if output and output[-1] != "":
                output.append("")
            continue
        if STRUCTURAL.match(stripped):
            flush()
            output.append(stripped)
            continue
        paragraph.append(line)

    flush()
    while output and output[-1] == "":
        output.pop()
    return "\n".join(output) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--authors", required=True)
    args = parser.parse_args()
    normalized = reflow(args.source.read_text(encoding="utf-8"), args.title, args.authors)
    args.destination.write_text(normalized, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
