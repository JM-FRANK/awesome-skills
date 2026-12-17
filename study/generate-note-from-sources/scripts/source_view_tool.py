#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from run_artifact_tool import load_run_context
from workflow_contract import (
    ContractError,
    atomic_create_json,
    normalized_relative,
    sha256_file,
)


VIEW_SCHEMA_VERSION = 1
SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_SOURCE_BYTES = 512 * 1024 * 1024
MAX_DOCX_FILES = 20_000
MAX_DOCX_EXPANDED_BYTES = 512 * 1024 * 1024
PDF_PAGE_TEXT_CHARS = 40
PDF_MULTI_PAGE_TEXT_CHARS = 80
COMMAND_TIMEOUT_SECONDS = 180
DEFAULT_MAX_OUTPUT_MIB = 512
IMAGE_SUFFIXES = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".tif", ".tiff", ".webp"}


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ContractError("INVALID_ARGUMENTS", message)


def emit(value: dict[str, Any], *, stream: Any = None) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True), file=stream or sys.stdout)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(
        description="Prepare deterministic, non-semantic source views for one workflow run."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="Report local conversion capabilities.")
    doctor.set_defaults(handler=doctor_command)

    run = subparsers.add_parser(
        "prepare-run", help="Prepare all admitted sources from an in-progress run."
    )
    run.add_argument("--repo-root", required=True)
    run.add_argument("--run-dir", required=True)
    run.add_argument("--pdf-dpi", type=int, default=200)
    run.add_argument("--max-output-mib", type=int, default=DEFAULT_MAX_OUTPUT_MIB)
    run.set_defaults(handler=prepare_run_command)

    clean = subparsers.add_parser(
        "clean-run", help="Delete only the reproducible source-view cache for a run."
    )
    clean.add_argument("--repo-root", required=True)
    clean.add_argument("--run-dir", required=True)
    clean.set_defaults(handler=clean_run_command)

    one = subparsers.add_parser(
        "prepare-file", help="Prepare one repository file for tool evaluation."
    )
    one.add_argument("--repo-root", required=True)
    one.add_argument("--source", required=True)
    one.add_argument("--source-id", required=True)
    one.add_argument("--output-dir", required=True)
    one.add_argument("--pdf-dpi", type=int, default=200)
    one.set_defaults(handler=prepare_file_command)
    return parser


def executable(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def capabilities() -> dict[str, Any]:
    office = executable("libreoffice", "soffice")
    return {
        "libreoffice": {"available": office is not None, "executable": office},
        "pdf_text": {
            "available": executable("pdftotext") is not None,
            "executable": executable("pdftotext"),
        },
        "pdf_metadata": {
            "available": executable("pdfinfo") is not None,
            "executable": executable("pdfinfo"),
        },
        "pdf_render": {
            "available": executable("pdftoppm") is not None,
            "executable": executable("pdftoppm"),
        },
    }


def doctor_command(_args: argparse.Namespace) -> dict[str, Any]:
    return {"result": "ok", "capabilities": capabilities()}


def repo_root_from(value: str) -> Path:
    root = Path(value).resolve()
    if root.is_symlink() or not root.is_dir():
        raise ContractError(
            "INVALID_REPOSITORY_ROOT",
            "Repository root must be an ordinary existing directory.",
            path=str(root),
        )
    return root


def repo_file(repo_root: Path, value: Any, field: str) -> tuple[str, Path]:
    relative = normalized_relative(value, field).as_posix()
    lexical = repo_root.joinpath(*relative.split("/"))
    if lexical.is_symlink() or not lexical.is_file():
        raise ContractError(
            "INVALID_SOURCE_FILE",
            "Source must be an ordinary existing file.",
            field=field,
            path=relative,
        )
    resolved = lexical.resolve()
    try:
        resolved.relative_to(repo_root)
    except ValueError as exc:
        raise ContractError(
            "PATH_OUTSIDE_REPOSITORY",
            "Source resolves outside the repository.",
            field=field,
            path=relative,
        ) from exc
    if resolved.stat().st_size > MAX_SOURCE_BYTES:
        raise ContractError(
            "SOURCE_TOO_LARGE",
            "Source exceeds the deterministic preparation size limit.",
            path=relative,
            limit=MAX_SOURCE_BYTES,
        )
    return relative, resolved


def validate_source_id(value: Any) -> str:
    if not isinstance(value, str) or not SOURCE_ID_RE.fullmatch(value):
        raise ContractError(
            "INVALID_SOURCE_ID",
            "Source ID must contain lowercase letters, digits, and hyphens.",
            source_id=value,
        )
    return value


def validate_dpi(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 96 <= value <= 300:
        raise ContractError(
            "INVALID_PDF_DPI", "PDF DPI must be an integer from 96 through 300.", actual=value
        )
    return value


def validate_output_limit(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 4096:
        raise ContractError(
            "INVALID_OUTPUT_LIMIT",
            "Output limit must be an integer from 1 through 4096 MiB.",
            actual=value,
        )
    return value * 1024 * 1024


def display_path(path: Path, repo_root: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(repo_root).as_posix()
    except ValueError:
        return str(resolved)


def published_path(
    path: Path, output_dir: Path, published_dir: Path, repo_root: Path
) -> str:
    try:
        relative = path.relative_to(output_dir)
    except ValueError as exc:
        raise ContractError(
            "INVALID_VIEW_PATH",
            "Prepared representation must remain inside its source-view output directory.",
            path=str(path),
        ) from exc
    return display_path(published_dir / relative, repo_root)


def require_new_output(value: str, repo_root: Path) -> Path:
    raw = Path(value)
    candidate = raw if raw.is_absolute() else repo_root / raw
    if candidate.exists() or candidate.is_symlink():
        raise ContractError(
            "OUTPUT_EXISTS", "Source-view output directory must not exist.", path=str(candidate)
        )
    parent = candidate.parent.resolve()
    if not parent.is_dir() or parent.is_symlink():
        raise ContractError(
            "INVALID_OUTPUT_PARENT", "Output parent must be an ordinary existing directory.", path=str(parent)
        )
    resolved = parent / candidate.name
    allowed = False
    for root in (repo_root, Path(tempfile.gettempdir()).resolve()):
        try:
            resolved.relative_to(root)
            allowed = True
        except ValueError:
            pass
    if not allowed:
        raise ContractError(
            "UNSAFE_OUTPUT_PATH",
            "Evaluation output must remain inside the repository or system temporary directory.",
            path=str(resolved),
        )
    return resolved


def run_process(command: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            env=env,
        )
    except FileNotFoundError as exc:
        raise ContractError(
            "MISSING_CONVERTER", "Required converter executable is unavailable.", executable=command[0]
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ContractError(
            "CONVERSION_TIMEOUT", "Source conversion exceeded the time limit.", executable=command[0]
        ) from exc


def base_view(source_id: str, source_path: str, digest: str, source_format: str) -> dict[str, Any]:
    return {
        "schema_version": VIEW_SCHEMA_VERSION,
        "source_id": source_id,
        "source_path": source_path,
        "source_sha256": digest,
        "format": source_format,
        "status": "ready",
        "mode": "original",
        "representations": [],
        "diagnostics": {},
        "warnings": [],
    }


def original_representation(source_path: str, locator_kind: str | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {
        "kind": "original",
        "path": source_path,
        "scope": "whole_document",
    }
    if locator_kind:
        value["native_locator_kind"] = locator_kind
    return value


def prepare_source(
    repo_root: Path,
    source_id: str,
    source_path: str,
    source: Path,
    output_dir: Path,
    dpi: int,
    published_dir: Path | None = None,
) -> dict[str, Any]:
    if published_dir is None:
        published_dir = output_dir
    digest = sha256_file(source, "SOURCE_HASH_FAILED")
    suffix = source.suffix.lower()
    output_dir.mkdir(parents=True, exist_ok=False)
    if suffix == ".srt":
        view = base_view(source_id, source_path, digest, "srt")
        view["representations"] = [original_representation(source_path, "time_range")]
        view["diagnostics"] = {"conversion": "not_applied"}
    elif suffix == ".pdf":
        view = prepare_pdf(
            repo_root, source_id, source_path, source, output_dir, published_dir, digest, dpi
        )
    elif suffix in {".doc", ".docx"}:
        view = prepare_word(
            repo_root, source_id, source_path, source, output_dir, published_dir, digest, dpi
        )
    else:
        view = base_view(source_id, source_path, digest, suffix.lstrip(".") or "unknown")
        view["representations"] = [original_representation(source_path)]
        view["warnings"] = [
            {
                "code": "NO_DETERMINISTIC_CONVERTER",
                "message": "No deterministic source-view converter is registered; use the original file.",
            }
        ]
    atomic_create_json(output_dir / "view.json", view)
    return view


def pdf_page_count(source: Path) -> tuple[int | None, dict[str, Any] | None]:
    binary = executable("pdfinfo")
    if not binary:
        return None, {
            "code": "PDF_METADATA_UNAVAILABLE",
            "message": "pdfinfo is unavailable; page count will be inferred from extraction or rendering.",
        }
    completed = run_process([binary, str(source)])
    if completed.returncode != 0:
        return None, {
            "code": "PDF_METADATA_FAILED",
            "message": "pdfinfo could not read the PDF.",
        }
    match = re.search(r"^Pages:\s*(\d+)\s*$", completed.stdout, re.MULTILINE)
    if not match or int(match.group(1)) < 1:
        return None, {
            "code": "PDF_PAGE_COUNT_MISSING",
            "message": "pdfinfo did not report a positive page count.",
        }
    return int(match.group(1)), None


def extract_pdf_text(source: Path, scratch: Path) -> tuple[str | None, dict[str, Any] | None]:
    binary = executable("pdftotext")
    if not binary:
        return None, {
            "code": "PDF_TEXT_CONVERTER_UNAVAILABLE",
            "message": "pdftotext is unavailable.",
        }
    target = scratch / "extracted.txt"
    completed = run_process([binary, "-layout", "-enc", "UTF-8", str(source), str(target)])
    if completed.returncode != 0 or not target.is_file():
        return None, {
            "code": "PDF_TEXT_EXTRACTION_FAILED",
            "message": "pdftotext could not extract the PDF text layer.",
        }
    try:
        return target.read_text(encoding="utf-8"), None
    except (UnicodeDecodeError, OSError) as exc:
        return None, {
            "code": "PDF_TEXT_READ_FAILED",
            "message": "Extracted PDF text could not be read as UTF-8.",
            "detail": str(exc),
        }


def split_pdf_pages(text: str, expected: int | None) -> list[str]:
    pages = text.replace("\r\n", "\n").replace("\r", "\n").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if expected is not None:
        if len(pages) < expected:
            pages.extend([""] * (expected - len(pages)))
        elif len(pages) > expected:
            pages = pages[: expected - 1] + ["\n".join(pages[expected - 1 :])]
    return pages or ([""] if expected in (None, 1) else [""] * expected)


def non_whitespace_count(value: str) -> int:
    return sum(1 for character in value if not character.isspace())


def write_pdf_markdown(path: Path, pages: list[str], source_path: str) -> None:
    chunks = [f"# Extracted text: {Path(source_path).name}"]
    for number, page in enumerate(pages, start=1):
        chunks.append(f"<!-- source-page: {number} -->\n\n{page.strip()}")
    path.write_text("\n\n".join(chunks).rstrip() + "\n", encoding="utf-8", newline="\n")


def natural_page_key(path: Path) -> tuple[int, str]:
    match = re.search(r"-(\d+)\.(?:jpg|jpeg)$", path.name, re.IGNORECASE)
    return (int(match.group(1)) if match else sys.maxsize, path.name)


def render_pdf(
    source: Path, output_dir: Path, dpi: int, expected_pages: int | None = None
) -> tuple[list[Path], dict[str, Any] | None]:
    binary = executable("pdftoppm")
    if not binary:
        return [], {
            "code": "PDF_RENDERER_UNAVAILABLE",
            "message": "pdftoppm is unavailable; visual fallback could not be produced.",
        }
    pages_dir = output_dir / "pages"
    pages_dir.mkdir()
    completed = run_process(
        [
            binary,
            "-jpeg",
            "-jpegopt",
            "quality=90",
            "-r",
            str(dpi),
            str(source),
            str(pages_dir / "page"),
        ]
    )
    pages = sorted(
        (
            path
            for path in pages_dir.iterdir()
            if path.suffix.lower() in {".jpg", ".jpeg"}
            and path.name.startswith("page-")
            and path.is_file()
            and path.stat().st_size > 0
        ),
        key=natural_page_key,
    )
    if completed.returncode != 0 or not pages:
        return [], {
            "code": "PDF_RENDER_FAILED",
            "message": "pdftoppm did not produce readable page images.",
        }
    if expected_pages is not None and len(pages) != expected_pages:
        shutil.rmtree(pages_dir)
        return [], {
            "code": "PDF_RENDER_PAGE_COUNT_MISMATCH",
            "message": "Rendered page count does not match reliable PDF metadata.",
            "expected": expected_pages,
            "actual": len(pages),
        }
    return pages, None


def page_image_representation(
    paths: list[Path],
    output_dir: Path,
    published_dir: Path,
    repo_root: Path,
    dpi: int,
) -> dict[str, Any]:
    return {
        "kind": "page_images",
        "paths": [published_path(path, output_dir, published_dir, repo_root) for path in paths],
        "scope": "whole_document",
        "native_locator_kind": "page_range",
        "dpi": dpi,
    }


def prepare_pdf(
    repo_root: Path,
    source_id: str,
    source_path: str,
    source: Path,
    output_dir: Path,
    published_dir: Path,
    digest: str,
    dpi: int,
) -> dict[str, Any]:
    view = base_view(source_id, source_path, digest, "pdf")
    warnings: list[dict[str, Any]] = []
    page_count, metadata_warning = pdf_page_count(source)
    if metadata_warning:
        warnings.append(metadata_warning)
    scratch = output_dir / ".scratch"
    scratch.mkdir()
    extracted, text_warning = extract_pdf_text(source, scratch)
    if text_warning:
        warnings.append(text_warning)
    pages = split_pdf_pages(extracted or "", page_count)
    if page_count is None and extracted is not None:
        page_count = len(pages)
    counts = [non_whitespace_count(page) for page in pages]
    meaningful = sum(count >= PDF_PAGE_TEXT_CHARS for count in counts)
    total = sum(counts)
    required_total = PDF_PAGE_TEXT_CHARS if (page_count or len(pages)) == 1 else PDF_MULTI_PAGE_TEXT_CHARS
    complete_text = bool(pages) and meaningful == len(pages) and total >= required_total
    partial_text = meaningful > 0 and total >= required_total

    if extracted is not None and total > 0:
        text_path = output_dir / "text.md"
        write_pdf_markdown(text_path, pages, source_path)
    else:
        text_path = None

    if complete_text:
        view["mode"] = "text"
        view["representations"] = [
            {
                "kind": "markdown",
                "path": published_path(text_path, output_dir, published_dir, repo_root),
                "scope": "whole_document",
                "native_locator_kind": "page_range",
            }
        ]
    else:
        rendered, render_warning = render_pdf(source, output_dir, dpi, page_count)
        if render_warning:
            warnings.append(render_warning)
        if page_count is None and rendered:
            page_count = len(rendered)
        if partial_text:
            view["mode"] = "hybrid"
            view["representations"] = [
                {
                    "kind": "markdown",
                    "path": published_path(text_path, output_dir, published_dir, repo_root),
                    "scope": "whole_document",
                    "native_locator_kind": "page_range",
                }
            ]
            if rendered:
                view["representations"].append(
                    page_image_representation(
                        rendered, output_dir, published_dir, repo_root, dpi
                    )
                )
            else:
                view["status"] = "degraded"
        elif rendered:
            view["mode"] = "visual"
            view["representations"] = [
                page_image_representation(rendered, output_dir, published_dir, repo_root, dpi)
            ]
        else:
            view["mode"] = "visual"
            view["status"] = "blocked"
            view["representations"] = []
    shutil.rmtree(scratch)
    view["diagnostics"] = {
        "page_count": page_count,
        "text_non_whitespace_characters": total,
        "pages_with_meaningful_text": meaningful,
        "text_page_threshold": PDF_PAGE_TEXT_CHARS,
    }
    view["warnings"] = warnings
    return view


class SimpleHtmlToMarkdown(HTMLParser):
    def __init__(self, media_paths: dict[str, str]) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.media_paths = media_paths
        self.list_stack: list[tuple[str, int]] = []
        self.links: list[str] = []
        self.skip_depth = 0
        self.list_item_depth = 0
        self.table_rows: list[list[str]] | None = None
        self.table_row: list[str] | None = None
        self.table_cell: list[str] | None = None

    def emit(self, value: str) -> None:
        if self.table_cell is not None:
            self.table_cell.append(value)
        else:
            self.parts.append(value)

    def block(self) -> None:
        self.emit("\n\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {key.lower(): value or "" for key, value in attrs}
        if tag in {"script", "style"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if re.fullmatch(r"h[1-6]", tag):
            self.block()
            self.emit("#" * int(tag[1]) + " ")
        elif tag in {"p", "div", "section", "article"}:
            if self.list_item_depth == 0:
                self.block()
        elif tag == "br":
            self.emit("\n")
        elif tag in {"ul", "ol"}:
            self.list_stack.append((tag, 0))
            self.block()
        elif tag == "li":
            self.list_item_depth += 1
            self.emit("\n" + "  " * max(0, len(self.list_stack) - 1))
            if self.list_stack and self.list_stack[-1][0] == "ol":
                kind, count = self.list_stack[-1]
                count += 1
                self.list_stack[-1] = (kind, count)
                self.emit(f"{count}. ")
            else:
                self.emit("- ")
        elif tag == "a":
            self.links.append(values.get("href", ""))
            self.emit("[")
        elif tag == "img":
            source = values.get("src", "")
            mapped = self.media_paths.get(source, self.media_paths.get(Path(source).name, source))
            self.emit(f"![{values.get('alt', '')}]({mapped})")
        elif tag in {"strong", "b"}:
            self.emit("**")
        elif tag in {"em", "i"}:
            self.emit("*")
        elif tag == "code":
            self.emit("`")
        elif tag == "table":
            self.table_rows = []
        elif tag == "tr" and self.table_rows is not None:
            self.table_row = []
        elif tag in {"td", "th"} and self.table_row is not None:
            self.table_cell = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style"}:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        if tag == "a" and self.links:
            self.emit(f"]({self.links.pop()})")
        elif tag in {"strong", "b"}:
            self.emit("**")
        elif tag in {"em", "i"}:
            self.emit("*")
        elif tag == "code":
            self.emit("`")
        elif tag in {"td", "th"} and self.table_cell is not None and self.table_row is not None:
            self.table_row.append("".join(self.table_cell).strip().replace("|", "\\|"))
            self.table_cell = None
        elif tag == "tr" and self.table_row is not None and self.table_rows is not None:
            if any(self.table_row):
                self.table_rows.append(self.table_row)
            self.table_row = None
        elif tag == "table" and self.table_rows is not None:
            rows = self.table_rows
            self.table_rows = None
            if rows:
                width = max(len(row) for row in rows)
                normalized = [row + [""] * (width - len(row)) for row in rows]
                self.parts.append("\n\n| " + " | ".join(normalized[0]) + " |\n")
                self.parts.append("| " + " | ".join(["---"] * width) + " |\n")
                for row in normalized[1:]:
                    self.parts.append("| " + " | ".join(row) + " |\n")
        elif tag in {"ul", "ol"} and self.list_stack:
            self.list_stack.pop()
            self.block()
        elif tag == "li":
            self.list_item_depth = max(0, self.list_item_depth - 1)
            self.emit("\n")
        elif tag in {"p", "div", "section", "article"} or re.fullmatch(r"h[1-6]", tag):
            if self.list_item_depth == 0:
                self.block()

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        normalized = re.sub(r"\s+", " ", data)
        if normalized.strip():
            self.emit(normalized)

    def markdown(self) -> str:
        text = "".join(self.parts)
        text = text.replace("****", "")
        text = re.sub(r"\*\*\s+\*\*", " ", text)
        lines = [line.rstrip() for line in text.splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def inspect_docx(source: Path) -> dict[str, Any]:
    if source.suffix.lower() != ".docx":
        return {
            "legacy_doc": True,
            "features": [],
            "external_relationships": False,
            "external_hyperlinks": 0,
        }
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_DOCX_FILES or sum(item.file_size for item in infos) > MAX_DOCX_EXPANDED_BYTES:
                raise ContractError(
                    "DOCX_ARCHIVE_TOO_LARGE", "DOCX expanded contents exceed the safety limit."
                )
            names = {item.filename for item in infos}
            document = archive.read("word/document.xml")
            relationship_bytes = b"".join(
                archive.read(name) for name in names if name.endswith(".rels")
            )
    except ContractError:
        raise
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise ContractError("INVALID_DOCX", "DOCX package could not be inspected.", detail=str(exc)) from exc
    checks = {
        "drawing": b"<w:drawing" in document,
        "vml": b"<w:pict" in document,
        "text_box": b"<w:txbxContent" in document,
        "embedded_object": b"<w:object" in document or any(name.startswith("word/embeddings/") for name in names),
        "equation": b"<m:oMath" in document,
        "table": b"<w:tbl" in document,
        "chart": any(name.startswith("word/charts/") for name in names),
        "smartart": any(name.startswith("word/diagrams/") for name in names),
        "embedded_media": any(name.startswith("word/media/") for name in names),
    }
    risky_external = 0
    external_hyperlinks = 0
    for tag in re.findall(rb"<Relationship\b[^>]*>", relationship_bytes):
        if re.search(rb"\bTargetMode=[\"']External[\"']", tag, re.IGNORECASE) is None:
            continue
        type_match = re.search(rb"\bType=[\"']([^\"']+)[\"']", tag, re.IGNORECASE)
        relationship_type = type_match.group(1).decode("ascii", errors="ignore") if type_match else ""
        if relationship_type.lower().endswith("/hyperlink"):
            external_hyperlinks += 1
        else:
            risky_external += 1
    return {
        "legacy_doc": False,
        "features": sorted(name for name, present in checks.items() if present),
        "external_relationships": risky_external > 0,
        "external_hyperlinks": external_hyperlinks,
    }


def decode_html(path: Path) -> str:
    raw = path.read_bytes()
    header = raw[:4096].decode("ascii", errors="ignore")
    match = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", header, re.IGNORECASE)
    encodings = [match.group(1)] if match else []
    encodings.extend(["utf-8", "windows-1252"])
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    raise ContractError("HTML_DECODE_FAILED", "LibreOffice HTML output could not be decoded.")


def office_environment(root: Path) -> tuple[dict[str, str], Path]:
    profile = root / "profile"
    cache = root / "cache"
    runtime = root / "runtime"
    profile.mkdir(parents=True)
    cache.mkdir()
    runtime.mkdir()
    runtime.chmod(0o700)
    env = dict(os.environ)
    env["XDG_CACHE_HOME"] = str(cache)
    env["XDG_RUNTIME_DIR"] = str(runtime)
    env["SAL_USE_VCLPLUGIN"] = "svp"
    return env, profile


def office_convert(source: Path, root: Path, target: str) -> tuple[list[Path], dict[str, Any] | None]:
    binary = executable("libreoffice", "soffice")
    if not binary:
        return [], {
            "code": "LIBREOFFICE_UNAVAILABLE",
            "message": "LibreOffice is unavailable; Word conversion could not run.",
        }
    export = root / "export"
    export.mkdir(parents=True)
    env, profile = office_environment(root)
    command = [
        binary,
        f"-env:UserInstallation={profile.as_uri()}",
        "--headless",
        "--nologo",
        "--nodefault",
        "--nofirststartwizard",
        "--norestore",
        "--nolockcheck",
        "--convert-to",
        target,
        "--outdir",
        str(export),
        str(source),
    ]
    completed = run_process(command, env=env)
    outputs = [path for path in export.iterdir() if path.is_file()]
    if completed.returncode != 0 or not outputs:
        return [], {
            "code": "LIBREOFFICE_CONVERSION_FAILED",
            "message": "LibreOffice did not produce the requested Word conversion.",
        }
    return outputs, None


def word_to_markdown(
    repo_root: Path, source: Path, output_dir: Path
) -> tuple[Path | None, list[Path], dict[str, Any] | None]:
    root = output_dir / ".office-html"
    root.mkdir()
    outputs, warning = office_convert(source, root, "html:HTML (StarWriter)")
    if warning:
        shutil.rmtree(root)
        return None, [], warning
    html_files = [path for path in outputs if path.suffix.lower() in {".html", ".htm"}]
    if len(html_files) != 1:
        shutil.rmtree(root)
        return None, [], {
            "code": "WORD_HTML_MISSING",
            "message": "LibreOffice did not produce exactly one HTML document.",
        }
    media_candidates = [
        path
        for path in outputs
        if path != html_files[0] and path.suffix.lower() in IMAGE_SUFFIXES
    ]
    media_paths: list[Path] = []
    media_map: dict[str, str] = {}
    if media_candidates:
        media_dir = output_dir / "media"
        media_dir.mkdir()
        for candidate in media_candidates:
            destination = media_dir / candidate.name
            shutil.copy2(candidate, destination)
            media_paths.append(destination)
            relative = f"media/{candidate.name}"
            media_map[candidate.name] = relative
            media_map[candidate.as_posix()] = relative
    try:
        parser = SimpleHtmlToMarkdown(media_map)
        parser.feed(decode_html(html_files[0]))
        markdown = parser.markdown()
    except ContractError as exc:
        shutil.rmtree(root)
        return None, media_paths, exc.item
    except (OSError, UnicodeError) as exc:
        shutil.rmtree(root)
        return None, media_paths, {
            "code": "WORD_MARKDOWN_FAILED",
            "message": "LibreOffice HTML could not be converted to Markdown.",
            "detail": str(exc),
        }
    markdown_path = output_dir / "content.md"
    markdown_path.write_text(markdown, encoding="utf-8", newline="\n")
    shutil.rmtree(root)
    return markdown_path, media_paths, None


def render_word(
    source: Path, output_dir: Path, dpi: int
) -> tuple[list[Path], list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    root = output_dir / ".office-pdf"
    root.mkdir()
    outputs, warning = office_convert(source, root, "pdf")
    if warning:
        shutil.rmtree(root)
        return [], [warning]
    pdfs = [path for path in outputs if path.suffix.lower() == ".pdf"]
    if len(pdfs) != 1:
        shutil.rmtree(root)
        return [], [
            {
                "code": "WORD_PDF_MISSING",
                "message": "LibreOffice did not produce exactly one PDF for visual fallback.",
            }
        ]
    page_count, metadata_warning = pdf_page_count(pdfs[0])
    if metadata_warning:
        warnings.append(metadata_warning)
    pages, render_warning = render_pdf(pdfs[0], output_dir, dpi, page_count)
    if render_warning:
        warnings.append(render_warning)
    shutil.rmtree(root)
    return pages, warnings


def prepare_word(
    repo_root: Path,
    source_id: str,
    source_path: str,
    source: Path,
    output_dir: Path,
    published_dir: Path,
    digest: str,
    dpi: int,
) -> dict[str, Any]:
    suffix = source.suffix.lower().lstrip(".")
    view = base_view(source_id, source_path, digest, suffix)
    inspection = inspect_docx(source)
    if inspection["external_relationships"]:
        view["status"] = "blocked"
        view["warnings"] = [
            {
                "code": "EXTERNAL_DOCX_RELATIONSHIP",
                "message": "DOCX contains external relationships and was not opened by LibreOffice.",
            }
        ]
        view["diagnostics"] = inspection
        return view

    markdown_path, media, conversion_warning = word_to_markdown(repo_root, source, output_dir)
    warnings = [conversion_warning] if conversion_warning else []
    text_chars = 0
    if markdown_path:
        text_chars = non_whitespace_count(markdown_path.read_text(encoding="utf-8"))
    complex_features = {
        "vml",
        "text_box",
        "embedded_object",
        "chart",
        "smartart",
    }.intersection(inspection["features"])
    needs_pages = markdown_path is None or text_chars < PDF_PAGE_TEXT_CHARS or bool(complex_features)
    pages: list[Path] = []
    if needs_pages:
        pages, render_warnings = render_word(source, output_dir, dpi)
        warnings.extend(render_warnings)

    representations: list[dict[str, Any]] = []
    if markdown_path and text_chars > 0:
        representations.append(
            {
                "kind": "markdown",
                "path": published_path(
                    markdown_path, output_dir, published_dir, repo_root
                ),
                "scope": "whole_document",
                "native_locator_kind": "paragraph_range",
            }
        )
    if media:
        representations.append(
            {
                "kind": "embedded_images",
                "paths": [
                    published_path(path, output_dir, published_dir, repo_root)
                    for path in media
                ],
                "scope": "whole_document",
            }
        )
    if pages:
        representations.append(
            page_image_representation(pages, output_dir, published_dir, repo_root, dpi)
        )

    if markdown_path and text_chars > 0:
        view["mode"] = "hybrid" if media or pages else "text"
        view["status"] = "ready" if not needs_pages or pages else "degraded"
    elif pages:
        view["mode"] = "visual"
        view["status"] = "ready"
    else:
        view["mode"] = "visual"
        view["status"] = "blocked"
    view["representations"] = representations
    view["diagnostics"] = {
        **inspection,
        "markdown_non_whitespace_characters": text_chars,
        "visual_fallback_required": needs_pages,
    }
    view["warnings"] = warnings
    return view


def prepare_file_command(args: argparse.Namespace) -> dict[str, Any]:
    repo_root = repo_root_from(args.repo_root)
    source_id = validate_source_id(args.source_id)
    source_path, source = repo_file(repo_root, args.source, "source")
    output_dir = require_new_output(args.output_dir, repo_root)
    dpi = validate_dpi(args.pdf_dpi)
    try:
        view = prepare_source(repo_root, source_id, source_path, source, output_dir, dpi)
    except Exception:
        if output_dir.exists():
            shutil.rmtree(output_dir)
        raise
    return {
        "result": "prepared",
        "source_id": source_id,
        "status": view["status"],
        "mode": view["mode"],
        "view": display_path(output_dir / "view.json", repo_root),
    }


def prepare_run_command(args: argparse.Namespace) -> dict[str, Any]:
    dpi = validate_dpi(args.pdf_dpi)
    output_limit = validate_output_limit(args.max_output_mib)
    repo_root, run_dir, manifest, _settings, _rules, _subject_root, _manifest_path = load_run_context(
        args.repo_root, args.run_dir
    )
    generated = run_dir / "generated"
    if generated.is_symlink() or not generated.is_dir():
        raise ContractError(
            "INVALID_GENERATED_DIR", "Run generated path must be an ordinary existing directory."
        )
    final = generated / "source-views"
    if final.exists() or final.is_symlink():
        raise ContractError(
            "SOURCE_VIEWS_EXIST", "Run source views already exist and will not be overwritten.", path=str(final)
        )
    staging = Path(tempfile.mkdtemp(prefix=".source-views-", dir=generated))
    summaries: list[dict[str, Any]] = []
    try:
        sources = manifest.get("sources")
        if not isinstance(sources, list) or not sources:
            raise ContractError("INVALID_SOURCES", "Manifest sources must be a non-empty array.")
        for position, record in enumerate(sources):
            if not isinstance(record, dict):
                raise ContractError(
                    "INVALID_SOURCE_RECORD", "Manifest source record must be an object.", position=position
                )
            source_id = validate_source_id(record.get("id"))
            source_path, source = repo_file(repo_root, record.get("path"), f"sources[{position}].path")
            expected_hash = record.get("sha256")
            actual_hash = sha256_file(source, "SOURCE_HASH_FAILED")
            if expected_hash != actual_hash:
                raise ContractError(
                    "SOURCE_HASH_MISMATCH",
                    "Source no longer matches the admitted manifest hash.",
                    source_id=source_id,
                    expected=expected_hash,
                    actual=actual_hash,
                )
            view = prepare_source(
                repo_root,
                source_id,
                source_path,
                source,
                staging / source_id,
                dpi,
                final / source_id,
            )
            current_size = sum(
                path.stat().st_size
                for path in staging.rglob("*")
                if path.is_file() and not path.is_symlink()
            )
            if current_size > output_limit:
                raise ContractError(
                    "SOURCE_VIEWS_TOO_LARGE",
                    "Prepared source views exceed the configured transient cache limit.",
                    limit_bytes=output_limit,
                    actual_bytes=current_size,
                )
            summaries.append(
                {
                    "source_id": source_id,
                    "status": view["status"],
                    "mode": view["mode"],
                    "view": display_path(final / source_id / "view.json", repo_root),
                }
            )
        index = {
            "schema_version": VIEW_SCHEMA_VERSION,
            "skill": "generate-note-from-sources",
            "run_id": manifest.get("run_id"),
            "sources": summaries,
        }
        atomic_create_json(staging / "index.json", index)
        os.replace(staging, final)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {
        "result": "prepared",
        "run_id": manifest.get("run_id"),
        "index": display_path(final / "index.json", repo_root),
        "sources": summaries,
    }


def clean_run_command(args: argparse.Namespace) -> dict[str, Any]:
    repo_root, run_dir, manifest, _settings, _rules, _subject_root, _manifest_path = load_run_context(
        args.repo_root, args.run_dir
    )
    sources = manifest.get("sources")
    if not isinstance(sources, list) or any(
        not isinstance(source, dict) or source.get("inspection_status") == "inspection_pending"
        for source in sources
    ):
        raise ContractError(
            "INSPECTION_NOT_RECORDED",
            "Record every admitted source inspection before deleting source views.",
        )
    generated = run_dir / "generated"
    target = generated / "source-views"
    if generated.is_symlink() or not generated.is_dir():
        raise ContractError(
            "INVALID_GENERATED_DIR", "Run generated path must be an ordinary existing directory."
        )
    if target.is_symlink():
        raise ContractError(
            "UNSAFE_SOURCE_VIEWS", "Source-view cache must not be a symbolic link.", path=str(target)
        )
    if not target.exists():
        return {
            "result": "not_required",
            "reason": "source_views_absent",
            "run_id": manifest.get("run_id"),
        }
    if not target.is_dir() or target.parent.resolve() != generated.resolve():
        raise ContractError(
            "UNSAFE_SOURCE_VIEWS",
            "Source-view cache must be an ordinary direct child of generated.",
            path=str(target),
        )
    files = [path for path in target.rglob("*") if path.is_file() and not path.is_symlink()]
    removed_bytes = sum(path.stat().st_size for path in files)
    shutil.rmtree(target)
    return {
        "result": "cleaned",
        "run_id": manifest.get("run_id"),
        "removed_files": len(files),
        "removed_bytes": removed_bytes,
    }


def main() -> int:
    try:
        args = build_parser().parse_args()
        emit(args.handler(args))
        return 0
    except ContractError as exc:
        emit({"result": "error", "error": exc.item}, stream=sys.stderr)
        return 2
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        emit(
            {
                "result": "error",
                "error": {
                    "code": "SOURCE_VIEW_FAILED",
                    "message": "Source view preparation failed.",
                    "detail": str(exc),
                },
            },
            stream=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
