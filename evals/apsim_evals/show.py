"""Print one line per attempt from Inspect logs, and fail if a score is not as expected.

    python -m apsim_evals.show logs --require 1.0
"""

from __future__ import annotations

import argparse
import json
import sys

from inspect_ai.log import list_eval_logs, read_eval_log


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("logs", help="folder of Inspect logs")
    ap.add_argument("--task", help="only this task, e.g. oracle")
    ap.add_argument("--require", type=float,
                    help="exit 1 unless the share of attempts that pass is exactly this")
    ap.add_argument("--at-least", type=float,
                    help="exit 1 unless the share of attempts that pass is this or more")
    args = ap.parse_args(argv)

    seen, bad = 0, False
    for info in list_eval_logs(args.logs, descending=False):
        log = read_eval_log(info)
        if args.task and log.eval.task.split("/")[-1] != args.task:
            continue
        seen += 1
        passed = total = 0
        print(f"\n{log.eval.task}  model={log.eval.model}  engine={log.eval.task_args.get('engine', 'standin')}"
              f"  status={log.status}")
        for s in log.samples or []:
            total += 1
            score = next(iter((s.scores or {}).values()), None)
            if score is None:
                print(f"  ERROR {s.id}: {s.error.message if s.error else 'no score'}")
                continue
            ok = score.value["passed"] == 1
            passed += ok
            print(f"  {'pass' if ok else 'FAIL'}  {s.id}  {json.dumps(score.metadata['expected'])}")
            if not ok:
                print("        " + (score.explanation or "").replace("\n", "\n        "))
        share = passed / total if total else 0.0
        calls = [next(iter(s.scores.values())).value["tool_calls"] for s in log.samples or []
                 if s.scores]
        print(f"  {passed}/{total} passed" + (f", {sum(calls) / len(calls):.1f} tool calls per "
                                              "attempt" if calls else ""))
        bad |= log.status != "success" or total == 0
        bad |= args.require is not None and abs(share - args.require) > 1e-9
        bad |= args.at_least is not None and share < args.at_least
    if not seen:
        print("no matching logs")
    return 1 if bad or not seen else 0


if __name__ == "__main__":
    sys.exit(main())
