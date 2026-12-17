#!/usr/bin/env python3
"""Resolve PDF-only References conservatively through Zotero and Better BibTeX."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import difflib
import re
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from normalize_numeric_citations import TITLE, author_slug, reference_block, reference_key, unquoted_reference_parts, reference_years
from online_metadata import crossref_search, enrich_metadata
from paper2md_config import load_settings
from sync_zotero_citations import CITEKEY, replace_body_keys, wait_for_keys
from zotero_local import ZoteroClient
from citation_batch import resolve_entries
from citation_syntax import invalid_key_line, body_keys
from citation_status import record_citation_status
from zotero_identity import arxiv_id


def sync_references(settings, paper: Path, used: set[str], records: list, apply: bool, *, after_inspection=False, identity_decisions=None) -> int:
    apply_state = paper.parent.parent / "pdf-citation-sync-apply-state.json"
    previous = json.loads(apply_state.read_text(encoding="utf-8")) if apply_state.exists() else {}
    saved_keys = previous.get("result", {}).get("keys", {})
    active = []
    for candidate in records:
        saved = saved_keys.get(candidate.number)
        if saved in used:
            candidate = replace(candidate, provisional_key=saved, provisional_used=True)
        if candidate.provisional_used:
            active.append(candidate)
    entries = []
    unresolved = {}
    for candidate in active:
        if not any(candidate.metadata.get(field) for field in ("title", "DOI", "archiveID", "PMID", "ISBN")):
            unresolved[candidate.number] = "D"
        else:
            entries.append({"id": candidate.number, "metadata": candidate.metadata,
                            "resolution": "pdf", "parse_level": candidate.parse_level})
    state_path = apply_state if apply else paper.parent.parent / "pdf-citation-sync-dry-run-state.json"
    result = resolve_entries(settings, entries, apply=apply, state_path=state_path, after_inspection=after_inspection,
                             identity_decisions=identity_decisions)
    from zotero_identity import write_review_report
    write_review_report(state_path, result)
    unresolved.update(result["unresolved"])
    replacements = {candidate.provisional_key: result["keys"][candidate.number]
                    for candidate in active if candidate.number in result["keys"]}
    if apply:
        record_citation_status(paper, {c.provisional_key: c.number for c in active}, result)
    changed = replace_body_keys(paper, replacements) if apply else 0
    for candidate in active:
        if candidate.number in unresolved:
            print(f"UNRESOLVED [{candidate.number}] level={unresolved[candidate.number]}: {candidate.reference}")
    unmatched = used - {candidate.provisional_key for candidate in active}
    for key in sorted(unmatched):
        print(f"UNRESOLVED key={key} level=D: no unique References entry match")
    count = len(unresolved) + len(unmatched)
    print(f"citations={len(used)} candidates={len(records)} existing={result['existing']} "
          f"created={result['created']} unresolved={count} replacements={changed} "
          f"mode={'apply' if apply else 'dry-run'}")
    return 2 if count else 0


DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.IGNORECASE)
PMID = re.compile(r"\bPMID\s*:?\s*(\d{5,10})\b", re.IGNORECASE)
ISBN = re.compile(r"\b(?:ISBN(?:-1[03])?\s*:?\s*)?((?:97[89][- ]?)?\d(?:[- ]?\d){8,11}[\dX])\b", re.IGNORECASE)


@dataclass(frozen=True)
class Candidate:
    number: str
    provisional_key: str
    reference: str
    metadata: dict[str, Any]
    parse_level: str
    provisional_used: bool


def first_author(reference: str, title_start: int) -> str:
    author_text = reference[:title_start].strip(" ,.")
    slug = author_slug(author_text)
    first = re.split(r"\s+and\s+|,", author_text, maxsplit=1)[0]
    words = re.findall(r"[A-Za-z][A-Za-z'’-]*", first)
    family = words[-1] if words else slug
    return family if family and slug != "anon" else ""


def reference_metadata(reference: str) -> tuple[dict[str, Any], str]:
    title_match = TITLE.search(reference)
    years = reference_years(reference)
    doi_match = DOI.search(reference)
    arxiv_identifier, arxiv_version = arxiv_id({"extra": reference})
    pmid_match = PMID.search(reference)
    isbn_match = ISBN.search(reference)
    metadata: dict[str, Any] = {"itemType": "journalArticle"}
    if title_match:
        metadata["title"] = title_match.group(1).strip(" ,.")
        family = first_author(reference, title_match.start())
        if family:
            metadata["creators"] = [{"role": "author", "family": family, "given": ""}]
    elif parts := unquoted_reference_parts(reference):
        author_text, title_text = parts
        metadata["title"] = title_text
        family = first_author(author_text + ", ", len(author_text))
        if family:
            metadata["creators"] = [{"role": "author", "family": family, "given": ""}]
    if years:
        metadata["year"] = years[-1]
    if doi_match:
        metadata["DOI"] = doi_match.group(0).rstrip(".,;)]}")
    if arxiv_identifier:
        identifier = arxiv_identifier + arxiv_version
        metadata.update(itemType="preprint", repository="arXiv", archiveID=f"arXiv:{identifier}")
    if pmid_match:
        metadata["PMID"] = pmid_match.group(1)
    if isbn_match and "ISBN" in reference.upper():
        article = re.search(r"\b(?:journal|conference|proceedings|proc\.|vol\.|pp\.)", reference, re.IGNORECASE)
        book_publisher = re.search(r"(?:university press|MIT press|CRC press|Addison.Wesley|O'Reilly|Pearson|Wiley|Morgan Kaufmann)", reference, re.IGNORECASE)
        identifier_only = not metadata.get("title") and not metadata.get("creators") and not metadata.get("year")
        if not article and (book_publisher or identifier_only):
            metadata["ISBN"] = re.sub(r"[- ]", "", isbn_match.group(1))
            metadata["itemType"] = "book"
    stable = any(metadata.get(field) for field in ("DOI", "archiveID", "PMID", "ISBN"))
    complete = bool(metadata.get("title") and metadata.get("creators") and metadata.get("year"))
    return metadata, "A" if stable else ("B" if complete else "D")


def candidates(paper: Path) -> tuple[set[str], list[Candidate]]:
    lines = paper.read_text(encoding="utf-8").splitlines()
    start, end, entries = reference_block(lines)
    used = body_keys("\n".join(lines[:start] + lines[end:]))
    output = []
    seen = set()
    for number, reference in entries:
        provisional = reference_key(reference, number)
        if provisional in seen:
            continue
        seen.add(provisional)
        metadata, level = reference_metadata(reference)
        output.append(Candidate(number, provisional, reference, metadata, level, provisional in used))
    unmatched_keys = set(used) - {candidate.provisional_key for candidate in output if candidate.provisional_used}
    for index, candidate in enumerate(output):
        if candidate.provisional_used:
            continue
        year = re.search(r"(?:19|20)\d{2}$", candidate.provisional_key)
        pool = [key for key in unmatched_keys if not year or key.endswith(year.group(0))]
        scores = sorted(
            (
                difflib.SequenceMatcher(
                    None,
                    candidate.provisional_key.casefold(),
                    key.casefold(),
                    autojunk=False,
                ).ratio(),
                key,
            )
            for key in pool
        )
        scores.reverse()
        if not scores or scores[0][0] < 0.78:
            continue
        if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.08:
            continue
        matched_key = scores[0][1]
        output[index] = replace(candidate, provisional_key=matched_key, provisional_used=True)
        unmatched_keys.remove(matched_key)
    return used, output


def online_candidate(candidate: Candidate) -> tuple[dict[str, Any] | None, str]:
    if candidate.parse_level == "A":
        try:
            return enrich_metadata(candidate.metadata)[0], "A"
        except Exception:
            return None, "C"
    if candidate.parse_level == "B":
        try:
            resolved = crossref_search(candidate.metadata)
        except Exception:
            resolved = None
        return (resolved, "B") if resolved else (None, "C")
    return None, "D"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--after-inspection", action="store_true")
    parser.add_argument("--identity-decisions", type=Path, help="reviewed candidate decisions; only needed for reported ambiguity")
    args = parser.parse_args()

    settings = load_settings(args.settings)
    lines = args.paper.read_text(encoding="utf-8").splitlines()
    start, end, _ = reference_block(lines)
    if bad := invalid_key_line("\n".join(lines), (start, end)):
        raise ValueError(f"invalid Pandoc citation key on line {bad}; fix before accessing Zotero")
    used, records = candidates(args.paper)
    decisions = json.loads(args.identity_decisions.read_text(encoding="utf-8")) if args.identity_decisions else None
    return sync_references(settings, args.paper, used, records, args.apply, after_inspection=args.after_inspection,
                       identity_decisions=decisions)


if __name__ == "__main__":
    raise SystemExit(main())
