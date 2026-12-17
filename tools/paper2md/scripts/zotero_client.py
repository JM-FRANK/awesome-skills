#!/usr/bin/env python3
"""Probe or authorize the configured Zotero 10 Local API adapter."""

import argparse
import json
from pathlib import Path
import re
from dataclasses import replace

from paper2md_config import load_settings
from zotero_local import ZoteroClient
from zotero_identity import IdentityReview


def inspect_paper(client, settings, *, metadata=None, item_key=None):
    """Inspect native Zotero records; attachment records do not prove disk existence."""
    review = False
    if item_key:
        if not re.fullmatch(r"[A-Z0-9]{8}", item_key):
            raise ValueError("item key must contain eight uppercase letters or digits")
        items = [client.get_item(item_key)]
    else:
        try:
            items = client.find_items(metadata or {})
        except IdentityReview as error:
            items = error.review["candidates"]
            review = True
    if len(items) > 1:
        review = True
    windows = settings.runtime.mode == "wsl-service"
    root = settings.bridge.windows_vault_root if windows else str(settings.paths.vault_root)
    # Compare path components, not substring matches against unrelated attachments.
    def parts(value):
        value = str(value).replace("\\", "/").rstrip("/")
        return tuple(p.casefold() if windows else p for p in value.split("/"))
    papers = parts(root + "/" + settings.paths.papers_vault_path)
    records = []
    for item in items:
        if item.get("itemType") in {"attachment", "note", "annotation"}:
            continue
        attachments = []
        start = 0
        while True:
            children = client._read(f"/users/{settings.zotero.user_id}/items/{item['key']}/children?limit=100&start={start}")
            if not isinstance(children, list):
                raise RuntimeError("Zotero children lookup returned no list")
            for row in children:
                child = row.get("data", row)
                if child.get("itemType") != "attachment" or child.get("deleted"):
                    continue
                path = child.get("path", "")
                components = parts(path)
                linked = (child.get("linkMode") == "linked_file"
                          and len(components) == len(papers) + 2
                          and components[:len(papers)] == papers
                          and components[-1] == "paper.pdf")
                attachments.append({"key": child.get("key"), "title": child.get("title"),
                                    "path": path, "paper_library_pdf": linked})
            if len(children) < 100:
                break
            start += len(children)
        records.append({"key": item["key"], "title": item.get("title"), "date": item.get("date"),
                        "doi": item.get("DOI"), "url": item.get("url"), "attachments": attachments,
                        "status": "library_pdf_linked" if any(a["paper_library_pdf"] for a in attachments)
                                  else "attachments_only" if attachments else "metadata_only"})
    return {"status": "identity_review" if review else records[0]["status"] if records else "not_found",
            "records": records, "files_verified": False}


def store_write_key(path: Path, key: str) -> None:
    text = path.read_text(encoding="utf-8")
    replacement = f'write_key = "{key}"'
    updated, count = re.subn(r'^write_key\s*=\s*"[^"]*"\s*$', replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise ValueError("settings must contain exactly one quoted zotero.write_key")
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(updated, encoding="utf-8")
    temporary.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("probe", "authorize", "inspect"))
    parser.add_argument("--title", help="exact paper title for inspection")
    parser.add_argument("--doi", help="DOI for inspection")
    parser.add_argument("--arxiv", help="arXiv identifier for inspection")
    parser.add_argument("--key", help="known Zotero item key for inspection")
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--with-better-bibtex", action="store_true", help="also check the read-only citation-key interface")
    args = parser.parse_args()
    try:
        settings = load_settings(args.settings)
        if not settings.zotero.enabled:
            raise ValueError("Zotero is disabled in settings")
        client = ZoteroClient(settings.zotero)
        if args.command == "probe":
            result = client.probe()
            print(f"OK: Zotero Local API v{result['api_version']} schema={result['schema_version']}")
            if args.with_better_bibtex:
                client.better_bibtex_citation_keys([])
                print("OK: Better BibTeX citation-key interface (read-only)")
        elif args.command == "inspect":
            metadata = {k: v for k, v in (("title", args.title), ("DOI", args.doi),
                                          ("archiveID", "arXiv:" + args.arxiv if args.arxiv else None)) if v}
            if not (metadata or args.key):
                raise ValueError("inspect requires --title, --doi, --arxiv or --key")
            print(json.dumps(inspect_paper(client, settings, metadata=metadata, item_key=args.key), ensure_ascii=False))
        else:
            if not settings.zotero.write_enabled:
                raise ValueError("set zotero.write_enabled = true before authorization")
            key = client.authorize()
            store_write_key(settings.source, key)
            print("OK: Zotero write authorization stored in .paper2md.setting.toml")
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
