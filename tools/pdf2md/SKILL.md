---
name: pdf2md
description: Convert a PDF to faithful Markdown, checking every page against the PDF; keep images and content Markdown cannot represent as image attachments, and deliver a directory or ZIP.
---

# pdf2md

Reproduce the PDF's content and structure in plain Markdown. Text and tables become Markdown; images, and content Markdown cannot represent faithfully, become attachments.

`<pdf2md>` is the directory containing this file, in every pdf2md document. `<work>` is `/tmp/pdf2md/reviews/<task-id>/`.
Unless the user names an output location, deliver `<filename>-md/` and `<filename>-md.zip` next to the PDF.

## Steps

1. **Draft.** Follow [draft acquisition](references/draft.md) to produce `<work>/draft/` for the whole PDF. Done when every PDF page has draft content from exactly one method.
2. **Normalize.** Write `<work>/bundle/document.md` and `<work>/bundle/attachments/` from the draft, applying every [quality rule](references/quality.md).
3. **Review.** Compare every PDF page with the Markdown as the quality rules describe, correct errors, and recheck the affected pages. Done when every page has been compared after the last edit that touched it.
4. **Deliver.** Validate and pack as the [delivery format](references/bundle.md) describes, then report the output path, the number of pages reviewed, and the image attachments.

## Reference

| Need | Read |
| --- | --- |
| Getting a draft: methods, conversion tasks, resuming | [Draft acquisition](references/draft.md) |
| Markdown rules and the page review | [Quality rules](references/quality.md) |
| Bundle layout, image cropping, validation, ZIP | [Delivery format](references/bundle.md) |
| Which conversion channel is active, or adding one | [Channels](references/channels.md) |
| Channel `mineru-cloud`: the hosted MinerU API | [MinerU cloud channel](references/channel-mineru-cloud.md) |

Read only the channel file for the channel in use.
