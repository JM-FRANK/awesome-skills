from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from xml.etree import ElementTree


SKILL_NAME = "generate-note-from-sources"
RUN_ID_RE = re.compile(r"^[0-9]{12}-[a-z0-9]+-[a-z0-9-]+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HASH16_RE = re.compile(r"^[0-9a-f]{16}$")
MEDIA_TIME_RE = re.compile(
    r"^(?P<hours>\d{2,}):(?P<minutes>[0-5]\d):(?P<seconds>[0-5]\d)"
    r"(?:[,.](?P<fraction>\d{1,3}))?$"
)
SUPPORTED_LOCATORS = {
    "line_range",
    "time_range",
    "page_range",
    "slide_range",
    "paragraph_range",
    "native_id",
    "page_region",
}


class ContractError(ValueError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.item = {"code": code, "message": message, **details}


@dataclass
class Validation:
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]

    def __init__(self) -> None:
        self.errors = []
        self.warnings = []

    def error(self, code: str, message: str, **details: Any) -> None:
        self.errors.append({"code": code, "message": message, **details})

    def warning(self, code: str, message: str, **details: Any) -> None:
        self.warnings.append({"code": code, "message": message, **details})

    def extend_error(self, exc: ContractError) -> None:
        self.errors.append(exc.item)


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    raise TypeError(f"Unsupported JSON value: {type(value)!r}")


def serialized_size(value: Any) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def read_json_object(path: Path, code: str = "INVALID_JSON") -> dict[str, Any]:
    try:
        if not path.is_file():
            if path.exists():
                raise ContractError(code, "JSON path must be a regular file.", path=str(path))
            raise ContractError(code, "JSON file does not exist.", path=str(path))
        raw = path.read_text(encoding="utf-8")
    except ContractError:
        raise
    except UnicodeDecodeError as exc:
        raise ContractError(code, "JSON file must be UTF-8.", path=str(path), detail=str(exc)) from exc
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError(code, "JSON file could not be read.", path=str(path), detail=str(exc)) from exc
    def reject_nonstandard_constant(value: str) -> None:
        raise ValueError(f"Non-standard JSON constant is forbidden: {value}")

    try:
        value = json.loads(raw, parse_constant=reject_nonstandard_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ContractError(code, "File is not valid JSON.", path=str(path), detail=str(exc)) from exc
    if not isinstance(value, dict):
        raise ContractError(code, "Top-level JSON value must be an object.", path=str(path))
    return value


def sha256_file(path: Path, code: str = "FILE_HASH_FAILED") -> str:
    try:
        if not path.is_file():
            if path.exists():
                raise ContractError(code, "Hash target must be a regular file.", path=str(path))
            raise ContractError(code, "Hash target does not exist.", path=str(path))
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except ContractError:
        raise
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError(code, "File could not be hashed.", path=str(path), detail=str(exc)) from exc


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError):
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
        raise


def atomic_create_json(path: Path, value: dict[str, Any]) -> None:
    """Atomically create a JSON file without replacing any existing path."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.create.tmp")
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, path)
    except (FileExistsError, FileNotFoundError, IsADirectoryError, PermissionError, OSError):
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
        raise
    else:
        temporary.unlink()


def require_fields(
    value: dict[str, Any], fields: Iterable[str], validation: Validation, context: str
) -> None:
    for field in fields:
        if field not in value:
            validation.error(
                "MISSING_FIELD", "Required field is missing.", field=field, context=context
            )


def normalized_relative(value: Any, field: str) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise ContractError(
            "INVALID_PATH", "Path must be a non-empty repository-relative string.", field=field
        )
    if "\x00" in value:
        raise ContractError("UNSAFE_PATH", "Path must not contain NUL.", field=field, path=value)
    normalized = value.replace("\\", "/")
    if re.match(r"^[A-Za-z]:", normalized) or normalized.startswith("/"):
        raise ContractError("UNSAFE_PATH", "Path must be repository-relative.", field=field, path=value)
    segments = normalized.split("/")
    if any(segment == "" for segment in segments):
        raise ContractError("UNSAFE_PATH", "Path must not contain empty segments.", field=field, path=value)
    if any(segment in {".", ".."} for segment in segments):
        raise ContractError("UNSAFE_PATH", "Path must not contain '.' or '..'.", field=field, path=value)
    return PurePosixPath(*segments)


def resolve_repo_path(
    repo_root: Path,
    subject_root: Path,
    value: Any,
    field: str,
    *,
    subject_scoped: bool = True,
) -> Path:
    posix = normalized_relative(value, field)
    candidate = (repo_root / Path(*posix.parts)).resolve()
    try:
        candidate.relative_to(repo_root)
    except ValueError as exc:
        raise ContractError(
            "PATH_OUTSIDE_REPOSITORY",
            "Path resolves outside the repository.",
            field=field,
            path=value,
        ) from exc
    if subject_scoped:
        try:
            candidate.relative_to(subject_root)
        except ValueError as exc:
            raise ContractError(
                "PATH_OUTSIDE_SUBJECT",
                "Path resolves outside the subject root.",
                field=field,
                path=value,
            ) from exc
    return candidate


def parse_iso_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ContractError("INVALID_ISO_TIMESTAMP", "Timestamp must be a non-empty string.", field=field)
    candidate = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ContractError(
            "INVALID_ISO_TIMESTAMP", "Timestamp must be valid ISO 8601.", field=field, actual=value
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractError(
            "TIMEZONE_REQUIRED", "Timestamp must include a timezone.", field=field, actual=value
        )
    return parsed


def parse_media_timestamp(value: Any, field: str = "time") -> int:
    if not isinstance(value, str):
        raise ContractError("INVALID_NATIVE_TIME", "Native time must be a string.", field=field)
    match = MEDIA_TIME_RE.fullmatch(value)
    if not match:
        raise ContractError(
            "INVALID_NATIVE_TIME", "Native time must use HH:MM:SS with optional milliseconds.", field=field, actual=value
        )
    fraction = (match.group("fraction") or "").ljust(3, "0")
    return (
        int(match.group("hours")) * 3_600_000
        + int(match.group("minutes")) * 60_000
        + int(match.group("seconds")) * 1_000
        + (int(fraction) if fraction else 0)
    )


def validate_raw_suffix(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ContractError("INVALID_RAW_SUFFIX", "raw_note_suffix must be a non-empty string.")
    if "/" in value or "\\" in value:
        raise ContractError("INVALID_RAW_SUFFIX", "raw_note_suffix must not contain path separators.", actual=value)
    if ".md" in value.lower():
        raise ContractError("INVALID_RAW_SUFFIX", "raw_note_suffix must not contain '.md'.", actual=value)
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ContractError("INVALID_RAW_SUFFIX", "raw_note_suffix must not contain control characters.")
    return value


def compile_fullmatch_pattern(value: Any, field: str) -> re.Pattern[str]:
    if not isinstance(value, str) or not value:
        raise ContractError("INVALID_NAMING_PATTERN", "Pattern must be a non-empty string.", field=field)
    try:
        return re.compile(value)
    except re.error as exc:
        raise ContractError("INVALID_NAMING_REGEX", "Pattern is not a valid regular expression.", field=field, detail=str(exc)) from exc


def derive_note_paths(
    notes_root_value: str,
    note_name: Any,
    note_name_pattern: Any,
    raw_note_suffix: Any,
) -> tuple[str, str]:
    normalized_relative(notes_root_value, "paths.notes_root")
    candidate = normalized_relative(note_name, "outputs.note_name").as_posix()
    pattern = compile_fullmatch_pattern(note_name_pattern, "naming.note_name_pattern")
    if pattern.fullmatch(candidate) is None:
        raise ContractError(
            "NOTE_NAME_PATTERN_MISMATCH",
            "note_name must fully match note_name_pattern.",
            field="outputs.note_name",
            actual=candidate,
            expected=pattern.pattern,
        )
    suffix = validate_raw_suffix(raw_note_suffix)
    notes_root = PurePosixPath(notes_root_value.replace("\\", "/"))
    refined = (notes_root / f"{candidate}.md").as_posix()
    raw = (notes_root / f"{candidate}{suffix}.md").as_posix()
    if raw == refined:
        raise ContractError("OUTPUT_PATH_COLLISION", "Raw and refined paths must differ.")
    return raw, refined


def parse_raw_note_path(
    notes_root_value: str,
    raw_path: Any,
    note_name_pattern: Any,
    raw_note_suffix: Any,
) -> tuple[str, str, str]:
    normalized = normalized_relative(raw_path, "outputs.raw_note").as_posix()
    if not normalized.endswith(".md"):
        raise ContractError("INVALID_RAW_PATH", "Raw note path must end with literal '.md'.")
    suffix = validate_raw_suffix(raw_note_suffix)
    notes_root = PurePosixPath(notes_root_value.replace("\\", "/"))
    raw_posix = PurePosixPath(normalized)
    try:
        relative = raw_posix.relative_to(notes_root).as_posix()
    except ValueError as exc:
        raise ContractError("RAW_PATH_OUTSIDE_NOTES_ROOT", "Raw note must be inside notes_root.") from exc
    without_extension = relative[:-3]
    if not without_extension.endswith(suffix):
        raise ContractError("RAW_SUFFIX_MISMATCH", "Raw path does not use the configured literal suffix.")
    note_name = without_extension[: -len(suffix)]
    expected_raw, expected_refined = derive_note_paths(
        notes_root_value, note_name, note_name_pattern, suffix
    )
    return note_name, expected_raw, expected_refined


def decode_json_pointer(pointer: Any, *, allow_root: bool = False) -> list[str]:
    if not isinstance(pointer, str):
        raise ContractError("INVALID_JSON_POINTER", "JSON Pointer must be a string.")
    if pointer in {"", "/"}:
        if allow_root:
            return []
        raise ContractError("ROOT_SELECTION_FORBIDDEN", "Root extraction requires --allow-root.")
    if not pointer.startswith("/"):
        raise ContractError("INVALID_JSON_POINTER", "JSON Pointer must start with '/'.", pointer=pointer)
    tokens: list[str] = []
    for raw in pointer[1:].split("/"):
        if re.search(r"~(?:[^01]|$)", raw):
            raise ContractError("INVALID_JSON_POINTER", "JSON Pointer contains an invalid escape.", pointer=pointer)
        tokens.append(raw.replace("~1", "/").replace("~0", "~"))
    return tokens


def select_pointer(document: Any, pointer: str, *, allow_root: bool = False) -> Any:
    current = document
    for token in decode_json_pointer(pointer, allow_root=allow_root):
        if isinstance(current, dict):
            if token not in current:
                raise ContractError("POINTER_NOT_FOUND", "JSON Pointer does not exist.", pointer=pointer)
            current = current[token]
        elif isinstance(current, list):
            if token == "-" or not token.isdigit() or (len(token) > 1 and token.startswith("0")):
                raise ContractError("INVALID_JSON_POINTER", "Array token must be a canonical index.", pointer=pointer)
            index = int(token)
            if index >= len(current):
                raise ContractError("POINTER_NOT_FOUND", "JSON Pointer does not exist.", pointer=pointer)
            current = current[index]
        else:
            raise ContractError("POINTER_NOT_FOUND", "JSON Pointer traverses a scalar.", pointer=pointer)
    return current


def child_descriptors(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, dict):
        raise ContractError("SELECTION_NOT_OBJECT", "Selected JSON value must be an object.")
    return [
        {"key": key, "type": json_type(child), "serialized_bytes": serialized_size(child)}
        for key, child in sorted(value.items())
    ]


def validate_title_rule(rule: Any) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(rule, dict):
        return [{"code": "INVALID_TITLE_RULE", "message": "presentation.title must be an object."}]
    allowed = {"prefix", "separator", "suffix", "components"}
    for key in sorted(set(rule) - allowed):
        errors.append({"code": "UNKNOWN_TITLE_FIELD", "message": "Unknown title rule field.", "field": key})
    for field in ("prefix", "separator", "suffix"):
        if not isinstance(rule.get(field), str):
            errors.append({"code": "INVALID_TITLE_LITERAL", "message": "Title literal must be a string.", "field": field})
    components = rule.get("components")
    if not isinstance(components, list) or not components:
        errors.append({"code": "INVALID_TITLE_COMPONENTS", "message": "components must be a non-empty array."})
        return errors
    names: set[str] = set()
    many_positions: list[int] = []
    for position, component in enumerate(components):
        context = f"presentation.title.components[{position}]"
        if not isinstance(component, dict):
            errors.append({"code": "INVALID_TITLE_COMPONENT", "message": "Component must be an object.", "field": context})
            continue
        unknown = set(component) - {"name", "pattern", "cardinality", "min_items"}
        for key in sorted(unknown):
            errors.append({"code": "UNKNOWN_COMPONENT_FIELD", "message": "Unknown component field.", "field": f"{context}.{key}"})
        name = component.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append({"code": "INVALID_COMPONENT_NAME", "message": "Component name must be non-empty.", "field": f"{context}.name"})
        elif name in names:
            errors.append({"code": "DUPLICATE_COMPONENT_NAME", "message": "Component names must be unique.", "field": f"{context}.name", "actual": name})
        else:
            names.add(name)
        try:
            compile_fullmatch_pattern(component.get("pattern"), f"{context}.pattern")
        except ContractError as exc:
            item = dict(exc.item)
            item["code"] = "INVALID_COMPONENT_REGEX"
            errors.append(item)
        cardinality = component.get("cardinality")
        if cardinality not in {"one", "many"}:
            errors.append({"code": "INVALID_CARDINALITY", "message": "cardinality must be one or many.", "field": f"{context}.cardinality"})
        elif cardinality == "many":
            many_positions.append(position)
            minimum = component.get("min_items")
            if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 0:
                errors.append({"code": "INVALID_MIN_ITEMS", "message": "many components require a non-negative integer min_items.", "field": f"{context}.min_items"})
            elif (
                len(components) == 1
                and minimum == 0
                and isinstance(component.get("pattern"), str)
            ):
                try:
                    accepts_empty = re.fullmatch(component["pattern"], "") is not None
                except re.error:
                    accepts_empty = False
                if accepts_empty:
                    errors.append(
                        {
                            "code": "AMBIGUOUS_TITLE_RULE",
                            "message": "A sole many component with min_items 0 must not accept an empty value.",
                            "field": context,
                        }
                    )
        elif "min_items" in component:
            errors.append({"code": "INVALID_MIN_ITEMS", "message": "min_items is allowed only for many.", "field": f"{context}.min_items"})
    if len(many_positions) > 1:
        errors.append({"code": "MULTIPLE_MANY_COMPONENTS", "message": "At most one many component is allowed."})
    if many_positions and many_positions[0] != len(components) - 1:
        errors.append({"code": "MANY_NOT_LAST", "message": "The many component must be last."})
    separator = rule.get("separator")
    if len(components) > 1 and separator == "":
        errors.append({"code": "EMPTY_TITLE_SEPARATOR", "message": "Multiple components require a non-empty separator."})
    if many_positions and separator == "":
        errors.append({"code": "AMBIGUOUS_TITLE_RULE", "message": "A many component requires a non-empty separator for reversible recognition."})
    return errors


def validate_style_document(style: Any) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(style, dict):
        return [{"code": "INVALID_STYLE_ROOT", "message": "Style root must be an object."}]
    required = {"schema_version", "presentation", "processing"}
    for field in sorted(required - set(style)):
        errors.append({"code": "MISSING_STYLE_FIELD", "message": "Required style field is missing.", "field": field})
    for field in sorted(set(style) - required):
        errors.append({"code": "UNKNOWN_STYLE_FIELD", "message": "Unknown top-level style field.", "field": field})
    if style.get("schema_version") != 1:
        errors.append({"code": "INVALID_STYLE_SCHEMA", "message": "style schema_version must be 1.", "actual": style.get("schema_version")})
    if not isinstance(style.get("presentation"), dict):
        errors.append({"code": "INVALID_PRESENTATION", "message": "presentation must be an object."})
    if not isinstance(style.get("processing"), dict):
        errors.append({"code": "INVALID_PROCESSING", "message": "processing must be an object."})
    presentation = style.get("presentation")
    if isinstance(presentation, dict) and "title" in presentation:
        errors.extend(validate_title_rule(presentation["title"]))
    return errors


def get_title_rule(style: dict[str, Any]) -> dict[str, Any]:
    presentation = style.get("presentation")
    if not isinstance(presentation, dict) or "title" not in presentation:
        raise ContractError("TITLE_RULES_NOT_CONFIGURED", "presentation.title is not configured.")
    rule = presentation["title"]
    errors = validate_title_rule(rule)
    if errors:
        raise ContractError("INVALID_TITLE_RULE", "presentation.title is invalid.", errors=errors)
    return rule


def _validate_component_value(component: dict[str, Any], value: Any, separator: str) -> str:
    if not isinstance(value, str):
        raise ContractError("INVALID_COMPONENT_VALUE", "Component value must be a string.", component=component.get("name"))
    if separator and separator in value:
        raise ContractError("SEPARATOR_IN_COMPONENT", "Component value must not contain the literal separator.", component=component.get("name"))
    pattern = compile_fullmatch_pattern(component["pattern"], f"component.{component['name']}.pattern")
    if pattern.fullmatch(value) is None:
        raise ContractError("COMPONENT_PATTERN_MISMATCH", "Component value does not fully match its pattern.", component=component.get("name"), actual=value)
    return value


def compose_title(rule: dict[str, Any], values: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(values, dict):
        raise ContractError("INVALID_TITLE_VALUES", "Title values must be an object.")
    components = rule["components"]
    expected = {component["name"] for component in components}
    if set(values) != expected:
        raise ContractError("TITLE_VALUE_KEYS_MISMATCH", "Title values must contain exactly the configured component names.", expected=sorted(expected), actual=sorted(values))
    separator = rule["separator"]
    parts: list[str] = []
    normalized: dict[str, Any] = {}
    for component in components:
        name = component["name"]
        value = values[name]
        if component["cardinality"] == "one":
            normalized[name] = _validate_component_value(component, value, separator)
            parts.append(normalized[name])
        else:
            if not isinstance(value, list):
                raise ContractError("INVALID_MANY_VALUE", "many component value must be an array.", component=name)
            if len(value) < component["min_items"]:
                raise ContractError("TOO_FEW_COMPONENT_ITEMS", "many component has fewer than min_items.", component=name, expected=component["min_items"], actual=len(value))
            normalized_items = [_validate_component_value(component, item, separator) for item in value]
            normalized[name] = normalized_items
            parts.extend(normalized_items)
    title = rule["prefix"] + separator.join(parts) + rule["suffix"]
    return title, normalized


def recognize_title(rule: dict[str, Any], title: Any) -> dict[str, Any]:
    if not isinstance(title, str):
        raise ContractError("INVALID_TITLE", "Title must be a string.")
    prefix, separator, suffix = rule["prefix"], rule["separator"], rule["suffix"]
    if not title.startswith(prefix) or (suffix and not title.endswith(suffix)):
        raise ContractError("TITLE_LITERAL_MISMATCH", "Title does not match configured prefix/suffix literals.")
    end = len(title) - len(suffix) if suffix else len(title)
    body = title[len(prefix) : end]
    components = rule["components"]
    if (
        body == ""
        and len(components) == 1
        and components[0]["cardinality"] == "many"
        and components[0]["min_items"] == 0
    ):
        parts = []
    else:
        parts = body.split(separator) if separator else [body]
    fixed_count = sum(component["cardinality"] == "one" for component in components)
    many = components[-1] if components[-1]["cardinality"] == "many" else None
    if many is None and len(parts) != fixed_count:
        raise ContractError("TITLE_PART_COUNT_MISMATCH", "Title has the wrong number of component parts.", expected=fixed_count, actual=len(parts))
    if many is not None and len(parts) < fixed_count + many["min_items"]:
        raise ContractError("TITLE_PART_COUNT_MISMATCH", "Title has too few component parts.")
    values: dict[str, Any] = {}
    offset = 0
    for component in components:
        if component["cardinality"] == "one":
            if offset >= len(parts):
                raise ContractError("TITLE_PART_COUNT_MISMATCH", "Title is missing a component part.")
            values[component["name"]] = _validate_component_value(component, parts[offset], separator)
            offset += 1
        else:
            values[component["name"]] = [
                _validate_component_value(component, part, separator) for part in parts[offset:]
            ]
            offset = len(parts)
    recomposed, normalized = compose_title(rule, values)
    if recomposed != title:
        raise ContractError("AMBIGUOUS_TITLE", "Title does not round-trip through the configured rule.")
    return normalized


def parse_raw_frontmatter(path: Path) -> tuple[str, int]:
    try:
        if not path.is_file():
            raise ContractError("MISSING_RAW_NOTE", "Raw note must be a regular file.", path=str(path))
        text = path.read_text(encoding="utf-8")
    except ContractError:
        raise
    except UnicodeDecodeError as exc:
        raise ContractError("INVALID_RAW_NOTE_ENCODING", "Raw note must be UTF-8.", path=str(path), detail=str(exc)) from exc
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError("RAW_NOTE_READ_FAILED", "Raw note could not be read.", path=str(path), detail=str(exc)) from exc
    if not text.strip():
        raise ContractError("EMPTY_RAW_NOTE", "Raw note must not be empty.", path=str(path))
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ContractError("RAW_FRONTMATTER_MISSING", "Raw note must start with frontmatter.", path=str(path))
    try:
        closing = lines.index("---", 1)
    except ValueError as exc:
        raise ContractError("RAW_FRONTMATTER_UNCLOSED", "Raw note frontmatter is not closed.", path=str(path)) from exc
    statuses: list[str] = []
    # This intentionally parses only unindented scalar keys; nested YAML is outside
    # the operational status contract and cannot satisfy it.
    for line in lines[1:closing]:
        if not line or line[0].isspace() or line.lstrip().startswith("#"):
            continue
        match = re.match(r"^([^:#][^:]*):(?:[ \t]*(.*))$", line)
        if match and match.group(1).strip() == "status":
            statuses.append(match.group(2).strip())
    if len(statuses) != 1:
        raise ContractError("RAW_STATUS_COUNT", "Raw frontmatter must contain exactly one top-level status.", actual=len(statuses))
    if statuses[0] != "raw":
        raise ContractError("RAW_STATUS_INVALID", "Raw frontmatter status must be exactly raw.", actual=statuses[0])
    return text, len(lines)


def migrate_settings_v2(
    settings: dict[str, Any], *, confirm_custom_naming: bool = False
) -> dict[str, Any]:
    if settings.get("schema_version") != 2:
        raise ContractError("NOT_SETTINGS_V2", "Only settings schema v2 can be migrated.")
    required = ("skill", "subject_root", "paths", "naming", "material_handling", "cleanup")
    missing = [field for field in required if field not in settings]
    if missing:
        raise ContractError(
            "INVALID_SETTINGS_V2",
            "Settings schema v2 is missing required fields.",
            missing=missing,
        )
    subject_root = settings.get("subject_root")
    if not isinstance(subject_root, str) or not subject_root.strip():
        raise ContractError(
            "INVALID_SETTINGS_V2",
            "settings.subject_root must be a non-empty string.",
            field="subject_root",
        )
    naming = settings.get("naming")
    if not isinstance(naming, dict):
        raise ContractError("INVALID_SETTINGS_NAMING", "settings.naming must be an object.")
    raw_pattern = naming.get("raw_note_pattern")
    refined_pattern = naming.get("refined_note_pattern")
    if raw_pattern == r"^.+_generated\.md$" and refined_pattern == r"^.+\.md$":
        note_name_pattern = "^.+$"
    else:
        extension = r"\.md$"
        raw_suffix = "_generated"
        if (
            not isinstance(raw_pattern, str)
            or not isinstance(refined_pattern, str)
            or not refined_pattern.startswith("^")
            or not refined_pattern.endswith(extension)
            or raw_pattern
            != refined_pattern[: -len(extension)] + re.escape(raw_suffix) + extension
        ):
            raise ContractError(
                "CUSTOM_NAMING_NOT_DECOMPOSABLE",
                "Custom v2 naming must share one anchored base pattern and the literal _generated suffix.",
            )
        note_name_pattern = refined_pattern[: -len(extension)] + "$"
        compile_fullmatch_pattern(note_name_pattern, "naming.note_name_pattern")
        if not confirm_custom_naming:
            raise ContractError(
                "CUSTOM_NAMING_REQUIRES_CONFIRMATION",
                "Custom v2 naming has a deterministic v3 replacement but requires explicit confirmation.",
                proposed_note_name_pattern=note_name_pattern,
                proposed_raw_note_suffix=raw_suffix,
            )
    paths = settings.get("paths")
    if not isinstance(paths, dict):
        raise ContractError("INVALID_SETTINGS_PATHS", "settings.paths must be an object.")
    migrated = json.loads(json.dumps(settings))
    migrated["schema_version"] = 3
    migrated["paths"]["style_file"] = str(PurePosixPath(subject_root) / ".note-style.json")
    migrated["naming"] = {
        "source_directory_pattern": naming.get("source_directory_pattern"),
        "note_name_pattern": note_name_pattern,
        "raw_note_suffix": "_generated",
    }
    migrated["evidence_mapping"] = {"block_level_enabled": False}
    return migrated


def legacy_style_decision(subject_root: Path) -> str:
    legacy = subject_root / ".note-style.md"
    current = subject_root / ".note-style.json"
    if current.is_file():
        return "json_authoritative_legacy_preserved" if legacy.exists() else "json_authoritative"
    if legacy.exists():
        return "confirmation_required_no_write"
    return "create_minimal_after_confirmation"


def docx_paragraph_count(path: Path) -> int | None:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return None
    return sum(1 for element in root.iter() if element.tag.endswith("}p"))


def pptx_slide_count(path: Path) -> int | None:
    try:
        with zipfile.ZipFile(path) as archive:
            return sum(bool(re.fullmatch(r"ppt/slides/slide\d+\.xml", name)) for name in archive.namelist())
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError, zipfile.BadZipFile):
        return None


def pdf_page_count(path: Path) -> int | None:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
        from pypdf.errors import PdfReadError  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        return len(PdfReader(str(path)).pages)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError, ValueError, PdfReadError):
        return None


def text_line_count(path: Path) -> int | None:
    try:
        return len(path.read_text(encoding="utf-8-sig").splitlines())
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError, UnicodeDecodeError):
        return None


def srt_max_time(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError, UnicodeDecodeError):
        return None
    values: list[int] = []
    for match in re.finditer(r"\d{2,}:[0-5]\d:[0-5]\d(?:[,.]\d{1,3})?", text):
        try:
            values.append(parse_media_timestamp(match.group(0)))
        except ContractError:
            continue
    return max(values) if values else None
