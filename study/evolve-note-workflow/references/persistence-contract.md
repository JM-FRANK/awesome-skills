# Evolution Persistence Contract

Read this contract after the scope, Git gate, and eligible sample set pass, and before creating an evolution run. It belongs only to `evolve-note-workflow`.

Write strict UTF-8 JSON without comments or trailing commas. Use repository-relative paths and SHA-256 for files. Use only `in_progress`, `completed`, `failed`, and `abandoned` as run statuses.

## Run Location And Layout

Use the resolved scope:

```text
series/type scope:
<subject>/.workflow-runs/<evolution-run-id>/

repository scope:
<repository-root>/.workflow-runs/<evolution-run-id>/
```

Create this fixed layout:

```text
<evolution-run-id>/
├── evolution-manifest.json
├── sample-selection.json
├── blind-mapping.json
├── metrics.json
├── decision.md
├── reports/
│   └── reviewer-<id>.json
└── generated/
```

Distinguish an evolution run from production runs with both:

- `skill: evolve-note-workflow`;
- `run_kind: evolution`.

Also require `scope.kind` to be `series/type` or `repository`. A future scanner must use the owning skill's adapter and ignore unknown run kinds.

## Evolution Manifest

Write `evolution-manifest.json` with `status: in_progress` before generating baseline or candidate outputs:

```json
{
  "schema_version": 1,
  "skill": "evolve-note-workflow",
  "run_kind": "evolution",
  "run_id": "2026-07-24-coa-style-evolution-01",
  "scope": {
    "kind": "series/type",
    "target": "COA"
  },
  "status": "in_progress",
  "started_at": "2026-07-24T14:00:00+09:00",
  "completed_at": null,
  "baseline": {
    "git_head": "0123456789abcdef0123456789abcdef01234567",
    "generation_skill": {
      "path": ".agents/skills/generate-note-from-sources/SKILL.md",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    },
    "style_files": [
      {
        "path": "COA/.note-style.md",
        "sha256": "123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0"
      }
    ]
  },
  "inputs": {
    "samples": [
      {
        "id": "sample-01",
        "run_manifest": {
          "path": "COA/.workflow-runs/2026-07-24-coa-l05/run-manifest.json",
          "sha256": "23456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef01"
        },
        "source_index": {
          "path": "COA/.workflow-runs/2026-07-24-coa-l05/source-index.json",
          "sha256": "3456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef012"
        },
        "raw_note": {
          "path": "COA/COA_L05_generated.md",
          "sha256": "456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123"
        },
        "refined_note": {
          "path": "COA/COA_L05.md",
          "sha256": "56789abcdef0123456789abcdef0123456789abcdef0123456789abcdef01234"
        }
      }
    ]
  },
  "mutation_target": {
    "path": "COA/.note-style.md",
    "before_sha256": "123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0",
    "candidate_sha256": null
  },
  "artifacts": {
    "sample_selection": "sample-selection.json",
    "blind_mapping": "blind-mapping.json",
    "metrics": "metrics.json",
    "decision": "decision.md",
    "reports": "reports/",
    "generated": "generated/"
  },
  "failure": null
}
```

Require every field shown above. For repository scope, use `scope.kind: repository`, set `scope.target` to the repository-relative root `.`, and use the shared generation Skill as the mutation target.

`git_head` is part of the frozen baseline, not a separate mutable Git-state file.

## Supporting Files

Write each file deterministically:

- `sample-selection.json`: require `schema_version`, `skill`, `run_id`, `scope`, selected sample IDs with selection reasons, and excluded sample IDs with exclusion reasons.
- `blind-mapping.json`: require `schema_version`, `skill`, `run_id`, blind variant IDs, artifact paths and SHA-256 hashes, hidden baseline/candidate roles, and `revealed_at`. Do not reveal roles to reviewers before their reports are frozen.
- `metrics.json`: require `schema_version`, `skill`, `run_id`, rubric SHA-256, hard-gate results, baseline and candidate scores, per-sample comparisons, and the resulting decision.
- `reports/reviewer-<id>.json`: require `schema_version`, `skill`, `run_id`, reviewer identity, blind input IDs and hashes, rubric hash, scores, gate results, and findings.
- `decision.md`: use the headings `Run identity`, `Scope`, `Frozen baseline`, `Samples`, `Hard gates`, `Metrics`, `Decision`, `Mutation`, and `Retained evidence`. Under `Run identity`, record the exact `skill`, `run_kind`, and `run_id`.

Keep reproducible candidate and baseline outputs under `generated/`. Do not place persistent mappings, reports, metrics, or decisions there.

## Completion And Failure

Set the manifest to `completed` only when:

- all fixed supporting JSON files exist and identify the same `schema_version`, `skill`, and `run_id`;
- `decision.md` records the same `skill`, `run_kind`, and `run_id` as the manifest;
- every selected input path and hash still matches the manifest;
- baseline and candidate outputs have recorded hashes;
- reviewer reports were frozen before blind roles were revealed;
- metrics contain every rubric score and hard-gate result;
- `decision.md` identifies `promote` or `reject` and matches `metrics.json`;
- any promotion changed only the declared mutation target;
- retained evidence reproduces the decision.

On failure, set `status: failed`, keep `completed_at: null`, and record a non-empty `failure`. Preserve the manifest, sample selection, mappings, reports, metrics, decision, and any useful generated evidence. Use `abandoned` only for an explicitly discontinued run.

## Resume And Retention

Resume an incomplete run only when all of these still match:

- `skill`, `run_kind`, `run_id`, and scope;
- baseline Git revision and file hashes;
- every selected input path and hash;
- mutation target path and pre-mutation hash;
- artifact paths.

If any value differs, create a new run ID. Never overwrite a completed run.

Cleanup may remove only reproducible files inside the current run's `generated/` directory. Retain all JSON files, reviewer reports, `decision.md`, failure evidence, and promoted target history.
