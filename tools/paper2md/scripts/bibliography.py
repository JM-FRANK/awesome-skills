"""Read a paper's bibliography into CSL-style items keyed by source ID.

`.bib` is converted by Pandoc and a biblatex `.bbl` is read field by field: both give trusted records.
A `thebibliography` `.bbl` holds formatted text, so each entry is parsed like a printed reference
and marked for registry resolution instead of being trusted as metadata.
"""
import json
from pathlib import Path
import re
import subprocess
import unicodedata

from inject_citations import BIBITEM

BIBLATEX_TYPES = {"article": "article-journal", "inproceedings": "paper-conference", "book": "book",
                  "report": "report", "techreport": "report", "online": "webpage"}
ARXIV_ID = r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)"


def group(text: str, start: int) -> tuple[str, int]:
    """Return the brace group opening at `start` and the index after it."""
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{" and text[index - 1:index] != "\\":
            depth += 1
        elif text[index] == "}" and text[index - 1:index] != "\\":
            depth -= 1
            if depth == 0:
                return text[start + 1:index], index + 1
    raise ValueError("unbalanced braces in bibliography")


def arguments(text: str, command: str, count: int) -> list[list[str]]:
    """Every use of `\\command` followed by `count` brace groups, optional [..] skipped."""
    found = []
    for match in re.finditer(re.escape(command) + r"(?![A-Za-z])\s*(?:\[[^\]]*\]\s*)?", text):
        position, values = match.end(), []
        try:
            for _ in range(count):
                position = re.compile(r"\s*").match(text, position).end()
                if text[position:position + 1] != "{":
                    raise ValueError
                value, position = group(text, position)
                values.append(value)
        except ValueError:
            continue
        found.append(values)
    return found


def plain(tex: str) -> str:
    """Formatted TeX as the text a reader sees."""
    text = tex.replace("~", " ").replace("\\,", "").replace("\\ ", " ").replace("\\&", "&")
    text = text.replace("``", '"').replace("''", '"').replace("---", "—").replace("--", "–")
    text = re.sub(r"\\(?:ss)\b\s*", "ss", text)
    text = re.sub(r"\\([oOlLij])\b\s*", r"\1", text)
    # Accents keep their letter: \"u, \"{u}, {\"u}, \c{c}, \v s.
    text = re.sub(r"\\[\"'`^~=.]\s*\{?\\?([A-Za-z])\}?", r"\1", text)
    text = re.sub(r"\\[cvuHkbdrt]\s*\{\\?([A-Za-z])\}", r"\1", text)
    text = re.sub(r"\\[cvuHkbdrt]\s+([A-Za-z])", r"\1", text)
    text = re.sub(r"\\href\s*\{[^{}]*\}", "", text)
    text = re.sub(r"\\newblock\b", " ", text)
    text = re.sub(r"\\[A-Za-z@]+\*?(?:\[[^\]]*\])?", " ", text)
    text = re.sub(r"[{}$]", "", text).replace("\\", "")
    return " ".join(unicodedata.normalize("NFC", text).split())


def biblatex_items(text: str) -> list[dict]:
    items = []
    for match in re.finditer(r"\\entry\{([^}]+)\}\{([^}]*)\}(.*?)\\endentry", text, re.DOTALL):
        key, kind, body = match.groups()
        fields = {name: plain(value.replace("%\n", "")) for name, value in arguments(body, "\\field", 2)}
        verbatim = dict(re.findall(r"\\verb\{(\w+)\}\s*\\verb (.*?)\s*\\endverb", body, re.DOTALL))
        people = {}
        for role in ("author", "editor"):
            block = re.search(r"\\name\{" + role + r"\}(.*?)(?=\n\s*\\(?:name|list|strng|field|verb|true|range|keyw|warn)\b|\Z)",
                              body, re.DOTALL)
            if not block:
                continue
            people[role] = []
            for family in re.finditer(r"\bfamily=", block.group(1)):
                value, end = group(block.group(1), family.end())
                given = re.compile(r"\s*,\s*familyi=\{.*?\},\s*given=", re.DOTALL).match(block.group(1), end)
                person = {"family": plain(value)}
                if given:
                    person["given"] = plain(group(block.group(1), given.end())[0])
                people[role].append(person)
        item = {"id": key, "type": BIBLATEX_TYPES.get(kind, "webpage"), "title": fields.get("title", ""), **people}
        year = re.match(r"\d{4}", fields.get("year", ""))
        if year:
            item["issued"] = {"date-parts": [[int(year.group(0))]]}
        container = fields.get("journaltitle") or fields.get("booktitle")
        if container:
            item["container-title"] = container
        for source, target in (("volume", "volume"), ("number", "issue"), ("pages", "page")):
            if fields.get(source):
                item[target] = fields[source]
        if verbatim.get("doi"):
            item["DOI"] = verbatim["doi"]
        if verbatim.get("url"):
            item["URL"] = verbatim["url"]
        if verbatim.get("eprint") and fields.get("eprinttype", "arxiv").casefold() == "arxiv":
            item["note"] = "arXiv:" + verbatim["eprint"]
            item.setdefault("URL", "https://arxiv.org/abs/" + verbatim["eprint"])
        items.append(item)
    return items


def formatted_items(text: str) -> list[dict]:
    """One item per \\bibitem: display fields for matching, plus the entry sent to the registry resolver."""
    from sync_pdf_citations import first_author, reference_metadata  # imported late: that module imports the sync entry point

    items = []
    for key, block in BIBITEM.findall(text):
        marked = {name.strip(): value for name, value in arguments(block, "\\bibinfo", 2)}
        reference = plain(block)
        metadata, _ = reference_metadata(reference)
        blocks = [plain(part).strip(" .,") for part in re.split(r"\\newblock\b", block)]
        title = plain(marked["title"]).strip(" .,") if marked.get("title") else ""
        if not title and "``" not in block and len(blocks) >= 2:
            title = blocks[1]  # styles without quoted titles put the title in the second block
        if title:
            metadata["title"] = title
            family = first_author(blocks[0] + ", ", len(blocks[0]))
            if family:
                metadata["creators"] = [{"role": "author", "family": family, "given": ""}]
        year = re.search(r"(?:19|20)\d{2}", plain(marked.get("year", "")))
        if year:
            metadata["year"] = year.group(0)
        doi = [value for (value,) in arguments(block, "\\doi", 1)] + ([marked["doi"]] if marked.get("doi") else [])
        doi += re.findall(r"doi\.org/(10\.\d{4,9}/[^\s{}]+)", block)
        if doi:
            metadata["DOI"] = plain(doi[0]).rstrip(".,;")
        eprint = [value for (value,) in arguments(block, "\\showeprint", 1) + arguments(block, "\\eprint", 1)]
        eprint += re.findall(r"arxiv\.org/abs/" + ARXIV_ID, block, re.IGNORECASE)
        identifier = next((found.group(1) for value in eprint if (found := re.search(ARXIV_ID, value))), None)
        if identifier and not metadata.get("archiveID"):
            metadata.update(itemType="preprint", repository="arXiv", archiveID="arXiv:" + identifier)
        stable = any(metadata.get(field) for field in ("DOI", "archiveID", "PMID", "ISBN"))
        complete = bool(metadata.get("title") and metadata.get("creators") and metadata.get("year"))
        item = {"id": key, "title": metadata.get("title", ""),
                "author": [{"family": creator["family"]} for creator in metadata.get("creators", [])],
                "_entry": {"metadata": metadata, "resolution": "pdf",
                           "parse_level": "A" if stable else ("B" if complete else "D")},
                "_reference": reference}
        if metadata.get("year"):
            item["issued"] = {"date-parts": [[int(metadata["year"])]]}
        items.append(item)
    return items


def load(path: Path, pandoc: str) -> list[dict]:
    """Items from a CSL JSON, `.bib`, or `.bbl` file; source IDs must be unique."""
    suffix = path.suffix.lower()
    if suffix == ".bib":
        result = subprocess.run([pandoc, str(path), "-f", "bibtex", "-t", "csljson"], capture_output=True, text=True, check=False)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "pandoc could not read the bibliography")
        items = json.loads(result.stdout)
    elif suffix == ".bbl":
        text = path.read_text(encoding="utf-8", errors="replace")
        items = biblatex_items(text) if "$ biblatex auxiliary file $" in text else formatted_items(text)
        if not items:
            raise ValueError("no bibliography entries found in " + path.name)
    else:
        items = json.loads(path.read_text(encoding="utf-8"))
    ids = [str(item.get("id")) for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate source IDs in the bibliography; fix it before accessing Zotero")
    return items
