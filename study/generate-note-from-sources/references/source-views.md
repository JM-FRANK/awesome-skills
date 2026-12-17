# Source Views

Read this file only when preparing, consuming, diagnosing, or cleaning deterministic views of admitted source files. Return to [SKILL.md](../SKILL.md) afterward.

## Boundary

A source view is a short-lived readability cache, not evidence and not a transformed source. It may report representation readiness but must not assign importance, priority, semantic roles, note structure, or reading order. Preserve manifest source order and let the model decide how the task and content affect attention.

Native evidence always points to the original admitted file. Never use a view's Markdown lines or image filenames as source locators. SRT files are passed through unchanged: the view contains only the original source path and `time_range` locator kind.

The tool follows useful MarkItDown design choices—format-specific converters, narrow local-file access, structured Word conversion, and deterministic fallback—but does not invoke OCR, fetch URLs, or split sources into semantic fragments.

## Capabilities

Run once when the environment is new or conversion fails:

```bash
.agents/skills/generate-note-from-sources/scripts/source_view_tool.py doctor
```

DOC/DOCX requires LibreOffice. PDF text, metadata, and page rendering use Poppler's `pdftotext`, `pdfinfo`, and `pdftoppm`. The tool returns structured unavailable/degraded/blocked results instead of selecting another semantic workflow.

## Prepare And Consume

After run initialization and material operations, prepare every admitted source with one call. Resolve the repository root to an absolute path and invoke the executable script directly:

```bash
/absolute/repository/.agents/skills/generate-note-from-sources/scripts/source_view_tool.py prepare-run \
  --repo-root /absolute/repository \
  --run-dir SUBJECT/.workflow-runs/RUN-ID
```

### Narrow LibreOffice Elevation

When the admitted set contains DOC or DOCX and the command runner applies a sandbox, request elevated execution for the direct `prepare-run` command before the first preparation attempt. LibreOffice is a child of this entry and inherits its sandbox, so approving a separate `libreoffice` command does not elevate the conversion. Do not first create a blocked cache and then retry.

Use this reusable approval prefix, substituting the resolved repository path literally:

```text
["/absolute/repository/.agents/skills/generate-note-from-sources/scripts/source_view_tool.py", "prepare-run", "--repo-root", "/absolute/repository"]
```

Keep `--run-dir` and optional preparation limits after the prefix. This confines the approval to source-view preparation for one validated repository while allowing different run IDs. Never request approval for generic `python3`, `libreoffice`, a shell, or the whole skill directory. If elevation is unavailable or denied, report that execution restriction separately from source corruption; do not claim the DOC/DOCX was inspected.

Do not elevate runs that contain no DOC/DOCX solely for source-view preparation. `doctor`, `prepare-file`, and `clean-run` are not part of the reusable elevated prefix; request a one-off approval only when a concrete diagnostic requires it.

The tool verifies each source path and manifest hash, writes atomically under `generated/source-views/`, preserves manifest order, and refuses overwrite. Its default PDF render is ordered whole-document JPEG at 200 DPI and its default transient-cache limit is 512 MiB. `--pdf-dpi` accepts 96–300; `--max-output-mib` accepts 1–4096. An over-limit or interrupted preparation removes the complete staging directory.

Read `generated/source-views/index.json`, then consume every source's `view.json` and listed representations. Treat `status` as conversion readiness only:

- `ready`: listed representations are complete for the selected mode;
- `degraded`: usable text exists but a required visual fallback was unavailable;
- `blocked`: no adequate representation was produced.

Do not equate `text`, `hybrid`, `visual`, or `original` with source importance.

## Format Rules

### PDF

Extract text page by page and preserve `<!-- source-page: N -->` boundaries. A page has meaningful text at 40 non-whitespace characters. Use:

- `text` when every page passes and the document has at least 40 characters for one page or 80 for multiple pages;
- `hybrid` when only part of the document passes: provide the complete page-marked Markdown plus images of every page;
- `visual` when text is missing or insufficient: provide images of every page.

If text parsing fails, still attempt full-page rendering. Do not run OCR. The model reads all ordered pages as one source; a higher-DPI retry is a legibility retry, not semantic segmentation.

### DOC And DOCX

Use LibreOffice DOC/DOCX-to-HTML conversion followed by deterministic Markdown normalization. Preserve exported embedded images. DOCX package inspection detects tables, drawings, equations, text boxes, VML, charts, SmartArt, embedded objects, media, and external relationships without interpreting their content.

Add whole-document page images only when structured conversion is empty/failed or complex layout features can break reading order. Ordinary paragraphs, headings, lists, tables, links, equations represented by the export, and inline images do not by themselves require page rendering. Block DOCX with external relationships before LibreOffice opens it; the workflow does not fetch remote content.

Legacy `.doc` goes directly through the same LibreOffice export path. It does not pretend to be DOCX and receives the same structured-output and visual-fallback checks.

### SRT And Other Files

SRT remains the original admitted file with no decoded, normalized, concatenated, or Markdown copy. Unsupported formats likewise return the original path with a warning so the model can use an appropriate existing reader without a deterministic semantic decision.

## Mandatory Cache Cleanup

After all source inspections are recorded and the source content has been used to write the raw note and resolve evidence, remove the cache before final validation:

```bash
.agents/skills/generate-note-from-sources/scripts/source_view_tool.py clean-run \
  --repo-root . --run-dir SUBJECT/.workflow-runs/RUN-ID
```

`clean-run` refuses while any source remains `inspection_pending`. It deletes only the ordinary direct child `generated/source-views/`, reports removed file count and bytes, and keeps `generated/` itself. This mandatory short lifecycle is independent of the broader `cleanup.delete_generated_intermediates_after_success` setting, which remains backward-compatible for other intermediates.

Do not commit source views. Persist only original sources, manifest hashes and inspection outcomes, raw/refined notes, native source mappings, validation, and non-reproducible failure evidence.
