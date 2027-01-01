"""Unit tests for the ZIP-safe resource loader."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from plugin.resource_loader import (
    list_resources,
    materialize_resource,
    read_resource_bytes,
)


def _make_mock_plugin_zip(tmp_path: Path) -> Path:
    zp = tmp_path / "mock_plugin.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("resources/bridge.html", "<html>ok</html>")
        zf.writestr("resources/fonts/TestA.ttf", b"font-a")
        zf.writestr("resources/fonts/TestB.otf", b"font-b")
        zf.writestr("resources/fonts/readme.txt", b"ignored")
        zf.writestr("resources/fonts/nested/Deep.ttf", b"ignored")
    return zp


def test_resource_loader_directory_mode() -> None:
    html = read_resource_bytes("bridge.html")
    assert b"crengine.js" in html

    hyph = list_resources("hyph", (".pattern",))
    assert "hyph-ru-ru.pattern" in hyph
    assert "hyph-en-us.pattern" in hyph

    fonts = list_resources("fonts", (".ttf", ".otf"))
    assert len(fonts) == 20
    for expected in (
        "Literata-Regular.ttf",
        "Literata-Italic.ttf",
        "SourceSerif4-Regular.ttf",
        "SourceSerif4-BoldIt.ttf",
        "Bitter-Regular.ttf",
        "Bitter-BoldItalic.ttf",
        "IBMPlexSans-Regular.ttf",
        "IBMPlexSans-Italic.ttf",
        "DejaVuSerif.ttf",
        "DejaVuSerif-Italic.ttf",
        "DejaVuSerif-BoldItalic.ttf",
    ):
        assert expected in fonts
    assert "LICENSES.txt" not in fonts

    sample = materialize_resource("sample/sample.epub")
    assert sample.is_file()
    assert sample.stat().st_size > 0


def test_resource_loader_zip_mode(tmp_path: Path) -> None:
    zp = _make_mock_plugin_zip(tmp_path)

    assert read_resource_bytes("bridge.html", zip_path=zp) == b"<html>ok</html>"
    assert list_resources("fonts", (".ttf", ".otf"), zip_path=zp) == [
        "TestA.ttf",
        "TestB.otf",
    ]
    mat = materialize_resource("fonts/TestA.ttf", zip_path=zp)
    assert mat.is_file()
    assert mat.read_bytes() == b"font-a"
    # Second call reuses the same cached file path.
    assert materialize_resource("fonts/TestA.ttf", zip_path=zp) == mat


def test_resource_loader_errors(tmp_path: Path) -> None:
    zp = _make_mock_plugin_zip(tmp_path)
    with pytest.raises(ValueError, match="Invalid resource path"):
        read_resource_bytes("../secret.txt", zip_path=zp)
    with pytest.raises(FileNotFoundError):
        read_resource_bytes("missing.bin", zip_path=zp)
