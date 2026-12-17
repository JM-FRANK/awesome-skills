"""The .paper format: ZIP transport of one bundle, same-paper identity, and temporary retention.

Standard library only; the exported Windows service imports this module."""
import filecmp
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import time
import zipfile


def save_state(path: Path, state: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def safe_parts(value: str) -> tuple[str, ...]:
    parts = PurePosixPath(value).parts
    if (not parts or value.startswith("/") or "\\" in value
            or any(part in {".", ".."} for part in value.split("/"))):
        raise ValueError("invalid relative publication path")
    for part in parts:
        if (any(char in '<>:"|?*' or ord(char) < 32 for char in part)
                or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()):
            raise ValueError("publication path is invalid on Windows")
    return parts


def extract_bundle(archive: Path, destination: Path, translation_filename: str, *,
                   max_bytes=1024 * 1024 * 1024) -> dict:
    required = {"paper.pdf", "paper.md", "_paper-index.md", "paper-map.json"}
    if (len(safe_parts(translation_filename)) != 1 or not translation_filename.endswith(".md")
            or translation_filename in required):
        raise ValueError("invalid translation filename")
    manifest = {}
    seen = set()
    with zipfile.ZipFile(archive) as package:
        if sum(info.file_size for info in package.infolist()) > max_bytes:
            raise ValueError("expanded paper bundle exceeds size limit")
        for info in package.infolist():
            parts = safe_parts(info.filename.rstrip("/"))
            identity = "/".join(parts).casefold()
            if identity in seen:
                raise ValueError("duplicate Windows filename in archive")
            seen.add(identity)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError("bundle contains a symlink")
            if (len(parts) == 1 and parts[0] not in required | {"attachments", translation_filename}
                    or len(parts) > 1 and parts[0] != "attachments"):
                raise ValueError("bundle contains an unexpected file")
            target = destination.joinpath(*parts)
            if info.is_dir():
                if parts[0] != "attachments":
                    raise ValueError("paper files must not be directories")
                target.mkdir(parents=True, exist_ok=True)
                continue
            if parts == ("attachments",):
                raise ValueError("attachments must be a directory")
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(info) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            manifest["/".join(parts)] = info.file_size
    if not required <= manifest.keys():
        raise ValueError("bundle is incomplete")
    (destination / "attachments").mkdir(exist_ok=True)
    return manifest


RETENTION_DAYS = 60
MAX_PACKAGE_BYTES = 1024 * 1024 * 1024
REQUIRED = {"paper.pdf", "paper.md", "_paper-index.md", "paper-map.json"}


def files_in(bundle):
    for path in sorted(Path(bundle).rglob("*")):
        if is_link(path):
            raise ValueError("paper bundle contains a link")
        if path.is_file():
            name = path.relative_to(bundle).as_posix()
            safe_parts(name)
            yield name, path


def pack(bundle, archive):
    """Keep the existing bundle layout; ZIP supplies its own CRC checks."""
    paths = list(files_in(bundle))
    if not REQUIRED <= {name for name, _ in paths}:
        raise ValueError("paper bundle is incomplete")
    if sum(path.stat().st_size for _, path in paths) > MAX_PACKAGE_BYTES:
        raise ValueError("paper bundle exceeds size limit")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
        for name, path in paths:
            package.write(path, name)
    return Path(archive)


def unpack(archive, destination, translation):
    """Extract a .paper after checking its paths, names and required files."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    extract_bundle(archive, destination, translation, max_bytes=MAX_PACKAGE_BYTES)
    return destination


def same_file(left, right):
    if Path(left).samefile(right):
        return True
    # A comparison must reflect this call, including rapid edits of equal size.
    filecmp.clear_cache()
    return filecmp.cmp(left, right, shallow=False)


def mapping_identity(bundle):
    mapping = json.loads((Path(bundle) / "paper-map.json").read_text(encoding="utf-8"))
    return {key: mapping[key] for key in ("pdfPageCount", "markdownLineCount", "pages")}


def same_paper(left, right):
    return mapping_identity(left) == mapping_identity(right) and same_file(
        Path(left) / "paper.pdf", Path(right) / "paper.pdf")


def prune_temporary(root, *, exclude=(), now=None):
    """Expire entries in an explicitly temporary root after 60 inactive days."""
    root = Path(root)
    if not root.is_dir():
        return
    excluded = {Path(path).resolve() for path in exclude}
    cutoff = (time.time() if now is None else now) - RETENTION_DAYS * 86400
    for entry in root.iterdir():
        if (any(path == entry.resolve() or path.is_relative_to(entry.resolve()) for path in excluded)
                or entry.is_symlink() or entry.name.endswith(".lock") or entry.name == "README.md"):
            continue
        paths = [entry, *entry.rglob("*")] if entry.is_dir() else [entry]
        if max(path.lstat().st_mtime for path in paths) < cutoff:
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
