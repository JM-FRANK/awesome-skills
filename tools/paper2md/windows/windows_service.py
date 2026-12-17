#!/usr/bin/env python3
"""Authenticated Windows file platform and restricted local Zotero proxy."""
import argparse
from datetime import datetime, timezone
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import zipfile

import base64
import sys
import urllib.error
import urllib.parse
import urllib.request

_scripts = Path(__file__).resolve().parents[1] / "scripts"
if _scripts.is_dir():  # the repository layout; the exported package is flat
    sys.path.insert(0, str(_scripts))
from paper_bundle import MAX_PACKAGE_BYTES, prune_temporary
from paper_library import Conflict, Library


def log(message):
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def zotero_request(task: dict) -> dict:
    address = urllib.parse.urlsplit(task["url"])
    if (address.scheme != "http" or address.hostname not in {"localhost", "127.0.0.1"}
            or address.port != 23119 or address.username or address.password
            or not (address.path.startswith("/api/") or address.path == "/api"
                    or address.path == "/better-bibtex/json-rpc")):
        raise ValueError("the service forwards only the local Zotero API and Better BibTeX")
    if task["method"] not in {"GET", "POST", "PATCH"}:
        raise ValueError("unsupported Zotero method")
    payload = task.get("payload")
    local_url = urllib.parse.urlunsplit(address._replace(netloc="127.0.0.1:23119"))
    request = urllib.request.Request(
        local_url, method=task["method"], headers=task.get("headers", {}),
        data=json.dumps(payload).encode() if payload is not None else None,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        response = opener.open(request, timeout=90)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return {"status": response.code, "headers": dict(response.headers.items()),
                "body": base64.b64encode(response.read()).decode("ascii")}


def lock_service(path: Path):
    handle = path.open("a+b")
    handle.seek(0)
    handle.write(b"0")
    handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise RuntimeError("another paper2md service is already running") from None
    return handle


class FilePlatform(Library):
    """The library plus the service's daily log and temporary cleanup."""

    def __init__(self, root: Path, papers_path: str, cache: Path, translation: str):
        super().__init__(root, papers_path, cache, translation)
        prune_temporary(cache)
        self.cleanup_date = datetime.now(timezone.utc).date()

    def log_event(self, event, **fields):
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event, **fields}
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self.lock:
            today = datetime.now(timezone.utc).date()
            if today != self.cleanup_date:
                prune_temporary(self.cache)
                self.cleanup_date = today
            try:
                with (self.cache / ("service-" + datetime.now(timezone.utc).strftime("%Y-%m-%d") + ".jsonl")).open("a", encoding="utf-8", newline="\n") as output:
                    output.write(line)
            except OSError as error:
                log("Log write failed: " + type(error).__name__)


def make_server(platform, token, host="127.0.0.1", port=23121):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send(self, data, status=200, content_type="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self):
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                self.send({"error": "unauthorized"}, 401)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= MAX_PACKAGE_BYTES:
                    raise ValueError("request size is invalid")
                if self.command == "GET" and self.path == "/health":
                    self.send({"ok": True, "protocol": "paper-v2", "operations": ["publish", "retrieve", "update", "zotero"]})
                    return
                if self.command != "POST":
                    self.send({"error": "unknown route"}, 404)
                    return
                if self.path in {"/retrieve", "/zotero"}:
                    if length > 16 * 1024 * 1024:
                        raise ValueError("JSON request too large")
                    request = json.loads(self.rfile.read(length))
                    if self.path == "/zotero":
                        self.send(zotero_request(request))
                    else:
                        archive = platform.snapshot(request["paper_id"])
                        self.send(archive, content_type="application/zip")
                        platform.log_event("retrieved", paper_id=request["paper_id"])
                        log(f"Retrieved {request['paper_id']}")
                elif self.path in {"/publish", "/update"}:
                    metadata = json.loads(self.headers["X-Paper2md-Metadata"])
                    with tempfile.TemporaryDirectory(dir=platform.cache) as temp:
                        archive = Path(temp) / "request.paper"
                        with archive.open("wb") as output:
                            remaining = length
                            while remaining:
                                chunk = self.rfile.read(min(1024 * 1024, remaining))
                                if not chunk:
                                    raise ValueError("incomplete archive upload")
                                output.write(chunk)
                                remaining -= len(chunk)
                        if self.path == "/publish":
                            result = platform.publish(metadata["paper_id"], archive)
                        else:
                            result = platform.update(metadata["paper_id"], archive, metadata)
                        self.send(result)
                        platform.log_event("published" if self.path == "/publish" else "updated",
                                           paper_id=metadata["paper_id"])
                        log(f"{'Published' if self.path == '/publish' else 'Updated'} {metadata['paper_id']}")
                else:
                    self.send({"error": "unknown route"}, 404)
            except Conflict as error:
                platform.log_event("conflict", route=self.path, error_type=type(error).__name__)
                log("Conflict: " + str(error))
                self.send({"error": str(error)}, 409)
            except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile) as error:
                platform.log_event("request_failed", route=self.path, error_type=type(error).__name__)
                log("Request failed: " + type(error).__name__)
                self.send({"error": str(error) if isinstance(error, ValueError) else type(error).__name__}, 400)

        do_POST = dispatch
        do_GET = dispatch
    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, default=Path(__file__).with_name("connection.json"))
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=23121)
    args = parser.parse_args()
    values = json.loads(args.connection.read_text(encoding="utf-8"))
    if len(values["token"]) < 32:
        raise ValueError("service token is missing")
    cache_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "paper2md-service"
    cache = cache_root / "local"
    cache.mkdir(parents=True, exist_ok=True)
    prune_temporary(cache_root, exclude=(cache,))
    with lock_service(cache / "service.lock"):
        platform = FilePlatform(Path(values["windows_vault_root"]), values["papers_vault_path"], cache,
                                values["translation_filename"])
        server = make_server(platform, values["token"], args.bind, args.port)
        platform.log_event("started", bind=args.bind, port=server.server_port)
        log(f"paper2md service listening on {args.bind}:{args.port}")
        log(f"Vault: {platform.papers}; temporary logs: {cache}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            log("Service stopped")
        finally:
            server.server_close()
            platform.log_event("stopped")


if __name__ == "__main__":
    main()
