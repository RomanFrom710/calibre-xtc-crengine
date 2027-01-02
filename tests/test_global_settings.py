"""Unit tests for global settings filtering and surgical per-book xtc_* cleanup."""

from __future__ import annotations

import json

from plugin.constants import NON_GLOBAL_OPTIONS
from plugin.global_settings import (
    clear_all_books_xtc_overrides,
    clear_book_xtc_overrides,
    filter_global_options,
    strip_xtc_keys_from_raw,
)


def test_filter_global_options_excludes_debug_and_non_xtc() -> None:
    raw = {
        "xtc_font_size": 34,
        "xtc_output_mode": "xtch",
        "xtc_debug_dir": "/tmp/dbg",
        "xtc_max_pages": 5,
        "xtc_start_spine": 2,
        "margin_top": 10,
    }
    filtered = filter_global_options(raw)
    assert filtered == {"xtc_font_size": 34, "xtc_output_mode": "xtch"}
    for dbg_key in NON_GLOBAL_OPTIONS:
        assert dbg_key not in filtered


def test_strip_xtc_keys_from_raw_preserves_other_calibre_options() -> None:
    blob = b"json:" + json.dumps(
        {
            "xtc_font_size": 36,
            "xtc_dark_mode": True,
            "change_justification": "justify",
            "chapter": "//h:h1",
        }
    ).encode("utf-8")
    updated, removed = strip_xtc_keys_from_raw(blob)
    assert removed == 2
    assert updated is not None and updated.startswith(b"json:")
    parsed = json.loads(updated[5:].decode("utf-8"))
    assert parsed == {"change_justification": "justify", "chapter": "//h:h1"}


def test_strip_xtc_keys_from_raw_handles_legacy_literal_and_empty() -> None:
    legacy = repr({"xtc_width": 480, "xtc_height": 800}).encode("utf-8")
    updated, removed = strip_xtc_keys_from_raw(legacy)
    assert removed == 2
    assert updated is None

    unchanged, removed_none = strip_xtc_keys_from_raw(b"json:{\"foo\": 1}")
    assert removed_none == 0
    assert unchanged == b"json:{\"foo\": 1}"


class _FakeNewAPI:
    def __init__(self, store: dict[int, bytes]) -> None:
        self.store = store

    def conversion_options(self, book_id: int, fmt: str) -> bytes | None:
        assert fmt == "PIPE"
        return self.store.get(book_id)

    def set_conversion_options(self, mapping: dict[int, bytes], fmt: str) -> None:
        assert fmt == "PIPE"
        self.store.update(mapping)

    def all_book_ids(self) -> list[int]:
        return list(self.store.keys())


class _FakeDB:
    def __init__(self, store: dict[int, bytes]) -> None:
        self.new_api = _FakeNewAPI(store)

    def delete_conversion_options(self, book_id: int, fmt: str) -> None:
        assert fmt == "PIPE"
        self.new_api.store.pop(book_id, None)


def test_clear_book_and_all_books_xtc_overrides() -> None:
    store = {
        1: b"json:" + json.dumps({"xtc_font_size": 30, "base_font_size": 12}).encode("utf-8"),
        2: b"json:" + json.dumps({"xtc_dark_mode": True}).encode("utf-8"),
        3: b"json:" + json.dumps({"base_font_size": 14}).encode("utf-8"),
    }
    db = _FakeDB(store)

    assert clear_book_xtc_overrides(db, 1) == 1
    assert json.loads(store[1][5:].decode("utf-8")) == {"base_font_size": 12}

    touched, removed = clear_all_books_xtc_overrides(db)
    assert touched == 1
    assert removed == 1
    assert 2 not in store
    assert 3 in store


def test_ignore_publisher_font_size_default_and_forwarding() -> None:
    from types import SimpleNamespace

    from plugin.constants import DEFAULT_IGNORE_PUBLISHER_FONT_SIZE
    from plugin.image_pipeline import PipelineOptions
    from plugin.orientation import OrientationConfig
    from plugin.xtc_output import build_crengine_settings

    assert DEFAULT_IGNORE_PUBLISHER_FONT_SIZE is True
    orient = OrientationConfig.from_dimensions(480, 800, "portrait")
    pipe_opts = PipelineOptions()

    s_default = build_crengine_settings(SimpleNamespace(), orient, "Literata", pipe_opts)
    assert s_default["ignorePublisherFontSize"] is True

    s_off = build_crengine_settings(
        SimpleNamespace(xtc_ignore_publisher_font_size=False), orient, "Literata", pipe_opts
    )
    assert s_off["ignorePublisherFontSize"] is False
