#!/usr/bin/env python3
"""Fetch Zotero-compatible metadata for one exact arXiv identifier."""

import argparse
import json
import re
from pathlib import Path
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


ATOM = "http://www.w3.org/2005/Atom"
ARXIV = "http://arxiv.org/schemas/atom"
IDENTIFIER = re.compile(r"^(?P<base>(?:[a-z-]+/)?\d{4}\.\d{4,5})(?:v(?P<version>\d+))?$", re.IGNORECASE)


def parse_entry(xml: bytes, requested_id: str) -> dict:
    match = IDENTIFIER.fullmatch(requested_id)
    if not match:
        raise ValueError(f"invalid arXiv identifier: {requested_id}")
    root = ET.fromstring(xml)
    entry = root.find(f"{{{ATOM}}}entry")
    if entry is None:
        raise ValueError(f"arXiv returned no entry for {requested_id}")

    def text(name: str) -> str:
        value = entry.findtext(f"{{{ATOM}}}{name}")
        return " ".join(value.split()) if value else ""

    entry_id = text("id").rsplit("/", 1)[-1]
    resolved = IDENTIFIER.fullmatch(entry_id)
    if not resolved:
        raise ValueError(f"arXiv returned an invalid entry ID: {entry_id}")
    if match.group("version") and resolved.group("version") != match.group("version"):
        raise ValueError(f"arXiv returned {entry_id} for requested {requested_id}")
    base = resolved.group("base")
    version = resolved.group("version")
    authors = [
        " ".join((author.findtext(f"{{{ATOM}}}name") or "").split())
        for author in entry.findall(f"{{{ATOM}}}author")
    ]
    primary = entry.find(f"{{{ARXIV}}}primary_category")
    category = primary.attrib.get("term", "") if primary is not None else ""
    metadata = {
        "itemType": "preprint",
        "title": text("title"),
        "creators": [
            {
                "role": "author",
                "given": name.rsplit(" ", 1)[0] if " " in name else "",
                "family": name.rsplit(" ", 1)[-1],
                "fullName": name,
            }
            for name in authors
            if name
        ],
        "date": text("published")[:10],
        "abstract": text("summary"),
        "repository": "arXiv",
        "archiveID": f"arXiv:{base}",
        "DOI": f"10.48550/arXiv.{base}",
        "url": f"https://arxiv.org/abs/{base}",
        "extra": {"raw": f"arXiv:{base} [{category}]".rstrip()},
    }
    if version:
        metadata["version"] = int(version)
        metadata["extra"]["raw"] += f"\nversion: {version}"
    return metadata


def fetch(identifier: str) -> dict:
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"id_list": identifier, "max_results": 1}
    )
    request = urllib.request.Request(url, headers={"User-Agent": "paper2md/1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return parse_entry(response.read(), identifier)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identifier")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        metadata = fetch(args.identifier)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + ".tmp")
        temporary.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(args.output)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.error(str(error))
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
