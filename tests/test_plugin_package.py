"""Tests verifying the packaged Calibre plugin ZIP layout and metadata."""

from __future__ import annotations

import ast
import zipfile
from pathlib import Path

from build_plugin import REQUIRED_FILES, build_plugin


def test_plugin_zip_layout_and_index_metadata(tmp_path: Path) -> None:
    zip_path = build_plugin(tmp_path / "calibre-xtc-crengine.zip")
    assert zip_path.is_file()

    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        for required in REQUIRED_FILES:
            assert required in names, f"Missing {required} in plugin ZIP"

        init_src = zf.read("__init__.py").decode("utf-8")
        init_tree = ast.parse(init_src, filename="__init__.py")
        imports_output_plugin = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "output_plugin"
            and any(alias.name == "XTCOutputPlugin" for alias in node.names)
            for node in init_tree.body
        )
        assert imports_output_plugin, (
            "ZIP __init__.py must import XTCOutputPlugin from output_plugin"
        )

        plugin_src = zf.read("output_plugin.py").decode("utf-8")
        plugin_tree = ast.parse(plugin_src, filename="output_plugin.py")

        has_calibre_import = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "calibre.customize.conversion"
            and any(alias.name == "OutputFormatPlugin" for alias in node.names)
            for node in plugin_tree.body
        )
        assert has_calibre_import, "output_plugin.py needs top-level OutputFormatPlugin import"

        plugin_cls = next(
            (
                node
                for node in plugin_tree.body
                if isinstance(node, ast.ClassDef)
                and any(
                    isinstance(base, ast.Name) and base.id == "OutputFormatPlugin"
                    for base in node.bases
                )
            ),
            None,
        )
        assert plugin_cls is not None, "output_plugin.py needs top-level XTCOutputPlugin class"

        assigned_attrs: set[str] = set()
        for stmt in plugin_cls.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        assigned_attrs.add(target.id)
        for attr in (
            "name",
            "description",
            "supported_platforms",
            "author",
            "version",
            "minimum_calibre_version",
        ):
            assert attr in assigned_attrs, f"Missing required metadata attribute {attr!r}"

        font_entries = sorted(
            name
            for name in names
            if name.startswith("resources/fonts/") and name.lower().endswith(".ttf")
        )
        assert len(font_entries) == 20, f"Expected 20 bundled TTFs, found {len(font_entries)}"
        assert "resources/fonts/LICENSES.txt" in names
