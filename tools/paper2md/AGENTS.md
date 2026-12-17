# Development conventions

`scripts/` holds the workflow commands, `windows/` the Windows file service and its launcher, `references/` the documents the skill routes to, `tests/` the offline tests.
`scripts/paper_bundle.py` and `scripts/paper_library.py` use the standard library only: a local library runs them directly, and `service_client.py export` ships the same two files with the service.

- **Neutral core.** Task and rule documents name the three capabilities and no setup. Anything true of only one setup goes in that setup's file; anything about a conversion channel goes in pdf2md.
- **One home per rule.** A rule lives in one document. General Markdown rules live in pdf2md's `references/quality.md`; this skill states only what papers add.
- **Two layers.** `SKILL.md` routes to every document. A reference document may name a sibling for a handoff but never routes onward.
- When a path changes, update commands, imports, the exported service package, documents, and tests together.
- After changing `windows/windows_service.py`, `paper_bundle.py`, or `paper_library.py`, re-export and redeploy the service package.

Offline tests:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Online checks run only as a task needs them; record what was verified against a live interface separately from what was verified offline.
