#!/usr/bin/env python3
"""Validate settings offline, print the values the workflow routes on, or configure the Windows file service setup."""

import argparse
import ast
import shutil
import tomllib
from pathlib import Path
import importlib.util
import json
import os
import re
import secrets
import sys
import subprocess

from paper2md_config import load_settings


def secret_status(settings: dict[str, object], section: str, key: str) -> str:
    values = settings.get(section)
    if not isinstance(values, dict):
        return "absent"
    value = values.get(key)
    return "present" if isinstance(value, str) and value.strip() else "absent"


def translation_filename(settings: dict[str, object]) -> str:
    paths = settings.get("paths")
    value = paths.get("translation_filename", "translation.md") if isinstance(paths, dict) else "translation.md"
    return str(value)


def replace_fields(text: str, table: str, changes: dict) -> str:
    match = re.search(r"(?m)^\[" + re.escape(table) + r"\]\s*$", text)
    if match:
        start = match.end()
        following = re.search(r"(?m)^\[", text[start:])
        end = start + following.start() if following else len(text)
        body = text[start:end]
    else:
        start = end = len(text)
        body = ""
    for key, value in changes.items():
        encoded = str(value).lower() if isinstance(value, bool) else json.dumps(value, ensure_ascii=False)
        replacement = f"{key} = {encoded}"
        pattern = r"(?m)^" + re.escape(key) + r"\s*=.*$"
        if re.search(pattern, body):
            body = re.sub(pattern, lambda _match: replacement, body)
        else:
            body = body.rstrip() + "\n" + replacement + "\n"
    if not match:
        body = f"\n[{table}]\n" + body.lstrip()
    return text[:start] + body.rstrip() + "\n\n" + text[end:]


def configure_service(path: Path, windows_root: str, work: Path, schema: Path, pandoc: Path,
                      papers_vault_path: str, service_url: str) -> None:
    # This tool is the only agent entry point for inspecting/migrating populated settings.
    text = path.read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    token = raw.get("bridge", {}).get("token") or secrets.token_urlsafe(32)
    changes = {
        "runtime": {"mode": "wsl-service"},
        "paths": {"vault_root": ".run/logical-vault",
                  "papers_vault_path": papers_vault_path,
                  "work": str(work), "schema": str(schema), "pandoc": str(pandoc)},
        "zotero": {"transport": "windows-service", "enabled": True, "write_enabled": True},
        "bridge": {"service_url": service_url, "token": token,
                   "windows_vault_root": windows_root, "timeout_seconds": 120},
    }
    from paper2md_config import validate_service_url
    validate_service_url(service_url)
    for table, values in changes.items():
        text = replace_fields(text, table, values)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.chmod(0o600)
    try:
        load_settings(temporary)
        backup = path.with_suffix(path.suffix + ".pre-service.bak")
        if not backup.exists():
            shutil.copy2(path, backup)
            backup.chmod(0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    print("configuration.setup=wsl-service (credentials retained; backup saved)")


def local_checks(settings) -> bool:
    checks = {
        "python.version": sys.version_info >= (3, 11),
        "python.jsonschema": importlib.util.find_spec("jsonschema") is not None,
        "python.yaml": importlib.util.find_spec("yaml") is not None,
        "paths.schema": settings.paths.schema.is_file(),
        "paths.pandoc": shutil.which(settings.paths.pandoc) is not None,
    }
    entry = settings.parser.pdf2md_root / "scripts/jobs.py"
    checks["parser.pdf2md"] = entry.is_file()
    if entry.is_file():
        result = subprocess.run([sys.executable, str(entry), "check-local"], capture_output=True, text=True)
        checks["parser.channel_dependencies"] = result.returncode == 0
    for executable in ("pdfinfo", "pdftotext", "pdftocairo", "pdftoppm"):
        checks["tools." + executable] = shutil.which(executable) is not None
    ancestor = settings.paths.work
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    checks["paths.work_writable"] = ancestor.is_dir() and os.access(ancestor, os.W_OK)
    if settings.runtime.mode != "wsl-service":
        checks["paths.vault_root"] = settings.paths.vault_root.is_dir()
        checks["paths.vault_writable"] = os.access(settings.paths.vault_root, os.W_OK)
        # A missing mount must not turn into a newly created Linux output tree.
        vault = settings.paths.vault_root.resolve()
        if vault.parts[:2] == ("/", "mnt") and len(vault.parts) >= 3:
            checks["paths.host_mount"] = Path(*vault.parts[:3]).is_mount()
    else:
        print("paths.vault=checked by the file service at publication")
    for name, valid in checks.items():
        print(f"{name}={'OK' if valid else 'FAIL'}")
    return all(checks.values())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--configure-windows-service", action="store_true")
    parser.add_argument("--service-url")
    parser.add_argument("--windows-vault-root")
    parser.add_argument("--papers-vault-path", default="10_Raw/papers")
    parser.add_argument("--work", type=Path, default=Path(".run"))
    parser.add_argument("--schema", type=Path, default=Path("references/paper-map.schema.json"))
    parser.add_argument("--pandoc", type=Path, default=Path(".tools/pandoc-3.11/bin/pandoc"))
    parser.add_argument("--portable-paths", action="store_true", help="Use project-relative work and resource paths")
    args = parser.parse_args()
    try:
        if args.portable_paths:
            text = args.settings.read_text(encoding="utf-8")
            current = load_settings(args.settings)
            base = args.settings.resolve().parent
            bundled_schema = base / "references/paper-map.schema.json"
            if not bundled_schema.exists():
                shutil.copy2(current.paths.schema, bundled_schema)
            changes = {"work": ".run", "schema": "references/paper-map.schema.json"}
            if current.paths.vault_root.is_relative_to(base):
                changes["vault_root"] = current.paths.vault_root.relative_to(base).as_posix()
            executable = Path(current.paths.pandoc)
            if executable.is_absolute() and executable.is_relative_to(base):
                changes["pandoc"] = executable.relative_to(base).as_posix()
            text = replace_fields(text, "paths", changes)
            args.settings.write_text(text, encoding="utf-8")
            args.settings.chmod(0o600)
            print("configuration.paths=project-relative")
        if args.configure_windows_service:
            if not args.windows_vault_root or not args.service_url:
                parser.error("--configure-windows-service requires --windows-vault-root and --service-url")
            configure_service(args.settings, args.windows_vault_root, args.work, args.schema, args.pandoc,
                              args.papers_vault_path, args.service_url)
        with args.settings.open("rb") as stream:
            settings = tomllib.load(stream)
        validated = load_settings(args.settings)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(f"runtime.mode={validated.runtime.mode}")
    print(f"parser.pdf2md_root={validated.parser.pdf2md_root}")
    print(f"parser.engine={validated.parser.engine}")
    print(f"zotero.write_key={secret_status(settings, 'zotero', 'write_key')}")
    print(f"paths.translation_filename={translation_filename(settings)}")
    return 0 if local_checks(validated) else 1


if __name__ == "__main__":
    raise SystemExit(main())
