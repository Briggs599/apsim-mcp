"""Tests for the general primitive tool layer (primitives.py).

Pure paths monkeypatch `primitives.engine.<fn>` and swap in a fresh `SessionRegistry`
(via `primitives.REGISTRY`), so the tool orchestration — sessions, fail-closed, provenance
edit-log, bounded output — is exercised WITHOUT APSIM. A tiny `_FakeFrame` covers the
summary + fail-closed paths with no pandas; `read_output`'s rows/timeseries/aggregate modes
use real tiny DataFrames under `importorskip("pandas")` (faking pandas semantics would test
the fake). One engine-gated test runs the whole loop against the real engine.
"""

from __future__ import annotations

import itertools
import os

import pytest

from apsim_mcp import primitives
from apsim_mcp.session import SessionRegistry


# --- deterministic clock / ids ---------------------------------------------
class _Clock:
    def __init__(self, t: float = 1000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t


def _idgen(prefix: str = "S"):
    c = itertools.count(1)
    return lambda: f"{prefix}{next(c)}"


# --- fake frame (pandas-free: enough for summary + fail-closed) -------------
class _FakeCol:
    def __init__(self, data):
        self._d = list(data)
        self.dtype = "float64"

    def tolist(self):
        return self._d


class _FakeFrame:
    def __init__(self, cols):
        self._cols = {k: list(v) for k, v in cols.items()}

    @property
    def columns(self):
        return list(self._cols)

    def __len__(self):
        return max((len(v) for v in self._cols.values()), default=0)

    def __getitem__(self, key):
        return _FakeCol(self._cols[key])


def _FRAME():
    return _FakeFrame({"Yield": [1.0, 2.0, 3.0], "Extra": [10.0, 20.0, 30.0]})


FAKE_MODEL = object()
FAKE_EM = object()  # stands in for the ExperimentManager a factorial run returns


def _load_raises(source, source_type="example"):
    raise RuntimeError("APSIM Next Gen is not installed or could not be found")


def _load_must_not_fire(*a, **k):
    raise AssertionError("engine.load_model called before path validation ran")


def _wire(monkeypatch, **over):
    """Patch every engine boundary primitives.py uses. Override any via kwargs."""
    defaults = {
        "list_examples": lambda: [{"name": "Maize", "path": "/x/Maize.apsimx"}],
        "load_model": lambda source, source_type="example": (FAKE_MODEL, "scratch_x"),
        "describe_model": lambda m: {
            "node_paths": [".Simulations.Simulation.Clock"], "simulations": ["Simulation"],
            "plants": ["Maize"],
            "reports": [{"name": "Report", "variables": ["Yield"], "events": ["[Clock].EndOfDay"]}],
            "weather": ["Weather"], "soils": ["Soil"],
        },
        "inspect_params_by_path": lambda m, path: {"Parameters": {"Start": "1900-01-01"}},
        "edit_by_path": lambda m, path, changes, replace=False: None,
        "add_report_vars": lambda m, variables, report_name="Report", events=None: None,
        "run_model": lambda m: _FRAME(),
        "result_tables": lambda m: ["Report"],
        "results_frame": lambda m, report_name=None: _FRAME(),
        "set_weather_web": lambda m, lat, lon, start=None, end=None, source="nasa", out_dir=None: {},
        "set_weather_met": lambda m, met_path: None,
        "set_soil_web": lambda m, lat, lon, source="isric": None,
        "save_model_to": lambda m, path: path,
        "run_factorial": lambda base, specs, out_path, permutation=True: FAKE_EM,
    }
    defaults.update(over)
    for name, fn in defaults.items():
        monkeypatch.setattr(primitives.engine, name, fn)


@pytest.fixture
def reg(monkeypatch):
    r = SessionRegistry(clock=_Clock(1000.0), id_gen=_idgen())
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _open(monkeypatch, **over):
    _wire(monkeypatch, **over)
    ms = primitives.open_model("Maize", "example")
    assert ms.ok, ms.error
    return ms.session_id


# --- list_examples ---------------------------------------------------------
def test_list_examples_ok(reg, monkeypatch):
    _wire(monkeypatch)
    el = primitives.list_models()
    assert el.ok and el.examples == [{"name": "Maize", "path": "/x/Maize.apsimx"}]


def test_list_examples_filter(reg, monkeypatch):
    _wire(monkeypatch, list_examples=lambda: [{"name": "Maize", "path": "a"}, {"name": "Wheat", "path": "b"}])
    el = primitives.list_models("whe")
    assert el.ok and [e["name"] for e in el.examples] == ["Wheat"]


def test_list_examples_error_failcloses(reg, monkeypatch):
    def boom():
        raise RuntimeError("no examples dir")
    _wire(monkeypatch, list_examples=boom)
    el = primitives.list_models()
    assert el.ok is False and el.examples == []


# --- open_model + registration ---------------------------------------------
def test_open_model_success_registers(reg, monkeypatch):
    _wire(monkeypatch)
    ms = primitives.open_model("Maize", "example")
    assert ms.ok and ms.session_id is not None
    assert ms.plants == ["Maize"]
    assert reg.get(ms.session_id) is not None and reg.count() == 1


def test_open_model_bad_source_type(reg, monkeypatch):
    _wire(monkeypatch)
    ms = primitives.open_model("Maize", "url")
    assert ms.ok is False and "source_type" in ms.error and reg.count() == 0


def test_open_model_failcloses_on_engine_error(reg, monkeypatch):
    _wire(monkeypatch, load_model=_load_raises)
    ms = primitives.open_model("Maize")
    assert ms.ok is False and ms.session_id is None
    assert "not installed" in ms.error and reg.count() == 0


# --- BYO .apsimx path sandbox (validation runs BEFORE the engine) ----------
def test_open_path_bad_extension(reg, monkeypatch, tmp_path):
    _wire(monkeypatch, load_model=_load_must_not_fire)
    f = tmp_path / "model.txt"
    f.write_text("x")
    ms = primitives.open_model(str(f), "path")
    assert ms.ok is False and ".apsimx" in ms.error


def test_open_path_missing_file(reg, monkeypatch, tmp_path):
    _wire(monkeypatch, load_model=_load_must_not_fire)
    ms = primitives.open_model(str(tmp_path / "nope.apsimx"), "path")
    assert ms.ok is False and "no such .apsimx" in ms.error


def test_open_path_outside_upload_jail(reg, monkeypatch, tmp_path):
    _wire(monkeypatch, load_model=_load_must_not_fire)
    jail = tmp_path / "jail"
    jail.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(jail))
    outside = tmp_path / "outside.apsimx"
    outside.write_text("x")
    ms = primitives.open_model(str(outside), "path")
    assert ms.ok is False and "outside the allowed" in ms.error


def test_open_path_inside_jail_passes(reg, monkeypatch, tmp_path):
    _wire(monkeypatch)
    jail = tmp_path / "jail"
    jail.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(jail))
    inside = jail / "m.apsimx"
    inside.write_text("{}")
    ms = primitives.open_model(str(inside), "path")
    assert ms.ok and ms.session_id is not None


def test_open_path_no_jail_allows_existing_apsimx(reg, monkeypatch, tmp_path):
    _wire(monkeypatch)
    monkeypatch.delenv("APSIM_MCP_UPLOAD_DIR", raising=False)
    f = tmp_path / "m.apsimx"
    f.write_text("x")
    ms = primitives.open_model(str(f), "path")
    assert ms.ok


# --- session gating on every tool ------------------------------------------
def _boom_all(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("engine touched before the session check")
    for name in ("load_model", "describe_model", "inspect_params_by_path", "edit_by_path",
                 "add_report_vars", "run_model", "result_tables", "results_frame",
                 "set_weather_web", "set_weather_met", "set_soil_web", "save_model_to"):
        monkeypatch.setattr(primitives.engine, name, boom)


@pytest.mark.parametrize("call", [
    lambda: primitives.inspect("bad"),
    lambda: primitives.inspect("bad", "[Clock]"),
    lambda: primitives.edit("bad", "[Clock]", {"Start": "x"}),
    lambda: primitives.add_output("bad", ["x"]),
    lambda: primitives.run_model("bad"),
    lambda: primitives.read_output("bad"),
    lambda: primitives.set_weather("bad", lat=1.0, lon=2.0),
    lambda: primitives.set_soil("bad", lat=1.0, lon=2.0),
], ids=["describe", "inspect", "edit", "add_output", "run", "read",
        "set_weather", "set_soil"])
def test_tools_reject_unknown_session(reg, monkeypatch, call):
    _boom_all(monkeypatch)  # any engine call would raise -> proves session check is first
    out = call().to_dict()
    assert out["ok"] is False
    assert "Unknown or expired session" in (out["error"] or "")


def test_empty_session_id_message(reg, monkeypatch):
    _boom_all(monkeypatch)
    assert "session_id is required" in (primitives.inspect("").error or "")


def test_expired_session_rejected(monkeypatch):
    clk = _Clock(1000.0)
    r = SessionRegistry(ttl_seconds=1, clock=clk, id_gen=_idgen())
    monkeypatch.setattr(primitives, "REGISTRY", r)
    sid = _open(monkeypatch)
    clk.t = 2000.0  # past ttl
    out = primitives.run_model(sid)
    assert out.ok is False and "Unknown or expired" in out.error


# --- inspect_node ----------------------------------------------------------
def test_inspect_node_ok(reg, monkeypatch):
    sid = _open(monkeypatch, inspect_params_by_path=lambda m, path: {"Parameters": {"Start": "2000", "End": "2010"}})
    ni = primitives.inspect(sid, "[Clock]")
    assert ni.ok and ni.parameters == {"Start": "2000", "End": "2010"}


def test_inspect_node_empty_failcloses(reg, monkeypatch):
    sid = _open(monkeypatch, inspect_params_by_path=lambda m, path: {})
    ni = primitives.inspect(sid, "[Nope]")
    assert ni.ok is False and "node not found" in ni.error


def test_inspect_by_type_lists_nodes(reg, monkeypatch):
    sid = _open(monkeypatch, list_of_type=lambda m, t, fullpath=False: ["Dekalb", "Pioneer"])
    nl = primitives.inspect(sid, node_type="Models.PMF.Cultivar")
    assert nl.ok and nl.node_type == "Models.PMF.Cultivar" and nl.nodes == ["Dekalb", "Pioneer"]


# --- edit_node: provenance from/to + integrity -----------------------------
def test_edit_node_records_from_to(reg, monkeypatch):
    sid = _open(monkeypatch)  # before-params: {"Start": "1900-01-01"}
    er = primitives.edit(sid, "[Clock]", {"Start": "1990-01-01"})
    assert er.ok
    assert er.applied[0] == {"target": "[Clock]", "property": "Start", "to": "1990-01-01", "from": "1900-01-01"}
    assert reg.get(sid).edits[-1] == {"target": "[Clock]", "property": "Start", "from": "1900-01-01", "to": "1990-01-01"}


def test_edit_node_missing_before_omits_from(reg, monkeypatch):
    sid = _open(monkeypatch, inspect_params_by_path=lambda m, path: {"Parameters": {}})
    er = primitives.edit(sid, "[Clock]", {"Start": "1990"})
    assert er.ok and er.applied[0].get("from") is None
    assert reg.get(sid).edits[-1]["to"] == "1990"


def test_edit_node_empty_changes_rejected(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.edit(sid, "[Clock]", {})
    assert er.ok is False and "non-empty" in er.error
    assert reg.get(sid).edits == []


def test_edit_node_failcloses_and_does_not_log(reg, monkeypatch):
    def boom_edit(m, path, changes, replace=False):
        raise RuntimeError("bad property")
    sid = _open(monkeypatch, edit_by_path=boom_edit)
    er = primitives.edit(sid, "[Clock]", {"Start": "1990"})
    assert er.ok is False and "edit failed" in er.error
    assert reg.get(sid).edits == []  # a failed edit is NOT logged (provenance integrity)


def test_edit_node_replace_threaded_and_noted(reg, monkeypatch):
    seen = {}

    def rec_edit(m, path, changes, replace=False):
        seen["replace"] = replace

    sid = _open(monkeypatch, edit_by_path=rec_edit)
    er = primitives.edit(sid, "[Report]", {"VariableNames": ["[Clock].Today"]}, replace=True)
    assert er.ok and seen["replace"] is True          # replace flag reaches the engine
    assert any("replace" in n.lower() for n in er.notes)  # and the reset is surfaced to the caller


# --- add_output ------------------------------------------------------------
def test_add_output_logs_variables(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.add_output(sid, ["[Soil].SW as sw"])
    assert er.ok and er.applied == [{"target": "Report", "added": "[Soil].SW as sw"}]
    assert reg.get(sid).edits[-1] == {"target": "Report", "added_variables": ["[Soil].SW as sw"], "events": None}


def test_add_output_str_coerced_and_events(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.add_output(sid, "[Soil].SW as sw", events=["[Clock].EndOfDay"])
    assert er.ok
    assert reg.get(sid).edits[-1]["added_variables"] == ["[Soil].SW as sw"]
    assert reg.get(sid).edits[-1]["events"] == ["[Clock].EndOfDay"]


def test_add_output_empty_rejected(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.add_output(sid, [])
    assert er.ok is False and "non-empty" in er.error


# --- run_model: manifest + fail-closed -------------------------------------
def test_run_model_returns_manifest(reg, monkeypatch):
    sid = _open(monkeypatch)
    primitives.edit(sid, "[Clock]", {"Start": "1990-01-01"})  # log one edit
    rm = primitives.run_model(sid)
    assert rm.ok and rm.status == "ok" and rm.run_id == f"{sid}-run1"
    assert rm.tables == [{"name": "Report", "n_rows": 3, "columns": ["Yield", "Extra"]}]
    assert rm.provenance and rm.provenance["edits"]  # edit-log echoed in provenance
    assert reg.get(sid).n_runs == 1


def test_run_model_increments_run_id(reg, monkeypatch):
    sid = _open(monkeypatch)
    primitives.run_model(sid)
    rm = primitives.run_model(sid)
    assert rm.run_id == f"{sid}-run2" and reg.get(sid).n_runs == 2


def test_run_model_failcloses(reg, monkeypatch):
    def boom_run(m):
        raise RuntimeError("engine crashed mid-run")
    sid = _open(monkeypatch, run_model=boom_run)
    rm = primitives.run_model(sid)
    assert rm.ok is False and rm.status == "failed" and rm.error
    assert rm.tables == [] and rm.provenance is not None
    assert reg.get(sid).n_runs == 0  # not incremented on failure


# --- _build_factor_specs (pure factor validation, no engine) ---------------
def test_build_factor_specs_from_path_and_values():
    specs, err = primitives._build_factor_specs([
        {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 75, 150]},
    ])
    assert err is None
    assert specs == [{"spec": "[Fertilise at sowing].Script.Amount = 0, 75, 150", "name": "N"}]


def test_build_factor_specs_verbatim_spec_and_no_name():
    specs, err = primitives._build_factor_specs([{"spec": "[Organic].Carbon[1] = 1.2, 1.8"}])
    assert err is None and specs == [{"spec": "[Organic].Carbon[1] = 1.2, 1.8"}]  # no name key


def test_build_factor_specs_rejects_empty_and_non_list():
    for bad in ([], None, "x"):
        _, err = primitives._build_factor_specs(bad)
        assert err and "non-empty list" in err


def test_build_factor_specs_rejects_too_many_factors():
    factors = [{"path": f"[N{i}].V", "values": [1, 2]} for i in range(5)]
    _, err = primitives._build_factor_specs(factors)
    assert err and "too many factors" in err


def test_build_factor_specs_caps_total_treatments():
    factors = [  # 5 x 5 x 4 = 100 > 64
        {"path": "[A].V", "values": list(range(5))},
        {"path": "[B].V", "values": list(range(5))},
        {"path": "[C].V", "values": list(range(4))},
    ]
    _, err = primitives._build_factor_specs(factors)
    assert err and "too large" in err


def test_build_factor_specs_rejects_bad_shapes():
    for bad in ([{"name": "x"}], [{"path": "[A].V"}], [{"path": "[A].V", "values": []}], [42]):
        _, err = primitives._build_factor_specs(bad)
        assert err, bad
    _, err = primitives._build_factor_specs([{"spec": "no equals sign"}])
    assert err and "look like" in err


# --- run_model factorial path ----------------------------------------------
def test_run_model_factorial_happy(reg, monkeypatch):
    seen = {}

    def rec_factorial(base, specs, out_path, permutation=True):
        seen.update(base=base, specs=specs, perm=permutation, out=out_path)
        return FAKE_EM

    sid = _open(monkeypatch, run_factorial=rec_factorial)
    rm = primitives.run_model(sid, factors=[
        {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 150]},
        {"name": "Pop", "spec": "[Sow].Script.Population = 4, 8"},
    ])
    assert rm.ok and rm.status == "ok"
    assert rm.factors == [
        {"spec": "[Fertilise at sowing].Script.Amount = 0, 150", "name": "N"},
        {"spec": "[Sow].Script.Population = 4, 8", "name": "Pop"},
    ]
    assert seen["specs"] == rm.factors and seen["perm"] is True
    sess = reg.get(sid)
    assert sess.results_model is FAKE_EM and sess.n_runs == 1
    assert any(e.get("target") == "factor" for e in rm.provenance["edits"])  # in this run's
    assert not any(e.get("target") == "factor" for e in sess.edits)  # but not in later runs'
    assert any("aggregate" in n for n in rm.notes)               # steers to group_by


def test_run_model_factorial_validation_failcloses(reg, monkeypatch):
    sid = _open(monkeypatch)
    rm = primitives.run_model(sid, factors=[])
    assert rm.ok is False and rm.status == "failed" and "non-empty" in rm.error
    assert reg.get(sid).n_runs == 0 and reg.get(sid).results_model is None


def test_run_model_factorial_engine_failcloses(reg, monkeypatch):
    def boom(base, specs, out_path, permutation=True):
        raise RuntimeError("experiment blew up at run time")
    sid = _open(monkeypatch, run_factorial=boom)
    rm = primitives.run_model(sid, factors=[{"path": "[X].Y", "values": [1, 2]}])
    assert rm.ok is False and rm.status == "failed" and rm.error
    assert reg.get(sid).n_runs == 0 and reg.get(sid).results_model is None  # nothing fabricated


def test_run_model_single_after_factorial_resets_results_model(reg, monkeypatch):
    sid = _open(monkeypatch)
    primitives.run_model(sid, factors=[{"path": "[X].Y", "values": [1, 2]}])
    assert reg.get(sid).results_model is FAKE_EM
    primitives.run_model(sid)  # a plain single run must point reads back at the base model
    assert reg.get(sid).results_model is None


def test_read_output_reads_from_results_model_after_factorial(reg, monkeypatch):
    calls = []

    def rec_frame(m, report_name=None):
        calls.append(m)
        return _FRAME()

    sid = _open(monkeypatch, results_frame=rec_frame)
    primitives.run_model(sid, factors=[{"path": "[X].Y", "values": [1, 2]}])
    calls.clear()
    page = primitives.read_output(sid)
    assert page.ok and calls and calls[0] is FAKE_EM  # read the experiment, not the base


# --- read_output: pure summary + fail-closed (no pandas) -------------------
def test_read_output_requires_prior_run(reg, monkeypatch):
    sid = _open(monkeypatch)
    page = primitives.read_output(sid)
    assert page.ok is False and "run_model first" in page.error


def test_read_output_summary(reg, monkeypatch):
    sid = _open(monkeypatch)
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="summary")
    assert page.ok and page.mode == "summary" and page.n_total_rows == 3
    cols = {s["column"]: s for s in page.summary}
    assert set(cols) == {"Yield", "Extra"}
    assert cols["Yield"]["n"] == 3 and cols["Yield"]["p50"] == 2.0
    assert page.elided["rows_omitted"] == 0 and page.provenance is not None


def test_read_output_summary_select_omits_columns(reg, monkeypatch):
    sid = _open(monkeypatch)
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="summary", select=["Yield"])
    assert page.ok and [s["column"] for s in page.summary] == ["Yield"]
    assert page.elided["columns_omitted"] == ["Extra"]


def test_read_output_table_read_error_failcloses(reg, monkeypatch):
    def boom_rf(m, report_name=None):
        raise RuntimeError("no such table")
    sid = _open(monkeypatch, results_frame=boom_rf)  # run_model falls back; read fails
    primitives.run_model(sid)
    page = primitives.read_output(sid)
    assert page.ok is False and "could not read table" in page.error


def test_read_output_none_frame_failcloses(reg, monkeypatch):
    sid = _open(monkeypatch, results_frame=lambda m, report_name=None: None)
    primitives.run_model(sid)
    page = primitives.read_output(sid)
    assert page.ok is False and "no data" in page.error


# --- read_output: pandas modes (real tiny DataFrames) ----------------------
def _wire_df(monkeypatch, df):
    _wire(monkeypatch, run_model=lambda m: df, results_frame=lambda m, report_name=None: df,
          result_tables=lambda m: ["Report"])


def test_read_output_rows_paginates_and_elides(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"a": [0, 1, 2, 3, 4], "b": [5, 6, 7, 8, 9]})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="rows", limit=2, offset=1)
    assert page.ok and page.n_total_rows == 5 and page.n_returned == 2 and page.offset == 1
    assert page.has_more is True and page.n_returned <= 2
    assert page.rows == [{"a": 1, "b": 6}, {"a": 2, "b": 7}]
    assert page.elided["rows_omitted"] == 2


def test_read_output_rows_select_subsets_columns(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"a": [0, 1], "b": [5, 6]})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="rows", select=["a"])
    assert page.ok and page.rows == [{"a": 0}, {"a": 1}]
    assert "b" in page.elided["columns_omitted"]


def test_read_output_aggregate(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"g": ["x", "x", "y"], "v": [1.0, 3.0, 5.0]})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="aggregate", group_by=["g"], agg={"v": "mean"})
    assert page.ok
    assert {r["g"]: r["v"] for r in page.rows} == {"x": 2.0, "y": 5.0}
    bad = primitives.read_output(sid, mode="aggregate")  # missing group_by/agg
    assert bad.ok is False and "group_by" in bad.error
    bad = primitives.read_output(sid, mode="aggregate", group_by=["g"], agg={"v": "avg"})
    assert bad.ok is False and "median" in bad.error


def test_read_output_timeseries_resample(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"Clock.Today": pd.date_range("2000-01-01", periods=45, freq="D"),
                       "v": range(45)})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="timeseries", resample="monthly")
    assert page.ok and page.mode == "timeseries" and page.rows
    bad = primitives.read_output(sid, mode="timeseries", resample="weekly")
    assert bad.ok is False and "resample must be" in bad.error
    raw = primitives.read_output(sid, mode="timeseries", agg="sum")
    assert raw.mode == "rows" and any("agg was not used" in n for n in raw.notes)


def test_read_output_row_cap_clamped(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"a": range(1005)})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    page = primitives.read_output(sid, mode="rows", limit=5000)  # clamped to _ROW_CAP
    assert page.ok and page.n_returned == 1000 and page.has_more


def test_read_output_to_file_writes_csv(reg, monkeypatch, tmp_path):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"a": [0, 1, 2], "b": [3, 4, 5]})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    out = tmp_path / "out.csv"
    page = primitives.read_output(sid, mode="rows", to_file=str(out))
    assert page.ok and page.mode == "file" and page.n_total_rows == 3
    assert page.file and out.exists()
    assert out.read_text().strip().splitlines()[0] == "a,b"


def test_read_output_to_file_bad_extension(reg, monkeypatch, tmp_path):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"a": [1]})
    _wire_df(monkeypatch, df)
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    page = primitives.read_output(sid, to_file=str(tmp_path / "out.txt"))
    assert page.ok is False and ".csv" in page.error


def test_a_select_with_no_real_column_is_refused_and_writes_nothing(reg, monkeypatch, tmp_path):
    pd = pytest.importorskip("pandas")
    _wire_df(monkeypatch, pd.DataFrame({"Yield": [1.0, 2.0]}))
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid)
    out = tmp_path / "out.csv"
    assert primitives.export_output(sid, str(out)).ok
    good = out.read_text()
    page = primitives.export_output(sid, str(out), select=["Yeild"], overwrite=True)
    assert page.ok is False and "Yeild" in page.error and out.read_text() == good
    twice = primitives.read_output(sid, mode="rows", select=["Yield", "Yield"])
    assert twice.ok and twice.rows == [{"Yield": 1.0}, {"Yield": 2.0}]


# --- plot_output notes (drawing itself is tested in test_plotting.py) --------
def test_plot_output_notes_pooled_treatments_and_later_edits(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    from apsim_mcp import plotting

    def draw(frame, kind, y, x, group_by, title, formats):
        return plotting.Chart({"png": b"x"}, kind, "t", x, y, group_by, len(frame), 0)

    monkeypatch.setattr(plotting, "render", draw)
    _wire_df(monkeypatch, pd.DataFrame({"N": ["0", "80"] * 2, "Yield": [1.0, 2.0, 3.0, 4.0]}))
    sid = primitives.open_model("Maize").session_id
    primitives.run_model(sid, factors=[{"name": "N", "path": "[F].Script.Amount",
                                        "values": [0, 80]}])
    assert "pools every N" in primitives.plot_output(sid, "bar", "Yield").notes[0]
    assert primitives.plot_output(sid, "bar", "Yield", group_by="N").notes == []
    assert primitives.plot_output(sid, "scatter", "Yield", x="N").notes == []
    primitives.edit(sid, "[F]", {"Amount": 40})
    notes = primitives.plot_output(sid, "bar", "Yield", group_by="N").notes
    assert len(notes) == 1 and "edit(s) were made after this run" in notes[0]


# --- close_model -----------------------------------------------------------
def test_close_model_idempotent(reg, monkeypatch):
    sid = _open(monkeypatch)
    first = primitives.close_model(sid)
    assert first == {"ok": True, "closed": True, "session_id": sid,
                     "note": "session closed and scratch cleaned"}
    assert primitives.close_model(sid)["closed"] is False


# --- set_weather / set_soil / add_node / remove_node / save_model ----------
def test_set_weather_point_ok(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.set_weather(sid, mode="point", lat=48.0, lon=2.0, start=2015, end=2018)
    assert er.ok and reg.get(sid).edits[-1]["target"] == "weather"


def test_set_weather_point_needs_latlon(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.set_weather(sid, mode="point")
    assert er.ok is False and "lat and lon" in er.error
    er = primitives.set_weather(sid, lat=-27.2, lon=151.3, met_path="x.met")
    assert er.ok is False and "mode='met_file'" in er.error


def test_set_weather_bad_mode(reg, monkeypatch):
    sid = _open(monkeypatch)
    assert primitives.set_weather(sid, mode="satellite").ok is False


def test_set_weather_met_missing_file(reg, monkeypatch, tmp_path):
    sid = _open(monkeypatch)
    er = primitives.set_weather(sid, mode="met_file", met_path=str(tmp_path / "no.met"))
    assert er.ok is False and "no such .met" in er.error


def test_set_weather_met_file_refuses_no_data_values_and_years(reg, monkeypatch, tmp_path):
    attached = []
    sid = _open(monkeypatch, set_weather_met=lambda m, p: attached.append(p))
    met = tmp_path / "x.met"
    met.write_text("year day radn maxt mint rain\n() () () () () ()\n"
                   "2001 1 -999 30 15 0\n2001 2 20 30 15 0\n")
    er = primitives.set_weather(sid, mode="met_file", met_path=str(met))
    assert er.ok is False and "radn on 1 day(s)" in er.error
    er = primitives.set_weather(sid, mode="met_file", met_path=str(met), start=2001, end=2001)
    assert er.ok is False and "mode='point'" in er.error and attached == []
    # gaps outside the Clock's years don't reach the run
    monkeypatch.setattr(primitives.engine, "clock_years", lambda m: (2002, 2002))
    met.write_text(met.read_text() + "2002 1 20 30 15 0\n")
    er = primitives.set_weather(sid, mode="met_file", met_path=str(met))
    assert er.ok and any("outside the Clock's years: radn on 1 day(s)" in n for n in er.notes)
    met.write_text(met.read_text().replace(" rain", " wind"))
    er = primitives.set_weather(sid, mode="met_file", met_path=str(met))
    assert er.ok is False and "not a readable .met file" in er.error


def test_set_weather_failcloses(reg, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("NASA POWER unreachable")
    sid = _open(monkeypatch, set_weather_web=boom)
    er = primitives.set_weather(sid, mode="point", lat=1.0, lon=2.0)
    assert er.ok is False and "set_weather failed" in er.error


def test_set_soil_ok(reg, monkeypatch):
    sid = _open(monkeypatch)
    er = primitives.set_soil(sid, lat=-33.0, lon=18.0)
    assert er.ok and reg.get(sid).edits[-1]["target"] == "soil"


def test_set_soil_needs_latlon(reg, monkeypatch):
    sid = _open(monkeypatch)
    assert primitives.set_soil(sid).ok is False


def test_save_model_ok(reg, monkeypatch, tmp_path):
    sid = _open(monkeypatch)
    out = primitives.save_model(sid, str(tmp_path / "out.apsimx"))
    assert out["ok"] and out["path"].endswith("out.apsimx")


def test_save_model_bad_extension(reg, monkeypatch, tmp_path):
    sid = _open(monkeypatch)
    out = primitives.save_model(sid, str(tmp_path / "out.txt"))
    assert out["ok"] is False and ".apsimx" in out["error"]


def test_save_model_outside_jail(reg, monkeypatch, tmp_path):
    sid = _open(monkeypatch)
    jail = tmp_path / "jail"
    jail.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(jail))
    out = primitives.save_model(sid, str(tmp_path / "out.apsimx"))
    assert out["ok"] is False and "outside" in out["error"]


def test_save_model_unknown_session(reg, monkeypatch, tmp_path):
    out = primitives.save_model("bad", str(tmp_path / "out.apsimx"))
    assert out["ok"] is False and "Unknown or expired" in out["error"]


# --- engine-gated: the whole loop against the real engine ------------------
@pytest.mark.engine
def test_engine_primitive_workflow_maize():
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    if primitives.engine.low_disk_volumes(primitives.engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB) - free space or lower it")
    cwd = os.getcwd()
    sid = None
    try:
        opened = primitives.open_model("Maize", "example")  # non-grain example, real REGISTRY
        assert opened.ok, opened.error
        sid = opened.session_id
        clock_path = next(p for p in opened.node_paths if "Clock" in p)
        assert primitives.edit(sid, clock_path, {"Start": "1990-01-01", "End": "1992-12-31"}).ok
        assert primitives.add_output(sid, ["[Soil].SoilWater.Drainage as drainage"]).ok
        run = primitives.run_model(sid)
        assert run.ok, run.error
        assert run.tables and run.run_id and run.provenance["edits"]
        tbl = run.tables[0]["name"]
        summ = primitives.read_output(sid, table=tbl, mode="summary")
        assert summ.ok and summ.summary and summ.elided is not None
        rows = primitives.read_output(sid, table=tbl, mode="rows", limit=5)
        assert rows.ok and rows.n_returned <= 5
    finally:
        if sid:
            primitives.close_model(sid)
        os.chdir(cwd)


@pytest.mark.engine
def test_engine_factorial_maize():
    """A real factorial through the primitive layer: open -> run_model(factors) ->
    read_output aggregates by treatment. Proves the ExperimentManager integration and that
    each factor becomes a groupable result column."""
    pytest.importorskip("apsimNGpy")
    pytest.importorskip("pandas")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    if primitives.engine.low_disk_volumes(primitives.engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB) - free space or lower it")
    cwd = os.getcwd()
    sid = None
    try:
        opened = primitives.open_model("Maize", "example")
        assert opened.ok, opened.error
        sid = opened.session_id
        run = primitives.run_model(sid, factors=[
            {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 150]},
            {"name": "Pop", "path": "[Sow using a variable rule].Script.Population", "values": [4, 8]},
        ])
        assert run.ok, run.error
        assert len(run.factors) == 2 and run.provenance["edits"]  # design logged as provenance
        tbl = run.tables[0]["name"]
        rows = primitives.read_output(sid, table=tbl, mode="rows", limit=500)
        assert rows.ok and "N" in [c["name"] for c in rows.columns]   # factor -> column
        agg = primitives.read_output(sid, table=tbl, mode="aggregate",
                                     group_by=["N"], agg={"Yield": "mean"})
        assert agg.ok and agg.rows and len(agg.rows) == 2   # one aggregated row per N level
    finally:
        if sid:
            primitives.close_model(sid)
        os.chdir(cwd)


# --- list_variables (pure) -------------------------------------------------
def test_list_variables_lists_members_filters_noise(reg, monkeypatch):
    sid = _open(monkeypatch, inspect_params_by_path=lambda m, path: {"Parameters": {
        "LAI": 3.1, "CoverGreen": 0.8, "Name": "Leaf", "Children": [], "Parent": None}})
    r = primitives.list_variables(sid, ".Simulations.Simulation.Field.Maize.Leaf")
    assert r.ok and r.variables == ["CoverGreen", "LAI"]     # sorted, noise dropped
    assert r.example == "[Leaf].CoverGreen"                  # paste-ready expression


def test_list_variables_requires_path(reg, monkeypatch):
    sid = _open(monkeypatch)
    assert primitives.list_variables(sid, "").ok is False


def test_list_variables_unknown_session(reg, monkeypatch):
    assert primitives.list_variables("nope", ".X").ok is False


# --- run_points (pure) -----------------------------------------------------
def test_engine_reduce():
    assert primitives.engine._reduce([1.0, 2.0, 3.0, 4.0], "mean") == 2.5
    assert primitives.engine._reduce([1.0, 2.0, 3.0, 4.0], "max") == 4.0
    assert primitives.engine._reduce([5.0, 9.0], "last") == 9.0
    assert primitives.engine._reduce([], "mean") is None
    assert primitives.engine._reduce([1.0], "bogus") is None


def test_run_points_validation():
    assert primitives.run_points("Maize", []).ok is False
    assert "non-empty" in primitives.run_points("Maize", []).error
    assert "too many" in primitives.run_points("Maize", [{"lat": 0, "lon": 0}] * 61).error
    assert "agg" in primitives.run_points("Maize", [{"lat": 0, "lon": 0}], agg="bogus").error
    assert "source_type" in primitives.run_points("Maize", [{"lat": 0, "lon": 0}], source_type="x").error


def test_run_points_happy(monkeypatch):
    fake = [{"label": "A", "lat": 42.0, "lon": -93.6, "Yield": 7000.0, "ok": True,
             "error": None, "n_rows": 5, "soil_ok": True},
            {"label": "B", "lat": 38.5, "lon": -98.4, "Yield": None, "ok": False,
             "error": "boom", "n_rows": 0, "soil_ok": False}]
    monkeypatch.setattr(primitives.engine, "run_points", lambda *a, **k: fake)
    r = primitives.run_points("Maize", [{"label": "A", "lat": 42, "lon": -93.6},
                                        {"label": "B", "lat": 38.5, "lon": -98.4}])
    assert r.ok is True and len(r.points) == 2 and r.points[0]["Yield"] == 7000.0
    assert r.provenance["weather_source"] == "NASA POWER"
    assert any("1/2 points ran" in n for n in r.notes)


def test_run_points_says_how_many_points_got_a_soilgrids_soil(monkeypatch):
    monkeypatch.setattr(primitives.engine, "run_points", lambda *a, **k: [
        {"label": "A", "lat": 0, "lon": 0, "Yield": 1.0, "ok": True, "soil_ok": False}])
    r = primitives.run_points("Maize", [{"lat": 0, "lon": 0}])
    assert "at 0/1 points" in r.provenance["soil_source"]


def test_run_points_all_failed_is_not_ok(monkeypatch):
    monkeypatch.setattr(primitives.engine, "run_points", lambda *a, **k: [
        {"label": "A", "lat": 0, "lon": 0, "Yield": None, "ok": False,
         "error": "x", "n_rows": 0, "soil_ok": False}])
    assert primitives.run_points("Maize", [{"lat": 0, "lon": 0}]).ok is False


@pytest.mark.engine
@pytest.mark.network
def test_engine_run_points_maize():
    """A real multi-site run: two points on one base model -> a mappable table. with_soil=False
    to skip the flaky ISRIC fetch and keep it fast."""
    pytest.importorskip("apsimNGpy")
    pytest.importorskip("pandas")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    if primitives.engine.low_disk_volumes(primitives.engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB)")
    cwd = os.getcwd()
    try:
        r = primitives.run_points(
            "Maize",
            [{"label": "Iowa", "lat": 42.03, "lon": -93.64},
             {"label": "Kansas", "lat": 38.5, "lon": -98.4}],
            variable="Yield", agg="mean", start=2016, end=2018, with_soil=False)
    finally:
        os.chdir(cwd)
    assert r.ok and len(r.points) == 2
    ran = [p for p in r.points if p["ok"]]
    assert ran and all(isinstance(p["Yield"], (int, float)) for p in ran)


@pytest.mark.engine
def test_engine_list_variables_maize():
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    if primitives.engine.low_disk_volumes(primitives.engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB)")
    cwd = os.getcwd()
    sid = None
    try:
        opened = primitives.open_model("Maize", "example")
        sid = opened.session_id
        phys = next(p for p in opened.node_paths if p.endswith("Physical"))
        r = primitives.list_variables(sid, phys)
        assert r.ok and "DUL" in r.variables   # a real variable name surfaced, not guessed
    finally:
        if sid:
            primitives.close_model(sid)
        os.chdir(cwd)
