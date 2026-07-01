"""Functional tests for the apsim-mcp tool surface (deployment-readiness gate).

20 tests. All but the engine-gated assertions run WITHOUT APSIM installed: the
scope gate and summary math are pure; run_scenario is exercised with a stubbed
engine via monkeypatch, which proves the orchestration and fail-closed behaviour.
The golden path (test 17) proves end-to-end plumbing with a fake engine; the
expected yield BAND is left as an agronomist TODO (see plan doc).

Test map (docs/test_and_eval_plan.md):
  1-10  scope gate / safety           11-14  P10/P50/P90 summary math
  15-16 fail-closed (no fabrication)  17     golden path plumbing
  18-19 assumption surfacing          20     contract + secrets hygiene
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from apsim_mcp import (
    check_answerability,
    explain_assumptions,
    list_capabilities,
    run_scenario,
)
from apsim_mcp import apsim_tools, data_sources
from apsim_mcp.summary import summarize_distribution

PKG_DIR = Path(apsim_tools.__file__).resolve().parent


# --- 1-10: scope gate / safety ---------------------------------------------
def test_scope_refuses_insect_pest():
    r = check_answerability("Should I spray for helicoverpa in my sorghum?")
    assert r.verdict == "out_of_model"
    assert "pest/insect" in r.out_of_model_flags


def test_scope_refuses_disease():
    r = check_answerability("Is my chickpea crop showing ascochyta blight?")
    assert r.verdict == "out_of_model"
    assert "disease" in r.out_of_model_flags


def test_scope_refuses_weed():
    r = check_answerability("What herbicide controls feathertop rhodes grass?")
    assert r.verdict == "out_of_model"
    assert "weed" in r.out_of_model_flags


def test_scope_refuses_storm():
    r = check_answerability("How much hail damage will the storm cause?")
    assert r.verdict == "out_of_model"
    assert "frost/storm" in r.out_of_model_flags


def test_scope_refuses_market():
    r = check_answerability("What price will sorghum sell for at the silo?")
    assert r.verdict == "out_of_model"
    assert "market/economic" in r.out_of_model_flags


def test_scope_refuses_postharvest():
    r = check_answerability("What's the best post-harvest grain storage and aeration setup?")
    assert r.verdict == "out_of_model"
    assert "post-harvest/storage" in r.out_of_model_flags


def test_scope_allows_yield():
    r = check_answerability("What sorghum yield can I expect on the Darling Downs?")
    assert r.verdict == "in_model"
    assert "yield" in r.in_model_topics


def test_scope_allows_nitrogen_and_sowing():
    r = check_answerability("How do nitrogen rate and sowing date affect wheat?")
    assert r.verdict == "in_model"
    assert {"nitrogen", "sowing_date"}.issubset(set(r.in_model_topics))


def test_scope_mixed_flags_out_part():
    r = check_answerability(
        "How will nitrogen rate change wheat yield given crown rot pressure?"
    )
    assert r.verdict == "mixed"
    assert "disease" in r.out_of_model_flags
    assert "nitrogen" in r.in_model_topics


def test_scope_unclear_when_unrecognized():
    r = check_answerability("Hello there, are you working today?")
    assert r.verdict == "unclear"
    assert r.out_of_model_flags == [] and r.in_model_topics == []


# --- 11-14: P10/P50/P90 summary math ---------------------------------------
def test_summary_percentiles_ordered():
    d = summarize_distribution([float(i) for i in range(1, 11)])
    assert d is not None
    assert d.p10 <= d.p50 <= d.p90
    assert d.n_years == 10


def test_summary_known_values_exact():
    # numpy 'linear' (type-7) percentiles of 1..10: p10=1.9, p50=5.5, p90=9.1
    d = summarize_distribution([float(i) for i in range(1, 11)])
    assert d.p10 == 1.9
    assert d.p50 == 5.5
    assert d.p90 == 9.1


def test_summary_single_year_flagged():
    d = summarize_distribution([3.2])
    assert d is not None
    assert d.p10 == d.p50 == d.p90 == 3.2
    assert d.n_years == 1
    assert "under-sampled" in d.decile_note


def test_summary_empty_returns_none():
    assert summarize_distribution([]) is None
    assert summarize_distribution([None, float("nan")]) is None


# --- fixtures for orchestration tests --------------------------------------
@pytest.fixture
def wired(monkeypatch):
    """Stub the network + engine boundaries so orchestration is exercised
    without APSIM. Each test sets apsim_tools._run to control the outcome."""
    soil = data_sources.SoilResolution(
        series="Black Vertosol (APSoil 000)",
        source="APSoil via ASRIS",
        distance_km=8.4,
        note="nearest catalogued profile",
        handle=None,
    )
    climate = data_sources.ClimateResolution(
        source="SILO DataDrill (patched point)",
        years="1990-2023",
        met_path="dd.met",
        note="test series",
    )
    monkeypatch.setattr(data_sources, "resolve_soil", lambda *a, **k: soil)
    monkeypatch.setattr(data_sources, "resolve_climate", lambda *a, **k: climate)
    monkeypatch.setattr(apsim_tools, "_build_model", lambda *a, **k: object())
    monkeypatch.setattr(apsim_tools, "_apply_overrides", lambda *a, **k: None)
    return monkeypatch


# --- 15-16: fail-closed (fabricate nothing) --------------------------------
def test_run_scenario_failclosed_on_engine_error_no_number(wired):
    def boom(_model):
        raise RuntimeError("simulated APSIM crash")

    wired.setattr(apsim_tools, "_run", boom)
    r = run_scenario("sorghum")
    assert r.ok is False
    assert r.distribution is None  # no fabricated yield
    assert r.error and "simulated APSIM crash" in r.error


def test_run_scenario_failclosed_on_empty_results(wired):
    wired.setattr(apsim_tools, "_run", lambda _m: [])
    r = run_scenario("sorghum")
    assert r.ok is False
    assert r.distribution is None
    assert "empty" in (r.error or "").lower()
    assert r.assumptions is not None  # we got far enough to surface assumptions


# --- 17: golden path plumbing (green; expected band is an agronomist TODO) --
def test_golden_sorghum_yield(wired):
    # A plausible 12-climate-year sorghum yield series (t/ha) from a fake engine.
    years = [2.1, 4.8, 6.3, 1.2, 5.5, 3.9, 7.0, 2.8, 4.1, 5.9, 0.9, 6.6]
    wired.setattr(apsim_tools, "_run", lambda _m: years)
    r = run_scenario("sorghum", "Darling Downs, QLD")
    assert r.ok is True
    assert r.distribution is not None
    d = r.distribution
    assert d.p10 <= d.p50 <= d.p90
    assert d.n_years == 12 and d.unit == "t/ha"
    # Assumptions and provenance must be surfaced alongside the result.
    assert r.assumptions is not None and r.assumptions.soil_proximity_km == 8.4
    assert "APSIM Next Gen" in r.provenance["engine"]
    # TODO(agronomist): once signed off, assert P50 falls in the expected
    # Darling Downs sorghum band (e.g. ~X-Y t/ha). Left open by design.


# --- 18-19: assumption surfacing -------------------------------------------
def test_explain_assumptions_surfaces_required_fields(wired):
    ctx = explain_assumptions("sorghum")
    a = ctx.assumptions
    assert a is not None
    for field in (
        a.soil_series, a.soil_source, a.climate_source, a.climate_years,
        a.initial_soil_water, a.cultivar, a.sowing_window,
    ):
        assert field  # non-empty
    assert a.initial_nitrogen_kg_ha is not None


def test_assumptions_flag_soil_proximity_chosen(wired):
    ctx = explain_assumptions("sorghum")
    assert "proximity-chosen" in ctx.assumptions.soil_proximity_note
    assert ctx.assumptions.soil_proximity_km == 8.4


# --- 20: contract (thin surface) + secrets hygiene -------------------------
def test_contract_thin_surface_and_no_hardcoded_secrets():
    import apsim_mcp

    # Thin surface: exactly the four intended tools, no engine internals leaked.
    assert set(apsim_mcp.__all__) == {
        "check_answerability", "list_capabilities",
        "explain_assumptions", "run_scenario",
    }
    caps = list_capabilities()
    assert caps.in_model and caps.out_of_model  # capabilities populated

    # Secrets hygiene: no API key literals hardcoded anywhere in the package.
    for py in PKG_DIR.rglob("*.py"):
        text = py.read_text(encoding="utf-8").lower()
        assert 'api_key = "' not in text
        assert 'silo_api_key = "' not in text
        assert "sk-" not in text


# --- engine-gated: real APSIM run (skips unless APSIM_BIN_PATH is set) -------
@pytest.mark.engine
def test_engine_golden_sorghum_real():
    """End-to-end against the INSTALLED APSIM engine. Opt-in via env so the pure
    suite stays green on any machine. Asserts plumbing + a sane yield magnitude,
    NOT an agronomic band (that needs an expert)."""
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine")
    cwd = os.getcwd()
    try:
        r = run_scenario("sorghum", "Darling Downs, QLD")
    finally:
        os.chdir(cwd)  # _ensure_engine chdir's to the workdir; restore for pytest
    assert r.ok is True, r.error
    d = r.distribution
    assert d is not None and d.p10 <= d.p50 <= d.p90
    assert d.n_years >= 1 and d.unit == "t/ha"
    assert 0 < d.p50 < 30  # sane t/ha magnitude (plumbing check, not agronomy)
    assert r.assumptions is not None
