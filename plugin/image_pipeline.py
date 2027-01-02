"""Image post-processing pipeline for Xteink e-ink displays.

Unifies conversion and live preview rendering:
    8-bit grayscale -> status/progress bar -> dark mode -> dithering -> orientation rotation
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from .orientation import OrientationConfig
from .resource_loader import materialize_resource

# Normalized 4x4 Bayer matrix mapped to [0, 255].
_BAYER_4X4: tuple[tuple[int, ...], ...] = (
    (8, 136, 40, 168),
    (200, 72, 232, 104),
    (56, 184, 24, 152),
    (248, 120, 216, 88),
)

_BUNDLED_STATUS_FONT = "fonts/IBMPlexSans-Regular.ttf"
_FONT_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/SFNSText.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",
)

# 2-bit XTH grayscale levels matching the physical Xteink display LUT.
_LEVELS_2BIT: tuple[int, int, int, int] = (0, 85, 170, 255)
_THRESHOLD_1BIT_LUT: list[int] = [255 if v >= 128 else 0 for v in range(256)]
_THRESHOLD_2BIT_LUT: list[int] = [
    255 if v >= 192 else 170 if v >= 128 else 85 if v >= 64 else 0
    for v in range(256)
]


def _build_2bit_palette() -> Image.Image:
    pal = Image.new("P", (1, 1))
    entries = [0, 0, 0, 85, 85, 85, 170, 170, 170, 255, 255, 255] * 64
    pal.putpalette(entries[:768])
    return pal


_PALETTE_2BIT: Image.Image = _build_2bit_palette()


@dataclass(frozen=True)
class ChapterSpan:
    """0-based inclusive chapter range used by the status/progress bar."""

    title: str
    start_page: int
    end_page: int


@dataclass(frozen=True)
class PipelineOptions:
    """Rendering options shared by export and live preview."""

    mode: str = "xtc"  # "xtc" (1-bit) or "xtch" (2-bit)
    dither_mode: str = "floyd-steinberg"
    dither_strength: float = 0.7
    dark_mode: bool = False
    dark_mode_invert_cover: bool = False
    cover_fit: str = "contain"  # "contain" or "cover"
    keep_cover_portrait: bool = True
    show_page_number: bool = True
    show_chapter_progress: bool = False
    show_chapter_number: bool = False
    show_chapter_title: bool = False
    progress_percentage: bool = False
    show_progress_bar: bool = True
    progress_bar_ticks: bool = True
    progress_position: str = "bottom"
    progress_height: int = 0  # 0 = auto-fit enabled elements
    progress_font_size: int = 14
    margin_left: int = 16
    margin_right: int = 16


@lru_cache(maxsize=16)
def _load_status_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    clamped = max(8, int(size_px))
    try:
        bundled_path = materialize_resource(_BUNDLED_STATUS_FONT)
        return ImageFont.truetype(str(bundled_path), clamped)
    except Exception:
        pass
    for candidate in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, clamped)
        except OSError:
            continue
    return ImageFont.load_default()


def _find_chapter_with_index(
    chapters: list[ChapterSpan], page_index: int
) -> tuple[int, ChapterSpan] | None:
    """Return the last matching ``(index, span)`` so specific chapters beat wrappers."""
    match: tuple[int, ChapterSpan] | None = None
    for idx, ch in enumerate(chapters):
        if ch.start_page <= page_index <= ch.end_page:
            match = (idx, ch)
    return match


def _find_chapter(chapters: list[ChapterSpan], page_index: int) -> ChapterSpan | None:
    found = _find_chapter_with_index(chapters, page_index)
    return found[1] if found is not None else None


def _quantize_val(val: float, bits: int) -> int:
    if bits == 1:
        return 255 if val >= 128.0 else 0
    if val >= 192.0:
        return 255
    if val >= 128.0:
        return 170
    if val >= 64.0:
        return 85
    return 0


def _tile_4x4(tile: Image.Image, width: int, height: int) -> Image.Image:
    """Tile a 4x4 'L' image to (width, height) using geometric doubling."""
    cur_w, cur_h = tile.size
    canvas = tile
    while cur_w < width or cur_h < height:
        next_w = min(width, cur_w * 2)
        next_h = min(height, cur_h * 2)
        grown = Image.new("L", (next_w, next_h))
        grown.paste(canvas, (0, 0))
        if cur_w < next_w:
            grown.paste(canvas, (cur_w, 0))
        if cur_h < next_h:
            grown.paste(canvas, (0, cur_h))
        if cur_w < next_w and cur_h < next_h:
            grown.paste(canvas, (cur_w, cur_h))
        canvas = grown
        cur_w, cur_h = next_w, next_h
    return canvas


@lru_cache(maxsize=8)
def _bayer_tiles(
    width: int, height: int, bits: int, strength_key: int
) -> tuple[Image.Image, Image.Image]:
    """Build cached positive and negative integer offset images matching float Bayer math."""
    factor = strength_key / 1000.0
    spread = (255.0 if bits == 1 else 85.0) * factor
    pos_bytes = bytearray(16)
    neg_bytes = bytearray(16)
    idx = 0
    for row in _BAYER_4X4:
        for b in row:
            delta = ((b - 128.0) / 256.0) * spread
            if delta > 0.0:
                pos_bytes[idx] = max(0, min(255, int(math.floor(delta))))
            elif delta < 0.0:
                neg_bytes[idx] = max(0, min(255, int(math.ceil(-delta))))
            idx += 1
    pos_tile = Image.frombytes("L", (4, 4), bytes(pos_bytes))
    neg_tile = Image.frombytes("L", (4, 4), bytes(neg_bytes))
    return _tile_4x4(pos_tile, width, height), _tile_4x4(neg_tile, width, height)


def _apply_ordered_dither(img: Image.Image, bits: int, strength: float) -> Image.Image:
    gray = img if img.mode == "L" else img.convert("L")
    factor = max(0.0, min(1.0, strength))
    if factor <= 0.0:
        return apply_threshold(gray, bits)

    strength_key = int(round(factor * 1000.0))
    pos_img, neg_img = _bayer_tiles(gray.width, gray.height, bits, strength_key)
    adjusted = ImageChops.subtract(ImageChops.add(gray, pos_img), neg_img)
    return adjusted.point(_THRESHOLD_1BIT_LUT if bits == 1 else _THRESHOLD_2BIT_LUT)


def _apply_error_diffusion(
    img: Image.Image,
    bits: int,
    strength: float,
    kernel: str,
) -> Image.Image:
    """Apply Floyd-Steinberg or Atkinson error diffusion to an 'L' image."""
    gray = img if img.mode == "L" else img.convert("L")
    width, height = gray.size
    # Fast paths for full-strength Floyd-Steinberg via Pillow C code.
    if kernel == "floyd-steinberg" and strength >= 0.99:
        if bits == 1:
            return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG).convert("L")
        return (
            gray.convert("RGB")
            .quantize(palette=_PALETTE_2BIT, dither=Image.Dither.FLOYDSTEINBERG)
            .convert("L")
        )

    buf = [float(v) for v in gray.tobytes()]
    factor = max(0.0, min(1.0, strength))
    if factor <= 0.0:
        return apply_threshold(gray, bits)

    if kernel == "atkinson":
        # Atkinson diffuses 6/8 of the error for crisp high-contrast e-ink output.
        for y in range(height):
            row = y * width
            for x in range(width):
                idx = row + x
                old = buf[idx]
                new = float(_quantize_val(old, bits))
                buf[idx] = new
                err = (old - new) * factor / 8.0
                if err == 0.0:
                    continue
                if x + 1 < width:
                    buf[idx + 1] += err
                if x + 2 < width:
                    buf[idx + 2] += err
                if y + 1 < height:
                    next_row = idx + width
                    if x > 0:
                        buf[next_row - 1] += err
                    buf[next_row] += err
                    if x + 1 < width:
                        buf[next_row + 1] += err
                if y + 2 < height:
                    buf[idx + width * 2] += err
    else:
        for y in range(height):
            row = y * width
            for x in range(width):
                idx = row + x
                old = buf[idx]
                new = float(_quantize_val(old, bits))
                buf[idx] = new
                err = (old - new) * factor / 16.0
                if err == 0.0:
                    continue
                if x + 1 < width:
                    buf[idx + 1] += err * 7.0
                if y + 1 < height:
                    next_row = idx + width
                    if x > 0:
                        buf[next_row - 1] += err * 3.0
                    buf[next_row] += err * 5.0
                    if x + 1 < width:
                        buf[next_row + 1] += err

    out = bytes(max(0, min(255, int(v + 0.5))) for v in buf)
    return Image.frombytes("L", (width, height), out)


def apply_threshold(img: Image.Image, bits: int) -> Image.Image:
    """Quantize grayscale image without dithering."""
    gray = img if img.mode == "L" else img.convert("L")
    return gray.point(_THRESHOLD_1BIT_LUT if bits == 1 else _THRESHOLD_2BIT_LUT)


def apply_dithering(
    img: Image.Image,
    bits: int,
    dither_mode: str = "floyd-steinberg",
    strength: float = 0.7,
) -> Image.Image:
    """Quantize/dither grayscale image to 1-bit or 2-bit levels in mode 'L'."""
    gray = img if img.mode == "L" else img.convert("L")
    mode = dither_mode.lower()
    if mode in ("threshold", "none", "crengine-images-only"):
        return apply_threshold(gray, bits)
    if mode == "ordered":
        return _apply_ordered_dither(gray, bits, strength)
    if mode == "atkinson":
        return _apply_error_diffusion(gray, bits, strength, kernel="atkinson")
    return _apply_error_diffusion(gray, bits, strength, kernel="floyd-steinberg")


def any_status_enabled(opts: PipelineOptions) -> bool:
    """Return True if any status bar / progress indicator element is enabled."""
    return bool(
        opts.show_page_number
        or opts.show_chapter_progress
        or opts.show_chapter_number
        or opts.show_chapter_title
        or opts.show_progress_bar
    )


@lru_cache(maxsize=32)
def _measure_status_text_ink(
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    include_descenders: bool = False,
) -> tuple[int, int]:
    """Return ``(top_offset, ink_height)`` for representative status text."""
    sample = "09/%Ch•ЁЙAgjpqyДЩУр" if include_descenders else "09/%Ch•"
    scratch = Image.new("L", (1, 1), 255)
    draw = ImageDraw.Draw(scratch)
    bbox = draw.textbbox((0, 0), sample, font=font)
    return int(bbox[1]), max(1, int(bbox[3] - bbox[1]))


def compute_status_bar_height(
    opts: PipelineOptions,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None,
) -> int:
    """Compute reserved status bar height in pixels (0 if disabled, Auto when <= 0)."""
    if not any_status_enabled(opts):
        return 0
    manual = int(opts.progress_height)
    if manual > 0:
        return max(8, manual)

    has_text = bool(
        opts.show_page_number
        or opts.show_chapter_progress
        or opts.show_chapter_number
        or opts.show_chapter_title
    )
    has_bar = bool(opts.show_progress_bar)
    has_ticks = bool(has_bar and opts.progress_bar_ticks)
    status_font = font if font is not None else _load_status_font(opts.progress_font_size)
    text_ink_h = (
        _measure_status_text_ink(
            status_font, include_descenders=bool(opts.show_chapter_title)
        )[1]
        if has_text
        else 0
    )
    bar_line_h = 3
    tick_over = 2 if has_ticks else 0
    bar_total_h = (bar_line_h + 2 * tick_over) if has_bar else 0

    if has_bar and has_text:
        return 2 + bar_total_h + (1 if has_ticks else 2) + text_ink_h + 2
    if has_text:
        return 3 + text_ink_h + 2
    return 2 + bar_total_h + 2


def effective_page_margins(
    margin_left: int,
    margin_top: int,
    margin_right: int,
    margin_bottom: int,
    opts: PipelineOptions,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None,
) -> tuple[int, int, int, int]:
    """Ensure the margin on the status bar side fits the bar without double-reserving."""
    bar_h = compute_status_bar_height(opts, font=font)
    if bar_h > 0:
        if opts.progress_position == "top":
            margin_top = max(margin_top, bar_h)
        else:
            margin_bottom = max(margin_bottom, bar_h)
    return margin_left, margin_top, margin_right, margin_bottom


def _text_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> int:
    if not text:
        return 0
    bx0, _by0, bx1, _by1 = draw.textbbox((0, 0), text, font=font)
    return max(0, int(bx1 - bx0))


def _truncate_to_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: int,
) -> str:
    cleaned = " ".join(text.split())
    if not cleaned or max_w <= 0:
        return ""
    if _text_width(draw, cleaned, font) <= max_w:
        return cleaned
    ellipsis = "…"
    if _text_width(draw, ellipsis, font) > max_w:
        return ""

    lo, hi = 1, len(cleaned) - 1
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        prefix = cleaned[:mid].rstrip()
        if not prefix:
            lo = mid + 1
            continue
        candidate = f"{prefix}{ellipsis}"
        if _text_width(draw, candidate, font) <= max_w:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _build_left_chapter_label(
    draw: ImageDraw.ImageDraw,
    chapters: list[ChapterSpan],
    page_index: int,
    opts: PipelineOptions,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: int,
) -> str:
    if not (opts.show_chapter_number or opts.show_chapter_title) or max_w <= 0:
        return ""
    found = _find_chapter_with_index(chapters, page_index)
    if found is None:
        return ""
    ch_idx, ch = found
    num_part = f"{ch_idx + 1}/{len(chapters)}" if opts.show_chapter_number else ""
    title_part = " ".join(ch.title.split()) if opts.show_chapter_title else ""

    if num_part and title_part:
        full = f"{num_part} · {title_part}"
        if _text_width(draw, full, font) <= max_w:
            return full
        prefix = f"{num_part} · "
        rem_w = max_w - _text_width(draw, prefix, font)
        if rem_w > 0:
            trunc_title = _truncate_to_width(draw, title_part, font, rem_w)
            if trunc_title:
                return f"{prefix}{trunc_title}"
        return _truncate_to_width(draw, num_part, font, max_w)
    if num_part:
        return _truncate_to_width(draw, num_part, font, max_w)
    return _truncate_to_width(draw, title_part, font, max_w)


def _draw_status_bar_into(
    canvas: Image.Image,
    area_top: int,
    area_bottom: int,
    page_index: int,
    total_pages: int,
    chapters: list[ChapterSpan],
    opts: PipelineOptions,
    status_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> None:
    """Render status/progress elements onto ``canvas`` within ``[area_top, area_bottom)``."""
    width = canvas.width
    draw = ImageDraw.Draw(canvas)
    eff_h = max(1, area_bottom - area_top)

    # Clear reserved strip cleanly to white before drawing crisp black elements.
    draw.rectangle([(0, area_top), (width - 1, area_bottom - 1)], fill=255)

    left_x = max(0, min(width - 1, opts.margin_left))
    right_x = max(left_x + 1, width - max(0, opts.margin_right))

    display_page = page_index + 1
    right_parts: list[str] = []
    if opts.show_page_number:
        if opts.progress_percentage:
            pct = int(round((display_page / total_pages) * 100))
            right_parts.append(f"{pct}%")
        else:
            right_parts.append(f"{display_page}/{total_pages}")

    if opts.show_chapter_progress:
        ch = _find_chapter(chapters, page_index)
        if ch is not None:
            ch_total = max(1, ch.end_page - ch.start_page + 1)
            ch_curr = page_index - ch.start_page + 1
            if opts.progress_percentage:
                pct = int(round((ch_curr / ch_total) * 100))
                right_parts.append(f"Ch {pct}%")
            else:
                right_parts.append(f"Ch {ch_curr}/{ch_total}")

    right_label = "  •  ".join(right_parts) if right_parts else ""
    rbx0 = right_w = 0
    right_start_x = right_x
    if right_label:
        rbx0, _rby0, rbx1, _rby1 = draw.textbbox((0, 0), right_label, font=status_font)
        right_w = max(1, int(rbx1 - rbx0))
        if opts.show_chapter_number or opts.show_chapter_title:
            right_start_x = max(left_x, right_x - right_w)
        else:
            right_start_x = (
                left_x
                if len(right_parts) == 1 and not opts.show_page_number
                else max(left_x, right_x - right_w)
            )

    min_gap = max(12, opts.progress_font_size)
    max_left_w = (
        max(0, right_start_x - left_x - min_gap)
        if right_label
        else max(0, right_x - left_x)
    )
    left_label = _build_left_chapter_label(
        draw, chapters, page_index, opts, status_font, max_left_w
    )
    has_any_label = bool(left_label or right_label)

    ref_by0 = 0
    ref_ink_h = 0
    if has_any_label:
        ref_by0, ref_ink_h = _measure_status_text_ink(
            status_font,
            include_descenders=bool(opts.show_chapter_title and left_label),
        )

    bar_y0 = bar_y1 = 0
    text_ink_top = area_top
    if opts.show_progress_bar and has_any_label:
        line_h = 3 if eff_h >= 20 else 2
        tick_over = 2 if opts.progress_bar_ticks else 0
        gap = 1 if tick_over else 2
        block_h = line_h + 2 * tick_over + gap + ref_ink_h
        edge_pad = min(2, max(0, eff_h - block_h))
        if opts.progress_position == "top":
            text_ink_top = area_top + edge_pad
            bar_y0 = text_ink_top + ref_ink_h + gap + tick_over
            bar_y1 = min(area_bottom - 1 - tick_over, bar_y0 + line_h - 1)
            bar_y1 = max(bar_y0, bar_y1)
        else:
            text_ink_top = area_bottom - edge_pad - ref_ink_h
            bar_y1 = text_ink_top - gap - tick_over - 1
            bar_y0 = max(area_top + tick_over, bar_y1 - line_h + 1)
            bar_y1 = max(bar_y0, bar_y1)
    elif opts.show_progress_bar:
        line_h = 3 if eff_h >= 10 else 2
        tick_over = 2 if opts.progress_bar_ticks else 0
        if opts.progress_position == "top":
            bar_y1 = area_bottom - 1 - tick_over
            bar_y0 = max(area_top + tick_over, bar_y1 - line_h + 1)
            bar_y1 = max(bar_y0, bar_y1)
        else:
            edge_pad = min(2, max(0, (eff_h - line_h - 2 * tick_over) // 2))
            bar_y1 = area_bottom - 1 - edge_pad - tick_over
            bar_y0 = max(area_top + tick_over, bar_y1 - line_h + 1)
            bar_y1 = max(bar_y0, bar_y1)
    elif has_any_label:
        edge_pad = min(2, max(0, eff_h - ref_ink_h))
        if opts.progress_position == "top":
            text_ink_top = area_top + edge_pad
        else:
            text_ink_top = max(area_top, area_bottom - edge_pad - ref_ink_h)

    if opts.show_progress_bar:
        # Bar track (1px black outline) and filled portion.
        draw.rectangle([(left_x, bar_y0), (right_x, bar_y1)], fill=255, outline=0, width=1)
        span_w = max(1, right_x - left_x)
        fill_x = left_x + int(round(span_w * (display_page / total_pages)))
        if fill_x > left_x:
            draw.rectangle([(left_x, bar_y0), (min(right_x, fill_x), bar_y1)], fill=0)

        # Chapter boundary tick marks.
        if opts.progress_bar_ticks and chapters and total_pages > 1:
            tick_top = max(area_top, bar_y0 - 2)
            tick_bottom = min(area_bottom - 1, bar_y1 + 2)
            for ch in chapters:
                if 0 < ch.start_page < total_pages:
                    tx = left_x + int(round(span_w * (ch.start_page / total_pages)))
                    tx = max(left_x, min(right_x, tx))
                    draw.line([(tx, tick_top), (tx, tick_bottom)], fill=0, width=1)

    if has_any_label:
        y_draw = text_ink_top - ref_by0
        if left_label:
            lbx0 = draw.textbbox((0, 0), left_label, font=status_font)[0]
            draw.text((left_x - lbx0, y_draw), left_label, fill=0, font=status_font)
        if right_label:
            draw.text((right_start_x - rbx0, y_draw), right_label, fill=0, font=status_font)


def draw_status_bar(
    gray_img: Image.Image,
    page_index: int,
    total_pages: int,
    chapters: list[ChapterSpan],
    opts: PipelineOptions,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None,
) -> Image.Image:
    """Draw status/progress bar in black-on-white before optional dark-mode inversion.

    Drawing on the light canvas first guarantees uniform inversion when dark mode
    is enabled (no bright halo or mismatched bar background).
    """
    if not any_status_enabled(opts) or total_pages <= 0:
        return gray_img

    status_font = font if font is not None else _load_status_font(opts.progress_font_size)
    bar_area_h = compute_status_bar_height(opts, font=status_font)
    if bar_area_h <= 0:
        return gray_img

    result = gray_img.copy()
    height = result.height
    if opts.progress_position == "top":
        area_top = 0
        area_bottom = min(height, bar_area_h)
    else:
        area_top = max(0, height - bar_area_h)
        area_bottom = height

    _draw_status_bar_into(
        result, area_top, area_bottom, page_index, total_pages, chapters, opts, status_font
    )
    return result


def prepare_cover_image(
    cover_img: Image.Image,
    orient: OrientationConfig,
    opts: PipelineOptions,
) -> Image.Image:
    """Scale, optionally invert, dither, and orient a book cover for page 0."""
    target_size = (
        (orient.phys_width, orient.phys_height)
        if (orient.is_landscape and opts.keep_cover_portrait)
        else (orient.render_width, orient.render_height)
    )

    if cover_img.mode in ("RGBA", "LA") or (
        cover_img.mode == "P" and "transparency" in cover_img.info
    ):
        rgba = cover_img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        gray = Image.alpha_composite(bg, rgba).convert("L")
    else:
        gray = cover_img.convert("L")

    tw, th = target_size
    if opts.cover_fit == "cover":
        fitted = ImageOps.fit(gray, (tw, th), method=Image.Resampling.LANCZOS)
    else:
        contained = ImageOps.contain(gray, (tw, th), method=Image.Resampling.LANCZOS)
        fitted = Image.new("L", (tw, th), 255)
        offset_x = (tw - contained.width) // 2
        offset_y = (th - contained.height) // 2
        fitted.paste(contained, (offset_x, offset_y))

    if opts.dark_mode and opts.dark_mode_invert_cover:
        fitted = ImageOps.invert(fitted)

    bits = 2 if opts.mode == "xtch" else 1
    dither_mode = (
        "floyd-steinberg"
        if opts.dither_mode == "crengine-images-only"
        else opts.dither_mode
    )
    processed = apply_dithering(
        fitted, bits=bits, dither_mode=dither_mode, strength=opts.dither_strength
    )

    if orient.is_landscape and opts.keep_cover_portrait:
        return processed
    return orient.apply_to_image(processed)


def process_page_image(
    gray_img: Image.Image,
    page_index: int,
    total_pages: int,
    chapters: list[ChapterSpan],
    orient: OrientationConfig,
    opts: PipelineOptions,
    status_font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None,
    *,
    pre_dithered: bool = False,
) -> Image.Image:
    """Process a CREngine page into final hardware orientation.

    When ``pre_dithered=False``, runs the full pipeline:
        1. Status/progress bar (light canvas)
        2. Dark mode inversion (inverts text + status bar uniformly)
        3. Dithering / quantization (1-bit or 2-bit levels in mode 'L')
        4. Orientation rotation to physical panel dimensions

    When ``pre_dithered=True``, ``gray_img`` is already inverted (if dark mode)
    and quantized/dithered in V8, so only the status strip is rendered,
    inverted if needed, thresholded, pasted, and rotated.
    """
    img = gray_img if gray_img.mode == "L" else gray_img.convert("L")
    bits = 2 if opts.mode == "xtch" else 1
    if pre_dithered:
        if any_status_enabled(opts) and total_pages > 0:
            sf = (
                status_font
                if status_font is not None
                else _load_status_font(opts.progress_font_size)
            )
            bar_area_h = compute_status_bar_height(opts, font=sf)
            if bar_area_h > 0:
                strip_h = min(img.height, bar_area_h)
                strip = Image.new("L", (img.width, strip_h), 255)
                _draw_status_bar_into(
                    strip, 0, strip_h, page_index, total_pages, chapters, opts, sf
                )
                if opts.dark_mode:
                    strip = ImageOps.invert(strip)
                strip = apply_threshold(strip, bits)
                paste_y = 0 if opts.progress_position == "top" else max(0, img.height - strip_h)
                img = img.copy()
                img.paste(strip, (0, paste_y))
        return orient.apply_to_image(img)

    img = draw_status_bar(img, page_index, total_pages, chapters, opts, font=status_font)
    if opts.dark_mode:
        img = ImageOps.invert(img)
    img = apply_dithering(
        img, bits=bits, dither_mode=opts.dither_mode, strength=opts.dither_strength
    )
    return orient.apply_to_image(img)
