"""Unit tests for bundled font discovery, normalization, and selection."""

from __future__ import annotations

import sys
import types
from pathlib import Path

from plugin.constants import (
    BUNDLED_FONT_FAMILIES,
    BUNDLED_FONT_SUFFIX,
    DEFAULT_FONT_FAMILY,
)
from plugin.font_manager import (
    list_font_family_choices,
    list_system_font_families,
    match_bundled_font_family,
    normalize_font_family_name,
    resolve_font_selection,
)


def _install_fake_font_scanner(
    monkeypatch,
    families: list[str],
    files_by_family: dict[str, list[str]],
) -> None:
    calibre_mod = types.ModuleType("calibre")
    utils_mod = types.ModuleType("calibre.utils")
    fonts_mod = types.ModuleType("calibre.utils.fonts")
    scanner_mod = types.ModuleType("calibre.utils.fonts.scanner")

    class FakeScanner:
        def find_font_families(self) -> list[str]:
            return list(families)

        def fonts_for_family(self, family: str) -> list[dict[str, str]]:
            return [{"path": p} for p in files_by_family.get(family, [])]

    scanner_mod.font_scanner = FakeScanner()
    monkeypatch.setitem(sys.modules, "calibre", calibre_mod)
    monkeypatch.setitem(sys.modules, "calibre.utils", utils_mod)
    monkeypatch.setitem(sys.modules, "calibre.utils.fonts", fonts_mod)
    monkeypatch.setitem(sys.modules, "calibre.utils.fonts.scanner", scanner_mod)


def test_normalize_and_match_bundled_names() -> None:
    assert normalize_font_family_name("  Literata  ") == "Literata"
    assert normalize_font_family_name(f"Bitter Pro{BUNDLED_FONT_SUFFIX}") == "Bitter Pro"
    assert normalize_font_family_name("ibm plex sans (built-in)") == "ibm plex sans"
    assert normalize_font_family_name(None) == ""

    assert match_bundled_font_family("literata") == "Literata"
    assert match_bundled_font_family(f"Source Serif 4{BUNDLED_FONT_SUFFIX}") == "Source Serif 4"
    assert match_bundled_font_family("bitter pro") == "Bitter Pro"
    assert match_bundled_font_family("Bookerly") is None


def test_list_font_family_choices_deduplicates_bundled(monkeypatch) -> None:
    _install_fake_font_scanner(
        monkeypatch,
        ["Georgia", "literata", "Bookerly", "DejaVu Serif", "Charter", "georgia", ""],
        {},
    )
    bundled, system = list_font_family_choices()
    assert bundled == list(BUNDLED_FONT_FAMILIES)
    assert system == ["Bookerly", "Charter", "Georgia"]
    assert list_system_font_families() == bundled + system


def test_resolve_font_selection_defaults_and_bundled(monkeypatch, tmp_path: Path) -> None:
    fake_os_literata = tmp_path / "PartialLiterata.ttf"
    fake_os_literata.write_bytes(b"fake")
    _install_fake_font_scanner(
        monkeypatch,
        ["Literata", "Bookerly"],
        {"Literata": [str(fake_os_literata)]},
    )

    face, entries = resolve_font_selection(None, None)
    assert face == DEFAULT_FONT_FAMILY == "Literata"
    assert len(entries) == 20
    assert all(e.preloaded for e in entries)

    # Bundled font with display suffix must resolve to canonical name and ignore OS shadow.
    face, entries = resolve_font_selection(f"literata{BUNDLED_FONT_SUFFIX}", None)
    assert face == "Literata"
    assert not any(e.filename.startswith("sys_") for e in entries)
    assert all(e.preloaded for e in entries)


def test_resolve_font_selection_system_custom_and_unknown(monkeypatch, tmp_path: Path) -> None:
    sys_font = tmp_path / "Bookerly-Regular.ttf"
    sys_font.write_bytes(b"sys")
    custom_font = tmp_path / "MyReaderFont.otf"
    custom_font.write_bytes(b"custom")
    _install_fake_font_scanner(
        monkeypatch,
        ["Bookerly"],
        {"Bookerly": [str(sys_font)]},
    )

    # Installed system font stages non-preloaded entry alongside preloaded bundled fonts.
    face, entries = resolve_font_selection("Bookerly", None)
    assert face == "Bookerly"
    sys_entries = [e for e in entries if e.filename == "sys_Bookerly-Regular.ttf"]
    assert len(sys_entries) == 1
    assert sys_entries[0].preloaded is False
    assert sum(1 for e in entries if e.preloaded) == 20

    # Custom font overrides family selection and marks entry non-preloaded.
    face, entries = resolve_font_selection("Literata", str(custom_font))
    assert face == "Literata"
    custom_entries = [e for e in entries if e.filename == "custom_MyReaderFont.otf"]
    assert len(custom_entries) == 1
    assert custom_entries[0].preloaded is False

    # Custom font without family name falls back to file stem.
    face, _ = resolve_font_selection("", str(custom_font))
    assert face == "MyReaderFont"

    # Unknown missing font falls back to default Literata.
    face, entries = resolve_font_selection("NonExistentFontXYZ", None)
    assert face == DEFAULT_FONT_FAMILY
    assert all(e.preloaded for e in entries)
