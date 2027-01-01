"""Unit tests for the e-ink image pipeline (dithering, status bar, dark mode, cover)."""

from __future__ import annotations

import pytest
from PIL import Image

from plugin.image_pipeline import (
    ChapterSpan,
    PipelineOptions,
    apply_dithering,
    apply_threshold,
    draw_status_bar,
    prepare_cover_image,
    process_page_image,
)
from plugin.orientation import OrientationConfig


def _gradient_image(width: int = 64, height: int = 64) -> Image.Image:
    raw = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            raw[y * width + x] = int((x / max(1, width - 1)) * 255)
    return Image.frombytes("L", (width, height), bytes(raw))


@pytest.mark.parametrize("mode", ["threshold", "ordered", "atkinson", "floyd-steinberg"])
def test_dithering_1bit_produces_only_bw(mode: str) -> None:
    grad = _gradient_image()
    out = apply_dithering(grad, bits=1, dither_mode=mode, strength=0.7)
    assert out.mode == "L"
    assert out.size == grad.size
    unique = set(out.tobytes())
    assert unique.issubset({0, 255})
    assert len(unique) == 2


@pytest.mark.parametrize("mode", ["threshold", "ordered", "atkinson", "floyd-steinberg"])
def test_dithering_2bit_uses_four_levels(mode: str) -> None:
    grad = _gradient_image()
    out = apply_dithering(grad, bits=2, dither_mode=mode, strength=0.7)
    assert out.mode == "L"
    unique = set(out.tobytes())
    assert unique.issubset({0, 85, 170, 255})
    assert len(unique) == 4


def test_apply_threshold_boundaries() -> None:
    img = Image.frombytes("L", (4, 1), bytes([63, 64, 128, 192]))
    assert list(apply_threshold(img, bits=2).tobytes()) == [0, 85, 170, 255]
    assert list(apply_threshold(img, bits=1).tobytes()) == [0, 0, 255, 255]


def test_status_bar_dark_mode_inverts_uniformly() -> None:
    base = Image.new("L", (480, 800), 255)
    chapters = [
        ChapterSpan("Ch 1", 0, 4),
        ChapterSpan("Ch 2", 5, 9),
    ]
    orient = OrientationConfig.from_dimensions(480, 800, "portrait")
    opts_light = PipelineOptions(
        mode="xtc",
        dither_mode="threshold",
        dark_mode=False,
        show_page_number=True,
        show_chapter_progress=True,
        show_progress_bar=True,
        progress_bar_ticks=True,
        progress_position="bottom",
        progress_height=28,
    )
    opts_dark = PipelineOptions(
        **{**opts_light.__dict__, "dark_mode": True},
    )

    light = process_page_image(base, 2, 10, chapters, orient, opts_light)
    dark = process_page_image(base, 2, 10, chapters, orient, opts_dark)

    # Background pixels in the status bar corner must be 255 in light and 0 in dark.
    assert light.getpixel((2, 798)) == 255
    assert dark.getpixel((2, 798)) == 0
    # Dark mode must not leave a bright white halo anywhere along the bottom margin.
    strip_dark = dark.crop((0, 772, 480, 800))
    assert strip_dark.getpixel((0, 0)) == 0
    # Progress bar track and text must exist in both light and dark.
    assert 0 in light.crop((0, 772, 480, 800)).tobytes()
    assert 255 in dark.crop((0, 772, 480, 800)).tobytes()


def test_status_bar_top_and_ticks() -> None:
    base = Image.new("L", (200, 120), 255)
    chapters = [
        ChapterSpan("A", 0, 4),
        ChapterSpan("B", 5, 9),
    ]
    opts = PipelineOptions(
        show_progress_bar=True,
        progress_bar_ticks=True,
        show_page_number=False,
        progress_position="top",
        progress_height=24,
        margin_left=10,
        margin_right=10,
    )
    out = draw_status_bar(base, 0, 10, chapters, opts)
    # Chapter 2 starts at page 5/10 = halfway across [10, 190] -> x = 100.
    tick_col = [out.getpixel((100, y)) for y in range(18, 24)]
    assert 0 in tick_col


def test_prepare_cover_respects_landscape_keep_portrait_and_dark_mode() -> None:
    cover = Image.new("RGB", (300, 500), (240, 240, 240))
    orient = OrientationConfig.from_dimensions(480, 800, "landscape-right")

    opts_keep = PipelineOptions(
        mode="xtch",
        keep_cover_portrait=True,
        dark_mode=True,
        dark_mode_invert_cover=False,
    )
    out_keep = prepare_cover_image(cover, orient, opts_keep)
    assert out_keep.size == (480, 800)
    assert out_keep.getpixel((240, 400)) == 255  # Not inverted

    opts_inv = PipelineOptions(
        mode="xtch",
        keep_cover_portrait=False,
        dark_mode=True,
        dark_mode_invert_cover=True,
    )
    out_inv = prepare_cover_image(cover, orient, opts_inv)
    assert out_inv.size == (480, 800)
    assert out_inv.getpixel((240, 400)) == 0  # Inverted


def test_auto_status_bar_height_and_effective_margins() -> None:
    from plugin.image_pipeline import compute_status_bar_height, effective_page_margins

    opts_off = PipelineOptions(
        show_page_number=False, show_chapter_progress=False, show_progress_bar=False
    )
    assert compute_status_bar_height(opts_off) == 0
    assert effective_page_margins(10, 12, 10, 8, opts_off) == (10, 12, 10, 8)

    opts_bar_only = PipelineOptions(
        show_page_number=False,
        show_chapter_progress=False,
        show_progress_bar=True,
        progress_bar_ticks=True,
        progress_height=0,
    )
    opts_text_only = PipelineOptions(
        show_page_number=True,
        show_chapter_progress=True,
        show_progress_bar=False,
        progress_height=0,
        progress_font_size=14,
    )
    opts_both = PipelineOptions(
        show_page_number=True,
        show_chapter_progress=True,
        show_progress_bar=True,
        progress_bar_ticks=True,
        progress_height=0,
        progress_font_size=14,
    )
    opts_manual = PipelineOptions(
        show_page_number=True,
        show_progress_bar=False,
        progress_height=30,
    )

    h_bar = compute_status_bar_height(opts_bar_only)
    h_text = compute_status_bar_height(opts_text_only)
    h_both = compute_status_bar_height(opts_both)
    assert 0 < h_bar < h_text < h_both
    assert compute_status_bar_height(opts_manual) == 30

    # Non-additive max(margin, bar_height) avoids reserving extra dead whitespace.
    assert effective_page_margins(8, 8, 8, 8, opts_text_only) == (8, 8, 8, h_text)
    assert effective_page_margins(8, 8, 8, 32, opts_text_only) == (8, 8, 8, 32)
    top_opts = PipelineOptions(**{**opts_text_only.__dict__, "progress_position": "top"})
    assert effective_page_margins(8, 8, 8, 8, top_opts) == (8, h_text, 8, 8)

    # Compact Auto text-only strip must draw visible ink without clipping.
    base = Image.new("L", (400, 120), 255)
    drawn = draw_status_bar(base, 0, 10, [ChapterSpan("Ch1", 0, 9)], opts_text_only)
    strip = drawn.crop((0, 120 - h_text, 400, 120))
    assert 0 in strip.tobytes()
    # Bottom edge padding leaves clean white row at bottom pixel.
    assert all(drawn.getpixel((x, 119)) == 255 for x in range(400))

    # Compact Auto bar-only strip must draw track and stay within reserved height.
    drawn_bar = draw_status_bar(
        base, 2, 10, [ChapterSpan("Ch1", 0, 4), ChapterSpan("Ch2", 5, 9)], opts_bar_only
    )
    assert 0 in drawn_bar.crop((0, 120 - h_bar, 400, 120)).tobytes()
    assert 0 not in drawn_bar.crop((0, 0, 400, 120 - h_bar)).tobytes()


@pytest.mark.parametrize("bits", [1, 2])
@pytest.mark.parametrize("strength", [0.0, 0.3, 0.7, 1.0])
def test_ordered_dither_matches_float_reference(bits: int, strength: float) -> None:
    from plugin.image_pipeline import _BAYER_4X4, _quantize_val

    grad = _gradient_image(64, 64)
    actual = apply_dithering(grad, bits=bits, dither_mode="ordered", strength=strength)
    src = grad.tobytes()
    spread = (255.0 if bits == 1 else 85.0) * strength
    expected = bytearray(len(src))
    for y in range(grad.height):
        bayer_row = _BAYER_4X4[y & 3]
        row_off = y * grad.width
        for x in range(grad.width):
            bayer_norm = (bayer_row[x & 3] - 128.0) / 256.0
            expected[row_off + x] = _quantize_val(src[row_off + x] + bayer_norm * spread, bits)
    assert actual.tobytes() == bytes(expected)


def test_2bit_floyd_steinberg_full_strength_levels() -> None:
    grad = _gradient_image(64, 64)
    out = apply_dithering(grad, bits=2, dither_mode="floyd-steinberg", strength=1.0)
    assert out.mode == "L"
    unique = set(out.tobytes())
    assert unique.issubset({0, 85, 170, 255})
    assert len(unique) == 4


@pytest.mark.parametrize("mode", ["xtc", "xtch"])
@pytest.mark.parametrize("position", ["top", "bottom"])
@pytest.mark.parametrize("dark_mode", [False, True])
@pytest.mark.parametrize("orientation", ["portrait", "landscape-right"])
def test_process_page_image_pre_dithered(
    mode: str,
    position: str,
    dark_mode: bool,
    orientation: str,
) -> None:
    orient = OrientationConfig.from_dimensions(200, 120, orientation)
    bg = 0 if dark_mode else 255
    pre_dithered = Image.new("L", (orient.render_width, orient.render_height), bg)
    chapters = [ChapterSpan("Ch 1", 0, 4), ChapterSpan("Ch 2", 5, 9)]
    opts = PipelineOptions(
        mode=mode,
        dither_mode="floyd-steinberg",
        dark_mode=dark_mode,
        show_page_number=True,
        show_chapter_progress=True,
        show_progress_bar=True,
        progress_bar_ticks=True,
        progress_position=position,
        progress_height=28,
    )
    out = process_page_image(
        pre_dithered, 2, 10, chapters, orient, opts, pre_dithered=True
    )
    assert out.size == (orient.phys_width, orient.phys_height)
    allowed = {0, 255} if mode == "xtc" else {0, 85, 170, 255}
    assert set(out.tobytes()).issubset(allowed)

    # Rotate back to logical orientation to verify status strip ink and zero bright halo.
    unrotated = (
        out if orientation == "portrait" else out.transpose(Image.Transpose.ROTATE_270)
    )
    y0, y1 = (0, 28) if position == "top" else (orient.render_height - 28, orient.render_height)
    strip = unrotated.crop((0, y0, orient.render_width, y1))
    ink = 255 if dark_mode else 0
    assert strip.getpixel((0, 0)) == bg
    assert strip.getpixel((orient.render_width - 1, 27)) == bg
    assert ink in strip.tobytes()
