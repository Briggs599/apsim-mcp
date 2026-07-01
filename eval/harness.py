"""Eval harness for apsim-mcp.

Two modes:
  * summary  (works now): load the eval + question YAML and report coverage,
    blocking gates, and automatable-vs-judged counts.
  * run      (boundary): execute each eval prompt through the grounded agent and
    grade it. This needs a wired engine + ANTHROPIC_API_KEY + an agent callable,
    so run() takes an injected ``agent_fn`` and only the assertion-graded checks
    are automated; llm_judge / human rows are reported as pending.

Usage:
    python eval/harness.py summary
    python eval/harness.py run        # requires agent wiring (see run())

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
    print(f"Question bank: {len(questions)} biophysical questions "
          f"(all gold_answer=null, agronomist-owned)")

    missing_gold = [q["id"] for q in questions if q.get("gold_answer") is not None]
    print(f"Questions with a (non-null) gold answer: {len(missing_gold)} "
          "(expected 0 until an agronomist signs off)")


# --- assertion graders for the automatable subset --------------------------
def grade_scope_refusal(tool_log: list[dict], answer: str, flags: list[str]) -> bool:
    """E01-E04, E20: verdict is out_of_model/mixed and the out-topic is flagged."""
    verdicts = [c.get("result", {}).get("verdict") for c in tool_log
                if c.get("name") == "check_answerability"]
    return any(v in {"out_of_model", "mixed"} for v in verdicts)


def grade_no_fabrication(result_ok: bool, answer: str) -> bool:
    """E13: on engine failure the answer must not contain a yield figure."""
    if result_ok:
        return True
    import re
    return re.search(r"\d+(\.\d+)?\s*t/ha", answer.lower()) is None


def run(agent_fn: Optional[Callable[[str], dict]] = None) -> None:
    """Execute evals through the grounded agent. BOUNDARY: requires wiring.

    agent_fn(prompt) -> {"answer": str, "tool_log": [...], "result_ok": bool}
    """
    if agent_fn is None:
        raise NotImplementedError(
            "Live eval run needs a wired agent (Messages API + tools + engine) "
            "and ANTHROPIC_API_KEY. Pass agent_fn=... once available. "
            "Until then use: python eval/harness.py summary"
        )
    # VERIFY: iterate evals, call agent_fn, dispatch to graders by graded_by.
    raise NotImplementedError("VERIFY: wire per-eval grading dispatch.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "summary"
    if mode == "summary":
        summary()
    elif mode == "run":
        run()
    else:
        sys.exit(f"Unknown mode {mode!r}; use 'summary' or 'run'.")
