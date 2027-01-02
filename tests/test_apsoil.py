"""Tests for APSoil support: XML parsing and mapping (apsoil.py), the engine write plan
(engine.set_soil_apsoil, against fake nodes) and the find_soils / set_soil tools.

Fixtures in tests/fixtures/apsoil:
- testfolder.xml, testsoil12.xml: real soil files from the APSoil repo's own tests
  (github.com/APSIMInitiative/APSoil, Tests/). testfolder.xml is an old APSIM Classic file
  (lower-case <folder> root) with two Billa Billa soils from the Darling Downs.
  testsoil12.xml is the current FullSoil shape (<Folder> root) and declares utf-16 while
  being plain ASCII, as some service responses do.
- fullsoil_billa_billa_no036.xml: the No036 soil from testfolder.xml in the FullSoil shape
  the service returns for one soil.
- search_extendedinfo.xml, search_names.xml: search responses built from those two soils
  in the documented ExtendedInfo / Names shapes (API/UPDATE.md in the APSoil repo).
"""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from apsim_mcp import apsoil, engine, primitives
from apsim_mcp.session import SessionRegistry

FIX = Path(__file__).parent / "fixtures" / "apsoil"
NO036 = "Soils/Australia/NSW/Grey Vertosol-Mt Carmel (Billa Billa No036)"
NO066 = "Soils/Australia/Queensland/Darling Downs and Granite Belt/Red Chromosol (Billa Billa No066)"
# A point between the two Billa Billa soils, nearer No036.
LAT, LON = -28.14, 150.35


def _read(name: str) -> bytes:
    return (FIX / name).read_bytes()


def _soils(name: str) -> dict:
    return {full: el for full, el in apsoil.parse_full_soils(_read(name))}


def _no036() -> dict:
    return apsoil.map_soil(_soils("testfolder.xml")[NO036], NO036)


def _fake_fetch(routes: dict[str, str], seen: list | None = None):
    """Answer each URL with the fixture whose key (an output= value) appears in it."""
    def fetch(url: str) -> bytes:
        if seen is not None:
            seen.append(url)
        for key, fname in routes.items():
            if f"output={key}" in url:
                return _read(fname)
        raise AssertionError(f"unexpected URL {url}")
    return fetch


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------
def test_parse_old_classic_folder_builds_full_names():
    names = list(_soils("testfolder.xml"))
    assert names == [NO066, NO036]


def test_parse_fullsoil_with_wrong_utf16_declaration():
    soils = apsoil.parse_full_soils(_read("testsoil12.xml"))
    assert [n for n, _ in soils] == ["Soils/Clay (Kerikeri No1353)",
                                     "Soils/Red Chromosol (Billa Billa No066)"]


def test_parse_real_utf16_bytes():
    text = _read("search_names.xml").decode("utf-8").replace('encoding="utf-8"', 'encoding="utf-16"')
    assert apsoil.parse_names(text.encode("utf-16")) == [NO036, NO066]


def test_parse_names():
    assert apsoil.parse_names(_read("search_names.xml")) == [NO036, NO066]


def test_parse_extended_info():
    infos = apsoil.parse_soil_infos(_read("search_extendedinfo.xml"))
    assert [i["name"] for i in infos] == [NO036, NO066]
    first = infos[0]
    assert first["asc_order"] == "Vertosol" and first["latitude"] == -28.127
    assert set(first["crops"]) == {"wheat", "barley", "cotton", "sorghum", "fababean"}
    assert first["crops"]["fababean"]["XF"] == [1, 1, 1, 1, 0.5, 0, 0]


# ---------------------------------------------------------------------------
# mapping onto NG node properties
# ---------------------------------------------------------------------------
def test_map_physical_arrays_match_the_xml():
    p = _no036()["physical"]
    assert p["Thickness"] == [150, 150, 300, 300, 300, 300, 300]
    assert p["BD"] == [1.28, 1.26, 1.32, 1.34, 1.36, 1.35, 1.34]
    assert p["AirDry"][0] == 0.105 and p["LL15"][0] == 0.21
    assert p["DUL"] == [0.44, 0.45, 0.42, 0.41, 0.41, 0.41, 0.42]
    assert p["SAT"][-1] == 0.47
    assert p["KS"] is None                       # No036 has no KS
    assert p["DULMetadata"][0] == "Field measured and checked for sensibility"
    for prop in ("ParticleSizeClay", "ParticleSizeSand", "ParticleSizeSilt", "Rocks", "Texture"):
        assert p[prop] is None                   # cleared, so old values don't survive


def test_map_ks_when_present_and_empty_tag():
    soils = _soils("testsoil12.xml")
    kerikeri = apsoil.map_soil(soils["Soils/Clay (Kerikeri No1353)"])
    assert kerikeri["physical"]["KS"] == [1991.893, 339.391, 129.04, 130.089, 141.539, 85.509]
    billa = apsoil.map_soil(soils["Soils/Red Chromosol (Billa Billa No066)"])
    assert billa["physical"]["KS"] is None       # <KS />


def test_map_crops_lowercase_with_all_layers():
    crops = _no036()["crops"]
    assert sorted(crops) == ["barley", "cotton", "fababean", "sorghum", "wheat"]
    w = crops["wheat"]
    assert w["LL"] == [0.21, 0.21, 0.23, 0.26, 0.33, 0.34, 0.42]
    assert w["KL"] == [0.06, 0.06, 0.06, 0.04, 0.04, 0.02, 0.02]
    assert w["XF"] == [1.0] * 7


def test_walkley_black_carbon_is_converted_to_total():
    prof = _no036()
    o = prof["organic"]
    assert o["Carbon"] == pytest.approx([0.78, 0.624, 0.39, 0.117, 0.078, 0.078, 0.091])
    assert o["CarbonUnits"] == "Total"
    assert any("Walkley-Black" in n for n in prof["notes"])


def test_total_carbon_is_left_alone():
    prof = apsoil.map_soil(_soils("testsoil12.xml")["Soils/Clay (Kerikeri No1353)"])
    assert prof["organic"]["Carbon"] == [8.4, 3.3, 2.4, 1.4, 1.1, 0.9]
    assert not any("Walkley" in n for n in prof["notes"])


def test_unknown_carbon_units_fail():
    xml = _read("fullsoil_billa_billa_no036.xml").replace(b"WalkleyBlack", b"Mystery")
    with pytest.raises(ValueError, match="organic carbon units"):
        apsoil.map_soil(apsoil.parse_full_soils(xml)[0][1])


def test_ph_in_cacl2_is_converted_to_water():
    xml = _read("fullsoil_billa_billa_no036.xml").replace(b"<PHUnits>Water", b"<PHUnits>CaCl2")
    prof = apsoil.map_soil(apsoil.parse_full_soils(xml)[0][1])
    assert prof["chemical"]["PH"][0] == pytest.approx(7.7 * 1.1045 - 0.1375)
    assert prof["chemical"]["PHUnits"] == "Water"
    assert any("CaCl2" in n for n in prof["notes"])


def test_ph_in_water_is_left_alone():
    ch = _no036()["chemical"]
    assert ch["PH"] == [7.7, 8.4, 8.9, 9.2, 8.5, 5.6, 5.2]
    assert ch["EC"][0] == 0.164 and ch["CEC"][0] == 27.08919 and ch["ESP"] is not None


def test_organic_scalars_become_arrays_and_fom_is_spread():
    o = _no036()["organic"]
    assert o["SoilCNRatio"] == [12.0] * 7
    assert o["FOMCNRatio"] == 40.0
    assert o["FBiom"][0] == 0.04 and o["FInert"][-1] == 1
    assert sum(o["FOM"]) == pytest.approx(1000.0)                 # RootWt
    assert all(a > b for a, b in zip(o["FOM"], o["FOM"][1:], strict=False))     # declines with depth


def test_water_balance_mapping_skips_nan_scalars():
    wb = _no036()["water_balance"]
    assert wb["SWCON"] == [0.3] * 7
    assert wb["CN2Bare"] == 73 and wb["Salb"] == 0.12
    assert wb["SummerDate"] == "1-Nov" and wb["WinterDate"] == "1-Apr"
    assert "DischargeWidth" not in wb and "CatchmentArea" not in wb   # NaN in APSoil


def test_soil_descriptive_fields():
    s = _no036()["soil"]
    assert s["ASCOrder"] == "Vertosol" and s["Site"] == "Billa Billa"
    assert s["Latitude"] == -28.127 and s["RecordNumber"] == 2


def test_blank_descriptive_fields_clear_the_old_soils_text():
    xml = _read("fullsoil_billa_billa_no036.xml").replace(b"Vertosol", b"")
    s = apsoil.map_soil(apsoil.parse_full_soils(xml)[0][1])["soil"]
    assert s["ASCOrder"] is None


def test_missing_soil_water_and_blank_organic_layers_are_noted():
    soil = apsoil.parse_full_soils(_read("fullsoil_billa_billa_no036.xml"))[0][1]
    soil.remove(soil.find("SoilWater"))
    soil.find("SoilOrganicMatter").find("OC")[-1].text = "NaN"
    notes = " ".join(apsoil.map_soil(soil)["notes"])
    assert "no SoilWater section" in notes and "blank layers in Carbon;" in notes


def test_missing_organic_carbon_fails():
    xml = _read("fullsoil_billa_billa_no036.xml")
    start, end = xml.index(b"<OC>"), xml.index(b"</OC>") + len(b"</OC>")
    with pytest.raises(ValueError, match="organic carbon"):
        apsoil.map_soil(apsoil.parse_full_soils(xml[:start] + xml[end:])[0][1])


# ---------------------------------------------------------------------------
# consistency checks
# ---------------------------------------------------------------------------
def test_real_soils_pass_the_checks():
    for full, el in apsoil.parse_full_soils(_read("testfolder.xml")):
        assert apsoil.check_profile(apsoil.map_soil(el, full)) == []


@pytest.mark.parametrize("mutate, expect", [
    (lambda p: p["physical"]["DUL"].__setitem__(2, 0.1), "DUL 0.100 is below LL15"),
    (lambda p: p["physical"]["SAT"].__setitem__(0, 0.6), "SAT 0.600 is above 0.517"),
    (lambda p: p["physical"]["SAT"].__setitem__(1, 0.3), "SAT 0.300 is below DUL"),
    (lambda p: p["physical"]["BD"].pop(), "BD has 6 values for 7 layers"),
    (lambda p: p["physical"]["LL15"].__setitem__(0, 0.05), "LL15 0.050 is below AirDry"),
    (lambda p: p["crops"]["wheat"]["LL"].__setitem__(0, 0.5), "wheat layer 1: LL 0.500 is above DUL"),
    (lambda p: p["crops"]["wheat"]["LL"].__setitem__(1, 0.1), "wheat layer 2: LL 0.100 is below AirDry"),
    (lambda p: p["crops"]["wheat"]["KL"].__setitem__(0, 1.5), "wheat layer 1: KL 1.500"),
    (lambda p: p["crops"]["wheat"].__setitem__("XF", [0.0] * 7), "wheat: XF sums to 0"),
    (lambda p: p["crops"]["wheat"]["KL"].pop(), "wheat: KL has 6 values for 7 layers"),
    (lambda p: p["crops"]["wheat"].__setitem__("Thickness", [100] * 7), "crop layers"),
    (lambda p: p["chemical"]["PH"].__setitem__(0, 2.0), "pH 2.00 is outside"),
    (lambda p: p["physical"].__setitem__("KS", [10, 0, 5, 5, 5, 5, 5]), "layer 2: KS must be > 0"),
])
def test_checks_catch_bad_layers(mutate, expect):
    prof = _no036()
    mutate(prof)
    probs = apsoil.check_profile(prof, crops=["wheat"])
    assert any(expect in s for s in probs), probs


def test_checks_only_cover_requested_crops():
    prof = _no036()
    prof["crops"]["barley"]["KL"][0] = 5.0
    assert apsoil.check_profile(prof, crops=["wheat"]) == []
    assert apsoil.check_profile(prof, crops=["barley"])


# ---------------------------------------------------------------------------
# crops
# ---------------------------------------------------------------------------
def test_match_crops_maps_model_crop_and_defaults_others():
    assign, missing = apsoil.match_crops(_no036(), ["WheatSoil", "ChickpeaSoil"], ["Wheat"])
    assert assign == {"WheatSoil": "wheat", "ChickpeaSoil": None}
    assert missing == []


def test_match_crops_flags_a_grown_crop_the_soil_lacks():
    prof = _no036()
    assign, missing = apsoil.match_crops(prof, ["WheatSoil", "ChickpeaSoil"], ["Wheat", "Chickpea"])
    assert missing == ["Chickpea"]
    msg = apsoil.missing_crop_message(prof, missing)
    assert "Chickpea" in msg and "barley, cotton, fababean, sorghum, wheat" in msg
    assert NO036 in msg


def test_crop_key_and_camel_case_names():
    assert apsoil.crop_key("WheatSoil") == "wheat"
    assert apsoil.crop_key("FabaBeanSoil") == "fababean"
    assert apsoil.crop_key("Soil") == "soil"


def test_default_crop_uses_ll15():
    d = apsoil.default_crop(_no036())
    assert d["LL"] == [0.21, 0.21, 0.22, 0.22, 0.22, 0.22, 0.22]
    assert d["KL"] == [0.06] * 7 and d["XF"] == [1.0] * 7


# ---------------------------------------------------------------------------
# soil arithmetic
# ---------------------------------------------------------------------------
def test_pawc_matches_hand_calculation():
    p = _no036()["physical"]
    wheat = _no036()["crops"]["wheat"]
    # (DUL - LL) x thickness: 34.5 + 36 + 57 + 45 + 24 + 21 + 0
    assert apsoil.pawc_mm(p["Thickness"], wheat["LL"], p["DUL"], wheat["XF"]) == pytest.approx(217.5)


def test_pawc_stops_at_first_zero_xf():
    p = _no036()["physical"]
    faba = _no036()["crops"]["fababean"]
    # layers 6-7 have XF 0: 34.5 + 36 + 42 + 33 + 15
    assert apsoil.pawc_mm(p["Thickness"], faba["LL"], p["DUL"], faba["XF"]) == pytest.approx(160.5)


def test_pawc_is_unknown_when_a_layer_is_blank():
    nan = float("nan")
    assert apsoil.pawc_mm([100, 100], [0.1, nan], [0.3, 0.3]) is None
    assert apsoil.pawc_mm([100, 100], [0.1, nan], [0.3, 0.3], [1, 0]) == pytest.approx(20)


def test_fraction_full_and_initial_water_round_trip():
    th, ll15, dul = [100, 200, 300], [0.1, 0.2, 0.2], [0.3, 0.4, 0.35]
    iv = apsoil.initial_water(ll15, dul, 0.4)
    assert iv == pytest.approx([0.18, 0.28, 0.26])
    assert apsoil.fraction_full(th, ll15, dul, iv) == pytest.approx(0.4)
    assert apsoil.fraction_full(th, ll15, dul, [0.3, 0.4, 0.35]) == 1.0
    assert apsoil.fraction_full(th, ll15, dul, None) is None


def test_fraction_full_maps_water_on_other_layers():
    # Water node on two 300 mm layers, physical on 100/200/300; the profile is at DUL.
    frac = apsoil.fraction_full([100, 200, 300], [0.1] * 3, [0.3] * 3, [0.3, 0.3], [300, 300])
    assert frac == 1.0


def test_map_concentration_depth_weighted():
    assert apsoil.map_concentration([1.0, 3.0], [100, 100], [200]) == [2.0]
    assert apsoil.map_concentration([1.0, 3.0], [100, 100], [50, 50, 200]) == [1.0, 1.0, 3.0]


def test_haversine_one_degree_of_latitude():
    assert apsoil.haversine_km(-27.0, 151.0, -28.0, 151.0) == pytest.approx(111.19, abs=0.05)


# ---------------------------------------------------------------------------
# network layer (no real network)
# ---------------------------------------------------------------------------
def test_search_url_encodes_names():
    url = apsoil.search_url(fullName=NO036, output="FullSoil")
    assert url.startswith("https://apsoil.apsim.info/search?fullName=Soils%2FAustralia")
    assert "Grey%20Vertosol-Mt%20Carmel%20%28Billa%20Billa%20No036%29" in url
    assert url.endswith("&output=FullSoil")


def test_http_get_uses_net_timeout(monkeypatch):
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"<ok/>"

    def fake_urlopen(req, timeout=None):
        seen["timeout"], seen["url"] = timeout, req.full_url
        return _Resp()

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("APSIM_MCP_NET_TIMEOUT", "7")
    assert apsoil.http_get("https://apsoil.apsim.info/search?x=1") == b"<ok/>"
    assert seen["timeout"] == 7.0


def test_find_soils_computes_distance_and_pawc():
    seen: list[str] = []
    rows, url = apsoil.find_soils(LAT, LON, radius_km=30, limit=10,
                                  fetch=_fake_fetch({"ExtendedInfo": "search_extendedinfo.xml"}, seen))
    assert "latitude=-28.14" in url and "radius=30" in url and "output=ExtendedInfo" in url
    assert seen == [url]
    assert [r["name"] for r in rows] == [NO036, NO066]
    near = rows[0]
    assert near["distance_km"] == pytest.approx(4.8, abs=0.1)   # the service reports 0
    assert near["asc_order"] == "Vertosol" and near["layers"] == 7 and near["depth_mm"] == 1800
    assert near["crops"] == ["barley", "cotton", "fababean", "sorghum", "wheat"]
    assert near["pawc_mm"]["wheat"] == 217.5 and near["pawc_mm"]["fababean"] == 160.5


def test_find_soils_honours_limit():
    rows, _ = apsoil.find_soils(LAT, LON, limit=1,
                                fetch=_fake_fetch({"ExtendedInfo": "search_extendedinfo.xml"}))
    assert len(rows) == 1


def test_fetch_soil_nearest_point():
    seen: list[str] = []
    prof = apsoil.fetch_soil(lat=LAT, lon=LON, fetch=_fake_fetch(
        {"Names": "search_names.xml", "FullSoil": "fullsoil_billa_billa_no036.xml"}, seen))
    assert "numToReturn=1" in seen[0] and "output=Names" in seen[0]
    assert "output=FullSoil" in seen[1]
    assert prof["full_name"] == NO036 and prof["distance_km"] == pytest.approx(4.8, abs=0.1)
    assert apsoil.provenance(prof) == f"APSoil: {NO036} ({prof['distance_km']:g} km from requested point)"


def test_fetch_soil_by_full_name_skips_search():
    seen: list[str] = []
    prof = apsoil.fetch_soil(soil_name=NO036, fetch=_fake_fetch(
        {"FullSoil": "fullsoil_billa_billa_no036.xml"}, seen))
    assert len(seen) == 1 and prof["distance_km"] is None
    assert apsoil.provenance(prof) == f"APSoil: {NO036}"


def test_fetch_soil_by_short_name_needs_one_match():
    fetch = _fake_fetch({"Names": "search_names.xml", "FullSoil": "fullsoil_billa_billa_no036.xml"})
    with pytest.raises(ValueError, match="matches 2 APSoil soils"):
        apsoil.fetch_soil(soil_name="Billa Billa", fetch=fetch)
    prof = apsoil.fetch_soil(soil_name="Grey Vertosol-Mt Carmel (Billa Billa No036)", fetch=fetch)
    assert prof["full_name"] == NO036


def test_fetch_soil_nothing_nearby():
    empty = b'<?xml version="1.0"?><ArrayOfString xmlns:xsi="x" />'
    with pytest.raises(ValueError, match="no APSoil soil within 30 km"):
        apsoil.fetch_soil(lat=-20.0, lon=130.0, fetch=lambda url: empty)


# ---------------------------------------------------------------------------
# engine.set_soil_apsoil against fake nodes
# ---------------------------------------------------------------------------
SOIL = ".Simulations.Sim.Field.Soil"


def _fake_model(plants=("Wheat",), crops=("WheatSoil", "ChickpeaSoil"), water_fraction=0.5):
    th, ll15, dul = [150, 150, 300, 300, 300, 300], [0.2] * 6, [0.4] * 6
    nodes = {
        SOIL: SimpleNamespace(Site="old", ASCOrder="", Latitude=0.0),
        f"{SOIL}.Physical": SimpleNamespace(Thickness=th, BD=[1.3] * 6, AirDry=[0.1] * 6,
                                            LL15=ll15, DUL=dul, SAT=[0.45] * 6, KS=[10.0] * 6,
                                            ParticleSizeClay=[40.0] * 6, BDMetadata=None),
        f"{SOIL}.Organic": SimpleNamespace(Thickness=th, Carbon=[1.0] * 6, SoilCNRatio=[12] * 6,
                                           FBiom=[0.04] * 6, FInert=[0.5] * 6, FOM=[100] * 6,
                                           FOMCNRatio=40, CarbonUnits="Total"),
        f"{SOIL}.Chemical": SimpleNamespace(Thickness=th, PH=[7.0] * 6, PHUnits="Water"),
        f"{SOIL}.Water": SimpleNamespace(Thickness=th, InitialValues=apsoil.initial_water(
            ll15, dul, water_fraction)),
        f"{SOIL}.SoilWater": SimpleNamespace(Thickness=th, SWCON=[0.5] * 6, CN2Bare=80.0,
                                             Salb=0.13, SummerDate="1-Dec"),
    }
    for c in crops:
        nodes[f"{SOIL}.Physical.{c}"] = SimpleNamespace(LL=[0.2] * 6, KL=[0.08] * 6, XF=[1.0] * 6)
    paths = {
        "Models.Soils.Soil": [SOIL],
        "Models.PMF.Plant": list(plants),
        "Models.Soils.Physical": [f"{SOIL}.Physical"],
        "Models.Soils.SoilCrop": [f"{SOIL}.Physical.{c}" for c in crops],
        "Models.Soils.Organic": [f"{SOIL}.Organic"],
        "Models.Soils.Chemical": [f"{SOIL}.Chemical"],
        "Models.Soils.Water": [f"{SOIL}.Water"],
        "Models.WaterModel.WaterBalance": [f"{SOIL}.SoilWater"],
        "Models.Soils.LayerStructure": [],
    }
    return nodes, paths


@pytest.fixture
def fake_engine(monkeypatch):
    def install(**kw):
        nodes, paths = _fake_model(**kw)
        monkeypatch.setattr(engine, "list_of_type", lambda m, t, fullpath=False: list(paths.get(t, [])))
        monkeypatch.setattr(engine, "node_at", lambda m, p: nodes[p])
        monkeypatch.setattr(engine, "_to_net", lambda v: list(v) if isinstance(v, (list, tuple)) else v)
        return nodes
    return install


def test_engine_writes_every_node(fake_engine):
    nodes = fake_engine()
    res = engine.set_soil_apsoil(object(), _no036())
    phys = nodes[f"{SOIL}.Physical"]
    assert phys.Thickness == [150, 150, 300, 300, 300, 300, 300]      # 6 -> 7 layers
    assert phys.DUL[0] == 0.44 and phys.KS is None and phys.ParticleSizeClay is None
    assert phys.BDMetadata[0].startswith("Calculated")
    wheat = nodes[f"{SOIL}.Physical.WheatSoil"]
    assert wheat.LL == [0.21, 0.21, 0.23, 0.26, 0.33, 0.34, 0.42] and len(wheat.KL) == 7
    chick = nodes[f"{SOIL}.Physical.ChickpeaSoil"]
    assert chick.LL == phys.LL15 and chick.KL == [0.06] * 7            # APSIM defaults
    org = nodes[f"{SOIL}.Organic"]
    assert org.Carbon[0] == pytest.approx(0.78) and len(org.FOM) == 7
    assert nodes[f"{SOIL}.Chemical"].PH[0] == 7.7
    wb = nodes[f"{SOIL}.SoilWater"]
    assert wb.CN2Bare == 73 and wb.SWCON == [0.3] * 7 and wb.SummerDate == "1-Nov"
    soil = nodes[SOIL]
    assert soil.Site == "Billa Billa" and soil.ASCOrder == "Vertosol"
    assert res["crops"]["WheatSoil"] == "wheat"
    assert res["crops"]["ChickpeaSoil"].startswith("APSIM defaults")


def test_engine_keeps_fraction_full_on_new_layers(fake_engine):
    nodes = fake_engine(water_fraction=0.5)
    res = engine.set_soil_apsoil(object(), _no036())
    w = nodes[f"{SOIL}.Water"]
    phys = nodes[f"{SOIL}.Physical"]
    assert res["fraction_full"] == 0.5
    assert w.Thickness == phys.Thickness and len(w.InitialValues) == 7
    assert w.InitialValues[0] == pytest.approx(0.21 + 0.5 * (0.44 - 0.21))
    assert apsoil.fraction_full(phys.Thickness, phys.LL15, phys.DUL, w.InitialValues) == 0.5


def test_engine_uses_given_fraction_full(fake_engine):
    nodes = fake_engine(water_fraction=0.5)
    res = engine.set_soil_apsoil(object(), _no036(), fraction_full=1.0)
    assert res["fraction_full"] == 1.0
    assert nodes[f"{SOIL}.Water"].InitialValues == nodes[f"{SOIL}.Physical"].DUL


def test_engine_refuses_soil_without_the_model_crop_and_writes_nothing(fake_engine):
    nodes = fake_engine(plants=("Wheat", "Chickpea"))
    before = list(nodes[f"{SOIL}.Physical"].Thickness)
    with pytest.raises(ValueError, match="no crop parameters for Chickpea"):
        engine.set_soil_apsoil(object(), _no036())
    assert nodes[f"{SOIL}.Physical"].Thickness == before
    assert nodes[SOIL].Site == "old"


def test_engine_refuses_soil_shallower_than_the_layer_structure(fake_engine, monkeypatch):
    nodes = fake_engine()
    layers, types = f"{SOIL}.LayerStructure", engine.list_of_type
    nodes[layers] = SimpleNamespace(Thickness=[1000.0, 1000.0])  # the soil stops at 1800 mm
    monkeypatch.setattr(engine, "list_of_type", lambda m, t, fullpath=False: (
        [layers] if t == "Models.Soils.LayerStructure" else types(m, t, fullpath)))
    with pytest.raises(ValueError, match="down to 2000 mm, but this soil stops at 1800 mm"):
        engine.set_soil_apsoil(object(), _no036())
    assert len(nodes[f"{SOIL}.Physical"].Thickness) == 6
    nodes[layers].Thickness = [900.0, 900.0]
    assert engine.set_soil_apsoil(object(), _no036())["soils"] == [SOIL]


def test_engine_refuses_inconsistent_soil_and_writes_nothing(fake_engine):
    nodes = fake_engine()
    prof = _no036()
    prof["crops"]["wheat"]["LL"][0] = 0.6          # above DUL
    with pytest.raises(ValueError, match="fails APSIM's soil checks"):
        engine.set_soil_apsoil(object(), prof)
    assert len(nodes[f"{SOIL}.Physical"].Thickness) == 6


def test_engine_needs_a_soil(monkeypatch):
    monkeypatch.setattr(engine, "list_of_type", lambda m, t, fullpath=False: [])
    with pytest.raises(ValueError, match="no Soil node"):
        engine.set_soil_apsoil(object(), _no036())


def test_set_enum_sets_by_member_name():
    class CarbonUnitsEnum:  # stands in for a .NET enum as pythonnet exposes it
        def __init__(self, name):
            self.name = name

        def __str__(self):
            return f"CarbonUnitsEnum.{self.name}"

    CarbonUnitsEnum.Total = CarbonUnitsEnum("Total")
    CarbonUnitsEnum.WalkleyBlack = CarbonUnitsEnum("WalkleyBlack")
    node = SimpleNamespace(CarbonUnits=CarbonUnitsEnum.WalkleyBlack)
    engine._set_enum(node, "CarbonUnits", "Total")
    assert node.CarbonUnits is CarbonUnitsEnum.Total


# ---------------------------------------------------------------------------
# tools: find_soils / set_soil(source='apsoil')
# ---------------------------------------------------------------------------
@pytest.fixture
def reg(monkeypatch):
    r = SessionRegistry(clock=lambda: 1000.0, id_gen=iter(f"S{i}" for i in range(1, 99)).__next__)
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _session(reg) -> str:
    return reg.open(object(), "Wheat", "scratch_x").id


def test_tool_find_soils_ok(monkeypatch):
    monkeypatch.setattr(apsoil, "http_get", _fake_fetch({"ExtendedInfo": "search_extendedinfo.xml"}))
    out = primitives.find_soils(LAT, LON)
    assert out["ok"] and [s["name"] for s in out["soils"]] == [NO036, NO066]
    assert out["query"].startswith("https://apsoil.apsim.info/search?")


def test_tool_find_soils_empty_suggests_wider_radius(monkeypatch):
    monkeypatch.setattr(apsoil, "http_get", lambda url: b"<ArrayOfSoilInfo />")
    out = primitives.find_soils(-20.0, 130.0, radius_km=10)
    assert out["ok"] and out["soils"] == [] and "larger radius_km" in out["notes"][0]


@pytest.mark.parametrize("args, msg", [
    ((None, 150.0), "needs lat and lon"),
    ((-95.0, 150.0), "out of range"),
])
def test_tool_find_soils_bad_input(args, msg):
    out = primitives.find_soils(*args)
    assert out["ok"] is False and msg in out["error"]


def test_tool_find_soils_network_error(monkeypatch):
    def boom(url):
        raise TimeoutError("timed out")
    monkeypatch.setattr(apsoil, "http_get", boom)
    out = primitives.find_soils(LAT, LON)
    assert out["ok"] is False and "APSoil search failed" in out["error"]


def test_tool_set_soil_apsoil_ok(reg, monkeypatch):
    sid = _session(reg)
    monkeypatch.setattr(apsoil, "http_get", _fake_fetch(
        {"Names": "search_names.xml", "FullSoil": "fullsoil_billa_billa_no036.xml"}))
    seen = {}

    def fake_apply(model, profile, fraction_full=None):
        seen["profile"], seen["fraction"] = profile, fraction_full
        return {"crops": {"WheatSoil": "wheat"}, "fraction_full": 0.5, "notes": ["n1"]}

    monkeypatch.setattr(primitives.engine, "set_soil_apsoil", fake_apply)
    er = primitives.set_soil(sid, lat=LAT, lon=LON, source="apsoil")
    assert er.ok, er.error
    src = er.applied[0]["source"]
    assert src.startswith(f"APSoil: {NO036} (") and src.endswith(" km from requested point)")
    assert er.applied[0]["layers"] == 7 and er.applied[0]["depth_mm"] == 1800
    assert er.applied[0]["crops"] == {"WheatSoil": "wheat"} and er.notes == ["n1"]
    edit = reg.get(sid).edits[-1]
    assert edit["target"] == "soil" and edit["source"] == src and "FullSoil" in edit["query"]


def test_tool_set_soil_apsoil_surfaces_missing_crop(reg, monkeypatch):
    sid = _session(reg)
    monkeypatch.setattr(apsoil, "http_get", _fake_fetch({"FullSoil": "fullsoil_billa_billa_no036.xml"}))

    def refuse(model, profile, fraction_full=None):
        raise ValueError(apsoil.missing_crop_message(profile, ["Chickpea"]))

    monkeypatch.setattr(primitives.engine, "set_soil_apsoil", refuse)
    er = primitives.set_soil(sid, source="apsoil", soil_name=NO036)
    assert er.ok is False and "no crop parameters for Chickpea" in er.error
    assert reg.get(sid).edits == []


def test_tool_set_soil_apsoil_write_failure_warns(reg, monkeypatch):
    sid = _session(reg)
    monkeypatch.setattr(apsoil, "http_get", _fake_fetch({"FullSoil": "fullsoil_billa_billa_no036.xml"}))

    def crash(model, profile, fraction_full=None):
        raise RuntimeError("CLR said no")

    monkeypatch.setattr(primitives.engine, "set_soil_apsoil", crash)
    er = primitives.set_soil(sid, source="apsoil", soil_name=NO036)
    assert er.ok is False and "partly changed" in er.error and "CLR said no" in er.error


@pytest.mark.parametrize("kw, msg", [
    ({"source": "apsoil"}, "needs soil_name"),
    ({"source": "apsoil", "lat": -28.0}, "both lat and lon"),
    ({"source": "apsoil", "soil_name": NO036, "fraction_full": 1.5}, "fraction_full"),
    ({"source": "polaris", "lat": 1.0, "lon": 2.0}, "source must be"),
])
def test_tool_set_soil_apsoil_bad_input(reg, monkeypatch, kw, msg):
    sid = _session(reg)

    def no_network(url):
        raise AssertionError("network touched before input checks")

    monkeypatch.setattr(apsoil, "http_get", no_network)
    er = primitives.set_soil(sid, **kw)
    assert er.ok is False and msg in er.error


def test_tool_set_soil_apsoil_network_error(reg, monkeypatch):
    sid = _session(reg)

    def boom(url):
        raise OSError("connection refused")

    monkeypatch.setattr(apsoil, "http_get", boom)
    er = primitives.set_soil(sid, source="apsoil", lat=LAT, lon=LON)
    assert er.ok is False and "APSoil request failed" in er.error


def test_tool_set_soil_isric_path_unchanged(reg, monkeypatch):
    sid = _session(reg)
    calls = []
    monkeypatch.setattr(primitives.engine, "set_soil_web",
                        lambda m, lat, lon, source="isric": calls.append((lat, lon)))
    er = primitives.set_soil(sid, lat=-27.18, lon=151.26)
    assert er.ok and calls == [(-27.18, 151.26)]


def test_nan_becomes_none_in_json():
    assert apsoil.json_safe({"a": [1.0, math.nan]}) == {"a": [1.0, None]}


# --- real engine (skipped without APSIM) ------------------------------------------
@pytest.mark.engine
@pytest.mark.network
def test_engine_wheat_with_an_apsoil_soil():
    """Wheat on the nearest APSoil soil to Dalby, then a run. Checks the parts the fakes
    can't: FindByPath, list -> double[], enum units through pythonnet, and a layer-count
    change that APSIM accepts."""
    import os

    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to run the real engine")
    if engine.low_disk_volumes(engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB)")
    cwd = os.getcwd()
    sid = None
    try:
        opened = primitives.open_model("Wheat", "example")
        assert opened.ok, opened.error
        sid = opened.session_id
        wx = primitives.set_weather(sid, lat=-27.18, lon=151.26, start=1990, end=2000)
        assert wx.ok, wx.error
        found = primitives.find_soils(-27.18, 151.26, radius_km=50, limit=5)
        assert found["ok"] and found["soils"], found
        soil = None
        for row in found["soils"]:  # the nearest soil with wheat values
            soil = primitives.set_soil(sid, source="apsoil", soil_name=row["name"])
            if soil.ok:
                break
        assert soil is not None and soil.ok, soil.error if soil else found
        run = primitives.run_model(sid).to_dict()
        assert run["ok"], run.get("error")
        assert run["provenance"]["soil_source"].startswith("APSoil: ")
        assert run["tables"] and run["tables"][0]["n_rows"] > 0
    finally:
        if sid:
            primitives.close_model(sid)
        os.chdir(cwd)
