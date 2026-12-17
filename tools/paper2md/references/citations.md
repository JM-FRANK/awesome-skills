# Citations

Every in-text bibliographic citation in `paper.md` is a bracketed Pandoc citation, `[@key]` or `[@key1; @key2]`, whose key is the **authoritative key**: the one Better BibTeX returns for the cited work's Zotero item.

A citation passes through three identities, and the job records all three:

| Identity | What it is |
| --- | --- |
| **Source ID** | The reference's ID in the source: a BibTeX key, or `ref024` for the 24th numbered reference |
| **Provisional key** | A stand-in in Better BibTeX style, `auth.lower + shorttitle(3, 3) + year`, written before Zotero is consulted |
| **Authoritative key** | The key Better BibTeX returns after the work is matched or created in Zotero |

A well-formed key proves nothing about resolution. Only an authoritative key may be published; a source ID or provisional key in a published body is a defect, and so is a citation rewritten as plain author-year text.

## Before the first write

Check against the source that every citation in the body is captured, each points at the right reference, and the bibliographic fields are parsed faithfully. Fix the input first. An entry you are unsure of stays pending; no item is created from unverified metadata.

## With a structured bibliography (routes 1 and 2)

1. On route 1, inject citations from the oracle into the HTML-derived body:

   ```bash
   .venv/bin/python scripts/inject_citations.py <paper.md> <oracle.md> <paper.bbl>
   ```

   The oracle replaces citation spans only, never a whole line, formula, code block, image, or table; the script refuses unsafe or ambiguous replacements. `--source-ids` keeps the BBL source IDs as provisional keys.

2. Synchronize against the source's bibliography, whose entry keys are the source IDs:

   ```bash
   .venv/bin/python scripts/sync_zotero_citations.py <paper.md> <bibliography>           # read-only
   .venv/bin/python scripts/sync_zotero_citations.py <paper.md> <bibliography> --apply
   ```

   | `<bibliography>` | How it is read | Its records are |
   | --- | --- | --- |
   | `.bib` | Converted by Pandoc | Trusted metadata |
   | `.bbl` written by biblatex | Read field by field | Trusted metadata |
   | `.bbl` with `\bibitem` entries | Each entry parsed as formatted text | Resolved through the registry and given a level, exactly as on route 3 |
   | `.json` | CSL JSON as given | Trusted metadata; this is the form for a reviewed stage |

   Prefer the `.bib` when the source ships both. A `\bibitem` entry that reaches level C or D is printed with its text for review.

## Without one (route 3)

1. Turn numbered citation clusters into provisional keys derived from the numbered References. An entry whose title cannot be identified gets the key `ref<number>`, is listed as `unidentified-title`, and continues with the rest:

   ```bash
   .venv/bin/python scripts/normalize_numeric_citations.py <paper.md> --dry-run --print-map
   .venv/bin/python scripts/normalize_numeric_citations.py <paper.md>
   ```

2. Synchronize:

   ```bash
   .venv/bin/python scripts/sync_pdf_citations.py <paper.md> --apply
   ```

   Each reference gets a level:

   | Level | Meaning | Outcome |
   | --- | --- | --- |
   | A | A DOI, arXiv ID, PMID, or ISBN resolved | Created or reused automatically |
   | B | Crossref returned exactly one result matching normalized title, first author, and year | Created or reused automatically |
   | C | Parsed, but the lookup failed or was not unique | Reported, not created |
   | D | The reference could not be parsed completely | Reported, not created |

   A nonzero exit lists the C and D references.

## What synchronization does

- Searches the local Zotero library first by every stable identifier, then by strict title, author, and year. DOI URL forms and ISBN punctuation are normalized before comparison, and comma-form names parse as `family, given`.
- With `zotero.metadata_mode = "hybrid"`, enriches a missing DOI or arXiv record from its registry and searches locally again. Registry values win over the bibliography's; the bibliography fills what the registry lacks. `"bib"` uses the bibliography as given.
- Creates a metadata-only item for a work still missing, in the `zotero.reference_collection` collection. A reused item keeps its key, collections, and attachments. Entries in one bibliography with the same normalized title, first author, and year share one item.
- Replaces provisional keys in citation spans with authoritative keys, leaving line count and the References text unchanged.
- Creates no attachment, and never merges or deletes a Zotero item.

Both sync commands run a local source-ID and key check before any network work, default to read-only, and write only with `--apply`. A separate dry run is optional.

## Unresolved references

A level C result asks for an identity review; it does not show the work is unidentifiable. Look at the PDF's hyperlinks as well as the visible References, since a DOI or arXiv link is often lost in conversion, and verify title, full authors, date, and publication type or version against the publisher, author, or institution record.

A work that exists in several versions, such as a preprint and its published form or a report and a journal article, is registered as the version the reference text names by venue, year, and type. When the text does not settle the version, use the one already in the Zotero library; with neither, report the reference as ambiguous.

A reference you verified personally may be imported in a separate **reviewed stage**: a metadata-only import from your verified metadata that goes through the same deduplication, identity lookup, checkpoints, and key retrieval. The automatic thresholds for levels A and B stay as they are, and a CSL transcription you have not verified creates nothing. Keep the evidence in the job.

If identity is still uncertain, keep the job and report the blocker. The final report states the unresolved C and D counts for the paper and the reason for each, and describes the citation set as fully resolved only when both counts are zero.

## Provenance

The sync commands write `<job>/citation-status.json`, outside `bundle/`, recording provisional key → source ID → authoritative key for every cited source. Validation and finalization of a prepared job require it and reject an unresolved outcome, an unknown key, or a citation that vanished from the body.
A custom reviewed-stage wrapper records the same thing by calling `citation_status.record_citation_status(paper, sources, result)` with its exact `sources = {provisional_key: source_id}` and the resolver's own result, before it rewrites keys. A retrieved published paper needs no retroactive provenance.

## Waiting and retrying

A sync can be quiet for a long time. Keep its session and state, and resume the same command after an interruption; successful writes are checkpointed and are not repeated. After a write whose outcome is unknown, inspect Zotero, then rerun with `--after-inspection`.
Zotero writes from different agents run one at a time; see [coordination.md](coordination.md).

When a sync or `finalize` reports `identity-review`, read the generated report and [identity-review.md](identity-review.md), then resume the same command with `--identity-decisions <file>`. The other references continue meanwhile.
