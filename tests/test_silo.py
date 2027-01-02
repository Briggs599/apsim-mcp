"""Tests for SILO weather: silo.py, and its wiring into set_weather, run_points and
find_weather_stations. No network: ``silo._http_get`` is replaced with canned replies.

Fixtures in tests/fixtures/silo/ follow the layout of real SILO replies recorded by the
weatherOz R package (DataDrill and PatchedPoint ``format=apsim``, ``format=near``). The
Dalby values, the name-search layout and the error texts are made up for the tests.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from apsim_mcp import engine, primitives, silo
from apsim_mcp.session import SessionRegistry

FIX = Path(__file__).parent / "fixtures" / "silo"
EMAIL = "grower.dalby@example.com"
EMAIL_ENC = "grower.dalby%40example.com"
TODAY = date(2026, 12, 11)


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def q(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


class FakeNet:
    """Stands in for silo._http_get: records URLs, answers by endpoint."""

    def __init__(self, met: str = "datadrill_dalby_2020.met.txt", **over):
        self.urls: list[str] = []
        self.replies = {
            "DataDrill": fx(met),
            "apsim": fx("patchedpoint_041023_2020.met.txt"),
            "name": fx("stations_name_dalby.txt"),
            "near": fx("stations_near_41023.txt"),
            "all": fx("stations_all.txt"),
        }
        self.replies.update(over)

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        p = q(url)
        if "DataDrillDataset" in url:
            key = "DataDrill"
        elif p.get("format") == "apsim":
            key = "apsim"
        elif p.get("format") == "name":
            key = "name"
        elif p.get("station") == "15526":
            key = "all"
        else:
            key = "near"
        reply = self.replies[key]
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("SILO_EMAIL", EMAIL)
    silo.clear_station_cache()
    yield
    silo.clear_station_cache()


@pytest.fixture
def net(monkeypatch):
    n = FakeNet()
    monkeypatch.setattr(silo, "_http_get", n)
    return n


# --- URLs -------------------------------------------------------------------
def test_datadrill_url():
    url = silo.datadrill_url(-27.2, 151.25, date(1990, 1, 1), date(2020, 12, 31), EMAIL)
    assert url.startswith("https://www.longpaddock.qld.gov.au/cgi-bin/silo/DataDrillDataset.php?")
    assert q(url) == {"lat": "-27.2000", "lon": "151.2500", "start": "19900101",
                      "finish": "20201231", "format": "apsim", "username": EMAIL,
                      "password": "apirequest"}


def test_patched_point_url_normalises_station():
    url = silo.patched_point_url("041023", date(2000, 1, 1), date(2000, 12, 31), EMAIL)
    assert "PatchedPointDataset.php" in url
    p = q(url)
    assert p["station"] == "41023" and p["format"] == "apsim" and p["username"] == EMAIL


def test_station_search_urls_need_no_email():
    for url in (silo.name_search_url("Dalby"), silo.near_station_url(41023, 100),
                silo.all_stations_url()):
        assert "username" not in url and EMAIL not in url and EMAIL_ENC not in url
    assert q(silo.name_search_url("Dalby Airport")) == {"format": "name", "nameFrag": "Dalby_Airp"}
    assert q(silo.near_station_url("041023", 100)) == {
        "format": "near", "station": "41023", "radius": "100", "sortby": "dist"}
    assert q(silo.all_stations_url()) == {"format": "near", "station": "15526", "radius": "10000"}


def test_bad_station_and_name_rejected():
    with pytest.raises(silo.SiloError, match="station number"):
        silo.normalise_station("Dalby")
    with pytest.raises(silo.SiloError):
        silo.name_fragment("  !!  ")


# --- email ------------------------------------------------------------------
def test_email_missing_gives_setup_message(monkeypatch):
    monkeypatch.delenv("SILO_EMAIL", raising=False)
    msg = silo.email_problem()
    assert msg and "SILO_EMAIL" in msg and ".env" in msg


def test_email_malformed(monkeypatch):
    monkeypatch.setenv("SILO_EMAIL", "not an email")
    assert "does not look like an email" in silo.email_problem()
    assert "not an email" not in silo.email_problem()


def test_fetch_without_email_makes_no_request(monkeypatch, tmp_path, net):
    monkeypatch.delenv("SILO_EMAIL", raising=False)
    with pytest.raises(silo.SiloError, match="SILO_EMAIL"):
        silo.fetch_met(str(tmp_path), lat=-27.2, lon=151.25, start_year=2020, end_year=2020,
                       today=TODAY)
    assert net.urls == []


def test_redact_plain_encoded_and_query():
    text = f"a {EMAIL} b {EMAIL_ENC} c ?username=someone%40x.org&format=apsim"
    out = silo.redact(text, EMAIL)
    assert EMAIL not in out and EMAIL_ENC not in out and "someone" not in out
    assert out.count("<SILO_EMAIL>") == 3


def test_network_error_holding_url_is_redacted(monkeypatch, tmp_path):
    def boom(url):
        raise RuntimeError(f"connection reset fetching {url}")
    monkeypatch.setattr(silo, "_http_get", boom)
    with pytest.raises(silo.SiloError) as ei:
        silo.fetch_met(str(tmp_path), lat=-27.2, lon=151.25, start_year=2020, end_year=2020,
                       today=TODAY)
    assert EMAIL not in str(ei.value) and EMAIL_ENC not in str(ei.value)
    assert "<SILO_EMAIL>" in str(ei.value)


def test_error_body_echoing_email_is_redacted(monkeypatch, tmp_path):
    n = FakeNet(DataDrill=f"Sorry, user {EMAIL} has exceeded the daily limit.")
    monkeypatch.setattr(silo, "_http_get", n)
    with pytest.raises(silo.SiloError) as ei:
        silo.fetch_met(str(tmp_path), lat=-27.2, lon=151.25, start_year=2020, end_year=2020,
                       today=TODAY)
    assert EMAIL not in str(ei.value) and "exceeded" in str(ei.value)


def test_http_get_urlerror_is_redacted(monkeypatch):
    import urllib.error
    import urllib.request

    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError(f"bad host in {req.full_url}")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    url = silo.datadrill_url(-27.2, 151.25, date(2020, 1, 1), date(2020, 1, 5), EMAIL)
    with pytest.raises(silo.SiloError) as ei:
        silo._http_get(url)
    assert EMAIL not in str(ei.value) and EMAIL_ENC not in str(ei.value)


def test_http_get_uses_net_timeout(monkeypatch):
    import urllib.request

    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"ok"

    def fake_urlopen(req, timeout=None):
        seen["timeout"] = timeout
        return Resp()
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("APSIM_MCP_NET_TIMEOUT", "12")
    assert silo._http_get("https://example.invalid/") == "ok"
    assert seen["timeout"] == 12.0


# --- dates ------------------------------------------------------------------
def test_resolve_dates_defaults_to_last_30_complete_years():
    start, finish, notes = silo.resolve_dates(None, None, today=TODAY)
    assert (start, finish) == (date(1996, 1, 1), date(2025, 12, 31))
    assert any("30" in n for n in notes)


def test_resolve_dates_caps_finish_at_yesterday():
    start, finish, notes = silo.resolve_dates(2020, 2026, today=TODAY)
    assert start == date(2020, 1, 1) and finish == date(2026, 12, 10)
    assert any("yesterday" in n for n in notes)


def test_resolve_dates_only_start_runs_to_yesterday():
    assert silo.resolve_dates(2024, None, today=TODAY)[1] == date(2026, 12, 10)


def test_resolve_dates_rejects_bad_years():
    with pytest.raises(silo.SiloError, match="outside SILO's record"):
        silo.resolve_dates(1850, 1900, today=TODAY)
    with pytest.raises(silo.SiloError, match="outside SILO's record"):
        silo.resolve_dates(2020, 2030, today=TODAY)
    with pytest.raises(silo.SiloError, match="after end"):
        silo.resolve_dates(2010, 2000, today=TODAY)


def test_yesterday_uses_queensland_time():
    # 20:00 UTC on 11 Dec is already 06:00 on 12 Dec in Brisbane.
    assert silo.yesterday(datetime(2026, 12, 11, 20, 0, tzinfo=UTC)) == date(2026, 12, 11)
    assert silo.yesterday(datetime(2026, 12, 11, 10, 0, tzinfo=UTC)) == date(2026, 12, 10)


# --- validation -------------------------------------------------------------
def test_validate_good_datadrill():
    info = silo.validate_met(fx("datadrill_dalby_2020.met.txt"))
    assert (info.latitude, info.longitude, info.tav, info.amp) == (-27.2, 151.25, 19.62, 13.85)
    assert info.n_days == 5
    assert (info.first_date, info.last_date) == (date(2020, 1, 1), date(2020, 1, 5))
    assert info.station_number is None


def test_validate_good_patched_point_reads_station():
    info = silo.validate_met(fx("patchedpoint_041023_2020.met.txt"))
    assert info.station_number == "41023" and info.station_name == "Dalby Post Office"


@pytest.mark.parametrize("body,match", [
    (fx("error_rejected.txt"), "did not return weather data.*Sorry"),
    (fx("error_html.txt"), "403 ERROR"),
    ("", "empty reply"),
    ("[weather.met.weather]\nRequest Rejected\n", "rejected"),
])
def test_validate_rejects_error_replies(body, match):
    with pytest.raises(silo.SiloError, match=match):
        silo.validate_met(body)


def test_validate_rejects_missing_tav_and_rows():
    good = fx("datadrill_dalby_2020.met.txt")
    with pytest.raises(silo.SiloError, match="tav/amp"):
        silo.validate_met("\n".join(ln for ln in good.splitlines() if not ln.startswith("tav")))
    head = good.split("2020   1")[0]
    with pytest.raises(silo.SiloError, match="no daily rows"):
        silo.validate_met(head)


# --- fetch_met --------------------------------------------------------------
def test_fetch_datadrill_writes_unique_file(tmp_path, net):
    a = silo.fetch_met(str(tmp_path), lat=-27.18, lon=151.26, start_year=2020, end_year=2020,
                       today=TODAY)
    b = silo.fetch_met(str(tmp_path), lat=-27.18, lon=151.26, start_year=2020, end_year=2020,
                       today=TODAY)
    assert a.path != b.path and os.path.isabs(a.path)
    assert Path(a.path).read_text().startswith("[weather.met.weather]")
    assert a.dataset == "DataDrill"
    assert a.label == "SILO DataDrill (-27.18, 151.26) 2020-2020"
    assert (a.start, a.finish) == (date(2020, 1, 1), date(2020, 1, 5))
    assert any("ends 2020-01-05" in n for n in a.notes)
    sent = q(net.urls[0])
    assert sent["username"] == EMAIL
    assert (sent["start"], sent["finish"]) == ("20200101", "20201231")


def test_fetch_station_label(tmp_path, net):
    dl = silo.fetch_met(str(tmp_path), station="041023", start_year=2020, end_year=2020,
                        today=TODAY)
    assert dl.dataset == "PatchedPoint"
    assert dl.label == "SILO station 41023 Dalby Post Office 2020-2020"
    assert q(net.urls[0])["station"] == "41023"


def test_fetch_outside_australia_fails_before_request(tmp_path, net):
    with pytest.raises(silo.SiloError, match="outside SILO's Australian grid"):
        silo.fetch_met(str(tmp_path), lat=42.0, lon=-93.6, start_year=2020, end_year=2020,
                       today=TODAY)
    assert net.urls == []


def test_fetch_error_page_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(silo, "_http_get", FakeNet(DataDrill=fx("error_rejected.txt")))
    with pytest.raises(silo.SiloError):
        silo.fetch_met(str(tmp_path / "w"), lat=-27.2, lon=151.25, start_year=2020,
                       end_year=2020, today=TODAY)
    assert not (tmp_path / "w").exists() or not list((tmp_path / "w").iterdir())


# --- stations ---------------------------------------------------------------
def test_parse_station_lists():
    near = silo.parse_stations(fx("stations_near_41023.txt"))
    assert near[0] == {"id": "41023", "name": "Dalby Post Office", "lat": -27.1836,
                       "lon": 151.2636, "state": "QLD", "elevation_m": 343.8, "distance_km": 0.0}
    named = silo.parse_stations(fx("stations_name_dalby.txt"))
    # Real SILO reply (fetched 2026-12-11): header row, padded fields, no trailing pipe.
    assert [s["id"] for s in named] == ["41023", "41140", "41497", "41522"]
    assert named[3] == {"id": "41522", "name": "Dalby Airport", "lat": -27.16, "lon": 151.263,
                        "state": "QLD", "elevation_m": 346.2}


def test_parse_stations_rejects_error_text():
    with pytest.raises(silo.SiloError):
        silo.parse_stations(fx("error_rejected.txt"))
    assert silo.parse_stations("") == []


def test_haversine_one_degree_latitude():
    assert silo.haversine_km(-27.0, 151.0, -28.0, 151.0) == pytest.approx(111.2, abs=0.1)
    assert silo.haversine_km(-27.2, 151.25, -27.2, 151.25) == 0.0


def test_nearest_stations_fetches_list_once(net):
    a = silo.nearest_stations(-27.18, 151.26, limit=3)
    b = silo.nearest_stations(-27.55, 151.95, limit=1)
    assert [s["id"] for s in a] == ["41023", "41522", "41529"]
    assert a[0]["distance_km"] < 1.0 and a[2]["distance_km"] > 50
    assert b[0]["id"] == "41529"
    assert sum("15526" in u for u in net.urls) == 1


# --- primitives: set_weather ------------------------------------------------
class FakeModel:
    def __init__(self, clocks=("Clock",), fail=False):
        self.clocks = list(clocks)
        self.fail = fail
        self.edits = []

    def inspect_model(self, model_type, fullpath=False):
        assert model_type == "Models.Clock"
        return self.clocks

    def edit_model(self, model_type, model_name, **kw):
        if self.fail:
            raise RuntimeError("no such node")
        self.edits.append((model_name, kw))


@pytest.fixture
def session(monkeypatch, tmp_path):
    """An open session whose engine calls are recorded."""
    reg = SessionRegistry(id_gen=lambda: "S1")
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    model = FakeModel()
    calls = {"met": [], "web": []}
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (model, str(tmp_path / "scr")))
    monkeypatch.setattr(engine, "describe_model", lambda m: {})
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: calls["met"].append(p))
    monkeypatch.setattr(engine, "set_weather_web",
                        lambda m, *a, **k: calls["web"].append((a, k)))
    ms = primitives.open_model("Wheat", "example")
    assert ms.ok
    monkeypatch.setattr(silo, "yesterday", lambda now=None: date(2026, 12, 10))
    return reg.get("S1"), model, calls


def test_set_weather_default_is_still_nasa(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, start=2020, end=2020)
    assert er.ok and calls["web"] and not calls["met"] and net.urls == []


def test_set_weather_silo_datadrill(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, lat=-27.18, lon=151.26, start=2020, end=2020,
                                source="silo")
    assert er.ok, er.error
    assert len(calls["met"]) == 1 and not calls["web"]
    met = calls["met"][0]
    assert os.path.isfile(met) and met.startswith(os.path.join(sess.scratch_dir, "weather"))
    assert model.edits == [("Clock", {"Start": "2020-01-01", "End": "2020-01-05"})]
    edit = sess.edits[-1]
    assert edit["target"] == "weather"
    assert edit["source"] == "SILO DataDrill (-27.18, 151.26) 2020-2020"
    assert edit["years"] == "2020-2020" and edit["grid_cell"] == [-27.2, 151.25]
    assert "CC BY 4.0" in edit["attribution"]
    assert any("CC BY 4.0" in n for n in er.notes)
    assert any("Clock set to 2020-01-01 .. 2020-01-05" in n for n in er.notes)


def test_set_weather_station_implies_silo(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, station=41023, start=2020, end=2020)
    assert er.ok, er.error
    assert er.applied[0]["source"] == "SILO station 41023 Dalby Post Office 2020-2020"
    assert "PatchedPointDataset" in net.urls[0]


def test_set_weather_silo_never_leaks_email(session, net):
    sess, model, calls = session
    er = primitives.set_weather(sess.id, lat=-27.18, lon=151.26, start=2020, end=2020,
                                source="silo")
    blob = json.dumps([er.to_dict(), primitives._provenance(sess)])
    assert EMAIL not in blob and EMAIL_ENC not in blob
    assert EMAIL not in Path(calls["met"][0]).read_text()


def test_set_weather_silo_without_email(session, net, monkeypatch):
    sess, model, calls = session
    monkeypatch.delenv("SILO_EMAIL", raising=False)
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, source="silo")
    assert er.ok is False and "SILO_EMAIL" in er.error
    assert net.urls == [] and not calls["met"] and not sess.edits


def test_set_weather_silo_error_reply_fails_closed(session, monkeypatch):
    sess, model, calls = session
    monkeypatch.setattr(silo, "_http_get", FakeNet(DataDrill=fx("error_rejected.txt")))
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, start=2020, end=2020,
                                source="silo")
    assert er.ok is False and "SILO weather failed" in er.error and "Sorry" in er.error
    assert not calls["met"] and not model.edits and not sess.edits


def test_set_weather_silo_input_errors(session, net):
    sess, _, _ = session
    assert "lat and lon, or a station" in primitives.set_weather(sess.id, source="silo").error
    assert "outside SILO" in primitives.set_weather(
        sess.id, lat=42.0, lon=-93.6, source="silo").error
    assert "station number" in primitives.set_weather(sess.id, station="Dalby").error
    assert "source must be" in primitives.set_weather(sess.id, lat=1, lon=2, source="bom").error
    assert net.urls == []


def test_set_weather_silo_attach_failure_redacted(session, net, monkeypatch):
    sess, _, _ = session

    def bad_attach(m, p):
        raise RuntimeError(f"cannot read weather for {EMAIL}")
    monkeypatch.setattr(engine, "set_weather_met", bad_attach)
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, start=2020, end=2020,
                                source="silo")
    assert er.ok is False and EMAIL not in er.error


def test_set_weather_silo_warns_when_no_clock(session, net):
    sess, model, _ = session
    model.clocks = []
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, start=2020, end=2020,
                                source="silo")
    assert er.ok and any("Could not find a Clock" in n for n in er.notes)


# --- engine.align_clock -----------------------------------------------------
def test_align_clock_sets_every_clock():
    m = FakeModel(clocks=["Clock", "Clock2"])
    assert engine.align_clock(m, "1990-01-01", "2026-12-10") == 2
    assert m.edits[1] == ("Clock2", {"Start": "1990-01-01", "End": "2026-12-10"})


def test_align_clock_failure_returns_zero():
    assert engine.align_clock(FakeModel(fail=True), "1990-01-01", "1990-12-31") == 0


# --- find_weather_stations --------------------------------------------------
def test_find_stations_by_name(net):
    r = primitives.find_weather_stations(query="Dalby")
    assert r["ok"] and [s["id"] for s in r["stations"]] == ["41023", "41140", "41497", "41522"]
    assert q(net.urls[0])["nameFrag"] == "Dalby"


def test_find_stations_long_name_is_trimmed_and_noted(net):
    r = primitives.find_weather_stations(query="Dalby Airport")
    assert r["ok"] and any("Dalby_Airp" in n for n in r["notes"])


def test_find_stations_near_station_number(net):
    r = primitives.find_weather_stations(query="041023")
    assert r["ok"] and r["stations"][1]["distance_km"] == 3.2
    assert q(net.urls[0])["format"] == "near"


def test_find_stations_near_point(net):
    r = primitives.find_weather_stations(lat=-27.18, lon=151.26, limit=2)
    assert r["ok"] and [s["id"] for s in r["stations"]] == ["41023", "41522"]
    assert r["n_found"] == 2


def test_find_stations_name_sorted_by_distance(net):
    r = primitives.find_weather_stations(query="Dalby", lat=-27.15, lon=151.265)
    assert [s["id"] for s in r["stations"]][:2] == ["41522", "41497"]


def test_find_stations_input_errors(net):
    assert primitives.find_weather_stations()["ok"] is False
    assert primitives.find_weather_stations(lat=-27.0)["ok"] is False
    assert primitives.find_weather_stations(query="Dalby", limit="x")["ok"] is False
    assert net.urls == []


def test_find_stations_network_failure(monkeypatch):
    monkeypatch.setattr(silo, "_http_get", FakeNet(name=silo.SiloError("SILO answered HTTP 503")))
    r = primitives.find_weather_stations(query="Dalby")
    assert r["ok"] is False and "503" in r["error"]


# --- run_points -------------------------------------------------------------
def test_run_points_silo_needs_email(monkeypatch):
    monkeypatch.delenv("SILO_EMAIL", raising=False)
    called = []
    monkeypatch.setattr(engine, "run_points", lambda *a, **k: called.append(1))
    r = primitives.run_points("Wheat", [{"lat": -27.2, "lon": 151.25}], weather_source="silo")
    assert r.ok is False and "SILO_EMAIL" in r.error and not called


def test_run_points_bad_weather_source():
    r = primitives.run_points("Wheat", [{"lat": -27.2, "lon": 151.25}], weather_source="bom")
    assert r.ok is False and "weather_source" in r.error


def test_run_points_silo_passes_hook_and_labels(monkeypatch):
    seen = {}

    def fake_run_points(*a, **k):
        seen.update(k)
        return [{"label": "Dalby", "lat": -27.2, "lon": 151.25, "Yield": 3000.0, "ok": True,
                 "error": None, "n_rows": 5, "soil_ok": True}]
    monkeypatch.setattr(engine, "run_points", fake_run_points)
    r = primitives.run_points("Wheat", [{"label": "Dalby", "lat": -27.2, "lon": 151.25}],
                              weather_source="silo", start=2020, end=2020)
    assert r.ok and callable(seen["weather"])
    assert r.provenance["weather_source"] == "SILO DataDrill"
    assert any("CC BY 4.0" in n for n in r.notes)


def test_run_points_nasa_passes_no_hook(monkeypatch):
    seen = {}
    monkeypatch.setattr(engine, "run_points", lambda *a, **k: seen.update(k) or [])
    primitives.run_points("Wheat", [{"lat": -27.2, "lon": 151.25}])
    assert "weather" not in seen


def test_silo_point_hook_attaches_and_aligns(net, tmp_path, monkeypatch):
    monkeypatch.setattr(silo, "yesterday", lambda now=None: date(2026, 12, 10))
    attached = []
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: attached.append(p))
    model = FakeModel()
    hook = primitives._silo_point_weather(2020, 2020)
    info = hook(model, -27.2, 151.25, str(tmp_path))
    assert info["label"].startswith("SILO DataDrill (-27.2, 151.25)")
    assert info["years"] == "2020-2020"
    assert os.path.dirname(attached[0]) == str(tmp_path)
    assert model.edits == [("Clock", {"Start": "2020-01-01", "End": "2020-01-05"})]


def test_engine_run_points_uses_weather_hook(monkeypatch, tmp_path):
    class RunModel(FakeModel):
        def run(self, **k):
            pass

    class Frame:
        columns = ["Yield"]

        def __getitem__(self, k):
            class C:
                def tolist(self):
                    return [1000.0, 3000.0]
            return C()

    used = []
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    monkeypatch.setattr(engine, "load_model",
                        lambda s, t="example": (RunModel(), str(tmp_path / "pt")))
    monkeypatch.setattr(engine, "set_weather_web",
                        lambda *a, **k: pytest.fail("NASA path used with a weather hook"))
    monkeypatch.setattr(engine, "result_tables", lambda m: ["Report"])
    monkeypatch.setattr(engine, "results_frame", lambda m, r=None: Frame())
    rows = engine.run_points("Wheat", [{"label": "Dalby", "lat": -27.2, "lon": 151.25}],
                             "Yield", with_soil=False,
                             weather=lambda m, lat, lon, scr: used.append((lat, lon, scr)))
    assert rows[0]["ok"] and rows[0]["Yield"] == 2000.0
    assert used == [(-27.2, 151.25, str(tmp_path / "pt"))]


def test_silo_point_hook_fails_the_point_when_no_clock_is_set(net, tmp_path, monkeypatch):
    monkeypatch.setattr(silo, "yesterday", lambda now=None: date(2026, 12, 10))
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: None)
    monkeypatch.setattr(engine, "align_clock", lambda m, s, e: 0)
    hook = primitives._silo_point_weather(2020, 2020)
    with pytest.raises(RuntimeError, match="no Clock could be set"):
        hook(FakeModel(), -27.2, 151.25, str(tmp_path))


def test_set_weather_silo_records_provenance(monkeypatch, net, tmp_path):
    monkeypatch.setattr(silo, "yesterday", lambda now=None: date(2026, 12, 10))
    monkeypatch.setattr(engine, "set_weather_met", lambda m, p: None)
    reg = SessionRegistry()
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    sess = reg.open(FakeModel(), "Wheat", str(tmp_path))
    er = primitives.set_weather(sess.id, lat=-27.2, lon=151.25, source="silo",
                                start=2020, end=2020)
    assert er.ok, er.error
    assert sess.weather_source.startswith("SILO DataDrill (-27.2, 151.25)")
    assert sess.weather_years == "2020-2020"


# --- server registration ----------------------------------------------------
def test_server_registers_silo_parameters():
    pytest.importorskip("fastmcp")
    import asyncio

    from apsim_mcp.server import build_server

    mcp = build_server()
    tools = asyncio.run(mcp.list_tools())
    by_name = {t.name: t for t in tools}
    query = by_name["find_weather_stations"].parameters["properties"]["query"]
    assert {"type": "integer"} in query["anyOf"]    # a station number can come as a number
    sw = by_name["set_weather"].parameters["properties"]
    assert "source" in sw and "station" in sw
    assert "weather_source" in by_name["run_points"].parameters["properties"]
