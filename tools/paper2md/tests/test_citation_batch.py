import base64
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from citation_batch import clean_metadata, ReceiptTransport, resolve_batch, UncertainWrite
from citation_syntax import invalid_key_line
from paper2md_config import ZoteroSettings
from zotero_local import Response
from zotero_identity import IdentityReview
import sync_zotero_citations


def entry(identity, title=None):
    return {"id": identity, "metadata": {"title": title or identity, "itemType": "journalArticle",
            "year": 2025, "creators": [{"role": "author", "family": "Doe", "given": "Ada"}]}}


class Library:
    def __init__(self):
        self.settings = ZoteroSettings(True, "local-http", "http://127.0.0.1:23119/api", 0, True,
                                       "paper2md", "test", metadata_mode="bib")
        self.transport = None
        self.items = {}
        self.created = 0
        self.fail_on = None

    def find_items(self, metadata):
        if self.fail_on and metadata.get("title") == self.fail_on:
            raise ValueError("temporary test failure")
        return [item for item in self.items.values() if item["title"] == metadata.get("title")]

    def get_item(self, key):
        return self.items[key]

    def ensure_top_collection(self, name):
        return {"key": "REFERENC"}, False

    def create_item(self, metadata, *, collection_keys):
        self.created += 1
        key = f"ITEM{self.created:04}"
        self.items[key] = {**metadata, "key": key, "collections": collection_keys}
        return self.items[key]

    def better_bibtex_citation_keys(self, keys):
        return {key: "cite" + key for key in keys}


class BatchTests(unittest.TestCase):
    def test_checkpoint_compares_inputs_and_rejects_changed_bibliography(self):
        from copy import deepcopy
        library = Library()
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'state.json'
            entries = [entry('a')]
            resolve_batch(entries, library, apply=True, state_path=state)
            saved = json.loads(state.read_text())
            self.assertIn('inputs', saved)
            self.assertNotIn('fingerprint', saved)
            changed = deepcopy(entries)
            changed[0]['metadata']['title'] = 'Different'
            with self.assertRaisesRegex(ValueError, 'another bibliography'):
                resolve_batch(changed, library, apply=True, state_path=state)
            self.assertEqual(library.created, 1)

    def test_reviewed_separate_record_does_not_enrich_into_another_version(self):
        from dataclasses import replace
        library = Library()
        library.settings = replace(library.settings, metadata_mode="hybrid")
        incoming = entry("a", "Same title")
        library.find_items = lambda metadata: (_ for _ in ()).throw(IdentityReview(metadata, [{"key": "OLD"}]))
        decision = {"a": {"incoming": incoming["metadata"], "separate": True,
                          "reason": "Verified distinct publication version"}}
        with patch("citation_batch.enrich_metadata") as registry:
            result = resolve_batch([incoming], library, apply=True, identity_decisions=decision, enrich=registry)
        registry.assert_not_called()
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["unresolved"], {})

    def test_identity_review_does_not_block_other_citations_and_resumes(self):
        library = Library()
        existing = {**entry("old")["metadata"], "key": "OLD", "year": 2024}
        library.items["OLD"] = existing
        incoming = entry("a", "Needs review")
        original = library.find_items
        def lookup(metadata):
            if metadata.get("title") == "Needs review":
                raise IdentityReview(metadata, [existing])
            return original(metadata)
        library.find_items = lookup
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "state.json"
            result = resolve_batch([incoming, entry("b", "Other")], library, apply=True, state_path=state)
            self.assertEqual(result["unresolved"], {"a": "identity-review"})
            self.assertEqual(library.created, 1)
            decision = {"a": {"incoming": incoming["metadata"], "reuse": "OLD", "reason": "Verified same publication"}}
            resumed = resolve_batch([incoming, entry("b", "Other")], library, apply=True, state_path=state,
                                    identity_decisions=decision)
            self.assertEqual(resumed["unresolved"], {})
            self.assertEqual(resumed["items"]["a"], "OLD")
            self.assertEqual(library.created, 1)

    def test_pdf_review_is_not_sent_to_registry_or_created(self):
        library = Library()
        candidate = {**entry("1"), "resolution": "pdf", "parse_level": "A"}
        library.find_items = lambda metadata: (_ for _ in ()).throw(IdentityReview(metadata, [{"key": "OLD"}]))
        with patch("citation_batch.crossref_search") as registry:
            result = resolve_batch([candidate], library, apply=True)
        registry.assert_not_called()
        self.assertEqual(result["unresolved"], {"1": "identity-review"})
        self.assertEqual(library.created, 0)

    def test_personal_markers_and_container_isbn_do_not_corrupt_identity(self):
        source = {"itemType": "conferencePaper", "ISBN": "123", "title": "Paper",
                  "creators": [{"family": "Zhu*", "given": "Guangxiang"}, {"literal": "Lab*"}]}
        cleaned = clean_metadata(source)
        self.assertEqual(cleaned["creators"][0]["family"], "Zhu")
        self.assertEqual(cleaned["creators"][1]["literal"], "Lab*")
        self.assertNotIn("ISBN", cleaned)
        self.assertEqual(source["creators"][0]["family"], "Zhu*")
        self.assertEqual(clean_metadata({**source, "itemType": "book"})["ISBN"], "123")

    def test_checkpoint_resumes_without_recreating_finished_items(self):
        with tempfile.TemporaryDirectory() as temp:
            library = Library()
            entries = [entry("first"), entry("second")]
            library.fail_on = "second"
            state = Path(temp) / "state.json"
            with self.assertRaises(ValueError):
                resolve_batch(entries, library, apply=True, state_path=state)
            self.assertEqual(library.created, 1)
            library.fail_on = None
            result = resolve_batch(entries, library, apply=True, state_path=state)
            self.assertEqual(library.created, 2)
            self.assertEqual(len(result["keys"]), 2)
            self.assertEqual(result["created"], 2)

    def test_duplicate_identities_reuse_one_item_and_no_citation_attachments(self):
        library = Library()
        result = resolve_batch([entry("alias1", "Same Paper"), entry("alias2", "Same Paper")], library, apply=True)
        self.assertEqual(library.created, 1)
        self.assertEqual(result["keys"]["alias1"], result["keys"]["alias2"])
        self.assertFalse(any(item.get("itemType") == "attachment" for item in library.items.values()))

    def test_invalid_bbt_key_is_rejected_before_markdown_write(self):
        library = Library()
        with patch.object(library, "better_bibtex_citation_keys", return_value={"ITEM0001": "zhu*Invalid2020"}):
            with self.assertRaisesRegex(ValueError, "non-Pandoc"):
                resolve_batch([entry("one")], library, apply=True)

    def test_pdf_unresolved_reference_is_not_created_from_bibliography(self):
        library = Library()
        candidate = {**entry("1"), "resolution": "pdf", "parse_level": "B"}
        with patch("citation_batch.crossref_search", return_value=None):
            result = resolve_batch([candidate], library, apply=True)
        self.assertEqual(result["unresolved"], {"1": "C"})
        self.assertEqual(library.created, 0)

    def test_dry_run_never_creates_items(self):
        library = Library()
        result = resolve_batch([entry("one")], library, apply=False)
        self.assertEqual(result["unresolved"], {"one": "missing-dry-run"})
        self.assertEqual(library.created, 0)

    def test_lost_write_stops_replay_even_if_server_id_changes(self):
        class Transport:
            def __init__(self): self.calls = 0
            def request(self, *args, **kwargs):
                self.calls += 1
                raise urllib.error.URLError("lost response")
        raw = Transport()
        state = {}
        receipt = ReceiptTransport(raw, state, lambda: None)
        with self.assertRaises(urllib.error.URLError):
            receipt.request("POST", "http://127.0.0.1:23119/api/items", headers={"Zotero-Server-ID": "old"}, payload={"title": "Paper"})
        with self.assertRaises(UncertainWrite):
            receipt.request("POST", "http://127.0.0.1:23119/api/items", headers={"Zotero-Server-ID": "new"}, payload={"title": "Paper"})
        self.assertEqual(raw.calls, 1)

    def test_successful_write_receipt_survives_next_checkpoint_failure(self):
        class Transport:
            def __init__(self): self.calls = 0
            def request(self, *args, **kwargs):
                self.calls += 1
                return Response(200, {}, b'{"ok":true}')
        raw = Transport()
        state = {}
        receipt = ReceiptTransport(raw, state, lambda: None)
        first = receipt.request("POST", "http://127.0.0.1:23119/api/items", payload={"title": "Paper"})
        resumed = ReceiptTransport(raw, state, lambda: None).request("POST", "http://127.0.0.1:23119/api/items", payload={"title": "Paper"})
        self.assertEqual(first.body, resumed.body)
        self.assertEqual(raw.calls, 1)

    def test_inspection_does_not_authorize_a_later_lost_write_in_the_same_attempt(self):
        class Transport:
            def __init__(self): self.calls, self.fail = 0, True
            def request(self, *args, **kwargs):
                self.calls += 1
                if self.fail: raise urllib.error.URLError("lost response")
                return Response(200, {}, b"{}")
        raw, state = Transport(), {}
        receipt = ReceiptTransport(raw, state, lambda: None)
        with self.assertRaises(urllib.error.URLError):
            receipt.request("POST", "http://127.0.0.1:23119/api/items", payload={"title": "A"})
        raw.fail = False
        retry = ReceiptTransport(raw, state, lambda: None, inspected_attempt=1)
        retry.request("POST", "http://127.0.0.1:23119/api/items", payload={"title": "A"})
        raw.fail = True
        with self.assertRaises(urllib.error.URLError):
            retry.request("POST", "http://127.0.0.1:23119/api/items", payload={"title": "B"})
        raw.fail = False
        with self.assertRaises(UncertainWrite):
            ReceiptTransport(raw, state, lambda: None, inspected_attempt=1).request(
                "POST", "http://127.0.0.1:23119/api/items", payload={"title": "B"})
        self.assertEqual(raw.calls, 3)
        ReceiptTransport(raw, state, lambda: None, inspected_attempt=2).request(
            "POST", "http://127.0.0.1:23119/api/items", payload={"title": "B"})
        self.assertEqual(raw.calls, 4)

    def test_identifier_only_pdf_reference_reaches_enrichment_and_creation(self):
        library = Library()
        candidate = {"id": "1", "metadata": {"DOI": "10.1234/test", "itemType": "journalArticle"},
                     "resolution": "pdf", "parse_level": "A"}
        result = resolve_batch([candidate], library, apply=True,
                               enrich=lambda metadata: ({**entry("Paper")["metadata"], **metadata}, "crossref"))
        self.assertEqual(len(result["keys"]), 1)
        self.assertEqual(library.created, 1)

    def test_native_empty_and_missing_dry_runs_persist_valid_state(self):
        from types import SimpleNamespace
        from citation_batch import resolve_entries
        library = Library()
        settings = SimpleNamespace(runtime=SimpleNamespace(mode="native"), zotero=library.settings)
        with tempfile.TemporaryDirectory() as temp:
            for i, entries in enumerate(([], [entry("missing")])):
                state = Path(temp) / f"state{i}.json"
                with patch("citation_batch.ZoteroClient", return_value=library):
                    result = resolve_entries(settings, entries, apply=False, state_path=state)
                self.assertTrue(state.is_file())
                self.assertEqual(json.loads(state.read_text())["result"], result)

    def test_input_order_does_not_invalidate_checkpoint_and_native_inspection_advances_attempt(self):
        from types import SimpleNamespace
        from citation_batch import resolve_entries
        library = Library()
        settings = SimpleNamespace(runtime=SimpleNamespace(mode="native"), zotero=library.settings)
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "state.json"
            with patch("citation_batch.ZoteroClient", return_value=library):
                first = resolve_entries(settings, [entry("b"), entry("a")], apply=True, state_path=state)
                second = resolve_entries(settings, [entry("a"), entry("b")], apply=True, state_path=state)
                self.assertEqual(first["keys"], second["keys"])
                self.assertEqual(library.created, 2)
                resolve_entries(settings, [entry("a"), entry("b")], apply=True, state_path=state, after_inspection=True)
                self.assertEqual(json.loads(state.read_text())["inspection_attempt"], 1)
                resolve_entries(settings, [entry("new")], apply=True, state_path=state)
                self.assertEqual(library.created, 3)

    def test_longer_fence_retains_literal_shorter_fences(self):
        from sync_zotero_citations import replace_body_keys
        literal = "````text\n```\n[@old*literal]\n[@old]\n````\nText [@old].\n\n## References\n\n1. Ref.\n"
        self.assertIsNone(invalid_key_line(literal))
        with tempfile.TemporaryDirectory() as temp:
            paper = Path(temp) / "paper.md"
            paper.write_text(literal)
            replace_body_keys(paper, {"old": "new"})
            self.assertEqual(paper.read_text(), literal.replace("Text [@old]", "Text [@new]"))

    def test_invalid_key_guard_skips_verbatim_and_reference_text(self):
        self.assertEqual(invalid_key_line("Text [@zhu*Invalid2020]."), 1)
        self.assertIsNone(invalid_key_line("```text\n[@literal*]\n```\nText `[@code*]` [@validKey]."))
        self.assertIsNone(invalid_key_line("## References\n1. Literal [@source*]", (0, 2)))

    def test_structured_mapping_failure_happens_before_any_zotero_access(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper = root / "paper.md"
            paper.write_text('Text [@wrongA; @wrongB].\n\n## References\n\n1. "First paper".\n2. "Second paper".\n')
            bib = root / "bib.json"
            bib.write_text(json.dumps([{"id": "one", "title": "First paper"}, {"id": "two", "title": "Second paper"}]))
            with patch.object(sys, "argv", ["sync", str(paper), str(bib), "--apply"]), patch.object(sync_zotero_citations, "load_settings") as settings:
                with self.assertRaisesRegex(ValueError, "cannot match"):
                    sync_zotero_citations.main()
                settings.assert_not_called()

    def test_colliding_short_titles_fail_preflight_but_exact_source_id_wins(self):
        from sync_zotero_citations import associate_keys
        items = [{"id": source, "title": title, "author": [{"family": "Doe"}],
                  "issued": {"date-parts": [[2025]]}}
                 for source, title in (("one", "Shared title prefix Alpha"), ("two", "Shared title prefix Beta"))]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            associate_keys({"doeSharedTitlePrefix2025"}, items, {})
        items[0]["id"] = "doeSharedTitlePrefix2025"
        self.assertEqual(associate_keys({"doeSharedTitlePrefix2025"}, items, {})["doeSharedTitlePrefix2025"], items[0])

    def test_citation_rewrite_preserves_verbatim_reference_text_and_crlf(self):
        from sync_zotero_citations import replace_body_keys
        with tempfile.TemporaryDirectory() as temp:
            paper = Path(temp) / "paper.md"
            original = b'Text [@old].\r\n\r\n```text\r\n[@old]\r\n```\r\n`[@old]`\r\n\r\n## References\r\n\r\n1. Literal @old.\r\n\r\n'
            paper.write_bytes(original)
            self.assertEqual(replace_body_keys(paper, {"old": "new"}), 1)
            self.assertEqual(paper.read_bytes(), original.replace(b'Text [@old]', b'Text [@new]'))


if __name__ == "__main__":
    unittest.main()
