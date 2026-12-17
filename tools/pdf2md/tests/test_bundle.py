"""Exercise the delivery boundary with real Pandoc and ZIP files."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import bundle


@unittest.skipUnless(shutil.which('pandoc'), 'requires Pandoc')
class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / 'bundle'
        (self.folder / 'attachments').mkdir(parents=True)
        self.image = self.folder / 'attachments/table.png'
        self.image.write_bytes(base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aE1sAAAAASUVORK5CYII='))
        self.markdown = self.folder / 'document.md'
        self.markdown.write_text('# First page\n\nSecond page\n\n![Table](attachments/table.png)\n')

    def tearDown(self):
        self.temp.cleanup()

    def test_archive_is_self_contained_and_preserves_exact_artifacts(self):
        target = self.root / 'document.zip'
        bundle.pack(self.folder, target)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), {'document.md', 'attachments/',
                             'attachments/table.png', 'manifest.json'})
            self.assertEqual(archive.read('document.md'), self.markdown.read_bytes())
            self.assertEqual(archive.read('attachments/table.png'), self.image.read_bytes())
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['markdown'], 'document.md')
            archive.extractall(self.root / 'received')
        self.assertEqual(bundle.validate(self.root / 'received'), manifest)

    def test_svg_attachment_survives_packaging(self):
        svg = self.folder / 'attachments/figure.svg'
        svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
            '<rect width="10" height="10"/></svg>',
            encoding='utf-8')
        with self.markdown.open('a') as document:
            document.write('\n![Figure](attachments/figure.svg)\n')
        target = self.root / 'svg.zip'
        bundle.pack(self.folder, target)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.read('attachments/figure.svg'), svg.read_bytes())
            archive.extractall(self.root / 'received')
        self.assertIn(
            'attachments/figure.svg',
            bundle.validate(self.root / 'received')['attachments'])

    def test_reference_style_and_space_in_image_filename(self):
        self.image.rename(self.folder / 'attachments/table 2.png')
        self.markdown.write_text('![Table][t]\n\n[t]: <attachments/table 2.png>\n')
        result = bundle.validate(self.folder)
        self.assertEqual(result['attachments'], ['attachments/table 2.png'])

    def test_missing_referenced_attachment_blocks_delivery(self):
        self.image.unlink()
        with self.assertRaisesRegex(ValueError, 'resource'):
            bundle.pack(self.folder, self.root / 'bad.zip')
        self.assertFalse((self.root / 'bad.zip').exists())

    def test_external_and_escaping_image_paths_block_delivery(self):
        for target in ['https://example.com/table.png', '../outside.png',
                       'attachments/%2e%2e/%2e%2e/outside.png', '/tmp/outside.png',
                       'data:image/png;base64,AAAA']:
            with self.subTest(target=target):
                self.markdown.write_text(f'![Table]({target})\n')
                with self.assertRaises(ValueError):
                    bundle.validate(self.folder)

    def test_raw_html_table_blocks_portable_delivery(self):
        self.markdown.write_text('<table><tr><td>Value</td></tr></table>\n')
        with self.assertRaisesRegex(ValueError, 'raw HTML'):
            bundle.validate(self.folder)

    def test_code_math_and_external_text_links_are_preserved(self):
        with self.markdown.open('a') as document:
            document.write('\n`<table>`\n\n```html\n<table>\n```\n\n$x^2$\n\n'
                           '[Source](https://example.com)\n')
        bundle.validate(self.folder)

    def test_existing_delivery_is_never_overwritten(self):
        target = self.root / 'existing.zip'
        target.write_bytes(b'user content')
        with self.assertRaises(FileExistsError):
            bundle.pack(self.folder, target)
        self.assertEqual(target.read_bytes(), b'user content')

    def test_symlink_and_unexpected_input_are_not_packaged(self):
        alias = self.root / 'bundle-alias'
        alias.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            bundle.pack(alias, self.root / 'alias.zip')
        self.image.unlink()
        self.image.symlink_to(self.markdown)
        with self.assertRaisesRegex(ValueError, 'Symlinks'):
            bundle.validate(self.folder)
        self.image.unlink()
        (self.folder / 'input.pdf').write_bytes(b'PDF input')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            bundle.validate(self.folder)

    def test_cli_can_be_called_from_a_consumer_project(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/bundle.py'), 'pack',
                                 str(self.folder),
                                 '--output', str(self.root / 'received.zip')],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['manifest']['version'], 1)


if __name__ == '__main__':
    unittest.main()
