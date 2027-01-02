"""Small pure helpers for APSIM .met weather files.

No engine and no pandas: plain text in, plain text out, so they are easy to test.

APSIM reads two header constants from a .met file:

* ``tav``: annual average ambient temperature (oC).
* ``amp``: annual amplitude in mean monthly temperature (oC), the warmest monthly
  mean minus the coldest.

Both feed APSIM's soil temperature model. apsimNGpy 1.5.6 writes ``amp`` as the mean
daily range (mean maxt minus mean mint), which is a different quantity and is usually
several degrees off. :func:`fix_tav_amp` recomputes both values the way APSIM does
(``Models/Climate/Weather.cs``, ``ProcessMonthlyTAVAMP``) and rewrites the header lines.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from typing import Optional

# Values at or below this are fill codes (NASA POWER uses -999), not temperatures.
_FILL_FLOOR = -99.0

_TAV_RE = re.compile(r"^\s*tav\s*=", re.IGNORECASE)
_AMP_RE = re.compile(r"^\s*amp\s*=", re.IGNORECASE)


def _num(tok: str) -> Optional[float]:
    try:
        v = float(tok)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v <= _FILL_FLOOR:
        return None
    return v


def _find_columns(lines: list[str]) -> Optional[tuple[int, list[str]]]:
    """Index and lower-case names of the column header line (the first line naming
    both ``maxt`` and ``mint``). None if there is none."""
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith(("!", "[")) or "=" in s:
            continue
        cols = s.lower().split()
        if "maxt" in cols and "mint" in cols:
            return i, cols
    return None


def _row_date(cols: list[str], toks: list[str]) -> Optional[_dt.date]:
    try:
        if "year" in cols and "day" in cols:
            year = int(float(toks[cols.index("year")]))
            doy = int(float(toks[cols.index("day")]))
            return _dt.date(year, 1, 1) + _dt.timedelta(days=doy - 1)
        if "date" in cols:
            return _dt.date.fromisoformat(toks[cols.index("date")][:10])
    except (ValueError, IndexError, OverflowError):
        return None
    return None


def monthly_means(text: str) -> dict[tuple[int, int], float]:
    """Mean of (maxt + mint) / 2 for each (year, month) in a .met file's data.

    Days with a missing or fill value (NaN, -999) are skipped."""
    lines = text.splitlines()
    found = _find_columns(lines)
    if found is None:
        return {}
    head, cols = found
    imax, imin = cols.index("maxt"), cols.index("mint")
    sums: dict[tuple[int, int], float] = {}
    days: dict[tuple[int, int], int] = {}
    for line in lines[head + 1:]:
        s = line.strip()
        if not s or s.startswith(("!", "(")):
            continue
        toks = s.split()
        if len(toks) <= max(imax, imin):
            continue
        d = _row_date(cols, toks)
        hi, lo = _num(toks[imax]), _num(toks[imin])
        if d is None or hi is None or lo is None:
            continue
        key = (d.year, d.month)
        sums[key] = sums.get(key, 0.0) + (hi + lo) / 2.0
        days[key] = days.get(key, 0) + 1
    return {k: sums[k] / days[k] for k in sums}


def compute_tav_amp(text: str) -> Optional[tuple[float, float]]:
    """``(tav, amp)`` for a .met file, following APSIM's definitions.

    For each year that has all 12 months: tav_y is the mean of the 12 monthly means and
    amp_y is the warmest monthly mean minus the coldest. tav and amp are the averages of
    tav_y and amp_y over those years. With no complete year, the long-term mean of each
    calendar month is used instead (needs all 12 months). None if that is not possible.
    """
    mm = monthly_means(text)
    if not mm:
        return None
    by_year: dict[int, dict[int, float]] = {}
    for (y, m), v in mm.items():
        by_year.setdefault(y, {})[m] = v
    full = [months for months in by_year.values() if len(months) == 12]
    if full:
        tavs = [sum(ms.values()) / 12.0 for ms in full]
        amps = [max(ms.values()) - min(ms.values()) for ms in full]
        return sum(tavs) / len(tavs), sum(amps) / len(amps)
    pooled: dict[int, list[float]] = {}
    for (_, m), v in mm.items():
        pooled.setdefault(m, []).append(v)
    if len(pooled) < 12:
        return None
    clim = [sum(vs) / len(vs) for vs in pooled.values()]
    return sum(clim) / 12.0, max(clim) - min(clim)


def year_range(text: str) -> Optional[tuple[int, int]]:
    """First and last year with data in a .met file, or None."""
    years = [y for (y, _) in monthly_means(text)]
    return (min(years), max(years)) if years else None


def day_range(path: str) -> Optional[tuple[_dt.date, _dt.date]]:
    """First and last day in a .met file, or None."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    found = _find_columns(lines)
    if found is None:
        return None
    days = [d for ln in lines[found[0] + 1:] if (d := _row_date(found[1], ln.split()))]
    return (min(days), max(days)) if days else None


def fix_tav_amp(text: str) -> tuple[str, Optional[float], Optional[float]]:
    """Recompute ``tav`` and ``amp`` and write them into the header.

    Existing ``tav =`` / ``amp =`` lines above the column header are replaced; missing
    ones are inserted just above it. Returns ``(new_text, tav, amp)``. If the values
    cannot be computed the text comes back unchanged with ``(None, None)``.
    """
    res = compute_tav_amp(text)
    found = _find_columns(text.splitlines())
    if res is None or found is None:
        return text, None, None
    tav, amp = round(res[0], 2), round(res[1], 2)
    tav_line = f"tav = {tav:.2f} (oC) ! annual average ambient temperature"
    amp_line = f"amp = {amp:.2f} (oC) ! annual amplitude in mean monthly temperature"

    lines = text.splitlines(keepends=True)
    head = found[0]
    nl = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    out: list[str] = []
    seen_tav = seen_amp = False
    for i, line in enumerate(lines):
        if i < head and _TAV_RE.match(line):
            if not seen_tav:
                out.append(tav_line + nl)
            seen_tav = True
            continue
        if i < head and _AMP_RE.match(line):
            if not seen_amp:
                out.append(amp_line + nl)
            seen_amp = True
            continue
        if i == head:
            if not seen_tav:
                out.append(tav_line + nl)
            if not seen_amp:
                out.append(amp_line + nl)
        out.append(line)
    return "".join(out), tav, amp


def fix_tav_amp_file(path: str) -> tuple[Optional[float], Optional[float]]:
    """Apply :func:`fix_tav_amp` to a file in place. Returns ``(tav, amp)``; ``(None,
    None)`` means the file was left as it was."""
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        text = f.read()
    new, tav, amp = fix_tav_amp(text)
    if tav is not None and new != text:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(new)
    return tav, amp


def has_weather_columns(text: str) -> bool:
    """True if the header row names radn, maxt, mint and rain. APSIM can't run without them."""
    return any({"radn", "maxt", "mint", "rain"} <= set(line.split("!")[0].lower().split())
               for line in text.splitlines()[:200])


def fill_value_days(path: str, years: Optional[tuple[int, int]] = None) -> dict[str, int]:
    """Days on which radn, maxt, mint or rain holds a no-data value (NaN, or -99 or below), in
    ``years`` (first, last) if given."""
    names: list[str] = []
    out: dict[str, int] = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split("!")[0].split()
            if not names:
                low = [p.lower() for p in parts]
                if "radn" in low and "maxt" in low:
                    names = low
                continue
            row = dict(zip(names, parts, strict=False))
            year = row.get("year") or row.get("date", "")[:4]
            if years and year.isdigit() and not years[0] <= int(year) <= years[1]:
                continue
            for name, text in row.items():
                if name in ("radn", "maxt", "mint", "rain"):
                    try:
                        if not float(text) > -99:  # also true for NaN
                            out[name] = out.get(name, 0) + 1
                    except ValueError:
                        pass
    return out
