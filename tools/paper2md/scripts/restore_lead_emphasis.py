#!/usr/bin/env python3
"""Restore agent-selected bold lead labels that are explicit in the TeX source."""

import argparse
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paper", type=Path)
    parser.add_argument("--label", action="append", default=[], required=True)
    args = parser.parse_args()
    text = args.paper.read_text(encoding="utf-8")
    for label in args.label:
        text = text.replace(f"\n{label} ", f"\n**{label}** ")
    args.paper.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
