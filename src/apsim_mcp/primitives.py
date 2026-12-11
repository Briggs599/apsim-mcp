"""The general "APSIM over MCP" primitive tool layer.

These tool bodies expose apsimNGpy's generic model operations over a stateful
:mod:`session`, so an LLM can drive ANY model / node / output — the workflow
``list_examples -> open_model -> describe_model -> inspect_node -> edit_node ->
add_output -> run_model -> read_output -> close_model``. They are domain-neutral
(no grain/yield assumptions) and carry the universal honesty features:

* **fail-closed** — every path returns an ``ok=False`` shape with a reason and
  fabricates nothing (a missing session, a bad edit, an engine error, an empty run);
* **provenance** — every run/read reports the model source, engine, and the exact
  edit log applied to the shipped file (the general form of "report what ran");
* **bounded output** — ``run_model`` returns only a table *manifest*; ``read_output``
  summarises by default and discloses everything it elides.

Engine calls route through :mod:`engine` (monkeypatchable in the pure test suite);
apsimNGpy is never imported here.
"""

from __future__ import annotations

from typing import Any, Optional

from . import engine, summary
from .models import (
    EditResult,
    ExampleList,
    ModelSummary,
    NodeInfo,
    NodeList,
    OutputPage,
    PointsResult,
    Provenance,
    RunManifest,
    VariableList,
)
from .session import REGISTRY

_ROW_CAP = 1000   # hard server-side ceiling on rows returned in one read_output page
_MAX_POINTS = 60  # cap on run_points batch size (each point = a weather+soil fetch + a run)
_NODE_NOISE = frozenset({"Children", "Parent", "Node", "FullPath", "Name", "Enabled",
                         "IsHidden", "ReadOnly", "ResourceName", "Structure", "Models",
                         "Simulations", "ActiveTabIndex", "GroupByVariableName"})


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _json_safe(v: Any) -> Any:
    """Coerce a pandas/numpy scalar to a JSON-safe value; NaN -> None."""
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        return None if v != v else v  # NaN
    if hasattr(v, "item"):  # numpy / pandas scalar
        try:
            return _json_safe(v.item())
        except Exception:
            pass
    return str(v)


def _json_safe_deep(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _json_safe_deep(x) for k, x in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe_deep(x) for x in obj]
    return _json_safe(obj)


def _engine_label() -> str:
    try:
        from apsimNGpy.config import apsim_version  # lazy: only when serving

        return f"APSIM Next Gen {apsim_version()} via apsimNGpy"
    except Exception:
        return "APSIM Next Gen via apsimNGpy"


def _provenance(sess: Any) -> dict[str, Any]:
    return Provenance(
        model_source=sess.source,
        engine=_engine_label(),
        weather_source=getattr(sess, "weather_source", None),
        weather_years=getattr(sess, "weather_years", None),
        soil_source=getattr(sess, "soil_source", None),
        edits=list(sess.edits),
        notes=[
            "Provenance = the shipped model plus every edit listed; outputs are model "
            "estimates to validate against local data."
        ],
    ).to_dict()


def _get_session(session_id: str) -> tuple[Optional[Any], Optional[str]]:
    if not session_id:
        return None, "session_id is required — call open_model first."
    sess = REGISTRY.get(session_id)
    if sess is None:
        return None, (
            f"Unknown or expired session '{session_id}'. Sessions expire when idle; "
            "call open_model again (and re-apply edits) to get a fresh session."
        )
    return sess, None


def _validate_upload_path(path: str) -> tuple[bool, str]:
    """Sandbox a user-supplied .apsimx path: must exist, be a .apsimx file, and — if
    APSIM_MCP_UPLOAD_DIR is set — resolve INSIDE that directory (no path traversal)."""
    import os

    p = os.path.abspath(os.path.expanduser(path))
    if not p.lower().endswith(".apsimx"):
        return False, "source must be a path to a .apsimx file"
    if not os.path.isfile(p):
        return False, f"no such .apsimx file: {p}"
    allowed = os.environ.get("APSIM_MCP_UPLOAD_DIR")
    if allowed:
        allowed_abs = os.path.abspath(os.path.expanduser(allowed))
        try:
            inside = os.path.commonpath([p, allowed_abs]) == allowed_abs
        except ValueError:  # different drives on Windows
            inside = False
        if not inside:
            return False, f"path is outside the allowed uploads dir ({allowed})"
    return True, p


def _model_summary(sess: Any, d: dict[str, Any], notes: Optional[list[str]] = None) -> ModelSummary:
    return ModelSummary(
        ok=True,
        session_id=sess.id,
        source=sess.source,
        simulations=d.get("simulations", []),
        node_paths=d.get("node_paths", []),
        reports=_json_safe_deep(d.get("reports", [])),
        plants=d.get("plants", []),
        weather={"nodes": d["weather"]} if d.get("weather") else None,
        soil={"nodes": d["soils"]} if d.get("soils") else None,
        notes=notes or [],
    )


def _load_error(e: Exception) -> str:
    # ensure_engine raises a RuntimeError whose message is already actionable; other
    # exceptions (bad example name / corrupt file) surface with their type.
    if isinstance(e, RuntimeError):
        return str(e)
    return f"{type(e).__name__}: {e}"[:400]


# ---------------------------------------------------------------------------
# primitive tools
# ---------------------------------------------------------------------------
def list_models(filter: Optional[str] = None) -> ExampleList:
    """List the bundled APSIM models you can open (crops, pastures, trees, soil-only sims
    and more). Optional case-insensitive name filter."""
    try:
        ex = engine.list_examples()
    except Exception as e:
        return ExampleList(ok=False, error=f"could not list models: {type(e).__name__}: {e}"[:200])
    if filter:
        fl = str(filter).lower()
        ex = [e for e in ex if fl in e["name"].lower()]
    return ExampleList(
        ok=True, examples=ex,
        notes=[f"{len(ex)} model(s). open_model(source=<name>, source_type='example')."],
    )


def open_model(source: str, source_type: str = "example") -> ModelSummary:
    """Load a model into a new session and return its structure. ``source_type`` is
    'example' (a bundled short name like 'Maize') or 'path' (a .apsimx on disk)."""
    if source_type not in ("example", "path"):
        return ModelSummary(ok=False, session_id=None, source=source,
                            error="source_type must be 'example' or 'path'")
    if source_type == "path":
        ok, resolved = _validate_upload_path(source)
        if not ok:
            return ModelSummary(ok=False, session_id=None, source=source, error=resolved)
        source = resolved
    try:
        model, scratch = engine.load_model(source, source_type)
    except Exception as e:
        return ModelSummary(ok=False, session_id=None, source=source, error=_load_error(e))
    sess = REGISTRY.open(model, source, scratch)
    d = engine.describe_model(model)
    return _model_summary(sess, d, notes=[
        "Loaded. inspect the model or a node, change it with edit, add outputs with "
        "add_output, then run_model and read_output. Session expires when idle."
    ])


def inspect(session_id: str, path: Optional[str] = None, node_type: Optional[str] = None):
    """Inspect the loaded model. No args -> the whole structure (node paths, simulations,
    plants, reports + their variables, weather/soil). ``path`` -> that node's editable
    parameters + current values. ``node_type`` (an APSIM class like 'Models.PMF.Cultivar'
    or 'Models.Manager') -> the names of every node of that type, to discover valid
    cultivars / managers / reports before referencing them."""
    sess, err = _get_session(session_id)
    if err:
        if node_type:
            return NodeList(ok=False, session_id=session_id, node_type=node_type, error=err)
        if path:
            return NodeInfo(ok=False, session_id=session_id, node_path=path, error=err)
        return ModelSummary(ok=False, session_id=session_id, source="", error=err)
    if node_type:
        try:
            nodes = engine.list_of_type(sess.model, node_type)
        except Exception as e:
            return NodeList(ok=False, session_id=session_id, node_type=node_type,
                            error=f"could not list '{node_type}' ({type(e).__name__}).")
        return NodeList(ok=True, session_id=session_id, node_type=node_type, nodes=nodes,
                        notes=["names of that node type; use one where a model_name / cultivar "
                               "is asked for."])
    if path:
        params = engine.inspect_params_by_path(sess.model, path)
        if not params:
            return NodeInfo(
                ok=False, session_id=session_id, node_path=path,
                error="node not found or has no inspectable parameters; call inspect with no "
                "path for the model tree.",
            )
        p = params.get("Parameters", params) if isinstance(params, dict) else {"value": params}
        return NodeInfo(ok=True, session_id=session_id, node_path=path, parameters=_json_safe_deep(p))
    return _model_summary(sess, engine.describe_model(sess.model))


def edit(session_id: str, node_path: str, changes: dict[str, Any],
         replace: bool = False) -> EditResult:
    """Set arbitrary properties on a node (any manager param, soil layer array, clock,
    weather, report). Records old->new to the session edit log. APSIM validates physical
    consistency at RUN time, so an inconsistent edit fails-closed later in run_model.
    ``replace=True`` clears the property's existing value first, so an ARRAY property (e.g. a
    report's VariableNames) is reset instead of appended to."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    if not isinstance(changes, dict) or not changes:
        return EditResult(ok=False, session_id=session_id,
                          error="changes must be a non-empty object of {property: value}.")
    before = engine.inspect_params_by_path(sess.model, node_path)
    bparams = before.get("Parameters", before) if isinstance(before, dict) else {}
    try:
        engine.edit_by_path(sess.model, node_path, changes, replace=replace)
    except Exception as e:
        return EditResult(
            ok=False, session_id=session_id,
            error=f"edit failed ({type(e).__name__}: {e}); node type may not be editable "
            "by path, or a property/value is invalid."[:300],
            notes=["No change was applied."],
        )
    applied: list[dict[str, Any]] = []
    for k, v in changes.items():
        entry: dict[str, Any] = {"target": node_path, "property": k, "to": _json_safe(v)}
        if isinstance(bparams, dict) and k in bparams:
            entry["from"] = _json_safe(bparams[k])
        applied.append(entry)
        sess.log_edit(node_path, {"property": k, "from": entry.get("from"), "to": entry["to"]})
    notes = ["Edit recorded. APSIM checks physical consistency at run time, not now — "
             "run_model will fail-closed with the engine's reason if it's inconsistent."]
    if replace:
        notes.insert(0, "replace=True: the property's existing value was cleared first, so an "
                        "array property (e.g. a report's VariableNames) is reset, not appended.")
    return EditResult(ok=True, session_id=session_id, applied=applied, notes=notes)


def add_output(
    session_id: str, variables: Any, report_name: str = "Report",
    events: Optional[list[str]] = None,
) -> EditResult:
    """Add report variables (any APSIM reporting expression, e.g.
    '[Soil].SoilWater.Drainage as drainage') so a run produces the outputs you want — not
    just the model's shipped columns. ``events`` (e.g. ["[Clock].EndOfDay"]) sets WHEN the
    report fires — the way to get a DAILY time series from a report that otherwise only fires
    at harvest. A per-layer soil array (e.g. '[Soil].SoilWater.SWmm') expands to one column
    per layer."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    if isinstance(variables, str):
        variables = [variables]
    if not isinstance(variables, list) or not variables:
        return EditResult(ok=False, session_id=session_id,
                          error="variables must be a non-empty list of APSIM report expressions.")
    try:
        engine.add_report_vars(sess.model, variables, report_name=report_name, events=events)
    except Exception as e:
        return EditResult(ok=False, session_id=session_id,
                          error=f"add_output failed ({type(e).__name__}: {e})."[:300])
    sess.log_edit(report_name, {"added_variables": list(variables), "events": events})
    return EditResult(
        ok=True, session_id=session_id,
        applied=[{"target": report_name, "added": v} for v in variables],
        notes=["Added. run_model then read_output. A variable path that doesn't resolve "
               "yields an empty/missing column rather than an error."],
    )


def _table_manifest(model: Any, fallback_frame: Any) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    for name in engine.result_tables(model):
        try:
            f = engine.results_frame(model, name)
        except Exception:
            f = None
        if f is not None and hasattr(f, "columns"):
            tables.append({"name": name, "n_rows": int(len(f)),
                           "columns": [str(c) for c in f.columns]})
    if not tables and fallback_frame is not None and hasattr(fallback_frame, "columns"):
        tables.append({"name": "Report", "n_rows": int(len(fallback_frame)),
                       "columns": [str(c) for c in fallback_frame.columns]})
    return tables


_MAX_FACTORS = 4
_MAX_TREATMENTS = 64


def _build_factor_specs(factors: Any) -> tuple[list[dict[str, str]], Optional[str]]:
    """Pure: validate the ``factors`` argument and turn each into an APSIM factor-spec
    string plus a label, WITHOUT touching the engine (so it is unit-tested without APSIM).
    Each input factor is either ``{'spec': '[Node].Property = v1, v2'}`` (used verbatim,
    for ranges or array indices) or ``{'path': '[Node].Property', 'values': [...]}`` (joined
    into that spec); an optional ``'name'`` labels the result column. Guards the factor and
    treatment counts so a factorial cannot explode. Returns ``(specs, error)``."""
    if not isinstance(factors, list) or not factors:
        return [], "`factors` must be a non-empty list of factor objects."
    if len(factors) > _MAX_FACTORS:
        return [], f"too many factors ({len(factors)}); max {_MAX_FACTORS}."
    specs: list[dict[str, str]] = []
    treatments = 1
    for i, f in enumerate(factors):
        if not isinstance(f, dict):
            return [], f"factor {i} must be an object with 'spec' or 'path'+'values'."
        raw = f.get("spec")
        if raw:
            spec = str(raw).strip()
            if "=" not in spec:
                return [], f"factor {i} spec must look like '[Node].Property = v1, v2': {spec!r}."
            n_levels = len([v for v in spec.split("=", 1)[1].split(",") if v.strip()])
        else:
            path, values = f.get("path"), f.get("values")
            if not path or not isinstance(values, list) or not values:
                return [], (f"factor {i} needs either 'spec' or both 'path' and a "
                            "non-empty 'values' list.")
            spec = f"{str(path).strip()} = " + ", ".join(str(v) for v in values)
            n_levels = len(values)
        if n_levels < 1:
            return [], f"factor {i} has no levels."
        treatments *= n_levels
        out: dict[str, str] = {"spec": spec}
        name = f.get("name")
        if name:
            out["name"] = str(name)
        specs.append(out)
    if treatments > _MAX_TREATMENTS:
        return [], (f"factorial too large: {treatments} treatments across {len(factors)} "
                    f"factor(s) (max {_MAX_TREATMENTS}); reduce factors or levels.")
    return specs, None


def run_model(
    session_id: str,
    factors: Optional[list[dict[str, Any]]] = None,
    permutation: bool = True,
) -> RunManifest:
    """Run the loaded model. Returns ONLY a manifest of the result tables (names, row
    counts, columns) — never the data. Pull data deliberately with read_output. Runs are
    serialised per session. Fail-closed: an engine error returns ok=False with the reason.

    With ``factors`` (a non-empty list of factor objects) it runs a FACTORIAL instead:
    every factor is crossed, and each result table gains a column per factor so read_output
    can aggregate by treatment. The session's current edits are persisted first and
    inherited by the experiment."""
    sess, err = _get_session(session_id)
    if err:
        return RunManifest(ok=False, session_id=session_id, run_id=None, status="failed", error=err)
    applied: list[dict[str, Any]] = []
    with sess.run_lock:
        try:
            if factors is None:
                frame = engine.run_model(sess.model)
                sess.results_model = None
            else:
                specs, ferr = _build_factor_specs(factors)
                if ferr:
                    return RunManifest(
                        ok=False, session_id=session_id, run_id=None, status="failed",
                        error=ferr, provenance=_provenance(sess))
                import os

                base = engine.save_model_to(
                    sess.model, os.path.join(sess.scratch_dir, "factorial_base.apsimx"))
                em = engine.run_factorial(
                    base, specs,
                    out_path=os.path.join(sess.scratch_dir, "factorial_exp.apsimx"),
                    permutation=permutation)
                frame = engine.results_frame(em, None)
                sess.results_model = em
                applied = specs
                for fs in specs:
                    sess.log_edit("factor", {"spec": fs["spec"], "name": fs.get("name")})
        except Exception as e:
            return RunManifest(
                ok=False, session_id=session_id, run_id=None, status="failed",
                error=f"APSIM run failed: {type(e).__name__}: {e}"[:400],
                provenance=_provenance(sess),
                notes=["No results were produced; nothing is fabricated. If you just edited "
                       "a soil/clock/manager value — or a factor targets a node that does not "
                       "exist — the engine may have rejected it; see the error."],
            )
        sess.n_runs += 1
        run_id = f"{sess.id}-run{sess.n_runs}"
        sess.last_run_id = run_id
    tables = _table_manifest(sess.results_model or sess.model, frame)
    notes = ["Only the table manifest is returned. Read data with "
             "read_output(session_id, table=..., mode='summary'|'rows'|'timeseries'|'aggregate')."]
    if applied:
        labels = ", ".join(fs.get("name") or fs["spec"] for fs in applied)
        notes.insert(0, f"Factorial: {len(applied)} factor(s) crossed ({labels}). Each table has "
                        "a column per factor — read_output(mode='aggregate', "
                        "group_by=[<factor name>]) compares treatments.")
    return RunManifest(
        ok=True, session_id=session_id, run_id=run_id, status="ok", tables=tables,
        factors=applied, provenance=_provenance(sess), notes=notes,
    )


def read_output(
    session_id: str,
    table: str = "Report",
    select: Optional[list[str]] = None,
    mode: str = "summary",
    group_by: Optional[list[str]] = None,
    agg: Optional[dict[str, str]] = None,
    resample: str = "none",
    limit: int = 200,
    offset: int = 0,
    round_to: int = 4,
    to_file: Optional[str] = None,
) -> OutputPage:
    """Read results from the last run — summarise-by-default + opt-in detail, bounded and
    honest about anything elided. ``mode``: 'summary' (per-column stats over ALL rows,
    the default), 'rows' (raw rows, paginated), 'timeseries' (resampled by a date column),
    'aggregate' (group_by + agg). ``select`` chooses columns; None returns all. ``to_file``
    (a .csv path) writes the full selected columns to disk instead — for results too big
    to return, without flooding the context window."""
    sess, err = _get_session(session_id)
    if err:
        return OutputPage(ok=False, table=table, mode=mode, error=err)
    if sess.last_run_id is None:
        return OutputPage(ok=False, table=table, mode=mode,
                          error="no results yet — call run_model first.")
    try:
        frame = engine.results_frame(sess.results_model or sess.model, table)
    except Exception as e:
        return OutputPage(ok=False, table=table, mode=mode,
                          error=f"could not read table '{table}' ({type(e).__name__}: {e}).")
    if frame is None or not hasattr(frame, "columns"):
        return OutputPage(ok=False, table=table, mode=mode,
                          error=f"table '{table}' has no data (check run_model's manifest for table names).")

    all_cols = [str(c) for c in frame.columns]
    if select:
        sel = [c for c in select if c in all_cols]
        missing = [c for c in select if c not in all_cols]
    else:
        sel, missing = all_cols, []
    omitted_cols = [c for c in all_cols if c not in sel]
    n_total = int(len(frame))
    lim = max(1, min(int(limit), _ROW_CAP))
    off = max(0, int(offset))
    columns_meta = [{"name": c, "dtype": str(frame[c].dtype)} for c in sel]
    notes: list[str] = []
    if missing:
        notes.append(f"requested columns not in the table (ignored): {missing}")

    # --- export: write the full selected columns (ALL rows) to CSV, bypassing the row cap ---
    if to_file:
        ok2, resolved = _validate_write_path(to_file, ext=".csv")
        if not ok2:
            return OutputPage(ok=False, table=table, mode="file", error=resolved)
        try:
            frame[sel].to_csv(resolved, index=False)
        except Exception as e:
            return OutputPage(ok=False, table=table, mode="file",
                              error=f"could not write CSV ({type(e).__name__}: {e}).")
        return OutputPage(
            ok=True, table=table, mode="file", columns=columns_meta, file=resolved,
            n_total_rows=n_total, n_returned=n_total, offset=0, has_more=False,
            elided={"columns_omitted": omitted_cols, "rows_omitted": 0, "reason": "written to file"},
            provenance=_provenance(sess),
            notes=notes + [f"wrote {n_total} rows x {len(sel)} columns to {resolved}"],
        )

    # --- summary (default): per-column stats over ALL rows, no truncation of data ---
    if mode == "summary":
        summ = [summary.column_stats(c, frame[c].tolist(), round_to=round_to).to_dict() for c in sel]
        return OutputPage(
            ok=True, table=table, mode="summary", columns=columns_meta, summary=summ,
            n_total_rows=n_total, n_returned=n_total, offset=0, has_more=False,
            elided={"columns_omitted": omitted_cols, "rows_omitted": 0,
                    "reason": "none — summary covers every row" if not omitted_cols
                    else "unselected columns omitted from the summary"},
            provenance=_provenance(sess),
            notes=notes + ["Per-column summary over all rows. Use mode='rows'/'timeseries' "
                           "for the underlying values."],
        )

    # --- aggregate: server-side group_by + agg ---
    if mode == "aggregate":
        if not group_by or not agg:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="aggregate mode needs group_by (list) and agg ({column: func}).")
        gb = [c for c in group_by if c in all_cols]
        aggd = {c: f for c, f in agg.items() if c in all_cols}
        if not gb or not aggd:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="group_by / agg reference columns not present in the table.")
        try:
            grouped = frame.groupby(gb).agg(aggd).reset_index()
        except Exception as e:
            return OutputPage(ok=False, table=table, mode=mode,
                              error=f"aggregate failed ({type(e).__name__}: {e}).")
        return _page_from_frame(grouped, "aggregate", off, lim, sess,
                                notes + [f"grouped by {gb}; agg {aggd}"], omitted_cols=[])

    # --- timeseries: resample by a date column (mean); raw rows if resample='none' ---
    if mode == "timeseries" and resample and resample != "none":
        rule = {"daily": "D", "monthly": "MS", "yearly": "YS", "seasonal": "QS"}.get(resample)
        if rule is None:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="resample must be one of: daily, monthly, yearly, seasonal, none.")
        date_col = next((c for c in all_cols if c.lower().endswith("today") or "date" in c.lower()), None)
        if date_col is None:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="no date column found to resample on (need e.g. Clock.Today).")
        try:
            import pandas as pd

            keep = [date_col] + [c for c in sel if c != date_col]
            df = frame[keep].copy()
            df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
            res = df.set_index(date_col).select_dtypes("number").resample(rule).mean().reset_index()
        except Exception as e:
            return OutputPage(ok=False, table=table, mode=mode,
                              error=f"timeseries resample failed ({type(e).__name__}: {e}).")
        return _page_from_frame(res, "timeseries", off, lim, sess,
                                notes + [f"resampled to {resample} means on {date_col}"], omitted_cols)

    # --- rows (default detail; also timeseries with resample='none') ---
    return _page_from_frame(frame[sel], "rows", off, lim, sess, notes, omitted_cols)


def _page_from_frame(
    frame: Any, mode: str, off: int, lim: int, sess: Any,
    notes: list[str], omitted_cols: list[str],
) -> OutputPage:
    """Paginate a (possibly derived) frame into an OutputPage with honest elision."""
    n_total = int(len(frame))
    page = frame.iloc[off:off + lim]
    recs = page.to_dict(orient="records")
    rows = [{str(k): _json_safe(v) for k, v in r.items()} for r in recs]
    has_more = off + lim < n_total
    rows_omitted = max(0, n_total - (off + len(rows)))
    reason_bits = []
    if has_more or rows_omitted:
        reason_bits.append("row cap / pagination")
    if omitted_cols:
        reason_bits.append("unselected columns")
    return OutputPage(
        ok=True, table="", mode=mode,
        columns=[{"name": str(c), "dtype": str(frame[c].dtype)} for c in frame.columns],
        rows=rows, n_total_rows=n_total, n_returned=len(rows), offset=off, has_more=has_more,
        elided={"columns_omitted": omitted_cols, "rows_omitted": rows_omitted,
                "reason": "; ".join(reason_bits) or "none"},
        provenance=_provenance(sess),
        notes=notes + ([f"rows {off}-{off + len(rows)} of {n_total}; raise offset for more."]
                       if has_more else []),
    )


def close_model(session_id: str) -> dict[str, Any]:
    """Close a session and clean its scratch dir. Idempotent."""
    closed = REGISTRY.close(session_id)
    return {
        "ok": True, "closed": closed, "session_id": session_id,
        "note": "session closed and scratch cleaned" if closed
        else "no such session (already closed or expired)",
    }


# ---------------------------------------------------------------------------
# data sources, structural edits, persistence
# ---------------------------------------------------------------------------
def _validate_write_path(path: str, ext: str = ".apsimx") -> tuple[bool, str]:
    """Sandbox a write target: must end in ``ext`` and, if APSIM_MCP_UPLOAD_DIR is set,
    resolve inside it (no traversal). Unlike a read, the file need not already exist."""
    import os

    p = os.path.abspath(os.path.expanduser(path))
    if not p.lower().endswith(ext):
        return False, f"path must end in {ext}"
    allowed = os.environ.get("APSIM_MCP_UPLOAD_DIR")
    if allowed:
        allowed_abs = os.path.abspath(os.path.expanduser(allowed))
        try:
            inside = os.path.commonpath([p, allowed_abs]) == allowed_abs
        except ValueError:
            inside = False
        if not inside:
            return False, f"path is outside the allowed dir ({allowed})"
    return True, p


def set_weather(
    session_id: str, mode: str = "point", lat: Optional[float] = None,
    lon: Optional[float] = None, start: Optional[int] = None, end: Optional[int] = None,
    met_path: Optional[str] = None,
) -> EditResult:
    """Attach climate to the loaded model: daily NASA POWER data for a point, or a
    user-supplied .met file.

    Point mode: give both start and end years, or neither. With neither, the model's
    Clock years are downloaded and the Clock is left as it is. With both, every Clock is
    set to 1 Jan start to 31 Dec end. The file's tav and amp are recomputed from the
    daily data."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    notes: list[str] = []
    entry: dict[str, Any] = {"target": "weather"}
    try:
        if mode == "met_file":
            import os

            if not met_path:
                return EditResult(ok=False, session_id=session_id,
                                  error="mode='met_file' needs met_path (a .met file).")
            if not os.path.isfile(met_path):
                return EditResult(ok=False, session_id=session_id,
                                  error=f"no such .met file: {met_path}")
            engine.set_weather_met(sess.model, met_path)
            src = f".met file {os.path.basename(met_path)}"
            years = _met_years(met_path)
        elif mode == "point":
            if lat is None or lon is None:
                return EditResult(ok=False, session_id=session_id,
                                  error="mode='point' needs both lat and lon.")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return EditResult(ok=False, session_id=session_id,
                                  error=f"lat/lon out of range: {lat}, {lon}")
            if (start is None) != (end is None):
                return EditResult(ok=False, session_id=session_id,
                                  error="give both start and end years, or neither (then "
                                        "the model's Clock years are used).")
            info = engine.set_weather_web(sess.model, lat, lon, start=start, end=end,
                                          out_dir=sess.scratch_dir) or {}
            s, e = info.get("start", start), info.get("end", end)
            years = f"{s}-{e}" if s is not None and e is not None else None
            src = f"NASA POWER at ({lat}, {lon})"
            notes.extend(_weather_notes(info, years))
            entry["clock_aligned"] = info.get("clock_aligned")
            if info.get("tav") is not None:
                entry["tav"], entry["amp"] = info["tav"], info["amp"]
        else:
            return EditResult(ok=False, session_id=session_id,
                              error="mode must be 'point' or 'met_file'.")
    except Exception as e:
        return EditResult(ok=False, session_id=session_id,
                          error=f"set_weather failed ({type(e).__name__}: {e})."[:300])
    sess.weather_source, sess.weather_years = src, years
    sess.log_edit("weather", {"source": src, "years": years})
    entry.update({"source": src, "years": years})
    return EditResult(ok=True, session_id=session_id, applied=[entry],
                      notes=notes or ["Weather attached."])


def _met_years(met_path: str) -> Optional[str]:
    """'first-last' years of data in a .met file, or None if it can't be read."""
    from . import metfile

    try:
        with open(met_path, encoding="utf-8", errors="replace") as f:
            yr = metfile.year_range(f.read())
    except Exception:
        return None
    return f"{yr[0]}-{yr[1]}" if yr else None


def _weather_notes(info: dict[str, Any], years: Optional[str]) -> list[str]:
    """Plain notes on what set_weather did to the years, the Clock and the header."""
    notes = [f"Weather attached: NASA POWER daily data for {years}."]
    if info.get("years_from") == "clock":
        notes.append("No years were given, so the model's Clock years were downloaded. "
                     "The Clock was not changed.")
    aligned = info.get("clock_aligned")
    if aligned is True:
        notes.append(f"Clock set to run over {years} to match the weather.")
    elif aligned is False:
        notes.append(f"The Clock was not changed ({info.get('clock_error')}). Set Clock "
                     f"Start and End inside {years} with edit before running, or the run "
                     "may fail on missing weather days.")
    if info.get("tav") is not None:
        notes.append(f"tav = {info['tav']} and amp = {info['amp']} (oC) recomputed from "
                     "the daily data.")
    elif info:
        notes.append("tav and amp could not be recomputed; the downloaded header values "
                     "were kept.")
    return notes


def set_soil(session_id: str, lat: Optional[float] = None, lon: Optional[float] = None) -> EditResult:
    """Attach a soil profile for a point from ISRIC SoilGrids (a 250 m global grid) to the
    loaded model. The profile has six layers down to 1 m, the depth SoilGrids covers."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    if lat is None or lon is None:
        return EditResult(ok=False, session_id=session_id, error="set_soil needs both lat and lon.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return EditResult(ok=False, session_id=session_id, error=f"lat/lon out of range: {lat}, {lon}")
    try:
        info = engine.set_soil_web(sess.model, lat, lon) or {}
    except Exception as e:
        return EditResult(ok=False, session_id=session_id,
                          error=f"set_soil failed ({type(e).__name__}: {e})."[:300])
    depth_cm = int(info.get("depth_mm", 1000)) // 10
    src = f"ISRIC SoilGrids 2.0 at ({lat}, {lon}), 0-{depth_cm} cm"
    sess.soil_source = src
    sess.log_edit("soil", {"source": src})
    return EditResult(
        ok=True, session_id=session_id,
        applied=[{"target": "soil", "source": src, "layers_mm": info.get("layers_mm")}],
        notes=[f"Soil attached from a coarse global grid, not a paddock survey. It stops at "
               f"{depth_cm} cm, the depth SoilGrids covers, so roots can't use water below "
               "that. Every SoilCrop gets LL = LL15 and generic KL and XF values."])


def save_model(session_id: str, path: str) -> dict[str, Any]:
    """Write the current configured model (with every edit applied) to a .apsimx file so it
    can be reopened or shared. Honours APSIM_MCP_UPLOAD_DIR as a write jail."""
    sess, err = _get_session(session_id)
    if err:
        return {"ok": False, "session_id": session_id, "error": err}
    ok2, resolved = _validate_write_path(path)
    if not ok2:
        return {"ok": False, "session_id": session_id, "error": resolved}
    try:
        engine.save_model_to(sess.model, resolved)
    except Exception as e:
        return {"ok": False, "session_id": session_id,
                "error": f"save failed ({type(e).__name__}: {e})."[:300]}
    return {"ok": True, "session_id": session_id, "path": resolved, "edits": list(sess.edits),
            "note": "current configured model (with all edits) written to disk"}


def list_variables(session_id: str, node_path: str) -> VariableList:
    """List the reportable member names under a node — the real names (LAI, SWmm, …) so you
    build add_output expressions from real names, not guesses. Get ``node_path`` from
    inspect(session_id) (e.g. '.Simulations.Simulation.Field.Maize.Leaf'), then form report
    expressions like '[Maize].Leaf.LAI'. Some members are themselves sub-nodes — inspect
    those deeper to reach their variables."""
    sess, err = _get_session(session_id)
    if err:
        return VariableList(ok=False, node_path=node_path or "", error=err)
    if not node_path:
        return VariableList(ok=False, node_path="",
                            error="node_path is required — get one from inspect(session_id).")
    try:
        info = engine.inspect_params_by_path(sess.model, node_path)
    except Exception as e:
        return VariableList(ok=False, node_path=node_path,
                            error=f"could not inspect '{node_path}': {type(e).__name__}: {e}"[:200])
    params = info.get("Parameters", info) if isinstance(info, dict) else {}
    names = sorted(k for k in params if k not in _NODE_NOISE)
    last = node_path.rstrip(".").split(".")[-1]
    example = f"[{last}].{names[0]}" if names else None
    notes = ["Some members are sub-nodes, not values — if one doesn't resolve in a run, "
             f"inspect(path='{node_path}.<member>') to go a level deeper."]
    if names:
        notes.insert(0, f"{len(names)} member(s) under '{last}'. Add one to a report via "
                        f'add_output, e.g. "{example} as {names[0].lower()}".')
    return VariableList(ok=bool(names), node_path=node_path, variables=names,
                        example=example, notes=notes)


def run_points(
    source: str, points: Any, variable: str = "Yield", agg: str = "mean",
    source_type: str = "example", start: Optional[int] = None, end: Optional[int] = None,
    with_soil: bool = True, report_name: Optional[str] = None,
) -> PointsResult:
    """Run a base model at many georeferenced points -> one metric per point: a mappable table
    for a choropleth / site map. The base is reloaded fresh per point and each point
    fail-closes on its own. APSIM is a POINT model, so this is many independent site runs, not
    a native spatial grid. ``variable`` must be a column the base model already reports (e.g.
    'Yield'); add it to the base first if it isn't there. ~10-30 s per point (network-bound)."""
    if not isinstance(points, list) or not points:
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error="points must be a non-empty list of {label?, lat, lon}.")
    if len(points) > _MAX_POINTS:
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error=f"too many points ({len(points)}); max {_MAX_POINTS} per call.")
    if agg not in ("mean", "median", "min", "max", "sum", "last"):
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error="agg must be one of mean|median|min|max|sum|last.")
    if source_type not in ("example", "path"):
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error="source_type must be 'example' or 'path'.")
    if source_type == "path":
        ok, resolved = _validate_upload_path(source)
        if not ok:
            return PointsResult(ok=False, variable=variable, agg=agg, error=resolved)
        source = resolved
    if (start is None) != (end is None):
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error="give both start and end years, or neither (then the base "
                                  "model's Clock years are used).")
    try:
        rows = engine.run_points(source, points, variable, agg=agg, source_type=source_type,
                                 start=start, end=end, with_soil=with_soil, report_name=report_name)
    except Exception as e:
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error=f"run_points could not start: {type(e).__name__}: {e}"[:300])
    n_ok = sum(1 for r in rows if r.get("ok"))
    n_soil = sum(1 for r in rows if r.get("soil_ok"))
    spans = sorted({r["weather_years"] for r in rows if r.get("weather_years")})
    soil_note = (f"a SoilGrids soil for its own lat/lon at {n_soil}/{len(rows)} points (0-100 "
                 "cm; the rest ran on the base model's soil, see soil_error)"
                 if with_soil else "the base model's soil")
    return PointsResult(
        ok=n_ok > 0, variable=variable, agg=agg, points=rows,
        provenance={"model_source": source, "engine": _engine_label(),
                    "weather_source": "NASA POWER",
                    "weather_years": ", ".join(spans) or None,
                    "soil_source": "ISRIC SoilGrids 2.0 at each point, 0-100 cm"
                    if with_soil else None},
        notes=[
            f"{n_ok}/{len(rows)} points ran. Each = NASA POWER climate + {soil_note}; APSIM "
            "model estimates, not measurements — map RELATIVE differences, not absolute values.",
            "APSIM is a point model: this is many independent site runs, not a spatial grid. A "
            "point with ok=false failed on its own and did not stop the others.",
        ],
    )
