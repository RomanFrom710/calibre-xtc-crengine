"""Main conversion orchestrator for calibre-xtc-crengine."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from .constants import (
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
    DEFAULT_FOOTNOTE_MODE,
    DEFAULT_HEIGHT,
    DEFAULT_HYPHENATION,
    DEFAULT_IGNORE_PUBLISHER_FONT_SIZE,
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
    DEFAULT_SHOW_CHAPTER_NUMBER,
    DEFAULT_SHOW_CHAPTER_PROGRESS,
    DEFAULT_SHOW_CHAPTER_TITLE,
    DEFAULT_SHOW_PAGE_NUMBER,
    DEFAULT_SHOW_PROGRESS_BAR,
    DEFAULT_TEXT_ALIGN,
    DEFAULT_WIDTH,
    FALLBACK_FONT_FAMILY,
    normalize_footnote_mode,
    resolve_device_dimensions,
)
from .epub_packager import package_oeb_to_epub
from .font_manager import resolve_font_selection
from .footnotes import build_footnote_warning
from .image_pipeline import (
    ChapterSpan,
    PipelineOptions,
    effective_page_margins,
    prepare_cover_image,
    process_page_image,
)
from .orientation import OrientationConfig
from .wasm_host import CrengineWasmSession
from .xtc_encoder import XTCEncoder


def _opt(opts: Any, name: str, default: Any) -> Any:
    val = getattr(opts, name, default)
    return default if val is None else val


def resolve_footnote_mode(opts: Any) -> str:
    """Resolve footnote placement mode with backwards compatibility for xtc_footnotes."""
    mode = getattr(opts, "xtc_footnote_mode", None)
    if mode is not None:
        return normalize_footnote_mode(mode)
    legacy = getattr(opts, "xtc_footnotes", None)
    if legacy is not None:
        return normalize_footnote_mode(legacy)
    return DEFAULT_FOOTNOTE_MODE


def build_crengine_settings(
    opts: Any,
    orient: OrientationConfig,
    font_face: str,
    pipe_opts: PipelineOptions,
) -> dict[str, Any]:
    """Translate Calibre conversion options into CREngine renderer settings."""
    m_left = int(_opt(opts, "xtc_margin_left", DEFAULT_MARGIN_LEFT))
    m_top = int(_opt(opts, "xtc_margin_top", DEFAULT_MARGIN_TOP))
    m_right = int(_opt(opts, "xtc_margin_right", DEFAULT_MARGIN_RIGHT))
    m_bottom = int(_opt(opts, "xtc_margin_bottom", DEFAULT_MARGIN_BOTTOM))
    m_left, m_top, m_right, m_bottom = effective_page_margins(
        m_left, m_top, m_right, m_bottom, pipe_opts
    )

    return {
        "width": orient.render_width,
        "height": orient.render_height,
        "margins": {
            "left": m_left,
            "top": m_top,
            "right": m_right,
            "bottom": m_bottom,
        },
        "fontFace": font_face,
        "fallbackFonts": FALLBACK_FONT_FAMILY,
        "fontSize": int(_opt(opts, "xtc_font_size", DEFAULT_FONT_SIZE)),
        "fontWeight": int(_opt(opts, "xtc_font_weight", DEFAULT_FONT_WEIGHT)),
        "fontGamma": float(_opt(opts, "xtc_font_gamma", DEFAULT_FONT_GAMMA)),
        "fontHinting": int(_opt(opts, "xtc_font_hinting", 1)),
        "lineHeight": int(_opt(opts, "xtc_line_height", DEFAULT_LINE_HEIGHT)),
        "textAlign": str(_opt(opts, "xtc_text_align", DEFAULT_TEXT_ALIGN)),
        "hyphenation": str(_opt(opts, "xtc_hyphenation", DEFAULT_HYPHENATION)),
        "footnotes": resolve_footnote_mode(opts) == "bottom",
        "embeddedStyles": bool(_opt(opts, "xtc_embedded_styles", True)),
        "ignorePublisherFontSize": bool(
            _opt(opts, "xtc_ignore_publisher_font_size", DEFAULT_IGNORE_PUBLISHER_FONT_SIZE)
        ),
        "embeddedFonts": bool(_opt(opts, "xtc_embedded_fonts", True)),
    }


def build_pipeline_options(opts: Any) -> PipelineOptions:
    """Build PipelineOptions from Calibre conversion opts."""
    return PipelineOptions(
        mode=str(_opt(opts, "xtc_output_mode", DEFAULT_OUTPUT_MODE)),
        dither_mode=str(_opt(opts, "xtc_dither_mode", DEFAULT_DITHER_MODE)),
        dither_strength=float(_opt(opts, "xtc_dither_strength", DEFAULT_DITHER_STRENGTH)),
        dark_mode=bool(_opt(opts, "xtc_dark_mode", DEFAULT_DARK_MODE)),
        dark_mode_invert_cover=bool(
            _opt(opts, "xtc_dark_mode_invert_cover", DEFAULT_DARK_MODE_INVERT_COVER)
        ),
        cover_fit=str(_opt(opts, "xtc_cover_fit", DEFAULT_COVER_FIT)),
        keep_cover_portrait=bool(
            _opt(opts, "xtc_keep_cover_portrait", DEFAULT_KEEP_COVER_PORTRAIT)
        ),
        show_page_number=bool(_opt(opts, "xtc_show_page_number", DEFAULT_SHOW_PAGE_NUMBER)),
        show_chapter_progress=bool(
            _opt(opts, "xtc_show_chapter_progress", DEFAULT_SHOW_CHAPTER_PROGRESS)
        ),
        show_chapter_number=bool(
            _opt(opts, "xtc_show_chapter_number", DEFAULT_SHOW_CHAPTER_NUMBER)
        ),
        show_chapter_title=bool(
            _opt(opts, "xtc_show_chapter_title", DEFAULT_SHOW_CHAPTER_TITLE)
        ),
        progress_percentage=bool(
            _opt(opts, "xtc_progress_percentage", DEFAULT_PROGRESS_PERCENTAGE)
        ),
        show_progress_bar=bool(_opt(opts, "xtc_show_progress_bar", DEFAULT_SHOW_PROGRESS_BAR)),
        progress_bar_ticks=bool(_opt(opts, "xtc_progress_bar_ticks", DEFAULT_PROGRESS_BAR_TICKS)),
        progress_position=str(_opt(opts, "xtc_progress_position", DEFAULT_PROGRESS_POSITION)),
        progress_height=int(_opt(opts, "xtc_progress_height", DEFAULT_PROGRESS_HEIGHT)),
        progress_font_size=int(_opt(opts, "xtc_progress_font_size", DEFAULT_PROGRESS_FONT_SIZE)),
        margin_left=int(_opt(opts, "xtc_margin_left", DEFAULT_MARGIN_LEFT)),
        margin_right=int(_opt(opts, "xtc_margin_right", DEFAULT_MARGIN_RIGHT)),
    )


def build_chapter_spans(
    toc_entries: list[dict[str, Any]],
    total_pages: int,
    page_offset: int = 0,
) -> list[ChapterSpan]:
    """Convert raw 0-based CREngine TOC items into contiguous ChapterSpan ranges."""
    if not toc_entries or total_pages <= 0:
        return []

    raw_chapters: list[tuple[str, int]] = []
    for entry in toc_entries:
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        start = int(entry.get("page", 0)) + page_offset
        start = max(0, min(total_pages - 1, start))
        raw_chapters.append((title, start))

    if not raw_chapters:
        return []

    # Sort stably by start page so end_page computation stays valid.
    raw_chapters.sort(key=lambda item: item[1])
    spans: list[ChapterSpan] = []
    for idx, (title, start) in enumerate(raw_chapters):
        if idx + 1 < len(raw_chapters):
            next_start = raw_chapters[idx + 1][1]
            end = max(start, next_start - 1)
        else:
            end = total_pages - 1
        end = min(total_pages - 1, end)
        spans.append(ChapterSpan(title=title, start_page=start, end_page=end))
    return spans


class XTCConverter:
    """Orchestrates Calibre OEBBook -> CREngine WASM -> XTC/XTCH output."""

    def convert(
        self,
        oeb_book: Any,
        output_path: str,
        input_plugin: Any,
        opts: Any,
        log: Any,
        report_progress: Any = None,
    ) -> None:
        def progress(frac: float, msg: str = "") -> None:
            if report_progress is not None:
                report_progress(frac, msg)

        device = str(_opt(opts, "xtc_device", DEFAULT_DEVICE))
        width, height = resolve_device_dimensions(
            device,
            int(_opt(opts, "xtc_width", DEFAULT_WIDTH)),
            int(_opt(opts, "xtc_height", DEFAULT_HEIGHT)),
        )
        orientation = str(_opt(opts, "xtc_orientation", DEFAULT_ORIENTATION))
        orient = OrientationConfig.from_dimensions(width, height, orientation)
        pipe_opts = build_pipeline_options(opts)
        include_cover = bool(_opt(opts, "xtc_include_cover", DEFAULT_INCLUDE_COVER))
        clean_css = bool(_opt(opts, "xtc_clean_epub_css", DEFAULT_CLEAN_EPUB_CSS))
        max_pages = int(_opt(opts, "xtc_max_pages", 0))
        debug_dir_raw = getattr(opts, "xtc_debug_dir", None)
        debug_dir = Path(debug_dir_raw) if debug_dir_raw else None
        if debug_dir is not None:
            debug_dir.mkdir(parents=True, exist_ok=True)

        log.info(
            f"Starting XTC conversion ({pipe_opts.mode.upper()}, "
            f"{orient.phys_width}x{orient.phys_height}, {orient.orientation})"
        )
        progress(0.05, "Packaging EPUB for CREngine")

        footnote_mode = resolve_footnote_mode(opts)
        work_dir = Path(tempfile.mkdtemp(prefix="calibre_xtc_"))
        try:
            packaged = package_oeb_to_epub(
                oeb_book,
                input_plugin,
                opts,
                log,
                work_dir=work_dir,
                clean_css_enabled=clean_css,
                strip_cover_spine=include_cover,
                footnote_mode=footnote_mode,
            )

            font_family = getattr(opts, "xtc_font_family", None)
            custom_font_path = getattr(opts, "xtc_custom_font_path", None)
            font_face, font_entries = resolve_font_selection(font_family, custom_font_path)
            cre_settings = build_crengine_settings(opts, orient, font_face, pipe_opts)

            fn_stats = packaged.footnote_stats
            if fn_stats.count > 0:
                log.info(
                    f"Detected {fn_stats.count} footnote(s) "
                    f"(max {fn_stats.max_chars} chars, mode={footnote_mode})"
                )
                fn_warn = build_footnote_warning(
                    fn_stats,
                    mode=footnote_mode,
                    render_width=cre_settings["width"],
                    render_height=cre_settings["height"],
                    font_size=cre_settings["fontSize"],
                    line_height=cre_settings["lineHeight"],
                    margin_left=cre_settings["margins"]["left"],
                    margin_right=cre_settings["margins"]["right"],
                    margin_top=cre_settings["margins"]["top"],
                    margin_bottom=cre_settings["margins"]["bottom"],
                )
                if fn_warn:
                    log.warning(fn_warn)

            progress(0.12, "Initializing CREngine WASM")
            with CrengineWasmSession(log=log) as session:
                for entry in font_entries:
                    # Skip bundled fonts already pre-registered on bridge startup.
                    if entry.preloaded:
                        continue
                    try:
                        session.register_font(entry.path, filename=entry.filename)
                    except Exception as exc:
                        log.warning(f"Failed to register font {entry.path}: {exc}")

                progress(0.20, "Loading book into CREngine")
                loaded = session.load_epub(packaged.epub_path, settings=cre_settings)
                doc_info = loaded.get("info") or {}
                doc_pages = int(loaded.get("pageCount", 0))
                toc_entries = loaded.get("toc") or []
                if doc_pages <= 0:
                    raise RuntimeError("CREngine returned zero pages for this book")

                has_cover_page = include_cover and packaged.cover_image is not None
                cover_offset = 1 if has_cover_page else 0
                effective_doc_pages = doc_pages
                if max_pages > 0:
                    effective_doc_pages = max(
                        0, min(doc_pages, max_pages - cover_offset)
                    )
                total_output_pages = effective_doc_pages + cover_offset
                if total_output_pages <= 0:
                    raise RuntimeError("No pages left to render after applying page limit")

                chapters = build_chapter_spans(
                    toc_entries, total_output_pages, page_offset=cover_offset
                )

                title = packaged.title or str(doc_info.get("title") or "")
                author = packaged.author or str(doc_info.get("authors") or "")
                publisher = packaged.publisher
                language = packaged.language or str(doc_info.get("language") or "")

                log.info(
                    f"Rendering {total_output_pages} page(s) "
                    f"(cover={has_cover_page}, chapters={len(chapters)}, font={font_face!r})"
                )

                with XTCEncoder(mode=pipe_opts.mode) as encoder:
                    encoder.set_metadata(
                        title=title,
                        author=author,
                        publisher=publisher,
                        language=language,
                        cover_page=0 if has_cover_page else None,
                    )

                    if has_cover_page and packaged.cover_image is not None:
                        cover_final = prepare_cover_image(
                            packaged.cover_image, orient, pipe_opts
                        )
                        encoder.add_page(cover_final)
                        if debug_dir is not None:
                            cover_final.save(debug_dir / "page_0001_cover.png")

                    bits = 2 if pipe_opts.mode == "xtch" else 1
                    for doc_idx in range(effective_doc_pages):
                        out_idx = doc_idx + cover_offset
                        page_img = session.render_page_processed(
                            doc_idx,
                            bits=bits,
                            dither_mode=pipe_opts.dither_mode,
                            dither_strength=pipe_opts.dither_strength,
                            dark_mode=pipe_opts.dark_mode,
                        )
                        final_img = process_page_image(
                            page_img,
                            page_index=out_idx,
                            total_pages=total_output_pages,
                            chapters=chapters,
                            orient=orient,
                            opts=pipe_opts,
                            pre_dithered=True,
                        )
                        encoder.add_page(final_img)
                        if debug_dir is not None and out_idx < 10:
                            final_img.save(debug_dir / f"page_{out_idx + 1:04d}.png")

                        if doc_idx % 10 == 0 or doc_idx + 1 == effective_doc_pages:
                            frac = 0.25 + 0.68 * ((doc_idx + 1) / max(1, effective_doc_pages))
                            progress(
                                frac,
                                f"Rendering page {out_idx + 1}/{total_output_pages}",
                            )

                    for ch in chapters:
                        encoder.add_chapter(ch.title, ch.start_page, ch.end_page)

                    progress(0.95, f"Writing {pipe_opts.mode.upper()} file")
                    total_bytes = encoder.write(output_path)

                log.info(
                    f"Wrote {total_bytes:,} bytes ({total_output_pages} pages) to {output_path}"
                )
                progress(1.0, "Conversion complete")
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
