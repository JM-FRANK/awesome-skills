#!/usr/bin/env python3
"""Conservative converter-anchor cleanup; unknown syntax is left for review."""
import argparse
from collections import Counter, defaultdict
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote

from citation_syntax import mask_verbatim

PAGE_ID = re.compile(r"page[-_]\d+(?:[-_][A-Za-z0-9]+)*\Z", re.I)
EMPTY_ANCHOR = re.compile(r"<(span|a)\b[^>]*>\s*</\1\s*>", re.I)


class AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.identifier = None
        self.safe = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.identifier = values.get('id') or values.get('name')
        self.safe = (tag in {'span', 'a'} and self.identifier is not None
                     and len(attrs) == 1 and bool(PAGE_ID.fullmatch(self.identifier)))


def protected_text(text):
    masked = mask_verbatim(text)
    for pattern in (r'(?m)^(?: {4}|\t)[^\n]*', r'(`+)[\s\S]*?\1'):
        masked = re.sub(pattern, lambda m: re.sub(r'[^\r\n]', ' ', m.group()), masked)
    # Protect complete balanced image syntax, including links inside alt text.
    chars = list(masked)
    for image in re.finditer(r'!\[', masked):
        cursor, depth = image.end(), 1
        while cursor < len(masked) and depth:
            if masked[cursor] == '\\':
                cursor += 2
                continue
            depth += (masked[cursor] == '[') - (masked[cursor] == ']')
            cursor += 1
        if not depth:
            for index in range(image.start(), cursor):
                if chars[index] not in '\r\n':
                    chars[index] = ' '
    masked = ''.join(chars)
    # Math and Obsidian wikilinks are opaque to this helper.
    for pattern in (r'\$\$[\s\S]*?\$\$', r'(?<!\\)\$[^\n$]*?(?<!\\)\$', r'\[\[[^\n]*?\]\](?!\()'):
        masked = re.sub(pattern, lambda m: re.sub(r'[^\r\n]', ' ', m.group()), masked)
    return masked


def inline_links(masked):
    """Recognize balanced inline links only; reference-style links are not guessed."""
    i = 0
    while i < len(masked):
        if masked[i] != '[' or (i and masked[i - 1] in '!\\'):
            i += 1
            continue
        start, depth = i, 1
        i += 1
        while i < len(masked) and depth and masked[i] != '\n':
            if masked[i] == '\\':
                i += 2
                continue
            depth += (masked[i] == '[') - (masked[i] == ']')
            i += 1
        if depth or not masked.startswith('(', i):
            continue
        label_end = i - 1
        end = masked.find(')', i + 1)
        if end < 0 or '\n' in masked[i:end]:
            continue
        destination = masked[i + 1:end]
        if re.fullmatch(r'#[^\s()]+', destination):
            yield start, end + 1, start + 1, label_end, unquote(destination[1:])
        i = end + 1


def clean(text):
    masked = protected_text(text)
    edits = []
    counts = Counter()
    unresolved = defaultdict(list)
    held = set()
    links = list(inline_links(masked))
    for start, end, label_start, label_end, target in links:
        if not PAGE_ID.fullmatch(target):
            continue
        label = text[label_start:label_end]
        # Preserve the exact visible number/brackets, not a guessed citekey.
        if re.fullmatch(r'\[?\d+(?:\s*[,;–-]\s*\d+)*\]?', label):
            edits.append((start, end, label))
            counts['numeric_page_links_unwrapped'] += 1
        else:
            held.add(target)
            line = text.count('\n', 0, start) + 1
            category = 'semantic_link' if re.search(r'\b(?:fig(?:ure)?|section|table)\b|§', label, re.I) else 'unknown_label'
            unresolved[category].append({'line': line, 'target': target, 'label': label})
    for match in EMPTY_ANCHOR.finditer(masked):
        parser = AnchorParser()
        parser.feed(text[match.start():match.end()])
        if not parser.safe:
            continue
        target = parser.identifier
        # Keep anchors with remaining references, including syntax not handled here.
        remaining_reference = any(unquote(m.group(1)) == target for m in re.finditer(r'\]\(\s*#([^\s)]+)', masked)
                                  if not any(a <= m.start() < b for a, b, _ in edits))
        reference_definition = any(unquote(m.group(1)) == target for m in re.finditer(r'^\s*\[[^\n]+\]:\s*#([^\s]+)', masked, re.M))
        wiki_reference = '#' + target in text and re.search(r'\[\[[^\n]*#' + re.escape(target) + r'(?:\||\]\])', text)
        unknown_reference = any(not any(a <= m.start() < b for a, b, _ in edits)
                                for m in re.finditer(r'#' + re.escape(target) + r'(?![A-Za-z0-9_-])', masked))
        if target in held or remaining_reference or reference_definition or wiki_reference or unknown_reference:
            unresolved['retained_anchor'].append({'line': text.count('\n', 0, match.start()) + 1, 'target': target})
            continue
        replacement = ''.join(char for char in match.group() if char in '\r\n')
        edits.append((match.start(), match.end(), replacement))
        counts['empty_page_anchors_removed'] += 1
    result = text
    for start, end, replacement in sorted(edits, reverse=True):
        result = result[:start] + replacement + result[end:]
    return result, {'changes': dict(counts), 'needs_review': dict(unresolved),
                    'limitations': 'Only empty page-N anchors and numeric inline page links are automated; unknown formats remain unchanged.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paper', type=Path)
    parser.add_argument('--apply', action='store_true', help='edit a job-local draft; default is read-only')
    parser.add_argument('--report', type=Path, help='save grouped review evidence without flooding stdout')
    args = parser.parse_args()
    if args.report and args.report.resolve() == args.paper.resolve():
        parser.error('--report must not overwrite the input paper')
    if args.report and args.report.exists() and args.paper.samefile(args.report):
        parser.error('--report must not overwrite the input paper through a hard link')
    original = args.paper.read_bytes().decode('utf-8')
    updated, report = clean(original)
    if args.apply and updated != original:
        temporary = args.paper.with_name('.' + args.paper.name + '.anchors-tmp')
        temporary.write_bytes(updated.encode('utf-8'))
        temporary.replace(args.paper)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'mode': 'apply' if args.apply else 'dry-run', 'changes': report['changes'],
                      'review_groups': {key: len(value) for key, value in report['needs_review'].items()}}, ensure_ascii=False))


if __name__ == '__main__':
    main()
