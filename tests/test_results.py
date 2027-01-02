"""Tests for reading results correctly, without the engine.

Covers: text factor levels and dates from the DataStore (O2, O4), the table name on pages
(O3), per-simulation / per-treatment stats (B10), provenance snapshots (N1), unknown table
names (N2), plain-string select/group_by (N3), inf/NaN/NaT in results (N4), text columns in
summaries (N5) and unknown read_output modes (N21).

The engine is faked as in test_primitives.py: every `engine` function primitives call is
monkeypatched, and frames are tiny real pandas DataFrames.
"""

from __future__ import annotations

import itertools
import json
import math

import pytest

from apsim_mcp import engine, frames, primitives
from apsim_mcp.session import SessionRegistry
from apsim_mcp.summary import column_stats

pd = pytest.importorskip("pandas")

FAKE_MODEL = object()
FAKE_EM = object()


@pytest.fixture
def reg(monkeypatch):
    c = itertools.count(1)
    r = SessionRegistry(clock=lambda: 1000.0, id_gen=lambda: f"S{next(c)}")
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _wire(monkeypatch, df=None, **over):
    """Fake every engine boundary. ``df`` is what every table read returns."""
    df = df if df is not None else pd.DataFrame({"Yield": [1.0, 2.0]})
    fns = {
        "load_model": lambda source, source_type="example": (FAKE_MODEL, "scratch_x"),
        "describe_model": lambda m: {"node_paths": [], "simulations": ["Simulation"],
                                     "plants": [], "reports": [], "weather": [], "soils": []},
        "inspect_params_by_path": lambda m, path: {"Parameters": {"Amount": "80",
                                                                  "CultivarName": "Hartog"}},
        "edit_by_path": lambda m, path, changes, replace=False: None,
        "add_report_vars": lambda m, variables, report_name="Report", events=None: None,
        "list_of_type": lambda m, t, fullpath=False: ["Report", "HarvestReport"],
        "run_model": lambda m: df,
        "result_tables": lambda m: ["Report"],
        "results_frame": lambda m, report_name=None: df.copy(),
        "save_model_to": lambda m, path: path,
        "run_factorial": lambda base, specs, out_path, permutation=True: FAKE_EM,
    }
    fns.update(over)
    for name, fn in fns.items():
        monkeypatch.setattr(primitives.engine, name, fn)


def _open_and_run(monkeypatch, df=None, factors=None, **over):
    _wire(monkeypatch, df, **over)
    sid = primitives.open_model("Wheat").session_id
    rm = primitives.run_model(sid, factors=factors)
    assert rm.ok, rm.error
    return sid


def _factorial_frame():
    # What APSIM writes for an N factorial: levels as TEXT, dates as timestamp text.
    levels = ["0", "120", "40", "80"]
    return pd.DataFrame({
        "SimulationName": [f"ExpN{lv}" for lv in levels for _ in range(2)],
        "SimulationID": [i for i in range(1, 5) for _ in range(2)],
        "N": [lv for lv in levels for _ in range(2)],
        "Clock.Today": ["1990-11-17 00:00:00", "1991-11-20 00:00:00"] * 4,
        "Yield": [1000.0, 1200.0, 4000.0, 4200.0, 2000.0, 2200.0, 3000.0, 3200.0],
    })


N_FACTOR = [{"name": "N", "path": "[Fertilise at sowing].Script.Amount",
             "values": [0, 40, 80, 120]}]


# --- O2: text factor levels become numbers and sort by value ------------------------
def test_tidy_converts_numeric_text_and_dates_only():
    df = pd.DataFrame({"N": ["0", "120", "40"], "Cultivar": ["Hartog", "Scout", "Hartog"],
                       "Mixed": ["1", "x", "2"], "When": ["1990-11-17 00:00:00"] * 3,
                       "Flag": [True, False, True]})
    out, changed = frames.tidy(df)
    assert changed == {"numeric": ["N"], "dates": ["When"]}
    assert out["N"].tolist() == [0, 120, 40]
    assert out["Cultivar"].tolist() == ["Hartog", "Scout", "Hartog"]   # names stay text
    assert out["Mixed"].tolist() == ["1", "x", "2"]                     # not all numbers
    assert out["Flag"].tolist() == [True, False, True]
    assert df["N"].tolist() == ["0", "120", "40"]                       # input untouched


def test_aggregate_sorts_factor_levels_numerically(reg, monkeypatch):
    sid = _open_and_run(monkeypatch, _factorial_frame(), factors=N_FACTOR)
    page = primitives.read_output(sid, mode="aggregate", group_by=["N"], agg={"Yield": "mean"})
    assert page.ok, page.error
    assert [r["N"] for r in page.rows] == [0, 40, 80, 120]
    assert [r["Yield"] for r in page.rows] == [1100.0, 2100.0, 3100.0, 4100.0]
    dtypes = {c["name"]: c["dtype"] for c in page.columns}
    assert dtypes["N"].startswith("int")
    assert any("as numbers" in n for n in page.notes)


# --- O3: the page names its table ---------------------------------------------------
@pytest.mark.parametrize("kw", [
    {"mode": "rows"},
    {"mode": "aggregate", "group_by": ["N"], "agg": {"Yield": "mean"}},
    {"mode": "timeseries", "resample": "yearly"},
    {"mode": "summary"},
])
def test_page_reports_table_name(reg, monkeypatch, kw):
    sid = _open_and_run(monkeypatch, _factorial_frame())
    page = primitives.read_output(sid, table="Report", **kw)
    assert page.ok, page.error
    assert page.table == "Report"


# --- O4: dates --------------------------------------------------------------------
def test_rows_give_plain_dates(reg, monkeypatch):
    df = pd.DataFrame({"Clock.Today": ["1990-11-17 00:00:00", "1990-11-18 00:00:00"],
                       "Yield": [1.0, 2.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="rows")
    assert [r["Clock.Today"] for r in page.rows] == ["1990-11-17", "1990-11-18"]
    assert page.columns[0]["dtype"].startswith("datetime64")


def test_json_safe_dates():
    assert primitives._json_safe(pd.Timestamp("1990-11-17")) == "1990-11-17"
    assert primitives._json_safe(pd.Timestamp("1990-11-17 06:30")) == "1990-11-17T06:30:00"
    np = pytest.importorskip("numpy")
    assert primitives._json_safe(np.datetime64("1990-11-17T00:00:00.000000000")) == "1990-11-17"


def test_summary_counts_dates_as_present(reg, monkeypatch):
    df = pd.DataFrame({"Clock.Today": ["1990-11-17 00:00:00", "1991-11-20 00:00:00", None],
                       "Zone": ["Field", "Field", "Field"], "Yield": [1.0, 2.0, 3.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="summary")
    cols = {s["column"]: s for s in page.summary}
    assert cols["Clock.Today"]["kind"] == "date"
    assert cols["Clock.Today"]["n"] == 2 and cols["Clock.Today"]["n_missing"] == 1
    assert (cols["Clock.Today"]["first"], cols["Clock.Today"]["last"]) == ("1990-11-17",
                                                                           "1991-11-20")
    # N5: a text column is not "missing"
    assert cols["Zone"]["kind"] == "text" and cols["Zone"]["n_missing"] == 0
    assert cols["Zone"]["n"] == 3 and cols["Zone"]["n_unique"] == 1
    json.dumps(page.to_dict(), allow_nan=False)


# --- B10: per-simulation / per-treatment stats ------------------------------------
def test_summary_groups_factorial_by_factor(reg, monkeypatch):
    sid = _open_and_run(monkeypatch, _factorial_frame(), factors=N_FACTOR)
    page = primitives.read_output(sid, mode="summary", select=["Yield"])
    assert page.ok, page.error
    by_n = {s["group"]["N"]: s for s in page.summary if s["column"] == "Yield"}
    assert list(by_n) == [0, 40, 80, 120]
    assert by_n[0]["mean"] == 1100.0 and by_n[120]["mean"] == 4100.0
    assert page.elided["groups_total"] == 4
    assert any("group_by=[]" in n for n in page.notes)


def test_summary_groups_by_simulation_without_factors(reg, monkeypatch):
    df = pd.DataFrame({"SimulationName": ["a", "a", "b", "b"], "SimulationID": [1, 1, 2, 2],
                       "Yield": [1.0, 3.0, 10.0, 30.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid)
    assert {s["group"]["SimulationName"]: s["mean"] for s in page.summary} == {"a": 2.0,
                                                                              "b": 20.0}
    # ID columns are not summarised per group, and that is disclosed
    assert {s["column"] for s in page.summary} == {"Yield"}
    assert "SimulationID" in page.elided["columns_omitted"]


def test_summary_pools_when_asked(reg, monkeypatch):
    df = pd.DataFrame({"SimulationName": ["a", "a", "b", "b"], "Yield": [1.0, 3.0, 10.0, 30.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, group_by=[])
    yield_stat = next(s for s in page.summary if s["column"] == "Yield")
    assert "group" not in yield_stat and yield_stat["mean"] == 11.0


def test_summary_single_simulation_is_not_grouped(reg, monkeypatch):
    df = pd.DataFrame({"SimulationName": ["a", "a"], "Yield": [1.0, 3.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid)
    assert all("group" not in s for s in page.summary)


def test_summary_explicit_group_by_unknown_column(reg, monkeypatch):
    sid = _open_and_run(monkeypatch, _factorial_frame())
    page = primitives.read_output(sid, group_by=["Nope"])
    assert page.ok is False and "Nope" in page.error


def test_grouped_summary_pages_groups(reg, monkeypatch):
    sid = _open_and_run(monkeypatch, _factorial_frame(), factors=N_FACTOR)
    page = primitives.read_output(sid, select=["Yield"], limit=3, offset=0)
    assert page.has_more and page.elided["groups_returned"] == 3
    assert page.n_returned == 6 and page.elided["rows_omitted"] == 2
    rest = primitives.read_output(sid, select=["Yield"], limit=3, offset=3)
    assert not rest.has_more and [s["group"]["N"] for s in rest.summary] == [120]


def test_timeseries_resamples_per_simulation(reg, monkeypatch):
    df = pd.DataFrame({
        "SimulationName": ["a"] * 3 + ["b"] * 3,
        "Clock.Today": ["2000-01-01 00:00:00", "2000-01-02 00:00:00", "2000-02-01 00:00:00"] * 2,
        "LAI": [1.0, 3.0, 5.0, 10.0, 30.0, 50.0],
    })
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="timeseries", resample="monthly")
    assert page.ok, page.error
    got = {(r["SimulationName"], r["Clock.Today"]): r["LAI"] for r in page.rows}
    assert got == {("a", "2000-01-01"): 2.0, ("a", "2000-02-01"): 5.0,
                   ("b", "2000-01-01"): 20.0, ("b", "2000-02-01"): 50.0}
    pooled = primitives.read_output(sid, mode="timeseries", resample="monthly", group_by=[])
    assert [r["LAI"] for r in pooled.rows] == [11.0, 27.5]


def test_group_keys_adds_simulation_when_it_varies_inside_a_treatment():
    df = pd.DataFrame({"SimulationName": ["a", "b", "c", "d"], "N": [0, 0, 80, 80]})
    assert frames.group_keys(df, ["N"]) == ["N", "SimulationName"]
    assert frames.group_keys(df, []) == ["SimulationName"]
    assert frames.group_keys(df.iloc[:1], ["N"]) == []


# --- N1: provenance is the snapshot of what ran -----------------------------------
def test_yearly_sum_keeps_zones_apart(reg, monkeypatch):
    days = pd.date_range("2001-01-01", "2001-12-31").strftime("%Y-%m-%d 00:00:00")
    df = pd.concat([pd.DataFrame({"SimulationName": "Sim", "Zone": z, "Clock.Today": days,
                                  "Drainage": mm}) for z, mm in (("Crop", 0.5), ("Tree", 0.1))])
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="timeseries", resample="yearly",
                                  agg={"Drainage": "sum"})
    assert page.ok, page.error
    assert [(r["Zone"], round(r["Drainage"], 6)) for r in page.rows] == [("Crop", 182.5),
                                                                       ("Tree", 36.5)]


def test_group_keys_skips_zone_that_only_follows_the_simulation():
    df = pd.DataFrame({"SimulationName": ["A", "B"], "Zone": ["FieldA", "FieldB"]})
    assert frames.group_keys(df) == ["SimulationName"]


def test_timeseries_uses_today_not_a_start_date_factor(reg, monkeypatch):
    df = pd.DataFrame({"Start": ["1950-01-01", "1970-01-01"], "Yield": [1.0, 2.0],
                       "Clock.Today": ["1950-11-17 00:00:00", "1970-11-20 00:00:00"]})
    sid = _open_and_run(monkeypatch, df, factors=[
        {"name": "Start", "path": "[Clock].Start", "values": ["1950-01-01", "1970-01-01"]}])
    page = primitives.read_output(sid, mode="timeseries", resample="yearly", select=["Yield"])
    assert page.ok, page.error
    assert [(r["Clock.Today"], r["Yield"]) for r in page.rows] == [("1950-01-01", 1.0),
                                                                 ("1970-01-01", 2.0)]


def test_timeseries_does_not_read_a_number_as_a_date(reg, monkeypatch):
    df = pd.DataFrame({"year": [1990, 1991], "RainToDate": [100.0, 200.0], "Yield": [1.0, 2.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="timeseries", resample="yearly")
    assert page.ok is False and "no date column" in page.error


def test_timeseries_says_which_columns_it_left_out(reg, monkeypatch):
    df = pd.DataFrame({"Clock.Today": ["1990-11-17", "1991-11-20"], "Stage": ["a", "b"],
                       "Yield": [1.0, 2.0]})
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="timeseries", resample="yearly")
    assert page.ok and "Stage" not in page.rows[0]
    assert any("not numeric: ['Stage']" in n for n in page.notes)


def test_provenance_ignores_edits_after_the_run(reg, monkeypatch):
    sid = _open_and_run(monkeypatch)
    assert primitives.edit(sid, "[Fert]", {"Amount": "120"}).ok
    page = primitives.read_output(sid)
    assert page.provenance["edits"] == []
    assert any("after this run" in n for n in page.notes)
    primitives.run_model(sid)
    page2 = primitives.read_output(sid)
    assert page2.provenance["edits"][0]["to"] == "120"
    assert not any("after this run" in n for n in page2.notes)


def test_failed_run_keeps_previous_snapshot(reg, monkeypatch):
    sid = _open_and_run(monkeypatch)
    primitives.edit(sid, "[Fert]", {"Amount": "120"})

    def boom(m):
        raise RuntimeError("bad")
    monkeypatch.setattr(primitives.engine, "run_model", boom)
    assert primitives.run_model(sid).ok is False
    assert primitives.read_output(sid).provenance["edits"] == []


# --- N2: unknown table names -------------------------------------------------------
class _TableModel:
    tables_list = ["Report", "HarvestReport"]
    results = "ALL TABLES STACKED"

    def __init__(self, fail=None):
        self.fail = fail

    def get_simulated_output(self, report_names, axis=0):
        if self.fail:
            raise self.fail
        return f"frame:{report_names[0]}"


def test_results_frame_unknown_table_lists_real_tables():
    with pytest.raises(engine.UnknownTableError) as ei:
        engine.results_frame(_TableModel(), "Typo")
    assert ei.value.tables == ["Report", "HarvestReport"]
    assert "Report, HarvestReport" in str(ei.value)


def test_results_frame_known_table_and_no_fallback():
    assert engine.results_frame(_TableModel(), "HarvestReport") == "frame:HarvestReport"
    assert engine.results_frame(_TableModel(), None) == "ALL TABLES STACKED"
    with pytest.raises(RuntimeError):  # a read error is not hidden behind every table
        engine.results_frame(_TableModel(fail=RuntimeError("db locked")), "Report")


def test_read_output_unknown_table_fails_with_names(reg, monkeypatch):
    def rf(m, report_name=None):
        if report_name and report_name != "Report":
            raise engine.UnknownTableError(report_name, ["Report", "HarvestReport"])
        return pd.DataFrame({"Yield": [1.0]})
    sid = _open_and_run(monkeypatch, results_frame=rf)
    page = primitives.read_output(sid, table="Typo")
    assert page.ok is False and "HarvestReport" in page.error


# --- N3: plain strings for select / group_by ----------------------------------------
def test_select_and_group_by_accept_a_plain_string(reg, monkeypatch):
    sid = _open_and_run(monkeypatch, _factorial_frame())
    page = primitives.read_output(sid, select="Yield", group_by=[])
    assert [s["column"] for s in page.summary] == ["Yield"]
    agg = primitives.read_output(sid, mode="aggregate", group_by="SimulationName",
                                 agg={"Yield": "max"})
    assert agg.ok and len(agg.rows) == 4 and "SimulationName" in agg.rows[0]
    one_func = primitives.read_output(sid, mode="aggregate", group_by="N", agg="mean")
    assert one_func.ok and one_func.rows[0]["Yield"] == 1100.0


def test_select_rejects_other_types(reg, monkeypatch):
    sid = _open_and_run(monkeypatch)
    assert primitives.read_output(sid, select=5).ok is False


# --- N4: inf / NaN / NaT / NA -------------------------------------------------------
def test_json_safe_non_finite_and_missing():
    np = pytest.importorskip("numpy")
    for v in (float("inf"), float("-inf"), float("nan"), np.float64("inf"), np.nan,
              pd.NaT, pd.NA, np.datetime64("NaT", "ns")):
        assert primitives._json_safe(v) is None, v
    assert primitives._json_safe(np.int64(3)) == 3
    assert primitives._json_safe_deep({"a": [float("inf"), 1.5]}) == {"a": [None, 1.5]}


def test_rows_and_summary_with_inf_are_valid_json(reg, monkeypatch):
    df = pd.DataFrame({"x": [1.0, float("inf"), float("nan"), 3.0],
                       "d": pd.to_datetime(["2000-01-01", None, "2000-01-03", "2000-01-04"])})
    sid = _open_and_run(monkeypatch, df)
    rows = primitives.read_output(sid, mode="rows")
    assert rows.rows[1] == {"x": None, "d": None}
    assert any("infinite values" in n and "['x']" in n for n in rows.notes)
    json.dumps(rows.to_dict(), allow_nan=False)
    summ = primitives.read_output(sid)
    x = next(s for s in summ.summary if s["column"] == "x")
    assert x["n"] == 2 and x["n_missing"] == 1 and x["n_infinite"] == 1 and x["max"] == 3.0
    json.dumps(summ.to_dict(), allow_nan=False)


def test_column_stats_inf_and_nan_text():
    cs = column_stats("x", [1.0, math.inf, "nan", "2"])
    assert cs.n == 2 and cs.n_infinite == 1 and cs.n_missing == 1 and cs.mean == 1.5
    assert "n_infinite" not in column_stats("y", [1.0]).to_dict()


# --- N21: unknown mode --------------------------------------------------------------
def test_unknown_mode_fails(reg, monkeypatch):
    sid = _open_and_run(monkeypatch)
    page = primitives.read_output(sid, mode="bogus")
    assert page.ok is False and "summary" in page.error


# --- factor columns used for grouping ----------------------------------------------
def test_factor_columns_follow_apsimngpy_naming():
    assert primitives._factor_columns([
        {"spec": "[Fert].Script.Amount = 0, 80", "name": "N"},
        {"spec": "[Sow].Script.Population = 4, 8"},
    ]) == ["N", "Population"]
