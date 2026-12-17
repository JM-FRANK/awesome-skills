"""Generate the configured Better BibTeX-style paper directory name."""

import re
import unicodedata
from typing import Any

from inject_citations import SKIP_WORDS
from update_paper_index import publication_year


def plain(value: str) -> str:
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def short_title(title: str) -> str:
    words: list[str] = []
    for raw in plain(title).split():
        cleaned = re.sub(r"[^A-Za-z0-9]", "", raw)
        if cleaned and cleaned.casefold() not in SKIP_WORDS:
            words.append(cleaned)
        if len(words) == 5:
            break
    result = "".join(word[:1].upper() + word[1:] for word in words)
    if not result and any(c.isalpha() and not c.isascii() for c in title):
        result = "".join(c for c in title if c.isalnum())[:40]
    if not result:
        raise ValueError("shorttitle(5, 5) produced no usable title words")
    return result


def author_family(metadata: dict[str, Any]) -> str:
    creators = metadata.get("creators")
    candidates: list[dict[str, Any]] = []
    if isinstance(creators, list):
        for role in ("author", "editor", "translator", "collaborator"):
            candidates = [
                creator
                for creator in creators
                if isinstance(creator, dict)
                and (creator.get("role") == role or creator.get("creatorType") == role)
            ]
            if candidates:
                break
        if not candidates:
            candidates = [creator for creator in creators if isinstance(creator, dict)]
    if candidates:
        creator = candidates[0]
        family = creator.get("family") or creator.get("lastName") or creator.get("literal") or creator.get("name")
    else:
        authors = metadata.get("authors")
        family = authors[0] if isinstance(authors, list) and authors else None
        if family:
            family = str(family).strip().split()[-1]
    cleaned = re.sub(r"[^A-Za-z0-9]", "", plain(str(family or ""))).lower()
    if not cleaned:
        cleaned = "".join(c for c in str(family or "") if c.isalnum()).lower()
    if not cleaned:
        raise ValueError("auth.lower produced no usable first-author family name")
    return cleaned


def paper_id(metadata: dict[str, Any]) -> str:
    title = metadata.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("paper ID requires title metadata")
    year = publication_year(metadata)
    if not isinstance(year, int):
        raise ValueError("paper ID requires a publication year")
    return f"{short_title(title)}{author_family(metadata)}{year}"
