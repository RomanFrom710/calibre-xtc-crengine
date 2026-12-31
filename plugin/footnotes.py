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
_BLOCK_TAGS = frozenset({"aside", "li", "section", "div", "p"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_MAJOR_HEADINGS = frozenset({"h1", "h2", "h3"})
_NOTE_BODY_SIBLINGS = frozenset({"p", "div", "blockquote", "ul", "ol", "pre"})
_INLINE_TAGS = frozenset({"a", "span", "sup", "sub", "b", "strong", "i", "em", "small"})
_HOST_BLOCK_TAGS = frozenset({"p", "blockquote", "div", "h1", "h2", "h3", "h4", "h5", "h6"})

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

_MARKER_RE = re.compile(
    r"^[\[\(\{]?(?:\d{1,4}|[*†‡§#]{1,3}|[a-zA-Zа-яА-Я]\d{0,2})[\]\)\}\.]?$"
)
_NOTE_ID_RE = re.compile(r"(?:^|[_-])(?:fn|ftn|note|n|endnote|footnote|com)\d*", re.IGNORECASE)
_NOTE_FILE_RE = re.compile(r"(?:note|foot|endnote|split)", re.IGNORECASE)
_BACKLINK_TEXT_RE = re.compile(r"^(?:[↩↑^←]+|back|return|назад)$", re.IGNORECASE)
_EMPTY_HEADING_RE = re.compile(
    r"^(?:notes?|footnotes?|endnotes?|примечания|сноски|комментарии|\d+)$",
    re.IGNORECASE,
)
_WS_RE = re.compile(r"\s+")

_MAX_HEURISTIC_FOOTNOTE_CHARS = 8000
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
    pattern = re.compile(rf"^(?:\[\s*{esc}\s*\]|\(\s*{esc}\s*\)|{esc}[.)\]:]?)\s+", re.IGNORECASE)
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


def _has_sup_or_sub_context(a_el: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> bool:
    for desc in a_el.iter():
        if desc is not a_el and _local_tag(desc.tag) in ("sup", "sub"):
            return True
    cur = parent_map.get(a_el)
    for _ in range(2):
        if cur is None:
            break
        if _local_tag(cur.tag) in ("sup", "sub"):
            return True
        cur = parent_map.get(cur)
    return False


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


def _detect_footnotes(
    docs: dict[str, ET.Element],
) -> tuple[dict[tuple[str, str], _FootnoteTarget], list[_FootnoteRef], FootnoteStats]:
    parent_maps: dict[str, dict[ET.Element, ET.Element]] = {
        path: _build_parent_map(root) for path, root in docs.items()
    }
    id_index: dict[tuple[str, str], ET.Element] = {}
    for path, root in docs.items():
        for el in root.iter():
            eid = _get_id(el)
            if eid:
                id_index.setdefault((path, eid), el)

    targets: dict[tuple[str, str], _FootnoteTarget] = {}
    refs: list[_FootnoteRef] = []

    for doc_path, root in docs.items():
        pmap = parent_maps[doc_path]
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
            if not explicit:
                if not raw_txt or not _MARKER_RE.match(raw_txt):
                    continue
                if not (
                    _has_sup_or_sub_context(el, pmap)
                    or bool((el.attrib.get("title") or "").strip())
                    or bool(_NOTE_ID_RE.search(t_id))
                    or bool(_NOTE_FILE_RE.search(t_path))
                ):
                    continue

            resolved_nodes = _resolve_target_nodes(raw_target, t_pmap, explicit=explicit)
            if resolved_nodes is None:
                continue
            all_nodes, body_nodes, heading_node = resolved_nodes

            # Skip self-referential link pointing to its own enclosing block.
            if any(el in set(n.iter()) for n in all_nodes):
                continue

            label = _normalize_label(raw_txt)
            src_id = _get_id(el)
            replace_el = _is_single_wrapped_sup(el, pmap)
            host_block = _find_host_block(replace_el, pmap)

            target = targets.get(target_key)
            if target is None:
                already_cre = len(all_nodes) == 1 and _is_crengine_recognized(all_nodes[0])
                target = _FootnoteTarget(
                    key=target_key,
                    doc_path=t_path,
                    target_id=t_id,
                    all_nodes=all_nodes,
                    body_nodes=body_nodes,
                    heading_node=heading_node,
                    explicit=explicit,
                    already_crengine=already_cre,
                    label=label,
                    paragraphs=[],
                    ref_sources=set(),
                )
                targets[target_key] = target
            elif not target.label and label:
                target.label = label

            if src_id:
                target.ref_sources.add((doc_path, src_id))
            parent_of_ref = pmap.get(el)
            if parent_of_ref is not None:
                pid = _get_id(parent_of_ref)
                if pid:
                    target.ref_sources.add((doc_path, pid))

            refs.append(
                _FootnoteRef(
                    doc_path=doc_path,
                    a_el=el,
                    replace_el=replace_el,
                    host_block=host_block,
                    target_key=target_key,
                    label=label or target.label,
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


def _is_document_effectively_empty(root: ET.Element) -> bool:
    body, _ = _find_body_and_head(root)
    if body is None:
        return False
    for el in body.iter():
        if el is body:
            continue
        tag = _local_tag(el.tag)
        if tag in ("img", "image", "svg"):
            return False
        if tag in ("hr", "br", "a"):
            continue
        if tag in _HEADING_TAGS:
            txt = _collapse_ws(_elem_text(el))
            if txt and not _EMPTY_HEADING_RE.match(txt):
                return False
            continue
        if (el.text or "").strip():
            return False
        if (el.tail or "").strip():
            return False
    if (body.text or "").strip():
        return False
    return True


def _add_class(el: ET.Element, cls_name: str) -> None:
    existing = el.attrib.get("class", "").split()
    if cls_name not in existing:
        existing.append(cls_name)
        el.attrib["class"] = " ".join(existing)


def transform_epub_footnotes(
    files: dict[str, bytes],
    mode: str = DEFAULT_FOOTNOTE_MODE,
) -> tuple[dict[str, bytes], FootnoteStats, set[str]]:
    """Analyze and optionally transform footnotes inside an EPUB file map.

    Returns ``(updated_files, stats, empty_note_files)`` where
    ``empty_note_files`` lists XHTML paths that became empty after removing
    inlined footnotes and should be dropped from the OPF ``<spine>``.
    """
    norm_mode = normalize_footnote_mode(mode)
    docs: dict[str, ET.Element] = {}
    for name, raw in files.items():
        if name.lower().endswith(_HTML_EXTS):
            parsed = _parse_xhtml(raw)
            if parsed is not None:
                docs[name] = parsed

    if not docs:
        return dict(files), FootnoteStats(), set()

    targets, refs, stats = _detect_footnotes(docs)
    if not targets or norm_mode == "off":
        return dict(files), stats, set()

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
            prefix = "" if _preceding_ends_with_space(parent, idx) else " "
            label = ref.label or target.label
            span = _make_el(ns, "span", {"class": "xtc-fn-inline"})
            span.text = f"{prefix}[{label}: {flat_text}]" if label else f"{prefix}[{flat_text}]"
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

        # Insert footnote blocks after their referencing blocks (reverse index safe via map).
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
    return updated, stats, empty_note_files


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
            if name.lower().endswith(_HTML_EXTS):
                files[name] = zf.read(name)
    _, stats, _ = transform_epub_footnotes(files, mode="off")
    return stats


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
