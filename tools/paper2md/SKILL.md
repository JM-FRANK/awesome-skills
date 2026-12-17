---
name: paper2md
description: Ingest an academic paper PDF into an Obsidian paper library as reviewed Markdown with resolved citations, an index, and a page map; translate and update published papers.
disable-model-invocation: true
---

# paper2md

Run commands from the directory containing this file, with `.venv/bin/python`.

**Start here, before reading anything else:**

```bash
.venv/bin/python scripts/check_settings.py
```

Its output is your only view of the settings; the settings file itself is never opened. Take two values from it: `runtime.mode`, which selects your setup file below, and `parser.pdf2md_root`, the pdf2md skill directory written as `<pdf2md>` in every document.

## Tasks

| You are | Read |
| --- | --- |
| Ingesting a paper for the first time | The document of the mode chosen below |
| Asked to change or translate a paper already in the library | [Updating a published paper](references/update.md) |
| A subagent dispatched with an ingestion brief | [Ingestion](references/ingestion.md) |
| A subagent dispatched with a translation brief | [Translation](references/translation.md) |

Ingestion has two modes. Ask the user which one to use, unless the request already names it:

| Mode | You | Read |
| --- | --- | --- |
| Direct | Ingest the paper yourself | [Ingestion](references/ingestion.md) |
| Delegated | Coordinate; subagents ingest, at least one per paper whatever its length | [Coordination](references/coordination.md) |

## Rules

| Topic | Read |
| --- | --- |
| Choosing a source route and getting a draft | [Sources](references/sources.md) |
| Draft methods and conversion tasks for the PDF route | `<pdf2md>/references/draft.md` |
| Markdown rules shared with every PDF conversion, and the page review | `<pdf2md>/references/quality.md` |
| Rules specific to papers | [Normalization](references/normalization.md) |
| Citation keys, Zotero synchronization, unresolved references | [Citations](references/citations.md) |
| A command reported `identity-review` | [Identity review](references/identity-review.md) |
| Bundle layout, paper ID, index fields, page map | [Bundle](references/bundle.md) |

## Environment

The workflow needs three capabilities: a **Zotero channel**, **library access**, and **draft acquisition**. [Environment](references/environment.md) defines them and the settings every setup shares. Read the one setup file that matches `runtime.mode`:

| `runtime.mode` | Setup |
| --- | --- |
| `native` | [Single host](references/setup-single-host.md) |
| `wsl-service` | [WSL with the Windows file service](references/setup-wsl-windows-service.md) |
