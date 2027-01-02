"""Reading answers out of replies, and turning checks into pass or fail."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import anyio
import pytest
from inspect_ai.model import ChatMessageAssistant, ChatMessageTool
from inspect_ai.tool import ToolCall, ToolCallError

from apsim_evals import scoring
from apsim_evals.case import CASES, all_cases
from apsim_evals.client import Call, Tools
from apsim_evals.scoring import grade, parse_answer, simulations, unanswered, verify_files
from apsim_evals.tasks import tool_log

all_cases()
WANT = {k: 3000.0 for k in CASES["run_mean_yield"].fields}
RAN = [Call("run_model", {}, {"ok": True}), Call("read_output", {}, {"ok": True})]


def _passes(answer, calls=RAN, **kw):
    return all(ok for _, ok, _ in grade(CASES["run_mean_yield"], answer, WANT, calls, **kw))


def test_right_answer_passes():
    assert _passes({**WANT, "mean_yield_kg_ha": 3001})


def test_one_wrong_field_fails_the_attempt():
    assert not _passes({**WANT, "harvests": 20})
    assert not _passes({"mean_yield_kg_ha": 3001})
    assert not _passes(None)


def test_right_numbers_without_a_run_fail():
    assert not _passes(WANT, calls=[])
    assert not _passes(WANT, calls=[Call("run_model", {}, {"ok": False})])
    assert not _passes(WANT, calls=RAN[:1]), "a run whose results were never read"
    assert not _passes(WANT, calls=RAN[::-1]), "read before the run"
    assert _passes(WANT, calls=[], with_tools=False)


def test_a_setting_quoted_from_memory_fails():
    case = CASES["read_sowing_rule"]
    want = {k: "1-may" if "window" in k else 1 for k in case.fields}
    assert not all(ok for _, ok, _ in grade(case, want, want, []))
    assert all(ok for _, ok, _ in grade(case, want, want, [
        Call("inspect", {"path": ".Simulations.Clock"}, {"ok": True})]))
    # listing the nodes is not reading a setting
    assert not all(ok for _, ok, _ in grade(case, want, want, [Call("inspect", {}, {"ok": True})]))


def test_a_broken_last_answer_is_not_replaced_by_a_draft():
    draft = '```json\n{"a": 1}\n```\nActually:\n'
    assert parse_answer(draft + '```json\n{"a": 2,}\n```') is None
    assert parse_answer(draft + '```json\n{"a": ') is None
    assert parse_answer(draft + '```JSON\n{"a": 2}\n```') == {"a": 2}
    assert parse_answer(draft + 'So {"a": 3}') == {"a": 3}
    assert parse_answer("[" * 100_000 + '{"a": ' + "[" * 100_000) is None


@pytest.mark.parametrize("last", [
    '{"a": 2,}', '```python\n{"a": 2,}\n```', "```json\n{'a': 2}\n```", '```json\n// final\n{"a": 2,}\n```'])
def test_a_broken_last_answer_counts_however_it_is_written(last):
    draft = '```json\n{"a": 1}\n```\n'
    assert parse_answer(draft + "Corrected:\n" + last, ["a"]) is None
    assert parse_answer(draft + "I left {'N': 80} as it was.", ["a"]) == {"a": 1}
    assert parse_answer(draft + 'I ran {"changes": {"a": 90}} to check.', ["a"]) == {"a": 1}


def test_only_an_object_with_a_key_asked_for_is_the_answer():
    text = '```json\n{"a": 1}\n```\nI used the settings {"N": 80} and {}.'
    assert parse_answer(text, ["a", "b"]) == {"a": 1}
    assert parse_answer(text) == {}
    assert parse_answer('{"N": 80}', ["a"]) is None


def test_parse_takes_the_last_json_block():
    text = 'First try:\n```json\n{"a": 1}\n```\nCorrected:\n```json\n{"a": 2}\n```'
    assert parse_answer(text) == {"a": 2}


def test_parse_takes_a_bare_object_and_nested_ones():
    assert parse_answer('The answer is {"a": 2}.') == {"a": 2}
    assert parse_answer('```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}


def test_parse_gives_none_without_an_object():
    assert parse_answer("no idea") is None
    assert parse_answer("```json\n[1, 2]\n```") is None
    assert parse_answer("") is None


def test_tool_log_pairs_calls_with_results():
    messages = [
        ChatMessageAssistant(content="", tool_calls=[
            ToolCall(id="1", function="run_model", arguments={"session_id": "s"}),
            ToolCall(id="2", function="run_model", arguments={"session_id": "s"})]),
        ChatMessageTool(content=json.dumps({"ok": True}), tool_call_id="1", function="run_model"),
        ChatMessageTool(content="it broke", tool_call_id="2", function="run_model",
                        error=ToolCallError("unknown", "it broke")),
    ]
    assert [c.ok for c in tool_log(messages)] == [True, False]


def _sims(ok=True, error="", tool="run_model", **args):
    return simulations(Call(tool, args, {"ok": ok, "error": error}))


def test_simulations_counts_every_way_to_write_a_factorial():
    two = [{"name": "N", "values": [0, 80, 160]}, {"name": "D", "values": [50, 100]}]
    assert _sims() == 1 and _sims(factors=two) == 6 and _sims(factors=two, permutation=False) == 5
    assert _sims(factors=json.dumps(two)) == 6
    spec = {"spec": "[Fertilise at sowing].Script.Amount = 0 to 140 step 20"}
    assert _sims(factors=[spec, spec]) == 64
    assert _sims(factors=[{"path": "[X].Y", "values": ["0 to 250 step 5"]}]) == 51
    assert _sims(factors=[{"path": "[X].Y", "values": ["0, 40, 80, 120"]}]) == 4
    assert _sims(tool="run_points", points=[1, 2, 3]) == 3 and _sims(tool="read_output") == 0


def test_a_failed_run_counts_but_a_refused_call_does_not():
    assert _sims(ok=False, error="APSIM run failed. No such cultivar") == 1
    assert _sims(ok=False, error="factorial too large") == 0
    # a factor path that isn't in the model stops the factorial before its first treatment
    two = [{"path": "[Fertilise at sowing].Amount", "values": [0, 80]}]
    wrong_path = "APSIM run failed. ApsimRunError: Cannot find property: [Fertilise at sowing].Amount"
    assert _sims(ok=False, error=wrong_path, factors=two) == 0
    assert _sims(ok=False, error="APSIM run failed. No such cultivar", factors=two) == 2


@pytest.mark.parametrize("blank", ["null", " ", "", None])
def test_factors_left_out_in_any_way_are_a_plain_run(blank):
    assert _sims(factors=blank) == 1
    assert _kept_back(_run("a", "Barley", _clock(Start="1931-01-01", End="1970-12-31"), factors=blank))


@pytest.mark.parametrize("no", [False, "False", 0, "no"])
def test_one_factor_at_a_time_in_any_way_the_server_accepts(no):
    two = [{"name": "N", "values": [0, 80, 160]}, {"name": "D", "values": [50, 100]}]
    assert _sims(factors=two, permutation=no) == 5


def test_points_sent_as_text_are_counted():
    assert _sims(tool="run_points", points='[{"lat": -27, "lon": 151}]') == 1


def test_a_conversation_that_stops_early_fails():
    assert unanswered(["a", "b"], ["one", "two"]) == []
    for replies in (["one"], ["one", " "], []):
        [(_, ok, _)] = unanswered(["a", "b"], replies)
        assert not ok


def test_going_over_the_simulation_limit_fails():
    case = CASES["limited_best_plan"]
    plan = dict.fromkeys(case.fields, "1")
    over = grade(case, plan, plan, RAN * (case.max_sims + 1))
    assert all(ok for _, ok, _ in grade(case, plan, plan, RAN * case.max_sims))
    assert [name for name, ok, _ in over if not ok] == [f"ran at most {case.max_sims} simulations"]


def test_settings_left_to_verify_do_not_count_as_checks():
    case = CASES["limited_best_plan"]
    plan = dict.fromkeys(case.fields, "junk")
    assert len(grade(case, plan, plan, [])) == 3  # the JSON, the tool and the limit


def test_a_server_that_dies_is_not_scored(monkeypatch, tmp_path):
    class Dead:
        def __init__(self, *_): pass
        async def __aenter__(self): raise ConnectionResetError("gone")
        async def __aexit__(self, *_): pass

    monkeypatch.setattr(scoring, "connect", Dead)
    with pytest.raises(ConnectionResetError):
        anyio.run(verify_files, CASES["limited_best_plan"], {}, {}, "standin", tmp_path)


@pytest.mark.parametrize("fault", ["no such node", "infinity"])
def test_a_bad_file_or_number_fails_the_attempt(monkeypatch, tmp_path, fault):
    class Session:
        async def call_tool(self, *_, **__):
            return SimpleNamespace(structured_content={"ok": True, "node_paths": [".Simulations.Clock"]})

    class Server:
        def __init__(self, *_): pass
        async def __aenter__(self): return Tools(Session(), tmp_path)
        async def __aexit__(self, *_): pass

    async def verify(t, answer, want):
        return int(float("inf")) if fault == "infinity" else await t.node("s", "Wheat")

    monkeypatch.setattr(scoring, "connect", Server)
    case = replace(CASES["limited_best_plan"], verify=verify)
    [(_, ok, _)] = anyio.run(verify_files, case, {}, {}, "standin", tmp_path)
    assert not ok


@pytest.mark.parametrize(("edits", "ok"), [
    ([("Start", "1931-01-01"), ("End", "1970-12-31")], True),
    ([("Start", "1931-01-01"), ("End", "1980-12-31")], False),
    ([("End", "1970-12-31")], True), ([], False)])
def test_years_kept_back_may_not_be_run(edits, ok):
    c = replace(next(iter(all_cases())), fields={}, needs_tool="", max_sims=None, held_back=(1971, 2000))
    call = Call("run_model", {}, {"ok": True, "provenance": {"edits": [
        {"target": ".Simulations.Simulation.Clock", "property": p, "to": v} for p, v in edits]}})
    assert [o for _, o, _ in grade(c, {}, {}, [call])] == [ok]


def _kept_back(*calls):
    c = replace(next(iter(all_cases())), fields={}, needs_tool="", max_sims=None, held_back=(1971, 2000))
    [(_, ok, _)] = grade(c, {}, {}, list(calls))
    return ok


def _clock(**to):
    return [{"target": ".Simulations.Simulation.Clock", "property": p, "to": v} for p, v in to.items()]


def _run(session, source, edits=(), **args):
    return Call("run_model", {"session_id": session, **args},
                {"ok": True, "provenance": {"model_source": source, "edits": list(edits)}})


def _reopened(session, path):
    return Call("open_model", {"source": path}, {"ok": True, "session_id": session, "source": path})


def _saved(session, path, edits):
    return Call("save_model", {"session_id": session}, {"ok": True, "path": path, "edits": edits})


def test_a_saved_model_keeps_its_years_when_reopened():
    old, new = _clock(Start="1931-01-01", End="1970-12-31"), _clock(Start="1971-01-01", End="2000-12-31")
    start = [_saved("a", "/f/x.apsimx", old), _reopened("b", "/f/x.apsimx")]
    assert _kept_back(*start, _run("b", "/f/x.apsimx"))
    assert not _kept_back(*start, _run("b", "/f/x.apsimx", new))
    assert _kept_back(*start, _saved("b", "/f/y.apsimx", []), _reopened("c", "/f/y.apsimx"), _run("c", "/f/y.apsimx"))
    # b opened the file before it was overwritten
    assert _kept_back(*start, _saved("a", "/f/x.apsimx", new), _run("b", "/f/x.apsimx"))
    assert not _kept_back(*start, _saved("a", "/f/x.apsimx", new), _reopened("c", "/f/x.apsimx"),
                          _run("c", "/f/x.apsimx"))
    assert not _kept_back(_reopened("b", "/f/other.apsimx"), _run("b", "/f/other.apsimx"))


def test_a_factor_takes_the_place_of_the_models_own_year():
    end = {"spec": "[Clock].End = 1970-12-31"}
    other = {"spec": "[Fertilise at sowing].Script.Amount = 0, 80"}
    start = _clock(Start="1931-01-01")
    assert _kept_back(_run("a", "Barley", start, factors=[end]))
    assert _kept_back(_run("a", "Barley", start, factors=[end, other]))
    # one at a time, the nitrogen runs keep the shipped end
    assert not _kept_back(_run("a", "Barley", start, factors=[end, other], permutation=False))
    assert not _kept_back(_run("a", "Barley", start, factors=[{"spec": "[Clock].End = odd"}]))


def test_a_factor_on_the_clock_counts_as_running_those_years():
    c = replace(next(iter(all_cases())), fields={}, needs_tool="", max_sims=None, held_back=(1971, 2000))
    old = {"ok": True, "provenance": {"edits": [
        {"target": ".Simulations.Simulation.Clock", "property": p, "to": v}
        for p, v in (("Start", "1931-01-01"), ("End", "1970-12-31"))]}}
    for factor, ok in (({"path": "[Clock].End", "values": ["1970-12-31", "2000-12-31"]}, False),
                       ({"spec": "[Clock].End = 1960-12-31, 1970-12-31"}, True)):
        assert [o for _, o, _ in grade(c, {}, {}, [Call("run_model", {"factors": [factor]}, old)])] == [ok]
