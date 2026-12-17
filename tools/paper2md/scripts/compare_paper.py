#!/usr/bin/env python3
"""Print page-by-page text overlap to support the agent's single PDF review pass."""

import argparse
import json
from pathlib import Path

from generate_map import map_pages, page_tokens, pdf_page_count, visible_tokens


def ngrams(tokens: list[str], size: int = 4) -> set[tuple[str, ...]]:
    return {tuple(tokens[index : index + size]) for index in range(len(tokens) - size + 1)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper_dir", type=Path)
    args = parser.parse_args()

    markdown = (args.paper_dir / "paper.md").read_text(encoding="utf-8").splitlines()
    lowest = 1.0
    saved = args.paper_dir / "paper-map.json"
    if saved.is_file() and not (args.paper_dir.parent / "paper2md-job.json").is_file():
        # Published bundles have no parser output. Review their actual stored ranges.
        pages = json.loads(saved.read_text(encoding="utf-8"))["pages"]
    else:
        pages = map_pages(args.paper_dir.resolve(), markdown, pdf_page_count(args.paper_dir / "paper.pdf"))
    for page in pages:
        candidate_tokens: list[str] = []
        for line_range in page["lineRanges"]:
            for line in markdown[line_range["start"] - 1 : line_range["end"]]:
                candidate_tokens.extend(visible_tokens(line))
        pdf_grams = ngrams(page_tokens(args.paper_dir / "paper.pdf", page["page"]))
        markdown_grams = ngrams(candidate_tokens)
        overlap = len(pdf_grams & markdown_grams) / max(1, len(pdf_grams))
        lowest = min(lowest, overlap)
        ranges = ", ".join(f"{item['start']}-{item['end']}" for item in page["lineRanges"])
        print(f"page {page['page']:>2}: {overlap:>6.1%} PDF phrase coverage  lines {ranges}")
    print(f"lowest page coverage: {lowest:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
