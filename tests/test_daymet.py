"""Tests for Daymet weather (daymet.py) and its wiring into set_weather and run_points.
No network: ``daymet._http_get`` is replaced with canned replies.

tests/fixtures/daymet/ames_2019_2020.csv follows the layout the Daymet single-pixel
service documents (eight header lines, then ``year,yday,...`` columns, 365 days a year
with 31 December left out of leap years). The values are synthetic, made for the tests.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from apsim_mcp import daymet, engine, metfile, primitives
from apsim_mcp.metsource import WeatherDownloadError
from apsim_mcp.session import SessionRegistry

FIX = Path(__file__).parent / "fixtures" / "daymet"
TODAY = date(2026, 12, 11)
CSV = (FIX / "ames_2019_2020.csv").read_text(encoding="utf-8")


def q(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


class FakeNet:
    def __init__(self, replies=None):
        self.urls: list[str] = []
        self.replies = list(replies or [CSV])

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def net(monkeypatch):
    n = FakeNet()
    monkeypatch.setattr(daymet, "_http_get", n)
    return n


def test_url():
    url = daymet.data_url(41.93, -93.62, date(1995, 1, 1), date(2024, 12, 31))
    assert url.startswith("https://daymet.ornl.gov/single-pixel/api/data?")
    assert q(url) == {"lat": "41.9300", "lon": "-93.6200", "vars": "tmax,tmin,prcp,srad,dayl,vp",
                      "start": "1995-01-01", "end": "2024-12-31"}


def test_parse_csv_units_and_header():
    rows, info = daymet.parse_csv(CSV)
    assert info == {"lat": 41.93, "lon": -93.62, "elevation_m": 296.0}
    first = rows[0]
    assert first.day == date(2019, 1, 1)
    assert first.radn == pytest.approx(157.21 * 31680.81 / 1e6, abs=0.01)
    assert first.vp == pytest.approx(2.78, abs=0.01)
    assert (first.maxt, first.mint, first.rain) == (0.64, -10.36, 0.0)
    assert len(rows) == 730 and rows[-1].day == date(2020, 12, 30)


def test_parse_csv_errors():
    with pytest.raises(WeatherDownloadError, match="did not return a data table"):
        daymet.parse_csv("<html>Invalid request: point is outside the Daymet extent</html>")
    with pytest.raises(WeatherDownloadError, match="no tmax"):
        daymet.parse_csv("year,yday,dayl (s),prcp (mm/day),srad (W/m^2),tmin (deg c)\n")
    with pytest.raises(WeatherDownloadError, match="no daily rows"):
        daymet.parse_csv(CSV.split("\n2019,1,")[0] + "\n")


def test_fill_leap_dec31():
    rows, _ = daymet.parse_csv(CSV)
    rows, added = daymet.fill_leap_dec31(rows)
    assert added == 1 and rows[-1].day == date(2020, 12, 31) and rows[-1].rain == 0.0
    assert rows[-1].maxt == rows[-2].maxt and len(rows) == 731


def test_fetch_met_writes_met(tmp_path, net):
    dl = daymet.fetch_met(str(tmp_path), lat=41.93, lon=-93.62, start_year=2019,
                          end_year=2020, today=TODAY)
    text = Path(dl.path).read_text(encoding="utf-8")
    assert metfile.year_range(text) == (2019, 2020)
    assert "Daymet V4 R1" in text and "elevation 296 m" in text
    assert dl.years == "2019-2020" and dl.n_days == 731
    assert dl.label == "Daymet (41.93, -93.62) 2019-2020"
    assert dl.tav is not None and dl.amp is not None
    assert any("31 December" in n for n in dl.notes)
    assert q(net.urls[0])["start"] == "2019-01-01" and q(net.urls[0])["end"] == "2020-12-31"


def test_fetch_met_default_years(tmp_path, net):
    dl = daymet.fetch_met(str(tmp_path), lat=41.93, lon=-93.62, today=TODAY)
    p = q(net.urls[0])
    assert p["start"] == "1996-01-01" and p["end"] == "2025-12-31"
    # The canned reply only holds 2019-2020, so the file covers what came back.
    assert dl.years == "2019-2020" and any("returned 2019-2020" in n for n in dl.notes)


def test_fetch_met_steps_back_when_last_year_unpublished(tmp_path, monkeypatch):
    n = FakeNet([WeatherDownloadError("Daymet answered HTTP 400: end date out of range"), CSV])
    monkeypatch.setattr(daymet, "_http_get", n)
    dl = daymet.fetch_met(str(tmp_path), lat=41.93, lon=-93.62, today=TODAY)
    assert [q(u)["end"] for u in n.urls] == ["2025-12-31", "2024-12-31"]
    assert q(n.urls[1])["start"] == "1995-01-01"
    assert any("not published 2025" in x for x in dl.notes)


def test_fetch_met_does_not_step_back_after_a_timeout(tmp_path, monkeypatch):
    n = FakeNet([WeatherDownloadError("Daymet did not answer within 45 s."), CSV])
    monkeypatch.setattr(daymet, "_http_get", n)
    with pytest.raises(WeatherDownloadError, match="did not answer"):
        daymet.fetch_met(str(tmp_path), lat=41.93, lon=-93.62, today=TODAY)


def test_fetch_met_no_step_back_for_asked_end(tmp_path, monkeypatch):
    n = FakeNet([WeatherDownloadError("Daymet answered HTTP 400: bad")])
    monkeypatch.setattr(daymet, "_http_get", n)
    with pytest.raises(WeatherDownloadError, match="HTTP 400"):
        daymet.fetch_met(str(tmp_path), lat=41.93, lon=-93.62, start_year=2000,
                         end_year=2025, today=TODAY)
    assert len(n.urls) == 1


def test_fetch_met_outside_coverage(tmp_path, net):
    with pytest.raises(WeatherDownloadError, match="outside Daymet's coverage"):
        daymet.fetch_met(str(tmp_path), lat=-27.2, lon=151.25, today=TODAY)
    with pytest.raises(WeatherDownloadError, match="outside Daymet's record"):
        daymet.fetch_met(str(tmp_path), lat=41.9, lon=-93.6, start_year=1970, today=TODAY)
    assert net.urls == []


def test_coverage_includes_hawaii_puerto_rico_alaska_mexico():
    for lat, lon in ((21.3, -157.8), (18.2, -66.5), (64.8, -147.7), (19.4, -99.1),
                     (52.1, -106.7)):
        assert daymet.in_coverage(lat, lon)
    assert not daymet.in_coverage(48.8, 2.3)


def test_setup_needs_nothing():
    assert daymet.setup_problem() is None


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


def test_daymet_is_registered():
    assert primitives._MET_DOWNLOADS["daymet"] is daymet


def test_set_weather_daymet(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, lat=41.93, lon=-93.62, start=2019, end=2020,
                                source="daymet")
    assert er.ok, er.error
    assert len(calls["met"]) == 1
    assert model.edits == [("Clock", {"Start": "2019-01-01", "End": "2020-12-31"})]
    assert sess.edits[-1]["source"] == "Daymet (41.93, -93.62) 2019-2020"
    assert "ORNLDAAC/2129" in sess.edits[-1]["attribution"]


def test_set_weather_daymet_outside(session, net):
    sess, _, _ = session
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, source="daymet")
    assert er.ok is False and "outside Daymet's coverage" in er.error


def test_run_points_daymet(monkeypatch):
    seen = {}

    def fake_run_points(*a, **k):
        seen.update(k)
        return [{"label": "Ames", "lat": 41.93, "lon": -93.62, "Yield": 9000.0, "ok": True,
                 "error": None, "n_rows": 5, "soil_ok": True}]
    monkeypatch.setattr(engine, "run_points", fake_run_points)
    r = primitives.run_points("Maize", [{"label": "Ames", "lat": 41.93, "lon": -93.62}],
                              weather_source="daymet", start=2019, end=2020)
    assert r.ok and callable(seen["weather"]) and r.provenance["weather_source"] == "Daymet"
    assert any("Daymet V4 R1" in n for n in r.notes)


def test_server_accepts_daymet():
    pytest.importorskip("fastmcp")
    import asyncio

    from apsim_mcp.server import build_server

    tools = {t.name: t for t in asyncio.run(build_server().list_tools())}
    sw = tools["set_weather"].parameters["properties"]["source"]
    rp = tools["run_points"].parameters["properties"]["weather_source"]
    assert "daymet" in str(sw) and "daymet" in str(rp)
