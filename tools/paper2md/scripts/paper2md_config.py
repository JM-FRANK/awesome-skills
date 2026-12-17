"""Validated access to the single paper2md TOML configuration interface."""

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
import tomllib
import os


@dataclass(frozen=True)
class RuntimeSettings:
    mode: str


@dataclass(frozen=True)
class PathSettings:
    vault_root: Path
    papers_vault_path: str
    work: Path
    schema: Path
    pandoc: str
    translation_filename: str = "translation.md"

    @property
    def papers_directory(self) -> Path:
        return self.vault_root.joinpath(*PurePosixPath(self.papers_vault_path).parts)


@dataclass(frozen=True)
class ZoteroSettings:
    enabled: bool
    transport: str
    api_base: str
    user_id: int
    write_enabled: bool
    app_name: str
    write_key: str
    metadata_mode: str = "hybrid"
    reference_collection: str = "References"
    service_url: str = ""
    service_token: str = ""
    service_timeout_seconds: int = 120


@dataclass(frozen=True)
class BridgeSettings:
    """The Windows file service of runtime.mode = wsl-service."""
    token: str = ""
    windows_vault_root: str = ""
    timeout_seconds: int = 120
    service_url: str = "http://127.0.0.1:23121"


@dataclass(frozen=True)
class ParserSettings:
    engine: str = "mineru"
    pdf2md_root: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2] / "pdf2md")


@dataclass(frozen=True)
class Paper2mdSettings:
    source: Path
    runtime: RuntimeSettings
    paths: PathSettings
    zotero: ZoteroSettings
    bridge: BridgeSettings = field(default_factory=BridgeSettings)
    parser: ParserSettings = field(default_factory=ParserSettings)


def resolved_path(value: str, base: Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def validate_service_url(value: str):
    from urllib.parse import urlsplit
    import ipaddress
    parsed = urlsplit(value)
    try:
        address = ipaddress.ip_address(parsed.hostname or "")
    except ValueError:
        raise ValueError("bridge.service_url requires an IPv4 loopback/private host address") from None
    if (parsed.scheme != "http" or address.version != 4 or not (address.is_private or address.is_loopback)
            or address.is_unspecified or address.is_multicast or not parsed.port
            or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password):
        raise ValueError("bridge.service_url must be http://<private IPv4>:<port>")
    return parsed


def load_settings(path: Path) -> Paper2mdSettings:
    source = path.resolve()
    raw = tomllib.loads(source.read_text(encoding="utf-8"))
    try:
        runtime = raw["runtime"]
        paths = raw["paths"]
        zotero = raw["zotero"]
    except KeyError as error:
        raise ValueError(f"missing settings table: {error.args[0]}") from error

    mode = runtime.get("mode")
    if mode not in {"native", "wsl-service"}:
        raise ValueError("invalid runtime.mode")
    transport = zotero.get("transport")
    if transport not in {"local-http", "windows-service"}:
        raise ValueError("invalid zotero.transport")
    if (mode == "wsl-service") != (transport == "windows-service"):
        raise ValueError("wsl-service requires windows-service transport")

    bridge_raw = raw.get("bridge", {})
    bridge = BridgeSettings(
        token=str(bridge_raw.get("token", "")),
        windows_vault_root=str(bridge_raw.get("windows_vault_root", "")),
        timeout_seconds=int(bridge_raw.get("timeout_seconds", 120)),
        service_url=str(bridge_raw.get("service_url", "http://127.0.0.1:23121")).rstrip("/"),
    )
    if mode == "wsl-service":
        if len(bridge.token) < 32 or bridge.timeout_seconds < 1:
            raise ValueError("bridge requires a token of at least 32 characters and a positive timeout")
        if not PureWindowsPath(bridge.windows_vault_root).is_absolute():
            raise ValueError("bridge.windows_vault_root must be an absolute Windows path")
        validate_service_url(bridge.service_url)

    output = paths.get("papers_vault_path")
    if not isinstance(output, str) or not output:
        raise ValueError("paths.papers_vault_path must be a non-empty Vault Path")
    output_path = PurePosixPath(output)
    if output_path.is_absolute() or ".." in output_path.parts or "\\" in output:
        raise ValueError("paths.papers_vault_path must be relative, use '/', and contain no '..'")

    translation_filename = paths.get("translation_filename", "translation.md")
    if (
        not isinstance(translation_filename, str)
        or not translation_filename
        or translation_filename in {".", ".."}
        or "/" in translation_filename
        or "\\" in translation_filename
        or not translation_filename.endswith(".md")
        or translation_filename in {"paper.md", "_paper-index.md"}
    ):
        raise ValueError("paths.translation_filename must be a non-reserved Markdown filename")

    base = source.parent
    parser_raw = raw.get("parser", {})
    if not isinstance(parser_raw, dict):
        raise ValueError("parser must be a settings table")
    defaults = ParserSettings()
    parser = ParserSettings(
        engine=str(parser_raw.get("engine", defaults.engine)),
        pdf2md_root=resolved_path(os.environ.get("PDF2MD_ROOT", str(parser_raw.get("pdf2md_root", "../pdf2md"))), base),
    )
    if parser.engine not in {"mineru", "marker"}:
        raise ValueError("parser.engine must be mineru or marker")
    vault_root = resolved_path(paths["vault_root"], base)
    work = resolved_path(paths["work"], base)
    schema = resolved_path(paths["schema"], base)
    try:
        work.relative_to(vault_root)
    except ValueError:
        pass
    else:
        raise ValueError("paths.work must be outside the Obsidian Vault")

    enabled = zotero.get("enabled")
    write_enabled = zotero.get("write_enabled")
    if not isinstance(enabled, bool) or not isinstance(write_enabled, bool):
        raise ValueError("zotero.enabled and zotero.write_enabled must be booleans")
    if write_enabled and not enabled:
        raise ValueError("zotero.write_enabled requires zotero.enabled")
    api_base = str(zotero.get("api_base", "")).rstrip("/")
    if api_base not in {"http://localhost:23119/api", "http://127.0.0.1:23119/api"}:
        raise ValueError("zotero.api_base must be the local Zotero API on port 23119")
    metadata_mode = str(zotero.get("metadata_mode", "hybrid"))
    if metadata_mode not in {"bib", "hybrid"}:
        raise ValueError("zotero.metadata_mode must be bib or hybrid")
    reference_collection = str(zotero.get("reference_collection", "References")).strip()
    if not reference_collection or "/" in reference_collection or "\\" in reference_collection:
        raise ValueError("zotero.reference_collection must be one top-level collection name")

    return Paper2mdSettings(
        source=source,
        runtime=RuntimeSettings(mode=mode),
        paths=PathSettings(
            vault_root=vault_root,
            papers_vault_path=output,
            work=work,
            schema=schema,
            pandoc=str(resolved_path(paths["pandoc"], base)) if "/" in paths["pandoc"] or "\\" in paths["pandoc"] else str(paths["pandoc"]),
            translation_filename=translation_filename,
        ),
        zotero=ZoteroSettings(
            enabled=enabled,
            transport=transport,
            api_base=api_base,
            user_id=int(zotero.get("user_id", 0)),
            write_enabled=write_enabled,
            app_name=str(zotero.get("app_name", "paper2md")),
            write_key=str(zotero.get("write_key", "")),
            metadata_mode=metadata_mode,
            reference_collection=reference_collection,
            service_url=bridge.service_url,
            service_token=bridge.token,
            service_timeout_seconds=bridge.timeout_seconds,
        ),
        bridge=bridge,
        parser=parser,
    )
