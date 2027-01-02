"""Tests for the N response analysis (nresponse.py) and the n_response primitive.

Synthetic data has a known plateau, so the fits can be checked against the truth. The
real demo data (tests/data/dalby_wheat_n_factorial.csv) is a Wheat N factorial run at
Dalby, QLD on APSIM 2026.7: N levels arrive as strings and some seasons fail at high N.
No engine, pandas or numpy is needed except where marked.
"""

from __future__ import annotations

import csv
import itertools
from pathlib import Path

import pytest

from apsim_mcp import nresponse, primitives
from apsim_mcp.session import SessionRegistry

DEMO = Path(__file__).parent / "data" / "dalby_wheat_n_factorial.csv"
RATES = [0, 40, 80, 120, 160]


def lp_truth(x, plateau=5000.0, slope=20.0, join=100.0):
    return plateau - slope * max(join - x, 0.0)


def qp_truth(x, plateau=5000.0, k=0.1, join=120.0):
    return plateau - k * max(join - x, 0.0) ** 2


def _wobble(i: int) -> float:
    """Deterministic +-1 pattern, so tests don't depend on a random seed."""
    return [0.6, -1.0, 0.3, 0.9, -0.4, -0.7, 1.0, -0.2][i % 8]


def _seasons_frame(fn, years=range(2000, 2010), noise=0.0, rates=RATES, as_str=True):
    """One row per season x rate; N levels as strings like a factorial returns them."""
    out = {"N": [], "Yield": [], "Clock.Today": []}
    for i, (yr, r) in enumerate(itertools.product(years, rates)):
        season_shift = 300.0 * _wobble(yr)  # seasons differ in yield level
        out["N"].append(str(r) if as_str else r)
        out["Yield"].append(fn(r) + season_shift + noise * _wobble(i * 3 + 1))
        out["Clock.Today"].append(f"{yr}-11-17 00:00:00")
    return out


def _demo_frame():
    rows = list(csv.DictReader(DEMO.open()))
    return {k: [r[k] for r in rows] for k in rows[0]}


# --- curve fits against a known truth --------------------------------------
def test_linear_plateau_recovers_known_join():
    f = nresponse.fit_curve("linear_plateau", RATES, [lp_truth(x) for x in RATES])
    assert f.join == pytest.approx(100.0, abs=0.5)
    assert f.slope == pytest.approx(20.0, rel=1e-3)
    assert f.plateau == pytest.approx(5000.0, abs=1)
    assert f.reached and f.responds and f.r2 == pytest.approx(1.0)


def test_quadratic_plateau_recovers_known_join_and_eonr():
    f = nresponse.fit_curve("quadratic_plateau", RATES, [qp_truth(x) for x in RATES])
    assert f.join == pytest.approx(120.0, abs=0.5)
    assert f.slope == pytest.approx(0.1, rel=1e-3)
    # EONR: 120 - 1.40 / (2 * 0.1 * 0.35) = 100
    assert f.eonr(350.0, 1.40) == pytest.approx(100.0, abs=0.5)


def test_linear_plateau_eonr_is_join_when_slope_pays_else_lowest_rate():
    f = nresponse.fit_curve("linear_plateau", RATES, [lp_truth(x) for x in RATES])
    assert f.eonr(350.0, 1.40) == pytest.approx(100.0, abs=0.5)  # 20 kg x $0.35 > $1.40
    assert f.eonr(350.0, 10.0) == 0.0                            # 20 x 0.35 = $7 < $10


def test_eonr_falls_as_n_gets_dearer():
    f = nresponse.fit_curve("quadratic_plateau", RATES, [qp_truth(x) for x in RATES])
    assert f.eonr(350, 0.8) > f.eonr(350, 1.4) > f.eonr(350, 2.5) >= 0


def test_still_rising_at_top_rate_is_flagged():
    f = nresponse.fit_curve("linear_plateau", RATES, [1000 + 15 * x for x in RATES])
    assert f.responds and not f.reached and f.join == pytest.approx(160.0)


def test_flat_or_falling_yield_has_no_response():
    for ys in ([3000] * 5, [3000, 2800, 2600, 2400, 2200]):
        f = nresponse.fit_curve("quadratic_plateau", RATES, ys)
        assert not f.responds and f.agronomic_optimum() == 0 and f.eonr(350, 1.4) == 0


def test_one_point_below_the_plateau_puts_join_at_first_plateau_rate():
    # 0 -> 1000 then flat: any join in (0, 40] fits; take 40, not a rate just above zero.
    f = nresponse.fit_curve("linear_plateau", RATES, [1000, 2000, 2000, 2000, 2000])
    assert f.join == pytest.approx(40.0, abs=0.5) and f.responds


def test_fit_needs_three_rates():
    assert nresponse.fit_curve("linear_plateau", [0, 80, 0, 80], [1, 2, 1, 2]) is None


# --- full analysis on synthetic seasons --------------------------------------
def test_pooled_optimum_with_season_noise_is_near_truth():
    res = nresponse.analyse_frame(_seasons_frame(qp_truth, noise=60.0), grain_price=350, n_price=1.4)
    assert res.ok, res.error
    g = res.groups[0]
    assert g["n_seasons"] == 10 and g["rates"] == RATES
    assert res.season_column == "Clock.Today" and g["seasons"][0] == 2000
    qp = g["pooled"]["fits"]["quadratic_plateau"]
    assert qp["agronomic_optimum"] == pytest.approx(120, abs=5)
    assert qp["eonr"] == pytest.approx(100, abs=5)
    assert g["pooled"]["preferred_model"] == "quadratic_plateau"


def test_rate_table_risk_view():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth), grain_price=350, n_price=1.4)
    rows = {r["rate"]: r for r in res.groups[0]["rate_table"]}
    # 0->40 and 40->80 add 800 kg every season (worth $280 for $56 of N): always pays.
    assert rows[0]["next_step_paid_share"] == 1.0 and rows[40]["next_step_paid_share"] == 1.0
    # 80->120 adds 400 kg ($140 for $56): pays. 120->160 adds nothing: never pays.
    assert rows[80]["next_step_paid_share"] == 1.0 and rows[120]["next_step_paid_share"] == 0.0
    assert "next_step_paid_share" not in rows[160]
    assert rows[160]["yield_p10"] <= rows[160]["yield_p50"] <= rows[160]["yield_p90"]
    assert rows[0]["margin_p50"] == round(rows[0]["yield_p50"] * 0.35)
    assert rows[160]["margin_mean"] < rows[120]["margin_mean"]  # same yield, more N cost
    assert res.groups[0]["pooled"]["best_tested_rate_by_mean_margin"] == 120


def test_no_prices_gives_agronomic_only_and_says_so():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth))
    g = res.groups[0]
    assert res.ok and res.prices is None
    assert "eonr" not in g["pooled"] and "margin_p50" not in g["rate_table"][0]
    assert all("eonr" not in e for e in g["per_season"])
    assert "next_step_gain_share" in g["rate_table"][0]
    assert any("grain_price" in c and "EONR" in c for c in res.caveats)
    assert "$" not in g["text"]


def test_one_price_only_is_not_filled_in():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth), grain_price=350)
    assert res.ok and res.prices is None and "eonr" not in res.groups[0]["pooled"]
    assert any("Only one price" in n for n in res.notes)


def test_bad_prices_fail_closed():
    for gp, npr in ((-1, 1.4), (350, 0), ("abc", 1.4)):
        res = nresponse.analyse_frame(_seasons_frame(lp_truth), grain_price=gp, n_price=npr)
        assert not res.ok and "positive" in res.error


def test_caveats_are_short_and_name_seasons_and_prices():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth), grain_price=350, n_price=1.4)
    assert 2 <= len(res.caveats) <= 3
    assert "10 simulated seasons (2000-2009)" in res.caveats[1]
    assert "$350/t" in res.caveats[2] and "$1.40/kg N" in res.caveats[2]


def test_year_column_preferred_and_numeric_levels_ok():
    fr = _seasons_frame(lp_truth, as_str=False)
    fr["Year"] = [int(d[:4]) for d in fr["Clock.Today"]]
    res = nresponse.analyse_frame(fr)
    assert res.season_column == "Year" and res.groups[0]["n_seasons"] == 10


def test_no_season_column_treats_rows_as_one_season():
    fr = _seasons_frame(lp_truth, years=[2000])
    del fr["Clock.Today"]
    res = nresponse.analyse_frame(fr, grain_price=350, n_price=1.4)
    assert res.ok and res.season_column is None and res.groups[0]["n_seasons"] == 1
    assert any("one season" in n for n in res.notes)
    assert "one season only" in res.caveats[1]


def test_case_insensitive_columns():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth), rate_column="n", yield_column="yield")
    assert res.ok and res.rate_column == "N" and res.yield_column == "Yield"


def test_by_splits_groups():
    a = _seasons_frame(lp_truth)
    b = _seasons_frame(lambda x: lp_truth(x, join=60.0))
    fr = {k: a[k] + b[k] for k in a}
    fr["Cultivar"] = ["Hartog"] * len(a["N"]) + ["Scout"] * len(b["N"])
    res = nresponse.analyse_frame(fr, by="Cultivar")
    assert res.ok and res.by == ["Cultivar"] and len(res.groups) == 2
    opt = {g["group"]["Cultivar"]: g["pooled"]["fits"]["linear_plateau"]["agronomic_optimum"]
           for g in res.groups}
    assert opt["Hartog"] == pytest.approx(100, abs=1) and opt["Scout"] == pytest.approx(60, abs=1)


def test_replicate_rows_are_averaged_with_a_note():
    fr = _seasons_frame(lp_truth)
    fr2 = {k: v + v for k, v in fr.items()}
    res = nresponse.analyse_frame(fr2)
    assert res.ok and any("averaged" in n for n in res.notes)


def _crops(*days):
    """One crop per date, at every rate. Each crop yields 1000 kg/ha more than the last."""
    fr = {"N": [], "Yield": [], "Clock.Today": []}
    for i, d in enumerate(days):
        for r in RATES:
            fr["N"].append(r)
            fr["Yield"].append(lp_truth(r) + 1000.0 * i)
            fr["Clock.Today"].append(f"{d} 00:00:00")
    return fr


def test_crops_either_side_of_new_year_are_separate_seasons():
    # 13 January and 9 December 1978 are two crops, not one 1978 season.
    res = nresponse.analyse_frame(_crops("1976-12-28", "1978-01-13", "1978-12-09"))
    g = res.groups[0]
    assert g["seasons"] == [1976, 1977, 1978]
    assert g["rate_table"][-1]["yield_p50"] == 6000
    assert any("1 January (9 December to 13 January)" in n for n in res.notes)
    assert not any("averaged" in n for n in res.notes)
    # and the same when the report has [Clock].Today.Year as well
    fr = _crops("1976-12-28", "1978-01-13", "1978-12-09")
    fr["year"] = [int(d[:4]) for d in fr["Clock.Today"]]
    assert nresponse.analyse_frame(fr).groups[0]["seasons"] == [1976, 1977, 1978]


@pytest.mark.parametrize("days", [
    ("1990-02-01", "1991-06-30", "1992-11-30"),   # none in December or January
    ("1990-04-10", "1990-11-20", "1991-04-12"),   # two crops a year, longest gap in winter
    ("1990-12-01", "1991-12-20", "1992-12-31"),   # all before New Year
    ("1990-01-05", "1991-05-20", "1992-09-01", "1993-12-20"),  # all through the year
])
def test_other_harvest_dates_keep_calendar_years(days):
    res = nresponse.analyse_frame(_crops(*days))
    assert res.groups[0]["seasons"] == sorted({int(d[:4]) for d in days})
    assert not any("1 January" in n for n in res.notes)


def test_season_comes_from_today_not_a_start_date_factor():
    fr = _seasons_frame(lp_truth)
    fr = {"StartDate": ["1950-05-01"] * len(fr["N"]), **fr}
    res = nresponse.analyse_frame(fr)
    assert res.season_column == "Clock.Today" and res.groups[0]["n_seasons"] == 10


def test_level_between_the_top_two_rates_is_not_called_rising():
    fr = _seasons_frame(lambda x: lp_truth(x, join=140.0), years=[2000, 2001])
    g = nresponse.analyse_frame(fr).groups[0]
    assert "still rising" not in g["text"] and "between the top two rates" in g["text"]
    assert {e["response"] for e in g["per_season"]} == {"fit levels off between the top two rates"}
    g = nresponse.analyse_frame(_seasons_frame(lambda x: 1000 + 15 * x)).groups[0]
    assert "still rising" in g["text"]
    assert {e["response"] for e in g["per_season"]} == {"still rising at top rate"}


def test_three_rates_always_pick_the_same_curve():
    # Both curves pass through 3 such points, so rounding must not choose between them.
    for k in (0.7, 0.9, 1.0, 1.1):
        ys = [1000 * k, 2000 * k, 2500 * k]
        g = nresponse.analyse_frame({"N": [0, 100, 200], "Yield": ys}).groups[0]
        assert g["pooled"]["preferred_model"] == "quadratic_plateau"


@pytest.mark.parametrize("ys,response,optimum", [
    ([3000, 3400, 3200, 2900, 2600], "yield fell at higher N", 40),
    ([3000, 3001, 3002, 3003, 3004], "no response", 0),
])
def test_small_fall_and_tiny_rise_in_a_season(ys, response, optimum):
    g = nresponse.analyse_frame({"N": RATES, "Yield": ys}, grain_price=350, n_price=1.7).groups[0]
    e = g["per_season"][0]
    assert (e["response"], e["agronomic_optimum"], e["eonr"]) == (response, optimum, optimum)


def test_optimum_at_a_lowest_rate_above_zero_says_to_test_lower():
    fr = _seasons_frame(lambda x: 3000.0, rates=[50, 100, 150])
    assert "test lower rates" in nresponse.analyse_frame(fr).groups[0]["text"]
    fr = _seasons_frame(lambda x: 3000.0)
    assert "test lower rates" not in nresponse.analyse_frame(fr).groups[0]["text"]


def test_many_rows_and_no_date_column_asks_for_one():
    fr = _seasons_frame(lp_truth, years=range(1950, 2000))
    del fr["Clock.Today"]
    res = nresponse.analyse_frame(fr)
    assert not res.ok and "[Clock].Today" in res.error and "daily" not in res.error


def test_grain_weight_column_gets_a_unit_warning():
    fr = _seasons_frame(lp_truth)
    fr["Sorghum.Grain.Wt"] = [y / 10.0 for y in fr.pop("Yield")]
    res = nresponse.analyse_frame(fr, yield_column="Sorghum.Grain.Wt")
    assert res.ok and any("g/m2" in n for n in res.notes)



# --- edge cases -------------------------------------------------------------
def test_single_rate_fails_closed():
    fr = {"N": ["80"] * 5, "Yield": [3000, 3100, 2900, 3050, 2950],
          "Year": [2000, 2001, 2002, 2003, 2004]}
    res = nresponse.analyse_frame(fr)
    assert not res.ok and "only one N rate" in res.error


def test_two_rates_gives_rate_table_but_no_curve():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth, rates=[0, 80]), grain_price=350, n_price=1.4)
    g = res.groups[0]
    assert res.ok and g["pooled"] is None and len(g["rate_table"]) == 2
    assert "at least 3" in g["fit_note"] and "No curve fitted" in g["text"]


def test_missing_columns_fail_closed_and_list_columns():
    res = nresponse.analyse_frame(_seasons_frame(lp_truth), rate_column="Nrate")
    assert not res.ok and "Nrate" in res.error and "Clock.Today" in res.error
    res = nresponse.analyse_frame(_seasons_frame(lp_truth), by=["Cultivar"])
    assert not res.ok and "Cultivar" in res.error


def test_non_numeric_rates_fail_closed():
    fr = _seasons_frame(lp_truth)
    fr["N"][3] = "high"
    res = nresponse.analyse_frame(fr)
    assert not res.ok and "high" in res.error


def test_missing_yields_are_skipped_with_a_note():
    fr = _seasons_frame(lp_truth)
    fr["Yield"][0] = None
    fr["Yield"][1] = float("nan")
    res = nresponse.analyse_frame(fr)
    assert res.ok and any("2 row(s)" in n for n in res.notes)


def test_all_zero_yields_fail_closed():
    fr = _seasons_frame(lambda x: 0.0)
    fr["Yield"] = [0.0] * len(fr["Yield"])
    res = nresponse.analyse_frame(fr)
    assert not res.ok and "zero" in res.error


def test_all_zero_seasons_are_crop_failures_and_kept():
    fr = _seasons_frame(lp_truth)
    for i, d in enumerate(fr["Clock.Today"]):
        if d.startswith("2003") or d.startswith("2007"):
            fr["Yield"][i] = 0.0
    res = nresponse.analyse_frame(fr, grain_price=350, n_price=1.4)
    g = res.groups[0]
    failed = [e for e in g["per_season"] if e["response"] == "crop failed"]
    assert [e["season"] for e in failed] == [2003, 2007]
    assert all(e["eonr"] == 0 and e["agronomic_optimum"] == 0 for e in failed)
    assert g["n_seasons"] == 10                       # failures stay in the risk view
    assert g["rate_table"][0]["next_step_paid_share"] == 0.8
    assert "including 2 where the crop failed" in res.caveats[1]


def test_daily_report_is_refused():
    fr = {"N": [], "Yield": [], "Clock.Today": []}
    for r in RATES:
        for day in range(1, 60):
            fr["N"].append(str(r))
            fr["Yield"].append(0.0 if day < 59 else lp_truth(r))
            fr["Clock.Today"].append(f"2000-{1 + day // 28:02d}-{1 + day % 28:02d}")
    res = nresponse.analyse_frame(fr)
    assert not res.ok and "daily report" in res.error


def test_tonnes_per_ha_yields_get_a_warning():
    fr = _seasons_frame(lp_truth)
    fr["Yield"] = [y / 1000.0 for y in fr["Yield"]]
    res = nresponse.analyse_frame(fr)
    assert res.ok and any("t/ha" in n for n in res.notes)


def test_year_parsing():
    import datetime as dt

    assert nresponse._year_of("1990-11-17 00:00:00") == 1990
    assert nresponse._year_of(dt.date(2001, 5, 1)) == 2001
    assert nresponse._year_of(1995.0) == 1995
    assert nresponse._year_of("1995") == 1995
    assert nresponse._year_of(None) is None
    assert nresponse._year_of("n/a") is None


# --- the real demo data -----------------------------------------------------
def test_demo_csv_with_prices():
    res = nresponse.analyse_frame(_demo_frame(), rate_column="N_kg_ha",
                                  yield_column="yield_kg_ha", grain_price=350, n_price=1.40)
    assert res.ok, res.error
    g = res.groups[0]
    assert res.season_column == "harvest_year"
    assert g["rates"] == [0, 40, 80, 120, 160]          # string levels sorted as numbers
    assert g["n_seasons"] == 22
    p = g["pooled"]
    # cross-checked against scipy.optimize.curve_fit on the same data
    assert p["fits"]["quadratic_plateau"]["agronomic_optimum"] == pytest.approx(104.4, abs=0.5)
    assert p["fits"]["quadratic_plateau"]["eonr"] == pytest.approx(89.8, abs=0.5)
    assert p["fits"]["linear_plateau"]["agronomic_optimum"] == pytest.approx(64.9, abs=0.5)
    assert p["best_tested_rate_by_mean_margin"] == 80
    fell = {e["season"]: e for e in g["per_season"] if e["response"] == "yield fell at higher N"}
    assert sorted(fell) == [1995, 1997, 2001, 2002, 2003, 2016, 2023]
    assert fell[2016]["agronomic_optimum"] == 40 and fell[2023]["eonr"] == 0
    # 1998 yields the same at 120 and 160: a straight line then flat, not "still rising"
    s98 = next(e for e in g["per_season"] if e["season"] == 1998)
    assert s98["method"] == "linear_plateau" and s98["response"] == "plateau"
    assert s98["eonr"] == pytest.approx(106, abs=1)
    rows = {r["rate"]: r for r in g["rate_table"]}
    assert rows[0]["next_step_paid_share"] > rows[80]["next_step_paid_share"]
    assert rows[160]["margin_p10"] < 0
    assert g["text"].startswith("| N kg/ha |") and "EONR" in g["text"]


def test_demo_csv_without_prices():
    res = nresponse.analyse_frame(_demo_frame(), rate_column="N_kg_ha", yield_column="yield_kg_ha")
    g = res.groups[0]
    assert res.ok and "eonr" not in g["pooled"]
    assert g["pooled"]["agronomic_optimum"] == pytest.approx(104.4, abs=0.5)
    assert "prices" not in g["text"].lower() and "EONR" in res.caveats[2]


# --- primitive wiring ---------------------------------------------------------
FAKE_MODEL, FAKE_EM = object(), object()


@pytest.fixture
def sid(monkeypatch):
    c = itertools.count(1)
    reg = SessionRegistry(clock=lambda: 1000.0, id_gen=lambda: f"S{next(c)}")
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    seen = {}

    def results_frame(m, report_name=None):
        seen["model"], seen["table"] = m, report_name
        return _seasons_frame(qp_truth)

    for name, fn in {
        "load_model": lambda source, source_type="example": (FAKE_MODEL, "scratch_x"),
        "describe_model": lambda m: {},
        "results_frame": results_frame,
        "result_tables": lambda m: ["Report"],
        "save_model_to": lambda m, path: path,
        "run_factorial": lambda base, specs, out_path, permutation=True: FAKE_EM,
    }.items():
        monkeypatch.setattr(primitives.engine, name, fn)
    ms = primitives.open_model("Wheat", "example")
    return ms.session_id, seen


def test_primitive_reads_factorial_results(sid):
    session_id, seen = sid
    primitives.run_model(session_id, factors=[{"name": "N", "path": "[Fert].Amount",
                                               "values": RATES}])
    out = primitives.n_response(session_id, grain_price=350, n_price=1.4).to_dict()
    assert out["ok"], out["error"]
    assert seen["model"] is FAKE_EM and seen["table"] == "Report"
    assert out["session_id"] == session_id and out["provenance"]["model_source"] == "Wheat"
    assert out["groups"][0]["pooled"]["eonr"] == pytest.approx(100, abs=1)


def test_tool_through_the_server(sid):
    pytest.importorskip("fastmcp")
    import asyncio

    from fastmcp import Client

    from apsim_mcp.server import build_server

    session_id, _ = sid
    primitives.run_model(session_id, factors=[{"name": "N", "path": "[Fert].Amount",
                                               "values": RATES}])

    async def go():
        async with Client(build_server()) as c:
            return await c.call_tool("n_response", {
                "session_id": session_id, "grain_price": 350, "n_price": 1.4},
                raise_on_error=False)

    r = asyncio.run(go())
    assert r.is_error is False, r.content
    assert r.structured_content["groups"][0]["pooled"]["eonr"] == pytest.approx(100, abs=1)


def test_primitive_needs_a_run_and_a_session(sid):
    session_id, _ = sid
    out = primitives.n_response(session_id)
    assert not out.ok and "run_model" in out.error
    out = primitives.n_response("nope")
    assert not out.ok and "session" in out.error.lower()


def test_primitive_notes_a_non_factorial_run(sid, monkeypatch):
    session_id, _ = sid
    monkeypatch.setattr(primitives.engine, "run_model", lambda m: None)
    primitives.run_model(session_id)
    out = primitives.n_response(session_id)
    assert out.ok and any("No factors were passed" in n for n in out.notes)


def test_primitive_with_pandas_frame():
    pd = pytest.importorskip("pandas")
    fr = _seasons_frame(lp_truth)
    df = pd.DataFrame(fr)
    df["Clock.Today"] = pd.to_datetime(df["Clock.Today"])
    df["N"] = df["N"].astype(str)
    res = nresponse.analyse_frame(df, grain_price=350, n_price=1.4)
    assert res.ok and res.groups[0]["seasons"][0] == 2000
    assert res.groups[0]["pooled"]["fits"]["linear_plateau"]["agronomic_optimum"] == pytest.approx(100, abs=1)
