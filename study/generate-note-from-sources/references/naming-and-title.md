# Naming And Title

Read this file only when composing, recognizing, deriving, parsing, or validating `note_name` and raw/refined paths.

## Note Name And Literal Suffix

`note_name` is the note name relative to `paths.notes_root` without the final `.md`. It may contain safe relative path segments. First apply repository/subject path safety to the complete value, then use `note_name_pattern.fullmatch(note_name)`, then append the literal `raw_note_suffix`, then append fixed `.md`.

```text
refined_note = <notes_root>/<note_name>.md
raw_note     = <notes_root>/<note_name><raw_note_suffix>.md
```

Treat the suffix as literal text even when it contains regex metacharacters. Reject empty suffixes, path separators, NUL/newline/control characters, `.md`, or any value producing equal raw/refined paths.

To parse a raw path, remove literal `.md`, verify and remove exactly one identical literal suffix, full-match the candidate `note_name`, regenerate both paths, and compare exact equality across manifest and source index. Never hardcode `_generated.md` and never use a timestamp-head bypass. `note_entity.head` equals `manifest.outputs.note_name`.

## Optional Deterministic Title Rule

`presentation.title` may contain literal string `prefix`, `separator`, and `suffix`, plus a non-empty `components` array. Each component has a unique non-empty user-defined `name`, valid regex `pattern`, and cardinality `one` or `many`. A `many` component requires non-negative integer `min_items`, is unique, and is last. `min_items` is forbidden on `one`.

Use `fullmatch` for component values. Values must not contain the literal separator. Multiple components and any `many` component require a non-empty separator. Reject rules that cannot round-trip unambiguously.

Use `note_title_tool.py validate`, `compose --values-json`, or `recognize --title`. Composition and recognition treat all literals literally and guarantee `recognize(compose(values)) == normalized values`. The tool reads only `presentation.title`, does not output processing or sibling presentation values, never writes files, and never handles extensions, suffixes, directories, or overwrite policy.

Return `TITLE_RULES_NOT_CONFIGURED` when absent. Never invent default rules or component names. When a request explicitly sets `note_name`, do not rewrite it; consolidate any conflict as an ambiguity before writes.

When style composition applies, compose the logical title, treat it as candidate `note_name`, apply path safety and `note_name_pattern.fullmatch`, then append suffix and extension.
