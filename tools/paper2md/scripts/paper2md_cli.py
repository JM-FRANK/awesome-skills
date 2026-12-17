#!/usr/bin/env python3
"""Mechanical prepare/validate/finalize entry points for the agent-led paper2md workflow."""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from typing import Any

from generate_map import generate_map
from paper_bundle import same_file, prune_temporary, save_state
from paper2md_config import Paper2mdSettings, load_settings
from paper_id import paper_id
from update_paper_index import update_index
from zotero_local import ZoteroClient
from zotero_identity import IdentityReview, reviewed_lookup


STATE_NAME = "paper2md-job.json"
METADATA_NAME = "metadata.json"
BUNDLE_NAME = "bundle"


def load_metadata(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("metadata JSON must be an object")
    metadata = loaded.get("zt", loaded)
    if not isinstance(metadata, dict):
        raise ValueError("metadata JSON .zt must be an object")
    return metadata


def prepare(
    pdf: Path,
    metadata_path: Path,
    settings: Paper2mdSettings,
    *,
    adopt_existing: bool = False,
) -> Path:
    if not pdf.is_file():
        raise ValueError(f"input PDF does not exist: {pdf}")
    if settings.runtime.mode == "wsl-service" and adopt_existing:
        raise ValueError("--adopt-existing needs the papers folder as a local directory; this setup reaches it through the file service")
    metadata = load_metadata(metadata_path)
    storage_id = paper_id(metadata)
    target = settings.paths.papers_directory / storage_id
    if adopt_existing:
        if not target.is_dir() or pdf.resolve() != (target / "paper.pdf").resolve():
            raise ValueError("--adopt-existing requires the configured target directory's paper.pdf")
    job = settings.paths.work / storage_id
    state_path = job / STATE_NAME
    prune_temporary(settings.paths.work, exclude=(job,))
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not same_file(pdf, job / BUNDLE_NAME / "paper.pdf") or state.get("paper_id") != storage_id:
            raise ValueError(f"existing job belongs to different input: {job}")
        if bool(state.get("adopt_existing")) != adopt_existing:
            raise ValueError("existing job uses a different adopt-existing mode")
        return job
    if job.exists():
        raise ValueError(f"work path exists without resumable state: {job}")

    bundle = job / BUNDLE_NAME
    if adopt_existing:
        shutil.copytree(target, bundle)
        (bundle / "attachments").mkdir(exist_ok=True)
    else:
        attachments = bundle / "attachments"
        attachments.mkdir(parents=True)
        shutil.copy2(pdf, bundle / "paper.pdf")
    (job / METADATA_NAME).write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    save_state(
        state_path,
        {
            "schema_version": 1,
            "phase": "prepared",
            "paper_id": storage_id,
            "source_pdf": str(pdf.resolve()),
            "adopt_existing": adopt_existing,
        },
    )
    return job


def logical_directory(settings: Paper2mdSettings, storage_id: str) -> str:
    return (PurePosixPath(settings.paths.papers_vault_path) / storage_id).as_posix()


def merge_zotero_item(metadata: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    merged = dict(metadata)
    # Zotero's top-level `version` is an object revision, not a paper version.
    # Never let it overwrite an arXiv version resolved from the source metadata.
    merged.update({key: value for key, value in item.items() if key != "version"})
    if item.get("key"):
        merged["indexedKey"] = item["key"]
    return merged


def validate_bundle(bundle: Path, settings: Paper2mdSettings, *, require_citations=None) -> None:
    validator = Path(__file__).with_name("validate_paper.py")
    command = [sys.executable, str(validator), str(bundle), "--settings", str(settings.source)]
    if require_citations is True or (require_citations is None and (bundle.parent / STATE_NAME).is_file()):
        command.append("--require-citation-status")
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    if result.stderr:
        sys.stderr.write(result.stderr)


def validate_job(job: Path, settings: Paper2mdSettings, *, existing=False) -> Path:
    if existing:
        bundle = job / BUNDLE_NAME if (job / BUNDLE_NAME).is_dir() else job
        validate_bundle(bundle, settings, require_citations=False)
        return bundle
    state = status(job)
    if state.get("phase") != "prepared":
        raise ValueError("validation requires a prepared job")
    bundle = job / BUNDLE_NAME
    if not (bundle / "paper.md").is_file():
        raise ValueError(f"agent-normalized paper.md is missing: {bundle / 'paper.md'}")
    metadata_path = job / "metadata.resolved.json"
    metadata = load_metadata(metadata_path if metadata_path.is_file() else job / METADATA_NAME)
    directory = logical_directory(settings, state["paper_id"])
    update_index(
        bundle,
        settings.paths.vault_root,
        metadata,
        vault_directory=directory,
        translation_filename=settings.paths.translation_filename,
    )
    generate_map(bundle, f"{directory}/paper.pdf", f"{directory}/paper.md")
    validate_bundle(bundle, settings)
    return bundle


def remove_conversion_intermediates(bundle: Path) -> None:
    for archive in bundle.glob("*.tar.gz"):
        archive.unlink()


def remove_path(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def copy_file_for_publish(source: Path, destination: Path) -> None:
    if destination.is_file() and same_file(source, destination):
        return
    temporary = destination.with_name(f".{destination.name}.paper2md-tmp")
    if temporary.exists():
        raise FileExistsError(f"publish temporary file already exists: {temporary}")
    shutil.copy2(source, temporary)
    temporary.replace(destination)


def restore_directory(backup: Path, target: Path) -> None:
    for child in target.iterdir():
        remove_path(child)
    for child in backup.iterdir():
        destination = target / child.name
        if child.is_dir():
            shutil.copytree(child, destination)
        else:
            shutil.copy2(child, destination)


def sync_directory(source: Path, target: Path) -> None:
    target.mkdir(exist_ok=True)
    source_names = {child.name for child in source.iterdir()}
    for child in target.iterdir():
        if child.name not in source_names:
            remove_path(child)
    for child in source.iterdir():
        destination = target / child.name
        if child.is_dir():
            if destination.is_dir():
                sync_directory(child, destination)
            else:
                remove_path(destination)
                shutil.copytree(child, destination)
        else:
            if destination.is_dir():
                remove_path(destination)
            copy_file_for_publish(child, destination)


def publish_staging(
    staging: Path,
    target: Path,
    *,
    adopt_existing: bool,
    translation_filename: str = "translation.md",
) -> Path | None:
    """Publish file events inside target so Obsidian keeps its Vault index current."""
    backup: Path | None = None
    if adopt_existing:
        backup = target.parent / f".{target.name}.paper2md-backup"
        if backup.exists():
            raise FileExistsError(f"publish backup path already exists: {backup}")
        shutil.copytree(target, backup)
    else:
        target.mkdir()

    try:
        for name in ("paper.pdf", "paper.md", "paper-map.json", translation_filename):
            source = staging / name
            if source.is_file():
                copy_file_for_publish(source, target / name)
        source_attachments = staging / "attachments"
        target_attachments = target / "attachments"
        if source_attachments.is_dir():
            sync_directory(source_attachments, target_attachments)
        for archive in target.glob("*.tar.gz"):
            archive.unlink()
        # The catalog record is the completion signal and is written last.
        copy_file_for_publish(staging / "_paper-index.md", target / "_paper-index.md")
    except Exception:
        if backup:
            restore_directory(backup, target)
        elif target.exists():
            shutil.rmtree(target)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return backup


def main_paper_item(client, metadata, job, identity_decisions=None):
    key = metadata.get("indexedKey") or metadata.get("zotero-key")
    if key:
        return client.get_item(str(key))
    try:
        matches = reviewed_lookup(client, metadata, (identity_decisions or {}).get("main"))
    except IdentityReview as error:
        report = job / "main-identity-review.json"
        report.write_text(json.dumps({"main": error.review}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"identity-review=1 report={report}; resolve and resume finalize --identity-decisions <file>") from None
    item = matches[0] if matches else client.create_item(metadata)
    if identity_decisions and identity_decisions.get("main"):
        (job / "main-identity-decision.json").write_text(
            json.dumps(identity_decisions["main"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return item


def retain_work(job: Path, settings: Paper2mdSettings, state: dict) -> None:
    """Leave completed work in place for 60 days; do not create an audit archive."""
    backup = Path(state["backup"]) if state.get("backup") else None
    if backup and backup.is_dir() and not backup.is_relative_to(job):
        retained = job / "previous"
        shutil.move(str(backup), retained)
        state["backup"] = str(retained)
        save_state(job / STATE_NAME, state)
    os.utime(job, None)
    prune_temporary(settings.paths.work, exclude=(job,))


def finalize(job: Path, settings: Paper2mdSettings, *, agent_reviewed: bool, identity_decisions=None) -> Path | str:
    if not agent_reviewed:
        raise ValueError("finalize requires --agent-reviewed after the complete semantic PDF comparison")
    state_path = job / STATE_NAME
    if not state_path.is_file():
        raise ValueError(f"missing job state: {state_path}")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if state.get("phase") in {"prepared", "publishing"}:
        from citation_status import citation_status_error
        paper = job / BUNDLE_NAME / "paper.md"
        if paper.is_file():
            if error := citation_status_error(paper, paper.read_text(encoding="utf-8"), require=True):
                raise ValueError(error)
    storage_id = state.get("paper_id")
    if not isinstance(storage_id, str) or not storage_id:
        raise ValueError("job state has no paper_id")
    if settings.runtime.mode == "wsl-service":
        return finalize_service(job, settings, state, identity_decisions=identity_decisions)
    target = settings.paths.papers_directory / storage_id

    if state.get("phase") == "complete":
        retain_work(job, settings, state)
        return target
    adopt_existing = bool(state.get("adopt_existing"))
    if state.get("phase") == "prepared" and target.exists() and not adopt_existing:
        raise FileExistsError(f"accepted destination already exists: {target}")
    if state.get("phase") == "published" and not target.is_dir():
        raise FileNotFoundError(f"published destination is missing: {target}")

    metadata_path = job / METADATA_NAME
    resolved_path = job / "metadata.resolved.json"
    metadata = load_metadata(resolved_path if resolved_path.is_file() else metadata_path)
    zotero_item: dict[str, Any] | None = None
    client: ZoteroClient | None = None

    if settings.zotero.enabled:
        client = ZoteroClient(settings.zotero)
        zotero_item = main_paper_item(client, metadata, job, identity_decisions)
        zotero_item = client.get_item(str(zotero_item["key"]))
        metadata = merge_zotero_item(metadata, zotero_item)
        resolved_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    if state.get("phase") == "prepared":
        bundle = job / BUNDLE_NAME
        if not (bundle / "paper.md").is_file():
            raise ValueError(f"agent-normalized paper.md is missing: {bundle / 'paper.md'}")
        directory = logical_directory(settings, storage_id)
        update_index(
            bundle,
            settings.paths.vault_root,
            metadata,
            vault_directory=directory,
            translation_filename=settings.paths.translation_filename,
        )
        generate_map(bundle, f"{directory}/paper.pdf", f"{directory}/paper.md")
        remove_conversion_intermediates(bundle)
        validate_bundle(bundle, settings)

        settings.paths.papers_directory.mkdir(parents=True, exist_ok=True)
        staging = settings.paths.papers_directory / f".{storage_id}.paper2md-staging"
        if staging.exists():
            raise FileExistsError(f"publish staging path already exists: {staging}")
        shutil.copytree(bundle, staging)
        backup = publish_staging(
            staging,
            target,
            adopt_existing=adopt_existing,
            translation_filename=settings.paths.translation_filename,
        )
        state["phase"] = "published"
        state["target"] = str(target)
        if backup:
            state["backup"] = str(backup)
        save_state(state_path, state)

    if client and zotero_item:
        client.linked_attachment(str(zotero_item["key"]), str((target / "paper.pdf").resolve()))

    state["phase"] = "complete"
    save_state(state_path, state)
    retain_work(job, settings, state)
    return target


def finalize_service(job: Path, settings: Paper2mdSettings, state: dict, *, identity_decisions=None) -> str:
    """Publish through the file service; keep the job until publication and PDF registration both succeed."""
    from pathlib import PureWindowsPath
    from library import publish_bundle

    if state.get("phase") == "complete":
        retain_work(job, settings, state)
        return state["target"]
    if state.get("phase") not in {"prepared", "publishing", "published"} or state.get("adopt_existing"):
        raise ValueError("publication through the file service requires a new prepared or published job")
    client = ZoteroClient(settings.zotero) if settings.zotero.enabled else None
    if state["phase"] == "prepared":
        resolved = job / "metadata.resolved.json"
        metadata = load_metadata(resolved if resolved.exists() else job / METADATA_NAME)
        if client:
            item = main_paper_item(client, metadata, job, identity_decisions)
            metadata = merge_zotero_item(metadata, client.get_item(str(item["key"])))
            resolved.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        validate_job(job, settings)
        state["phase"] = "publishing"
        save_state(job / STATE_NAME, state)
    if state["phase"] == "publishing":
        validate_bundle(job / BUNDLE_NAME, settings)
        target = publish_bundle(job / BUNDLE_NAME, settings, state["paper_id"])
        state.update(phase="published", target=target)
        save_state(job / STATE_NAME, state)
    if client:
        metadata = load_metadata(job / "metadata.resolved.json")
        pdf = str(PureWindowsPath(state["target"]) / "paper.pdf")
        client.linked_attachment(str(metadata["indexedKey"]), pdf)
    state["phase"] = "complete"
    save_state(job / STATE_NAME, state)
    target = state["target"]
    retain_work(job, settings, state)
    return target


def status(job: Path) -> dict[str, Any]:
    state_path = job / STATE_NAME
    if not state_path.is_file():
        raise ValueError(f"missing job state: {state_path}")
    return json.loads(state_path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare", help="create or resume the mechanical work directory")
    prepare_parser.add_argument("pdf", type=Path)
    prepare_parser.add_argument("metadata", type=Path)
    prepare_parser.add_argument("--adopt-existing", action="store_true")
    validate_parser = commands.add_parser("validate", help="validate a prepared bundle without publishing")
    validate_parser.add_argument("job", type=Path)
    validate_parser.add_argument("--existing", action="store_true", help="check an existing bundle without conversion state")
    finalize_parser = commands.add_parser("finalize", help="validate and publish an agent-reviewed bundle")
    finalize_parser.add_argument("job", type=Path)
    finalize_parser.add_argument("--agent-reviewed", action="store_true")
    finalize_parser.add_argument("--identity-decisions", type=Path, help="reviewed main-paper candidate decision")
    status_parser = commands.add_parser("status", help="show saved job state")
    status_parser.add_argument("job", type=Path)
    args = parser.parse_args()

    try:
        settings = load_settings(args.settings)
        if args.command == "prepare":
            print(prepare(args.pdf, args.metadata, settings, adopt_existing=args.adopt_existing))
        elif args.command == "validate":
            print(validate_job(args.job, settings, existing=args.existing))
        elif args.command == "finalize":
            decisions = json.loads(args.identity_decisions.read_text(encoding="utf-8")) if args.identity_decisions else None
            print(finalize(args.job, settings, agent_reviewed=args.agent_reviewed, identity_decisions=decisions))
        else:
            print(json.dumps(status(args.job), ensure_ascii=False, indent=2))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
