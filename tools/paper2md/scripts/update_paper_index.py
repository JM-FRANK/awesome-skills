#!/usr/bin/env python3
"""Create or refresh _paper-index.md from Zotero/ZotLit-style JSON metadata."""

import argparse
import json
import re
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

import yaml


INDEX_NAME = "_paper-index.md"
MANAGED_FIELDS = (
    "type",
    "title",
    "zotero-key",
    "citekey",
    "authors",
    "year",
    "item-type",
    "publication",
    "doi",
    "repository",
    "archive-id",
    "version",
    "url",
    "paper",
    "pdf",
    "translation",
)
USER_FIELDS = ("tags", "reading-status", "rating", "created")
REMOVED_FIELDS = {"aliases", "source", "source-id", "zotero-tags"}
MISSING = object()


def first_present(metadata: dict[str, Any], *keys: str) -> tuple[bool, Any]:
    for key in keys:
        if key in metadata:
            return True, metadata[key]
    return False, None


def as_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def author_names(metadata: dict[str, Any]) -> list[str] | object:
    direct = metadata.get("authors", MISSING)
    if direct is not MISSING:
        if direct is None:
            return []
        if not isinstance(direct, list):
            raise ValueError("authors must be a list")
        return [text for value in direct if (text := as_optional_text(value))]

    creators = metadata.get("creators", MISSING)
    if creators is MISSING:
        return MISSING
    if not isinstance(creators, list):
        raise ValueError("creators must be a list")

    authors: list[str] = []
    fallback: list[str] = []
    for creator in creators:
        if not isinstance(creator, dict):
            continue
        name = as_optional_text(
            creator.get("fullName")
            or creator.get("name")
            or creator.get("literal")
        )
        if not name:
            given = as_optional_text(creator.get("given") or creator.get("firstName"))
            family = as_optional_text(creator.get("family") or creator.get("lastName"))
            name = " ".join(part for part in (given, family) if part) or None
        if not name:
            continue
        fallback.append(name)
        if creator.get("role") in (None, "author") or creator.get("creatorType") == "author":
            authors.append(name)
    return authors or fallback


def publication_year(metadata: dict[str, Any]) -> int | None | object:
    if "year" in metadata:
        value = metadata["year"]
    elif "date" in metadata:
        value = metadata["date"]
        if isinstance(value, dict):
            value = value.get("year")
    else:
        return MISSING
    if value in (None, ""):
        return None
    if isinstance(value, int):
        return value
    match = re.search(r"\b([12]\d{3})\b", str(value))
    if not match:
        raise ValueError(f"cannot derive publication year from {value!r}")
    return int(match.group(1))


def extra_version(metadata: dict[str, Any]) -> tuple[bool, Any]:
    extra = metadata.get("extra")
    if isinstance(extra, dict):
        fields = extra.get("fields")
        if isinstance(fields, dict):
            for key, value in fields.items():
                if str(key).lower() == "version":
                    return True, value
    elif isinstance(extra, str):
        for line in extra.splitlines():
            if match := re.match(r"^version\s*:\s*(.+)$", line.strip(), re.IGNORECASE):
                return True, match.group(1)
    return first_present(metadata, "version")


def read_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    if not path.exists():
        return {}, ""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path} must begin with YAML frontmatter")
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration as error:
        raise ValueError(f"{path} has unclosed YAML frontmatter") from error
    parsed = yaml.safe_load("\n".join(lines[1:end])) or {}
    if not isinstance(parsed, dict):
        raise ValueError(f"{path} frontmatter must be a mapping")
    body = "\n".join(lines[end + 1 :]).strip("\n")
    return parsed, body


def vault_root(settings_path: Path) -> Path:
    settings = tomllib.loads(settings_path.read_text(encoding="utf-8"))["paths"]
    root = Path(settings["vault_root"])
    return root if root.is_absolute() else (settings_path.parent / root).resolve()


def vault_link(path: Path, root: Path, alias: str) -> str:
    relative = path.resolve().relative_to(root.resolve()).as_posix()
    return f"[[{relative}|{alias}]]"


def logical_link(directory: str, filename: str, alias: str) -> str:
    target = f"{directory.rstrip('/')}/{filename}" if directory else filename
    return f"[[{target}|{alias}]]"


def metadata_fields(metadata: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    aliases = {
        "title": ("title",),
        "zotero-key": ("zotero-key", "indexedKey"),
        "citekey": ("citekey", "citationKey"),
        "item-type": ("item-type", "itemType"),
        "publication": ("publication", "containerTitle", "publicationTitle"),
        "doi": ("doi", "DOI"),
        "repository": ("repository",),
        "archive-id": ("archive-id", "archiveID"),
        "url": ("url",),
    }
    for output, candidates in aliases.items():
        found, value = first_present(metadata, *candidates)
        if found:
            fields[output] = as_optional_text(value)

    authors = author_names(metadata)
    if authors is not MISSING:
        fields["authors"] = authors
    year = publication_year(metadata)
    if year is not MISSING:
        fields["year"] = year
    found, version = extra_version(metadata)
    if found:
        text = as_optional_text(version)
        fields["version"] = int(text) if text and text.isdigit() else text
    return fields


def update_index(
    paper_dir: Path,
    root: Path,
    metadata: dict[str, Any],
    *,
    created: str | None = None,
    vault_directory: str | None = None,
    translation_filename: str = "translation.md",
) -> Path:
    paper = paper_dir / "paper.md"
    pdf = paper_dir / "paper.pdf"
    if not paper.is_file() or not pdf.is_file():
        raise ValueError("paper directory must contain paper.md and paper.pdf")

    index_path = paper_dir / INDEX_NAME
    existing, body = read_frontmatter(index_path)
    incoming = metadata_fields(metadata)

    paper_lines = paper.read_text(encoding="utf-8").splitlines()
    title_match = re.match(r"^#\s+(.+)$", paper_lines[0]) if paper_lines else None
    if "title" not in incoming and not existing.get("title"):
        if not title_match:
            raise ValueError("paper.md must start with a level-one title")
        incoming["title"] = title_match.group(1).strip()

    result: dict[str, Any] = {
        key: value
        for key, value in existing.items()
        if key not in REMOVED_FIELDS and key not in MANAGED_FIELDS and key not in USER_FIELDS
    }
    result["type"] = "paper"
    for field in MANAGED_FIELDS[1:13]:
        if field in incoming:
            result[field] = incoming[field]
        else:
            result[field] = existing.get(field, [] if field == "authors" else None)
        if field == "authors" and result[field] is None:
            result[field] = []

    result["paper"] = (
        logical_link(vault_directory, "paper.md", "Paper.md")
        if vault_directory is not None
        else vault_link(paper, root, "Paper.md")
    )
    result["pdf"] = (
        logical_link(vault_directory, "paper.pdf", "PDF")
        if vault_directory is not None
        else vault_link(pdf, root, "PDF")
    )
    translation = paper_dir / translation_filename
    if translation.is_file():
        result["translation"] = (
            logical_link(vault_directory, translation_filename, "Translation.md")
            if vault_directory is not None
            else vault_link(translation, root, "Translation.md")
        )

    tags = existing.get("tags", [])
    if not isinstance(tags, list):
        raise ValueError("tags must be a list")
    result["tags"] = tags

    reading_status = existing.get("reading-status", "unread")
    if reading_status not in {"unread", "reading", "read"}:
        raise ValueError("reading-status must be unread, reading, or read")
    result["reading-status"] = reading_status

    rating = existing.get("rating")
    if rating is not None and (not isinstance(rating, int) or isinstance(rating, bool) or not 1 <= rating <= 5):
        raise ValueError("rating must be empty or an integer from 1 to 5")
    result["rating"] = rating

    created_value = created or existing.get("created") or date.today().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(created_value)):
        raise ValueError("created must use YYYY-MM-DD")
    result["created"] = str(created_value)

    ordered = {key: result.get(key) for key in (*MANAGED_FIELDS, *USER_FIELDS) if key in result}
    ordered.update({key: value for key, value in result.items() if key not in ordered})
    frontmatter = yaml.safe_dump(
        ordered,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
        width=4096,
    ).rstrip()
    content = f"---\n{frontmatter}\n---\n"
    if body:
        content += f"\n{body}\n"
    index_path.write_text(content, encoding="utf-8")
    return index_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper_dir", type=Path)
    parser.add_argument("metadata", nargs="?", type=Path, help="Zotero/ZotLit-style metadata JSON; omit for a partial index")
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--created", help="Creation date for a new index (YYYY-MM-DD)")
    args = parser.parse_args()

    raw: dict[str, Any] = {}
    if args.metadata:
        loaded = json.loads(args.metadata.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            parser.error("metadata JSON must be an object")
        raw = loaded.get("zt", loaded)
        if not isinstance(raw, dict):
            parser.error("metadata JSON .zt must be an object")
    try:
        output = update_index(
            args.paper_dir,
            vault_root(args.settings),
            raw,
            created=args.created,
        )
    except (OSError, ValueError, KeyError, tomllib.TOMLDecodeError) as error:
        parser.error(str(error))
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
