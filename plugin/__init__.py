"""Package initializer for calibre-xtc-crengine."""

from __future__ import annotations

from .constants import PLUGIN_VERSION

try:
    from .output_plugin import XTCOutputPlugin
except ImportError:
    XTCOutputPlugin = None  # type: ignore[assignment]

__all__ = ["PLUGIN_VERSION", "XTCOutputPlugin"]
