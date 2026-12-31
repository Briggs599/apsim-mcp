"""Tests for run history: list_runs, read_output(run_id=...), compare_runs and eviction.

The engine is faked the same way as in test_primitives.py: every `engine` function that
primitives/history call is monkeypatched. A small `_Engine` holds the frames the "next run"
will produce, so a test can change them between runs the way an edit would. Frames are real
tiny pandas DataFrames, so snapshots are written to and read from a temp scratch dir.
"""

from __future__ import annotations

import itertools
import os

import pytest

from apsim_mcp import history, primitives
from apsim_mcp.session import SessionRegistry

pd = pytest.importorskip("pandas")

FAKE_MODEL = object()
FAKE_EM = object()


class _Engine:
    """Holds the result tables the next run returns: {table_name: DataFrame}."""

    def __init__(self, scratch: str):
        self.scratch = scratch
        self.tables: dict = {}

    def wire(self, monkeypatch):
        e = self

        def load_model(source, source_type="example"):
            os.makedirs(e.scratch, exist_ok=True)
            return FAKE_MODEL, e.scratch

        def results_frame(m, report_name=None):
            name = report_name or next(iter(e.tables))
            return e.tables[name].copy()

        fns = {
            "load_model": load_model,
            "describe_model": lambda m: {"node_paths": [], "simulations": ["Simulation"],
                                         "plants": [], "reports": [], "weather": [], "soils": []},
            "inspect_params_by_path": lambda m, path: {"Parameters": {"SowDate": "1-may"}},
            "edit_by_path": lambda m, path, changes, replace=False: None,
            "run_model": lambda m: next(iter(e.tables.values())).copy(),
            "result_tables": lambda m: list(e.tables),
            "results_frame": results_frame,
            "save_model_to": lambda m, path: path,
            "run_factorial": lambda base, specs, out_path, permutation=True: FAKE_EM,
        }
        for name, fn in fns.items():
            monkeypatch.setattr(primitives.engine, name, fn)


@pytest.fixture
def eng(monkeypatch, tmp_path):
    ids = itertools.count(1)
    reg = SessionRegistry(id_gen=lambda: f"S{next(ids)}")
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    monkeypatch.delenv("APSIM_MCP_MAX_RUNS", raising=False)
    e = _Engine(str(tmp_path / "scratch"))
    e.wire(monkeypatch)
    return e


def _open() -> str:
    ms = primitives.open_model("Wheat", "example")
    assert ms.ok, ms.error
    return ms.session_id


def _harvests(yields, years=(1990, 1991, 1992), **extra):
    """One harvest row per year, like a harvest-only Report."""
    df = pd.DataFrame({
        "Clock.Today": [f"{y}-11-17 00:00:00" for y in years],
        "Yield": list(yields),
    })
    for k, v in extra.items():
        df[k] = v
    return df


# --- history recorded ------------------------------------------------------
def test_each_run_is_recorded_with_edits_since_previous(eng):
    sid = _open()
    eng.tables = {"Report": _harvests([1000, 2000, 3000])}
    r1 = primitives.run_model(sid)
    primitives.edit(sid, ".Simulations.Simulation.Field.Sow", {"SowDate": "1-jun"})
    eng.tables = {"Report": _harvests([900, 1800, 3100])}
    r2 = primitives.run_model(sid)
    assert (r1.run_id, r2.run_id) == ("S1-run1", "S1-run2")

    rl = primitives.list_runs(sid)
    assert rl.ok and rl.latest_run_id == "S1-run2" and rl.n_evicted == 0
    assert [r["run_id"] for r in rl.runs] == ["S1-run1", "S1-run2"]
    assert rl.runs[0]["edits_since_previous"]["n"] == 0
    changed = rl.runs[1]["edits_since_previous"]["entries"]
    assert changed == [{"target": ".Simulations.Simulation.Field.Sow", "property": "SowDate",
                        "from": "1-may", "to": "1-jun"}]
    assert rl.runs[1]["tables"] == [{"name": "Report", "n_rows": 3, "n_columns": 2, "stored": True}]
    assert rl.runs[1]["latest"] and not rl.runs[0]["latest"]
    assert rl.runs[0]["time"].endswith("Z")

    sess = primitives.REGISTRY.get(sid)
    for rec in sess.runs:
        f = rec.tables[0]["file"]
        assert f.startswith(eng.scratch) and os.path.isfile(f)
        assert f.endswith(".parquet") or f.endswith(".pkl")


def test_factorial_run_records_factors(eng):
    sid = _open()
    eng.tables = {"Report": _harvests([1, 2], years=(1990, 1990), N=["0", "80"])}
    primitives.run_model(sid, factors=[{"name": "N", "path": "[Fert].Amount", "values": [0, 80]}])
    rl = primitives.list_runs(sid)
    assert rl.runs[0]["factors"] == [{"spec": "[Fert].Amount = 0, 80", "name": "N"}]
    # the factor entries the run adds to the edit log are shown as factors, not as edits
    assert rl.runs[0]["edits_since_previous"]["n"] == 0


def test_failed_run_is_not_recorded(eng, monkeypatch):
    sid = _open()

    def boom(m):
        raise RuntimeError("bad soil")
    monkeypatch.setattr(primitives.engine, "run_model", boom)
    assert primitives.run_model(sid).ok is False
    rl = primitives.list_runs(sid)
    assert rl.ok and rl.runs == [] and rl.latest_run_id is None


def test_list_runs_unknown_session(eng):
    rl = primitives.list_runs("nope")
    assert rl.ok is False and "Unknown or expired" in rl.error


def test_table_that_cannot_be_written_is_kept_without_file(eng, monkeypatch):
    class NoDisk(pd.DataFrame):
        def to_pickle(self, *a, **k):
            raise OSError("disk full")

        def to_parquet(self, *a, **k):
            raise OSError("disk full")

    sid = _open()
    eng.tables = {"Report": NoDisk(_harvests([1, 2, 3]))}
    monkeypatch.setattr(primitives.engine, "results_frame",
                        lambda m, report_name=None: eng.tables["Report"])
    assert primitives.run_model(sid).ok           # history trouble never fails a run
    eng.tables = {"Report": _harvests([4, 5, 6])}
    monkeypatch.setattr(primitives.engine, "results_frame",
                        lambda m, report_name=None: eng.tables["Report"])
    primitives.run_model(sid)
    rl = primitives.list_runs(sid)
    assert rl.runs[0]["tables"][0]["stored"] is False
    page = primitives.read_output(sid, run_id="run1")
    assert page.ok is False and "not stored" in page.error


# --- eviction ----------------------------------------------------------------
def test_oldest_runs_are_evicted_with_their_files(eng, monkeypatch):
    monkeypatch.setenv("APSIM_MCP_MAX_RUNS", "3")
    sid = _open()
    sess = primitives.REGISTRY.get(sid)
    dirs = []
    for i in range(5):
        eng.tables = {"Report": _harvests([i, i, i])}
        primitives.run_model(sid)
        dirs.append(sess.runs[-1].dir)
    rl = primitives.list_runs(sid)
    assert [r["run_id"] for r in rl.runs] == ["S1-run3", "S1-run4", "S1-run5"]
    assert rl.max_runs == 3 and rl.n_evicted == 2
    assert not os.path.exists(dirs[0]) and not os.path.exists(dirs[1])
    assert all(os.path.isdir(d) for d in dirs[2:])
    page = primitives.read_output(sid, run_id="S1-run1")
    assert page.ok is False and "unknown run_id" in page.error and "S1-run3" in page.error


def test_max_runs_default_and_bad_env(monkeypatch):
    monkeypatch.delenv("APSIM_MCP_MAX_RUNS", raising=False)
    assert history.max_runs() == 20
    monkeypatch.setenv("APSIM_MCP_MAX_RUNS", "lots")
    assert history.max_runs() == 20
    monkeypatch.setenv("APSIM_MCP_MAX_RUNS", "0")
    assert history.max_runs() == 1


# --- read an older run -------------------------------------------------------
def test_read_output_reads_an_older_run(eng):
    sid = _open()
    eng.tables = {"Report": _harvests([1000, 2000, 3000])}
    primitives.run_model(sid)
    primitives.edit(sid, ".Simulations.Simulation.Field.Sow", {"SowDate": "1-jun"})
    eng.tables = {"Report": _harvests([10, 20, 30])}
    primitives.run_model(sid)

    latest = primitives.read_output(sid, mode="rows", select=["Yield"])
    assert [r["Yield"] for r in latest.rows] == [10, 20, 30]

    old = primitives.read_output(sid, mode="rows", select=["Yield"], run_id="S1-run1")
    assert old.ok and [r["Yield"] for r in old.rows] == [1000, 2000, 3000]
    assert any("stored run S1-run1" in n and "S1-run2" in n for n in old.notes)
    assert old.provenance["edits"] == []          # that run had no edits yet
    assert len(latest.provenance["edits"]) == 1

    summ = primitives.read_output(sid, run_id="run1")  # short id, summary mode
    assert summ.ok and {s["column"]: s for s in summ.summary}["Yield"]["mean"] == 2000.0

    same = primitives.read_output(sid, mode="rows", select=["Yield"], run_id="latest")
    assert [r["Yield"] for r in same.rows] == [10, 20, 30]
    assert not any("stored run" in n for n in same.notes)


def test_read_output_old_run_unknown_table(eng):
    sid = _open()
    eng.tables = {"Report": _harvests([1, 2, 3])}
    primitives.run_model(sid)
    primitives.run_model(sid)
    page = primitives.read_output(sid, table="Daily", run_id="run1")
    assert page.ok is False and "no table 'Daily'" in page.error


# --- compare_runs --------------------------------------------------------------
def _two_runs(a_df, b_df, factors_b=None, between_edit=True) -> str:
    sid = _open()
    eng = _two_runs.eng
    eng.tables = {"Report": a_df}
    assert primitives.run_model(sid).ok
    if between_edit:
        primitives.edit(sid, ".Simulations.Simulation.Field.Sow", {"SowDate": "1-jun"})
    eng.tables = {"Report": b_df}
    assert primitives.run_model(sid, factors=factors_b).ok
    return sid


@pytest.fixture
def two(eng):
    _two_runs.eng = eng
    return _two_runs


def test_compare_aligns_by_year(two):
    sid = two(_harvests([1000, 2000, 4000], years=(1990, 1991, 1992)),
              _harvests([1100, 1500, 5000], years=(1991, 1992, 1993)))
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert cmp.ok, cmp.error
    assert cmp.by == ["year"] and cmp.run_a == "S1-run1" and cmp.run_b == "S1-run2"
    assert cmp.rows == [
        {"year": 1991, "a": 2000.0, "b": 1100.0, "diff": -900.0, "pct_change": -45.0},
        {"year": 1992, "a": 4000.0, "b": 1500.0, "diff": -2500.0, "pct_change": -62.5},
    ]
    s = cmp.stats
    assert s["n_groups"] == 2 and s["mean_diff"] == -1700.0
    assert s["n_b_greater"] == 0 and s["n_b_less"] == 2
    assert s["max_diff"] == {"diff": -900.0, "at": {"year": 1991}}
    assert cmp.unmatched["only_in_a"] == 1 and cmp.unmatched["only_in_b"] == 1
    assert {"run": "a", "year": 1990} in cmp.unmatched["examples"]
    assert cmp.config_diff["edits_only_in_b"]["entries"][0]["to"] == "1-jun"
    assert cmp.config_diff["edits_only_in_a"]["n"] == 0


def test_compare_latest_and_previous_aliases(two):
    sid = two(_harvests([1, 2, 3]), _harvests([2, 2, 2]))
    cmp = primitives.compare_runs(sid, "previous", "latest", "Yield")
    assert cmp.ok and cmp.run_a == "S1-run1" and cmp.run_b == "S1-run2"
    assert (cmp.stats["n_b_greater"], cmp.stats["n_b_less"], cmp.stats["n_equal"]) == (1, 1, 1)


def test_compare_aligns_by_factor_and_sorts_levels_numerically(two):
    levels = ["0", "80", "150"]  # factor levels arrive as strings from the engine
    a = _harvests([1, 2, 3, 4, 5, 6], years=(1990,) * 3 + (1991,) * 3, N=levels * 2)
    b = _harvests([2, 2, 3, 6, 5, 9], years=(1990,) * 3 + (1991,) * 3, N=levels * 2)
    fac = [{"name": "N", "path": "[Fert].Amount", "values": [0, 80, 150]}]
    sid = _open()
    two.eng.tables = {"Report": a}
    primitives.run_model(sid, factors=fac)
    two.eng.tables = {"Report": b}
    primitives.run_model(sid, factors=fac)

    auto = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert auto.ok and auto.by == ["N", "year"] and auto.n_groups == 6

    by_n = primitives.compare_runs(sid, "run1", "run2", "Yield", by=["N"])
    assert by_n.ok and [r["N"] for r in by_n.rows] == [0, 80, 150]
    assert [r["a"] for r in by_n.rows] == [2.5, 3.5, 4.5]
    assert [r["b"] for r in by_n.rows] == [4.0, 3.5, 6.0]
    assert any("more than one row" in n for n in by_n.notes)
    assert "factors_a" not in by_n.config_diff  # same design in both runs

    total = primitives.compare_runs(sid, "run1", "run2", "Yield", by="N", agg="sum")
    assert [r["b"] for r in total.rows] == [8.0, 7.0, 12.0]


def test_compare_baseline_vs_factorial_pools_and_says_so(two):
    base = _harvests([1, 2], years=(1990, 1991))
    fact = _harvests([2, 4, 3, 5], years=(1990, 1990, 1991, 1991), N=["0", "80"] * 2)
    sid = two(base, fact, factors_b=[{"name": "N", "path": "[Fert].Amount", "values": [0, 80]}])
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert cmp.ok and cmp.by == ["year"]
    assert [r["b"] for r in cmp.rows] == [3.0, 4.0]
    assert any("['N']" in n and "pooled" in n for n in cmp.notes)
    assert cmp.config_diff["factors_b"][0]["name"] == "N"


def test_compare_whole_run_when_nothing_to_align_on(two):
    a = pd.DataFrame({"Yield": [1.0, 3.0]})
    b = pd.DataFrame({"Yield": [4.0, 4.0]})
    cmp = two(a, b)
    out = primitives.compare_runs(cmp, "run1", "run2", "Yield")
    assert out.ok and out.by == [] and out.rows == [
        {"a": 2.0, "b": 4.0, "diff": 2.0, "pct_change": 100.0}]
    assert any("whole-run" in n for n in out.notes)


@pytest.mark.parametrize(("agg", "want"), [("first", (1.0, 4.0)), ("last", (3.0, 5.0))])
def test_compare_whole_run_first_and_last(two, agg, want):
    sid = two(pd.DataFrame({"Yield": [1.0, 3.0]}), pd.DataFrame({"Yield": [4.0, 5.0]}))
    out = primitives.compare_runs(sid, "run1", "run2", "Yield", agg=agg)
    assert out.ok, out.error
    assert (out.rows[0]["a"], out.rows[0]["b"]) == want


def _dated(days, yields):
    return pd.DataFrame({"Clock.Today": [f"{d} 00:00:00" for d in days], "Yield": yields})


def test_compare_warns_when_harvest_crosses_new_year(two):
    dec = _dated(["1995-12-09", "1996-12-09"], [5000.0, 7000.0])
    mar = _dated(["1996-03-29", "1997-03-20"], [3000.0, 9000.0])
    sid = two(dec, mar)
    out = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert out.ok and [r["year"] for r in out.rows] == [1996]
    assert any("in 1 of 1 rows" in n and "different seasons" in n for n in out.notes)
    for df in (dec, mar):  # the same when the report has [Clock].Today.Year as well
        df["year"] = [int(d[:4]) for d in df["Clock.Today"]]
    out = primitives.compare_runs(two(dec, mar), "run1", "run2", "Yield")
    assert out.ok and any("in 1 of 1 rows" in n for n in out.notes)
    # a later harvest in the same calendar year is the same season
    out = primitives.compare_runs(two(dec, _dated(["1995-11-01", "1996-11-01"], [1.0, 2.0])),
                                  "run1", "run2", "Yield")
    assert out.ok and not any("1 January" in n for n in out.notes)


@pytest.mark.parametrize("column,values", [
    ("StartDate", ["1-may", "1-may"]), ("StartDate", ["1950-05-01", "1950-05-01"]),
    ("RainToDate", [310.0, 280.0])])
def test_compare_takes_years_from_today_not_another_date_column(two, column, values):
    def frame(yields):
        df = _dated(["1990-11-17", "1991-11-20"], yields)
        df.insert(0, column, values)
        return df
    out = primitives.compare_runs(two(frame([1.0, 2.0]), frame([3.0, 5.0])),
                                  "run1", "run2", "Yield")
    assert out.ok, out.error
    assert [(r["year"], r["diff"]) for r in out.rows] == [(1990, 2.0), (1991, 3.0)]


@pytest.mark.parametrize("column", ["SimulationName", "Zone"])
def test_compare_keeps_simulations_and_zones_apart(two, column):
    kw = {"years": (1990, 1990), column: ["Clay", "Sand"]}
    sid = two(_harvests([1000.0, 5000.0], **kw), _harvests([3000.0, 3000.0], **kw))
    out = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert out.ok and [(r[column], r["diff"]) for r in out.rows] == [
        ("Clay", 2000.0), ("Sand", -2000.0)]
    one = primitives.compare_runs(two(_harvests([1.0, 2.0], **kw), _harvests([4.0], years=(1990,))),
                                  "run1", "run2", "Yield")
    assert one.ok and any(f"several {column} values" in n and "pooled" in n for n in one.notes)



def test_compare_variable_missing_in_one_run(two):
    a = _harvests([1, 2, 3])
    b = _harvests([1, 2, 3]).rename(columns={"Yield": "GrainYield"})
    sid = two(a, b)
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert cmp.ok is False and "not in run_b" in cmp.error and "Clock.Today" in cmp.error


def test_compare_by_column_missing(two):
    sid = two(_harvests([1, 2, 3], N=["0", "0", "0"]), _harvests([1, 2, 3]))
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield", by=["N"])
    assert cmp.ok is False and "['N'] not in run_b" in cmp.error


def test_compare_bad_inputs(two):
    sid = two(_harvests([1, 2, 3]), _harvests([1, 2, 3]))
    assert "agg must be" in primitives.compare_runs(sid, "run1", "run2", "Yield", agg="p90").error
    assert "unknown run_id" in primitives.compare_runs(sid, "run1", "run9", "Yield").error
    assert "Unknown or expired" in primitives.compare_runs("zz", "run1", "run2", "Yield").error
    text = _harvests([1, 2, 3]).assign(Yield=["a", "b", "c"])
    sid2 = two(text, text)
    assert "no numeric values" in primitives.compare_runs(sid2, "run1", "run2", "Yield").error


def test_compare_no_overlap(two):
    sid = two(_harvests([1, 2], years=(1990, 1991)), _harvests([1, 2], years=(2000, 2001)))
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert cmp.ok is False and "no groups matched" in cmp.error


def test_compare_output_is_capped(two):
    years = tuple(range(1800, 1950))
    sid = two(_harvests([1.0] * 150, years=years), _harvests([2.0] * 150, years=years))
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield")
    assert cmp.ok and cmp.n_groups == 150 and cmp.n_returned == 100 and len(cmp.rows) == 100
    assert cmp.elided["rows_omitted"] == 50 and cmp.stats["n_b_greater"] == 150


# --- closing a session -----------------------------------------------------------
def test_close_model_deletes_snapshots(eng):
    sid = _open()
    eng.tables = {"Report": _harvests([1, 2, 3])}
    primitives.run_model(sid)
    primitives.run_model(sid)
    files = [r.tables[0]["file"] for r in primitives.REGISTRY.get(sid).runs]
    assert all(os.path.isfile(f) for f in files)
    assert primitives.close_model(sid)["closed"] is True
    assert not any(os.path.exists(f) for f in files) and not os.path.exists(eng.scratch)
    assert primitives.list_runs(sid).ok is False


# --- review fixes ----------------------------------------------------------------
def test_compare_by_a_date_column_keeps_dates(two):
    days = pd.to_datetime(["1990-11-17", "1991-11-20"])
    a = pd.DataFrame({"Clock.Today": days, "Yield": [1.0, 2.0]})
    b = pd.DataFrame({"Clock.Today": days, "Yield": [3.0, 2.0]})
    sid = two(a, b)
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield", by=["Clock.Today"])
    assert cmp.ok, cmp.error
    assert [r["Clock.Today"] for r in cmp.rows] == ["1990-11-17", "1991-11-20"]


def test_compare_infinite_values_do_not_poison_stats(two):
    import json

    a = _harvests([1000.0, 2000.0, 3000.0], N=[float("inf"), 1.0, 2.0])
    b = _harvests([1100.0, float("inf"), 3300.0], N=[float("inf"), 1.0, 2.0])
    sid = two(a, b)
    cmp = primitives.compare_runs(sid, "run1", "run2", "Yield", by=["N"])
    assert cmp.ok, cmp.error
    assert cmp.stats["n_groups"] == 2 and cmp.stats["mean_diff"] == 200.0
    assert any("infinite" in n for n in cmp.notes)
    assert cmp.rows[-1]["N"] == "inf"
    json.dumps(cmp.to_dict(), allow_nan=False)      # no inf or NaN left in the result


def test_run_aliases_ignore_case(two):
    sid = two(_harvests([1, 2, 3]), _harvests([2, 2, 2]))
    cmp = primitives.compare_runs(sid, "Previous", "LATEST", "Yield")
    assert cmp.ok and (cmp.run_a, cmp.run_b) == ("S1-run1", "S1-run2")


def test_stored_table_outside_scratch_is_not_loaded(two, tmp_path):
    sid = two(_harvests([1, 2, 3]), _harvests([2, 2, 2]))
    rec = primitives.REGISTRY.get(sid).runs[0]
    planted = tmp_path / "elsewhere.pkl"
    _harvests([9, 9, 9]).to_pickle(planted)
    rec.tables[0]["file"] = str(planted)
    page = primitives.read_output(sid, run_id="run1")
    assert page.ok is False and "outside the scratch dir" in page.error


def test_table_name_in_another_case_still_reads_the_snapshot(eng):
    sid = _open()
    eng.tables = {"Report": _harvests([5000.0] * 3)}
    primitives.run_model(sid)
    eng.tables = {"Report": _harvests([0.0] * 3), "report": _harvests([0.0] * 3)}
    df = history.load_latest(primitives.REGISTRY.get(sid), "report")
    assert df["Yield"].tolist() == [5000.0] * 3



# --- other tools that read a stored run ----------------------------------------
def test_plot_output_plots_an_older_run(eng):
    pytest.importorskip("matplotlib")
    sid = _open()
    eng.tables = {"Report": _harvests([1000, 2000, 3000])}
    primitives.run_model(sid)
    eng.tables = {"Report": _harvests([10, 20, 30])}
    primitives.run_model(sid)

    old = primitives.plot_output(sid, "bar", y="Yield", run_id="run1")
    assert old.ok, old.error
    assert old.groups[0]["mean"] == 2000.0
    assert any("stored run S1-run1" in n for n in old.notes)
    latest = primitives.plot_output(sid, "bar", y="Yield")
    assert latest.groups[0]["mean"] == 20.0
    bad = primitives.plot_output(sid, "bar", y="Yield", run_id="run9")
    assert bad.ok is False and bad.error


def test_history_tools_through_the_server(eng):
    pytest.importorskip("fastmcp")
    import asyncio

    from fastmcp import Client

    from apsim_mcp.server import build_server

    sid = _open()
    eng.tables = {"Report": _harvests([1000, 2000, 3000])}
    primitives.run_model(sid)
    eng.tables = {"Report": _harvests([1100, 2100, 2900])}
    primitives.run_model(sid)

    async def go():
        async with Client(build_server()) as c:
            runs = await c.call_tool("list_runs", {"session_id": sid})
            cmp = await c.call_tool("compare_runs", {
                "session_id": sid, "run_a": "previous", "run_b": "latest",
                "variable": "Yield", "by": "year"}, raise_on_error=False)
            return runs, cmp

    runs, cmp = asyncio.run(go())
    assert [r["run_id"] for r in runs.structured_content["runs"]] == ["S1-run1", "S1-run2"]
    assert cmp.is_error is False, cmp.content
    assert [r["diff"] for r in cmp.structured_content["rows"]] == [100.0, 100.0, -100.0]
