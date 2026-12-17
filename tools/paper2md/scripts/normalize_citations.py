#!/usr/bin/env python3
"""Normalize citation brackets and prose quotes without relocating citations."""

import argparse
from pathlib import Path

from inject_citations import normalize_paper_lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    args = parser.parse_args()
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    args.paper.write_text("\n".join(normalize_paper_lines(lines)) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
