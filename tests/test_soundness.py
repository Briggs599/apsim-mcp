"""Bugs found by the December 2026 soundness audit, one test each.

The first half fakes the engine as in test_results.py. The `engine` tests at the end check the
same things on real APSIM.
"""

from __future__ import annotations

import json
import os

import pytest

from apsim_mcp import engine, history, metfile, nresponse, primitives, server
from apsim_mcp.session import SessionRegistry
from test_results import FAKE_MODEL, N_FACTOR, _factorial_frame, _open_and_run, _wire, reg  # noqa: F401

pd = pytest.importorskip("pandas")


# --- inspect(node_type=...) reached eval() inside apsimNGpy --------------------------------
class _EvalModel:
    def inspect_model(self, model_type, fullpath=True):
        return [eval(model_type)]


@pytest.mark.parametrize("bad", ["Models.Clock and print('x')", "__import__('os').getcwd()",
                                 "Models.Clock\n", "", "Models..Clock", "Models.Clock()"])
def test_node_type_must_be_a_class_name(bad):
    with pytest.raises(ValueError, match="class name"):
        engine.list_of_type(_EvalModel(), bad)


def test_inspect_refuses_code_as_a_node_type(reg, monkeypatch, tmp_path):  # noqa: F811
    real = engine.list_of_type
    _wire(monkeypatch, load_model=lambda source, source_type="example": (_EvalModel(), "x"))
    monkeypatch.setattr(primitives.engine, "list_of_type", real)
    sid = primitives.open_model("Wheat").session_id
    marker = tmp_path / "marker"
    res = primitives.inspect(sid, node_type=f"Models.Clock or open({str(marker)!r}, 'w')")
    assert res.ok is False and "class name" in res.error and not marker.exists()


# --- a failed run must not change what the last good run returns ---------------------------
def test_failed_run_does_not_change_the_last_good_run(reg, monkeypatch, tmp_path):  # noqa: F811
    db = {"frame": pd.DataFrame({"Yield": [3000.0, 3200.0, 3400.0]})}
    sid = _open_and_run(
        monkeypatch, db["frame"], results_frame=lambda m, report_name=None: db["frame"].copy(),
        load_model=lambda source, source_type="example": (FAKE_MODEL, str(tmp_path)))

    def dies_half_way(m):
        db["frame"] = pd.DataFrame({"Yield": [100.0]})
        raise RuntimeError("weather ended")

    monkeypatch.setattr(primitives.engine, "run_model", dies_half_way)
    assert primitives.run_model(sid).ok is False
    for run_id in (None, "latest"):
        page = primitives.read_output(sid, run_id=run_id)
        assert page.ok and page.summary[0]["mean"] == 3200


# --- factors belong to one run -------------------------------------------------------------
def test_factors_do_not_leak_into_later_runs(reg, monkeypatch):  # noqa: F811
    sid = _open_and_run(monkeypatch, _factorial_frame(), factors=N_FACTOR)
    page = primitives.read_output(sid)
    assert [e["target"] for e in page.provenance["edits"]] == ["factor"]
    assert not any("made after this run" in n for n in page.notes)
    plain = primitives.run_model(sid)
    assert plain.provenance["edits"] == []
    primitives.edit(sid, "[Fert]", {"Amount": "120"})
    assert any(n.startswith("1 edit(s)") for n in primitives.read_output(sid).notes)


def test_one_at_a_time_factors_are_counted_and_described_as_such(reg, monkeypatch):  # noqa: F811
    factors = [{"name": "N", "path": "[F].Amount", "values": list(range(40))},
               {"name": "P", "path": "[S].Population", "values": list(range(20))}]
    assert "too large" in primitives._build_factor_specs(factors)[1]
    assert primitives._build_factor_specs(factors, permutation=False)[1] is None
    _wire(monkeypatch, _factorial_frame())
    sid = primitives.open_model("Wheat").session_id
    rm = primitives.run_model(sid, factors=N_FACTOR, permutation=False)
    assert "one at a time" in rm.notes[0] and "crossed" not in rm.notes[0]
    rm = primitives.run_model(sid, permutation=False, factors=[
        *N_FACTOR, {"name": "P", "path": "[S].Population", "values": [60, 90]}])
    assert any("model's own value" in n for n in rm.notes)


def test_each_factorial_gets_its_own_results_file(reg, monkeypatch):  # noqa: F811
    paths = []
    _wire(monkeypatch, _factorial_frame(),
          run_factorial=lambda base, specs, out_path, permutation=True: paths.append(out_path))
    sid = primitives.open_model("Wheat").session_id
    for _ in range(2):
        assert primitives.run_model(sid, factors=N_FACTOR).ok
    assert len(set(paths)) == 2


def test_a_factorial_says_when_it_varied_one_of_several_simulations(reg, monkeypatch):  # noqa: F811
    _wire(monkeypatch, _factorial_frame(), list_of_type=lambda m, t, fullpath=False: ["A", "B"])
    sid = primitives.open_model("Wheat").session_id
    assert "2 simulations" in primitives.run_model(sid, factors=N_FACTOR).notes[1]
    assert not any("simulations" in n for n in primitives.run_model(sid).notes)


# --- read_output(mode="aggregate") ---------------------------------------------------------
def test_aggregate_refuses_unknown_columns(reg, monkeypatch):  # noqa: F811
    sid = _open_and_run(monkeypatch, _factorial_frame(), factors=N_FACTOR)
    for kw in ({"group_by": ["N", "Cultivar"], "agg": {"Yield": "mean"}},
               {"group_by": ["N"], "agg": {"Yield": "mean", "Protein": "mean"}}):
        page = primitives.read_output(sid, mode="aggregate", **kw)
        assert page.ok is False and ("Cultivar" in page.error or "Protein" in page.error)


def test_sum_of_an_empty_column_is_not_zero(reg, monkeypatch):  # noqa: F811
    df = pd.DataFrame({"year": [1990, 1990, 1991], "rain": [1.0, 2.0, 3.0],
                       "runof": [None, None, None], "drain": [None, None, 4.0]})
    df["runof"] = df["runof"].astype(float)
    sid = _open_and_run(monkeypatch, df)
    page = primitives.read_output(sid, mode="aggregate", group_by=["year"],
                                  agg={"rain": "sum", "runof": "sum", "drain": "sum"})
    assert [r["rain"] for r in page.rows] == [3, 3]
    assert [r["runof"] for r in page.rows] == [None, None]
    assert [r["drain"] for r in page.rows] == [None, 4]
    assert any("missing values" in n and "runof" in n for n in page.notes)


# --- per-layer arrays ----------------------------------------------------------------------
def test_edit_needs_a_value_for_every_layer(reg, monkeypatch):  # noqa: F811
    done = []
    _wire(monkeypatch, inspect_params_by_path=lambda m, p: {"BD": [1.0, 1.1, 1.2],
                                                            "VariableNames": ["a", "b", "c"]},
          edit_by_path=lambda m, p, c, replace=False: done.append(c))
    sid = primitives.open_model("Wheat").session_id
    for bad in (1.6, [1.6], [1.6, 1.6]):
        er = primitives.edit(sid, "[Physical]", {"BD": bad}, replace=True)
        assert er.ok is False and "3 values" in er.error
    assert done == []
    assert primitives.edit(sid, "[Physical]", {"BD": [1.6, 1.6, 1.6]}).ok
    assert primitives.edit(sid, "[Report]", {"VariableNames": ["a"]}, replace=True).ok


def test_add_output_refuses_a_name_already_in_use(reg, monkeypatch):  # noqa: F811
    _wire(monkeypatch, list_of_type=lambda m, t, fullpath=False: ["Report"],
          inspect_params_by_path=lambda m, p: {"VariableNames": ["[Wheat].Grain.Protien as Pro"]})
    sid = primitives.open_model("Wheat").session_id
    er = primitives.add_output(sid, ["[Wheat].Grain.Protein as Pro"])
    assert er.ok is False and "already has a column named Pro" in er.error
    assert primitives.add_output(sid, ["[Wheat].Grain.Protein as Protein"]).ok


# --- sessions ------------------------------------------------------------------------------
def test_idle_time_counts_from_the_end_of_a_run(monkeypatch):
    now = {"t": 0.0}
    r = SessionRegistry(clock=lambda: now["t"], ttl_seconds=1800)
    monkeypatch.setattr(primitives, "REGISTRY", r)

    def slow(m):
        now["t"] += 2400
        return pd.DataFrame({"Yield": [1.0]})

    _wire(monkeypatch, run_model=slow)
    sid = primitives.open_model("Wheat").session_id
    assert primitives.run_model(sid).ok
    now["t"] += 600
    assert primitives.read_output(sid).ok


def test_save_model_waits_for_the_session():
    assert hasattr(primitives.save_model, "__wrapped__")
    assert not hasattr(primitives._check_point, "__wrapped__")


@pytest.mark.parametrize("relative", [False, True])
def test_saved_model_keeps_its_downloaded_weather(relative, reg, monkeypatch, tmp_path):  # noqa: F811
    scratch, out = tmp_path / "scratch", tmp_path / "out"
    (scratch / "weather").mkdir(parents=True)
    out.mkdir()
    met = scratch / "weather" / "nasa_1.met"
    met.write_text("met")

    def save(m, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"Children": [{"FileName": "weather/nasa_1.met" if relative else str(met)}, {"FileName": "%root%/a.met"}]}, f)
        return path

    _wire(monkeypatch, save_model_to=save,
          load_model=lambda source, source_type="example": (FAKE_MODEL, str(scratch)))
    sid = primitives.open_model("Wheat").session_id
    (out / "nasa_1.met").write_text("someone else's")
    res = primitives.save_model(sid, str(out / "keep.apsimx"))
    assert res["ok"] and "nasa_1_2.met" in res["note"]
    doc = json.loads((out / "keep.apsimx").read_text("utf-8"))
    assert [c["FileName"] for c in doc["Children"]] == ["nasa_1_2.met", "%root%/a.met"]
    assert (out / "nasa_1_2.met").read_text() == "met"
    assert (out / "nasa_1.met").read_text() == "someone else's"


# --- files ---------------------------------------------------------------------------------
def test_weather_factor_levels_obey_the_upload_folder(reg, monkeypatch, tmp_path):  # noqa: F811
    inside = tmp_path / "in"
    inside.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(inside))
    _wire(monkeypatch)
    sid = primitives.open_model("Wheat").session_id
    for level, ok in ((str(tmp_path / "secret.met"), False), ("%root%/../secret.met", False),
                      (str(inside / "mine.met"), True), ("%root%/mine.met", True)):
        rm = primitives.run_model(sid, factors=[{"path": "[Weather].FileName", "values": [level]}])
        assert rm.ok is ok, rm.error


def test_relative_weather_factor_levels_are_made_absolute(reg, monkeypatch, tmp_path):  # noqa: F811
    """APSIM runs the factorial from the scratch folder, so it would not find them."""
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(tmp_path))
    _wire(monkeypatch)
    sid = primitives.open_model("Wheat").session_id
    rm = primitives.run_model(sid, factors=[
        {"path": "[Weather].FileName", "values": ["dry.met", "%root%/wet.met"]}])
    assert rm.ok, rm.error
    dry = os.path.realpath(tmp_path / "dry.met")
    assert rm.factors[0]["spec"] == f"[Weather].FileName = {dry}, %root%/wet.met"


def test_http_checks_the_host_and_origin(monkeypatch):
    seen = {}

    class S:
        def run(self, **kw):
            seen.update(kw)

    monkeypatch.setattr(server, "build_server", S)
    monkeypatch.setattr(server, "_warm_engine", lambda: None)
    server.main(["--http", "--allowed-host", "a.example"])
    assert seen["host_origin_protection"] is True and seen["allowed_hosts"] == ["a.example"]


# --- weather -------------------------------------------------------------------------------
def test_fill_values_are_counted(tmp_path):
    p = tmp_path / "x.met"
    p.write_text("[weather.met.weather]\ntav = 20 (oC)\nyear day radn maxt mint rain\n"
                 "() () (MJ/m^2) (oC) (oC) (mm)\n1983 1 -999.0 30 15 0\n1984 1 20 30 15 -999\n"
                 "1984 2 20 30 -15 0\n")
    assert metfile.fill_value_days(str(p)) == {"radn": 1, "rain": 1}
    p.write_text("date radn maxt mint rain\n() (MJ/m^2) (oC) (oC) (mm)\n"
                 "1983-01-01 20 30 15 -999\n1984-01-01 20 NaN 15 0\n")
    assert metfile.fill_value_days(str(p)) == {"maxt": 1, "rain": 1}
    assert metfile.fill_value_days(str(p), (1984, 1984)) == {"maxt": 1}


# --- compare_runs --------------------------------------------------------------------------
def test_day_of_year_is_not_a_year():
    df = pd.DataFrame({"Clock.Today.DayOfYear": [300, 301],
                       "Clock.Today": ["1990-11-17", "1991-11-20"]})
    assert history._year_col(df) == "year" and df["year"].tolist() == [1990, 1991]


@pytest.mark.parametrize("name, values, key", [
    ("day_of_year", [300, 301], "year"), ("RainThisYear", [512.5, 640.0], "year"),
    ("harvest_year", ["1990", "1991"], "harvest_year")])
def test_only_years_are_used_as_the_year(name, values, key):
    df = pd.DataFrame({name: values, "Clock.Today": ["1990-11-17", "1991-11-20"]})
    assert history._year_col(df) == key


# --- n_response ----------------------------------------------------------------------------
def test_yield_still_rising_at_the_top_rate_is_not_a_plateau():
    # true curve: join at 240 kg N/ha, tested to 160
    rates = [0, 40, 80, 120, 160]
    ys = [5000 - 0.06 * (240 - r) ** 2 for r in rates]
    fit = nresponse.fit_curve("quadratic_plateau", rates, ys)
    assert not fit.reached and fit.agronomic_optimum() == 160
    assert fit.eonr(300, 1.0) == 160
    assert fit.join == pytest.approx(240, abs=1)


def test_one_rate_on_the_plateau_is_not_enough():
    fit = nresponse.fit_curve("linear_plateau", [0, 10, 20, 30, 40], [100, 200, 300, 400, 460])
    assert not fit.reached


def test_uneven_seasons_and_falling_yield_are_flagged():
    rows = [(y, r, 1000 + 20 * r - (0.12 * r * r)) for y in range(1990, 1996)
            for r in (0, 40, 80, 120, 160) if not (r == 160 and y < 1993)]
    df = pd.DataFrame(rows, columns=["year", "N", "Yield"])
    res = nresponse.analyse_frame(df, rate_column="N", yield_column="Yield",
                                  grain_price=300, n_price=1.5)
    assert any("Not every season" in n for n in res.notes)
    assert any("falls at the higher rates" in n for n in res.notes)


# --- the same on real APSIM ----------------------------------------------------------------
@pytest.fixture
def wheat():
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to run the real engine")
    cwd = os.getcwd()
    sid = primitives.open_model("Wheat").session_id
    assert primitives.edit(sid, _path(sid, "Models.Clock"),
                           {"Start": "1981-01-01", "End": "1985-12-31"}).ok
    yield sid
    primitives.close_model(sid)
    os.chdir(cwd)


def _path(sid, node_type):
    return engine.list_of_type(primitives.REGISTRY.get(sid).model, node_type, fullpath=True)[0]


@pytest.mark.engine
def test_engine_one_at_a_time_design(wheat):
    rm = primitives.run_model(wheat, permutation=False, factors=[
        {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 80, 160]},
        {"name": "P", "path": "[Sow using a variable rule].Script.Population",
         "values": [60, 90]}])
    assert rm.ok, rm.error
    page = primitives.read_output(wheat, mode="aggregate", group_by=["SimulationID"],
                                  agg={"Yield": "mean"})
    assert page.ok and len(page.rows) == 5, page.rows   # crossed would be 6, paired 2 or 3


def _rows_per_level(sid, rates):
    rm = primitives.run_model(sid, factors=[
        {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": rates}])
    assert rm.ok, rm.error
    page = primitives.read_output(sid, mode="aggregate", group_by=["N"], agg={"Yield": "count"})
    assert page.ok, page.error
    levels = {r["N"]: r["Yield"] for r in page.rows}
    assert rm.tables[0]["n_rows"] == sum(levels.values())
    return levels


@pytest.mark.engine
def test_engine_second_factorial_has_only_its_own_treatments(wheat):
    first = _rows_per_level(wheat, [0, 80, 160])
    assert sorted(first) == [0, 80, 160] and first[0] > 0, first
    second = _rows_per_level(wheat, [0, 50])
    assert sorted(second) == [0, 50] and second[0] == first[0], (first, second)


@pytest.mark.engine
def test_engine_range_with_another_level(wheat):
    assert sorted(_rows_per_level(wheat, ["0 to 100 step 50", 200])) == [0, 50, 100, 200]


@pytest.mark.engine
def test_engine_relative_weather_files_as_factor_levels(wheat, monkeypatch, tmp_path):
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(tmp_path))
    days = pd.date_range("1981-01-01", "1985-12-31")
    for name, rain in (("dry.met", 2), ("wet.met", 10)):
        (tmp_path / name).write_text(
            "[weather.met.weather]\nlatitude = -27.18 (DECIMAL DEGREES)\ntav = 18 (oC)\n"
            "amp = 14 (oC)\nyear day radn maxt mint rain\n() () (MJ/m^2) (oC) (oC) (mm)\n"
            + "".join(f"{d.year} {d.day_of_year} 18 25 10 {rain}\n" for d in days))
    assert primitives.add_output(wheat, ["[Weather].Rain as Rain"], events=["[Clock].EndOfDay"]).ok
    rm = primitives.run_model(wheat, factors=[
        {"name": "Met", "path": "[Weather].FileName", "values": ["dry.met", "wet.met"]}])
    assert rm.ok, rm.error
    page = primitives.read_output(wheat, mode="aggregate", group_by=["Met"], agg={"Rain": "mean"})
    assert page.ok, page.error
    assert {os.path.basename(r["Met"]): r["Rain"] for r in page.rows} == {"dry.met": 2, "wet.met": 10}


@pytest.mark.engine
def test_engine_factorial_varies_one_of_two_simulations(wheat):
    sid = primitives.open_model("AgPasture").session_id
    try:
        rm = primitives.run_model(sid, factors=[
            {"name": "Mass", "path": "[SurfaceOrganicMatter].InitialResidueMass",
             "values": [500, 1500]}])
        assert rm.ok, rm.error
        assert any("2 simulations" in n for n in rm.notes), rm.notes
        page = primitives.read_output(sid, mode="aggregate", group_by=["SimulationID", "Mass"],
                                      agg={"CheckpointID": "count"})
        assert page.ok, page.error
        assert len(page.rows) == 3 and {r["Mass"] for r in page.rows} == {500, 1500, None}, page.rows
    finally:
        primitives.close_model(sid)


@pytest.mark.engine
def test_engine_failed_run_keeps_the_last_results(wheat):
    assert primitives.run_model(wheat).ok
    before = primitives.read_output(wheat, mode="rows").rows
    primitives.edit(wheat, _path(wheat, "Models.Clock"), {"End": "2090-12-31"})
    assert primitives.run_model(wheat).ok is False
    assert primitives.read_output(wheat, mode="rows").rows == before


@pytest.mark.engine
def test_engine_saved_model_runs_after_the_session_closes(wheat, tmp_path):
    import shutil

    sess = primitives.REGISTRY.get(wheat)
    weather = _path(wheat, "Models.Climate.Weather")
    now = engine.inspect_params_by_path(sess.model, weather)
    name = str(now.get("Parameters", now)["FileName"])
    source = name if os.path.isfile(name) else None
    if source is None:
        bin_dir = os.environ["APSIM_BIN_PATH"]
        for up in (bin_dir, os.path.dirname(bin_dir), os.path.dirname(os.path.dirname(bin_dir))):
            tail = name.replace("%root%", "").lstrip("/\\")
            if os.path.isfile(os.path.join(up, tail)):
                source = os.path.join(up, tail)
                break
    assert source, name
    folder = os.path.join(sess.scratch_dir, "weather")
    os.makedirs(folder, exist_ok=True)
    met = shutil.copy(source, os.path.join(folder, "downloaded.met"))
    assert primitives.edit(wheat, weather, {"FileName": met}).ok
    first = primitives.run_model(wheat)
    assert first.ok, first.error
    want = primitives.read_output(wheat, mode="rows", select=["Yield"]).rows
    saved = primitives.save_model(wheat, str(tmp_path / "keep.apsimx"))
    doc = (tmp_path / "keep.apsimx").read_text("utf-8-sig")
    names = [line.strip() for line in doc.splitlines() if '"FileName"' in line]
    assert saved["ok"] and "downloaded.met" in saved["note"], (saved["note"], names)
    primitives.close_model(wheat)
    again = primitives.open_model(str(tmp_path / "keep.apsimx"), source_type="path")
    assert again.ok, again.error
    rm = primitives.run_model(again.session_id)
    assert rm.ok, rm.error
    assert primitives.read_output(again.session_id, mode="rows", select=["Yield"]).rows == want
    primitives.close_model(again.session_id)


@pytest.mark.engine
def test_engine_layer_count_is_checked(wheat):
    er = primitives.edit(wheat, _path(wheat, "Models.Soils.Physical"), {"BD": [1.6, 1.6]})
    assert er.ok is False and "one per layer" in er.error


# --- found by Claude while it took the evals -------------------------------------------------
def test_resample_honours_agg_and_leaves_empty_periods_null():
    import pandas as pd

    from apsim_mcp import frames

    f = pd.DataFrame({"Clock.Today": ["2001-01-01", "2001-01-02", "2001-03-01"],
                      "Rain": [3.0, 4.0, 5.0], "T": [10.0, 20.0, 30.0]})
    out = frames.resample(f, "Clock.Today", ["Rain", "T"], [], "MS", {"Rain": "sum"})
    assert out["Rain"].tolist()[0] == 7.0 and out["Rain"].isna().tolist() == [False, True, False]
    assert out["T"].tolist()[0] == 15.0
    assert frames.resample(f, "Clock.Today", ["Rain"], [], "MS")["Rain"].tolist()[0] == 3.5
    f["N"] = ["0", "0", "80"]
    split = frames.resample(f, "Clock.Today", ["Rain", "T"], ["N"], "MS", {"Rain": "sum"})
    assert split.columns.tolist() == ["N", "Clock.Today", "Rain", "T"]
    assert split[["Rain", "T"]].values.tolist() == [[7.0, 15.0], [5.0, 30.0]]


def test_reading_after_a_failed_run_says_the_rows_are_older(reg, monkeypatch, tmp_path):  # noqa: F811
    frame = pd.DataFrame({"Yield": [3000.0, 3200.0]})
    sid = _open_and_run(monkeypatch, frame,
                        load_model=lambda source, source_type="example": (FAKE_MODEL, str(tmp_path)))
    assert not any("FAILED" in n for n in primitives.read_output(sid).notes)
    good = primitives.engine.run_model

    def dies(m):
        raise RuntimeError("no weather")

    monkeypatch.setattr(primitives.engine, "run_model", dies)
    assert primitives.run_model(sid).ok is False
    assert "FAILED" in primitives.read_output(sid).notes[0]
    monkeypatch.setattr(primitives.engine, "run_model", good)
    assert primitives.run_model(sid).ok
    assert not any("FAILED" in n for n in primitives.read_output(sid).notes)
    assert primitives.run_model(sid, factors=[{"spec": "no levels"}]).ok is False
    assert "FAILED" in primitives.read_output(sid).notes[0]


def test_set_weather_refuses_a_file_that_is_not_met(reg, monkeypatch, tmp_path):  # noqa: F811
    attached = []
    _wire(monkeypatch, set_weather_met=lambda m, p: attached.append(p),
          clock_years=lambda m: (1900, 2000))
    monkeypatch.delenv("APSIM_MCP_UPLOAD_DIR", raising=False)
    sid = primitives.open_model("Wheat").session_id
    bad = tmp_path / "w.csv"
    bad.write_text("Clock.Today,Rain\n2001-01-01,3\n")
    res = primitives.set_weather(sid, mode="met_file", met_path=str(bad))
    assert res.ok is False and "not a readable .met" in res.error and not attached
    met = tmp_path / "w.met"
    met.write_text("[weather.met.weather]\nyear day radn maxt mint rain\n() () (MJ/m^2) (oC) (oC) (mm)\n"
                   + "".join(f"2003 {d} 20 30 15 0\n" for d in range(1, 366)))
    res = primitives.set_weather(sid, mode="met_file", met_path=str(met))
    assert res.ok and any("outside the file's years" in n for n in res.notes)
    assert not any("The file's days run" in n for n in res.notes)
    monkeypatch.setattr(primitives.engine, "clock_years", lambda m: (2003, 2003))
    met.write_text(met.read_text().split("2003 181 ")[0])
    res = primitives.set_weather(sid, mode="met_file", met_path=str(met))
    assert res.ok and any("from 2003-01-01 to 2003-06-29" in n for n in res.notes)
    met.write_text(met.read_text() + "2003 181 20 30 15 NaN\n")
    res = primitives.set_weather(sid, mode="met_file", met_path=str(met))
    assert res.ok is False and "rain on 1 day(s)" in res.error


class _FileModel:
    """Like apsimNGpy: run() writes ``path`` and the results database next to it."""

    def __init__(self, path):
        self.path, self.fail, self.results = str(path), False, "FRAME"

    def run(self, **kw):
        assert not os.path.exists(os.path.splitext(self.path)[0] + ".db"), "database used twice"
        for name in (self.path, os.path.splitext(self.path)[0] + ".db"):
            with open(name, "w") as fh:
                fh.write("x")
        if self.fail:
            raise RuntimeError("APSIM failed")


def test_every_run_gets_its_own_results_database(tmp_path):
    m = _FileModel(tmp_path / "model.apsimx")
    for fail in (False, False, True, False):
        m.fail = fail
        if fail:
            with pytest.raises(RuntimeError, match="APSIM failed"):
                engine.run_model(m)
        else:
            assert engine.run_model(m) == "FRAME"
        stem = os.path.splitext(os.path.basename(m.path))[0]
        assert sorted(os.listdir(tmp_path)) == [stem + ".apsimx", stem + ".db"]


@pytest.mark.engine
def test_engine_a_second_run_never_returns_the_first_ones_results():
    """On Sorghum this failed about half the time: APSIM's new rows were missed or unreadable."""
    def runs(plants):
        sid = primitives.open_model("Sorghum").session_id
        try:
            for path, change in ((_path(sid, "Models.Clock"), {"End": "1985-12-31"}),):
                assert primitives.edit(sid, path, change).ok
            sow = next(p for p in primitives.inspect(sid).node_paths if p.endswith(".SowingRule"))
            out = []
            for n in plants:
                assert primitives.edit(sid, sow, {"Density": n}).ok
                res = primitives.run_model(sid)
                assert res.ok, res.error
                page = primitives.read_output(sid, table="HarvestReport", mode="rows")
                out.append([r["Sorghum.Grain.Wt"] for r in page.rows])
            return out
        finally:
            primitives.close_model(sid)

    alone = {n: runs([n])[0] for n in (4, 6, 9)}
    assert alone[4] != alone[6] != alone[9]
    order = [4, 6, 9, 4, 9, 6]
    assert runs(order) == [alone[n] for n in order]
