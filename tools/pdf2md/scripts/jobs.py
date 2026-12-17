#!/usr/bin/env python3
"""Submit, inspect, resume and export PDF conversion tasks."""
import argparse
import contextlib
import filecmp
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
from draft_dir import check_input, finalize_result, result_manifest, save_json


def run_root():
    return Path(os.environ.get('PDF2MD_RUN_ROOT', ROOT / '.run')).expanduser().resolve()


def task_directory(task_id):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', task_id):
        raise ValueError('Invalid conversion task ID')
    return run_root() / task_id


def task_status(task_id):
    directory = task_directory(task_id)
    task = json.loads((directory / 'task.json').read_text())
    state_file = directory / 'conversion-state.json'
    if state_file.exists():
        state = json.loads(state_file.read_text())
        task['phase'] = state['phase']
        task['backend_job_id'] = state.get('job_id')
    else:
        task['phase'] = 'created'
    manifest = directory / 'result.json'
    task['result_available'] = manifest.exists() and task['phase'] == 'complete'
    return task


def submit(pdf, engine, task_id=None, channel=None, options=None):
    options = options or {}
    task_id = task_id or uuid.uuid4().hex
    directory = task_directory(task_id)
    if directory.exists():
        task = json.loads((directory / 'task.json').read_text())
        if task['engine'] != engine or (channel and channel != task['channel']):
            raise ValueError('Task ID already belongs to another conversion')
        check_input(pdf, directory)
        return resume(task_id, options)
    name = channels.active(channel)
    scope = channels.load(name).scope(engine, options)
    directory.mkdir(parents=True)
    shutil.copy2(pdf, directory / 'input.pdf')
    save_json(directory / 'task.json', {'task_id': task_id, 'engine': engine, 'channel': name, 'scope': scope})
    print('task_id: ' + task_id, file=sys.stderr, flush=True)
    return _run('submit', task_id, options)


def resume(task_id, options=None):
    if task_status(task_id).get('phase') == 'complete':
        result_manifest(task_directory(task_id))
        return task_status(task_id)
    return _run('resume', task_id, options or {})


def _run(action, task_id, options):
    directory = task_directory(task_id)
    task = json.loads((directory / 'task.json').read_text())
    channel = channels.load(task['channel'])
    # Channel progress goes to stderr; stdout is one machine-readable receipt.
    with contextlib.redirect_stdout(sys.stderr):
        if action == 'submit':
            channel.submit(directory / 'input.pdf', directory, task['engine'], task['scope'], options)
        else:
            channel.resume(directory, task['engine'], task['scope'], options)
    return task_status(task_id)


def export(task_id, output):
    directory = task_directory(task_id)
    state = task_status(task_id)
    if not state['result_available']:
        raise ValueError('Conversion result is not ready; resume the original task')
    manifest = result_manifest(directory)
    output.mkdir(parents=True, exist_ok=True)
    pending = []
    for artifact in manifest['files']:
        source = directory / artifact['path']
        target = output / artifact['path']
        if target.exists():
            if not filecmp.cmp(source, target, shallow=False):
                raise ValueError('Export destination contains a different artifact: ' + artifact['path'])
        else:
            pending.append((source, target))
    for source, target in pending:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    save_json(output / 'pdf2md-result.json', dict(manifest, task_id=task_id))
    return {'task_id': task_id, 'phase': 'exported', 'markdown': 'markdown.md', 'files': len(manifest['files'])}


def adopt(source, pdf, task_id, engine):
    """Register a conversion produced by other means as a completed task."""
    directory = task_directory(task_id)
    if directory.exists():
        check_input(pdf, directory)
        return task_status(task_id)
    markdown = source / 'markdown.md'
    if not markdown.is_file() or not markdown.read_text(encoding='utf-8').strip():
        raise ValueError('Adopted directory needs a non-empty markdown.md')
    shutil.copytree(source, directory)
    shutil.copy2(pdf, directory / 'input.pdf')
    save_json(directory / 'task.json', {'task_id': task_id, 'engine': engine, 'channel': 'external', 'scope': {}})
    save_json(directory / 'conversion-state.json', {'engine': engine, 'phase': 'complete'})
    finalize_result(directory)
    return task_status(task_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['submit', 'resume', 'status', 'export', 'check', 'check-local', 'adopt'])
    parser.add_argument('target', nargs='?')
    parser.add_argument('--engine', choices=['mineru', 'marker'], default='mineru')
    parser.add_argument('--job', help='Caller-assigned conversion task ID')
    parser.add_argument('--channel', choices=sorted(channels.NAMES), help='Default: PDF2MD_CHANNEL, then mineru-cloud')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--input', type=Path, help='Original PDF of an adopted conversion')
    args = parser.parse_args()
    options = {}
    if args.action == 'check-local':
        channels.load(channels.active(args.channel)).check_local()
        result = {'compatible': True, 'channel': channels.active(args.channel)}
    elif args.action == 'check':
        result = channels.load(channels.active(args.channel)).check(args.engine, options)
    else:
        if not args.target:
            parser.error('target is required')
        if args.action == 'submit':
            result = submit(Path(args.target).resolve(), args.engine, args.job, args.channel, options)
        elif args.action == 'adopt':
            if not args.input or not args.job:
                parser.error('adopt requires --input and --job')
            result = adopt(Path(args.target).resolve(), args.input.resolve(), args.job, args.engine)
        elif args.action == 'resume':
            result = resume(args.target, options)
        elif args.action == 'status':
            result = task_status(args.target)
        else:
            if not args.output:
                parser.error('export requires --output')
            result = export(args.target, args.output.resolve())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
