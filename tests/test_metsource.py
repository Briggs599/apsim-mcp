"""Tests for metsource.py (shared daily weather -> .met plumbing) and the generic wiring of
downloaded weather sources into set_weather and run_points. No network: a fake source
module is registered in ``primitives._MET_DOWNLOADS``."""

from __future__ import annotations

import os
import types
from datetime import date, timedelta
from pathlib import Path

import pytest

from apsim_mcp import engine, metfile, metsource, primitives
from apsim_mcp.metsource import DailyRow, WeatherDownloadError
from apsim_mcp.session import SessionRegistry


def days(start: date, n: int, **vals) -> list[DailyRow]:
    base = dict(maxt=25.0, mint=12.0, radn=20.0, rain=1.0, vp=15.0)
    base.update(vals)
    return [DailyRow(day=start + timedelta(days=i), **base) for i in range(n)]


# --- resolve_years ----------------------------------------------------------
def test_resolve_years_default_last_30():
    s, e, notes = metsource.resolve_years(None, None, first_year=1980, last_year=2025,
                                          service="X")
    assert (s, e) == (1996, 2025) and "1996-2025" in notes[0]


def test_resolve_years_short_record_and_one_sided():
    assert metsource.resolve_years(None, None, first_year=2010, last_year=2025,
                                   service="X")[:2] == (2010, 2025)
    assert metsource.resolve_years(2020, None, first_year=1980, last_year=2025,
                                   service="X")[:2] == (2020, 2025)
    assert metsource.resolve_years(None, 2000, first_year=1980, last_year=2025,
                                   service="X")[:2] == (1980, 2000)


@pytest.mark.parametrize("s,e,msg", [(1970, 1990, "outside"), (2000, 2030, "outside"),
                                     (2010, 2000, "after"), ("x", None, "whole year")])
def test_resolve_years_errors(s, e, msg):
    with pytest.raises(WeatherDownloadError, match=msg):
        metsource.resolve_years(s, e, first_year=1980, last_year=2025, service="X")


# --- complete_days ----------------------------------------------------------
def test_complete_days_fills_short_gaps():
    rows = days(date(2020, 1, 1), 10)
    rows[3].maxt = None
    rows[4].rain = None
    del rows[6]                              # a whole day missing
    out, notes = metsource.complete_days(rows, date(2020, 1, 1), date(2020, 1, 10), "X")
    assert len(out) == 10 and out[6].day == date(2020, 1, 7)
    assert out[3].maxt == 25.0 and out[4].rain == 0.0 and out[6].rain == 0.0
    assert any("maxt" in n for n in notes) and any("rain" in n for n in notes)


def test_complete_days_first_day_missing_takes_next():
    rows = days(date(2020, 1, 1), 3)
    rows[0].radn = None
    rows[1].radn = 18.0
    out, _ = metsource.complete_days(rows, date(2020, 1, 1), date(2020, 1, 3), "X")
    assert out[0].radn == 18.0


def test_complete_days_long_gap_refused():
    rows = days(date(2020, 1, 1), 20)
    for r in rows[2:12]:
        r.mint = None
    with pytest.raises(WeatherDownloadError, match="10 days in a row"):
        metsource.complete_days(rows, date(2020, 1, 1), date(2020, 1, 20), "X")


def test_complete_days_optional_vp_dropped_when_patchy():
    rows = days(date(2020, 1, 1), 5)
    rows[2].vp = None
    out, _ = metsource.complete_days(rows, date(2020, 1, 1), date(2020, 1, 5), "X")
    assert all(r.vp is None for r in out)


def test_complete_days_swaps_and_clamps():
    rows = days(date(2020, 1, 1), 2)
    rows[0].maxt, rows[0].mint = 5.0, 9.0
    rows[1].radn, rows[1].rain = -0.2, -1.0
    out, notes = metsource.complete_days(rows, date(2020, 1, 1), date(2020, 1, 2), "X")
    assert (out[0].maxt, out[0].mint) == (9.0, 5.0)
    assert out[1].radn == 0.0 and out[1].rain == 0.0 and any("swapped" in n for n in notes)


def test_complete_days_nothing_returned():
    with pytest.raises(WeatherDownloadError, match="no daily values"):
        metsource.complete_days([], date(2020, 1, 1), date(2020, 1, 2), "X")


def test_complete_days_ignores_nan():
    rows = days(date(2020, 1, 1), 3)
    rows[1].maxt = float("nan")
    out, _ = metsource.complete_days(rows, date(2020, 1, 1), date(2020, 1, 3), "X")
    assert out[1].maxt == 25.0


# --- met_text / build_download -----------------------------------------------
def test_met_text_is_readable_by_metfile():
    rows, _ = metsource.complete_days(days(date(2019, 1, 1), 730), date(2019, 1, 1),
                                      date(2020, 12, 30), "X")
    text, tav, amp = metsource.met_text(rows, lat=41.9, lon=-93.6, comments=["hello"])
    assert text.startswith("[weather.met.weather]\n! hello\n")
    assert "latitude = 41.9000" in text and "longitude = -93.6000" in text
    header = next(ln for ln in text.splitlines() if ln.split()[:2] == ["year", "day"])
    assert header.split()[-1] == "vp" and "tav = " in text and "amp = " in text
    assert metfile.year_range(text) == (2019, 2020)
    assert tav == pytest.approx(18.5) and amp == pytest.approx(0.0)
    last = text.strip().splitlines()[-1].split()
    assert last[:2] == ["2020", "365"]


def test_met_text_without_vp():
    rows, _ = metsource.complete_days(days(date(2020, 1, 1), 3, vp=None), date(2020, 1, 1),
                                      date(2020, 1, 3), "X")
    text, _, _ = metsource.met_text(rows, lat=0, lon=0)
    assert "vp" not in text and "(hPa)" not in text


def test_build_download_writes_unique_file(tmp_path):
    a = metsource.build_download(days(date(2020, 1, 1), 366), dest_dir=str(tmp_path),
                                 source="fake", prefix="fake", service="Fake",
                                 label_head="Fake (1, -2)", attribution="Credit: Fake.",
                                 lat=1.0, lon=-2.0, start=date(2020, 1, 1),
                                 finish=date(2020, 12, 31), notes=["n1"], cell=(1.05, -2.05))
    b = metsource.build_download(days(date(2020, 1, 1), 366), dest_dir=str(tmp_path),
                                 source="fake", prefix="fake", service="Fake",
                                 label_head="Fake (1, -2)", attribution="Credit: Fake.",
                                 lat=1.0, lon=-2.0, start=date(2020, 1, 1),
                                 finish=date(2020, 12, 31))
    assert a.path != b.path and os.path.isfile(a.path) and os.path.isfile(b.path)
    assert os.path.basename(a.path).startswith("fake_1.00_m2.00_20200101_20201231_")
    assert a.label == "Fake (1, -2) 2020-2020" and a.years == "2020-2020"
    assert a.n_days == 366 and a.notes[0] == "n1" and (a.lat, a.lon) == (1.05, -2.05)
    text = Path(a.path).read_text(encoding="utf-8")
    assert "! Credit: Fake." in text and "latitude = 1.0500" in text


# --- http_get ---------------------------------------------------------------
def test_http_get_hides_secrets(monkeypatch):
    import urllib.error
    import urllib.request

    def boom(req, timeout):
        raise urllib.error.URLError("bad host for key=SECRET123")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(WeatherDownloadError) as ei:
        metsource.http_get("https://example.org/?key=SECRET123", "Svc", secrets=["SECRET123"])
    assert "SECRET123" not in str(ei.value) and "Svc" in str(ei.value)


def test_http_get_http_error_body(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad", {},
                                     io.BytesIO(b'{"reason":"Latitude must be in range"}'))
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(WeatherDownloadError, match="HTTP 400.*Latitude must be in range"):
        metsource.http_get("https://example.org/", "Svc")


def test_http_get_reply_cut_off_part_way(monkeypatch):
    import http.client
    import urllib.request

    def cut(req, timeout):
        raise http.client.IncompleteRead(b"half", 100)
    monkeypatch.setattr(urllib.request, "urlopen", cut)
    with pytest.raises(WeatherDownloadError, match="Svc.*IncompleteRead"):
        metsource.http_get("https://example.org/", "Svc")


def test_net_timeout_env(monkeypatch):
    monkeypatch.setenv("APSIM_MCP_NET_TIMEOUT", "7")
    assert metsource.net_timeout() == 7.0
    for bad in ("nope", "0", "-3", "inf", "nan"):
        monkeypatch.setenv("APSIM_MCP_NET_TIMEOUT", bad)
        assert metsource.net_timeout() == 45.0, bad


# --- wiring: a fake registered source ---------------------------------------
def make_fake_source(fail: str | None = None, setup: str | None = None):
    calls: list[dict] = []

    def fetch_met(dest_dir, *, lat, lon, start_year, end_year, today=None):
        calls.append({"dest": dest_dir, "lat": lat, "lon": lon, "start": start_year,
                      "end": end_year})
        if fail:
            raise WeatherDownloadError(fail)
        s = date(start_year or 2020, 1, 1)
        f = date(end_year or 2020, 12, 31)
        return metsource.build_download(days(s, (f - s).days + 1), dest_dir=dest_dir,
                                        source="fake", prefix="fake", service="Fake",
                                        label_head=f"Fake ({lat}, {lon})",
                                        attribution="Credit: Fake data.", lat=lat, lon=lon,
                                        start=s, finish=f, notes=["fake note"],
                                        cell=(round(lat, 1), round(lon, 1)))

    mod = types.SimpleNamespace(LABEL="Fake", ATTRIBUTION="Credit: Fake data.",
                                setup_problem=lambda: setup, fetch_met=fetch_met,
                                redact=lambda t: t.replace("SECRET", "<hidden>"))
    return mod, calls


class FakeModel:
    def __init__(self, clocks=("Clock",)):
        self.clocks = list(clocks)
        self.edits = []

    def inspect_model(self, model_type, fullpath=False):
        return self.clocks

    def edit_model(self, model_type, model_name, **kw):
        self.edits.append((model_name, kw))


@pytest.fixture
def session(monkeypatch, tmp_path):
    reg = SessionRegistry(id_gen=lambda: "S1")
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    model = FakeModel()
    calls = {"met": [], "web": []}
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (model, str(tmp_path / "scr")))
    monkeypatch.setattr(engine, "describe_model", lambda m: {})
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: calls["met"].append(p))
    monkeypatch.setattr(engine, "set_weather_web",
                        lambda m, *a, **k: calls["web"].append((a, k)))
    assert primitives.open_model("Wheat", "example").ok
    return reg.get("S1"), model, calls


@pytest.fixture
def fake(monkeypatch):
    mod, calls = make_fake_source()
    monkeypatch.setitem(primitives._MET_DOWNLOADS, "fake", mod)
    return mod, calls


def test_weather_sources_lists_registered(fake):
    assert primitives._weather_sources()[:2] == ("nasa", "silo")
    assert "fake" in primitives._weather_sources()
    assert primitives._weather_sources_text().endswith(" or 'fake'")


def test_set_weather_download_attaches_and_aligns(session, fake):
    sess, model, calls = session
    _, fcalls = fake
    er = primitives.set_weather(sess.id, lat=41.93, lon=-93.62, start=2019, end=2020,
                                source="fake")
    assert er.ok, er.error
    assert fcalls[0]["dest"] == os.path.join(sess.scratch_dir, "weather")
    assert len(calls["met"]) == 1 and not calls["web"]
    assert model.edits == [("Clock", {"Start": "2019-01-01", "End": "2020-12-31"})]
    edit = sess.edits[-1]
    assert edit["source"] == "Fake (41.93, -93.62) 2019-2020"
    assert edit["grid_cell"] == [41.9, -93.6] and edit["attribution"] == "Credit: Fake data."
    assert edit["tav"] is not None
    assert er.notes[0] == "fake note" and er.notes[-1] == "Credit: Fake data."
    assert sess.weather_source == "Fake (41.93, -93.62) 2019-2020"


def test_set_weather_download_errors(session, fake, monkeypatch):
    sess, model, calls = session
    assert "needs both lat and lon" in primitives.set_weather(sess.id, lat=1.0,
                                                              source="fake").error
    assert "out of range" in primitives.set_weather(sess.id, lat=91, lon=0,
                                                    source="fake").error
    assert "only works with source='silo'" in primitives.set_weather(
        sess.id, lat=1, lon=1, source="fake", station="41023").error
    assert "mode='point'" in primitives.set_weather(sess.id, mode="met_file", met_path="x.met",
                                                    source="fake").error
    bad, _ = make_fake_source(fail="no data here SECRET")
    monkeypatch.setitem(primitives._MET_DOWNLOADS, "fake", bad)
    er = primitives.set_weather(sess.id, lat=1, lon=1, source="fake")
    assert er.ok is False and er.error == "Fake weather failed: no data here <hidden>"
    unset, _ = make_fake_source(setup="Set FAKE_KEY in .env")
    monkeypatch.setitem(primitives._MET_DOWNLOADS, "fake", unset)
    assert primitives.set_weather(sess.id, lat=1, lon=1, source="fake").error == \
        "Set FAKE_KEY in .env"
    assert calls["met"] == [] and model.edits == []


def test_set_weather_unknown_source_lists_choices(session, fake):
    sess, _, _ = session
    er = primitives.set_weather(sess.id, lat=1, lon=1, source="bom")
    assert er.ok is False and er.error.startswith("source must be 'nasa', 'silo'")
    assert er.error.endswith("'fake'.")


def test_set_weather_download_attach_failure(session, fake, monkeypatch):
    sess, _, _ = session

    def bad(m, p):
        raise RuntimeError("cannot read SECRET")
    monkeypatch.setattr(engine, "set_weather_met", bad)
    er = primitives.set_weather(sess.id, lat=1, lon=1, start=2020, end=2020, source="fake")
    assert er.ok is False and "SECRET" not in er.error and "Fake" in er.error


def test_set_weather_download_no_clock(session, fake):
    sess, model, _ = session
    model.clocks = []
    er = primitives.set_weather(sess.id, lat=1, lon=1, start=2020, end=2020, source="fake")
    assert er.ok and any("Could not find a Clock" in n for n in er.notes)


def test_run_points_download_hook_and_labels(monkeypatch, fake, tmp_path):
    seen = {}

    def fake_run_points(*a, **k):
        seen.update(k)
        return [{"label": "Ames", "lat": 41.9, "lon": -93.6, "Yield": 9000.0, "ok": True,
                 "error": None, "n_rows": 5, "soil_ok": True}]
    monkeypatch.setattr(engine, "run_points", fake_run_points)
    r = primitives.run_points("Maize", [{"label": "Ames", "lat": 41.9, "lon": -93.6}],
                              weather_source="fake", start=2020, end=2020)
    assert r.ok and r.provenance["weather_source"] == "Fake"
    assert r.notes[-1] == "Credit: Fake data."
    model = FakeModel()
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: None)
    info = seen["weather"](model, 41.9, -93.6, str(tmp_path))
    assert info["years"] == "2020-2020" and info["label"] == "Fake (41.9, -93.6) 2020-2020"
    assert isinstance(info["notes"], list)  # what the download filled in, shown for each site
    assert model.edits == [("Clock", {"Start": "2020-01-01", "End": "2020-12-31"})]


def test_run_points_says_what_a_download_filled_in(monkeypatch, fake):
    def site(label, *notes):
        return {"label": label, "Yield": 1.0, "ok": True, "weather_years": "2020-2020",
                "soil_ok": True, "weather_notes": list(notes)}
    rows = [site("a", "same everywhere", "2 day(s) filled"), site("b", "same everywhere")]
    monkeypatch.setattr(engine, "run_points", lambda *a, **k: rows)
    r = primitives.run_points("Maize", [{}, {}], weather_source="fake", start=2020, end=2020)
    assert r.points[0]["weather_notes"] == ["2 day(s) filled"]
    assert "weather_notes" not in r.points[1]
    assert r.notes.count("same everywhere") == 1
    rows[:] = [site("a", "only here"), site("b")]
    r = primitives.run_points("Maize", [{}, {}], weather_source="fake", start=2020, end=2020)
    assert r.points[0]["weather_notes"] == ["only here"] and "only here" not in r.notes


def test_run_points_download_hook_errors(monkeypatch, tmp_path):
    bad, _ = make_fake_source(fail="SECRET broke")
    monkeypatch.setitem(primitives._MET_DOWNLOADS, "fake", bad)
    hook = primitives._download_point_weather("fake", 2020, 2020)
    with pytest.raises(RuntimeError, match="Fake weather failed: <hidden> broke"):
        hook(FakeModel(), 1.0, 1.0, str(tmp_path))
    ok, _ = make_fake_source()
    monkeypatch.setitem(primitives._MET_DOWNLOADS, "fake", ok)
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: None)
    with pytest.raises(RuntimeError, match="no Clock"):
        primitives._download_point_weather("fake", 2020, 2020)(FakeModel(clocks=[]), 1.0, 1.0,
                                                               str(tmp_path))


def test_run_points_download_setup_problem(monkeypatch):
    unset, _ = make_fake_source(setup="Set FAKE_KEY in .env")
    monkeypatch.setitem(primitives._MET_DOWNLOADS, "fake", unset)
    called = []
    monkeypatch.setattr(engine, "run_points", lambda *a, **k: called.append(1))
    r = primitives.run_points("Maize", [{"lat": 1, "lon": 1}], weather_source="fake")
    assert r.ok is False and r.error == "Set FAKE_KEY in .env" and not called


def test_run_points_nasa_has_no_hook(monkeypatch):
    seen = {}

    def fake_run_points(*a, **k):
        seen.update(k)
        return [{"label": "x", "lat": 1, "lon": 1, "Yield": 1.0, "ok": True, "error": None,
                 "n_rows": 1, "soil_ok": True}]
    monkeypatch.setattr(engine, "run_points", fake_run_points)
    r = primitives.run_points("Maize", [{"lat": 1, "lon": 1}])
    assert r.ok and "weather" not in seen and r.provenance["weather_source"] == "NASA POWER"
