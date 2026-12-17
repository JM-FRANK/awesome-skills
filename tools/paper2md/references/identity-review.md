# Identity review

Read this when a sync or `finalize` command reports `identity-review`: an incoming work resembles existing Zotero items and the script will not choose.

Citation import and main-paper registration share one identity lookup. Differences of case, HTML markup, whitespace around parentheses, and dash variants are settled automatically when author and year agree; punctuation that carries meaning, as in `C++`, is kept. Titles are never fuzzy-matched. Membership in the references collection records where an item came from, not whether the library holds its PDF.

## Deciding

The report gives the incoming metadata and each candidate's key and bibliographic fields. Decide whether they are the same publication and version, or related ones: preprint, proceedings, journal, reprint. Compare full authors, venue, stable identifiers, and explicit arXiv versions, and consult the publisher or arXiv record when the report is not enough. A different year or DOI alone settles nothing, and a conflicting identifier is never repaired by guessing.

| Finding | Decision |
| --- | --- |
| The same intended record | `"reuse": "<candidate Zotero key>"` |
| A confirmed distinct version or record | `"separate": true` |
| Not enough evidence | No entry; report it and continue other work |

## Resuming

Copy the report to a decisions file in the job. Entries are keyed by source ID, or `main` for `finalize`. Keep `incoming`, and `source_metadata` when present, exactly as emitted; add one decision and a short `reason`.

```json
{
  "reference-source-id": {
    "incoming": {"title": "<the complete incoming object from the report>"},
    "reuse": "<candidate Zotero key>",
    "reason": "<evidence supporting reuse>"
  }
}
```

Rerun the original command with `--identity-decisions <file>`, keeping `--apply` or `--agent-reviewed`. References already written resume from their checkpoints. A changed metadata snapshot or an unknown candidate key fails. Authoritative keys are then applied as usual.

A decision covers the incoming work only. Merging or deleting existing Zotero items, or editing published papers, is a separate migration the user must ask for. A `zotero-key` supplied for the main paper is an explicit selection and is used as given.

Each run reads one complete snapshot of the library and adds its own new items to it, which prevents duplicates within the run; runs in separate processes are kept apart by the serial write window in [coordination.md](coordination.md).
