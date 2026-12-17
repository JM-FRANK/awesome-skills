# Evidence Mapping

Read this file only when creating or validating `source-index.json`, file/block mappings, or native locators.

## Mapping Levels

Always create exactly one file-level mapping for the generated raw note. Its `note_entity.path` equals raw output, `head` equals manifest `outputs.note_name`, and `hash16` is the first 16 lowercase hex characters of the completed raw-note byte SHA-256. Completion requires legal mapped evidence at file level.

Use `mapped` with non-empty evidence and null gap, `partial` with non-empty evidence and non-empty gap, or `source_gap` with empty evidence and non-empty gap. A file-level `source_gap` cannot complete.

`evidence_mapping.block_level_enabled` explicitly controls block mappings. When false, write `block_mappings: []`; any non-empty array fails. When true, require a non-empty array, unique non-empty `block_id`, and raw-note `note_range` with positive ordered `start_line`/`end_line` inside the completed raw note. Blocks need not cover, partition, or overlap-free map the note. Some blocks may use `source_gap`; at least one block must contain legal evidence.

## Native Locators V3

Each evidence item contains a known `source_id` and non-empty `locators` array. Supported kinds are `line_range`, `time_range`, `page_range`, `slide_range`, `paragraph_range`, `native_id`, and optional `page_region`.

Integer ranges use `start`/`end`, start at 1, and remain ordered. Time ranges use exact millisecond comparison and accept comma or dot fractions. `native_id` has a non-empty value. Reject unknown kinds and obvious source-type mismatches. Extracted artifact positions cannot masquerade as native locators.

Validate reliable native upper bounds. For SRT, validate maximum time when readable. For PDFs, use a reliable PDF library when available; otherwise emit `PDF_PAGE_BOUNDARY_UNAVAILABLE`, validate positivity/order, and skip only the upper-bound hard failure. Never count raw `/Type /Page` bytes as authoritative.

Keep optional `checks` separate from completion semantics. Style files, templates, and neighboring notes are not evidence unless explicitly admitted as sources.
