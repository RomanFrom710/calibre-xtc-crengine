"""Tests for device presets and orientation geometry transforms."""

from __future__ import annotations

import pytest
from PIL import Image

from plugin.constants import DEVICE_PRESETS, resolve_device_dimensions
from plugin.orientation import OrientationConfig


def test_device_presets() -> None:
    assert DEVICE_PRESETS["xteink-x3"].width == 528
    assert DEVICE_PRESETS["xteink-x3"].height == 792
    assert DEVICE_PRESETS["xteink-x3"].ppi == 259

    assert DEVICE_PRESETS["xteink-x4"].width == 480
    assert DEVICE_PRESETS["xteink-x4"].height == 800
    assert DEVICE_PRESETS["xteink-x4"].ppi == 220

    assert resolve_device_dimensions("xteink-x3", 100, 100) == (528, 792)
    assert resolve_device_dimensions("xteink-x4", 100, 100) == (480, 800)
    assert resolve_device_dimensions("custom", 600, 900) == (600, 900)


def test_resolve_device_dimensions_validation() -> None:
    with pytest.raises(ValueError, match="Unknown device preset"):
        resolve_device_dimensions("nonexistent", 480, 800)
    with pytest.raises(ValueError, match="Custom width"):
        resolve_device_dimensions("custom", 16, 800)
    with pytest.raises(ValueError, match="Custom height"):
        resolve_device_dimensions("custom", 480, 5000)


@pytest.mark.parametrize(
    ("phys_w", "phys_h"),
    [(528, 792), (480, 800)],
)
def test_orientation_dimensions(phys_w: int, phys_h: int) -> None:
    p = OrientationConfig.from_dimensions(phys_w, phys_h, "portrait")
    assert (p.render_width, p.render_height) == (phys_w, phys_h)
    assert p.rotation_ccw_degrees == 0
    assert not p.is_landscape

    pi = OrientationConfig.from_dimensions(phys_w, phys_h, "portrait-inverted")
    assert (pi.render_width, pi.render_height) == (phys_w, phys_h)
    assert pi.rotation_ccw_degrees == 180
    assert not pi.is_landscape

    lr = OrientationConfig.from_dimensions(phys_w, phys_h, "landscape-right")
    assert (lr.render_width, lr.render_height) == (phys_h, phys_w)
    assert lr.rotation_ccw_degrees == 90
    assert lr.is_landscape

    ll = OrientationConfig.from_dimensions(phys_w, phys_h, "landscape-left")
    assert (ll.render_width, ll.render_height) == (phys_h, phys_w)
    assert ll.rotation_ccw_degrees == 270
    assert ll.is_landscape


def _make_corner_marked_image(width: int, height: int) -> Image.Image:
    img = Image.new("L", (width, height), 255)
    img.putpixel((0, 0), 20)                  # Top-left
    img.putpixel((width - 1, 0), 80)          # Top-right
    img.putpixel((0, height - 1), 150)        # Bottom-left
    img.putpixel((width - 1, height - 1), 230)  # Bottom-right
    return img


def test_orientation_corner_markers() -> None:
    phys_w, phys_h = 10, 20

    # Portrait: unchanged
    cfg = OrientationConfig.from_dimensions(phys_w, phys_h, "portrait")
    out = cfg.apply_to_image(_make_corner_marked_image(cfg.render_width, cfg.render_height))
    assert out.size == (phys_w, phys_h)
    assert out.getpixel((0, 0)) == 20
    assert out.getpixel((phys_w - 1, 0)) == 80
    assert out.getpixel((0, phys_h - 1)) == 150
    assert out.getpixel((phys_w - 1, phys_h - 1)) == 230

    # Portrait inverted: 180 deg
    cfg = OrientationConfig.from_dimensions(phys_w, phys_h, "portrait-inverted")
    out = cfg.apply_to_image(_make_corner_marked_image(cfg.render_width, cfg.render_height))
    assert out.size == (phys_w, phys_h)
    assert out.getpixel((phys_w - 1, phys_h - 1)) == 20
    assert out.getpixel((0, phys_h - 1)) == 80
    assert out.getpixel((phys_w - 1, 0)) == 150
    assert out.getpixel((0, 0)) == 230

    # Landscape right: rendered 20x10, rotated 90 deg CCW -> 10x20
    cfg = OrientationConfig.from_dimensions(phys_w, phys_h, "landscape-right")
    out = cfg.apply_to_image(_make_corner_marked_image(cfg.render_width, cfg.render_height))
    assert out.size == (phys_w, phys_h)
    assert out.getpixel((0, phys_h - 1)) == 20
    assert out.getpixel((0, 0)) == 80
    assert out.getpixel((phys_w - 1, phys_h - 1)) == 150
    assert out.getpixel((phys_w - 1, 0)) == 230

    # Landscape left: rendered 20x10, rotated 90 deg CW (270 CCW) -> 10x20
    cfg = OrientationConfig.from_dimensions(phys_w, phys_h, "landscape-left")
    out = cfg.apply_to_image(_make_corner_marked_image(cfg.render_width, cfg.render_height))
    assert out.size == (phys_w, phys_h)
    assert out.getpixel((phys_w - 1, 0)) == 20
    assert out.getpixel((phys_w - 1, phys_h - 1)) == 80
    assert out.getpixel((0, 0)) == 150
    assert out.getpixel((0, phys_h - 1)) == 230


def test_orientation_validation_errors() -> None:
    with pytest.raises(ValueError, match="Invalid orientation"):
        OrientationConfig.from_dimensions(480, 800, "upside-down")
    with pytest.raises(ValueError, match="Dimensions must be positive"):
        OrientationConfig.from_dimensions(0, 800, "portrait")

    cfg = OrientationConfig.from_dimensions(480, 800, "landscape-right")
    with pytest.raises(ValueError, match="Expected rendered image size"):
        cfg.apply_to_image(Image.new("L", (480, 800), 255))
