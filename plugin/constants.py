"""Shared constants, device presets, and option defaults for calibre-xtc-crengine."""

from __future__ import annotations

from dataclasses import dataclass

PLUGIN_VERSION = (0, 1, 0)
PLUGIN_COMMIT_NAME = "xtc_crengine_output"

MIN_DIMENSION = 64
MAX_DIMENSION = 4096


@dataclass(frozen=True)
class DevicePreset:
    """Display geometry preset for an Xteink e-reader or custom screen."""

    key: str
    label: str
    width: int
    height: int
    ppi: int


DEVICE_PRESETS: dict[str, DevicePreset] = {
    "xteink-x3": DevicePreset(
        key="xteink-x3",
        label="Xteink X3 (528x792, 259 PPI)",
        width=528,
        height=792,
        ppi=259,
    ),
    "xteink-x4": DevicePreset(
        key="xteink-x4",
        label="Xteink X4 (480x800, 220 PPI)",
        width=480,
        height=800,
        ppi=220,
    ),
    "custom": DevicePreset(
        key="custom",
        label="Custom",
        width=480,
        height=800,
        ppi=220,
    ),
}

OUTPUT_MODES: tuple[str, ...] = ("xtc", "xtch")
ORIENTATIONS: tuple[str, ...] = (
    "portrait",
    "portrait-inverted",
    "landscape-right",
    "landscape-left",
)
TEXT_ALIGNMENTS: tuple[str, ...] = ("justify", "left", "right", "center", "book")
HYPHENATION_MODES: tuple[str, ...] = (
    "auto",
    "off",
    "algorithmic",
    "ru-ru",
    "en-us",
    "en-gb",
    "ru-ru,en-us",
    "uk",
    "de-1996",
    "fr",
    "es",
    "pl",
    "it",
)
DITHER_MODES: tuple[str, ...] = (
    "floyd-steinberg",
    "atkinson",
    "ordered",
    "threshold",
    "crengine-images-only",
)
DITHER_MODE_DESCRIPTIONS: dict[str, str] = {
    "floyd-steinberg": (
        "Smooth error diffusion — best all-round balance for covers, illustrations, and text."
    ),
    "atkinson": "Crisper, higher-contrast diffusion with cleaner whites (classic e-ink look).",
    "ordered": (
        "Fast 4x4 Bayer pattern — no random grain, but shows a subtle crosshatch texture."
    ),
    "threshold": (
        "Hard cutoff without dithering — sharpest text edges, harsher gradients in images."
    ),
    "crengine-images-only": (
        "Hard threshold on text pages (sharpest fonts), Floyd-Steinberg dithering on covers."
    ),
}
PROGRESS_POSITIONS: tuple[str, ...] = ("bottom", "top")
COVER_FIT_MODES: tuple[str, ...] = ("contain", "cover")
FOOTNOTE_MODES: tuple[str, ...] = ("bottom", "inline", "after-paragraph", "off")
FOOTNOTE_MODE_LABELS: dict[str, str] = {
    "bottom": "Bottom of page",
    "inline": "Inline (in brackets)",
    "after-paragraph": "Block after paragraph",
    "off": "Off (end of book)",
}

# Debug/temporary options excluded when saving global defaults for all books.
NON_GLOBAL_OPTIONS: frozenset[str] = frozenset(
    {
        "xtc_debug_dir",
        "xtc_max_pages",
        "xtc_start_spine",
    }
)

# Default option values
DEFAULT_DEVICE = "xteink-x4"
DEFAULT_WIDTH = 480
DEFAULT_HEIGHT = 800
DEFAULT_OUTPUT_MODE = "xtc"
DEFAULT_ORIENTATION = "portrait"

# Curated fonts bundled in resources/fonts/ (exact CREngine face names).
BUNDLED_FONT_FAMILIES: tuple[str, ...] = (
    "Literata",
    "Source Serif 4",
    "Bitter Pro",
    "IBM Plex Sans",
    "DejaVu Serif",
)
BUNDLED_FONT_SUFFIX = " (Built-in)"
DEFAULT_FONT_FAMILY = "Literata"
FALLBACK_FONT_FAMILY = "DejaVu Serif"

DEFAULT_FONT_SIZE = 26
DEFAULT_FONT_WEIGHT = 400
DEFAULT_FONT_GAMMA = 1.0
DEFAULT_LINE_HEIGHT = 120
DEFAULT_MARGIN_LEFT = 16
DEFAULT_MARGIN_TOP = 16
DEFAULT_MARGIN_RIGHT = 16
DEFAULT_MARGIN_BOTTOM = 16
DEFAULT_TEXT_ALIGN = "justify"
DEFAULT_HYPHENATION = "auto"
DEFAULT_FOOTNOTES = True
DEFAULT_FOOTNOTE_MODE = "bottom"
DEFAULT_IGNORE_PUBLISHER_FONT_SIZE = True

DEFAULT_DITHER_MODE = "floyd-steinberg"
DEFAULT_DITHER_STRENGTH = 0.7
DEFAULT_DARK_MODE = False
DEFAULT_DARK_MODE_INVERT_COVER = False

DEFAULT_INCLUDE_COVER = True
DEFAULT_COVER_FIT = "contain"
DEFAULT_KEEP_COVER_PORTRAIT = True

DEFAULT_SHOW_PAGE_NUMBER = True
DEFAULT_SHOW_CHAPTER_PROGRESS = False
DEFAULT_SHOW_CHAPTER_NUMBER = False
DEFAULT_SHOW_CHAPTER_TITLE = False
DEFAULT_PROGRESS_PERCENTAGE = False
DEFAULT_SHOW_PROGRESS_BAR = True
DEFAULT_PROGRESS_BAR_TICKS = True
DEFAULT_PROGRESS_POSITION = "bottom"
DEFAULT_PROGRESS_HEIGHT = 0  # 0 = auto-fit enabled status bar elements
DEFAULT_PROGRESS_FONT_SIZE = 14

DEFAULT_CLEAN_EPUB_CSS = False


def resolve_device_dimensions(device: str, width: int, height: int) -> tuple[int, int]:
    """Resolve physical screen dimensions for a device preset or custom size.

    Known non-custom presets always override manual width/height values.
    """
    if device != "custom":
        preset = DEVICE_PRESETS.get(device)
        if preset is None:
            valid = ", ".join(DEVICE_PRESETS)
            raise ValueError(f"Unknown device preset {device!r}; expected one of: {valid}")
        return preset.width, preset.height

    if not (MIN_DIMENSION <= width <= MAX_DIMENSION):
        raise ValueError(
            f"Custom width {width} out of range [{MIN_DIMENSION}, {MAX_DIMENSION}]"
        )
    if not (MIN_DIMENSION <= height <= MAX_DIMENSION):
        raise ValueError(
            f"Custom height {height} out of range [{MIN_DIMENSION}, {MAX_DIMENSION}]"
        )
    return width, height


def normalize_footnote_mode(value: object) -> str:
    """Normalize a footnote mode key, GUI label, or legacy boolean."""
    if value is None:
        return DEFAULT_FOOTNOTE_MODE
    if isinstance(value, bool):
        return "bottom" if value else "off"
    text = str(value).strip().lower()
    if text in FOOTNOTE_MODES:
        return text
    for key, label in FOOTNOTE_MODE_LABELS.items():
        if text == label.lower():
            return key
    if text in ("true", "1", "yes"):
        return "bottom"
    if text in ("false", "0", "no"):
        return "off"
    return DEFAULT_FOOTNOTE_MODE

