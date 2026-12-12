"""Turn engine exceptions into short messages that keep the root cause.

APSIM failures reach us as one long string: apsimNGpy wraps the Models process output as
"APSIM failed with exit code N / STDERR: ... / STDOUT: ...", and the .NET exception that
explains the failure sits near the end, under a wall of stack frames. Cutting that string
to its first few hundred characters loses the cause. ``format_error`` puts the innermost
exception message first, drops .NET stack-frame lines, and keeps both the head and the
tail of what is left, within a size limit.

Pure string handling, no engine import, so it is unit-tested directly.
"""

from __future__ import annotations

import re
from typing import Optional

# "System.Exception: msg", " ---> Models.Core.ApsimXException: msg", "ValueError: msg".
_EXC_LINE = re.compile(
    r"^\s*(?:--->\s*)?(?P<type>(?:[A-Za-z_]\w*\.)*\w*(?:Exception|Error))"
    r":\s*(?P<msg>\S.*)$"
)
_FRAME_LINE = re.compile(r"^\s+at \S")
_END_INNER = "--- End of inner exception stack trace ---"


def _nested_cause(text: str) -> Optional[str]:
    """The innermost .NET exception in ``text``, if it has nested ones.

    .NET prints nested exceptions as ``Outer: msg`` then `` ---> Inner: msg`` lines, so the
    last ``--->`` line before the first "End of inner exception" marker is the innermost."""
    lines = text.splitlines()
    end = next((i for i, ln in enumerate(lines) if _END_INNER in ln), len(lines))
    inner = [ln for ln in lines[:end] if "--->" in ln and _EXC_LINE.match(ln)]
    return inner[-1].strip().removeprefix("--->").strip() if inner else None


def root_cause(text: str) -> Optional[str]:
    """The innermost exception line in ``text``, or None if there is none. With no nested
    ``--->`` lines, the first exception line is the best guess."""
    nested = _nested_cause(text)
    if nested:
        return nested
    for ln in text.splitlines():
        m = _EXC_LINE.match(ln)
        if m:
            return f"{m.group('type')}: {m.group('msg').strip()}"
    return None


def _innermost_python(e: BaseException) -> BaseException:
    """Follow ``raise ... from`` / implicit context to the first exception raised."""
    seen = {id(e)}
    cur = e
    while True:
        nxt = cur.__cause__ or cur.__context__
        if nxt is None or id(nxt) in seen:
            return cur
        seen.add(id(nxt))
        cur = nxt


def _clip(text: str, limit: int) -> str:
    """Keep the head and the tail of ``text`` within ``limit`` characters. The tail gets
    the larger share because APSIM puts the exception at the end of its output."""
    if len(text) <= limit:
        return text
    marker = "\n[... {n} characters cut ...]\n"
    room = max(0, limit - len(marker.format(n=len(text))))
    head = room // 3
    tail = room - head
    cut = len(text) - head - tail
    return text[:head] + marker.format(n=cut) + (text[-tail:] if tail else "")


def format_error(e: BaseException, limit: int = 1500) -> str:
    """A readable message for ``e`` of at most about ``limit`` characters.

    Layout: the root cause on the first line (when one can be found and it is not already
    the first line), then the full message with .NET stack frames dropped, clipped to keep
    its head and tail."""
    text = f"{type(e).__name__}: {e}".strip()
    inner = _innermost_python(e)
    if inner is not e:
        text = f"{text}\n(caused by {type(inner).__name__}: {inner})"

    kept: list[str] = []
    n_frames = 0
    for ln in text.splitlines():
        if _FRAME_LINE.match(ln) or _END_INNER in ln:
            n_frames += 1
            continue
        if ln.strip():
            kept.append(ln.rstrip())
    body = "\n".join(kept)
    if n_frames:
        body += f"\n[{n_frames} stack-frame lines dropped]"

    cause = _nested_cause(text)
    if cause is None and inner is not e:
        cause = f"{type(inner).__name__}: {inner}"
    if cause is None:
        cause = root_cause(text)
    first = kept[0] if kept else ""
    if cause and cause.strip() != first.strip():
        head = f"Root cause: {cause[: max(80, limit // 3)]}\n"
        return head + _clip(body, max(200, limit - len(head)))
    return _clip(body, limit)


def is_timeout(e: BaseException) -> bool:
    """True if ``e`` reports a run that hit its time limit (apsimNGpy raises
    "APSIM execution exceeded timeout (Ns)")."""
    import subprocess

    return isinstance(e, (subprocess.TimeoutExpired, TimeoutError)) or "exceeded timeout" in str(e)
