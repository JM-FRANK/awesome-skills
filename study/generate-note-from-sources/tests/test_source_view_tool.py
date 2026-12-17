from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock


sys.dont_write_bytecode = True
SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import source_view_tool


class SourceViewToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name)
        self.subject = self.repo / "SUBJECT"
        self.subject.mkdir()
        self.bin = self.repo / "bin"
        self.bin.mkdir()
        self.path_patch = mock.patch.dict(
            os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"}
        )
        self.path_patch.start()

    def tearDown(self) -> None:
        self.path_patch.stop()
        self.temporary.cleanup()

    def executable(self, name: str, body: str) -> Path:
        path = self.bin / name
        path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def prepare(self, source: Path, source_id: str = "source-01", dpi: int = 200) -> tuple[Path, dict]:
        output = self.subject / f"view-{source_id}"
        args = argparse.Namespace(
            repo_root=str(self.repo),
            source=source.relative_to(self.repo).as_posix(),
            source_id=source_id,
            output_dir=str(output),
            pdf_dpi=dpi,
        )
        source_view_tool.prepare_file_command(args)
        return output, json.loads((output / "view.json").read_text(encoding="utf-8"))

    def make_docx(self, name: str, document_xml: str, relationships: str = "<Relationships />") -> Path:
        path = self.subject / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", document_xml)
            archive.writestr("word/_rels/document.xml.rels", relationships)
        return path

    def install_fake_office(self) -> None:
        self.executable(
            "libreoffice",
            """
import sys
from pathlib import Path
target = sys.argv[sys.argv.index('--convert-to') + 1]
outdir = Path(sys.argv[sys.argv.index('--outdir') + 1])
source = Path(sys.argv[-1])
outdir.mkdir(parents=True, exist_ok=True)
if target.startswith('html'):
    (outdir / f'{source.stem}.html').write_text(
        '<html><body><h1>Guide</h1><p>Complete structured document content.</p>'
        '<ul><li><p><b>00:00 </b><b>Title</b></p></li></ul></body></html>',
        encoding='utf-8',
    )
elif target == 'pdf':
    (outdir / f'{source.stem}.pdf').write_bytes(b'%PDF-fake')
else:
    raise SystemExit(2)
""",
        )

    def install_fake_pdf_tools(self, text: str, pages: int = 2) -> None:
        self.executable("pdfinfo", f"print('Pages: {pages}')\n")
        self.executable(
            "pdftotext",
            """
import os
import sys
from pathlib import Path
Path(sys.argv[-1]).write_text(os.environ.get('FAKE_PDF_TEXT', ''), encoding='utf-8')
""",
        )
        self.executable(
            "pdftoppm",
            """
import os
import sys
from pathlib import Path
prefix = Path(sys.argv[-1])
for number in range(1, int(os.environ.get('FAKE_PDF_PAGES', '2')) + 1):
    prefix.with_name(f'{prefix.name}-{number}.jpg').write_bytes(b'jpeg-data')
""",
        )
        os.environ["FAKE_PDF_TEXT"] = text
        os.environ["FAKE_PDF_PAGES"] = str(pages)

    def test_srt_is_passed_through_without_converted_content(self) -> None:
        source = self.subject / "lecture.srt"
        source.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

        output, view = self.prepare(source)

        self.assertEqual(view["mode"], "original")
        self.assertEqual(view["diagnostics"], {"conversion": "not_applied"})
        self.assertEqual(view["representations"][0]["path"], "SUBJECT/lecture.srt")
        self.assertEqual({path.name for path in output.iterdir()}, {"view.json"})

    def test_text_pdf_produces_one_full_page_marked_markdown_view(self) -> None:
        source = self.subject / "typed.pdf"
        source.write_bytes(b"%PDF-fake")
        page = "This is extractable typed PDF text with enough characters for the deterministic gate."
        self.install_fake_pdf_tools(f"{page}\f{page}\f")

        output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["mode"], "text")
        self.assertFalse((output / "pages").exists())
        markdown = (output / "text.md").read_text(encoding="utf-8")
        self.assertIn("source-page: 1", markdown)
        self.assertIn("source-page: 2", markdown)

    def test_pdf_without_meaningful_text_uses_all_page_images(self) -> None:
        source = self.subject / "board.pdf"
        source.write_bytes(b"%PDF-fake")
        self.install_fake_pdf_tools("\f\f", pages=2)

        _output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["mode"], "visual")
        representation = view["representations"][0]
        self.assertEqual(representation["kind"], "page_images")
        self.assertEqual(len(representation["paths"]), 2)
        self.assertTrue(all(path.endswith(".jpg") for path in representation["paths"]))

    def test_partly_extractable_pdf_keeps_full_text_and_all_page_images(self) -> None:
        source = self.subject / "mixed.pdf"
        source.write_bytes(b"%PDF-fake")
        page = (
            "This typed page has enough extractable text for the deterministic representation gate. "
            "It remains a complete page inside the whole-document view."
        )
        self.install_fake_pdf_tools(f"{page}\f\f", pages=2)

        output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["mode"], "hybrid")
        self.assertEqual(
            {representation["kind"] for representation in view["representations"]},
            {"markdown", "page_images"},
        )
        self.assertEqual(len(list((output / "pages").glob("*.jpg"))), 2)

    def test_simple_docx_uses_structured_markdown_without_page_rendering(self) -> None:
        self.install_fake_office()
        source = self.make_docx(
            "guide.docx",
            '<w:document xmlns:w="w"><w:body><w:p><w:r><w:t>Guide</w:t></w:r></w:p></w:body></w:document>',
        )

        output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["mode"], "text")
        self.assertFalse((output / "pages").exists())
        markdown = (output / "content.md").read_text(encoding="utf-8")
        self.assertIn("# Guide", markdown)
        self.assertIn("- **00:00 Title**", markdown)
        self.assertNotIn("-\n\n", markdown)

    def test_legacy_doc_uses_same_structured_office_path(self) -> None:
        self.install_fake_office()
        source = self.subject / "guide.doc"
        source.write_bytes(b"legacy-word-document")

        output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["mode"], "text")
        self.assertTrue(view["diagnostics"]["legacy_doc"])
        self.assertTrue((output / "content.md").is_file())

    def test_complex_docx_adds_whole_document_page_images(self) -> None:
        self.install_fake_office()
        self.install_fake_pdf_tools("", pages=2)
        source = self.make_docx(
            "layout.docx",
            '<w:document xmlns:w="w"><w:body><w:txbxContent><w:p /></w:txbxContent></w:body></w:document>',
        )

        _output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["mode"], "hybrid")
        self.assertIn("text_box", view["diagnostics"]["features"])
        self.assertIn("page_images", {item["kind"] for item in view["representations"]})

    def test_external_docx_relationship_is_blocked_before_office(self) -> None:
        source = self.make_docx(
            "external.docx",
            '<w:document xmlns:w="w"><w:body><w:p /></w:body></w:document>',
            '<Relationships><Relationship TargetMode="External" Target="https://example.com" /></Relationships>',
        )

        _output, view = self.prepare(source)

        self.assertEqual(view["status"], "blocked")
        self.assertEqual(view["warnings"][0]["code"], "EXTERNAL_DOCX_RELATIONSHIP")

    def test_external_hyperlink_is_not_treated_as_remote_embedded_content(self) -> None:
        self.install_fake_office()
        source = self.make_docx(
            "linked.docx",
            '<w:document xmlns:w="w"><w:body><w:p /></w:body></w:document>',
            '<Relationships><Relationship Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" TargetMode="External" Target="https://example.com" /></Relationships>',
        )

        _output, view = self.prepare(source)

        self.assertEqual(view["status"], "ready")
        self.assertFalse(view["diagnostics"]["external_relationships"])
        self.assertEqual(view["diagnostics"]["external_hyperlinks"], 1)

    def test_clean_run_removes_only_source_view_cache(self) -> None:
        run_dir = self.subject / ".workflow-runs" / "run"
        cache = run_dir / "generated" / "source-views"
        cache.mkdir(parents=True)
        (cache / "page.jpg").write_bytes(b"1234")
        keep = run_dir / "generated" / "keep.txt"
        keep.write_text("keep", encoding="utf-8")
        manifest = {
            "run_id": "run",
            "sources": [{"id": "source-01", "inspection_status": "inspected"}],
        }
        context = (self.repo, run_dir, manifest, {}, {}, self.subject, run_dir / "run-manifest.json")
        args = argparse.Namespace(repo_root=str(self.repo), run_dir=str(run_dir))

        with mock.patch.object(source_view_tool, "load_run_context", return_value=context):
            result = source_view_tool.clean_run_command(args)

        self.assertEqual(result["result"], "cleaned")
        self.assertEqual(result["removed_bytes"], 4)
        self.assertFalse(cache.exists())
        self.assertTrue(keep.is_file())

    def test_prepare_run_index_uses_final_paths_and_srt_remains_original(self) -> None:
        source = self.subject / "lecture.srt"
        source.write_text("unchanged", encoding="utf-8")
        run_dir = self.subject / ".workflow-runs" / "run"
        (run_dir / "generated").mkdir(parents=True)
        manifest = {
            "run_id": "run",
            "sources": [
                {
                    "id": "source-01",
                    "path": "SUBJECT/lecture.srt",
                    "sha256": source_view_tool.sha256_file(source),
                    "inspection_status": "inspection_pending",
                }
            ],
        }
        context = (self.repo, run_dir, manifest, {}, {}, self.subject, run_dir / "run-manifest.json")
        args = argparse.Namespace(
            repo_root=str(self.repo),
            run_dir=str(run_dir),
            pdf_dpi=200,
            max_output_mib=1,
        )

        with mock.patch.object(source_view_tool, "load_run_context", return_value=context):
            result = source_view_tool.prepare_run_command(args)

        index = json.loads(
            (run_dir / "generated" / "source-views" / "index.json").read_text(encoding="utf-8")
        )
        expected = "SUBJECT/.workflow-runs/run/generated/source-views/source-01/view.json"
        self.assertEqual(result["sources"][0]["view"], expected)
        self.assertEqual(index["sources"][0]["view"], expected)
        source_view_dir = run_dir / "generated" / "source-views" / "source-01"
        self.assertEqual({path.name for path in source_view_dir.iterdir()}, {"view.json"})

    def test_prepare_run_publishes_pdf_and_docx_representation_paths(self) -> None:
        self.install_fake_office()
        self.install_fake_pdf_tools("\f\f", pages=2)
        pdf = self.subject / "board.pdf"
        pdf.write_bytes(b"%PDF-fake")
        docx = self.make_docx(
            "guide.docx",
            '<w:document xmlns:w="w"><w:body><w:p><w:r><w:t>Guide</w:t></w:r></w:p></w:body></w:document>',
        )
        run_dir = self.subject / ".workflow-runs" / "run"
        generated = run_dir / "generated"
        generated.mkdir(parents=True)
        manifest = {
            "run_id": "run",
            "sources": [
                {
                    "id": "source-01",
                    "path": "SUBJECT/board.pdf",
                    "sha256": source_view_tool.sha256_file(pdf),
                    "inspection_status": "inspection_pending",
                },
                {
                    "id": "source-02",
                    "path": "SUBJECT/guide.docx",
                    "sha256": source_view_tool.sha256_file(docx),
                    "inspection_status": "inspection_pending",
                },
            ],
        }
        context = (self.repo, run_dir, manifest, {}, {}, self.subject, run_dir / "run-manifest.json")
        args = argparse.Namespace(
            repo_root=str(self.repo),
            run_dir=str(run_dir),
            pdf_dpi=200,
            max_output_mib=10,
        )

        with mock.patch.object(source_view_tool, "load_run_context", return_value=context):
            source_view_tool.prepare_run_command(args)

        cache = generated / "source-views"
        pdf_view = json.loads((cache / "source-01" / "view.json").read_text(encoding="utf-8"))
        docx_view = json.loads((cache / "source-02" / "view.json").read_text(encoding="utf-8"))
        pdf_paths = pdf_view["representations"][0]["paths"]
        docx_path = docx_view["representations"][0]["path"]
        self.assertEqual(
            pdf_paths,
            [
                "SUBJECT/.workflow-runs/run/generated/source-views/source-01/pages/page-1.jpg",
                "SUBJECT/.workflow-runs/run/generated/source-views/source-01/pages/page-2.jpg",
            ],
        )
        self.assertEqual(
            docx_path,
            "SUBJECT/.workflow-runs/run/generated/source-views/source-02/content.md",
        )
        self.assertTrue(all((self.repo / path).is_file() for path in pdf_paths))
        self.assertTrue((self.repo / docx_path).is_file())
        self.assertEqual({path.name for path in generated.iterdir()}, {"source-views"})

    def test_prepare_run_removes_staging_when_interrupted(self) -> None:
        source = self.subject / "lecture.srt"
        source.write_text("unchanged", encoding="utf-8")
        run_dir = self.subject / ".workflow-runs" / "run"
        generated = run_dir / "generated"
        generated.mkdir(parents=True)
        manifest = {
            "run_id": "run",
            "sources": [
                {
                    "id": "source-01",
                    "path": "SUBJECT/lecture.srt",
                    "sha256": source_view_tool.sha256_file(source),
                    "inspection_status": "inspection_pending",
                }
            ],
        }
        context = (self.repo, run_dir, manifest, {}, {}, self.subject, run_dir / "run-manifest.json")
        args = argparse.Namespace(
            repo_root=str(self.repo),
            run_dir=str(run_dir),
            pdf_dpi=200,
            max_output_mib=1,
        )

        with mock.patch.object(source_view_tool, "load_run_context", return_value=context):
            with mock.patch.object(
                source_view_tool, "prepare_source", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    source_view_tool.prepare_run_command(args)

        self.assertEqual(list(generated.iterdir()), [])

    def test_prepare_run_rolls_back_when_transient_cache_limit_is_exceeded(self) -> None:
        source = self.subject / "lecture.srt"
        source.write_text("unchanged", encoding="utf-8")
        run_dir = self.subject / ".workflow-runs" / "run"
        (run_dir / "generated").mkdir(parents=True)
        manifest = {
            "run_id": "run",
            "sources": [
                {
                    "id": "source-01",
                    "path": "SUBJECT/lecture.srt",
                    "sha256": source_view_tool.sha256_file(source),
                    "inspection_status": "inspection_pending",
                }
            ],
        }
        context = (self.repo, run_dir, manifest, {}, {}, self.subject, run_dir / "run-manifest.json")
        args = argparse.Namespace(
            repo_root=str(self.repo),
            run_dir=str(run_dir),
            pdf_dpi=200,
            max_output_mib=1,
        )

        def oversized(
            _repo_root: Path,
            source_id: str,
            source_path: str,
            _source: Path,
            output_dir: Path,
            _dpi: int,
            _published_dir: Path,
        ) -> dict:
            output_dir.mkdir()
            (output_dir / "large.bin").write_bytes(b"x" * (1024 * 1024 + 1))
            return {
                "source_id": source_id,
                "source_path": source_path,
                "status": "ready",
                "mode": "original",
            }

        with mock.patch.object(source_view_tool, "load_run_context", return_value=context):
            with mock.patch.object(source_view_tool, "prepare_source", side_effect=oversized):
                with self.assertRaises(source_view_tool.ContractError) as raised:
                    source_view_tool.prepare_run_command(args)

        self.assertEqual(raised.exception.item["code"], "SOURCE_VIEWS_TOO_LARGE")
        self.assertFalse((run_dir / "generated" / "source-views").exists())
        self.assertEqual(list((run_dir / "generated").iterdir()), [])

    def test_clean_run_refuses_pending_inspection(self) -> None:
        run_dir = self.subject / ".workflow-runs" / "run"
        (run_dir / "generated" / "source-views").mkdir(parents=True)
        manifest = {
            "run_id": "run",
            "sources": [{"id": "source-01", "inspection_status": "inspection_pending"}],
        }
        context = (self.repo, run_dir, manifest, {}, {}, self.subject, run_dir / "run-manifest.json")
        args = argparse.Namespace(repo_root=str(self.repo), run_dir=str(run_dir))

        with mock.patch.object(source_view_tool, "load_run_context", return_value=context):
            with self.assertRaises(source_view_tool.ContractError) as raised:
                source_view_tool.clean_run_command(args)

        self.assertEqual(raised.exception.item["code"], "INSPECTION_NOT_RECORDED")
        self.assertTrue((run_dir / "generated" / "source-views").is_dir())

    def test_source_view_contract_contains_no_priority_fields(self) -> None:
        source = self.subject / "lecture.srt"
        source.write_text("unchanged", encoding="utf-8")
        _output, view = self.prepare(source)

        serialized = json.dumps(view, sort_keys=True)
        for forbidden in ("priority", "primary", "auxiliary", "ranking"):
            self.assertNotIn(forbidden, serialized)


if __name__ == "__main__":
    unittest.main()
