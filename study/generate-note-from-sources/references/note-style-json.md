# Note Style JSON

Read this file only for `.note-style.json` validation, selective extraction, creation, explicit inspection, repair, or migration. Do not read it merely because a note run exists.

## Contract

The only persistent content-processing control file is `<subject>/.note-style.json`. It is control data, not a source and never factual evidence. It has three top-level fields: `schema_version: 1`, `presentation` object, and `processing` object. Unknown top-level fields fail so misspelled containers are not ignored; arbitrary nested JSON values inside the two containers are preserved and allowed.

`presentation` contains user-defined form and rendering rules. `processing` contains user-defined source-transformation rules. Neither container has required business fields or content-type markers. The validator does not score their semantics.

The only optional deterministic nested schema is `presentation.title`; see [Naming And Title](naming-and-title.md).

## Selective Access

Do not directly print, read, or load the whole file during note generation. Use:

```bash
python3 .agents/skills/generate-note-from-sources/scripts/note_style_tool.py validate --style-file SUBJECT/.note-style.json
python3 .agents/skills/generate-note-from-sources/scripts/note_style_tool.py list --style-file SUBJECT/.note-style.json --pointer /processing
python3 .agents/skills/generate-note-from-sources/scripts/note_style_tool.py extract --style-file SUBJECT/.note-style.json --pointer /processing/selected-rule
python3 .agents/skills/generate-note-from-sources/scripts/note_style_tool.py hash --style-file SUBJECT/.note-style.json
```

List direct child keys, types, and serialized sizes first. Extract only the subtree relevant to the current phase: title rules for naming, selected processing rules for transformation, selected presentation rules for output. If selection exceeds the default 16 KiB limit, use returned child keys to make narrower requests; never accept truncated JSON.

Root extraction is forbidden by default. `--allow-root` is only for explicit inspection, repair, or migration, never ordinary note generation. JSON Pointer supports `~0` and `~1`.

## Mutation And Legacy

Normal runs hash but never write the style file. Modify it only when the user explicitly requests a style change, confirms First Run creation, or explicitly invokes the sibling workflow-evolution skill. Temporary request requirements are not persisted automatically.

Never automatically convert `.note-style.md`. When Markdown exists without JSON, propose migration and make zero writes. When both exist, use JSON for v3 and preserve Markdown without merging it.
