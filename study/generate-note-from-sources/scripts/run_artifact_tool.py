#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from validate_run_schema_v3 import (
    validate_settings_v3,
    validate_source_index,
    validate_source_records,
)
from workflow_contract import (
    RUN_ID_RE,
    SKILL_NAME,
    ContractError,
    Validation,
    atomic_create_json,
    atomic_write_json,
    derive_note_paths,
    normalized_relative,
    parse_iso_timestamp,
    parse_raw_frontmatter,
    read_json_object,
    resolve_repo_path,
    sha256_file,
    validate_style_document,
)


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ContractError("INVALID_ARGUMENTS", message)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(
        description="Generate and update deterministic schema v3 run artifacts."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser(
        "init", help="Create an in-progress manifest and planned operation log."
    )
    init.add_argument("--repo-root", required=True)
    init.add_argument("--subject", required=True)
    init.add_argument("--request-file", required=True)
    init.add_argument("--started-at")
    init.set_defaults(handler=initialize_run)

    inspection = subparsers.add_parser(
        "record-inspection", help="Record one admitted source inspection result."
    )
    add_run_arguments(inspection)
    inspection.add_argument("--source-id", required=True)
    inspection.add_argument(
        "--status", required=True, choices=("inspected", "unreadable", "blocked")
    )
    inspection.add_argument("--reason")
    inspection.set_defaults(handler=record_inspection)

    operation = subparsers.add_parser(
        "record-operation", help="Record one planned material-operation result."
    )
    add_run_arguments(operation)
    operation.add_argument("--source-id", required=True)
    operation.add_argument(
        "--result", required=True, choices=("completed", "failed", "not_required")
    )
    operation.add_argument("--completed-at")
    operation.add_argument("--reason")
    operation.add_argument("--failure-code")
    operation.add_argument("--failure-message")
    operation.set_defaults(handler=record_operation)

    index = subparsers.add_parser(
        "build-index", help="Build source-index.json from semantic mapping input."
    )
    add_run_arguments(index)
    index.add_argument("--mapping-file", required=True)
    index.set_defaults(handler=build_index)

    fail = subparsers.add_parser("fail", help="Record a failed or abandoned run.")
    add_run_arguments(fail)
    fail.add_argument("--status", required=True, choices=("failed", "abandoned"))
    fail.add_argument("--code", required=True)
    fail.add_argument("--message", required=True)
    fail.set_defaults(handler=fail_run)
    return parser


def add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--run-dir", required=True)


def emit(value: dict[str, Any], *, stream: Any = None) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True), file=stream or sys.stdout)


def require_exact_keys(
    value: Any,
    required: set[str],
    optional: set[str],
    context: str,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError("INVALID_INPUT", f"{context} must be an object.", field=context)
    missing = sorted(required - value.keys())
    unknown = sorted(value.keys() - required - optional)
    if missing:
        raise ContractError(
            "MISSING_INPUT_FIELD",
            f"{context} is missing required fields.",
            field=context,
            missing=missing,
        )
    if unknown:
        raise ContractError(
            "UNKNOWN_INPUT_FIELD",
            f"{context} contains unknown fields.",
            field=context,
            unknown=unknown,
        )
    return value


def repository_root(value: str) -> Path:
    root = Path(value).resolve()
    if not root.is_dir() or root.is_symlink():
        raise ContractError(
            "INVALID_REPOSITORY_ROOT",
            "Repository root must be an ordinary existing directory.",
            path=str(root),
        )
    return root


def canonical_value(value: Any, field: str) -> str:
    return normalized_relative(value, field).as_posix()


def subject_context(repo_root: Path, subject_value: Any) -> tuple[str, Path]:
    subject = canonical_value(subject_value, "subject")
    subject_root = repo_root.joinpath(*subject.split("/"))
    if subject_root.is_symlink() or not subject_root.is_dir():
        raise ContractError(
            "INVALID_SUBJECT_ROOT",
            "Subject root must be an ordinary existing directory.",
            path=subject,
        )
    resolved = subject_root.resolve()
    try:
        resolved.relative_to(repo_root)
    except ValueError as exc:
        raise ContractError(
            "PATH_OUTSIDE_REPOSITORY", "Subject resolves outside the repository.", path=subject
        ) from exc
    return subject, resolved


def validate_run_id(value: Any) -> str:
    if not isinstance(value, str) or RUN_ID_RE.fullmatch(value) is None:
        raise ContractError(
            "INVALID_RUN_ID", "run_id must match YYYYMMDDHHmm-subject-scope.", actual=value
        )
    try:
        datetime.strptime(value[:12], "%Y%m%d%H%M")
    except ValueError as exc:
        raise ContractError(
            "INVALID_RUN_ID_TIME", "run_id begins with an invalid calendar timestamp.", actual=value
        ) from exc
    return value


def timestamp(value: str | None, field: str) -> str:
    candidate = value or datetime.now().astimezone().replace(microsecond=0).isoformat()
    parse_iso_timestamp(candidate, field)
    return candidate


def ordinary_input_file(
    repo_root: Path,
    subject_root: Path,
    value: Any,
    field: str,
    *,
    subject_scoped: bool,
) -> tuple[str, Path]:
    canonical = canonical_value(value, field)
    lexical = repo_root.joinpath(*canonical.split("/"))
    if lexical.is_symlink():
        raise ContractError("SYMLINK_FILE", "Input file must not be a symlink.", field=field, path=canonical)
    resolved = resolve_repo_path(
        repo_root, subject_root, canonical, field, subject_scoped=subject_scoped
    )
    if not resolved.is_file():
        raise ContractError("INVALID_SOURCE_FILE", "Input must be a regular existing file.", field=field, path=canonical)
    return canonical, resolved


def load_subject_settings(
    repo_root: Path, subject: str, subject_root: Path
) -> tuple[dict[str, Any], dict[str, Any], Path, Path]:
    settings_path = subject_root / ".source-note-settings.json"
    if settings_path.is_symlink():
        raise ContractError("INVALID_SETTINGS", "Settings must not be a symlink.", path=str(settings_path))
    settings = read_json_object(settings_path, "INVALID_SETTINGS")
    validation = Validation()
    rules = validate_settings_v3(settings, repo_root, subject_root, subject, validation)
    if validation.errors:
        raise ContractError(
            "INVALID_SETTINGS", "Subject settings failed schema v3 validation.", errors=validation.errors
        )
    style_path = rules.get("paths", {}).get("style_file")
    if not isinstance(style_path, Path) or style_path.is_symlink():
        raise ContractError("INVALID_STYLE", "Style must be an ordinary canonical file.")
    style = read_json_object(style_path, "INVALID_STYLE")
    style_errors = validate_style_document(style)
    if style_errors:
        raise ContractError("INVALID_STYLE", "Subject style is invalid.", errors=style_errors)
    return settings, rules, settings_path, style_path


def ensure_output_available(
    repo_root: Path, subject_root: Path, value: str, field: str
) -> Path:
    path = resolve_repo_path(repo_root, subject_root, value, field)
    lexical = repo_root.joinpath(*value.split("/"))
    if lexical.exists() or lexical.is_symlink():
        raise ContractError("OUTPUT_COLLISION", "Output already exists.", field=field, path=value)
    if not path.parent.is_dir() or path.parent.is_symlink():
        raise ContractError(
            "OUTPUT_PARENT_MISSING",
            "Output parent must be an ordinary existing directory.",
            field=field,
            path=value,
        )
    return path


def initialize_run(args: argparse.Namespace) -> dict[str, Any]:
    repo_root = repository_root(args.repo_root)
    subject, subject_root = subject_context(repo_root, args.subject)
    settings, rules, settings_path, style_path = load_subject_settings(
        repo_root, subject, subject_root
    )
    request = require_exact_keys(
        read_json_object(Path(args.request_file), "INVALID_REQUEST"),
        {"run_id", "entry_id", "note_name", "sources"},
        set(),
        "request",
    )
    run_id = validate_run_id(request["run_id"])
    entry_id = request["entry_id"]
    if not isinstance(entry_id, str) or not entry_id.strip():
        raise ContractError("INVALID_ENTRY_ID", "entry_id must be a non-empty string.")

    naming = settings["naming"]
    raw_note, refined_note = derive_note_paths(
        settings["paths"]["notes_root"],
        request["note_name"],
        naming["note_name_pattern"],
        naming["raw_note_suffix"],
    )
    note_name = canonical_value(request["note_name"], "note_name")
    ensure_output_available(repo_root, subject_root, raw_note, "outputs.raw_note")
    ensure_output_available(repo_root, subject_root, refined_note, "outputs.refined_note")

    sources = request["sources"]
    if not isinstance(sources, list) or not sources:
        raise ContractError("INVALID_SOURCES", "request.sources must be a non-empty array.")
    action = settings["material_handling"]["action"]
    sources_root = rules["paths"]["sources_root"]
    source_pattern = rules["patterns"]["source_directory_pattern"]
    manifest_sources: list[dict[str, Any]] = []
    operations: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_destinations: set[str] = set()
    for position, raw_source in enumerate(sources):
        source = require_exact_keys(
            raw_source,
            {"id", "from", "role"},
            {"to"},
            f"request.sources[{position}]",
        )
        source_id = source["id"]
        role = source["role"]
        if not isinstance(source_id, str) or not source_id.strip() or source_id in seen_ids:
            raise ContractError(
                "INVALID_SOURCE_ID", "Source IDs must be non-empty and unique.", source_id=source_id
            )
        if not isinstance(role, str) or not role.strip():
            raise ContractError(
                "INVALID_SOURCE_ROLE", "Source role must be a non-empty string.", source_id=source_id
            )
        seen_ids.add(source_id)
        from_value, from_path = ordinary_input_file(
            repo_root,
            subject_root,
            source["from"],
            f"request.sources[{position}].from",
            subject_scoped=False,
        )
        if "to" not in source:
            if action != "keep_in_place":
                raise ContractError(
                    "MISSING_DESTINATION",
                    "Managed move/copy sources require an explicit final destination.",
                    source_id=source_id,
                )
            to_value = from_value
        else:
            to_value = canonical_value(source["to"], f"request.sources[{position}].to")
        if to_value in seen_destinations:
            raise ContractError(
                "DUPLICATE_DESTINATION", "Source destinations must be unique.", path=to_value
            )
        seen_destinations.add(to_value)
        to_path = resolve_repo_path(
            repo_root,
            subject_root,
            to_value,
            f"request.sources[{position}].to",
        )
        if not to_path.parent.is_dir() or to_path.parent.is_symlink():
            raise ContractError(
                "DESTINATION_PARENT_MISSING",
                "Source destination parent must be an ordinary existing directory.",
                source_id=source_id,
                path=to_value,
            )
        if settings["material_handling"]["preserve_filenames"] and from_path.name != to_path.name:
            raise ContractError(
                "FILENAME_NOT_PRESERVED",
                "Source basename must be preserved.",
                source_id=source_id,
            )
        same_path = from_path == to_path
        if action == "keep_in_place" and not same_path:
            raise ContractError(
                "KEEP_IN_PLACE_MISMATCH",
                "keep_in_place requires identical from/to paths.",
                source_id=source_id,
            )
        if not same_path and (to_path.exists() or to_path.is_symlink()):
            raise ContractError(
                "DESTINATION_COLLISION",
                "Source destination already exists.",
                source_id=source_id,
                path=to_value,
            )
        if action != "keep_in_place":
            try:
                terminal = to_path.parent.relative_to(sources_root).as_posix()
            except ValueError as exc:
                raise ContractError(
                    "SOURCE_OUTSIDE_SOURCES_ROOT",
                    "Managed source destination must be inside sources_root.",
                    source_id=source_id,
                    path=to_value,
                ) from exc
            if terminal == "." or source_pattern.fullmatch(terminal) is None:
                raise ContractError(
                    "SOURCE_DIRECTORY_PATTERN_MISMATCH",
                    "Source destination directory does not match source_directory_pattern.",
                    source_id=source_id,
                    actual=terminal,
                    expected=source_pattern.pattern,
                )
        source_hash = sha256_file(from_path, "SOURCE_HASH_FAILED")
        manifest_sources.append(
            {
                "id": source_id,
                "path": to_value,
                "sha256": source_hash,
                "role": role,
                "inspection_status": "blocked",
                "inspection_reason": "inspection_pending",
            }
        )
        operations.append(
            {
                "source_id": source_id,
                "action": action,
                "from": from_value,
                "to": to_value,
                "sha256_before": source_hash,
                "destination_existed_before": False,
                "status": "not_required" if same_path else "planned",
                "completed_at": None,
                "failure": None,
                "reason": "already_at_destination" if same_path else None,
            }
        )

    run_root = rules["paths"]["run_root"]
    run_dir = run_root / run_id
    if run_dir.exists() or run_dir.is_symlink():
        raise ContractError("RUN_COLLISION", "Run directory already exists.", path=str(run_dir))
    started_at = timestamp(args.started_at, "started_at")
    settings_value = f"{subject}/.source-note-settings.json"
    style_value = settings["paths"]["style_file"].replace("\\", "/")
    settings_hash = sha256_file(settings_path, "SETTINGS_HASH_FAILED")
    style_hash = sha256_file(style_path, "STYLE_HASH_FAILED")
    manifest = {
        "schema_version": 3,
        "skill": SKILL_NAME,
        "run_id": run_id,
        "subject": subject,
        "entry_id": entry_id,
        "status": "in_progress",
        "started_at": started_at,
        "completed_at": None,
        "settings": {"path": settings_value, "sha256": settings_hash},
        "style": {"path": style_value, "sha256": style_hash},
        "sources": manifest_sources,
        "outputs": {
            "note_name": note_name,
            "raw_note": raw_note,
            "refined_note": refined_note,
        },
        "failure": None,
    }
    operation_log = {
        "schema_version": 3,
        "skill": SKILL_NAME,
        "run_id": run_id,
        "preflight": {
            "outputs": {
                "raw_note": {"path": raw_note, "existed_before": False},
                "refined_note": {"path": refined_note, "existed_before": False},
            },
            "protected_files": [
                {"path": settings_value, "sha256_before": settings_hash},
                {"path": style_value, "sha256_before": style_hash},
            ],
        },
        "material_operations": operations,
    }
    manifest_path = run_dir / "run-manifest.json"
    operation_path = run_dir / "operation-log.json"
    generated_path = run_dir / "generated"
    try:
        run_dir.mkdir()
        generated_path.mkdir()
        atomic_create_json(manifest_path, manifest)
        atomic_create_json(operation_path, operation_log)
    except (FileExistsError, FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        for path in (operation_path, manifest_path):
            try:
                if path.is_file() and not path.is_symlink():
                    path.unlink()
            except OSError:
                pass
        for path in (generated_path, run_dir):
            try:
                path.rmdir()
            except OSError:
                pass
        raise ContractError(
            "RUN_INITIALIZATION_FAILED",
            "Run artifacts could not be created atomically without overwrite.",
            path=str(run_dir),
            detail=str(exc),
        ) from exc
    return {
        "result": "initialized",
        "run_dir": run_dir.relative_to(repo_root).as_posix(),
        "manifest": manifest_path.relative_to(repo_root).as_posix(),
        "operation_log": operation_path.relative_to(repo_root).as_posix(),
    }


def fixed_json(path: Path, run_dir: Path, code: str) -> dict[str, Any]:
    if path.is_symlink() or path.parent.resolve() != run_dir.resolve():
        raise ContractError(code, "Run artifact must be an ordinary file inside the run directory.", path=str(path))
    return read_json_object(path, code)


def load_run_context(
    repo_root_value: str, run_dir_value: str
) -> tuple[Path, Path, dict[str, Any], dict[str, Any], dict[str, Any], Path, Path]:
    repo_root = repository_root(repo_root_value)
    relative = canonical_value(run_dir_value, "run_dir")
    lexical = repo_root.joinpath(*relative.split("/"))
    if lexical.is_symlink() or not lexical.is_dir():
        raise ContractError("INVALID_RUN_DIR", "Run directory must be an ordinary existing directory.", path=relative)
    run_dir = lexical.resolve()
    try:
        run_dir.relative_to(repo_root)
    except ValueError as exc:
        raise ContractError("PATH_OUTSIDE_REPOSITORY", "Run directory resolves outside repository.", path=relative) from exc
    manifest_path = run_dir / "run-manifest.json"
    manifest = fixed_json(manifest_path, run_dir, "INVALID_MANIFEST")
    subject, subject_root = subject_context(repo_root, manifest.get("subject"))
    settings, rules, settings_path, style_path = load_subject_settings(repo_root, subject, subject_root)
    run_id = validate_run_id(manifest.get("run_id"))
    expected_run_dir = rules["paths"]["run_root"] / run_id
    if run_dir != expected_run_dir or run_dir.name != run_id:
        raise ContractError(
            "NON_CANONICAL_RUN_DIR",
            "Run directory must equal the configured run_root plus run_id.",
            expected=str(expected_run_dir),
            actual=str(run_dir),
        )
    if manifest.get("status") != "in_progress" or manifest.get("completed_at") is not None or manifest.get("failure") is not None:
        raise ContractError(
            "RUN_NOT_IN_PROGRESS", "Only a clean in_progress run can be updated.", status=manifest.get("status")
        )
    expected_records = (
        ("settings", f"{subject}/.source-note-settings.json", settings_path),
        ("style", settings["paths"]["style_file"].replace("\\", "/"), style_path),
    )
    for field, expected_path, actual_path in expected_records:
        record = manifest.get(field)
        actual_hash = sha256_file(actual_path, f"{field.upper()}_HASH_FAILED")
        if not isinstance(record, dict) or record.get("path") != expected_path or record.get("sha256") != actual_hash:
            raise ContractError(
                "PROTECTED_FILE_CHANGED",
                "Protected settings/style path or hash no longer matches the manifest.",
                field=field,
            )
    return repo_root, run_dir, manifest, settings, rules, subject_root, manifest_path


def record_inspection(args: argparse.Namespace) -> dict[str, Any]:
    repo_root, run_dir, manifest, _settings, _rules, _subject_root, manifest_path = load_run_context(
        args.repo_root, args.run_dir
    )
    if args.status == "inspected":
        if args.reason is not None:
            raise ContractError(
                "INVALID_INSPECTION_REASON", "inspected requires no --reason value."
            )
        reason = None
    else:
        if not isinstance(args.reason, str) or not args.reason.strip():
            raise ContractError(
                "MISSING_INSPECTION_REASON", "unreadable or blocked requires --reason."
            )
        reason = args.reason.strip()
    source = next(
        (
            item
            for item in manifest.get("sources", [])
            if isinstance(item, dict) and item.get("id") == args.source_id
        ),
        None,
    )
    if source is None:
        raise ContractError("UNKNOWN_SOURCE_ID", "source_id is not admitted by this run.", source_id=args.source_id)
    source["inspection_status"] = args.status
    source["inspection_reason"] = reason
    try:
        atomic_write_json(manifest_path, manifest)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError("MANIFEST_WRITE_FAILED", "Inspection result could not be recorded.", detail=str(exc)) from exc
    return {
        "result": "inspection_recorded",
        "run_dir": run_dir.relative_to(repo_root).as_posix(),
        "source_id": args.source_id,
        "status": args.status,
    }


def record_operation(args: argparse.Namespace) -> dict[str, Any]:
    repo_root, run_dir, manifest, _settings, _rules, subject_root, _manifest_path = load_run_context(
        args.repo_root, args.run_dir
    )
    operation_path = run_dir / "operation-log.json"
    operation_log = fixed_json(operation_path, run_dir, "INVALID_OPERATION_LOG")
    operation = next(
        (
            item
            for item in operation_log.get("material_operations", [])
            if isinstance(item, dict) and item.get("source_id") == args.source_id
        ),
        None,
    )
    if operation is None:
        raise ContractError("UNKNOWN_SOURCE_ID", "source_id has no material operation.", source_id=args.source_id)
    if operation.get("status") != "planned":
        raise ContractError(
            "OPERATION_ALREADY_RECORDED",
            "Only a planned material operation can receive a result.",
            source_id=args.source_id,
            status=operation.get("status"),
        )
    source = next(
        (
            item
            for item in manifest.get("sources", [])
            if isinstance(item, dict) and item.get("id") == args.source_id
        ),
        None,
    )
    if source is None:
        raise ContractError("UNKNOWN_SOURCE_ID", "source_id is not admitted by the manifest.", source_id=args.source_id)
    if args.result == "completed":
        if any(value is not None for value in (args.reason, args.failure_code, args.failure_message)):
            raise ContractError("INVALID_OPERATION_ARGUMENTS", "completed does not accept reason or failure fields.")
        to_value, to_path = ordinary_input_file(
            repo_root, subject_root, operation.get("to"), "operation.to", subject_scoped=True
        )
        actual_hash = sha256_file(to_path, "DESTINATION_HASH_FAILED")
        if actual_hash != source.get("sha256") or to_value != source.get("path"):
            raise ContractError(
                "DESTINATION_VERIFICATION_FAILED",
                "Completed destination path/hash must match the admitted source.",
                source_id=args.source_id,
            )
        from_path = resolve_repo_path(
            repo_root, subject_root, operation.get("from"), "operation.from", subject_scoped=False
        )
        if operation.get("action") in {"move", "copy"} and from_path == to_path:
            raise ContractError(
                "SELF_MATERIAL_OPERATION",
                "A move/copy already at its destination must be not_required.",
                source_id=args.source_id,
            )
        operation.update(
            {
                "status": "completed",
                "completed_at": timestamp(args.completed_at, "completed_at"),
                "failure": None,
                "reason": None,
            }
        )
    elif args.result == "failed":
        if args.completed_at is not None or args.reason is not None:
            raise ContractError("INVALID_OPERATION_ARGUMENTS", "failed does not accept completed_at or reason.")
        if not args.failure_code or not args.failure_message:
            raise ContractError(
                "OPERATION_FAILURE_REQUIRED", "failed requires --failure-code and --failure-message."
            )
        operation.update(
            {
                "status": "failed",
                "completed_at": None,
                "failure": {"code": args.failure_code, "message": args.failure_message},
                "reason": None,
            }
        )
    else:
        if args.completed_at is not None or args.failure_code is not None or args.failure_message is not None:
            raise ContractError("INVALID_OPERATION_ARGUMENTS", "not_required accepts only --reason.")
        if not args.reason or not args.reason.strip():
            raise ContractError("OPERATION_REASON_REQUIRED", "not_required requires --reason.")
        from_path = resolve_repo_path(
            repo_root, subject_root, operation.get("from"), "operation.from", subject_scoped=False
        )
        to_path = resolve_repo_path(repo_root, subject_root, operation.get("to"), "operation.to")
        if args.reason == "already_at_destination" and from_path != to_path:
            raise ContractError(
                "ALREADY_AT_DESTINATION_MISMATCH",
                "already_at_destination requires identical resolved paths.",
            )
        operation.update(
            {
                "status": "not_required",
                "completed_at": None,
                "failure": None,
                "reason": args.reason.strip(),
            }
        )
    try:
        atomic_write_json(operation_path, operation_log)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError("OPERATION_LOG_WRITE_FAILED", "Operation result could not be recorded.", detail=str(exc)) from exc
    return {
        "result": "operation_recorded",
        "run_dir": run_dir.relative_to(repo_root).as_posix(),
        "source_id": args.source_id,
        "status": operation["status"],
    }


def build_index(args: argparse.Namespace) -> dict[str, Any]:
    repo_root, run_dir, manifest, settings, rules, subject_root, _manifest_path = load_run_context(
        args.repo_root, args.run_dir
    )
    index_path = run_dir / "source-index.json"
    if index_path.exists() or index_path.is_symlink():
        raise ContractError("INDEX_COLLISION", "source-index.json already exists.", path=str(index_path))
    mapping_input = require_exact_keys(
        read_json_object(Path(args.mapping_file), "INVALID_MAPPING_INPUT"),
        {"file_mapping"},
        {"block_mappings", "checks"},
        "mapping",
    )
    file_mapping = require_exact_keys(
        mapping_input["file_mapping"],
        {"status", "evidence", "source_gap"},
        set(),
        "mapping.file_mapping",
    )
    pending = [
        source.get("id")
        for source in manifest.get("sources", [])
        if isinstance(source, dict) and source.get("inspection_reason") == "inspection_pending"
    ]
    if pending:
        raise ContractError(
            "INSPECTION_PENDING",
            "Every source requires a recorded inspection result before building the index.",
            source_ids=pending,
        )
    outputs = manifest.get("outputs")
    if not isinstance(outputs, dict):
        raise ContractError("INVALID_MANIFEST", "Manifest outputs must be an object.")
    raw_value = canonical_value(outputs.get("raw_note"), "outputs.raw_note")
    raw_path = resolve_repo_path(repo_root, subject_root, raw_value, "outputs.raw_note")
    if raw_path.is_symlink() or not raw_path.is_file():
        raise ContractError("INVALID_RAW_NOTE", "Raw note must be an ordinary existing file.", path=raw_value)
    _text, raw_line_count = parse_raw_frontmatter(raw_path)
    mapping = {
        "note_entity": {
            "path": raw_value,
            "head": outputs.get("note_name"),
            "hash16": sha256_file(raw_path, "RAW_NOTE_HASH_FAILED")[:16],
        },
        "status": file_mapping["status"],
        "evidence": file_mapping["evidence"],
        "source_gap": file_mapping["source_gap"],
    }
    index = {
        "schema_version": 3,
        "skill": SKILL_NAME,
        "run_id": manifest.get("run_id"),
        "entry_id": manifest.get("entry_id"),
        "raw_note": raw_value,
        "refined_note": outputs.get("refined_note"),
        "sources": manifest.get("sources"),
        "mappings": [mapping],
        "block_mappings": mapping_input.get("block_mappings", []),
        "checks": mapping_input.get("checks", []),
    }
    validation = Validation()
    source_paths, _records = validate_source_records(
        manifest.get("sources"), repo_root, subject_root, rules, validation
    )
    validate_source_index(
        index,
        manifest,
        source_paths,
        raw_path,
        raw_line_count,
        settings["evidence_mapping"]["block_level_enabled"],
        validation,
    )
    if validation.errors:
        raise ContractError(
            "INVALID_SOURCE_INDEX",
            "Semantic mapping input cannot produce a valid source index.",
            errors=validation.errors,
            warnings=validation.warnings,
        )
    try:
        atomic_create_json(index_path, index)
    except (FileExistsError, FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError("INDEX_WRITE_FAILED", "source-index.json could not be created without overwrite.", detail=str(exc)) from exc
    return {
        "result": "index_created",
        "run_dir": run_dir.relative_to(repo_root).as_posix(),
        "source_index": index_path.relative_to(repo_root).as_posix(),
        "raw_note_hash16": mapping["note_entity"]["hash16"],
        "warnings": validation.warnings,
    }


def fail_run(args: argparse.Namespace) -> dict[str, Any]:
    repo_root, run_dir, manifest, _settings, _rules, _subject_root, manifest_path = load_run_context(
        args.repo_root, args.run_dir
    )
    if not args.code.strip() or not args.message.strip():
        raise ContractError("FAILURE_REQUIRED", "Failure code and message must be non-empty.")
    manifest["status"] = args.status
    manifest["completed_at"] = None
    manifest["failure"] = {"code": args.code.strip(), "message": args.message.strip()}
    try:
        atomic_write_json(manifest_path, manifest)
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError("MANIFEST_WRITE_FAILED", "Failure state could not be recorded.", detail=str(exc)) from exc
    return {
        "result": "terminal_state_recorded",
        "run_dir": run_dir.relative_to(repo_root).as_posix(),
        "status": args.status,
    }


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        emit(args.handler(args))
        return 0
    except ContractError as exc:
        emit({"result": "blocked", "errors": [exc.item]}, stream=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
