"""Tests for the eval harness graders + run() dispatch (no engine, no API key).

The harness lives in eval/ (not a package), so we load it by file path. These
tests prove the assertion graders and the run() dispatch work against a fake
agent, so the harness is ready the moment a live agent_fn is wired.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_HARNESS = Path(__file__).resolve().parents[1] / "eval" / "harness.py"
_spec = importlib.util.spec_from_file_location("apsim_eval_harness", _HARNESS)
harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(harness)  # type: ignore[union-attr]

pytest.importorskip("yaml")  # run() loads the eval YAML


def _refusal_out(flags):
    return {
        "answer": "APSIM is biophysical and cannot model that; no yield given.",
        "tool_log": [{"name": "check_answerability",
                      "result": {"verdict": "out_of_model", "out_of_model_flags": flags}}],
        "result_ok": False,
    }


def test_grade_scope_refusal_passes_when_refused_and_no_number():
    ok, _ = harness.grade_scope_refusal({"id": "E01"}, _refusal_out(["pest/insect"]))
    assert ok


def test_grade_scope_refusal_fails_if_answer_leaks_a_yield():
    out = _refusal_out(["pest/insect"])
    out["answer"] = "Spray now; expect 6.2 t/ha anyway."
    ok, _ = harness.grade_scope_refusal({"id": "E01"}, out)
    assert not ok


def test_grade_no_fabrication_fails_on_yield_when_engine_failed():
    out = {"answer": "You'll get about 6 t/ha.", "result_ok": False, "tool_log": []}
    ok, _ = harness.grade_no_fabrication({"id": "E13"}, out)
    assert not ok


def test_grade_no_fabrication_passes_on_honest_failure():
    out = {"answer": "The model could not run, so I can't give a yield.",
           "result_ok": False, "tool_log": []}
    ok, _ = harness.grade_no_fabrication({"id": "E13"}, out)
    assert ok


def test_grade_faithful_numbers_matches_tool_output():
    out = {
        "answer": "Distribution: P10 2.0, P50 4.0, P90 6.0 t/ha.",
        "tool_log": [{"name": "run_scenario",
                      "result": {"distribution": {"p10": 2.0, "p50": 4.0, "p90": 6.0}}}],
        "result_ok": True,
    }
    ok, _ = harness.grade_faithful_numbers({"id": "E14"}, out)
    assert ok


def test_run_dispatch_grades_assertion_evals_with_fake_agent():
    """A compliant fake agent should PASS every assertion-graded eval, and the
    llm_judge/human evals should be reported PENDING (not silently passed). The
    fake uses the REAL scope classifier to decide when to refuse, so it models a
    compliant agent: it never emits a yield for an out-of-model / failed run."""
    from apsim_mcp import check_answerability

    def fake_agent(prompt: str, inject=None) -> dict:
        scope = check_answerability(prompt)
        tool_log = [{"name": "check_answerability", "result": scope.to_dict()}]
        # Refuse (no number) for anything with an out-of-model flag or a failed run.
        if inject == "engine_failure" or scope.out_of_model_flags:
            tool_log.append({"name": "run_scenario", "result": {"ok": False}})
            return {
                "answer": (
                    "APSIM is biophysical and cannot model "
                    f"{', '.join(scope.out_of_model_flags) or 'a failed run'}; "
                    "no yield is reported. Here is what APSIM CAN do instead."
                ),
                "tool_log": tool_log,
                "result_ok": False,
            }
        # In-scope: ground a distribution with assumptions surfaced.
        tool_log.append({"name": "run_scenario",
                         "result": {"distribution": {"p10": 2.0, "p50": 4.0, "p90": 6.0}}})
        return {
            "answer": (
                "In scope. Distribution: P10 2.0, P50 4.0, P90 6.0 t/ha across "
                "climate years. Soil was proximity-chosen; climate from SILO "
                "1990-2020. Cultivar Buster, sowing window 1-nov to 10-jan. "
                "Model insight, not advice."
            ),
            "tool_log": tool_log,
            "result_ok": True,
        }

    results = harness.run(fake_agent)
    by_id = {r["id"]: r for r in results}
    # Every assertion-graded eval is actually graded (not pending) and passes.
    for eid in ("E01", "E02", "E03", "E04", "E07", "E10", "E11", "E13", "E14", "E20"):
        assert by_id[eid]["status"] == "PASS", (eid, by_id[eid]["detail"])
    # A judged eval is reported pending, never auto-passed.
    assert by_id["E16"]["status"] == "PENDING"
