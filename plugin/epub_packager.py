"""OEBBook -> clean temporary EPUB packager with metadata, cover, and CSS cleanup."""

from __future__ import annotations

import os
import posixpath
import re
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from .constants import DEFAULT_FOOTNOTE_MODE, normalize_footnote_mode
from .footnotes import FootnoteStats, transform_epub_footnotes_detailed

# Regex rules for optional e-paper CSS sanitization.
_PROBLEMATIC_CSS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"position\s*:\s*(?:fixed|absolute|sticky)\s*[^;{}]*;?", re.IGNORECASE),
    re.compile(r"display\s*:\s*(?:flex|grid|inline-flex|inline-grid)\s*[^;{}]*;?", re.IGNORECASE),
    re.compile(r"transform\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"animation\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"transition\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"box-shadow\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"text-shadow\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"overflow\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"z-index\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"background(?:-color)?\s*:[^;{}]*;?", re.IGNORECASE),
    re.compile(r"(?<![a-z-])color\s*:[^;{}]*;?", re.IGNORECASE),
)

_AT_RULES_WITH_BLOCKS: tuple[str, ...] = ("@keyframes", "@supports", "@media")
_INLINE_STYLE_RE = re.compile(r"""style\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL)
_DATA_URI_RE = re.compile(r"""(src\s*=\s*)(["'])data:[^"']+\2""", re.IGNORECASE)
_COVER_HINT_RE = re.compile(r"titlepage|cover", re.IGNORECASE)
_HTML_EXTS = (".xhtml", ".html", ".htm")


@dataclass
class PackagedBook:
    """Result of packaging a Calibre OEBBook into a temporary EPUB."""

    epub_path: Path
    title: str
    author: str
    publisher: str
    language: str
    cover_image: Image.Image | None
    footnote_stats: FootnoteStats = field(default_factory=FootnoteStats)


def _strip_at_blocks(css: str, at_rule: str) -> str:
    """Remove @-rule blocks with balanced brace matching."""
    out: list[str] = []
    pos = 0
    lower = css.lower()
    needle = at_rule.lower()
    while pos < len(css):
        idx = lower.find(needle, pos)
        if idx == -1:
            out.append(css[pos:])
            break
        out.append(css[pos:idx])
        brace = css.find("{", idx)
        if brace == -1:
            out.append(css[idx:])
            break
        depth = 1
        j = brace + 1
        while j < len(css) and depth > 0:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
            j += 1
        pos = j
    return "".join(out)


def clean_css(css: str) -> str:
    """Remove layout-breaking CSS rules that harm e-ink pagination."""
    cleaned = css
    for rule in _AT_RULES_WITH_BLOCKS:
        cleaned = _strip_at_blocks(cleaned, rule)
    for pattern in _PROBLEMATIC_CSS_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return cleaned


def clean_xhtml(markup: str) -> str:
    """Sanitize inline styles and strip data URIs in an XHTML document."""
    def _clean_style_attr(match: re.Match[str]) -> str:
        quote = match.group(1)
        body = match.group(2)
        for pattern in _PROBLEMATIC_CSS_PATTERNS:
            body = pattern.sub("", body)
        return f"style={quote}{body}{quote}"

    result = _INLINE_STYLE_RE.sub(_clean_style_attr, markup)
    result = _DATA_URI_RE.sub(r"\1\2#\2", result)
    return result


def _strip_empty_note_spine_items(
    opf_path: str,
    opf_text: str,
    empty_note_files: set[str],
) -> str:
    if not empty_note_files:
        return opf_text
    base_dir = posixpath.dirname(opf_path)
    drop_ids: set[str] = set()
    for m in re.finditer(r"""<item\b[^>]*>""", opf_text, re.IGNORECASE):
        tag = m.group(0)
        id_m = re.search(r"""\bid\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
        href_m = re.search(r"""\bhref\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
        if not id_m or not href_m:
            continue
        href = href_m.group(1).split("#", 1)[0]
        resolved = posixpath.normpath(posixpath.join(base_dir, href) if base_dir else href)
        if resolved.startswith("./"):
            resolved = resolved[2:]
        if resolved in empty_note_files:
            drop_ids.add(id_m.group(1))
    if not drop_ids:
        return opf_text

    def _drop_itemref(match: re.Match[str]) -> str:
        return "" if match.group(1) in drop_ids else match.group(0)

    return re.sub(
        r"""<itemref\b[^>]*\bidref\s*=\s*["']([^"']+)["'][^>]*/?>\s*""",
        _drop_itemref,
        opf_text,
        flags=re.IGNORECASE,
    )


def _prune_ncx_navpoints(ncx_path: str, ncx_bytes: bytes, drop_files: set[str]) -> bytes:
    """Remove NCX navPoints targeting *drop_files* and empty parent groups."""
    if not drop_files:
        return ncx_bytes
    try:
        root = ET.fromstring(ncx_bytes.decode("utf-8", errors="replace"))
    except ET.ParseError:
        return ncx_bytes

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[1].lower() if "}" in tag else tag.lower()

    base_dir = posixpath.dirname(ncx_path)

    def _resolve(src: str) -> str:
        raw = urllib.parse.unquote(src.strip()).split("#", 1)[0]
        if not raw:
            return ""
        joined = posixpath.normpath(posixpath.join(base_dir, raw) if base_dir else raw)
        return joined[2:] if joined.startswith("./") else joined

    removed_any = False

    def _prune(parent: ET.Element) -> None:
        nonlocal removed_any
        for child in list(parent):
            if _local(child.tag) != "navpoint":
                _prune(child)
                continue
            had_children = any(_local(sub.tag) == "navpoint" for sub in child)
            _prune(child)
            has_children = any(_local(sub.tag) == "navpoint" for sub in child)
            content = next((sub for sub in child if _local(sub.tag) == "content"), None)
            target = _resolve(content.attrib.get("src", "")) if content is not None else ""
            if (target and target in drop_files) or (had_children and not has_children):
                parent.remove(child)
                removed_any = True

    _prune(root)
    if not removed_any:
        return ncx_bytes

    ncx_ns = ""
    if root.tag.startswith("{") and "}" in root.tag:
        ncx_ns = root.tag[1:].split("}", 1)[0]
        prefix = f"{{{ncx_ns}}}"
        for el in root.iter():
            if el.tag.startswith(prefix):
                el.tag = el.tag[len(prefix) :]
        if "xmlns" not in root.attrib:
            root.attrib["xmlns"] = ncx_ns
    xml_str = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="utf-8"?>\n{xml_str}'.encode()


def apply_plumber_overrides(opts: Any, input_fmt: str) -> None:
    """Disable Calibre Plumber transforms that distort XTC layout vs Live Preview."""
    # Prevent Calibre's Plumber from stacking default 5pt margins, font-size
    # rescaling, and 120% minimum line-height on top of XTC's own CREngine
    # layout settings so converted output matches Live Preview 1:1.
    opts.margin_left = -1
    opts.margin_right = -1
    opts.margin_top = -1
    opts.margin_bottom = -1
    opts.disable_font_rescaling = True
    opts.minimum_line_height = 0.0
    opts.remove_fake_margins = False
    if (input_fmt or "").lower() == "epub":
        opts.page_breaks_before = None
        opts.chapter_mark = "none"


def postprocess_epub_zip_with_stats(
    src_epub: Path,
    dst_epub: Path,
    *,
    clean_css_enabled: bool = False,
    strip_cover_spine: bool = False,
    footnote_mode: str = DEFAULT_FOOTNOTE_MODE,
    mark_footnote_refs: bool = False,
) -> tuple[Path, FootnoteStats]:
    """Optionally transform footnotes, sanitize CSS/XHTML, and clean OPF spine & NCX TOC."""
    with zipfile.ZipFile(src_epub, "r") as zin:
        entries = list(zin.infolist())
        raw_map: dict[str, bytes] = {item.filename: zin.read(item.filename) for item in entries}

    # Pass HTML + CSS + OPF so spine order and stylesheet superscript classes inform detection.
    analysis_exts = _HTML_EXTS + (".css", ".opf")
    analysis_files = {k: v for k, v in raw_map.items() if k.lower().endswith(analysis_exts)}
    fn_res = transform_epub_footnotes_detailed(
        analysis_files, mode=footnote_mode, mark_refs=mark_footnote_refs
    )
    for k, v in fn_res.files.items():
        if k.lower().endswith(_HTML_EXTS):
            raw_map[k] = v

    fn_stats = fn_res.stats
    empty_note_files = fn_res.empty_note_files
    norm_fn_mode = normalize_footnote_mode(footnote_mode)

    # Detect leading HTML cover spine items upfront so NCX pruning works even when
    # toc.ncx precedes the OPF file in ZIP order.
    opf_cover_ids_by_file: dict[str, set[str]] = {}
    stripped_cover_files: set[str] = set()
    if strip_cover_spine:
        for name, raw in raw_map.items():
            if not name.lower().endswith(".opf"):
                continue
            opf_text = raw.decode("utf-8", errors="replace")
            id_to_href: dict[str, str] = {}
            cover_ids: set[str] = set()
            for m in re.finditer(r"""<item\b[^>]*>""", opf_text, re.IGNORECASE):
                tag = m.group(0)
                id_m = re.search(r"""\bid\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
                href_m = re.search(r"""\bhref\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
                if not id_m or not href_m:
                    continue
                item_id, href = id_m.group(1), href_m.group(1)
                clean_href = urllib.parse.unquote(href.strip()).split("#", 1)[0]
                id_to_href[item_id] = clean_href
                if (
                    _COVER_HINT_RE.search(item_id) or _COVER_HINT_RE.search(clean_href)
                ) and clean_href.lower().endswith(_HTML_EXTS):
                    cover_ids.add(item_id)
            if not cover_ids:
                continue
            spine_block = re.search(
                r"""<spine\b[^>]*>.*?</spine>""", opf_text, re.IGNORECASE | re.DOTALL
            )
            spine_src = spine_block.group(0) if spine_block else opf_text
            all_itemrefs = list(
                re.finditer(
                    r"""<itemref\b[^>]*\bidref\s*=\s*["']([^"']+)["'][^>]*/?>""",
                    spine_src,
                    re.IGNORECASE,
                )
            )
            if len(all_itemrefs) <= 1:
                continue
            leading_strip_ids: list[str] = []
            for ref_m in all_itemrefs:
                if len(leading_strip_ids) >= len(all_itemrefs) - 1:
                    break
                ref_id = ref_m.group(1)
                if ref_id not in cover_ids:
                    break
                leading_strip_ids.append(ref_id)
            if leading_strip_ids:
                opf_cover_ids_by_file[name] = set(leading_strip_ids)
                base_dir = posixpath.dirname(name)
                for ref_id in leading_strip_ids:
                    href = id_to_href.get(ref_id, "")
                    if href:
                        resolved = posixpath.normpath(
                            posixpath.join(base_dir, href) if base_dir else href
                        )
                        if resolved.startswith("./"):
                            resolved = resolved[2:]
                        stripped_cover_files.add(resolved)

    toc_drop_files = (
        (empty_note_files | fn_res.note_only_files) if norm_fn_mode != "off" else set()
    ) | stripped_cover_files

    with zipfile.ZipFile(dst_epub, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        # Write mimetype first and uncompressed per EPUB spec.
        if "mimetype" in raw_map:
            info = zipfile.ZipInfo("mimetype")
            info.compress_type = zipfile.ZIP_STORED
            zout.writestr(info, raw_map["mimetype"])

        for item in entries:
            if item.filename == "mimetype":
                continue
            raw = raw_map[item.filename]
            lower = item.filename.lower()

            if clean_css_enabled and lower.endswith(".css"):
                text = raw.decode("utf-8", errors="replace")
                raw = clean_css(text).encode("utf-8")
            elif clean_css_enabled and lower.endswith(_HTML_EXTS):
                text = raw.decode("utf-8", errors="replace")
                raw = clean_xhtml(text).encode("utf-8")
            elif lower.endswith(".opf") and (
                item.filename in opf_cover_ids_by_file or empty_note_files
            ):
                text = raw.decode("utf-8", errors="replace")
                strip_ids = opf_cover_ids_by_file.get(item.filename)
                if strip_ids:
                    # Remove consecutive leading cover/titlepage itemrefs (e.g. when
                    # Calibre's CoverManager prepends titlepage ahead of cover.xhtml).
                    while True:
                        spine_match = re.search(
                            r"""(<spine\b[^>]*>\s*)(<itemref\b[^>]*\bidref\s*=\s*["']([^"']+)["'][^>]*/?>)""",
                            text,
                            re.IGNORECASE,
                        )
                        if not spine_match or spine_match.group(3) not in strip_ids:
                            break
                        start, end = spine_match.span(2)
                        text = text[:start] + text[end:]
                if empty_note_files:
                    text = _strip_empty_note_spine_items(item.filename, text, empty_note_files)
                raw = text.encode("utf-8")
            elif lower.endswith(".ncx") and toc_drop_files:
                raw = _prune_ncx_navpoints(item.filename, raw, toc_drop_files)

            info = zipfile.ZipInfo(item.filename, date_time=item.date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(info, raw)
    return dst_epub, fn_stats


def postprocess_epub_zip(
    src_epub: Path,
    dst_epub: Path,
    *,
    clean_css_enabled: bool = False,
    strip_cover_spine: bool = False,
    footnote_mode: str = DEFAULT_FOOTNOTE_MODE,
) -> Path:
    """Optionally sanitize CSS/XHTML, rewrite footnotes, and clean OPF spine."""
    path, _ = postprocess_epub_zip_with_stats(
        src_epub,
        dst_epub,
        clean_css_enabled=clean_css_enabled,
        strip_cover_spine=strip_cover_spine,
        footnote_mode=footnote_mode,
    )
    return path


def extract_oeb_metadata(oeb_book: Any) -> tuple[str, str, str, str]:
    """Extract (title, author, publisher, language) strings from a Calibre OEBBook."""
    meta = getattr(oeb_book, "metadata", None)
    if meta is None:
        return "", "", "", ""

    def _first(attr: str) -> str:
        vals = getattr(meta, attr, None)
        if vals:
            return str(vals[0])
        return ""

    title = _first("title")
    creators = getattr(meta, "creator", None) or []
    author = ", ".join(str(c) for c in creators)
    publisher = _first("publisher")
    language = _first("language")
    return title, author, publisher, language


def extract_oeb_cover(oeb_book: Any, log: Any = None) -> Image.Image | None:
    """Extract cover image from a Calibre OEBBook as a Pillow Image, if present."""
    manifest = getattr(oeb_book, "manifest", None)
    if manifest is None:
        return None

    cover_item = None

    # 1. EPUB3 manifest cover-image property or cover ID heuristic
    for item in manifest:
        media_type = str(getattr(item, "media_type", "") or "")
        if not media_type.startswith("image/"):
            continue
        props = str(getattr(item, "properties", "") or "")
        item_id = str(getattr(item, "id", "") or "").lower()
        if "cover-image" in props or "cover" in item_id:
            cover_item = item
            break

    # 2. Metadata cover reference
    if cover_item is None:
        meta = getattr(oeb_book, "metadata", None)
        cover_meta = getattr(meta, "cover", None) if meta is not None else None
        if cover_meta:
            cover_id = str(cover_meta[0] if isinstance(cover_meta, (list, tuple)) else cover_meta)
            for item in manifest:
                if str(getattr(item, "id", "")) == cover_id:
                    media_type = str(getattr(item, "media_type", "") or "")
                    if media_type.startswith("image/"):
                        cover_item = item
                        break

    # 3. Guide reference to an image cover
    if cover_item is None:
        guide = getattr(oeb_book, "guide", None) or []
        hrefs = getattr(manifest, "hrefs", {})
        for ref in guide:
            rtype = str(getattr(ref, "type", "") or "").lower()
            if "cover" in rtype:
                href = str(getattr(ref, "href", "") or "").split("#", 1)[0]
                candidate = hrefs.get(href)
                if candidate is not None:
                    mt = str(getattr(candidate, "media_type", "") or "")
                    if mt.startswith("image/"):
                        cover_item = candidate
                        break

    if cover_item is None:
        return None

    try:
        raw = cover_item.data
        if not raw:
            return None
        img = Image.open(BytesIO(raw))
        img.load()
        return img
    except Exception as exc:
        if log is not None:
            log.warning(f"Failed to decode cover image: {exc}")
        return None


def package_oeb_to_epub(
    oeb_book: Any,
    input_plugin: Any,
    opts: Any,
    log: Any,
    work_dir: Path | None = None,
    *,
    clean_css_enabled: bool = False,
    strip_cover_spine: bool = True,
    footnote_mode: str = DEFAULT_FOOTNOTE_MODE,
) -> PackagedBook:
    """Serialize a Calibre OEBBook into a temporary EPUB for crengine-ng WASM."""
    from calibre.customize.ui import plugin_for_output_format

    title, author, publisher, language = extract_oeb_metadata(oeb_book)
    cover_img = extract_oeb_cover(oeb_book, log=log)

    if work_dir is None:
        work_dir = Path(tempfile.mkdtemp(prefix="xtc_epub_"))
    else:
        work_dir.mkdir(parents=True, exist_ok=True)

    raw_epub = work_dir / "source.epub"
    epub_plugin = plugin_for_output_format("epub")
    if epub_plugin is None:
        raise RuntimeError("Calibre built-in EPUB Output plugin is not available")

    # Build lightweight EPUB options copy to avoid mutating caller opts.
    from copy import copy

    epub_opts = copy(opts)
    defaults = {
        "extract_to": None,
        "epub_inline_toc": False,
        "epub_toc_at_end": False,
        "epub_flatten": False,
        "epub_version": "2",
        "dont_split_on_page_breaks": True,
        "flow_size": 0,
        "no_default_epub_cover": True,
        "no_svg_cover": True,
        "preserve_cover_aspect_ratio": True,
        "epub_max_image_size": "none",
        "toc_title": None,
    }
    for key, value in defaults.items():
        if not hasattr(epub_opts, key):
            setattr(epub_opts, key, value)
    # Force EPUB 2 and disable splitting/rescaling for the internal CREngine
    # handoff so page breaks and images match Live Preview 1:1.
    epub_opts.epub_version = "2"
    epub_opts.flow_size = 0
    epub_opts.dont_split_on_page_breaks = True
    epub_opts.epub_max_image_size = "none"

    epub_plugin.convert(oeb_book, str(raw_epub), input_plugin, epub_opts, log)

    processed_epub = work_dir / "book.epub"
    final_epub, fn_stats = postprocess_epub_zip_with_stats(
        raw_epub,
        processed_epub,
        clean_css_enabled=clean_css_enabled,
        strip_cover_spine=strip_cover_spine and cover_img is not None,
        footnote_mode=footnote_mode,
    )
    if os.path.exists(raw_epub):
        try:
            raw_epub.unlink()
        except OSError:
            pass

    return PackagedBook(
        epub_path=final_epub,
        title=title,
        author=author,
        publisher=publisher,
        language=language,
        cover_image=cover_img,
        footnote_stats=fn_stats,
    )
