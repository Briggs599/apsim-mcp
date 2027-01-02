"""Draw a chart of a results table and return it as PNG (or SVG) bytes.

Pure: it takes a pandas DataFrame and knows nothing about sessions or the engine.
matplotlib is a dependency of apsim-mcp. It is imported only
when a chart is drawn, through the object API (no pyplot, no global backend state), so
the rest of the package imports without it.

Chart kinds:

* ``line``: y over x, one line per group. x defaults to the date column (e.g. Clock.Today).
* ``box``: the spread of y in each group, with the median marked and labelled.
* ``scatter``: y against x, one colour per group.
* ``bar``: the mean of y in each group, with the value on each bar.
* ``cdf``: probability of exceeding each y value, one curve per group.
"""

from __future__ import annotations

import io
import math
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Optional, Union

from . import frames
from .engine import REINSTALL

KINDS = ("line", "box", "scatter", "bar", "cdf")
INSTALL_HINT = ('plot_output needs matplotlib and pandas, which install with apsim-mcp. '
                + REINSTALL)

# 1200 x 750 px.
_WIDTH_IN, _HEIGHT_IN, _DPI = 8.0, 5.0, 150
# More groups than this do not fit on one chart (boxes, bars or legend entries overlap).
MAX_GROUPS = 40
# matplotlib is not thread-safe, and the server runs tools on worker threads, so one chart is
# drawn at a time.
_RENDER_LOCK = threading.Lock()

# One palette for every chart. Categorical slots in a fixed order (chosen so neighbours stay
# apart under colour-vision deficiency); a blue ramp for more than eight ordered groups.
_SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
_RAMP = ["#b6d5f8", "#84b9f3", "#519ced", "#257de0", "#1b64be", "#0f4a96", "#0e3d7e"]
_INK = "#191919"        # titles, values
_INK_2 = "#666666"      # axis labels, notes
_RULE = "#b3b3b3"       # axis lines
_GRID = "#e6e6e6"       # gridlines

# Units for common APSIM report names, matched on the last dotted segment, case-insensitive.
# "Yield" is not here: it is a name the report's author picks, so it can be kg/ha or t/ha.
_UNITS_BY_NAME = {
    "wt": "g/m²",
    "lai": "m²/m²",
    "esw": "mm", "swmm": "mm", "rain": "mm", "drainage": "mm", "runoff": "mm",
    "irrigation": "mm", "es": "mm", "eo": "mm", "et": "mm",
    "maxt": "°C", "mint": "°C", "meant": "°C",
    "radn": "MJ/m²",
}
# Unit suffixes in snake_case column names, e.g. yield_kg_ha, grain_protein_pct.
_UNIT_SUFFIXES = [
    ("_kg_ha", "kg/ha"), ("_t_ha", "t/ha"), ("_g_m2", "g/m²"), ("_mm", "mm"),
    ("_pct", "%"), ("_percent", "%"), ("_degc", "°C"),
]


class PlotError(ValueError):
    """The request cannot be drawn (bad kind, missing column, no numeric data)."""


class PlotUnavailable(RuntimeError):
    """matplotlib or pandas is not installed."""


@dataclass
class Chart:
    """A drawn chart: image bytes by format plus what was plotted."""

    images: dict[str, bytes]
    kind: str
    title: str
    x: Optional[str]
    y: str
    group_by: list[str]
    n_points: int
    n_dropped: int
    groups: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# labels, sorting, column detection
# ---------------------------------------------------------------------------
def axis_label(col: str) -> str:
    """A readable axis label with units when known.

    'yield_kg_ha' -> 'Yield (kg/ha)', 'Yield' -> 'Yield' (its unit is not known),
    'Wheat.Grain.Wt' -> 'Wheat.Grain.Wt (g/m²)'. APSIM dotted names are kept as written."""
    name = str(col)
    low = name.lower()
    for suffix, unit in _UNIT_SUFFIXES:
        if low.endswith(suffix) and len(name) > len(suffix):
            base = name[: -len(suffix)]
            return f"{_tidy(base + '_')} ({unit})"
    unit = _UNITS_BY_NAME.get(low.rsplit(".", 1)[-1])
    if low.endswith("surfaceorganicmatter.wt"):
        unit = "kg/ha"       # plant organs are in g/m²
    shown = _tidy(name) if "." not in name else name
    return f"{shown} ({unit})" if unit else shown


def _tidy(name: str) -> str:
    """snake_case -> 'Sentence case'. Leaves short codes like 'N' alone."""
    if "_" not in name:
        return name
    words = name.replace("_", " ").split()
    if not words:
        return name
    first = words[0] if words[0].isupper() else words[0][0].upper() + words[0][1:]
    return " ".join([first] + words[1:])


def _num(v: Any) -> Optional[float]:
    if "_" in str(v):
        return None      # Python reads '2019_20' as 201920
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def sort_key(v: Any) -> tuple:
    """Numbers (or number-like strings such as factor levels "80") before text, by value."""
    f = _num(v)
    return (0, f, "") if f is not None else (1, 0.0, str(v))


def _level(v: Any) -> str:
    """Display form of a group level: 80.0 -> '80', '80' -> '80', 'dry' -> 'dry'. Missing is
    'not set': a run that changes one factor at a time leaves the other factors empty."""
    if v is None:
        return "not set"
    f = _num(v)
    if f is not None and f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    if f is not None:
        return f"{f:g}"
    return str(v)


def _missing_error(missing: list[str], cols: list[str]) -> PlotError:
    shown = cols[:40]
    more = f" (+{len(cols) - 40} more)" if len(cols) > 40 else ""
    return PlotError(f"column(s) not in the table: {missing}. Available: {shown}{more}")


# ---------------------------------------------------------------------------
# main entry point
# ---------------------------------------------------------------------------
def render(
    frame: Any,
    kind: str,
    y: str,
    x: Optional[str] = None,
    group_by: Union[str, Sequence[str], None] = None,
    title: Optional[str] = None,
    formats: Sequence[str] = ("png",),
) -> Chart:
    """Draw ``frame`` as a chart and return it.

    Raises PlotError for a request that cannot be drawn and PlotUnavailable when
    matplotlib or pandas is missing."""
    with _RENDER_LOCK:
        return _render(frame, kind, y, x, group_by, title, formats)


def _render(frame, kind, y, x, group_by, title, formats) -> Chart:
    kind = (kind or "").strip().lower()
    if kind not in KINDS:
        raise PlotError(f"kind must be one of {list(KINDS)}, got {kind!r}.")
    if not y:
        raise PlotError("y is required: the column to plot.")
    if isinstance(group_by, str):
        group_by = [group_by]
    gb = [str(g) for g in (group_by or []) if g]
    for fmt in formats:
        if fmt not in ("png", "svg"):
            raise PlotError(f"format must be png or svg, got {fmt!r}.")

    try:
        import matplotlib
        import pandas as pd
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
    except ImportError as e:
        raise PlotUnavailable(INSTALL_HINT) from e
    matplotlib.rcParams["text.parse_math"] = False  # "$" in a title or a level is a dollar sign

    if frame is None or not hasattr(frame, "columns"):
        raise PlotError("the table has no data.")
    cols = [str(c) for c in frame.columns]
    notes: list[str] = []

    # Work out x for each kind.
    if kind == "line" and not x:
        x = frames.date_column(frames.tidy(frame)[0], cols)
        if x is None:
            raise PlotError("line needs x: no date column found (such as Clock.Today). "
                            "Pass x, or add [Clock].Today to the report.")
    if kind == "scatter" and not x:
        raise PlotError("scatter needs x: the column for the horizontal axis.")
    if kind in ("box", "bar") and x:
        gb, x = [x] + [g for g in gb if g != x], None      # box/bar: x names the categories
    if kind == "cdf" and x:
        notes.append(f"x ({x}) is not used by cdf: the horizontal axis is {y}.")
        x = None

    need = [y] + ([x] if x else []) + gb
    missing = [c for c in dict.fromkeys(need) if c not in cols]
    if missing:
        raise _missing_error(missing, cols)

    df = frame[list(dict.fromkeys(need))].copy()
    df.columns = [str(c) for c in df.columns]
    df[y] = _finite(pd.to_numeric(df[y], errors="coerce"))
    x_is_date = False
    if x:
        x_is_date, df[x] = _coerce_x(pd, df[x], x)
        if not x_is_date:
            df[x] = _finite(df[x])
    n_rows = int(len(df))
    df = df.dropna(subset=[y] + ([x] if x else []))
    n_dropped = n_rows - int(len(df))
    if df.empty:
        raise PlotError(f"no numeric values to plot in {y!r}"
                        + (f" against {x!r}" if x else "") + ".")
    if n_dropped:
        notes.append(f"{n_dropped} row(s) with a missing, infinite or non-numeric value "
                     "were left out.")

    # Groups, ordered so that numeric levels ("0", "40", "160") sort by value.
    if gb:
        # None for every missing level: one NaN is not equal to another
        keys = df[gb].astype(object).where(df[gb].notna(), None).apply(tuple, axis=1)
        levels = sorted(set(keys), key=lambda t: tuple(sort_key(v) for v in t))
        if len(levels) > MAX_GROUPS:
            raise PlotError(f"{len(levels)} groups in {gb}: at most {MAX_GROUPS} fit on one "
                            "chart. Group by a column with fewer levels.")
        groups = [(lv, df[keys == lv]) for lv in levels]
    else:
        groups = [((), df)]
    labels = [_group_label(gb, lv) for lv, _ in groups]

    fig = Figure(figsize=(_WIDTH_IN, _HEIGHT_IN), dpi=_DPI, layout="constrained",
                 facecolor="white")
    FigureCanvasAgg(fig)       # a real canvas, so _titles can measure text before saving
    ax = fig.add_subplot()
    _style_axes(ax)

    if kind == "line":
        if df.duplicated(subset=list(dict.fromkeys(gb + [x]))).any():
            notes.append(f"{x} has repeated values" + (" within a group" if gb else "")
                         + " (several simulations?). Pass group_by (every factor column, "
                         "SimulationName or Zone) to draw one line per simulation.")
        stats = _draw_lines(ax, groups, labels, x, y)
    elif kind == "scatter":
        stats = _draw_scatter(ax, groups, labels, x, y)
    elif kind == "box":
        stats = _draw_box(ax, groups, labels, y)
    elif kind == "bar":
        stats = _draw_bar(ax, groups, labels, y)
    else:
        stats = _draw_cdf(ax, groups, labels, y)

    # Axes labels.
    if kind == "cdf":
        ax.set_xlabel(axis_label(y), color=_INK_2)
        ax.set_ylabel("Probability of exceeding (%)", color=_INK_2)
    elif kind in ("box", "bar"):
        ax.set_xlabel(", ".join(axis_label(g) for g in gb) if gb else "", color=_INK_2)
        ax.set_ylabel(("Mean " if kind == "bar" else "") + axis_label(y), color=_INK_2)
    else:
        ax.set_xlabel("Date" if x_is_date else axis_label(x), color=_INK_2)
        ax.set_ylabel(axis_label(y), color=_INK_2)

    if x_is_date:
        import matplotlib.dates as mdates

        loc = mdates.AutoDateLocator()
        ax.xaxis.set_major_locator(loc)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    if kind != "cdf":
        _thousands(ax.yaxis, df[y])
    if kind in ("line", "scatter") and not x_is_date and x:
        _thousands(ax.xaxis, df[x])
    if kind == "cdf":
        _thousands(ax.xaxis, df[y])

    # Legend for series drawn in colour (one per group). Box/bar put groups on the x axis.
    if gb and kind in ("line", "scatter", "cdf") and len(groups) > 1:
        legend = ax.legend(title=", ".join(axis_label(g) for g in gb), frameon=False,
                           loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=9,
                           title_fontsize=9, alignment="left")
        for t in legend.get_texts():
            t.set_color(_INK)
        legend.get_title().set_color(_INK_2)

    title = title or _default_title(kind, x, y, gb, x_is_date)
    n_pts = int(len(df))
    sub = f"{n_pts:,} points" + (f" in {len(groups)} groups" if gb else "")
    _titles(fig, ax, title, sub)

    if kind in ("line", "scatter", "cdf") and len(groups) > len(_SERIES):
        notes.append(f"{len(groups)} groups: coloured light to dark in group order "
                     "rather than one distinct colour each.")

    images = {fmt: _save(fig, fmt) for fmt in formats}
    return Chart(images=images, kind=kind, title=title, x=x, y=y, group_by=gb,
                 n_points=n_pts, n_dropped=n_dropped, groups=stats, notes=notes)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _coerce_x(pd: Any, s: Any, name: str) -> tuple[bool, Any]:
    """Return (is_date, series). Dates and timestamp strings become datetimes, number-like
    strings become numbers. Anything else is an error: line and scatter need an ordered x."""
    if pd.api.types.is_datetime64_any_dtype(s):
        return True, s
    if pd.api.types.is_numeric_dtype(s):
        return False, s
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().sum() >= max(1, int(0.9 * s.notna().sum())):
        return False, num
    try:
        dt = pd.to_datetime(s, errors="coerce")
    except Exception:
        dt = None
    if dt is not None and dt.notna().sum() >= max(1, int(0.9 * s.notna().sum())):
        return True, dt
    raise PlotError(f"x column {name!r} is neither numeric nor dates. For categories use "
                    "kind='box' or 'bar' with group_by.")


def _finite(s: Any) -> Any:
    """Numeric series with inf and -inf turned into NaN, so they are dropped like gaps."""
    return s.where(~s.isin([math.inf, -math.inf]))


def _group_label(gb: list[str], level: tuple) -> str:
    if not gb:
        return "all"
    if len(gb) == 1:
        return _level(level[0])
    return ", ".join(f"{g}={_level(v)}" for g, v in zip(gb, level, strict=True))


def _titles(fig: Any, ax: Any, title: str, sub: str) -> None:
    """Title and subtitle, both left-aligned with the y-axis label."""
    sup = fig.suptitle(title, x=0.02, ha="left", fontsize=13, fontweight="bold", color=_INK)
    st = ax.set_title(sub, loc="left", fontsize=9, color=_INK_2, pad=8)
    fig.canvas.draw()          # settle the layout, then line both up with the axes' left edge
    try:
        r = fig.canvas.get_renderer()
        left_px = ax.get_tightbbox(r).x0
        fig_w = fig.bbox.width
        ax_box = ax.get_window_extent(r)
        sup.set_x(max(0.01, left_px / fig_w))
        st.set_x((left_px - ax_box.x0) / ax_box.width)
    except Exception:
        pass


def _colours(n: int) -> list[str]:
    if n <= len(_SERIES):
        return _SERIES[:n]
    from matplotlib.colors import LinearSegmentedColormap, to_hex

    cmap = LinearSegmentedColormap.from_list("apsim_ramp", _RAMP)
    return [to_hex(cmap(i / max(1, n - 1))) for i in range(n)]


def _style_axes(ax: Any) -> None:
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(_RULE)
        ax.spines[side].set_linewidth(0.8)
    ax.tick_params(colors=_INK_2, labelsize=9, length=3, width=0.8)
    ax.grid(axis="y", color=_GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _thousands(axis: Any, values: Any) -> None:
    """Group thousands (1,000) on axes whose values reach 1,000. Years stay plain (1990)."""
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    try:
        vmin, vmax = float(values.min()), float(values.max())
        whole = bool(((values % 1) == 0).all())
    except Exception:
        return
    if whole and vmin >= 1000 and vmax <= 2999:
        axis.set_major_locator(MaxNLocator(integer=True))
        axis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:.0f}"))
    elif max(abs(vmin), abs(vmax)) >= 1000:
        axis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:,.0f}"))


def _fmt(v: float) -> str:
    a = abs(v)
    if a >= 1000:
        return f"{v:,.0f}"
    if a >= 100:
        return f"{v:.0f}"
    if a >= 1:
        return f"{v:.1f}"
    return f"{v:.3g}"


def _r(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else float(f"{f:.7g}")


def _draw_lines(ax, groups, labels, x, y) -> list[dict[str, Any]]:
    out = []
    colours = _colours(len(groups))
    for (_, g), lab, c in zip(groups, labels, colours, strict=True):
        g = g.sort_values(x)
        few = len(g) <= 60       # sparse series (one value a year): show each point
        ax.plot(g[x], g[y], color=c, linewidth=1.4, solid_joinstyle="round",
                solid_capstyle="round", label=lab, marker="o" if few else None,
                markersize=3.5, markeredgecolor="white", markeredgewidth=0.5)
        out.append({"group": lab, "n": int(len(g)), "mean": _r(g[y].mean()),
                    "min": _r(g[y].min()), "max": _r(g[y].max())})
    return out


def _draw_scatter(ax, groups, labels, x, y) -> list[dict[str, Any]]:
    out = []
    colours = _colours(len(groups))
    for (_, g), lab, c in zip(groups, labels, colours, strict=True):
        ax.scatter(g[x], g[y], s=30, color=c, edgecolors="white", linewidths=0.7,
                   alpha=0.9, label=lab, zorder=3)
        out.append({"group": lab, "n": int(len(g)), "mean": _r(g[y].mean())})
    return out


def _category_ticks(ax: Any, pos: list[int], labels: list[str]) -> None:
    """Name the boxes or bars, slanted when the names would run into each other."""
    ax.set_xticks(pos, labels if labels != ["all"] else [""])
    if len(labels) * max(len(s) for s in labels) > 90:
        for t in ax.get_xticklabels():
            t.set(rotation=40, ha="right", rotation_mode="anchor")


def _draw_box(ax, groups, labels, y) -> list[dict[str, Any]]:
    import numpy as np

    data = [g[y].to_numpy(dtype=float) for _, g in groups]
    pos = list(range(1, len(data) + 1))
    c = _SERIES[0]
    width = 0.5 if len(data) > 1 else 0.35
    ax.boxplot(
        data, positions=pos, widths=width, patch_artist=True, showfliers=False,
        boxprops={"facecolor": "#e9f2fc", "edgecolor": c, "linewidth": 1.2},
        whiskerprops={"color": c, "linewidth": 1.2},
        capprops={"color": c, "linewidth": 1.2},
        medianprops={"color": _INK, "linewidth": 2.0},
    )
    # Every value as a dot, jittered sideways (fixed seed: the same data draws the same chart).
    rng = np.random.default_rng(0)
    for p, d in zip(pos, data, strict=True):
        if len(d) <= 500:
            jit = rng.uniform(-width * 0.3, width * 0.3, size=len(d))
            ax.scatter(p + jit, d, s=12, color=c, alpha=0.45, linewidths=0, zorder=3)
    out = []
    for p, d, lab in zip(pos, data, labels, strict=True):
        med = float(np.median(d))
        if len(data) <= 12:
            ax.annotate(_fmt(med), (p + width / 2, med), xytext=(4, 0),
                        textcoords="offset points", va="center", ha="left",
                        fontsize=8.5, color=_INK)
        q1, q3 = np.percentile(d, [25, 75])
        out.append({"group": lab, "n": int(len(d)), "median": _r(med), "p25": _r(q1),
                    "p75": _r(q3), "min": _r(d.min()), "max": _r(d.max())})
    _category_ticks(ax, pos, labels)
    ax.set_xlim(0.4, len(data) + 0.75)
    return out


def _draw_bar(ax, groups, labels, y) -> list[dict[str, Any]]:
    means = [float(g[y].mean()) for _, g in groups]
    pos = list(range(len(means)))
    width = 0.5 if len(means) > 1 else 0.3
    ax.bar(pos, means, width=width, color=_SERIES[0], zorder=2)
    for p, m in zip(pos, means, strict=True):
        ax.annotate(_fmt(m), (p, m), xytext=(0, 3 if m >= 0 else -3),
                    textcoords="offset points", ha="center",
                    va="bottom" if m >= 0 else "top", fontsize=8.5, color=_INK)
    _category_ticks(ax, pos, labels)
    ax.axhline(0, color=_RULE, linewidth=0.8, zorder=1)
    ax.margins(y=0.08)
    return [{"group": lab, "n": int(len(g)), "mean": _r(m)}
            for (_, g), lab, m in zip(groups, labels, means, strict=True)]


def _draw_cdf(ax, groups, labels, y) -> list[dict[str, Any]]:
    """Exceedance curves. Probability of exceeding uses the Weibull plotting position
    rank / (n + 1), the usual choice for yield-probability charts."""
    import numpy as np
    from matplotlib.ticker import PercentFormatter

    out = []
    colours = _colours(len(groups))
    for (_, g), lab, c in zip(groups, labels, colours, strict=True):
        v = np.sort(g[y].to_numpy(dtype=float))[::-1]
        n = len(v)
        p = np.arange(1, n + 1) / (n + 1) * 100.0
        marker = "o" if n <= 60 else None
        ax.plot(v, p, color=c, linewidth=1.4, marker=marker, markersize=3.5,
                markeredgecolor="white", markeredgewidth=0.5, label=lab)
        lo, med, hi = np.percentile(v, [20, 50, 80], method="weibull")  # as the curve
        out.append({"group": lab, "n": int(n), "median": _r(med),
                    "exceeded_80pct": _r(lo), "exceeded_20pct": _r(hi)})
    ax.axhline(50, color=_INK_2, linewidth=0.9, linestyle=(0, (6, 4)), zorder=1)
    ax.annotate("50%", (1.0, 50), xycoords=("axes fraction", "data"), xytext=(-2, 3),
                textcoords="offset points", ha="right", va="bottom", fontsize=8,
                color=_INK_2)
    ax.set_ylim(0, 100)
    ax.yaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.grid(axis="x", color=_GRID, linewidth=0.8)
    return out


def _default_title(kind: str, x: Optional[str], y: str, gb: list[str], is_date: bool) -> str:
    def name(col: str, mid: bool = True) -> str:
        n = axis_label(col).split(" (")[0]
        if mid and "." not in n and n[:1].isupper() and n[1:2].islower():
            n = n[0].lower() + n[1:]          # 'Yield' -> 'yield' inside a sentence
        return n

    by = (" by " + ", ".join(name(g) for g in gb)) if gb else ""
    if kind == "line" and is_date:
        return f"{name(y, False)} over time{by}"
    if kind in ("line", "scatter"):
        return f"{name(y, False)} vs {name(x)}{by}"
    if kind == "box":
        return f"{name(y, False)}{by}" if gb else f"Distribution of {name(y)}"
    if kind == "bar":
        return f"Mean {name(y)}{by}"
    return f"Probability of exceeding a given {name(y)}{by}"


def _save(fig: Any, fmt: str) -> bytes:
    buf = io.BytesIO()
    if fmt == "png":
        fig.savefig(buf, format="png", dpi=_DPI, facecolor="white",
                    metadata={"Software": None})
        return _shrink_png(buf.getvalue())
    fig.savefig(buf, format="svg", facecolor="white", metadata={"Date": None})
    return buf.getvalue()


def _shrink_png(data: bytes) -> bytes:
    """Re-encode as a 256-colour PNG when Pillow is present. Charts are a few flat colours,
    so this cuts the size by about two thirds with no visible change."""
    try:
        from PIL import Image
    except ImportError:
        return data
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        q = im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        out = io.BytesIO()
        q.save(out, format="PNG", optimize=True)
        small = out.getvalue()
        return small if len(small) < len(data) else data
    except Exception:
        return data
