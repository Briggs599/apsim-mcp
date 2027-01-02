"""set_initial_conditions over a fake engine (no APSIM).

The fake soil uses the layer data of the APSIM Wheat example (Physical, Water, NO3, NH4
under .Simulations.Simulation.Field.Soil). The fake edit behaves like apsimNGpy's
replace_soils_values_by_path: it replaces values position by position and refuses a longer
array, and the Water node refuses values outside AirDry..SAT, as APSIM does.
"""

from __future__ import annotations

import copy
import itertools

import pytest

from apsim_mcp import engine, initial, primitives
from apsim_mcp.session import SessionRegistry

SOIL = ".Simulations.Simulation.Field.Soil"
THICK = [150.0, 150.0, 300.0, 300.0, 300.0, 300.0, 300.0]
BD = [1.01056473311131, 1.07145631083388, 1.09393858528057, 1.15861335018721,
      1.17301160318016, 1.16287303586874, 1.18749547755906]
AIRDRY = [0.130250054518252, 0.198689390775399, 0.28, 0.28, 0.28, 0.28, 0.28]
LL15 = [0.260500109036505, 0.248361738469248, 0.28, 0.28, 0.28, 0.28, 0.28]
DUL = [0.52100021807301, 0.496723476938497, 0.488437607673005, 0.480296969355493,
       0.471583596524955, 0.457070570557793, 0.452331759845006]
SAT = [0.588654817693846, 0.565676863836273, 0.557192986686577, 0.532787415023694,
       0.527354112007486, 0.531179986464627, 0.521888499034317]


def _wheat_nodes() -> dict[str, dict]:
    return {
        SOIL + ".Physical": {"Thickness": THICK, "BD": BD, "AirDry": AIRDRY, "LL15": LL15,
                             "DUL": DUL, "SAT": SAT},
        SOIL + ".Water": {"Thickness": THICK, "InitialValues": list(DUL),
                          "FilledFromTop": False, "RelativeTo": "LL15"},
        SOIL + ".NO3": {"Thickness": THICK, "InitialValues": [1.0] * 7,
                        "InitialValuesUnits": "ppm"},
        SOIL + ".NH4": {"Thickness": THICK, "InitialValues": [0.1] * 7,
                        "InitialValuesUnits": "ppm"},
        SOIL + ".Urea": {"Thickness": THICK, "InitialValues": [0.0] * 7,
                         "InitialValuesUnits": "kgha"},
    }


class FakeModel:
    def __init__(self, nodes=None, fail_on=None):
        self.nodes = nodes if nodes is not None else _wheat_nodes()
        self.fail_on = fail_on or set()
        self.edits: list[tuple[str, dict]] = []

    def inspect_model(self, model_type, fullpath=True):
        short = model_type.rsplit(".", 1)[-1]
        if short == "Soil":
            return sorted({p.rsplit(".", 1)[0] for p in self.nodes})
        kinds = {"Physical": {"Physical"}, "Water": {"Water"}, "Solute": {"NO3", "NH4", "Urea"}}
        return [p for p in self.nodes if p.rsplit(".", 1)[-1] in kinds.get(short, set())]


def _inspect(model, path):
    node = model.nodes.get(path)
    return copy.deepcopy(node) if node is not None else {}


def _edit(model, path, changes, replace=False):
    if path in model.fail_on:
        raise RuntimeError(f"boom on {path}")
    node = model.nodes[path]
    for k, v in changes.items():
        old = list(node[k])
        if len(v) > len(old):
            raise ValueError("length of new_values are more than the current values")
        if path.endswith(".Water"):
            phys = model.nodes[SOIL + ".Physical"]
            for i, x in enumerate(v):
                if x < phys["AirDry"][i] - 1e-9 or x > phys["SAT"][i] + 1e-9:
                    raise Exception(f"A water initial value of {x} on layer {i + 1} "
                                    "is out of range")
        for i, x in enumerate(v):
            old[i] = x
        node[k] = old
    model.edits.append((path, dict(changes)))


@pytest.fixture
def reg(monkeypatch):
    c = itertools.count(1)
    r = SessionRegistry(clock=lambda: 1000.0, id_gen=lambda: f"S{next(c)}")
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _session(reg, monkeypatch, model=None):
    """Open a session on a fake model. engine.soil_nodes runs for real: it only calls
    model.inspect_model, which FakeModel provides."""
    model = model if model is not None else FakeModel()
    monkeypatch.setattr(primitives.engine, "inspect_params_by_path", _inspect)
    monkeypatch.setattr(primitives.engine, "edit_by_path", _edit)
    sess = reg.open(model, "Wheat", "scratch")
    return sess, model


def _kg(values, thick=THICK, bd=BD):
    return initial.ppm_to_kg_ha(values, thick, bd)


# --- engine helper ------------------------------------------------------------
def test_engine_soil_nodes_groups_wheat_paths():
    out = engine.soil_nodes(FakeModel())
    assert out == [{"soil": SOIL, "physical": SOIL + ".Physical", "water": SOIL + ".Water",
                    "no3": SOIL + ".NO3", "nh4": SOIL + ".NH4"}]


# --- the grower's sentence --------------------------------------------------
def test_sixty_percent_full_and_80kg_nitrate_to_90cm(reg, monkeypatch):
    sess, model = _session(reg, monkeypatch)
    r = primitives.set_initial_conditions(sess.id, water_fraction_full=0.6,
                                          nitrate_kg_ha=80, depth_cm=90)
    assert r.ok, r.error
    soil = r.soils[0]
    assert soil["soil"] == SOIL

    # water: only the top 90 cm changed; 60% of the PAWC in that depth was placed there
    w = model.nodes[SOIL + ".Water"]["InitialValues"]
    cap90 = initial.pawc_mm(THICK, LL15, DUL, depth_mm=900)
    paw90 = sum((w[i] - LL15[i]) * THICK[i] for i in range(4))
    assert paw90 == pytest.approx(0.6 * cap90, abs=0.01)
    assert w[4:] == pytest.approx(DUL[4:])  # below 90 cm: unchanged (was full)
    assert soil["water"]["paw_mm_set_in_depth"] == pytest.approx(0.6 * cap90, abs=0.1)

    # nitrate: 80 kg/ha in 0-90 cm, written in ppm, deeper layers unchanged at 1 ppm
    no3 = model.nodes[SOIL + ".NO3"]["InitialValues"]
    assert sum(_kg(no3)[:4]) == pytest.approx(80.0, abs=0.01)
    assert no3[4:] == pytest.approx([1.0] * 3)
    assert soil["nitrate"]["units_in_model"] == "ppm"
    assert soil["nitrate"]["total_kg_ha"] == pytest.approx(80.0 + sum(_kg([1.0] * 7)[4:]), abs=0.1)

    # ammonium untouched, edits logged with the request
    assert "ammonium" not in soil
    assert model.nodes[SOIL + ".NH4"]["InitialValues"] == [0.1] * 7
    assert {e["target"] for e in sess.edits} == {SOIL + ".Water", SOIL + ".NO3"}
    assert all(e["via"] == "set_initial_conditions" for e in sess.edits)
    assert sess.edits[0]["request"]["water_fraction_full"] == 0.6
    assert any("Clock start date" in n for n in r.notes)
    assert any("top 90 cm" in n for n in r.notes)
    assert any("whole profile now holds" in n for n in r.notes)


def test_whole_profile_water_mm_evenly(reg, monkeypatch):
    sess, model = _session(reg, monkeypatch)
    r = primitives.set_initial_conditions(sess.id, water_mm=100, filled_from="evenly")
    assert r.ok, r.error
    w = model.nodes[SOIL + ".Water"]["InitialValues"]
    cap = initial.pawc_mm(THICK, LL15, DUL)
    frac = 100 / cap
    assert w == pytest.approx([lo + frac * (d - lo) for lo, d in zip(LL15, DUL, strict=False)], abs=1e-6)
    assert r.soils[0]["water"]["total_paw_mm"] == pytest.approx(100.0, abs=0.1)
    assert r.soils[0]["water"]["filled_from"] == "evenly"


def test_the_reported_capacity_is_accepted_as_water_mm(reg, monkeypatch):
    """PAWC is reported to 0.1 mm. To 60 cm that rounds up here, and it must still fit."""
    sess, _ = _session(reg, monkeypatch)
    full = primitives.set_initial_conditions(sess.id, water_fraction_full=1, depth_cm=60)
    cap = full.soils[0]["water"]["pawc_mm_in_depth"]
    assert cap > initial.pawc_mm(THICK, LL15, DUL, depth_mm=600)
    r = primitives.set_initial_conditions(sess.id, water_mm=cap, depth_cm=60)
    assert r.ok, r.error
    r = primitives.set_initial_conditions(sess.id, water_mm=cap + 0.1, depth_cm=60)
    assert r.ok is False and "more than this soil can hold" in r.error


def test_ammonium_in_kgha_node(reg, monkeypatch):
    nodes = _wheat_nodes()
    nodes[SOIL + ".NH4"]["InitialValuesUnits"] = 1  # saved enum value for kg/ha
    sess, model = _session(reg, monkeypatch, FakeModel(nodes))
    r = primitives.set_initial_conditions(sess.id, ammonium_kg_ha=21)
    assert r.ok, r.error
    nh4 = model.nodes[SOIL + ".NH4"]["InitialValues"]
    assert sum(nh4) == pytest.approx(21.0)
    assert nh4[0] == pytest.approx(21.0 * 150 / 1800)
    assert r.soils[0]["ammonium"]["units_in_model"] == "kg/ha"


# --- validation fails closed and writes nothing -----------------------------
@pytest.mark.parametrize("kw,msg", [
    ({"water_fraction_full": 1.2}, "between 0 and 1"),
    ({"water_mm": 5000}, "more than this soil can hold"),
    ({"nitrate_kg_ha": -3}, "0 or more"),
    ({"nitrate_kg_ha": 10, "depth_cm": 500}, "deeper than the soil profile"),
    ({}, "at least one"),
])
def test_bad_values_change_nothing(reg, monkeypatch, kw, msg):
    sess, model = _session(reg, monkeypatch)
    before = copy.deepcopy(model.nodes)
    r = primitives.set_initial_conditions(sess.id, **kw)
    assert r.ok is False and msg in r.error
    assert model.nodes == before and model.edits == [] and sess.edits == []


def test_missing_solute_node_is_named(reg, monkeypatch):
    nodes = _wheat_nodes()
    del nodes[SOIL + ".NH4"]
    sess, model = _session(reg, monkeypatch, FakeModel(nodes))
    r = primitives.set_initial_conditions(sess.id, water_fraction_full=0.5, ammonium_kg_ha=5)
    assert r.ok is False and "no NH4 solute node" in r.error
    assert model.edits == []


def test_unknown_units_fail_closed(reg, monkeypatch):
    nodes = _wheat_nodes()
    nodes[SOIL + ".NO3"]["InitialValuesUnits"] = "mg"
    sess, model = _session(reg, monkeypatch, FakeModel(nodes))
    r = primitives.set_initial_conditions(sess.id, nitrate_kg_ha=50)
    assert r.ok is False and "InitialValuesUnits" in r.error


def test_no_soil(reg, monkeypatch):
    sess, _ = _session(reg, monkeypatch, FakeModel({}))
    r = primitives.set_initial_conditions(sess.id, nitrate_kg_ha=50)
    assert r.ok is False and "no Soil node" in r.error


def test_unknown_session(reg, monkeypatch):
    r = primitives.set_initial_conditions("nope", nitrate_kg_ha=50)
    assert r.ok is False and "Unknown or expired session" in r.error


def test_engine_rejection_rolls_back_earlier_writes(reg, monkeypatch):
    model = FakeModel(fail_on={SOIL + ".NO3"})
    sess, model = _session(reg, monkeypatch, model)
    before = copy.deepcopy(model.nodes)
    r = primitives.set_initial_conditions(sess.id, water_fraction_full=0.3, nitrate_kg_ha=40)
    assert r.ok is False and "NO3" in r.error
    assert model.nodes[SOIL + ".Water"]["InitialValues"] == pytest.approx(
        before[SOIL + ".Water"]["InitialValues"])
    assert sess.edits == []
    assert "undone" in r.notes[0]


def test_two_soils_both_set(reg, monkeypatch):
    nodes = _wheat_nodes()
    other = ".Simulations.Other.Field.Soil"
    for k, v in list(nodes.items()):
        nodes[k.replace(SOIL, other)] = copy.deepcopy(v)
    sess, model = _session(reg, monkeypatch, FakeModel(nodes))
    r = primitives.set_initial_conditions(sess.id, nitrate_kg_ha=60)
    assert r.ok, r.error
    assert len(r.soils) == 2
    assert any("all 2 soils" in n for n in r.notes)
    for s in (SOIL, other):
        assert sum(_kg(model.nodes[s + ".NO3"]["InitialValues"])) == pytest.approx(60.0, abs=0.01)


# --- engine-gated: the real Wheat example ------------------------------------
@pytest.mark.engine
def test_engine_initial_conditions_wheat():
    """On the real engine: the Wheat example's nodes are found, the units enum parses,
    APSIM accepts the arrays, they read back as written, and the model still runs."""
    import os

    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    if engine.low_disk_volumes(engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB) - free space or lower it")
    cwd = os.getcwd()
    sid = None
    try:
        opened = primitives.open_model("Wheat", "example")
        assert opened.ok, opened.error
        sid = opened.session_id
        r = primitives.set_initial_conditions(sid, water_fraction_full=0.6,
                                              nitrate_kg_ha=80, depth_cm=90)
        assert r.ok, r.error
        soil = r.soils[0]
        assert soil["nitrate"]["units_in_model"] in ("ppm", "kg/ha")
        for entry in r.applied:
            back = primitives.inspect(sid, path=entry["target"])
            assert back.ok, back.error
            assert list(back.parameters["InitialValues"]) == pytest.approx(entry["to"], abs=1e-3)
        run = primitives.run_model(sid)
        assert run.ok, run.error
    finally:
        if sid:
            primitives.close_model(sid)
        os.chdir(cwd)
