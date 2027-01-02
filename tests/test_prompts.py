"""MCP prompts and the Claude Code skill.

The prompt builders are plain functions, tested directly. The registration test goes through
fastmcp's in-memory Client and skips when fastmcp is not installed (the pure tier)."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from apsim_mcp import prompts

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "packaging" / "claude-code" / "skills" / "apsim-modelling"
PROMPT_NAMES = {"nitrogen_rate_trial", "sowing_date_comparison", "yield_at_locations",
                "explain_model", "soil_water_balance"}
TOOL_NAMES = {"list_models", "open_model", "inspect", "edit", "set_weather", "set_soil",
              "list_variables", "add_output", "run_model", "run_points", "read_output",
              "export_output", "plot_output", "list_runs", "compare_runs", "n_response",
              "set_initial_conditions", "find_weather_stations", "find_soils",
              "save_model", "close_model"}


# ---------------------------------------------------------------------------
# builders
# ---------------------------------------------------------------------------
def test_nitrogen_rate_trial_renders_factor_and_checks():
    text = prompts.nitrogen_rate_trial("Wheat", "-27.18", "151.26", "1990", "2023",
                                       "0, 40, 80.0, 120")
    assert '"values": [0, 40, 80, 120]' in text
    assert 'set_weather(session_id, mode="point", lat=-27.18, lon=151.26, start=1990, end=2023)' in text
    for tool in ("list_models", "open_model", "inspect", "run_model", "read_output", "close_model"):
        assert f"`{tool}(" in text or f"`{tool}`" in text, tool
    assert 'group_by=["N"]' in text and '"count"' in text
    assert "recommendation" in text  # the shared reporting rules are attached


def test_nitrogen_rate_trial_default_rates():
    text = prompts.nitrogen_rate_trial("Maize", "42", "-93.6", "1990", "2000")
    assert "[0, 40, 80, 120, 160]" in text


@pytest.mark.parametrize("kwargs, msg", [
    ({"lat": "abc"}, "lat must be a number"),
    ({"lat": "-95"}, "between -90 and 90"),
    ({"lon": "200"}, "between -180 and 180"),
    ({"start_year": "90"}, "four-digit year"),
    ({"start_year": "2010", "end_year": "2000"}, "before start_year"),
    ({"rates": "0, lots"}, "not a number"),
    ({"rates": " "}, "at least one number"),
    ({"rates": "-40, 0"}, "cannot be negative"),
])
def test_nitrogen_rate_trial_rejects_bad_arguments(kwargs, msg):
    args = {"crop": "Wheat", "lat": "-27.18", "lon": "151.26", "start_year": "1990",
            "end_year": "2020", **kwargs}
    with pytest.raises(ValueError, match=msg):
        prompts.nitrogen_rate_trial(**args)


def test_weather_notes_flag_early_and_current_years():
    assert "before 1981" in prompts._weather_notes(1975, 2000, this_year=2026)
    assert "solar radiation starts in 1984" in prompts._weather_notes(1982, 2000, this_year=2026)
    assert "not a complete year" in prompts._weather_notes(1990, 2026, this_year=2026)
    assert "inside the NASA POWER record" in prompts._weather_notes(1990, 2020, this_year=2026)


def test_sowing_date_comparison_with_and_without_dates():
    given = prompts.sowing_date_comparison("Wheat", "-27.18", "151.26", "1990", "2020",
                                           "1-May, 15-may; 1-jun")
    assert '"values": ["1-may", "15-may", "1-jun"]' in given
    assert "[Wheat].SowingDate" in given
    assert "frost or heat" in given
    open_ = prompts.sowing_date_comparison("Wheat", "-27.18", "151.26", "1990", "2020")
    assert "I did not give dates" in open_
    with pytest.raises(ValueError, match="d-mmm"):
        prompts.sowing_date_comparison("Wheat", "-27", "151", "1990", "2020", "2020-05-01")


def test_yield_at_locations_parses_text_and_json():
    text = prompts.yield_at_locations(
        "Sorghum", "Dalby -27.18 151.26; Mount Isa, -20.73, 139.49\nEmerald -23.52 148.16")
    assert '"label": "Mount Isa", "lat": -20.73, "lon": 139.49' in text
    assert "3 site(s)" in text and "run_points(" in text
    assert 'events=["[Sorghum].Harvesting"]' in text  # a daily report would average every day
    js = prompts.yield_at_locations("Wheat", '[{"label": "A", "lat": -27, "lon": 151}, '
                                             '{"lat": "-28.5", "lon": "150.1"}]', "1995", "2005")
    assert '"label": "site_2"' in js and "start=1995, end=2005" in js


@pytest.mark.parametrize("locations, msg", [
    ("", "empty"),
    ("Dalby -27.18", "latitude and a longitude"),
    ("Dalby -127 151", "between -90 and 90"),
    ("[{\"lat\": 1}]", "needs 'lat' and 'lon'"),
    ("[not json", "does not parse"),
    ("Dalby -27.18 151.26, Emerald -23.52 148.16", "more than one site"),
    ("; ".join(f"s{i} -27 151" for i in range(61)), "at most 60"),
])
def test_yield_at_locations_rejects_bad_locations(locations, msg):
    with pytest.raises(ValueError, match=msg):
        prompts.yield_at_locations("Wheat", locations)


def test_explain_model_example_and_path():
    ex = prompts.explain_model("Wheat")
    assert 'open_model(source="Wheat", source_type="example")' in ex
    assert "do not run" in ex and "close_model" in ex
    path = prompts.explain_model(r"D:\trials\kingaroy.apsimx")
    assert 'source_type="path"' in path
    assert 'open_model(source="D:\\\\trials\\\\kingaroy.apsimx"' in path  # JSON-escaped
    with pytest.raises(ValueError, match="empty"):
        prompts.explain_model("  ")


def test_soil_water_balance_variants():
    site = prompts.soil_water_balance("Wheat", "-27.18", "151.26", "1990", "2000")
    assert 'set_weather(session_id, mode="point", lat=-27.18, lon=151.26' in site
    assert '"[Clock].EndOfDay"' in site and 'group_by=["year"]' in site
    assert "averages unless you pass `agg`" in site
    own = prompts.soil_water_balance("Maize")
    assert "own weather and clock" in own and "set_weather(" not in own
    years = prompts.soil_water_balance("Maize", start_year="1990", end_year="1995")
    assert "1990-01-01" in years and "1995-12-31" in years
    with pytest.raises(ValueError, match="both lat and lon"):
        prompts.soil_water_balance("Wheat", lat="-27")
    with pytest.raises(ValueError, match="start_year and end_year"):
        prompts.soil_water_balance("Wheat", lat="-27", lon="151")


def test_prompts_only_name_real_tools():
    """Every backticked call in a prompt must be one of the server's tools."""
    texts = [
        prompts.nitrogen_rate_trial("Wheat", "-27", "151", "1990", "2020"),
        prompts.sowing_date_comparison("Wheat", "-27", "151", "1990", "2020"),
        prompts.yield_at_locations("Wheat", "A -27 151"),
        prompts.explain_model("Wheat"),
        prompts.soil_water_balance("Wheat", "-27", "151", "1990", "2020"),
    ]
    for text in texts:
        called = set(re.findall(r"`([a-z_]+)\(", text))
        assert called and called <= TOOL_NAMES, called - TOOL_NAMES


# ---------------------------------------------------------------------------
# registration through fastmcp's in-memory client
# ---------------------------------------------------------------------------
def test_prompts_register_and_render_over_mcp():
    pytest.importorskip("fastmcp")
    from fastmcp import Client

    from apsim_mcp.server import build_server

    async def go():
        async with Client(build_server()) as client:
            listed = {p.name: p for p in await client.list_prompts()}
            n_rate = await client.get_prompt("nitrogen_rate_trial", {
                "crop": "Wheat", "lat": "-27.18", "lon": "151.26",
                "start_year": "1990", "end_year": "2023", "rates": "0, 80, 160"})
            swb = await client.get_prompt("soil_water_balance", {"source": "Maize"})
            return listed, n_rate, swb

    listed, n_rate, swb = asyncio.run(go())
    assert set(listed) >= PROMPT_NAMES
    args = {a.name: a for a in listed["nitrogen_rate_trial"].arguments}
    assert args["crop"].required and not args["rates"].required
    assert args["lat"].description  # docstring Args reach the client
    assert listed["nitrogen_rate_trial"].description.startswith("Plan and run")
    msg = n_rate.messages[0]
    assert msg.role == "user" and '"values": [0, 80, 160]' in msg.content.text
    assert "own weather and clock" in swb.messages[0].content.text


# ---------------------------------------------------------------------------
# Claude Code skill
# ---------------------------------------------------------------------------
def _frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n"), "SKILL.md must start with a --- frontmatter block"
    block = text.split("\n---\n", 1)[0][4:]
    out = {}
    for line in block.splitlines():
        key, sep, val = line.partition(":")
        assert sep and re.fullmatch(r"[a-z][a-z0-9_-]*", key), f"bad frontmatter line: {line!r}"
        out[key] = val.strip()
    return out


def test_skill_frontmatter_is_valid():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    fm = _frontmatter(text)
    assert fm["name"] == SKILL_DIR.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fm["name"]) and len(fm["name"]) <= 64
    assert 50 <= len(fm["description"]) <= 1024
    assert "<" not in fm["description"] and ">" not in fm["description"]
    assert set(fm) <= {"name", "description", "when_to_use", "license", "allowed-tools",
                       "metadata", "compatibility"}


def test_skill_is_short_and_links_reference():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 250
    assert "(reference.md)" in text and (SKILL_DIR / "reference.md").is_file()


def test_skill_covers_every_tool():
    text = "".join((SKILL_DIR / f).read_text(encoding="utf-8") for f in ("SKILL.md", "reference.md"))
    missing = {t for t in TOOL_NAMES if f"`{t}" not in text}
    assert not missing, missing


def test_tool_names_match_the_server():
    pytest.importorskip("fastmcp")
    from apsim_mcp.server import build_server

    tools = asyncio.run(build_server().list_tools())
    assert {t.name for t in tools} == TOOL_NAMES


def test_prompts_use_the_soil_and_analysis_tools():
    """The SoilGrids point bug is fixed, so prompts use local soils and say which soil ran."""
    n = prompts.nitrogen_rate_trial("Wheat", "-27", "151", "1990", "2020")
    assert "`find_soils(" in n and 'source="apsoil"' in n and "`n_response(" in n
    assert "Iowa" not in n
    pts = prompts.yield_at_locations("Wheat", "A -27 151")
    assert "with_soil=true)" in pts and "soil_error" in pts and "Iowa" not in pts


def test_skill_uses_real_wheat_manager_names():
    text = "".join((SKILL_DIR / f).read_text(encoding="utf-8") for f in ("SKILL.md", "reference.md"))
    assert "[Fertilise at sowing].Script.Amount" in text
    assert "Sow using a variable rule" in text
    assert "SowingFertiliser" not in text and "SowingRule1" not in text


@pytest.mark.parametrize("text", ["Plot 1 rep 2 -27.18 151.26", "Farm 12, paddock 4, -27.18, 151.26"])
def test_numbers_in_a_label_are_not_another_site(text):
    assert [(p["lat"], p["lon"]) for p in prompts._parse_locations(text)] == [(-27.18, 151.26)]
