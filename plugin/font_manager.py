"""Font discovery and registration helpers for crengine-ng WASM."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .constants import (
    BUNDLED_FONT_FAMILIES,
    BUNDLED_FONT_SUFFIX,
    DEFAULT_FONT_FAMILY,
)
from .resource_loader import list_resources, materialize_resource

SUPPORTED_FONT_EXTS: tuple[str, ...] = (".ttf", ".otf", ".ttc")


@dataclass(frozen=True)
class FontFileEntry:
    """Single font file staged for registration inside crengine-ng."""

    filename: str
    path: Path
    preloaded: bool = False


def normalize_font_family_name(family: str | None) -> str:
    """Strip whitespace and any trailing built-in display suffix."""
    text = (family or "").strip()
    if not text:
        return ""
    if text.lower().endswith(BUNDLED_FONT_SUFFIX.lower()):
        text = text[: -len(BUNDLED_FONT_SUFFIX)].rstrip()
    return text


def match_bundled_font_family(family: str | None) -> str | None:
    """Return canonical bundled family name if *family* matches one, else None."""
    normalized = normalize_font_family_name(family)
    if not normalized:
        return None
    target = normalized.lower()
    for bundled in BUNDLED_FONT_FAMILIES:
        if bundled.lower() == target:
            return bundled
    return None


def get_bundled_fallback_fonts() -> list[FontFileEntry]:
    """Return all bundled font files pre-registered on WASM startup."""
    entries: list[FontFileEntry] = []
    for name in list_resources("fonts", SUPPORTED_FONT_EXTS):
        try:
            path = materialize_resource(f"fonts/{name}")
            entries.append(FontFileEntry(filename=name, path=path, preloaded=True))
        except FileNotFoundError:
            continue
    return entries


def list_font_family_choices() -> tuple[list[str], list[str]]:
    """Return (bundled_families, deduplicated_sorted_system_families)."""
    bundled = list(BUNDLED_FONT_FAMILIES)
    bundled_lower = {name.lower() for name in bundled}
    system: dict[str, str] = {}
    try:
        from calibre.utils.fonts.scanner import font_scanner

        for entry in font_scanner.find_font_families():
            name = str(entry).strip() if entry else ""
            if not name:
                continue
            key = name.lower()
            if key not in bundled_lower and key not in system:
                system[key] = name
    except Exception:
        pass
    return bundled, sorted(system.values(), key=str.lower)


def list_system_font_families() -> list[str]:
    """Return bundled families followed by sorted non-duplicate system families."""
    bundled, system = list_font_family_choices()
    return bundled + system


def find_family_font_files(family: str) -> list[FontFileEntry]:
    """Find Regular/Bold/Italic/BoldItalic font files for a system font family."""
    target = normalize_font_family_name(family)
    if not target:
        return []

    found: dict[str, FontFileEntry] = {}
    try:
        from calibre.utils.fonts.scanner import font_scanner

        for font_info in font_scanner.fonts_for_family(target):
            raw_path = font_info.get("path")
            if not raw_path:
                continue
            p = Path(str(raw_path))
            if p.is_file() and p.suffix.lower() in SUPPORTED_FONT_EXTS:
                found[str(p.resolve())] = FontFileEntry(filename=p.name, path=p)
    except Exception:
        pass

    return list(found.values())


def resolve_font_selection(
    font_family: str | None = None,
    custom_font_path: str | None = None,
) -> tuple[str, list[FontFileEntry]]:
    """Resolve effective CREngine font face name and font files to register.

    Always includes all bundled fonts (marked ``preloaded=True``) so fallback
    glyphs and curated families are available without redundant re-uploads.
    """
    staged: dict[str, FontFileEntry] = {}
    chosen_face = DEFAULT_FONT_FAMILY

    # 1. Explicit custom TTF/OTF/TTC file has highest priority.
    if custom_font_path:
        custom = Path(custom_font_path).expanduser()
        if custom.is_file() and custom.suffix.lower() in SUPPORTED_FONT_EXTS:
            staged[custom.name] = FontFileEntry(
                filename=f"custom_{custom.name}", path=custom, preloaded=False
            )
            chosen_face = normalize_font_family_name(font_family) or custom.stem
        else:
            req = normalize_font_family_name(font_family)
            chosen_face = req or DEFAULT_FONT_FAMILY
    else:
        req = normalize_font_family_name(font_family)
        if not req or req.lower() == "default":
            chosen_face = DEFAULT_FONT_FAMILY
        else:
            bundled = match_bundled_font_family(req)
            if bundled is not None:
                # Never let a partial OS install shadow the bundled 4-weight family.
                chosen_face = bundled
            else:
                family_entries = find_family_font_files(req)
                if family_entries:
                    for entry in family_entries:
                        staged[entry.filename] = FontFileEntry(
                            filename=f"sys_{entry.filename}",
                            path=entry.path,
                            preloaded=False,
                        )
                    chosen_face = req

    # 2. Always include bundled pre-registered fonts.
    for entry in get_bundled_fallback_fonts():
        staged.setdefault(entry.filename, entry)

    return chosen_face, list(staged.values())
