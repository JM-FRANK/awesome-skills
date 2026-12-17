"""Zotero 10 Local API client with native and WSL-to-Windows transports."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Protocol
import urllib.error
import urllib.parse
import urllib.request
import uuid
import unicodedata
import base64
import hashlib
from zotero_identity import IdentityReview, title_key, arxiv_id

from paper2md_config import ZoteroSettings


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body.strip() else None


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        payload: Any = None,
    ) -> Response: ...


class LocalHttpTransport:
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        payload: Any = None,
    ) -> Response:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=15) as result:
                return Response(result.status, {key.lower(): value for key, value in result.headers.items()}, result.read())
        except urllib.error.HTTPError as error:
            return Response(error.code, {key.lower(): value for key, value in error.headers.items()}, error.read())


class WindowsServiceTransport:
    def __init__(self, settings):
        from service_client import ServiceClient
        self.client = ServiceClient(settings.service_url, settings.service_token, settings.service_timeout_seconds)

    def request(self, method, url, *, headers=None, payload=None):
        result = self.client.request("/zotero", {"method": method, "url": url,
                                                "headers": headers or {}, "payload": payload})
        return Response(result["status"], {key.lower(): value for key, value in result["headers"].items()},
                        base64.b64decode(result["body"]))


def transport_for(settings: ZoteroSettings) -> Transport:
    if settings.transport == "windows-service":
        return WindowsServiceTransport(settings)
    return LocalHttpTransport()


def require_success(response: Response, operation: str) -> Any:
    if 200 <= response.status < 300:
        return response.json()
    detail = response.body.decode("utf-8", errors="replace").strip()
    raise RuntimeError(f"Zotero {operation} failed with HTTP {response.status}: {detail}")


class ZoteroClient:
    def __init__(self, settings: ZoteroSettings, transport: Transport | None = None):
        self.settings = settings
        self.transport = transport or transport_for(settings)
        self.server_id: str | None = None
        self._library: dict[str, dict[str, Any]] | None = None

    def probe(self) -> dict[str, str]:
        response = self.transport.request("GET", f"{self.settings.api_base}/")
        if not 200 <= response.status < 300:
            detail = response.body.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Zotero probe failed with HTTP {response.status}: {detail}")
        self.server_id = response.headers.get("zotero-server-id")
        return {
            "api_version": response.headers.get("zotero-api-version", ""),
            "schema_version": response.headers.get("zotero-schema-version", ""),
            "server_id": self.server_id or "",
        }

    def authorize(self) -> str:
        server_id = self._server_id()
        response = self.transport.request(
            "POST",
            f"{self.settings.api_base}/local/authorize",
            headers={"Content-Type": "application/json", "Zotero-Server-ID": server_id},
            payload={"appName": self.settings.app_name},
        )
        data = require_success(response, "authorization")
        key = data.get("key") if isinstance(data, dict) else None
        if not isinstance(key, str) or not key:
            raise RuntimeError("Zotero authorization returned no key")
        return key

    def find_items(self, metadata: dict[str, Any]) -> list[dict[str, Any]]:
        if not any(metadata.get(k) for k in ("DOI", "doi", "archiveID", "archive-id", "ISBN", "isbn", "url", "title")):
            raise ValueError("Zotero lookup requires DOI, archive ID, or title")
        # One paginated snapshot per invocation, shared by the whole bibliography.
        # Do not use title search: punctuation differences can hide candidates.
        if self._library is None:
            library = {}
            start = 0
            while True:
                data = self._read(f"/users/{self.settings.user_id}/items/top?limit=100&start={start}")
                if not isinstance(data, list):
                    raise RuntimeError("Zotero item lookup returned no list")
                for entry in data:
                    item = entry.get("data", entry)
                    if item.get("itemType") not in {"attachment", "note", "annotation"} and not item.get("deleted"):
                        library[str(item["key"])] = item
                if len(data) < 100:
                    break
                start += len(data)
            self._library = library
        matches, reviews = [], []
        for item in self._library.values():
            same_author = bool(first_author(item)) and first_author(item) == first_author(metadata)
            same_title = bool(metadata.get("title")) and title_key(item.get("title", "")) == title_key(metadata["title"])
            left, lv = arxiv_id(item)
            right, rv = arxiv_id(metadata)
            different_version = bool(left and left == right and lv and rv and lv != rv)
            author_conflict = bool(first_author(item) and first_author(metadata)) and not same_author
            exact = exact_identity_match(item, metadata)
            if different_version or (exact and author_conflict and not same_title):
                reviews.append(item)
            elif exact:
                matches.append(item)
            elif (same_title and not author_conflict) or (left and left == right):
                reviews.append(item)
        if reviews:
            raise IdentityReview(metadata, matches + reviews)
        return matches

    def get_item(self, key: str) -> dict[str, Any]:
        entry = self._read(f"/users/{self.settings.user_id}/items/{key}")
        if not isinstance(entry, dict):
            raise RuntimeError("Zotero item lookup returned no object")
        data = entry.get("data", entry)
        if not isinstance(data, dict):
            raise RuntimeError("Zotero item lookup returned invalid data")
        return data

    def create_item(self, metadata: dict[str, Any], *, collection_keys: list[str] | None = None) -> dict[str, Any]:
        payload = zotero_item_payload(metadata)
        payload["collections"] = list(collection_keys or [])
        result = self._write("POST", f"/users/{self.settings.user_id}/items", [payload])
        successful = result.get("successful", {}) if isinstance(result, dict) else {}
        created = successful.get("0") or successful.get(0)
        if not isinstance(created, dict):
            raise RuntimeError(f"Zotero item creation returned no successful item: {result}")
        item = created.get("data", created)
        if self._library is not None:
            self._library[str(item["key"])] = {**payload, **item}
        return item

    def ensure_top_collection(self, name: str) -> tuple[dict[str, Any], bool]:
        entries = self._read(f"/users/{self.settings.user_id}/collections?limit=100")
        matches = []
        for entry in entries if isinstance(entries, list) else []:
            data = entry.get("data", entry) if isinstance(entry, dict) else None
            if isinstance(data, dict) and data.get("name") == name and not data.get("parentCollection"):
                matches.append(data)
        if len(matches) > 1:
            raise RuntimeError(f"multiple top-level Zotero collections are named {name!r}")
        if matches:
            return matches[0], False
        result = self._write(
            "POST",
            f"/users/{self.settings.user_id}/collections",
            [{"name": name, "parentCollection": False, "relations": {}}],
        )
        successful = result.get("successful", {}) if isinstance(result, dict) else {}
        created = successful.get("0") or successful.get(0)
        if not isinstance(created, dict):
            raise RuntimeError(f"Zotero collection creation returned no successful collection: {result}")
        return created.get("data", created), True

    def add_item_to_collection(self, item_key: str, collection_key: str) -> bool:
        item = self.get_item(item_key)
        collections = list(item.get("collections") or [])
        if collection_key in collections:
            return False
        version = item.get("version")
        if not isinstance(version, int):
            raise RuntimeError(f"Zotero item {item_key} has no writable object version")
        self._write(
            "PATCH",
            f"/users/{self.settings.user_id}/items/{item_key}",
            {"version": version, "collections": collections + [collection_key]},
        )
        return True

    def find_or_create_item(self, metadata: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        matches = self.find_items(metadata)
        if len(matches) > 1:
            raise IdentityReview(metadata, matches)
        if matches:
            return matches[0], False
        return self.create_item(metadata), True

    def better_bibtex_citation_keys(self, item_keys: list[str]) -> dict[str, str | None]:
        """Return Better BibTeX's authoritative keys for Zotero item keys."""
        endpoint = self.settings.api_base.removesuffix("/api") + "/better-bibtex/json-rpc"
        response = self.transport.request(
            "POST",
            endpoint,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            payload={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "item.citationkey",
                "params": {"item_keys": item_keys},
            },
        )
        data = require_success(response, "Better BibTeX citation-key lookup")
        if not isinstance(data, dict) or not isinstance(data.get("result"), dict):
            raise RuntimeError("Better BibTeX citation-key lookup returned invalid data")
        result = data["result"]
        return {
            key: value if isinstance(value, str) and value else None
            for key, value in result.items()
            if key in item_keys
        }

    def better_bibtex_regenerate_keys(self, citation_keys: list[str]) -> dict[str, str | None]:
        endpoint = self.settings.api_base.removesuffix("/api") + "/better-bibtex/json-rpc"
        response = self.transport.request(
            "POST",
            endpoint,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            payload={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "item.regenerate_key",
                "params": {"citekeys": citation_keys},
            },
        )
        data = require_success(response, "Better BibTeX key regeneration")
        if not isinstance(data, dict) or not isinstance(data.get("result"), dict):
            raise RuntimeError("Better BibTeX key regeneration returned invalid data")
        return {
            key: value if isinstance(value, str) and value else None
            for key, value in data["result"].items()
            if key in citation_keys
        }

    def patch_item(self, key: str, changes: dict[str, Any]) -> dict[str, Any]:
        item = self.get_item(key)
        version = item.get("version")
        if not isinstance(version, int):
            raise RuntimeError(f"Zotero item {key} has no writable object version")
        self._write(
            "PATCH",
            f"/users/{self.settings.user_id}/items/{key}",
            {"version": version, **changes},
        )
        return self.get_item(key)

    def linked_attachment(self, parent_key: str, windows_path: str) -> tuple[dict[str, Any], bool]:
        children = self._read(f"/users/{self.settings.user_id}/items/{parent_key}/children")
        for entry in children if isinstance(children, list) else []:
            data = entry.get("data", entry) if isinstance(entry, dict) else {}
            if data.get("linkMode") == "linked_file" and data.get("path") == windows_path:
                return data, False
        payload = {
            "itemType": "attachment",
            "parentItem": parent_key,
            "linkMode": "linked_file",
            "title": "PDF",
            "contentType": "application/pdf",
            "path": windows_path,
            "tags": [],
            "relations": {},
        }
        result = self._write("POST", f"/users/{self.settings.user_id}/items", [payload])
        successful = result.get("successful", {}) if isinstance(result, dict) else {}
        created = successful.get("0") or successful.get(0)
        if not isinstance(created, dict):
            raise RuntimeError(f"Zotero linked attachment returned no successful item: {result}")
        return created.get("data", created), True

    def update_linked_attachment_path(self, attachment_key: str, windows_path: str) -> dict[str, Any]:
        attachment = self.get_item(attachment_key)
        if attachment.get("itemType") != "attachment" or attachment.get("linkMode") != "linked_file":
            raise ValueError("target Zotero item is not a linked-file attachment")
        version = attachment.get("version")
        if not isinstance(version, int):
            raise RuntimeError("linked attachment has no writable object version")
        result = self._write(
            "PATCH",
            f"/users/{self.settings.user_id}/items/{attachment_key}",
            {"version": version, "path": windows_path},
        )
        if result is None:
            return self.get_item(attachment_key)
        if isinstance(result, dict) and "data" in result:
            return result["data"]
        return self.get_item(attachment_key)

    def _read(self, path: str) -> Any:
        response = self.transport.request("GET", f"{self.settings.api_base}{path}")
        return require_success(response, "read")

    def _write(self, method: str, path: str, payload: Any) -> Any:
        if not self.settings.write_enabled:
            raise RuntimeError("Zotero writes are disabled in .paper2md.setting.toml")
        if not self.settings.write_key:
            raise RuntimeError("Zotero write_key is empty; run zotero_client.py authorize")
        headers = {
            "Content-Type": "application/json",
            "Zotero-API-Key": self.settings.write_key,
            "Zotero-Server-ID": self._server_id(),
            "Zotero-Write-Token": uuid.uuid4().hex,
        }
        response = self.transport.request(method, f"{self.settings.api_base}{path}", headers=headers, payload=payload)
        return require_success(response, "write")

    def _server_id(self) -> str:
        if not self.server_id:
            self.probe()
        if not self.server_id:
            raise RuntimeError("Zotero 10 Local API returned no Zotero-Server-ID")
        return self.server_id


def exact_identity_match(item: dict[str, Any], metadata: dict[str, Any]) -> bool:
    left, lv = arxiv_id(item)
    right, rv = arxiv_id(metadata)
    if left and left == right and lv and rv and lv != rv:
        return False
    # Different publication DOIs remain a conflict even with a common arXiv ID.
    item_doi, incoming_doi = item.get("DOI"), metadata.get("DOI") or metadata.get("doi")
    if item_doi and incoming_doi and normalized_identifier(item_doi) != normalized_identifier(incoming_doi):
        return False
    if left and left == right:
        return True
    pairs = (
        ("DOI", "DOI"),
        ("DOI", "doi"),
        ("archiveID", "archiveID"),
        ("archiveID", "archive-id"),
        ("ISBN", "ISBN"),
        ("ISBN", "isbn"),
        ("url", "url"),
    )
    for item_key, metadata_key in pairs:
        if item.get(item_key) and metadata.get(metadata_key):
            if item_key == "ISBN":
                return normalized_isbn(item[item_key]) == normalized_isbn(metadata[metadata_key])
            return normalized_identifier(item[item_key]) == normalized_identifier(metadata[metadata_key])
    if not item.get("title") or not metadata.get("title"):
        return False
    if normalized_title(item["title"]) != normalized_title(metadata["title"]):
        if title_key(item["title"]) != title_key(metadata["title"]):
            return False
        # Formatting-only fallback needs positive author and year evidence.
        if not first_author(item) or not first_author(metadata) or not publication_year(item) or not publication_year(metadata):
            return False
    item_year, metadata_year = publication_year(item), publication_year(metadata)
    if item_year and metadata_year and item_year != metadata_year:
        return False
    item_author, metadata_author = first_author(item), first_author(metadata)
    if item_author and metadata_author and item_author != metadata_author:
        return False
    return True


def normalized_identifier(value: Any) -> str:
    text = str(value).strip().casefold()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return re.sub(r"\s+", "", text)


def normalized_isbn(value: Any) -> str:
    return re.sub(r"[^0-9X]", "", str(value).upper())


def normalized_title(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value)).strip().casefold().rstrip(". ")
    return re.sub(r"\s+", " ", text)


def publication_year(record: dict[str, Any]) -> str:
    value = record.get("date") or record.get("year") or ""
    match = re.search(r"(?<!\d)(?:1\d{3}|20\d{2})(?!\d)", str(value))
    return match.group(0) if match else ""


def first_author(record: dict[str, Any]) -> str:
    creators = record.get("creators")
    if isinstance(creators, list):
        for creator in creators:
            if not isinstance(creator, dict) or creator.get("creatorType", "author") != "author":
                continue
            value = creator.get("lastName") or creator.get("family") or creator.get("name") or creator.get("literal")
            if value:
                return normalized_title(value)
    authors = record.get("authors")
    if isinstance(authors, list) and authors:
        return normalized_title(str(authors[0]).rsplit(" ", 1)[-1])
    return ""


def bibliographic_identity(record: dict[str, Any]) -> tuple[str, ...]:
    title = normalized_title(record.get("title", ""))
    author = first_author(record)
    year = publication_year(record)
    if title and author and year:
        return ("title-author-year", title, author, year)
    for name in ("DOI", "doi"):
        if record.get(name):
            return ("doi", normalized_identifier(record[name]))
    for name in ("archiveID", "archive-id"):
        if record.get(name):
            return ("archive", normalized_identifier(record[name]))
    for name in ("ISBN", "isbn"):
        if record.get(name):
            return ("isbn", normalized_isbn(record[name]))
    return ("title", title)


def zotero_item_payload(metadata: dict[str, Any]) -> dict[str, Any]:
    item_type = metadata.get("itemType") or metadata.get("item-type")
    title = metadata.get("title")
    if not item_type or not title:
        raise ValueError("Zotero item creation requires itemType and title")
    payload: dict[str, Any] = {
        "itemType": item_type,
        "title": title,
        "creators": [],
        "tags": [],
        "collections": [],
        "relations": {},
    }
    creators = metadata.get("creators")
    if isinstance(creators, list):
        for creator in creators:
            if not isinstance(creator, dict):
                continue
            role = creator.get("creatorType") or creator.get("role") or "author"
            family = creator.get("lastName") or creator.get("family")
            given = creator.get("firstName") or creator.get("given")
            literal = creator.get("name") or creator.get("literal")
            if family or given:
                payload["creators"].append({"creatorType": role, "firstName": given or "", "lastName": family or ""})
            elif literal:
                payload["creators"].append({"creatorType": role, "name": literal})
    elif isinstance(metadata.get("authors"), list):
        for author in metadata["authors"]:
            parts = str(author).rsplit(" ", 1)
            payload["creators"].append(
                {"creatorType": "author", "firstName": parts[0] if len(parts) == 2 else "", "lastName": parts[-1]}
            )
    aliases = {
        "date": ("date", "year"),
        "DOI": ("DOI", "doi"),
        "url": ("url",),
        "abstractNote": ("abstractNote", "abstract"),
    }
    for output, names in aliases.items():
        value = next((metadata[name] for name in names if metadata.get(name) not in (None, "")), None)
        if isinstance(value, dict) and output == "date":
            value = value.get("raw") or value.get("year")
        if value not in (None, ""):
            payload[output] = str(value)
    type_fields = {
        "journalArticle": {
            "publicationTitle": ("publicationTitle", "containerTitle", "publication"),
            "volume": ("volume",),
            "issue": ("issue",),
            "pages": ("pages", "page"),
        },
        "conferencePaper": {
            "proceedingsTitle": ("proceedingsTitle", "containerTitle", "publication"),
            "conferenceName": ("conferenceName",),
            "publisher": ("publisher",),
            "place": ("place", "publisherPlace"),
            "pages": ("pages", "page"),
        },
        "book": {
            "publisher": ("publisher",),
            "place": ("place", "publisherPlace"),
            "volume": ("volume",),
            "edition": ("edition",),
            "ISBN": ("ISBN", "isbn"),
        },
        "bookSection": {
            "bookTitle": ("bookTitle", "containerTitle", "publication"),
            "publisher": ("publisher",),
            "place": ("place", "publisherPlace"),
            "volume": ("volume",),
            "edition": ("edition",),
            "pages": ("pages", "page"),
        },
        "report": {
            "institution": ("institution", "publisher"),
            "reportNumber": ("reportNumber",),
            "reportType": ("reportType",),
            "place": ("place", "publisherPlace"),
            "pages": ("pages", "page"),
            "seriesTitle": ("seriesTitle",),
        },
        "webpage": {
            "websiteTitle": ("websiteTitle", "containerTitle", "publication"),
            "accessDate": ("accessDate",),
        },
        "preprint": {
            "repository": ("repository",),
            "archiveID": ("archiveID", "archive-id"),
        },
    }
    for output, names in type_fields.get(str(item_type), {}).items():
        value = next((metadata[name] for name in names if metadata.get(name) not in (None, "")), None)
        if value not in (None, ""):
            payload[output] = str(value)
    raw_extra = metadata.get("extra")
    if raw_extra:
        payload["extra"] = str(raw_extra.get("raw", "") if isinstance(raw_extra, dict) else raw_extra).strip()
    version = metadata.get("version")
    if version not in (None, ""):
        extra = str(metadata.get("extra", {}).get("raw", "") if isinstance(metadata.get("extra"), dict) else metadata.get("extra", "")).strip()
        if not any(line.lower().startswith("version:") for line in extra.splitlines()):
            extra = f"{extra}\nversion: {version}".strip()
        payload["extra"] = extra
    return payload
