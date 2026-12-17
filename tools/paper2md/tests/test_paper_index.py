import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from update_paper_index import read_frontmatter, update_index  # noqa: E402


class PaperIndexTests(unittest.TestCase):
    def make_paper(self, root: Path) -> Path:
        paper_dir = root / "10_Raw" / "papers" / "smithPaper2026"
        paper_dir.mkdir(parents=True)
        (paper_dir / "paper.md").write_text("# A Paper\n\n## Abstract\n", encoding="utf-8")
        (paper_dir / "paper.pdf").write_bytes(b"%PDF")
        return paper_dir

    def test_zotlit_data_maps_to_confirmed_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = self.make_paper(root)
            (paper_dir / "translation.md").write_text("# Translation\n", encoding="utf-8")
            metadata = {
                "indexedKey": "ABC12345",
                "citationKey": "smithPaper2026",
                "title": "A Paper",
                "creators": [
                    {"role": "author", "fullName": "Alice Smith"},
                    {"role": "editor", "fullName": "Eve Editor"},
                ],
                "date": {"kind": "year", "year": 2026},
                "itemType": "preprint",
                "containerTitle": "arXiv",
                "DOI": "10.48550/arXiv.2601.00001",
                "repository": "arXiv",
                "archiveID": "arXiv:2601.00001",
                "extra": {"fields": {"version": "3"}},
                "url": "https://arxiv.org/abs/2601.00001",
            }

            path = update_index(paper_dir, root, metadata, created="2026-09-06")
            data, body = read_frontmatter(path)

            self.assertEqual(data["zotero-key"], "ABC12345")
            self.assertEqual(data["citekey"], "smithPaper2026")
            self.assertEqual(data["authors"], ["Alice Smith"])
            self.assertEqual(data["year"], 2026)
            self.assertEqual(data["item-type"], "preprint")
            self.assertEqual(data["archive-id"], "arXiv:2601.00001")
            self.assertEqual(data["version"], 3)
            self.assertEqual(data["paper"], "[[10_Raw/papers/smithPaper2026/paper.md|Paper.md]]")
            self.assertEqual(data["pdf"], "[[10_Raw/papers/smithPaper2026/paper.pdf|PDF]]")
            self.assertEqual(
                data["translation"],
                "[[10_Raw/papers/smithPaper2026/translation.md|Translation.md]]",
            )
            self.assertEqual(data["tags"], [])
            self.assertEqual(data["reading-status"], "unread")
            self.assertIsNone(data["rating"])
            self.assertEqual(data["created"], "2026-09-06")
            self.assertEqual(body, "")

    def test_refresh_preserves_obsidian_fields_and_body(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = self.make_paper(root)
            existing = {
                "type": "paper",
                "title": "Old title",
                "tags": ["agents"],
                "reading-status": "reading",
                "rating": 4,
                "created": "2025-01-02",
                "personal-field": "keep",
                "aliases": ["remove"],
                "source": "remove",
            }
            text = yaml.safe_dump(existing, sort_keys=False)
            (paper_dir / "_paper-index.md").write_text(
                f"---\n{text}---\n\nPersonal notes.\n",
                encoding="utf-8",
            )

            path = update_index(paper_dir, root, {"title": "New title"})
            data, body = read_frontmatter(path)

            self.assertEqual(data["title"], "New title")
            self.assertEqual(data["tags"], ["agents"])
            self.assertEqual(data["reading-status"], "reading")
            self.assertEqual(data["rating"], 4)
            self.assertEqual(data["created"], "2025-01-02")
            self.assertEqual(data["personal-field"], "keep")
            self.assertNotIn("aliases", data)
            self.assertNotIn("source", data)
            self.assertEqual(body, "Personal notes.")

    def test_translation_link_is_omitted_when_file_is_absent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = self.make_paper(root)

            path = update_index(paper_dir, root, {})
            data, _ = read_frontmatter(path)

            self.assertNotIn("translation", data)
            self.assertEqual(data["title"], "A Paper")
            self.assertEqual(data["authors"], [])

    def test_configured_translation_filename_is_linked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = self.make_paper(root)
            (paper_dir / "translation_zh.md").write_text("# A Paper\n", encoding="utf-8")

            path = update_index(
                paper_dir,
                root,
                {},
                translation_filename="translation_zh.md",
            )
            data, _ = read_frontmatter(path)

            self.assertEqual(
                data["translation"],
                "[[10_Raw/papers/smithPaper2026/translation_zh.md|Translation.md]]",
            )

    def test_version_is_read_from_raw_zotero_extra(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper_dir = self.make_paper(root)

            path = update_index(
                paper_dir,
                root,
                {"title": "A Paper", "extra": "arXiv:2502.12110 [cs.CL]\nversion: 11", "version": 28},
            )
            data, _ = read_frontmatter(path)

            self.assertEqual(data["version"], 11)


if __name__ == "__main__":
    unittest.main()
