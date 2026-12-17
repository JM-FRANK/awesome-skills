#!/usr/bin/env python3
"""Resolve a paper's citations from its bibliography through Zotero and Better BibTeX, without attachments."""

import argparse
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

from inject_citations import SKIP_WORDS, TOKEN
from normalize_numeric_citations import reference_block
from online_metadata import enrich_metadata
from paper2md_config import load_settings
from zotero_local import ZoteroClient, bibliographic_identity
from citation_batch import clean_metadata, resolve_entries, KEY
from citation_syntax import invalid_key_line, body_keys, mask_verbatim
from zotero_identity import write_review_report, arxiv_id
from citation_status import record_citation_status
from bibliography import load as load_bibliography


CITEKEY = re.compile(r"@([A-Za-z0-9_/:+$.-]+)")
CSL_TYPES = {
    "article-journal": "journalArticle",
    "paper-conference": "conferencePaper",
    "book": "book",
    "chapter": "bookSection",
    "webpage": "webpage",
    "report": "report",
}


def normalized(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", folded.casefold())


def approximate_bbt_key(item: dict[str, Any]) -> str:
    authors = item.get("author") or [{}]
    first = authors[0] if isinstance(authors[0], dict) else {}
    surname = first.get("family") or first.get("literal") or "anon"
    surname = re.sub(r"[^A-Za-z0-9]", "", unicodedata.normalize("NFKD", str(surname)).encode("ascii", "ignore").decode()).lower()
    words = [
        word
        for word in TOKEN.findall(str(item.get("title", "")))
        if word.casefold() not in SKIP_WORDS
    ][:3]
    short_title = "".join(
        cleaned[:1].upper() + cleaned[1:]
        for word in words
        if (cleaned := re.sub(r"[^A-Za-z0-9]", "", word))
    )
    date_parts = ((item.get("issued") or {}).get("date-parts") or [[]])[0]
    year = str(date_parts[0]) if date_parts else "nd"
    return f"{surname}{short_title}{year}"


def csl_metadata(item: dict[str, Any]) -> dict[str, Any]:
    creators = []
    for csl_role, zotero_role in (("author", "author"), ("editor", "editor")):
        for person in item.get(csl_role, []):
            if not isinstance(person, dict):
                continue
            if person.get("family") or person.get("given"):
                creators.append(
                    {
                        "role": zotero_role,
                        "given": person.get("given", ""),
                        "family": person.get("family", ""),
                    }
                )
            elif person.get("literal"):
                creators.append({"role": zotero_role, "literal": person["literal"]})
    date_parts = ((item.get("issued") or {}).get("date-parts") or [[]])[0]
    container = str(item.get("container-title", ""))
    url = str(item.get("URL", ""))
    publisher = str(item.get("publisher", ""))
    if not url and publisher.startswith(("http://", "https://")):
        url = publisher
        publisher = ""
    metadata: dict[str, Any] = {
        "itemType": CSL_TYPES.get(str(item.get("type", "")), "webpage"),
        "title": item.get("title", ""),
        "creators": creators,
        "year": date_parts[0] if date_parts else "",
        "containerTitle": container,
        "DOI": item.get("DOI", ""),
        "url": url,
        "volume": item.get("volume", ""),
        "issue": item.get("issue", ""),
        "pages": item.get("page", ""),
        "publisher": publisher,
        "publisherPlace": item.get("publisher-place", ""),
        "ISBN": item.get("ISBN", ""),
        "reportNumber": item.get("number", ""),
    }
    identifier, version = arxiv_id({"url": url, "extra": " ".join((container, str(item.get("note", ""))))})
    formal_type = str(item.get("type", "")) in {"paper-conference", "book", "chapter"}
    formal_doi = metadata["DOI"] and not str(metadata["DOI"]).lower().startswith("10.48550/arxiv.")
    if identifier and not formal_type and not formal_doi:
        identifier += version
        metadata.update(
            itemType="preprint",
            repository="arXiv",
            archiveID=f"arXiv:{identifier}",
            url=f"https://arxiv.org/abs/{identifier}",
        )
    return clean_metadata(metadata)


def cited_bibliography(paper: Path, csl_items: list[dict[str, Any]]) -> tuple[set[str], list[dict[str, Any]]]:
    lines = paper.read_text(encoding="utf-8").splitlines()
    reference_start, reference_end, entries = reference_block(lines)
    body = "\n".join(lines[:reference_start] + lines[reference_end:])
    used = body_keys(body)
    used_folded = {key.casefold() for key in used}
    used_stems = {re.sub(r"(?:1\d{3}|20\d{2})$", "", key).casefold() for key in used}
    references = [normalized(reference) for _, reference in entries]
    matched_items = [
        item
        for item in csl_items
        if (
            str(item.get("id", "")).casefold() in used_folded
            or approximate_bbt_key(item).casefold() in used_folded
            or re.sub(r"(?:1\d{3}|20\d{2})$", "", approximate_bbt_key(item)).casefold() in used_stems
            or (
                (title := normalized(str(item.get("title", ""))))
                and sum(title in reference for reference in references) == 1
            )
        )
    ]
    if len(matched_items) + 1 == len(used):
        unmatched = [item for item in csl_items if item not in matched_items]
        title_matches = [
            item
            for item in unmatched
            if (title := normalized(str(item.get("title", ""))))
            and sum(title in normalized(reference) for _, reference in entries) == 1
        ]
        if len(title_matches) == 1:
            matched_items.append(title_matches[0])
    return used, matched_items


def provisional_matches_used(item: dict[str, Any], used: set[str]) -> bool:
    folded = {key.casefold() for key in used}
    stems = {re.sub(r"(?:1\d{3}|20\d{2})$", "", key).casefold() for key in used}
    source = str(item.get("id", "")).casefold()
    approximate = approximate_bbt_key(item).casefold()
    stem = re.sub(r"(?:1\d{3}|20\d{2})$", "", approximate)
    return source in folded or approximate in folded or stem in stems


def associate_keys(
    used: set[str],
    items: list[dict[str, Any]],
    actual_keys: dict[str, str],
) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for key in sorted(used):
        def rank(item):
            source = str(item.get("id", ""))
            actual = actual_keys.get(source, "")
            approximate = approximate_bbt_key(item)
            if key == source:
                return 0
            if key == actual:
                return 1
            if key == approximate:
                return 2
            if key.casefold() in {source.casefold(), actual.casefold(), approximate.casefold()}:
                return 3
            stem = lambda value: re.sub(r"(?:1\d{3}|20\d{2})$", "", value).casefold()
            return 4 if stem(key) == stem(approximate) else 5
        ranked = [(rank(item), item) for item in items]
        best = min((score for score, _ in ranked), default=5)
        candidates = [item for score, item in ranked if score == best] if best < 5 else []
        if len(candidates) > 1:
            identities = {bibliographic_identity(csl_metadata(item)) for item in candidates}
            if len(identities) != 1:
                raise ValueError(f"ambiguous structured bibliography key: {key}; use exact source IDs")
        if candidates:
            records[key] = candidates[0]
    missing = used - records.keys()
    remaining = [item for item in items if item not in records.values()]
    if len(missing) == len(remaining) == 1:
        records[next(iter(missing))] = remaining[0]
    elif missing:
        raise ValueError("cannot match cited keys to structured bibliography: " + ", ".join(sorted(missing)))
    return records


def replace_body_keys(paper: Path, replacements: dict[str, str]) -> int:
    original = paper.read_bytes().decode("utf-8")
    lines = original.splitlines(keepends=True)
    reference_start, reference_end, _ = reference_block([line.rstrip("\r\n") for line in lines])
    changed = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal changed
        old = match.group(1)
        new = replacements.get(old, old)
        changed += old != new
        return "@" + new

    def replace_region(region: str) -> str:
        masked = mask_verbatim(region)
        output = []
        offset = 0
        for match in CITEKEY.finditer(masked):
            output.append(region[offset:match.start()])
            output.append(replace(match))
            offset = match.end()
        output.append(region[offset:])
        return "".join(output)

    before = replace_region("".join(lines[:reference_start]))
    references = "".join(lines[reference_start:reference_end])
    after = replace_region("".join(lines[reference_end:]))
    updated = before + references + after
    if updated != original:
        temporary = paper.with_name(f".{paper.name}.paper2md-tmp")
        temporary.write_bytes(updated.encode("utf-8"))
        os.replace(temporary, paper)
    return changed


def wait_for_keys(client: ZoteroClient, item_keys: list[str], timeout: float = 8.0) -> dict[str, str]:
    deadline = time.monotonic() + timeout
    result: dict[str, str | None] = {}
    while time.monotonic() < deadline:
        result = client.better_bibtex_citation_keys(item_keys)
        if all(result.get(key) for key in item_keys):
            return {key: str(result[key]) for key in item_keys}
        time.sleep(0.25)
    missing = [key for key in item_keys if not result.get(key)]
    raise RuntimeError(f"Better BibTeX did not generate citation keys for: {', '.join(missing)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("bibliography", type=Path, help="the source's .bib or .bbl, or a reviewed CSL JSON file")
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--apply", action="store_true", help="create missing metadata-only items and update paper.md")
    parser.add_argument("--after-inspection", action="store_true", help="explicitly retry inspected native/mounted uncertain writes")
    parser.add_argument("--identity-decisions", type=Path, help="reviewed candidate decisions; only needed for reported ambiguity")
    args = parser.parse_args()

    # Only a .bib needs a tool from the settings; nothing else is configured until the mapping below succeeds.
    pandoc = load_settings(args.settings).paths.pandoc if args.bibliography.suffix.lower() == ".bib" else ""
    items = load_bibliography(args.bibliography, pandoc)
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    start, end, _ = reference_block(lines)
    if bad := invalid_key_line("\n".join(lines), (start, end)):
        raise ValueError(f"invalid Pandoc citation key on line {bad}; fix before accessing Zotero")
    used, bibliography = cited_bibliography(args.paper, items)
    apply_state = args.paper.parent.parent / "citation-sync-apply-state.json"
    previous = json.loads(apply_state.read_text(encoding="utf-8")) if apply_state.exists() else {}
    saved_keys = previous.get("result", {}).get("keys", {})
    for item in items:
        actual = saved_keys.get(str(item.get("id")))
        if actual in used and item not in bibliography:
            bibliography.append(item)
    # Finish identity association before any collection lookup or library write.
    eligible = [item for item in bibliography if provisional_matches_used(item, used) or saved_keys.get(str(item["id"])) in used]
    records = associate_keys(used, eligible, saved_keys)
    if len({str(item["id"]) for item in eligible}) != len(eligible):
        raise ValueError("duplicate CSL source IDs; fix the bibliography before accessing Zotero")
    eligible = list({str(item["id"]): item for item in records.values()}.values())
    settings = load_settings(args.settings)
    state_path = apply_state if args.apply else args.paper.parent.parent / "citation-sync-dry-run-state.json"
    # A formatted .bbl entry carries its own registry-resolution request; other items are trusted metadata.
    entries = [{"id": str(item["id"]), **(item.get("_entry") or {"metadata": csl_metadata(item)})} for item in eligible]
    decisions = json.loads(args.identity_decisions.read_text(encoding="utf-8")) if args.identity_decisions else None
    result = resolve_entries(settings, entries, apply=args.apply, state_path=state_path, after_inspection=args.after_inspection,
                             identity_decisions=decisions)
    write_review_report(state_path, result)
    actual = result["keys"]
    references = {str(item["id"]): item.get("_reference", "") for item in eligible}
    for source_id, reason in result["unresolved"].items():
        print(f"MISSING {source_id}: {reason}" + (f": {references[source_id]}" if references.get(source_id) else ""))
    replacements = {old: actual[str(item["id"])] for old, item in records.items() if str(item["id"]) in actual}
    if any(not KEY.fullmatch(key) for key in replacements.values()):
        raise ValueError("Better BibTeX returned an invalid Pandoc key; paper.md was not changed")
    if args.apply:
        record_citation_status(args.paper, {old: str(item["id"]) for old, item in records.items()}, result)
    changed = replace_body_keys(args.paper, replacements) if args.apply else 0
    for old, new in sorted(replacements.items()):
        if old != new:
            print(f"REKEY {old} -> {new}")
    unresolved = len(used) - len(replacements)
    print(f"citations={len(used)} existing={result['existing']} created={result['created']} "
          f"enriched={result['enriched']} unresolved={unresolved} replacements={changed} "
          f"mode={'apply' if args.apply else 'dry-run'}")
    return 2 if args.apply and unresolved else 0


if __name__ == "__main__":
    raise SystemExit(main())
