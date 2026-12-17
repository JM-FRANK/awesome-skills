# Quality rules

These rules define faithful Markdown for any PDF. Apply every one; a calling skill adds its own rules on top and overrides none of these unless it says so.

## Body text

Transcribe everything: every paragraph, list, caption, footnote, and number on every page.

- Reproduce headings with `#` levels that match the document's hierarchy, and lists as Markdown lists.
- Keep the authors' wording and every numerical value exactly as printed.
- Mark explicit emphasis with `*italic*` and `**bold**`. Mathematical variables stay in LaTeX.
- Repair hard wraps, hyphenated line breaks, interleaved columns, and text duplicated across a page break.
- Use straight double quotes (`"..."`) in prose, `–` for an en dash, and `—` for an em dash.
- Restore alphabetic sublists as plain `(a)`, `(b)` labels; `[(a)]` is a conversion artifact.
- Remove OCR control characters and repair split words.

## Mathematics and verbatim content

- Inline mathematics is `$...$`. Display mathematics sits between two standalone `$$` lines, with no `\begin{equation}` wrapper and no nested `$`.
- Standalone quotations, prompts, pseudocode, program output, questionnaires, and verbatim examples go in fenced code blocks; use `text` when no language applies. Fence contents are verbatim.
- Footnotes are `[^n]`; every reference has exactly one definition.

## Tables

Convert every table to Markdown first, then judge the converted structure. Keep it as Markdown whenever pipe-table syntax plus the extensions below express its structure; merged cells and multilevel headers alone are no reason for an image.
Use an image only when the relationships cannot be expressed with these forms, or conversion distorted the content beyond reliable repair. Keep captions and original positions. HTML `<table>` is never emitted.

Cells are separated by `|`; the delimiter row sets alignment: `:---` left, `:---:` center, `---:` right.

A cell containing only `<` merges into the cell or merged region to its left:

```md
| Group A | < | Group B |
| --- | --- | --- |
| 10 | 20 | 30 |
```

A cell containing only `^` merges into the cell or merged region above:

```md
| Group | Score |
| --- | --- |
| A | 90 |
| ^ | 80 |
```

`<` and `^` together form one continuous rectangle anchored at its top-left cell:

```md
| A | < | B |
| --- | --- | --- |
| ^ | ^ | C |
```

A complete column whose cells contain only `-` marks every column to its left as row headers; the column itself is hidden when rendered:

```md
| Name | - | Score |
| :--- | --- | :---: |
| Tom | - | 90 |
| Jack | - | 80 |
```

`<` and `^` are structural only as the complete cell content; they never share a cell with text.

## Images

Store images under `attachments/` and reference them as `![description](attachments/<filename>)`, next to their captions.
Prefer the original embedded image when it matches the page; otherwise crop the region from the PDF. Crop coordinates are pixels at the chosen DPI. This crops a region 1200 wide and 700 high starting at `(100, 200)` on page 3:

```bash
pdftoppm -f 3 -l 3 -r 180 -x 100 -y 200 -W 1200 -H 700 \
  -singlefile -png <input.pdf> <attachments>/table-02
```

## Page review

After the Markdown is assembled and after every automated edit, render each PDF page to PNG with `pdftoppm` and compare it with the Markdown, first page through last:

- Sections, paragraphs, and lists are complete and in reading order; prose split around a float or column boundary is rejoined.
- Every displayed formula matches symbol by symbol.
- Footnotes, emphasis, and verbatim content match.
- Every image, table, and caption is present and correct.
- Numerical values are exact.

Correct what differs, then recheck the pages the correction touched. The review is complete when every page has been compared after the last edit that affected it; a text-coverage score or a validator does not stand in for it.
