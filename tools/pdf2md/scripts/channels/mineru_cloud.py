"""Channel mineru-cloud: the hosted MinerU API. One batch per task, never resubmitted."""
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from draft_dir import finalize_result, save_json, wait_for

STATE = 'conversion-state.json'


def _settings():
    token = os.environ.get('MINERU_API_TOKEN')
    if not token:
        raise RuntimeError('Set MINERU_API_TOKEN for the mineru-cloud channel')
    return {'token': token,
            'base': os.environ.get('MINERU_API_BASE', 'https://mineru.net/api/v4').rstrip('/'),
            'poll': int(os.environ.get('MINERU_POLL_SECONDS', '5')),
            'timeout': int(os.environ.get('MINERU_TIMEOUT_SECONDS', '900'))}


def _curl():
    executable = shutil.which(os.environ.get('MINERU_CURL', 'curl'))
    if not executable:
        raise RuntimeError('The mineru-cloud channel requires curl; set MINERU_CURL to its command')
    return executable


def _engine(engine):
    if engine != 'mineru':
        raise ValueError('The mineru-cloud channel supports only the mineru engine')


def check_local():
    _curl()


def check(engine, options):
    """Report configuration only; contacting the API would need a batch."""
    _engine(engine)
    _settings()
    _curl()
    return {'compatible': True, 'channel': 'mineru-cloud', 'backend_readiness': 'not_checked'}


def scope(engine, options):
    _engine(engine)
    _settings()
    return {'model': os.environ.get('MINERU_MODEL', 'vlm')}


def _api(url, token, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method='POST' if data else 'GET', headers={
        'Authorization': 'Bearer ' + token, 'Accept': 'application/json', 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.load(response)
    if result.get('code') != 0:
        raise RuntimeError(result.get('msg', 'MinerU API request failed'))
    return result['data']


def _upload(pdf, url):
    # Stream through stdin so any curl, including one on another host OS, can read the file.
    with pdf.open('rb') as source:
        done = subprocess.run([_curl(), '--fail', '--silent', '--show-error', '--connect-timeout', '30',
                               '--max-time', '600', '-X', 'PUT', '-T', '-', url], stdin=source, check=False)
    if done.returncode:
        # The command line holds the signed upload URL; report only the exit code.
        raise RuntimeError(f'MinerU upload failed (curl exit {done.returncode}); resume this task')


def _result(data):
    result = data.get('extract_result', data.get('extract_results'))
    if isinstance(result, list):
        return result[0]
    if isinstance(result, dict):
        return result
    raise RuntimeError('MinerU returned no extraction result')


def submit(pdf, task_dir, engine, saved, options):
    resume(task_dir, engine, saved, options)


def resume(task_dir, engine, saved, options):
    _engine(engine)
    settings = _settings()
    state_path = task_dir / STATE
    pdf = task_dir / 'input.pdf'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'engine': engine, 'phase': 'new'}
    if state['phase'] == 'complete':
        return
    if state['phase'] == 'new':
        data = _api(settings['base'] + '/file-urls/batch', settings['token'], {
            'files': [{'name': 'input.pdf', 'data_id': task_dir.name}], 'model_version': saved['model'],
            'enable_formula': True, 'enable_table': True, 'language': 'en'})
        # The batch identity is saved before any upload so a retry continues this batch.
        state.update(phase='allocated', job_id=data['batch_id'], file_url=data['file_urls'][0])
        save_json(state_path, state)
    if state['phase'] == 'allocated':
        _upload(pdf, state['file_url'])
        state.pop('file_url')
        state['phase'] = 'uploaded'
        save_json(state_path, state)
    archive = task_dir / 'mineru-result.zip'
    if state['phase'] == 'uploaded':
        def fetch():
            return _result(_api(settings['base'] + '/extract-results/batch/' + state['job_id'], settings['token']))
        try:
            result = wait_for(fetch, lambda value: value.get('state') not in {'done', 'failed'},
                              timeout=settings['timeout'], interval=settings['poll'],
                              on_change=lambda value: print('MinerU batch ' + state['job_id'] + ': '
                                                            + str(value.get('state')), file=sys.stderr, flush=True))
        except TimeoutError as error:
            raise RuntimeError('Polling timeout; resume this task') from error
        if result['state'] == 'failed':
            state['phase'] = 'failed'
            save_json(state_path, state)
            raise RuntimeError(result.get('err_msg', 'MinerU extraction failed'))
        with urllib.request.urlopen(result['full_zip_url'], timeout=60) as response, archive.open('wb') as target:
            shutil.copyfileobj(response, target)
        state['phase'] = 'downloaded'
        save_json(state_path, state)
    if state['phase'] == 'failed':
        raise RuntimeError('MinerU batch failed; inspect ' + state['job_id'])
    with zipfile.ZipFile(archive) as package:
        for name in package.namelist():
            path = Path(name)
            if path.is_absolute() or '..' in path.parts:
                raise RuntimeError('Unsafe ZIP path')
        package.extractall(task_dir)
    if (task_dir / 'full.md').is_file() and not (task_dir / 'markdown.md').exists():
        (task_dir / 'full.md').rename(task_dir / 'markdown.md')
    finalize_result(task_dir)
    state['phase'] = 'complete'
    save_json(state_path, state)
