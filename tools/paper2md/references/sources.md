# Sources

A **route** is where the draft comes from. Take the first route whose source matches the exact PDF version; the PDF stays authoritative on every route.

| Route | Condition | Draft | Also supplies |
| --- | --- | --- | --- |
| 1 | arXiv HTML and TeX source both match | HTML body | Figures, semantic evidence, and the citation oracle from TeX |
| 2 | Only TeX source matches | Pandoc output | Citation oracle |
| 3 | No structured source matches | PDF conversion | Images |

A conversion engine is used on route 3 only. Whatever the route, the draft lands in `<job>/bundle/paper.md` and its images in `<job>/bundle/attachments/`; source archives, extracted sources, oracles, and converter output stay in the job, outside `bundle/`.

## Routes 1 and 2: structured source

| Command | Use |
| --- | --- |
| `scripts/arxiv_metadata.py <arxiv-id> <metadata.json>` | Metadata for one exact arXiv ID, keeping the requested version |
| `scripts/build_citation_oracle.py <main.tex> <oracle.md>` | Expand local `\input`/`\include` files and run Pandoc to produce the citation oracle |
| `scripts/reflow_draft.py --title <t> --authors <a> <source> <destination>` | Mechanical first pass: trim pre-abstract material and join wrapped prose. It writes the author text you pass, so its output is a draft whose byline normalization removes |
| `scripts/normalize_footnotes.py <paper.md>` | Turn inline-footnote artifacts of the HTML conversion into standard footnotes |

Keep a table of contents, appendix heading, or checklist only when it is visible in the target PDF, whatever the HTML shows. Citation injection from the oracle is in [citations.md](citations.md).

## Route 3: PDF conversion

Draft acquisition belongs to pdf2md and is defined in `<pdf2md>/references/draft.md`. That file's default sends pages with extractable text to local extraction. **A paper overrides the default: engine conversion for the whole document, every page**, because local extraction loses formulas, multi-column order, and tables. Run it through `parse_pdf.py` below, which calls pdf2md's task commands for you; do not call `jobs.py` or the Poppler extraction commands for a paper.

```bash
.venv/bin/python scripts/parse_pdf.py --check-platform
.venv/bin/python scripts/parse_pdf.py <paper.pdf> <job>/parser
.venv/bin/python scripts/parse_pdf.py <paper.pdf> <job>/parser --status
.venv/bin/python scripts/parse_pdf.py <paper.pdf> <job>/parser --resume
```

`parse_pdf.py` submits one conversion task to pdf2md with the engine from `parser.engine`, exports the draft directory to `<job>/parser/`, and records the task in `<job>/parser/pdf2md-task.json`. The conversion channel is pdf2md's concern and is configured there.

After export, `parse_pdf.py` installs the draft in `<job>/bundle/paper.md`. It copies only images referenced by inline Markdown image links to `bundle/attachments/`, preserving filenames and rewriting paths. The JSON receipt counts copied, reused, and unreferenced (skipped) images. An empty attachments directory is valid. Missing images, duplicate filenames from different sources, and conflicts with existing content stop installation before writing.

Use `--status` to inspect the recorded task and `--resume` to continue it. Both require the task record. Repeating an unchanged installation reuses the files.
