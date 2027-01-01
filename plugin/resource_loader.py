"""ZIP-safe resource loader working from both source checkout and Calibre .zip plugins."""

from __future__ import annotations

import os
import posixpath
import tempfile
import zipfile
from pathlib import Path

from .constants import PLUGIN_COMMIT_NAME

_PLUGIN_NAME = "XTC CREngine Output"


def _local_resources_dir() -> Path | None:
    """Return filesystem resources/ directory when running from an unpacked checkout."""
    try:
        candidate = Path(__file__).resolve().parent / "resources"
        if candidate.is_dir():
            return candidate
    except Exception:
        pass
    return None


def _locate_plugin_zip(override_zip: str | Path | None = None) -> Path | None:
    """Locate the installed Calibre plugin .zip file containing resources/."""
    if override_zip is not None:
        p = Path(override_zip)
        return p if p.is_file() else None

    # 1. Ask Calibre's plugin registry when running inside Calibre.
    try:
        from calibre.customize.ui import find_plugin

        plugin = find_plugin(_PLUGIN_NAME)
        if plugin is not None and getattr(plugin, "plugin_path", None):
            p = Path(str(plugin.plugin_path))
            if p.is_file():
                return p
    except Exception:
        pass

    # 2. Walk parents of __file__ (Calibre virtual path is /path/to/plugin.zip/submod.py).
    try:
        current = Path(__file__)
        for parent in current.parents:
            if parent.suffix.lower() == ".zip" and parent.is_file():
                return parent
    except Exception:
        pass

    return None


def _normalize_rel(rel_path: str) -> str:
    norm = posixpath.normpath(rel_path.replace("\\", "/")).lstrip("/")
    if norm.startswith("..") or "/../" in norm:
        raise ValueError(f"Invalid resource path: {rel_path!r}")
    return norm


def _cache_root(zip_path: Path) -> Path:
    stat = zip_path.stat()
    stamp = f"{stat.st_size}_{stat.st_mtime_ns}"
    base: Path | None = None
    try:
        from calibre.utils.config import cache_dir

        base = Path(cache_dir())
    except Exception:
        base = Path(tempfile.gettempdir())
    return base / f"{PLUGIN_COMMIT_NAME}_res" / stamp


def read_resource_bytes(rel_path: str, zip_path: str | Path | None = None) -> bytes:
    """Read a resource file located under resources/<rel_path>."""
    norm = _normalize_rel(rel_path)

    if zip_path is None:
        local_dir = _local_resources_dir()
        if local_dir is not None:
            target = local_dir / norm
            if not target.is_file():
                raise FileNotFoundError(f"Resource not found: {rel_path}")
            return target.read_bytes()

    zp = _locate_plugin_zip(zip_path)
    if zp is None:
        raise FileNotFoundError(
            f"Cannot locate plugin resources directory or ZIP for {rel_path!r}"
        )
    arcname = posixpath.join("resources", norm)
    with zipfile.ZipFile(zp, "r") as zf:
        try:
            return zf.read(arcname)
        except KeyError as exc:
            raise FileNotFoundError(f"Resource {arcname!r} not found in {zp}") from exc


def list_resources(
    subdir: str,
    suffixes: tuple[str, ...] | None = None,
    zip_path: str | Path | None = None,
) -> list[str]:
    """List file names directly inside resources/<subdir>, sorted alphabetically."""
    norm = _normalize_rel(subdir).strip("/")
    suffix_filter = tuple(s.lower() for s in suffixes) if suffixes else None

    def _matches(name: str) -> bool:
        if not name or "/" in name:
            return False
        if suffix_filter is not None:
            return name.lower().endswith(suffix_filter)
        return True

    if zip_path is None:
        local_dir = _local_resources_dir()
        if local_dir is not None:
            target = local_dir / norm
            if not target.is_dir():
                return []
            return sorted(p.name for p in target.iterdir() if p.is_file() and _matches(p.name))

    zp = _locate_plugin_zip(zip_path)
    if zp is None:
        return []
    prefix = f"resources/{norm}/" if norm else "resources/"
    names: list[str] = []
    with zipfile.ZipFile(zp, "r") as zf:
        for entry in zf.namelist():
            if not entry.startswith(prefix):
                continue
            rest = entry[len(prefix) :]
            if _matches(rest):
                names.append(rest)
    return sorted(names)


def materialize_resource(rel_path: str, zip_path: str | Path | None = None) -> Path:
    """Return a real readable filesystem path for resources/<rel_path>.

    Returns the checkout path directly when unpacked; extracts once into a
    version-stamped cache directory when running from a Calibre plugin .zip.
    """
    norm = _normalize_rel(rel_path)

    if zip_path is None:
        local_dir = _local_resources_dir()
        if local_dir is not None:
            target = local_dir / norm
            if not target.is_file():
                raise FileNotFoundError(f"Resource not found: {rel_path}")
            return target

    zp = _locate_plugin_zip(zip_path)
    if zp is None:
        raise FileNotFoundError(
            f"Cannot locate plugin resources directory or ZIP for {rel_path!r}"
        )

    dest = _cache_root(zp) / norm
    if dest.is_file() and dest.stat().st_size > 0:
        return dest

    data = read_resource_bytes(norm, zip_path=zp)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest = dest.with_suffix(dest.suffix + f".{os.getpid()}.tmp")
    tmp_dest.write_bytes(data)
    try:
        os.replace(tmp_dest, dest)
    except OSError:
        if dest.is_file() and dest.stat().st_size > 0:
            tmp_dest.unlink(missing_ok=True)
            return dest
        raise
    return dest
