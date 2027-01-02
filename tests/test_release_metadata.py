"""The version and server name are written in several files. Keep them in step.

The package version lives in src/apsim_mcp/__init__.py (pyproject reads it from there).
packaging/server.json (MCP Registry), packaging/manifest.json (Claude Desktop bundle) and the
Claude Code plugin manifest (packaging/claude-code) each carry their own copy, so bump them together.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

import apsim_mcp
from apsim_mcp import engine

ROOT = Path(__file__).resolve().parents[1]
VERSION = apsim_mcp.__version__


def _json(name: str) -> dict:
    path = ROOT / name
    if not path.exists():  # e.g. a copy of the tests without the rest of the repo
        pytest.skip(f"{name} not present")
    return json.loads(path.read_text(encoding="utf-8"))


def test_sdist_has_the_files_the_tests_open():
    build = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
    assert {"/tests", "/packaging", "/.env.example"} <= set(build["targets"]["sdist"]["include"])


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


def _text(name: str) -> str:
    path = ROOT / name
    if not path.exists():
        pytest.skip(f"{name} not present")
    return path.read_text(encoding="utf-8")


def test_registry_entry_has_every_setting_the_bundle_asks_for():
    listed = {v["name"] for v in _json("packaging/server.json")["packages"][0]["environmentVariables"]}
    assert set(_json("packaging/manifest.json")["server"]["mcp_config"]["env"]) <= listed


def test_bundle_says_everywhere_the_coordinates_go():
    text = _json("packaging/manifest.json")["long_description"]
    sent = text.partition("latitude and longitude")[2].partition(". ")[0]
    for source in ("NASA POWER", "Open-Meteo", "SILO", "Daymet", "NOAA", "APSoil", "USDA", "SoilGrids"):
        assert source in sent


@pytest.mark.parametrize("name", [
    "README.md", "CHANGELOG.md", "docs/recipes.md", "docs/troubleshooting.md",
    "packaging/claude-code/skills/apsim-modelling/SKILL.md",
    "packaging/claude-code/skills/apsim-modelling/reference.md"])
def test_docs_give_nasa_power_years_the_server_accepts(name):
    assert engine.NASA_POWER_FIRST_YEAR == 1984
    assert not re.search(r"(from|before|starts in) 1981", _text(name))


def test_evals_workflow_covers_every_set_on_real_apsim():
    workflow = _text(".github/workflows/evals.yml")
    sets = re.search(r"^SETS = \((.*)\)$", _text("evals/apsim_evals/case.py"), re.M)[1]
    parts = re.search(r"part: \[(.*)\]", workflow)[1].split(", ")
    assert parts == ["agreement", *re.findall(r'"(\w+)"', sets)]
    # Without this variable the tests that compare the stand-in with APSIM skip.
    assert workflow.index('"APSIM_BIN_PATH=$bin" >> "$GITHUB_ENV"') < workflow.index("pytest -q -m apsim")
