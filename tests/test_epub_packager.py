"""Unit tests for epub_packager CSS sanitization, ZIP postprocessing, and metadata/cover."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from plugin.epub_packager import (
    apply_plumber_overrides,
    clean_css,
    clean_xhtml,
    extract_oeb_cover,
    extract_oeb_metadata,
    package_oeb_to_epub,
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


def test_postprocess_epub_zip_strips_epub3_cover_href_before_id_and_prunes_ncx(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src_epub3.epub"
    dst = tmp_path / "dst_epub3.epub"
    ncx = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <navMap>
    <navPoint id="np1" playOrder="1">
      <navLabel><text>Cover</text></navLabel>
      <content src="xhtml/cover.xhtml"/>
    </navPoint>
    <navPoint id="np2" playOrder="2">
      <navLabel><text>Chapter 1</text></navLabel>
      <content src="xhtml/ch1.xhtml"/>
    </navPoint>
  </navMap>
</ncx>"""
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package version="3.0">
  <manifest>
    <item href="xhtml/cover.xhtml" id="html-cover-page" media-type="application/xhtml+xml"/>
    <item href="xhtml/ch1.xhtml" id="ch1" media-type="application/xhtml+xml"/>
    <item href="toc.ncx" id="ncx" media-type="application/x-dtbncx+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="html-cover-page"/>
    <itemref idref="ch1"/>
  </spine>
</package>"""
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        # Intentionally place toc.ncx BEFORE package.opf in ZIP order.
        zf.writestr("OEBPS/toc.ncx", ncx)
        zf.writestr("OEBPS/package.opf", opf)
        zf.writestr("OEBPS/xhtml/cover.xhtml", "<html><body><img src='c.jpg'/></body></html>")
        zf.writestr("OEBPS/xhtml/ch1.xhtml", "<html><body><p>Hello</p></body></html>")

    postprocess_epub_zip(src, dst, clean_css_enabled=False, strip_cover_spine=True)
    with zipfile.ZipFile(dst, "r") as zf:
        new_opf = zf.read("OEBPS/package.opf").decode("utf-8")
        new_ncx = zf.read("OEBPS/toc.ncx").decode("utf-8")
        assert 'idref="html-cover-page"' not in new_opf
        assert 'idref="ch1"' in new_opf
        assert "xhtml/cover.xhtml" not in new_ncx
        assert "xhtml/ch1.xhtml" in new_ncx


def test_postprocess_epub_zip_keeps_single_item_cover_spine(tmp_path: Path) -> None:
    src = tmp_path / "single.epub"
    dst = tmp_path / "single_out.epub"
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package version="2.0">
  <manifest>
    <item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="titlepage"/>
  </spine>
</package>"""
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", opf)
        zf.writestr("titlepage.xhtml", "<html><body><p>Only file</p></body></html>")

    postprocess_epub_zip(src, dst, clean_css_enabled=False, strip_cover_spine=True)
    with zipfile.ZipFile(dst, "r") as zf:
        new_opf = zf.read("content.opf").decode("utf-8")
        assert 'idref="titlepage"' in new_opf


def test_postprocess_epub_zip_strips_consecutive_leading_covers(tmp_path: Path) -> None:
    src = tmp_path / "dup_cover.epub"
    dst = tmp_path / "dup_cover_out.epub"
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package version="2.0">
  <manifest>
    <item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>
    <item id="id20" href="cover.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="late_cover" href="late_cover.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="titlepage"/>
    <itemref idref="id20"/>
    <itemref idref="ch1"/>
    <itemref idref="late_cover"/>
  </spine>
</package>"""
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", opf)
        zf.writestr("titlepage.xhtml", "<html><body><img src='c.jpg'/></body></html>")
        zf.writestr("cover.xhtml", "<html><body><img src='c.jpg'/></body></html>")
        zf.writestr("ch1.xhtml", "<html><body><p>Body</p></body></html>")
        zf.writestr("late_cover.xhtml", "<html><body><p>End</p></body></html>")

    postprocess_epub_zip(src, dst, clean_css_enabled=False, strip_cover_spine=True)
    with zipfile.ZipFile(dst, "r") as zf:
        new_opf = zf.read("content.opf").decode("utf-8")
        assert 'idref="titlepage"' not in new_opf
        assert 'idref="id20"' not in new_opf
        assert 'idref="ch1"' in new_opf
        assert 'idref="late_cover"' in new_opf

    # If all spine items match cover hints, preserve the final one so spine stays non-empty.
    all_src = tmp_path / "all_cover.epub"
    all_dst = tmp_path / "all_cover_out.epub"
    all_opf = """<?xml version="1.0" encoding="utf-8"?>
<package version="2.0">
  <manifest>
    <item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>
    <item id="cover2" href="cover.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="titlepage"/>
    <itemref idref="cover2"/>
  </spine>
</package>"""
    with zipfile.ZipFile(all_src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", all_opf)

    postprocess_epub_zip(all_src, all_dst, clean_css_enabled=False, strip_cover_spine=True)
    with zipfile.ZipFile(all_dst, "r") as zf:
        new_all_opf = zf.read("content.opf").decode("utf-8")
        assert 'idref="titlepage"' not in new_all_opf
        assert 'idref="cover2"' in new_all_opf


def test_apply_plumber_overrides() -> None:
    opts_epub = SimpleNamespace(
        margin_left=5.0,
        margin_right=5.0,
        margin_top=5.0,
        margin_bottom=5.0,
        disable_font_rescaling=False,
        minimum_line_height=120.0,
        remove_fake_margins=True,
        page_breaks_before="/",
        chapter_mark="pagebreak",
    )
    apply_plumber_overrides(opts_epub, "EPUB")
    assert opts_epub.margin_left == -1
    assert opts_epub.margin_right == -1
    assert opts_epub.margin_top == -1
    assert opts_epub.margin_bottom == -1
    assert opts_epub.disable_font_rescaling is True
    assert opts_epub.minimum_line_height == 0.0
    assert opts_epub.remove_fake_margins is False
    assert opts_epub.page_breaks_before is None
    assert opts_epub.chapter_mark == "none"

    opts_fb2 = SimpleNamespace(
        margin_left=5.0,
        margin_right=5.0,
        margin_top=5.0,
        margin_bottom=5.0,
        disable_font_rescaling=False,
        minimum_line_height=120.0,
        remove_fake_margins=True,
        page_breaks_before="/",
        chapter_mark="pagebreak",
    )
    apply_plumber_overrides(opts_fb2, "fb2")
    assert opts_fb2.margin_left == -1
    assert opts_fb2.disable_font_rescaling is True
    assert opts_fb2.minimum_line_height == 0.0
    assert opts_fb2.remove_fake_margins is False
    assert opts_fb2.page_breaks_before == "/"
    assert opts_fb2.chapter_mark == "pagebreak"


def test_package_oeb_to_epub_forces_unsplit_fullres_epub2(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    class FakeEpubPlugin:
        def convert(
            self, oeb: object, out_path: str, input_plugin: object, epub_opts: object, log: object
        ) -> None:
            captured["epub_opts"] = epub_opts
            with zipfile.ZipFile(out_path, "w") as zf:
                zf.writestr("mimetype", "application/epub+zip")
                zf.writestr(
                    "content.opf",
                    '<package version="2.0"><manifest/><spine/></package>',
                )

    fake_oeb = SimpleNamespace(
        metadata=SimpleNamespace(
            title=["Book"], creator=["Author"], publisher=[], language=["en"], cover=[]
        ),
        manifest=[],
        guide=[],
    )
    caller_opts = SimpleNamespace(
        epub_version="3",
        flow_size=260,
        dont_split_on_page_breaks=False,
        epub_max_image_size="profile",
    )
    fake_ui = SimpleNamespace(plugin_for_output_format=lambda fmt: FakeEpubPlugin())
    with patch.dict("sys.modules", {"calibre.customize.ui": fake_ui}):
        package_oeb_to_epub(
            fake_oeb,
            input_plugin=None,
            opts=caller_opts,
            log=None,
            work_dir=tmp_path,
        )

    epub_opts = captured["epub_opts"]
    assert epub_opts.epub_version == "2"
    assert epub_opts.flow_size == 0
    assert epub_opts.dont_split_on_page_breaks is True
    assert epub_opts.epub_max_image_size == "none"
    # Ensure caller opts were not mutated.
    assert caller_opts.epub_version == "3"
    assert caller_opts.flow_size == 260
    assert caller_opts.dont_split_on_page_breaks is False
    assert caller_opts.epub_max_image_size == "profile"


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
