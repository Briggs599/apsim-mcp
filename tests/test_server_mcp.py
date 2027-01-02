"""MCP-level tests: drive the real server through fastmcp's in-memory Client.

No subprocess and no APSIM engine: engine functions are monkeypatched the same way
test_primitives does it.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

pytest.importorskip("fastmcp")

from fastmcp import Client  # noqa: E402
from fastmcp.exceptions import MCPError  # noqa: E402

from apsim_mcp import __version__, engine, primitives  # noqa: E402
from apsim_mcp.server import build_server  # noqa: E402
from apsim_mcp.session import SessionRegistry  # noqa: E402
from test_primitives import FAKE_EM, _FakeFrame, _wire  # noqa: E402


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture
def reg(monkeypatch):
    r = SessionRegistry()
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


async def _tools() -> dict[str, Any]:
    async with Client(build_server()) as c:
        return {t.name: t for t in await c.list_tools()}


async def _call(name: str, args: dict[str, Any], **client_kw: Any) -> Any:
    async with Client(build_server(), **client_kw) as c:
        return await c.call_tool(name, args, raise_on_error=False)


async def _open_and(name: str, args: dict[str, Any], **client_kw: Any) -> tuple[str, Any]:
    """open_model('Maize'), then call ``name`` with the new session_id."""
    async with Client(build_server(), **client_kw) as c:
        opened = await c.call_tool("open_model", {"source": "Maize"})
        sid = opened.structured_content["session_id"]
        return sid, await c.call_tool(name, {"session_id": sid, **args}, raise_on_error=False)


# --- server metadata -------------------------------------------------------------------
def test_server_info_version_and_instructions():
    async def go():
        async with Client(build_server()) as c:
            return c.server_info, c.instructions

    info, instructions = run(go())
    assert info.name == "apsim-mcp" and info.version == __version__
    assert "open_model" in instructions and "read_output" in instructions


def test_legacy_handshake_still_works():
    async def go():
        async with Client(build_server(), mode="legacy") as c:
            return c.protocol_version, len(await c.list_tools())

    version, n = run(go())
    assert version == "2025-11-25" and n == len(EXPECTED_HINTS)


# --- titles and annotations ------------------------------------------------------------
# (read_only, destructive, idempotent, open_world); None = not set (read-only tools).
EXPECTED_HINTS = {
    "list_models": (True, None, None, False),
    "open_model": (False, False, False, False),
    "inspect": (True, None, None, False),
    "edit": (False, False, False, False),
    "add_output": (False, False, False, False),
    "run_model": (False, False, True, False),
    "read_output": (True, None, None, False),
    "export_output": (False, False, False, False),
    "plot_output": (False, False, False, False),
    "list_runs": (True, None, None, False),
    "compare_runs": (True, None, None, False),
    "n_response": (True, None, None, False),
    "set_initial_conditions": (False, False, False, False),
    "find_weather_stations": (True, None, None, True),
    "find_soils": (True, None, None, True),
    "set_weather": (False, False, True, True),
    "set_soil": (False, False, True, True),
    "save_model": (False, True, True, False),
    "close_model": (False, True, True, False),
    "list_variables": (True, None, None, False),
    "run_points": (True, None, None, True),
}


def test_every_tool_has_a_title():
    tools = run(_tools())
    assert set(tools) == set(EXPECTED_HINTS)
    for name, t in tools.items():
        assert t.title and t.title[0].isupper(), name


def test_tool_annotations():
    for name, t in run(_tools()).items():
        a = t.annotations
        got = (a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint)
        assert got == EXPECTED_HINTS[name], name


def test_every_tool_has_a_real_output_schema():
    for name, t in run(_tools()).items():
        s = t.output_schema
        assert s and s.get("type") == "object", name
        assert "x-fastmcp-wrap-result" not in s, name  # results are not wrapped in {"result":}
        objs = s.get("anyOf") or [s]
        for o in objs:
            assert "ok" in o["properties"], name


def test_enums_and_parameter_descriptions():
    tools = run(_tools())
    props = tools["read_output"].input_schema["properties"]
    assert set(props["mode"]["enum"]) == {"summary", "rows", "timeseries", "aggregate"}
    assert "none" in props["resample"]["enum"]
    assert props["session_id"]["description"]
    assert tools["open_model"].input_schema["properties"]["source_type"]["enum"] == ["example", "path"]
    rp = tools["run_points"].input_schema["properties"]
    assert set(rp["agg"]["enum"]) == {"mean", "median", "min", "max", "sum", "last"}
    # Args sections become parameter descriptions and leave the tool description
    assert "Args:" not in tools["read_output"].description


# --- results and error flagging ----------------------------------------------------------
def test_failed_result_is_flagged_as_mcp_error(reg, monkeypatch):
    _wire(monkeypatch)
    r = run(_call("run_model", {"session_id": "nope"}))
    assert r.is_error is True
    assert r.structured_content["ok"] is False and "Unknown" in r.structured_content["error"]
    assert json.loads(r.content[0].text)["ok"] is False  # the text body keeps the same shape


def test_successful_result_is_not_an_error_and_keeps_its_shape(reg, monkeypatch):
    _wire(monkeypatch)
    r = run(_call("list_models", {"filter": "mai"}))
    assert r.is_error is False
    assert r.structured_content == primitives.list_models("mai").to_dict()


def test_dict_returning_tools_keep_their_shape(reg, monkeypatch, tmp_path):
    _wire(monkeypatch)
    out = str(tmp_path / "m.apsimx")
    sid, r = run(_open_and("save_model", {"path": out}))
    assert r.is_error is False
    assert r.structured_content["ok"] is True and r.structured_content["path"] == out
    r = run(_call("close_model", {"session_id": sid}))
    assert r.is_error is False and r.structured_content["closed"] is True


def test_inspect_returns_each_shape(reg, monkeypatch):
    _wire(monkeypatch, list_of_type=lambda m, t, fullpath=False: ["Hartog"])
    _, r = run(_open_and("inspect", {"node_type": "Models.PMF.Cultivar"}))
    assert r.structured_content["nodes"] == ["Hartog"]
    _, r = run(_open_and("inspect", {"path": ".Simulations.Simulation.Clock"}))
    assert r.structured_content["parameters"] == {"Start": "1900-01-01"}


# --- JSON-string arguments ----------------------------------------------------------------
def test_factors_as_json_string_are_accepted(reg, monkeypatch):
    seen = {}

    def rec(base, specs, out_path, permutation=True):
        seen["specs"] = specs
        return FAKE_EM

    _wire(monkeypatch, run_factorial=rec)
    factors = json.dumps([{"name": "N", "path": "[Fert].Script.Amount", "values": [0, 80]}])
    _, r = run(_open_and("run_model", {"factors": factors}))
    assert r.is_error is False, r.content
    assert seen["specs"] == [{"spec": "[Fert].Script.Amount = 0, 80", "name": "N"}]


def test_read_output_list_and_dict_args_as_json_strings(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"N": [0, 0, 80, 80], "Yield": [1.0, 2.0, 3.0, 5.0]})
    _wire(monkeypatch, results_frame=lambda m, report_name=None: frame,
          run_model=lambda m: frame)

    async def go():
        async with Client(build_server()) as c:
            sid = (await c.call_tool("open_model", {"source": "Maize"})).structured_content["session_id"]
            await c.call_tool("run_model", {"session_id": sid})
            return await c.call_tool("read_output", {
                "session_id": sid, "mode": "aggregate", "group_by": '["N"]',
                "agg": '{"Yield": "mean"}', "select": "",
            }, raise_on_error=False)

    r = run(go())
    assert r.is_error is False, r.content
    assert [row["Yield"] for row in r.structured_content["rows"]] == [1.5, 4.0]


def test_select_and_group_by_take_a_plain_string(reg, monkeypatch):
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"N": [0, 0, 80, 80], "Yield": [1.0, 2.0, 3.0, 5.0]})
    _wire(monkeypatch, results_frame=lambda m, report_name=None: frame,
          run_model=lambda m: frame)

    async def go():
        async with Client(build_server()) as c:
            sid = (await c.call_tool("open_model", {"source": "Maize"})).structured_content["session_id"]
            await c.call_tool("run_model", {"session_id": sid})
            rows = await c.call_tool("read_output", {
                "session_id": sid, "mode": "rows", "select": "Yield"}, raise_on_error=False)
            agg = await c.call_tool("read_output", {
                "session_id": sid, "mode": "aggregate", "group_by": "N",
                "agg": {"Yield": "mean"}}, raise_on_error=False)
            one = await c.call_tool("read_output", {
                "session_id": sid, "mode": "aggregate", "group_by": "N", "agg": "mean"},
                raise_on_error=False)
            return rows, agg, one

    rows, agg, one = run(go())
    assert one.is_error is False, one.content
    assert [row["Yield"] for row in one.structured_content["rows"]] == [1.5, 4.0]
    assert rows.is_error is False, rows.content
    assert [c["name"] for c in rows.structured_content["columns"]] == ["Yield"]
    assert agg.is_error is False, agg.content
    assert [row["Yield"] for row in agg.structured_content["rows"]] == [1.5, 4.0]


def test_add_output_takes_a_plain_expression_or_a_json_list(reg, monkeypatch):
    seen = []
    _wire(monkeypatch, add_report_vars=lambda m, v, report_name="Report", events=None:
          seen.append((list(v), events)))
    run(_open_and("add_output", {"variables": "[Clock].Today", "events": '["[Clock].EndOfDay"]'}))
    run(_open_and("add_output", {"variables": '["[Wheat].Leaf.LAI", "[Clock].Today"]'}))
    run(_open_and("add_output", {"variables": "[Clock].Today", "events": "[Clock].EndOfDay"}))
    assert seen == [(["[Clock].Today"], ["[Clock].EndOfDay"]),
                    (["[Wheat].Leaf.LAI", "[Clock].Today"], None),
                    (["[Clock].Today"], ["[Clock].EndOfDay"])]


def test_edit_changes_as_json_string(reg, monkeypatch):
    seen = {}
    _wire(monkeypatch, edit_by_path=lambda m, path, changes, replace=False: seen.update(changes))
    _, r = run(_open_and("edit", {"node_path": ".Simulations.Simulation.Clock",
                                  "changes": '{"Start": "1990-01-01"}'}))
    assert r.is_error is False and seen == {"Start": "1990-01-01"}


def test_edit_reads_a_json_list_inside_changes(reg, monkeypatch):
    seen = {}
    _wire(monkeypatch, edit_by_path=lambda m, path, changes, replace=False: seen.update(changes))
    run(_open_and("edit", {"node_path": ".Simulations.Simulation.Field.Report", "changes": {
        "A": "[0.3, 0.4]", "B": "[Clock].Today", "C": "80"}}))
    assert seen == {"A": [0.3, 0.4], "B": "[Clock].Today", "C": "80"}


def test_null_optional_arguments_mean_the_default(reg, monkeypatch):
    frame = pytest.importorskip("pandas").DataFrame({"Yield": [1.0, 3.0]})
    _wire(monkeypatch, results_frame=lambda m, report_name=None: frame,
          run_model=lambda m: frame)

    async def go():
        async with Client(build_server()) as c:
            sid = (await c.call_tool("open_model", {"source": "Maize"})).structured_content["session_id"]
            await c.call_tool("run_model", {"session_id": sid, "factors": None, "permutation": None})
            tool = next(t for t in await c.list_tools() if t.name == "read_output")
            nulls = dict.fromkeys(tool.input_schema["properties"])
            return await c.call_tool("read_output", {**nulls, "session_id": sid, "run_id": 1},
                                     raise_on_error=False)

    r = run(go())
    assert r.is_error is False, r.content
    assert r.structured_content["mode"] == "summary"


def test_string_params_are_never_json_parsed(reg, monkeypatch):
    seen = {}
    _wire(monkeypatch, edit_by_path=lambda m, path, changes, replace=False: seen.update(p=path))
    # a node_path that happens to be valid JSON must reach the tool as the same string
    run(_open_and("edit", {"node_path": "123", "changes": {"A": 1}}))
    assert seen["p"] == "123"


# --- progress -----------------------------------------------------------------------------
class _PointModel:
    def run(self, verbose=False, timeout=None):
        pass


def _fake_point_engine(monkeypatch):
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (_PointModel(), None))
    monkeypatch.setattr(engine, "set_weather_web", lambda *a, **k: {"start": 1990, "end": 2000})
    monkeypatch.setattr(engine, "set_soil_web", lambda *a, **k: None)
    monkeypatch.setattr(engine, "result_tables", lambda m: ["Report"])
    monkeypatch.setattr(engine, "results_frame",
                        lambda m, name=None: _FakeFrame({"Yield": [4000.0, 6000.0]}))


def test_run_points_reports_progress_per_site(monkeypatch):
    _fake_point_engine(monkeypatch)
    events = []

    async def on_progress(progress, total, message):
        events.append((progress, total, message))

    points = [{"label": "Dalby", "lat": -27.18, "lon": 151.26},
              {"label": "Emerald", "lat": -23.52, "lon": 148.16},
              {"label": "Moree", "lat": -29.47, "lon": 149.84}]
    r = run(_call("run_points", {"source": "Wheat", "points": points},
                  progress_handler=on_progress))
    assert r.is_error is False and r.structured_content["points"][0]["Yield"] == 5000.0
    assert [(p, t) for p, t, _ in events] == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert "Dalby" in events[0][2]


def test_factorial_run_reports_progress(reg, monkeypatch):
    _wire(monkeypatch)
    events = []

    async def on_progress(progress, total, message):
        events.append(progress)

    _, r = run(_open_and("run_model", {"factors": [{"path": "[X].Y", "values": [1, 2]}]},
                         progress_handler=on_progress))
    assert r.is_error is False
    assert events == [0, 1, 2, 3]


def test_single_run_works_without_a_progress_handler(reg, monkeypatch):
    _wire(monkeypatch)
    _, r = run(_open_and("run_model", {}))
    assert r.is_error is False and r.structured_content["status"] == "ok"


# --- resources ----------------------------------------------------------------------------
def test_examples_resource(reg, monkeypatch):
    _wire(monkeypatch)

    async def go():
        async with Client(build_server()) as c:
            return await c.read_resource("apsim://examples")

    body = json.loads(run(go())[0].text)
    assert body["examples"] == [{"name": "Maize", "path": "/x/Maize.apsimx"}]


def test_session_edits_resource(reg, monkeypatch):
    _wire(monkeypatch)

    async def go():
        async with Client(build_server()) as c:
            sid = (await c.call_tool("open_model", {"source": "Maize"})).structured_content["session_id"]
            await c.call_tool("edit", {"session_id": sid, "node_path": ".Clock",
                                       "changes": {"Start": "1990-01-01"}})
            log = await c.read_resource(f"apsim://sessions/{sid}/edits")
            with pytest.raises(MCPError):
                await c.read_resource("apsim://sessions/nope/edits")
            return log

    body = json.loads(run(go())[0].text)
    assert body["source"] == "Maize"
    assert body["edits"][0]["property"] == "Start" and body["edits"][0]["to"] == "1990-01-01"


# --- export_output ------------------------------------------------------------------------
def test_read_output_has_no_file_writing_argument():
    assert "to_file" not in run(_tools())["read_output"].input_schema["properties"]


def test_export_output_writes_and_refuses_to_overwrite(reg, monkeypatch, tmp_path):
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"Yield": [1.0, 2.0]})
    _wire(monkeypatch, results_frame=lambda m, report_name=None: frame,
          run_model=lambda m: frame)
    out = tmp_path / "yield.csv"

    async def go():
        async with Client(build_server()) as c:
            sid = (await c.call_tool("open_model", {"source": "Maize"})).structured_content["session_id"]
            await c.call_tool("run_model", {"session_id": sid})
            args = {"session_id": sid, "path": str(out)}
            first = await c.call_tool("export_output", args, raise_on_error=False)
            again = await c.call_tool("export_output", args, raise_on_error=False)
            forced = await c.call_tool("export_output", {**args, "overwrite": True},
                                       raise_on_error=False)
            return first, again, forced

    first, again, forced = run(go())
    assert first.is_error is False and first.structured_content["file"] == str(out)
    assert out.read_text().splitlines() == ["Yield", "1.0", "2.0"]
    assert again.is_error is True and "overwrite=True" in again.structured_content["error"]
    assert forced.is_error is False
