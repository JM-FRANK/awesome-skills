"""Identifier-based metadata enrichment without downloading attachments."""

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable


ARXIV = re.compile(r"(?:arXiv:)?(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
Fetch = Callable[[str], bytes]
CROSSREF_TYPES = {
    "journal-article": "journalArticle",
    "proceedings-article": "conferencePaper",
    "book": "book",
    "book-chapter": "bookSection",
    "posted-content": "preprint",
    "report": "report",
    "dataset": "dataset",
}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "paper2md/1.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read()


def nonempty_overlay(fallback: dict[str, Any], online: dict[str, Any]) -> dict[str, Any]:
    merged = dict(fallback)
    for key, value in online.items():
        if value not in (None, "", [], {}):
            merged[key] = value
    return merged


def crossref_document(document: dict[str, Any], fallback_type: str = "") -> dict[str, Any]:
    date_parts = (
        document.get("published-print")
        or document.get("published-online")
        or document.get("published")
        or document.get("issued")
        or {}
    ).get("date-parts", [[]])[0]
    creators = [
        {"role": "author", "given": author.get("given", ""), "family": author.get("family", "")}
        for author in document.get("author", [])
        if author.get("given") or author.get("family")
    ]
    item_type = CROSSREF_TYPES.get(str(document.get("type", "")), fallback_type)
    return {
        "itemType": item_type,
        "title": (document.get("title") or [""])[0],
        "creators": creators,
        "year": date_parts[0] if date_parts else "",
        "containerTitle": (document.get("container-title") or [""])[0],
        "DOI": document.get("DOI", ""),
        "url": document.get("URL", ""),
        "volume": document.get("volume", ""),
        "issue": document.get("issue", ""),
        "pages": document.get("page", ""),
        "publisher": document.get("publisher", ""),
    }


def crossref_metadata(doi: str, get: Fetch = fetch) -> dict[str, Any]:
    identifier = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi.strip(), flags=re.IGNORECASE)
    url = "https://api.crossref.org/works/" + urllib.parse.quote(identifier, safe="")
    document = json.loads(get(url).decode("utf-8"))["message"]
    metadata = crossref_document(document)
    metadata["DOI"] = metadata.get("DOI") or identifier
    return metadata


def identity_text(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def metadata_year(metadata: dict[str, Any]) -> str:
    match = re.search(r"(?<!\d)(?:1\d{3}|20\d{2})(?!\d)", str(metadata.get("year", "")))
    return match.group(0) if match else ""


def metadata_author(metadata: dict[str, Any]) -> str:
    creators = metadata.get("creators") or []
    if not creators or not isinstance(creators[0], dict):
        return ""
    return identity_text(creators[0].get("family") or creators[0].get("literal") or "")


def crossref_search(metadata: dict[str, Any], get: Fetch = fetch) -> dict[str, Any] | None:
    title = str(metadata.get("title", ""))
    author = metadata_author(metadata)
    year = metadata_year(metadata)
    if not title or not author or not year:
        return None
    params = urllib.parse.urlencode(
        {
            "query.title": title,
            "query.author": author,
            "filter": f"from-pub-date:{year}-01-01,until-pub-date:{year}-12-31",
            "rows": 5,
        }
    )
    response = json.loads(get("https://api.crossref.org/works?" + params).decode("utf-8"))
    exact = []
    for document in response.get("message", {}).get("items", []):
        candidate = crossref_document(document, str(metadata.get("itemType", "")))
        if (
            identity_text(candidate.get("title")) == identity_text(title)
            and metadata_year(candidate) == year
            and metadata_author(candidate) == author
        ):
            exact.append(candidate)
    return exact[0] if len(exact) == 1 else None


def arxiv_metadata(archive_id: str, get: Fetch = fetch) -> dict[str, Any]:
    match = ARXIV.search(archive_id)
    if not match:
        raise ValueError(f"invalid arXiv identifier: {archive_id}")
    identifier = match.group(1)
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": identifier})
    root = ET.fromstring(get(url))
    atom = "{http://www.w3.org/2005/Atom}"
    arxiv = "{http://arxiv.org/schemas/atom}"
    entry = root.find(f"{atom}entry")
    if entry is None:
        raise RuntimeError(f"arXiv returned no entry for {identifier}")
    names = [node.findtext(f"{atom}name", "").strip() for node in entry.findall(f"{atom}author")]
    creators = []
    for name in names:
        parts = name.rsplit(" ", 1)
        creators.append(
            {"role": "author", "given": parts[0] if len(parts) == 2 else "", "family": parts[-1]}
        )
    published = entry.findtext(f"{atom}published", "")
    return {
        "itemType": "preprint",
        "title": " ".join(entry.findtext(f"{atom}title", "").split()),
        "creators": creators,
        "year": published[:4],
        "repository": "arXiv",
        "archiveID": f"arXiv:{identifier}",
        "DOI": entry.findtext(f"{arxiv}doi", ""),
        "url": f"https://arxiv.org/abs/{identifier}",
        "publication": entry.findtext(f"{arxiv}journal_ref", ""),
    }


def pubmed_metadata(pmid: str, get: Fetch = fetch) -> dict[str, Any]:
    identifier = re.sub(r"\D", "", pmid)
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urllib.parse.urlencode(
        {"db": "pubmed", "id": identifier, "retmode": "json"}
    )
    result = json.loads(get(url).decode("utf-8")).get("result", {}).get(identifier)
    if not isinstance(result, dict):
        raise RuntimeError(f"PubMed returned no entry for {identifier}")
    creators = []
    for author in result.get("authors", []):
        name = str(author.get("name", "")).strip()
        parts = name.rsplit(" ", 1)
        if name:
            creators.append({"role": "author", "family": parts[0], "given": parts[1] if len(parts) == 2 else ""})
    doi = ""
    for article_id in result.get("articleids", []):
        if article_id.get("idtype") == "doi":
            doi = article_id.get("value", "")
            break
    year_match = re.search(r"(?<!\d)(?:1\d{3}|20\d{2})(?!\d)", str(result.get("pubdate", "")))
    return {
        "itemType": "journalArticle",
        "title": str(result.get("title", "")).rstrip("."),
        "creators": creators,
        "year": year_match.group(0) if year_match else "",
        "containerTitle": result.get("fulljournalname", ""),
        "volume": result.get("volume", ""),
        "issue": result.get("issue", ""),
        "pages": result.get("pages", ""),
        "DOI": doi,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{identifier}/",
    }


def isbn_metadata(isbn: str, get: Fetch = fetch) -> dict[str, Any]:
    identifier = re.sub(r"[- ]", "", isbn).upper()
    key = f"ISBN:{identifier}"
    url = "https://openlibrary.org/api/books?" + urllib.parse.urlencode(
        {"bibkeys": key, "format": "json", "jscmd": "data"}
    )
    document = json.loads(get(url).decode("utf-8")).get(key)
    if not isinstance(document, dict):
        raise RuntimeError(f"Open Library returned no entry for {identifier}")
    creators = []
    for author in document.get("authors", []):
        name = str(author.get("name", "")).strip()
        if not name:
            continue
        if "," in name:
            family, given = (part.strip() for part in name.split(",", 1))
        else:
            parts = name.rsplit(" ", 1)
            given, family = (parts[0], parts[1]) if len(parts) == 2 else ("", parts[0])
        creators.append({"role": "author", "given": given, "family": family})
    year_match = re.search(r"(?<!\d)(?:1\d{3}|20\d{2})(?!\d)", str(document.get("publish_date", "")))
    return {
        "itemType": "book",
        "title": document.get("title", ""),
        "creators": creators,
        "year": year_match.group(0) if year_match else "",
        "publisher": (document.get("publishers") or [{}])[0].get("name", ""),
        "publisherPlace": (document.get("publish_places") or [{}])[0].get("name", ""),
        "ISBN": identifier,
        "url": document.get("url", ""),
    }


def enrich_metadata(metadata: dict[str, Any], get: Fetch = fetch) -> tuple[dict[str, Any], str]:
    doi = metadata.get("DOI") or metadata.get("doi")
    archive_id = metadata.get("archiveID") or metadata.get("archive-id")
    pmid = metadata.get("PMID") or metadata.get("pmid")
    isbn = metadata.get("ISBN") or metadata.get("isbn")
    if archive_id:
        return nonempty_overlay(metadata, arxiv_metadata(str(archive_id), get)), "arxiv"
    if doi:
        return nonempty_overlay(metadata, crossref_metadata(str(doi), get)), "crossref"
    if pmid:
        return nonempty_overlay(metadata, pubmed_metadata(str(pmid), get)), "pubmed"
    if isbn:
        return nonempty_overlay(metadata, isbn_metadata(str(isbn), get)), "openlibrary"
    return dict(metadata), "bib"
