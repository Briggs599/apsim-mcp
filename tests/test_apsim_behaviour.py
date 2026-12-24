"""What real APSIM does with input an AI model is likely to get slightly wrong.

The tool descriptions, the docs and the stand-in engine in evals/ all rely on these facts, so
they are checked here against APSIM itself. Run with `pytest -m engine`."""

from __future__ import annotations

import os

import pytest

from apsim_mcp import engine, primitives

pytestmark = pytest.mark.engine
SOW, FERT = "Sow using a variable rule", "Fertilise at sowing"


@pytest.fixture
def wheat():
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to run the real engine")
    cwd = os.getcwd()
    sid = primitives.open_model("Wheat").session_id
    assert _edit(sid, "Clock", Start="1990-01-01", End="1991-12-31").ok
    yield sid
    primitives.close_model(sid)
    os.chdir(cwd)


def _edit(sid, name, **changes):
    paths = engine.model_paths(primitives.REGISTRY.get(sid).model)
    path = next(p for p in paths if p.rsplit(".", 1)[-1] == name)
    return primitives.edit(sid, path, changes)


def _outcome(sid, variable, events=("[Clock].EndOfDay",)):
    """'refused' (add_output or the run failed), 'empty' (a column of nothing), or its values."""
    added = primitives.add_output(sid, [f"{variable} as Probe"], events=list(events))
    if not added.ok:
        return "refused", added.error
    run = primitives.run_model(sid)
    if not run.ok:
        return "refused", run.error
    page = primitives.read_output(sid, mode="rows", limit=1000)
    names = [c["name"] for c in page.columns if c["name"].startswith("Probe")]
    values = [r.get(n) for r in page.rows for n in names]
    if not any(v is not None and v == v for v in values):
        return "empty", f"{len(page.rows)} rows, columns {names}"
    return "values", {"columns": names, "rows": page.n_total_rows, "last": page.rows[-1]}


@pytest.mark.parametrize(("variable", "events", "want"), [
    ("[Weather].Rain", None, "values"),
    ("[Wheat].Grain.Protein", None, "values"),
    ("[Wheat].Grain.Protien", None, "refused"),
    ("[Weathr].Rain", None, "refused"),
    ("[SoilWater].Runoff", None, "values"),
    ("[Soil].SoilWater.SWmm", None, "values"),
    ("[Soil].SoilWater.PAWmm", None, "values"),
    ("sum([Soil].SoilWater.PAWmm)", None, "values"),
    ("sum of [Weather].Rain from 1-Apr to 31-Oct", ["31-Oct"], "values"),
    ("sum of [Weather].Rain from [Clock].StartOfYear to [Clock].Today", ["[Clock].EndOfYear"], "values"),
    ("sum of [Weather].Rain from [Wheat].Sowing to [Wheat].Harvesting", ["[Wheat].Harvesting"], "values"),
    ("mean of [Weather].Radn from [Clock].StartOfYear to [Clock].EndOfYear", ["[Clock].EndOfYear"], "values"),
    ("[Clock].Today", ["[Wheat].Sowing"], "values"),
    ("[Weather].Rain", ["[Clock].EndOfDayy"], "refused"),
    ("[Weather].Rain", ["[Nope].Thing"], "refused"),
])
def test_report_lines(wheat, variable, events, want):
    got, detail = _outcome(wheat, variable, events or ["[Clock].EndOfDay"])
    assert got == want, detail


@pytest.mark.parametrize(("path", "ok"), [
    (f"[{FERT}].Script.Amount", True), (f"[{FERT}].Amount", False),
    ("[Physical].DUL[5]", True)])
def test_factor_paths(wheat, path, ok):
    values = [0.45, 0.46] if "DUL" in path else [0, 100]
    rm = primitives.run_model(wheat, factors=[{"name": "F", "path": path, "values": values}])
    assert rm.ok is ok, (rm.error, [t["columns"] for t in rm.tables])


@pytest.mark.parametrize("date", ["1 May", "1/May", "1-May", "1-may"])
def test_sowing_date_formats(wheat, date):
    assert _edit(wheat, SOW, StartDate=date).ok
    rm = primitives.run_model(wheat)
    assert rm.ok, rm.error


def test_dul_above_saturation_is_refused(wheat):
    paths = engine.model_paths(primitives.REGISTRY.get(wheat).model)
    path = next(p for p in paths if p.endswith(".Physical"))
    info = engine.inspect_params_by_path(primitives.REGISTRY.get(wheat).model, path)
    dul = list(info.get("Parameters", info)["DUL"])
    dul[4] = 0.70
    edited = _edit(wheat, "Physical", DUL=dul)
    rm = primitives.run_model(wheat) if edited.ok else edited
    assert rm.ok is False, "ran"


def test_unknown_cultivar_is_refused_when_it_runs(wheat):
    assert _edit(wheat, SOW, CultivarName="Hartogg").ok
    rm = primitives.run_model(wheat)
    assert rm.ok is False


def test_a_bad_report_line_can_be_repaired(wheat):
    assert primitives.add_output(wheat, ["[Wheat].Grain.Protien as Pro"]).ok
    assert primitives.run_model(wheat).ok is False
    model = primitives.REGISTRY.get(wheat).model
    path = next(p for p in engine.model_paths(model) if p.endswith(".Report"))
    lines = primitives.inspect(wheat, path=path).parameters["VariableNames"]
    fixed = [v.replace("Protien", "Protein") for v in lines]
    assert primitives.edit(wheat, path, {"VariableNames": fixed}, replace=True).ok
    assert primitives.inspect(wheat, path=path).parameters["VariableNames"] == fixed
    rm = primitives.run_model(wheat)
    assert rm.ok, rm.error


def test_a_csv_of_scaled_rain_is_not_weather(wheat, tmp_path):
    """There is no way to scale the rain: an exported table is refused as a weather file."""
    assert primitives.add_output(
        wheat, ["[Weather].Radn as radn", "[Weather].MaxT as maxt", "[Weather].MinT as mint",
                "[Weather].Rain*0.8 as rain", "[Clock].Today.Year as year",
                "[Clock].Today.DayOfYear as day"], events=["[Clock].EndOfDay"]).ok
    assert primitives.run_model(wheat).ok
    path = str(tmp_path / "drier.csv")
    page = primitives.read_output(wheat, to_file=path)
    assert page.ok, page.error
    sid = primitives.open_model("Wheat").session_id
    assert _edit(sid, "Clock", Start="1990-01-01", End="1991-12-31").ok
    er = primitives.set_weather(sid, mode="met_file", met_path=path)
    rm = primitives.run_model(sid) if er.ok else None
    primitives.close_model(sid)
    assert not er.ok or not rm.ok, "ran"
