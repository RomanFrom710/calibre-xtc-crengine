"""Global default settings management and surgical per-book XTC option cleanup."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .constants import NON_GLOBAL_OPTIONS, PLUGIN_COMMIT_NAME

GLOBAL_PREFS_NAMESPACE = "calibre_xtc_crengine"
PREF_PREFER_GLOBAL = "prefer_global_xtc_settings"


def filter_global_options(options: Mapping[str, Any]) -> dict[str, Any]:
    """Strip temporary/debug options before persisting global XTC defaults."""
    return {
        key: value
        for key, value in options.items()
        if key.startswith("xtc_") and key not in NON_GLOBAL_OPTIONS
    }


def strip_xtc_keys_from_raw(raw: bytes | None) -> tuple[bytes | None, int]:
    """Remove only xtc_* keys from a serialized Calibre conversion options blob.

    Returns (updated_raw_or_none_if_empty, removed_count).
    """
    if not raw:
        return raw, 0

    import ast

    try:
        if raw.startswith(b"json:"):
            data = json.loads(raw[5:].decode("utf-8"))
        else:
            data = ast.literal_eval(raw.decode("utf-8"))
    except Exception:
        return raw, 0

    if not isinstance(data, dict):
        return raw, 0

    keys_to_remove = [k for k in data if isinstance(k, str) and k.startswith("xtc_")]
    if not keys_to_remove:
        return raw, 0

    for key in keys_to_remove:
        del data[key]

    if not data:
        return None, len(keys_to_remove)

    updated = b"json:" + json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
    return updated, len(keys_to_remove)


def get_prefer_global_settings() -> bool:
    """Return whether global XTC defaults override stale per-book xtc_* specifics."""
    try:
        from calibre.utils.config import JSONConfig

        prefs = JSONConfig(f"plugins/{GLOBAL_PREFS_NAMESPACE}")
        return bool(prefs.get(PREF_PREFER_GLOBAL, False))
    except Exception:
        return False


def set_prefer_global_settings(enabled: bool) -> None:
    """Persist the 'prefer global XTC settings' flag."""
    from calibre.utils.config import JSONConfig

    prefs = JSONConfig(f"plugins/{GLOBAL_PREFS_NAMESPACE}")
    prefs[PREF_PREFER_GLOBAL] = bool(enabled)


def save_global_xtc_defaults(options: Mapping[str, Any]) -> dict[str, Any]:
    """Save filtered xtc_* options as global Calibre defaults for all books."""
    from calibre.ebooks.conversion.config import GuiRecommendations, save_defaults

    filtered = filter_global_options(options)
    recs = GuiRecommendations()
    recs.update(filtered)
    save_defaults(PLUGIN_COMMIT_NAME, recs)
    return filtered


def load_global_xtc_defaults() -> dict[str, Any]:
    """Load persisted global xtc_* defaults from Calibre configuration."""
    from calibre.ebooks.conversion.config import load_defaults

    raw = load_defaults(PLUGIN_COMMIT_NAME)
    return filter_global_options(raw)


def clear_book_xtc_overrides(db: Any, book_id: int) -> int:
    """Remove only xtc_* keys from a single book's saved PIPE conversion options."""
    if db is None or book_id is None:
        return 0

    raw = db.new_api.conversion_options(book_id, "PIPE")
    updated, removed = strip_xtc_keys_from_raw(raw)
    if removed == 0:
        return 0

    if updated is None:
        db.delete_conversion_options(book_id, "PIPE")
    else:
        db.new_api.set_conversion_options({book_id: updated}, fmt="PIPE")
    return removed


def clear_all_books_xtc_overrides(db: Any) -> tuple[int, int]:
    """Remove xtc_* keys from every book in the Calibre library DB.

    Returns (books_touched, total_keys_removed).
    """
    if db is None:
        return 0, 0

    books_touched = 0
    total_removed = 0
    for book_id in db.new_api.all_book_ids():
        removed = clear_book_xtc_overrides(db, int(book_id))
        if removed > 0:
            books_touched += 1
            total_removed += removed
    return books_touched, total_removed
