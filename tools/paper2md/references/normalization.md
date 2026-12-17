# Normalization

Turn the draft into a faithful `paper.md`. The general Markdown rules — body text, mathematics, verbatim content, tables, images, and the page review — are in `<pdf2md>/references/quality.md` and all apply. This file adds what is specific to a paper in the library.
Scripts do the deterministic rewrites named below; reading order, paragraph reconstruction, formulas, emphasis, verbatim regions, and table representation are your judgment.

## Scope and shape

- Keep the paper's English content only: no translation, summary, note, or generation commentary.
- The paper title is the level-one heading; main sections start at level two.
- Omit the title-page author byline and contact details. Keep everything else the PDF prints, including material after References such as appendices, checklists, and author biographies.
- Each ordinary paragraph is one physical line. The page map and the translation both count physical lines.
- No YAML frontmatter, HTML comments, Obsidian transclusions, or block IDs.

## Literal text in Obsidian

- An XML tag or literal comparison printed in prose is inline code, as in `` `<goal>` ``; `&lt;goal&gt;` is an artifact. Check the PDF first, and leave code, equations, links, and References alone.
- A literal `#text` in prose is inline code, so Obsidian reads no tag.
- A literal `[text]` in prose is inline code, so it reads as no link.
- These three rules reach table headers, cells, and captions. Headings, citations, footnotes, links, image syntax, existing inline code, fences, and mathematics stay as they are.

## References section

The paper has one References heading. Its entries keep their printed wording and form one continuous numbered list starting at `1.`, with no blank lines between entries. `scripts/normalize_references.py <paper.md>` rewrites the entries into that list and leaves trailing non-reference content untouched.

## Internal links

Do these in order, each after its targets are final.

1. **Converter page anchors.** On a draft that contains them, before citation work:

   ```bash
   .venv/bin/python scripts/clean_page_anchors.py <job>/bundle/paper.md --report <job>/page-anchor-review.json
   .venv/bin/python scripts/clean_page_anchors.py <job>/bundle/paper.md --apply --report <job>/page-anchor-review.json
   ```

   The first run is read-only. `--apply` unwraps recognized page links, keeping their visible labels, and removes empty unreferenced `page-N` anchors. Standard output counts the remaining cases by review group; open the report only for a group that needs action. Unknown syntax is left for you.

2. **Section references** become same-file heading links such as `[[#3.3 Register and Style|§3.3]]`: `scripts/link_sections.py <paper.md>`, with `--reference SOURCE=LABEL` for a reference it cannot resolve alone.

3. **Figure references**, once image paths and captions are final, become attachment links such as `[[attachments/fig_01.png|Fig. 1]]`: `scripts/link_figures.py <paper.md>`. It links only uniquely resolvable references and keeps the visible wording.

Table references stay plain text. Remove remaining internal HTML anchors; keep external URLs.

## Agent-selected rewrites

| Command | Use |
| --- | --- |
| `scripts/restore_lead_emphasis.py --label <label> <paper.md>` | Restore bold on a lead label that the TeX source emphasizes explicitly |
| `scripts/replace_complex_tables.py --replace 'Table 1=attachments/table-1.png' <paper.md>` | Replace a table you judged unrepresentable with its image, keeping the caption |
| `scripts/normalize_citations.py <paper.md>` | Normalize citation brackets and prose quotes in place |

Generate `_paper-index.md` and `paper-map.json` only after `paper.md` is final; see [bundle.md](bundle.md).
