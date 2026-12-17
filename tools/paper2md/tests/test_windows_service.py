from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'windows'))
from windows_service import FilePlatform, Conflict, make_server
from service_client import ServiceClient, export_windows
from library import retrieve, update as update_job, import_paper
from paper_bundle import pack, unpack, same_paper, prune_temporary, RETENTION_DAYS
from paper2md_config import BridgeSettings, RuntimeSettings, validate_service_url
from tests import test_paper2md_cli as cli_tests


def bundle_at(root, body='# Paper\n\nText.\n'):
    root.mkdir(parents=True)
    (root/'paper.pdf').write_bytes(b'PDF')
    (root/'paper.md').write_text(body)
    (root/'_paper-index.md').write_text('index')
    (root/'paper-map.json').write_text(json.dumps({
        'pdfPageCount': 1, 'markdownLineCount': len(body.splitlines()),
        'pages': [{'page': 1, 'lineRanges': [{'start': 1, 'end': len(body.splitlines())}]}],
        'pdfPath': 'old/paper.pdf', 'markdownPath': 'old/paper.md', 'mapKey': 'old'}))
    (root/'attachments').mkdir()
    (root/'attachments/figure.png').write_bytes(b'figure')
    return root


class PlatformTests(unittest.TestCase):
    def platform(self, root):
        (root/'vault').mkdir()
        return FilePlatform(root/'vault', 'papers', root/'cache', 'translation_zh.md')

    def test_publish_retrieve_have_no_hashes_or_persistent_receipts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            platform = self.platform(root)
            bundle = bundle_at(root/'bundle')
            archive = pack(bundle, root/'Paper2026.paper')
            result = platform.publish('Paper2026', archive)
            data = platform.snapshot('Paper2026')
            self.assertEqual(set(result), {'paper_id', 'target'})
            copied = unpack(io.BytesIO(data), root/'copy', 'translation_zh.md')
            self.assertTrue(same_paper(bundle, copied))
            self.assertEqual(list((root/'cache').iterdir()), [])
            self.assertEqual(platform.publish('Paper2026', archive), result)

    def test_same_pdf_and_mapping_accept_changed_body_translation_and_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            platform = self.platform(root)
            bundle = bundle_at(root/'bundle')
            archive = pack(bundle, root/'Paper2026.paper')
            target = Path(platform.publish('Paper2026', archive)['target'])
            (bundle/'paper.md').write_text('# Paper\n\nUpdated.\n')
            (bundle/'translation_zh.md').write_text('# Paper\n\n译文。\n')
            mapping = json.loads((bundle/'paper-map.json').read_text())
            mapping.update(pdfPath='other/paper.pdf', markdownPath='other/paper.md', mapKey='different')
            (bundle/'paper-map.json').write_text(json.dumps(mapping))
            pack(bundle, archive)
            result = platform.update('Paper2026', archive, {'approved': True})
            self.assertIn('paper.md', result['updated'])
            self.assertEqual((target/'paper.md').read_text(), '# Paper\n\nUpdated.\n')
            self.assertTrue((target/'translation_zh.md').exists())
            self.assertFalse((root/'cache/receipts.jsonl').exists())

    def test_different_pdf_or_mapping_rejected_before_writing(self):
        for change in ('pdf', 'map'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                platform = self.platform(root)
                bundle = bundle_at(root/'bundle')
                archive = pack(bundle, root/'Paper2026.paper')
                target = Path(platform.publish('Paper2026', archive)['target'])
                if change == 'pdf':
                    (bundle/'paper.pdf').write_bytes(b'OTHER PDF')
                else:
                    mapping = json.loads((bundle/'paper-map.json').read_text())
                    mapping['pages'][0]['lineRanges'][0]['start'] = 2
                    (bundle/'paper-map.json').write_text(json.dumps(mapping))
                pack(bundle, archive)
                with self.assertRaises(Conflict):
                    platform.update('Paper2026', archive, {'approved': True})
                self.assertEqual((target/'paper.pdf').read_bytes(), b'PDF')
                self.assertEqual((target/'paper.md').read_text(), '# Paper\n\nText.\n')

    def test_translation_update_does_not_replace_body_and_checks_line_count(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            platform = self.platform(root)
            bundle = bundle_at(root/'bundle')
            archive = pack(bundle, root/'Paper2026.paper')
            target = Path(platform.publish('Paper2026', archive)['target'])
            (bundle/'paper.md').write_text('# Paper\n\nOther.\n')
            (bundle/'translation_zh.md').write_text('# Paper\n\n译文。\n')
            pack(bundle, archive)
            platform.update('Paper2026', archive, {'approved': True, 'translation_only': True})
            self.assertEqual((target/'paper.md').read_text(), '# Paper\n\nText.\n')
            (bundle/'translation_zh.md').write_text('wrong\n')
            pack(bundle, archive)
            with self.assertRaisesRegex(ValueError, 'line count'):
                platform.update('Paper2026', archive, {'approved': True})
            with self.assertRaisesRegex(ValueError, 'approval'):
                platform.update('Paper2026', archive, {})

    def test_path_traversal_duplicates_symlinks_and_incomplete_packages_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for i, name in enumerate(('../escape', 'C:/escape', 'attachments/../../escape', 'unknown.txt')):
                archive = root/f'{i}.paper'
                with zipfile.ZipFile(archive, 'w') as package:
                    package.writestr(name, b'x')
                with self.assertRaises(ValueError):
                    unpack(archive, root/f'out{i}', 'translation_zh.md')
            archive = root/'link.paper'
            with zipfile.ZipFile(archive, 'w') as package:
                info = zipfile.ZipInfo('attachments/link')
                info.external_attr = 0o120777 << 16
                package.writestr(info, 'outside')
            with self.assertRaisesRegex(ValueError, 'symlink'):
                unpack(archive, root/'link', 'translation_zh.md')
            platform = self.platform(root)
            with self.assertRaises(ValueError):
                platform.snapshot('../escape')

    def test_retention_expires_at_60_days_and_respects_recent_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            now = time.time()
            for name, days in [('old', 61), ('recent', 59), ('active', 61), ('excluded', 61)]:
                directory = root/name
                directory.mkdir()
                file = directory/'note'
                file.write_text('data')
                stamp = now-days*86400
                os.utime(file, (stamp, stamp))
                os.utime(directory, (stamp, stamp))
            os.utime(root/'active/note', (now, now))
            prune_temporary(root, exclude=(root/'excluded',), now=now)
            self.assertEqual(RETENTION_DAYS, 60)
            self.assertFalse((root/'old').exists())
            for name in ('recent', 'active', 'excluded'):
                self.assertTrue((root/name).exists())


class ServiceHttpTests(unittest.TestCase):
    def test_full_workflow_uses_paper_without_retrieval_state(self):
        from paper2md_cli import prepare, finalize, validate_job
        from tests.test_validate_paper import write_one_page_pdf
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = cli_tests.Paper2mdCliTests().settings(root, 'translation_zh.md')
            settings.source.write_text('[paths]\nschema = "'+str(ROOT/'references/paper-map.schema.json')+'"\n')
            platform = FilePlatform(settings.paths.vault_root, settings.paths.papers_vault_path, root/'cache', 'translation_zh.md')
            server = make_server(platform, 't'*40, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f'http://127.0.0.1:{server.server_port}'
            settings = replace(settings, runtime=RuntimeSettings('wsl-service'),
                               bridge=BridgeSettings(token='t'*40, service_url=url))
            try:
                self.assertEqual(ServiceClient(url, 't'*40).request('/health')['protocol'], 'paper-v2')
                with self.assertRaisesRegex(RuntimeError, '401'):
                    ServiceClient(url, 'wrong').request('/health')
                with patch('windows_service.zotero_request', return_value={'status': 200}) as proxy:
                    self.assertEqual(ServiceClient(url, 't'*40).request('/zotero', {'kind':'zotero'})['status'], 200)
                    proxy.assert_called_once()
                pdf = root/'input.pdf'
                write_one_page_pdf(pdf)
                info = root/'metadata.json'
                info.write_text(json.dumps({'title':'World Models','authors':['Alice Smith'],'year':2026}))
                job = prepare(pdf, info, settings)
                body = '# World Models\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n'
                (job/'bundle/paper.md').write_text(body)
                target = Path(finalize(job, settings, agent_reviewed=True))
                self.assertTrue(job.exists())
                archive = retrieve(settings, 'WorldModelssmith2026')
                self.assertEqual(archive.suffix, '.paper')
                self.assertFalse((archive.parent/'retrieval.json').exists())
                with self.assertRaises(FileExistsError):
                    retrieve(settings, 'WorldModelssmith2026')
                bundle = unpack(archive, root/'edit', settings.paths.translation_filename)
                self.assertEqual(validate_job(bundle, settings, existing=True), bundle)
                (bundle/'translation_zh.md').write_text(body.replace('Body.', '正文。'))
                updated = update_job(settings, bundle, paper_id=archive.stem, translation_only=True, agent_reviewed=True)
                self.assertEqual(updated, str(target))
                self.assertEqual((target/'paper.md').read_text(), body)
                self.assertIn('translation_zh.md', (target/'_paper-index.md').read_text())
                pack(bundle, root/'WorldModelssmith2026.paper')
                update_job(settings, root/'WorldModelssmith2026.paper', approved=True, agent_reviewed=True)
                self.assertFalse((root/'edit/retrieval.json').exists())
                self.assertEqual(import_paper(settings, archive), str(target))
                exported = export_windows(settings, root/'exported')
                with zipfile.ZipFile(exported) as package:
                    self.assertIn('paper_bundle.py', package.namelist())
                # Verify the export is self contained, without the source checkout.
                import subprocess
                result = subprocess.run([sys.executable, '-c', 'import windows_service'], cwd=root/'exported', capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_zip_crc_corruption_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = bundle_at(root/'bundle')
            archive = root/'corrupt.paper'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_STORED) as package:
                for path in bundle.rglob('*'):
                    if path.is_file():
                        package.write(path, path.relative_to(bundle).as_posix())
            data = archive.read_bytes()
            self.assertIn(b'# Paper', data)
            archive.write_bytes(data.replace(b'# Paper', b'# Wrong', 1))
            with self.assertRaises(zipfile.BadZipFile):
                unpack(archive, root/'unpacked', 'translation_zh.md')

    def test_service_url_restrictions(self):
        for url in ('http://8.8.8.8:23121', 'http://user:pass@127.0.0.1:23121', 'http://0.0.0.0:23121'):
            with self.assertRaises(ValueError):
                validate_service_url(url)
        validate_service_url('http://127.0.0.1:23121')


class LocalLibraryTests(unittest.TestCase):
    def test_single_host_retrieves_and_updates_with_the_same_paper_check(self):
        from paper2md_cli import prepare, finalize, validate_job
        from paper_library import Conflict as LibraryConflict
        from tests.test_validate_paper import write_one_page_pdf
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = cli_tests.Paper2mdCliTests().settings(root, 'translation_zh.md')
            settings.source.write_text('[paths]\nschema = "'+str(ROOT/'references/paper-map.schema.json')+'"\n')
            pdf = root/'input.pdf'
            write_one_page_pdf(pdf)
            info = root/'metadata.json'
            info.write_text(json.dumps({'title':'World Models','authors':['Alice Smith'],'year':2026}))
            job = prepare(pdf, info, settings)
            body = '# World Models\n\n## Abstract\n\nBody.\n\n## References\n\n1. Reference.\n'
            (job/'bundle/paper.md').write_text(body)
            with patch('service_client.client_for', side_effect=AssertionError('contacted the file service')):
                target = Path(finalize(job, settings, agent_reviewed=True))
                archive = retrieve(settings, 'WorldModelssmith2026')
                bundle = unpack(archive, root/'edit', settings.paths.translation_filename)
                self.assertEqual(validate_job(bundle, settings, existing=True), bundle)
                (bundle/'translation_zh.md').write_text(body.replace('Body.', '正文。'))
                (bundle/'paper.md').write_text(body.replace('Body.', 'Edit.'))
                updated = update_job(settings, bundle, paper_id=archive.stem, translation_only=True, agent_reviewed=True)
                self.assertEqual(updated, str(target))
                self.assertEqual((target/'paper.md').read_text(), body)
                self.assertIn('正文', (target/'translation_zh.md').read_text())
                self.assertIn('translation_zh.md', (target/'_paper-index.md').read_text())
                with self.assertRaisesRegex(ValueError, 'agent-reviewed'):
                    update_job(settings, bundle, paper_id=archive.stem, approved=True)
                update_job(settings, bundle, paper_id=archive.stem, approved=True, agent_reviewed=True)
                self.assertEqual((target/'paper.md').read_text(), body.replace('Body.', 'Edit.'))
                self.assertEqual(import_paper(settings, archive), str(target))
                (bundle/'paper.pdf').write_bytes((bundle/'paper.pdf').read_bytes() + b'\n')
                with self.assertRaises(LibraryConflict):
                    update_job(settings, bundle, paper_id=archive.stem, approved=True, agent_reviewed=True)
            self.assertEqual((target/'paper.md').read_text(), body.replace('Body.', 'Edit.'))


if __name__ == '__main__':
    unittest.main()
