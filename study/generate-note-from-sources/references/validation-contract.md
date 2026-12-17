# Validation Contract

Read this file only when validating, finalizing, or repairing schema v3 artifacts. Historical v2 runs continue to use the unchanged v2 validator.

## Canonical Paths And Files

Require settings at `<subject>/.source-note-settings.json`, style at `<subject>/.note-style.json`, and run directory exactly at `<configured-run-root>/<run-id>`. Require existing directories for source, note, run roots and run directory; require ordinary files for style, template, and sources. Never create a missing run directory or report for it.

Normalize backslashes before validating every repository-relative path. Reject absolute/drive paths, NUL, `.`, `..`, empty segments, `//`, repository/subject escape, and symlink escape. The operation-log pre-move `from` path may originate elsewhere in the same repository; persistent paths and destinations remain subject-local.

## State Machine

Allow only `in_progress`, `completed`, `failed`, and `abandoned`. All timestamps are real, timezone-aware ISO 8601 values.

- `in_progress`: null `completed_at` and null `failure`.
- `completed`: non-null completion time at or after start and null failure.
- `failed` or `abandoned`: null completion time and non-empty string/object failure.

`--finalize` changes only a fully valid `in_progress` manifest to completed via atomic replacement. It rejects failed/abandoned without changing the manifest. On completed, it performs read-only idempotent validation and preserves `completed_at`. Validation failure never edits the manifest or clears failure.

## Raw Note And Report

Require non-empty UTF-8 Markdown beginning with closed `---` frontmatter and exactly one unindented top-level scalar `status: raw`. Body, code-block, nested, duplicate, or non-raw status cannot satisfy the gate. The built-in parser intentionally recognizes only the operational top-level scalar; it is not a general YAML parser.

Write `validation-report-schema-v3.json` atomically only in an existing legal run directory. Record schema version, validator filename/SHA-256, checked time, result, errors, and warnings. Emit structured CLI usage errors separately from run validation failures. Catch expected file, encoding, JSON, regex, pointer, timestamp, ZIP/XML, and path errors without hiding programming defects.

Run:

```bash
python3 .agents/skills/generate-note-from-sources/scripts/validate_run_schema_v3.py --repo-root . --run-dir SUBJECT/.workflow-runs/RUN-ID --finalize
```

The completion gate includes immutable settings/style hashes, finished material operations, no preexisting outputs/destinations, exact naming, raw-note/hash/frontmatter integrity, mandatory file-level evidence, configured block behavior, and persistent evidence outside `generated/`.

## Version Boundary

New settings, manifests, source indexes, operation logs, and reports use schema v3. Style independently uses schema 1. Do not modify v2 validator semantics, rewrite completed v2 evidence, or migrate run artifacts. Apply settings migration only when the subject is actually touched; see [First Run](first-run.md).
