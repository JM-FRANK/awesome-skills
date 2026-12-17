"""Explicit source/provisional/BBT provenance for publication validation.

The job-local manifest is deliberately outside the published bundle. A syntactically
valid Pandoc key alone is not proof that Zotero resolved a source.
"""
import json
from pathlib import Path

from citation_syntax import KEY, body_keys
from normalize_numeric_citations import reference_block


def status_path(paper: Path) -> Path:
    directory = paper.parent.parent if paper.parent.name == "bundle" else paper.parent
    return directory / "citation-status.json"


def save_status(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_status(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("citations"), dict):
        raise ValueError("invalid citation-status.json schema")
    for provisional, entry in data["citations"].items():
        if (not isinstance(provisional, str) or not KEY.fullmatch(provisional) or not isinstance(entry, dict)
                or not isinstance(entry.get("source_id"), str)
                or entry.get("status") not in {"resolved", "unresolved"}):
            raise ValueError("invalid citation status entry")
        if entry["status"] == "resolved" and not KEY.fullmatch(str(entry.get("key", ""))):
            raise ValueError("resolved citation is missing its authoritative key")
    return data


def record_citation_status(paper: Path, sources: dict[str, str], result: dict) -> None:
    """Record exact provisional-key -> source-ID associations, never infer keys.

    Call for every apply result, including partial success, before rewriting body
    keys. Custom PDF workflows must use this same hook.
    """
    path = status_path(paper)
    data = read_status(path) if path.exists() else {"schema_version": 1, "citations": {}}
    for provisional, source_id in sources.items():
        key = result["keys"].get(source_id)
        entry = {"source_id": source_id, "status": "resolved" if key else "unresolved"}
        if key:
            entry["key"] = key
        else:
            entry["reason"] = result.get("unresolved", {}).get(source_id, "unmatched")
        data["citations"][provisional] = entry
    # Do not interpret the same token as both a missing source and a real BBT key.
    authorities = {e["key"] for e in data["citations"].values() if e["status"] == "resolved"}
    if any(k in authorities for k, e in data["citations"].items() if e["status"] == "unresolved"):
        raise ValueError("ambiguous provisional/authoritative citation key collision")
    save_status(path, data)


def citation_body(markdown: str) -> str:
    lines = markdown.splitlines(keepends=True)
    try:
        start, end, _ = reference_block([line.rstrip("\r\n") for line in lines])
    except ValueError:
        # Reference structure has its own validator and diagnostic. Do not mask
        # it on drafts without citations, or hide body citations in bad drafts.
        return markdown
    return "".join(lines[:start] + lines[end:])


def citation_status_error(paper: Path, markdown: str, *, require: bool = False) -> str | None:
    try:
        path = status_path(paper)
        if not path.exists() and not require:
            return None
        used = body_keys(citation_body(markdown))
        if not path.exists():
            return "missing citation-status.json; record source IDs and authoritative keys before publication" if require and used else None
        data = read_status(path)
        entries = data["citations"]
        unresolved = {k for k, e in entries.items() if e["status"] == "unresolved"}
        if unresolved:
            return "unresolved provisional citation key(s): " + ", ".join(sorted(unresolved)) + "; resolve using verified Zotero/BBT identities before publication"
        authoritative = {e["key"] for e in entries.values() if e["status"] == "resolved"}
        unknown = used - authoritative
        if unknown:
            return "citation key(s) lack authoritative mapping: " + ", ".join(sorted(unknown))
        if require and authoritative - used:
            return "resolved citation key(s) missing from body: " + ", ".join(sorted(authoritative - used))
    except (ValueError, OSError, TypeError) as error:
        return f"citation status: {error}"
    return None
