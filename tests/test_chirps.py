"""Tests for CHIRPS rain + NASA POWER weather (chirps.py) and its wiring into set_weather
and run_points. No network: ``chirps._http_get`` is replaced with canned replies.

The fixtures in tests/fixtures/chirps/ follow the layouts ERDDAP's griddap .csv replies
(a names line, a units line, then rows; NaN where there is no value) and NASA POWER's
daily point JSON (``properties.parameter.<NAME>.<YYYYMMDD>``, fill value -999) are
documented to have. The values are synthetic, made for the tests.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from apsim_mcp import chirps, engine, metfile, primitives
from apsim_mcp.metsource import WeatherDownloadError
from apsim_mcp.session import SessionRegistry

FIX = Path(__file__).parent / "fixtures" / "chirps"
TODAY = date(2026, 12, 11)


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class FakeNet:
    def __init__(self, rain="erddap_nakuru_2020.csv", power="power_nakuru_2020.json",
                 last="erddap_time_last.csv"):
        self.calls: list[tuple[str, str]] = []
        self.rain, self.power, self.last = fx(rain), fx(power), fx(last)

    def __call__(self, url: str, service: str) -> str:
        self.calls.append((service, url))
        if "power.larc.nasa.gov" in url:
            return self.power
        if "time" in unquote(url).split("?", 1)[1][:6]:
            return self.last
        return self.rain


@pytest.fixture
def net(monkeypatch):
    n = FakeNet()
    monkeypatch.setattr(chirps, "_http_get", n)
    return n


def test_urls():
    url = chirps.chirps_url(-0.3, 36.07, date(2020, 1, 1), date(2020, 12, 31))
    assert url.startswith("https://coastwatch.pfeg.noaa.gov/erddap/griddap/"
                          "chirps20GlobalDailyP05.csv?precip%5B%28")
    assert unquote(url).endswith("precip[(2020-01-01T00:00:00Z):1:(2020-12-31T00:00:00Z)]"
                                 "[(-0.3000)][(36.0700)]")
    assert unquote(chirps.chirps_last_url()).endswith("?time[last]")
    p = {k: v[0] for k, v in parse_qs(urlparse(
        chirps.power_url(-0.3, 36.07, date(2020, 1, 1), date(2020, 12, 31))).query).items()}
    assert p == {"parameters": "T2M_MAX,T2M_MIN,ALLSKY_SFC_SW_DWN", "community": "AG",
                 "longitude": "36.0700", "latitude": "-0.3000", "start": "20200101",
                 "end": "20201231", "format": "JSON"}


def test_parse_last_and_full_year():
    last = chirps.parse_last_date(fx("erddap_time_last.csv"))
    assert last == date(2026, 6, 30)
    assert chirps.last_full_year(last) == 2025
    assert chirps.last_full_year(date(2025, 12, 31)) == 2025


def test_parse_chirps():
    rain, cell = chirps.parse_chirps(fx("erddap_nakuru_2020.csv"))
    assert len(rain) == 366 and cell == (-0.275, 36.075)
    assert rain[date(2020, 7, 18)] is None          # the NaN day
    assert max(v for v in rain.values() if v is not None) == 12.4


def test_parse_errors():
    with pytest.raises(WeatherDownloadError, match="did not return a table"):
        chirps.parse_chirps("Error {\n code=404;\n message=\"Not Found: Your query produced "
                            "no matching results.\";\n}")
    with pytest.raises(WeatherDownloadError, match="did not return JSON"):
        chirps.parse_power("<html>Service Unavailable</html>")
    with pytest.raises(WeatherDownloadError, match="returned no data: .*out of range"):
        chirps.parse_power('{"messages": ["The start date is out of range"]}')
    with pytest.raises(WeatherDownloadError, match="no T2M_MIN"):
        chirps.parse_power('{"properties": {"parameter": {"T2M_MAX": {}}}}')


def test_parse_power_fill_value():
    days, elev = chirps.parse_power(fx("power_nakuru_2020.json"))
    assert elev == 1987.4 and len(days) == 366
    assert days[date(2020, 6, 15)]["radn"] is None
    assert days[date(2020, 1, 1)]["maxt"] > days[date(2020, 1, 1)]["mint"]


def test_fetch_met(tmp_path, net):
    dl = chirps.fetch_met(str(tmp_path), lat=-0.3, lon=36.07, start_year=2020, end_year=2020,
                          today=TODAY)
    text = Path(dl.path).read_text(encoding="utf-8")
    assert metfile.year_range(text) == (2020, 2020) and "elevation 1987.4 m" in text
    assert "CHIRPS v2.0" in text and "public domain" in text
    assert dl.label == "CHIRPS + NASA POWER (-0.3, 36.07) 2020-2020" and dl.n_days == 366
    assert any("CHIRPS cell centred at (-0.275, 36.075)" in n for n in dl.notes)
    assert any("no rain value on 1 day" in n for n in dl.notes)
    assert any("no radn value on 1 day" in n for n in dl.notes)
    services = [s for s, _ in net.calls]
    assert services == ["CHIRPS (ERDDAP)", "CHIRPS (ERDDAP)", "NASA POWER"]


def test_fetch_met_default_years_and_chunks(tmp_path, net):
    with pytest.raises(WeatherDownloadError):          # canned replies hold 2020 only
        chirps.fetch_met(str(tmp_path), lat=-0.3, lon=36.07, today=TODAY)
    rain_urls = [unquote(u) for s, u in net.calls if s == "CHIRPS (ERDDAP)"][1:]
    assert len(rain_urls) == 3
    assert "(1996-01-01T00:00:00Z):1:(2005-12-31T00:00:00Z)" in rain_urls[0]
    assert "(2016-01-01T00:00:00Z):1:(2025-12-31T00:00:00Z)" in rain_urls[2]


def test_fetch_met_over_water(tmp_path, monkeypatch):
    monkeypatch.setattr(chirps, "_http_get", FakeNet(rain="erddap_ocean.csv"))
    with pytest.raises(WeatherDownloadError, match="over water"):
        chirps.fetch_met(str(tmp_path), lat=-5.0, lon=40.0, start_year=2020, end_year=2020,
                         today=TODAY)


def test_fetch_met_outside(tmp_path, net):
    with pytest.raises(WeatherDownloadError, match="outside CHIRPS's coverage"):
        chirps.fetch_met(str(tmp_path), lat=60.0, lon=10.0, today=TODAY)
    with pytest.raises(WeatherDownloadError, match="outside CHIRPS's record"):
        chirps.fetch_met(str(tmp_path), lat=-0.3, lon=36.07, start_year=1982, today=TODAY)
    assert [s for s, _ in net.calls] == ["CHIRPS (ERDDAP)"]


def test_setup_needs_nothing():
    assert chirps.setup_problem() is None


# --- wiring -----------------------------------------------------------------
class FakeModel:
    def __init__(self):
        self.edits = []

    def inspect_model(self, model_type, fullpath=False):
        return ["Clock"]

    def edit_model(self, model_type, model_name, **kw):
        self.edits.append((model_name, kw))


@pytest.fixture
def session(monkeypatch, tmp_path):
    reg = SessionRegistry(id_gen=lambda: "S1")
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    model = FakeModel()
    calls = {"met": []}
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (model, str(tmp_path / "scr")))
    monkeypatch.setattr(engine, "describe_model", lambda m: {})
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: calls["met"].append(p))
    assert primitives.open_model("Maize", "example").ok
    return reg.get("S1"), model, calls


def test_chirps_is_registered():
    assert primitives._MET_DOWNLOADS["chirps"] is chirps


def test_set_weather_chirps(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, lat=-0.3, lon=36.07, start=2020, end=2020,
                                source="chirps")
    assert er.ok, er.error
    assert model.edits == [("Clock", {"Start": "2020-01-01", "End": "2020-12-31"})]
    assert "Funk et al. 2015" in sess.edits[-1]["attribution"]


def test_run_points_chirps(monkeypatch):
    seen = {}

    def fake_run_points(*a, **k):
        seen.update(k)
        return [{"label": "Nakuru", "lat": -0.3, "lon": 36.07, "Yield": 4000.0, "ok": True,
                 "error": None, "n_rows": 5, "soil_ok": True}]
    monkeypatch.setattr(engine, "run_points", fake_run_points)
    r = primitives.run_points("Maize", [{"label": "Nakuru", "lat": -0.3, "lon": 36.07}],
                              weather_source="chirps", start=2020, end=2020)
    assert r.ok and callable(seen["weather"])
    assert r.provenance["weather_source"] == "CHIRPS rain + NASA POWER"
    assert r.notes[-1] == chirps.ATTRIBUTION


def test_server_accepts_chirps():
    pytest.importorskip("fastmcp")
    import asyncio

    from apsim_mcp.server import build_server

    tools = {t.name: t for t in asyncio.run(build_server().list_tools())}
    assert "chirps" in str(tools["set_weather"].parameters["properties"]["source"])
    assert "chirps" in str(tools["run_points"].parameters["properties"]["weather_source"])
