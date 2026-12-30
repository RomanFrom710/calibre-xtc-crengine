"""Pytest wrapper running the Node.js crengine-ng WASM integration test."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
WASM_JS = REPO_ROOT / "plugin" / "resources" / "wasm" / "crengine.js"
WASM_BIN = REPO_ROOT / "plugin" / "resources" / "wasm" / "crengine.wasm"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.skipif(
    not (WASM_JS.exists() and WASM_BIN.exists()),
    reason="crengine.wasm artifacts are not built yet",
)
def test_crengine_wasm_node_integration() -> None:
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "tests" / "test_wasm_node.mjs")],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    payload = json.loads(proc.stdout)
    assert payload["status"] == "ok"
    assert payload["dictCount"] >= 10
    assert payload["pagesLarge"] > payload["pagesSmall"]
    assert payload["weight700Mean"] < payload["weight400Mean"]
