"""Reading answers out of replies, and turning checks into pass or fail."""

from __future__ import annotations

import json

from inspect_ai.model import ChatMessageAssistant, ChatMessageTool
from inspect_ai.tool import ToolCall, ToolCallError

from apsim_evals.case import CASES, all_cases
from apsim_evals.client import Call
from apsim_evals.scoring import grade, parse_answer
from apsim_evals.tasks import tool_log

all_cases()
WANT = {"mean_yield_kg_ha": 3000.0, "harvests": 15}
RAN = [Call("run_model", {}, {"ok": True})]


def _passes(answer, calls=RAN, **kw):
    return all(ok for _, ok, _ in grade(CASES["run_mean_yield"], answer, WANT, calls, **kw))


def test_right_answer_passes():
    assert _passes({"mean_yield_kg_ha": 3001, "harvests": 15})


def test_one_wrong_field_fails_the_attempt():
    assert not _passes({"mean_yield_kg_ha": 3001, "harvests": 20})
    assert not _passes({"mean_yield_kg_ha": 3001})
    assert not _passes(None)


def test_right_numbers_without_a_run_fail():
    good = {"mean_yield_kg_ha": 3000, "harvests": 15}
    assert not _passes(good, calls=[])
    assert not _passes(good, calls=[Call("run_model", {}, {"ok": False})])
    assert _passes(good, calls=[], with_tools=False)


def test_a_setting_quoted_from_memory_fails():
    case, want = CASES["read_wheat_defaults"], {
        "n_rate_kg_ha": 160, "cultivar": "Hartog", "plants_per_m2": 120}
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
    assert parse_answer('{"a": {"b": 1}}') == {"a": {"b": 1}}
    assert parse_answer("[" * 100_000 + '{"a": ' + "[" * 100_000) is None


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


def test_simulations_counts_treatments_and_failed_runs():
    from apsim_evals.client import Call
    from apsim_evals.scoring import simulations

    two = [{"name": "N", "values": [0, 80, 160]}, {"name": "D", "values": [50, 100]}]
    assert simulations(Call("run_model", {}, {"ok": False})) == 1
    assert simulations(Call("run_model", {"factors": two}, {"ok": True})) == 6
    assert simulations(Call("run_model", {"factors": two, "permutation": False}, {"ok": True})) == 5
    assert simulations(Call("run_points", {"points": [1, 2, 3]}, {"ok": True})) == 3
    assert simulations(Call("read_output", {}, {"ok": True})) == 0


def test_going_over_the_simulation_limit_fails():
    from apsim_evals.case import CASES, all_cases
    from apsim_evals.client import Call

    all_cases()
    case = CASES["limited_best_plan"]
    want = {"score": 100.0, **dict.fromkeys([k for k in case.fields if k != "score"], "1")}
    one = Call("run_model", {}, {"ok": True})
    ok = {n: p for n, p, _ in grade(case, want, want, [one] * case.max_sims)}
    over = {n: p for n, p, _ in grade(case, want, want, [one] * (case.max_sims + 1))}
    assert all(ok.values()) and [n for n, p in over.items() if not p] == ["ran at most 20 simulations"]
