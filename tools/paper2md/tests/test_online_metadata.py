import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from online_metadata import crossref_search, enrich_metadata  # noqa: E402


class OnlineMetadataTests(unittest.TestCase):
    def test_crossref_overlays_registry_fields_and_keeps_bib_fallback(self) -> None:
        response = {
            "message": {
                "type": "journal-article",
                "title": ["Registry title"],
                "author": [{"given": "Ada", "family": "Doe"}],
                "published": {"date-parts": [[2026, 1, 2]]},
                "container-title": ["Journal"],
                "DOI": "10.1/test",
                "volume": "7",
            }
        }

        metadata, source = enrich_metadata(
            {"title": "Bib title", "DOI": "10.1/test", "pages": "1-9"},
            lambda _: json.dumps(response).encode(),
        )

        self.assertEqual(source, "crossref")
        self.assertEqual(metadata["title"], "Registry title")
        self.assertEqual(metadata["pages"], "1-9")

    def test_arxiv_lookup_returns_preprint_without_attachment_fields(self) -> None:
        atom = b'''<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry><title>Registry title</title><published>2026-01-02T00:00:00Z</published>
          <author><name>Ada Doe</name></author><arxiv:doi>10.1/test</arxiv:doi></entry>
        </feed>'''

        metadata, source = enrich_metadata(
            {"title": "Bib title", "archiveID": "arXiv:2601.12345"},
            lambda _: atom,
        )

        self.assertEqual(source, "arxiv")
        self.assertEqual(metadata["itemType"], "preprint")
        self.assertEqual(metadata["archiveID"], "arXiv:2601.12345")
        self.assertNotIn("attachments", metadata)

    def test_no_identifier_keeps_bibliography_metadata(self) -> None:
        original = {"title": "Bib title", "year": 2026}

        metadata, source = enrich_metadata(original, lambda _: self.fail("network must not be used"))

        self.assertEqual(source, "bib")
        self.assertEqual(metadata, original)

    def test_crossref_title_search_requires_one_exact_title_author_year_match(self) -> None:
        response = {
            "message": {
                "items": [
                    {
                        "type": "journal-article",
                        "title": ["Exact paper title"],
                        "author": [{"given": "Ada", "family": "Doe"}],
                        "published": {"date-parts": [[2026]]},
                        "DOI": "10.1/exact",
                    },
                    {
                        "type": "journal-article",
                        "title": ["Different paper title"],
                        "author": [{"given": "Ada", "family": "Doe"}],
                        "published": {"date-parts": [[2026]]},
                    },
                ]
            }
        }

        result = crossref_search(
            {
                "itemType": "journalArticle",
                "title": "Exact paper title",
                "creators": [{"role": "author", "family": "Doe"}],
                "year": 2026,
            },
            lambda _: json.dumps(response).encode(),
        )

        self.assertEqual(result["DOI"], "10.1/exact")

    def test_pubmed_identifier_is_enriched_without_attachment(self) -> None:
        response = {
            "result": {
                "123456": {
                    "title": "Medical paper.",
                    "authors": [{"name": "Doe A"}],
                    "pubdate": "2024 Jan",
                    "fulljournalname": "Journal",
                    "articleids": [{"idtype": "doi", "value": "10.1/medical"}],
                }
            }
        }

        result, source = enrich_metadata(
            {"PMID": "123456"},
            lambda _: json.dumps(response).encode(),
        )

        self.assertEqual(source, "pubmed")
        self.assertEqual(result["title"], "Medical paper")
        self.assertNotIn("attachments", result)

    def test_isbn_identifier_is_enriched_without_attachment(self) -> None:
        response = {
            "ISBN:9781234567890": {
                "title": "A Book",
                "authors": [{"name": "Ada Doe"}],
                "publish_date": "2020",
                "publishers": [{"name": "Press"}],
            }
        }

        result, source = enrich_metadata(
            {"ISBN": "9781234567890"},
            lambda _: json.dumps(response).encode(),
        )

        self.assertEqual(source, "openlibrary")
        self.assertEqual(result["itemType"], "book")
        self.assertNotIn("attachments", result)

    def test_isbn_comma_name_is_not_reversed(self) -> None:
        response = {
            "ISBN:9780262122962": {
                "title": "The Soar Cognitive Architecture",
                "authors": [{"name": "Laird, John E."}],
                "publish_date": "2012",
                "publishers": [{"name": "MIT Press"}],
            }
        }

        result, _ = enrich_metadata(
            {"ISBN": "9780262122962"},
            lambda _: json.dumps(response).encode(),
        )

        self.assertEqual(result["creators"][0]["family"], "Laird")
        self.assertEqual(result["creators"][0]["given"], "John E.")


if __name__ == "__main__":
    unittest.main()
