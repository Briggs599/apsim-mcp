"""SSURGO (USDA NRCS Soil Data Access): parsing, component choice, layering, Saxton &
Rawls fill-ins, the APSoil-shaped profile, and set_soil(source='ssurgo').

The SDA reply in tests/fixtures/ssurgo/sda_ames_ia.json is synthetic, in the documented
``JSON+COLUMNNAME`` shape (header row, then string values, null for blanks)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from apsim_mcp import apsoil, primitives, ssurgo
from apsim_mcp.session import SessionRegistry

FIX = Path(__file__).parent / "fixtures" / "ssurgo"
LAT, LON = 42.03, -93.62


def _reply(name: str = "sda_ames_ia.json") -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _rows():
    return ssurgo.parse_table(_reply())


def _profile(name=None):
    comps = ssurgo.components(_rows())
    return ssurgo.map_component(ssurgo.pick_component(comps, name), LAT, LON)


# ---------------------------------------------------------------------------
# query and parsing
# ---------------------------------------------------------------------------
def test_point_query_puts_lon_first_and_joins_horizons():
    q = ssurgo.point_query(LAT, LON)
    assert "SDA_Get_Mukey_from_intersection_with_WktWgs84('point(-93.620000 42.030000)')" in q
    assert "LEFT JOIN chorizon h" in q and "c.compname" in q and "h.wthirdbar_r" in q


def test_parse_table_turns_numbers_into_floats_and_blanks_into_nan():
    rows = _rows()
    assert len(rows) == 6
    assert rows[0]["compname"] == "Clarion" and rows[0]["comppct_r"] == 85.0
    assert rows[0]["wthirdbar_r"] == 26.0 and rows[0]["mukey"] == "411520"
    assert math.isnan(rows[2]["wthirdbar_r"])          # Bw2 has no measured water


def test_parse_table_empty_reply_is_no_rows():
    assert ssurgo.parse_table(_reply("sda_empty.json")) == []
    assert ssurgo.parse_table("") == []


def test_parse_table_non_json_is_a_clear_error():
    with pytest.raises(ssurgo.SsurgoError, match="did not return JSON"):
        ssurgo.parse_table("<html>Service unavailable</html>")


# ---------------------------------------------------------------------------
# components
# ---------------------------------------------------------------------------
def test_components_sorted_by_share_with_horizons():
    comps = ssurgo.components(_rows())
    assert [c["compname"] for c in comps] == ["Clarion", "Webster", "Water"]
    assert [h["hzname"] for h in comps[0]["horizons"]] == ["Ap", "Bw", "Bw2", "C"]
    assert comps[2]["horizons"] == [] and comps[2]["usable"] is False


def test_pick_component_defaults_to_the_main_one_and_honours_a_name():
    comps = ssurgo.components(_rows())
    assert ssurgo.pick_component(comps, None)["compname"] == "Clarion"
    assert ssurgo.pick_component(comps, "webster")["compname"] == "Webster"


def test_pick_component_unknown_or_empty_names_fail_clearly():
    comps = ssurgo.components(_rows())
    with pytest.raises(ssurgo.SsurgoError, match="no component named 'Nicollet'.*Clarion"):
        ssurgo.pick_component(comps, "Nicollet")
    with pytest.raises(ssurgo.SsurgoError, match="no horizon data for component 'Water'"):
        ssurgo.pick_component(comps, "Water")
    with pytest.raises(ssurgo.SsurgoError, match="water, urban land or rock"):
        ssurgo.pick_component([c for c in comps if c["compname"] == "Water"], None)


def test_pick_component_skips_a_namesake_without_data():
    comps = [{"compname": "Miami", "usable": False}, {"compname": "Miami", "usable": True}]
    assert ssurgo.pick_component(comps, "miami") is comps[1]


def _hz(name, top, bottom, **kw):
    h = {k: math.nan for k in ssurgo._COLUMNS[11:]}
    h.update(hzname=name, hzdept_r=float(top), hzdepb_r=float(bottom))
    h.update(kw)
    return h


def test_usable_horizons_drop_an_empty_o_horizon_and_stop_at_bedrock():
    good = {"wthirdbar_r": 25.0, "wfifteenbar_r": 12.0}
    hz = [_hz("Oi", 0, 3), _hz("A", 3, 20, **good), _hz("Bt", 20, 60, **good), _hz("R", 60, 80)]
    keep, notes = ssurgo.usable_horizons(hz)
    assert [(h["hzname"], h["hzdept_r"], h["hzdepb_r"]) for h in keep] == [("A", 0, 17), ("Bt", 17, 57)]
    assert any("top 3 cm (Oi)" in n for n in notes)
    assert any("stops at 600 mm" in n and "R" in n for n in notes)


@pytest.mark.parametrize("depth, expect", [
    (1520, [150, 150, 300, 300, 300, 320]),         # 20 mm tail merged into the last layer
    (1000, [150, 150, 300, 300, 100]),
    (250, [150, 100]),
    (3000, [150, 150, 300, 300, 300, 300, 300, 200]),  # capped at 2 m
])
def test_layer_edges(depth, expect):
    assert ssurgo.layer_edges(depth) == expect


# ---------------------------------------------------------------------------
# Saxton & Rawls (2006)
# ---------------------------------------------------------------------------
def test_saxton_rawls_matches_the_papers_sandy_loam():
    # Saxton & Rawls 2006, Table 3: sandy loam (65% sand, 10% clay, 2.5% OM):
    # wilting point 8%, field capacity 18%, saturation 45%, Ks 50.3 mm/h, BD 1.46.
    r = ssurgo.saxton_rawls(65, 10, 2.5)
    assert r["LL15"] == pytest.approx(0.08, abs=0.005)
    assert r["DUL"] == pytest.approx(0.18, abs=0.005)
    assert r["SAT"] == pytest.approx(0.45, abs=0.005)
    assert r["BD"] == pytest.approx(1.46, abs=0.01)
    assert r["KS"] / 24 == pytest.approx(50.3, rel=0.02)


# ---------------------------------------------------------------------------
# mapping one component
# ---------------------------------------------------------------------------
def test_map_component_layers_and_measured_values():
    p = _profile()
    ph = p["physical"]
    assert ph["Thickness"] == [150, 150, 300, 300, 300, 320]
    assert ph["DUL"][0] == 0.26 and ph["LL15"][0] == 0.13 and ph["SAT"][0] == 0.45
    assert ph["BD"][0] == 1.35 and ph["KS"][0] == pytest.approx(9 * 86.4)
    # 150-300 mm: 80 mm of Ap (DUL 26%) and 70 mm of Bw (24%)
    assert ph["DUL"][1] == pytest.approx(round((26 * 80 + 24 * 70) / 150 / 100, 3))
    assert ph["AirDry"][:3] == [0.065, round(ph["LL15"][1] * 0.8, 3), ph["LL15"][2]]
    assert ph["ParticleSizeClay"][0] == 22.0 and ph["DULMetadata"][0] == "SSURGO"


def test_map_component_fills_a_blank_horizon_with_saxton_rawls():
    p = _profile()
    ph = p["physical"]
    # 600-900 mm is all Bw2, which has texture and OM but no water, BD or Ksat.
    assert ph["DULMetadata"][3] == ssurgo.PTF_TAG and ph["BDMetadata"][3] == ssurgo.PTF_TAG
    est = ssurgo.saxton_rawls(45, 22, 0.5)
    assert ph["DUL"][3] == pytest.approx(est["DUL"], abs=0.001)
    assert ph["LL15"][3] == pytest.approx(est["LL15"], abs=0.001)
    assert ph["DULMetadata"][4] == f"SSURGO and {ssurgo.PTF_TAG}"  # Bw2 ends inside 900-1200 mm
    assert ph["DULMetadata"][5] == "SSURGO"                    # C horizon is measured
    assert any("Saxton & Rawls" in n for n in p["notes"])


def test_map_component_organic_chemical_and_descriptive_fields():
    p = _profile()
    org, ch, soil = p["organic"], p["chemical"], p["soil"]
    assert org["Carbon"][0] == round(4.0 / 1.724, 3) and org["CarbonUnits"] == "Total"
    assert len(org["FOM"]) == 6 and org["FInert"][:2] == [0.4, 0.6]
    assert ch["PH"][0] == 6.3 and ch["PHUnits"] == "Water" and ch["CEC"][0] == 22.0
    assert soil["Country"] == "USA" and soil["State"] == "IA" and soil["LocalName"] == "Clarion"
    assert soil["SoilType"] == "Typic Hapludolls" and "mukey 411520" in soil["DataSource"]
    assert "RecordNumber" not in soil
    assert p["water_balance"]["SWCON"] == [0.3] * 6
    assert p["full_name"].startswith("Clarion (85% of map unit 411520")


def test_mapped_profile_passes_apsims_checks_with_generic_crops():
    p = _profile()
    ssurgo.add_crops(p, ["wheat", "maize"])
    assert apsoil.check_profile(p, crops=["wheat", "maize"]) == []
    assert p["crops"]["maize"]["LL"] == p["physical"]["LL15"]
    assert p["crops"]["maize"]["KL"] == [0.06] * 6


def test_sat_is_capped_by_bulk_density_and_order_kept():
    comp = {"compname": "Dense", "comppct_r": 100.0, "mukey": "1", "muname": "m",
            "areasymbol": "KS001", "cokey": "2", "areaname": "a", "taxsubgrp": None,
            "taxorder": None, "horizons": [
                _hz("A", 0, 30, dbthirdbar_r=1.8, wthirdbar_r=33.0, wfifteenbar_r=30.0,
                    wsatiated_r=40.0, ksat_r=1.0, om_r=1.0, sandtotal_r=20.0,
                    claytotal_r=40.0, ph1to1h2o_r=7.0)]}
    p = ssurgo.map_component(comp, 38.0, -98.0)
    ph = p["physical"]
    assert ph["SAT"][0] <= round(1 - 1.8 / 2.65, 3) and ph["DUL"][0] < ph["SAT"][0]
    assert ph["LL15"][0] < ph["DUL"][0]
    assert any("Adjusted to pass APSIM's soil checks" in n for n in p["notes"])
    ssurgo.add_crops(p, ["wheat"])
    assert apsoil.check_profile(p, crops=["wheat"]) == []


def _map(*horizons, **comp):
    base = {"compname": "Test", "comppct_r": 100.0, "mukey": "1", "muname": "m",
            "areasymbol": "KS001", "cokey": "2", "areaname": "a", "horizons": list(horizons)}
    return ssurgo.map_component({**base, **comp}, 38.0, -98.0)


LOAM = {"dbthirdbar_r": 1.3, "wthirdbar_r": 34.0, "wfifteenbar_r": 18.0, "wsatiated_r": 48.0,
        "ksat_r": 9.0, "om_r": 3.0, "sandtotal_r": 40.0, "claytotal_r": 20.0, "ph1to1h2o_r": 6.5}


def test_blank_horizon_is_estimated_not_copied_from_the_one_above():
    # Layer 3 (300-600 mm) is 20 mm of the loam and 280 mm of sand with no water values.
    p = _map(_hz("A", 0, 32, **LOAM),
             _hz("C", 32, 90, om_r=0.5, sandtotal_r=90.0, claytotal_r=4.0))
    ph = p["physical"]
    sand = ssurgo.saxton_rawls(90, 4, 0.5)
    assert ph["DUL"][2] == pytest.approx((0.34 * 20 + sand["DUL"] * 280) / 300, abs=0.001)
    assert ph["LL15"][2] == pytest.approx((0.18 * 20 + sand["LL15"] * 280) / 300, abs=0.001)
    assert ph["BD"][2] == pytest.approx((1.3 * 20 + sand["BD"] * 280) / 300, abs=0.001)
    assert ph["KS"][2] == pytest.approx((9 * 86.4 * 20 + sand["KS"] * 280) / 300, abs=0.01)
    assert ph["DULMetadata"] == ["SSURGO", "SSURGO", f"SSURGO and {ssurgo.PTF_TAG}",
                                 ssurgo.PTF_TAG]


def test_a_blank_horizon_without_texture_is_named_in_the_notes():
    bare = {"om_r": 1.0, "wthirdbar_r": 30.0, "wfifteenbar_r": 15.0}
    p = _map(_hz("A", 0, 32, **LOAM), _hz("B", 32, 58, **bare), _hz("C", 58, 90, **LOAM))
    assert any("layer 3 BD, layer 3 SAT, layer 3 KS" in n and "stands in" in n for n in p["notes"])


def test_nearly_pure_sand_maps():
    p = _map(_hz("C", 0, 60, om_r=0.1, sandtotal_r=98.0, claytotal_r=1.0))
    assert p["physical"]["LL15"][0] == ssurgo.MIN_LL15 < p["physical"]["DUL"][0]
    ssurgo.add_crops(p, ["wheat"])
    assert apsoil.check_profile(p, crops=["wheat"]) == []


def test_peat_keeps_its_bulk_density():
    peat = {**LOAM, "dbthirdbar_r": 0.25, "wsatiated_r": 85.0, "wthirdbar_r": 60.0}
    p = _map(_hz("Oap", 0, 60, **peat))
    assert set(p["physical"]["BD"]) == {0.25} and set(p["physical"]["SAT"]) == {0.85}
    assert not any("Adjusted" in n for n in p["notes"])
    ssurgo.add_crops(p, ["wheat"])
    assert apsoil.check_profile(p, crops=["wheat"]) == []


def test_changed_bulk_density_is_noted():
    p = _map(_hz("O", 0, 15, **{**LOAM, "dbthirdbar_r": 0.05}))
    assert p["physical"]["BD"] == [0.1]
    assert any("layer 1 BD changed from 0.05 to 0.10" in n for n in p["notes"])


def test_notes_say_runoff_settings_are_the_old_soils():
    p = _map(_hz("A", 0, 60, **LOAM), hydgrp="D")
    assert any("CN2Bare" in n and "hydrologic group is D" in n for n in p["notes"])


# ---------------------------------------------------------------------------
# network
# ---------------------------------------------------------------------------
def test_fetch_soil_posts_the_query_as_json(monkeypatch):
    seen = {}

    def fake_post(url, body):
        seen["url"], seen["body"] = url, json.loads(body)
        return _reply()

    monkeypatch.setattr(ssurgo, "_http_post", fake_post)
    p = ssurgo.fetch_soil(LAT, LON)
    assert seen["url"] == ssurgo.SDA_URL and seen["body"]["format"] == "JSON+COLUMNNAME"
    assert "point(-93.620000 42.030000)" in seen["body"]["query"]
    assert p["name"] == "Clarion"
    assert [c["name"] for c in p["components"]] == ["Clarion", "Webster", "Water"]
    assert "Webster 10%" in ssurgo.components_note(p)
    assert ssurgo.provenance(p).startswith("SSURGO: Clarion (85% of map unit") and \
        ssurgo.provenance(p).endswith("0-152 cm")


def test_fetch_soil_outside_the_us(monkeypatch):
    monkeypatch.setattr(ssurgo, "_http_post", lambda url, body: "{}")
    with pytest.raises(ssurgo.SsurgoError, match="United States"):
        ssurgo.fetch_soil(51.5, -0.1)


def test_http_post_errors_are_plain(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    def http_error(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "Server Error", {},
                                     io.BytesIO(b"Invalid query: syntax"))

    monkeypatch.setattr(urllib.request, "urlopen", http_error)
    with pytest.raises(ssurgo.SsurgoError, match="HTTP 500: Invalid query"):
        ssurgo.run_query("SELECT 1")

    def slow(req, timeout):
        raise TimeoutError

    monkeypatch.setattr(urllib.request, "urlopen", slow)
    with pytest.raises(ssurgo.SsurgoError, match="did not answer"):
        ssurgo.run_query("SELECT 1")


# ---------------------------------------------------------------------------
# set_soil(source='ssurgo')
# ---------------------------------------------------------------------------
@pytest.fixture
def reg(monkeypatch):
    r = SessionRegistry(clock=lambda: 1000.0, id_gen=iter(f"S{i}" for i in range(1, 99)).__next__)
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _session(reg) -> str:
    return reg.open(object(), "Maize", "scratch_x").id


def test_tool_set_soil_ssurgo_ok(reg, monkeypatch):
    sid = _session(reg)
    monkeypatch.setattr(ssurgo, "_http_post", lambda url, body: _reply())
    monkeypatch.setattr(primitives.engine, "list_of_type",
                        lambda m, t, fullpath=False: ["Maize"] if t == "Models.PMF.Plant" else [])
    seen = {}

    def fake_apply(model, profile, fraction_full=None):
        seen["profile"], seen["fraction"] = profile, fraction_full
        return {"crops": {"MaizeSoil": "maize"}, "fraction_full": 0.8,
                "notes": profile["notes"] + ["n1"]}

    monkeypatch.setattr(primitives.engine, "set_soil_apsoil", fake_apply)
    er = primitives.set_soil(sid, lat=LAT, lon=LON, source="ssurgo", fraction_full=0.8)
    assert er.ok, er.error
    assert set(seen["profile"]["crops"]) == {"maize"} and seen["fraction"] == 0.8
    a = er.applied[0]
    assert a["source"].startswith("SSURGO: Clarion") and a["layers"] == 6 and a["depth_mm"] == 1520
    assert a["crops"] == {"MaizeSoil": "SSURGO generic (LL=LL15, KL=0.06, XF=1)"}
    assert a["component"]["compname"] == "Clarion"
    assert any("This map unit's components" in n for n in er.notes)
    assert er.notes[-1].startswith("Soil data: Soil Survey Staff")
    assert reg.get(sid).edits[-1]["source"] == a["source"]


def test_tool_set_soil_ssurgo_named_component(reg, monkeypatch):
    sid = _session(reg)
    monkeypatch.setattr(ssurgo, "_http_post", lambda url, body: _reply())
    monkeypatch.setattr(primitives.engine, "list_of_type", lambda m, t, fullpath=False: [])
    monkeypatch.setattr(primitives.engine, "set_soil_apsoil",
                        lambda m, p, fraction_full=None: {"crops": {}, "notes": []})
    er = primitives.set_soil(sid, lat=LAT, lon=LON, source="ssurgo", soil_name="Webster")
    assert er.ok, er.error
    assert er.applied[0]["source"].startswith("SSURGO: Webster (10% of map unit")


@pytest.mark.parametrize("kw, msg", [
    ({"source": "ssurgo"}, "needs lat and lon"),
    ({"source": "ssurgo", "lat": 42.0}, "both lat and lon"),
    ({"source": "ssurgo", "lat": 42.0, "lon": -93.0, "fraction_full": -0.1}, "fraction_full"),
])
def test_tool_set_soil_ssurgo_bad_input(reg, monkeypatch, kw, msg):
    sid = _session(reg)

    def no_network(url, body):
        raise AssertionError("network touched before input checks")

    monkeypatch.setattr(ssurgo, "_http_post", no_network)
    er = primitives.set_soil(sid, **kw)
    assert er.ok is False and msg in er.error


def test_tool_set_soil_ssurgo_errors_change_nothing(reg, monkeypatch):
    sid = _session(reg)

    def down(url, body):
        raise ssurgo.SsurgoError("could not reach Soil Data Access (refused).")

    monkeypatch.setattr(ssurgo, "_http_post", down)
    er = primitives.set_soil(sid, lat=LAT, lon=LON, source="ssurgo")
    assert er.ok is False and "Soil Data Access" in er.error and reg.get(sid).edits == []
    monkeypatch.setattr(ssurgo, "_http_post", lambda url, body: "{}")
    er = primitives.set_soil(sid, lat=51.5, lon=-0.1, source="ssurgo")
    assert er.ok is False and "United States" in er.error


def test_tool_set_soil_ssurgo_write_failure_warns(reg, monkeypatch):
    sid = _session(reg)
    monkeypatch.setattr(ssurgo, "_http_post", lambda url, body: _reply())
    monkeypatch.setattr(primitives.engine, "list_of_type", lambda m, t, fullpath=False: [])

    def crash(model, profile, fraction_full=None):
        raise RuntimeError("CLR said no")

    monkeypatch.setattr(primitives.engine, "set_soil_apsoil", crash)
    er = primitives.set_soil(sid, lat=LAT, lon=LON, source="ssurgo")
    assert er.ok is False and "partly changed" in er.error


def test_server_offers_ssurgo():
    pytest.importorskip("fastmcp")
    import asyncio

    from apsim_mcp.server import build_server

    tools = {t.name: t for t in asyncio.run(build_server().list_tools())}
    assert "ssurgo" in tools["set_soil"].parameters["properties"]["source"]["enum"]
