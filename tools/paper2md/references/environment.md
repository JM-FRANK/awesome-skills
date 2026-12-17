# Environment

The workflow is written against three capabilities. A **setup** is one way of providing the first two on your machines; draft acquisition is provided by pdf2md.

| Capability | What the workflow uses it for | Provided by |
| --- | --- | --- |
| **Zotero channel** | Search the library, create metadata-only items, read Better BibTeX keys, register the main paper and its PDF | Zotero 10's Local API and Better BibTeX, reached through `zotero.transport` |
| **Library access** | Publish a bundle into the Vault's papers folder; retrieve and update published bundles | A local directory, or a file service, according to `runtime.mode` |
| **Draft acquisition** | A draft for a paper with no structured source | pdf2md at `parser.pdf2md_root`, through its active conversion channel |

Every command in the task and rule files is the same in every setup. A setup file states only its settings, how to bring the capabilities up, and what differs.

## Requirements

- Python 3.11 or newer with the packages in `requirements.txt`. For a project-local environment: `uv venv .venv`, then `uv pip install --python .venv/bin/python -r requirements.txt`.
- Poppler: `pdfinfo`, `pdftotext`, `pdftocairo`, `pdftoppm`.
- Pandoc 3.x, named by `paths.pandoc`. The bundled `.tools/pandoc-3.11/bin/pandoc` is a Linux x86-64 binary.
- The pdf2md skill, with a conversion channel configured there when route 3 is used.
- Zotero 10 with the Local API enabled and Better BibTeX installed, when `zotero.enabled` is true.

## Settings

`.paper2md.setting.toml`, next to `SKILL.md`, is the only place for machine paths, mode selection, and credentials. Copy `.paper2md.setting.example.toml` to start; distribute the example and never a filled-in file. Relative paths resolve against the settings file.

```bash
.venv/bin/python scripts/check_settings.py
```

The check prints `runtime.mode`, `parser.pdf2md_root`, and `parser.engine`, reports credentials only as present or absent, and validates the file, Python packages, tools, the schema, work-directory access, local Vault access where the setup has it, and the dependencies of pdf2md's active channel. It contacts neither Zotero nor a conversion engine. Run it on first use and after any change.

### `[runtime]`

- `mode`: `native` or `wsl-service`; it selects the setup file. `[bridge]` holds the file service's connection and is used by `wsl-service` only.

### `[paths]`

- `vault_root`: the Obsidian Vault.
- `papers_vault_path`: the papers folder inside the Vault, with `/` separators; never absolute, never containing `..`.
- `translation_filename`: the translation's file name inside a bundle, a plain `.md` name such as `translation_zh.md`.
- `work`: the job directory on the machine that runs the workflow, outside the Vault. Default `.run`.
- `schema`: the page-map schema. Default `references/paper-map.schema.json`.
- `pandoc`: the Pandoc executable.

### `[zotero]`

- `enabled`: whether the workflow uses Zotero.
- `transport`: how the Local API is reached; each setup file names its value.
- `api_base`: the Local API base URL, normally `http://localhost:23119/api`.
- `user_id`: `0` for the user logged into the local Zotero.
- `write_enabled`: allows creating items after Zotero grants access.
- `metadata_mode`: `hybrid` or `bib`; see [citations.md](citations.md).
- `reference_collection`: the top-level collection for cited works that paper2md creates. Default `References`.
- `app_name`: the name shown in Zotero's authorization dialog.
- `write_key`: the device-local API key. Leave it empty; authorization fills it in.

Authorize once after setting `write_enabled = true`, then check the channel:

```bash
.venv/bin/python scripts/zotero_client.py authorize
.venv/bin/python scripts/zotero_client.py probe --with-better-bibtex
```

`authorize` stores the key in the settings file without printing it.

### `[parser]`

- `pdf2md_root`: the pdf2md skill directory. `PDF2MD_ROOT` overrides it.
- `engine`: `mineru` or `marker`.

Check draft acquisition with `scripts/parse_pdf.py --check-platform`.

## Work directory and retention

`paths.work/<paper-id>/` is one job: the input copy, drafts, citation results, the `bundle/` being prepared, and state files. `paths.work/retrieved/` holds retrieved `.paper` files.
A finished job stays in place. Anything under `paths.work` untouched for 60 days is removed when `prepare`, `finalize`, or `library.py cleanup` runs; the job in use is exempt. The user's input files and published bundles are never cleaned.
Conversion tasks created through pdf2md are stored and retained by pdf2md under its own run root.
