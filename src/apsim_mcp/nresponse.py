"""Nitrogen response analysis for an N-rate factorial.

Answers "how much N should I put on?" from simulated yields at several N rates over
several seasons. For each season, and for all seasons pooled, it fits two standard
response curves:

* linear-plateau: yield rises in a straight line, then stays flat;
* quadratic-plateau: yield rises along a curve that flattens, then stays flat.

Each season, and the pooled data, uses whichever of the two fits better. In a season where
yield falls at high N, the best tested rate is used instead of a curve.

The rate where the curve reaches its plateau is the agronomic optimum. With a grain
price ($/t) and an N price ($/kg N) it also finds the economic optimum N rate (EONR):
the rate where the value of the last kg of N in extra grain equals the price of that
kg of N. It then shows, rate by rate, how yield and margin spread across seasons and
how often the next rate step paid for itself.

Pure Python (stdlib only), so it runs and is tested without the engine, pandas or
numpy. Each curve is linear in its two coefficients once the join point is fixed, so
the fit is a closed-form least-squares solve inside a 1-D search over the join point.

Units: N rates in kg N/ha and yields in kg/ha (APSIM's crop ``Yield`` unit). Margin is
grain income minus N cost, in $/ha; no other costs are included.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Optional

from .summary import percentile

MODELS = ("linear_plateau", "quadratic_plateau")
_GRID = 200          # coarse grid steps over the rate range before refining the join point
_REACH = 3  # how far past the lowest rate a quadratic join may lie, in rate ranges
_REFINE_ITERS = 60   # golden-section steps on the best grid bracket
_MAX_GROUPS = 12     # cap on `by` groups returned in one call
_MAX_ROWS_PER_CELL = 40  # more rows than this per season and rate means a daily report
_FLAT_SHARE = 0.01   # a season's yields all within this share of its best: "no response"
_FALL_SHARE = 0.1    # top-rate yield this far below the season's best: "yield fell at higher N"


@dataclass
class NResponseResult:
    """What ``n_response`` returns. ``groups`` holds one analysis per ``by`` group (a
    single entry when ``by`` is not set). ``caveats`` is 2-3 plain sentences to pass on
    with the numbers."""

    ok: bool
    session_id: Optional[str] = None
    table: str = "Report"
    rate_column: Optional[str] = None
    yield_column: Optional[str] = None
    season_column: Optional[str] = None
    by: list[str] = field(default_factory=list)
    prices: Optional[dict[str, float]] = None
    units: dict[str, str] = field(default_factory=dict)
    groups: list[dict[str, Any]] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    provenance: Optional[dict[str, Any]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# curve fitting
# ---------------------------------------------------------------------------
@dataclass
class CurveFit:
    """A fitted plateau curve: ``yield = plateau - slope * g(join - rate)`` below the join
    and ``plateau`` above it, with ``g(d) = d`` (linear) or ``d**2`` (quadratic). For
    linear-plateau ``slope`` is kg grain per kg N; for quadratic-plateau it is the
    curvature (kg grain per (kg N)^2)."""

    model: str
    plateau: float
    slope: float
    join: float
    lo: float
    hi: float
    sse: float
    sst: float
    n: int
    second: Optional[float] = None  # the second highest tested rate

    @property
    def responds(self) -> bool:
        return self.slope > 1e-9 and self.join > self.lo + 1e-9

    @property
    def reached(self) -> bool:
        """True when at least two tested rates sit on the plateau. With only the top rate on
        it, the data can't tell a plateau from a yield that is still rising."""
        last = self.hi if self.second is None else self.second
        return (not self.responds) or self.join <= last + 0.005 * (self.hi - self.lo)

    @property
    def r2(self) -> Optional[float]:
        return None if self.sst <= 0 else 1.0 - self.sse / self.sst

    @property
    def rmse(self) -> float:
        return math.sqrt(self.sse / self.n) if self.n else 0.0

    def predict(self, x: float) -> float:
        d = max(self.join - x, 0.0)
        return self.plateau - self.slope * (d if self.model == "linear_plateau" else d * d)

    def agronomic_optimum(self) -> float:
        """The join, or the top tested rate when the fitted join is above it."""
        return min(self.join, self.hi) if self.responds else self.lo

    def eonr(self, grain_price_t: float, n_price_kg: float) -> float:
        """Rate where the marginal grain value equals the N price, kept inside the tested
        rates. ``grain_price_t`` is $/t; yields are kg/ha."""
        if not self.responds:
            return self.lo
        pg = grain_price_t / 1000.0  # $/kg grain
        if self.model == "linear_plateau":
            return min(self.join, self.hi) if self.slope * pg > n_price_kg else self.lo
        x = self.join - n_price_kg / (2.0 * self.slope * pg)
        return max(self.lo, min(self.join, self.hi, x))

    def to_dict(self, prices: Optional[tuple[float, float]] = None) -> dict[str, Any]:
        out = {
            "model": self.model,
            "agronomic_optimum": _r(self.agronomic_optimum(), 1),
            "plateau_yield": _r(self.plateau, 0),
            "slope": _r(self.slope, 4 if self.model == "quadratic_plateau" else 2),
            "plateau_reached": self.reached,
            "responds_to_n": self.responds,
            "r2": _r(self.r2, 3),
            "rmse": _r(self.rmse, 0),
            "n_points": self.n,
        }
        if prices:
            out["eonr"] = _r(self.eonr(*prices), 1)
        return out


def _at_top(optimum: float, lo: float, hi: float) -> bool:
    """True when the curve is still climbing at the top tested rate."""
    return optimum >= hi - 0.005 * (hi - lo)


def _solve_at(model: str, xs: Sequence[float], ys: Sequence[float], join: float
              ) -> tuple[float, float, float]:
    """Least squares for plateau and slope with the join fixed. Slope is held >= 0 (yield
    does not fall below the plateau as N is added, by construction). Returns
    (sse, plateau, slope)."""
    if model == "linear_plateau":
        zs = [max(join - x, 0.0) for x in xs]
    else:
        zs = [max(join - x, 0.0) ** 2 for x in xs]
    n = len(xs)
    zbar = sum(zs) / n
    ybar = sum(ys) / n
    szz = sum((z - zbar) ** 2 for z in zs)
    szy = sum((z - zbar) * (y - ybar) for z, y in zip(zs, ys, strict=True))
    slope = -szy / szz if szz > 0 else 0.0
    if slope <= 0:
        slope, plateau = 0.0, ybar
    else:
        plateau = ybar + slope * zbar
    sse = sum((y - (plateau - slope * z)) ** 2 for z, y in zip(zs, ys, strict=True))
    return sse, plateau, slope


def fit_curve(model: str, xs: Sequence[float], ys: Sequence[float]) -> Optional[CurveFit]:
    """Fit a linear-plateau or quadratic-plateau curve by least squares. The join point is
    searched over a grid, then refined with a golden-section search. A linear-plateau join
    stays inside the tested rates. A quadratic-plateau join may lie above them: forced inside,
    the curve would be flat by the top rate even when yield is still climbing there.
    Returns None when there are fewer than 3 distinct rates."""
    if model not in MODELS:
        raise ValueError(f"unknown model {model!r}")
    xs = [float(x) for x in xs]
    ys = [float(y) for y in ys]
    if len(set(xs)) < 3:
        return None
    lo, hi = min(xs), max(xs)
    ybar = sum(ys) / len(ys)
    sst = sum((y - ybar) ** 2 for y in ys)

    def sse(j: float) -> float:
        return _solve_at(model, xs, ys, j)[0]

    # When few rates sit below the join, a range of joins can fit equally well (one point
    # below the join pins the plateau but not the slope). Ties go to the larger join: the
    # lowest tested rate shown to be on the plateau, not an untested rate just above zero.
    tol = 1e-9 * max(sst, 1.0)
    n_grid = _GRID * (_REACH if model == "quadratic_plateau" else 1)
    step = (hi - lo) / _GRID
    grid = [lo + i * step for i in range(n_grid + 1)]
    vals = [sse(j) for j in grid]
    v_min = min(vals)
    best = max(i for i in range(len(grid)) if vals[i] <= v_min + tol)
    a = grid[max(best - 1, 0)]
    b = grid[min(best + 1, n_grid)]
    # golden-section search inside the bracket around the best grid point
    g = (math.sqrt(5) - 1) / 2
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = sse(c), sse(d)
    for _ in range(_REFINE_ITERS):
        if fc <= fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = sse(c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = sse(d)
    cands = [(vals[best], grid[best]), (fc, c), (fd, d)]
    c_min = min(t[0] for t in cands)
    join = max(t[1] for t in cands if t[0] <= c_min + tol)
    s_best, plateau, slope = _solve_at(model, xs, ys, join)
    if slope <= 0:
        join, plateau, slope = lo, ybar, 0.0
        s_best = sst
    return CurveFit(model=model, plateau=plateau, slope=slope, join=join, lo=lo, hi=hi,
                    sse=s_best, sst=sst, n=len(xs), second=sorted(set(xs))[-2])


def _best_model(fits: dict[str, CurveFit], tie: str) -> str:
    """The curve with the smaller error. When both fit equally well, rounding aside, it is
    ``tie``: with 3 rates both curves can pass through every point."""
    tol = 1e-6 * max(1.0, *(f.sst for f in fits.values()))
    best = min(fits, key=lambda m: fits[m].sse)
    return tie if fits[tie].sse <= fits[best].sse + tol else best


# ---------------------------------------------------------------------------
# input handling
# ---------------------------------------------------------------------------
def _r(v: Optional[float], nd: int) -> Optional[float]:
    if v is None or (isinstance(v, float) and v != v):
        return None
    out = round(float(v), nd)
    return int(out) if nd == 0 else out


def _columns(frame: Any) -> tuple[list[str], Callable[[str], list]]:
    """Accept a pandas-like frame (``.columns`` + ``frame[c].tolist()``) or a dict of lists."""
    if isinstance(frame, dict):
        return [str(c) for c in frame], lambda c: list(frame[c])
    cols = [str(c) for c in frame.columns]
    return cols, lambda c: list(frame[c].tolist())


def _resolve(name: str, columns: list[str]) -> Optional[str]:
    if name in columns:
        return name
    low = {c.lower(): c for c in columns}
    return low.get(str(name).lower())


def _num(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(str(v).strip()) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f or math.isinf(f) else f


_YEAR_RE = re.compile(r"^\s*(\d{4})")


def _year_of(v: Any) -> Optional[int]:
    """Year from a date-like value: a datetime/Timestamp, '1990-11-17 00:00:00', '1990-11-17',
    or a plain year (1990, 1990.0, '1990')."""
    if v is None:
        return None
    y = getattr(v, "year", None)
    if isinstance(y, int):
        return y
    if isinstance(v, (int, float)):
        if v != v:
            return None
        return int(v) if float(v).is_integer() else None
    m = _YEAR_RE.match(str(v))
    return int(m.group(1)) if m else None


_DAY_RE = re.compile(r"^\s*\d{4}-(\d\d)-(\d\d)")


def _day_of(v: Any) -> Optional[int]:
    """Day of the year (1-366, 1 March always 61) from a date-like value, or None."""
    m = _DAY_RE.match(str(v))
    try:
        return date(2000, int(m[1]), int(m[2])).timetuple().tm_yday if m else None
    except ValueError:
        return None


def _seasons_over_new_year(dates: list, years: list) -> tuple[list, Optional[str]]:
    """Seasons for harvests that straddle 1 January. On calendar years, crops cut on 13 January
    and 9 December 1978 would be averaged into one season. When the harvest days run across
    New Year (at most 60 days between the last one of a year and the first one of the next)
    and leave at least half the year free, start the season after that free gap instead.
    Anything else keeps its calendar years. Returns (season per row, note or None)."""
    of_row = [_day_of(d) for d in dates]
    days = sorted({d for d in of_row if d is not None})
    if len(days) < 2 or days[0] + 366 - days[-1] > 60:
        return years, None
    gap, last, first = max((b - a, a, b) for a, b in zip(days, days[1:], strict=False))
    if gap < 183:
        return years, None
    seasons = [y - 1 if y is not None and d is not None and d < first else y
               for y, d in zip(years, of_row, strict=True)]
    start, end = (f"{x.day} {x:%B}" for x in (date(2000, 1, 1) + timedelta(n - 1)
                                              for n in (first, last)))
    return seasons, (f"Harvests run across 1 January ({start} to {end}), so a harvest after New "
                     "Year is counted in the season of the year before.")


def _plausible_years(vals: list) -> Optional[list[Optional[int]]]:
    ys = [_year_of(v) for v in vals]
    present = [y for y in ys if y is not None]
    if not present or len(present) < 0.9 * len(vals):
        return None
    if not all(1800 <= y <= 2300 for y in present):
        return None
    return ys


def find_season(columns: list[str], get: Callable[[str], list],
                skip: Sequence[str] = ()) -> tuple[Optional[str], Optional[list]]:
    """Pick the season column: a year-like column first (e.g. 'Year', 'harvest_year'), then
    a date column (e.g. 'Clock.Today', '*date*'). Returns (column, per-row years)."""
    pool = [c for c in columns if c not in skip]
    year_cols = sorted((c for c in pool if "year" in c.lower()),
                       key=lambda c: (c.lower() != "year", len(c)))
    date_cols = sorted((c for c in pool if c.lower().endswith("today") or "date" in c.lower()),
                       key=lambda c: not c.lower().endswith("today"))
    for c in year_cols + date_cols:
        ys = _plausible_years(get(c))
        if ys is not None:
            return c, ys
    return None, None


# ---------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------
def _pcts(vals: list[float], nd: int = 0) -> dict[str, Any]:
    s = sorted(vals)
    if not s:
        return {"p10": None, "p50": None, "p90": None}
    return {"p10": _r(percentile(s, 10), nd), "p50": _r(percentile(s, 50), nd),
            "p90": _r(percentile(s, 90), nd)}


def _fmt(v: Optional[float]) -> str:
    if v is None:
        return "-"
    return f"{v:,.0f}"


def _fmt_rate(r: float) -> str:
    return f"{r:g}"


def _kg(r: float) -> str:
    """A rate for prose, to the nearest whole kg."""
    return f"{round(r):d}"


def _seasons(n: int) -> str:
    return f"{n} season" + ("" if n == 1 else "s")


def _analyse_group(cells: dict[tuple[Any, float], list[float]],
                   prices: Optional[tuple[float, float]]) -> dict[str, Any]:
    """Analyse one group. ``cells`` maps (season, rate) -> yields; each cell is averaged."""
    means = {k: sum(v) / len(v) for k, v in cells.items()}
    rates = sorted({r for _, r in means})
    seasons = sorted({s for s, _ in means}, key=lambda s: (s is None, s))
    lo = rates[0]
    out: dict[str, Any] = {"rates": rates, "n_seasons": len(seasons),
                           "seasons": [s for s in seasons if s is not None]}
    group_max = max(means.values()) if means else 0.0

    # --- per-rate spread across seasons + next-step risk ---
    pg = prices[0] / 1000.0 if prices else None
    pn = prices[1] if prices else None
    table: list[dict[str, Any]] = []
    for i, r in enumerate(rates):
        ys = [means[(s, r)] for s in seasons if (s, r) in means]
        row: dict[str, Any] = {"rate": r, "n_seasons": len(ys), "yield_mean": _r(sum(ys) / len(ys), 0)}
        row.update({f"yield_{k}": v for k, v in _pcts(ys).items()})
        if prices:
            ms = [y * pg - r * pn for y in ys]
            row["margin_mean"] = _r(sum(ms) / len(ms), 0)
            row.update({f"margin_{k}": v for k, v in _pcts(ms).items()})
        if i + 1 < len(rates):
            nxt = rates[i + 1]
            pairs = [(means[(s, r)], means[(s, nxt)]) for s in seasons
                     if (s, r) in means and (s, nxt) in means]
            gains = [b - a for a, b in pairs]
            row["next_rate"] = nxt
            row["next_step_gain_p50"] = _pcts(gains)["p50"]
            row["next_step_gain_share"] = _r(sum(g > 0 for g in gains) / len(gains), 2) if gains else None
            if prices:
                cost = (nxt - r) * pn
                paid = [g * pg >= cost for g in gains]
                row["next_step_paid_share"] = _r(sum(paid) / len(paid), 2) if paid else None
        table.append(row)
    out["rate_table"] = table

    if len(rates) < 3:
        out["pooled"] = None
        out["per_season"] = []
        out["fit_note"] = (f"only {len(rates)} distinct rate(s); a response curve needs at "
                           "least 3, so no optimum is fitted.")
        return out

    # --- pooled fit over every season x rate cell ---
    xs = [r for (_, r) in means]
    ys = [means[k] for k in means]
    fits = {m: fit_curve(m, xs, ys) for m in MODELS}
    preferred = _best_model(fits, "quadratic_plateau")
    pf = fits[preferred]
    pooled: dict[str, Any] = {
        "preferred_model": preferred,
        "agronomic_optimum": _r(pf.agronomic_optimum(), 1),
        "plateau_reached": pf.reached,
        "fits": {m: fits[m].to_dict(prices) for m in MODELS},
    }
    if prices:
        pooled["eonr"] = _r(pf.eonr(*prices), 1)
        best = max(table, key=lambda row: (row["margin_mean"], -row["rate"]))
        pooled["best_tested_rate_by_mean_margin"] = best["rate"]
    pooled["r2_note"] = ("R² is over every season and rate, so it includes the year-to-year "
                         "yield differences that N cannot explain; a low value is normal.")
    out["pooled"] = pooled

    # --- per-season fits, each with the curve that fits that season better ---
    per: list[dict[str, Any]] = []
    for s in seasons:
        sx = [r for r in rates if (s, r) in means]
        sy = [means[(s, r)] for r in sx]
        entry: dict[str, Any] = {"season": s, "yield_at_lowest_rate": _r(sy[0], 0),
                                 "yield_max": _r(max(sy), 0)}
        failed = max(sy) <= 0 or (group_max > 0 and max(sy) < 0.01 * group_max)
        fell = max(sy) > 0 and sy[-1] < (1 - _FALL_SHARE) * max(sy)
        if failed:
            entry.update(response="crop failed", method="none", agronomic_optimum=lo)
            if prices:
                entry["eonr"] = lo
        elif fell:
            # A plateau curve cannot follow yield that drops at high N, so use the tested
            # rates directly: the best-yielding rate and the best-margin rate.
            best_y = max(zip(sy, [-x for x in sx], strict=True))
            entry.update(response="yield fell at higher N", method="best tested rate",
                         agronomic_optimum=-best_y[1])
            if prices:
                best_m = max((y * prices[0] / 1000.0 - x * prices[1], -x) for x, y in zip(sx, sy, strict=True))
                entry["eonr"] = -best_m[1]
        elif len(sx) < 3:
            entry.update(response="too few rates", method="none", agronomic_optimum=None)
        elif max(sy) - min(sy) < _FLAT_SHARE * max(sy):
            entry.update(response="no response", method="none", agronomic_optimum=sx[0])
            if prices:
                entry["eonr"] = sx[0]
        else:
            own = {m: fit_curve(m, sx, sy) for m in MODELS}
            model = _best_model(own, preferred)
            f = own[model]
            if not f.responds:
                entry["response"] = "no response"
            else:
                entry["response"] = (
                    "plateau" if f.reached else "still rising at top rate" if _at_top(f.join, f.lo, f.hi)
                    else "fit levels off between the top two rates")
            entry["method"] = model
            entry["agronomic_optimum"] = _r(f.agronomic_optimum(), 1)
            if prices:
                entry["eonr"] = _r(f.eonr(*prices), 1)
        per.append(entry)
    out["per_season"] = per

    opt = [e["agronomic_optimum"] for e in per if e.get("agronomic_optimum") is not None]
    spread: dict[str, Any] = {"agronomic_optimum": _pcts(opt, 1)}
    if prices:
        eo = [e["eonr"] for e in per if e.get("eonr") is not None]
        spread["eonr"] = _pcts(eo, 1)
    counts: dict[str, int] = {}
    for e in per:
        counts[e["response"]] = counts.get(e["response"], 0) + 1
    spread["response_counts"] = counts
    out["season_spread"] = spread
    return out


def _group_text(g: dict[str, Any], prices: Optional[tuple[float, float]]) -> str:
    """A small markdown table plus a headline line for one group."""
    head = ["N kg/ha", "Yield P10", "P50", "P90"]
    if prices:
        head += ["Margin P10 $/ha", "P50", "P90", "Next step paid"]
    else:
        head += ["Next step raised yield"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for row in g["rate_table"]:
        cells = [_fmt_rate(row["rate"]), _fmt(row["yield_p10"]), _fmt(row["yield_p50"]),
                 _fmt(row["yield_p90"])]
        if prices:
            share = row.get("next_step_paid_share")
            cells += [_fmt(row["margin_p10"]), _fmt(row["margin_p50"]), _fmt(row["margin_p90"])]
        else:
            share = row.get("next_step_gain_share")
        cells.append("-" if share is None else f"{share:.0%}")
        lines.append("| " + " | ".join(cells) + " |")
    p = g.get("pooled")
    if p:
        name = p["preferred_model"].replace("_", "-")
        opt = p["agronomic_optimum"]
        if p["plateau_reached"]:
            s = (f"Pooled over {_seasons(g['n_seasons'])}, yield levels off at about "
                 f"{_kg(opt)} kg N/ha ({name} fit).")
        elif not _at_top(opt, g["rates"][0], g["rates"][-1]):
            s = (f"Pooled over {_seasons(g['n_seasons'])}, the {name} fit levels off at about "
                 f"{_kg(opt)} kg N/ha. That is between the top two rates tested, so the optimum may "
                 "be higher: test a higher rate.")
        else:
            s = (f"Pooled over {_seasons(g['n_seasons'])}, yield was still rising at the top "
                 f"rate ({_kg(g['rates'][-1])} kg N/ha, {name} fit), so the optimum may be higher "
                 "than tested.")
        if prices:
            s += (f" At ${prices[0]:g}/t grain and ${prices[1]:.2f}/kg N the economic optimum "
                  f"(EONR) is about {_kg(p['eonr'])} kg N/ha; of the tested rates, "
                  f"{_fmt_rate(p['best_tested_rate_by_mean_margin'])} has the best mean margin.")
            sp = g["season_spread"]["eonr"]
            if g["n_seasons"] > 1:
                s += (f" Season by season the EONR was {_kg(sp['p10'])} (P10), "
                      f"{_kg(sp['p50'])} (P50) and {_kg(sp['p90'])} (P90) kg N/ha.")
        elif g["n_seasons"] > 1:
            sp = g["season_spread"]["agronomic_optimum"]
            s += (f" Season by season the optimum was {_kg(sp['p10'])} (P10), "
                  f"{_kg(sp['p50'])} (P50) and {_kg(sp['p90'])} (P90) kg N/ha.")
        low = g["rates"][0]
        if low > 0 and p["eonr" if prices else "agronomic_optimum"] <= low:
            s += (f" The pooled optimum is the lowest rate tested ({_fmt_rate(low)} kg N/ha), so the "
                  "real one may be lower: test lower rates, including 0.")
        lines += ["", s]
    elif g.get("fit_note"):
        lines += ["", "No curve fitted: " + g["fit_note"]]
    return "\n".join(lines)


def _caveats(groups: list[dict[str, Any]], prices: Optional[tuple[float, float]]) -> list[str]:
    seasons = sorted({s for g in groups for s in g["seasons"]})
    n = max((g["n_seasons"] for g in groups), default=0)
    out = ["These are APSIM model estimates for one soil, climate record and management set-up, "
           "not trial results; check them against local trials and soil N tests."]
    bad = max((sum(1 for e in g.get("per_season", [])
                   if e.get("response") in ("crop failed", "yield fell at higher N"))
               for g in groups), default=0)
    if not seasons:
        s = ("There is no year or date column, so all rows count as one season only and there is no "
             "spread across seasons. Add [Clock].Today to the report to see it.")
    elif n <= 1:
        s = ("Based on one season only, so there is no spread across seasons. Run several years "
             "to see how much the result changes between them.")
    else:
        span = (f" ({seasons[0]}-{seasons[-1]})"
                if seasons and all(isinstance(x, int) for x in seasons) else "")
        s = f"Based on {n} simulated seasons{span}"
        if bad:
            s += f", including {bad} where the crop failed or yield fell at higher N rates"
        s += "; a different run of years would shift the percentiles."
    out.append(s)
    if prices:
        out.append(f"Prices are the ones you gave (grain ${prices[0]:g}/t, N ${prices[1]:.2f}/kg N); "
                   "margin is grain income minus N cost only, with no other costs.")
    else:
        out.append("No prices were given, so only the agronomic optimum is shown; give grain_price "
                   "($/t) and n_price ($/kg N) to get the economic optimum (EONR) and margins.")
    return out


def analyse_frame(
    frame: Any, rate_column: str = "N", yield_column: str = "Yield",
    grain_price: Optional[float] = None, n_price: Optional[float] = None,
    by: Optional[Sequence[str]] = None,
) -> NResponseResult:
    """Run the N response analysis on a results frame (pandas-like, or a dict of lists).
    Fails closed with a reason on missing columns, non-numeric rates or too few rates."""
    units = {"rate": "kg N/ha", "yield": "kg/ha", "grain_price": "$/t",
             "n_price": "$/kg N", "margin": "$/ha (grain income minus N cost)"}
    res = NResponseResult(ok=False, units=units)
    if frame is None or not (isinstance(frame, dict) or hasattr(frame, "columns")):
        res.error = "no results table to analyse."
        return res
    columns, get = _columns(frame)

    rc, yc = _resolve(rate_column, columns), _resolve(yield_column, columns)
    missing = [n for n, c in ((rate_column, rc), (yield_column, yc)) if c is None]
    if missing:
        res.error = (f"column(s) not in the table: {missing}. Columns: {columns[:40]}"
                     + (" ..." if len(columns) > 40 else "")
                     + ". Set rate_column to the N factor's name and yield_column to the yield column.")
        return res
    res.rate_column, res.yield_column = rc, yc

    if isinstance(by, str):
        by = [by]
    by_cols: list[str] = []
    for b in by or []:
        bc = _resolve(b, columns)
        if bc is None:
            res.error = f"`by` column '{b}' is not in the table. Columns: {columns[:40]}"
            return res
        by_cols.append(bc)
    res.by = by_cols

    gp, np_ = _num(grain_price), _num(n_price)
    notes: list[str] = []
    prices: Optional[tuple[float, float]] = None
    if (grain_price is not None and (gp is None or gp <= 0)) or \
       (n_price is not None and (np_ is None or np_ <= 0)):
        res.error = "grain_price and n_price must be positive numbers ($/t and $/kg N)."
        return res
    if gp is not None and np_ is not None:
        prices = (gp, np_)
        res.prices = {"grain_price": gp, "n_price": np_}
    elif gp is not None or np_ is not None:
        notes.append("Only one price was given; both grain_price and n_price are needed for "
                     "the EONR and margins, so only agronomic results are shown.")

    raw_rates, raw_yields = get(rc), get(yc)
    season_col, season_vals = find_season(columns, get, skip=[rc, yc, *by_cols])
    res.season_column = season_col
    if season_col is None:
        notes.append("No year or date column found, so all rows are treated as one season.")
    else:
        # A year column can be the calendar year of the harvest too, as [Clock].Today.Year is.
        dates = season_col if "year" not in season_col.lower() else next(
            (c for c in columns if c.lower().endswith("today")
             and [_year_of(v) for v in get(c)] == season_vals), None)
        if dates is not None:
            season_vals, note = _seasons_over_new_year(get(dates), season_vals)
            if note:
                notes.append(note)
    by_vals = [get(b) for b in by_cols]

    bad_rates: list[Any] = []
    n_dropped = 0
    groups: dict[tuple, dict[tuple[Any, float], list[float]]] = {}
    for i, (rv, yv) in enumerate(zip(raw_rates, raw_yields, strict=True)):
        rate = _num(rv)
        if rate is None:
            if rv is not None and not (isinstance(rv, float) and rv != rv):
                bad_rates.append(rv)
            n_dropped += 1
            continue
        y = _num(yv)
        if y is None:
            n_dropped += 1
            continue
        if rate.is_integer():
            rate = int(rate)
        season = season_vals[i] if season_vals is not None else None
        key = tuple(_json_key(v[i]) for v in by_vals)
        groups.setdefault(key, {}).setdefault((season, rate), []).append(y)
    if bad_rates:
        res.error = (f"rate column '{rc}' has non-numeric values, e.g. {bad_rates[:5]}. "
                     "Point rate_column at the N factor column.")
        return res
    if not groups:
        res.error = f"no rows with both a numeric '{rc}' and '{yc}'."
        return res
    all_rates = sorted({r for cells in groups.values() for (_, r) in cells})
    if len(all_rates) < 2:
        res.error = (f"only one N rate ({_fmt_rate(all_rates[0])}) in '{rc}'. Run a factorial "
                     "with several N rates, e.g. 0, 40, 80, 120, 160 kg N/ha.")
        return res
    if all(y == 0 for cells in groups.values() for v in cells.values() for y in v):
        res.error = (f"every '{yc}' value is zero: the crop failed in every season, or "
                     "yield_column is not the grain yield.")
        return res
    if n_dropped:
        notes.append(f"{n_dropped} row(s) with a missing rate or yield were skipped.")
    if len(groups) > _MAX_GROUPS:
        res.error = (f"`by` makes {len(groups)} groups (max {_MAX_GROUPS}); "
                     "group by fewer columns.")
        return res

    biggest = max(len(v) for cells in groups.values() for v in cells.values())
    if biggest > _MAX_ROWS_PER_CELL:
        if season_col is None:
            res.error = (f"up to {biggest} rows per rate and no year or date column, so seasons can't "
                         "be told apart. Add [Clock].Today to the report and run again.")
            return res
        res.error = (f"up to {biggest} rows per season and rate: this looks like a daily report. "
                     "Use a report that writes one row per harvest (or set `table` to one).")
        return res
    if biggest > 1:
        notes.append(f"Up to {biggest} rows per season and rate were averaged (other factors, "
                     "simulations, or two crops in one year). Use `by` to keep a factor separate.")

    out_groups = []
    for key in sorted(groups, key=lambda k: tuple(str(x) for x in k)):
        g = _analyse_group(groups[key], prices)
        g["group"] = dict(zip(by_cols, key, strict=True)) if by_cols else None
        g["text"] = _group_text(g, prices)
        where = f" ({g['group']})" if g["group"] else ""
        counts = [(row["rate"], row["n_seasons"]) for row in g["rate_table"]]
        if len({n for _, n in counts}) > 1:
            notes.append(
                "Not every season has a yield at every rate" + where + ": "
                + ", ".join(f"{_fmt_rate(r)} kg N has {n}" for r, n in counts)
                + " seasons. The rates are averaged over different seasons, so the optimum and "
                "margins can be biased.")
        ym = [row["yield_mean"] for row in g["rate_table"]]
        if g.get("pooled") and max(ym) > 0 and ym[-1] < 0.9 * max(ym):
            notes.append(
                "Mean yield falls at the higher rates" + where + ". The fitted curves can't "
                "bend down, so go by the best tested rate, not the fitted optimum.")
        out_groups.append(g)

    all_y = sorted(y for cells in groups.values() for v in cells.values() for y in v)
    top = all_y[-1] if all_y else 0.0
    if 0 < top < 30:
        notes.append("Yields are all under 30, so they may be in t/ha. This tool assumes kg/ha; "
                     "point yield_column at a kg/ha column or the margins and EONR will be wrong.")
    if yc.lower().endswith(".wt"):
        notes.append(f"'{yc}' looks like an APSIM weight, which is in g/m2. This tool assumes "
                     "kg/ha: report the weight times 10, or the margins and EONR will be wrong.")
    if any(g.get("pooled") is None for g in out_groups):
        notes.append("A response curve needs at least 3 N rates; groups with fewer show the "
                      "rate table only.")

    res.ok = True
    res.groups = out_groups
    res.caveats = _caveats(out_groups, prices)
    res.notes = notes
    return res


def _json_key(v: Any) -> Any:
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        return None if v != v else (int(v) if v.is_integer() else v)
    if hasattr(v, "item"):
        try:
            return _json_key(v.item())
        except Exception:
            pass
    return str(v)
