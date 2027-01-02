"""Run history for a session: keep each run's results so runs can be read and compared later.

Each successful ``run_model`` call adds a :class:`RunRecord` to ``Session.runs``. The record
holds the run id, the time, the factors, a copy of the edit log at that moment, and a
manifest of the result tables. Each table is also written to disk under
``<session scratch>/runs/<run_id>/``: Parquet when pyarrow is installed, otherwise a pandas
pickle. Pickles are only ever read back from our own scratch dir.

A session keeps the last ``APSIM_MCP_MAX_RUNS`` runs (default 20). When a new run pushes it
over, the oldest record and its files are deleted. Closing or expiring the session deletes
the whole scratch dir, snapshots included.

This module never imports apsimNGpy. Frames come from :mod:`engine` (monkeypatched in tests)
and pandas is imported only when a snapshot is read or two runs are compared.
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from . import engine
from .frames import group_keys

DEFAULT_MAX_RUNS = 20
_COMPARE_ROW_CAP = 100      # most groups returned by compare_runs
_EDIT_CAP = 20              # most edit-log entries shown per run / per side of a diff
_AGGS = ("mean", "median", "sum", "min", "max", "first", "last")
# Session attributes that are not plain provenance data, so they are not copied into a record.
_STATE_SKIP = frozenset({"model", "results_model", "run_lock", "runs"})


def max_runs() -> int:
    """How many runs a session keeps. Set APSIM_MCP_MAX_RUNS to change it (minimum 1)."""
    try:
        return max(1, int(os.environ.get("APSIM_MCP_MAX_RUNS", DEFAULT_MAX_RUNS)))
    except ValueError:
        return DEFAULT_MAX_RUNS


@dataclass
class RunRecord:
    """One stored run. ``tables`` is ``[{name, n_rows, columns, file}]``; ``file`` is None
    when the table could not be written to disk (then only the latest run can be read)."""

    run_id: str
    index: int
    created_at: float
    factors: list[dict[str, Any]] = field(default_factory=list)
    edits: list[dict[str, Any]] = field(default_factory=list)
    edits_since_previous: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    dir: Optional[str] = None
    # Plain-data copy of the session's attributes at run time (edits, source, ...), so
    # provenance for an older run describes that run and not the session as it is now.
    state: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass
class RunList:
    """What ``list_runs`` returns."""

    ok: bool
    session_id: Optional[str]
    latest_run_id: Optional[str] = None
    max_runs: int = DEFAULT_MAX_RUNS
    n_evicted: int = 0
    runs: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Comparison:
    """What ``compare_runs`` returns: one row per matched group, plus overall stats."""

    ok: bool
    session_id: Optional[str]
    run_a: Optional[str] = None
    run_b: Optional[str] = None
    table: str = "Report"
    variable: str = ""
    agg: str = "mean"
    by: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)   # [{<keys>, a, b, diff, pct_change}]
    stats: dict[str, Any] = field(default_factory=dict)
    n_groups: int = 0
    n_returned: int = 0
    unmatched: dict[str, Any] = field(default_factory=dict)
    config_diff: dict[str, Any] = field(default_factory=dict)
    elided: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RunView:
    """Read-only stand-in for a session while reading an older run. Attributes saved in the
    run's record (edits, source, ...) come from the record; anything else from the session."""

    def __init__(self, sess: Any, rec: RunRecord) -> None:
        self._sess = sess
        self._state = rec.state

    def __getattr__(self, name: str) -> Any:
        state = self.__dict__.get("_state", {})
        if name in state:
            return state[name]
        return getattr(self.__dict__["_sess"], name)


# ---------------------------------------------------------------------------
# recording
# ---------------------------------------------------------------------------
def _plain(v: Any) -> bool:
    if v is None or isinstance(v, (str, int, float, bool)):
        return True
    if isinstance(v, (list, tuple)):
        return all(_plain(x) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and _plain(x) for k, x in v.items())
    return False


def _state_of(sess: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in vars(sess).items():
        if k in _STATE_SKIP or k.startswith("_") or not _plain(v):
            continue
        out[k] = copy.deepcopy(v)
    return out


def _edit_diff(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries in ``new`` that are not in ``old``. The edit log is append-only, so this is
    normally the tail; fall back to a membership test if it was ever rewritten."""
    if new[:len(old)] == old:
        return list(new[len(old):])
    return [e for e in new if e not in old]


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:60] or "table"


def _write_frame(frame: Any, base: str) -> str:
    """Write one table. Parquet if pyarrow is installed, else a pandas pickle."""
    try:
        import pyarrow  # noqa: F401

        path = base + ".parquet"
        frame.to_parquet(path, index=False)
        return path
    except Exception:
        if os.path.exists(base + ".parquet"):  # drop a half-written file
            os.remove(base + ".parquet")
    path = base + ".pkl"
    frame.to_pickle(path)
    return path


def _read_frame(path: str) -> Any:
    import pandas as pd

    if path.endswith(".parquet"):
        return pd.read_parquet(path)
    return pd.read_pickle(path)  # our own file, written by _write_frame


def record_run(sess: Any, run_id: str, factors: list[dict[str, Any]], model: Any,
               fallback_frame: Any = None,
               clock: Callable[[], float] = time.time) -> Optional[RunRecord]:
    """Store a finished run on ``sess.runs`` and snapshot its tables. Never raises, so a
    history problem cannot fail a run that worked: a table that cannot be read or written is
    kept in the manifest with ``file=None``; any other error returns None."""
    try:
        return _record(sess, run_id, factors, model, fallback_frame, clock)
    except Exception:
        return None


def _record(sess: Any, run_id: str, factors: list[dict[str, Any]], model: Any,
            fallback_frame: Any, clock: Callable[[], float]) -> RunRecord:
    runs: list[RunRecord] = sess.runs
    prev_edits = runs[-1].edits if runs else []
    edits = copy.deepcopy(list(sess.edits))
    rec = RunRecord(
        run_id=run_id, index=int(getattr(sess, "n_runs", len(runs) + 1)), created_at=clock(),
        factors=copy.deepcopy(list(factors or [])), edits=edits,
        edits_since_previous=[e for e in _edit_diff(prev_edits, edits)
                              if e.get("target") != "factor"],
        state=_state_of(sess),
    )
    scratch = getattr(sess, "scratch_dir", None)
    if scratch and os.path.isdir(scratch):
        rec.dir = os.path.join(scratch, "runs", _safe_name(run_id))
        try:
            os.makedirs(rec.dir, exist_ok=True)
        except Exception:
            rec.dir = None
    try:
        names = list(engine.result_tables(model))
    except Exception:
        names = []
    failed: list[str] = []
    for i, name in enumerate(names):
        try:
            frame = engine.results_frame(model, name)
        except Exception:
            frame = None
        if frame is None or not hasattr(frame, "columns"):
            continue
        rec.tables.append(_snapshot(rec, i, name, frame, failed))
    if not rec.tables and fallback_frame is not None and hasattr(fallback_frame, "columns"):
        rec.tables.append(_snapshot(rec, 0, "Report", fallback_frame, failed))
    if rec.tables and (failed or rec.dir is None):
        rec.notes.append("tables not stored on disk; only readable while this is the latest "
                         f"run: {failed or [t['name'] for t in rec.tables]}")
    runs.append(rec)
    _evict(runs)
    return rec


def _snapshot(rec: RunRecord, i: int, name: str, frame: Any, failed: list[str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": str(name), "n_rows": int(len(frame)),
                             "columns": [str(c) for c in frame.columns], "file": None}
    if rec.dir is not None:
        try:
            entry["file"] = _write_frame(frame, os.path.join(rec.dir, f"{i:02d}_{_safe_name(str(name))}"))
        except Exception:
            failed.append(str(name))
    return entry


def _evict(runs: list[RunRecord]) -> None:
    while len(runs) > max_runs():
        old = runs.pop(0)
        if old.dir:
            shutil.rmtree(old.dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# lookup
# ---------------------------------------------------------------------------
def resolve_run(sess: Any, run_id: Any) -> tuple[Optional[RunRecord], Optional[str]]:
    """Find a stored run. Accepts a full id ('S1-run3'), 'run3' or 3, 'latest' or
    'previous'. Returns ``(record, error)``."""
    runs: list[RunRecord] = getattr(sess, "runs", [])
    if not runs:
        return None, "no stored runs yet; call run_model first."
    key = str(run_id).strip()
    if key.lower() == "latest":
        return runs[-1], None
    if key.lower() == "previous":
        if len(runs) < 2:
            return None, "there is no previous run; only one run is stored."
        return runs[-2], None
    m = re.fullmatch(r"(?:run)?(\d+)", key)
    if m:
        key = f"{sess.id}-run{int(m.group(1))}"
    for rec in runs:
        if rec.run_id == key:
            return rec, None
    ids = [r.run_id for r in runs]
    return None, (f"unknown run_id '{run_id}'. Stored runs: {ids}. A session keeps the last "
                  f"{max_runs()} runs; older ones are deleted.")


def is_latest(sess: Any, rec: RunRecord) -> bool:
    return rec.run_id == getattr(sess, "last_run_id", None)


def load_table(sess: Any, rec: RunRecord, table: str) -> Any:
    """The DataFrame for ``table`` in a stored run, from the snapshot taken when it finished.
    The engine is only read when the latest run has no snapshot: a later run that failed can
    have overwritten its results file. Raises with a clear message if not available."""
    names = [t["name"] for t in rec.tables]
    entry = next((t for t in rec.tables if t["name"].lower() == table.lower()), None)
    if is_latest(sess, rec) and not (entry and entry.get("file")
                                     and os.path.isfile(entry["file"])):
        return engine.results_frame(sess.results_model or sess.model, table)
    if entry is None:
        raise KeyError(f"run {rec.run_id} has no table '{table}'; stored tables: {names}")
    if not entry.get("file") or not os.path.isfile(entry["file"]):
        raise FileNotFoundError(f"table '{table}' of run {rec.run_id} was not stored on disk")
    # Only read files under this session's own runs/ dir (a pickle can run code on load).
    root = os.path.realpath(os.path.join(sess.scratch_dir, "runs"))
    path = os.path.realpath(entry["file"])
    try:
        inside = os.path.commonpath([path, root]) == root
    except ValueError:      # different drives on Windows
        inside = False
    if not inside:
        raise PermissionError(f"stored table for run {rec.run_id} is outside the scratch dir")
    return _read_frame(path)


def load_latest(sess: Any, table: str) -> Any:
    """``table`` from the last successful run."""
    rec = next((r for r in sess.runs if is_latest(sess, r)), None)
    if rec is None:
        return engine.results_frame(sess.results_model or sess.model, table)
    return load_table(sess, rec, table)


# ---------------------------------------------------------------------------
# list_runs
# ---------------------------------------------------------------------------
def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _capped(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {"n": len(entries), "entries": entries[:_EDIT_CAP],
            "omitted": max(0, len(entries) - _EDIT_CAP)}


def list_runs(sess: Any) -> RunList:
    runs: list[RunRecord] = sess.runs
    out = []
    for rec in runs:
        out.append({
            "run_id": rec.run_id,
            "time": _iso(rec.created_at),
            "factors": rec.factors,
            "tables": [{"name": t["name"], "n_rows": t["n_rows"], "n_columns": len(t["columns"]),
                        "stored": bool(t.get("file"))} for t in rec.tables],
            "edits_since_previous": _capped(rec.edits_since_previous),
            "latest": is_latest(sess, rec),
        })
    n_total = runs[-1].index if runs else 0
    notes = [f"{len(runs)} run(s) stored, oldest first. A session keeps the last {max_runs()}."]
    if runs:
        notes.append("Read an older run with read_output(run_id=...); compare two with "
                     "compare_runs(run_a, run_b, variable).")
    return RunList(ok=True, session_id=sess.id, latest_run_id=getattr(sess, "last_run_id", None),
                   max_runs=max_runs(), n_evicted=max(0, n_total - len(runs)), runs=out,
                   notes=notes)


# ---------------------------------------------------------------------------
# compare_runs
# ---------------------------------------------------------------------------
def _num(x: Any) -> Optional[float]:
    """JSON-safe float rounded to 6 significant digits; NaN/inf -> None."""
    try:
        f = float(x)
    except Exception:
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return float(f"{f:.6g}")


def _key_val(v: Any) -> Any:
    """A group key as a JSON-safe value: NaN -> None, inf -> 'inf', 80.0 -> 80, a midnight
    timestamp -> '1990-11-17'."""
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        if v != v:
            return None
        if v in (float("inf"), float("-inf")):
            return str(float(v))
        return int(v) if v.is_integer() else float(v)
    if hasattr(v, "isoformat") and hasattr(v, "hour"):
        if v != v:  # NaT
            return None
        midnight = (v.hour, v.minute, v.second, getattr(v, "microsecond", 0)) == (0, 0, 0, 0)
        return v.date().isoformat() if midnight else v.isoformat()
    if hasattr(v, "item"):
        try:
            return _key_val(v.item())
        except Exception:
            pass
    return str(v)


def _dates(df: Any) -> Any:
    """``df``'s dates, or None: from ``Clock.Today`` if it is there, else from a column with
    'date' in its name. Skips numbers (RainToDate) and days with no year, such as a sowing
    date factor's '1-may', which pandas reads as year 1."""
    import pandas as pd

    cols = [str(c) for c in df.columns]
    for c in ([c for c in cols if c.lower().endswith("today")]
              + [c for c in cols if "date" in c.lower()]):
        if pd.api.types.is_numeric_dtype(df[c]):
            continue
        dates = pd.to_datetime(df[c], errors="coerce")
        if dates.dt.year.between(1800, 2300).any():
            return dates
    return None


def _own_year_col(df: Any) -> Optional[str]:
    cols = [str(c) for c in df.columns]
    exact = next((c for c in cols if c.lower() == "year"), None)
    if exact:
        return exact
    for c in cols:
        if c.lower().endswith("year"):  # not day_of_year or RainThisYear
            v = _num_col(df[c]).dropna()
            if len(v) and v.between(1800, 2300).all() and (v % 1 == 0).all():
                return c
    return None


def _year_col(df: Any) -> Optional[str]:
    """Name of a year key for ``df``, adding a derived 'year' column from a date if needed."""
    own = _own_year_col(df)
    if own:
        return own
    dates = _dates(df)
    if dates is None:
        return None
    df["year"] = dates.dt.year
    return "year"


def _year_is_from_date(df: Any) -> bool:
    """True if the table's year is the calendar year of its dates: it has no year column of its
    own, or that column says the same (``[Clock].Today.Year``)."""
    own, dates = _own_year_col(df), _dates(df)
    return dates is not None and (own is None or bool((_num_col(df[own]) == dates.dt.year).all()))


def _num_col(s: Any) -> Any:
    import pandas as pd

    return pd.to_numeric(s, errors="coerce")


def _new_year_note(da: Any, db: Any, keys: list[str], variable: str) -> Optional[str]:
    """A warning when the same calendar year holds dates over 180 days apart in the two runs."""
    import pandas as pd

    days = []
    for df in (da, db):
        day = _dates(df).dt.day_of_year.where(df[variable].notna())
        days.append(day.groupby([df[k] for k in keys], dropna=False).mean())
    both = pd.concat(days, axis=1, join="inner").dropna()
    n_far = int(((both.iloc[:, 0] - both.iloc[:, 1]).abs() > 180).sum())
    if not n_far:
        return None
    return (f"rows are matched on calendar year, and in {n_far} of {len(both)} rows the two "
            "runs' dates are more than 180 days apart. Harvest has probably moved across "
            "1 January, so those rows compare different seasons: do not use their differences, "
            "or the mean difference, as the effect of the change.")


def _factor_names(rec: RunRecord) -> list[str]:
    """Result-column names of a run's factors: the given name, else the last part of the
    property path (apsimNGpy's default)."""
    out = []
    for f in rec.factors:
        name = f.get("name") or str(f.get("spec", "")).split("=")[0].strip().split(".")[-1]
        if name:
            out.append(name)
    return out


def _align_key_dtypes(da: Any, db: Any, keys: list[str]) -> None:
    """Make key columns comparable across runs: numeric when every value in both parses as a
    number (factor levels can come back as strings), otherwise strings."""
    import pandas as pd

    for k in keys:
        dt_a = pd.api.types.is_datetime64_any_dtype(da[k])
        dt_b = pd.api.types.is_datetime64_any_dtype(db[k])
        if dt_a and dt_b:
            continue                # dates stay dates (to_numeric would give nanoseconds)
        if dt_a or dt_b:
            da[k], db[k] = da[k].astype(str), db[k].astype(str)
            continue
        na, nb = pd.to_numeric(da[k], errors="coerce"), pd.to_numeric(db[k], errors="coerce")
        if (na.notna() == da[k].notna()).all() and (nb.notna() == db[k].notna()).all():
            da[k], db[k] = na, nb
        elif da[k].dtype != db[k].dtype:
            da[k], db[k] = da[k].astype(str), db[k].astype(str)


def _cols_hint(da: Any, db: Any) -> list[str]:
    both = [str(c) for c in da.columns if c in set(db.columns)]
    return both[:40]


def compare(sess: Any, rec_a: RunRecord, rec_b: RunRecord, variable: str, table: str = "Report",
            by: Optional[list[str]] = None, agg: str = "mean") -> Comparison:
    import pandas as pd

    base = dict(session_id=sess.id, run_a=rec_a.run_id, run_b=rec_b.run_id, table=table,
                variable=variable, agg=agg)
    if agg not in _AGGS:
        return Comparison(ok=False, **base, error=f"agg must be one of {list(_AGGS)}.")
    if isinstance(by, str):
        by = [by]
    if by is not None and not (isinstance(by, list) and all(isinstance(c, str) for c in by)):
        return Comparison(ok=False, **base, error="by must be a list of column names (or omitted).")
    frames = []
    for label, rec in (("run_a", rec_a), ("run_b", rec_b)):
        try:
            f = load_table(sess, rec, table)
        except Exception as e:
            return Comparison(ok=False, **base,
                              error=f"could not read '{table}' for {label} {rec.run_id}: {e}")
        if f is None or not hasattr(f, "columns"):
            return Comparison(ok=False, **base, error=f"{label} {rec.run_id} has no '{table}' data.")
        frames.append(pd.DataFrame(f).copy())
    da, db = frames
    da.columns = [str(c) for c in da.columns]
    db.columns = [str(c) for c in db.columns]

    for label, df in (("run_a", da), ("run_b", db)):
        if variable not in df.columns:
            return Comparison(ok=False, **base, error=(
                f"variable '{variable}' is not in {label}'s '{table}' table. Columns in both "
                f"runs: {_cols_hint(da, db)}"))

    notes: list[str] = []
    year_from_date = _year_is_from_date(da) and _year_is_from_date(db)
    if by is None:
        keys: list[str] = []
        ya, yb = _year_col(da), _year_col(db)
        if ya and yb:
            if ya != yb:  # one run has a year column and the other only a date, say
                da["year"], db["year"] = da[ya], db[yb]
                ya = "year"
            keys.append(ya)
        fa, fb = _factor_names(rec_a), _factor_names(rec_b)
        common = [c for c in dict.fromkeys(fa + fb) if c in da.columns and c in db.columns]
        keys = common + keys
        one_side = [c for c in dict.fromkeys(fa + fb) if c not in common]
        if one_side:
            notes.append(f"factor column(s) {one_side} exist in only one run; their treatments "
                         f"were pooled with agg='{agg}'. Pass by=[...] to choose the grouping.")
        split_a, split_b = group_keys(da, fa), group_keys(db, fb)
        for c in ("Zone", "SimulationName"):
            if c in split_a and c in split_b and set(da[c]) == set(db[c]):
                keys.insert(len(common), c)
            elif c in split_a or c in split_b:
                notes.append(f"the table holds several {c} values, which differ between the "
                             f"runs; they were pooled with agg='{agg}'.")
    else:
        keys = list(dict.fromkeys(by))
        for k in keys:
            if k.lower() == "year":
                for df in (da, db):
                    if k not in df.columns:
                        got = _year_col(df)
                        if got and got != k:
                            df[k] = df[got]
        for label, df in (("run_a", da), ("run_b", db)):
            missing = [k for k in keys if k not in df.columns]
            if missing:
                return Comparison(ok=False, **base, by=keys, error=(
                    f"by column(s) {missing} not in {label}'s '{table}' table. Columns in both "
                    f"runs: {_cols_hint(da, db)}"))
    if variable in keys:
        return Comparison(ok=False, **base, by=keys, error="variable cannot also be a by column.")

    for label, df in (("run_a", da), ("run_b", db)):
        v = pd.to_numeric(df[variable], errors="coerce")
        n_inf = int(v.isin([float("inf"), float("-inf")]).sum())
        if n_inf:
            v = v.where(~v.isin([float("inf"), float("-inf")]))
            notes.append(f"{n_inf} infinite value(s) of '{variable}' in {label} were treated "
                         "as missing.")
        df[variable] = v
        if not df[variable].notna().any():
            return Comparison(ok=False, **base, by=keys, error=(
                f"variable '{variable}' has no numeric values in {label}."))

    how: Any = (lambda s: s.sum(min_count=1)) if agg == "sum" else agg  # all missing is not 0
    if keys:
        _align_key_dtypes(da, db, keys)
        ga = da.groupby(keys, dropna=False)[variable].agg(how).rename("a")
        gb = db.groupby(keys, dropna=False)[variable].agg(how).rename("b")
        size_a, size_b = da.groupby(keys, dropna=False).size(), db.groupby(keys, dropna=False).size()
        if int(size_a.max()) > 1 or int(size_b.max()) > 1:
            notes.append(f"some groups hold more than one row; each was reduced with agg='{agg}'.")
        if year_from_date and any(k.lower().endswith("year") for k in keys):
            note = _new_year_note(da, db, keys, variable)
            if note:
                notes.append(note)
        merged = pd.concat([ga, gb], axis=1, join="outer").reset_index()
    else:
        # one group of every row: pandas has 'first' and 'last' for groups only
        merged = pd.DataFrame({k: df.groupby([0] * len(df))[variable].agg(how).tolist()
                               for k, df in (("a", da), ("b", db))})
        notes.append(f"no year or factor columns to align on; compared whole-run {agg} values.")

    only_a = merged[merged["b"].isna() & merged["a"].notna()]
    only_b = merged[merged["a"].isna() & merged["b"].notna()]
    matched = merged[merged["a"].notna() & merged["b"].notna()].copy()
    if keys:
        matched = matched.sort_values(keys, kind="mergesort")
    if matched.empty:
        return Comparison(ok=False, **base, by=keys, error=(
            f"no groups matched between the two runs on {keys}. "
            f"{len(only_a)} group(s) only in run_a, {len(only_b)} only in run_b."))
    matched["diff"] = matched["b"] - matched["a"]

    rows = []
    for _, r in matched.iterrows():
        a, b, d = float(r["a"]), float(r["b"]), float(r["diff"])
        row = {k: _key_val(r[k]) for k in keys}
        row.update(a=_num(a), b=_num(b), diff=_num(d),
                   pct_change=_num(d / a * 100.0) if a != 0 else None)
        rows.append(row)

    diffs = matched["diff"]
    mean_a, mean_b = float(matched["a"].mean()), float(matched["b"].mean())
    i_min, i_max = diffs.idxmin(), diffs.idxmax()

    def _where(i: Any) -> dict[str, Any]:
        return {k: _key_val(matched.loc[i, k]) for k in keys}

    stats = {
        "n_groups": len(matched),
        "mean_a": _num(mean_a), "mean_b": _num(mean_b),
        "mean_diff": _num(diffs.mean()), "median_diff": _num(diffs.median()),
        "pct_change_of_means": _num((mean_b - mean_a) / mean_a * 100.0) if mean_a != 0 else None,
        "n_b_greater": int((diffs > 0).sum()), "n_b_less": int((diffs < 0).sum()),
        "n_equal": int((diffs == 0).sum()),
        "min_diff": {"diff": _num(diffs.min()), "at": _where(i_min)},
        "max_diff": {"diff": _num(diffs.max()), "at": _where(i_max)},
    }
    unmatched = {"only_in_a": len(only_a), "only_in_b": len(only_b)}
    if len(only_a) or len(only_b):
        unmatched["examples"] = (
            [{"run": "a", **{k: _key_val(v) for k, v in r.items() if k in keys}}
             for r in only_a[keys].head(5).to_dict(orient="records")]
            + [{"run": "b", **{k: _key_val(v) for k, v in r.items() if k in keys}}
               for r in only_b[keys].head(5).to_dict(orient="records")])
        notes.append("groups present in only one run are left out of rows and stats.")

    ea = [e for e in rec_a.edits if e.get("target") != "factor"]
    eb = [e for e in rec_b.edits if e.get("target") != "factor"]
    if eb[:len(ea)] == ea:          # usual case: a ran first, b = a + later edits
        edits_a, edits_b = [], eb[len(ea):]
    elif ea[:len(eb)] == eb:
        edits_a, edits_b = ea[len(eb):], []
    else:
        edits_a, edits_b = [e for e in ea if e not in eb], [e for e in eb if e not in ea]
    config_diff: dict[str, Any] = {"edits_only_in_a": _capped(edits_a),
                                   "edits_only_in_b": _capped(edits_b)}
    if rec_a.factors != rec_b.factors:
        config_diff["factors_a"], config_diff["factors_b"] = rec_a.factors, rec_b.factors

    n_rows = len(rows)
    out_rows = rows[:_COMPARE_ROW_CAP]
    elided = {"rows_omitted": n_rows - len(out_rows),
              "reason": f"row cap ({_COMPARE_ROW_CAP}); stats cover every matched group"
              if n_rows > len(out_rows) else "none"}
    notes.append("diff = b - a; pct_change = diff / a * 100 (None where a is 0).")
    return Comparison(ok=True, **base, by=keys, rows=out_rows, stats=stats, n_groups=n_rows,
                      n_returned=len(out_rows), unmatched=unmatched, config_diff=config_diff,
                      elided=elided, notes=notes)
