#!/usr/bin/env python3
"""Client for the Windows file service of runtime.mode = wsl-service: probe it and export its package."""
import argparse
import json
from pathlib import Path
import shutil
import urllib.error
import urllib.request
import zipfile

from paper2md_config import load_settings, validate_service_url

SHARED = ("paper_bundle.py", "paper_library.py")


class ServiceClient:
    def __init__(self, url, token, timeout=120):
        validate_service_url(url)
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, route, payload=None, *, archive=None, metadata=None):
        headers = {"Authorization": "Bearer " + self.token}
        if archive is not None:
            headers.update({"Content-Type": "application/zip", "Content-Length": str(archive.stat().st_size),
                            "X-Paper2md-Metadata": json.dumps(metadata, ensure_ascii=True, separators=(",", ":"))})
            source = archive.open("rb")
            data = source
        else:
            source = None
            data = json.dumps(payload).encode() if payload is not None else None
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + route, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                if route == "/retrieve":
                    if response.headers.get_content_type() != "application/zip":
                        raise RuntimeError("Windows service needs the .paper update; export and deploy the new service")
                    return response.read()
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = json.load(error).get("error", f"HTTP {error.code}")
            raise RuntimeError(f"Windows service HTTP {error.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise RuntimeError("Windows service connection failed; keep the job and retry after checking the service. "
                               "For a lost Zotero write response, inspect Zotero before retrying.") from error
        finally:
            if source is not None:
                source.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def client_for(settings):
    if settings.runtime.mode != "wsl-service":
        raise ValueError("this command requires runtime.mode = wsl-service")
    return ServiceClient(settings.bridge.service_url, settings.bridge.token, settings.bridge.timeout_seconds)


class ServiceLibrary:
    """Library access through the file service; same interface as paper_library.Library."""

    def __init__(self, settings):
        self.client = client_for(settings)

    def publish(self, paper_id, archive):
        return self.client.request("/publish", archive=archive, metadata={"paper_id": paper_id})

    def snapshot(self, paper_id):
        return self.client.request("/retrieve", {"paper_id": paper_id})

    def update(self, paper_id, archive, metadata):
        return self.client.request("/update", archive=archive, metadata=dict(metadata, paper_id=paper_id))


def export_windows(settings, output):
    client_for(settings)
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(__file__).parents[1] / "windows" / "windows_service.py", output / "windows_service.py")
    for name in SHARED:
        shutil.copy2(Path(__file__).with_name(name), output / name)
    shutil.copy2(Path(__file__).parents[1] / "windows" / "Start-paper2md-service.cmd", output / "Start-paper2md-service.cmd")
    values = {"token": settings.bridge.token, "windows_vault_root": settings.bridge.windows_vault_root,
              "papers_vault_path": settings.paths.papers_vault_path, "translation_filename": settings.paths.translation_filename}
    (output / "connection.json").write_text(json.dumps(values, indent=2), encoding="utf-8")
    (output / "connection.json").chmod(0o600)
    archive = output.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
        for name in ("windows_service.py", *SHARED, "Start-paper2md-service.cmd", "connection.json"):
            package.write(output / name, name)
    archive.chmod(0o600)
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("probe", "export"))
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--output", type=Path, help="export directory; default paths.work/windows-service")
    args = parser.parse_args()
    settings = load_settings(args.settings)
    if args.command == "probe":
        client = client_for(settings)
        client.timeout = 5
        print(json.dumps(client.request("/health")))
    else:
        print(export_windows(settings, args.output or settings.paths.work / "windows-service"))


if __name__ == "__main__":
    main()
