"""Unit tests for footnote detection, rewriting, sizing warnings, and FB2 analysis."""

from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

from plugin.constants import normalize_footnote_mode
from plugin.epub_packager import postprocess_epub_zip_with_stats
from plugin.footnotes import (
    FootnoteStats,
    analyze_fb2_footnotes,
    build_footnote_warning,
    estimate_footnote_screen_fraction,
    transform_epub_footnotes,
)
from plugin.xtc_output import resolve_footnote_mode

EPUB3_CH1 = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>Ch1</title></head>
  <body>
    <p>Lead text<a id="r1" epub:type="noteref" href="#fn1">1</a> continues here.</p>
    <p>Second paragraph<a id="r2" epub:type="noteref" href="#fn2">[2]</a>.</p>
    <aside id="fn1" epub:type="footnote"><p>1. First note text.<a href="#r1">↩</a></p></aside>
    <aside id="fn2" epub:type="footnote">
      <p>Paragraph A of note two.</p>
      <p>Paragraph B of note two. <a epub:type="backlink" href="#r2">back</a></p>
    </aside>
  </body>
</html>""".encode()


def test_epub3_footnotes_all_modes() -> None:
    # off: keeps original markup, still computes accurate stats
    out_off, stats_off, empty_off = transform_epub_footnotes({"OEBPS/ch1.xhtml": EPUB3_CH1}, "off")
    assert stats_off.count == 2
    assert stats_off.max_paragraphs == 2
    assert stats_off.longest_label == "2"
    assert not empty_off
    assert out_off["OEBPS/ch1.xhtml"] == EPUB3_CH1

    # bottom: already semantic EPUB 3 footnotes stay intact
    out_bot, stats_bot, _ = transform_epub_footnotes({"OEBPS/ch1.xhtml": EPUB3_CH1}, "bottom")
    assert stats_bot.count == 2
    assert b'epub:type="footnote"' in out_bot["OEBPS/ch1.xhtml"] or (
        b':type="footnote"' in out_bot["OEBPS/ch1.xhtml"]
    )

    # inline: replaces refs with bracketed inline spans, strips backlinks & original asides
    out_in, stats_in, _ = transform_epub_footnotes({"OEBPS/ch1.xhtml": EPUB3_CH1}, "inline")
    html_in = out_in["OEBPS/ch1.xhtml"].decode("utf-8")
    assert stats_in.count == 2
    assert "[1: First note text.]" in html_in
    assert "1. First note text" not in html_in
    assert "[2: Paragraph A of note two. Paragraph B of note two.]" in html_in
    assert "continues here." in html_in
    assert "↩" not in html_in
    assert "<aside" not in html_in

    # after-paragraph: inserts superscript mark and multi-paragraph xtc-fn-block after <p>
    out_blk, _, _ = transform_epub_footnotes({"OEBPS/ch1.xhtml": EPUB3_CH1}, "after-paragraph")
    html_blk = out_blk["OEBPS/ch1.xhtml"].decode("utf-8")
    assert 'class="xtc-fn-mark"' in html_blk
    assert 'class="xtc-fn-block"' in html_blk
    assert "Paragraph A of note two." in html_blk
    assert "Paragraph B of note two." in html_blk
    assert "<aside" not in html_blk
    assert html_blk.index("continues here.") < html_blk.index("First note text.")


def test_calibre_fb2_split_notes_and_spine_cleanup(tmp_path: Path) -> None:
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="toc" href="index_split_000.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch1" href="index_split_001.xhtml" media-type="application/xhtml+xml"/>
    <item id="n1" href="index_split_002.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="toc"/>
    <itemref idref="ch1"/>
    <itemref idref="n1"/>
  </spine>
</package>"""
    toc_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body><ul>
    <li><a href="index_split_001.xhtml#ch1">Chapter 1</a></li>
    <li><a href="index_split_002.xhtml#n_1">1</a></li>
  </ul></body>
</html>"""
    ch1_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h1 id="ch1">Chapter 1</h1>
    <p>Sentence with note<a href="index_split_002.xhtml#n_1"
      title="FB2 note body."><sup>[1]</sup></a> end.</p>
  </body>
</html>"""
    note_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h1 id="n_1" class="calibre5"><a id="TOC_id3"></a>1</h1>
    <p class="paragraph">FB2 note body.</p>
    <p class="paragraph">Second note paragraph.</p>
  </body>
</html>"""

    src = tmp_path / "fb2_src.epub"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", opf)
        zf.writestr("index_split_000.xhtml", toc_xhtml)
        zf.writestr("index_split_001.xhtml", ch1_xhtml)
        zf.writestr("index_split_002.xhtml", note_xhtml)

    # Bottom mode wraps heading-anchored FB2 note with .footnote for CREngine.
    dst_bot = tmp_path / "fb2_bot.epub"
    _, stats = postprocess_epub_zip_with_stats(src, dst_bot, footnote_mode="bottom")
    assert stats.count == 1
    assert stats.max_paragraphs == 2
    with zipfile.ZipFile(dst_bot, "r") as zf:
        n_html = zf.read("index_split_002.xhtml").decode("utf-8")
        assert 'class="footnote"' in n_html
        assert 'id="n_1"' in n_html
        assert "FB2 note body." in n_html
        assert "Second note paragraph." in n_html
        assert "<h1" not in n_html

    # Inline mode flattens note into ch1 and drops emptied split file from OPF spine.
    dst_in = tmp_path / "fb2_in.epub"
    postprocess_epub_zip_with_stats(src, dst_in, footnote_mode="inline")
    with zipfile.ZipFile(dst_in, "r") as zf:
        ch_html = zf.read("index_split_001.xhtml").decode("utf-8")
        new_opf = zf.read("content.opf").decode("utf-8")
        assert "[1: FB2 note body. Second note paragraph.]" in ch_html
        assert 'idref="n1"' not in new_opf
        assert 'idref="ch1"' in new_opf


def test_toc_links_not_treated_as_footnotes() -> None:
    toc = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body><ul><li><a href="ch1.xhtml#c1">1</a></li></ul></body>
</html>"""
    ch1 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body><h1 id="c1">Chapter One</h1><p>Body text without footnotes.</p></body>
</html>"""
    _, stats, empty = transform_epub_footnotes(
        {"toc.xhtml": toc, "ch1.xhtml": ch1},
        mode="inline",
    )
    assert stats.count == 0
    assert not empty


def test_analyze_fb2_footnotes(tmp_path: Path) -> None:
    long_text = "word " * 140
    fb2 = f"""<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <body><section><p>Main text</p></section></body>
  <body name="notes">
    <section id="n1"><title><p>1</p></title><p>Short note.</p></section>
    <section id="n2"><title><p>2</p></title><p>{long_text}</p><p>Second para.</p></section>
  </body>
</FictionBook>"""
    fb2_path = tmp_path / "book.fb2"
    fb2_path.write_text(fb2, encoding="utf-8")
    stats = analyze_fb2_footnotes(fb2_path)
    assert stats.count == 2
    assert stats.max_paragraphs == 2
    assert stats.longest_label == "2"
    assert stats.long_count == 1
    assert stats.max_chars > 650


def test_footnote_warning_and_legacy_normalization() -> None:
    short_stats = FootnoteStats(count=2, max_chars=80, max_paragraphs=1, longest_label="1")
    long_stats = FootnoteStats(count=3, max_chars=1200, max_paragraphs=2, longest_label="2")

    assert (
        build_footnote_warning(
            short_stats,
            mode="bottom",
            render_width=480,
            render_height=800,
            font_size=26,
            line_height=120,
            margin_left=16,
            margin_right=16,
            margin_top=16,
            margin_bottom=40,
        )
        is None
    )

    warn_bot = build_footnote_warning(
        long_stats,
        mode="bottom",
        render_width=480,
        render_height=800,
        font_size=26,
        line_height=120,
        margin_left=16,
        margin_right=16,
        margin_top=16,
        margin_bottom=40,
    )
    assert warn_bot is not None
    assert "1200" in warn_bot
    assert "Inline" in warn_bot

    for non_bottom in ("inline", "after-paragraph", "off"):
        assert (
            build_footnote_warning(
                long_stats,
                mode=non_bottom,
                render_width=480,
                render_height=800,
                font_size=26,
                line_height=120,
                margin_left=16,
                margin_right=16,
                margin_top=16,
                margin_bottom=40,
            )
            is None
        )

    f_port = estimate_footnote_screen_fraction(
        600,
        1,
        render_width=480,
        render_height=800,
        font_size=26,
        line_height=120,
        margin_left=16,
        margin_right=16,
        margin_top=16,
        margin_bottom=40,
    )
    f_land = estimate_footnote_screen_fraction(
        600,
        1,
        render_width=800,
        render_height=480,
        font_size=26,
        line_height=120,
        margin_left=16,
        margin_right=16,
        margin_top=16,
        margin_bottom=40,
    )
    assert f_land > f_port

    assert normalize_footnote_mode(True) == "bottom"
    assert normalize_footnote_mode(False) == "off"
    assert normalize_footnote_mode("Inline (in brackets)") == "inline"
    assert normalize_footnote_mode("Block after paragraph") == "after-paragraph"
    assert resolve_footnote_mode(SimpleNamespace(xtc_footnotes=False)) == "off"
    assert resolve_footnote_mode(SimpleNamespace(xtc_footnote_mode="inline")) == "inline"


def test_verbose_russian_markers_title_match_and_ncx_pruning(tmp_path: Path) -> None:
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="toc" href="index_split_000.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch1" href="index_split_001.xhtml" media-type="application/xhtml+xml"/>
    <item id="n1" href="index_split_002.xhtml" media-type="application/xhtml+xml"/>
    <item id="n13" href="index_split_003.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="toc"/>
    <itemref idref="ch1"/>
    <itemref idref="n1"/>
    <itemref idref="n13"/>
  </spine>
</package>"""
    ncx = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="id-1"/></head>
  <docTitle><text>Book</text></docTitle>
  <navMap>
    <navPoint id="c1" playOrder="1">
      <navLabel><text>Chapter 1</text></navLabel>
      <content src="index_split_001.xhtml"/>
    </navPoint>
    <navPoint id="notes_grp" playOrder="2">
      <navLabel><text>notes</text></navLabel>
      <content src="index_split_000.xhtml#notes"/>
      <navPoint id="np1" playOrder="3">
        <navLabel><text>1</text></navLabel>
        <content src="index_split_002.xhtml"/>
      </navPoint>
      <navPoint id="np13" playOrder="4">
        <navLabel><text>13</text></navLabel>
        <content src="index_split_003.xhtml"/>
      </navPoint>
    </navPoint>
  </navMap>
</ncx>"""
    toc_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body><ul>
    <li><a href="index_split_001.xhtml#ch1">Chapter 1</a></li>
    <li><a id="notes" href="#notes">notes</a><ul>
      <li><a href="index_split_002.xhtml#Note_1">1</a></li>
      <li><a href="index_split_003.xhtml#Note_13">13</a></li>
    </ul></li>
  </ul></body>
</html>"""
    ch1_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h1 id="ch1">Chapter 1</h1>
    <p>Имя Сита<a href="index_split_002.xhtml#Note_1"
      title="Сита — супруга Рамы, мифического царя."><sup>Сноска1</sup></a> и ускорение g<a
      href="index_split_003.xhtml#Note_13"
      title="За нормальное ускорение силы тяжести принято считать 9,8 м/с²."><sup
      class="calibre10">Ссылка13</sup></a>.</p>
  </body>
</html>"""
    n1_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h1 id="Note_1">1</h1>
    <p><strong>Сита</strong> — супруга Рамы, мифического царя.</p>
  </body>
</html>"""
    n13_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h1 id="Note_13">13</h1>
    <p>За нормальное ускорение силы тяжести принято считать 9,8 м/с².</p>
  </body>
</html>"""

    src = tmp_path / "rama_like.epub"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", opf)
        zf.writestr("toc.ncx", ncx)
        zf.writestr("index_split_000.xhtml", toc_xhtml)
        zf.writestr("index_split_001.xhtml", ch1_xhtml)
        zf.writestr("index_split_002.xhtml", n1_xhtml)
        zf.writestr("index_split_003.xhtml", n13_xhtml)

    # Bottom mode: shortens Сноска1/Ссылка13 -> 1/13 and prunes note entries from NCX.
    dst_bot = tmp_path / "bot.epub"
    _, stats_bot = postprocess_epub_zip_with_stats(src, dst_bot, footnote_mode="bottom")
    assert stats_bot.count == 2
    with zipfile.ZipFile(dst_bot) as zf:
        ch1_bot = zf.read("index_split_001.xhtml").decode("utf-8")
        assert ">1<" in ch1_bot
        assert ">13<" in ch1_bot
        assert "Сноска1" not in ch1_bot
        assert "Ссылка13" not in ch1_bot
        ncx_bot = zf.read("toc.ncx").decode("utf-8")
        assert "ns0:" not in ncx_bot
        assert "index_split_001.xhtml" in ncx_bot
        assert "index_split_002.xhtml" not in ncx_bot
        assert "index_split_003.xhtml" not in ncx_bot
        assert "notes_grp" not in ncx_bot

    # Inline mode: clean labels, removes emptied files from spine & NCX.
    dst_in = tmp_path / "in.epub"
    _, stats_in = postprocess_epub_zip_with_stats(src, dst_in, footnote_mode="inline")
    assert stats_in.count == 2
    with zipfile.ZipFile(dst_in) as zf:
        ch1_in = zf.read("index_split_001.xhtml").decode("utf-8")
        assert "[1: Сита — супруга Рамы, мифического царя.]" in ch1_in
        assert "[13: За нормальное ускорение силы тяжести принято считать 9,8 м/с².]" in ch1_in
        opf_in = zf.read("content.opf").decode("utf-8")
        assert 'idref="n1"' not in opf_in
        assert 'idref="n13"' not in opf_in
        ncx_in = zf.read("toc.ncx").decode("utf-8")
        assert "index_split_002.xhtml" not in ncx_in
        assert "notes_grp" not in ncx_in

    # After-paragraph mode: clean superscript marks + block after paragraph.
    dst_blk = tmp_path / "blk.epub"
    postprocess_epub_zip_with_stats(src, dst_blk, footnote_mode="after-paragraph")
    with zipfile.ZipFile(dst_blk) as zf:
        ch1_blk = zf.read("index_split_001.xhtml").decode("utf-8")
        assert '<sup class="xtc-fn-mark">13</sup>' in ch1_blk
        assert 'class="xtc-fn-block"' in ch1_blk


def test_bidirectional_pair_preserves_prose_word() -> None:
    opf = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="end" href="end.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/><itemref idref="end"/></spine>
</package>"""
    ch1 = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <p>Начинает сказываться сила <a id="src1" href="end.xhtml#e1">Кориолиса</a> в полете.</p>
  </body>
</html>""".encode()
    end = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <div id="e1"><p>Отклонение тел из-за вращения Земли. <a href="ch1.xhtml#src1">↩</a></p></div>
  </body>
</html>""".encode()
    files = {"content.opf": opf, "ch1.xhtml": ch1, "end.xhtml": end}

    out_in, stats_in, _ = transform_epub_footnotes(files, "inline")
    assert stats_in.count == 1
    html_in = out_in["ch1.xhtml"].decode("utf-8")
    assert "Кориолиса" in html_in
    assert "[Отклонение тел из-за вращения Земли.]" in html_in
    assert "в полете." in html_in
    assert "href=" not in html_in

    out_blk, _, _ = transform_epub_footnotes(files, "after-paragraph")
    html_blk = out_blk["ch1.xhtml"].decode("utf-8")
    assert "Кориолиса" in html_blk
    assert 'class="xtc-fn-mark"' in html_blk
    assert "Отклонение тел из-за вращения Земли." in html_blk


def test_language_agnostic_css_superscript_cluster_scoring() -> None:
    opf = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="end" href="endnotes.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/><itemref idref="end"/></spine>
</package>"""
    css = b".fn-sup { vertical-align: super; font-size: 0.75em; }"
    ch1 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <p>Pierwsze zdanie z przypisem<a
      href="endnotes.xhtml#e1"><span class="fn-sup">Przyp. 1</span></a> w tekscie.</p>
    <p>Drugie zdanie z przypisem<a
      href="endnotes.xhtml#e2"><span class="fn-sup">Przyp. 2</span></a> na koncu.</p>
  </body>
</html>"""
    end = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <p id="e1">Pierwszy komentarz autora bez linku zwrotnego.</p>
    <p id="e2">Drugi komentarz autora bez linku zwrotnego.</p>
  </body>
</html>"""
    out_in, stats, empty = transform_epub_footnotes(
        {"content.opf": opf, "stylesheet.css": css, "ch1.xhtml": ch1, "endnotes.xhtml": end},
        "inline",
    )
    assert stats.count == 2
    assert "endnotes.xhtml" in empty
    html_in = out_in["ch1.xhtml"].decode("utf-8")
    assert "[1: Pierwszy komentarz autora bez linku zwrotnego.]" in html_in
    assert "[2: Drugi komentarz autora bez linku zwrotnego.]" in html_in


def test_false_positive_guards() -> None:
    long_body = "Long chapter sentence. " * 450  # > 10,000 chars
    opf = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/><itemref idref="ch2"/></spine>
</package>"""
    ch1 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <p><a href="ch2.xhtml#sec1">1</a></p>
    <p id="back1">Intro paragraph with details mentioned later in the book.</p>
    <p>For background see <a href="ch2.xhtml#sec1">Chapter 2</a> right ahead.</p>
  </body>
</html>"""
    ch2 = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <div id="sec1"><p>{long_body}</p></div>
    <p>As discussed earlier <a href="ch1.xhtml#back1">1</a> in the introduction.</p>
  </body>
</html>""".encode()
    _, stats, _ = transform_epub_footnotes(
        {"content.opf": opf, "ch1.xhtml": ch1, "ch2.xhtml": ch2}, "off"
    )
    assert stats.count == 0


def test_fb2epub_span_wrapped_notes_and_title_div_cleanup(tmp_path: Path) -> None:
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="css" href="style.css" media-type="text/css"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>"""
    ncx = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="id"/></head>
  <docTitle><text>Book</text></docTitle>
  <navMap>
    <navPoint id="p1" playOrder="1">
      <navLabel><text>Chapter 1</text></navLabel>
      <content src="ch1.xhtml"/>
    </navPoint>
    <navPoint id="p2" playOrder="2">
      <navLabel><text>Примечания</text></navLabel>
      <content src="ch2.xhtml"/>
    </navPoint>
  </navMap>
</ncx>"""
    css = ".a { font-size: 0.7em; vertical-align: super; }"
    ch1 = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <head><link rel="stylesheet" href="style.css" type="text/css"/></head>
  <body>
    <p>First claim<a href="ch2.xhtml#id72" class="a">[1]</a> in text.</p>
    <p>Second claim<a href="ch2.xhtml#id71" class="a">[2]</a> in text.</p>
  </body>
</html>"""
    ch2 = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <head><link rel="stylesheet" href="style.css" type="text/css"/></head>
  <body>
    <div class="title"><p class="p">Примечания</p></div>
    <span id="id72"><div class="title1"><p class="p">1</p></div>
      <p class="p1">First endnote body text.</p></span>
    <span id="id71"><div class="title1"><p class="p">2</p></div>
      <p class="p1">Second endnote first para.</p>
      <p class="p1">Second endnote second para.</p></span>
  </body>
</html>"""

    src = tmp_path / "fb2epub.epub"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("OPS/content.opf", opf)
        zf.writestr("OPS/toc.ncx", ncx)
        zf.writestr("OPS/style.css", css)
        zf.writestr("OPS/ch1.xhtml", ch1)
        zf.writestr("OPS/ch2.xhtml", ch2)

    # off without mark_refs preserves ch1 bytes; off with mark_refs tags xtc-fn-ref.
    dst_off_raw = tmp_path / "off_raw.epub"
    _, stats_raw = postprocess_epub_zip_with_stats(src, dst_off_raw, footnote_mode="off")
    assert stats_raw.count == 2
    assert stats_raw.max_paragraphs == 2
    assert stats_raw.longest_label == "2"
    with zipfile.ZipFile(dst_off_raw, "r") as zf:
        assert "xtc-fn-ref" not in zf.read("OPS/ch1.xhtml").decode("utf-8")

    dst_off_mark = tmp_path / "off_mark.epub"
    postprocess_epub_zip_with_stats(src, dst_off_mark, footnote_mode="off", mark_footnote_refs=True)
    with zipfile.ZipFile(dst_off_mark, "r") as zf:
        assert 'class="a xtc-fn-ref"' in zf.read("OPS/ch1.xhtml").decode("utf-8")

    # bottom promotes <span> -> <div>, strips .title1 header, prepends bold label, marks refs.
    dst_bot = tmp_path / "bot.epub"
    postprocess_epub_zip_with_stats(src, dst_bot, footnote_mode="bottom", mark_footnote_refs=True)
    with zipfile.ZipFile(dst_bot, "r") as zf:
        ch1_bot = zf.read("OPS/ch1.xhtml").decode("utf-8")
        ch2_bot = zf.read("OPS/ch2.xhtml").decode("utf-8")
        ncx_bot = zf.read("OPS/toc.ncx").decode("utf-8")
        assert "xtc-fn-ref" in ch1_bot
        assert "<div" in ch2_bot and 'id="id72"' in ch2_bot and 'class="footnote"' in ch2_bot
        assert "<span id=\"id72\"" not in ch2_bot
        assert "title1" not in ch2_bot
        assert 'class="xtc-fn-label">1. ' in ch2_bot
        assert "First endnote body text." in ch2_bot
        assert "ch2.xhtml" not in ncx_bot

    # inline and after-paragraph remove emptied ch2.xhtml from spine and NCX.
    for mode, marker in (("inline", "xtc-fn-inline"), ("after-paragraph", "xtc-fn-mark")):
        dst_m = tmp_path / f"{mode}.epub"
        postprocess_epub_zip_with_stats(src, dst_m, footnote_mode=mode, mark_footnote_refs=True)
        with zipfile.ZipFile(dst_m, "r") as zf:
            ch1_m = zf.read("OPS/ch1.xhtml").decode("utf-8")
            opf_m = zf.read("OPS/content.opf").decode("utf-8")
            ncx_m = zf.read("OPS/toc.ncx").decode("utf-8")
            assert marker in ch1_m
            assert "First endnote body text." in ch1_m
            assert "Second endnote second para." in ch1_m
            assert 'idref="ch2"' not in opf_m
            assert "ch2.xhtml" not in ncx_m


def test_chapter_heading_toc_links_not_footnotes_and_valid_edge_cases() -> None:
    # 1. EPUB 3 chapter heading with two links pointing to trailing contents.xhtml (epub:type=toc).
    opf_epub3 = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <manifest>
    <item id="ch3" href="chapter3.xhtml" media-type="application/xhtml+xml"/>
    <item id="contents" href="contents.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch3"/>
    <itemref idref="contents" linear="no"/>
  </spine>
  <guide><reference href="contents.xhtml" title="Contents" type="toc"/></guide>
</package>"""
    ch3_epub3 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <body>
    <h2 class="CHAPTER" id="ch3">
      <span class="CN"><a href="contents.xhtml#c_ch3">3.</a></span>
      <span class="CT"><a href="contents.xhtml#c_ch3">Attention</a></span>
    </h2>
    <p>Opening body paragraph after the heading.</p>
  </body>
</html>"""
    contents_epub3 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <body>
    <section epub:type="toc" role="doc-toc">
      <ol class="toc">
        <li id="c_ch3"><a href="chapter3.xhtml#ch3">3. Attention</a></li>
      </ol>
    </section>
  </body>
</html>"""
    _, stats_e3, _ = transform_epub_footnotes(
        {"content.opf": opf_epub3, "chapter3.xhtml": ch3_epub3, "contents.xhtml": contents_epub3},
        "inline",
    )
    assert stats_e3.count == 0

    # 2. EPUB 2 variant without epub:type="toc", <guide>, or <ol> (circular link-only target).
    opf_epub2 = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ch3" href="chapter3.xhtml" media-type="application/xhtml+xml"/>
    <item id="contents" href="contents.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch3"/><itemref idref="contents"/></spine>
</package>"""
    ch3_epub2 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h2 id="ch3">Chapter <a href="contents.xhtml#c_ch3">Attention</a></h2>
    <p>Opening body paragraph after the heading.</p>
  </body>
</html>"""
    contents_epub2 = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <p id="c_ch3"><a href="chapter3.xhtml#ch3">3. Attention</a></p>
  </body>
</html>"""
    _, stats_e2, _ = transform_epub_footnotes(
        {"content.opf": opf_epub2, "chapter3.xhtml": ch3_epub2, "contents.xhtml": contents_epub2},
        "inline",
    )
    assert stats_e2.count == 0

    # 3. Valid footnote inside a chapter heading must still be detected.
    opf_valid = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ch3" href="chapter3.xhtml" media-type="application/xhtml+xml"/>
    <item id="notes" href="notes.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch3"/><itemref idref="notes"/></spine>
</package>"""
    ch3_valid = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <h2>3. Attention<sup><a id="r1" href="notes.xhtml#fn1">1</a></sup></h2>
    <p>Claim<sup><a id="r2" href="notes.xhtml#fn2">2</a></sup> in text.</p>
  </body>
</html>"""
    notes_valid = b"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <body>
    <p id="fn1"><a href="chapter3.xhtml#r1">1.</a> Explanatory note text.</p>
    <p id="fn2"><a href="https://example.com/paper">https://example.com/paper</a>
      <a href="chapter3.xhtml#r2">&#8617;</a></p>
  </body>
</html>"""
    out_valid, stats_valid, _ = transform_epub_footnotes(
        {"content.opf": opf_valid, "chapter3.xhtml": ch3_valid, "notes.xhtml": notes_valid},
        "inline",
    )
    assert stats_valid.count == 2
    html_valid = out_valid["chapter3.xhtml"].decode("utf-8")
    assert "[1: Explanatory note text.]" in html_valid
    assert "[2: https://example.com/paper]" in html_valid


