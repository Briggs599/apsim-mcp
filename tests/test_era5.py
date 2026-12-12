"""Tests for ERA5 weather via Open-Meteo (era5.py) and its wiring into set_weather and
run_points. No network: ``era5._http_get`` is replaced with canned replies.

tests/fixtures/era5/toulouse_2020.json follows the layout Open-Meteo's historical weather
API documents (``daily`` arrays keyed by variable, ``daily_units``, the grid cell's
latitude, longitude and elevation). The values are synthetic, made for the tests, with one
missing temperature and one missing rain value.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from apsim_mcp import engine, era5, metfile, metsource, primitives
from apsim_mcp.metsource import WeatherDownloadError
from apsim_mcp.session import SessionRegistry

FIX = Path(__file__).parent / "fixtures" / "era5"
TODAY = date(2026, 12, 11)
JSON = (FIX / "toulouse_2020.json").read_text(encoding="utf-8")
KEY = "om-test-key-123456"


def q(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("OPEN_METEO_API_KEY", raising=False)


@pytest.fixture
def net(monkeypatch):
    urls: list[str] = []

    def fake(url):
        urls.append(url)
        return JSON
    monkeypatch.setattr(era5, "_http_get", fake)
    return urls


def test_free_url():
    url = era5.archive_url(43.6, 1.44, date(2020, 1, 1), date(2020, 12, 31))
    assert url.startswith("https://archive-api.open-meteo.com/v1/archive?")
    assert q(url) == {"latitude": "43.6000", "longitude": "1.4400", "start_date": "2020-01-01",
                      "end_date": "2020-12-31", "timezone": "auto", "models": "era5_seamless",
                      "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,"
                               "shortwave_radiation_sum"}


def test_key_switches_to_customer_server(monkeypatch):
    monkeypatch.setenv("OPEN_METEO_API_KEY", KEY)
    url = era5.archive_url(43.6, 1.44, date(2020, 1, 1), date(2020, 12, 31), era5.api_key())
    assert url.startswith("https://customer-archive-api.open-meteo.com/v1/archive?")
    assert q(url)["apikey"] == KEY
    assert KEY not in era5.redact(f"failed at {url}")


def test_key_never_in_http_errors(monkeypatch):
    monkeypatch.setenv("OPEN_METEO_API_KEY", KEY)

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad", {}, io.BytesIO(
            f'{{"error":true,"reason":"Invalid apikey {KEY}"}}'.encode()))
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(WeatherDownloadError) as ei:
        era5._http_get(era5.archive_url(1, 1, date(2020, 1, 1), date(2020, 1, 2), KEY))
    assert KEY not in str(ei.value) and "Invalid apikey" in str(ei.value)


def test_parse_json():
    rows, info = era5.parse_json(JSON)
    assert info == {"lat": 43.6, "lon": 1.4500003, "elevation_m": 146.0}
    assert len(rows) == 366 and rows[0].day == date(2020, 1, 1)
    assert rows[100].maxt is None and rows[101].rain is None
    assert rows[0].radn == 4.44 and rows[0].rain == 0.0


def test_parse_json_errors():
    with pytest.raises(WeatherDownloadError, match="did not return JSON"):
        era5.parse_json("<html>502</html>")
    with pytest.raises(WeatherDownloadError, match="refused the request: Parameter"):
        era5.parse_json('{"error": true, "reason": "Parameter start_date is out of range"}')
    with pytest.raises(WeatherDownloadError, match="no daily values"):
        era5.parse_json('{"latitude": 1, "daily": {"time": []}}')
    with pytest.raises(WeatherDownloadError, match="no precipitation_sum"):
        era5.parse_json('{"daily": {"time": ["2020-01-01"], "temperature_2m_max": [1], '
                        '"temperature_2m_min": [0], "shortwave_radiation_sum": [5]}}')
    with pytest.raises(WeatherDownloadError, match="not MJ"):
        era5.parse_json('{"daily_units": {"shortwave_radiation_sum": "W/m²"}, '
                        '"daily": {"time": ["2020-01-01"]}}')


def test_fetch_met(tmp_path, net):
    dl = era5.fetch_met(str(tmp_path), lat=43.6, lon=1.44, start_year=2020, end_year=2020,
                        today=TODAY)
    text = Path(dl.path).read_text(encoding="utf-8")
    assert metfile.year_range(text) == (2020, 2020) and "vp" not in text
    assert "Copernicus" in text and "elevation 146 m" in text
    assert dl.label == "ERA5 (Open-Meteo) (43.6, 1.44) 2020-2020" and dl.n_days == 366
    assert (dl.lat, dl.lon) == (43.6, 1.45)
    assert any("non-commercial" in n for n in dl.notes)
    assert any("grid cell centred at (43.6, 1.45)" in n for n in dl.notes)
    assert any("no maxt value on 1 day" in n for n in dl.notes)
    assert any("no rain value on 1 day" in n for n in dl.notes)


def test_fetch_met_with_key_has_no_terms_note(tmp_path, net, monkeypatch):
    monkeypatch.setenv("OPEN_METEO_API_KEY", KEY)
    dl = era5.fetch_met(str(tmp_path), lat=43.6, lon=1.44, start_year=2020, end_year=2020,
                        today=TODAY)
    assert not any("non-commercial" in n for n in dl.notes)
    assert "customer-archive-api" in net[0]
    assert KEY not in dl.label and KEY not in Path(dl.path).read_text(encoding="utf-8")


def test_fetch_met_default_and_bad_years(tmp_path, net):
    with pytest.raises(WeatherDownloadError):     # canned reply holds 2020 only
        era5.fetch_met(str(tmp_path), lat=43.6, lon=1.44, today=TODAY)
    assert q(net[0])["start_date"] == "1996-01-01" and q(net[0])["end_date"] == "2025-12-31"
    with pytest.raises(WeatherDownloadError, match="outside ERA5's record"):
        era5.fetch_met(str(tmp_path), lat=43.6, lon=1.44, start_year=1930, today=TODAY)
    with pytest.raises(WeatherDownloadError, match="out of range"):
        era5.fetch_met(str(tmp_path), lat=95, lon=1.44, today=TODAY)


def test_last_full_year_waits_for_delay():
    assert era5.last_full_year(date(2027, 1, 3)) == 2025
    assert era5.last_full_year(date(2027, 1, 20)) == 2026


def test_setup_needs_nothing():
    assert era5.setup_problem() is None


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
    assert primitives.open_model("Wheat", "example").ok
    return reg.get("S1"), model, calls


def test_era5_is_registered():
    assert primitives._MET_DOWNLOADS["era5"] is era5


def test_set_weather_era5(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, lat=43.6, lon=1.44, start=2020, end=2020,
                                source="era5")
    assert er.ok, er.error
    assert model.edits == [("Clock", {"Start": "2020-01-01", "End": "2020-12-31"})]
    edit = sess.edits[-1]
    assert edit["grid_cell"] == [43.6, 1.45] and "Copernicus" in edit["attribution"]


def test_set_weather_era5_key_redacted_on_failure(session, monkeypatch):
    sess, _, _ = session
    monkeypatch.setenv("OPEN_METEO_API_KEY", KEY)

    def fail(url):
        raise WeatherDownloadError(f"could not reach Open-Meteo for {url}")
    monkeypatch.setattr(era5, "_http_get", fail)
    er = primitives.set_weather(sess.id, lat=43.6, lon=1.44, start=2020, end=2020,
                                source="era5")
    assert er.ok is False and KEY not in er.error and "ERA5 (Open-Meteo) weather failed" in \
        er.error


def test_run_points_era5(monkeypatch):
    seen = {}

    def fake_run_points(*a, **k):
        seen.update(k)
        return [{"label": "Toulouse", "lat": 43.6, "lon": 1.44, "Yield": 7000.0, "ok": True,
                 "error": None, "n_rows": 5, "soil_ok": True}]
    monkeypatch.setattr(engine, "run_points", fake_run_points)
    r = primitives.run_points("Wheat", [{"label": "Toulouse", "lat": 43.6, "lon": 1.44}],
                              weather_source="era5", start=2020, end=2020)
    assert r.ok and callable(seen["weather"])
    assert r.provenance["weather_source"] == "ERA5 (Open-Meteo)"
    assert r.notes[-1] == era5.ATTRIBUTION


def test_metsource_import_ok():
    assert metsource.MET_HEADER == "[weather.met.weather]"


def test_server_accepts_era5():
    pytest.importorskip("fastmcp")
    import asyncio

    from apsim_mcp.server import build_server

    tools = {t.name: t for t in asyncio.run(build_server().list_tools())}
    assert "era5" in str(tools["set_weather"].parameters["properties"]["source"])
    assert "era5" in str(tools["run_points"].parameters["properties"]["weather_source"])
