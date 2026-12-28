"""Turns an answer and a tool log into pass or fail. No Inspect imports, so it is easy to test."""

from __future__ import annotations

import json
import math
import re
import tempfile
from pathlib import Path
from typing import Any

import anyio

from .case import Case, Outcome
from .client import Call, connect

_FENCE = re.compile(r"```[ \t]*(?:json)?\s*(\{.*?)(?:```|\Z)", re.DOTALL | re.IGNORECASE)


def parse_answer(text: str) -> dict[str, Any] | None:
    """The last JSON object in the reply, fenced or bare. If the last fenced block is broken or
    cut off, there is no answer: an earlier draft doesn't count."""
    text = text or ""
    fence = next(reversed(list(_FENCE.finditer(text))), None)
    late = _last_object(text, fence.end() if fence else 0)
    if late is not None or fence is None:
        return late
    try:
        obj = json.loads(fence.group(1))
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _last_object(text: str, start: int) -> dict[str, Any] | None:
    decoder, found = json.JSONDecoder(), None
    pos = text.find("{", start)
    while pos >= 0:
        try:
            obj, end = decoder.raw_decode(text, pos)
        except (ValueError, RecursionError):
            end = pos + 1
        else:
            found = obj if isinstance(obj, dict) else found
        pos = text.find("{", end)
    return found


_REFERENCES: dict[tuple[str, str], dict[str, Any]] = {}
_LOCKS: dict[tuple[str, str], anyio.Lock] = {}


async def reference(case: Case, engine: str) -> dict[str, Any]:
    """The right answer, from running the reference solution on the same engine. Worked out
    once per process, in its own folder and its own server."""
    key = (engine, case.id)
    async with _LOCKS.setdefault(key, anyio.Lock()):
        if key not in _REFERENCES:
            with tempfile.TemporaryDirectory(prefix="apsim-evals-ref-",
                                             ignore_cleanup_errors=True) as tmp:
                async with connect(engine, Path(tmp)) as tools:
                    if case.setup:
                        await case.setup(tools)
                    _REFERENCES[key] = await case.solve(tools)
        return _REFERENCES[key]


def remember(case: Case, engine: str, answer: dict[str, Any]) -> None:
    """Keep an answer the reference solution has just given, so it need not run again."""
    _REFERENCES.setdefault((engine, case.id), answer)


def grade(case: Case, answer: dict[str, Any] | None, want: dict[str, Any], calls: list[Call],
          *, with_tools: bool = True) -> list[Outcome]:
    """Every check on the answer and the tool log. The attempt passes only if all pass."""
    if answer is None:
        return [("gave a JSON answer", False, "no JSON object in the reply")]
    out: list[Outcome] = [("gave a JSON answer", True, "")]
    for key, f in case.fields.items():
        if key not in answer:
            out.append((key, False, "missing"))
            continue
        ok = f.check(answer[key], want[key])
        out.append((key, ok, f"got {answer[key]!r}, expected {want[key]!r}"))
    if with_tools:
        used = any(_counts(c, case.needs_tool) for c in calls)
        out.append((f"used {case.needs_tool.replace('|', ' or ')}", used,
                    "" if used else "no successful call"))
        if case.max_sims:
            n = sum(simulations(c) for c in calls)
            out.append((f"ran at most {case.max_sims} simulations", n <= case.max_sims, f"ran {n}"))
    return out


def simulations(call: Call) -> int:
    """How many treatments a call simulated. A failed run counts too: it was still tried."""
    if call.tool == "run_points":
        return len(call.args.get("points") or [])
    if call.tool != "run_model":
        return 0
    levels = [len(f.get("values") or []) for f in call.args.get("factors") or []
              if isinstance(f, dict)]
    if call.args.get("permutation") is False:
        return max(1, sum(levels))
    return math.prod(levels)


def _counts(call: Call, needs: str) -> bool:
    """A successful call to a needed tool. Listing a model's nodes is not reading a setting, so
    inspect only counts with a path."""
    return call.ok and call.tool in needs.split("|") and (
        call.tool != "inspect" or bool(call.args.get("path")))


async def verify_files(case: Case, answer: dict[str, Any] | None, engine: str,
                       workdir: Path) -> list[Outcome]:
    if case.verify is None:
        return []
    try:
        async with connect(engine, workdir) as tools:
            return await case.verify(tools, answer or {})
    except Exception as e:  # a bad file must fail this attempt, not stop the whole run
        return [("files can be checked", False, f"{type(e).__name__}: {e}"[:300])]
