"""Font discovery and registration helpers for crengine-ng WASM."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .resource_loader import list_resources, materialize_resource

SUPPORTED_FONT_EXTS: tuple[str, ...] = (".ttf", ".otf", ".ttc")


@dataclass(frozen=True)
class FontFileEntry:
    """Single font file staged for registration inside crengine-ng."""

    filename: str
    path: Path


def get_bundled_fallback_fonts() -> list[FontFileEntry]:
    """Return bundled DejaVu Serif fallback font files."""
    entries: list[FontFileEntry] = []
    for name in list_resources("fonts", SUPPORTED_FONT_EXTS):
        try:
            path = materialize_resource(f"fonts/{name}")
            entries.append(FontFileEntry(filename=name, path=path))
        except FileNotFoundError:
            continue
    return entries


def list_system_font_families() -> list[str]:
    """Return sorted font family names discovered by Calibre's font_scanner."""
    families: set[str] = {"DejaVu Serif"}
    try:
        from calibre.utils.fonts.scanner import font_scanner

        for entry in font_scanner.find_font_families():
            if entry:
                families.add(str(entry))
    except Exception:
        pass
    return sorted(families, key=str.lower)


def find_family_font_files(family: str) -> list[FontFileEntry]:
    """Find Regular/Bold/Italic/BoldItalic font files for a system font family."""
    target = (family or "").strip()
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

    Always includes bundled DejaVu Serif as a safe fallback for Cyrillic/Latin
    glyphs and status text.
    """
    staged: dict[str, FontFileEntry] = {}
    chosen_face = "DejaVu Serif"

    # 1. Explicit custom TTF/OTF/TTC file has highest priority.
    if custom_font_path:
        custom = Path(custom_font_path).expanduser()
        if custom.is_file() and custom.suffix.lower() in SUPPORTED_FONT_EXTS:
            # Also pick up sibling style variants (e.g. Foo-Bold.ttf) in the same folder? No, keep
            # explicit file predictable and fast; family picker handles multi-weight discovery.
            staged[custom.name] = FontFileEntry(filename=f"custom_{custom.name}", path=custom)
            chosen_face = (font_family or "").strip() or custom.stem
        else:
            chosen_face = (font_family or "").strip() or "DejaVu Serif"
    elif font_family and font_family.strip().lower() not in ("", "default", "dejavu serif"):
        family_entries = find_family_font_files(font_family)
        if family_entries:
            for entry in family_entries:
                staged[entry.filename] = FontFileEntry(
                    filename=f"sys_{entry.filename}", path=entry.path
                )
            chosen_face = font_family.strip()

    # 2. Always include bundled fallback fonts.
    for entry in get_bundled_fallback_fonts():
        staged.setdefault(entry.filename, entry)

    return chosen_face, list(staged.values())
