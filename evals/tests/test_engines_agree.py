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
    ("[Weather].Rain", "[Clock].EndOfDayy"), ("[Weather].Rain", "[Nope].Thing")])
def test_misspelt_report_lines_fail_the_run(go, variable, event):
    assert go(lambda t, sid: _probe(t, sid, variable, event)) == "refused"


@pytest.mark.parametrize(("path", "values", "ok"), [
    (f"[{FERT}].Script.Amount", [0, 100], True), (f"[{FERT}].Amount", [0, 100], False),
    ("[Physical].DUL[5]", [0.45, 0.46], True), ("[Nope].Script.Amount", [0, 100], False)])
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
    ("Physical", {"DUL": [0.52, 0.497, 0.488, 0.48, 0.70, 0.457, 0.452]})])
def test_settings_that_fail_the_run(go, node, change):
    async def fn(t: Tools, sid: str) -> dict[str, Any]:
        await t.set(sid, node, **change)
        return await t.call("run_model", session_id=sid)
    assert go(fn)["ok"] is False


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
