"""The stand-in must accept and refuse what real APSIM does.

Every case runs on the stand-in, and on real APSIM too when APSIM_BIN_PATH is set, as it is in CI.
Yields differ between the two. Whether a call works, and which columns it gives, must not."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from apsim_evals.cases.common import FERT, SOW, rate
from apsim_evals.client import Tools, connect

ENGINES = ["standin", pytest.param("apsim", marks=pytest.mark.apsim)]


@pytest.fixture(params=ENGINES)
def go(request, tmp_path):
    """Run an async function on a fresh server with Wheat open for 1990-1991."""
    if request.param == "apsim" and not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to compare with real APSIM")

    def run(fn: Any) -> Any:
        async def main() -> Any:
            async with connect(request.param, Path(tmp_path)) as t:
                return await fn(t, await t.open("Wheat", (1990, 1991)))
        return asyncio.run(main())
    return run


async def _probe(t: Tools, sid: str, variable: str, event: str) -> str | dict[str, Any]:
    await t.must("add_output", session_id=sid, variables=[f"{variable} as Probe"], events=[event])
    run = await t.call("run_model", session_id=sid)
    if not run["ok"]:
        return "refused"
    rows = await t.rows(sid)
    names = [k for k in rows[0] if k.startswith("Probe")] if rows else []
    return {"rows": len(rows), "columns": names,
            "empty": all(r[k] is None for r in rows for k in names)}


@pytest.mark.parametrize(("variable", "event", "rows", "columns"), [
    ("[Weather].Rain", "[Clock].EndOfDay", 730, 1),
    ("[Weather].Rain * 2", "[Clock].EndOfDay", 730, 1),
    ("[SoilWater].Runoff", "[Clock].EndOfDay", 730, 1),
    ("[Soil].SoilWater.SWmm", "[Clock].EndOfDay", 730, 7),
    ("[Soil].SoilWater.PAWmm", "[Clock].EndOfMonth", 24, 7),
    ("[Soil].SoilWater.ESW", "[Clock].EndOfMonth", 24, 7),
    ("sum([Soil].SoilWater.PAWmm)", "[Clock].EndOfMonth", 24, 1),
    ("[Physical].DUL", "[Clock].EndOfYear", 2, 7),
    ("sum of [Weather].Rain from 1-Apr to 31-Oct", "31-Oct", 2, 1),
    ("sum of [Weather].Rain from [Clock].StartOfYear to [Clock].Today", "[Clock].EndOfYear", 2, 1),
    ("mean of [Weather].Radn from [Clock].StartOfYear to [Clock].EndOfYear", "[Clock].EndOfYear",
     2, 1),
    ("[Wheat].Grain.Protein", "[Clock].EndOfDay", 730, 1),
])
def test_report_lines_that_work(go, variable, event, rows, columns):
    got = go(lambda t, sid: _probe(t, sid, variable, event))
    assert got != "refused"
    assert (got["rows"], len(got["columns"]), got["empty"]) == (rows, columns, False), got


@pytest.mark.parametrize("event", ["[Wheat].Sowing", "[Wheat].Harvesting"])
def test_crop_events_work(go, event):
    got = go(lambda t, sid: _probe(
        t, sid, "sum of [Weather].Rain from [Wheat].Sowing to [Wheat].Harvesting", event))
    assert got != "refused" and 1 <= got["rows"] <= 2


@pytest.mark.parametrize(("variable", "event"), [
    ("[Wheat].Grain.Protien", "[Clock].EndOfDay"), ("[Weathr].Rain", "[Clock].EndOfDay"),
    ("[Weather].Rain", "[Clock].EndOfDayy"), ("[Weather].Rain", "[Nope].Thing"),
    ("[Weather].Rain", "[Clock].Today")])
def test_misspelt_report_lines_fail_the_run(go, variable, event):
    assert go(lambda t, sid: _probe(t, sid, variable, event)) == "refused"


@pytest.mark.parametrize(("path", "values", "ok"), [
    (f"[{FERT}].Script.Amount", [0, 100], True), (f"[{FERT}].Amount", [0, 100], False),
    (f"[{SOW}].Script.RainDays", [3, 7], True), (f"[{SOW}].Script.RainDays", [3.0, 7.0], False),
    ("[Physical].DUL[5]", [0.45, 0.46], True), ("[Nope].Script.Amount", [0, 100], False),
    ("[Soil].Physical.DUL[5]", [0.45, 0.46], True),
    (f"[Field].{FERT}.Script.Amount", [0, 100], False)])
def test_factor_paths(go, path, values, ok):
    res = go(lambda t, sid: t.call("run_model", session_id=sid, factors=[
        {"name": "F", "path": path, "values": values}]))
    assert res["ok"] is ok, res.get("error")


@pytest.mark.parametrize("date", ["1 May", "1/May", "1-May", "1-may"])
def test_sowing_dates(go, date):
    async def fn(t: Tools, sid: str) -> dict[str, Any]:
        await t.set(sid, SOW, StartDate=date)
        return await t.call("run_model", session_id=sid)
    assert go(fn)["ok"]


@pytest.mark.parametrize(("node", "change"), [
    (SOW, {"CultivarName": "Hartogg"}), ("Clock", {"End": "2003-12-31"}),
    ("Physical", {"DUL": [0.52, 0.497, 0.488, 0.48, 0.70, 0.457, 0.452]}),
    ("Physical", {"DUL": [0.34] * 7}),                      # below the wheat's own lower limit
    ("Physical", {"LL15": [0.26, 0.248] + [0.2] * 5}),      # below air dry
    ("Physical", {"SAT": [0.9] * 7}), ("Physical", {"BD": [1.6] * 7}),  # more pores than fit
    ("Water", {"InitialValues": [0.9] * 7}), ("Water", {"InitialValues": [0.01] * 7}),
    ("WheatSoil", {"LL": [0.6] * 7}), ("WheatSoil", {"LL": [0.01] * 7}),
    ("WheatSoil", {"KL": [5.0] * 7}), ("WheatSoil", {"XF": [5.0] * 7}),
    ("WheatSoil", {"XF": [0.0] * 7})])
def test_settings_that_are_refused(go, node, change):
    """By the edit, or else by the run."""
    async def fn(t: Tools, sid: str) -> dict[str, Any]:
        edit = await t.call("edit", session_id=sid, node_path=await t.node(sid, node), changes=change)
        return await t.call("run_model", session_id=sid) if edit["ok"] else edit
    assert go(fn)["ok"] is False


def test_rain_cannot_be_edited(go):
    async def fn(t: Tools, sid: str) -> dict[str, Any]:
        return await t.call("edit", session_id=sid, node_path=await t.node(sid, "Weather"),
                            changes={"Rain": 5})
    assert go(fn)["ok"] is False


def test_grain_can_be_named_without_its_crop(go):
    async def fn(t: Tools, sid: str) -> list[dict[str, Any]]:
        await t.must("add_output", session_id=sid,
                     variables=["[Grain].Protein as Short", "[Wheat].Grain.Protein as Long"])
        await t.run(sid)
        return await t.rows(sid)
    rows = go(fn)
    assert rows and all(r["Short"] == r["Long"] > 0 for r in rows), rows


def test_a_sum_starts_with_the_run_until_its_first_event(go):
    async def fn(t: Tools, sid: str) -> list[dict[str, Any]]:
        await t.must("add_output", session_id=sid, events=["[Wheat].Sowing"], variables=[
            "sum of [Weather].Rain from [Wheat].Harvesting to [Clock].Today as Fallow"])
        await t.run(sid)
        return await t.rows(sid)
    assert go(fn)[0]["Fallow"] > 0


def test_one_factor_at_a_time(go):
    async def fn(t: Tools, sid: str) -> int:
        await t.must("run_model", session_id=sid, permutation=False, factors=[
            rate(0, 80, 160),
            {"name": "P", "path": f"[{SOW}].Script.Population", "values": [60, 90]}])
        return len({(r.get("N"), r.get("P")) for r in await t.rows(sid)})
    assert go(fn) == 5


def test_the_same_nodes(go):
    """The stand-in may lack a few nodes, but must not invent any."""
    async def fn(t: Tools, sid: str) -> list[str]:
        return (await t.must("inspect", session_id=sid))["node_paths"]
    have = {p.rsplit(".", 1)[-1] for p in go(fn)}
    assert {"Clock", "Weather", "Physical", "WheatSoil", "Organic", "Chemical", "Water", "NO3",
            "NH4", "Urea", "SoilWater", "SurfaceOrganicMatter", "Report", SOW, FERT} <= have


# (crop, years, report table, rows or None where they depend on the rain, a column, whether [Clock] can
# be read before it is set)
CROPS = [("Sorghum", (1981, 1983), "HarvestReport", None, "Sorghum.Grain.Wt", False),
         ("Canola", (1992, 1993), "Report", 731, "Canola.Grain.Wt", True),
         ("Soybean", (1981, 1983), "Report", None, "Yield", True),
         ("Mungbean", (1981, 1983), "Report", 2, "Yield", True),
         ("Maize", (1981, 1983), "Report", None, "Yield", True),
         ("Barley", (1981, 1983), "Report", 3, "Yield", True)]


@pytest.fixture(params=ENGINES)
def crop(request, tmp_path):
    """Run an async function on a fresh server with nothing open."""
    if request.param == "apsim" and not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to compare with real APSIM")

    def run(fn: Any) -> Any:
        async def main() -> Any:
            async with connect(request.param, Path(tmp_path)) as t:
                return await fn(t)
        return asyncio.run(main())
    return run


@pytest.mark.parametrize(("name", "years", "table", "rows", "column", "clock"), CROPS,
                         ids=[c[0] for c in CROPS])
def test_other_crops_report_the_same_way(crop, name, years, table, rows, column, clock):
    async def fn(t: Tools) -> tuple[Any, ...]:
        sid = await t.open(name)
        path = await t.node(sid, "Clock")
        first = (await t.call("inspect", session_id=sid, path=path))["ok"]
        await t.years(sid, *years)
        await t.run(sid)
        got = await t.rows(sid, table=table)
        return first, len(got), column in got[0]
    first, count, found = crop(fn)
    assert (first, found) == (clock, True) and count == (rows or count)


def test_sorghum_has_no_table_called_report(crop):
    async def fn(t: Tools) -> dict[str, Any]:
        sid = await t.open("Sorghum", (1981, 1983))
        await t.run(sid)
        return await t.call("read_output", session_id=sid)
    got = crop(fn)
    assert not got["ok"] and "HarvestReport" in got["error"]


def test_canola_has_no_weather_before_1991(crop):
    async def fn(t: Tools) -> dict[str, Any]:
        return await t.call("run_model", session_id=await t.open("Canola", (1980, 1985)))
    assert not crop(fn)["ok"]


def test_soybean_does_not_respond_to_nitrogen(crop):
    async def fn(t: Tools) -> list[float]:
        sid = await t.open("Soybean", (1981, 1985))
        await t.run(sid, [rate(0, 120)])
        rows = await t.rows(sid)
        return [sum(float(r["Yield"]) for r in rows if float(r["N"]) == n) for n in (0, 120)]
    none, lots = crop(fn)
    assert none == pytest.approx(lots, rel=0.01)


def test_the_other_crops_have_the_same_nodes(crop):
    """Every node of the stand-in's examples must exist in APSIM's."""
    want = {"Sorghum": {"HRS", "SowingRule", "Harvesting rule", "HarvestReport", "Irrigation", FERT,
                        "Automatic irrigation based on water deficit", "SorghumSoil"},
            "Canola": {"Canola Example", "Zone", "Harvesting", SOW, FERT, "CanolaSoil"},
            "Soybean": {SOW, FERT, "SoybeanSoil"}, "Mungbean": {"Sow on a fixed date", "MungbeanSoil"}}

    async def fn(t: Tools) -> dict[str, set[str]]:
        out = {}
        for name in want:
            tree = await t.must("inspect", session_id=await t.open(name))
            out[name] = {p.rsplit(".", 1)[-1] for p in tree["node_paths"]}
        return out
    have = crop(fn)
    assert {k: v - have[k] for k, v in want.items()} == {k: set() for k in want}
    assert FERT not in have["Mungbean"]


def test_maize_reports_the_day_it_was_sown(crop):
    async def fn(t: Tools) -> list[str]:
        sid = await t.open("Maize", (1981, 1984))
        await t.must("add_output", session_id=sid, variables=["[Maize].SowingDate as Sown"],
                     events=["[Maize].Harvesting"])
        await t.run(sid)
        return [str(r["Sown"])[:4] for r in await t.rows(sid) if r["Sown"]]
    assert set(crop(fn)) <= {"1980", "1981", "1982", "1983", "1984"} and crop(fn)


@pytest.mark.parametrize(("name", "table", "variable"), [
    ("Sorghum", "HarvestReport", "[HRS].SoilWater.ESW"),
    ("Sorghum", "HarvestReport", "[Paddock].HRS.SoilWater.ESW"),
    ("Canola", "Report", "[Zone].Soil.SoilWater.ESW")])
def test_the_soil_can_be_named_as_the_model_names_it(crop, name, table, variable):
    async def fn(t: Tools) -> dict[str, Any]:
        sid = await t.open(name, (1992, 1993))
        await t.must("add_output", session_id=sid, report_name=table, variables=[f"{variable} as ESW"],
                     events=["[Clock].EndOfYear"])
        await t.run(sid)
        return (await t.rows(sid, table=table))[0]
    assert crop(fn)["ESW(1)"] is not None


def test_no_rain_days_is_read_as_one(crop):
    async def fn(t: Tools) -> list[list[str]]:
        sid, out = await t.open("Wheat", (1981, 1990)), []
        for days in (0, 1):
            await t.set(sid, SOW, RainDays=days, MinRain=10)
            await t.run(sid)
            out.append([r["Clock.Today"] for r in await t.rows(sid)])
        return out
    none, one = crop(fn)
    assert none == one != []


def test_a_node_with_a_space_in_its_name_fails_in_a_sum(go):
    """APSIM drops the spaces from a report line it has to work out, then can't find the node."""
    assert go(lambda t, sid: _probe(t, sid, f"[{FERT}].Script.Amount * 2", "[Clock].EndOfYear")) == "refused"
