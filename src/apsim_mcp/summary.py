"""Turn per-year APSIM yields into a P10/P50/P90 distribution.

Pure (stdlib only) so it is fully testable without the engine. The percentile
uses linear interpolation between order statistics (the numpy 'linear' /
type-7 convention), so results match numpy.percentile without the dependency.

Decile convention (Australian grain framing), stated explicitly to the user:
  P10 = 10th percentile  -> a poor year  (decile ~1; exceeded in ~90% of years)
  P50 = 50th percentile  -> median year  (decile ~5)
  P90 = 90th percentile  -> a good year  (decile ~9; exceeded in ~10% of years)
"""

from __future__ import annotations

from typing import Optional, Sequence

from .models import ColumnStat, YieldDistribution

DECILE_NOTE = (
    "P10 = poor year (10th percentile, exceeded in ~90% of years); "
    "P50 = median; P90 = good year (90th percentile). "
    "Spread reflects climate-year variability, not model error."
)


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


def summarize_distribution(
    values: Sequence, unit: str = "t/ha"
) -> Optional[YieldDistribution]:
    """Summarize per-year yields. Returns None if there is nothing valid to
    summarize — callers MUST treat None as fail-closed and fabricate nothing."""
    clean = _clean(values)
    if not clean:
        return None
    s = sorted(clean)
    n = len(s)
    note = DECILE_NOTE
    if n < 10:
        note += (
            f" NOTE: only {n} climate year(s) available — the distribution is "
            "under-sampled; treat percentiles as indicative only."
        )
    return YieldDistribution(
        p10=round(percentile(s, 10), 3),
        p50=round(percentile(s, 50), 3),
        p90=round(percentile(s, 90), 3),
        unit=unit,
        n_years=n,
        mean=round(sum(s) / n, 3),
        min=round(s[0], 3),
        max=round(s[-1], 3),
        decile_note=note,
    )


def column_stats(column: str, values: Sequence, round_to: int = 4) -> ColumnStat:
    """Domain-neutral per-column summary for ANY numeric output variable, reusing the
    same ``percentile`` math as the grain distribution but with NO decile framing (that
    is grain-specific). Non-numeric or all-missing columns return n=0 with None stats but
    an honest ``n_missing`` count — never a fabricated number."""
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
