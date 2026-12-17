import sys
import unittest
import json
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from paper2md_config import ZoteroSettings  # noqa: E402
from zotero_local import Response, ZoteroClient, bibliographic_identity, exact_identity_match, zotero_item_payload  # noqa: E402
from zotero_identity import IdentityReview, title_key, reviewed_lookup


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, url, *, headers=None, payload=None):
        self.requests.append((method, url, headers or {}, payload))
        return self.responses.pop(0)


def settings(key="key"):
    return ZoteroSettings(True, "local-http", "http://localhost:23119/api", 0, True, "paper2md", key)


class ZoteroLocalTests(unittest.TestCase):
    def test_probe_and_authorize_use_server_identity(self) -> None:
        transport = FakeTransport(
            [
                Response(200, {"zotero-api-version": "3", "zotero-schema-version": "44", "zotero-server-id": "server"}, b"{}"),
                Response(200, {}, b'{"key":"secret","remember":true}'),
            ]
        )
        client = ZoteroClient(settings(""), transport)

        self.assertEqual(client.authorize(), "secret")
        self.assertEqual(transport.requests[1][2]["Zotero-Server-ID"], "server")
        self.assertEqual(transport.requests[1][3], {"appName": "paper2md"})

    def test_find_or_create_is_idempotent_when_exact_item_exists(self) -> None:
        existing = {"data": {"key": "ABCD1234", "title": "A Paper", "DOI": "10.1/test"}}
        transport = FakeTransport([Response(200, {}, b'[{"data":{"key":"ABCD1234","title":"A Paper","DOI":"10.1/test"}}]')])
        client = ZoteroClient(settings(), transport)

        item, created = client.find_or_create_item({"title": "A Paper", "DOI": "10.1/test"})

        self.assertFalse(created)
        self.assertEqual(item, existing["data"])
        self.assertEqual(len(transport.requests), 1)

    def test_better_bibtex_keys_use_plugin_endpoint(self) -> None:
        transport = FakeTransport(
            [Response(200, {}, b'{"jsonrpc":"2.0","result":{"ABCD1234":"doePaper2026"},"id":1}')]
        )
        client = ZoteroClient(settings(), transport)

        result = client.better_bibtex_citation_keys(["ABCD1234"])

        self.assertEqual(result, {"ABCD1234": "doePaper2026"})
        self.assertEqual(transport.requests[0][1], "http://localhost:23119/better-bibtex/json-rpc")
        self.assertEqual(transport.requests[0][3]["method"], "item.citationkey")

    def test_better_bibtex_key_regeneration_uses_plugin_endpoint(self) -> None:
        transport = FakeTransport(
            [Response(200, {}, b'{"jsonrpc":"2.0","result":{"oldKey":"newKey"},"id":1}')]
        )
        client = ZoteroClient(settings(), transport)

        result = client.better_bibtex_regenerate_keys(["oldKey"])

        self.assertEqual(result, {"oldKey": "newKey"})
        self.assertEqual(transport.requests[0][3]["method"], "item.regenerate_key")

    def test_item_payload_preserves_zotero_names_and_version_extra(self) -> None:
        payload = zotero_item_payload(
            {
                "itemType": "preprint",
                "title": "A Paper",
                "creators": [{"role": "author", "given": "Ada", "family": "Wang"}],
                "year": 2026,
                "repository": "arXiv",
                "archiveID": "arXiv:2601.00001",
                "version": 3,
            }
        )

        self.assertEqual(payload["itemType"], "preprint")
        self.assertEqual(payload["creators"][0]["lastName"], "Wang")
        self.assertEqual(payload["archiveID"], "arXiv:2601.00001")
        self.assertEqual(payload["extra"], "version: 3")

    def test_reference_payload_uses_type_specific_fields_and_no_attachment(self) -> None:
        payload = zotero_item_payload(
            {
                "itemType": "conferencePaper",
                "title": "A Paper",
                "year": 2026,
                "containerTitle": "Proceedings",
                "pages": "1-9",
            }
        )

        self.assertEqual(payload["proceedingsTitle"], "Proceedings")
        self.assertEqual(payload["pages"], "1-9")
        self.assertNotIn("publicationTitle", payload)
        self.assertNotIn("linkMode", payload)

    def test_report_and_book_section_keep_identity_fields(self) -> None:
        report = zotero_item_payload({'itemType': 'report', 'title': 'Report', 'year': 1988,
                                     'institution': 'University', 'reportNumber': '88-26',
                                     'reportType': 'Technical report', 'pages': '1-30', 'extra': 'Source: verified'})
        self.assertEqual(report['institution'], 'University')
        self.assertEqual(report['reportNumber'], '88-26')
        self.assertEqual(report['reportType'], 'Technical report')
        self.assertEqual(report['pages'], '1-30')
        self.assertEqual(report['extra'], 'Source: verified')
        chapter = zotero_item_payload({'itemType': 'bookSection', 'title': 'Chapter',
                                      'bookTitle': 'Book', 'publisher': 'MIT Press', 'year': 1986,
                                      'pages': '77-109', 'creators': [{'role':'editor','family':'Smith'}]})
        self.assertEqual(chapter['bookTitle'], 'Book')
        self.assertEqual(chapter['pages'], '77-109')
        self.assertEqual(chapter['creators'][0]['creatorType'], 'editor')

    def test_create_item_can_file_new_reference_in_collection(self) -> None:
        transport = FakeTransport(
            [
                Response(200, {"zotero-server-id": "server"}, b"{}"),
                Response(200, {}, b'{"successful":{"0":{"data":{"key":"ITEM0001"}}}}'),
            ]
        )
        client = ZoteroClient(settings(), transport)

        created = client.create_item(
            {"itemType": "journalArticle", "title": "A Paper"},
            collection_keys=["COLL0001"],
        )

        self.assertEqual(created["key"], "ITEM0001")
        self.assertEqual(transport.requests[1][3][0]["collections"], ["COLL0001"])

    def test_ensure_top_collection_creates_only_when_missing(self) -> None:
        transport = FakeTransport(
            [
                Response(200, {}, b"[]"),
                Response(200, {"zotero-server-id": "server"}, b"{}"),
                Response(200, {}, b'{"successful":{"0":{"data":{"key":"COLL0001","name":"References"}}}}'),
            ]
        )
        client = ZoteroClient(settings(), transport)

        collection, created = client.ensure_top_collection("References")

        self.assertTrue(created)
        self.assertEqual(collection["key"], "COLL0001")
        self.assertEqual(transport.requests[2][3][0]["name"], "References")

    def test_add_item_to_collection_preserves_existing_memberships(self) -> None:
        transport = FakeTransport(
            [
                Response(200, {}, b'{"data":{"key":"ITEM0001","version":7,"collections":["OLD00001"]}}'),
                Response(200, {"zotero-server-id": "server"}, b"{}"),
                Response(204, {}, b""),
            ]
        )
        client = ZoteroClient(settings(), transport)

        changed = client.add_item_to_collection("ITEM0001", "COLL0001")

        self.assertTrue(changed)
        self.assertEqual(
            transport.requests[2][3],
            {"version": 7, "collections": ["OLD00001", "COLL0001"]},
        )

    def test_identity_prefers_doi_then_archive_then_exact_title(self) -> None:
        self.assertTrue(exact_identity_match({"DOI": "10.1/X"}, {"doi": "10.1/x"}))
        self.assertTrue(exact_identity_match({"archiveID": "arXiv:1"}, {"archive-id": "arxiv:1"}))
        self.assertTrue(exact_identity_match({"title": "A Paper"}, {"title": " a paper "}))
        self.assertFalse(exact_identity_match({"title": "A Paper", "date": "2025"}, {"title": "A Paper", "year": 2026}))
        self.assertFalse(
            exact_identity_match(
                {"title": "A Paper", "creators": [{"creatorType": "author", "lastName": "Doe"}]},
                {"title": "A Paper", "creators": [{"role": "author", "family": "Roe"}]},
            )
        )

    def test_identity_normalizes_isbn_punctuation(self) -> None:
        self.assertTrue(
            exact_identity_match(
                {"ISBN": "978-0-262-12296-2", "title": "The Soar Cognitive Architecture"},
                {"ISBN": "9780262122962", "title": "The Soar Cognitive Architecture"},
            )
        )

    def test_bibliographic_identity_deduplicates_equivalent_isbn_forms(self) -> None:
        left = {"ISBN": "978-0-262-12296-2", "title": "The Soar Cognitive Architecture"}
        right = {"ISBN": "9780262122962", "title": "The Soar Cognitive Architecture"}

        self.assertEqual(bibliographic_identity(left), bibliographic_identity(right))

    def test_lookup_falls_back_from_missing_doi_to_existing_title(self) -> None:
        transport = FakeTransport(
            [
                Response(200, {}, b'[{"data":{"key":"ABCD1234","title":"A Paper","date":"2026"}}]'),
            ]
        )
        client = ZoteroClient(settings(), transport)

        matches = client.find_items({"DOI": "10.1/test", "title": "A Paper", "year": 2026})

        self.assertEqual([item["key"] for item in matches], ["ABCD1234"])
        self.assertEqual(len(transport.requests), 1)

    def test_snapshot_paginates_and_is_reused(self):
        page = [{"data": {"key": str(i), "title": f"Other {i}"}} for i in range(100)]
        final = [{"data": {"key": "FOUND", "title": "Wanted"}}]
        transport = FakeTransport([Response(200, {}, json.dumps(page).encode()), Response(200, {}, json.dumps(final).encode())])
        client = ZoteroClient(settings(), transport)
        self.assertEqual(client.find_items({"title": "Wanted"})[0]["key"], "FOUND")
        self.assertEqual(client.find_items({"title": "Other 0"})[0]["key"], "0")
        self.assertEqual(len(transport.requests), 2)
        self.assertIn("start=100", transport.requests[1][1])

    def test_real_formatting_differences_reuse_item(self):
        base = {"year": 2025, "creators": [{"family": "Yajima"}]}
        self.assertTrue(exact_identity_match({**base, "title": "Zero-Shot: SE(2)"}, {**base, "title": "Zero-shot: SE (2)"}))
        self.assertTrue(exact_identity_match({**base, "title": "Differential Evolution – A Simple Heuristic"},
                                            {**base, "title": "Differential evolution a simple heuristic"}))
        self.assertTrue(exact_identity_match({**base, "title": "<i>A paper</i>"}, {**base, "title": "A paper"}))
        self.assertNotEqual(title_key("C++ models"), title_key("C models"))

    def test_year_and_identifier_conflicts_require_review(self):
        item = {"key": "OLD", "title": "Adam", "year": 2014, "creators": [{"family": "Kingma"}]}
        transport = FakeTransport([Response(200, {}, json.dumps([item]).encode())])
        client = ZoteroClient(settings(), transport)
        incoming = {**item, "year": 2015}
        with self.assertRaises(IdentityReview) as caught:
            client.find_or_create_item(incoming)
        self.assertTrue(all(r[0] == "GET" for r in transport.requests))
        decision = {"incoming": caught.exception.review["incoming"], "separate": True, "reason": "Verified distinct version"}
        self.assertEqual(reviewed_lookup(client, incoming, decision), [])
        with self.assertRaisesRegex(ValueError, "stale"):
            reviewed_lookup(client, incoming, {**decision, "incoming": {**incoming, "year": 2030}})
        self.assertFalse(exact_identity_match({**item, "DOI": "10.1/a"}, {**item, "DOI": "10.1/b"}))

    def test_arxiv_url_and_archive_id_share_identity_but_versions_need_review(self):
        item = {"key": "OLD", "title": "A", "url": "https://arxiv.org/abs/2503.06026v1"}
        incoming = {"title": "B", "archiveID": "arXiv:2503.06026v2"}
        transport = FakeTransport([Response(200, {}, json.dumps([item]).encode())])
        client = ZoteroClient(settings(), transport)
        with self.assertRaises(IdentityReview):
            client.find_items(incoming)
        self.assertTrue(exact_identity_match(item, {"archiveID": "arXiv:2503.06026"}))

    def test_snapshot_sees_created_items(self):
        transport = FakeTransport([Response(200, {}, b'[]'), Response(200, {"zotero-server-id": "server"}, b'{}'),
                                   Response(200, {}, b'{"successful":{"0":{"data":{"key":"NEW","title":"A"}}}}')])
        client = ZoteroClient(settings(), transport)
        client.find_or_create_item({"title": "A", "itemType": "journalArticle"})
        self.assertEqual(client.find_or_create_item({"title": "A"})[0]["key"], "NEW")
        self.assertEqual(len(transport.requests), 3)

    def test_main_paper_review_writes_report_and_resumes_without_creation(self):
        from paper2md_cli import main_paper_item
        incoming = {"title": "Same", "year": 2025, "creators": [{"family": "Doe"}]}
        item = {**incoming, "key": "OLD", "year": 2024}
        transport = FakeTransport([Response(200, {}, json.dumps([item]).encode()),
                                   Response(200, {}, json.dumps(item).encode())])
        client = ZoteroClient(settings(), transport)
        with tempfile.TemporaryDirectory() as temp:
            job = Path(temp)
            with self.assertRaisesRegex(ValueError, "main-identity-review.json"):
                main_paper_item(client, incoming, job)
            report = json.loads((job / "main-identity-review.json").read_text())
            report["main"].update(reuse="OLD", reason="Verified same intended publication")
            self.assertEqual(main_paper_item(client, incoming, job, report)["key"], "OLD")
            self.assertTrue((job / "main-identity-decision.json").is_file())
        self.assertTrue(all(r[0] == "GET" for r in transport.requests))

    def test_reuse_decision_does_not_create_if_candidate_disappears(self):
        incoming = {"title": "Same"}
        client = ZoteroClient(settings(), FakeTransport([Response(200, {}, b'[]')]))
        decision = {"incoming": incoming, "reuse": "OLD", "reason": "Previously reviewed"}
        with self.assertRaisesRegex(ValueError, "candidates changed"):
            reviewed_lookup(client, incoming, decision)

    def test_linked_attachment_path_update_uses_object_version(self) -> None:
        transport = FakeTransport(
            [
                Response(200, {}, b'{"data":{"key":"ATTACH01","version":7,"itemType":"attachment","linkMode":"linked_file","path":"old"}}'),
                Response(200, {"zotero-server-id": "server"}, b"{}"),
                Response(204, {}, b""),
                Response(200, {}, b'{"data":{"key":"ATTACH01","version":8,"itemType":"attachment","linkMode":"linked_file","path":"new"}}'),
            ]
        )
        client = ZoteroClient(settings(), transport)

        updated = client.update_linked_attachment_path("ATTACH01", "new")

        self.assertEqual(updated["path"], "new")
        self.assertEqual(transport.requests[2][3], {"version": 7, "path": "new"})
        self.assertEqual(len(transport.requests[2][2]["Zotero-Write-Token"]), 32)


if __name__ == "__main__":
    unittest.main()
