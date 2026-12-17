import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from paper2md_config import load_settings
from parse_pdf import stage_draft

PDF2MD = next((p for p in (ROOT.parent / 'pdf2md',)
               if (p / 'scripts/channels').is_dir()), None)


class DraftRequestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.config = self.base / 'settings.toml'
        example = (ROOT / '.paper2md.setting.example.toml').read_text()
        self.config.write_text(example.replace('pdf2md_root = "../pdf2md"', 'pdf2md_root = ' + json.dumps(str(PDF2MD))))
        self.pdf = self.base / 'input.pdf'
        self.pdf.write_bytes(b'fixture pdf')
        self.env = dict(os.environ, PDF2MD_RUN_ROOT=str(self.base / 'conversion-runs'))

    def tearDown(self):
        self.temp.cleanup()

    def stage_fixture(self, text, names):
        output = self.base / 'parser'
        output.mkdir()
        (output / 'markdown.md').write_text(text)
        for name in names:
            path = output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'image')
        (output / 'pdf2md-result.json').write_text(json.dumps({'files': [{'path': n} for n in names]}))
        return output

    def test_linked_images_only_and_repeat(self):
        draft = ('![one](images/a.png "title") ![](images/a.png) ![](<other/b.jpg>)\n'
                 '`![](missing.png)`\n```\n![](missing.png)\n```\n')
        output = self.stage_fixture(draft, ['images/a.png', 'other/b.jpg', 'images/table.jpg'])
        receipt = stage_draft(output)
        self.assertEqual((receipt['copied'], receipt['skipped']), (2, 1))
        paper = self.base / 'bundle/paper.md'
        self.assertEqual(paper.read_text(), draft.replace('images/', 'attachments/').replace('other/', 'attachments/'))
        self.assertEqual(sorted(os.listdir(paper.parent / 'attachments')), ['a.png', 'b.jpg'])
        self.assertEqual(stage_draft(output)['reused'], 2)
        paper.write_text('Reviewed')
        with self.assertRaisesRegex(ValueError, 'edited paper'):
            stage_draft(output)
        self.assertEqual(paper.read_text(), 'Reviewed')

    def test_missing_and_duplicate_images_stop_before_writes(self):
        output = self.stage_fixture('![](images/a.png) ![](other/A.png)', ['images/a.png', 'other/A.png'])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            stage_draft(output)
        (output / 'other/A.png').unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            stage_draft(output)
        self.assertFalse((self.base / 'bundle').exists())

    def test_encoded_filename_is_preserved_in_link(self):
        output = self.stage_fixture('![](images/my%20plot.png)', ['images/my plot.png'])
        stage_draft(output)
        self.assertEqual((self.base / 'bundle/paper.md').read_text(), '![](attachments/my%20plot.png)')
        self.assertTrue((self.base / 'bundle/attachments/my plot.png').is_file())

    def test_existing_attachment_conflict(self):
        output = self.stage_fixture('![](attachments/a.png)', ['attachments/a.png'])
        target = self.base / 'bundle/attachments/a.png'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'reviewed')
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            stage_draft(output)
        self.assertEqual(target.read_bytes(), b'reviewed')
        self.assertFalse((self.base / 'bundle/paper.md').exists())


    def run_script(self, *arguments):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/parse_pdf.py'), *map(str, arguments),
                               '--settings', str(self.config)], cwd=self.base, env=self.env, capture_output=True, text=True)

    def test_pdf2md_location_and_relative_resources_follow_configuration(self):
        example = (ROOT / '.paper2md.setting.example.toml').read_text().replace('pandoc = "pandoc"', 'pandoc = "tools/pandoc"')
        self.config.write_text(example)
        with patch.dict(os.environ, {'PDF2MD_ROOT': '../conversion'}):
            settings = load_settings(self.config)
        self.assertEqual(settings.parser.pdf2md_root, (self.base / '../conversion').resolve())
        self.assertEqual(settings.paths.work, self.base / '.run')
        self.assertEqual(settings.paths.schema, self.base / 'references/paper-map.schema.json')
        self.assertEqual(settings.paths.pandoc, str(self.base / 'tools/pandoc'))

    def test_status_and_resume_without_a_recorded_task_start_nothing(self):
        output = self.base / '.run/document/parser'
        for flag in ('--status', '--resume'):
            result = self.run_script(self.pdf, output, flag)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('No recorded conversion task', result.stderr)
        self.assertFalse(output.exists())
        self.assertFalse((self.base / 'conversion-runs').exists())

    def test_export_outside_the_work_directory_is_refused(self):
        result = self.run_script(self.pdf, self.base / 'elsewhere')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('paths.work', result.stderr)

    @unittest.skipUnless(PDF2MD, 'pdf2md checkout is unavailable')
    def test_recorded_task_is_continued_and_only_its_draft_is_exported(self):
        # A task finished in pdf2md is continued by ID: no second conversion, and the paper job receives the draft.
        external = self.base / 'external'
        (external / 'images').mkdir(parents=True)
        (external / 'markdown.md').write_text('# Draft\n')
        (external / 'images/a.png').write_bytes(b'png')
        adopted = subprocess.run([sys.executable, str(PDF2MD / 'scripts/jobs.py'), 'adopt', str(external),
                                  '--input', str(self.pdf), '--job', 'paper-task'], env=self.env, capture_output=True, text=True)
        self.assertEqual(adopted.returncode, 0, adopted.stderr)
        output = self.base / '.run/document/parser'
        output.mkdir(parents=True)
        (output / 'pdf2md-task.json').write_text(json.dumps({'task_id': 'paper-task', 'engine': 'mineru'}))
        status = self.run_script(self.pdf, output, '--status')
        self.assertEqual(json.loads(status.stdout)['phase'], 'complete', status.stderr)
        result = self.run_script(self.pdf, output, '--resume')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((output / 'markdown.md').read_text(), '# Draft\n')
        bundle = output.parent / "bundle"
        self.assertEqual((bundle / "paper.md").read_text(), "# Draft\n")
        self.assertEqual(list((bundle / "attachments").iterdir()), [])
        self.assertEqual(json.loads(result.stdout)["skipped"], 1)
        manifest = json.loads((output / 'pdf2md-result.json').read_text())
        self.assertEqual(sorted(x['path'] for x in manifest['files']), ['images/a.png', 'markdown.md'])
        self.assertEqual(os.listdir(self.base / 'conversion-runs'), ['paper-task'])


if __name__ == '__main__':
    unittest.main()
