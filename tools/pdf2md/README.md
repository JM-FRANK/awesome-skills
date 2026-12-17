# pdf2md

Convert a complete PDF to Markdown, review every page against the PDF, keep illustrations and unrepresentable layouts as image attachments, and deliver a self-contained directory or ZIP.

| Topic | Entry point |
| --- | --- |
| Running a conversion | [SKILL.md](SKILL.md) |
| Getting a draft, also from another skill | [references/draft.md](references/draft.md) |
| Markdown rules and page review | [references/quality.md](references/quality.md) |
| Delivery format | [references/bundle.md](references/bundle.md) |
| Connecting a conversion engine | [references/channels.md](references/channels.md) |
| Development conventions | [AGENTS.md](AGENTS.md) |

Scripts are called by absolute path from any project. Register this directory in your skills directory for discovery.
## License

Apache License 2.0; see [LICENSE](LICENSE). The local extraction commands in `references/draft.md` are adapted, with changes, from the `pdf` skill in [anthropics/skills](https://github.com/anthropics/skills), which is distributed under the Apache License 2.0; a copy of that license is kept in `references/draft.LICENSE.txt`.
