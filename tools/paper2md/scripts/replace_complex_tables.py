#!/usr/bin/env python3
"""Replace agent-selected converted Markdown tables with faithful images."""

import argparse
from pathlib import Path


def caption_text(line: str, label: str) -> str | None:
    caption = line.strip().strip("*").strip()
    return caption if caption.casefold().startswith(f"{label}.".casefold()) else None


def replace_tables(lines: list[str], replacements: dict[str, str]) -> list[str]:
    output: list[str] = []
    index = 0
    while index < len(lines):
        matched = next(
            (
                (label, caption)
                for label in replacements
                if (caption := caption_text(lines[index], label)) is not None
            ),
            None,
        )
        if matched is None:
            output.append(lines[index])
            index += 1
            continue

        label, caption = matched
        table_start = index + 1
        while table_start < len(lines) and not lines[table_start].strip():
            table_start += 1
        if table_start >= len(lines) or not lines[table_start].lstrip().startswith("|"):
            output.append(lines[index])
            index += 1
            continue
        table_end = table_start
        while table_end < len(lines) and lines[table_end].lstrip().startswith("|"):
            table_end += 1
        output.extend(
            [
                f"![{label}]({replacements[label]})",
                "",
                f"*{caption}*",
            ]
        )
        index = table_end
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument(
        "--replace",
        action="append",
        default=[],
        metavar="LABEL=IMAGE",
        help="Example: 'Table 1=attachments/table-1.png'",
    )
    args = parser.parse_args()
    replacements = dict(item.split("=", 1) for item in args.replace)
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    args.paper.write_text("\n".join(replace_tables(lines, replacements)) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
