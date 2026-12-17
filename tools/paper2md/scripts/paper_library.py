"""Library access on a local papers folder. Standard library only; the Windows service imports it."""
import json
from pathlib import Path
import shutil
import tempfile
import threading

from paper_bundle import files_in, is_link, pack, safe_parts, same_paper, unpack


class Conflict(ValueError):
    pass


class Library:
    """Publish, snapshot and update bundles in one papers folder on this machine."""

    def __init__(self, root: Path, papers_path: str, cache: Path, translation: str):
        if not root.is_dir():
            raise ValueError("Vault root must already exist")
        self.root = root.resolve()
        self.papers = self.root.joinpath(*safe_parts(papers_path))
        self.papers.resolve().relative_to(self.root)
        cursor = self.papers
        while cursor != self.root:
            if is_link(cursor):
                raise ValueError("papers path must not pass through a link or junction")
            cursor = cursor.parent
        self.cache = cache
        cache.mkdir(parents=True, exist_ok=True)
        self.translation = translation
        self.lock = threading.RLock()

    def target(self, paper_id):
        if is_link(self.root):
            raise ValueError("Vault root changed to a link or junction")
        self.papers.resolve().relative_to(self.root)
        cursor = self.papers
        while cursor != self.root:
            if is_link(cursor):
                raise ValueError("papers path changed to a link or junction")
            cursor = cursor.parent
        parts = safe_parts(paper_id)
        if len(parts) != 1:
            raise ValueError("paper ID must be one basename")
        target = self.papers / parts[0]
        target.resolve().relative_to(self.papers.resolve())
        if is_link(target):
            raise ValueError("paper directory must not be a symlink")
        return target

    def file(self, target, name):
        path = target.joinpath(*safe_parts(name))
        path.resolve().relative_to(target.resolve())
        cursor = path
        while cursor != target:
            if is_link(cursor):
                raise ValueError("paper paths must not contain links or junctions")
            cursor = cursor.parent
        return path

    def snapshot(self, paper_id):
        with self.lock:
            target = self.target(paper_id)
            if not target.is_dir():
                raise FileNotFoundError("paper has not been published")
            with tempfile.TemporaryDirectory(dir=self.cache) as temp:
                archive = pack(target, Path(temp) / (paper_id + ".paper"))
                return archive.read_bytes()

    def publish(self, paper_id, archive):
        with self.lock:
            target = self.target(paper_id)
            self.papers.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".paper2md-", dir=self.papers) as temp:
                staging = unpack(archive, Path(temp) / "bundle", self.translation)
                self.validate_mapping(staging)
                if target.exists():
                    if same_paper(staging, target):
                        return {"paper_id": paper_id, "target": str(target)}
                    raise Conflict("destination contains a different PDF or page mapping")
                staging.rename(target)
            return {"paper_id": paper_id, "target": str(target)}

    def validate_mapping(self, bundle):
        mapping = json.loads((bundle / "paper-map.json").read_text(encoding="utf-8"))
        lines = len((bundle / "paper.md").read_bytes().splitlines())
        if mapping["markdownLineCount"] != lines:
            raise ValueError("paper.md physical line count differs from mapping")
        if (bundle / self.translation).is_file():
            if len((bundle / self.translation).read_bytes().splitlines()) != lines:
                raise ValueError("translation physical line count differs from paper.md")

    def update(self, paper_id, archive, metadata):
        if metadata.get("approved") is not True:
            raise ValueError("updates require explicit approval")
        with self.lock:
            target = self.target(paper_id)
            if not target.is_dir():
                raise FileNotFoundError("paper is not published")
            with tempfile.TemporaryDirectory(dir=self.cache) as temp:
                incoming = unpack(archive, Path(temp) / "bundle", self.translation)
                self.validate_mapping(incoming)
                if not same_paper(incoming, target):
                    raise Conflict("update requires the same PDF and page mapping")
                names = [name for name, _ in files_in(incoming)]
                if metadata.get("translation_only"):
                    if not (incoming / self.translation).is_file():
                        raise ValueError("translation is missing")
                    names = [self.translation, "_paper-index.md"]
                for name in names:
                    source = incoming / name
                    destination = self.file(target, name)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    temporary = destination.with_name(destination.name + ".paper2md-update")
                    try:
                        shutil.copy2(source, temporary)
                        temporary.replace(destination)
                    finally:
                        temporary.unlink(missing_ok=True)
            return {"paper_id": paper_id, "target": str(target), "updated": names}
