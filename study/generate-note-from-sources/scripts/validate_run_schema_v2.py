from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree


RUN_ID_RE = re.compile(r"^[0-9]{12}-[a-z0-9]+-[a-z0-9-]+$")
HASH16_RE = re.compile(r"^[0-9a-f]{16}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SRT_TIMESTAMP_RE = re.compile(
    r"^(?P<hours>\d{2,}):(?P<minutes>[0-5]\d):(?P<seconds>[0-5]\d)(?:[,.]\d{1,3})?$"
)
ISO_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})$"
)


class Validation:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []

    def error(self, code: str, message: str, **details: Any) -> None:
        item: dict[str, Any] = {"code": code, "message": message}
        item.update(details)
        self.errors.append(item)

    def warning(self, code: str, message: str, **details: Any) -> None:
        item: dict[str, Any] = {"code": code, "message": message}
        item.update(details)
        self.warnings.append(item)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate generate-note-from-sources schema v2 run evidence."
    )
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--finalize", action="store_true")
    return parser.parse_args()


def read_json(path: Path, validation: Validation, code: str) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        validation.error(code, "Required JSON file does not exist.", path=str(path))
        return None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        validation.error(code, "Required JSON file is not valid UTF-8 JSON.", path=str(path), detail=str(exc))
        return None
    if not isinstance(value, dict):
        validation.error(code, "Top-level JSON value must be an object.", path=str(path))
        return None
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def resolve_repo_path(
    repo_root: Path,
    subject_root: Path,
    value: Any,
    validation: Validation,
    field: str,
) -> Path | None:
    if not isinstance(value, str) or not value:
        validation.error("INVALID_PATH", "Path must be a non-empty repository-relative string.", field=field)
        return None
    posix_path = PurePosixPath(value.replace("\\", "/"))
    if posix_path.is_absolute() or ".." in posix_path.parts:
        validation.error("UNSAFE_PATH", "Path must not be absolute or contain '..'.", field=field, path=value)
        return None
    candidate = (repo_root / Path(*posix_path.parts)).resolve()
    try:
        candidate.relative_to(repo_root)
        candidate.relative_to(subject_root)
    except ValueError:
        validation.error("PATH_OUTSIDE_SUBJECT", "Path resolves outside the subject root.", field=field, path=value)
        return None
    return candidate


def require_fields(
    value: dict[str, Any],
    fields: tuple[str, ...],
    validation: Validation,
    context: str,
) -> None:
    for field in fields:
        if field not in value:
            validation.error("MISSING_FIELD", "Required field is missing.", context=context, field=field)


def pdf_page_count(path: Path) -> int | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    pages = re.findall(rb"/Type\s*/Page(?!s)\b", data)
    return len(pages) or None


def docx_paragraph_count(path: Path) -> int | None:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml)
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return None
    return sum(1 for element in root.iter() if element.tag.endswith("}p"))


def pptx_slide_count(path: Path) -> int | None:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return None
    return len(
        [
            name
            for name in names
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
        ]
    )


def timestamp_seconds(value: str) -> float | None:
    match = SRT_TIMESTAMP_RE.fullmatch(value)
    if not match:
        return None
    return (
        int(match.group("hours")) * 3600
        + int(match.group("minutes")) * 60
        + int(match.group("seconds"))
    )


def validate_positive_range(
    values: Any,
    upper_bound: int | None,
    validation: Validation,
    field: str,
    source_id: str,
) -> None:
    if (
        not isinstance(values, list)
        or not values
        or any(not isinstance(item, int) or isinstance(item, bool) or item < 1 for item in values)
        or values != sorted(values)
    ):
        validation.error(
            "INVALID_LOCATOR_RANGE",
            "Locator values must be a non-empty ordered list of positive integers.",
            field=field,
            source_id=source_id,
        )
        return
    if upper_bound is not None and values[-1] > upper_bound:
        validation.error(
            "LOCATOR_OUT_OF_RANGE",
            "Locator exceeds the native source boundary.",
            field=field,
            source_id=source_id,
            maximum=upper_bound,
            actual=values[-1],
        )


def validate_locator(
    locator: Any,
    source_id: str,
    source_path: Path | None,
    validation: Validation,
) -> None:
    if not isinstance(locator, dict) or not locator:
        validation.error("INVALID_LOCATOR", "Evidence locator must be a non-empty object.", source_id=source_id)
        return
    suffix = source_path.suffix.lower() if source_path else ""
    for field, values in locator.items():
        if field == "lines":
            upper = None
            if source_path and source_path.exists():
                try:
                    upper = len(source_path.read_text(encoding="utf-8-sig").splitlines())
                except (OSError, UnicodeDecodeError):
                    pass
            validate_positive_range(values, upper, validation, field, source_id)
        elif field == "pages":
            if source_path and suffix != ".pdf":
                validation.error("LOCATOR_TYPE_MISMATCH", "Page locators require a PDF source.", source_id=source_id)
            upper = pdf_page_count(source_path) if source_path and suffix == ".pdf" else None
            validate_positive_range(values, upper, validation, field, source_id)
        elif field == "slides":
            if source_path and suffix != ".pptx":
                validation.error("LOCATOR_TYPE_MISMATCH", "Slide locators require a PPTX source.", source_id=source_id)
            upper = pptx_slide_count(source_path) if source_path and suffix == ".pptx" else None
            validate_positive_range(values, upper, validation, field, source_id)
        elif field == "paragraphs":
            if source_path and suffix != ".docx":
                validation.error("LOCATOR_TYPE_MISMATCH", "Paragraph locators require a DOCX source.", source_id=source_id)
            upper = docx_paragraph_count(source_path) if source_path and suffix == ".docx" else None
            validate_positive_range(values, upper, validation, field, source_id)
        elif field == "timestamps":
            if (
                not isinstance(values, list)
                or not values
                or any(not isinstance(item, str) or timestamp_seconds(item) is None for item in values)
            ):
                validation.error(
                    "INVALID_TIMESTAMPS",
                    "Timestamps must be a non-empty list in HH:MM:SS format.",
                    source_id=source_id,
                )
            elif [timestamp_seconds(item) for item in values] != sorted(
                timestamp_seconds(item) for item in values
            ):
                validation.error("UNORDERED_TIMESTAMPS", "Timestamps must be ordered.", source_id=source_id)
            elif source_path and suffix == ".srt" and source_path.exists():
                try:
                    source_text = source_path.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError):
                    source_text = ""
                native_times = [
                    timestamp_seconds(match.group(0).replace(",", "."))
                    for match in re.finditer(r"\d{2,}:[0-5]\d:[0-5]\d(?:[,.]\d{1,3})?", source_text)
                ]
                native_times = [value for value in native_times if value is not None]
                locator_times = [timestamp_seconds(item) for item in values]
                if native_times and locator_times[-1] > max(native_times):
                    validation.error(
                        "TIMESTAMP_OUT_OF_RANGE",
                        "Timestamp exceeds the native transcript range.",
                        source_id=source_id,
                    )
        elif values in (None, "", []):
            validation.error(
                "EMPTY_NATIVE_LOCATOR",
                "Native locator values must not be empty.",
                field=field,
                source_id=source_id,
            )


def validate_evidence(
    evidence: Any,
    source_lookup: dict[str, Path | None],
    validation: Validation,
    context: str,
) -> None:
    if not isinstance(evidence, list):
        validation.error("INVALID_EVIDENCE", "Evidence must be an array.", context=context)
        return
    for position, item in enumerate(evidence):
        if not isinstance(item, dict):
            validation.error("INVALID_EVIDENCE_ITEM", "Evidence item must be an object.", context=context, position=position)
            continue
        source_id = item.get("source_id")
        if not isinstance(source_id, str) or source_id not in source_lookup:
            validation.error("UNKNOWN_SOURCE_ID", "Evidence references an unknown source ID.", context=context, source_id=source_id)
            continue
        validate_locator(item.get("locator"), source_id, source_lookup[source_id], validation)


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def compile_naming_pattern(
    pattern: Any,
    validation: Validation,
    field: str,
) -> re.Pattern[str] | None:
    if not isinstance(pattern, str) or not pattern:
        validation.error("INVALID_NAMING_PATTERN", "Naming pattern must be a non-empty regular expression.", field=field)
        return None
    try:
        return re.compile(pattern)
    except re.error as exc:
        validation.error(
            "INVALID_NAMING_REGEX",
            "Naming pattern is not a valid regular expression.",
            field=field,
            detail=str(exc),
        )
        return None


def validate_configured_name(
    path: Path,
    root: Path | None,
    pattern: re.Pattern[str] | None,
    validation: Validation,
    field: str,
    use_parent: bool = False,
) -> None:
    if root is None or pattern is None:
        return
    target = path.parent if use_parent else path
    if use_parent and target == root:
        validation.error(
            "MISSING_SOURCE_DIRECTORY",
            "Source files must be inside a configured terminal source directory.",
            field=field,
            path=str(path),
            root=str(root),
        )
        return
    try:
        relative = target.relative_to(root).as_posix()
    except ValueError:
        validation.error(
            "PATH_OUTSIDE_CONFIGURED_ROOT",
            "Path is outside its configured root.",
            field=field,
            path=str(path),
            root=str(root),
        )
        return
    matches = pattern.fullmatch(relative) if use_parent else pattern.search(relative)
    if not matches:
        validation.error(
            "NAMING_PATTERN_MISMATCH",
            (
                "Path does not fully match the configured naming pattern."
                if use_parent
                else "Path does not match the configured naming pattern."
            ),
            field=field,
            value=relative,
            pattern=pattern.pattern,
        )


def validate_settings_v2(
    settings_data: dict[str, Any],
    repo_root: Path,
    subject_root: Path,
    manifest_subject: Any,
    validation: Validation,
) -> dict[str, Any]:
    resolved: dict[str, Any] = {
        "paths": {},
        "patterns": {},
        "material_action": None,
    }
    require_fields(
        settings_data,
        (
            "schema_version",
            "skill",
            "subject_root",
            "paths",
            "naming",
            "material_handling",
            "cleanup",
        ),
        validation,
        "settings",
    )
    if settings_data.get("schema_version") != 2:
        validation.error("INVALID_SETTINGS_SCHEMA", "Settings schema_version must be 2.")
    if settings_data.get("skill") != "generate-note-from-sources":
        validation.error("INVALID_SETTINGS_SKILL", "Settings skill is invalid.")
    if settings_data.get("subject_root") != manifest_subject:
        validation.error("SETTINGS_SUBJECT_MISMATCH", "Settings subject_root must equal the manifest subject.")

    paths = settings_data.get("paths")
    if not isinstance(paths, dict):
        validation.error("INVALID_SETTINGS_PATHS", "Settings paths must be an object.")
    else:
        require_fields(
            paths,
            ("sources_root", "notes_root", "run_root", "style_file", "template_note"),
            validation,
            "settings.paths",
        )
        for field in ("sources_root", "notes_root", "run_root", "style_file"):
            resolved["paths"][field] = resolve_repo_path(
                repo_root,
                subject_root,
                paths.get(field),
                validation,
                f"settings.paths.{field}",
            )
        template_note = paths.get("template_note")
        if template_note is not None:
            template_path = resolve_repo_path(
                repo_root,
                subject_root,
                template_note,
                validation,
                "settings.paths.template_note",
            )
            if template_path and not template_path.is_file():
                validation.error("MISSING_TEMPLATE_NOTE", "Configured template note does not exist.", path=str(template_path))

    naming = settings_data.get("naming")
    if not isinstance(naming, dict):
        validation.error("INVALID_SETTINGS_NAMING", "Settings naming must be an object.")
    else:
        require_fields(
            naming,
            ("source_directory_pattern", "raw_note_pattern", "refined_note_pattern"),
            validation,
            "settings.naming",
        )
        for field in (
            "source_directory_pattern",
            "raw_note_pattern",
            "refined_note_pattern",
        ):
            resolved["patterns"][field] = compile_naming_pattern(
                naming.get(field),
                validation,
                f"settings.naming.{field}",
            )

    material = settings_data.get("material_handling")
    if not isinstance(material, dict):
        validation.error("INVALID_MATERIAL_HANDLING", "material_handling must be an object.")
    else:
        require_fields(
            material,
            ("action", "preserve_filenames", "collision_policy"),
            validation,
            "settings.material_handling",
        )
        if material.get("action") not in {"move", "copy", "keep_in_place"}:
            validation.error("INVALID_MATERIAL_ACTION", "Unsupported material handling action.")
        else:
            resolved["material_action"] = material.get("action")
        if material.get("preserve_filenames") is not True:
            validation.error("INVALID_FILENAME_POLICY", "preserve_filenames must be true.")
        if material.get("collision_policy") != "block":
            validation.error("INVALID_COLLISION_POLICY", "collision_policy must be block.")

    cleanup = settings_data.get("cleanup")
    if not isinstance(cleanup, dict):
        validation.error("INVALID_CLEANUP", "cleanup must be an object.")
    else:
        require_fields(
            cleanup,
            ("delete_generated_intermediates_after_success",),
            validation,
            "settings.cleanup",
        )
        if not isinstance(cleanup.get("delete_generated_intermediates_after_success"), bool):
            validation.error("INVALID_CLEANUP_VALUE", "Cleanup value must be boolean.")
    return resolved


def validate_run(repo_root: Path, run_dir: Path, finalize: bool) -> int:
    validation = Validation()
    try:
        run_dir.relative_to(repo_root)
    except ValueError:
        print(
            json.dumps(
                {
                    "result": "failed",
                    "errors": [
                        {
                            "code": "RUN_DIR_OUTSIDE_REPOSITORY",
                            "message": "Run directory must be inside the repository.",
                            "path": str(run_dir),
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2

    manifest_path = run_dir / "run-manifest.json"
    index_path = run_dir / "source-index.json"
    report_path = run_dir / "validation-report-schema-v2.json"
    manifest = read_json(manifest_path, validation, "INVALID_MANIFEST")
    source_index = read_json(index_path, validation, "INVALID_SOURCE_INDEX")

    run_id = run_dir.name
    subject_root = repo_root
    source_lookup: dict[str, Path | None] = {}
    settings_rules: dict[str, Any] = {
        "paths": {},
        "patterns": {},
        "material_action": None,
    }

    if manifest is not None:
        require_fields(
            manifest,
            (
                "schema_version",
                "skill",
                "run_id",
                "subject",
                "entry_id",
                "status",
                "started_at",
                "completed_at",
                "settings",
                "sources",
                "outputs",
                "failure",
            ),
            validation,
            "run-manifest.json",
        )
        if manifest.get("schema_version") != 2:
            validation.error("INVALID_MANIFEST_SCHEMA", "run-manifest.json schema_version must be 2.")
        run_id = manifest.get("run_id", run_id)
        if manifest.get("skill") != "generate-note-from-sources":
            validation.error("INVALID_SKILL", "Manifest skill is not generate-note-from-sources.")
        if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
            validation.error("INVALID_RUN_ID", "Run ID does not match schema v2 format.", run_id=run_id)
        if run_dir.name != run_id:
            validation.error("RUN_DIR_ID_MISMATCH", "Run directory basename must equal run_id.", run_id=run_id)
        subject = manifest.get("subject")
        if isinstance(subject, str) and subject:
            subject_root = (repo_root / subject).resolve()
            try:
                subject_root.relative_to(repo_root)
            except ValueError:
                validation.error("INVALID_SUBJECT", "Subject root resolves outside the repository.", subject=subject)
                subject_root = repo_root
        else:
            validation.error("INVALID_SUBJECT", "Manifest subject must be a non-empty repository-relative path.")
        try:
            run_dir.relative_to(subject_root)
        except ValueError:
            validation.error("RUN_DIR_OUTSIDE_SUBJECT", "Run directory must be inside the subject root.", path=str(run_dir))

        settings = manifest.get("settings")
        if isinstance(settings, dict):
            settings_path = resolve_repo_path(
                repo_root, subject_root, settings.get("path"), validation, "settings.path"
            )
            expected_settings_hash = settings.get("sha256")
            if not isinstance(expected_settings_hash, str) or not SHA256_RE.fullmatch(expected_settings_hash):
                validation.error("INVALID_SETTINGS_HASH", "Settings SHA-256 must be 64 lowercase hexadecimal characters.")
            elif settings_path and settings_path.exists():
                actual = sha256_file(settings_path)
                if actual != expected_settings_hash:
                    validation.error("SETTINGS_HASH_MISMATCH", "Settings SHA-256 does not match.", expected=expected_settings_hash, actual=actual)
                settings_data = read_json(settings_path, validation, "INVALID_SETTINGS_JSON")
                if settings_data is not None:
                    settings_rules = validate_settings_v2(
                        settings_data,
                        repo_root,
                        subject_root,
                        subject,
                        validation,
                    )
            elif settings_path:
                validation.error("MISSING_SETTINGS", "Settings file does not exist.", path=str(settings_path))
        else:
            validation.error("INVALID_SETTINGS", "Manifest settings must be an object.")

        sources = manifest.get("sources")
        if not isinstance(sources, list) or not sources:
            validation.error("INVALID_SOURCES", "Manifest sources must be a non-empty array.")
        else:
            for position, source in enumerate(sources):
                if not isinstance(source, dict):
                    validation.error("INVALID_SOURCE", "Source must be an object.", position=position)
                    continue
                require_fields(
                    source,
                    ("id", "path", "sha256", "role", "inspection_status", "inspection_reason"),
                    validation,
                    f"manifest.sources[{position}]",
                )
                source_id = source.get("id")
                if not isinstance(source_id, str) or not source_id or source_id in source_lookup:
                    validation.error("INVALID_SOURCE_ID", "Source ID must be non-empty and unique.", source_id=source_id)
                    continue
                source_path = resolve_repo_path(
                    repo_root, subject_root, source.get("path"), validation, f"sources[{position}].path"
                )
                source_lookup[source_id] = source_path
                if source_path and settings_rules.get("material_action") != "keep_in_place":
                    validate_configured_name(
                        source_path,
                        settings_rules.get("paths", {}).get("sources_root"),
                        settings_rules.get("patterns", {}).get("source_directory_pattern"),
                        validation,
                        f"sources[{position}].path",
                        use_parent=True,
                    )
                expected_hash = source.get("sha256")
                if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(expected_hash):
                    validation.error("INVALID_SOURCE_HASH", "Source SHA-256 must be 64 lowercase hexadecimal characters.", source_id=source_id)
                elif source_path and source_path.exists():
                    actual = sha256_file(source_path)
                    if actual != expected_hash:
                        validation.error("SOURCE_HASH_MISMATCH", "Source SHA-256 does not match.", source_id=source_id, expected=expected_hash, actual=actual)
                elif source_path:
                    validation.error("MISSING_SOURCE", "Source file does not exist.", source_id=source_id, path=str(source_path))
                status = source.get("inspection_status")
                reason = source.get("inspection_reason")
                if status not in {"inspected", "unreadable", "blocked"}:
                    validation.error("INVALID_INSPECTION_STATUS", "Invalid source inspection status.", source_id=source_id)
                elif status == "inspected" and reason is not None:
                    validation.error("INVALID_INSPECTION_REASON", "Inspected source must have a null reason.", source_id=source_id)
                elif status != "inspected" and (not isinstance(reason, str) or not reason.strip()):
                    validation.error("MISSING_INSPECTION_REASON", "Non-inspected source requires a reason.", source_id=source_id)

    if source_index is not None:
        require_fields(
            source_index,
            ("schema_version", "skill", "run_id", "entry_id", "raw_note", "refined_note", "sources", "mappings"),
            validation,
            "source-index.json",
        )
        if source_index.get("schema_version") != 2:
            validation.error("INVALID_INDEX_SCHEMA", "source-index.json schema_version must be 2.")
        if source_index.get("skill") != "generate-note-from-sources":
            validation.error("INVALID_INDEX_SKILL", "Source index skill is invalid.")
        if manifest is not None:
            for field in ("run_id", "entry_id"):
                if source_index.get(field) != manifest.get(field):
                    validation.error("INDEX_MANIFEST_MISMATCH", "Source index and manifest disagree.", field=field)
            outputs = manifest.get("outputs")
            if isinstance(outputs, dict):
                if source_index.get("raw_note") != outputs.get("raw_note"):
                    validation.error("RAW_OUTPUT_MISMATCH", "Source index raw_note differs from manifest output.")
                if source_index.get("refined_note") != outputs.get("refined_note"):
                    validation.error("REFINED_OUTPUT_MISMATCH", "Source index refined_note differs from manifest output.")
            else:
                validation.error("INVALID_OUTPUTS", "Manifest outputs must be an object.")

        raw_path = resolve_repo_path(
            repo_root, subject_root, source_index.get("raw_note"), validation, "raw_note"
        )
        refined_path = resolve_repo_path(
            repo_root, subject_root, source_index.get("refined_note"), validation, "refined_note"
        )
        if raw_path:
            validate_configured_name(
                raw_path,
                settings_rules.get("paths", {}).get("notes_root"),
                settings_rules.get("patterns", {}).get("raw_note_pattern"),
                validation,
                "raw_note",
            )
        if refined_path:
            validate_configured_name(
                refined_path,
                settings_rules.get("paths", {}).get("notes_root"),
                settings_rules.get("patterns", {}).get("refined_note_pattern"),
                validation,
                "refined_note",
            )
        if raw_path and refined_path and raw_path == refined_path:
            validation.error("OUTPUT_PATH_COLLISION", "Raw and refined notes must have distinct paths.")

        index_sources = source_index.get("sources")
        if not isinstance(index_sources, list):
            validation.error("INVALID_INDEX_SOURCES", "Source index sources must be an array.")
        elif manifest is not None and index_sources != manifest.get("sources"):
            validation.error("SOURCE_SET_MISMATCH", "Manifest and source index source records must match exactly.")

        mappings = source_index.get("mappings")
        if not isinstance(mappings, list) or len(mappings) != 1:
            validation.error("INVALID_MAPPING_COUNT", "A single generated raw note requires exactly one file-level mapping.")
        else:
            mapping = mappings[0]
            if not isinstance(mapping, dict):
                validation.error("INVALID_MAPPING", "Mapping must be an object.")
            else:
                note_entity = mapping.get("note_entity")
                if not isinstance(note_entity, dict):
                    validation.error("INVALID_NOTE_ENTITY", "Mapping note_entity must be an object.")
                else:
                    require_fields(note_entity, ("path", "head", "hash16"), validation, "note_entity")
                    if note_entity.get("path") != source_index.get("raw_note"):
                        validation.error("NOTE_ENTITY_PATH_MISMATCH", "Note entity path must equal raw_note.")
                    head = note_entity.get("head")
                    hash16 = note_entity.get("hash16")
                    if not isinstance(head, str) or not head.strip():
                        validation.error("INVALID_NOTE_HEAD", "Note entity head must be non-empty.")
                    if not isinstance(hash16, str) or not HASH16_RE.fullmatch(hash16):
                        validation.error("INVALID_NOTE_HASH16", "Note entity hash16 must contain 16 lowercase hexadecimal characters.")
                    if raw_path:
                        expected_head = raw_path.name.removesuffix("_generated.md")
                        if head != expected_head and not (isinstance(head, str) and ISO_TIMESTAMP_RE.fullmatch(head)):
                            validation.error("NOTE_HEAD_MISMATCH", "Note entity head does not match the raw-note basename.", expected=expected_head, actual=head)
                        if not raw_path.exists():
                            validation.error("MISSING_RAW_NOTE", "Raw note does not exist.", path=str(raw_path))
                        else:
                            actual_hash16 = sha256_file(raw_path)[:16]
                            if hash16 != actual_hash16:
                                validation.error("NOTE_HASH_MISMATCH", "Note entity hash16 does not match the raw-note bytes.", expected=hash16, actual=actual_hash16)
                            try:
                                raw_text = raw_path.read_text(encoding="utf-8")
                            except (OSError, UnicodeDecodeError) as exc:
                                validation.error("INVALID_RAW_NOTE_ENCODING", "Raw note must be readable UTF-8.", detail=str(exc))
                            else:
                                if not raw_text.strip():
                                    validation.error("EMPTY_RAW_NOTE", "Raw note must not be empty.")
                                if not re.search(r"(?m)^status:\s*raw\s*$", raw_text):
                                    validation.error("RAW_STATUS_MISSING", "Raw note must contain frontmatter status: raw.")

                status = mapping.get("status")
                evidence = mapping.get("evidence")
                source_gap = mapping.get("source_gap")
                validate_evidence(evidence, source_lookup, validation, "mappings[0].evidence")
                evidence_nonempty = isinstance(evidence, list) and bool(evidence)
                gap_nonempty = isinstance(source_gap, str) and bool(source_gap.strip())
                if status == "mapped":
                    if not evidence_nonempty or source_gap is not None:
                        validation.error("INVALID_MAPPED_STATE", "Mapped requires evidence and source_gap: null.")
                elif status == "partial":
                    if not evidence_nonempty or not gap_nonempty:
                        validation.error("INVALID_PARTIAL_STATE", "Partial requires evidence and a non-empty source_gap.")
                elif status == "source_gap":
                    if evidence_nonempty or not gap_nonempty:
                        validation.error("INVALID_SOURCE_GAP_STATE", "source_gap requires empty evidence and a non-empty source_gap.")
                    validation.error("NO_MAPPED_EVIDENCE", "A run without mapped evidence cannot complete.")
                else:
                    validation.error("INVALID_MAPPING_STATUS", "Mapping status must be mapped, partial, or source_gap.")

        checks = source_index.get("checks")
        if checks is not None:
            if not isinstance(checks, list):
                validation.error("INVALID_CHECKS", "Optional checks must be an array.")
            else:
                for position, check in enumerate(checks):
                    if not isinstance(check, dict):
                        validation.error("INVALID_CHECK", "Check must be an object.", position=position)
                        continue
                    if "evidence" in check:
                        validate_evidence(
                            check.get("evidence"),
                            source_lookup,
                            validation,
                            f"checks[{position}].evidence",
                        )

    report = {
        "schema_version": 2,
        "validator": Path(__file__).name,
        "validator_sha256": sha256_file(Path(__file__)),
        "run_id": run_id,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "result": "failed" if validation.errors else "passed",
        "errors": validation.errors,
        "warnings": validation.warnings,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(report_path, report)

    if validation.errors:
        return 1

    if finalize and manifest is not None and manifest.get("status") != "completed":
        manifest["status"] = "completed"
        manifest["completed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        manifest["failure"] = None
        try:
            atomic_write_json(manifest_path, manifest)
        except OSError as exc:
            validation.error("FINALIZE_WRITE_FAILED", "Could not atomically finalize the manifest.", detail=str(exc))
            report["result"] = "failed"
            report["errors"] = validation.errors
            atomic_write_json(report_path, report)
            return 1
    return 0


def main() -> int:
    args = parse_args()
    repo_root = Path(args.repo_root).resolve()
    run_dir_arg = Path(args.run_dir)
    run_dir = (
        run_dir_arg.resolve()
        if run_dir_arg.is_absolute()
        else (repo_root / run_dir_arg).resolve()
    )
    return validate_run(repo_root, run_dir, args.finalize)


if __name__ == "__main__":
    sys.exit(main())
