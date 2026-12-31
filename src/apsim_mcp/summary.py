"""Domain-neutral per-column summary statistics for APSIM output variables.

Pure (stdlib only) so it is fully testable without the engine. The percentile uses
linear interpolation between order statistics (the numpy 'linear' / type-7 convention),
so results match numpy.percentile without the dependency.
"""

from __future__ import annotations

import datetime as _dt
import math
from collections.abc import Sequence
from typing import Any

from .models import ColumnStat


def percentile(sorted_vals: Sequence[float], p: float) -> float:
    """Linear-interpolation percentile. ``sorted_vals`` must be ascending."""
    if not sorted_vals:
        raise ValueError("percentile of empty sequence")
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    rank = (p / 100.0) * (n - 1)
    lo = int(rank)
    hi = min(lo + 1, n - 1)
    frac = rank - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def is_missing(v: Any) -> bool:
    """True for None, NaN, pandas NaT / NA and numpy NaT. Never raises."""
    if v is None:
        return True
    if type(v).__name__ in ("NaTType", "NAType"):
        return True
    if isinstance(v, (str, bytes, bool, int)):
        return False
    try:
        return bool(v != v)  # NaN and NaT are not equal to themselves
    except Exception:
        return False


def date_text(v: Any) -> str:
    """A date or datetime as text: 'YYYY-MM-DD' when the time is midnight, else ISO 8601."""
    if isinstance(v, _dt.datetime):
        if (v.hour, v.minute, v.second, v.microsecond) == (0, 0, 0, 0) and not getattr(
                v, "nanosecond", 0):
            return v.date().isoformat()
        return v.isoformat()
    return v.isoformat()


def _as_number(v: Any):
    """float(v) for numbers and numeric text, else None."""
    if isinstance(v, (_dt.date, _dt.time, _dt.timedelta)):
        return None
    try:
        return float(v)
    except (TypeError, ValueError, OverflowError):
        return None


def _clean(values: Sequence) -> list[float]:
    """Drop missing and non-finite values, coerce the rest to float."""
    out: list[float] = []
    for v in values:
        if is_missing(v):
            continue
        f = _as_number(v)
        if f is None or not math.isfinite(f):
            continue
        out.append(f)
    return out


def column_stats(column: str, values: Sequence, round_to: int = 4) -> ColumnStat:
    """Per-column summary for ANY output variable.

    Numbers (and text that reads as numbers) get min, p10, p50, mean, p90 and max; inf
    values are counted in ``n_infinite`` and left out. Dates get first/last. Text gets the
    count of distinct values. ``n_missing`` only counts real gaps (None, NaN, NaT), so a
    text or date column is never reported as missing. No number is ever made up."""
    vals = list(values)
    present = [v for v in vals if not is_missing(v)]
    n_missing = len(vals) - len(present)
    if not present:
        return ColumnStat(column=column, n=0, n_missing=n_missing, kind="empty")

    nums = [_as_number(v) for v in present]
    if all(f is not None for f in nums):
        finite = sorted(f for f in nums if math.isfinite(f))
        n_inf = sum(1 for f in nums if math.isinf(f))
        n_missing += len(nums) - len(finite) - n_inf  # text such as "nan"
        if not finite:
            return ColumnStat(column=column, n=0, n_missing=n_missing, n_infinite=n_inf)
        n = len(finite)

        def r(x: float) -> float:
            # Below 1, keep significant digits: 0.00003 kg/ha of N2O must not read as 0.
            if abs(x) < 1e-12:
                return 0.0  # rounding noise
            return round(x, round_to) if abs(x) >= 1 else float(f"{x:.{max(round_to, 1)}g}")

        return ColumnStat(
            column=column, n=n, n_missing=n_missing,
            min=r(finite[0]), p10=r(percentile(finite, 10)), p50=r(percentile(finite, 50)),
            mean=r(math.fsum(finite) / n), p90=r(percentile(finite, 90)), max=r(finite[-1]),
            n_infinite=n_inf or None,
        )

    if all(isinstance(v, _dt.date) for v in present):
        try:
            ordered = sorted(present)
            first, last = date_text(ordered[0]), date_text(ordered[-1])
        except TypeError:  # dates mixed with datetimes do not compare
            texts = sorted(date_text(v) for v in present)
            first, last = texts[0], texts[-1]
        return ColumnStat(column=column, n=len(present), n_missing=n_missing, kind="date",
                          first=first, last=last, n_unique=len({date_text(v) for v in present}))

    return ColumnStat(column=column, n=len(present), n_missing=n_missing, kind="text",
                      n_unique=len({str(v) for v in present}))
