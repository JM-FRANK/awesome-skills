# Channel `mineru-cloud`

Uploads the PDF to the hosted MinerU API, polls the batch, then downloads and unpacks the result. Supports the `mineru` engine only. Requires `curl`.

## Environment

| Variable | Purpose | Default |
| --- | --- | --- |
| `MINERU_API_TOKEN` | API token | none; required |
| `MINERU_API_BASE` | API base URL | `https://mineru.net/api/v4` |
| `MINERU_MODEL` | `vlm` or `pipeline` | `vlm` |
| `MINERU_POLL_SECONDS` | Seconds between status polls | `5` |
| `MINERU_TIMEOUT_SECONDS` | Polling deadline for one run | `900` |
| `MINERU_CURL` | The curl command used for the upload, for example `curl.exe` when only the Windows side of WSL reaches the upload host | `curl` |

Keep the token in the environment; it is never written to a task directory, a receipt, or a delivered file.

## Recovery

The batch identity is saved in the task directory before polling starts. When polling reaches its deadline the task stays resumable: `jobs.py resume <task-id>` continues polling the same batch.
