"""Calibre output format plugin for XTC (1-bit XTG) and XTCH (2-bit XTH).

Powered by official crengine-ng 0.9.15 compiled to WebAssembly and executed
inside Calibre's built-in Qt WebEngine.

When imported outside Calibre (e.g. during pure-Python pytest runs), the
module gracefully exports PLUGIN_VERSION without failing on missing `calibre`.
"""

from __future__ import annotations

from typing import Any

from .constants import (
    COVER_FIT_MODES,
    DEFAULT_CLEAN_EPUB_CSS,
    DEFAULT_COVER_FIT,
    DEFAULT_DARK_MODE,
    DEFAULT_DARK_MODE_INVERT_COVER,
    DEFAULT_DEVICE,
    DEFAULT_DITHER_MODE,
    DEFAULT_DITHER_STRENGTH,
    DEFAULT_FONT_GAMMA,
    DEFAULT_FONT_SIZE,
    DEFAULT_FONT_WEIGHT,
    DEFAULT_FOOTNOTES,
    DEFAULT_HEIGHT,
    DEFAULT_HYPHENATION,
    DEFAULT_INCLUDE_COVER,
    DEFAULT_KEEP_COVER_PORTRAIT,
    DEFAULT_LINE_HEIGHT,
    DEFAULT_MARGIN_BOTTOM,
    DEFAULT_MARGIN_LEFT,
    DEFAULT_MARGIN_RIGHT,
    DEFAULT_MARGIN_TOP,
    DEFAULT_ORIENTATION,
    DEFAULT_OUTPUT_MODE,
    DEFAULT_PROGRESS_BAR_TICKS,
    DEFAULT_PROGRESS_FONT_SIZE,
    DEFAULT_PROGRESS_HEIGHT,
    DEFAULT_PROGRESS_PERCENTAGE,
    DEFAULT_PROGRESS_POSITION,
    DEFAULT_SHOW_CHAPTER_PROGRESS,
    DEFAULT_SHOW_PAGE_NUMBER,
    DEFAULT_SHOW_PROGRESS_BAR,
    DEFAULT_TEXT_ALIGN,
    DEFAULT_WIDTH,
    DEVICE_PRESETS,
    DITHER_MODES,
    HYPHENATION_MODES,
    ORIENTATIONS,
    OUTPUT_MODES,
    PLUGIN_COMMIT_NAME,
    PLUGIN_VERSION,
    PROGRESS_POSITIONS,
    TEXT_ALIGNMENTS,
)

__all__ = ["PLUGIN_VERSION"]

try:
    from calibre.customize.conversion import OptionRecommendation, OutputFormatPlugin
except ImportError:
    OptionRecommendation = None  # type: ignore[assignment]
    OutputFormatPlugin = None  # type: ignore[assignment]

if OutputFormatPlugin is not None and OptionRecommendation is not None:

    class XTCOutputPlugin(OutputFormatPlugin):
        """Convert any Calibre input format to XTC/XTCH using crengine-ng WASM."""

        name = "XTC CREngine Output"
        description = (
            "Convert e-books to XTC (1-bit XTG) or XTCH (2-bit grayscale XTH) "
            "for Xteink X3/X4 e-readers using crengine-ng WASM."
        )
        supported_platforms = ["windows", "osx", "linux"]
        author = "Raman Chalei"
        version = PLUGIN_VERSION
        minimum_calibre_version = (6, 0, 0)
        file_type = "xtc"
        commit_name = PLUGIN_COMMIT_NAME

        options = {
            OptionRecommendation(
                name="xtc_device",
                recommended_value=DEFAULT_DEVICE,
                help=f"Target device preset: {', '.join(DEVICE_PRESETS)}.",
            ),
            OptionRecommendation(
                name="xtc_width",
                recommended_value=DEFAULT_WIDTH,
                help="Custom screen width in pixels (used when xtc_device='custom').",
            ),
            OptionRecommendation(
                name="xtc_height",
                recommended_value=DEFAULT_HEIGHT,
                help="Custom screen height in pixels (used when xtc_device='custom').",
            ),
            OptionRecommendation(
                name="xtc_output_mode",
                recommended_value=DEFAULT_OUTPUT_MODE,
                help=f"Internal container format: {', '.join(OUTPUT_MODES)} "
                "(xtc=1-bit XTG, xtch=2-bit 4-level grayscale XTH).",
            ),
            OptionRecommendation(
                name="xtc_orientation",
                recommended_value=DEFAULT_ORIENTATION,
                help=f"Screen orientation: {', '.join(ORIENTATIONS)}.",
            ),
            OptionRecommendation(
                name="xtc_font_family",
                recommended_value="DejaVu Serif",
                help="Font family name discovered from system fonts.",
            ),
            OptionRecommendation(
                name="xtc_custom_font_path",
                recommended_value="",
                help="Optional path to a custom .ttf/.otf/.ttc font file.",
            ),
            OptionRecommendation(
                name="xtc_font_size",
                recommended_value=DEFAULT_FONT_SIZE,
                help="Base font size in pixels.",
            ),
            OptionRecommendation(
                name="xtc_font_weight",
                recommended_value=DEFAULT_FONT_WEIGHT,
                help="Base font weight (100..900).",
            ),
            OptionRecommendation(
                name="xtc_font_gamma",
                recommended_value=DEFAULT_FONT_GAMMA,
                help="Font rendering gamma (0.30..4.00).",
            ),
            OptionRecommendation(
                name="xtc_line_height",
                recommended_value=DEFAULT_LINE_HEIGHT,
                help="Interline spacing percentage (80..250).",
            ),
            OptionRecommendation(
                name="xtc_margin_left",
                recommended_value=DEFAULT_MARGIN_LEFT,
                help="Left page margin in pixels.",
            ),
            OptionRecommendation(
                name="xtc_margin_top",
                recommended_value=DEFAULT_MARGIN_TOP,
                help="Top page margin in pixels.",
            ),
            OptionRecommendation(
                name="xtc_margin_right",
                recommended_value=DEFAULT_MARGIN_RIGHT,
                help="Right page margin in pixels.",
            ),
            OptionRecommendation(
                name="xtc_margin_bottom",
                recommended_value=DEFAULT_MARGIN_BOTTOM,
                help="Bottom page margin in pixels.",
            ),
            OptionRecommendation(
                name="xtc_text_align",
                recommended_value=DEFAULT_TEXT_ALIGN,
                help=f"Text alignment: {', '.join(TEXT_ALIGNMENTS)}.",
            ),
            OptionRecommendation(
                name="xtc_hyphenation",
                recommended_value=DEFAULT_HYPHENATION,
                help=f"Hyphenation mode/dictionary: {', '.join(HYPHENATION_MODES)}.",
            ),
            OptionRecommendation(
                name="xtc_footnotes",
                recommended_value=DEFAULT_FOOTNOTES,
                help="Render footnotes at the bottom of pages.",
            ),
            OptionRecommendation(
                name="xtc_embedded_styles",
                recommended_value=True,
                help="Apply embedded EPUB CSS stylesheets.",
            ),
            OptionRecommendation(
                name="xtc_embedded_fonts",
                recommended_value=True,
                help="Allow embedded EPUB fonts.",
            ),
            OptionRecommendation(
                name="xtc_dither_mode",
                recommended_value=DEFAULT_DITHER_MODE,
                help=f"Dithering mode: {', '.join(DITHER_MODES)}.",
            ),
            OptionRecommendation(
                name="xtc_dither_strength",
                recommended_value=DEFAULT_DITHER_STRENGTH,
                help="Dithering error-diffusion strength (0.0..1.0).",
            ),
            OptionRecommendation(
                name="xtc_dark_mode",
                recommended_value=DEFAULT_DARK_MODE,
                help="Invert rendered page content and status bar uniformly.",
            ),
            OptionRecommendation(
                name="xtc_dark_mode_invert_cover",
                recommended_value=DEFAULT_DARK_MODE_INVERT_COVER,
                help="Also invert the cover page when dark mode is enabled.",
            ),
            OptionRecommendation(
                name="xtc_include_cover",
                recommended_value=DEFAULT_INCLUDE_COVER,
                help="Include cover image as the first page (page 0).",
            ),
            OptionRecommendation(
                name="xtc_cover_fit",
                recommended_value=DEFAULT_COVER_FIT,
                help=f"Cover scaling mode: {', '.join(COVER_FIT_MODES)}.",
            ),
            OptionRecommendation(
                name="xtc_keep_cover_portrait",
                recommended_value=DEFAULT_KEEP_COVER_PORTRAIT,
                help="Keep cover upright in portrait dimensions when using landscape orientation.",
            ),
            OptionRecommendation(
                name="xtc_show_page_number",
                recommended_value=DEFAULT_SHOW_PAGE_NUMBER,
                help="Show current/total book page number in status bar.",
            ),
            OptionRecommendation(
                name="xtc_show_chapter_progress",
                recommended_value=DEFAULT_SHOW_CHAPTER_PROGRESS,
                help="Show current/total chapter page progress in status bar.",
            ),
            OptionRecommendation(
                name="xtc_progress_percentage",
                recommended_value=DEFAULT_PROGRESS_PERCENTAGE,
                help="Display progress numbers as percentages.",
            ),
            OptionRecommendation(
                name="xtc_show_progress_bar",
                recommended_value=DEFAULT_SHOW_PROGRESS_BAR,
                help="Draw a horizontal progress bar.",
            ),
            OptionRecommendation(
                name="xtc_progress_bar_ticks",
                recommended_value=DEFAULT_PROGRESS_BAR_TICKS,
                help="Draw chapter boundary ticks on the progress bar.",
            ),
            OptionRecommendation(
                name="xtc_progress_position",
                recommended_value=DEFAULT_PROGRESS_POSITION,
                help=f"Status bar position: {', '.join(PROGRESS_POSITIONS)}.",
            ),
            OptionRecommendation(
                name="xtc_progress_height",
                recommended_value=DEFAULT_PROGRESS_HEIGHT,
                help="Reserved status bar height in pixels.",
            ),
            OptionRecommendation(
                name="xtc_progress_font_size",
                recommended_value=DEFAULT_PROGRESS_FONT_SIZE,
                help="Status bar font size in pixels.",
            ),
            OptionRecommendation(
                name="xtc_clean_epub_css",
                recommended_value=DEFAULT_CLEAN_EPUB_CSS,
                help="Strip problematic CSS properties and data URIs before rendering.",
            ),
            OptionRecommendation(
                name="xtc_debug_dir",
                recommended_value="",
                help="Optional directory to dump debug PNG pages (excluded from global defaults).",
            ),
            OptionRecommendation(
                name="xtc_max_pages",
                recommended_value=0,
                help="Maximum pages to render, 0 = unlimited (excluded from global defaults).",
            ),
            OptionRecommendation(
                name="xtc_start_spine",
                recommended_value=0,
                help="Start spine index for debugging (excluded from global defaults).",
            ),
        }

        def specialize_options(self, log: Any, opts: Any, input_fmt: str) -> None:
            # Must import QtWebEngine and configure headless QPA before QApplication is created.
            try:
                from calibre.gui2 import must_use_qt
                from calibre.utils.webengine import setup_default_profile, setup_fake_protocol
                from qt.webengine import QWebEnginePage  # noqa: F401

                setup_fake_protocol()
                must_use_qt(headless=True)
                setup_default_profile()
            except Exception as exc:
                log.warning(f"WebEngine headless pre-initialization note: {exc}")

        def gui_configuration_widget(
            self,
            parent: Any,
            get_option_by_name: Any,
            get_option_help: Any,
            db: Any,
            book_id: Any = None,
        ) -> Any:
            from .config import build_plugin_widget_class

            widget_cls = build_plugin_widget_class()
            return widget_cls(parent, get_option_by_name, get_option_help, db, book_id)

        def convert(
            self,
            oeb_book: Any,
            output_path: str,
            input_plugin: Any,
            opts: Any,
            log: Any,
        ) -> None:
            from .xtc_output import XTCConverter

            converter = XTCConverter()
            converter.convert(
                oeb_book,
                output_path,
                input_plugin,
                opts,
                log,
                report_progress=self.report_progress,
            )

    __all__.append("XTCOutputPlugin")
