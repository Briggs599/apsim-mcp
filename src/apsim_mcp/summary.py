"""Domain-neutral per-column summary statistics for APSIM output variables.

Pure (stdlib only) so it is fully testable without the engine. The percentile uses
linear interpolation between order statistics (the numpy 'linear' / type-7 convention),
so results match numpy.percentile without the dependency.
"""

from __future__ import annotations

from collections.abc import Sequence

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


def _clean(values: Sequence) -> list[float]:
    """Drop None and NaN, coerce to float. NaN != NaN is the NaN test."""
    out: list[float] = []
    for v in values:
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != f:  # NaN
            continue
        out.append(f)
    return out


def column_stats(column: str, values: Sequence, round_to: int = 4) -> ColumnStat:
    """Domain-neutral per-column summary for ANY numeric output variable. Non-numeric or
    all-missing columns return n=0 with None stats but an honest ``n_missing`` count —
    never a fabricated number."""
    vals = list(values)
    clean = _clean(vals)
    if not clean:
        return ColumnStat(column=column, n=0, n_missing=len(vals))
    s = sorted(clean)
    n = len(s)
    r = lambda x: round(x, round_to)  # noqa: E731
    return ColumnStat(
        column=column, n=n, n_missing=len(vals) - n,
        min=r(s[0]), p10=r(percentile(s, 10)), p50=r(percentile(s, 50)),
        mean=r(sum(s) / n), p90=r(percentile(s, 90)), max=r(s[-1]),
    )
