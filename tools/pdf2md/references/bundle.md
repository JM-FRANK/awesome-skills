# Delivery format v1

```text
bundle/
├── document.md
├── attachments/
└── manifest.json
```

The ZIP holds these entries at its root. `attachments/` may be empty. Filenames are UTF-8 with `/` separators.
The bundle contains only the body text, its images, and the manifest.

`document.md` is standard Markdown with LaTeX math and footnotes. Images are PNG, JPEG, WebP, GIF, or SVG, referenced by relative `attachments/` paths; a link target containing spaces is enclosed in `<...>`.
Crop images as the [quality rules](quality.md#images) describe.

## Validate and pack

```bash
python3 <pdf2md>/scripts/bundle.py validate <work>/bundle
python3 <pdf2md>/scripts/bundle.py pack <work>/bundle --output <output.zip>
```

`validate` requires Pandoc and checks the Markdown, attachment paths, and package structure. `pack` writes `manifest.json`:

```json
{
  "format": "pdf2md",
  "version": 1,
  "markdown": "document.md",
  "attachments": ["attachments/table-02.png"]
}
```

A consumer reads the manifest by format and version, then loads the body and resources by relative path.
