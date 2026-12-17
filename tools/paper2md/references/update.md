# Updating a published paper

Change a paper that is already in the library: add a requested translation, or apply an edit the user authorized. The PDF is the anchor: an update applies only to the same paper, meaning identical PDF content and an identical page map (`pdfPageCount`, `markdownLineCount`, `pages`).

1. **Take a working copy.**

   ```bash
   .venv/bin/python scripts/library.py retrieve <paper-id>
   .venv/bin/python scripts/library.py unpack <paper-id>.paper
   ```

   `retrieve` saves `<paper-id>.paper` under `paths.work/retrieved/`, or under `--retrieve-root`; it never overwrites an existing local file.

2. **Validate the copy.**

   ```bash
   .venv/bin/python scripts/paper2md_cli.py validate <bundle> --existing
   ```

3. **Make the change** inside the unpacked bundle. A translation follows [translation.md](translation.md). An edit that changes the physical lines of `paper.md` changes the page map and is therefore a new ingestion, not an update.

4. **Validate again**, then write back:

   ```bash
   # A translation the user requested: replaces the translation and the index link
   .venv/bin/python scripts/library.py update <bundle> --publish-translation --agent-reviewed
   # Any other authorized change: writes the files the bundle contains
   .venv/bin/python scripts/library.py update <bundle> --approve-update --agent-reviewed
   ```

   A request for a translation authorizes `--publish-translation`. `--approve-update` requires the user's explicit approval of that change. `update` accepts an unpacked bundle or a `.paper`; pass `--paper-id <paper-id>` when the file was renamed.

5. **Confirm** by reading the published bundle and its index, and report what changed.

## Transport

A `.paper` is a ZIP of one complete bundle; the library stores bundles unpacked. Unpacking checks CRCs, paths, duplicate names, links, and required files.

```bash
.venv/bin/python scripts/library.py pack <bundle> --output <file.paper>
.venv/bin/python scripts/library.py import <paper-id>.paper
```

`import` adds a bundle converted elsewhere. When the destination exists with the same PDF and page map, `import` returns it unchanged; a different PDF or map is refused.
