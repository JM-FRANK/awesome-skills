from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from workflow_contract import (
    ContractError,
    atomic_create_json,
    atomic_write_json,
    migrate_settings_v2,
    normalized_relative,
    read_json_object,
    resolve_repo_path,
    sha256_file,
    validate_style_document,
)
from validate_run_schema_v3 import validate_settings_v3
from workflow_contract import Validation


SKILL_NAME = "generate-note-from-sources"
STYLE_MINIMUM = {"schema_version": 1, "presentation": {}, "processing": {}}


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


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--presentation-section", action="append", default=[])
    parser.add_argument("--processing-section", action="append", default=[])
    parser.add_argument(
        "--confirm-custom-naming",
        action="store_true",
        help="Confirm a deterministic custom v2 naming decomposition shown by an earlier plan.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = StructuredParser(
        description="Plan or apply a deterministic subject-local migration to schema v3."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    plan = subparsers.add_parser("plan", help="Inspect without writing.")
    add_common_arguments(plan)
    apply = subparsers.add_parser("apply", help="Apply a ready non-overwriting plan.")
    add_common_arguments(apply)
    apply.add_argument("--confirm", action="store_true")
    return parser


def emit(value: dict[str, Any], *, stream: Any = None) -> None:
    print(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True),
        file=sys.stdout if stream is None else stream,
    )


def read_utf8_exact(path: Path, code: str) -> str:
    try:
        if not path.is_file():
            if path.exists():
                raise ContractError(code, "Legacy style path must be a regular file.", path=str(path))
            raise ContractError(code, "Legacy style file does not exist.", path=str(path))
        return path.read_bytes().decode("utf-8")
    except ContractError:
        raise
    except UnicodeDecodeError as exc:
        raise ContractError(code, "Legacy style must be UTF-8.", path=str(path), detail=str(exc)) from exc
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ContractError(code, "Legacy style could not be read.", path=str(path), detail=str(exc)) from exc


def parse_legacy_sections(text: str) -> tuple[str, list[dict[str, str]]]:
    lines = text.splitlines(keepends=True)
    preamble: list[str] = []
    sections: list[dict[str, str]] = []
    current_heading: str | None = None
    current_lines: list[str] = []
    fence_character: str | None = None
    fence_length = 0

    def finish_section() -> None:
        nonlocal current_heading, current_lines
        if current_heading is not None:
            sections.append(
                {"heading": current_heading, "markdown": "".join(current_lines)}
            )
        current_heading = None
        current_lines = []

    for line in lines:
        fence = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})", line)
        if fence:
            marker = fence.group(1)
            if fence_character is None:
                fence_character = marker[0]
                fence_length = len(marker)
            elif marker[0] == fence_character and len(marker) >= fence_length:
                fence_character = None
                fence_length = 0
        heading = None
        if fence_character is None:
            match = re.match(r"^##[ \t]+(.+?)[ \t]*(?:\r?\n)?$", line)
            if match:
                heading = match.group(1)
        if heading is not None:
            finish_section()
            current_heading = heading
            current_lines = [line]
        elif current_heading is None:
            preamble.append(line)
        else:
            current_lines.append(line)
    finish_section()

    seen: set[str] = set()
    for section in sections:
        heading = section["heading"]
        if heading in seen:
            raise ContractError(
                "DUPLICATE_LEGACY_HEADING",
                "Legacy level-two headings must be unique for deterministic mapping.",
                actual=heading,
            )
        seen.add(heading)
    if not sections:
        raise ContractError(
            "NO_LEGACY_SECTIONS",
            "Legacy style contains no level-two sections to map deterministically.",
        )
    return "".join(preamble), sections


def build_migrated_style(
    legacy_path_value: str,
    legacy_sha256: str,
    preamble: str,
    sections: list[dict[str, str]],
    presentation_names: list[str],
    processing_names: list[str],
) -> dict[str, Any]:
    available = [section["heading"] for section in sections]
    presentation = set(presentation_names)
    processing = set(processing_names)
    duplicates = sorted(presentation & processing)
    unknown = sorted((presentation | processing) - set(available))
    unassigned = [name for name in available if name not in presentation | processing]
    if duplicates:
        raise ContractError(
            "DUPLICATE_SECTION_ASSIGNMENT",
            "A legacy section cannot be assigned to both containers.",
            actual=duplicates,
        )
    if unknown:
        raise ContractError(
            "UNKNOWN_LEGACY_SECTION",
            "Section mapping references unknown headings.",
            actual=unknown,
            available=available,
        )
    if unassigned:
        raise ContractError(
            "UNASSIGNED_LEGACY_SECTIONS",
            "Every legacy section requires an explicit container assignment.",
            actual=unassigned,
            available=available,
        )

    def selected(names: set[str]) -> dict[str, str]:
        return {
            section["heading"]: section["markdown"]
            for section in sections
            if section["heading"] in names
        }

    style: dict[str, Any] = {
        "schema_version": 1,
        "presentation": {
            "legacy_migration": {
                "source_path": legacy_path_value,
                "source_sha256": legacy_sha256,
                "preamble_markdown": preamble,
            },
            "legacy_markdown_sections": selected(presentation),
        },
        "processing": {"legacy_markdown_sections": selected(processing)},
    }
    errors = validate_style_document(style)
    if errors:
        raise ContractError(
            "MIGRATED_STYLE_INVALID",
            "Generated style did not satisfy schema 1.",
            errors=errors,
        )
    return style


def default_settings(subject_value: str) -> dict[str, Any]:
    return {
        "schema_version": 3,
        "skill": SKILL_NAME,
        "subject_root": subject_value,
        "paths": {
            "sources_root": f"{subject_value}/sources",
            "notes_root": subject_value,
            "run_root": f"{subject_value}/.workflow-runs",
            "style_file": f"{subject_value}/.note-style.json",
            "template_note": None,
        },
        "naming": {
            "source_directory_pattern": "^[^/]+$",
            "note_name_pattern": "^.+$",
            "raw_note_suffix": "_generated",
        },
        "material_handling": {
            "action": "move",
            "preserve_filenames": True,
            "collision_policy": "block",
        },
        "evidence_mapping": {"block_level_enabled": False},
        "cleanup": {"delete_generated_intermediates_after_success": False},
    }


def relative_to_repo(path: Path, repo_root: Path) -> str:
    return path.relative_to(repo_root).as_posix()


def inventory_subject(subject_root: Path, repo_root: Path, raw_suffix: str) -> dict[str, Any]:
    raw_notes: list[dict[str, Any]] = []
    refined_notes: list[str] = []
    for note in sorted(subject_root.glob("*.md"), key=lambda item: item.name):
        if note.name.startswith("."):
            continue
        note_value = relative_to_repo(note, repo_root)
        marker = f"{raw_suffix}.md"
        if note.name.endswith(marker):
            candidate = note.with_name(note.name[: -len(marker)] + ".md")
            raw_notes.append(
                {
                    "path": note_value,
                    "candidate_refined_note": relative_to_repo(candidate, repo_root),
                    "candidate_refined_exists": candidate.is_file(),
                }
            )
        else:
            refined_notes.append(note_value)
    sources_root = subject_root / "sources"
    source_directories = (
        [relative_to_repo(path, repo_root) for path in sorted(sources_root.iterdir()) if path.is_dir()]
        if sources_root.is_dir()
        else []
    )
    run_root = subject_root / ".workflow-runs"
    legacy_runs: list[str] = []
    v2_runs: list[str] = []
    v3_runs: list[str] = []
    unknown_schema_runs: list[str] = []
    if run_root.is_dir():
        for path in sorted(run_root.iterdir()):
            if not path.is_dir():
                continue
            value = relative_to_repo(path, repo_root)
            manifest_path = path / "run-manifest.json"
            if not manifest_path.is_file():
                legacy_runs.append(value)
                continue
            try:
                manifest = read_json_object(manifest_path, "INVALID_HISTORICAL_MANIFEST")
            except ContractError:
                unknown_schema_runs.append(value)
                continue
            schema_version = manifest.get("schema_version")
            if schema_version == 2:
                v2_runs.append(value)
            elif schema_version == 3:
                v3_runs.append(value)
            else:
                unknown_schema_runs.append(value)
    return {
        "raw_notes": raw_notes,
        "refined_notes": refined_notes,
        "source_directories": source_directories,
        "legacy_run_directories": legacy_runs,
        "v2_run_directories": v2_runs,
        "v3_run_directories": v3_runs,
        "unknown_schema_run_directories": unknown_schema_runs,
    }


def build_plan(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    repo_root = Path(args.repo_root).resolve()
    if not repo_root.is_dir():
        raise ContractError("INVALID_REPO_ROOT", "Repository root must be an existing directory.", path=str(repo_root))
    subject_relative = normalized_relative(args.subject, "subject")
    subject_value = subject_relative.as_posix()
    subject_root = resolve_repo_path(repo_root, repo_root, subject_value, "subject", subject_scoped=False)
    if not subject_root.is_dir():
        raise ContractError("INVALID_SUBJECT_ROOT", "Subject must be an existing directory.", path=subject_value)

    settings_path = subject_root / ".source-note-settings.json"
    style_path = subject_root / ".note-style.json"
    legacy_style_path = subject_root / ".note-style.md"
    settings_candidate: dict[str, Any] | None = None
    style_candidate: dict[str, Any] | None = None
    settings_data: dict[str, Any] | None = None
    settings_sha256_before: str | None = None
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if settings_path.exists():
        settings_data = read_json_object(settings_path, "INVALID_SETTINGS_JSON")
        settings_sha256_before = sha256_file(settings_path, "SETTINGS_HASH_FAILED")
        if settings_data.get("schema_version") == 3:
            settings_action = "preserve_existing_v3"
        elif settings_data.get("schema_version") == 2:
            try:
                settings_candidate = migrate_settings_v2(
                    settings_data,
                    confirm_custom_naming=args.confirm_custom_naming,
                )
                settings_action = "replace_v2_with_v3"
            except ContractError as exc:
                errors.append(exc.item)
                settings_action = "blocked"
        else:
            errors.append(
                {
                    "code": "UNSUPPORTED_SETTINGS_SCHEMA",
                    "message": "Only absent, v2, or v3 settings are supported.",
                    "actual": settings_data.get("schema_version"),
                }
            )
            settings_action = "blocked"
    else:
        settings_candidate = default_settings(subject_value)
        settings_action = "create_v3"

    detected_sections: list[str] = []
    if style_path.exists():
        style = read_json_object(style_path, "INVALID_STYLE_JSON")
        style_errors = validate_style_document(style)
        if style_errors:
            errors.extend(style_errors)
            style_action = "blocked"
        else:
            style_action = "preserve_existing_json"
            if legacy_style_path.exists():
                warnings.append(
                    {
                        "code": "LEGACY_STYLE_PRESERVED",
                        "message": ".note-style.json is authoritative; legacy Markdown remains untouched.",
                        "path": relative_to_repo(legacy_style_path, repo_root),
                    }
                )
    elif legacy_style_path.exists():
        legacy_text = read_utf8_exact(legacy_style_path, "INVALID_LEGACY_STYLE")
        preamble, sections = parse_legacy_sections(legacy_text)
        detected_sections = [section["heading"] for section in sections]
        try:
            style_candidate = build_migrated_style(
                relative_to_repo(legacy_style_path, repo_root),
                sha256_file(legacy_style_path, "LEGACY_STYLE_HASH_FAILED"),
                preamble,
                sections,
                args.presentation_section,
                args.processing_section,
            )
            style_action = "create_json_from_explicit_section_map"
        except ContractError as exc:
            errors.append(exc.item)
            style_action = "mapping_required"
    else:
        style_candidate = json.loads(json.dumps(STYLE_MINIMUM))
        style_action = "create_minimal_json"

    settings_for_validation = settings_candidate if settings_candidate is not None else settings_data
    if (
        settings_action != "blocked"
        and style_action not in {"blocked", "mapping_required"}
        and settings_for_validation is not None
    ):
        settings_validation = Validation()
        validate_settings_v3(
            settings_for_validation,
            repo_root,
            subject_root,
            subject_value,
            settings_validation,
            pending_regular_files={style_path} if style_candidate is not None else None,
        )
        if settings_validation.errors:
            errors.extend(settings_validation.errors)
            settings_action = "blocked"
        warnings.extend(settings_validation.warnings)

    for directory in (subject_root / "sources", subject_root / ".workflow-runs"):
        if not directory.is_dir():
            errors.append(
                {
                    "code": "MISSING_REQUIRED_DIRECTORY",
                    "message": "Migration does not create missing subject directories.",
                    "path": relative_to_repo(directory, repo_root),
                }
            )

    raw_suffix = "_generated"
    candidate_naming = (settings_candidate or {}).get("naming")
    if isinstance(candidate_naming, dict) and isinstance(candidate_naming.get("raw_note_suffix"), str):
        raw_suffix = candidate_naming["raw_note_suffix"]
    inventory = inventory_subject(subject_root, repo_root, raw_suffix)
    for raw in inventory["raw_notes"]:
        if not raw["candidate_refined_exists"]:
            warnings.append(
                {
                    "code": "RAW_REFINED_PAIR_MISSING",
                    "message": "Existing raw note has no refined note at the v3 literal-suffix candidate path; it will not be renamed.",
                    "path": raw["path"],
                    "expected": raw["candidate_refined_note"],
                }
            )
    historical_runs = [
        *inventory["legacy_run_directories"],
        *inventory["v2_run_directories"],
        *inventory["v3_run_directories"],
        *inventory["unknown_schema_run_directories"],
    ]
    if historical_runs:
        warnings.append(
            {
                "code": "HISTORICAL_RUNS_PRESERVED",
                "message": "Historical run directories are inventoried by schema but never migrated or rewritten.",
                "paths": historical_runs,
            }
        )

    plan = {
        "schema_version": 1,
        "tool": Path(__file__).name,
        "result": "blocked" if errors else "ready",
        "repository_root": str(repo_root),
        "subject_root": subject_value,
        "settings": {
            "path": relative_to_repo(settings_path, repo_root),
            "action": settings_action,
            "sha256_before": settings_sha256_before,
            "candidate": settings_candidate,
        },
        "style": {
            "path": relative_to_repo(style_path, repo_root),
            "legacy_path": relative_to_repo(legacy_style_path, repo_root),
            "action": style_action,
            "detected_sections": detected_sections,
            "presentation_sections": args.presentation_section,
            "processing_sections": args.processing_section,
            "candidate": style_candidate,
        },
        "inventory": inventory,
        "errors": errors,
        "warnings": warnings,
    }
    return plan, settings_candidate, style_candidate


def apply_plan(
    plan: dict[str, Any],
    settings_candidate: dict[str, Any] | None,
    style_candidate: dict[str, Any] | None,
    confirmed: bool,
) -> int:
    if plan["result"] != "ready":
        emit(plan)
        return 1
    if not confirmed:
        plan = dict(plan)
        plan["result"] = "blocked"
        plan["errors"] = [
            {
                "code": "CONFIRMATION_REQUIRED",
                "message": "apply requires --confirm after reviewing the complete plan.",
            }
        ]
        emit(plan)
        return 1

    repo_root = Path(plan["repository_root"])
    settings_path = repo_root / plan["settings"]["path"]
    style_path = repo_root / plan["style"]["path"]
    created: list[Path] = []
    try:
        if style_candidate is not None:
            legacy_source = style_candidate.get("presentation", {}).get("legacy_migration")
            if isinstance(legacy_source, dict):
                legacy_path = repo_root / legacy_source["source_path"]
                if sha256_file(legacy_path, "LEGACY_STYLE_HASH_FAILED") != legacy_source["source_sha256"]:
                    raise ContractError(
                        "LEGACY_STYLE_CHANGED",
                        "Legacy style changed after planning; rerun plan.",
                        path=legacy_source["source_path"],
                    )
            atomic_create_json(style_path, style_candidate)
            created.append(style_path)
        if settings_candidate is not None:
            if plan["settings"]["action"] == "replace_v2_with_v3":
                if sha256_file(settings_path, "SETTINGS_HASH_FAILED") != plan["settings"]["sha256_before"]:
                    raise ContractError(
                        "SETTINGS_CHANGED",
                        "Settings changed after planning; rerun plan.",
                        path=plan["settings"]["path"],
                    )
                atomic_write_json(settings_path, settings_candidate)
            else:
                atomic_create_json(settings_path, settings_candidate)
                created.append(settings_path)
    except ContractError as exc:
        for path in reversed(created):
            try:
                path.unlink()
            except (FileNotFoundError, PermissionError, OSError):
                pass
        emit({"result": "failed", "errors": [exc.item]})
        return 1
    except (FileExistsError, FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        for path in reversed(created):
            try:
                path.unlink()
            except (FileNotFoundError, PermissionError, OSError):
                pass
        emit(
            {
                "result": "failed",
                "errors": [
                    {
                        "code": "MIGRATION_WRITE_FAILED",
                        "message": "Migration writes failed; newly created files were rolled back.",
                        "detail": str(exc),
                    }
                ],
            }
        )
        return 1

    outputs = []
    for path in created:
        outputs.append(
            {
                "path": relative_to_repo(path, repo_root),
                "sha256": sha256_file(path),
            }
        )
    emit(
        {
            "result": "applied",
            "subject_root": plan["subject_root"],
            "created": outputs,
            "settings_action": plan["settings"]["action"],
            "style_action": plan["style"]["action"],
            "preserved": [
                plan["style"]["legacy_path"],
                *plan["inventory"]["legacy_run_directories"],
                *plan["inventory"]["v2_run_directories"],
                *plan["inventory"]["v3_run_directories"],
                *plan["inventory"]["unknown_schema_run_directories"],
                *[item["path"] for item in plan["inventory"]["raw_notes"]],
                *plan["inventory"]["refined_notes"],
            ],
            "warnings": plan["warnings"],
        }
    )
    return 0


def run(args: argparse.Namespace) -> int:
    try:
        plan, settings_candidate, style_candidate = build_plan(args)
    except ContractError as exc:
        emit({"result": "failed", "errors": [exc.item]})
        return 1
    if args.command == "plan":
        emit(plan)
        return 0 if plan["result"] == "ready" else 1
    return apply_plan(plan, settings_candidate, style_candidate, args.confirm)


def main() -> int:
    return run(build_parser().parse_args())


if __name__ == "__main__":
    sys.exit(main())
