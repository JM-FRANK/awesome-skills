# Draft acquisition

A **draft** is the unreviewed raw material for a set of PDF pages: text or Markdown, plus images. This file is the whole interface for getting one; a caller from another skill needs nothing else from pdf2md except the [quality rules](quality.md).

`<pdf2md>` is the pdf2md skill directory, the one containing `scripts/jobs.py`, whichever skill you are running. Run its scripts with a Python 3.11+ that has the active channel's dependencies; `check-local` confirms the interpreter you chose. A calling skill that wraps these commands in its own script supplies the interpreter itself, and then you run the wrapper only.

## Methods

| Method | Produces | Use for |
| --- | --- | --- |
| **Local extraction** | Text, coordinates, and embedded images, extracted by Poppler on this machine | Pages with extractable text |
| **Engine conversion** | Markdown with formulas, tables, and images, produced by MinerU or Marker through a channel | Image-only pages |

This table is the default selection. A caller may instead name one method for the whole document; follow the caller.
For a mixed PDF under the default, split the pages by method and assemble the results in original page order.

## Local extraction

Local extraction yields raw text and image files under `<work>`, not Markdown: you write the Markdown from them during normalization. The draft directory contract at the end of this file does not apply to it, and no `result.json` is needed.

```bash
pdftotext input.pdf output.txt               # text
pdftotext -layout input.pdf output.txt       # text, layout preserved
pdftotext -f 1 -l 5 input.pdf output.txt     # pages 1-5
pdftotext -bbox-layout input.pdf output.xml  # text with bounding boxes
pdfimages -list input.pdf                    # list embedded images
pdfimages -png -j -p input.pdf <work>/img    # extract as PNG or JPEG
pdfimages -all input.pdf <work>/img          # extract in original format
```

`pdfimages -all` can emit formats Markdown viewers do not render, such as JBIG2 or JPEG 2000; convert those to PNG.

## Engine conversion

A **conversion task** sends one PDF to an engine and stores the result under a task ID. Tasks run through the active channel; the commands are the same for every channel.

```bash
python3 <pdf2md>/scripts/jobs.py check-local
python3 <pdf2md>/scripts/jobs.py check --engine mineru
python3 <pdf2md>/scripts/jobs.py submit <input.pdf> --engine mineru --job <task-id>
python3 <pdf2md>/scripts/jobs.py export <task-id> --output <work>/draft
```

| Action | Arguments | Result |
| --- | --- | --- |
| `check-local` | none | Checks this machine's dependencies; contacts nothing |
| `check` | optional `--engine` | Checks that the active channel can reach the engine |
| `submit` | PDF; optional `--engine`, `--job`, `--channel` | Creates a task and waits for the result |
| `status` | task ID | Reads the saved state; contacts nothing |
| `resume` | task ID | Queries the original request and continues downloading |
| `export` | task ID, `--output` | Copies the draft directory to `--output` |
| `adopt` | conversion directory, `--input <original PDF>`, `--job`; all required | Registers a conversion produced elsewhere as a task |

Standard output carries one JSON receipt; progress messages go to standard error.
`--engine` is `mineru` (default) or `marker`. A task ID is caller-assigned with `--job` or generated. `--channel` names a channel from [channels.md](channels.md); without it the task uses the one in `PDF2MD_CHANNEL`.

**A submitted task is never submitted again.** After an interruption or a timeout, run `status`, then `resume`; the task keeps the channel, engine, and request it started with. `adopt` is the entry for a conversion you ran by other means: it takes a directory that already satisfies the draft directory contract below.

Tasks live under `PDF2MD_RUN_ROOT` (default `<pdf2md>/.run/`). Each task directory holds a copy of the input, the task state, and the channel's receipts. Set `PDF2MD_RUN_ROOT=/tmp/pdf2md/tasks` when this skill runs on its own; a calling skill may choose its own root.

## Draft directory contract

This contract covers engine conversion only. `export` writes, and `adopt` accepts, this layout:

```text
<draft>/
├── markdown.md              # the single primary Markdown file, non-empty
├── result.json              # manifest: {"markdown": "markdown.md", "files": [{"path", "bytes"}]}
├── <images>                 # PNG, JPEG, WebP, GIF, or SVG, linked from markdown.md by relative path
└── raw/structured_content.json   # optional structured engine output
```

Exporting onto an existing file with the same name and different content is a conflict and stops the export.
