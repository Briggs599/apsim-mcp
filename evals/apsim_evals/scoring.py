"""Turns an answer and a tool log into pass or fail. No Inspect imports, so it is easy to test."""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

import anyio

from .case import Case, Outcome
from .client import Call, connect

_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def parse_answer(text: str) -> dict[str, Any] | None:
    """The last JSON object in the reply: a fenced block, or a bare object at the end."""
    for raw in reversed(_BLOCK.findall(text or "")):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    decoder = json.JSONDecoder()
    for m in reversed(list(re.finditer(r"\{", text or ""))):
        try:
            obj, _ = decoder.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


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
        used = any(c.tool in case.needs_tool.split("|") and c.ok for c in calls)
        out.append((f"used {case.needs_tool.replace('|', ' or ')}", used, "" if used else "no successful call"))
    return out


async def verify_files(case: Case, answer: dict[str, Any] | None, engine: str,
                       workdir: Path) -> list[Outcome]:
    if case.verify is None:
        return []
    async with connect(engine, workdir) as tools:
        return await case.verify(tools, answer or {})
