"""Pure tests for initial.py: turning a grower's totals into APSIM per-layer arrays.

A small made-up soil keeps the arithmetic checkable by hand:

    thickness  100, 200, 300 mm
    LL15       0.10, 0.20, 0.20
    DUL        0.30, 0.40, 0.30   -> PAWC 20 + 40 + 30 = 90 mm
    BD         1.0, 1.2, 1.5 g/cc
"""

from __future__ import annotations

import pytest

from apsim_mcp import initial

T = [100.0, 200.0, 300.0]
LL = [0.10, 0.20, 0.20]
DUL = [0.30, 0.40, 0.30]
BD = [1.0, 1.2, 1.5]


def approx(xs, rel=1e-9, abs_=1e-9):
    return pytest.approx(xs, rel=rel, abs=abs_)


# --- helpers ----------------------------------------------------------------
def test_layer_bounds_and_labels():
    assert initial.layer_bounds(T) == [(0, 100), (100, 300), (300, 600)]
    assert initial.depth_label(0, 150) == "0-15 cm"
    assert initial.depth_label(150, 300) == "15-30 cm"
    assert initial.depth_label(0, 25) == "0-2.5 cm"


def test_fraction_in_depth():
    assert initial.fraction_in_depth(T, None) == [1.0, 1.0, 1.0]
    assert initial.fraction_in_depth(T, 150) == approx([1.0, 0.25, 0.0])
    assert initial.fraction_in_depth(T, 300) == approx([1.0, 1.0, 0.0])


def test_map_concentration_identity_and_remap():
    assert initial.map_concentration([1, 2, 3], T, T) == [1, 2, 3]
    out = initial.map_concentration([1.0, 2.0], [100, 100], [50, 150, 100])
    assert out == approx([1.0, (50 * 1 + 100 * 2) / 150, 2.0])
    # below the source profile the last value is used
    assert initial.map_concentration([1.0, 2.0], [100, 100], [100, 100, 100]) == approx([1, 2, 2])


def test_ppm_kgha_round_trip_matches_apsim_formula():
    # kg/ha = ppm * BD * thickness_mm / 100 (APSIM SoilUtilities.ppm2kgha)
    kg = initial.ppm_to_kg_ha([10, 10, 10], T, BD)
    assert kg == approx([10.0, 24.0, 45.0])
    assert initial.kg_ha_to_ppm(kg, T, BD) == approx([10, 10, 10])


@pytest.mark.parametrize("raw,want", [
    ("ppm", "ppm"), ("kgha", "kgha"), ("kg/ha", "kgha"), (0, "ppm"), (1, "kgha"),
    ("UnitsEnum.ppm", "ppm"), ("1", "kgha"),
])
def test_parse_units(raw, want):
    assert initial.parse_units(raw) == want


def test_parse_units_rejects_unknown():
    with pytest.raises(ValueError):
        initial.parse_units("mg")
    with pytest.raises(ValueError):
        initial.parse_units(True)


def test_as_floats_errors_name_the_property():
    assert initial.as_floats((1, 2), "X") == [1.0, 2.0]
    for bad in (None, [], "abc", [1, "x"], [float("nan")]):
        with pytest.raises(ValueError, match="X"):
            initial.as_floats(bad, "X")


# --- water ------------------------------------------------------------------
def test_pawc_mm():
    assert initial.pawc_mm(T, LL, DUL) == pytest.approx(90.0)
    assert initial.pawc_mm(T, LL, DUL, depth_mm=150) == pytest.approx(30.0)


def test_water_fraction_evenly():
    r = initial.water_layers(T, LL, DUL, fraction_full=0.5, filled_from="evenly")
    assert r["values"] == approx([0.2, 0.3, 0.25])
    assert r["paw_mm_target"] == pytest.approx(45.0)


def test_water_fraction_from_top():
    r = initial.water_layers(T, LL, DUL, fraction_full=0.5, filled_from="top")
    # 45 mm: layer 1 to DUL (20 mm), 25 mm into layer 2, layer 3 stays at LL15
    assert r["values"] == approx([0.3, 0.2 + 25 / 200, 0.2])


def test_water_full_and_empty():
    full = initial.water_layers(T, LL, DUL, fraction_full=1.0)
    assert full["values"] == approx(DUL)
    empty = initial.water_layers(T, LL, DUL, fraction_full=0.0, filled_from="evenly")
    assert empty["values"] == approx(LL)


def test_water_mm_matches_fraction():
    by_mm = initial.water_layers(T, LL, DUL, paw_mm=45.0, filled_from="evenly")
    by_frac = initial.water_layers(T, LL, DUL, fraction_full=0.5, filled_from="evenly")
    assert by_mm["values"] == approx(by_frac["values"])


def test_water_mm_above_capacity_is_rejected():
    initial.water_layers(T, LL, DUL, paw_mm=90.0)  # exactly full is fine
    with pytest.raises(ValueError, match="PAWC 90.0 mm"):
        initial.water_layers(T, LL, DUL, paw_mm=91.0)
    with pytest.raises(ValueError, match="top 15 cm"):
        initial.water_layers(T, LL, DUL, paw_mm=31.0, depth_mm=150)


def test_water_depth_limits_change_and_mixes_straddling_layer():
    old = [0.25, 0.25, 0.25]
    r = initial.water_layers(T, LL, DUL, old, fraction_full=1.0, depth_mm=150,
                             filled_from="top")
    # layer 1 full; layer 2 is 1/4 inside -> 0.25*DUL + 0.75*old; layer 3 untouched
    assert r["values"] == approx([0.3, 0.25 * 0.4 + 0.75 * 0.25, 0.25])
    assert r["pawc_mm_in_depth"] == pytest.approx(30.0)


def test_water_below_depth_defaults_to_ll15_without_current():
    r = initial.water_layers(T, LL, DUL, None, fraction_full=1.0, depth_mm=300)
    assert r["values"] == approx([0.3, 0.4, 0.2])


def test_water_bad_args():
    with pytest.raises(ValueError):
        initial.water_layers(T, LL, DUL, fraction_full=0.5, paw_mm=10)
    with pytest.raises(ValueError):
        initial.water_layers(T, LL, DUL, fraction_full=1.5)
    with pytest.raises(ValueError):
        initial.water_layers(T, LL, DUL, paw_mm=-1)
    with pytest.raises(ValueError):
        initial.water_layers(T, LL, DUL, fraction_full=0.5, filled_from="bottom")
    with pytest.raises(ValueError):
        initial.water_layers(T, LL[:2], DUL, fraction_full=0.5)


def test_water_report_totals():
    rep = initial.water_report(T, LL, DUL, [0.2, 0.3, 0.25], old=LL)
    assert rep["total_paw_mm"] == 45.0
    assert rep["profile_pawc_mm"] == 90.0
    assert rep["fraction_full"] == 0.5
    assert rep["layers"][0] == {"depth": "0-10 cm", "thickness_mm": 100.0,
                                "sw_mm_per_mm": 0.2, "paw_mm": 10.0, "pawc_mm": 20.0,
                                "was_sw_mm_per_mm": 0.1}


# --- nitrogen ---------------------------------------------------------------
def test_nitrogen_whole_profile_kgha_units():
    r = initial.nitrogen_layers(60.0, T, BD, "kgha")
    assert r["values"] == approx([10.0, 20.0, 30.0])
    assert sum(r["kg_ha"]) == pytest.approx(60.0)


def test_nitrogen_whole_profile_ppm_units():
    r = initial.nitrogen_layers(60.0, T, BD, "ppm")
    assert r["values"] == approx([10.0, 20 * 100 / (1.2 * 200), 30 * 100 / (1.5 * 300)])
    assert sum(initial.ppm_to_kg_ha(r["values"], T, BD)) == pytest.approx(60.0)


def test_nitrogen_depth_keeps_deeper_layers():
    old_ppm = [1.0, 1.0, 1.0]
    r = initial.nitrogen_layers(30.0, T, BD, "ppm", old_ppm, depth_mm=150)
    # 30 kg over 150 mm: 20 kg in layer 1, 10 kg in the top quarter of layer 2,
    # plus the old N in the lower three quarters (0.75 * 2.4 kg); layer 3 unchanged.
    assert r["kg_ha"] == approx([20.0, 10.0 + 0.75 * 2.4, 4.5])
    assert r["values"] == approx([20.0, 11.8 * 100 / 240, 1.0])


def test_nitrogen_zero_and_negative():
    assert initial.nitrogen_layers(0.0, T, BD, "ppm")["values"] == approx([0, 0, 0])
    with pytest.raises(ValueError):
        initial.nitrogen_layers(-1.0, T, BD, "ppm")
    with pytest.raises(ValueError):
        initial.nitrogen_layers(10.0, T, [1.0, 0.0, 1.0], "ppm")
    with pytest.raises(ValueError):
        initial.nitrogen_layers(10.0, T, BD, "mg")


def test_nitrogen_report_shows_both_units():
    rep = initial.nitrogen_report(T, BD, "ppm", [10.0, 10.0, 10.0], old=[1.0, 1.0, 1.0])
    assert rep["total_kg_ha"] == 79.0
    assert rep["units_in_model"] == "ppm"
    assert rep["layers"][1] == {"depth": "10-30 cm", "thickness_mm": 200.0,
                                "kg_ha": 24.0, "ppm": 10.0, "was_kg_ha": 2.4}


# --- request validation -----------------------------------------------------
def test_validate_request_ok():
    r = initial.validate_request(water_fraction_full=0.6, nitrate_kg_ha=80, depth_cm=90)
    assert r["water_fraction_full"] == 0.6
    assert r["nitrate_kg_ha"] == 80.0
    assert r["depth_mm"] == 900.0
    assert r["filled_from"] == "top"


@pytest.mark.parametrize("kw,msg", [
    ({}, "at least one"),
    ({"water_fraction_full": 0.5, "water_mm": 50}, "not both"),
    ({"water_fraction_full": 60}, "percentage"),
    ({"water_fraction_full": -0.1}, "between 0 and 1"),
    ({"water_mm": -5}, "0 or more"),
    ({"nitrate_kg_ha": -1}, "0 or more"),
    ({"ammonium_kg_ha": "lots"}, "number"),
    ({"nitrate_kg_ha": float("nan")}, "finite"),
    ({"nitrate_kg_ha": True}, "number"),
    ({"nitrate_kg_ha": 10, "depth_cm": 0}, "more than 0"),
    ({"water_mm": 10, "filled_from": "bottom"}, "filled_from"),
])
def test_validate_request_errors(kw, msg):
    with pytest.raises(ValueError, match=msg):
        initial.validate_request(**kw)


def test_check_depth():
    initial.check_depth(T, 600)
    initial.check_depth(T, None)
    with pytest.raises(ValueError, match="deeper than the soil profile"):
        initial.check_depth(T, 700)


# --- grouping node paths ----------------------------------------------------
def test_group_soil_nodes_wheat_layout():
    base = ".Simulations.Simulation.Field.Soil"
    out = initial.group_soil_nodes(
        [base], [base + ".Physical"], [base + ".Water"],
        [base + ".NO3", base + ".NH4", base + ".Urea"])
    assert out == [{"soil": base, "physical": base + ".Physical", "water": base + ".Water",
                    "no3": base + ".NO3", "nh4": base + ".NH4"}]


def test_group_soil_nodes_two_soils_and_missing_nodes():
    a, b = ".Simulations.A.Field.Soil", ".Simulations.B.Field.Soil"
    out = initial.group_soil_nodes([a, b], [a + ".Physical", b + ".Physical"],
                                   [b + ".Water"], [a + ".no3"])
    assert out[0]["water"] is None and out[0]["no3"] == a + ".no3"
    assert out[1]["water"] == b + ".Water" and out[1]["no3"] is None
