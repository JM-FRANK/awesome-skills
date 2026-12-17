#!/usr/bin/env python3
"""Library access in every setup: retrieve, update and import published papers; pack and unpack .paper files."""
import argparse
from pathlib import Path
import shutil
import tempfile

from paper2md_config import load_settings
from paper_bundle import pack, prune_temporary, safe_parts, unpack


def library_for(settings):
    """The papers folder as a local directory, or the file service where the setup has no local access."""
    if settings.runtime.mode == "wsl-service":
        from service_client import ServiceLibrary
        return ServiceLibrary(settings)
    from paper_library import Library
    settings.paths.work.mkdir(parents=True, exist_ok=True)
    return Library(settings.paths.vault_root, settings.paths.papers_vault_path, settings.paths.work,
                   settings.paths.translation_filename)


def basename(paper_id):
    if len(safe_parts(paper_id)) != 1:
        raise ValueError("paper ID must be a basename")
    return paper_id


def publish_bundle(bundle, settings, paper_id):
    archive = pack(bundle, bundle.parent / (paper_id + ".paper"))
    return library_for(settings).publish(paper_id, archive)["target"]


def retrieve(settings, paper_id, retrieve_root=None):
    root = Path(retrieve_root) if retrieve_root else settings.paths.work / "retrieved"
    archive = root / (basename(paper_id) + ".paper")
    root.mkdir(parents=True, exist_ok=True)
    if archive.exists():
        raise FileExistsError(f"paper package already exists: {archive}")
    data = library_for(settings).snapshot(paper_id)
    # Unpacking checks ZIP CRCs and the bundle structure before the file is kept.
    with tempfile.TemporaryDirectory(dir=root) as temp:
        temporary = Path(temp) / archive.name
        temporary.write_bytes(data)
        unpack(temporary, Path(temp) / "bundle", settings.paths.translation_filename)
        temporary.rename(archive)
    return archive


def relocated(bundle, settings, paper_id):
    """Point the index and map at this library's Vault paths, then validate."""
    from paper2md_cli import validate_bundle
    from update_paper_index import update_index
    from generate_map import relocate_map
    directory = settings.paths.papers_vault_path + "/" + paper_id
    update_index(bundle, settings.paths.vault_root, {}, vault_directory=directory,
                 translation_filename=settings.paths.translation_filename)
    relocate_map(bundle, directory)
    validate_bundle(bundle, settings, require_citations=False)
    return bundle


def import_paper(settings, archive, *, paper_id=None):
    archive = Path(archive)
    identity = basename(paper_id or archive.stem)
    settings.paths.work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=settings.paths.work) as temp:
        bundle = unpack(archive, Path(temp) / "bundle", settings.paths.translation_filename)
        return publish_bundle(relocated(bundle, settings, identity), settings, identity)


def update(settings, source, *, approved=False, agent_reviewed=False, translation_only=False, paper_id=None):
    if not (approved or translation_only) or not agent_reviewed:
        raise ValueError("updates require --agent-reviewed and either --publish-translation or --approve-update")
    source = Path(source)
    settings.paths.work.mkdir(parents=True, exist_ok=True)
    prune_temporary(settings.paths.work, exclude=(source, source.parent))
    with tempfile.TemporaryDirectory(dir=settings.paths.work) as temp:
        if source.is_file():
            bundle = unpack(source, Path(temp) / "bundle", settings.paths.translation_filename)
            identity = paper_id or source.stem
        else:
            bundle = source / "bundle" if (source / "bundle").is_dir() else source
            identity = paper_id or (source.parent.name if bundle == source and source.name == "bundle" else source.name)
        identity = basename(identity)
        archive = pack(relocated(bundle, settings, identity), Path(temp) / (identity + ".paper"))
        metadata = {"approved": True, "translation_only": translation_only}
        return library_for(settings).update(identity, archive, metadata)["target"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("retrieve", "unpack", "pack", "import", "update", "cleanup"))
    parser.add_argument("target", nargs="?")
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    parser.add_argument("--output", type=Path, help="pack: the .paper to write; unpack: the directory to create")
    parser.add_argument("--retrieve-root", type=Path, help="retrieve: save the .paper in this directory")
    parser.add_argument("--paper-id", help="import, update: the paper ID when the file name differs")
    parser.add_argument("--approve-update", action="store_true", help="update: the user approved this change")
    parser.add_argument("--publish-translation", action="store_true", help="update: replace only the translation and the index")
    parser.add_argument("--agent-reviewed", action="store_true")
    args = parser.parse_args()
    settings = load_settings(args.settings)
    if args.command == "cleanup":
        prune_temporary(settings.paths.work)
        return
    if not args.target:
        parser.error(args.command + " requires a target")
    target = Path(args.target)
    if args.command == "retrieve":
        print(retrieve(settings, args.target, args.retrieve_root))
    elif args.command == "import":
        print(import_paper(settings, target, paper_id=args.paper_id))
    elif args.command == "pack":
        print(pack(target, args.output or target.with_suffix(".paper")))
    elif args.command == "unpack":
        output = args.output or target.with_suffix("")
        if output.exists():
            parser.error("unpack destination already exists")
        try:
            print(unpack(target, output, settings.paths.translation_filename))
        except Exception:
            shutil.rmtree(output, ignore_errors=True)
            raise
    else:
        print(update(settings, target, approved=args.approve_update, agent_reviewed=args.agent_reviewed,
                     translation_only=args.publish_translation, paper_id=args.paper_id))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error))
