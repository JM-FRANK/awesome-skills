import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from sync_zotero_citations import associate_keys, cited_bibliography, csl_metadata, provisional_matches_used, replace_body_keys  # noqa: E402


class SyncZoteroCitationsTests(unittest.TestCase):
    def test_chapter_maps_to_book_section(self):
        metadata = csl_metadata({"type": "chapter", "title": "Chapter", "container-title": "Book"})
        self.assertEqual(metadata["itemType"], "bookSection")
        self.assertEqual(metadata["containerTitle"], "Book")

    def test_arxiv_url_is_recognized_without_false_doi_match(self):
        item = {'title': 'Paper', 'type': 'article-journal',
                'URL': 'https://arxiv.org/abs/2604.11792v2'}
        metadata = csl_metadata(item)
        self.assertEqual(metadata['archiveID'], 'arXiv:2604.11792v2')
        metadata = csl_metadata({'title': 'Paper', 'type': 'article-journal',
                                 'URL': 'https://doi.org/10.1109/ACCESS.2019.2921522'})
        self.assertNotIn('archiveID', metadata)
        metadata = csl_metadata({'title': 'Conference version', 'type': 'paper-conference',
                                 'URL': 'https://arxiv.org/abs/2604.11792v2'})
        self.assertEqual(metadata['itemType'], 'conferencePaper')
        self.assertNotIn('archiveID', metadata)

    def test_matches_structured_bibliography_and_repairs_one_bad_local_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@team2025UsefulPaper2025].\n\n## References\n\n"
                '1. Team. 2025. "Useful Paper".\n',
                encoding="utf-8",
            )
            item = {
                "id": "team",
                "author": [{"literal": "Team"}],
                "issued": {"date-parts": [[2025]]},
                "title": "Useful Paper",
                "type": "webpage",
            }

            used, items = cited_bibliography(paper, [item])
            records = associate_keys(used, items, {})

            self.assertEqual(records, {"team2025UsefulPaper2025": item})

    def test_matches_structured_item_by_exact_provisional_key_when_reference_title_differs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@doeUsefulPaper2025].\n\n## References\n\n"
                "1. A differently rendered bibliography entry.\n",
                encoding="utf-8",
            )
            item = {
                "id": "source-key",
                "author": [{"family": "Doe"}],
                "issued": {"date-parts": [[2025]]},
                "title": "Useful Paper",
                "type": "article-journal",
            }

            used, items = cited_bibliography(paper, [item])

            self.assertEqual(used, {"doeUsefulPaper2025"})
            self.assertEqual(items, [item])

    def test_uncited_bibliography_entry_is_not_eligible_for_creation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@doeUsedPaper2025].\n\n## References\n\n"
                '1. Doe. 2025. "Used Paper".\n'
                '2. Roe. 2025. "Uncited Paper".\n',
                encoding="utf-8",
            )
            used_item = {
                "id": "used",
                "author": [{"family": "Doe"}],
                "issued": {"date-parts": [[2025]]},
                "title": "Used Paper",
            }
            uncited_item = {
                "id": "uncited",
                "author": [{"family": "Roe"}],
                "issued": {"date-parts": [[2025]]},
                "title": "Uncited Paper",
            }

            used, items = cited_bibliography(paper, [used_item, uncited_item])

            self.assertEqual(items, [used_item, uncited_item])
            self.assertTrue(provisional_matches_used(used_item, used))
            self.assertFalse(provisional_matches_used(uncited_item, used))

    def test_associate_accepts_case_and_reference_year_drift_for_unique_stem(self) -> None:
        item = {
            "id": "source-key",
            "author": [{"family": "Anthropic"}],
            "issued": {"date-parts": [[2024]]},
            "title": "Claude 3 model",
        }

        records = associate_keys(
            {"anthropicClaude3Model2025"},
            [item],
            {"source-key": "anthropicClaude3Model2024"},
        )

        self.assertEqual(records, {"anthropicClaude3Model2025": item})

    def test_associate_accepts_original_bib_entry_key(self) -> None:
        item = {
            "id": "10_tambe1995intelligent",
            "author": [{"family": "Tambe"}],
            "issued": {"date-parts": [[1995]]},
            "title": "Intelligent agents",
        }

        records = associate_keys(
            {"10_tambe1995intelligent"},
            [item],
            {"10_tambe1995intelligent": "tambeIntelligentAgents1995"},
        )

        self.assertEqual(records, {"10_tambe1995intelligent": item})

    def test_arxiv_record_becomes_metadata_only_preprint(self) -> None:
        metadata = csl_metadata(
            {
                "author": [{"family": "Doe", "given": "Ada"}],
                "container-title": "arXiv preprint arXiv:2601.12345",
                "issued": {"date-parts": [[2026]]},
                "title": "Paper",
                "type": "article-journal",
            }
        )

        self.assertEqual(metadata["itemType"], "preprint")
        self.assertEqual(metadata["archiveID"], "arXiv:2601.12345")
        self.assertNotIn("path", metadata)

    def test_replaces_only_body_citations_without_changing_line_count(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paper = Path(temporary) / "paper.md"
            paper.write_text(
                "Text [@oldKey].\n\n## References\n\n1. Doe. 2026. \"Paper\".\n",
                encoding="utf-8",
            )
            before_lines = len(paper.read_text(encoding="utf-8").splitlines())

            changed = replace_body_keys(paper, {"oldKey": "doePaper2026"})

            text = paper.read_text(encoding="utf-8")
            self.assertEqual(changed, 1)
            self.assertIn("[@doePaper2026]", text)
            self.assertEqual(len(text.splitlines()), before_lines)


if __name__ == "__main__":
    unittest.main()
