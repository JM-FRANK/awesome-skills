import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import compare_paper
from generate_map import generate_map, map_pages, matched_ranges, visible_tokens


class PageMappingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bundle = Path(temp.name) / "bundle"
        self.bundle.mkdir()
        self.parser = self.bundle.parent / "parser"
        self.parser.mkdir()

    def write_pages(self, blocks):
        pages = [{"page_idx": i, "blocks": page} for i, page in enumerate(blocks)]
        (self.parser / "structured_content.json").write_text(json.dumps({"pages": pages}))

    def test_cjk_spacing_and_latin_words(self):
        self.assertEqual(visible_tokens("東北 大学 で所蔵 している"), visible_tokens("東北大学で所蔵している"))
        self.assertEqual(visible_tokens("地 图 한국 ＡＢＣ World’s 2026"),
                         ["地", "图", "한", "국", "abc", "world’s", "2026"])

    def test_split_paragraph_and_moved_table(self):
        intro = "東北大学理学部地理学教室では外邦図を"
        rest = "多数所蔵しており現在展示されている"
        caption = "第2表 東北大学外邦図データベース"
        table = "| 地域名 | 図幅数 |\n| --- | --- |\n| 樺太南部 | 28 |\n| 台湾 | 64 |"
        note = "地域名は当時の地域分類を使用している"
        first = "地理学教室における研究の歴史"
        self.write_pages([[{"type": "doc_title", "content": first}, {"type": "text", "content": intro}],
                          [{"type": "table", "captions": [{"content": caption}], "content": table,
                            "footnotes": [{"content": note}]}, {"type": "text", "content": rest}]])
        (self.bundle / "paper.md").write_text(f"# {first}\n{caption}\n{table}\n{note}\n{intro}{rest}\n")
        with patch("generate_map.pdf_page_count", return_value=2):
            pages = generate_map(self.bundle, "paper.pdf", "paper.md")["pages"]
        self.assertEqual(pages[0]["lineRanges"], [{"start": 1, "end": 1}, {"start": 8, "end": 8}])
        self.assertEqual(pages[1]["lineRanges"], [{"start": 2, "end": 8}])

    def test_repeated_text_is_not_page_evidence(self):
        text = "repeatedpageheading"
        self.assertEqual(matched_ranges([text, text], [[text]]), [])

    def test_missing_incomplete_or_unrelated_data_falls_back(self):
        for raw in (None, "{", '{"pages":[]}', '{"pages":[{"page_idx":0,"blocks":[]}]}'):
            if raw is not None:
                (self.parser / "structured_content.json").write_text(raw)
            with patch("generate_map.page_tokens", return_value=["body"]) as read:
                result = map_pages(self.bundle, ["# Heading", "Body"], 1)
                read.assert_called_once()
                self.assertEqual(result[0]["lineRanges"], [{"start": 1, "end": 2}])

    def test_compare_before_validation_does_not_write_map(self):
        (self.bundle / "paper.md").write_text("# Title\n東北大学の地図")
        with patch.object(sys, "argv", ["compare_paper.py", str(self.bundle)]), \
                patch("compare_paper.pdf_page_count", return_value=1), \
                patch("generate_map.page_tokens", return_value=visible_tokens("東北 大学 の地図")), \
                patch("compare_paper.page_tokens", return_value=visible_tokens("東北 大学 の地図")), \
                patch("builtins.print") as output:
            self.assertEqual(compare_paper.main(), 0)
            self.assertIn("100.0%", output.call_args.args[0])
        self.assertFalse((self.bundle / "paper-map.json").exists())
