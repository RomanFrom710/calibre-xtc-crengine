"""Footnote detection, sizing analysis, warning text, and EPUB rewriting.

Supports EPUB 3 semantic footnotes (`epub:type="noteref"` / `footnote`),
EPUB 2 conventions (superscript short links to note blocks with backlinks),
and Calibre FB2-to-EPUB 2 heading-anchored split notes.

Uses only the Python standard library (`xml.etree.ElementTree`) so the plugin
stays pure Python with zero extra runtime dependencies.
"""

from __future__ import annotations

import html.entities
import math
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .constants import DEFAULT_FOOTNOTE_MODE, normalize_footnote_mode

XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", XHTML_NS)
ET.register_namespace("epub", EPUB_NS)
ET.register_namespace("xlink", XLINK_NS)

_ENTITY_RE = re.compile(r"&([a-zA-Z][a-zA-Z0-9]+);")
_XML_ENTITIES = frozenset({"amp", "lt", "gt", "quot", "apos"})

_HTML_EXTS = (".xhtml", ".html", ".htm")
_ANALYSIS_EXTS = (".xhtml", ".html", ".htm", ".css", ".opf")
_BLOCK_TAGS = frozenset({"aside", "li", "section", "div", "p"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_MAJOR_HEADINGS = frozenset({"h1", "h2", "h3"})
_NOTE_BODY_SIBLINGS = frozenset({"p", "div", "blockquote", "ul", "ol", "pre"})
_INLINE_TAGS = frozenset({"a", "span", "sup", "sub", "b", "strong", "i", "em", "small"})
_HOST_BLOCK_TAGS = frozenset({"p", "blockquote", "div", "h1", "h2", "h3", "h4", "h5", "h6"})
_SOLE_LINK_BLOCK_TAGS = frozenset(
    {"p", "li", "div", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6"}
)

_EXPLICIT_NOTEREF_TYPES = frozenset({"noteref"})
_EXPLICIT_NOTEREF_ROLES = frozenset({"doc-noteref"})
_EXPLICIT_NOTEREF_CLASSES = frozenset({"noteref", "footnote-ref", "fnref", "fn-ref"})

_EXPLICIT_TARGET_TYPES = frozenset({"footnote", "note", "rearnote"})
_EXPLICIT_TARGET_ROLES = frozenset({"doc-footnote", "doc-note", "doc-rearnote"})
_EXPLICIT_TARGET_CLASSES = frozenset(
    {
        "footnote",
        "note",
        "note1",
        "note2",
        "note3",
        "endnote",
        "rearnote",
        "fn",
        "ntb",
        "ntb-txt",
        "ntb-txt-j",
    }
)
_CRENGINE_RECOGNIZED_CLASSES = frozenset(
    {"footnote", "note", "note1", "note2", "note3", "ntb", "ntb-txt", "ntb-txt-j"}
)
_TOC_EPUB_TYPES = frozenset({"toc", "landmarks", "page-list", "loi", "lot"})
_TOC_ROLES = frozenset({"doc-toc", "doc-pagelist"})

_PURE_MARKER_RE = re.compile(
    r"^(?:[\[\(\{]?(?:\d{1,4}|[*†‡§#]{1,3}|[\u2460-\u2473]|[a-zA-Zа-яА-Я]\d{1,3})[\]\)\}\.]?"
    r"|[\[\(\{](?:[a-zA-Zа-яА-Я]|[ivxlcdmIVXLCDM]{1,4})[\]\)\}])$"
)
_PREFIXED_MARKER_RE = re.compile(
    r"^[\[\(\{]?[^\d\s\[\(\{]{1,14}[\.\s#№_-]{0,3}(\d{1,4}|[*†‡§]{1,3})[\]\)\}\.]?$"
)
_NOTE_ID_RE = re.compile(r"(?:^|[_-])(?:fn|ftn|note|n|endnote|footnote|com)\d*", re.IGNORECASE)
_NOTE_FILE_RE = re.compile(r"(?:note|foot|endnote|split)", re.IGNORECASE)
_BACKLINK_TEXT_RE = re.compile(r"^(?:[↩↑^←]+|back|return|назад)$", re.IGNORECASE)
_EMPTY_HEADING_RE = re.compile(
    r"^(?:notes?|footnotes?|endnotes?|примечания|сноски|комментарии|\d+)$",
    re.IGNORECASE,
)
_WS_RE = re.compile(r"\s+")
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_VERTICAL_ALIGN_SUP_RE = re.compile(r"vertical-align\s*:\s*(?:super|sub)\b", re.IGNORECASE)
_CSS_CLASS_RE = re.compile(r"\.([A-Za-z_-][A-Za-z0-9_-]*)")
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)

_MAX_HEURISTIC_FOOTNOTE_CHARS = 8000
_MAX_STRONG_EVIDENCE_CHARS = 4000
_LONG_FOOTNOTE_THRESHOLD = 400

_INLINE_STYLE_CSS = ".xtc-fn-inline { font-size: 0.88em; font-style: italic; }"
_AFTER_PARAGRAPH_STYLE_CSS = (
    ".xtc-fn-mark { vertical-align: super; font-size: 0.75em; }\n"
    ".xtc-fn-block { display: block; font-size: 0.86em; line-height: 1.15; "
    "margin: 0.35em 0 0.55em 0.6em; padding: 0.15em 0 0.15em 0.5em; "
    "border-left: 2px solid #000; }\n"
    ".xtc-fn-block p { margin: 0.15em 0; text-indent: 0; }\n"
    ".xtc-fn-label { font-weight: bold; }"
)


@dataclass(frozen=True)
class FootnoteStats:
    """Summary of footnotes found inside an e-book."""

    count: int = 0
    max_chars: int = 0
    max_paragraphs: int = 0
    longest_label: str = ""
    long_count: int = 0


@dataclass(frozen=True)
class FootnoteTransformResult:
    """Detailed result of analyzing and optionally transforming EPUB footnotes."""

    files: dict[str, bytes]
    stats: FootnoteStats
    empty_note_files: set[str]
    note_only_files: set[str]


def estimate_footnote_screen_fraction(
    max_chars: int,
    max_paragraphs: int,
    *,
    render_width: int,
    render_height: int,
    font_size: int,
    line_height: int,
    margin_left: int,
    margin_right: int,
    margin_top: int,
    margin_bottom: int,
) -> float:
    """Estimate fraction of usable page height needed by the longest footnote."""
    if max_chars <= 0:
        return 0.0
    usable_w = max(80, render_width - margin_left - margin_right)
    usable_h = max(100, render_height - margin_top - margin_bottom)
    fn_font = max(8.0, font_size * 0.85)
    chars_per_line = max(10, int(usable_w / (0.52 * fn_font)))
    est_lines = math.ceil(max_chars / chars_per_line) + max(0, max_paragraphs - 1)
    est_height = est_lines * fn_font * (line_height / 100.0)
    return est_height / usable_h


def build_footnote_warning(
    stats: FootnoteStats,
    *,
    mode: str,
    render_width: int,
    render_height: int,
    font_size: int,
    line_height: int,
    margin_left: int,
    margin_right: int,
    margin_top: int,
    margin_bottom: int,
) -> str | None:
    """Return a user-facing warning if bottom-of-page footnotes may overflow."""
    if normalize_footnote_mode(mode) != "bottom" or stats.count <= 0 or stats.max_chars <= 0:
        return None
    frac = estimate_footnote_screen_fraction(
        stats.max_chars,
        stats.max_paragraphs,
        render_width=render_width,
        render_height=render_height,
        font_size=font_size,
        line_height=line_height,
        margin_left=margin_left,
        margin_right=margin_right,
        margin_top=margin_top,
        margin_bottom=margin_bottom,
    )
    pct = max(1, int(round(frac * 100)))
    if frac >= 0.85:
        return (
            f"Warning: Longest footnote is {stats.max_chars} chars (~{pct}% of screen height) "
            "and may overflow the bottom of the page. Consider switching to Inline or Block "
            "after paragraph."
        )
    if frac >= 0.45 or stats.max_chars >= 600:
        return (
            f"Note: Longest footnote is {stats.max_chars} chars (~{pct}% of screen height). "
            "Bottom-of-page footnotes may crowd or overflow the screen; consider Inline or "
            "Block after paragraph."
        )
    return None


def _normalize_html_entities(text: str) -> str:
    """Convert HTML named entities (e.g. &nbsp;, &mdash;) to numeric XML entities."""
    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in _XML_ENTITIES:
            return match.group(0)
        codepoint = html.entities.name2codepoint.get(name)
        if codepoint is None:
            return match.group(0)
        return f"&#{codepoint};"

    return _ENTITY_RE.sub(_repl, text)


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _namespace_of(root: ET.Element) -> str:
    if root.tag.startswith("{") and "}" in root.tag:
        return root.tag[1:].split("}", 1)[0]
    return ""


def _make_el(ns: str, local_name: str, attrib: dict[str, str] | None = None) -> ET.Element:
    tag = f"{{{ns}}}{local_name}" if ns else local_name
    return ET.Element(tag, attrib or {})


def _attr_tokens(elem: ET.Element, attr_name: str) -> set[str]:
    val = elem.attrib.get(attr_name, "")
    return {tok.lower() for tok in val.split() if tok}


def _get_epub_type_tokens(elem: ET.Element) -> set[str]:
    tokens = _attr_tokens(elem, f"{{{EPUB_NS}}}type")
    tokens |= _attr_tokens(elem, "epub:type")
    return tokens


def _get_id(elem: ET.Element) -> str:
    return elem.attrib.get("id", "") or elem.attrib.get(
        "{http://www.w3.org/XML/1998/namespace}id", ""
    )


def _build_parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in parent}


def _elem_text(elem: ET.Element) -> str:
    return "".join(elem.itertext())


def _collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _resolve_href(current_path: str, href: str) -> tuple[str, str] | None:
    raw = href.strip()
    if not raw or "#" not in raw:
        return None
    lower = raw.lower()
    if lower.startswith(("http://", "https://", "mailto:", "javascript:", "data:")):
        return None
    path_part, frag = raw.split("#", 1)
    frag = urllib.parse.unquote(frag).strip()
    if not frag:
        return None
    if not path_part:
        return current_path, frag
    path_part = urllib.parse.unquote(path_part)
    base_dir = posixpath.dirname(current_path)
    joined = posixpath.normpath(posixpath.join(base_dir, path_part) if base_dir else path_part)
    if joined.startswith("./"):
        joined = joined[2:]
    return joined, frag


def _normalize_label(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and (
        (text[0] == "[" and text[-1] == "]")
        or (text[0] == "(" and text[-1] == ")")
        or (text[0] == "{" and text[-1] == "}")
    ):
        text = text[1:-1].strip()
    return text.rstrip(".").strip()


def _strip_leading_marker(text: str, label: str) -> str:
    stripped = text.strip()
    if not stripped or not label:
        return stripped
    esc = re.escape(label)
    pattern = re.compile(
        rf"^(?:\[\s*{esc}\s*\]|\(\s*{esc}\s*\)|{esc}[.)\]:]?)(?:\s+|$)", re.IGNORECASE
    )
    return pattern.sub("", stripped, count=1).strip()


def _is_backlink(elem: ET.Element, ref_sources: set[tuple[str, str]], doc_path: str) -> bool:
    if _local_tag(elem.tag) != "a":
        return False
    if "backlink" in _get_epub_type_tokens(elem) or "doc-backlink" in _attr_tokens(elem, "role"):
        return True
    txt = _collapse_ws(_elem_text(elem))
    if txt and _BACKLINK_TEXT_RE.match(txt):
        return True
    href = elem.attrib.get("href", "")
    resolved = _resolve_href(doc_path, href)
    if resolved is not None:
        t_path, t_id = resolved
        if (t_path, t_id) in ref_sources:
            return True
    return False


def _is_inside_nav_or_toc(elem: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> bool:
    cur: ET.Element | None = elem
    while cur is not None:
        tag = _local_tag(cur.tag)
        if tag == "nav":
            return True
        if _get_epub_type_tokens(cur) & _TOC_EPUB_TYPES:
            return True
        if _attr_tokens(cur, "role") & _TOC_ROLES:
            return True
        if tag in ("ul", "ol") and _is_toc_list(cur):
            return True
        cur = parent_map.get(cur)
    return False


def _is_toc_list(list_el: ET.Element) -> bool:
    items = [child for child in list_el if _local_tag(child.tag) == "li"]
    if not items:
        return False
    has_link = False
    for li in items:
        if (li.text or "").strip():
            return False
        for ch in li:
            ctag = _local_tag(ch.tag)
            if ctag == "a":
                has_link = True
                if (ch.tail or "").strip():
                    return False
            elif ctag in ("ul", "ol"):
                if not _is_toc_list(ch):
                    return False
                if (ch.tail or "").strip():
                    return False
            else:
                return False
    return has_link


def _is_explicit_noteref(a_el: ET.Element) -> bool:
    if _get_epub_type_tokens(a_el) & _EXPLICIT_NOTEREF_TYPES:
        return True
    if _attr_tokens(a_el, "role") & _EXPLICIT_NOTEREF_ROLES:
        return True
    if _attr_tokens(a_el, "class") & _EXPLICIT_NOTEREF_CLASSES:
        return True
    return False


def _is_explicit_target(el: ET.Element) -> bool:
    if _get_epub_type_tokens(el) & _EXPLICIT_TARGET_TYPES:
        return True
    if _attr_tokens(el, "role") & _EXPLICIT_TARGET_ROLES:
        return True
    if _attr_tokens(el, "class") & _EXPLICIT_TARGET_CLASSES:
        return True
    return False


def _is_crengine_recognized(el: ET.Element) -> bool:
    if _get_epub_type_tokens(el) & _EXPLICIT_TARGET_TYPES:
        return True
    if _attr_tokens(el, "role") & _EXPLICIT_TARGET_ROLES:
        return True
    if _attr_tokens(el, "class") & _CRENGINE_RECOGNIZED_CLASSES:
        return True
    return False


def _extract_spine_order(files: dict[str, bytes], doc_paths: Iterable[str]) -> dict[str, int]:
    """Return 0-based reading order of XHTML documents from the OPF spine."""
    order: dict[str, int] = {}
    opf_entry = next((k for k in sorted(files) if k.lower().endswith(".opf")), None)
    if opf_entry is not None:
        try:
            opf_root = ET.fromstring(files[opf_entry].decode("utf-8", errors="replace"))
            opf_dir = posixpath.dirname(opf_entry)
            id_to_path: dict[str, str] = {}
            manifest = next(
                (el for el in opf_root.iter() if _local_tag(el.tag) == "manifest"), None
            )
            if manifest is not None:
                for item in manifest:
                    if _local_tag(item.tag) != "item":
                        continue
                    item_id = item.attrib.get("id", "").strip()
                    raw_href = urllib.parse.unquote(item.attrib.get("href", "").strip())
                    href = raw_href.split("#", 1)[0]
                    if not item_id or not href:
                        continue
                    joined = posixpath.normpath(posixpath.join(opf_dir, href) if opf_dir else href)
                    if joined.startswith("./"):
                        joined = joined[2:]
                    id_to_path[item_id] = joined
            spine = next((el for el in opf_root.iter() if _local_tag(el.tag) == "spine"), None)
            if spine is not None:
                for itemref in spine:
                    if _local_tag(itemref.tag) != "itemref":
                        continue
                    idref = itemref.attrib.get("idref", "").strip()
                    resolved = id_to_path.get(idref)
                    if resolved and resolved not in order:
                        order[resolved] = len(order)
        except ET.ParseError:
            pass

    for path in sorted(doc_paths):
        if path not in order:
            order[path] = len(order)
    return order


def _extract_toc_files(files: dict[str, bytes]) -> set[str]:
    """Return normalized document paths marked as navigation/TOC in the OPF."""
    toc_files: set[str] = set()
    opf_entry = next((k for k in sorted(files) if k.lower().endswith(".opf")), None)
    if opf_entry is None:
        return toc_files
    try:
        opf_root = ET.fromstring(files[opf_entry].decode("utf-8", errors="replace"))
        opf_dir = posixpath.dirname(opf_entry)

        def _norm_opf_href(raw_val: str) -> str:
            href = urllib.parse.unquote(raw_val.strip()).split("#", 1)[0]
            if not href:
                return ""
            joined = posixpath.normpath(posixpath.join(opf_dir, href) if opf_dir else href)
            return joined[2:] if joined.startswith("./") else joined

        for el in opf_root.iter():
            tag = _local_tag(el.tag)
            if tag == "item" and "nav" in _attr_tokens(el, "properties"):
                path = _norm_opf_href(el.attrib.get("href", ""))
                if path:
                    toc_files.add(path)
            elif tag == "reference" and el.attrib.get("type", "").strip().lower() == "toc":
                path = _norm_opf_href(el.attrib.get("href", ""))
                if path:
                    toc_files.add(path)
    except ET.ParseError:
        pass
    return toc_files


def _extract_sup_css_classes(files: dict[str, bytes], docs: dict[str, ET.Element]) -> set[str]:
    """Collect CSS class names declaring vertical-align: super or sub."""
    chunks: list[str] = []
    for name, raw in files.items():
        if name.lower().endswith(".css"):
            chunks.append(raw.decode("utf-8", errors="replace"))
    for root in docs.values():
        for el in root.iter():
            if _local_tag(el.tag) == "style" and el.text:
                chunks.append(el.text)
    if not chunks:
        return set()

    sup_classes: set[str] = set()
    css_text = _CSS_COMMENT_RE.sub("", "\n".join(chunks))
    for match in _CSS_RULE_RE.finditer(css_text):
        selector, decls = match.group(1), match.group(2)
        if _VERTICAL_ALIGN_SUP_RE.search(decls):
            for cls_match in _CSS_CLASS_RE.finditer(selector):
                sup_classes.add(cls_match.group(1).lower())
    return sup_classes


def _element_has_sup_style(el: ET.Element, sup_classes: set[str]) -> bool:
    if _local_tag(el.tag) in ("sup", "sub"):
        return True
    style_attr = el.attrib.get("style", "")
    if style_attr and _VERTICAL_ALIGN_SUP_RE.search(style_attr):
        return True
    if sup_classes and (_attr_tokens(el, "class") & sup_classes):
        return True
    return False


def _has_sup_or_sub_context(
    a_el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    sup_classes: set[str] | None = None,
) -> bool:
    classes = sup_classes or set()
    for desc in a_el.iter():
        if _element_has_sup_style(desc, classes):
            return True
    cur = parent_map.get(a_el)
    for _ in range(2):
        if cur is None:
            break
        if _element_has_sup_style(cur, classes):
            return True
        cur = parent_map.get(cur)
    return False


def _is_sole_link_in_block(a_el: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> bool:
    """Return True if *a_el*'s enclosing block has virtually no text outside <a> links."""
    cur: ET.Element | None = parent_map.get(a_el)
    block: ET.Element | None = None
    while cur is not None:
        tag = _local_tag(cur.tag)
        if tag in ("body", "html"):
            break
        if tag in _SOLE_LINK_BLOCK_TAGS:
            block = cur
            break
        cur = parent_map.get(cur)
    if block is None:
        return True

    def _collect_non_link_text(el: ET.Element) -> str:
        parts: list[str] = []
        if el.text:
            parts.append(el.text)
        for ch in el:
            if _local_tag(ch.tag) != "a":
                parts.append(_collect_non_link_text(ch))
            if ch.tail:
                parts.append(ch.tail)
        return "".join(parts)

    non_link_text = _collapse_ws(_collect_non_link_text(block))
    return len(non_link_text) < 4


def _classify_marker_text(raw_txt: str) -> tuple[str, str]:
    """Classify link text as 'pure', 'prefixed', or 'prose' without word lists."""
    text = _collapse_ws(raw_txt)
    if not text:
        return "prose", ""
    if _PURE_MARKER_RE.match(text):
        return "pure", _normalize_label(text)
    if len(text) <= 20:
        m = _PREFIXED_MARKER_RE.match(text)
        if m:
            return "prefixed", m.group(1)
    return "prose", ""


def _normalize_match_text(text: str) -> str:
    return _collapse_ws(_NON_WORD_RE.sub(" ", text.lower()))


def _title_matches_target(title_attr: str, target_text: str) -> bool:
    nt = _normalize_match_text(title_attr)
    nb = _normalize_match_text(target_text)
    if not nt or not nb:
        return False
    if len(nt) >= 12 and len(nb) >= 12:
        return nt[:25] in nb or nb[:25] in nt
    if len(nt) >= 6 and len(nb) >= 6:
        return nt in nb or nb in nt
    return False


def _non_return_link_text(
    nodes: list[ET.Element],
    t_path: str,
    src_path: str,
) -> str:
    """Collect text from *nodes*, excluding backlinks and links pointing back to *src_path*."""

    def _is_return_link(el: ET.Element) -> bool:
        if _local_tag(el.tag) != "a":
            return False
        if "backlink" in _get_epub_type_tokens(el) or "doc-backlink" in _attr_tokens(el, "role"):
            return True
        txt = _collapse_ws(_elem_text(el))
        if txt and _BACKLINK_TEXT_RE.match(txt):
            return True
        href = el.attrib.get("href", "")
        resolved = _resolve_href(t_path, href)
        if resolved is not None and resolved[0] == src_path:
            return True
        return False

    def _walk(el: ET.Element) -> str:
        parts: list[str] = []
        if el.text:
            parts.append(el.text)
        for ch in el:
            if not _is_return_link(ch):
                parts.append(_walk(ch))
            if ch.tail:
                parts.append(ch.tail)
        return "".join(parts)

    return " ".join(_walk(node) for node in nodes if not _is_return_link(node))


def _target_has_backlink(
    nodes: list[ET.Element],
    t_path: str,
    src_path: str,
    src_ids: set[str],
) -> bool:
    if len(_collapse_ws(_non_return_link_text(nodes, t_path, src_path))) < 2:
        return False
    for node in nodes:
        for el in node.iter():
            if _local_tag(el.tag) != "a":
                continue
            if "backlink" in _get_epub_type_tokens(el) or "doc-backlink" in _attr_tokens(
                el, "role"
            ):
                return True
            txt = _collapse_ws(_elem_text(el))
            if txt and _BACKLINK_TEXT_RE.match(txt):
                return True
            href = el.attrib.get("href", "")
            resolved = _resolve_href(t_path, href)
            if resolved is None:
                continue
            dest_path, dest_id = resolved
            if dest_path == src_path and (dest_id in src_ids or t_path != src_path):
                return True
    return False


def _doc_total_text_len(root: ET.Element) -> int:
    body, _ = _find_body_and_head(root)
    target = body if body is not None else root
    return len(_collapse_ws(_elem_text(target)))


def _elem_doc_order(root: ET.Element) -> dict[ET.Element, int]:
    return {el: idx for idx, el in enumerate(root.iter())}


def _parse_xhtml(raw: bytes) -> ET.Element | None:
    try:
        text = raw.decode("utf-8", errors="replace")
        # Strip leading BOM if present.
        if text.startswith("\ufeff"):
            text = text[1:]
        text = _normalize_html_entities(text)
        return ET.fromstring(text)
    except ET.ParseError:
        return None


def _serialize_xhtml(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _find_body_and_head(root: ET.Element) -> tuple[ET.Element | None, ET.Element | None]:
    body = None
    head = None
    for child in root:
        tag = _local_tag(child.tag)
        if tag == "body":
            body = child
        elif tag == "head":
            head = child
    return body, head


def _inject_style(root: ET.Element, css: str, style_id: str) -> None:
    _, head = _find_body_and_head(root)
    if head is None:
        return
    for ch in head:
        if _local_tag(ch.tag) == "style" and ch.attrib.get("id") == style_id:
            return
    ns = _namespace_of(root)
    style_el = _make_el(ns, "style", {"type": "text/css", "id": style_id})
    style_el.text = css
    head.append(style_el)


def _remove_child_keep_tail(parent: ET.Element, child: ET.Element) -> None:
    idx = list(parent).index(child)
    tail = child.tail or ""
    if tail:
        if idx == 0:
            parent.text = (parent.text or "") + tail
        else:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + tail
    parent.remove(child)


def _extract_paragraphs_from_nodes(
    body_nodes: list[ET.Element],
    doc_path: str,
    label: str,
    ref_sources: set[tuple[str, str]],
) -> list[str]:
    """Extract clean text paragraphs from footnote nodes, stripping backlinks."""
    paragraphs: list[str] = []

    def _text_without_backlinks(el: ET.Element) -> str:
        parts: list[str] = []
        if el.text:
            parts.append(el.text)
        for ch in el:
            if _is_backlink(ch, ref_sources, doc_path):
                if ch.tail:
                    parts.append(ch.tail)
                continue
            parts.append(_text_without_backlinks(ch))
            if ch.tail:
                parts.append(ch.tail)
        return "".join(parts)

    para_tags = {"p", "li", "blockquote", "pre"}
    for node in body_nodes:
        tag = _local_tag(node.tag)
        if tag in para_tags:
            txt = _collapse_ws(_text_without_backlinks(node))
            if txt:
                paragraphs.append(txt)
        else:
            # Check for child paragraph-like elements first.
            sub_paras = [
                ch for ch in node.iter() if ch is not node and _local_tag(ch.tag) in para_tags
            ]
            if sub_paras:
                # Only use top-level paragraph-like descendants to avoid duplicating nested text.
                seen: set[ET.Element] = set()
                for sp in sub_paras:
                    if sp in seen:
                        continue
                    for d in sp.iter():
                        if d is not sp:
                            seen.add(d)
                    txt = _collapse_ws(_text_without_backlinks(sp))
                    if txt:
                        paragraphs.append(txt)
            else:
                txt = _collapse_ws(_text_without_backlinks(node))
                if txt:
                    paragraphs.append(txt)

    if paragraphs and label:
        first = _strip_leading_marker(paragraphs[0], label)
        if first:
            paragraphs[0] = first
        elif len(paragraphs) > 1:
            paragraphs.pop(0)
    return paragraphs


@dataclass
class _FootnoteTarget:
    key: tuple[str, str]
    doc_path: str
    target_id: str
    all_nodes: list[ET.Element]
    body_nodes: list[ET.Element]
    heading_node: ET.Element | None
    explicit: bool
    already_crengine: bool
    label: str
    paragraphs: list[str]
    ref_sources: set[tuple[str, str]]

    @property
    def char_count(self) -> int:
        return len("\n".join(self.paragraphs))


@dataclass
class _FootnoteRef:
    doc_path: str
    a_el: ET.Element
    replace_el: ET.Element
    host_block: ET.Element | None
    target_key: tuple[str, str]
    label: str
    is_prose_word: bool = False
    shorten_marker: bool = False


def _resolve_target_nodes(
    raw_target: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    explicit: bool,
) -> tuple[list[ET.Element], list[ET.Element], ET.Element | None] | None:
    tag = _local_tag(raw_target.tag)
    if tag in ("body", "html", "head"):
        return None

    # Case B: Heading-anchored footnote (e.g. Calibre FB2 -> EPUB 2 split notes).
    if tag in _HEADING_TAGS:
        parent = parent_map.get(raw_target)
        if parent is None:
            return None
        heading_txt = _collapse_ws(_elem_text(raw_target))
        if not explicit and len(heading_txt) > 40:
            return None
        siblings = list(parent)
        try:
            idx = siblings.index(raw_target)
        except ValueError:
            return None
        body_nodes: list[ET.Element] = []
        for sib in siblings[idx + 1 :]:
            stag = _local_tag(sib.tag)
            if stag in _HEADING_TAGS or stag == "hr":
                break
            if stag in _NOTE_BODY_SIBLINGS:
                body_nodes.append(sib)
        if not body_nodes:
            return None
        total_len = sum(len(_collapse_ws(_elem_text(n))) for n in body_nodes)
        if not explicit and total_len > _MAX_HEURISTIC_FOOTNOTE_CHARS:
            return None
        return [raw_target, *body_nodes], body_nodes, raw_target

    # Case A: Block container or inline anchor promoted to its enclosing block.
    container: ET.Element | None = raw_target if tag in _BLOCK_TAGS else None
    if container is None and tag in _INLINE_TAGS:
        if any(
            _local_tag(ch.tag) in _BLOCK_TAGS or _local_tag(ch.tag) in _HEADING_TAGS
            for ch in raw_target
        ):
            # FB2EPUB wraps entire multi-block notes inside <span id="..."> directly under <body>.
            container = raw_target
        else:
            cur = parent_map.get(raw_target)
            while cur is not None:
                ctag = _local_tag(cur.tag)
                if ctag in ("body", "html"):
                    break
                if ctag in _BLOCK_TAGS:
                    container = cur
                    break
                cur = parent_map.get(cur)
    if container is None:
        return None

    if not explicit:
        for desc in container.iter():
            if desc is not container and _local_tag(desc.tag) in _MAJOR_HEADINGS:
                return None
        if len(_collapse_ws(_elem_text(container))) > _MAX_HEURISTIC_FOOTNOTE_CHARS:
            return None

    return [container], [container], None


def _is_single_wrapped_sup(
    a_el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
) -> ET.Element:
    parent = parent_map.get(a_el)
    if parent is not None and _local_tag(parent.tag) == "sup" and len(parent) == 1:
        if not (parent.text or "").strip() and not (a_el.tail or "").strip():
            return parent
    return a_el


def _find_host_block(
    replace_el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
) -> ET.Element | None:
    cur: ET.Element | None = parent_map.get(replace_el)
    while cur is not None:
        tag = _local_tag(cur.tag)
        if tag in ("body", "html"):
            return None
        if tag in ("li", *_HOST_BLOCK_TAGS):
            return cur
        cur = parent_map.get(cur)
    return None


@dataclass
class _CandidateRef:
    doc_path: str
    a_el: ET.Element
    raw_target: ET.Element
    target_key: tuple[str, str]
    all_nodes: list[ET.Element]
    body_nodes: list[ET.Element]
    heading_node: ET.Element | None
    heading_txt: str
    raw_txt: str
    marker_kind: str
    label: str
    is_prose_word: bool
    shorten_marker: bool
    explicit: bool
    already_crengine: bool
    replace_el: ET.Element
    host_block: ET.Element | None
    src_ids: set[str]
    has_sup: bool
    title_matches: bool
    has_backlink: bool
    is_heading_note: bool
    is_small_trailing_file: bool
    target_after_in_same_doc: bool
    id_or_file_hint: bool
    target_len: int
    style_sig: tuple[bool, tuple[str, ...], tuple[str, ...]]


def _collect_sup_class_tokens(
    el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    sup_classes: set[str],
) -> tuple[str, ...]:
    if not sup_classes:
        return ()
    tokens: set[str] = set()
    for desc in el.iter():
        tokens |= _attr_tokens(desc, "class") & sup_classes
    parent = parent_map.get(el)
    if parent is not None:
        tokens |= _attr_tokens(parent, "class") & sup_classes
    return tuple(sorted(tokens))


def _detect_footnotes(
    docs: dict[str, ET.Element],
    spine_order: dict[str, int] | None = None,
    sup_classes: set[str] | None = None,
    toc_files: set[str] | None = None,
) -> tuple[dict[tuple[str, str], _FootnoteTarget], list[_FootnoteRef], FootnoteStats]:
    order_map = spine_order or {path: idx for idx, path in enumerate(sorted(docs))}
    css_sup = sup_classes or set()
    toc_doc_set = toc_files or set()
    parent_maps: dict[str, dict[ET.Element, ET.Element]] = {
        path: _build_parent_map(root) for path, root in docs.items()
    }
    doc_orders: dict[str, dict[ET.Element, int]] = {
        path: _elem_doc_order(root) for path, root in docs.items()
    }
    doc_text_lens: dict[str, int] = {path: _doc_total_text_len(root) for path, root in docs.items()}

    id_index: dict[tuple[str, str], ET.Element] = {}
    for path, root in docs.items():
        for el in root.iter():
            eid = _get_id(el)
            if eid:
                id_index.setdefault((path, eid), el)

    # Pass 1: apply Layer 0 hard exclusions and extract language-agnostic signals.
    candidates: list[_CandidateRef] = []
    for doc_path, root in docs.items():
        if doc_path in toc_doc_set:
            continue
        pmap = parent_maps[doc_path]
        src_spine_idx = order_map.get(doc_path, 0)
        for el in root.iter():
            if _local_tag(el.tag) != "a":
                continue
            href = el.attrib.get("href", "")
            if not href or _is_inside_nav_or_toc(el, pmap):
                continue
            raw_txt = _collapse_ws(_elem_text(el))
            if raw_txt and _BACKLINK_TEXT_RE.match(raw_txt):
                continue
            if "backlink" in _get_epub_type_tokens(el) or "doc-backlink" in _attr_tokens(
                el, "role"
            ):
                continue

            resolved = _resolve_href(doc_path, href)
            if resolved is None:
                continue
            target_key = resolved
            t_path, t_id = target_key
            raw_target = id_index.get(target_key)
            if raw_target is None or raw_target is el:
                continue

            t_pmap = parent_maps[t_path]
            explicit_link = _is_explicit_noteref(el)
            explicit_target = _is_explicit_target(raw_target)
            if not explicit_target and _local_tag(raw_target.tag) in _INLINE_TAGS:
                tp = t_pmap.get(raw_target)
                if tp is not None and _local_tag(tp.tag) in _BLOCK_TAGS:
                    explicit_target = _is_explicit_target(tp)
            explicit = explicit_link or explicit_target

            dst_spine_idx = order_map.get(t_path, 0)
            if not explicit:
                if t_path in toc_doc_set or _is_inside_nav_or_toc(raw_target, t_pmap):
                    continue
                if dst_spine_idx < src_spine_idx:
                    continue
                if _is_sole_link_in_block(el, pmap):
                    continue

            resolved_nodes = _resolve_target_nodes(raw_target, t_pmap, explicit=explicit)
            if resolved_nodes is None:
                continue
            all_nodes, body_nodes, heading_node = resolved_nodes

            # Skip self-referential link pointing to its own enclosing block.
            if any(el in set(n.iter()) for n in all_nodes):
                continue

            target_text = _collapse_ws(" ".join(_elem_text(n) for n in body_nodes))
            target_len = len(target_text)
            if target_len == 0:
                continue
            if not explicit and target_len > _MAX_HEURISTIC_FOOTNOTE_CHARS:
                continue
            if (
                not explicit
                and len(_collapse_ws(_non_return_link_text(body_nodes, t_path, doc_path))) < 2
            ):
                continue

            src_ids: set[str] = set()
            src_id = _get_id(el)
            if src_id:
                src_ids.add(src_id)
            parent_of_ref = pmap.get(el)
            if parent_of_ref is not None:
                pid = _get_id(parent_of_ref)
                if pid:
                    src_ids.add(pid)

            marker_kind, extracted_short = _classify_marker_text(raw_txt)
            heading_txt = _collapse_ws(_elem_text(heading_node)) if heading_node is not None else ""
            if marker_kind in ("pure", "prefixed") and extracted_short:
                label = extracted_short
            elif marker_kind == "prose" and heading_node is not None and 0 < len(heading_txt) <= 12:
                label = _normalize_label(heading_txt)
            else:
                label = ""

            has_sup = _has_sup_or_sub_context(el, pmap, css_sup)
            title_attr = (el.attrib.get("title") or "").strip()
            title_matches = bool(title_attr) and _title_matches_target(title_attr, target_text)
            has_backlink = _target_has_backlink(all_nodes, t_path, doc_path, src_ids)
            is_heading_note = heading_node is not None and 0 < len(heading_txt) <= 20
            is_small_trailing_file = (
                t_path != doc_path
                and dst_spine_idx > src_spine_idx
                and doc_text_lens.get(t_path, 0) <= _MAX_HEURISTIC_FOOTNOTE_CHARS
            )
            target_after_in_same_doc = (
                t_path == doc_path
                and doc_orders[t_path].get(raw_target, 0) > doc_orders[doc_path].get(el, 0)
            )
            id_or_file_hint = bool(_NOTE_ID_RE.search(t_id)) or bool(_NOTE_FILE_RE.search(t_path))
            style_sig = (
                has_sup,
                tuple(sorted(_attr_tokens(el, "class"))),
                _collect_sup_class_tokens(el, pmap, css_sup),
            )

            replace_el = _is_single_wrapped_sup(el, pmap)
            host_block = _find_host_block(replace_el, pmap)
            already_cre = len(all_nodes) == 1 and _is_crengine_recognized(all_nodes[0])

            candidates.append(
                _CandidateRef(
                    doc_path=doc_path,
                    a_el=el,
                    raw_target=raw_target,
                    target_key=target_key,
                    all_nodes=all_nodes,
                    body_nodes=body_nodes,
                    heading_node=heading_node,
                    heading_txt=heading_txt,
                    raw_txt=raw_txt,
                    marker_kind=marker_kind,
                    label=label,
                    is_prose_word=(marker_kind == "prose"),
                    shorten_marker=(marker_kind == "prefixed" and bool(extracted_short)),
                    explicit=explicit,
                    already_crengine=already_cre,
                    replace_el=replace_el,
                    host_block=host_block,
                    src_ids=src_ids,
                    has_sup=has_sup,
                    title_matches=title_matches,
                    has_backlink=has_backlink,
                    is_heading_note=is_heading_note,
                    is_small_trailing_file=is_small_trailing_file,
                    target_after_in_same_doc=target_after_in_same_doc,
                    id_or_file_hint=id_or_file_hint,
                    target_len=target_len,
                    style_sig=style_sig,
                )
            )

    # Pass 2: compute cluster consistency across style_sig groups and accept notes.
    cluster_targets: dict[
        tuple[bool, tuple[str, ...], tuple[str, ...]], set[tuple[str, str]]
    ] = {}
    cluster_trailing_files: dict[tuple[bool, tuple[str, ...], tuple[str, ...]], set[str]] = {}
    cluster_path_counts: dict[
        tuple[bool, tuple[str, ...], tuple[str, ...]], dict[str, set[str]]
    ] = {}
    for cand in candidates:
        if cand.explicit:
            continue
        sig = cand.style_sig
        cluster_targets.setdefault(sig, set()).add(cand.target_key)
        t_path, t_id = cand.target_key
        cluster_path_counts.setdefault(sig, {}).setdefault(t_path, set()).add(t_id)
        if cand.is_small_trailing_file:
            cluster_trailing_files.setdefault(sig, set()).add(t_path)

    targets: dict[tuple[str, str], _FootnoteTarget] = {}
    refs: list[_FootnoteRef] = []

    for cand in candidates:
        sig = cand.style_sig
        group_targets = cluster_targets.get(sig, set())
        same_file_cluster = any(
            len(ids) >= 2 for ids in cluster_path_counts.get(sig, {}).values()
        )
        trailing_file_cluster = len(cluster_trailing_files.get(sig, set())) >= 2
        in_cluster = len(group_targets) >= 2 and (same_file_cluster or trailing_file_cluster)

        accepted = False
        if cand.explicit:
            accepted = True
        elif cand.has_backlink and cand.target_len <= _MAX_STRONG_EVIDENCE_CHARS:
            accepted = True
        elif cand.title_matches and cand.target_len <= _MAX_STRONG_EVIDENCE_CHARS:
            accepted = True
        else:
            score = 0
            if cand.has_sup:
                score += 2
            if cand.marker_kind == "pure":
                score += 2
            elif cand.marker_kind == "prefixed":
                score += 1
            if cand.is_small_trailing_file:
                score += 2
            elif cand.target_key[0] == cand.doc_path and cand.target_after_in_same_doc:
                score += 1
            if cand.is_heading_note or _local_tag(cand.raw_target.tag) == "li":
                score += 2
            if cand.id_or_file_hint:
                score += 1
            if in_cluster:
                score += 2

            if cand.marker_kind != "prose" and score >= 4:
                accepted = True
            elif cand.marker_kind == "prose" and score >= 6 and (cand.has_sup or in_cluster):
                accepted = True

        if not accepted:
            continue

        t_path, t_id = cand.target_key
        target = targets.get(cand.target_key)
        if target is None:
            target = _FootnoteTarget(
                key=cand.target_key,
                doc_path=t_path,
                target_id=t_id,
                all_nodes=cand.all_nodes,
                body_nodes=cand.body_nodes,
                heading_node=cand.heading_node,
                explicit=cand.explicit,
                already_crengine=cand.already_crengine,
                label=cand.label,
                paragraphs=[],
                ref_sources=set(),
            )
            targets[cand.target_key] = target
        elif not target.label and cand.label:
            target.label = cand.label

        for sid in cand.src_ids:
            target.ref_sources.add((cand.doc_path, sid))

        refs.append(
            _FootnoteRef(
                doc_path=cand.doc_path,
                a_el=cand.a_el,
                replace_el=cand.replace_el,
                host_block=cand.host_block,
                target_key=cand.target_key,
                label=cand.label or target.label,
                is_prose_word=cand.is_prose_word,
                shorten_marker=cand.shorten_marker,
            )
        )

    # Filter out any link that lives inside a detected footnote block (prevents backlink loops).
    fn_node_sets: dict[str, set[ET.Element]] = {}
    for target in targets.values():
        s = fn_node_sets.setdefault(target.doc_path, set())
        for node in target.all_nodes:
            s.update(node.iter())

    refs = [r for r in refs if r.a_el not in fn_node_sets.get(r.doc_path, set())]
    active_keys = {r.target_key for r in refs}
    targets = {k: v for k, v in targets.items() if k in active_keys}

    count = 0
    max_chars = 0
    max_paragraphs = 0
    longest_label = ""
    long_count = 0

    for target in targets.values():
        target.paragraphs = _extract_paragraphs_from_nodes(
            target.body_nodes, target.doc_path, target.label, target.ref_sources
        )
        chars = target.char_count
        if chars == 0:
            continue
        count += 1
        if chars >= _LONG_FOOTNOTE_THRESHOLD:
            long_count += 1
        if chars > max_chars:
            max_chars = chars
            max_paragraphs = len(target.paragraphs)
            longest_label = target.label

    stats = FootnoteStats(
        count=count,
        max_chars=max_chars,
        max_paragraphs=max_paragraphs,
        longest_label=longest_label,
        long_count=long_count,
    )
    return targets, refs, stats


def _preceding_ends_with_space(parent: ET.Element, idx: int) -> bool:
    if idx == 0:
        return (parent.text or "").endswith((" ", "\t", "\n", "\xa0"))
    return (parent[idx - 1].tail or "").endswith((" ", "\t", "\n", "\xa0"))


def _is_document_effectively_empty(
    root: ET.Element,
    ignore_nodes: set[ET.Element] | None = None,
) -> bool:
    ignored = ignore_nodes or set()
    body, _ = _find_body_and_head(root)
    if body is None:
        return False

    def _walk(parent: ET.Element) -> bool:
        if (parent.text or "").strip():
            return False
        for el in parent:
            if el in ignored:
                if (el.tail or "").strip():
                    return False
                continue
            tag = _local_tag(el.tag)
            if tag in ("img", "image", "svg"):
                return False
            if tag in ("hr", "br"):
                if (el.tail or "").strip():
                    return False
                continue
            if tag == "a":
                if not _walk(el):
                    return False
                if (el.tail or "").strip():
                    return False
                continue
            if tag in _HEADING_TAGS or (
                tag in ("div", "p")
                and not any(
                    d in ignored or _local_tag(d.tag) in ("img", "image", "svg") for d in el.iter()
                )
            ):
                txt = _collapse_ws(_elem_text(el))
                if txt and not _EMPTY_HEADING_RE.match(txt):
                    if tag in _HEADING_TAGS:
                        return False
                    # Fall through for non-boilerplate div/p so ignored descendants still work.
                else:
                    if (el.tail or "").strip():
                        return False
                    continue
            if not _walk(el):
                return False
            if (el.tail or "").strip():
                return False
        return True

    return _walk(body)


def _add_class(el: ET.Element, cls_name: str) -> None:
    existing = el.attrib.get("class", "").split()
    if cls_name not in existing:
        existing.append(cls_name)
        el.attrib["class"] = " ".join(existing)


def _shorten_marker_in_link(a_el: ET.Element, short_label: str) -> None:
    """Replace verbose marker text inside *a_el* while preserving a <sup>/<span> wrapper."""
    target = a_el
    while len(target) == 1 and _local_tag(target[0].tag) in ("sup", "sub", "span"):
        if (target.text or "").strip() or (target[0].tail or "").strip():
            break
        target = target[0]
    for child in list(target):
        target.remove(child)
    target.text = short_label


def _strip_link_to_span(a_el: ET.Element, ns: str) -> None:
    """Convert an <a> element into a plain <span> keeping its prose text intact."""
    a_el.tag = f"{{{ns}}}span" if ns else "span"
    a_el.attrib.pop("href", None)
    a_el.attrib.pop("title", None)
    a_el.attrib.pop(f"{{{EPUB_NS}}}type", None)
    a_el.attrib.pop("epub:type", None)
    a_el.attrib.pop("role", None)
    _add_class(a_el, "xtc-fn-term")


def _compute_note_only_files(
    targets: dict[tuple[str, str], _FootnoteTarget],
    docs: dict[str, ET.Element],
) -> set[str]:
    nodes_by_doc: dict[str, set[ET.Element]] = {}
    for target in targets.values():
        if not target.paragraphs:
            continue
        nodes_by_doc.setdefault(target.doc_path, set()).update(target.all_nodes)
    note_only: set[str] = set()
    for doc_path, nodes in nodes_by_doc.items():
        if _is_document_effectively_empty(docs[doc_path], ignore_nodes=nodes):
            note_only.add(doc_path)
    return note_only


def transform_epub_footnotes_detailed(
    files: dict[str, bytes],
    mode: str = DEFAULT_FOOTNOTE_MODE,
    *,
    mark_refs: bool = False,
) -> FootnoteTransformResult:
    """Analyze and optionally transform footnotes inside an EPUB file map.

    Accepts HTML documents plus optional ``.opf`` and ``.css`` entries so spine
    reading order and stylesheet superscript classes inform detection.
    """
    norm_mode = normalize_footnote_mode(mode)
    docs: dict[str, ET.Element] = {}
    for name, raw in files.items():
        if name.lower().endswith(_HTML_EXTS):
            parsed = _parse_xhtml(raw)
            if parsed is not None:
                docs[name] = parsed

    if not docs:
        return FootnoteTransformResult(
            files=dict(files),
            stats=FootnoteStats(),
            empty_note_files=set(),
            note_only_files=set(),
        )

    spine_order = _extract_spine_order(files, docs.keys())
    sup_classes = _extract_sup_css_classes(files, docs)
    toc_files = _extract_toc_files(files)
    targets, refs, stats = _detect_footnotes(
        docs, spine_order=spine_order, sup_classes=sup_classes, toc_files=toc_files
    )
    note_only_files = _compute_note_only_files(targets, docs) if targets else set()
    if not targets or norm_mode == "off":
        if targets and norm_mode == "off" and mark_refs:
            marked_docs: set[str] = set()
            for ref in refs:
                _add_class(ref.a_el, "xtc-fn-ref")
                marked_docs.add(ref.doc_path)
            updated_off = dict(files)
            for doc_path in marked_docs:
                updated_off[doc_path] = _serialize_xhtml(docs[doc_path])
            return FootnoteTransformResult(
                files=updated_off,
                stats=stats,
                empty_note_files=set(),
                note_only_files=note_only_files,
            )
        return FootnoteTransformResult(
            files=dict(files),
            stats=stats,
            empty_note_files=set(),
            note_only_files=note_only_files,
        )

    modified_docs: set[str] = set()
    removed_from_docs: set[str] = set()
    empty_note_files: set[str] = set()
    parent_maps: dict[str, dict[ET.Element, ET.Element]] = {
        path: _build_parent_map(root) for path, root in docs.items()
    }

    if norm_mode == "bottom":
        for target in targets.values():
            if target.already_crengine:
                continue
            doc_root = docs[target.doc_path]
            ns = _namespace_of(doc_root)
            pmap = parent_maps[target.doc_path]
            if len(target.all_nodes) == 1:
                node = target.all_nodes[0]
                if _local_tag(node.tag) in _INLINE_TAGS:
                    node.tag = f"{{{ns}}}div" if ns else "div"
                if len(node) >= 2:
                    first_child = node[0]
                    first_tag = _local_tag(first_child.tag)
                    first_txt = _collapse_ws(_elem_text(first_child))
                    label_matches = bool(
                        target.label and _normalize_label(first_txt) == target.label
                    )
                    if (
                        first_tag in (_HEADING_TAGS | {"div", "p"})
                        and first_txt
                        and len(first_txt) <= 24
                        and (label_matches or _EMPTY_HEADING_RE.match(first_txt))
                        and _local_tag(node[1].tag) == "p"
                    ):
                        node.remove(first_child)
                        if target.label:
                            first_p = node[0]
                            lbl_span = _make_el(ns, "span", {"class": "xtc-fn-label"})
                            lbl_span.text = f"{target.label}. "
                            first_text = first_p.text or ""
                            lbl_span.tail = _strip_leading_marker(first_text, target.label)
                            first_p.text = ""
                            first_p.insert(0, lbl_span)
                            _inject_style(
                                doc_root,
                                ".xtc-fn-label { font-weight: bold; }",
                                "xtc-fn-style",
                            )
                _add_class(node, "footnote")
                if not _get_id(node):
                    node.attrib["id"] = target.target_id
                modified_docs.add(target.doc_path)
            elif target.heading_node is not None and target.body_nodes:
                parent = pmap.get(target.heading_node)
                if parent is None:
                    continue
                children = list(parent)
                if target.heading_node not in children:
                    continue
                insert_idx = children.index(target.heading_node)
                wrapper = _make_el(ns, "div", {"id": target.target_id, "class": "footnote"})
                # Remove marker-only heading box and prepend compact bold label into first <p>.
                parent.remove(target.heading_node)
                for bnode in target.body_nodes:
                    if bnode in list(parent):
                        parent.remove(bnode)
                    wrapper.append(bnode)
                if target.label and len(wrapper) > 0 and _local_tag(wrapper[0].tag) == "p":
                    first_p = wrapper[0]
                    lbl_span = _make_el(ns, "span", {"class": "xtc-fn-label"})
                    lbl_span.text = f"{target.label}. "
                    first_text = first_p.text or ""
                    stripped = _strip_leading_marker(first_text, target.label)
                    lbl_span.tail = stripped
                    first_p.text = ""
                    first_p.insert(0, lbl_span)
                parent.insert(insert_idx, wrapper)
                _inject_style(
                    doc_root,
                    ".xtc-fn-label { font-weight: bold; }",
                    "xtc-fn-style",
                )
                modified_docs.add(target.doc_path)

        for ref in refs:
            if ref.shorten_marker and ref.label:
                _shorten_marker_in_link(ref.a_el, ref.label)
                modified_docs.add(ref.doc_path)
            if mark_refs:
                _add_class(ref.a_el, "xtc-fn-ref")
                modified_docs.add(ref.doc_path)

    elif norm_mode == "inline":
        for ref in refs:
            target = targets.get(ref.target_key)
            if target is None or not target.paragraphs:
                continue
            pmap = parent_maps[ref.doc_path]
            parent = pmap.get(ref.replace_el)
            if parent is None:
                continue
            siblings = list(parent)
            if ref.replace_el not in siblings:
                continue
            idx = siblings.index(ref.replace_el)
            ns = _namespace_of(docs[ref.doc_path])
            flat_text = " ".join(target.paragraphs)
            label = ref.label or target.label
            body = f"[{label}: {flat_text}]" if label else f"[{flat_text}]"
            span = _make_el(ns, "span", {"class": "xtc-fn-inline"})
            if ref.is_prose_word:
                _strip_link_to_span(ref.a_el, ns)
                span.text = f" {body}"
                span.tail = ref.replace_el.tail
                ref.replace_el.tail = None
                parent.insert(idx + 1, span)
            else:
                prefix = "" if _preceding_ends_with_space(parent, idx) else " "
                span.text = f"{prefix}{body}"
                span.tail = ref.replace_el.tail
                parent.remove(ref.replace_el)
                parent.insert(idx, span)
            _inject_style(docs[ref.doc_path], _INLINE_STYLE_CSS, "xtc-fn-style")
            modified_docs.add(ref.doc_path)

        _remove_consumed_targets(targets, docs, parent_maps, modified_docs, removed_from_docs)

    elif norm_mode == "after-paragraph":
        block_footnotes: dict[tuple[str, ET.Element], list[_FootnoteTarget]] = {}
        block_seen: dict[tuple[str, ET.Element], set[tuple[str, str]]] = {}

        for ref in refs:
            target = targets.get(ref.target_key)
            if target is None or not target.paragraphs:
                continue
            pmap = parent_maps[ref.doc_path]
            parent = pmap.get(ref.replace_el)
            if parent is None:
                continue
            siblings = list(parent)
            if ref.replace_el not in siblings:
                continue
            idx = siblings.index(ref.replace_el)
            ns = _namespace_of(docs[ref.doc_path])
            label = ref.label or target.label or "*"
            sup = _make_el(ns, "sup", {"class": "xtc-fn-mark"})
            sup.text = label
            if ref.is_prose_word:
                _strip_link_to_span(ref.a_el, ns)
                sup.tail = ref.replace_el.tail
                ref.replace_el.tail = None
                parent.insert(idx + 1, sup)
            else:
                sup.tail = ref.replace_el.tail
                parent.remove(ref.replace_el)
                parent.insert(idx, sup)
            _inject_style(docs[ref.doc_path], _AFTER_PARAGRAPH_STYLE_CSS, "xtc-fn-style")
            modified_docs.add(ref.doc_path)

            if ref.host_block is not None:
                bkey = (ref.doc_path, ref.host_block)
                seen = block_seen.setdefault(bkey, set())
                if target.key not in seen:
                    seen.add(target.key)
                    block_footnotes.setdefault(bkey, []).append(target)

        # Insert footnote blocks after their referencing blocks.
        for (doc_path, host_block), fn_list in block_footnotes.items():
            ns = _namespace_of(docs[doc_path])
            pmap = parent_maps[doc_path]
            is_li = _local_tag(host_block.tag) == "li"
            if is_li:
                for fn in fn_list:
                    host_block.append(_build_fn_block(ns, fn))
                modified_docs.add(doc_path)
                continue

            block_parent = pmap.get(host_block)
            if block_parent is None:
                continue
            siblings = list(block_parent)
            if host_block not in siblings:
                continue
            insert_pos = siblings.index(host_block) + 1
            for offset, fn in enumerate(fn_list):
                block_parent.insert(insert_pos + offset, _build_fn_block(ns, fn))
            modified_docs.add(doc_path)

        _remove_consumed_targets(targets, docs, parent_maps, modified_docs, removed_from_docs)

    for doc_path in removed_from_docs:
        if _is_document_effectively_empty(docs[doc_path]):
            empty_note_files.add(doc_path)

    updated = dict(files)
    for doc_path in modified_docs:
        updated[doc_path] = _serialize_xhtml(docs[doc_path])
    return FootnoteTransformResult(
        files=updated,
        stats=stats,
        empty_note_files=empty_note_files,
        note_only_files=note_only_files,
    )


def transform_epub_footnotes(
    files: dict[str, bytes],
    mode: str = DEFAULT_FOOTNOTE_MODE,
) -> tuple[dict[str, bytes], FootnoteStats, set[str]]:
    """Backwards-compatible wrapper returning ``(updated_files, stats, empty_note_files)``."""
    res = transform_epub_footnotes_detailed(files, mode=mode)
    return res.files, res.stats, res.empty_note_files


def _build_fn_block(ns: str, target: _FootnoteTarget) -> ET.Element:
    div = _make_el(ns, "div", {"class": "xtc-fn-block"})
    for idx, p_text in enumerate(target.paragraphs):
        p_el = _make_el(ns, "p")
        if idx == 0 and target.label:
            lbl = _make_el(ns, "span", {"class": "xtc-fn-label"})
            lbl.text = f"{target.label}. "
            lbl.tail = p_text
            p_el.append(lbl)
        else:
            p_el.text = p_text
        div.append(p_el)
    return div


def _remove_consumed_targets(
    targets: dict[tuple[str, str], _FootnoteTarget],
    docs: dict[str, ET.Element],
    parent_maps: dict[str, dict[ET.Element, ET.Element]],
    modified_docs: set[str],
    removed_from_docs: set[str],
) -> None:
    removed_elements: set[ET.Element] = set()
    for target in targets.values():
        if not target.paragraphs:
            continue
        pmap = parent_maps[target.doc_path]
        for node in target.all_nodes:
            if node in removed_elements:
                continue
            parent = pmap.get(node)
            if parent is None:
                continue
            if node not in list(parent):
                continue
            _remove_child_keep_tail(parent, node)
            removed_elements.add(node)
            modified_docs.add(target.doc_path)
            removed_from_docs.add(target.doc_path)


def analyze_epub_footnotes(epub_path: Path) -> FootnoteStats:
    """Inspect an EPUB archive without modifying it and return footnote stats."""
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(epub_path, "r") as zf:
        for name in zf.namelist():
            if name.lower().endswith(_ANALYSIS_EXTS):
                files[name] = zf.read(name)
    return transform_epub_footnotes_detailed(files, mode="off").stats


def analyze_fb2_footnotes(fb2_path: Path) -> FootnoteStats:
    """Inspect an FB2 XML file's notes/comments bodies and return footnote stats."""
    raw = fb2_path.read_bytes()
    root = _parse_xhtml(raw)
    if root is None:
        return FootnoteStats()

    count = 0
    max_chars = 0
    max_paragraphs = 0
    longest_label = ""
    long_count = 0

    for body in root:
        if _local_tag(body.tag) != "body":
            continue
        body_name = (body.attrib.get("name") or "").lower()
        if body_name not in ("notes", "comments"):
            continue
        for sec in body:
            if _local_tag(sec.tag) != "section":
                continue
            label = ""
            paragraphs: list[str] = []
            for ch in sec:
                ctag = _local_tag(ch.tag)
                if ctag == "title":
                    label = _normalize_label(_collapse_ws(_elem_text(ch)))
                elif ctag == "p":
                    txt = _collapse_ws(_elem_text(ch))
                    if txt:
                        paragraphs.append(txt)
            if not paragraphs:
                continue
            chars = len("\n".join(paragraphs))
            count += 1
            if chars >= _LONG_FOOTNOTE_THRESHOLD:
                long_count += 1
            if chars > max_chars:
                max_chars = chars
                max_paragraphs = len(paragraphs)
                longest_label = label

    return FootnoteStats(
        count=count,
        max_chars=max_chars,
        max_paragraphs=max_paragraphs,
        longest_label=longest_label,
        long_count=long_count,
    )
