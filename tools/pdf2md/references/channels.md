# Channels

A **channel** is one way of reaching a conversion engine. Engine conversion in [draft acquisition](draft.md) is channel-neutral; everything specific to a deployment lives in that channel's own file.

| Channel | Reaches | File |
| --- | --- | --- |
| `mineru-cloud` | The hosted MinerU API | [channel-mineru-cloud.md](channel-mineru-cloud.md) |

## Selection

`PDF2MD_CHANNEL` names the active channel, `mineru-cloud` when unset; `submit --channel <name>` overrides it for one task. A task records its channel at submission, and `status`, `resume`, and `export` use the recorded one.

With no channel available, convert the PDF by any means you have, arrange the output as the draft directory contract requires, and register it with `jobs.py adopt`; the task's channel is then `external`.

## Channel contract

A channel is a module under `scripts/channels/` that provides:

| Function | Contract |
| --- | --- |
| `check_local()` | Check this machine's dependencies for the channel; contact nothing |
| `check(engine, options)` | Report whether the channel is configured for the engine; submit nothing |
| `scope(engine, options)` | Validate the request and return what the task must remember about where it runs; called before the task directory exists |
| `submit(pdf, task_dir, engine, scope, options)` | Start one conversion, persist the request identity in `task_dir` before waiting, then write the draft directory |
| `resume(task_dir, engine, scope, options)` | Continue from the persisted request identity; never start a second conversion |

Register the module in `scripts/channels/__init__.py`. A channel reads its configuration from environment variables that its own file documents, persists everything `resume` needs inside `task_dir`, keeps `conversion-state.json` there with a `phase` that ends at `complete`, and writes a draft directory that satisfies the contract in [draft acquisition](draft.md#draft-directory-contract). A channel that meets this needs no change anywhere else.
