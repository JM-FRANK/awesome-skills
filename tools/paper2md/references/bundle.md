# Bundle

A **bundle** is the published form of one paper: a directory in the library's papers folder.

```text
<papers folder>/<paper-id>/
├── _paper-index.md
├── paper.pdf
├── paper.md
├── paper-map.json
├── <translation_filename>   # only when a translation exists; name from paths.translation_filename
└── attachments/
```

Nothing else belongs in it. Every path inside a bundle is a Vault path with `/` separators; a host path such as `C:\...` or `/mnt/c/...` never appears. Bundle files are regular files, never symlinks.

## Paper ID

`shorttitle(5, 5) + auth.lower + year`, in Better BibTeX's sense: up to five significant title words, each capitalized, then the first author's family name in lowercase, then the publication year. A shorter title uses fewer words. `scripts/paper_id.py` computes it. There is no collision suffix: when the destination exists, stop.

## `paper.md` and the translation

`paper.md` follows `<pdf2md>/references/quality.md`, [normalization.md](normalization.md), and [citations.md](citations.md). A translation has exactly the same number of physical lines as `paper.md`.

## `_paper-index.md`

```yaml
type: paper
title:
zotero-key:
citekey:
authors: []
year:
item-type:
publication:
doi:
repository:
archive-id:
version:
url:
paper:
pdf:
translation:        # only when the translation file exists
tags: []
reading-status: unread
rating:
created: YYYY-MM-DD
```

- Bibliographic fields carry Zotero's values as they are. `paper`, `pdf`, and `translation` are full Vault-path wikilinks to the sibling files. Both groups are machine-maintained.
- `tags`, `reading-status` (`unread`, `reading`, `read`), `rating` (empty or 1–5), and `created` belong to the user and survive every refresh, as do unknown fields and the body below the frontmatter.
- `version` is the paper's or preprint's version, taken from the exact source metadata or Zotero's Extra field. Zotero's object `version` is a database revision and is never this field.
- `aliases`, `source`, `source-id`, and `zotero-tags` are not emitted.

`finalize` refreshes the index; `scripts/update_paper_index.py <bundle> [metadata.json]` does it alone.

## `paper-map.json`

Maps each PDF page to line ranges of `paper.md`, under the schema at `paths.schema`:

- `pdfPath` and the other paths are Vault paths sharing one parent directory; `mapKey` is the lowercase SHA-256 of the UTF-8 `pdfPath`.
- Pages and lines are one-based; range endpoints are inclusive.
- Every physical PDF page appears exactly once, with zero, one, or several ranges.
- Ranges within a page are ordered, non-overlapping, and non-adjacent; ranges of adjacent pages may overlap.
- Boundaries are broad: a start rounds down and an end rounds up when content crosses a line.
- `pdfPageCount` and `markdownLineCount` equal the current files.

For PDF drafts, the mapper matches normalized fragments unique to one page of the exported structured content. A page can own separate line ranges when a table moves in reading order. If structured data is absent or cannot locate every page, the mapper estimates boundaries from PDF text. Review those boundaries against the PDF. The comparison command computes a preview in memory for active jobs and uses the saved map for published bundles.

Any change to the physical lines of `paper.md`, or to `paper.pdf`, requires a new map. `finalize` regenerates it; `scripts/generate_map.py <bundle>` does it alone, on a frozen `paper.md`.

## Validation

`paper2md_cli.py validate` checks the directory structure, the index, the map's schema and counts, attachment references, citations and their provenance, the single References heading and its numbered list, footnotes, fences, display math, and prohibited markup. A pass establishes structure only; fidelity to the PDF is established by the review in [ingestion.md](ingestion.md).
