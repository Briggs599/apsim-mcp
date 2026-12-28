"""The version and server name are written in several files. Keep them in step.

The package version lives in src/apsim_mcp/__init__.py (pyproject reads it from there).
packaging/server.json (MCP Registry), packaging/manifest.json (Claude Desktop bundle) and the
Claude Code plugin manifest (packaging/claude-code) each carry their own copy, so bump them together.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import apsim_mcp

ROOT = Path(__file__).resolve().parents[1]
VERSION = apsim_mcp.__version__


def _json(name: str) -> dict:
    path = ROOT / name
    if not path.exists():  # e.g. running from an sdist, which ships only the package
        pytest.skip(f"{name} not present")
    return json.loads(path.read_text(encoding="utf-8"))


def test_server_json_versions_match_package():
    server = _json("packaging/server.json")
    assert server["version"] == VERSION
    for pkg in server["packages"]:
        assert pkg["version"] == VERSION


def test_bundle_and_plugin_versions_match_package():
    assert _json("packaging/manifest.json")["version"] == VERSION
    assert _json("packaging/claude-code/.claude-plugin/plugin.json")["version"] == VERSION


def test_readme_carries_registry_name():
    # The MCP Registry checks the PyPI description (our README) for this exact marker.
    name = _json("packaging/server.json")["name"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(rf"mcp-name: {re.escape(name)}(\s|-->)", readme)
