import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts" / "validate_paper.py"


def write_one_page_pdf(path: Path) -> None:
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Length 0 >>\nstream\n\nendstream\nendobj\n",
    ]
    body = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for item in objects:
        offsets.append(len(body))
        body.extend(item)
    xref = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    body.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        body.extend(f"{offset:010d} 00000 n \n".encode())
    body.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(body)
    index = {
        "type": "paper",
        "title": "Sample",
        "zotero-key": None,
        "citekey": None,
        "authors": [],
        "year": None,
        "item-type": None,
        "publication": None,
        "doi": None,
        "repository": None,
        "archive-id": None,
        "version": None,
        "url": None,
        "paper": "[[papers/sample/paper.md|Paper.md]]",
        "pdf": "[[papers/sample/paper.pdf|PDF]]",
        "tags": [],
        "reading-status": "unread",
        "rating": None,
        "created": "2026-09-06",
    }
    frontmatter = yaml.safe_dump(index, allow_unicode=True, sort_keys=False).rstrip()
    (path.parent / "_paper-index.md").write_text(
        f"---\n{frontmatter}\n---\n",
        encoding="utf-8",
    )


def validate_markdown(markdown: str, translation: str | None = None, *, citation_status=None,
                      require_citation_status=False) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temp:
        paper_dir = Path(temp) / "bundle"
        paper_dir.mkdir()
        write_one_page_pdf(paper_dir / "paper.pdf")
        (paper_dir / "paper.md").write_text(markdown, encoding="utf-8")
        if citation_status is not None:
            (paper_dir.parent / "citation-status.json").write_text(json.dumps(citation_status), encoding="utf-8")
        if translation is not None:
            (paper_dir / "translation.md").write_text(translation, encoding="utf-8")
        (paper_dir / "attachments").mkdir()
        for target in re.findall(r"!\[[^]]*\]\((attachments/[^)]+)\)", markdown):
            image = paper_dir / target
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(b"image")
        line_count = len(markdown.splitlines())
        (paper_dir / "paper-map.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                    "pdfPath": "papers/sample/paper.pdf",
                    "markdownPath": "papers/sample/paper.md",
                    "pdfPageCount": 1,
                    "markdownLineCount": line_count,
                    "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": line_count}]}],
                }
            ),
            encoding="utf-8",
        )
        return subprocess.run(
            [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")] + (["--require-citation-status"] if require_citation_status else []),
            capture_output=True,
            text=True,
            check=False,
        )


class ValidatePaperTests(unittest.TestCase):
    def test_new_publication_requires_citation_provenance(self):
        text = '# Sample\n\n## Abstract\n\nSee [@ref024].\n\n## References\n\n1. A. Doe, "A title," 2024.\n'
        result = validate_markdown(text, require_citation_status=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing citation-status', result.stderr)

    def test_unresolved_provenance_blocks_source_and_translation(self):
        text = '# Sample\n\n## Abstract\n\nSee [@realBBT2024].\n\n## References\n\n1. A. Doe, "A title," 2024.\n'
        status = {'schema_version': 1, 'citations': {
            'source': {'source_id': 's1', 'status': 'resolved', 'key': 'realBBT2024'},
            'ref024': {'source_id': 's2', 'status': 'unresolved', 'reason': 'C'}}}
        result = validate_markdown(text, text.replace('@realBBT2024', '@ref024'),
                                   citation_status=status, require_citation_status=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unresolved provisional', result.stderr)

    def test_resolved_source_id_shaped_bbt_key_passes(self):
        text = '# Sample\n\n## Abstract\n\nSee [@ref024].\n\n## References\n\n1. A. Doe, "A title," 2024.\n'
        status = {'schema_version': 1, 'citations': {
            'original': {'source_id': 's1', 'status': 'resolved', 'key': 'ref024'}}}
        result = validate_markdown(text, text, citation_status=status, require_citation_status=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_escaped_xml_prose_is_rejected_but_literal_code_is_allowed(self):
        text = '# Sample\n\n## Abstract\n\nRead &lt;goal&gt;.\n\n## References\n\n1. A. Doe, "A title," 2024.\n'
        result = validate_markdown(text)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('escaped angle-bracket', result.stderr)
        result = validate_markdown(text.replace('&lt;goal&gt;', '`<goal>`'))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_nonstandard_opening_warns_and_continues(self):
        draft = "# 外邦図\n\n本文。\n\n## I. 外邦図とは\n\n本文。\n\n## References\n\n1. Reference.\n"
        result = validate_markdown(draft)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARNING: Unexpected paper.md opening", result.stderr)
        result = validate_markdown(draft.replace("本文。", "<table>"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HTML table", result.stderr)

    def test_missing_or_empty_title_still_fails(self):
        for title in ("## Abstract", "#  ", "Body"):
            result = validate_markdown(title + "\n\nBody.\n\n## References\n\n1. Reference.\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("level-one title", result.stderr)

    def test_source_confirmed_no_abstract_paper_starts_with_introduction(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from validate_paper import opening_structure_error
        draft = "# Workshop Paper\n\n## 1. Introduction\n\nBody.\n"
        self.assertIsNone(opening_structure_error(draft, "Workshop Paper\nAuthors\n1. Introduction\nBody."))
        self.assertIsNotNone(opening_structure_error(draft, "Workshop Paper\nAbstract\nSummary\n1. Introduction"))
        self.assertIsNotNone(opening_structure_error(draft, ""))
        self.assertIsNotNone(opening_structure_error("# Workshop Paper\n\nAuthor Name\n\n## Introduction", "1. Introduction"))

    def test_translation_must_match_paper_physical_line_count(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n",
            "# Sample\n\n## Abstract\n\n正文。\n",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("physical line count differs from paper.md", result.stderr)

    def test_paper_index_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "_paper-index.md").unlink()
            (paper_dir / "paper.md").write_text("# Sample\n", encoding="utf-8")
            (paper_dir / "paper-map.json").write_text("{}", encoding="utf-8")
            (paper_dir / "attachments").mkdir()

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("_paper-index.md", result.stderr)

    def test_invalid_paper_index_status_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            index_path = paper_dir / "_paper-index.md"
            index_path.write_text(
                index_path.read_text(encoding="utf-8").replace(
                    "reading-status: unread", "reading-status: started"
                ),
                encoding="utf-8",
            )
            markdown = "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n"
            (paper_dir / "paper.md").write_text(markdown, encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": len(markdown.splitlines()),
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": len(markdown.splitlines())}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("reading-status", result.stderr)

    def test_backslash_escaped_prose_quote_is_rejected(self) -> None:
        result = validate_markdown('# Sample\n\n## Abstract\n\nThe model has \\"fast\\" and \\"slow\\" modes.\n')

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("escaped quote", result.stderr)

    def test_bare_pandoc_citation_is_rejected(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nAccording to @epleySeeingHumanThree2007, this is automatic.\n"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bare Pandoc citation", result.stderr)

    def test_references_must_be_a_numbered_list(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n- Reference one.\n"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("numbered References", result.stderr)

    def test_references_entries_must_not_have_blank_lines_between_them(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n"
            "1. Reference one.\n\n2. Reference two.\n"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("blank line between References entries", result.stderr)

    def test_references_heading_is_required(self) -> None:
        result = validate_markdown("# Sample\n\n## Abstract\n\nBody.\n")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exactly one '## References'", result.stderr)

    def test_numeric_citation_is_rejected(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nBody [1].\n\n## References\n\n"
            "1. H. Takagi, “Interactive evolutionary computation for analyzing human awareness mechanisms,” 2012.\n"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("numeric citation", result.stderr)

    def test_bbt_key_need_not_equal_locally_derived_reference_key(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nBody [@wrongKey2020].\n\n## References\n\n"
            "1. H. Takagi, “Interactive evolutionary computation for analyzing human awareness mechanisms,” 2012.\n"
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_html_tag_and_control_character_are_rejected(self) -> None:
        html = validate_markdown(
            "# Sample\n\n## Abstract\n\nText<sup>1</sup>.\n\n## References\n\n1. Reference.\n"
        )
        control = validate_markdown(
            "# Sample\n\n## Abstract\n\nChoice \x04 yes.\n\n## References\n\n1. Reference.\n"
        )

        self.assertIn("HTML tag", html.stderr)
        self.assertIn("control character", control.stderr)

    def test_post_references_image_and_bio_are_allowed(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n\n"
            "![Portrait](attachments/author.jpg)\n\nAuthor Name received a Ph.D. degree.\n"
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_valid_paper_directory_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            markdown = "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n"
            (paper_dir / "paper.md").write_text(markdown, encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": len(markdown.splitlines()),
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": len(markdown.splitlines())}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

    def test_author_line_between_title_and_abstract_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "paper.md").write_text(
                "# Sample\n\nJane Researcher\n\n## Abstract\n\nBody.\n",
                encoding="utf-8",
            )
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": 7,
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": 7}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("author information", result.stderr)

    def test_mixed_latex_equation_environment_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            markdown = (
                "# Sample\n\n## Abstract\n\nBefore.\n\n"
                "$$\nx^2\n$$\n\n"
                "\\end{equation}$$ where text continues, $$\\begin{equation}\n"
            )
            (paper_dir / "paper.md").write_text(markdown, encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": 11,
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": 11}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("malformed math", result.stderr)

    def test_undefined_footnote_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "paper.md").write_text(
                "# Sample\n\n## Abstract\n\nBody.[^2]\n",
                encoding="utf-8",
            )
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": 5,
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": 5}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("footnote", result.stderr)

    def test_stale_markdown_line_count_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "paper.md").write_text(
                "# Sample\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n",
                encoding="utf-8",
            )
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": 2,
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": 2}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("markdownLineCount", result.stderr)

    def test_html_table_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "paper.md").write_text("# Sample\n\n## Abstract\n\n<table><tr><td>x</td></tr></table>\n", encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": 5,
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": 5}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("HTML table", result.stderr)

    def test_missing_local_image_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            markdown = (
                "# Sample\n\n## Abstract\n\n![Figure](attachments/missing.png)\n\n"
                "## References\n\n1. Reference.\n"
            )
            (paper_dir / "paper.md").write_text(markdown, encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": len(markdown.splitlines()),
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": len(markdown.splitlines())}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing attachment", result.stderr)

    def test_missing_figure_wikilink_attachment_is_rejected(self) -> None:
        result = validate_markdown(
            "# Sample\n\n## Abstract\n\nSee [[attachments/missing.png|Figure 1]].\n\n"
            "## References\n\n1. Reference.\n"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing linked attachment", result.stderr)

    def test_wrong_map_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "paper.md").write_text("# Sample\n\n## Abstract\n\nBody.\n", encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "0" * 64,
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 1,
                        "markdownLineCount": 5,
                        "pages": [{"page": 1, "lineRanges": [{"start": 1, "end": 5}]}],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mapKey", result.stderr)

    def test_wrong_pdf_page_count_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            paper_dir = Path(temp)
            write_one_page_pdf(paper_dir / "paper.pdf")
            (paper_dir / "paper.md").write_text("# Sample\n\n## Abstract\n\nBody.\n", encoding="utf-8")
            (paper_dir / "attachments").mkdir()
            (paper_dir / "paper-map.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mapKey": "3ad409afa2d6ec3003f3bb86929e4da652d72e7c8cbc483a429eccbc8b43bcd5",
                        "pdfPath": "papers/sample/paper.pdf",
                        "markdownPath": "papers/sample/paper.md",
                        "pdfPageCount": 2,
                        "markdownLineCount": 5,
                        "pages": [
                            {"page": 1, "lineRanges": [{"start": 1, "end": 5}]},
                            {"page": 2, "lineRanges": []},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = subprocess.run(
                [sys.executable, str(VALIDATOR), str(paper_dir), "--settings", str(ROOT / ".paper2md.setting.example.toml")],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("pdfPageCount", result.stderr)


if __name__ == "__main__":
    unittest.main()
