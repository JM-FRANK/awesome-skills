# Setup: single host

The agent, the Vault, and Zotero are on one operating system. This is the default and the model for a new installation on Linux, macOS, or Windows.

```toml
[runtime]
mode = "native"

[paths]
vault_root = "/absolute/path/to/ObsidianVault"
papers_vault_path = "10_Raw/papers"
translation_filename = "translation.md"
work = ".run"
schema = "references/paper-map.schema.json"
pandoc = "pandoc"

[zotero]
enabled = true
transport = "local-http"
api_base = "http://localhost:23119/api"
user_id = 0
write_enabled = false
metadata_mode = "hybrid"
reference_collection = "References"
app_name = "paper2md"
write_key = ""

[parser]
engine = "mineru"
pdf2md_root = "../pdf2md"
```

- **Zotero channel:** direct HTTP to the Local API. Keep Zotero open.
- **Library access:** the papers folder is a local directory. `finalize` and `library.py` read and write it directly; with no input path given, the workflow may search it for the PDF; `prepare --adopt-existing` is available.
