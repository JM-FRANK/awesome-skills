#!/usr/bin/env python3
"""Validate Markdown resources and package a self-contained ZIP."""
import argparse
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from urllib.parse import unquote, urlsplit
import zipfile


IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg'}


def local_path(target):
    """Resolve only portable, bundle-relative URL paths."""
    url = urlsplit(target)
    if url.scheme or url.netloc:
        raise ValueError(f'Expected a relative resource path: {target}')
    decoded = unquote(url.path)
    path = PurePosixPath(decoded)
    if (not decoded or path.is_absolute() or '..' in path.parts
            or '\\' in decoded or ':' in decoded or '\x00' in decoded):
        raise ValueError(f'Unsafe resource path: {target}')
    return path.as_posix()


def ast_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from ast_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from ast_nodes(child)


def validate(bundle):
    bundle = Path(bundle)
    if bundle.is_symlink():
        raise ValueError('Bundle must not be a symlink')
    if not (bundle / 'document.md').is_file():
        raise ValueError('Missing document.md')
    allowed = {'document.md', 'manifest.json', 'attachments'}
    for path in bundle.iterdir():
        if path.name not in allowed:
            raise ValueError(f'Unexpected bundle entry: {path.name}')
    for path in bundle.rglob('*'):
        if path.is_symlink():
            raise ValueError(f'Symlinks are not supported: {path}')
    attachments = bundle / 'attachments'
    if not attachments.is_dir():
        raise ValueError('Missing attachments directory (may be empty)')
    assets = []
    for path in sorted(attachments.rglob('*')):
        if path.is_file():
            rel = path.relative_to(bundle).as_posix()
            if path.suffix.lower() not in IMAGE_SUFFIXES or not path.stat().st_size:
                raise ValueError(f'Expected a nonempty image: {rel}')
            # Check names as well as references, including unused attachments.
            if local_path(rel) != rel:
                raise ValueError(f'Attachment filename is not URL-safe: {rel}')
            assets.append(rel)

    text = (bundle / 'document.md').read_text(encoding='utf-8')
    if not text.strip():
        raise ValueError('document.md is empty')
    parsed = subprocess.run(['pandoc', '--from=markdown', '--to=json'], input=text,
                            capture_output=True, text=True, check=True)
    for node in ast_nodes(json.loads(parsed.stdout)):
        kind = node.get('t')
        if kind in {'RawBlock', 'RawInline'}:
            raise ValueError('Use Markdown or image attachments instead of raw HTML/TeX')
        if kind not in {'Image', 'Link'}:
            continue
        target = node['c'][-1][0]
        url = urlsplit(target)
        if kind == 'Link' and url.scheme in {'http', 'https', 'mailto', 'tel'}:
            continue
        if kind == 'Link' and target.startswith('#'):
            continue
        relative = local_path(target)
        if relative not in {'document.md', *assets}:
            raise ValueError(f'Missing or unsupported local resource: {target}')
        if kind == 'Image':
            if relative not in assets:
                raise ValueError(f'Image must refer to attachments/: {target}')

    manifest = {'format': 'pdf2md', 'version': 1, 'markdown': 'document.md',
                'attachments': assets}
    return manifest


def pack(bundle, output):
    bundle, output = Path(bundle).absolute(), Path(output).absolute()
    if bundle.is_symlink():
        raise ValueError('Bundle must not be a symlink')
    bundle = bundle.resolve()
    if output.is_relative_to(bundle) or output.resolve().is_relative_to(bundle):
        raise ValueError('ZIP output must be outside the bundle directory')
    if output.exists() or output.is_symlink():
        raise FileExistsError(f'Output already exists: {output}')
    manifest = validate(bundle)
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidentally overwriting an existing delivery.
    archive = zipfile.ZipFile(output, mode='x', compression=zipfile.ZIP_DEFLATED)
    try:
        with archive:
            for name in ['document.md', *manifest['attachments']]:
                archive.write(bundle / name, name)
            archive.writestr('attachments/', '')
            archive.writestr('manifest.json', manifest_text)
        (bundle / 'manifest.json').write_text(manifest_text, encoding='utf-8')
    except BaseException:
        output.unlink()
        raise
    return {'output': str(output), 'manifest': manifest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['validate', 'pack'])
    parser.add_argument('bundle', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.action == 'pack':
        if args.output is None:
            parser.error('pack requires --output')
        result = pack(args.bundle, args.output)
    else:
        if args.output is not None:
            parser.error('--output is only used by pack')
        result = {'valid': True, 'manifest': validate(args.bundle)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
