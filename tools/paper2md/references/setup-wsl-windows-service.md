# Setup: WSL with the Windows file service

The agent runs in WSL; the Vault and Zotero are on Windows. A small service on Windows provides both library access and the Zotero channel over HTTP, so no Windows drive needs to be mounted.

```toml
[runtime]
mode = "wsl-service"

[zotero]
transport = "windows-service"

[bridge]
service_url = "http://<Windows private IPv4>:23121"
windows_vault_root = "C:\\path\\to\\ObsidianVault"
token = "<random, at least 32 characters>"
timeout_seconds = 120
```

`paths.vault_root` is a logical placeholder in this setup; `work`, `schema`, and `pandoc` are WSL paths.

## Bringing it up

1. Write the settings through the tool, which prints no credential:

   ```bash
   .venv/bin/python scripts/check_settings.py --configure-windows-service \
     --windows-vault-root '<Windows Vault>' --papers-vault-path '10_Raw/papers' \
     --service-url 'http://<Windows private IPv4>:23121'
   ```

2. Export the service package:

   ```bash
   .venv/bin/python scripts/service_client.py export
   ```

   It is written to `paths.work/windows-service/` and `paths.work/windows-service.zip`. The package needs only Windows Python 3.12+ and its standard library.

3. Unpack it on Windows and run `Start-paper2md-service.cmd`. Keep the service and Zotero open.

4. Check both capabilities:

   ```bash
   .venv/bin/python scripts/service_client.py probe
   .venv/bin/python scripts/zotero_client.py probe --with-better-bibtex
   ```

## What the service does

- **Library access:** it publishes, retrieves, imports, and updates `.paper` files inside `windows_vault_root` + `papers_vault_path`, its only file root, with the same code a local library uses. An incoming bundle is unpacked to a staging directory and renamed into place. `finalize` and `library.py` use it without any change to their commands.
- **Zotero channel:** it forwards only `/api/` and `/better-bibtex/json-rpc` requests to Zotero on Windows. Citation synchronization itself runs in WSL.
- It listens on port 23121, accepts loopback and private IPv4 addresses, and authenticates each request with the bearer `token`. The protocol is `paper-v2`.
- It cleans its staging directory at startup and when the date changes, and keeps daily logs for 60 days.

## Differences from a local library

- With no input path given, ask the user for the PDF's WSL path; the papers folder cannot be searched.
- `prepare --adopt-existing` is unavailable.

## Updating the service

Stop the service, replace `windows_service.py`, `paper_bundle.py`, `paper_library.py`, and the launcher together from a fresh export, keep `connection.json`, and restart.
