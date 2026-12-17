# First Run

Read this file only when initializing or migrating subject settings or `.note-style.json`. Return to [SKILL.md](../SKILL.md) after initialization. First Run must not move materials, create run artifacts, or generate a note.

## Consolidated Proposal

Resolve and present once:

```text
repository_root:
subject_root:
settings:
  path:
  schema_version:
  skill:
paths:
  sources_root:
  notes_root:
  run_root:
  style_file:
  style_action:
  template_note:
naming:
  source_directory_pattern:
  note_name_pattern:
  raw_note_suffix:
material_handling:
  action:
  preserve_filenames:
  collision_policy:
evidence_mapping:
  block_level_enabled:
cleanup:
  delete_generated_intermediates_after_success:
```

Use defaults `move`, `true`, `block`, `_generated`, `false`, and `<subject>/.note-style.json`. Ask once for unresolved choices. Make zero writes until the complete proposal is confirmed.

## Settings V3

Write only `<subject>/.source-note-settings.json`:

```json
{
  "schema_version": 3,
  "skill": "generate-note-from-sources",
  "subject_root": "SUBJECT",
  "paths": {
    "sources_root": "SUBJECT/sources",
    "notes_root": "SUBJECT",
    "run_root": "SUBJECT/.workflow-runs",
    "style_file": "SUBJECT/.note-style.json",
    "template_note": null
  },
  "naming": {
    "source_directory_pattern": "^[^/]+$",
    "note_name_pattern": "^.+$",
    "raw_note_suffix": "_generated"
  },
  "material_handling": {
    "action": "move",
    "preserve_filenames": true,
    "collision_policy": "block"
  },
  "evidence_mapping": {
    "block_level_enabled": false
  },
  "cleanup": {
    "delete_generated_intermediates_after_success": false
  }
}
```

Require every shown field. Validate paths and naming using [Naming And Title](naming-and-title.md). The material action is a standing authorization for later runs and is never executed during First Run.

## Style Initialization

Create `.note-style.json` only after confirmation and only with:

```json
{
  "schema_version": 1,
  "presentation": {},
  "processing": {}
}
```

Do not insert content-type defaults. Follow [Note Style JSON](note-style-json.md) for legacy handling.

## Touch-Only Migration

Migrate only the subject actually being used. Never migrate historical run artifacts or scan the repository for migrations.

Convert v2 naming automatically only when it is exactly `^.+_generated\\.md$` and `^.+\\.md$`; replace it with `note_name_pattern: ^.+$` and literal `raw_note_suffix: _generated`. For customized v2 regex, accept only an anchored shared base plus the literal `_generated` suffix. Show the exact proposed `note_name_pattern` and make zero writes until a reviewed plan is rerun with `--confirm-custom-naming`; block every other custom form.

Never semantically convert, delete, rename, or overwrite `.note-style.md`. If JSON is absent and Markdown exists, propose migration and make zero writes. If both exist, JSON is authoritative for v3 and Markdown remains untouched.

## Deterministic Migration Tool

Use the repository-scoped tool to inventory and plan before writing:

```bash
python3 .agents/skills/generate-note-from-sources/scripts/migrate_subject_v3.py \
  plan --repo-root . --subject SUBJECT
```

When legacy Markdown exists, assign every detected level-two section explicitly to `presentation` or `processing`, then rerun `plan`. The tool never infers section meaning:

```bash
python3 .agents/skills/generate-note-from-sources/scripts/migrate_subject_v3.py \
  apply --repo-root . --subject SUBJECT \
  --presentation-section "Presentation Heading" \
  --processing-section "Processing Heading" \
  --confirm
```

The tool preserves exact legacy section Markdown as a heading-keyed object so `note_style_tool.py list` can expose section names without values and `extract` can load one section at a time. It records the legacy path and SHA-256 and never deletes the Markdown file. It creates missing v3 settings/style without overwrite, migrates exact default v2 naming automatically or a confirmed decomposable custom pair, inventories existing notes and source/run directories, classifies historical runs by manifest schema, warns about raw/refined naming gaps, and never renames notes or rewrites historical runs. `apply` requires a complete ready plan and explicit `--confirm`.

For a decomposable custom v2 naming pair, first review the proposed v3 pattern in blocked `plan` output, then add `--confirm-custom-naming` to both the final plan and apply commands. This flag confirms only the exact structural decomposition; it does not allow arbitrary regex rewriting.

## Finish

Create only confirmed subject directories, atomically write and validate settings, create the minimal style file when confirmed, then stop unless the request also includes a note run.
