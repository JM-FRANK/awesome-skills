"""Resolve a whole citation bibliography on the Zotero host, with write receipts."""

import base64
import hashlib
import json
from pathlib import Path
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from online_metadata import enrich_metadata, crossref_search
from zotero_local import Response, ZoteroClient
from citation_syntax import KEY
from zotero_identity import IdentityReview, reviewed_lookup

def clean_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    result = dict(metadata)
    result["creators"] = [dict(creator) for creator in metadata.get("creators", [])]
    for creator in result["creators"]:
        # Personal-name suffixes here are contribution/affiliation markers, not surnames.
        for field in ("family", "given", "firstName", "lastName"):
            if isinstance(creator.get(field), str):
                creator[field] = re.sub(r"[*＊†‡]+$", "", creator[field].strip())
    # A proceedings ISBN identifies its container, not an individual article.
    if result.get("itemType") != "book":
        result.pop("ISBN", None)
        result.pop("isbn", None)
    return result


def save_state(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


class UncertainWrite(RuntimeError):
    pass


class ReceiptTransport:
    """Persist successful writes before the next citation; do not blindly repeat a lost write."""
    def __init__(self, transport, state: dict, persist, *, inspected_attempt: int = 0):
        self.transport, self.state, self.persist = transport, state, persist
        self.inspected_attempt = inspected_attempt

    def request(self, method, url, *, headers=None, payload=None):
        if method == "GET" or "/better-bibtex/" in url:
            return self.transport.request(method, url, headers=headers, payload=payload)
        normalized_headers = {k: v for k, v in (headers or {}).items() if k != "Zotero-Write-Token"}
        identity = json.dumps([method, url, payload], sort_keys=True)
        writes = self.state.setdefault("writes", {})
        previous = writes.get(identity)
        if previous and "response" in previous:
            response = previous["response"]
            return Response(response["status"], response["headers"], base64.b64decode(response["body"]))
        pending = [value for value in writes.values() if "response" not in value]
        if any(value.get("attempt", 0) >= self.inspected_attempt for value in pending):
            raise UncertainWrite("A Zotero write was interrupted; inspect Zotero, then rerun the command with --after-inspection")
        write_token = uuid.uuid4().hex
        writes[identity] = {"started": True, "attempt": self.inspected_attempt}
        self.persist()
        request_headers = {**normalized_headers, "Zotero-Write-Token": write_token}
        response = self.transport.request(method, url, headers=request_headers, payload=payload)
        if 200 <= response.status < 300:
            writes[identity]["response"] = {"status": response.status, "headers": response.headers,
                                            "body": base64.b64encode(response.body).decode()}
        else:
            # A rejected request is returned to the caller; a later inspected attempt may retry it.
            writes.pop(identity)
        self.persist()
        return response


def validate_entries(entries: list[dict]):
    seen = set()
    for entry in entries:
        identity = entry.get("id")
        if not isinstance(identity, str) or not identity or identity in seen:
            raise ValueError("citation entries require unique, non-empty source IDs")
        seen.add(identity)
        if not isinstance(entry.get("metadata"), dict) or not any(
            entry["metadata"].get(field) for field in ("title", "DOI", "archiveID", "ISBN", "PMID")
        ):
            raise ValueError(f"citation {identity} is missing metadata/title")


def batch_inputs(entries, apply, settings):
    return [entries, apply, settings.metadata_mode, settings.reference_collection]


def resolve_batch(entries: list[dict], client: ZoteroClient, *, apply: bool,
                  state_path: Path | None = None, inspected_attempt: int = 0,
                  progress=lambda message: None, enrich=enrich_metadata, identity_decisions=None) -> dict:
    validate_entries(entries)
    entries = sorted(({**entry, "metadata": clean_metadata(entry["metadata"])} for entry in entries), key=lambda entry: entry["id"])
    inputs = batch_inputs(entries, apply, client.settings)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path and state_path.exists() else {}
    if state and state.get("inputs") != inputs:
        raise ValueError("citation checkpoint belongs to another bibliography")
    state.setdefault("inputs", inputs)
    state.setdefault("entries", {})
    def persist():
        if state_path:
            save_state(state_path, state)
    persist()
    if state_path:
        client.transport = ReceiptTransport(client.transport, state, persist, inspected_attempt=inspected_attempt)
    resolved = {}
    unresolved = {}
    reviews = {}
    source_metadata = {entry["id"]: entry["metadata"] for entry in entries}
    for source_id, decision in (identity_decisions or {}).items():
        if not isinstance(decision, dict):
            raise ValueError("identity decisions must contain decision objects")
        if source_id not in source_metadata or decision.get("source_metadata", source_metadata[source_id]) != source_metadata[source_id]:
            raise ValueError("identity decision is stale; source bibliography changed")
    def lookup(source_id, metadata):
        try:
            decision = (identity_decisions or {}).get(source_id)
            # Enriched records can have different fields; consult their decision
            # at the matching stage rather than rejecting unambiguous source data.
            if decision and decision.get("incoming") != metadata:
                decision = None
            matches = reviewed_lookup(client, metadata, decision)
            if decision:
                state.setdefault("identity_decisions", {})[source_id] = decision
                persist()
            return matches
        except IdentityReview as error:
            reviews[source_id] = error.review
            reviews[source_id]["source_metadata"] = source_metadata[source_id]
            unresolved[source_id] = "identity-review"
            return None
    def separate_record(source_id, metadata):
        decision = (identity_decisions or {}).get(source_id, {})
        return decision.get("separate") is True and decision.get("incoming") == metadata
    collection = state.get("collection")
    # PDF-only registry lookups retain their previous bounded concurrency. All
    # Zotero access and item creation still happen serially on the Zotero host.
    pdf_matches = {}
    pdf_pending = []
    for entry in entries:
        if entry.get("resolution") != "pdf" or entry["id"] in state["entries"]:
            continue
        metadata = entry["metadata"]
        pdf_matches[entry["id"]] = lookup(entry["id"], metadata)
        if pdf_matches[entry["id"]] == [] and not separate_record(entry["id"], metadata):
            pdf_pending.append(entry)
    def pdf_online(entry):
        try:
            if entry["parse_level"] == "A":
                return enrich(entry["metadata"])
            if entry["parse_level"] == "B":
                return crossref_search(entry["metadata"]), "crossref-exact"
        except Exception:
            pass
        return None, "unresolved"
    with ThreadPoolExecutor(max_workers=6) as pool:
        pdf_online_results = dict(zip((entry["id"] for entry in pdf_pending), pool.map(pdf_online, pdf_pending)))
    for index, entry in enumerate(entries, 1):
        source_id = entry["id"]
        title = str(entry["metadata"].get("title") or source_id)
        progress(f"citation {index}/{len(entries)}: {title}")
        saved = state["entries"].get(source_id)
        if saved:
            client.get_item(saved["item_key"])  # Verify a resumed key still exists, without recreating it.
            resolved[source_id] = saved
            continue
        metadata = entry["metadata"]
        if source_id in reviews:
            continue
        matches = lookup(source_id, metadata)
        if matches is None:
            continue
        source = "bib"
        enriched_metadata = metadata
        if not matches and entry.get("resolution") == "pdf" and not separate_record(source_id, metadata):
            level = entry["parse_level"]
            enriched_metadata, source = pdf_online_results[source_id]
            if enriched_metadata is None:
                unresolved[source_id] = "D" if level == "D" else "C"
                continue
            enriched_metadata = clean_metadata(enriched_metadata)
            matches = lookup(source_id, enriched_metadata)
            if matches is None:
                continue
        elif not matches and client.settings.metadata_mode == "hybrid" and not separate_record(source_id, metadata):
            try:
                enriched_metadata, source = enrich(metadata)
                enriched_metadata = clean_metadata(enriched_metadata)
            except Exception as error:
                progress(f"ONLINE_FALLBACK {source_id}: {type(error).__name__}; retaining bibliography")
            if source != "bib":
                matches = lookup(source_id, enriched_metadata)
                if matches is None:
                    continue
        created = False
        if matches:
            item = matches[0]
        elif not apply:
            unresolved[source_id] = "missing-dry-run"
            continue
        else:
            decision = (identity_decisions or {}).get(source_id)
            if decision and decision.get("incoming") != enriched_metadata:
                raise ValueError("identity decision is stale; resolved metadata changed before creation")
            if not client.settings.write_enabled:
                raise ValueError("Zotero writes are disabled")
            if collection is None:
                collection = client.ensure_top_collection(client.settings.reference_collection)[0]["key"]
                state["collection"] = collection
                persist()
            item = client.create_item(enriched_metadata, collection_keys=[collection])
            created = True
        item_key = str(item.get("key", ""))
        if not item_key:
            raise ValueError(f"Zotero returned no key for citation {source_id}")
        saved = {"item_key": item_key, "created": created, "enriched": source != "bib"}
        state["entries"][source_id] = saved
        resolved[source_id] = saved
        persist()
    keys = {}
    if resolved:
        item_keys = sorted({entry["item_key"] for entry in resolved.values()})
        deadline = time.monotonic() + 12
        while True:
            actual = client.better_bibtex_citation_keys(item_keys)
            if all(actual.get(key) for key in item_keys):
                break
            if time.monotonic() >= deadline:
                raise ValueError("Better BibTeX has not generated all citation keys; resume this batch")
            time.sleep(0.25)
        for source_id, entry in resolved.items():
            key = actual[entry["item_key"]]
            if not isinstance(key, str) or not KEY.fullmatch(key):
                raise ValueError(f"Better BibTeX returned a non-Pandoc key for {source_id}: {key!r}; inspect that item")
            keys[source_id] = key
    return {"keys": keys, "items": {key: value["item_key"] for key, value in resolved.items()},
            "unresolved": unresolved, "identity_reviews": reviews,
            "created": sum(entry["created"] for entry in resolved.values()),
            "existing": sum(not entry["created"] for entry in resolved.values()),
            "enriched": sum(entry["enriched"] for entry in resolved.values())}


def resolve_entries(settings, entries: list[dict], *, apply: bool, state_path: Path,
                    after_inspection: bool = False, identity_decisions=None) -> dict:
    """Resolve one bibliography through the configured Zotero channel, checkpointing writes."""
    validate_entries(entries)
    entries = sorted(({**entry, "metadata": clean_metadata(entry["metadata"])} for entry in entries), key=lambda entry: entry["id"])
    previous = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    attempt = previous.get("inspection_attempt", 0) + int(after_inspection)
    inputs = batch_inputs(entries, apply, settings.zotero)
    if previous and previous.get("inputs") != inputs:
        pending = any("response" not in write for write in previous.get("writes", {}).values())
        if pending and not after_inspection:
            raise UncertainWrite("Inspect pending native writes before changing bibliography; use --after-inspection")
        previous = {"inputs": inputs, "entries": {}, "writes": previous.get("writes", {})}
    previous["inputs"] = inputs
    previous["inspection_attempt"] = attempt
    save_state(state_path, previous)
    result = resolve_batch(entries, ZoteroClient(settings.zotero), apply=apply, state_path=state_path,
                           inspected_attempt=attempt, progress=lambda message: print(message, flush=True),
                           identity_decisions=identity_decisions)
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["result"] = result
    save_state(state_path, state)
    return result
