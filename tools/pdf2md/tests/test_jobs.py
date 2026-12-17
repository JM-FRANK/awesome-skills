"""Task ownership, artifact recovery and relocation without a running service."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import jobs
from draft_dir import finalize_result


class ResultTests(unittest.TestCase):
    def test_empty_top_level_markdown_recovers_download_and_keeps_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            (p / 'raw').mkdir()
            (p / 'raw/markdown.md').write_text('# Document\n![Diagram](images/figure.png)\n')
            (p / 'markdown.md').write_bytes(b'')
            (p / 'images').mkdir()
            (p / 'images/figure.png').write_bytes(b'image')
            (p / 'mineru-job.json').write_text('{}')
            (p / 'input.pdf').write_bytes(b'pdf')
            manifest = finalize_result(p)
            self.assertTrue((p / 'markdown.md').stat().st_size)
            self.assertEqual({x['path'] for x in manifest['files']}, {'markdown.md','images/figure.png'})

    def test_completed_backend_without_markdown_is_not_a_complete_result(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            (p / 'markdown.md').write_bytes(b'')
            with self.assertRaisesRegex(RuntimeError, 'nonempty'):
                finalize_result(p)
            self.assertFalse((p / 'result.json').exists())


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'PDF2MD_RUN_ROOT':str(self.root / 'provider-runs')})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def completed_task(self, task_id='example'):
        p = jobs.task_directory(task_id)
        p.mkdir(parents=True)
        (p / 'task.json').write_text(json.dumps({'task_id':task_id,'engine':'mineru','channel':'external','scope':{}}))
        (p / 'conversion-state.json').write_text(json.dumps({'phase':'complete'}))
        (p / 'input.pdf').write_bytes(b'input')
        (p / 'markdown.md').write_text('# Converted document\n')
        finalize_result(p)
        return p

    def test_export_delivers_artifacts_without_request_journal(self):
        source = self.completed_task()
        (source / 'mineru-job.json').write_text('{}')
        target = self.root / 'consumer'
        receipt = jobs.export('example', target)
        self.assertEqual(receipt['phase'],'exported')
        self.assertEqual((target / 'markdown.md').read_bytes(), (source / 'markdown.md').read_bytes())
        self.assertFalse((target / 'mineru-job.json').exists())
        self.assertTrue((target / 'pdf2md-result.json').exists())

    def test_repeated_export_reuses_inventory_and_skips_identical_files(self):
        self.completed_task()
        target = self.root / 'consumer'
        jobs.export('example', target)
        with patch('draft_dir.finalize_result', side_effect=AssertionError('rescanned')), patch.object(
                jobs.shutil, 'copy2', side_effect=AssertionError('recopied')):
            jobs.export('example', target)
        exported = json.loads((target / 'pdf2md-result.json').read_text())
        self.assertEqual(exported['files'], [{'path':'markdown.md', 'bytes':len(b'# Converted document\n')}])

    def test_completed_task_resumes_without_loading_sdk(self):
        self.completed_task()
        with patch.object(jobs.channels, 'load', side_effect=AssertionError('loaded channel')):
            self.assertEqual(jobs.resume('example')['phase'], 'complete')

    def test_export_conflict_keeps_existing_document(self):
        self.completed_task()
        target = self.root / 'consumer'
        target.mkdir()
        (target / 'markdown.md').write_text('User content')
        with self.assertRaisesRegex(ValueError, 'different artifact'):
            jobs.export('example', target)
        self.assertEqual((target / 'markdown.md').read_text(),'User content')

    def test_adopt_registers_external_conversion_as_complete_task(self):
        source = self.root / 'external'
        (source / 'images').mkdir(parents=True)
        (source / 'markdown.md').write_text('# Converted elsewhere\n')
        (source / 'images/a.png').write_bytes(b'png')
        pdf = self.root / 'input.pdf'
        pdf.write_bytes(b'input')
        before = {p.name for p in source.iterdir()}
        with patch.object(jobs.channels, 'load', side_effect=AssertionError('loaded channel')):
            result = jobs.adopt(source, pdf, 'adopted', 'mineru')
            receipt = jobs.export('adopted', self.root / 'out')
        self.assertEqual((result['phase'], result['channel'], result['result_available']), ('complete', 'external', True))
        self.assertEqual(before, {p.name for p in source.iterdir()})
        self.assertEqual(receipt['files'], 2)
        self.assertEqual((self.root / 'out/images/a.png').read_bytes(), b'png')

    def test_adopt_rejects_directory_without_markdown(self):
        source = self.root / 'external'
        source.mkdir()
        pdf = self.root / 'input.pdf'
        pdf.write_bytes(b'input')
        with self.assertRaisesRegex(ValueError, 'markdown.md'):
            jobs.adopt(source, pdf, 'adopted', 'mineru')
        self.assertFalse(jobs.task_directory('adopted').exists())

    def test_task_keeps_its_channel_and_unknown_channel_is_rejected(self):
        self.completed_task()
        pdf = self.root / 'input.pdf'
        pdf.write_bytes(b'input')
        with self.assertRaisesRegex(ValueError, 'another conversion'):
            jobs.submit(pdf, 'mineru', 'example', channel='mineru-cloud')
        with patch.dict(os.environ, {'PDF2MD_CHANNEL': 'nowhere'}):
            with self.assertRaisesRegex(ValueError, 'Unknown channel'):
                jobs.submit(pdf, 'mineru', 'fresh')
        self.assertFalse(jobs.task_directory('fresh').exists())

    def test_task_id_conflict_does_not_start_conversion(self):
        self.completed_task()
        pdf = self.root / 'input.pdf'
        pdf.write_bytes(b'other')
        with patch.object(jobs.channels,'load') as load:
            with self.assertRaisesRegex(ValueError,'another conversion'):
                jobs.submit(pdf,'mineru','example')
        load.assert_not_called()

    def test_status_and_export_work_from_relocated_checkout_and_other_cwd(self):
        self.completed_task()
        checkout = self.root / 'moved' / 'converter'
        for name in ['scripts']:
            shutil.copytree(ROOT / name, checkout / name, ignore=shutil.ignore_patterns('__pycache__'))
        for action, extra in [('status',[]),('export',['--output',str(self.root/'exported')])]:
            result = subprocess.run([sys.executable,str(checkout/'scripts/jobs.py'),action,'example',*extra],
                                    cwd=self.root,env=os.environ.copy(),capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['task_id'],'example')
