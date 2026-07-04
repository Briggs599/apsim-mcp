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
from apsim_mcp import apsim_tools, crops, data_sources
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
    # _apply_overrides now returns (applied, skipped) note lists.
    monkeypatch.setattr(apsim_tools, "_apply_overrides", lambda *a, **k: ([], []))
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


def test_run_scenario_surfaces_assumptions_on_engine_failure(wired):
    """BUG FIX: an engine exception must NOT drop the already-resolved assumptions
    (soil/climate/defaults) - they help the user understand what was attempted."""
    def boom(_model):
        raise RuntimeError("engine crashed mid-run")

    wired.setattr(apsim_tools, "_run", boom)
    r = run_scenario("sorghum")
    assert r.ok is False
    assert r.distribution is None  # still no fabricated yield
    assert r.assumptions is not None  # baseline assumptions surfaced, not dropped
    assert r.assumptions.climate_source and r.assumptions.cultivar


def test_extract_yield_values_raises_on_missing_column():
    """BUG FIX: a populated result set lacking the yield column is a real error
    (report changed), NOT an empty run - it must raise, not silently return []."""
    class _PopulatedNoYieldCol:
        columns = ["Clock.Today", "SomethingElse"]
        def __len__(self):
            return 5

    with pytest.raises(ValueError, match="not found"):
        apsim_tools._extract_yield_values(_PopulatedNoYieldCol(), "sorghum")


def test_extract_yield_values_empty_df_returns_empty():
    """An engine result with zero rows is a genuine empty run -> [] (fail-closed),
    distinct from the missing-column error above."""
    class _EmptyCol:
        def tolist(self):
            return []

    class _EmptyDF:
        columns = ["Clock.Today", "Sorghum.Grain.Wt"]
        def __len__(self):
            return 0
        def __getitem__(self, key):
            return _EmptyCol()

    assert apsim_tools._extract_yield_values(_EmptyDF(), "sorghum") == []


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
    # Fertiliser N is a concrete per-crop example value; initial mineral N is
    # honestly None until read back from the soil profile (a later increment).
    assert a.fertiliser_kg_n_ha is not None


def test_assumptions_flag_soil_proximity_chosen(wired):
    ctx = explain_assumptions("sorghum")
    assert "proximity-chosen" in ctx.assumptions.soil_proximity_note
    assert ctx.assumptions.soil_proximity_km == 8.4


# --- override mechanism (pure, fake model) ---------------------------------
class _FakeModel:
    """Records edit_model calls and serves canned manager parameters, so the
    override + read-back logic is testable without the engine. edit_model also
    mutates the stored params, mirroring the real engine, so read-back sees edits.
    """

    def __init__(self, params: dict):
        self._params = {k: dict(v) for k, v in params.items()}
        self.edits: list = []

    def edit_model(self, model_type, model_name, **kwargs):
        self.edits.append((model_name, kwargs))
        self._params.setdefault(model_name, {}).update(
            {k: str(v) for k, v in kwargs.items()}
        )

    def inspect_model_parameters(self, model_type, model_name):
        return {"Parameters": dict(self._params.get(model_name, {}))}


def test_apply_overrides_fertiliser_edits_manager():
    fm = _FakeModel({"Fertilise at sowing": {"Amount": "160", "FertiliserType": "UreaN"}})
    applied, skipped = apsim_tools._apply_overrides(fm, "sorghum", {"fertiliser_kg_n_ha": 90})
    assert ("Fertilise at sowing", {"Amount": 90.0}) in fm.edits
    assert any("fertiliser" in a.lower() for a in applied)
    assert skipped == []


def test_apply_overrides_chickpea_fertiliser_skipped_legume():
    fm = _FakeModel({"Sowing": {"CultivarName": "Amethyst"}})
    applied, skipped = apsim_tools._apply_overrides(fm, "chickpea", {"fertiliser_kg_n_ha": 50})
    assert applied == []
    assert fm.edits == []  # nothing edited on a legume
    assert any("legume" in s.lower() for s in skipped)


def test_apply_overrides_flags_unwired_options():
    fm = _FakeModel({"SowingRule": {"CultivarName": "Buster"}})
    _, skipped = apsim_tools._apply_overrides(fm, "sorghum", {"initial_nitrogen_kg_ha": 40})
    assert any("initial mineral N" in s for s in skipped)


def test_read_management_reads_actual_values():
    fm = _FakeModel({
        "SowingRule": {"CultivarName": "Buster", "StartDate": "1-nov", "EndDate": "10-jan"},
        "Fertilise at sowing": {"Amount": "160", "FertiliserType": "UreaN"},
    })
    mgmt = apsim_tools._read_management(fm, "sorghum")
    assert mgmt["cultivar"] == "Buster"
    assert mgmt["sowing_window"] == "1-nov to 10-jan"
    assert mgmt["fertiliser_kg_n_ha"] == 160.0
    assert mgmt["fertiliser_type"] == "UreaN"


def test_read_management_chickpea_zero_nitrogen():
    fm = _FakeModel({"Sowing": {"CultivarName": "Amethyst", "SowDate": "25-Apr"}})
    mgmt = apsim_tools._read_management(fm, "chickpea")
    assert mgmt["cultivar"] == "Amethyst"
    assert mgmt["sowing_window"] == "25-Apr"
    assert mgmt["fertiliser_kg_n_ha"] == 0.0  # legume, no N manager


def test_run_scenario_applies_override_and_assumptions_match_reality(monkeypatch):
    """End-to-end (fake engine): a fertiliser override is edited into the model,
    and the reported assumptions are READ BACK, so they equal what ran."""
    soil = data_sources.SoilResolution("S", "src", 1.0, "note", None)
    climate = data_sources.ClimateResolution("c", "1990-2020", "m", "note")
    monkeypatch.setattr(data_sources, "resolve_soil", lambda *a, **k: soil)
    monkeypatch.setattr(data_sources, "resolve_climate", lambda *a, **k: climate)
    fake = _FakeModel({
        "SowingRule": {"CultivarName": "Buster", "StartDate": "1-nov", "EndDate": "10-jan"},
        "Fertilise at sowing": {"Amount": "160", "FertiliserType": "UreaN"},
    })
    monkeypatch.setattr(apsim_tools, "_build_model", lambda *a, **k: fake)
    monkeypatch.setattr(apsim_tools, "_run", lambda m: [3.0, 4.0, 5.0])
    r = run_scenario("sorghum", options={"fertiliser_kg_n_ha": 90})
    assert r.ok is True
    assert ("Fertilise at sowing", {"Amount": 90.0}) in fake.edits  # applied
    assert r.assumptions.fertiliser_kg_n_ha == 90.0  # read back == reality
    assert r.assumptions.cultivar == "Buster"
    assert any("90" in n for n in r.notes)  # applied override surfaced


def _wire_fake(monkeypatch, params, yields):
    soil = data_sources.SoilResolution("S", "src", 1.0, "note", None)
    climate = data_sources.ClimateResolution("SILO", "1980-2024", "m", "note")
    monkeypatch.setattr(data_sources, "resolve_soil", lambda *a, **k: soil)
    monkeypatch.setattr(data_sources, "resolve_climate", lambda *a, **k: climate)
    fake = _FakeModel(params)
    monkeypatch.setattr(apsim_tools, "_build_model", lambda *a, **k: fake)
    monkeypatch.setattr(apsim_tools, "_run", lambda m: yields)
    return fake


def test_run_scenario_calibration_default_n_and_commercial(monkeypatch):
    """CALIBRATION: with no fertiliser option, the realistic default N (100 for
    sorghum, not the example's 160) is applied, and a commercial estimate is derived."""
    fake = _wire_fake(monkeypatch, {"Fertilise at sowing": {"Amount": "160"}}, [8.0] * 10)
    r = run_scenario("sorghum")  # no options -> realistic default N injected
    assert ("Fertilise at sowing", {"Amount": 100.0}) in fake.edits  # 100, not 160
    assert r.assumptions.fertiliser_kg_n_ha == 100.0
    assert r.commercial_estimate["factor"] == 0.7
    assert r.commercial_estimate["p50"] == round(r.distribution.p50 * 0.7, 3)
    assert any("commercial" in n.lower() for n in r.notes)


def test_run_scenario_commercial_factor_configurable(monkeypatch):
    _wire_fake(monkeypatch, {}, [5.0] * 10)
    r = run_scenario("sorghum", options={"commercial_factor": 0.5})
    assert r.commercial_estimate["factor"] == 0.5
    assert r.commercial_estimate["p50"] == round(r.distribution.p50 * 0.5, 3)  # 2.5


def test_run_scenario_chickpea_no_default_n(monkeypatch):
    """Chickpea is a legume — no default N is injected (no fertiliser manager)."""
    fake = _wire_fake(monkeypatch, {"Sowing": {"CultivarName": "Amethyst"}}, [2.5] * 10)
    r = run_scenario("chickpea")
    assert fake.edits == []  # nothing fertilised
    assert r.assumptions.fertiliser_kg_n_ha == 0.0


def test_run_scenario_global_point_localizes_soil_and_flags(monkeypatch):
    """A lat/lon (off the Darling Downs) attaches a SoilGrids soil and flags that
    management + calibration are NOT localized to that region."""
    _wire_fake(monkeypatch, {}, [3.0] * 10)
    calls = []
    monkeypatch.setattr(
        apsim_tools, "_localize_soil",
        lambda m, la, lo: calls.append((la, lo)) or "soil localized to SoilGrids (ISRIC)",
    )
    r = run_scenario("wheat", lat=42.06, lon=-93.88)  # Iowa
    assert r.ok is True
    assert calls == [(42.06, -93.88)]  # SoilGrids attached for the non-DD point
    assert any("NOT localized" in n for n in r.notes)
    assert any("SoilGrids" in n for n in r.notes)


# --- reliability layer (#1) + growth outputs (#3) ---------------------------
def _mk_assumptions(**over):
    from apsim_mcp.models import Assumptions
    base = dict(soil_series="S", soil_source="SoilGrids/ISRIC global soil model",
                soil_proximity_km=None, soil_proximity_note="", climate_source="NASA POWER",
                climate_years="1984-2024", initial_soil_water="x",
                initial_nitrogen_kg_ha=None, cultivar="Hartog",
                sowing_window="1-nov to 10-jan", fertiliser_kg_n_ha=80.0)
    base.update(over)
    return Assumptions(**base)


def _rel(**over):
    from apsim_mcp.data_sources import ClimateResolution
    kw = dict(curated=False,
              climate=ClimateResolution("NASA POWER", "1984-2024", "m", "n", kind="nasa"),
              soil_localized=True, distribution=summarize_distribution([3.0] * 36),
              results=None, sow_source="hemisphere_guess",
              assumptions=_mk_assumptions(), commercial_factor=0.7)
    kw.update(over)
    return apsim_tools._assess_reliability(**kw)


def test_reliability_curated_is_high_with_steer_hints():
    from apsim_mcp.data_sources import ClimateResolution
    rel = _rel(curated=True,
               climate=ClimateResolution("SILO", "1980-2024", "m", "n", kind="silo"),
               soil_localized=False, distribution=summarize_distribution([2.0] * 40),
               sow_source="example_default",
               assumptions=_mk_assumptions(climate_source="SILO"))
    assert rel.level == "high" and rel.distribution_kind == "clean_series"
    assert {a["factor"] for a in rel.assumptions} >= {"climate", "soil", "sowing_window",
                                                      "cultivar", "commercial_factor"}
    assert all("steer" in a and "confidence" in a for a in rel.assumptions)


def test_reliability_global_medium_flags_sowing_as_low_confidence():
    """The thin-connector move: a hemisphere-guessed sowing window is surfaced as LOW
    confidence with a steer hint telling the agent to ask the grower."""
    rel = _rel()  # global, nasa, localized soil, hemisphere guess -> medium
    assert rel.level == "medium"
    sow = next(a for a in rel.assumptions if a["factor"] == "sowing_window")
    assert sow["confidence"] == "low" and "plant" in sow["steer"].lower()
    cul = next(a for a in rel.assumptions if a["factor"] == "cultivar")
    assert cul["confidence"] == "low"  # DD-derived, not localized


def test_reliability_soil_fetch_failure_is_low():
    assert _rel(soil_localized=False).level == "low"


def test_reliability_low_establishment_is_low():
    rel = _rel(distribution=summarize_distribution([3.0] * 5))  # 5/41 ~ 12%
    assert rel.level == "low" and rel.established_years == 5


def test_extract_growth_computes_biomass_and_harvest_index():
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"Sorghum.Grain.Wt": [600.0, 800.0],
                       "Sorghum.AboveGround.Wt": [1500.0, 2000.0]})
    g = apsim_tools._extract_growth(df, "sorghum")
    assert g["biomass_p50_t_ha"] == 17.5  # median of 15.0, 20.0 t/ha
    assert g["harvest_index"] == 0.4  # 600/1500 = 800/2000 = 0.4


def test_extract_growth_failsafe_on_missing_columns():
    assert apsim_tools._extract_growth([1.0, 2.0], "sorghum") == {}  # list -> no columns


def test_run_scenario_result_carries_reliability_and_growth(monkeypatch):
    _wire_fake(monkeypatch, {}, [3.0] * 10)
    r = run_scenario("wheat")
    assert r.reliability is not None and r.reliability.level in ("high", "medium", "low")
    assert isinstance(r.growth, dict)  # {} here (fake list results have no columns)
    assert r.to_dict()["reliability"]["assumptions"]  # serializes for the MCP surface


# --- panel fixes: scope keywords, crop-aware caution, soil label, explain ----
def test_scope_refuses_fungicide_pesticide_insecticide():
    """The documented safety example ('spray fungicide') and chemical-control words must
    refuse, not return 'unclear' (panel: the hand_validation example didn't reproduce)."""
    for q in ["Should I spray fungicide on my chickpea?",
              "What pesticide should I use for pod borer?",
              "which insecticide for my sorghum midge?"]:
        assert check_answerability(q).verdict == "out_of_model", q


def test_establishment_caution_is_crop_aware():
    """A southern-hemisphere SUMMER crop must NOT get the wheat winter-kill/spring text
    (panel P1: sorghum wrongly got 'cold-winter regions grow SPRING-sown cereals')."""
    from apsim_mcp.data_sources import ClimateResolution
    climate = ClimateResolution("NASA POWER", "1984-2024", "m", "n", kind="nasa")
    dist = summarize_distribution([0.03, 0.04, 0.05])  # 3/41 -> severe band
    wheat = " ".join(apsim_tools._year_coverage_notes(None, dist, climate, "wheat"))
    sorg = " ".join(apsim_tools._year_coverage_notes(None, dist, climate, "sorghum"))
    assert "SPRING" in wheat  # wheat keeps the winter-kill hint
    assert "SPRING" not in sorg and "winter-kill" not in sorg  # summer crop does not
    assert "only 3 of" in sorg  # but still flags the establishment failure


def test_establishment_moderate_band_warns_survivorship():
    """The 50-70% band (panel P2's gap) now warns that P10 covers only survivor years."""
    from apsim_mcp.data_sources import ClimateResolution
    climate = ClimateResolution("NASA POWER", "1984-2024", "m", "n", kind="nasa")  # 41 yr
    notes = " ".join(apsim_tools._year_coverage_notes(
        None, summarize_distribution([2.0] * 22), climate, "wheat"))  # 22/41 ~ 54%
    assert "22 of ~41" in notes and "understate" in notes.lower()


def test_soil_label_localized_ignores_stale_node_name():
    """A localized (SoilGrids) run must NOT report the example's stale node name (panel
    P1: 'HRS' shown 2,500 km away); it labels by true provenance."""
    class M:
        def inspect_model(self, mt, fullpath=True):
            return ["HRS"]  # stale example node name, not renamed by get_soil_from_web

        def inspect_model_parameters(self, mt, name):
            return {"Parameters": {"DUL": [0.4], "LL15": [0.2], "Thickness": [300]}}

    sr = apsim_tools._soil_resolution_from_model(M(), localized=True)
    assert "HRS" not in sr.series and "SoilGrids" in sr.series


def test_soil_label_generic_name_gets_descriptive_label():
    """The bare generic 'Soil' node (panel P4: wheat example) gets a descriptive label."""
    class M:
        def inspect_model(self, mt, fullpath=True):
            return ["Soil"]

        def inspect_model_parameters(self, mt, name):
            return {"Parameters": {"DUL": [0.4], "LL15": [0.2], "Thickness": [300]}}

    sr = apsim_tools._soil_resolution_from_model(M(), localized=False)
    assert sr.series.strip().lower() != "soil" and "example profile" in sr.series.lower()


def _fake_nasa(*a, **k):
    return data_sources.ClimateResolution("NASA POWER (global, daily)", "1984-2024", "", "n",
                                          kind="nasa")


def test_explain_assumptions_flags_non_dd_location_without_latlon(monkeypatch):
    """panel P4: 'what would Iowa assume?' must NOT silently return Darling Downs data."""
    monkeypatch.setattr(data_sources, "resolve_climate", _fake_nasa)
    r = explain_assumptions("wheat", location="Iowa")
    assert any("iowa" in n.lower() and "not" in n.lower() for n in r.notes)


def test_explain_assumptions_with_latlon_notes_global_sources(monkeypatch):
    monkeypatch.setattr(data_sources, "resolve_climate", _fake_nasa)
    r = explain_assumptions("wheat", location="Iowa", lat=42.06, lon=-93.88)
    j = " ".join(r.notes)
    assert "NASA POWER" in j and "SoilGrids" in j and "localized" in j.lower()


# --- readiness: input validation, humane errors, establishment honesty -----
def test_run_scenario_rejects_out_of_range_latlon():
    r = run_scenario("wheat", lat=999.0, lon=0.0)
    assert r.ok is False and "latitude" in (r.error or "").lower()
    assert r.distribution is None  # nothing fabricated


def test_run_scenario_rejects_half_specified_latlon():
    """lat without lon (or vice versa) is rejected, not silently sent to a NaN fetch."""
    r = run_scenario("wheat", lat=33.6)  # lon missing
    assert r.ok is False and "both" in (r.error or "").lower()


def test_compare_scenarios_rejects_invalid_latlon():
    r = apsim_tools.compare_scenarios("wheat", [{"options": {}}], lat=10.0, lon=999.0)
    assert r.ok is False and "longitude" in (r.error or "").lower()


def test_humanize_engine_error_soilgrids_inconsistency():
    raw = ("SimulationException: Please check your soil physical node. The rock content, "
           "bulk density and/or saturated water content are inconsistent")
    msg = apsim_tools._humanize_engine_error(raw)
    assert "SoilGrids" in msg and "nearby" in msg  # actionable, not the raw .NET dump
    assert "SimulationException" not in msg


def test_humanize_engine_error_passthrough():
    assert "boom" in apsim_tools._humanize_engine_error("RuntimeError: boom")


def test_available_climate_years_parses_span():
    from apsim_mcp.data_sources import ClimateResolution
    c = ClimateResolution("NASA POWER", "1984-2024", "m", "n", kind="nasa")
    assert apsim_tools._available_climate_years(c) == 41
    assert apsim_tools._available_climate_years(None) is None


def test_low_establishment_caution_fires_and_is_actionable():
    """A crop that harvests in far fewer years than available (e.g. wrong-season sowing at
    a high latitude) is flagged with an actionable caution, not left as a silent near-zero."""
    from apsim_mcp.data_sources import ClimateResolution
    dist = summarize_distribution([0.03, 0.04, 0.05])  # n_years = 3
    climate = ClimateResolution("NASA POWER", "1984-2024", "m", "n", kind="nasa")  # 41 yr
    notes = apsim_tools._year_coverage_notes(None, dist, climate)
    joined = " ".join(notes)
    assert "only 3 of" in joined and "SOWING WINDOW" in joined


def test_low_establishment_caution_silent_when_coverage_good():
    from apsim_mcp.data_sources import ClimateResolution
    dist = summarize_distribution([2.0] * 38)  # 38 of ~41 -> healthy establishment
    climate = ClimateResolution("NASA POWER", "1984-2024", "m", "n", kind="nasa")
    assert not any("failed to establish" in n for n in
                   apsim_tools._year_coverage_notes(None, dist, climate))


def test_run_scenario_darling_downs_keeps_example_soil(monkeypatch):
    """No lat/lon -> the curated Darling Downs profile: no SoilGrids swap."""
    _wire_fake(monkeypatch, {}, [3.0] * 10)
    calls = []
    monkeypatch.setattr(apsim_tools, "_localize_soil", lambda *a: calls.append(1) or "x")
    run_scenario("wheat")  # curated default
    assert calls == []  # keeps the example's curated Vertosol


# --- hemisphere-aware sowing (GLOBAL BY DESIGN) ----------------------------
def _wire_wheat_sowing(monkeypatch):
    """Fake wheat model carrying the SH example window + N manager, soil stubbed."""
    fake = _wire_fake(
        monkeypatch,
        {"Sow using a variable rule": {"StartDate": "1-may", "EndDate": "10-jul"},
         "Fertilise at sowing": {"Amount": "160"}},
        [3.0] * 10,
    )
    monkeypatch.setattr(apsim_tools, "_localize_soil", lambda *a: "soil localized")
    return fake


def test_run_scenario_northern_point_auto_shifts_sowing(monkeypatch):
    """A northern-hemisphere point auto-injects a hemisphere-shifted sowing window
    (DD wheat May-Jul -> Nov-Jan) so the crop sows in the right season by default."""
    fake = _wire_wheat_sowing(monkeypatch)
    r = run_scenario("wheat", lat=33.6, lon=-7.6)  # Casablanca, Morocco
    assert ("Sow using a variable rule",
            {"StartDate": "1-nov", "EndDate": "10-jan"}) in fake.edits
    assert any("AUTO-ADJUSTED for the northern hemisphere" in n for n in r.notes)


def test_run_scenario_southern_point_keeps_sh_sowing(monkeypatch):
    """A southern-hemisphere point keeps the (unshifted) southern window."""
    fake = _wire_wheat_sowing(monkeypatch)
    r = run_scenario("wheat", lat=-33.4, lon=-60.5)  # Argentine Pampas
    assert ("Sow using a variable rule",
            {"StartDate": "1-may", "EndDate": "10-jul"}) in fake.edits
    assert any("southern hemisphere" in n for n in r.notes)


def test_run_scenario_user_sowing_window_not_auto_shifted(monkeypatch):
    """A user-supplied sowing window is respected, not overwritten by the hemisphere
    default, even at a northern point."""
    fake = _wire_wheat_sowing(monkeypatch)
    r = run_scenario("wheat", lat=33.6, lon=-7.6,
                     options={"sowing_window": "15-dec to 15-jan"})
    assert ("Sow using a variable rule",
            {"StartDate": "15-dec", "EndDate": "15-jan"}) in fake.edits
    assert any("supplied sowing window" in n for n in r.notes)


def test_sowing_window_for_shifts_north_by_six_months():
    # southern hemisphere (and the lat=None curated default): unshifted DD window
    assert crops.sowing_window_for("wheat", -27.5) == "1-may to 10-jul"
    assert crops.sowing_window_for("sorghum", None) == "1-nov to 10-jan"
    # northern hemisphere: +6 months so the season matches
    assert crops.sowing_window_for("wheat", 33.6) == "1-nov to 10-jan"
    assert crops.sowing_window_for("sorghum", 42.0) == "1-may to 10-jul"
    # single-date crop shifts too; unknown crop -> None
    assert crops.sowing_window_for("chickpea", -27.5) == "25-apr"
    assert crops.sowing_window_for("chickpea", 33.6) == "25-oct"
    assert crops.sowing_window_for("barley", 10.0) is None


def test_shift_date_wraps_and_degrades():
    assert crops._shift_date("1-nov", 6) == "1-may"   # wraps past december
    assert crops._shift_date("10-jul", 6) == "10-jan"
    assert crops._shift_date("25-apr", 0) == "25-apr"  # no shift
    assert crops._shift_date("springtime", 6) == "springtime"  # unparseable -> unchanged


# --- sowing-date override + initial-water read-back (pure) -----------------
def test_apply_overrides_sowing_window_edits_manager():
    fm = _FakeModel({"SowingRule": {"CultivarName": "Buster",
                                    "StartDate": "1-nov", "EndDate": "10-jan"}})
    applied, skipped = apsim_tools._apply_overrides(
        fm, "sorghum", {"sowing_window": "1-sep to 30-sep"})
    assert ("SowingRule", {"StartDate": "1-sep", "EndDate": "30-sep"}) in fm.edits
    assert any("sowing window" in a.lower() for a in applied)
    assert skipped == []


def test_apply_overrides_sowing_single_date_for_chickpea():
    fm = _FakeModel({"Sowing": {"CultivarName": "Amethyst", "SowDate": "25-Apr"}})
    applied, skipped = apsim_tools._apply_overrides(
        fm, "chickpea", {"sowing_window": "20-may"})
    assert ("Sowing", {"SowDate": "20-may"}) in fm.edits
    assert any("20-may" in a for a in applied)


def test_apply_overrides_rejects_nondate_sowing_window():
    fm = _FakeModel({"SowingRule": {"StartDate": "1-nov", "EndDate": "10-jan"}})
    _, skipped = apsim_tools._apply_overrides(
        fm, "sorghum", {"sowing_window": "springtime"})
    assert fm.edits == []  # nothing edited on an unparseable window
    assert any("not applied" in s for s in skipped)


def test_apply_overrides_initial_water_flagged_not_applied():
    fm = _FakeModel({"SowingRule": {"StartDate": "1-nov"}})
    _, skipped = apsim_tools._apply_overrides(
        fm, "sorghum", {"initial_soil_water": 0.8})
    assert any("season 1" in s and "washes out" in s for s in skipped)


def test_read_initial_water_reports_percent_and_mm():
    fm = _FakeModel({"Water": {"FractionFull": 0.068, "InitialPAWmm": 11.9}})
    s = apsim_tools._read_initial_water(fm)
    assert s is not None
    assert "7%" in s and "12 mm" in s  # rounded % of PAWC and mm


# --- localization (pure: climate fallback, met swap no-op, soil read-back) --
def test_resolve_climate_nasa_default_without_silo(monkeypatch):
    """No SILO email -> real NASA POWER climate (global, no key), not a fabrication."""
    monkeypatch.delenv("SILO_USERNAME", raising=False)
    monkeypatch.delenv("SILO_EMAIL", raising=False)
    c = data_sources.resolve_climate()  # Darling Downs default point
    assert c.kind == "nasa" and "nasa" in c.source.lower()
    assert c.lat is not None and c.lon is not None


def test_resolve_climate_routes_by_location(monkeypatch):
    """Australia detection routes SILO vs NASA; a non-AU point is always NASA."""
    assert data_sources.in_australia(-27.56, 151.95) is True   # Darling Downs
    assert data_sources.in_australia(42.06, -93.88) is False    # Iowa, USA
    monkeypatch.setenv("SILO_USERNAME", "x@y.com")
    c = data_sources.resolve_climate(42.06, -93.88)  # not AU -> NASA (no network)
    assert c.kind == "nasa" and c.start_year is not None


def test_localize_is_noop_when_met_missing():
    climate = data_sources.ClimateResolution(
        source="x", years="1980-2024", met_path=r"/no/such/file.met", note=""
    )

    class Boom:  # must not be touched when there's no real .met
        def replace_met_file(self, *a, **k):
            raise AssertionError("_localize must not edit the model without a .met")

    assert apsim_tools._localize(Boom(), climate) == []


def test_soil_resolution_read_from_model():
    class FakeSoilModel:
        def inspect_model(self, mt, fullpath=True):
            return ["Black Vertosol-Mywybilla (Bongeen No001)"]

        def inspect_model_parameters(self, mt, name):
            # PAWC = sum((DUL-LL15)*Thickness) = (0.45-0.25)*300 * 2 layers = 120 mm
            return {"Parameters": {
                "DUL": [0.45, 0.45], "LL15": [0.25, 0.25], "Thickness": [300, 300]
            }}

    sr = apsim_tools._soil_resolution_from_model(FakeSoilModel())
    assert sr is not None
    assert "Bongeen" in sr.series
    assert "PAWC ~120 mm" in sr.series  # computed from the profile, not fabricated


class _FakeSoilGridsModel:
    def inspect_model(self, mt, fullpath=True):
        return ["SoilGrids-derived profile"]

    def inspect_model_parameters(self, mt, name):
        return {"Parameters": {"DUL": [0.35], "LL15": [0.15], "Thickness": [300]}}


def test_soil_resolution_localized_marks_soilgrids_not_vertosol():
    """A global run (localized=True) labels the soil SoilGrids, never an Australian
    Vertosol - so the reported source is honest for a point off the Darling Downs."""
    sr = apsim_tools._soil_resolution_from_model(_FakeSoilGridsModel(), localized=True)
    assert sr is not None
    assert "SoilGrids" in sr.source
    assert "Australian Vertosol" not in sr.source and "Australian Vertosol" not in sr.note


def test_localization_note_global_nasa_is_honest():
    """Off the Darling Downs the localization note must reflect the REAL sources (NASA
    climate + SoilGrids soil), not falsely claim example/Australian data."""
    climate = data_sources.ClimateResolution("NASA POWER", "1990-2020", "m", "n", kind="nasa")
    note = apsim_tools._localization_note(climate, curated=False, soil_localized=True)
    assert "NASA POWER" in note and "SoilGrids" in note
    assert "Australian Vertosol" not in note
    assert "example's own" not in note  # climate WAS localized


def test_localization_note_curated_dd_still_vertosol():
    climate = data_sources.ClimateResolution("SILO", "1980-2024", "m", "n", kind="silo")
    note = apsim_tools._localization_note(climate, curated=True, soil_localized=False)
    assert "SILO" in note and "Vertosol" in note


# --- defensive-path coverage (localization / read-back error handling) -----
def test_read_initial_water_none_on_exception():
    class Boom:
        def inspect_model_parameters(self, *a, **k):
            raise RuntimeError("engine unavailable")

    assert apsim_tools._read_initial_water(Boom()) is None


def test_localize_notes_caution_when_clock_align_fails(tmp_path):
    met = tmp_path / "x.met"
    met.write_text("[weather.met.weather]\n", encoding="utf-8")
    climate = data_sources.ClimateResolution(
        source="SILO", years="1980-2024", met_path=str(met), note="", kind="silo"
    )

    class ClockFails:
        def replace_met_file(self, weather_file=None, **k):
            pass  # met attaches fine

        def inspect_model(self, *a, **k):
            raise RuntimeError("no clock node")  # clock alignment fails

    notes = apsim_tools._localize(ClockFails(), climate)
    assert any("CAUTION" in n and "Clock" in n for n in notes)  # surfaced, not swallowed


# --- frost-risk advisory (climate stat, non-APSIM) + scope pointers --------
def test_frost_window_for_crop():
    from apsim_mcp import frost
    assert frost.window_for("sorghum") is None  # summer crop, frost N/A
    assert frost.window_for("wheat") == (9, 10)


def test_frost_compute_from_met(tmp_path):
    from apsim_mcp import frost
    met = tmp_path / "t.met"
    met.write_text(
        "[weather.met.weather]\ntav = 17\namp = 12\n"
        "year day radn maxt mint rain evap vp code\n"
        "1990 250 20 18 1.5 0 5 15 222222\n"  # ~7-Sep, frost (mint <= 2)
        "1990 251 20 19 5.0 0 5 15 222222\n"
        "1991 250 20 18 3.0 0 5 15 222222\n",  # ~7-Sep, no frost
        encoding="utf-8",
    )
    r = frost.compute_frost_risk(str(met), (9, 10))
    assert r["n_years"] == 2
    assert r["p_frost_year"] == 0.5  # 1 of 2 years had an in-window frost


def test_assess_frost_risk_summer_crop_not_applicable():
    r = apsim_tools.assess_frost_risk("sorghum")
    assert r.ok is True and r.applicable is False
    assert any("summer crop" in n.lower() for n in r.notes)
    assert any("not an apsim" in n.lower() for n in r.notes)  # disclaimer present


def test_assess_frost_risk_unsupported_crop():
    r = apsim_tools.assess_frost_risk("barley")
    assert r.ok is False and "Unsupported" in (r.error or "")


def test_assess_frost_risk_not_available_off_darling_downs():
    r = apsim_tools.assess_frost_risk("wheat", lat=42.06, lon=-93.88)  # Iowa
    assert r.ok is True and r.applicable is False
    assert any("curated only for the Darling Downs" in n for n in r.notes)


def test_scope_refusal_points_to_specialist():
    r = check_answerability("Should I spray for helicoverpa in my sorghum?")
    assert r.verdict == "out_of_model"
    assert "Beatsheet" in r.guidance or "scouting" in r.guidance


# --- setup ergonomics: auto-detect bin, .env loading, doctor ---------------
def test_engine_newest_and_env_wins(monkeypatch):
    from apsim_mcp import engine
    assert engine._newest(["a/APSIM2025", "a/APSIM2026", "a/APSIM2024"]) == "a/APSIM2026"
    assert engine._newest([]) is None
    monkeypatch.setenv("APSIM_BIN_PATH", "/custom/apsim/bin")
    assert engine.find_apsim_bin() == "/custom/apsim/bin"  # env beats auto-detect


def test_load_dotenv_sets_missing_only(tmp_path):
    from apsim_mcp.server import load_dotenv
    # Only unique test keys, so nothing leaks into other tests' env.
    env = tmp_path / ".env"
    env.write_text("# comment\nAPSIM_TEST_FOO=bar\n\nAPSIM_TEST_QUOTED='x y'\n", encoding="utf-8")
    os.environ.pop("APSIM_TEST_FOO", None)
    os.environ.pop("APSIM_TEST_QUOTED", None)
    os.environ["APSIM_TEST_FOO"] = "already"  # existing value must win (setdefault)
    try:
        load_dotenv(str(env))
        assert os.environ.get("APSIM_TEST_FOO") == "already"  # not overwritten
        assert os.environ.get("APSIM_TEST_QUOTED") == "x y"    # quotes stripped
    finally:
        os.environ.pop("APSIM_TEST_FOO", None)
        os.environ.pop("APSIM_TEST_QUOTED", None)


def test_doctor_check_returns_labelled_rows():
    from apsim_mcp import doctor
    rows = doctor.check()
    assert any("APSIM Next Gen bin" in label for label, _, _ in rows)
    assert any("SILO" in label for label, _, _ in rows)
    assert all(isinstance(ok, bool) and detail for _, ok, detail in rows)


# --- discovery (list_options) + compare_scenarios --------------------------
def test_list_options_sorghum_levers(monkeypatch):
    monkeypatch.setattr(apsim_tools, "_list_cultivars", lambda c: ["Buster", "MR43"])
    r = apsim_tools.list_options("sorghum")
    assert r.ok is True
    by_opt = {lv["option"]: lv for lv in r.levers}
    assert by_opt["fertiliser_kg_n_ha"]["applies"] is True
    assert by_opt["fertiliser_kg_n_ha"]["default"] == 160.0
    assert by_opt["cultivar"]["default"].startswith("Buster")
    assert r.cultivars == ["Buster", "MR43"]


def test_list_options_chickpea_legume_no_fert(monkeypatch):
    monkeypatch.setattr(apsim_tools, "_list_cultivars", lambda c: None)
    r = apsim_tools.list_options("chickpea")
    fert = next(lv for lv in r.levers if lv["option"] == "fertiliser_kg_n_ha")
    assert fert["applies"] is False and fert["default"] == 0.0
    assert any("unavailable" in n.lower() for n in r.notes)  # engine-off note


def test_list_options_unsupported():
    r = apsim_tools.list_options("barley")
    assert r.ok is False and "Unsupported" in (r.error or "")


def test_compare_scenarios_runs_each_variant(monkeypatch):
    from apsim_mcp.models import SimulationResult, YieldDistribution

    def fake_run(crop, location="Darling Downs, QLD", lat=None, lon=None,
                 sowing_window=None, options=None):
        n = float((options or {}).get("fertiliser_kg_n_ha", 0))
        d = YieldDistribution(p10=n / 100, p50=n / 50, p90=n / 40, unit="t/ha",
                              n_years=42, mean=n / 50, min=0.0, max=n / 40, decile_note="")
        return SimulationResult(ok=True, crop=crop, location=location, distribution=d,
                                assumptions=None, notes=[f"Overrides applied: N={n:g}"])

    monkeypatch.setattr(apsim_tools, "run_scenario", fake_run)
    r = apsim_tools.compare_scenarios("sorghum", [
        {"label": "N=0", "options": {"fertiliser_kg_n_ha": 0}},
        {"label": "N=100", "options": {"fertiliser_kg_n_ha": 100}},
    ])
    assert r.ok is True and len(r.scenarios) == 2
    assert r.scenarios[0]["label"] == "N=0" and r.scenarios[1]["potential_p50"] == 2.0
    assert "applied" in r.scenarios[1] and "commercial_p50" in r.scenarios[1]


def test_compare_scenarios_guards():
    empty = apsim_tools.compare_scenarios("sorghum", [])
    assert empty.ok is False and "non-empty" in (empty.error or "")
    toomany = apsim_tools.compare_scenarios("sorghum", [{"options": {}}] * 7)
    assert toomany.ok is False and "too many" in (toomany.error or "")


# --- 20: contract (thin surface) + secrets hygiene -------------------------
def test_contract_thin_surface_and_no_hardcoded_secrets():
    import apsim_mcp

    # Thin surface: exactly the seven intended tools, no engine internals leaked.
    assert set(apsim_mcp.__all__) == {
        "check_answerability", "list_capabilities",
        "explain_assumptions", "run_scenario",
        "assess_frost_risk",   # climate advisory, explicitly non-APSIM
        "list_options",        # discovery: valid levers + cultivars per crop
        "compare_scenarios",   # run several option-variants side-by-side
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


@pytest.mark.engine
def test_engine_fertiliser_override_moves_yield():
    """The fertiliser override must actually change the simulation: 0 kg N gives a
    much lower sorghum P50 than 160 kg N, and the applied rate is read back into
    the assumptions. This is the 'sims respond to inputs' guarantee (eval E16)."""
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine")
    cwd = os.getcwd()
    try:
        low = run_scenario("sorghum", options={"fertiliser_kg_n_ha": 0})
        high = run_scenario("sorghum", options={"fertiliser_kg_n_ha": 160})
    finally:
        os.chdir(cwd)
    assert low.ok and high.ok, (low.error, high.error)
    assert low.assumptions.fertiliser_kg_n_ha == 0.0  # read back == what ran
    assert high.assumptions.fertiliser_kg_n_ha == 160.0
    # Adding N lifts the median substantially (gap is ~7 t/ha in practice).
    assert high.distribution.p50 > low.distribution.p50 + 1.0


@pytest.mark.engine
def test_engine_sowing_window_override_applied():
    """A sowing-window override edits the sowing manager and is read back into the
    assumptions (so it equals what ran). Uses real climate if SILO is configured."""
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine")
    cwd = os.getcwd()
    try:
        r = run_scenario("sorghum", options={"sowing_window": "1-sep to 30-sep"})
    finally:
        os.chdir(cwd)
    assert r.ok is True, r.error
    assert "sep" in (r.assumptions.sowing_window or "").lower()  # applied + read back
    assert any("sowing window" in n.lower() for n in r.notes)


@pytest.mark.engine
@pytest.mark.parametrize("crop", ["wheat", "chickpea"])
def test_engine_golden_other_crops_real(crop):
    """Wheat + chickpea run end-to-end against the real engine (sorghum is covered
    by test_engine_golden_sorghum_real)."""
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine")
    cwd = os.getcwd()
    try:
        r = run_scenario(crop, "Darling Downs, QLD")
    finally:
        os.chdir(cwd)
    assert r.ok is True, r.error
    d = r.distribution
    assert d is not None and d.p10 <= d.p50 <= d.p90
    assert d.n_years >= 1 and d.unit == "t/ha"
    assert 0 < d.p50 < 30  # sane t/ha magnitude (plumbing check, not agronomy)
    assert r.assumptions is not None


@pytest.mark.engine
def test_engine_frost_risk_wheat_real():
    """Frost advisory against real SILO climate (needs SILO_USERNAME + a .met fetch;
    no APSIM engine required, but grouped as engine so it opts in explicitly)."""
    if not os.environ.get("SILO_USERNAME"):
        pytest.skip("set SILO_USERNAME (+ APSIM_MCP_WORKDIR) to fetch real climate")
    r = apsim_tools.assess_frost_risk("wheat")
    assert r.ok is True and r.applicable is True
    assert r.n_years and r.n_years > 10
    assert 0.0 <= r.p_frost_year <= 1.0
    assert any("not an apsim" in n.lower() for n in r.notes)  # disclaimer always present
