"""Print one line per attempt from Inspect logs, and fail if a score is not as expected.

    python -m apsim_evals.show logs --require 1.0
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from inspect_ai.log import list_eval_logs, read_eval_log


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    if isinstance(a, float) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a))
    return a == b


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("logs", help="folder of Inspect logs")
    ap.add_argument("--task", help="only this task, e.g. oracle")
    ap.add_argument("--require", type=float,
                    help="exit 1 unless the share of attempts that pass is exactly this")
    ap.add_argument("--at-least", type=float,
                    help="exit 1 unless the share of attempts that pass is this or more")
    ap.add_argument("--no-weak", action="store_true",
                    help="exit 1 if any eval passes half its attempts or fewer")
    ap.add_argument("--answers", help="JSON file of right answers; exit 1 if the logs disagree")
    ap.add_argument("--write-answers", action="store_true",
                    help="write the logs' right answers to the --answers file instead")
    args = ap.parse_args(argv)

    seen, bad = 0, False
    answers: dict[str, dict] = {}
    for info in list_eval_logs(args.logs, descending=False):
        log = read_eval_log(info)
        if args.task and log.eval.task.split("/")[-1] != args.task:
            continue
        seen += 1
        passed = total = 0
        print(f"\n{log.eval.task}  model={log.eval.model}  engine={log.eval.task_args.get('engine', 'standin')}"
              f"  status={log.status}")
        tally: dict[str, list[bool]] = {}
        for s in log.samples or []:
            total += 1
            tally.setdefault(str(s.id), []).append(False)
            if s.limit:
                print(f"  CUT OFF  {s.id}: {s.limit.type} limit")
            score = next(iter((s.scores or {}).values()), None)
            if score is None:
                print(f"  ERROR {s.id}: {s.error.message if s.error else 'no score'}")
                continue
            ok = score.value["passed"] == 1
            passed += ok
            tally[str(s.id)][-1] = ok
            answers[str(s.id)] = score.metadata["expected"]
            print(f"  {'pass' if ok else 'FAIL'}  {s.id}  {json.dumps(score.metadata['expected'])}")
            if not ok:
                print("        " + (score.explanation or "").replace("\n", "\n        "))
        share = passed / total if total else 0.0
        calls = [next(iter(s.scores.values())).value["tool_calls"] for s in log.samples or []
                 if s.scores]
        print(f"  {passed}/{total} passed" + (f", {sum(calls) / len(calls):.1f} tool calls per "
                                              "attempt" if calls else ""))
        weak = {k: v for k, v in tally.items() if 2 * sum(v) <= len(v)}
        if any(len(v) > 1 for v in tally.values()):
            print(f"  {sum(map(all, tally.values()))}/{len(tally)} evals passed every attempt")
            print("  weak: " + (", ".join(f"{k} {sum(v)}/{len(v)}" for k, v in weak.items())
                                or "none"))
        bad |= args.no_weak and bool(weak)
        bad |= log.status != "success" or total == 0
        bad |= args.require is not None and abs(share - args.require) > 1e-9
        bad |= args.at_least is not None and share < args.at_least
    if args.answers and args.write_answers:
        Path(args.answers).write_text(json.dumps(answers, indent=1, sort_keys=True) + "\n", "utf-8")
    elif args.answers:
        known = json.loads(Path(args.answers).read_text("utf-8"))
        for k in sorted(known.keys() | answers.keys()):
            if not _close(known.get(k), answers.get(k)):
                bad = True
                print(f"  CHANGED  {k}: was {known.get(k)}, now {answers.get(k)}")
    if not seen:
        print("no matching logs")
    return 1 if bad or not seen else 0


if __name__ == "__main__":
    sys.exit(main())
