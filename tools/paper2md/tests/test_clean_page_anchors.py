import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from clean_page_anchors import clean


class CleanupTests(unittest.TestCase):
    def test_numeric_links_keep_labels_and_remove_empty_anchor(self):
        source = '<span id="page-7"></span>\nSee [[12]](#page-7), [3](#page-7).\n'
        result, report = clean(source)
        self.assertEqual(result, '\nSee [12], 3.\n')
        self.assertEqual(clean(result)[0], result)
        self.assertEqual(report['changes']['numeric_page_links_unwrapped'], 2)
        self.assertEqual(len(result.splitlines()), len(source.splitlines()))

    def test_semantic_link_and_anchor_are_retained(self):
        source = '<span id="page-7-block-3"></span>See [Fig. 2](#page-7-block-3).'
        result, report = clean(source)
        self.assertEqual(result, source)
        self.assertIn('semantic_link', report['needs_review'])

    def test_protected_content_external_and_real_headings_unchanged(self):
        source = ('```html\n<span id="page-1"></span>[2](#page-1)\n```\n'
                  '`[2](#page-1)` $[2](#page-1)$\n'
                  '![2](#page-1) [§2](#method) [site](https://site/#page-1) [[#page-1|2]]\n')
        self.assertEqual(clean(source)[0], source)

    def test_unknown_nonempty_or_attributed_html_is_not_deleted(self):
        source = '<span id="page-2">Important</span><span id="page-2" class="math"></span><span id="unknown"></span>'
        self.assertEqual(clean(source)[0], source)

    def test_reference_style_link_keeps_target(self):
        source = '<a id="page-4"></a>\n[Fig. 1][figure]\n[figure]: #page-4\n'
        self.assertEqual(clean(source)[0], source)

    def test_raw_html_inbound_link_keeps_anchor(self):
        source = '<span id="page-4"></span><a href="#page-4">Figure</a>'
        self.assertEqual(clean(source)[0], source)

    def test_indented_multiline_code_and_nested_image_alt_are_opaque(self):
        source = ('    [2](#page-1)\n`code\n[2](#page-1)`\n'
                  '![alt [2](#page-1)](a.png)\n')
        self.assertEqual(clean(source)[0], source)

    def test_dry_run_report_cannot_overwrite_input(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            paper = Path(temp) / 'paper.md'
            paper.write_text('[2](#page-1)')
            result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts/clean_page_anchors.py'),
                                     str(paper), '--report', str(paper)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(paper.read_text(), '[2](#page-1)')
            import os
            alias = Path(temp) / 'report.json'
            os.link(paper, alias)
            result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts/clean_page_anchors.py'),
                                     str(paper), '--report', str(alias)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(paper.read_text(), '[2](#page-1)')

    def test_multiline_anchor_preserves_physical_lines(self):
        source = '<span id="page-2">\n</span>\n'
        self.assertEqual(clean(source)[0], '\n\n')
