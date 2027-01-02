"""What real APSIM does with input an AI model is likely to get slightly wrong.

The tool descriptions, the docs and the stand-in engine in evals/ all rely on these facts, so
they are checked here against APSIM itself. Run with `pytest -m engine`."""

from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from apsim_mcp import engine, primitives, ssurgo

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


def test_a_bad_report_event_can_be_repaired(wheat):
    """docs/troubleshooting.md says to call add_output again with the right events."""
    assert primitives.add_output(wheat, ["[Weather].Rain as rain"], events=["[Clock].EndOfDayy"]).ok
    assert primitives.run_model(wheat).ok is False
    assert primitives.add_output(wheat, ["[Weather].Rain as rain"], events=["[Clock].EndOfDay"]).ok
    rm = primitives.run_model(wheat)
    assert rm.ok, rm.error
    assert rm.tables[0]["n_rows"] == 730


@pytest.mark.parametrize("second", ["Report", "SecondReport"])
def test_reports_in_a_file_with_two_simulations(wheat, tmp_path, second):
    """apsimNGpy finds a report by name in every simulation. The server must change only the one
    asked for, and cope when a simulation has no report of that name."""
    source = next(e["path"] for e in engine.list_examples() if e["name"] == "Wheat")
    with open(source, encoding="utf-8-sig") as f:
        tree = json.load(f)
    first = next(c for c in tree["Children"] if c["$type"].startswith("Models.Core.Simulation,"))
    clock = next(c for c in first["Children"] if c["$type"].startswith("Models.Clock,"))
    clock.update(Start="1990-01-01T00:00:00", End="1991-12-31T00:00:00")
    other = copy.deepcopy(first)
    other["Name"] = "Second"
    field = next(c for c in other["Children"] if c["Name"] == "Field")
    next(c for c in field["Children"] if c["Name"] == "Report")["Name"] = second
    tree["Children"].append(other)
    path = tmp_path / "two.apsimx"
    path.write_text(json.dumps(tree), encoding="utf-8")

    opened = primitives.open_model(str(path), "path")
    assert opened.ok, opened.error
    sid = opened.session_id
    try:
        a = f".Simulations.{first['Name']}.Field.Report"
        b = f".Simulations.Second.Field.{second}"

        def lines(report):
            info = primitives.inspect(sid, path=report)
            assert info.ok, info.error
            return info.parameters["VariableNames"]

        before = lines(a)
        mine = ["[Clock].Today", "[Weather].MaxT as Hot"]
        er = primitives.edit(sid, b, {"VariableNames": mine}, replace=True)
        assert er.ok, er.error
        assert (lines(a), lines(b)) == (before, mine)
        er = primitives.add_output(sid, ["[Weather].Rain as Wet"], report_name=second)
        assert er.ok, er.error
        assert lines(b) == [*mine, "[Weather].Rain as Wet"]
        assert lines(a) == (before + ["[Weather].Rain as Wet"] if second == "Report" else before)
        rm = primitives.run_model(sid)
        assert rm.ok, rm.error
        table = next(t for t in rm.tables if t["name"] == second)
        assert {"Hot", "Wet"} <= set(table["columns"])
    finally:
        primitives.close_model(sid)


def test_weather_files_beside_the_model_work_as_factor_levels(wheat, tmp_path):
    """The factorial runs from the scratch folder, where a bare file name is not found."""
    source = next(e["path"] for e in engine.list_examples() if e["name"] == "Wheat")
    shutil.copy(source, tmp_path / "mine.apsimx")
    met = next(Path(engine.examples_dir()).rglob("*Dalby.met"))
    for name in ("dry.met", "wet.met"):
        shutil.copy(met, tmp_path / name)
    sid = primitives.open_model(str(tmp_path / "mine.apsimx"), "path").session_id
    try:
        assert _edit(sid, "Clock", Start="1990-01-01", End="1991-12-31").ok
        rm = primitives.run_model(sid, factors=[
            {"name": "Met", "path": "[Weather].FileName", "values": ["dry.met", "wet.met"]}])
        assert rm.ok, rm.error
    finally:
        primitives.close_model(sid)


def test_a_clock_without_dates_runs_over_the_weather_file(wheat):
    """The Sorghum example has no dates. inspect and list_variables say so, and that it runs."""
    sid = primitives.open_model("Sorghum").session_id
    try:
        clock = next(p for p in engine.model_paths(primitives.REGISTRY.get(sid).model)
                     if p.endswith(".Clock"))
        for got in (primitives.inspect(sid, path=clock), primitives.list_variables(sid, clock)):
            assert got.ok is False and "no date set" in got.error
        rm = primitives.run_model(sid)
        assert rm.ok, rm.error
    finally:
        primitives.close_model(sid)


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


def test_canola_reports_daily_until_it_is_told_to_report_at_harvest(wheat):
    """The yield_at_locations prompt says so: run_points would average every day of the run."""
    sid = primitives.open_model("Canola").session_id
    try:
        daily = primitives.run_model(sid)
        assert daily.ok, daily.error
        assert daily.tables[0]["n_rows"] > 1000
        assert primitives.add_output(sid, ["[Canola].Grain.Total.Wt*10 as Yield"],
                                     events=["[Canola].Harvesting"]).ok
        rm = primitives.run_model(sid)
        assert rm.ok, rm.error
        rows = primitives.read_output(sid, mode="rows").rows
        assert 1 <= len(rows) <= 4 and max(r["Yield"] for r in rows) > 300, rows
    finally:
        primitives.close_model(sid)


# Made-up SoilGrids values for its five depth bands, in the units its service uses.
BANDS = {"soc": [300, 200, 140, 80, 50], "clay": [250, 270, 300, 330, 320],
         "sand": [200, 190, 180, 180, 200], "silt": [550, 540, 520, 490, 480],
         "bdod": [125, 135, 142, 148, 152], "wv0033": [330, 325, 320, 325, 320],
         "wv1500": [150, 155, 170, 190, 185], "phh2o": [62, 62, 64, 67, 70],
         "cec": [200] * 5, "nitrogen": [200] * 5}


@pytest.fixture
def soilgrids(wheat, monkeypatch):
    """The SoilGrids download replaced by BANDS. Everything after it is the real code."""
    from apsimNGpy.soils import soilgrid

    def reply(**query):
        data = [[{"depth": d, "value": float(v), "name": p}
                 for d, v in zip(query["depth"], BANDS[p], strict=True)] for p in query["property"]]
        return data, {"geometry": {"coordinates": [query["lon"], query["lat"]]}}

    monkeypatch.setattr(soilgrid, "get_soil_grid_by_lonlat", reply)


def _soil_arrays(sid):
    """{'Physical.DUL': [...], ...} read from the live model."""
    model = primitives.REGISTRY.get(sid).model
    wanted = {"Physical": ("Thickness", "BD", "DUL", "KS", "ParticleSizeClay", "ParticleSizeSand",
                           "ParticleSizeSilt"),
              "Organic": ("Thickness", "Carbon", "FBiom", "FInert"),
              "Water": ("Thickness", "InitialValues")}
    return {f"{kind}.{prop}": engine._floats(getattr(engine.node_at(
                model, engine.list_of_type(model, f"Models.Soils.{kind}", fullpath=True)[0]), prop))
            for kind, props in wanted.items() for prop in props}


def test_a_soilgrids_soil_reaches_apsim_whole(wheat, soilgrids):
    """apsimNGpy drops FBiom, clay, sand and silt, which left the old soil's seven FBiom values
    on six layers. APSIM then started with no microbial carbon and said nothing."""
    er = primitives.set_soil(wheat, lat=-27.3, lon=151.2)
    assert er.ok, er.error
    soil = _soil_arrays(wheat)
    assert {k: len(v or []) for k, v in soil.items()} == dict.fromkeys(soil, 6), soil
    for prop, want in {"Physical.ParticleSizeClay": [26, 28.5, 31.5, 33, 32, 32],
                       "Physical.ParticleSizeSand": [19.5, 18.5, 18, 18, 20, 20],
                       "Physical.ParticleSizeSilt": [54.5, 53, 50.5, 49, 48, 48],
                       "Organic.Carbon": [2.5, 1.7, 1.1, 0.8, 0.5, 0.5]}.items():
        assert soil[prop] == pytest.approx(want), (prop, soil)
    assert soil["Organic.FBiom"][0] == pytest.approx(0.04), soil
    assert min(soil["Physical.KS"]) > 10 and max(soil["Physical.KS"]) < 999, soil

    # The pool as APSIM's Nutrient model defines it, in kg/ha: active carbon x FBiom / (1 + FBiom).
    want = sum(c * 100 * bd * t * (1 - inert) * f / (1 + f) for c, bd, t, inert, f in zip(
        soil["Organic.Carbon"], soil["Physical.BD"], soil["Physical.Thickness"],
        soil["Organic.FInert"], soil["Organic.FBiom"], strict=True))
    got, detail = _outcome(wheat, "sum([Nutrient].Microbial.C)")
    assert got == "values", detail
    first = primitives.read_output(wheat, mode="rows", limit=1).rows[0]
    assert first["Probe"] == pytest.approx(want, rel=0.25), (want, first, detail, soil)


# The US soil survey's reply for a made-up soil that is 1 m deep.
SSURGO_ROW = {"mukey": "1", "muname": "Test", "areasymbol": "IA001", "areaname": "Test",
              "cokey": "1", "compname": "Test", "comppct_r": "90", "majcompflag": "Yes",
              "taxorder": "Mollisols", "taxsubgrp": "", "hydgrp": "B", "hzname": "Ap",
              "hzdept_r": "0", "hzdepb_r": "100", "dbthirdbar_r": "1.35", "wthirdbar_r": "28",
              "wfifteenbar_r": "14", "wsatiated_r": "45", "ksat_r": "9", "om_r": "3",
              "sandtotal_r": "40", "silttotal_r": "40", "claytotal_r": "20",
              "ph1to1h2o_r": "6.5", "cec7_r": "15", "ec_r": "0"}


@pytest.mark.parametrize("source", ["isric", "ssurgo"])
def test_a_soil_shallower_than_the_layer_structure(wheat, soilgrids, monkeypatch, tmp_path, source):
    """Wheat with a LayerStructure down to 1.3 m, and soils that stop at 1 m. APSIM will not run
    that, so set_soil refuses it and changes nothing."""
    monkeypatch.setattr(ssurgo, "run_query", lambda sql: json.dumps(
        {"Table": [list(SSURGO_ROW), list(SSURGO_ROW.values())]}))
    example = next(e["path"] for e in engine.list_examples() if e["name"] == "Wheat")
    with open(example, encoding="utf-8-sig") as f:
        tree = json.load(f)
    nodes = [tree]
    for node in nodes:  # grows as it goes, so this visits every node
        nodes.extend(node.get("Children") or [])
        if node["$type"].startswith("Models.Clock,"):
            node.update(Start="1990-01-01T00:00:00", End="1991-12-31T00:00:00")
    soil = next(n for n in nodes if n["$type"].startswith("Models.Soils.Soil,"))
    soil["Children"].append({
        "$type": "Models.Soils.LayerStructure, Models", "Name": "LayerStructure",
        "Thickness": [150.0, 150.0, 250.0, 250.0, 250.0, 250.0], "ResourceName": None,
        "Children": [], "Enabled": True, "ReadOnly": False})
    path = tmp_path / "layers.apsimx"
    path.write_text(json.dumps(tree), encoding="utf-8")
    opened = primitives.open_model(str(path), "path")
    assert opened.ok, opened.error
    sid = opened.session_id
    try:
        rm = primitives.run_model(sid)
        assert rm.ok, rm.error  # the layers themselves are fine
        before = repr(_soil_arrays(sid))  # as text, because blank layers are NaN
        er = primitives.set_soil(sid, lat=42.0, lon=-93.6, source=source)
        assert er.ok is False and "but this soil stops at 1000 mm" in er.error, (er, before)
        after = repr(_soil_arrays(sid))
        assert after == before, (before, after)
        assert primitives.REGISTRY.get(sid).edits == []

        # Without the check: what APSIM itself does with such a soil.
        monkeypatch.setattr(engine, "_check_layer_structure", lambda *a: None)
        er = primitives.set_soil(sid, lat=42.0, lon=-93.6, source=source)
        assert er.ok, er.error
        rm = primitives.run_model(sid)
        assert rm.ok is False and "deeper than" in rm.error, (rm.ok, rm.error, _soil_arrays(sid))
    finally:
        primitives.close_model(sid)
