# Development conventions

`scripts/jobs.py` runs tasks, `scripts/draft_dir.py` implements the draft directory contract, `scripts/channels/` holds one module per channel, and `scripts/bundle.py` validates and packs.

- Keep the `jobs.py` actions and the draft directory contract in `references/draft.md` compatible; other skills call them.
- A change to one channel stays inside its module and its `references/channel-<name>.md`.
- pdf2md documents name no consumer. A consumer's needs are met by `references/draft.md` and `references/quality.md`.
- When a path changes, update imports, declaration templates, commands, documents, and tests together.

Offline tests:

```bash
python3 -m unittest discover -s tests -v
```
