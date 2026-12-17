"""Conversion channels: each module reaches an engine and fills a task directory.

A channel provides check_local(), check(engine, options), scope(engine, options),
submit(pdf, task_dir, engine, scope, options) and resume(task_dir, engine, scope, options).
It keeps `conversion-state.json` in the task directory, with `phase` ending at
`complete`, and leaves a draft directory that draft_dir.finalize_result accepts.
"""
import importlib
import os

NAMES = {'mineru-cloud': 'mineru_cloud'}


def active(name=None):
    return name or os.environ.get('PDF2MD_CHANNEL') or 'mineru-cloud'


def load(name):
    if name not in NAMES:
        raise ValueError('Unknown channel: ' + name + '; available: ' + ', '.join(sorted(NAMES)))
    return importlib.import_module('channels.' + NAMES[name])
