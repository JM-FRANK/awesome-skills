# Persistence Contract

Read this file only when creating or repairing run artifacts, performing preflight, deciding resume, preserving failure evidence, cleaning intermediates, or applying retention. Return to [SKILL.md](../SKILL.md) afterward.

## Layout And Write Order

Use repository-scoped subject-local state:

```text
<subject>/.workflow-runs/<run-id>/
├── run-manifest.json
├── operation-log.json
├── source-index.json
├── validation-report-schema-v3.json
└── generated/
```

Resolve subject, entry, admitted sources, destinations, style, `note_name`, and outputs; finish ambiguity and non-overwrite preflight; compute settings/style/material hashes; create the run directory; atomically write the `in_progress` manifest and planned operation log; only then move, copy, extract, or write the raw note.

Write strict UTF-8 JSON without comments or trailing commas. Keep persistent evidence outside `generated/`.

## Deterministic Artifact Tool

Do not hand-author run JSON. Initialize a run from a compact request file:

```json
{
  "run_id": "202608120900-subject-l01",
  "entry_id": "L01",
  "note_name": "SUBJECT_L01、Topic",
  "sources": [
    {
      "id": "source-01",
      "from": "SUBJECT/incoming/source.pdf",
      "to": "SUBJECT/sources/L01/source.pdf",
      "role": "slides"
    }
  ]
}
```

```bash
python3 .agents/skills/generate-note-from-sources/scripts/run_artifact_tool.py init \
  --repo-root . --subject SUBJECT --request-file request.json
```

The tool validates settings/style, naming, paths, collisions, destinations, source hashes, and run ID before writing. It creates `generated/`, `run-manifest.json`, and `operation-log.json` without overwrite. New sources carry `inspection_pending` until `record-inspection` replaces it; `build-index` rejects pending inspections.

After externally performing each planned move or copy, record its verified result:

```bash
python3 .agents/skills/generate-note-from-sources/scripts/run_artifact_tool.py record-operation \
  --repo-root . --run-dir SUBJECT/.workflow-runs/RUN-ID \
  --source-id source-01 --result completed

python3 .agents/skills/generate-note-from-sources/scripts/run_artifact_tool.py record-inspection \
  --repo-root . --run-dir SUBJECT/.workflow-runs/RUN-ID \
  --source-id source-01 --status inspected
```

Supply only semantic mapping data after writing the raw note:

```json
{
  "file_mapping": {
    "status": "mapped",
    "evidence": [
      {
        "source_id": "source-01",
        "locators": [{"kind": "page_range", "start": 1, "end": 3}]
      }
    ],
    "source_gap": null
  }
}
```

```bash
python3 .agents/skills/generate-note-from-sources/scripts/run_artifact_tool.py build-index \
  --repo-root . --run-dir SUBJECT/.workflow-runs/RUN-ID \
  --mapping-file mapping.json
```

The tool fills schema/skill/run/output/source fields and the raw-note `hash16`; optional `block_mappings` and `checks` may be included in the mapping file. It validates the complete index before non-overwriting creation. Use `fail --status failed|abandoned --code CODE --message MESSAGE` for terminal failure preservation. Final completion remains exclusively owned by `validate_run_schema_v3.py --finalize`.

## Manifest

The v3 manifest records `schema_version`, `skill`, `run_id`, `subject`, `entry_id`, `status`, `started_at`, `completed_at`, `settings`, `style`, `sources`, `outputs`, and `failure`. Settings/style records contain canonical repository-relative paths and lowercase SHA-256 values. Outputs contain `note_name`, `raw_note`, and `refined_note`.

Preserve the v2 source object fields and meanings: `id`, `path`, `sha256`, `role`, `inspection_status`, and `inspection_reason`. Do not add role enums or lineage rules here.

## Operation Log

Record schema/skill/run ID, preflight outputs with `existed_before: false`, protected settings/style hashes, and exactly one operation per admitted source. Each operation records source ID, action, from/to paths, pre-operation SHA-256, destination preexistence, status, completion time, and failure/reason fields when applicable.

Use `planned`, `completed`, `failed`, or `not_required`. Completed requires a timezone-aware completion time; failed requires failure; not-required requires a reason. Use `not_required` with `already_at_destination` when a source is already at its final path. Never move a file onto itself.

The operation action must equal settings. With filename preservation enabled, from/to basenames must match. No destination or raw/refined output may have existed before the run. The settings and style hashes must remain unchanged.

## Resume, Cleanup, And Retention

Resume only when skill, status, settings path/hash, style path/hash, source paths/hashes, `note_name`, raw path, and refined path still match. Otherwise create a new run ID. Never rewrite a completed v2 or v3 run.

Delete only reproducible intermediates inside the current run's `generated/`. Source views are a mandatory short-lived cache: remove the exact `generated/source-views/` child after recorded inspection and source use, regardless of the broader post-success cleanup preference. Apply every other cleanup only when settings permit. Retain sources, notes, settings, style, manifest, operation log, source index, validation report, mappings, checks, and non-reproducible failure evidence.

Set failed/abandoned status without erasing evidence. Never clear failure through finalization.

See [Evidence Mapping](evidence-mapping.md) for source-index details and [Validation Contract](validation-contract.md) for state/finalization rules.
