import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import jobs
from channels import mineru_cloud


def archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as package:
        package.writestr('full.md', '# Converted\n\n![](images/a.png)\n')
        package.writestr('images/a.png', b'png')
    return buffer.getvalue()


class CloudChannelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'PDF2MD_RUN_ROOT': str(self.root / 'runs'), 'PDF2MD_CHANNEL': 'mineru-cloud',
                                           'MINERU_API_TOKEN': 'secret-token', 'MINERU_POLL_SECONDS': '0'})
        self.env.start()
        self.pdf = self.root / 'paper.pdf'
        self.pdf.write_bytes(b'pdf')

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_interrupted_upload_resumes_the_same_batch_and_exports_a_draft(self):
        calls = []

        def api(url, token, payload=None):
            calls.append(url.rsplit('/api/v4', 1)[1])
            if payload is not None:
                return {'batch_id': 'batch-1', 'file_urls': ['https://upload.invalid/signed']}
            return {'extract_result': [{'state': 'done', 'full_zip_url': 'https://result.invalid/zip'}]}

        with patch.object(mineru_cloud, '_api', side_effect=api), patch.object(
                mineru_cloud, '_upload', side_effect=RuntimeError('upload failed')), patch('sys.stderr', new=io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, 'upload failed'):
                jobs.submit(self.pdf, 'mineru', 'cloud')
        self.assertEqual(jobs.task_status('cloud')['backend_job_id'], 'batch-1')
        with patch.object(mineru_cloud, '_api', side_effect=api), patch.object(mineru_cloud, '_upload') as upload, patch(
                'urllib.request.urlopen', return_value=io.BytesIO(archive())), patch('sys.stderr', new=io.StringIO()):
            result = jobs.submit(self.pdf, 'mineru', 'cloud')
        upload.assert_called_once()
        self.assertEqual(calls.count('/file-urls/batch'), 1)
        self.assertEqual((result['phase'], result['channel'], result['result_available']), ('complete', 'mineru-cloud', True))
        jobs.export('cloud', self.root / 'out')
        self.assertEqual({p.name for p in (self.root / 'out').iterdir()}, {'markdown.md', 'images', 'pdf2md-result.json'})
        directory = jobs.task_directory('cloud')
        for name in ('task.json', 'conversion-state.json'):
            self.assertNotIn('secret-token', (directory / name).read_text())
            self.assertNotIn('signed', (directory / name).read_text())

    def test_marker_and_missing_token_are_rejected_before_any_request(self):
        with patch.object(mineru_cloud, '_api', side_effect=AssertionError('contacted API')):
            with self.assertRaisesRegex(ValueError, 'only the mineru engine'):
                jobs.submit(self.pdf, 'marker', 'a')
            with patch.dict(os.environ, {'MINERU_API_TOKEN': ''}):
                with self.assertRaisesRegex(RuntimeError, 'MINERU_API_TOKEN'):
                    jobs.submit(self.pdf, 'mineru', 'b')
        self.assertFalse((self.root / 'runs').exists())


if __name__ == '__main__':
    unittest.main()
