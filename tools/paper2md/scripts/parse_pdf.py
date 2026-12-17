#!/usr/bin/env python3
"""Request a PDF draft from pdf2md and export it into a paper job.

One paper has one conversion task; its ID is kept next to the exported draft."""
import argparse
import filecmp
import json
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import unquote

from citation_syntax import mask_verbatim
from paper2md_config import load_settings

REFERENCE = 'pdf2md-task.json'


def jobs(settings, *arguments):
    """Run one pdf2md task command and return its JSON receipt."""
    command = [sys.executable, str(settings.parser.pdf2md_root / 'scripts/jobs.py'), *map(str, arguments)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.stderr:
        print(result.stderr, end='', file=sys.stderr)
    if result.returncode:
        raise RuntimeError(result.stdout.strip() or 'pdf2md command failed; keep the task reference and resume')
    return json.loads(result.stdout)


IMAGE = re.compile(
    r'(?<!\\)!\[(?:\\.|[^\]\\\n])*\]\(\s*(?:<(?P<angle>[^>\n]+)>|(?P<plain>(?:[^()\s]|\([^()\n]*\))+))'
    r"""(?:\s+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"""
)


def stage_draft(output):
    """Install only images linked by the exported Markdown, after checking all conflicts."""
    manifest = json.loads((output / 'pdf2md-result.json').read_text())
    images = {Path(item['path']) for item in manifest['files']
              if Path(item['path']).suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg'}}
    bundle = output.parent / 'bundle'
    attachments = bundle / 'attachments'
    paper = bundle / 'paper.md'
    if bundle.is_symlink() or attachments.is_symlink():
        raise ValueError('Bundle and attachments must be regular directories')
    original = (output / 'markdown.md').read_bytes().decode('utf-8')
    selected = {}
    parts = []
    cursor = 0
    # Match inline images only, preserving the alt text, optional title and line endings.
    for match in IMAGE.finditer(mask_verbatim(original)):
        start, end = match.span('angle' if match['angle'] else 'plain')
        link = original[start:end]
        path = Path(unquote(link))
        source = output / path
        if (path.is_absolute() or '..' in path.parts or path not in images
                or unquote(link.rsplit('/', 1)[-1]) != path.name
                or not source.resolve().is_relative_to(output.resolve()) or not source.is_file()):
            raise ValueError(f'Missing or invalid exported image: {path}')
        key = path.name.casefold()
        if selected.setdefault(key, path) != path:
            raise ValueError(f'Duplicate image name: {path.name}')
        parts.extend((original[cursor:start], 'attachments/' + link.rsplit('/', 1)[-1]))
        cursor = end
    markdown = (''.join(parts) + original[cursor:]).encode('utf-8')
    if paper.is_symlink() or (paper.exists() and paper.read_bytes() != markdown):
        raise ValueError(f'Refusing to overwrite edited paper: {paper}')
    existing = {p.name.casefold(): p for p in attachments.iterdir()} if attachments.exists() else {}
    pending = []
    for key, path in selected.items():
        target = attachments / path.name
        source = output / path
        if key not in existing:
            pending.append((source, target))
        elif existing[key] != target or target.is_symlink() or not filecmp.cmp(source, target, shallow=False):
            raise ValueError(f'Conflicting attachment: {target}')
    attachments.mkdir(parents=True, exist_ok=True)
    for source, target in pending:
        with source.open('rb') as src, target.open('xb') as dst:
            shutil.copyfileobj(src, dst)
    if not paper.exists():
        with paper.open('xb') as dst:
            dst.write(markdown)
    return {'paper': str(paper), 'copied': len(pending), 'reused': len(selected) - len(pending),
            'skipped': len(images) - len(selected)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path, nargs='?')
    parser.add_argument('output', type=Path, nargs='?', help='draft export directory inside the paper job')
    parser.add_argument('--settings', type=Path, default=Path(__file__).resolve().parents[1] / '.paper2md.setting.toml')
    parser.add_argument('--check-platform', action='store_true', help="check pdf2md's active conversion channel")
    parser.add_argument('--resume', action='store_true', help='continue the recorded task')
    parser.add_argument('--status', action='store_true', help='read the recorded task state')
    args = parser.parse_args()
    settings = load_settings(args.settings)
    engine = settings.parser.engine
    if args.check_platform:
        if args.pdf or args.output or args.resume or args.status:
            parser.error('--check-platform takes no other argument')
        print(json.dumps(jobs(settings, 'check', '--engine', engine)))
        return 0
    if args.pdf is None or args.output is None:
        parser.error('pdf and output are required')
    pdf, output = args.pdf.resolve(), args.output.resolve()
    if not pdf.is_file():
        parser.error('PDF does not exist')
    if not output.parent.is_relative_to(settings.paths.work.resolve()) or output.name == 'bundle':
        parser.error('Draft exports must stay inside paths.work and outside the bundle')
    reference = output / REFERENCE
    if not reference.exists():
        if args.status or args.resume:
            parser.error('No recorded conversion task in ' + str(output))
        output.mkdir(parents=True, exist_ok=True)
        reference.write_text(json.dumps({'task_id': uuid.uuid4().hex, 'engine': engine}, indent=2) + '\n')
    task = json.loads(reference.read_text())
    if task['engine'] != engine:
        raise ValueError('The recorded task used another engine: ' + task['engine'])
    if args.status:
        print(json.dumps(jobs(settings, 'status', task['task_id'])))
        return 0
    # submit continues a task that already exists, so one command serves the first run and every retry.
    jobs(settings, 'submit', pdf, '--engine', engine, '--job', task['task_id'])
    jobs(settings, 'export', task['task_id'], '--output', output)
    print(json.dumps(stage_draft(output), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
