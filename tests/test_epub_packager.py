"""Unit tests for epub_packager CSS sanitization, ZIP postprocessing, and metadata/cover."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from plugin.epub_packager import (
    clean_css,
    clean_xhtml,
    extract_oeb_cover,
    extract_oeb_metadata,
    postprocess_epub_zip,
)


def test_clean_css_removes_problematic_rules_and_keeps_typography() -> None:
    src = """
    @media print { .hidden { display: none; } }
    @keyframes spin { from { transform: rotate(0); } to { transform: rotate(360deg); } }
    p { font-size: 1.1em; text-indent: 1.5em; position: fixed;
        color: #333; background-color: #eee; }
    .box { display: flex; box-shadow: 0 2px 4px #000; margin: 1em; }
    """
    cleaned = clean_css(src)
    assert "@media" not in cleaned
    assert "@keyframes" not in cleaned
    assert "position" not in cleaned
    assert "display: flex" not in cleaned
    assert "box-shadow" not in cleaned
    assert "background-color" not in cleaned
    assert "color:" not in cleaned
    assert "font-size: 1.1em;" in cleaned
    assert "text-indent: 1.5em;" in cleaned
    assert "margin: 1em;" in cleaned


def test_clean_xhtml_strips_data_uris_and_inline_styles() -> None:
    src = (
        '<p style="color: red; text-indent: 2em; position: absolute">'
        '<img src="data:image/png;base64,AAAA" alt="x"/>hi</p>'
    )
    cleaned = clean_xhtml(src)
    assert "color:" not in cleaned
    assert "position:" not in cleaned
    assert "data:image" not in cleaned
    assert 'src="#"' in cleaned
    assert "text-indent: 2em;" in cleaned


def test_postprocess_epub_zip_strips_leading_cover_spine(tmp_path: Path) -> None:
    src = tmp_path / "src.epub"
    dst = tmp_path / "dst.epub"
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package version="3.0">
  <manifest>
    <item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="titlepage"/>
    <itemref idref="ch1"/>
  </spine>
</package>"""
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", opf)
        zf.writestr("style.css", "p { color: red; margin: 0; }")
        zf.writestr("ch1.xhtml", '<html><body><p style="color: blue;">Hello</p></body></html>')

    postprocess_epub_zip(src, dst, clean_css_enabled=True, strip_cover_spine=True)
    with zipfile.ZipFile(dst, "r") as zf:
        assert zf.namelist()[0] == "mimetype"
        assert zf.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        new_opf = zf.read("content.opf").decode("utf-8")
        assert 'idref="titlepage"' not in new_opf
        assert 'idref="ch1"' in new_opf
        assert "color:" not in zf.read("style.css").decode("utf-8")
        assert "color:" not in zf.read("ch1.xhtml").decode("utf-8")


def test_extract_oeb_metadata_and_cover() -> None:
    buf = BytesIO()
    Image.new("RGB", (40, 60), (10, 20, 30)).save(buf, format="PNG")
    cover_item = SimpleNamespace(
        id="cover-img",
        href="cover.png",
        media_type="image/png",
        properties="cover-image",
        data=buf.getvalue(),
    )
    fake_oeb = SimpleNamespace(
        metadata=SimpleNamespace(
            title=["War and Peace"],
            creator=["Leo Tolstoy"],
            publisher=["Press"],
            language=["ru"],
            cover=[],
        ),
        manifest=[cover_item],
        guide=[],
    )
    assert extract_oeb_metadata(fake_oeb) == ("War and Peace", "Leo Tolstoy", "Press", "ru")
    cover = extract_oeb_cover(fake_oeb)
    assert cover is not None
    assert cover.size == (40, 60)
