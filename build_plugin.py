#!/usr/bin/env python3
"""Package calibre-xtc-crengine as an installable Calibre plugin ZIP."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
PLUGIN_DIR = REPO_ROOT / "plugin"
DEFAULT_OUTPUT = REPO_ROOT / "calibre-xtc-crengine.zip"

REQUIRED_FILES = (
    "plugin-import-name-xtc_crengine_output.txt",
    "__init__.py",
    "output_plugin.py",
    "resources/bridge.html",
    "resources/bridge.js",
    "resources/wasm/crengine.js",
    "resources/wasm/crengine.wasm",
    "resources/css/epub.css",
)

ZIP_INIT_CONTENT = '''"""Calibre plugin entry point for calibre-xtc-crengine."""

from .output_plugin import XTCOutputPlugin

__all__ = ["XTCOutputPlugin"]
'''


def build_plugin(output_path: Path = DEFAULT_OUTPUT) -> Path:
    """Create a Calibre-ready plugin ZIP with files rooted at the archive top level."""
    missing = [rel for rel in REQUIRED_FILES if not (PLUGIN_DIR / rel).is_file()]
    if missing:
        raise FileNotFoundError(
            "Missing required plugin file(s): " + ", ".join(missing)
        )

    if output_path.exists():
        output_path.unlink()

    file_count = 0
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("__init__.py", ZIP_INIT_CONTENT)
        file_count += 1
        for path in sorted(PLUGIN_DIR.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts:
                continue
            if path.suffix in (".pyc", ".pyo") or path.name == ".DS_Store":
                continue
            arcname = path.relative_to(PLUGIN_DIR).as_posix()
            if arcname == "__init__.py":
                continue
            zf.write(path, arcname)
            file_count += 1

    size_mb = output_path.stat().st_size / (1024 * 1024)
    print(f"Built {output_path.name}: {file_count} files, {size_mb:.2f} MB")
    return output_path


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    build_plugin(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
