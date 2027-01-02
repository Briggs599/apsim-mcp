"""Clean up and group result tables before read_output returns them.

APSIM's DataStore is SQLite, which has no date type, and factor levels are written as
text. Read back with pandas, a factorial's ``N`` column holds "0", "120", "40", "80"
(which sort as text) and ``Clock.Today`` holds "1990-11-17 00:00:00". :func:`tidy` turns
those back into numbers and dates.

A table can also hold several simulations or factorial treatments. Stats pooled over
all of them mix, say, 0 and 160 kg N yields into one mean. :func:`group_keys` finds the
columns that tell them apart, and :func:`grouped_stats` / :func:`resample` work per group.

pandas is imported lazily: anything that is not a DataFrame passes through unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Optional

from . import summary

# Columns APSIM adds to every table. They identify rows rather than measure anything.
BOOKKEEPING = ("CheckpointID", "CheckpointName", "SimulationID", "SimulationName", "Zone",
               "source_table", "Experiment")

_DATE_RE = r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?"


def _pandas() -> Optional[Any]:
    try:
        import pandas as pd

        return pd
    except Exception:  # pragma: no cover - pandas ships with the engine extra
        return None


def is_frame(obj: Any) -> bool:
    pd = _pandas()
    return pd is not None and isinstance(obj, pd.DataFrame)


def tidy(frame: Any) -> tuple[Any, dict[str, list[str]]]:
    """Convert text columns whose values are all numbers to numbers, and text columns
    whose values are all ISO dates (``1990-11-17`` or ``1990-11-17 00:00:00``) to dates.
    Columns with any other value are left alone, so cultivar names stay text.

    Returns ``(frame, {"numeric": [...], "dates": [...]})``. The input is not modified."""
    changed: dict[str, list[str]] = {"numeric": [], "dates": []}
    if not is_frame(frame):
        return frame, changed
    pd = _pandas()
    from pandas.api import types as pdt

    out = None
    for col in frame.columns:
        s = frame[col]
        if not (pdt.is_object_dtype(s.dtype) or pdt.is_string_dtype(s.dtype)):
            continue
        present = s.dropna()
        if present.empty:
            continue
        if any(isinstance(v, bool) for v in present.head(50)):
            continue  # True/False would become 1/0
        num = pd.to_numeric(s, errors="coerce")
        if int(num.notna().sum()) == len(present):
            out = frame.copy() if out is None else out
            out[col] = num
            changed["numeric"].append(str(col))
            continue
        text = present.astype(str)
        if bool(text.str.fullmatch(_DATE_RE).all()):
            dates = pd.to_datetime(s, errors="coerce", format="ISO8601")
            if int(dates.notna().sum()) == len(present):
                out = frame.copy() if out is None else out
                out[col] = dates
                changed["dates"].append(str(col))
    return (frame if out is None else out), changed


def date_column(frame: Any, columns: Sequence[str]) -> Optional[str]:
    """The column to use as the time axis: a datetime column if there is one (``Clock.Today``
    before others, since a factor such as the start date is a date too), else a column named
    like a date (``Clock.Today``, ``Date``)."""
    if is_frame(frame):
        from pandas.api import types as pdt

        dates = [c for c in columns if pdt.is_datetime64_any_dtype(frame[c].dtype)]
        if dates:
            return next((c for c in dates if c.lower().endswith("today")), dates[0])
        # a number such as RainToDate would be read as nanoseconds since 1970
        columns = [c for c in columns if not pdt.is_numeric_dtype(frame[c].dtype)]
    return next((c for c in columns if c.lower().endswith("today") or "date" in c.lower()), None)


def group_keys(frame: Any, factor_columns: Sequence[str] = ()) -> list[str]:
    """Columns that split the table into separate simulations, zones or treatments.

    The factor columns of the last factorial run come first (those with more than one
    level). ``SimulationName`` is used when no factor column splits the table, or added
    when it still varies inside a treatment, and then ``Zone`` in the same way (a model with
    several paddocks or intercrops). Returns [] when the table is one simulation and zone."""
    if not is_frame(frame) or len(frame) == 0:
        return []
    cols = [str(c) for c in frame.columns]
    keys = [c for c in factor_columns if c in cols and frame[c].nunique(dropna=False) > 1]
    for c in ("SimulationName", "Zone"):
        if c in cols and frame[c].nunique(dropna=False) > 1 and (not keys or int(
                frame.groupby(keys, dropna=False)[c].nunique(dropna=False).max()) > 1):
            keys.append(c)
    return keys


def grouped_stats(
    frame: Any, columns: Sequence[str], keys: Sequence[str], round_to: int = 4,
    offset: int = 0, limit: int = 200, max_entries: int = 1000,
) -> dict[str, Any]:
    """Per-group column stats (see :func:`summary.column_stats`), one entry per group and
    column, each with a ``group`` dict of key values. Groups are sorted and paged with
    ``offset``/``limit``; a page holds at most ``max_entries`` entries in total.

    Returns ``{"entries", "n_groups", "groups_returned", "rows_covered"}``. Group values
    are left as pandas/numpy scalars for the caller to make JSON-safe."""
    keys = list(keys)
    groups = list(frame.groupby(keys, sort=True, dropna=False))
    per_group = max(1, len(columns))
    lim = max(1, min(int(limit), max_entries // per_group))
    page = groups[offset:offset + lim]
    entries: list[dict[str, Any]] = []
    rows_covered = 0
    for key, sub in page:
        if not isinstance(key, tuple):
            key = (key,)
        g = dict(zip(keys, key, strict=True))
        rows_covered += int(len(sub))
        for c in columns:
            entries.append({"group": g, **summary.column_stats(c, sub[c].tolist(),
                                                               round_to=round_to).to_dict()})
    return {"entries": entries, "n_groups": len(groups), "groups_returned": len(page),
            "rows_covered": rows_covered}


def resample(frame: Any, date_col: str, value_cols: Sequence[str], keys: Sequence[str],
             rule: str, agg: Any = "mean") -> Any:
    """``agg`` (one function, or {column: function}) of each numeric value column per period
    (``rule`` is a pandas offset such as 'MS'), per group when ``keys`` is given. Rows
    without a readable date are dropped. A period with no values gives null, not 0."""
    pd = _pandas()
    from pandas.api import types as pdt

    keys = list(keys)
    vals = [c for c in value_cols if c != date_col and c not in keys]
    df = frame[[date_col] + keys + vals].copy()
    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    df = df.dropna(subset=[date_col])
    num = [c for c in vals if pdt.is_numeric_dtype(df[c].dtype) and not pdt.is_bool_dtype(df[c].dtype)]
    indexed = df.set_index(date_col)

    def periods(cols: list[str]) -> Any:
        if keys:
            return indexed.groupby(keys, sort=True, dropna=False)[cols].resample(rule)
        return indexed[cols].resample(rule)

    how = {c: agg.get(c, "mean") if isinstance(agg, dict) else agg for c in num}
    if not how:
        return periods(num).mean().reset_index()
    parts = []
    for f in dict.fromkeys(how.values()):
        cols = [c for c in num if how[c] == f]
        # min_count: pandas would sum a period with no values to 0
        parts.append(periods(cols).sum(min_count=1) if f == "sum" else periods(cols).agg(f))
    res = pd.concat(parts, axis=1)[num]
    return res.reset_index()
