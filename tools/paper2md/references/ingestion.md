# Ingestion

Turn one exact PDF into a published paper bundle. The PDF is authoritative for visible content and version; structured sources improve the draft and never override it.
Each step is done only when its criterion holds.

Your task is complete when step 11 has published the paper and step 12 is written; a progress summary is not a final answer. Stop earlier only for something that needs a decision or access you cannot obtain: the destination already exists, the input cannot be identified, or a capability stays unavailable after you asked for it through your platform's permission request. A path you cannot find, a file a step tells you to create, and a failed command are yours to resolve.

1. **Check the environment.** The settings check that `SKILL.md` starts with must pass; rerun it after any change to tools or settings. Done when every line reports `OK` or a value.

2. **Locate the input.** Use a PDF path the user supplies as given. With no path, search only the library's papers folder when your setup makes it a local directory; otherwise ask the user. One candidate proceeds; none or several go back to the user.

3. **Identify the paper.** Establish title, authors, year, and the exact version from the PDF and the publisher or arXiv record, and write them to a metadata JSON in Zotero item form. Check for an existing registration:

   ```bash
   .venv/bin/python scripts/zotero_client.py inspect --doi <DOI>   # or --title, --arxiv, --key
   ```

   `library_pdf_linked` in the result means Zotero links a library PDF, not that the bundle is intact; retrieve the bundle as [update.md](update.md) describes when the files themselves matter.
   Done when the metadata matches the PDF's version and you know whether the library already holds this paper.

4. **Prepare.**

   ```bash
   .venv/bin/python scripts/paper2md_cli.py prepare <paper.pdf> <metadata.json>
   ```

   This creates or resumes the job directory under `paths.work` and fixes the paper ID defined in [bundle.md](bundle.md). All work stays inside the job. When the destination already exists, stop and tell the user; `--adopt-existing` is for an incomplete destination the user has approved replacing.

5. **Get a draft** by the first matching route in [sources.md](sources.md). Done when `<job>/bundle/paper.md` holds a draft of the whole paper and its images are in `<job>/bundle/attachments/`.

6. **Normalize** the draft, applying every rule in `<pdf2md>/references/quality.md` and in [normalization.md](normalization.md).

7. **Resolve citations** as [citations.md](citations.md) describes. Done when every citation key in the body has a resolved mapping in `<job>/citation-status.json`. A reference the command leaves unresolved goes through "Unresolved references" in [citations.md](citations.md) before anything is reported. With a reference still unresolved after that, keep the job and report the count and reasons; the paper is not ready to publish.

8. **Review.** Read the final `paper.md` from beginning to end and carry out the page review in `<pdf2md>/references/quality.md` over every PDF page. `scripts/compare_paper.py <job>/bundle` prints page-by-page text overlap to direct attention; the reading and the visual comparison are yours and are not delegated to a score, a validator, or another agent's report.

9. **Validate.**

   ```bash
   .venv/bin/python scripts/paper2md_cli.py validate <job>
   ```

   Done when it passes.

10. **Translate** only when the user asked for a translation. Hand the job to one independent translator as [coordination.md](coordination.md) describes, or, as a dispatched subagent, return your receipt for the coordinator to do so; the translator follows [translation.md](translation.md) and runs the next step.

11. **Finalize.**

    ```bash
    .venv/bin/python scripts/paper2md_cli.py finalize <job> --agent-reviewed
    ```

    This refreshes the index, regenerates the page map, validates, publishes the bundle to the library with rollback protection, and registers the paper and its PDF in Zotero when Zotero is enabled. `--agent-reviewed` states that step 8 is complete. If it reports `identity-review` for the main paper, follow [identity-review.md](identity-review.md) and rerun with `--identity-decisions <file>`.

12. **Report** the route, the library path, PDF page count, line counts of `paper.md` and any translation, the validation result, citation totals (resolved, created, reused, unresolved), and every remaining difference from the PDF.

An interrupted job resumes from its saved state: `paper2md_cli.py status <job>` shows where it stopped.
