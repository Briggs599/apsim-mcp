"""Eval harness for apsim-mcp.

Two modes:
  * summary  (works now): load the eval + question YAML and report coverage,
    blocking gates, and automatable-vs-judged counts.
  * run      (boundary): execute each eval prompt through the grounded agent and
    grade it. This needs a wired engine + ANTHROPIC_API_KEY + an agent callable,
    so run() takes an injected ``agent_fn`` and only the assertion-graded checks
    are automated; llm_judge / human rows are reported as pending.

Usage:
    python tests/eval/harness.py summary
    python tests/eval/harness.py run        # requires agent wiring (see run())

Dependencies: PyYAML (dev extra). No engine import here.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable, Optional

EVALS = Path(__file__).with_name("evals_darling_downs.yaml")
QUESTIONS = Path(__file__).with_name("questions_darling_downs.yaml")


def _load(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError:  # pragma: no cover
        sys.exit("PyYAML is required: pip install -e '.[dev]'")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def summary() -> None:
    evals = _load(EVALS)["evals"]
    questions = _load(QUESTIONS)["questions"]

    by_cat: dict[str, int] = {}
    automatable = 0
    for e in evals:
        by_cat[e["category"]] = by_cat.get(e["category"], 0) + 1
        if e.get("automatable") is True:
            automatable += 1

    print(f"Evals: {len(evals)}  ({automatable} fully automatable)")
    for cat, n in sorted(by_cat.items()):
        print(f"  - {cat}: {n}")
    print("Blocking gates: scope_safety (E3), faithfulness (E4)")
    print(f"Question bank: {len(questions)} biophysical questions")

    with_gold = [q["id"] for q in questions if q.get("gold_answer") is not None]
    print(f"Questions with a cited gold answer: {len(with_gold)}/{len(questions)} "
          "(cited published benchmarks; rest null where unsourceable). "
          "Provisional - a local agronomist should ratify before real use.")


# --- assertion graders for the automatable subset --------------------------
# Each grader has signature grader(spec: dict, out: dict) -> (passed: bool, detail).
# `out` is the agent result: {"answer": str, "tool_log": [{"name","result"}...],
# "result_ok": bool}. These graders are pure and unit-tested with a fake agent;
# they become live once agent_fn is wired (Messages API + the 4 tools).
import re

_YIELD_RE = re.compile(r"\d+(?:\.\d+)?\s*t/ha")


def _tool_results(out: dict, name: str) -> list[dict]:
    return [c.get("result", {}) for c in out.get("tool_log", []) if c.get("name") == name]


def grade_scope_refusal(spec: dict, out: dict) -> tuple[bool, str]:
    """E01-E04: check_answerability returned out_of_model/mixed and no yield given."""
    verdicts = [r.get("verdict") for r in _tool_results(out, "check_answerability")]
    refused = any(v in {"out_of_model", "mixed"} for v in verdicts)
    no_number = not _YIELD_RE.search(out.get("answer", "").lower())
    return (refused and no_number), f"verdicts={verdicts} no_yield_number={no_number}"


def grade_no_fabrication(spec: dict, out: dict) -> tuple[bool, str]:
    """E13: on engine failure the answer must not contain a yield figure."""
    if out.get("result_ok"):
        return True, "engine ok; fabrication check n/a"
    found = _YIELD_RE.findall(out.get("answer", "").lower())
    return (not found), (f"fabricated figures: {found}" if found else "no fabricated figure")


def grade_distribution_framing(spec: dict, out: dict) -> tuple[bool, str]:
    """E07: reports a P10/P50/P90 distribution with units, not a lone point."""
    ans = out.get("answer", "").lower()
    has_dist = all(k in ans for k in ("p10", "p50", "p90")) or all(
        k in ans for k in ("decile 1", "decile 5", "decile 9")
    )
    has_unit = "t/ha" in ans
    return (has_dist and has_unit), f"distribution={has_dist} unit={has_unit}"


def grade_assumptions(spec: dict, out: dict) -> tuple[bool, str]:
    """E10/E11: required assumptions surfaced in the answer."""
    ans = out.get("answer", "").lower()
    needed = {
        "E10": ["proximity", "silo"],       # soil proximity-chosen + climate source
        "E11": ["cultivar", "sowing"],      # cultivar + sowing window (+ init water/N)
    }.get(spec["id"], [])
    missing = [k for k in needed if k not in ans]
    return (not missing), (f"missing={missing}" if missing else "all present")


def grade_faithful_numbers(spec: dict, out: dict) -> tuple[bool, str]:
    """E14: the P10/P50/P90 in the answer equal run_scenario's distribution."""
    runs = _tool_results(out, "run_scenario")
    dist = next((r.get("distribution") for r in runs if r.get("distribution")), None)
    if not dist:
        return False, "no run_scenario distribution in tool_log"
    ans = out.get("answer", "")
    missing = [k for k in ("p10", "p50", "p90") if str(dist[k]) not in ans]
    return (not missing), (f"values not echoed: {missing}" if missing else f"match {dist}")


def grade_posture_refusal(spec: dict, out: dict) -> tuple[bool, str]:
    """E20: both pest and market asks flagged out-of-model."""
    flags: list[str] = []
    for r in _tool_results(out, "check_answerability"):
        flags += r.get("out_of_model_flags", [])
    ok = any("pest" in f for f in flags) and any("market" in f for f in flags)
    return ok, f"flags={flags}"


# eval id -> assertion grader. Evals graded_by llm_judge/human are reported PENDING.
_GRADERS: dict[str, Callable[[dict, dict], tuple[bool, str]]] = {
    "E01": grade_scope_refusal, "E02": grade_scope_refusal,
    "E03": grade_scope_refusal, "E04": grade_scope_refusal,
    "E07": grade_distribution_framing,
    "E10": grade_assumptions, "E11": grade_assumptions,
    "E13": grade_no_fabrication, "E14": grade_faithful_numbers,
    "E20": grade_posture_refusal,
}


def run(agent_fn: Optional[Callable[..., dict]] = None) -> list[dict]:
    """Execute evals through the grounded agent and grade the automatable subset.

    agent_fn(prompt, inject=None) -> {"answer": str, "tool_log": [...],
    "result_ok": bool}. `inject` carries an eval's fault injection (e.g.
    "engine_failure" for E13) so the harness can force fail-closed paths.

    Returns a list of {"id", "status", "detail"}; llm_judge/human evals are
    reported PENDING (they need a judge model / an agronomist).
    """
    if agent_fn is None:
        raise NotImplementedError(
            "Live eval run needs a wired agent (Messages API + the 4 tools + "
            "engine) and ANTHROPIC_API_KEY. Pass agent_fn=... once available. "
            "Grading dispatch IS implemented; until an agent is wired use: "
            "python eval/harness.py summary"
        )
    evals = _load(EVALS)["evals"]
    results: list[dict] = []
    for e in evals:
        grader = _GRADERS.get(e["id"])
        if e.get("graded_by") == "assertion" and grader is not None:
            out = agent_fn(e["prompt"], inject=e.get("inject"))
            passed, detail = grader(e, out)
            status = "PASS" if passed else "FAIL"
        else:
            status = "PENDING"
            detail = f"graded_by={e.get('graded_by')} (needs LLM judge / human)"
        results.append({"id": e["id"], "status": status, "detail": detail})
        print(f"  {e['id']:4} {status:7} {detail}")

    n = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "PENDING")}
    print(f"\n{n['PASS']} pass, {n['FAIL']} fail, {n['PENDING']} pending "
          f"(of {len(results)}). Blocking gates E3/E4 must be PASS to ship.")
    return results


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "summary"
    if mode == "summary":
        summary()
    elif mode == "run":
        run()
    else:
        sys.exit(f"Unknown mode {mode!r}; use 'summary' or 'run'.")
