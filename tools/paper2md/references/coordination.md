# Coordination

In delegated mode the agent that received the user's request is the coordinator. The coordinator plans, dispatches, and collects receipts; it stays out of paper bodies so its context remains free for scheduling.

## Defaults

Every dispatch, including a re-dispatch and a replacement, names `gpt-6.1-terra/medium` explicitly and starts the subagent with no context but its brief. At most 3 run at once, with a 30-minute wait per check-in. Adjust these three values to your agent platform here and nowhere else.

## Dispatch

1. Locate each PDF as step 2 of [ingestion.md](ingestion.md) describes. Identification, the route, and every later step belong to the subagent. For a paper that will be split, carry out steps 3 and 4 yourself first, and name the prepared job in each brief.
2. Check that the Zotero channel, library access, and draft acquisition are available.
3. A paper of 25 pages or fewer goes whole to one subagent. Split a paper longer than 25 pages at section boundaries into ranges of at most 25 pages, as even as the sections allow. A boundary page is shared for reading; each piece of content belongs to exactly one range.
4. Give each subagent an ingestion brief stating: input, skill directory, its own work directory, the range it owns, the files it may write, and its completion criteria.

## Serial windows

Zotero writes and publication each run one at a time across all agents. Conversion tasks run as concurrently as the conversion channel allows.

## Review and merge

Each owner reads its final text and page-reviews every page in its range, then rechecks pages after any fix. After merging ranges at their semantic boundaries, the coordinator's merge owner resolves document-wide links and citations and validates the combined paper.

## Translation handoff

After the source review, citation resolution, and validation receipts are in, dispatch one independent translator for the whole paper. The brief states the job path, the read-only source file, its line count, and the translation output path. The translator publishes; the coordinator continues scheduling meanwhile.

## Failures

A subagent that returns before its completion criteria hold is sent back to the same task, with the unmet criterion named. The coordinator never does an owner's step itself and never changes the model. After three such returns, stop and report to the user.

A failure report states the stage, the task or job identifier, the error summary, and the known state. Recovery queries or resumes the original task. A problem in a conversion channel or the library service goes to its maintainer, with the user's authorization, along with the diagnostics; after the maintainer reports a fix, recheck the capability and resume the same job.

## Receipt

Each owner returns a short receipt, and the coordinator keeps one per paper: route, library path, PDF pages, line counts of source and translation, review coverage, validation result, confirmation read from the published bundle and its index, citation totals by unique source (resolved, created, reused, unresolved), and the real differences from the PDF.
