import io
import json
from dataclasses import replace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from zotero_client import inspect_paper, main
from zotero_identity import IdentityReview
from paper2md_config import BridgeSettings, RuntimeSettings
from tests import test_paper2md_cli as cli_tests


class ZoteroInspectTests(unittest.TestCase):
    def test_native_query_reports_records_without_confusing_metadata_and_library_files(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = cli_tests.Paper2mdCliTests().settings(Path(temp))
            settings = replace(settings, runtime=RuntimeSettings("wsl-service"),
                               bridge=BridgeSettings(windows_vault_root=r"D:\Vault"))
            client = Mock()
            client.find_items.return_value = [{"key": "ABCD1234", "title": "Paper"}]
            cases = [([], "metadata_only"),
                     ([{"itemType": "attachment", "linkMode": "imported_file", "path": "storage:paper.pdf"}], "attachments_only"),
                     ([{"itemType": "attachment", "linkMode": "linked_file", "path": r"D:\Vault-other\10_Raw\papers\Paper\paper.pdf"}], "attachments_only"),
                     ([{"itemType": "attachment", "linkMode": "linked_file", "path": r"d:\vault\10_raw\papers\Paper\paper.pdf"}], "library_pdf_linked")]
            for children, expected in cases:
                with self.subTest(expected=expected, children=children):
                    client._read.return_value = children
                    result = inspect_paper(client, settings, metadata={"title": "Paper"})
                    self.assertEqual(result["status"], expected)
                    self.assertFalse(result["files_verified"])
            client.find_items.assert_called_with({"title": "Paper"})

    def test_not_found_and_ambiguous_identity_are_normal_results(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = cli_tests.Paper2mdCliTests().settings(Path(temp))
            client = Mock()
            client.find_items.return_value = []
            self.assertEqual(inspect_paper(client, settings, metadata={"DOI": "10.1/test"})["status"], "not_found")
            client.find_items.side_effect = IdentityReview({"title": "Paper"}, [{"key": "ABCD1234"}])
            client._read.return_value = []
            self.assertEqual(inspect_paper(client, settings, metadata={"title": "Paper"})["status"], "identity_review")

    def test_child_pagination_and_key_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            settings = cli_tests.Paper2mdCliTests().settings(Path(temp))
            client = Mock()
            client.get_item.return_value = {"key": "ABCD1234"}
            client._read.side_effect = [[{"itemType": "note"}] * 100, [{"itemType": "attachment", "path": "storage:a.pdf"}]]
            self.assertEqual(inspect_paper(client, settings, item_key="ABCD1234")["status"], "attachments_only")
            self.assertIn("start=100", client._read.call_args.args[0])
            with self.assertRaises(ValueError):
                inspect_paper(client, settings, item_key="../bad")

    def test_cli_errors_are_concise_and_not_found_is_json_success(self):
        settings = Mock()
        settings.zotero.enabled = True
        client = Mock()
        client.find_items.return_value = []
        settings.runtime.mode = "native"
        settings.paths.vault_root = Path("/vault")
        settings.paths.papers_vault_path = "papers"
        with patch("zotero_client.load_settings", return_value=settings), \
             patch("zotero_client.ZoteroClient", return_value=client), \
             patch.object(sys, "argv", ["zotero_client.py", "inspect", "--title", "Missing"]):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(), 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "not_found")
            client.find_items.side_effect = RuntimeError("Zotero connection failed")
            error = io.StringIO()
            with redirect_stderr(error), self.assertRaises(SystemExit) as exited:
                main()
            self.assertEqual(exited.exception.code, 2)
            self.assertIn("Zotero connection failed", error.getvalue())
            self.assertNotIn("Traceback", error.getvalue())
