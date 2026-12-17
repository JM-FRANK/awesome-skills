import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from paper2md_cli import finalize, merge_zotero_item, prepare, status, validate_job  # noqa: E402
from paper2md_config import (  # noqa: E402
    Paper2mdSettings,
    PathSettings,
    RuntimeSettings,
    ZoteroSettings,
)


class Paper2mdCliTests(unittest.TestCase):
    def settings(self, root: Path, translation_filename: str = "translation.md") -> Paper2mdSettings:
        vault = root / "vault"
        vault.mkdir()
        return Paper2mdSettings(
            source=root / "settings.toml",
            runtime=RuntimeSettings("native"),
            paths=PathSettings(
                vault,
                "10_Raw/papers",
                root / "work",
                root / "schema.json",
                "pandoc",
                translation_filename,
            ),
            zotero=ZoteroSettings(False, "local-http", "http://localhost:23119/api", 0, False, "paper2md", ""),
        )

    def finalization_job(self, root: Path, mode: str):
        settings = self.settings(root)
        settings = replace(settings, runtime=RuntimeSettings(mode),
                           zotero=replace(settings.zotero, enabled=True))
        pdf = root / "source.pdf"
        pdf.write_bytes(b"PDF")
        metadata = root / "metadata.json"
        metadata.write_text(json.dumps({"title": "World Models", "authors": ["Alice Smith"],
                                        "year": 2026, "itemType": "preprint"}))
        job = prepare(pdf, metadata, settings)
        (job / "bundle/paper.md").write_text("# World Models\n\n## Abstract\n\nBody.\n")
        (job / "citation-status.json").write_text('{"schema_version": 1, "citations": {}}\n')
        (job / "main-identity-decision.json").write_text('{"reuse": "MAIN1234"}\n')
        (job / "mineru-job.json").write_text('{"token": "must-not-be-archived"}\n')
        return settings, job

    def test_finalize_retains_work_without_archiving_and_repeat_does_not_write(self):
        for mode in ("native", "wsl-service"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                settings, job = self.finalization_job(Path(temp), mode)
                client = Mock()
                client.get_item.return_value = {"key": "MAIN1234"}
                with patch("paper2md_cli.ZoteroClient", return_value=client), \
                     patch("paper2md_cli.main_paper_item", return_value={"key": "MAIN1234"}), \
                     patch("paper2md_cli.generate_map"), patch("paper2md_cli.validate_bundle"), \
                     patch("paper2md_cli.validate_job"), \
                     patch("library.publish_bundle", return_value=r"D:\Vault\Paper"):
                    target = finalize(job, settings, agent_reviewed=True)
                self.assertTrue(job.exists())
                self.assertEqual(status(job)["phase"], "complete")
                self.assertFalse((settings.paths.work / "receipts").exists())
                self.assertTrue((job / "citation-status.json").exists())
                with patch("paper2md_cli.ZoteroClient") as factory:
                    self.assertEqual(finalize(job, settings, agent_reviewed=True), target)
                    factory.assert_not_called()

    def test_prepare_copies_pdf_to_resumable_work_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / "source.pdf"
            pdf.write_bytes(b"PDF")
            metadata = root / "metadata.json"
            metadata.write_text(
                json.dumps(
                    {
                        "title": "World Models",
                        "authors": ["Alice Smith"],
                        "year": 2026,
                        "itemType": "preprint",
                    }
                ),
                encoding="utf-8",
            )
            settings = self.settings(root, "translation_zh.md")

            job = prepare(pdf, metadata, settings)
            (job / "bundle" / "translation_zh.md").write_text("# World Models\n", encoding="utf-8")
            resumed = prepare(pdf, metadata, settings)

            self.assertEqual(job, resumed)
            self.assertEqual(job.name, "WorldModelssmith2026")
            self.assertEqual((job / "bundle" / "paper.pdf").read_bytes(), b"PDF")
            self.assertTrue((job / "bundle" / "translation_zh.md").is_file())
            self.assertEqual(status(job)["phase"], "prepared")

    def test_prepare_uses_input_copy_and_detects_same_size_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = self.settings(root)
            pdf = root/'source.pdf'
            pdf.write_bytes(b'PDF')
            metadata = root/'metadata.json'
            metadata.write_text(json.dumps({'title':'World Models','authors':['Alice Smith'],'year':2026}))
            job = prepare(pdf, metadata, settings)
            self.assertNotIn('source_sha256', status(job))
            pdf.write_bytes(b'NEW')
            with self.assertRaisesRegex(ValueError, 'different input'):
                prepare(pdf, metadata, settings)

    def test_zotero_object_revision_never_overwrites_paper_version(self) -> None:
        merged = merge_zotero_item(
            {"title": "A Paper", "version": 11},
            {"key": "ABCD1234", "version": 28, "citationKey": "smithPaper2026"},
        )

        self.assertEqual(merged["version"], 11)
        self.assertEqual(merged["indexedKey"], "ABCD1234")

    def test_prepare_rejects_existing_destination_without_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / "source.pdf"
            pdf.write_bytes(b"PDF")
            metadata = root / "metadata.json"
            metadata.write_text(
                json.dumps({"title": "World Models", "authors": ["Alice Smith"], "year": 2026}),
                encoding="utf-8",
            )
            settings = self.settings(root)
            (settings.paths.work / "WorldModelssmith2026").mkdir(parents=True)

            with self.assertRaisesRegex(ValueError, "without resumable state"):
                prepare(pdf, metadata, settings)

    def test_adopt_existing_copies_bundle_and_records_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = self.settings(root)
            target = settings.paths.papers_directory / "WorldModelssmith2026"
            target.mkdir(parents=True)
            pdf = target / "paper.pdf"
            pdf.write_bytes(b"PDF")
            (target / "source.tar.gz").write_bytes(b"source")
            metadata = root / "metadata.json"
            metadata.write_text(
                json.dumps({"title": "World Models", "authors": ["Alice Smith"], "year": 2026}),
                encoding="utf-8",
            )

            job = prepare(pdf, metadata, settings, adopt_existing=True)

            self.assertTrue((job / "bundle" / "source.tar.gz").is_file())
            self.assertTrue(status(job)["adopt_existing"])

    def test_adopt_existing_replaces_only_after_validation_and_drops_source_archive(self) -> None:
        from tests.test_validate_paper import write_one_page_pdf

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = self.settings(root)
            settings.source.write_text(
                "[paths]\n"
                f'schema = "{ROOT / "references" / "paper-map.schema.json"}"\n',
                encoding="utf-8",
            )
            target = settings.paths.papers_directory / "WorldModelssmith2026"
            target.mkdir(parents=True)
            original_directory_inode = target.stat().st_ino
            (target / "attachments").mkdir()
            original_attachments_inode = (target / "attachments").stat().st_ino
            (target / "attachments" / "old.png").write_bytes(b"old")
            write_one_page_pdf(target / "paper.pdf")
            (target / "source.tar.gz").write_bytes(b"source")
            metadata = root / "metadata.json"
            metadata.write_text(
                json.dumps(
                    {"title": "World Models", "authors": ["Alice Smith"], "year": 2026, "itemType": "preprint"}
                ),
                encoding="utf-8",
            )
            job = prepare(target / "paper.pdf", metadata, settings, adopt_existing=True)
            (job / "bundle" / "attachments" / "old.png").unlink()
            (job / "bundle" / "attachments" / "new.png").write_bytes(b"new")
            (job / "bundle" / "paper.md").write_text(
                "# World Models\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n",
                encoding="utf-8",
            )
            from paper2md_cli import remove_path

            with patch("paper2md_cli.remove_path", wraps=remove_path) as remove_mock:
                published = finalize(job, settings, agent_reviewed=True)

            self.assertEqual(published, target)
            self.assertNotIn(
                target / "attachments",
                [call.args[0] for call in remove_mock.call_args_list],
            )
            self.assertEqual(target.stat().st_ino, original_directory_inode)
            self.assertEqual((target / "attachments").stat().st_ino, original_attachments_inode)
            self.assertEqual(
                sorted(path.name for path in (target / "attachments").iterdir()),
                ["new.png"],
            )
            self.assertTrue((target / "paper.md").is_file())
            self.assertFalse((target / "source.tar.gz").exists())
            self.assertFalse((settings.paths.papers_directory / ".WorldModelssmith2026.paper2md-backup").exists())

    def test_finalize_blocks_unresolved_citations_before_any_publication(self) -> None:
        from tests.test_validate_paper import write_one_page_pdf
        from citation_status import record_citation_status
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = self.settings(root)
            pdf = root / 'source.pdf'
            write_one_page_pdf(pdf)
            metadata = root / 'metadata.json'
            metadata.write_text(json.dumps({'title': 'World Models', 'authors': ['Alice Smith'], 'year': 2026}))
            job = prepare(pdf, metadata, settings)
            paper = job / 'bundle/paper.md'
            paper.write_text('# World Models\n\n## Abstract\n\nSee [@ref024].\n\n## References\n\n1. Doe. A paper. 2024.\n')
            with patch('paper2md_cli.main_paper_item') as main_item:
                with self.assertRaisesRegex(ValueError, 'missing citation-status'):
                    finalize(job, settings, agent_reviewed=True)
                record_citation_status(paper, {'ref024': 'source'}, {'keys': {}, 'unresolved': {'source': 'C'}})
                with self.assertRaisesRegex(ValueError, 'unresolved provisional'):
                    finalize(job, settings, agent_reviewed=True)
                main_item.assert_not_called()
            self.assertTrue(job.exists())
            self.assertFalse((settings.paths.papers_directory / 'WorldModelssmith2026').exists())

    def test_finalize_requires_agent_review_then_validates_and_publishes(self) -> None:
        from tests.test_validate_paper import write_one_page_pdf

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / "source.pdf"
            write_one_page_pdf(pdf)
            metadata = root / "metadata.json"
            metadata.write_text(
                json.dumps(
                    {
                        "title": "World Models",
                        "authors": ["Alice Smith"],
                        "year": 2026,
                        "itemType": "preprint",
                    }
                ),
                encoding="utf-8",
            )
            settings = self.settings(root, "translation_zh.md")
            settings.source.write_text(
                "[paths]\n"
                f'schema = "{ROOT / "references" / "paper-map.schema.json"}"\n',
                encoding="utf-8",
            )
            job = prepare(pdf, metadata, settings)
            (job / "bundle" / "paper.md").write_text(
                "# World Models\n\n**Keywords:** models\n\n## Abstract\n\nBody.\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "malformed numbered References"):
                validate_job(job, settings)
            with (job / "bundle" / "paper.md").open("a", encoding="utf-8") as paper:
                paper.write("\n## References\n\n1. Reference.\n")
            with redirect_stderr(StringIO()) as warnings:
                self.assertEqual(validate_job(job, settings), job / "bundle")
            self.assertIn("WARNING: Unexpected paper.md opening", warnings.getvalue())
            (job / "bundle" / "paper.md").write_text(
                "# World Models\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n",
                encoding="utf-8",
            )
            self.assertEqual(validate_job(job, settings), job / "bundle")
            self.assertTrue(job.exists())
            self.assertFalse((settings.paths.papers_directory / "WorldModelssmith2026").exists())
            (job / "bundle" / "translation_zh.md").write_text(
                "# World Models\n\n## Abstract\n\n正文。\n\n## References\n\n1. Reference.\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "agent-reviewed"):
                finalize(job, settings, agent_reviewed=False)

            target = finalize(job, settings, agent_reviewed=True)

            self.assertTrue((target / "_paper-index.md").is_file())
            self.assertTrue((target / "paper-map.json").is_file())
            self.assertTrue((target / "translation_zh.md").is_file())
            self.assertIn(
                "/translation_zh.md|Translation.md]]",
                (target / "_paper-index.md").read_text(encoding="utf-8"),
            )
            self.assertTrue(job.exists())


if __name__ == "__main__":
    unittest.main()
