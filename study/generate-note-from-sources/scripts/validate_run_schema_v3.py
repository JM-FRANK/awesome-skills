from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from workflow_contract import (
    HASH16_RE,
    RUN_ID_RE,
    SHA256_RE,
    SKILL_NAME,
    SUPPORTED_LOCATORS,
    ContractError,
    Validation,
    atomic_write_json,
    compile_fullmatch_pattern,
    derive_note_paths,
    docx_paragraph_count,
    normalized_relative,
    parse_iso_timestamp,
    parse_media_timestamp,
    parse_raw_frontmatter,
    pdf_page_count,
    pptx_slide_count,
    read_json_object,
    require_fields,
    resolve_repo_path,
    sha256_file,
    srt_max_time,
    text_line_count,
    validate_raw_suffix,
    validate_style_document,
)


REPORT_NAME = "validation-report-schema-v3.json"


class StructuredParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(
            json.dumps(
                {
                    "result": "usage_error",
                    "errors": [{"code": "CLI_USAGE_ERROR", "message": message}],
                }
            ),
            file=sys.stderr,
        )
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = StructuredParser(
        description="Validate generate-note-from-sources schema v3 run evidence."
    )
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--finalize", action="store_true")
    return parser


def add_contract(validation: Validation, function: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return function(*args, **kwargs)
    except ContractError as exc:
        validation.extend_error(exc)
        return None


def read_json_for_run(path: Path, validation: Validation, code: str) -> dict[str, Any] | None:
    return add_contract(validation, read_json_object, path, code)


def read_fixed_run_artifact(
    path: Path, run_dir: Path, validation: Validation, code: str
) -> dict[str, Any] | None:
    try:
        if path.is_symlink():
            validation.error(
                "RUN_ARTIFACT_SYMLINK",
                "Persistent run artifacts must be ordinary files, not symlinks.",
                path=str(path),
            )
            return None
        if path.resolve().parent != run_dir:
            validation.error(
                "RUN_ARTIFACT_OUTSIDE_RUN_DIR",
                "Persistent run artifact resolves outside the run directory.",
                path=str(path),
            )
            return None
    except (FileNotFoundError, PermissionError, OSError) as exc:
        validation.error(code, "Run artifact path could not be resolved.", path=str(path), detail=str(exc))
        return None
    return read_json_for_run(path, validation, code)


def validate_regular_file(path: Path | None, validation: Validation, code: str, field: str) -> None:
    if path is None:
        return
    try:
        exists = path.exists()
        regular = path.is_file()
    except OSError as exc:
        validation.error(code, "File type could not be checked.", field=field, path=str(path), detail=str(exc))
        return
    if not exists or not regular:
        validation.error(code, "Configured path must be an existing regular file.", field=field, path=str(path))


def validate_directory(path: Path | None, validation: Validation, code: str, field: str) -> None:
    if path is None:
        return
    try:
        exists = path.exists()
        directory = path.is_dir()
    except OSError as exc:
        validation.error(code, "Directory type could not be checked.", field=field, path=str(path), detail=str(exc))
        return
    if not exists or not directory:
        validation.error(code, "Configured path must be an existing directory.", field=field, path=str(path))


def validate_hash(value: Any, validation: Validation, field: str) -> str | None:
    if not isinstance(value, str) or SHA256_RE.fullmatch(value) is None:
        validation.error(
            "INVALID_SHA256",
            "SHA-256 must contain 64 lowercase hexadecimal characters.",
            field=field,
            actual=value,
        )
        return None
    return value


def validate_state(
    manifest: dict[str, Any], validation: Validation, finalize: bool
) -> datetime | None:
    status = manifest.get("status")
    started = add_contract(validation, parse_iso_timestamp, manifest.get("started_at"), "started_at")
    completed_value = manifest.get("completed_at")
    failure = manifest.get("failure")
    if status not in {"in_progress", "completed", "failed", "abandoned"}:
        validation.error("INVALID_RUN_STATUS", "Run status is not supported.", actual=status)
        return started
    completed = None
    if status == "completed":
        if completed_value is None:
            validation.error("COMPLETED_AT_REQUIRED", "completed runs require completed_at.")
        else:
            completed = add_contract(validation, parse_iso_timestamp, completed_value, "completed_at")
        if failure is not None:
            validation.error("COMPLETED_FAILURE_NOT_NULL", "completed runs require failure: null.")
    else:
        if completed_value is not None:
            validation.error("COMPLETED_AT_NOT_NULL", "Non-completed runs require completed_at: null.", actual=completed_value)
        if status == "in_progress" and failure is not None:
            validation.error("IN_PROGRESS_FAILURE_NOT_NULL", "in_progress runs require failure: null.")
        if status in {"failed", "abandoned"}:
            failure_valid = (isinstance(failure, str) and bool(failure.strip())) or (isinstance(failure, dict) and bool(failure))
            if not failure_valid:
                validation.error("FAILURE_REQUIRED", "failed and abandoned runs require a non-empty failure.", actual=failure)
    if started is not None and completed is not None and completed < started:
        validation.error("COMPLETED_BEFORE_STARTED", "completed_at must not be earlier than started_at.")
    if finalize and status in {"failed", "abandoned"}:
        validation.error("FINALIZE_STATE_NOT_ALLOWED", "Only in_progress may transition to completed.", actual=status)
    return started


def validate_settings_v3(
    data: dict[str, Any],
    repo_root: Path,
    subject_root: Path,
    subject_value: str,
    validation: Validation,
    *,
    pending_regular_files: set[Path] | None = None,
) -> dict[str, Any]:
    resolved: dict[str, Any] = {"paths": {}, "patterns": {}, "material": {}, "block_level_enabled": None}
    require_fields(
        data,
        ("schema_version", "skill", "subject_root", "paths", "naming", "material_handling", "evidence_mapping", "cleanup"),
        validation,
        "settings",
    )
    if data.get("schema_version") != 3:
        validation.error("INVALID_SETTINGS_SCHEMA", "Settings schema_version must be 3.")
    if data.get("skill") != SKILL_NAME:
        validation.error("INVALID_SETTINGS_SKILL", "Settings skill is invalid.")
    if data.get("subject_root") != subject_value:
        validation.error("SETTINGS_SUBJECT_MISMATCH", "settings.subject_root must equal manifest.subject.")

    paths = data.get("paths")
    if not isinstance(paths, dict):
        validation.error("INVALID_SETTINGS_PATHS", "settings.paths must be an object.")
    else:
        require_fields(paths, ("sources_root", "notes_root", "run_root", "style_file", "template_note"), validation, "settings.paths")
        for field in ("sources_root", "notes_root", "run_root", "style_file"):
            resolved["paths"][field] = add_contract(
                validation,
                resolve_repo_path,
                repo_root,
                subject_root,
                paths.get(field),
                f"settings.paths.{field}",
            )
        template = paths.get("template_note")
        if template is not None:
            resolved["paths"]["template_note"] = add_contract(
                validation, resolve_repo_path, repo_root, subject_root, template, "settings.paths.template_note"
            )
        else:
            resolved["paths"]["template_note"] = None
        expected_style = f"{subject_value}/.note-style.json"
        if paths.get("style_file") != expected_style:
            validation.error("NON_CANONICAL_STYLE_PATH", "style_file must be the canonical subject-local .note-style.json path.", expected=expected_style, actual=paths.get("style_file"))
        validate_directory(resolved["paths"].get("sources_root"), validation, "INVALID_SOURCES_ROOT", "settings.paths.sources_root")
        validate_directory(resolved["paths"].get("notes_root"), validation, "INVALID_NOTES_ROOT", "settings.paths.notes_root")
        validate_directory(resolved["paths"].get("run_root"), validation, "INVALID_RUN_ROOT", "settings.paths.run_root")
        pending_regular_files = pending_regular_files or set()
        style_file = resolved["paths"].get("style_file")
        if style_file not in pending_regular_files:
            validate_regular_file(style_file, validation, "INVALID_STYLE_FILE", "settings.paths.style_file")
        if template is not None:
            validate_regular_file(resolved["paths"].get("template_note"), validation, "INVALID_TEMPLATE_NOTE", "settings.paths.template_note")

    naming = data.get("naming")
    if not isinstance(naming, dict):
        validation.error("INVALID_SETTINGS_NAMING", "settings.naming must be an object.")
    else:
        require_fields(naming, ("source_directory_pattern", "note_name_pattern", "raw_note_suffix"), validation, "settings.naming")
        resolved["patterns"]["source_directory_pattern"] = add_contract(validation, compile_fullmatch_pattern, naming.get("source_directory_pattern"), "settings.naming.source_directory_pattern")
        resolved["patterns"]["note_name_pattern"] = add_contract(validation, compile_fullmatch_pattern, naming.get("note_name_pattern"), "settings.naming.note_name_pattern")
        resolved["raw_note_suffix"] = add_contract(validation, validate_raw_suffix, naming.get("raw_note_suffix"))

    material = data.get("material_handling")
    if not isinstance(material, dict):
        validation.error("INVALID_MATERIAL_HANDLING", "material_handling must be an object.")
    else:
        require_fields(material, ("action", "preserve_filenames", "collision_policy"), validation, "settings.material_handling")
        if material.get("action") not in {"move", "copy", "keep_in_place"}:
            validation.error("INVALID_MATERIAL_ACTION", "Unsupported material handling action.")
        if material.get("preserve_filenames") is not True:
            validation.error("INVALID_FILENAME_POLICY", "preserve_filenames must be true.")
        if material.get("collision_policy") != "block":
            validation.error("INVALID_COLLISION_POLICY", "collision_policy must be block.")
        resolved["material"] = material

    mapping = data.get("evidence_mapping")
    if not isinstance(mapping, dict):
        validation.error("INVALID_EVIDENCE_MAPPING_SETTINGS", "evidence_mapping must be an object.")
    else:
        require_fields(mapping, ("block_level_enabled",), validation, "settings.evidence_mapping")
        if not isinstance(mapping.get("block_level_enabled"), bool):
            validation.error("INVALID_BLOCK_MAPPING_SWITCH", "block_level_enabled must be boolean.")
        else:
            resolved["block_level_enabled"] = mapping["block_level_enabled"]

    cleanup = data.get("cleanup")
    if not isinstance(cleanup, dict):
        validation.error("INVALID_CLEANUP", "cleanup must be an object.")
    else:
        require_fields(cleanup, ("delete_generated_intermediates_after_success",), validation, "settings.cleanup")
        if not isinstance(cleanup.get("delete_generated_intermediates_after_success"), bool):
            validation.error("INVALID_CLEANUP_VALUE", "Cleanup value must be boolean.")
    return resolved


def validate_source_records(
    sources: Any,
    repo_root: Path,
    subject_root: Path,
    settings_rules: dict[str, Any],
    validation: Validation,
) -> tuple[dict[str, Path], dict[str, dict[str, Any]]]:
    paths: dict[str, Path] = {}
    records: dict[str, dict[str, Any]] = {}
    if not isinstance(sources, list) or not sources:
        validation.error("INVALID_SOURCES", "sources must be a non-empty array.")
        return paths, records
    for position, source in enumerate(sources):
        context = f"sources[{position}]"
        if not isinstance(source, dict):
            validation.error("INVALID_SOURCE", "Source must be an object.", field=context)
            continue
        require_fields(source, ("id", "path", "sha256", "role", "inspection_status", "inspection_reason"), validation, context)
        source_id = source.get("id")
        if not isinstance(source_id, str) or not source_id or source_id in records:
            validation.error("INVALID_SOURCE_ID", "Source ID must be non-empty and unique.", source_id=source_id)
            continue
        records[source_id] = source
        source_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, source.get("path"), f"{context}.path")
        if source_path is not None:
            paths[source_id] = source_path
            validate_regular_file(source_path, validation, "INVALID_SOURCE_FILE", f"{context}.path")
            expected = validate_hash(source.get("sha256"), validation, f"{context}.sha256")
            if expected and source_path.is_file():
                actual = add_contract(validation, sha256_file, source_path, "SOURCE_HASH_FAILED")
                if actual is not None and actual != expected:
                    validation.error("SOURCE_HASH_MISMATCH", "Source SHA-256 does not match.", source_id=source_id, expected=expected, actual=actual)
            sources_root = settings_rules.get("paths", {}).get("sources_root")
            action = settings_rules.get("material", {}).get("action")
            pattern = settings_rules.get("patterns", {}).get("source_directory_pattern")
            if action != "keep_in_place" and sources_root is not None and pattern is not None:
                try:
                    destination = source_path.parent.relative_to(sources_root).as_posix()
                except ValueError:
                    validation.error("SOURCE_OUTSIDE_SOURCES_ROOT", "Managed source is outside sources_root.", source_id=source_id)
                else:
                    if destination == "." or pattern.fullmatch(destination) is None:
                        validation.error("SOURCE_DIRECTORY_PATTERN_MISMATCH", "Source terminal directory must fully match source_directory_pattern.", source_id=source_id, actual=destination, expected=pattern.pattern)
        else:
            validate_hash(source.get("sha256"), validation, f"{context}.sha256")
        status, reason = source.get("inspection_status"), source.get("inspection_reason")
        if status not in {"inspected", "unreadable", "blocked"}:
            validation.error("INVALID_INSPECTION_STATUS", "Invalid source inspection status.", source_id=source_id)
        elif status == "inspected" and reason is not None:
            validation.error("INVALID_INSPECTION_REASON", "Inspected source requires inspection_reason: null.", source_id=source_id)
        elif status != "inspected" and (not isinstance(reason, str) or not reason.strip()):
            validation.error("MISSING_INSPECTION_REASON", "Non-inspected source requires a reason.", source_id=source_id)
    return paths, records


def validate_positive_range(
    locator: dict[str, Any], validation: Validation, source_id: str, block_id: str | None
) -> tuple[int, int] | None:
    start, end = locator.get("start"), locator.get("end")
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in (start, end)):
        validation.error("INVALID_LOCATOR_RANGE", "Range start/end must be positive integers.", source_id=source_id, block_id=block_id)
        return None
    if start > end:
        validation.error("REVERSED_LOCATOR_RANGE", "Range start must not exceed end.", source_id=source_id, block_id=block_id, actual=[start, end])
        return None
    return start, end


def validate_locator(
    locator: Any,
    source_id: str,
    source_path: Path | None,
    validation: Validation,
    block_id: str | None = None,
) -> None:
    if not isinstance(locator, dict):
        validation.error("INVALID_LOCATOR", "Locator must be an object.", source_id=source_id, block_id=block_id)
        return
    kind = locator.get("kind")
    if kind not in SUPPORTED_LOCATORS:
        validation.error("UNKNOWN_LOCATOR_KIND", "Locator kind is not supported.", source_id=source_id, block_id=block_id, actual=kind)
        return
    suffix = source_path.suffix.lower() if source_path else ""
    type_requirements = {
        "page_range": {".pdf"},
        "page_region": {".pdf"},
        "slide_range": {".pptx"},
        "paragraph_range": {".docx"},
        "time_range": {".srt", ".vtt"},
    }
    if source_path and kind == "line_range" and suffix in {".pdf", ".pptx", ".docx"}:
        validation.error("LOCATOR_TYPE_MISMATCH", "Line locators cannot identify native positions in this binary source type.", source_id=source_id, block_id=block_id, path=str(source_path), actual=kind)
    if source_path and kind in type_requirements and suffix not in type_requirements[kind]:
        validation.error("LOCATOR_TYPE_MISMATCH", "Locator kind is incompatible with the source type.", source_id=source_id, block_id=block_id, path=str(source_path), actual=kind)
    if kind == "native_id":
        if not isinstance(locator.get("value"), str) or not locator["value"].strip():
            validation.error("INVALID_NATIVE_ID", "native_id requires a non-empty value.", source_id=source_id, block_id=block_id)
        return
    if kind == "time_range":
        start = add_contract(validation, parse_media_timestamp, locator.get("start"), "locator.start")
        end = add_contract(validation, parse_media_timestamp, locator.get("end"), "locator.end")
        if start is not None and end is not None:
            if start > end:
                validation.error("REVERSED_TIME_RANGE", "Time range start must not exceed end.", source_id=source_id, block_id=block_id)
            elif source_path and suffix == ".srt":
                maximum = srt_max_time(source_path)
                if maximum is not None and end > maximum:
                    validation.error("LOCATOR_OUT_OF_RANGE", "Time range exceeds the SRT native boundary.", source_id=source_id, block_id=block_id, maximum=maximum, actual=end)
        return
    if kind == "page_region":
        page = locator.get("page")
        region = locator.get("region")
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            validation.error("INVALID_PAGE_REGION", "page_region.page must be a positive integer.", source_id=source_id, block_id=block_id)
        if not isinstance(region, list) or len(region) != 4 or any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in region):
            validation.error("INVALID_PAGE_REGION", "page_region.region must contain four numbers.", source_id=source_id, block_id=block_id)
        return
    bounds = validate_positive_range(locator, validation, source_id, block_id)
    if bounds is None or source_path is None:
        return
    _, end = bounds
    upper: int | None = None
    if kind == "line_range":
        upper = text_line_count(source_path)
    elif kind == "page_range":
        upper = pdf_page_count(source_path)
        if upper is None:
            validation.warning("PDF_PAGE_BOUNDARY_UNAVAILABLE", "PDF page count could not be determined reliably; upper-bound validation was skipped.", source_id=source_id, block_id=block_id, path=str(source_path))
    elif kind == "slide_range":
        upper = pptx_slide_count(source_path)
    elif kind == "paragraph_range":
        upper = docx_paragraph_count(source_path)
    if upper is not None and end > upper:
        validation.error("LOCATOR_OUT_OF_RANGE", "Locator exceeds the reliable native boundary.", source_id=source_id, block_id=block_id, maximum=upper, actual=end)


def validate_evidence(
    evidence: Any,
    source_paths: dict[str, Path],
    validation: Validation,
    context: str,
    block_id: str | None = None,
) -> bool:
    if not isinstance(evidence, list):
        validation.error("INVALID_EVIDENCE", "Evidence must be an array.", field=context, block_id=block_id)
        return False
    for position, item in enumerate(evidence):
        if not isinstance(item, dict):
            validation.error("INVALID_EVIDENCE_ITEM", "Evidence item must be an object.", field=f"{context}[{position}]", block_id=block_id)
            continue
        source_id = item.get("source_id")
        if not isinstance(source_id, str) or source_id not in source_paths:
            validation.error("UNKNOWN_SOURCE_ID", "Evidence references an unknown source ID.", source_id=source_id, block_id=block_id)
            continue
        locators = item.get("locators")
        if not isinstance(locators, list) or not locators:
            validation.error("INVALID_LOCATORS", "locators must be a non-empty array.", source_id=source_id, block_id=block_id)
            continue
        for locator in locators:
            validate_locator(locator, source_id, source_paths.get(source_id), validation, block_id)
    return bool(evidence)


def validate_mapping_state(
    mapping: dict[str, Any],
    source_paths: dict[str, Path],
    validation: Validation,
    context: str,
    block_id: str | None = None,
) -> bool:
    evidence = mapping.get("evidence")
    has_evidence = validate_evidence(evidence, source_paths, validation, f"{context}.evidence", block_id)
    gap = mapping.get("source_gap")
    has_gap = isinstance(gap, str) and bool(gap.strip())
    status = mapping.get("status")
    if status == "mapped":
        if not has_evidence or gap is not None:
            validation.error("INVALID_MAPPED_STATE", "mapped requires evidence and source_gap: null.", field=context, block_id=block_id)
    elif status == "partial":
        if not has_evidence or not has_gap:
            validation.error("INVALID_PARTIAL_STATE", "partial requires evidence and a non-empty source_gap.", field=context, block_id=block_id)
    elif status == "source_gap":
        if has_evidence or not has_gap:
            validation.error("INVALID_SOURCE_GAP_STATE", "source_gap requires empty evidence and a non-empty source_gap.", field=context, block_id=block_id)
    else:
        validation.error("INVALID_MAPPING_STATUS", "Mapping status must be mapped, partial, or source_gap.", field=context, block_id=block_id)
    return has_evidence and status in {"mapped", "partial"}


def validate_source_index(
    index: dict[str, Any],
    manifest: dict[str, Any],
    source_paths: dict[str, Path],
    raw_path: Path | None,
    raw_line_count: int | None,
    block_enabled: bool | None,
    validation: Validation,
) -> None:
    require_fields(index, ("schema_version", "skill", "run_id", "entry_id", "raw_note", "refined_note", "sources", "mappings"), validation, "source-index.json")
    if index.get("schema_version") != 3:
        validation.error("INVALID_INDEX_SCHEMA", "source-index schema_version must be 3.")
    if index.get("skill") != SKILL_NAME:
        validation.error("INVALID_INDEX_SKILL", "source-index skill is invalid.")
    for field in ("run_id", "entry_id"):
        if index.get(field) != manifest.get(field):
            validation.error("INDEX_MANIFEST_MISMATCH", "Source index and manifest disagree.", field=field)
    outputs = manifest.get("outputs") if isinstance(manifest.get("outputs"), dict) else {}
    for field in ("raw_note", "refined_note"):
        if index.get(field) != outputs.get(field):
            validation.error("INDEX_OUTPUT_MISMATCH", "Source index and manifest output disagree.", field=field)
    if index.get("sources") != manifest.get("sources"):
        validation.error("SOURCE_SET_MISMATCH", "Manifest and source-index sources must match exactly.")
    mappings = index.get("mappings")
    file_has_evidence = False
    if not isinstance(mappings, list) or len(mappings) != 1:
        validation.error("INVALID_MAPPING_COUNT", "Exactly one file-level mapping is required.")
    elif not isinstance(mappings[0], dict):
        validation.error("INVALID_MAPPING", "File-level mapping must be an object.")
    else:
        mapping = mappings[0]
        entity = mapping.get("note_entity")
        if not isinstance(entity, dict):
            validation.error("INVALID_NOTE_ENTITY", "note_entity must be an object.")
        else:
            require_fields(entity, ("path", "head", "hash16"), validation, "note_entity")
            if entity.get("path") != outputs.get("raw_note"):
                validation.error("NOTE_ENTITY_PATH_MISMATCH", "note_entity.path must equal outputs.raw_note.")
            if entity.get("head") != outputs.get("note_name"):
                validation.error("NOTE_HEAD_MISMATCH", "note_entity.head must equal outputs.note_name.", expected=outputs.get("note_name"), actual=entity.get("head"))
            hash16 = entity.get("hash16")
            if not isinstance(hash16, str) or HASH16_RE.fullmatch(hash16) is None:
                validation.error("INVALID_NOTE_HASH16", "note_entity.hash16 must contain 16 lowercase hexadecimal characters.")
            elif raw_path is not None and raw_path.is_file():
                actual = add_contract(validation, sha256_file, raw_path, "RAW_NOTE_HASH_FAILED")
                if actual is not None and hash16 != actual[:16]:
                    validation.error("NOTE_HASH_MISMATCH", "note_entity.hash16 does not match raw note bytes.", expected=hash16, actual=actual[:16])
        file_has_evidence = validate_mapping_state(mapping, source_paths, validation, "mappings[0]")
        if not file_has_evidence:
            validation.error("NO_FILE_LEVEL_EVIDENCE", "File-level mapping must contain legal evidence.")

    blocks = index.get("block_mappings")
    if block_enabled is False:
        if blocks is None:
            blocks = []
        if not isinstance(blocks, list):
            validation.error("INVALID_BLOCK_MAPPINGS", "block_mappings must be an array when present.")
        elif blocks:
            validation.error("BLOCK_MAPPINGS_DISABLED", "block_mappings must be empty when block-level mapping is disabled.")
    elif block_enabled is True:
        if not isinstance(blocks, list) or not blocks:
            validation.error("BLOCK_MAPPINGS_REQUIRED", "Enabled block-level mapping requires a non-empty block_mappings array.")
        else:
            seen: set[str] = set()
            evidence_bearing = False
            for position, block in enumerate(blocks):
                context = f"block_mappings[{position}]"
                if not isinstance(block, dict):
                    validation.error("INVALID_BLOCK_MAPPING", "Block mapping must be an object.", field=context)
                    continue
                block_id = block.get("block_id")
                if not isinstance(block_id, str) or not block_id.strip():
                    validation.error("INVALID_BLOCK_ID", "block_id must be a non-empty string.", field=context)
                    block_id = None
                elif block_id in seen:
                    validation.error("DUPLICATE_BLOCK_ID", "block_id must be unique.", block_id=block_id)
                else:
                    seen.add(block_id)
                note_range = block.get("note_range")
                if not isinstance(note_range, dict):
                    validation.error("INVALID_NOTE_RANGE", "note_range must be an object.", block_id=block_id)
                else:
                    start, end = note_range.get("start_line"), note_range.get("end_line")
                    if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in (start, end)):
                        validation.error("INVALID_NOTE_RANGE", "note range lines must be positive integers.", block_id=block_id)
                    elif start > end:
                        validation.error("REVERSED_NOTE_RANGE", "start_line must not exceed end_line.", block_id=block_id)
                    elif raw_line_count is not None and end > raw_line_count:
                        validation.error("NOTE_RANGE_OUT_OF_RANGE", "Block range exceeds raw note line count.", block_id=block_id, maximum=raw_line_count, actual=end)
                if validate_mapping_state(block, source_paths, validation, context, block_id):
                    evidence_bearing = True
            if not evidence_bearing:
                validation.error("NO_BLOCK_LEVEL_EVIDENCE", "At least one block mapping must contain legal evidence.")
    checks = index.get("checks")
    if checks is not None and not isinstance(checks, list):
        validation.error("INVALID_CHECKS", "checks must be an array when present.")


def validate_operation_log(
    operation_log: dict[str, Any],
    manifest: dict[str, Any],
    settings_rules: dict[str, Any],
    repo_root: Path,
    subject_root: Path,
    settings_path_value: str | None,
    style_path_value: str | None,
    validation: Validation,
) -> None:
    require_fields(operation_log, ("schema_version", "skill", "run_id", "preflight", "material_operations"), validation, "operation-log.json")
    if operation_log.get("schema_version") != 3:
        validation.error("INVALID_OPERATION_LOG_SCHEMA", "operation-log schema_version must be 3.")
    if operation_log.get("skill") != SKILL_NAME:
        validation.error("INVALID_OPERATION_LOG_SKILL", "operation-log skill is invalid.")
    if operation_log.get("run_id") != manifest.get("run_id"):
        validation.error("OPERATION_RUN_ID_MISMATCH", "operation-log run_id must match manifest.")
    preflight = operation_log.get("preflight")
    if not isinstance(preflight, dict):
        validation.error("INVALID_PREFLIGHT", "preflight must be an object.")
    else:
        outputs = preflight.get("outputs")
        if not isinstance(outputs, dict):
            validation.error("INVALID_PREFLIGHT_OUTPUTS", "preflight.outputs must be an object.")
        else:
            for name in ("raw_note", "refined_note"):
                record = outputs.get(name)
                expected_path = manifest.get("outputs", {}).get(name) if isinstance(manifest.get("outputs"), dict) else None
                if not isinstance(record, dict):
                    validation.error("INVALID_PREFLIGHT_OUTPUT", "Preflight output must be an object.", field=name)
                else:
                    if record.get("path") != expected_path:
                        validation.error("PREFLIGHT_OUTPUT_PATH_MISMATCH", "Preflight output path must match manifest.", field=name)
                    if record.get("existed_before") is not False:
                        validation.error("OUTPUT_EXISTED_BEFORE", "Output must not have existed before the run.", field=name, actual=record.get("existed_before"))
        protected = preflight.get("protected_files")
        expected = {
            settings_path_value: manifest.get("settings", {}).get("sha256") if isinstance(manifest.get("settings"), dict) else None,
            style_path_value: manifest.get("style", {}).get("sha256") if isinstance(manifest.get("style"), dict) else None,
        }
        found: dict[Any, Any] = {}
        if not isinstance(protected, list):
            validation.error("INVALID_PROTECTED_FILES", "protected_files must be an array.")
        else:
            for item in protected:
                if not isinstance(item, dict):
                    validation.error("INVALID_PROTECTED_FILE", "Protected file record must be an object.")
                    continue
                protected_path = item.get("path")
                if not isinstance(protected_path, str):
                    validation.error("INVALID_PROTECTED_FILE", "Protected file path must be a string.", actual=protected_path)
                    continue
                add_contract(validation, normalized_relative, protected_path, "preflight.protected_files.path")
                found[protected_path] = item.get("sha256_before")
            for path_value, digest in expected.items():
                if path_value not in found or found.get(path_value) != digest:
                    validation.error("PROTECTED_FILE_HASH_MISMATCH", "Protected settings/style hash must match manifest.", path=path_value, expected=digest, actual=found.get(path_value))

    material_operations = operation_log.get("material_operations")
    if not isinstance(material_operations, list):
        validation.error("INVALID_MATERIAL_OPERATIONS", "material_operations must be an array.")
        return
    action = settings_rules.get("material", {}).get("action")
    preserve = settings_rules.get("material", {}).get("preserve_filenames")
    manifest_sources = manifest.get("sources")
    source_items = manifest_sources if isinstance(manifest_sources, list) else []
    source_ids = {
        source.get("id")
        for source in source_items
        if isinstance(source, dict) and isinstance(source.get("id"), str)
    }
    source_records = {
        source.get("id"): source
        for source in source_items
        if isinstance(source, dict) and isinstance(source.get("id"), str)
    }
    operation_ids: set[str] = set()
    for position, operation in enumerate(material_operations):
        context = f"material_operations[{position}]"
        if not isinstance(operation, dict):
            validation.error("INVALID_MATERIAL_OPERATION", "Material operation must be an object.", field=context)
            continue
        source_id = operation.get("source_id")
        if not isinstance(source_id, str) or source_id not in source_ids or source_id in operation_ids:
            validation.error("INVALID_OPERATION_SOURCE", "Operation source_id must be known and unique.", source_id=source_id)
        elif isinstance(source_id, str):
            operation_ids.add(source_id)
        if operation.get("action") != action:
            validation.error("OPERATION_ACTION_MISMATCH", "Operation action must equal settings.", source_id=source_id, expected=action, actual=operation.get("action"))
        from_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, operation.get("from"), f"{context}.from", subject_scoped=False)
        to_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, operation.get("to"), f"{context}.to")
        source_record = source_records.get(source_id) if isinstance(source_id, str) else None
        if isinstance(source_record, dict):
            if operation.get("to") != source_record.get("path"):
                validation.error("OPERATION_DESTINATION_MISMATCH", "Operation destination must equal the admitted source path.", source_id=source_id, expected=source_record.get("path"), actual=operation.get("to"))
            if operation.get("sha256_before") != source_record.get("sha256"):
                validation.error("OPERATION_HASH_MISMATCH", "Operation preflight hash must equal the admitted source hash.", source_id=source_id, expected=source_record.get("sha256"), actual=operation.get("sha256_before"))
        if preserve is True and from_path is not None and to_path is not None and from_path.name != to_path.name:
            validation.error("FILENAME_NOT_PRESERVED", "from/to basenames must match when preserve_filenames is true.", source_id=source_id)
        validate_hash(operation.get("sha256_before"), validation, f"{context}.sha256_before")
        if operation.get("destination_existed_before") is not False:
            validation.error("DESTINATION_EXISTED_BEFORE", "Material destination must not have existed before the run.", source_id=source_id)
        status = operation.get("status")
        completed_at, failure, reason = operation.get("completed_at"), operation.get("failure"), operation.get("reason")
        if status == "completed":
            if completed_at is None:
                validation.error("OPERATION_COMPLETED_AT_REQUIRED", "Completed operation requires completed_at.", source_id=source_id)
            else:
                add_contract(validation, parse_iso_timestamp, completed_at, f"{context}.completed_at")
            if failure is not None:
                validation.error("OPERATION_FAILURE_NOT_NULL", "Completed operation requires failure: null.", source_id=source_id)
            if action in {"move", "copy"} and from_path is not None and to_path is not None and from_path == to_path:
                validation.error("SELF_MATERIAL_OPERATION", "A move/copy already at its destination must be not_required, not completed.", source_id=source_id)
        elif status == "failed":
            valid_failure = (isinstance(failure, str) and bool(failure.strip())) or (isinstance(failure, dict) and bool(failure))
            if not valid_failure:
                validation.error("OPERATION_FAILURE_REQUIRED", "Failed operation requires a non-empty failure.", source_id=source_id)
            validation.error("FAILED_OPERATION", "A failed material operation cannot complete.", source_id=source_id)
        elif status == "planned":
            validation.error("PLANNED_OPERATION", "A planned material operation cannot complete.", source_id=source_id)
        elif status == "not_required":
            if not isinstance(reason, str) or not reason.strip():
                validation.error("OPERATION_REASON_REQUIRED", "not_required requires a non-empty reason.", source_id=source_id)
            if completed_at is not None or failure is not None:
                validation.error("INVALID_NOT_REQUIRED_OPERATION", "not_required requires completed_at and failure to be null.", source_id=source_id)
            if reason == "already_at_destination" and from_path is not None and to_path is not None and from_path != to_path:
                validation.error("ALREADY_AT_DESTINATION_MISMATCH", "already_at_destination requires identical resolved from/to paths.", source_id=source_id)
        else:
            validation.error("INVALID_OPERATION_STATUS", "Operation status is not supported.", source_id=source_id, actual=status)
    if operation_ids != source_ids:
        validation.error("OPERATION_SOURCE_SET_MISMATCH", "Every admitted source requires exactly one material operation.", expected=sorted(source_ids), actual=sorted(operation_ids))


def validate_run(repo_root: Path, run_dir: Path, finalize: bool) -> int:
    if not repo_root.is_dir():
        print(json.dumps({"result": "usage_error", "errors": [{"code": "INVALID_REPO_ROOT", "message": "--repo-root must be an existing directory.", "path": str(repo_root)}]}), file=sys.stderr)
        return 2
    try:
        run_dir.relative_to(repo_root)
    except ValueError:
        print(json.dumps({"result": "usage_error", "errors": [{"code": "RUN_DIR_OUTSIDE_REPOSITORY", "message": "Run directory must be inside the repository.", "path": str(run_dir)}]}), file=sys.stderr)
        return 2
    if not run_dir.is_dir():
        print(json.dumps({"result": "validation_failed", "errors": [{"code": "RUN_DIR_NOT_FOUND", "message": "Run directory must already exist and be a directory.", "path": str(run_dir)}]}), file=sys.stderr)
        return 1

    validation = Validation()
    manifest_path = run_dir / "run-manifest.json"
    operation_path = run_dir / "operation-log.json"
    index_path = run_dir / "source-index.json"
    report_path = run_dir / REPORT_NAME
    if report_path.is_symlink():
        print(json.dumps({"result": "validation_failed", "errors": [{"code": "UNSAFE_REPORT_PATH", "message": "Validation report path must not be a symlink.", "path": str(report_path)}]}), file=sys.stderr)
        return 1
    manifest = read_fixed_run_artifact(manifest_path, run_dir, validation, "INVALID_MANIFEST")
    operation_log = read_fixed_run_artifact(operation_path, run_dir, validation, "INVALID_OPERATION_LOG")
    source_index = read_fixed_run_artifact(index_path, run_dir, validation, "INVALID_SOURCE_INDEX")
    generated_path = run_dir / "generated"
    if generated_path.is_symlink() or not generated_path.is_dir():
        validation.error(
            "INVALID_GENERATED_DIRECTORY",
            "Run directory must contain an ordinary generated directory.",
            path=str(generated_path),
        )
    run_id: Any = run_dir.name
    subject_root = repo_root
    settings_rules: dict[str, Any] = {"paths": {}, "patterns": {}, "material": {}, "block_level_enabled": None}
    settings_path_value: str | None = None
    style_path_value: str | None = None
    raw_path: Path | None = None
    raw_line_count: int | None = None
    source_paths: dict[str, Path] = {}
    finalize_time = datetime.now().astimezone().replace(microsecond=0) if finalize else None

    if manifest is not None:
        require_fields(manifest, ("schema_version", "skill", "run_id", "subject", "entry_id", "status", "started_at", "completed_at", "settings", "style", "sources", "outputs", "failure"), validation, "run-manifest.json")
        if manifest.get("schema_version") != 3:
            validation.error("INVALID_MANIFEST_SCHEMA", "run-manifest schema_version must be 3.")
        if manifest.get("skill") != SKILL_NAME:
            validation.error("INVALID_SKILL", "Manifest skill is invalid.")
        run_id = manifest.get("run_id")
        if not isinstance(run_id, str) or RUN_ID_RE.fullmatch(run_id) is None:
            validation.error("INVALID_RUN_ID", "run_id does not match the v3 format.", actual=run_id)
        else:
            try:
                datetime.strptime(run_id[:12], "%Y%m%d%H%M")
            except ValueError:
                validation.error("INVALID_RUN_ID_TIME", "run_id begins with an invalid calendar timestamp.", actual=run_id)
        if run_dir.name != run_id:
            validation.error("RUN_DIR_ID_MISMATCH", "Run directory basename must equal run_id.", expected=run_id, actual=run_dir.name)
        subject = manifest.get("subject")
        subject_relative = add_contract(validation, normalized_relative, subject, "manifest.subject")
        if subject_relative is not None:
            subject_root = (repo_root / Path(*subject_relative.parts)).resolve()
            try:
                subject_root.relative_to(repo_root)
            except ValueError:
                validation.error("INVALID_SUBJECT", "Subject resolves outside repository.", actual=subject)
                subject_root = repo_root
            validate_directory(subject_root, validation, "INVALID_SUBJECT_ROOT", "manifest.subject")
        started_at = validate_state(manifest, validation, finalize)
        if (
            finalize_time is not None
            and manifest.get("status") == "in_progress"
            and started_at is not None
            and finalize_time < started_at
        ):
            validation.error(
                "FINALIZE_BEFORE_STARTED",
                "The finalize completion time must not be earlier than started_at.",
                field="started_at",
                expected=f"<= {finalize_time.isoformat(timespec='seconds')}",
                actual=manifest.get("started_at"),
            )

        settings_record = manifest.get("settings")
        settings_data = None
        settings_path = None
        if isinstance(settings_record, dict):
            settings_path_value = settings_record.get("path")
            expected_settings_path = f"{subject}/.source-note-settings.json" if isinstance(subject, str) else None
            if settings_path_value != expected_settings_path:
                validation.error("NON_CANONICAL_SETTINGS_PATH", "Manifest settings path must be canonical.", expected=expected_settings_path, actual=settings_path_value)
            settings_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, settings_path_value, "manifest.settings.path")
            expected_hash = validate_hash(settings_record.get("sha256"), validation, "manifest.settings.sha256")
            if settings_path is not None:
                settings_data = read_json_for_run(settings_path, validation, "INVALID_SETTINGS_JSON")
                actual_hash = add_contract(validation, sha256_file, settings_path, "SETTINGS_HASH_FAILED")
                if expected_hash and actual_hash and expected_hash != actual_hash:
                    validation.error("SETTINGS_HASH_MISMATCH", "Settings SHA-256 changed since preflight.", expected=expected_hash, actual=actual_hash)
            if settings_data is not None and isinstance(subject, str):
                settings_rules = validate_settings_v3(settings_data, repo_root, subject_root, subject, validation)
        else:
            validation.error("INVALID_SETTINGS", "Manifest settings must be an object.")

        style_record = manifest.get("style")
        if isinstance(style_record, dict):
            style_path_value = style_record.get("path")
            expected_style_path = f"{subject}/.note-style.json" if isinstance(subject, str) else None
            if style_path_value != expected_style_path:
                validation.error("NON_CANONICAL_STYLE_PATH", "Manifest style path must be canonical.", expected=expected_style_path, actual=style_path_value)
            style_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, style_path_value, "manifest.style.path")
            expected_hash = validate_hash(style_record.get("sha256"), validation, "manifest.style.sha256")
            if style_path is not None:
                style_data = read_json_for_run(style_path, validation, "INVALID_STYLE_JSON")
                actual_hash = add_contract(validation, sha256_file, style_path, "STYLE_HASH_FAILED")
                if expected_hash and actual_hash and expected_hash != actual_hash:
                    validation.error("STYLE_HASH_MISMATCH", "Style SHA-256 changed since preflight.", expected=expected_hash, actual=actual_hash)
                if style_data is not None:
                    for item in validate_style_document(style_data):
                        validation.errors.append(item)
        else:
            validation.error("INVALID_STYLE", "Manifest style must be an object.")

        configured_run_root = settings_rules.get("paths", {}).get("run_root")
        if configured_run_root is not None:
            if run_dir.parent != configured_run_root or run_dir.name != run_id:
                validation.error("NON_CANONICAL_RUN_DIRECTORY", "Run directory must be exactly <run_root>/<run_id>.", expected=str(configured_run_root / str(run_id)), actual=str(run_dir))

        source_paths, _ = validate_source_records(manifest.get("sources"), repo_root, subject_root, settings_rules, validation)
        outputs = manifest.get("outputs")
        if not isinstance(outputs, dict):
            validation.error("INVALID_OUTPUTS", "Manifest outputs must be an object.")
        else:
            require_fields(outputs, ("note_name", "raw_note", "refined_note"), validation, "manifest.outputs")
            settings_paths = settings_data.get("paths") if isinstance(settings_data, dict) and isinstance(settings_data.get("paths"), dict) else {}
            naming = settings_data.get("naming") if isinstance(settings_data, dict) and isinstance(settings_data.get("naming"), dict) else {}
            notes_root_value = settings_paths.get("notes_root")
            if isinstance(notes_root_value, str):
                derived = add_contract(validation, derive_note_paths, notes_root_value, outputs.get("note_name"), naming.get("note_name_pattern"), naming.get("raw_note_suffix"))
                if derived is not None:
                    expected_raw, expected_refined = derived
                    if outputs.get("raw_note") != expected_raw:
                        validation.error("RAW_OUTPUT_MISMATCH", "raw_note must equal note_name + literal suffix + .md.", expected=expected_raw, actual=outputs.get("raw_note"))
                    if outputs.get("refined_note") != expected_refined:
                        validation.error("REFINED_OUTPUT_MISMATCH", "refined_note must equal note_name + .md.", expected=expected_refined, actual=outputs.get("refined_note"))
            raw_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, outputs.get("raw_note"), "manifest.outputs.raw_note")
            refined_path = add_contract(validation, resolve_repo_path, repo_root, subject_root, outputs.get("refined_note"), "manifest.outputs.refined_note")
            if raw_path is not None and refined_path is not None and raw_path == refined_path:
                validation.error("OUTPUT_PATH_COLLISION", "Raw and refined note paths must differ.")
            if refined_path is not None and refined_path.exists():
                validation.error("REFINED_NOTE_PRESENT", "A raw-generation run must not create or overwrite the refined note.", path=str(refined_path))
            if raw_path is not None:
                parsed = add_contract(validation, parse_raw_frontmatter, raw_path)
                if parsed is not None:
                    _, raw_line_count = parsed

        if operation_log is not None:
            validate_operation_log(operation_log, manifest, settings_rules, repo_root, subject_root, settings_path_value, style_path_value, validation)
        if source_index is not None:
            validate_source_index(source_index, manifest, source_paths, raw_path, raw_line_count, settings_rules.get("block_level_enabled"), validation)

    try:
        validator_hash = sha256_file(Path(__file__), "VALIDATOR_HASH_FAILED")
    except ContractError as exc:
        validation.extend_error(exc)
        validator_hash = ""
    report = {
        "schema_version": 3,
        "validator": Path(__file__).name,
        "validator_sha256": validator_hash,
        "run_id": run_id,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "result": "failed" if validation.errors else "passed",
        "errors": validation.errors,
        "warnings": validation.warnings,
    }
    try:
        atomic_write_json(report_path, report)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        print(json.dumps({"result": "validation_failed", "errors": [{"code": "REPORT_WRITE_FAILED", "message": "Validation report could not be written atomically.", "path": str(report_path), "detail": str(exc)}]}), file=sys.stderr)
        return 1
    if validation.errors:
        return 1

    if finalize and manifest is not None and manifest.get("status") == "in_progress":
        completed_manifest = dict(manifest)
        completed_manifest["status"] = "completed"
        completed_manifest["completed_at"] = finalize_time.isoformat(timespec="seconds")
        try:
            atomic_write_json(manifest_path, completed_manifest)
        except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
            failure = {"code": "FINALIZE_WRITE_FAILED", "message": "Manifest could not be finalized atomically.", "detail": str(exc)}
            report["result"] = "failed"
            report["errors"] = [failure]
            try:
                atomic_write_json(report_path, report)
            except (FileNotFoundError, IsADirectoryError, PermissionError, OSError):
                print(json.dumps({"result": "validation_failed", "errors": [failure]}), file=sys.stderr)
            return 1
    return 0


def main() -> int:
    args = build_parser().parse_args()
    repo_root = Path(args.repo_root).resolve()
    run_arg = Path(args.run_dir)
    run_dir = run_arg.resolve() if run_arg.is_absolute() else (repo_root / run_arg).resolve()
    return validate_run(repo_root, run_dir, args.finalize)


if __name__ == "__main__":
    sys.exit(main())
