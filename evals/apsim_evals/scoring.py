"""Turns an answer and a tool log into pass or fail. No Inspect imports, so it is easy to test."""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import anyio

from .case import Case, Outcome
from .client import Call, ToolError, connect

_DECODER = json.JSONDecoder()


def parse_answer(text: str, keys: Iterable[str] = ()) -> dict[str, Any] | None:
    """The last JSON object in the reply that has one of the ``keys`` asked for (with no keys, the
    last one). If a later block that names a key is broken or cut off, there is no answer: an
    earlier draft doesn't count."""
    text, keys = text or "", list(keys)
    found, end, pos = None, 0, text.find("{")
    while pos >= 0:
        try:
            obj, stop = _DECODER.raw_decode(text, pos)
        except (ValueError, RecursionError):
            stop = pos + 1
        else:
            if isinstance(obj, dict) and (not keys or any(k in obj for k in keys)):
                found, end = obj, stop
        pos = text.find("{", stop)
    broken = [m.start() for m in _FENCE.finditer(text, end)
              if not keys or any(f'"{k}"' in text[m.start():] for k in keys)]
    if keys and not broken:  # one with no fence, or with single quotes
        broken = re.findall(rf"""\{{[^{{}}]*?["'](?:{'|'.join(map(re.escape, keys))})["']\s*:""", _unread(text[end:]))
    return None if broken else found


def _unread(text: str) -> str:
    """The text without the objects in it that read well."""
    out, pos = "", 0
    while (start := text.find("{", pos)) >= 0:
        try:
            _, stop = _DECODER.raw_decode(text, start)
        except (ValueError, RecursionError):
            stop = start + 1
            out += text[pos:stop]
        else:
            out += text[pos:start]
        pos = stop
    return out + text[pos:]


# An opening fence followed by an object. Only looked for after the last answer that reads well.
_FENCE = re.compile(r"```[ \t]*(?:jsonc?)?\s*\{", re.IGNORECASE)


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
    if answer is None and case.fields:
        return [("gave a JSON answer", False, "no JSON object with the keys asked for")]
    answer = answer or {}
    out: list[Outcome] = [("gave a JSON answer", True, "")] if case.fields else []
    for key, f in case.fields.items():
        if key not in answer:
            out.append((key, False, "missing"))
            continue
        ok = f.check(answer[key], want[key])
        if f.free and ok:  # any value passes, so it says nothing about how close the attempt was
            continue
        out.append((key, ok, f"got {answer[key]!r}, expected {want[key]!r}"))
    if with_tools and case.needs_tool:
        used = _used(calls, case.needs_tool)
        out.append((f"used {case.needs_tool.replace('|', ' or ')}", used,
                    "" if used else "no successful call, or its results were never read"))
    if with_tools and case.max_sims:
        n = sum(simulations(c) for c in calls)
        out.append((f"ran at most {case.max_sims} simulations", n <= case.max_sims, f"ran {n}"))
    if with_tools and case.held_back:
        first, last = case.held_back
        peeked = [span for c, saved in zip(calls, _saved_edits(calls), strict=True)
                  if (span := _years(c, saved)) and span[0] <= last and span[1] >= first]
        out.append((f"left {first} to {last} alone", not peeked,
                    "" if not peeked else f"ran {', '.join(f'{a} to {b}' for a, b in peeked)}"))
    return out


def unanswered(asked: Sequence[str], replies: Sequence[str]) -> list[Outcome]:
    """A failed check if a conversation stopped before every message had a reply. The judge only sees the
    turns that have one, so it can't tell."""
    done = sum(bool(r.strip()) for r in replies)
    return [] if done >= len(asked) else [("replied to every message", False, f"{done} of {len(asked)}")]


_READS = ("read_output", "export_output", "compare_runs", "n_response", "plot_output")


def _used(calls: list[Call], needs: str) -> bool:
    """A successful call to a needed tool. A run only counts if its results were read afterwards."""
    for i, c in enumerate(calls):
        if c.tool == "run_model" and "run_model" in needs.split("|"):
            if c.ok and any(later.ok and later.tool in _READS for later in calls[i + 1:]):
                return True
        elif _counts(c, needs):
            return True
    return False


def _saved_edits(calls: list[Call]) -> list[list[dict[str, Any]]]:
    """For each call, the edits its model already had when it was opened. A model saved with save_model and
    opened again keeps them, but the new session's own list starts empty."""
    files: dict[Any, list[dict[str, Any]]] = {}     # path -> every edit in the file
    sessions: dict[str, list[dict[str, Any]]] = {}  # session -> the edits in the file it opened
    out = []
    for c in calls:
        before = sessions.get(str(c.args.get("session_id")), [])
        out.append(before)
        if c.ok and c.tool == "save_model":
            files[c.result.get("path")] = before + (c.result.get("edits") or [])
        elif c.ok and c.tool == "open_model":
            sessions[str(c.result.get("session_id"))] = files.get(c.result.get("source"), [])
    return out


def _years(call: Call, saved: list[dict[str, Any]]) -> tuple[int, int] | None:
    """The first and last year a run covered. A model whose clock wasn't changed counts as all years,
    as the bundled examples run up to 2000 or later."""
    if call.tool != "run_model" or not call.ok:
        return None
    edits = saved + ((call.result.get("provenance") or {}).get("edits") or [])
    clock = {e["property"]: str(e["to"]) for e in edits if str(e.get("target", "")).endswith(".Clock")}
    starts, ends = [clock.get("Start", "0001")], [clock.get("End", "9999")]
    factors = _factors(call)
    # A factor can change the clock too. If factors are changed one at a time, the model's own value also runs.
    crossed = _crossed(call) or len(factors) == 1
    for f in factors:
        path, _, values = str(f.get("spec") or "").partition("=")
        path = (path or str(f.get("path") or "")).strip().lower()
        levels = [v.strip() for v in values.split(",")] if values else [str(v) for v in f.get("values") or []]
        if path.endswith("[clock].start") or path.endswith("clock.start"):
            starts = levels if crossed else starts + levels
        elif path.endswith("[clock].end") or path.endswith("clock.end"):
            ends = levels if crossed else ends + levels
    first, last = ([int(m[0]) for v in vs if (m := re.search(r"\d{4}", v))] for vs in (starts, ends))
    return min(first, default=1), max(last, default=9999)


def _crossed(call: Call) -> bool:
    # Some clients send text or 0, and the server reads all of these as false.
    return str(call.args.get("permutation")).lower() not in ("false", "0", "no", "off", "n", "f")


def _factors(call: Call) -> list[dict[str, Any]]:
    return _listed(call.args.get("factors"))


def _listed(value: Any) -> list[Any]:
    """A list argument. Some clients send it as text. Blank text or "null" means it was left out."""
    if isinstance(value, str):
        value = json.loads(value) if value.strip() else None
    return value or []


# The stand-in's words for a factor whose path isn't in the model. It says so before it runs any treatment.
_NO_SUCH_PATH = re.compile(r"Cannot find (model|property): ")


def simulations(call: Call) -> int:
    """How many treatments a call simulated. A run that started and then failed counts too, but a
    call turned away before running anything doesn't."""
    error = str(call.result.get("error", ""))
    if not call.ok and (not error.startswith("APSIM run failed")
                        or (call.args.get("factors") and _NO_SUCH_PATH.search(error))):
        return 0
    if call.tool == "run_points":
        return len(_listed(call.args.get("points")))
    if call.tool != "run_model":
        return 0
    factors, each = _factors(call), _crossed(call)
    total = 1 if each or not factors else 0
    for f in factors:
        n = _levels(f)
        total = total * n if each else total + n
    return max(1, total)


def _levels(factor: Any) -> int:
    """The number of values, whether they come as a list, as text, or as 'start to end step size'."""
    from apsim_mcp.primitives import _count_levels

    text = str(factor.get("spec") or "").partition("=")[2] or ", ".join(
        str(v) for v in factor.get("values") or [])
    return max(1, _count_levels(text.split(","))[0])


def _counts(call: Call, needs: str) -> bool:
    """Listing a model's nodes is not reading a setting, so inspect only counts with a path."""
    return call.ok and call.tool in needs.split("|") and (
        call.tool != "inspect" or bool(call.args.get("path")))


async def verify_files(case: Case, answer: dict[str, Any] | None, want: dict[str, Any], engine: str,
                       workdir: Path) -> list[Outcome]:
    """What the eval's ``verify`` finds. A server that won't start raises: that is our fault, not
    the attempt's, so it must not be scored."""
    if case.verify is None:
        return []
    async with connect(engine, workdir) as tools:
        try:
            return await case.verify(tools, answer or {}, want)
        # A bad answer or file fails this attempt. Anything else, such as a server that died, raises.
        except (ToolError, LookupError, TypeError, ValueError, AttributeError, OSError, OverflowError) as e:
            return [("the answer can be checked", False, f"{type(e).__name__}: {e}"[:300])]
