"""Downloaded weather and soil: correct data, honestly reported. No engine needed.

Fakes copy apsimNGpy 1.5.6's real method signatures, and the SoilGrids fake reproduces
its fixed-point bug, so these tests fail if the bug comes back through our code.

Bugs B7, B8, B14, B15, B16 and B17 were first reported in the Mage4564/apsim-mcp fork.
"""

from __future__ import annotations

import datetime as dt
import os
import sys
import types

import pytest

from apsim_mcp import engine, primitives
from apsim_mcp.session import SessionRegistry

_MISSING = object()  # stands in for apsimNGpy's MissingOption

DALBY = (-27.18, 151.26)
# Cropping land on the Darling Downs around Dalby (the town itself is masked in SoilGrids).
DALBY_FARMS = [(-27.05, 151.15), (-27.30, 151.10), (-26.96, 151.30)]
IOWA = (42.0, -92.5)  # apsimNGpy's module default in soils/soilgrid.py


# --- weather fake -----------------------------------------------------------
_APSIMNGPY_MET = """!site: Not stated
latitude = {lat}
longitude = {lon}
tav =20.0
amp =12.0
year day radn maxt mint rain
() () (MJ/m2/day) (oC) (oC) (mm)
"""


def _write_met(path: str, lonlat, start: int, end: int) -> None:
    """Write what apsimNGpy's get_met_nasa_power writes: Jan warmest (28 oC mean), Jul
    coldest (12), 12 oC daily range. Its own header says amp = 12; APSIM's amp is 16."""
    import math

    rows = [_APSIMNGPY_MET.format(lat=lonlat[1], lon=lonlat[0])]
    for y in range(start, end + 1):
        d = dt.date(y, 1, 1)
        while d.year == y:
            t = 20.0 + 8.0 * math.cos(2 * math.pi * (d.month - 1) / 12)
            rows.append(f"{y} {d.timetuple().tm_yday} 20.0 {t + 6} {t - 6} 0.0\n")
            d += dt.timedelta(days=1)
    with open(path, "w") as f:
        f.writelines(rows)


class FakeWeatherModel:
    """The weather/clock surface of apsimNGpy's ApsimModel, with real signatures."""

    def __init__(self, clock=(dt.datetime(1990, 1, 1), dt.datetime(2000, 12, 31)),
                 clocks=("Clock",), edit_raises=None):
        self.clock = clock
        self.clocks = list(clocks)
        self.edit_raises = edit_raises
        self.weather_calls: list[dict] = []
        self.clock_edits: list[dict] = []

    # apsimNGpy/core/core.py: start and end are required positionals.
    def get_weather_from_web(self, lonlat: tuple, start: int, end: int,
                             simulations=_MISSING, source="nasa", filename=None):
        name = filename or f"model_{source}_{start}_{end}.met"
        self.weather_calls.append({"lonlat": lonlat, "start": start, "end": end,
                                   "source": source, "filename": name})
        _write_met(name, lonlat, start, end)

    def inspect_model(self, model_type, fullpath=True, scope=_MISSING):
        return list(self.clocks) if model_type == "Models.Clock" else []

    def inspect_model_parameters(self, model_type, model_name, simulations=_MISSING,
                                 parameters="all", exclude=None, **kwargs):
        return {"Start": self.clock[0], "End": self.clock[1], "Name": model_name}

    def edit_model(self, model_type, model_name, simulations="all", exclude=None,
                   verbose=False, clear_old=False, **kwargs):
        if self.edit_raises:
            raise self.edit_raises
        self.clock_edits.append({"model_name": model_name, **kwargs})


# --- B7: years ---------------------------------------------------------------
def test_point_weather_without_years_uses_clock_years(tmp_path):
    m = FakeWeatherModel()
    info = engine.set_weather_web(m, *DALBY, out_dir=str(tmp_path))
    call = m.weather_calls[0]
    assert (call["start"], call["end"]) == (1990, 2000)
    assert isinstance(call["start"], int) and isinstance(call["end"], int)
    assert call["lonlat"] == (DALBY[1], DALBY[0])            # apsimNGpy wants (lon, lat)
    assert info["years_from"] == "clock" and info["clock_aligned"] is None
    assert m.clock_edits == []                               # the user's Clock is left alone


def test_point_weather_with_years_aligns_clock(tmp_path):
    m = FakeWeatherModel()
    info = engine.set_weather_web(m, *DALBY, start=2015, end=2018, out_dir=str(tmp_path))
    assert (m.weather_calls[0]["start"], m.weather_calls[0]["end"]) == (2015, 2018)
    assert info["clock_aligned"] is True
    assert m.clock_edits == [{"model_name": "Clock", "Start": "2015-01-01", "End": "2018-12-31"}]


@pytest.mark.parametrize("start,end", [(2015, None), (None, 2018)])
def test_point_weather_needs_both_years_or_neither(tmp_path, start, end):
    m = FakeWeatherModel()
    with pytest.raises(ValueError, match="both start and end"):
        engine.set_weather_web(m, *DALBY, start=start, end=end, out_dir=str(tmp_path))
    assert m.weather_calls == []


def test_point_weather_start_after_end(tmp_path):
    with pytest.raises(ValueError, match="after"):
        engine.set_weather_web(FakeWeatherModel(), *DALBY, start=2020, end=2010,
                               out_dir=str(tmp_path))


def test_point_weather_refuses_years_before_power_starts(tmp_path):
    # The Wheat example's Clock starts in 1900; POWER's solar radiation starts in 1984.
    m = FakeWeatherModel(clock=(dt.datetime(1900, 1, 1), dt.datetime(2000, 12, 31)))
    with pytest.raises(ValueError, match=r"only from 1984; the model's Clock runs 1900-2000"):
        engine.set_weather_web(m, *DALBY, out_dir=str(tmp_path))
    with pytest.raises(ValueError, match="only from 1984; you asked for 1975-1990"):
        engine.set_weather_web(m, *DALBY, start=1975, end=1990, out_dir=str(tmp_path))
    assert m.weather_calls == [] and m.clock_edits == []   # no request, run period unchanged


def test_point_weather_refuses_years_not_yet_complete(tmp_path):
    this_year = dt.date.today().year
    m = FakeWeatherModel()
    with pytest.raises(ValueError, match=f"only up to {this_year - 1}"):
        engine.set_weather_web(m, *DALBY, start=2010, end=this_year, out_dir=str(tmp_path))
    assert m.weather_calls == []


def test_power_error_reply_names_the_source_and_point(tmp_path):
    class Refused(FakeWeatherModel):
        def get_weather_from_web(self, *a, **k):
            raise KeyError("properties")   # what apsimNGpy does with POWER's error JSON

    with pytest.raises(RuntimeError, match=r"NASA POWER returned an error for \(-27.18, "
                                           r"151.26\) 1990-2000: KeyError.*error reply"):
        engine.set_weather_web(Refused(), *DALBY, out_dir=str(tmp_path))


class GappyWeatherModel(FakeWeatherModel):
    """Attaches the download as apsimNGpy does, and POWER has one day without radiation."""

    def __init__(self):
        super().__init__()
        self.weather = types.SimpleNamespace(FileName="%root%/Examples/WeatherFiles/Dalby.met")
        self.Simulations = types.SimpleNamespace(FindByPath=lambda path: self.weather)

    def inspect_model(self, model_type, fullpath=True, scope=_MISSING):
        if model_type == "Models.Climate.Weather":
            return [".Simulations.Simulation.Weather"]
        return super().inspect_model(model_type, fullpath)

    def get_weather_from_web(self, lonlat, start, end, simulations=_MISSING, source="nasa",
                             filename=None):
        super().get_weather_from_web(lonlat, start, end, source=source, filename=filename)
        with open(filename) as f:
            text = f.read()
        with open(filename, "w") as f:
            f.write(text.replace(f"{end} 365 20.0", f"{end} 365 -999"))
        self.weather.FileName = filename


def test_refused_download_does_not_stay_attached(tmp_path):
    m = GappyWeatherModel()
    with pytest.raises(RuntimeError, match=r"radn on 1 day.*The model keeps the weather it had\."):
        engine.set_weather_web(m, *DALBY, out_dir=str(tmp_path))
    assert m.weather.FileName == "%root%/Examples/WeatherFiles/Dalby.met"


def test_refused_download_says_so_when_the_old_weather_cannot_be_put_back(tmp_path):
    m = GappyWeatherModel()
    m.Simulations = None   # the nodes can't be reached
    with pytest.raises(engine.WeatherNotRestored, match="now points at that unusable file"):
        engine.set_weather_web(m, *DALBY, out_dir=str(tmp_path))


def test_set_weather_tool_explains_the_1984_limit(monkeypatch, tmp_path):
    reg = SessionRegistry()
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    m = FakeWeatherModel(clock=(dt.datetime(1900, 1, 1), dt.datetime(2000, 12, 31)))
    sid = reg.open(m, "Wheat", str(tmp_path)).id
    er = primitives.set_weather(sid, lat=DALBY[0], lon=DALBY[1])
    assert not er.ok
    assert "NASA POWER has solar radiation only from 1984" in er.error
    assert "start=1990, end=2020" in er.error
    assert m.weather_calls == []


def test_point_weather_without_years_or_clock_says_what_to_do(tmp_path):
    with pytest.raises(ValueError, match="pass start and end"):
        engine.set_weather_web(FakeWeatherModel(clocks=()), *DALBY, out_dir=str(tmp_path))


@pytest.mark.parametrize("value,year", [
    (dt.datetime(1990, 1, 1), 1990),
    (dt.date(2001, 5, 3), 2001),
    ("1985-01-01T00:00:00", 1985),
    (types.SimpleNamespace(Year=1977), 1977),   # a .NET DateTime through pythonnet
    (None, None),
    ("soon", None),
])
def test_year_of(value, year):
    assert engine._year_of(value) == year


def test_clock_years_widest_span():
    m = FakeWeatherModel(clocks=("A", "B"))
    spans = {"A": ("1990-01-01", "1995-12-31"), "B": ("1988-06-01", "2001-03-01")}
    m.inspect_model_parameters = lambda model_type, model_name, **k: {
        "Start": spans[model_name][0], "End": spans[model_name][1]}
    assert engine.clock_years(m) == (1988, 2001)


# --- B8: one file per download, inside the session scratch -------------------
def test_each_download_gets_its_own_file_in_scratch(tmp_path):
    m = FakeWeatherModel()
    a = engine.set_weather_web(m, *DALBY, start=2015, end=2018, out_dir=str(tmp_path / "s1"))
    b = engine.set_weather_web(m, 42.03, -93.64, start=2015, end=2018,
                               out_dir=str(tmp_path / "s1"))
    c = engine.set_weather_web(m, *DALBY, start=2015, end=2018, out_dir=str(tmp_path / "s1"))
    paths = [a["path"], b["path"], c["path"]]
    assert len(set(paths)) == 3   # same site and years again still gets a fresh file,
    # so apsimNGpy's lru_cache (keyed on the file name) can't return another site's weather
    for p, call in zip(paths, m.weather_calls, strict=True):
        assert call["filename"] == p and os.path.isabs(p)
        assert os.path.dirname(p) == str(tmp_path / "s1" / "weather")
        assert os.path.isfile(p)


# --- B14: tav/amp ------------------------------------------------------------
def test_downloaded_met_gets_apsim_tav_amp(tmp_path):
    info = engine.set_weather_web(FakeWeatherModel(), *DALBY, start=2015, end=2016,
                                  out_dir=str(tmp_path))
    assert (info["tav"], info["amp"]) == (20.0, 16.0)
    with open(info["path"]) as f:
        text = f.read()
    assert "amp = 16.00 (oC)" in text and "amp =12.0" not in text


# --- N18: clock alignment failure is reported --------------------------------
def test_clock_alignment_failure_is_reported(tmp_path):
    m = FakeWeatherModel(edit_raises=RuntimeError("Clock is locked"))
    info = engine.set_weather_web(m, *DALBY, start=2015, end=2018, out_dir=str(tmp_path))
    assert info["clock_aligned"] is False and "Clock is locked" in info["clock_error"]


def test_no_clock_node_is_reported(tmp_path):
    m = FakeWeatherModel(clocks=())
    info = engine.set_weather_web(m, *DALBY, start=2015, end=2018, out_dir=str(tmp_path))
    assert info["clock_aligned"] is False and "no Clock" in info["clock_error"]


# --- primitives: set_weather / set_soil / provenance (O1) -------------------
@pytest.fixture
def sess(monkeypatch, tmp_path):
    reg = SessionRegistry()
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    s = reg.open(object(), "Wheat", str(scratch))
    return s


def test_set_weather_records_provenance(sess, monkeypatch):
    seen = {}

    def fake(m, lat, lon, start=None, end=None, source="nasa", out_dir=None):
        seen.update(out_dir=out_dir, start=start, end=end)
        return {"path": "/x.met", "start": 1990, "end": 2020, "years_from": "request",
                "clock_aligned": True, "clock_error": None, "tav": 19.6, "amp": 13.1}

    monkeypatch.setattr(primitives.engine, "set_weather_web", fake)
    er = primitives.set_weather(sess.id, lat=DALBY[0], lon=DALBY[1], start=1990, end=2020)
    assert er.ok and seen["out_dir"] == sess.scratch_dir
    prov = primitives._provenance(sess)
    assert prov["weather_source"] == "NASA POWER at (-27.18, 151.26)"
    assert prov["weather_years"] == "1990-2020"
    assert er.applied[0]["tav"] == 19.6 and er.applied[0]["amp"] == 13.1
    assert any("Clock set to run over 1990-2020" in n for n in er.notes)


def test_set_weather_reports_clock_years_when_none_given(sess, monkeypatch):
    monkeypatch.setattr(primitives.engine, "set_weather_web", lambda *a, **k: {
        "start": 1990, "end": 2000, "years_from": "clock", "clock_aligned": None,
        "tav": 20.0, "amp": 16.0})
    er = primitives.set_weather(sess.id, lat=DALBY[0], lon=DALBY[1])
    assert er.ok and sess.weather_years == "1990-2000"
    assert any("Clock years were downloaded" in n for n in er.notes)


def test_set_weather_says_when_clock_not_aligned(sess, monkeypatch):
    monkeypatch.setattr(primitives.engine, "set_weather_web", lambda *a, **k: {
        "start": 2015, "end": 2018, "years_from": "request", "clock_aligned": False,
        "clock_error": "the model has no Clock node", "tav": None, "amp": None})
    er = primitives.set_weather(sess.id, lat=DALBY[0], lon=DALBY[1], start=2015, end=2018)
    assert er.ok and er.applied[0]["clock_aligned"] is False
    assert any("Clock was not changed" in n and "no Clock node" in n for n in er.notes)
    assert not any("Clock set to" in n for n in er.notes)


def test_set_weather_one_year_only_is_rejected_before_engine(sess, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("engine called")
    monkeypatch.setattr(primitives.engine, "set_weather_web", boom)
    er = primitives.set_weather(sess.id, lat=DALBY[0], lon=DALBY[1], start=2015)
    assert er.ok is False and "both start and end" in er.error
    assert sess.weather_source is None


def test_set_weather_met_file_records_years(sess, monkeypatch, tmp_path):
    met = tmp_path / "dalby.met"
    _write_met(str(met), (151.26, -27.18), 1995, 1997)
    monkeypatch.setattr(primitives.engine, "set_weather_met", lambda m, p: None)
    er = primitives.set_weather(sess.id, mode="met_file", met_path=str(met))
    assert er.ok
    prov = primitives._provenance(sess)
    assert prov["weather_source"] == ".met file dalby.met" and prov["weather_years"] == "1995-1997"


def test_set_soil_records_provenance(sess, monkeypatch):
    monkeypatch.setattr(primitives.engine, "set_soil_web", lambda m, lat, lon, source="isric": {
        "source": "ISRIC SoilGrids 2.0", "lat": lat, "lon": lon, "depth_mm": 1000,
        "layers_mm": [100, 100, 200, 200, 200, 200]})
    er = primitives.set_soil(sess.id, lat=DALBY[0], lon=DALBY[1])
    assert er.ok
    assert primitives._provenance(sess)["soil_source"] == \
        "ISRIC SoilGrids 2.0 at (-27.18, 151.26), 0-100 cm"
    assert any("100 cm" in n for n in er.notes)


def test_failed_soil_leaves_provenance_empty(sess, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("SoilGrids was queried at (42.0, -92.5)")
    monkeypatch.setattr(primitives.engine, "set_soil_web", boom)
    er = primitives.set_soil(sess.id, lat=DALBY[0], lon=DALBY[1])
    assert er.ok is False and sess.soil_source is None


def test_run_model_provenance_carries_weather_and_soil(sess, monkeypatch):
    sess.weather_source, sess.weather_years = "NASA POWER at (-27.18, 151.26)", "1990-2020"
    sess.soil_source = "ISRIC SoilGrids 2.0 at (-27.18, 151.26), 0-100 cm"

    class Frame:
        columns = ["Yield"]

        def __len__(self):
            return 1

    monkeypatch.setattr(primitives.engine, "run_model", lambda m: Frame())
    monkeypatch.setattr(primitives.engine, "result_tables", lambda m: ["Report"])
    monkeypatch.setattr(primitives.engine, "results_frame", lambda m, report_name=None: Frame())
    rm = primitives.run_model(sess.id).to_dict()
    assert rm["provenance"]["weather_years"] == "1990-2020"
    assert rm["provenance"]["soil_source"].startswith("ISRIC SoilGrids 2.0 at (-27.18")


# --- run_points --------------------------------------------------------------
def test_reduce_is_not_rounded():  # B15
    assert engine._reduce([0.00012, 0.00034], "mean") == pytest.approx(0.00023)
    assert engine._reduce([1.23456789], "last") == 1.23456789


class _PointFrame:
    columns = ["Yield"]

    def __getitem__(self, k):
        return types.SimpleNamespace(tolist=lambda: [1000.0, 2000.0])


class _PointModel:
    def run(self, report_name=None, simulations=None, clean_up=True, verbose=False,
            timeout=None, cpu_count=-1, **kwargs):
        pass


@pytest.fixture
def points_engine(monkeypatch, tmp_path):
    """Wire engine.run_points' collaborators; returns the call log."""
    log = {"weather": [], "soil": []}
    n = iter(range(100))

    def load_model(source, source_type="example"):
        d = tmp_path / f"pt{next(n)}"
        d.mkdir()
        return _PointModel(), str(d)

    def set_weather_web(model, lat, lon, start=None, end=None, source="nasa", out_dir=None):
        log["weather"].append({"lat": lat, "lon": lon, "start": start, "end": end,
                               "out_dir": out_dir})
        return {"start": start or 1990, "end": end or 2000, "clock_aligned":
                True if start else None}

    def set_soil_web(model, lat, lon, source="isric"):
        log["soil"].append((lat, lon))
        return {}

    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    monkeypatch.setattr(engine, "load_model", load_model)
    monkeypatch.setattr(engine, "set_weather_web", set_weather_web)
    monkeypatch.setattr(engine, "set_soil_web", set_soil_web)
    monkeypatch.setattr(engine, "result_tables", lambda m: ["Report"])
    monkeypatch.setattr(engine, "results_frame", lambda m, report_name=None: _PointFrame())
    return log


def test_bad_point_shape_fails_only_that_point(points_engine):  # N19
    rows = engine.run_points("Wheat", [[-27.18, 151.26], {"label": "Dalby", "lat": -27.18,
                                                          "lon": 151.26}], "Yield")
    assert rows[0]["ok"] is False and "must be an object" in rows[0]["error"]
    assert rows[0]["label"] == "point_1"
    assert rows[1]["ok"] is True and rows[1]["Yield"] == 1500.0
    assert rows[1]["weather_years"] == "1990-2000"
    row = engine.run_points("Wheat", [{"label": "Dalby"}], "Yield")[0]
    assert row["ok"] is False and "needs both lat and lon" in row["error"]


def test_points_without_years_use_clock_and_own_scratch(points_engine):  # B7 + B8
    engine.run_points("Wheat", [{"lat": -27.18, "lon": 151.26}, {"lat": -26.5, "lon": 150.0}],
                      "Yield")
    calls = points_engine["weather"]
    assert [c["start"] for c in calls] == [None, None]
    assert calls[0]["out_dir"] != calls[1]["out_dir"] and all(c["out_dir"] for c in calls)
    assert points_engine["soil"] == [(-27.18, 151.26), (-26.5, 150.0)]


def test_points_need_both_years_or_neither(points_engine):
    with pytest.raises(ValueError, match="both start and end"):
        engine.run_points("Wheat", [{"lat": 0, "lon": 0}], "Yield", start=2000)
    r = primitives.run_points("Wheat", [{"lat": 0, "lon": 0}], start=2000)
    assert r.ok is False and "both start and end" in r.error


def test_point_soil_failure_is_reported(points_engine, monkeypatch):
    def soil_boom(model, lat, lon, source="isric"):
        raise ValueError("SoilGrids has no data at this point")
    monkeypatch.setattr(engine, "set_soil_web", soil_boom)
    row = engine.run_points("Wheat", [{"lat": -27.18, "lon": 151.26}], "Yield")[0]
    assert row["ok"] is True and row["soil_ok"] is False
    assert "no data" in row["soil_error"]


def test_point_without_values_says_why(points_engine, monkeypatch):
    empty = types.SimpleNamespace(tolist=lambda: [float("nan")])
    frame = type("Frame", (), {"columns": ["Yield"], "__getitem__": lambda self, k: empty})()
    monkeypatch.setattr(engine, "results_frame", lambda m, report_name=None: frame)
    row = engine.run_points("Wheat", [{"lat": -27.18, "lon": 151.26}], "Yield")[0]
    assert row["ok"] is False and "'Yield' has no values" in row["error"]


def test_point_fails_when_clock_not_aligned(points_engine, monkeypatch):
    monkeypatch.setattr(engine, "set_weather_web", lambda *a, **k: {
        "start": 2015, "end": 2018, "clock_aligned": False, "clock_error": "no Clock node"})
    row = engine.run_points("Wheat", [{"lat": -27.18, "lon": 151.26}], "Yield",
                            start=2015, end=2018)[0]
    assert row["ok"] is False and "no Clock node" in row["error"]


def test_run_points_provenance_has_years_and_soil(monkeypatch):
    monkeypatch.setattr(primitives.engine, "run_points", lambda *a, **k: [
        {"label": "A", "lat": -27.18, "lon": 151.26, "Yield": 3000.0, "ok": True, "error": None,
         "n_rows": 10, "weather_years": "1990-2000", "soil_ok": True, "soil_error": None}])
    r = primitives.run_points("Wheat", [{"lat": -27.18, "lon": 151.26}])
    assert r.provenance["weather_source"] == "NASA POWER"
    assert r.provenance["weather_years"] == "1990-2000"
    assert r.provenance["soil_source"] == "ISRIC SoilGrids 2.0 at each point, 0-100 cm"


# --- SoilGrids: B16 guard and B17 (need pandas, as apsimNGpy does) ----------
_PROPS = ("soc", "clay", "sand", "silt", "cec", "phh2o", "bdod", "wv0033", "wv1500", "nitrogen")
_BANDS = ("0-5cm", "5-15cm", "15-30cm", "30-60cm", "60-100cm")


class FakeApsimNGpy:
    """Fake apsimNGpy.soils.soilgrid + apsimNGpy.core.soiler, with the real 1.5.6 bug:
    base_soil_grid_data ignores its arguments and queries the module's Iowa default."""

    def __init__(self, missing_value=False, echo=None):
        pd = pytest.importorskip("pandas")
        self.requests: list[dict] = []   # what would have gone to rest.isric.org
        sg = types.ModuleType("apsimNGpy.soils.soilgrid")
        sg.params = {"lat": IOWA[0], "lon": IOWA[1], "property": _PROPS, "depth": _BANDS,
                     "value": "mean"}
        fake = self

        def get_soil_grid_by_lonlat(**_params):
            fake.requests.append(dict(_params))
            data = [[{"depth": d, "value": None if (missing_value and p == "clay") else 100.0,
                      "name": p} for d in _params["depth"]] for p in _params["property"]]
            lon, lat = echo or (_params["lon"], _params["lat"])
            return data, {"geometry": {"type": "Point", "coordinates": [lon, lat]}}

        def base_soil_grid_data(reset_index=True, **_params):
            data, meta = sg.get_soil_grid_by_lonlat(**sg.params)   # the bug: not _params
            rows = [r for layer in data for r in layer]
            return pd.DataFrame(rows).pivot(index="depth", columns="name",
                                            values="value").reset_index()

        def transform_soil_grid_data(soil_data):
            return soil_data.copy()

        def aggregate_data(transformed_data, *, thickness_mm, crops=None, metadata=None,
                           swim=None, top_finert=0.65, top_fom=180, top_fbiom=0.04, fom_cnr=40,
                           soil_cnr=12, swcon=0.3, top_urea=0, top_nh3=0.5, top_nh4=0.05):
            n = len(thickness_mm)
            per_crop = [pd.DataFrame({"KL": [0.08] * n, "LL": [0.1] * n, "XF": [1.0] * n})
                        for _ in ("Maize", "Wheat", "Soybean")]
            return {"meta_info": metadata, "physical": pd.DataFrame({"Thickness": thickness_mm}),
                    "soil_crop": pd.concat(per_crop, join="outer", axis=1)}

        sg.get_soil_grid_by_lonlat = get_soil_grid_by_lonlat
        sg.base_soil_grid_data = base_soil_grid_data
        sg.transform_soil_grid_data = transform_soil_grid_data
        sg.aggregate_data = aggregate_data

        soiler = types.ModuleType("apsimNGpy.core.soiler")

        def get_soil_profile_soil_grid(lonlat, thickness_values_mm, top_finert=0.88, top_fom=180,
                                       top_fbiom=0.04, fom_cnr=40, soil_cnr=12, swcon=0.3,
                                       top_urea=0, top_nh3=0.5, top_nh4=0.05):
            PARAMS = {**sg.params}
            lon, lat = lonlat
            PARAMS["lat"], PARAMS["lon"] = lat, lon
            base = sg.base_soil_grid_data(**PARAMS)
            return sg.aggregate_data(sg.transform_soil_grid_data(base),
                                     thickness_mm=thickness_values_mm)

        soiler.get_soil_profile_soil_grid = get_soil_profile_soil_grid
        self.soilgrid, self.soiler = sg, soiler
        self.original_builder = get_soil_profile_soil_grid

    def install(self, monkeypatch):
        root = types.ModuleType("apsimNGpy")
        core = types.ModuleType("apsimNGpy.core")
        soils = types.ModuleType("apsimNGpy.soils")
        root.core, root.soils = core, soils
        core.soiler, soils.soilgrid = self.soiler, self.soilgrid
        for name, mod in {"apsimNGpy": root, "apsimNGpy.core": core,
                          "apsimNGpy.soils": soils, "apsimNGpy.core.soiler": self.soiler,
                          "apsimNGpy.soils.soilgrid": self.soilgrid}.items():
            monkeypatch.setitem(sys.modules, name, mod)
        return self


class FakeSoilModel:
    """ApsimModel.get_soil_from_web with the 1.5.6 signature. Like its SoilManager, it
    looks the profile builder up on apsimNGpy.core.soiler at call time."""

    def __init__(self, call_builder=True):
        self.call_builder = call_builder
        self.kwargs: dict = {}
        self.profile = None

    def get_soil_from_web(self, simulations=None, *, lonlat=None, soil_series=None,
                          thickness_sequence="auto", thickness_value=None, max_depth=2400,
                          n_layers=10, thinnest_layer=50, thickness_growth_rate=1.5,
                          edit_sections=None, attach_missing_sections=True,
                          additional_plants=None, source="isric", top_finert=0.65,
                          top_fom=1000, top_fbiom=0.04, fom_cnr=40, soil_cnr=12, swcon=0.3,
                          top_urea=0, top_nh3=0.5, top_nh4=0.05, adjust_dul=True,
                          **soil_kwargs):
        self.kwargs = dict(lonlat=lonlat, thickness_sequence=thickness_sequence,
                           max_depth=max_depth, edit_sections=edit_sections, source=source)
        if not self.call_builder:
            return self
        thickness = (thickness_sequence if thickness_sequence != "auto"
                     else [max_depth / n_layers] * n_layers)
        builder = sys.modules["apsimNGpy.core.soiler"].get_soil_profile_soil_grid
        self.profile = builder(lonlat=lonlat, thickness_values_mm=thickness,
                               top_finert=top_finert, top_fom=top_fom, top_fbiom=top_fbiom,
                               fom_cnr=fom_cnr, soil_cnr=soil_cnr, top_urea=top_urea,
                               top_nh3=top_nh3, top_nh4=top_nh4, swcon=swcon)
        return self


def test_fake_reproduces_the_iowa_bug(monkeypatch):
    """Control: without our fix the fake queries Iowa, so the guard below means something."""
    fake = FakeApsimNGpy().install(monkeypatch)
    FakeSoilModel().get_soil_from_web(lonlat=(DALBY[1], DALBY[0]))
    assert (fake.requests[-1]["lat"], fake.requests[-1]["lon"]) == IOWA


def test_soilgrids_is_queried_at_the_requested_point(monkeypatch):  # B16 guard
    fake = FakeApsimNGpy().install(monkeypatch)
    model = FakeSoilModel()
    info = engine.set_soil_web(model, *DALBY)
    assert fake.requests, "SoilGrids was never queried"
    for req in fake.requests:
        assert (req["lat"], req["lon"]) == DALBY
        assert req["property"] == _PROPS and req["depth"] == _BANDS
    assert model.kwargs["lonlat"] == (DALBY[1], DALBY[0])
    assert (info["lat"], info["lon"]) == DALBY
    assert model.profile["meta_info"]["Latitude"] == DALBY[0]
    assert "SoilGrids" in model.profile["meta_info"]["DataSource"]
    # apsimNGpy's own builder is put back afterwards
    assert fake.soiler.get_soil_profile_soil_grid is fake.original_builder


def test_soil_profile_stops_at_one_metre(monkeypatch):  # B17 depth
    FakeApsimNGpy().install(monkeypatch)
    model = FakeSoilModel()
    engine.set_soil_web(model, *DALBY)
    layers = model.kwargs["thickness_sequence"]
    assert model.kwargs["max_depth"] == 1000 and sum(layers) == 1000


def test_layers_get_the_mean_of_the_bands_they_cover():
    pd = pytest.importorskip("pandas")
    bands = pd.DataFrame({"depth": _BANDS, "soc": [3.0, 2.0, 1.4, 0.8, 0.5]})
    got = engine._band_means("soc", bands, engine.SOILGRIDS_LAYERS_MM)
    assert list(got) == pytest.approx([2.5, 1.7, 1.1, 0.8, 0.5, 0.5])


def test_soil_crop_arrays_have_one_value_per_layer(monkeypatch):  # B17 SoilCrop
    FakeApsimNGpy().install(monkeypatch)
    model = FakeSoilModel()
    engine.set_soil_web(model, *DALBY)
    crop = model.profile["soil_crop"]
    n = len(model.kwargs["thickness_sequence"])
    assert list(crop.columns) == ["KL", "LL", "XF"]
    for col in crop.columns:
        assert crop[col].to_numpy().ravel().shape == (n,)


def test_no_soilgrids_data_fails_closed(monkeypatch):
    fake = FakeApsimNGpy(missing_value=True).install(monkeypatch)
    with pytest.raises(ValueError, match="no data"):
        engine.set_soil_web(FakeSoilModel(), *DALBY)
    assert fake.soiler.get_soil_profile_soil_grid is fake.original_builder


def test_response_for_another_point_fails_closed(monkeypatch):
    FakeApsimNGpy(echo=(IOWA[1], IOWA[0])).install(monkeypatch)
    with pytest.raises(RuntimeError, match="answered for"):
        engine.set_soil_web(FakeSoilModel(), *DALBY)


def test_soil_not_fetched_is_not_reported_as_local(monkeypatch):
    FakeApsimNGpy().install(monkeypatch)
    with pytest.raises(RuntimeError, match="not queried"):
        engine.set_soil_web(FakeSoilModel(call_builder=False), *DALBY)


def test_unknown_apsimngpy_layout_fails_closed(monkeypatch):
    fake = FakeApsimNGpy()
    del fake.soilgrid.params
    fake.install(monkeypatch)
    with pytest.raises(RuntimeError, match="could not be confirmed"):
        engine.set_soil_web(FakeSoilModel(), *DALBY)


# --- real engine (skipped here) ---------------------------------------------
@pytest.mark.engine
@pytest.mark.network
def test_engine_dalby_weather_and_soil():
    """Wheat at Dalby: NASA POWER weather for 1990-2020, a local SoilGrids soil, then a run."""
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    if engine.low_disk_volumes(engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB)")
    cwd = os.getcwd()
    sid = None
    try:
        opened = primitives.open_model("Wheat", "example")
        assert opened.ok, opened.error
        sid = opened.session_id
        # The Wheat example's Clock starts in 1900, before NASA POWER's record, so pass years.
        wx = primitives.set_weather(sid, lat=DALBY[0], lon=DALBY[1], start=1990, end=2020)
        assert wx.ok, wx.error
        assert 0 < wx.applied[0]["amp"] < 20
        # SoilGrids masks built-up land, and DALBY is the town's weather station, so the soil
        # comes from cropping land nearby. Try a few points so one masked cell can't fail it.
        for spot in DALBY_FARMS:
            soil = primitives.set_soil(sid, lat=spot[0], lon=spot[1])
            if soil.ok or "has no data at this point" not in (soil.error or ""):
                break
        assert soil.ok, soil.error
        sess = primitives.REGISTRY.get(sid)
        phys = engine.inspect_params(sess.model, "Models.Soils.Physical", "Physical")
        thick = phys.get("Thickness") if hasattr(phys, "get") else None
        if thick is not None:
            assert [int(t) for t in list(thick)] == list(engine.SOILGRIDS_LAYERS_MM)
        run = primitives.run_model(sid).to_dict()
        assert run["ok"], run.get("error")
        assert run["provenance"]["soil_source"].startswith(f"ISRIC SoilGrids 2.0 at ({spot[0]}")
        assert run["provenance"]["weather_years"]
    finally:
        if sid:
            primitives.close_model(sid)
        os.chdir(cwd)


@pytest.mark.engine
def test_engine_refused_download_does_not_stay_attached(tmp_path, monkeypatch):
    """On a real Weather node: the shipped '%root%...' name comes back after a refusal."""
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to run the real engine")
    if engine.low_disk_volumes(engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB)")
    cwd = os.getcwd()
    opened = primitives.open_model("Wheat", "example")
    assert opened.ok, opened.error
    try:
        model = primitives.REGISTRY.get(opened.session_id).model
        before = engine._weather_files(model)
        assert before and all(before.values())

        def download(lonlat, start, end, source="nasa", filename=None):
            _write_met(filename, lonlat, start, end)
            with open(filename, "a") as f:
                f.write(f"{end + 1} 1 -999 26.0 14.0 0.0\n")
            model.replace_met_file(weather_file=filename)
            assert engine._weather_files(model) != before

        monkeypatch.setattr(model, "get_weather_from_web", download)
        with pytest.raises(RuntimeError, match="keeps the weather it had"):
            engine.set_weather_web(model, *DALBY, start=1990, end=1991, out_dir=str(tmp_path))
        assert engine._weather_files(model) == before
    finally:
        primitives.close_model(opened.session_id)
        os.chdir(cwd)
