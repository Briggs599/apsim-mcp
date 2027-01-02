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

import copy
import datetime as _dt
import functools
import math
import re
from collections.abc import Callable
from typing import Any, Optional, TypeVar

from . import chirps, daymet, engine, era5, frames, history, initial, metsource, silo, summary
from .errors import format_error, is_timeout
from .models import (
    EditResult,
    ExampleList,
    InitialConditionsResult,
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
    """Coerce a pandas/numpy scalar to a JSON-safe value. NaN, inf, NaT and NA become None
    (fastmcp rejects a whole result that holds inf). Dates become 'YYYY-MM-DD' at midnight,
    else ISO 8601."""
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if summary.is_missing(v):
        return None
    if isinstance(v, (_dt.date, _dt.time)):
        return summary.date_text(v)
    if type(v).__name__ == "datetime64":  # numpy: .item() may give an int of nanoseconds
        try:
            import pandas as pd

            return summary.date_text(pd.Timestamp(v))
        except Exception:
            return str(v)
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
    """'APSIM Next Gen 2026.7.8065.0 via apsimNGpy'. The version lookup is cached in
    engine.engine_version, so this does not start a process per call."""
    try:
        ver = engine.engine_version()
    except Exception:
        ver = None
    return f"APSIM Next Gen {ver} via apsimNGpy" if ver else "APSIM Next Gen via apsimNGpy"


def _provenance(sess: Any) -> dict[str, Any]:
    return Provenance(
        model_source=sess.source,
        engine=_engine_label(),
        weather_source=getattr(sess, "weather_source", None),
        weather_years=getattr(sess, "weather_years", None),
        soil_source=getattr(sess, "soil_source", None),
        edits=list(sess.edits),
        notes=[
            "This is the model in model_source plus every edit listed. Its results are model "
            "estimates, so check them against local data."
        ],
    ).to_dict()


def _results_provenance(sess: Any) -> dict[str, Any]:
    """Provenance of the results being read: the snapshot taken when the last successful
    run finished, so edits made after it are not reported as part of it."""
    snap = getattr(sess, "run_provenance", None)
    return copy.deepcopy(snap) if snap else _provenance(sess)


def _edits_since_run_note(sess: Any) -> list[str]:
    snap = getattr(sess, "run_provenance", None)
    if not snap:
        return []
    n_new = len(sess.edits) - sum(e.get("target") != "factor" for e in snap.get("edits", []))
    if n_new <= 0:
        return []
    return [f"{n_new} edit(s) were made after this run and are not in these results. "
            "Call run_model again to include them."]


def _get_session(session_id: str) -> tuple[Optional[Any], Optional[str]]:
    if not session_id:
        return None, "session_id is required. Call open_model first."
    sess = REGISTRY.get(session_id)
    if sess is None:
        return None, (
            f"Unknown or expired session '{session_id}'. A session closes after 30 idle minutes, "
            "when the server restarts, or when a ninth model is opened and it is the least "
            "recently used. Call open_model again and re-apply the edits."
        )
    return sess, None


_F = TypeVar("_F", bound=Callable[..., Any])


def _session_locked(fn: _F) -> _F:
    """Hold the session's lock for the whole call, so two tools never use one session's
    model at the same time (fastmcp 4 runs tools in parallel worker threads). The first
    argument must be the session_id. An unknown session runs unlocked and fails in the
    tool body with the usual message."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        sid = args[0] if args else kwargs.get("session_id")
        sess = REGISTRY.get(sid) if sid else None
        if sess is None:
            return fn(*args, **kwargs)
        with sess.run_lock:
            try:
                return fn(*args, **kwargs)
            finally:
                REGISTRY.touch(sess)

    return wrapper  # type: ignore[return-value]


def _upload_root() -> Optional[str]:
    """APSIM_MCP_UPLOAD_DIR as an absolute path, or None when it is unset. A relative
    value is taken from the folder the server was started in."""
    import os

    allowed = os.environ.get("APSIM_MCP_UPLOAD_DIR")
    if not allowed:
        return None
    return os.path.normpath(os.path.join(engine.LAUNCH_CWD, os.path.expanduser(allowed)))


def _resolve_user_path(path: str) -> str:
    """Make a user-supplied path absolute. A relative path is read from
    APSIM_MCP_UPLOAD_DIR when it is set, else from the folder the server was started in.
    The process cwd is not used: once the engine starts it is the engine workdir."""
    import os

    p = os.path.expanduser(str(path))
    if not os.path.isabs(p):
        p = os.path.join(_upload_root() or engine.LAUNCH_CWD, p)
    return os.path.normpath(p)


def _is_within(child: str, parent: str, pathmod: Any = None) -> bool:
    """True if ``child`` is ``parent`` or inside it. Compares case-folded paths, so
    ``d:\\Models\\x`` is inside ``D:\\models`` on Windows. ``pathmod`` is for tests."""
    import os

    pm = pathmod or os.path
    c = pm.normcase(pm.normpath(child))
    r = pm.normcase(pm.normpath(parent))
    try:
        return pm.commonpath([c, r]) == r
    except ValueError:  # different drives on Windows
        return False


def _jail_error(real_path: str) -> Optional[str]:
    """None if ``real_path`` (already passed through realpath) is allowed, else the error.
    With APSIM_MCP_UPLOAD_DIR set, the path must sit inside it after symlinks are
    followed on both sides."""
    import os

    root = _upload_root()
    if root is None or _is_within(real_path, os.path.realpath(root)):
        return None
    return f"path is outside the allowed uploads dir ({os.environ.get('APSIM_MCP_UPLOAD_DIR')})"


def _is_apsim_file(name: str) -> bool:
    """True for a name under %root%, APSIM's own folder, that doesn't climb out of it."""
    return name.strip().lower().startswith("%root%") and ".." not in re.split(r"[\\/]", name)


def _model_weather_error(path: str) -> Optional[str]:
    """The upload limit for the weather files a model names, in its Weather nodes or as factor
    levels. Weather this server downloaded, and APSIM's own files, may sit outside the folder.
    So may a Windows path on another system, where it can't be read: opening such a model is
    how its weather gets replaced."""
    import json
    import os

    if _upload_root() is None:
        return None
    try:
        with open(path, encoding="utf-8-sig") as fh:
            tree = json.load(fh)
    except (OSError, ValueError):
        return ("this .apsimx is not valid JSON, so the weather files it names can't be checked "
                "against APSIM_MCP_UPLOAD_DIR. Open it in APSIM and save it again.")
    names: list[Any] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        kind = str(node.get("$type", "")).split(",")[0].strip().rsplit(".", 1)[-1]
        if kind == "Weather":
            names.extend(node.get(p) for p in engine._WEATHER_FILE_PROPS)
        elif kind in ("Factor", "CompositeFactor"):
            for spec in [node.get("Specification"), *(node.get("Specifications") or [])]:
                target, _, levels = str(spec or "").partition("=")
                if target.strip().split(".")[-1].lower() in _WEATHER_FILE_KEYS:
                    names.extend(levels.split(","))
        for child in node.get("Children") or []:
            walk(child)

    walk(tree)
    for name in names:
        name = name.strip().strip("\"'") if isinstance(name, str) else ""
        if not name or _is_apsim_file(name):
            continue
        if os.name != "nt" and re.match(r"[A-Za-z]:|\\\\", name) and ".." not in name:
            continue
        real = os.path.realpath(engine.absolutise_file_name(name.replace("\\", os.sep),
                                                            os.path.dirname(path)))
        err = _jail_error(real)
        if err:
            own = (engine._sessions_root(), engine.examples_beside_bin(engine.find_apsim_bin()))
            if not any(d and _is_within(real, os.path.realpath(d)) for d in own):
                return f"the model's weather file {name!r}: {err}"
    return None


def _validate_upload_path(path: str) -> tuple[bool, str]:
    """Sandbox a user-supplied .apsimx path: must exist, be a .apsimx file, and — if
    APSIM_MCP_UPLOAD_DIR is set — resolve INSIDE that directory (no path traversal), as
    must the weather files it names."""
    import os

    p = os.path.realpath(_resolve_user_path(path))
    if not p.lower().endswith(".apsimx"):
        return False, "source must be a path to a .apsimx file"
    jail_err = _jail_error(p)
    if jail_err:  # checked before existence, so nothing is said about files outside
        return False, jail_err
    if not os.path.isfile(p):
        return False, f"no such .apsimx file: {p}"
    met_err = _model_weather_error(p)
    if met_err:
        return False, met_err
    return True, p


def _example_name_error(source: Any) -> Optional[str]:
    """None if ``source`` looks like a bundled example name. apsimNGpy loads any string
    ending in .apsimx as a file, so a path passed as an 'example' would skip the upload
    jail; reject it and point to source_type='path'."""
    s = str(source)
    if s.lower().endswith(".apsimx") or "/" in s or "\\" in s:
        return ("source_type='example' takes a bundled model name such as 'Wheat' (see "
                "list_models). To open a file, use source_type='path'.")
    return None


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
    # ensure_engine raises a plain RuntimeError whose message is already actionable; other
    # exceptions (bad example name / corrupt file) surface with their type and root cause.
    if type(e) is RuntimeError and len(str(e)) <= 1500:
        return str(e)
    return format_error(e)


# apsimNGpy editor options that only make sense together in one call (cultivar and
# report editors). Any of these in ``changes`` sends the whole edit as one engine call.
_GROUPED_EDIT_KEYS = frozenset({
    "plant", "commands", "command", "values", "rename", "template", "managers", "sowed",
    "report_name", "variable_spec", "set_event_names",
})


def _edit_failure(
    session_id: str, node_path: str, changes: dict[str, Any], failed: dict[str, Any],
    applied: list[dict[str, Any]], together: bool, e: Exception,
) -> EditResult:
    """The ok=False result for an edit that stopped part-way. ``applied`` holds what the
    engine accepted before the failure; it is already in the session's edit log."""
    keys = list(changes)
    failed_keys = list(failed)
    done = [a["property"] for a in applied]
    not_tried = [k for k in keys if k not in done and k not in failed_keys]
    what = ", ".join(repr(k) for k in failed_keys)
    notes: list[str] = []
    if done:
        notes.append(f"Applied and logged before the failure: {done}. These changes are in "
                     "the model now; edit them back if you did not want them on their own.")
    elif together:
        notes.append("This edit was sent as one engine call (cultivar and report options go "
                     "together). The engine may have applied part of it before failing; "
                     "inspect the node to check.")
    else:
        notes.append("No change was applied.")
    if not_tried:
        notes.append(f"Not attempted: {not_tried}.")
    return EditResult(
        ok=False, session_id=session_id, applied=applied,
        skipped=[{"target": node_path, "property": k} for k in failed_keys + not_tried],
        error=f"edit failed: could not set {what} on {node_path}: "
        f"{format_error(e, limit=800)}. The node type may not be editable by path, or the "
        "property name or value is invalid.",
        notes=notes,
    )


def _is_number(v: Any) -> bool:
    """True for a finite number or text that reads as one ('80', ' 1.5e3 ')."""
    if isinstance(v, bool) or v is None:
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(v)
    if isinstance(v, str):
        try:
            return math.isfinite(float(v.strip()))
        except ValueError:
            return False
    return False


def _check_layers(current: Any, changes: dict[str, Any]) -> Optional[str]:
    """Reject a single value, or a list of another length, for a per-layer number array.
    apsimNGpy writes what it is given from the top layer down and leaves the rest, so a
    short list would change part of the profile without an error."""
    if not isinstance(current, dict):
        return None
    for k, v in changes.items():
        now = current.get(k)
        if not isinstance(now, (list, tuple)) or len(now) < 2:
            continue
        filled = [x for x in now if not summary.is_missing(x)]
        if not filled or not all(map(_is_number, filled)):
            continue
        n = len(v) if isinstance(v, (list, tuple)) else 1
        if n != len(now):
            return (f"{k} holds {len(now)} values, one per layer, and you gave {n}. Give all "
                    f"{len(now)}. The current values are {list(now)}.")
    return None


def _check_numeric_changes(current: Any, changes: dict[str, Any]) -> Optional[str]:
    """Reject a non-numeric value for a property whose current value is a number (for
    example a manager's ``Amount``). apsimNGpy stores manager values as text, so 'abc'
    would be accepted now and only fail later, inside the run."""
    if not isinstance(current, dict):
        return None
    bad = []
    for k, v in changes.items():
        if k not in current or isinstance(v, (list, tuple, dict)):
            continue
        old = current[k]
        if _is_number(old) and not _is_number(v):
            bad.append(f"{k} (current value {_json_safe(old)!r}, got {_json_safe(v)!r})")
    if not bad:
        return None
    return ("these properties hold numbers, so the new value must be a number: "
            + "; ".join(bad) + ".")


# ---------------------------------------------------------------------------
# primitive tools
# ---------------------------------------------------------------------------
def list_models(filter: Optional[str] = None) -> ExampleList:
    """List the bundled APSIM models you can open (crops, pastures, trees, soil-only sims
    and more). Optional case-insensitive name filter."""
    try:
        ex = engine.list_examples()
    except Exception as e:
        return ExampleList(ok=False, error=f"could not list models: {format_error(e, limit=600)}")
    if not ex:
        # No examples almost always means no engine. Say why instead of "0 model(s)".
        try:
            reason = engine.check_engine_ready()
        except Exception as e:
            reason = format_error(e, limit=600)
        return ExampleList(
            ok=False,
            error=reason or "no bundled APSIM examples were found. The Examples folder should "
            "sit beside APSIM's bin folder; reinstall APSIM, or open your own file with "
            "open_model(source=<path>, source_type='path').",
        )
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
    if source_type == "example" and _example_name_error(source):
        return ModelSummary(ok=False, session_id=None, source=source,
                            error=_example_name_error(source))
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


# apsimNGpy can't read a Clock without both dates; the Sorghum example ships like that. APSIM runs
# it: Clock.StartDate and EndDate in ApsimX's Models/Clock.cs fall back to the weather file's.
_NO_DATES = ("this Clock has no date set for Start or End, so its values can't be read. You can "
             "still run the model: APSIM uses the first or last day of the weather file for a "
             "missing date. To choose the years yourself, set both Start and End with edit.")


@_session_locked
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
                            error=f"could not list '{node_type}' ({format_error(e, limit=300)}).")
        return NodeList(ok=True, session_id=session_id, node_type=node_type, nodes=nodes,
                        notes=["names of that node type; use one where a model_name / cultivar "
                               "is asked for." if nodes else
                               "Nothing found. Either the model has none, or that is not the "
                               "class name: check it before you say the model has none."])
    if path:
        try:
            params = engine.inspect_params_by_path(sess.model, path)
        except Exception as e:
            if "'NoneType' object has no attribute 'Year'" in str(e):
                return NodeInfo(ok=False, session_id=session_id, node_path=path, error=_NO_DATES)
            return NodeInfo(
                ok=False, session_id=session_id, node_path=path,
                error=f"could not inspect '{path}' ({type(e).__name__}: {e})"[:400]
                + ". Call inspect with no path for the model tree.",
            )
        if not params:
            return NodeInfo(
                ok=False, session_id=session_id, node_path=path,
                error="node not found or has no inspectable parameters; call inspect with no "
                "path for the model tree.",
            )
        p = params.get("Parameters", params) if isinstance(params, dict) else {"value": params}
        return NodeInfo(ok=True, session_id=session_id, node_path=path, parameters=_json_safe_deep(p))
    return _model_summary(sess, engine.describe_model(sess.model))


# Edit keys that name a weather file (apsimNGpy's Weather editor accepts all three).
_FILE_KEYS = ("FileName", "weather_file", "met_file")


def _absolutise_file_changes(sess: Any, changes: dict[str, Any]) -> tuple[dict[str, Any], Optional[str]]:
    """Make a weather file name in an edit absolute, so it still resolves once the model
    runs from scratch. A relative name is read from the folder of the model the session
    was opened from; for a bundled example, from the upload dir or the launch folder.
    The result must pass the upload jail. Returns ``(changes, error)``."""
    import os

    if not any(isinstance(changes.get(k), str) for k in _FILE_KEYS):
        return changes, None
    src = str(sess.source)
    if src.lower().endswith(".apsimx") and os.path.isabs(src):
        base = os.path.dirname(src)
    else:
        base = _upload_root() or engine.LAUNCH_CWD
    out = dict(changes)
    for k in _FILE_KEYS:
        v = out.get(k)
        if not isinstance(v, str) or not v.strip() or _is_apsim_file(v):
            continue
        real = os.path.realpath(engine.absolutise_file_name(os.path.expanduser(v), base))
        err = _jail_error(real)
        if err:
            return changes, f"{k}: {err}"
        out[k] = real
    return out, None


@_session_locked
def edit(session_id: str, node_path: str, changes: dict[str, Any],
         replace: bool = False) -> EditResult:
    """Set arbitrary properties on a node (any manager param, soil layer array, clock,
    weather, report). Records old->new to the session edit log. APSIM validates physical
    consistency at RUN time, so an inconsistent edit fails-closed later in run_model.
    ``replace=True`` clears the property's existing value first, so an ARRAY property (e.g. a
    report's VariableNames) is reset instead of appended to. Properties are set one at a
    time: if one fails, those before it stay applied and logged, and the result names the
    one that failed and any not attempted."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    if not isinstance(changes, dict) or not changes:
        return EditResult(ok=False, session_id=session_id,
                          error="changes must be a non-empty object of {property: value}.")
    changes, ferr = _absolutise_file_changes(sess, changes)
    if ferr:
        return EditResult(ok=False, session_id=session_id, error=ferr,
                          notes=["No change was applied."])
    try:
        before = engine.inspect_params_by_path(sess.model, node_path)
    except Exception:
        before = {}  # the edit itself reports a bad path; 'from' is just left out
    bparams = before.get("Parameters", before) if isinstance(before, dict) else {}
    type_err = _check_numeric_changes(bparams, changes) or _check_layers(bparams, changes)
    if type_err:
        return EditResult(ok=False, session_id=session_id, error=type_err,
                          notes=["No change was applied."])
    old_vars = bparams.get("VariableNames") if isinstance(bparams, dict) else None
    old_vars = list(old_vars) if isinstance(old_vars, (list, tuple)) else []
    new_vars = [x for k in ("VariableNames", "variable_spec")
                if isinstance(v := _as_list(changes.get(k)), list) for x in v]
    clash = _taken_names([] if replace else old_vars, new_vars)
    if clash:
        return EditResult(ok=False, session_id=session_id, error=_taken_error(node_path, clash),
                          notes=["No change was applied."])

    if "EventNames" in changes and old_vars:  # a report; apsimNGpy refuses or ignores it
        return EditResult(
            ok=False, session_id=session_id, notes=["No change was applied."],
            error="edit can't change a report's events. Use add_output(report_name="
            f"'{node_path.rsplit('.', 1)[-1]}', variables=[...], events=[...]). It needs at least "
            "one variable, and one that is already in the report will do.")

    # Send one property per engine call, so if property 3 of 4 fails we know (and log)
    # that 1 and 2 were applied. Cultivar and report edits are the exception: their
    # options (plant, commands, variable_spec, ...) only work together, so they go as one.
    together = bool(_GROUPED_EDIT_KEYS & set(changes))
    batches = [dict(changes)] if together else [{k: v} for k, v in changes.items()]
    applied: list[dict[str, Any]] = []
    for batch in batches:
        try:
            engine.edit_by_path(sess.model, node_path, batch, replace=replace)
        except Exception as e:
            return _edit_failure(session_id, node_path, changes, batch, applied, together, e)
        for k, v in batch.items():
            if k == "VariableNames" and not replace:  # the engine adds these to the list
                v = old_vars + [x for x in new_vars if x not in old_vars]
            entry: dict[str, Any] = {"target": node_path, "property": k, "to": _json_safe_deep(v)}
            if isinstance(bparams, dict) and k in bparams:
                entry["from"] = _json_safe_deep(bparams[k])
            applied.append(entry)
            if k.lower() in _WEATHER_FILE_KEYS and isinstance(v, str):
                import os

                sess.weather_source, sess.weather_years = f".met file {os.path.basename(v)}", None
            sess.log_edit(node_path, {"property": k, "from": entry.get("from"), "to": entry["to"]})
    notes = ["Edit recorded. APSIM checks that values make sense together only when it runs, so "
             "a bad one shows up as a run_model error."]
    if replace:
        notes.insert(0, "replace=True: a report's VariableNames are reset, not appended to. It "
                        "changes nothing for other properties.")
    elif old_vars and "VariableNames" in changes:
        notes.insert(0, "The variables were added to the report's list. Use replace=True to reset "
                        "the list instead.")
    return EditResult(ok=True, session_id=session_id, applied=applied, notes=notes)


def _taken_names(now: list[Any], variables: list[Any]) -> list[str]:
    """Aliases in ``variables`` already used for something else, in the report's list ``now``
    or earlier in ``variables``. APSIM would write two columns with one name, and the table
    could not be read."""
    def alias(v: Any) -> Optional[str]:
        m = re.search(r"\s+as\s+(\S+)\s*$", str(v), re.IGNORECASE)
        return m.group(1) if m else None

    have = {alias(v): str(v).strip() for v in now if alias(v)}
    return [a for v in variables
            if (a := alias(v)) and have.setdefault(a, str(v).strip()) != str(v).strip()]


def _taken_error(report: str, clash: list[str]) -> str:
    return (f"{report} already has a column named {', '.join(clash)}, or this call names it twice. "
            "Use another name, or set the whole list with "
            "edit(<report path>, {'VariableNames': [...]}, replace=True).")


def _report_variables(model: Any, report_name: str) -> list[Any]:
    """The report's current VariableNames, or [] if they can't be read."""
    try:
        path = next(p for p in engine.list_of_type(model, "Models.Report", fullpath=True)
                    if p.rsplit(".", 1)[-1] == report_name)
        info = engine.inspect_params_by_path(model, path)
        return list(info.get("Parameters", info).get("VariableNames") or [])
    except Exception:
        return []


@_session_locked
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
    if isinstance(events, str):
        events = [events]  # not list("[Clock].EndOfDay"), one event per character
    if events is not None and (not isinstance(events, list)
                               or not all(isinstance(e, str) for e in events)):
        return EditResult(ok=False, session_id=session_id,
                          error="events must be a list of APSIM event names, e.g. "
                          '["[Clock].EndOfDay"].')
    reports = engine.list_of_type(sess.model, "Models.Report")
    if reports and report_name not in reports:
        return EditResult(ok=False, session_id=session_id,
                          error=f"no report named '{report_name}'. Reports in this model: "
                          f"{', '.join(reports)}.")
    clash = _taken_names(_report_variables(sess.model, report_name), variables)
    if clash:
        return EditResult(ok=False, session_id=session_id, error=_taken_error(report_name, clash))
    try:
        engine.add_report_vars(sess.model, variables, report_name=report_name, events=events)
    except Exception as e:
        msg = f"add_output failed: {format_error(e, limit=800)}"
        if "NoneType" in str(e):
            msg = (f"add_output failed: no report named '{report_name}' was found. "
                   f"{format_error(e, limit=600)}")
        return EditResult(ok=False, session_id=session_id, error=msg)
    sess.log_edit(report_name, {"added_variables": list(variables), "events": events})
    return EditResult(
        ok=True, session_id=session_id,
        applied=[{"target": report_name, "added": v} for v in variables],
        notes=["Added. run_model then read_output. APSIM checks the names when it runs: a "
               "variable or event that doesn't exist fails the run, and every later run until you "
               "fix it. Take out a bad variable with edit(<report path>, {'VariableNames': "
               "[the lines to keep]}, replace=True)."]
        + (["events replaced the report's old ones, so every column is now written at the new "
            "times."] if events else []),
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


_WEATHER_FILE_KEYS = frozenset({"filename", "weather_file", "met_file"})
_MAX_FACTORS = 4
_MAX_TREATMENTS = 64
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_RANGE_RE = re.compile(rf"^\s*({_NUM})\s+to\s+({_NUM})\s+step\s+({_NUM})\s*$", re.IGNORECASE)


def _count_levels(items: list[str]) -> tuple[int, Optional[str]]:
    """Count factor levels. Each item is one level, except APSIM's range syntax
    'start to end step size', which counts every value in the range."""
    n = 0
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        m = _RANGE_RE.match(text)
        if m:
            start, end, step = (float(x) for x in m.groups())
            if step <= 0 or end < start:
                return 0, (f"range {text!r} needs start <= end and a positive step.")
            n += int(math.floor((end - start) / step + 1e-9)) + 1
        elif re.search(r"\bto\b", text, re.IGNORECASE) and re.search(r"\bstep\b", text,
                                                                       re.IGNORECASE):
            return 0, f"could not read the range {text!r}; write it as 'start to end step size'."
        else:
            n += 1
    return n, None


def _spell_out(items: list[str]) -> str:
    """The levels as APSIM's comma list, with each range written out. APSIM reads one range per
    factor, ignores any level after it, and can lose the last value of a decimal range."""
    out: list[str] = []
    for item in items:
        m = _RANGE_RE.match(str(item))
        if m:
            start, _, step = (float(x) for x in m.groups())
            out += [f"{start + i * step:.10g}" for i in range(_count_levels([item])[0])]
        else:
            out.append(str(item).strip())
    return ", ".join(out)


def _factor_columns(specs: list[dict[str, str]]) -> list[str]:
    """The result column each factor adds: its name, or else the last part of the
    property path (what apsimNGpy uses when no name is given)."""
    return [fs.get("name") or fs["spec"].split("=", 1)[0].strip().split(".")[-1]
            for fs in specs]


def _factor_file_error(sess: Any, specs: list[dict[str, str]]) -> Optional[str]:
    """Weather files used as factor levels follow the same rules as in an edit: made absolute
    here, in ``specs``, and kept inside APSIM_MCP_UPLOAD_DIR."""
    for fs in specs:
        target, _, levels = fs["spec"].partition("=")
        if target.strip().split(".")[-1].lower() not in _WEATHER_FILE_KEYS:
            continue
        names = []
        for level in levels.split(","):
            name = level.strip().strip("\"'")
            full, err = _absolutise_file_changes(sess, {"FileName": name})
            if err:
                return f"weather file {name!r}: {err.removeprefix('FileName: ')}"
            names.append(full["FileName"])
        fs["spec"] = f"{target.strip()} = {', '.join(names)}"
    return None


def _build_factor_specs(factors: Any, permutation: bool = True) -> tuple[list[dict[str, str]], Optional[str]]:
    """Pure: validate the ``factors`` argument and turn each into an APSIM factor-spec
    string plus a label, WITHOUT touching the engine (so it is unit-tested without APSIM).
    Each input factor is either ``{'spec': '[Node].Property = v1, v2'}`` or
    ``{'path': '[Node].Property', 'values': [...]}`` (joined into that spec). Ranges are
    written out as levels. An optional ``'name'`` labels the result column. Guards the factor and
    treatment counts so a factorial cannot explode. Returns ``(specs, error)``."""
    if not isinstance(factors, list) or not factors:
        return [], "`factors` must be a non-empty list of factor objects."
    if len(factors) > _MAX_FACTORS:
        return [], f"too many factors ({len(factors)}); max {_MAX_FACTORS}."
    specs: list[dict[str, str]] = []
    treatments = 1 if permutation else 0
    for i, f in enumerate(factors):
        if not isinstance(f, dict):
            return [], f"factor {i} must be an object with 'spec' or 'path'+'values'."
        raw = f.get("spec")
        if raw:
            spec = str(raw).strip()
            if "=" not in spec:
                return [], f"factor {i} spec must look like '[Node].Property = v1, v2': {spec!r}."
            target, _, text = spec.partition("=")
            levels = text.split(",")
            n_levels, lerr = _count_levels(levels)
            if lerr:
                return [], f"factor {i}: {lerr}"
        else:
            path, values = f.get("path"), f.get("values")
            if not path or not isinstance(values, list) or not values:
                return [], (f"factor {i} needs either 'spec' or both 'path' and a "
                            "non-empty 'values' list.")
            if any("," in str(v) for v in values):
                return [], (f"factor {i}: a level can't contain a comma, because APSIM would split "
                            "it into several levels. Give each level as its own list item.")
            target, levels = str(path), [str(v) for v in values]
            spec = f"{target.strip()} = " + ", ".join(levels)
            n_levels, lerr = _count_levels(levels)
            if lerr:
                return [], f"factor {i}: {lerr}"
        if n_levels < 1:
            return [], f"factor {i} has no levels."
        if n_levels <= _MAX_TREATMENTS and any(_RANGE_RE.match(x) for x in levels):
            spec = f"{target.strip()} = {_spell_out(levels)}"
        treatments = treatments * n_levels if permutation else treatments + n_levels
        out: dict[str, str] = {"spec": spec}
        name = f.get("name")
        if name:
            out["name"] = str(name)
        specs.append(out)
    if treatments > _MAX_TREATMENTS:
        return [], (f"factorial too large: {treatments} treatments across {len(factors)} "
                    f"factor(s) (max {_MAX_TREATMENTS}); reduce factors or levels.")
    cols = _factor_columns(specs)
    if len({c.lower() for c in cols}) < len(cols):
        return [], (f"two factors would share a result column ({', '.join(cols)}). Give each a "
                    "different 'name'.")
    return specs, None


@_session_locked
def run_model(
    session_id: str,
    factors: Optional[list[dict[str, Any]]] = None,
    permutation: bool = True,
    on_progress: Optional[engine.ProgressFn] = None,
) -> RunManifest:
    """Run the loaded model. Returns ONLY a manifest of the result tables (names, row
    counts, columns) — never the data. Pull data deliberately with read_output. Runs are
    serialised per session. Fail-closed: an engine error returns ok=False with the reason.

    With ``factors`` (a non-empty list of factor objects) it runs a FACTORIAL instead:
    every factor is crossed (or, with ``permutation=False``, changed one at a time from the
    model's own values), and each result table gains a column per factor so read_output
    can aggregate by treatment. The session's current edits are persisted first and
    inherited by the experiment. ``on_progress`` (done, total, message) is called at each
    stage of a factorial run."""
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
                specs, ferr = _build_factor_specs(factors, permutation)
                ferr = ferr or _factor_file_error(sess, specs)
                if ferr:
                    sess.last_attempt_failed = True
                    return RunManifest(
                        ok=False, session_id=session_id, run_id=None, status="failed",
                        error=ferr, provenance=_provenance(sess))
                import os
                import uuid

                engine.report_progress(on_progress, 0, 3, "saving the base model")
                base = engine.save_model_to(
                    sess.model, os.path.join(sess.scratch_dir, "factorial_base.apsimx"))
                engine.report_progress(
                    on_progress, 1, 3, f"running the factorial ({len(specs)} factor(s))")
                em = engine.run_factorial(
                    base, specs,
                    # A new file each time. APSIM clears only the treatments it is about to run, so
                    # a reused results database would keep the other ones from the last factorial.
                    out_path=os.path.join(sess.scratch_dir,
                                          f"factorial_{uuid.uuid4().hex[:8]}.apsimx"),
                    permutation=permutation)
                engine.report_progress(on_progress, 2, 3, "reading results")
                frame = engine.results_frame(em, None)
                sess.results_model = em
                applied = specs
            # Snapshot what this run used, so read_output reports it even after later edits.
            # Factors belong to this run only, so they are not in the session's edit log.
            sess.run_provenance = _provenance(sess)
            sess.run_provenance["edits"].extend(
                {"target": "factor", "spec": fs["spec"], "name": fs.get("name"),
                 "design": "crossed" if permutation else "one at a time"} for fs in applied)
            sess.run_factor_columns = _factor_columns(applied)
        except Exception as e:
            sess.last_attempt_failed = True
            notes = ["No results were produced. Read the error, then check your last edits (soil, "
                     "clock, manager values) and that every factor path names a node that exists."]
            if is_timeout(e):
                limit = engine.run_timeout()
                notes.insert(0, f"The run hit the time limit ({limit:g} s) and was stopped. "
                             "Shorten the clock, use fewer factor levels, or raise "
                             "APSIM_MCP_RUN_TIMEOUT (seconds; 0 turns the limit off)."
                             if limit else "The run was stopped by a timeout.")
            return RunManifest(
                ok=False, session_id=session_id, run_id=None, status="failed",
                error=f"APSIM run failed. {format_error(e)}",
                provenance=_provenance(sess), notes=notes,
            )
        sess.n_runs += 1
        run_id = f"{sess.id}-run{sess.n_runs}"
        sess.last_run_id = run_id
        sess.last_attempt_failed = False
        history.record_run(sess, run_id, applied, sess.results_model or sess.model, frame)
    tables = _table_manifest(sess.results_model or sess.model, frame)
    if applied:
        engine.report_progress(on_progress, 3, 3, "factorial done")
    notes = ["Only the table manifest is returned. Read data with "
             "read_output(session_id, table=..., mode='summary'|'rows'|'timeseries'|'aggregate')."]
    if applied:
        labels = ", ".join(fs.get("name") or fs["spec"] for fs in applied)
        how = "crossed" if permutation else "changed one at a time"
        notes.insert(0, f"Factorial: {len(applied)} factor(s) {how} ({labels}). Each table has "
                        "a column per factor. read_output(mode='aggregate', "
                        "group_by=[<factor name>]) compares treatments.")
        if not permutation and len(applied) > 1:
            notes.insert(1, "A factor's column is empty in rows where another factor was changed. "
                            "Those rows use the model's own value. Group by every factor column.")
        n_sims = len(engine.list_of_type(sess.model, "Models.Core.Simulation"))
        if n_sims > 1:
            notes.insert(1, f"This model has {n_sims} simulations and the factors were applied to "
                            "only one of them. Rows with every factor column empty are the others, "
                            "run unchanged.")
    return RunManifest(
        ok=True, session_id=session_id, run_id=run_id, status="ok", tables=tables,
        factors=applied, provenance=copy.deepcopy(sess.run_provenance), notes=notes,
    )


# --- read_output helpers (kept apart so read_output itself stays short) -------------
_READ_MODES = ("summary", "rows", "timeseries", "aggregate")


def _as_list(v: Any) -> Any:
    """A lone column name becomes a one-item list (not a list of its characters)."""
    if isinstance(v, str):
        return [v]
    if isinstance(v, tuple):
        return list(v)
    return v


def _read_args_error(mode: str, select: Any, group_by: Any) -> Optional[str]:
    if mode not in _READ_MODES:
        return f"mode must be one of: {', '.join(_READ_MODES)} (got {mode!r})."
    for name, v in (("select", select), ("group_by", group_by)):
        if v is not None and (not isinstance(v, list) or not all(isinstance(c, str) for c in v)):
            return f"{name} must be a column name or a list of column names."
    return None


def _tidy_frame(frame: Any) -> tuple[Any, list[str]]:
    """Numbers and dates that came back from the DataStore as text, converted back."""
    frame, changed = frames.tidy(frame)
    bits = []
    if changed["numeric"]:
        bits.append(f"{', '.join(changed['numeric'])} as numbers")
    if changed["dates"]:
        bits.append(f"{', '.join(changed['dates'])} as dates")
    if not bits:
        return frame, []
    return frame, [f"Read {' and '.join(bits)} (the APSIM DataStore stores them as text)."]


def _group_keys_for(frame: Any, group_by: Optional[list[str]], sess: Any,
                    all_cols: list[str]) -> tuple[list[str], Optional[str]]:
    """The columns to split summary/timeseries stats by. None means automatic (factor
    columns of the last run, else SimulationName when there are several); [] means pool."""
    if group_by is None:
        return frames.group_keys(frame, getattr(sess, "run_factor_columns", []) or []), None
    missing = [c for c in group_by if c not in all_cols]
    if missing:
        return [], f"group_by columns not in the table: {missing}. Columns: {all_cols}"
    return list(group_by), None


def _numeric_columns(frame: Any, cols: list[str]) -> list[str]:
    try:
        from pandas.api import types as pdt

        return [c for c in cols if pdt.is_numeric_dtype(frame[c].dtype)
                and not pdt.is_bool_dtype(frame[c].dtype)]
    except Exception:
        return list(cols)


def _grouped_summary_page(
    frame: Any, table: str, sel: list[str], keys: list[str], all_selected: bool,
    omitted_cols: list[str], off: int, lim: int, round_to: int, sess: Any,
    notes: list[str], auto: bool,
) -> OutputPage:
    """Summary stats per simulation or treatment instead of pooled over all of them."""
    stat_cols = [c for c in sel if c not in keys
                 and not (all_selected and c in frames.BOOKKEEPING)]
    skipped = [c for c in sel if c not in stat_cols and c not in keys]
    out = frames.grouped_stats(frame, stat_cols, keys, round_to=round_to, offset=off,
                               limit=lim, max_entries=_ROW_CAP)
    n_groups, n_ret = out["n_groups"], out["groups_returned"]
    has_more = off + n_ret < n_groups
    n_total = int(len(frame))
    page_notes = [f"Stats per {', '.join(keys)}: {n_groups} group(s)."]
    if auto:
        page_notes[0] += (" The table holds several simulations, zones or treatments, so pooling "
                          "would mix them. Pass group_by=[] to pool every row.")
    if skipped:
        page_notes.append(f"ID columns left out of the per-group stats: {skipped}.")
    if has_more:
        page_notes.append(f"groups {off}-{off + n_ret} of {n_groups}; raise offset for more, "
                          "or select fewer columns.")
    return OutputPage(
        ok=True, table=table, mode="summary",
        columns=[{"name": c, "dtype": str(frame[c].dtype)} for c in keys + stat_cols],
        summary=_json_safe_deep(out["entries"]),
        n_total_rows=n_total, n_returned=out["rows_covered"], offset=off, has_more=has_more,
        elided={"columns_omitted": omitted_cols + skipped,
                "rows_omitted": n_total - out["rows_covered"],
                "groups_total": n_groups, "groups_returned": n_ret,
                "reason": "; ".join(r for r in (
                    "group pagination" if has_more else "",
                    "unselected or ID columns" if (omitted_cols or skipped) else "") if r)
                or "none: every group summarised"},
        provenance=_results_provenance(sess),
        notes=notes + page_notes,
    )


@_session_locked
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
    run_id: Optional[str] = None,
) -> OutputPage:
    """Read results from the last run — summarise-by-default + opt-in detail, bounded and
    honest about anything elided. In 'summary' and 'timeseries' modes ``group_by`` splits
    the stats by those columns; when it is left out, a table that holds several simulations
    or factorial treatments is split by them, and ``group_by=[]`` pools every row.
    ``offset`` and ``limit`` page rows, or groups in a grouped summary. Numbers stored as
    text come back as numbers, and dates as 'YYYY-MM-DD'. ``mode``: 'summary' (per-column
    stats, the default), 'rows' (raw rows, paginated), 'timeseries' (resampled by a date column),
    'aggregate' (group_by + agg). ``select`` chooses columns; None returns all. ``to_file``
    (a .csv path) writes the full selected columns to disk instead — for results too big
    to return, without flooding the context window. ``run_id`` reads an older stored run
    (see list_runs); the default is the latest run."""
    sess, err = _get_session(session_id)
    if err:
        return OutputPage(ok=False, table=table, mode=mode, error=err)
    select, group_by = _as_list(select), _as_list(group_by)
    arg_err = _read_args_error(mode, select, group_by)
    if arg_err:
        return OutputPage(ok=False, table=table, mode=mode, error=arg_err)
    if sess.last_run_id is None:
        return OutputPage(ok=False, table=table, mode=mode,
                          error="no results yet. Call run_model first.")
    old_run, latest_id = None, sess.last_run_id
    if run_id is not None:
        old_run, rerr = history.resolve_run(sess, run_id)
        if rerr:
            return OutputPage(ok=False, table=table, mode=mode, error=rerr)
        if history.is_latest(sess, old_run):
            old_run = None
    try:
        if old_run is not None:
            frame = history.load_table(sess, old_run, table)
            sess = history.RunView(sess, old_run)  # provenance describes that run
        else:
            frame = history.load_latest(sess, table)
    except Exception as e:
        return OutputPage(ok=False, table=table, mode=mode,
                          error=f"could not read table '{table}' ({type(e).__name__}: {e}).")
    if frame is None or not hasattr(frame, "columns"):
        return OutputPage(ok=False, table=table, mode=mode,
                          error=f"table '{table}' has no data (check run_model's manifest for table names).")
    frame, tidy_notes = _tidy_frame(frame)

    all_cols = [str(c) for c in frame.columns]
    if select:
        sel = [c for c in dict.fromkeys(select) if c in all_cols]
        missing = [c for c in select if c not in all_cols]
        if not sel and mode != "aggregate":  # aggregate reads group_by and agg instead
            return OutputPage(ok=False, table=table, mode="file" if to_file else mode, error=(
                f"none of the selected columns are in the table: {missing}. Columns: "
                f"{all_cols[:60]}"))
    else:
        sel, missing = all_cols, []
    omitted_cols = [c for c in all_cols if c not in sel]
    n_total = int(len(frame))
    lim = max(1, min(int(limit), _ROW_CAP))
    off = max(0, int(offset))
    columns_meta = [{"name": c, "dtype": str(frame[c].dtype)} for c in sel]
    notes: list[str] = tidy_notes + _edits_since_run_note(sess)
    if missing:
        notes.append(f"requested columns not in the table (ignored): {missing}")
    if old_run is not None:
        notes.append(f"read from stored run {old_run.run_id}, not the latest ({latest_id}).")
    elif sess.last_attempt_failed:
        notes.insert(0, f"The latest run_model call FAILED. These rows are from the earlier run "
                        f"{latest_id}, before whatever made it fail.")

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
            provenance=_results_provenance(sess),
            notes=notes + [f"wrote {n_total} rows x {len(sel)} columns to {resolved}"],
        )

    # --- summary (default): per-column stats over ALL rows, no truncation of data ---
    if mode == "summary":
        keys, gerr = _group_keys_for(frame, group_by, sess, all_cols)
        if gerr:
            return OutputPage(ok=False, table=table, mode=mode, error=gerr)
        if keys:
            return _grouped_summary_page(frame, table, sel, keys, select is None, omitted_cols,
                                         off, lim, round_to, sess, notes,
                                         auto=group_by is None)
        summ = [summary.column_stats(c, frame[c].tolist(), round_to=round_to).to_dict() for c in sel]
        return OutputPage(
            ok=True, table=table, mode="summary", columns=columns_meta, summary=summ,
            n_total_rows=n_total, n_returned=n_total, offset=0, has_more=False,
            elided={"columns_omitted": omitted_cols, "rows_omitted": 0,
                    "reason": "none: the summary covers every row" if not omitted_cols
                    else "unselected columns omitted from the summary"},
            provenance=_results_provenance(sess),
            notes=notes + ["Per-column summary over all rows. Use mode='rows'/'timeseries' "
                           "for the underlying values."],
        )

    # --- aggregate: server-side group_by + agg ---
    if mode == "aggregate":
        if not group_by or not agg:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="aggregate mode needs group_by (list) and agg ({column: func}).")
        gb = list(group_by)
        if isinstance(agg, str):  # one function for every numeric column
            agg = {c: agg for c in _numeric_columns(frame, sel) if c not in gb}
        if not isinstance(agg, dict):
            return OutputPage(ok=False, table=table, mode=mode,
                              error="agg must be {column: func} or one func name such as 'mean'.")
        unknown = [c for c in dict.fromkeys([*gb, *agg]) if c not in all_cols]
        if unknown or not agg:
            return OutputPage(ok=False, table=table, mode=mode, error=(
                f"group_by / agg columns not in the table: {unknown}. Columns: {all_cols[:60]}"
                if unknown else "agg has no numeric column to work on."))
        aggd = dict(agg)
        gaps = {c: int(frame[c].isna().sum()) for c in dict.fromkeys([*gb, *aggd])}
        gaps = {c: n for c, n in gaps.items() if n}
        if gaps:
            notes.append(f"missing values per column, of {n_total} rows: {gaps}. A group with no "
                         "values gives null. An output that is always missing may have "
                         "no value on the days the report was written.")
        try:
            by = frame.groupby(gb, dropna=False)
            grouped = by.agg({c: "sum" if f == "sum" else f for c, f in aggd.items()})
            for c, f in aggd.items():
                if f == "sum":  # pandas sums an all-missing group to 0
                    grouped[c] = grouped[c].where(by[c].count() > 0)
            grouped = grouped.reset_index()
        except Exception as e:
            return OutputPage(ok=False, table=table, mode=mode,
                              error=f"aggregate failed ({type(e).__name__}: {e}). agg takes mean, "
                                    "sum, min, max, median, count, std or var.")
        return _page_from_frame(grouped, "aggregate", off, lim, sess,
                                notes + [f"grouped by {gb}; agg {aggd}"], omitted_cols=[],
                                table=table)

    # --- timeseries: resample by a date column (mean); raw rows if resample='none' ---
    if mode == "timeseries" and resample and resample != "none":
        rule = {"daily": "D", "monthly": "MS", "yearly": "YS", "seasonal": "QS"}.get(resample)
        if rule is None:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="resample must be one of: daily, monthly, yearly, seasonal, none.")
        date_col = frames.date_column(frame, all_cols)
        if date_col is None:
            return OutputPage(ok=False, table=table, mode=mode,
                              error="no date column found to resample on (need e.g. Clock.Today).")
        keys, gerr = _group_keys_for(frame, group_by, sess, all_cols)
        if gerr:
            return OutputPage(ok=False, table=table, mode=mode, error=gerr)
        values = [c for c in sel if c != date_col and c not in keys
                  and not (select is None and c in frames.BOOKKEEPING)]
        how = agg or "mean"
        unknown = [c for c in how if c not in values] if isinstance(how, dict) else []
        if unknown:
            return OutputPage(ok=False, table=table, mode=mode, error=(
                f"agg columns not among the ones being resampled: {unknown}. Columns: "
                f"{values[:60]}"))
        try:
            res = frames.resample(frame, date_col, values, keys, rule, how)
        except Exception as e:
            return OutputPage(ok=False, table=table, mode=mode,
                              error=f"timeseries resample failed ({type(e).__name__}: {e}).")
        what = ("means" if how == "mean" else f"values with agg {how}"
                + (" (mean for the other columns)" if isinstance(how, dict) else ""))
        ts_notes = [f"resampled to {resample} {what} on {date_col}"]
        dropped = [c for c in values if c not in res.columns]
        if dropped:
            ts_notes.append(f"columns left out because they are not numeric: {dropped}")
        if keys:
            ts_notes.append(f"one series per {', '.join(keys)}"
                            + (" (the table holds several simulations, zones or treatments; pass "
                               "group_by=[] to pool them)" if group_by is None else ""))
        return _page_from_frame(res, "timeseries", off, lim, sess, notes + ts_notes,
                                omitted_cols, table=table)

    # --- rows (default detail; also timeseries with resample='none') ---
    if mode == "timeseries":
        notes.append("resample is 'none', so these are the raw rows"
                     + (" and agg was not used" if agg else "")
                     + ". Set resample to get one value per period.")
    return _page_from_frame(frame[sel], "rows", off, lim, sess, notes, omitted_cols, table=table)


def _page_from_frame(
    frame: Any, mode: str, off: int, lim: int, sess: Any,
    notes: list[str], omitted_cols: list[str], table: str = "",
) -> OutputPage:
    """Paginate a (possibly derived) frame into an OutputPage with honest elision."""
    n_total = int(len(frame))
    page = frame.iloc[off:off + lim]
    recs = page.to_dict(orient="records")
    rows = [{str(k): _json_safe(v) for k, v in r.items()} for r in recs]
    inf = [str(k) for k in page.columns
           if any(isinstance(r[k], float) and math.isinf(r[k]) for r in recs)]
    if inf:
        notes = notes + [f"infinite values are shown as null in: {inf}"]
    has_more = off + lim < n_total
    rows_omitted = max(0, n_total - (off + len(rows)))
    reason_bits = []
    if has_more or rows_omitted:
        reason_bits.append("row cap / pagination")
    if omitted_cols:
        reason_bits.append("unselected columns")
    return OutputPage(
        ok=True, table=table, mode=mode,
        columns=[{"name": str(c), "dtype": str(frame[c].dtype)} for c in frame.columns],
        rows=rows, n_total_rows=n_total, n_returned=len(rows), offset=off, has_more=has_more,
        elided={"columns_omitted": omitted_cols, "rows_omitted": rows_omitted,
                "reason": "; ".join(reason_bits) or "none"},
        provenance=_results_provenance(sess),
        notes=notes + ([f"rows {off}-{off + len(rows)} of {n_total}; raise offset for more."]
                       if has_more else []),
    )


@_session_locked
def export_output(
    session_id: str, path: str, table: str = "Report", select: Optional[list[str]] = None,
    overwrite: bool = False,
) -> OutputPage:
    """Write every row of a result table (or the selected columns) to a .csv file. Refuses to
    replace an existing file unless ``overwrite`` is True. Uses read_output's to_file path."""
    import os

    ok, target = _validate_write_path(path, ext=".csv")
    if not ok:
        return OutputPage(ok=False, table=table, mode="file", error=target)
    if not overwrite and os.path.exists(target):
        return OutputPage(ok=False, table=table, mode="file",
                          error=f"{target} already exists; pass overwrite=True to replace it.")
    return read_output(session_id, table=table, select=select, to_file=path)


def edit_log(session_id: str) -> dict[str, Any]:
    """The session's source model and every edit applied so far (the provenance log)."""
    sess, err = _get_session(session_id)
    if err:
        return {"ok": False, "session_id": session_id, "error": err}
    return {"ok": True, "session_id": session_id, "source": sess.source,
            "edits": list(sess.edits), "runs": sess.n_runs}


@_session_locked
def plot_output(
    session_id: str,
    kind: str,
    y: str,
    x: Optional[str] = None,
    group_by: Optional[list[str]] = None,
    table: str = "Report",
    title: Optional[str] = None,
    to_file: Optional[str] = None,
    overwrite: bool = False,
    run_id: Optional[str] = None,
):
    """Draw a chart of a results table from the last run and return it as PNG bytes.

    ``kind``: 'line' (y over x, x defaults to the date column), 'box' (spread of y per
    group, medians marked), 'scatter' (y against x), 'bar' (mean of y per group) or 'cdf'
    (probability of exceeding each y value, one curve per group). ``group_by`` names one
    or more columns, such as a factor; number-like levels ("0", "80", "160") sort by value.
    ``to_file`` (a .png or .svg path) also saves the chart, under the same write rules as
    export_output: inside APSIM_MCP_UPLOAD_DIR when it is set, and never over an existing
    file unless ``overwrite`` is True. The table is read the same way as read_output, so
    factorial results work. ``run_id`` plots an older stored run (see list_runs)."""
    from . import plotting
    from .models import PlotResult

    if group_by is not None and not isinstance(group_by, (list, tuple)):
        group_by = [group_by]      # one column, possibly a number after JSON decoding
    gb = [str(g) for g in (group_by or [])]

    def fail(msg: str) -> PlotResult:
        return PlotResult(ok=False, session_id=session_id, kind=kind, table=table, y=y, x=x,
                          group_by=gb, error=msg)

    sess, err = _get_session(session_id)
    if err:
        return fail(err)
    if sess.last_run_id is None:
        return fail("no results yet. Call run_model first.")
    old_run = None
    if run_id is not None:
        old_run, rerr = history.resolve_run(sess, run_id)
        if rerr:
            return fail(rerr)
        if history.is_latest(sess, old_run):
            old_run = None

    fmt = None
    resolved = None
    if to_file:
        low = to_file.lower()
        fmt = "svg" if low.endswith(".svg") else "png" if low.endswith(".png") else None
        if fmt is None:
            return fail("to_file must end in .png or .svg")
        ok2, resolved = _validate_write_path(to_file, ext="." + fmt)
        if not ok2:
            return fail(resolved)
        import os

        if not overwrite and os.path.exists(resolved):
            return fail(f"{resolved} already exists; pass overwrite=True to replace it.")

    try:
        if old_run is not None:
            frame = history.load_table(sess, old_run, table)
        else:
            frame = history.load_latest(sess, table)
    except Exception as e:
        return fail(f"could not read table '{table}': {format_error(e, limit=800)}")
    if frame is None or not hasattr(frame, "columns"):
        return fail(f"table '{table}' has no data (check run_model's manifest for table names).")

    formats = ("png",) if fmt in (None, "png") else ("png", "svg")
    try:
        chart = plotting.render(frame, kind, y=y, x=x, group_by=gb, title=title,
                                formats=formats)
    except (plotting.PlotError, plotting.PlotUnavailable) as e:
        return fail(str(e))
    except Exception as e:
        return fail(f"plot failed ({type(e).__name__}: {e}).")

    notes = list(chart.notes)
    if group_by is None and not chart.group_by and kind != "line":  # line has its own note
        view = sess if old_run is None else history.RunView(sess, old_run)
        keys = [k for k in frames.group_keys(frame, view.run_factor_columns) if k != chart.x]
        if keys:
            notes.append(f"No group_by was given, so this chart pools every {', '.join(keys)}. "
                         f"Pass group_by={keys} to keep them apart.")
    if old_run is None:
        notes.extend(_edits_since_run_note(sess))
    else:
        notes.append(f"plotted stored run {old_run.run_id}, not the latest ({sess.last_run_id}).")
    if resolved:
        try:
            with open(resolved, "wb") as fh:
                fh.write(chart.images[fmt])
        except Exception as e:
            return fail(f"could not write {resolved} ({type(e).__name__}: {e}).")
    return PlotResult(
        ok=True, session_id=session_id, kind=chart.kind, table=table, y=chart.y, x=chart.x,
        group_by=chart.group_by, title=chart.title, n_points=chart.n_points,
        n_dropped=chart.n_dropped, groups=chart.groups, file=resolved, notes=notes,
        image=chart.images["png"],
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
# run history (logic in history.py)
# ---------------------------------------------------------------------------
@_session_locked
def list_runs(session_id: str) -> history.RunList:
    """List the runs stored for a session, oldest first: run id, time, factors, tables with
    row counts, and the edits made since the previous run. A session keeps the last 20 runs
    (APSIM_MCP_MAX_RUNS); older ones are deleted."""
    sess, err = _get_session(session_id)
    if err:
        return history.RunList(ok=False, session_id=session_id, error=err)
    return history.list_runs(sess)


@_session_locked
def compare_runs(
    session_id: str, run_a: str, run_b: str, variable: str, table: str = "Report",
    by: Optional[list[str]] = None, agg: str = "mean",
) -> history.Comparison:
    """Compare one output variable between two stored runs, for example a baseline and a
    later sowing date. Rows are grouped by ``by`` and reduced with ``agg`` in each run, then
    matched. Each row gives a, b, diff (b - a) and pct_change; ``stats`` gives the mean
    difference and how many groups went up or down. With ``by`` omitted, rows are matched
    on the factor columns both runs share plus a year (from a year column or a date such as
    Clock.Today). Years are calendar years, so if the change moves harvest across 1 January
    the same year is a different season. Run ids can be full ('S1-run2'), short ('run2' or
    '2'), 'latest' or 'previous'."""
    sess, err = _get_session(session_id)
    if err:
        return history.Comparison(ok=False, session_id=session_id, run_a=run_a, run_b=run_b,
                                  table=table, variable=variable, agg=agg, error=err)
    rec_a, ea = history.resolve_run(sess, run_a)
    rec_b, eb = history.resolve_run(sess, run_b)
    if ea or eb:
        return history.Comparison(ok=False, session_id=session_id, run_a=run_a, run_b=run_b,
                                  table=table, variable=variable, agg=agg, error=ea or eb)
    try:
        return history.compare(sess, rec_a, rec_b, variable, table=table, by=by, agg=agg)
    except Exception as e:
        return history.Comparison(ok=False, session_id=session_id, run_a=rec_a.run_id,
                                  run_b=rec_b.run_id, table=table, variable=variable, agg=agg,
                                  error=f"compare failed: {format_error(e, limit=800)}")


# ---------------------------------------------------------------------------
# data sources, structural edits, persistence
# ---------------------------------------------------------------------------
def _validate_write_path(path: str, ext: str = ".apsimx") -> tuple[bool, str]:
    """Sandbox a write target: must end in ``ext`` and, if APSIM_MCP_UPLOAD_DIR is set,
    resolve inside it (no traversal). Unlike a read, the file need not already exist."""
    import os

    p = os.path.realpath(_resolve_user_path(path))
    if not p.lower().endswith(ext):
        return False, f"path must end in {ext}"
    jail_err = _jail_error(p)
    if jail_err:
        return False, jail_err
    return True, p


@_session_locked
def set_weather(
    session_id: str, mode: str = "point", lat: Optional[float] = None,
    lon: Optional[float] = None, start: Optional[int] = None, end: Optional[int] = None,
    met_path: Optional[str] = None, source: str = "nasa", station: Any = None,
) -> EditResult:
    """Attach climate to the loaded model: daily NASA POWER data for a point, or a
    user-supplied .met file. ``source='silo'`` or a ``station`` number uses SILO,
    Australia's official climate record, instead (see _set_weather_silo).

    Point mode: give both start and end years, or neither. With neither, the model's
    Clock years are downloaded and the Clock is left as it is. With both, every Clock is
    set to 1 Jan start to 31 Dec end. The file's tav and amp are recomputed from the
    daily data."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    if source not in _weather_sources():
        return EditResult(ok=False, session_id=session_id,
                          error=f"source must be {_weather_sources_text()}.")
    if met_path and mode == "point":
        return EditResult(ok=False, session_id=session_id,
                          error="met_path only works with mode='met_file'.")
    if source in _MET_DOWNLOADS:
        if station not in (None, ""):
            return EditResult(ok=False, session_id=session_id,
                              error="station only works with source='silo'.")
        if mode != "point":
            return EditResult(ok=False, session_id=session_id,
                              error=f"source='{source}' downloads weather for a point; use "
                                    "mode='point' with lat and lon.")
        return _set_weather_download(sess, source, lat, lon, start, end)
    if mode == "point" and (source == "silo" or station not in (None, "")):
        return _set_weather_silo(sess, lat, lon, start, end, station)
    notes: list[str] = []
    entry: dict[str, Any] = {"target": "weather"}
    try:
        if mode == "met_file":
            import os

            from . import metfile

            if not met_path:
                return EditResult(ok=False, session_id=session_id,
                                  error="mode='met_file' needs met_path (a .met file).")
            if start is not None or end is not None:
                return EditResult(ok=False, session_id=session_id, error=(
                    "start and end only work with mode='point'. To run fewer years of a .met "
                    "file, attach it without them, then set the Clock's Start and End with edit."))
            met_path = os.path.realpath(_resolve_user_path(met_path))
            jail_err = _jail_error(met_path)
            if jail_err:
                return EditResult(ok=False, session_id=session_id, error=jail_err)
            if not os.path.isfile(met_path):
                return EditResult(ok=False, session_id=session_id,
                                  error=f"no such .met file: {met_path}")
            years = _met_years(met_path)
            if years is None:
                return EditResult(ok=False, session_id=session_id, error=(
                    f"{os.path.basename(met_path)} is not a readable .met file, so it was not "
                    "attached. It needs a header row naming year, day, radn, maxt, mint and "
                    "rain, a units row, then one row per day."))
            clock = engine.clock_years(sess.model)
            gaps = metfile.fill_value_days(met_path, clock)
            if gaps:
                return EditResult(ok=False, session_id=session_id, error=(
                    f"{os.path.basename(met_path)} was not attached: it has no-data values (NaN, or "
                    "-99 or below) in " + ", ".join(f"{c} on {n} day(s)" for c, n in gaps.items())
                    + (f" in the Clock's years, {clock[0]}-{clock[1]}" if clock else "")
                    + ", which would be read as real weather. Fill those days in, or run other years."))
            engine.set_weather_met(sess.model, met_path)
            src = f".met file {os.path.basename(met_path)}"
            notes.append(f"Weather attached: {src}, {years}.")
            other = metfile.fill_value_days(met_path)
            if other:
                notes.append("The file has no-data values (NaN, or -99 or below) outside the Clock's years: "
                             + ", ".join(f"{c} on {n} day(s)" for c, n in other.items())
                             + ". Don't move the Clock onto them.")
            first, last = (int(y) for y in years.split("-"))
            if clock and (clock[0] < first or clock[1] > last):
                notes.append(f"The Clock runs {clock[0]}-{clock[1]}, outside the file's years. Set "
                             f"Clock Start and End inside {years} with edit, or the run will fail.")
            days = metfile.day_range(met_path)
            if clock and days and ((clock[0] == first and days[0].timetuple().tm_yday > 1)
                                   or (clock[1] == last and (days[1].month, days[1].day) != (12, 31))):
                notes.append(f"The file's days run from {days[0]} to {days[1]}. Check that the Clock's "
                             "Start and End are inside them, or the run will fail.")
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
        if isinstance(e, engine.WeatherNotRestored):  # the model no longer has the old weather
            sess.weather_source = sess.weather_years = None
        return EditResult(ok=False, session_id=session_id,
                          error=f"set_weather failed: {format_error(e, limit=800)}")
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
            text = f.read()
        yr = metfile.year_range(text) if metfile.has_weather_columns(text) else None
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


@_session_locked
def set_soil(session_id: str, lat: Optional[float] = None, lon: Optional[float] = None,
             source: str = "isric", soil_name: Optional[str] = None,
             fraction_full: Optional[float] = None) -> EditResult:
    """Attach a soil profile to the loaded model. source='isric': ISRIC SoilGrids (a 250 m
    global grid) at lat/lon, six layers down to 1 m. source='apsoil': a characterised
    APSoil soil, by soil_name or the nearest to lat/lon (see find_soils). source='ssurgo':
    the US soil survey (USDA NRCS SSURGO) component under lat/lon, down to 2 m; soil_name
    picks another component of that map unit."""
    sess, err = _get_session(session_id)
    if err:
        return EditResult(ok=False, session_id=session_id, error=err)
    if source == "apsoil":
        return _set_soil_apsoil(sess, lat, lon, soil_name, fraction_full)
    if source == "ssurgo":
        return _set_soil_ssurgo(sess, lat, lon, soil_name, fraction_full)
    if source != "isric":
        return EditResult(ok=False, session_id=session_id,
                          error="source must be 'isric', 'apsoil' or 'ssurgo'.")
    if lat is None or lon is None:
        return EditResult(ok=False, session_id=session_id, error="set_soil needs both lat and lon.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return EditResult(ok=False, session_id=session_id, error=f"lat/lon out of range: {lat}, {lon}")
    if soil_name or fraction_full is not None:
        return EditResult(ok=False, session_id=session_id, error=(
            "soil_name and fraction_full only work with source='apsoil' or 'ssurgo'. For SoilGrids, call "
            "set_soil and then set_initial_conditions."))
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
        notes=[f"This soil comes from a coarse global map, so check it if you have local data. It stops at "
               f"{depth_cm} cm, the depth SoilGrids covers, so roots can't use water below "
               "that. Every SoilCrop gets LL = LL15 and generic KL and XF values.",
               "This also replaced the starting soil water and mineral N, including anything set "
               "earlier. The soil now starts full (DUL) with very little nitrate, about 0.5 in "
               "each layer in the node's units (usually ppm). Call set_initial_conditions now if "
               "they matter."])


def _check_point(lat: Optional[float], lon: Optional[float]) -> Optional[str]:
    if (lat is None) != (lon is None):
        return "give both lat and lon, or neither."
    if lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return f"lat/lon out of range: {lat}, {lon}"
    return None


def find_soils(lat: float, lon: float, radius_km: float = 30, limit: int = 10) -> dict[str, Any]:
    """List APSoil soils near a point, closest first: name, distance, soil order, layers,
    depth, the crops each has LL/KL/XF for, and PAWC (mm) per crop. No session needed."""
    from . import apsoil

    bad = _check_point(lat, lon) if lat is not None and lon is not None else "find_soils needs lat and lon."
    if not bad and not radius_km > 0:
        bad = "radius_km must be > 0."
    if not bad and int(limit) < 1:
        bad = "limit must be at least 1."
    if bad:
        return {"ok": False, "error": bad}
    limit = min(int(limit), 50)
    try:
        rows, url = apsoil.find_soils(lat, lon, radius_km=radius_km, limit=limit)
    except Exception as e:
        return {"ok": False, "error": f"APSoil search failed: {format_error(e, limit=800)}"}
    notes = ["PAWC = sum of (DUL - crop LL) x layer thickness, stopping at the first layer with "
             "XF = 0. Attach one with set_soil(source='apsoil', soil_name=<name>)."]
    if not rows:
        notes.insert(0, f"No APSoil soil within {radius_km:g} km. Soils are sparse outside the "
                        "cropping regions: try a larger radius_km, or set_soil(source='isric').")
    return {"ok": True, "lat": lat, "lon": lon, "radius_km": radius_km, "soils": rows,
            "source": "APSoil (https://apsoil.apsim.info)", "query": url, "notes": notes}


def _set_soil_apsoil(sess: Any, lat: Optional[float], lon: Optional[float],
                     soil_name: Optional[str], fraction_full: Optional[float]) -> EditResult:
    from . import apsoil

    sid = sess.id
    bad = _check_point(lat, lon)
    if not bad and not soil_name and lat is None:
        bad = "source='apsoil' needs soil_name, or lat and lon for the nearest soil."
    if not bad and fraction_full is not None and not 0 <= fraction_full <= 1:
        bad = "fraction_full must be between 0 (LL15) and 1 (DUL)."
    if bad:
        return EditResult(ok=False, session_id=sid, error=bad)
    try:
        profile = apsoil.fetch_soil(soil_name=soil_name, lat=lat, lon=lon)
    except ValueError as e:
        return EditResult(ok=False, session_id=sid, error=str(e))
    except Exception as e:
        return EditResult(ok=False, session_id=sid,
                          error=f"APSoil request failed: {format_error(e, limit=800)}")
    try:
        res = engine.set_soil_apsoil(sess.model, profile, fraction_full=fraction_full)
    except ValueError as e:  # raised while planning, before any write
        return EditResult(ok=False, session_id=sid, error=str(e))
    except Exception as e:
        return EditResult(ok=False, session_id=sid, error=(
            f"set_soil failed while writing the soil: {format_error(e, limit=800)} The model "
            "may be partly changed: open it again before running."))
    src = apsoil.provenance(profile)
    th = profile["physical"]["Thickness"]
    applied = {"target": "soil", "source": src, "layers": len(th), "depth_mm": round(sum(th)),
               "crops": res.get("crops", {}), "fraction_full": res.get("fraction_full")}
    sess.soil_source = src
    sess.log_edit("soil", {"source": src, "query": profile.get("url"),
                           "fraction_full": res.get("fraction_full")})
    return EditResult(ok=True, session_id=sid, applied=[applied],
                      notes=list(res.get("notes", [])))


def _set_soil_ssurgo(sess: Any, lat: Optional[float], lon: Optional[float],
                     soil_name: Optional[str], fraction_full: Optional[float]) -> EditResult:
    from . import apsoil, ssurgo

    sid = sess.id
    bad = _check_point(lat, lon)
    if not bad and lat is None:
        bad = "source='ssurgo' needs lat and lon (a point in the United States)."
    if not bad and fraction_full is not None and not 0 <= fraction_full <= 1:
        bad = "fraction_full must be between 0 (LL15) and 1 (DUL)."
    if bad:
        return EditResult(ok=False, session_id=sid, error=bad)
    try:
        profile = ssurgo.fetch_soil(lat, lon, soil_name=soil_name)
    except ssurgo.SsurgoError as e:
        return EditResult(ok=False, session_id=sid, error=str(e))
    except Exception as e:
        return EditResult(ok=False, session_id=sid,
                          error=f"SSURGO request failed: {format_error(e, limit=800)}")
    # SSURGO has no crop parameters: give every crop the model grows LL = LL15 and
    # generic KL/XF, as for SoilGrids, then check the soil the way APSIM will.
    ssurgo.add_crops(profile, [p.lower() for p in engine.list_of_type(sess.model, "Models.PMF.Plant")])
    problems = apsoil.check_profile(profile, crops=sorted(profile["crops"]))
    if problems:
        return EditResult(ok=False, session_id=sid, error=(
            f"SSURGO soil '{profile['full_name']}' fails APSIM's soil checks: "
            + "; ".join(problems[:8]) + ". Try another component with soil_name, or "
            "source='isric'."))
    try:
        res = engine.set_soil_apsoil(sess.model, profile, fraction_full=fraction_full)
    except ValueError as e:  # raised while planning, before any write
        return EditResult(ok=False, session_id=sid, error=str(e))
    except Exception as e:
        return EditResult(ok=False, session_id=sid, error=(
            f"set_soil failed while writing the soil: {format_error(e, limit=800)} The model "
            "may be partly changed: open it again before running."))
    src = ssurgo.provenance(profile)
    th = profile["physical"]["Thickness"]
    crops = {k: ("SSURGO generic (LL=LL15, KL=0.06, XF=1)" if v in profile["crops"] else v)
             for k, v in res.get("crops", {}).items()}
    applied = {"target": "soil", "source": src, "layers": len(th), "depth_mm": round(sum(th)),
               "crops": crops, "fraction_full": res.get("fraction_full"),
               "component": profile.get("component"), "components": profile.get("components")}
    sess.soil_source = src
    sess.log_edit("soil", {"source": src, "query": "SSURGO point query via Soil Data Access",
                           "fraction_full": res.get("fraction_full")})
    notes = [n.replace("APSoil", "SSURGO") for n in res.get("notes", [])]
    notes.append(ssurgo.components_note(profile))
    notes.append(ssurgo.ATTRIBUTION + ".")
    return EditResult(ok=True, session_id=sid, applied=[applied], notes=notes)


def _keep_weather(path: str, scratch: str) -> list[str]:
    """Downloaded weather lives in the session's scratch folder, which is deleted with the
    session. Copy any such file next to the saved model and point the model at the copy.
    Returns the names of the files copied."""
    import json
    import os
    import shutil

    with open(path, encoding="utf-8-sig") as f:
        doc = json.load(f)
    copied: dict[str, str] = {}

    def in_scratch(name: Any) -> Optional[str]:
        """The file ``name`` points at, if it is in the scratch folder. APSIM may write the
        name relative to the model's working copy or to the file it is saving."""
        if not isinstance(name, str) or not name or name.startswith("%"):
            return None
        name = name.replace("\\", os.sep)
        for folder in (scratch, os.path.dirname(path)):
            full = os.path.realpath(os.path.join(folder, name))
            if os.path.isfile(full) and _is_within(full, os.path.realpath(scratch)):
                return full
        return None

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        name = in_scratch(node.get("FileName"))
        if name:
            if name not in copied:
                base = os.path.basename(name)
                target = os.path.join(os.path.dirname(path), base)
                stem, ext = os.path.splitext(base)
                n = 2
                while os.path.exists(target):
                    target = os.path.join(os.path.dirname(path), f"{stem}_{n}{ext}")
                    n += 1
                shutil.copyfile(name, target)
                copied[name] = os.path.basename(target)
            node["FileName"] = copied[name]
        for child in node.get("Children") or []:
            walk(child)

    walk(doc)
    if copied:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
    return list(copied.values())


@_session_locked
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
    note = "current configured model (with all edits) written to disk"
    try:
        kept = _keep_weather(resolved, sess.scratch_dir)
        if kept:
            note += f". Its downloaded weather is beside it, so keep them together: {', '.join(kept)}"
    except Exception as e:
        note += (". Downloaded weather could not be copied beside it, so the file may not run "
                 f"once this session closes ({format_error(e, limit=300)})")
    return {"ok": True, "session_id": session_id, "path": resolved, "edits": list(sess.edits),
            "note": note}


@_session_locked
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
                            error="node_path is required. Get one from inspect(session_id).")
    try:
        info = engine.inspect_params_by_path(sess.model, node_path)
    except Exception as e:
        if "'NoneType' object has no attribute 'Year'" in str(e):
            return VariableList(ok=False, node_path=node_path, error=_NO_DATES)
        return VariableList(ok=False, node_path=node_path,
                            error=f"could not inspect '{node_path}': {type(e).__name__}: {e}"[:400])
    params = info.get("Parameters", info) if isinstance(info, dict) else {}
    names = sorted(k for k in params if k not in _NODE_NOISE)
    last = node_path.rstrip(".").split(".")[-1]
    example = f"[{last}].{names[0]}" if names else None
    notes = ["Some members are sub-nodes and have no value. If one doesn't resolve in a run, "
             f"inspect(path='{node_path}.<member>') to go a level deeper."]
    if names:
        notes.insert(0, f"{len(names)} member(s) under '{last}'. Add one to a report via "
                        f'add_output, e.g. "{example} as {names[0].lower()}".')
    return VariableList(ok=bool(names), node_path=node_path, variables=names,
                        example=example, notes=notes,
                        error=None if names else f"no reportable members found under '{node_path}'.")


def run_points(
    source: str, points: Any, variable: str = "Yield", agg: str = "mean",
    source_type: str = "example", start: Optional[int] = None, end: Optional[int] = None,
    with_soil: bool = True, report_name: Optional[str] = None,
    on_progress: Optional[engine.ProgressFn] = None, weather_source: str = "nasa",
) -> PointsResult:
    """Run a base model at many georeferenced points -> one metric per point: a mappable table
    for a choropleth / site map. The base is reloaded fresh per point and each point
    fail-closes on its own. APSIM is a POINT model, so this is many independent site runs, not
    a native spatial grid. ``variable`` must be a column the base model already reports (e.g.
    'Yield'); add it to the base first if it isn't there. ~10-30 s per point (network-bound).
    ``on_progress`` (done, total, message) is called before each point.
    ``weather_source='silo'`` uses SILO gridded data (Australia only) instead of NASA POWER."""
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
    if source_type == "example" and _example_name_error(source):
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error=_example_name_error(source))
    if weather_source not in _weather_sources():
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error=f"weather_source must be {_weather_sources_text()}.")
    dl_mod = _MET_DOWNLOADS.get(weather_source)
    if weather_source == "silo":
        no_setup = silo.email_problem()
    elif dl_mod is not None:
        no_setup = dl_mod.setup_problem()
    else:
        no_setup = None
    if no_setup:
        return PointsResult(ok=False, variable=variable, agg=agg, error=no_setup)
    if weather_source == "silo":
        hook = _silo_point_weather(start, end)
        wx, wx_credit = "SILO DataDrill", silo.ATTRIBUTION
    elif dl_mod is not None:
        hook = _download_point_weather(weather_source, start, end)
        wx, wx_credit = dl_mod.LABEL, dl_mod.ATTRIBUTION
    else:
        hook, wx, wx_credit = None, "NASA POWER", None
    if source_type == "path":
        ok, resolved = _validate_upload_path(source)
        if not ok:
            return PointsResult(ok=False, variable=variable, agg=agg, error=resolved)
        source = resolved
    if (start is None) != (end is None):
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error="give both start and end years, or neither (then NASA POWER "
                                  "uses the base model's Clock years, and the other sources the "
                                  "last 30 full years).")
    try:
        rows = engine.run_points(source, points, variable, agg=agg, source_type=source_type,
                                 start=start, end=end, with_soil=with_soil, report_name=report_name,
                                 on_progress=on_progress,
                                 **({"weather": hook} if hook else {}))
    except Exception as e:
        return PointsResult(ok=False, variable=variable, agg=agg,
                            error=f"run_points could not start: {format_error(e, limit=800)}")
    # A download note that every site shares is said once, below the table.
    told = [r.get("weather_notes") or [] for r in rows if r.get("weather_years")]
    shared = [n for n in told[0] if all(n in t for t in told)] if len(told) > 1 else []
    for r in rows:
        left = [n for n in r.pop("weather_notes", []) if n not in shared]
        if left:
            r["weather_notes"] = left
    n_ok = sum(1 for r in rows if r.get("ok"))
    n_soil = sum(1 for r in rows if r.get("soil_ok"))
    spans = sorted({r["weather_years"] for r in rows if r.get("weather_years")})
    soil_note = (f"a SoilGrids soil for its own lat/lon at {n_soil}/{len(rows)} points (0-100 "
                 "cm; the rest failed or ran on the base model's soil, see error and soil_error)"
                 if with_soil else "the base model's soil")
    soil_src = None
    if with_soil:
        soil_src = "ISRIC SoilGrids 2.0 at " + (
            "each point, 0-100 cm" if n_soil == len(rows) else
            f"{n_soil}/{len(rows)} points, 0-100 cm; the rest used the base model's soil or failed")
    return PointsResult(
        ok=n_ok > 0, variable=variable, agg=agg, points=rows,
        provenance={"model_source": source, "engine": _engine_label(),
                    "weather_source": wx,
                    "weather_years": ", ".join(spans) or None,
                    "soil_source": soil_src},
        notes=[
            f"{n_ok}/{len(rows)} points ran. Each used {wx} weather and {soil_note}. These are "
            "model estimates. Use them to compare points with each other, not as measured yields.",
            "APSIM simulates one point at a time, so each point is its own run. A point with "
            "ok=false failed on its own and did not stop the others.",
        ] + shared + ([wx_credit] if wx_credit else []),
    )


# ---------------------------------------------------------------------------
# analysis on top of a run
# ---------------------------------------------------------------------------
@_session_locked
def n_response(
    session_id: str, rate_column: str = "N", yield_column: str = "Yield",
    table: str = "Report", grain_price: Optional[float] = None,
    n_price: Optional[float] = None, by: Optional[list[str]] = None,
):
    """How much N should go on? Reads the last run's table (a factorial over N rates) and
    fits linear-plateau and quadratic-plateau response curves per season and pooled. Gives
    the agronomic optimum, and with grain_price ($/t) and n_price ($/kg N) the economic
    optimum (EONR) and margin per rate, plus P10/P50/P90 yield and margin per rate and how
    often the next rate step paid. The maths is in :mod:`nresponse`."""
    from . import nresponse

    sess, err = _get_session(session_id)
    if err:
        return nresponse.NResponseResult(ok=False, session_id=session_id, table=table, error=err)
    if sess.last_run_id is None:
        return nresponse.NResponseResult(
            ok=False, session_id=session_id, table=table,
            error="no results yet: run_model with an N factor first.")
    try:
        frame = history.load_latest(sess, table)
    except Exception as e:
        return nresponse.NResponseResult(
            ok=False, session_id=session_id, table=table,
            error=f"could not read table '{table}': {format_error(e, limit=800)}")
    res = nresponse.analyse_frame(frame, rate_column=rate_column, yield_column=yield_column,
                                  grain_price=grain_price, n_price=n_price, by=by)
    res.session_id = session_id
    res.table = table
    res.provenance = _results_provenance(sess)
    res.notes.extend(_edits_since_run_note(sess))
    if res.ok and sess.results_model is None:
        res.notes.append("No factors were passed to the last run, so these N rates come from the "
                         "model's own experiment or report. Check that rate_column is the N "
                         "treatment.")
    return res


# ---------------------------------------------------------------------------
# starting soil water and mineral N
# ---------------------------------------------------------------------------
_IC_NOTES = [
    "These are starting values. APSIM loads them once, on the Clock start date. In a "
    "multi-year run they are not reset each season. If the clock starts well before sowing, "
    "the fallow will change them by sowing day.",
    "Plant available water is measured above LL15 (not a crop lower limit).",
]


def _node_params(model: Any, path: str) -> dict[str, Any]:
    info = engine.inspect_params_by_path(model, path)
    p = info.get("Parameters", info) if isinstance(info, dict) else {}
    return p if isinstance(p, dict) else {}


def _round_list(values: list[float], nd: int = 6) -> list[float]:
    return [round(float(v), nd) for v in values]


def _plan_soil(model: Any, rec: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
    """Work out every write for one soil without touching the model. Raises ValueError
    with a plain reason if a node or property is missing or a value is out of range."""
    soil = rec["soil"]
    if not rec.get("physical"):
        raise ValueError(f"no Physical node under {soil}")
    phys = _node_params(model, rec["physical"])
    if not phys:
        raise ValueError(f"could not read {rec['physical']}")
    p_thick = initial.as_floats(phys.get("Thickness"), "Physical.Thickness")
    p_ll15 = initial.as_floats(phys.get("LL15"), "Physical.LL15")
    p_dul = initial.as_floats(phys.get("DUL"), "Physical.DUL")
    want_n = req["nitrate_kg_ha"] is not None or req["ammonium_kg_ha"] is not None
    p_bd = initial.as_floats(phys.get("BD"), "Physical.BD") if want_n else None
    if not (len(p_ll15) == len(p_dul) == len(p_thick)):
        raise ValueError(f"{rec['physical']}: Thickness, LL15 and DUL have different lengths")
    depth = req["depth_mm"]
    initial.check_depth(p_thick, depth)

    plan: dict[str, Any] = {"soil": soil, "writes": [], "report": {"soil": soil}}

    if req["water_fraction_full"] is not None or req["water_mm"] is not None:
        wpath = rec.get("water")
        if not wpath:
            raise ValueError(f"no Water node under {soil}")
        w = _node_params(model, wpath)
        thick = initial.as_floats(w.get("Thickness") or p_thick, f"{wpath}.Thickness")
        old = initial.as_floats(w.get("InitialValues"), f"{wpath}.InitialValues")
        if len(old) != len(thick):
            raise ValueError(f"{wpath}: InitialValues has {len(old)} layers but Thickness has "
                             f"{len(thick)}")
        ll15 = initial.map_concentration(p_ll15, p_thick, thick)
        dul = initial.map_concentration(p_dul, p_thick, thick)
        res = initial.water_layers(
            thick, ll15, dul, old, fraction_full=req["water_fraction_full"],
            paw_mm=req["water_mm"], depth_mm=depth, filled_from=req["filled_from"])
        new = _round_list(res["values"])
        rep = initial.water_report(thick, ll15, dul, new, old)
        rep.update({"node": wpath, "filled_from": req["filled_from"],
                    "paw_mm_set_in_depth": round(res["paw_mm_target"], 1),
                    "pawc_mm_in_depth": round(res["pawc_mm_in_depth"], 1)})
        plan["writes"].append((wpath, old, new))
        plan["report"]["water"] = rep

    for key, label, node_key in (("nitrate_kg_ha", "nitrate", "no3"),
                                 ("ammonium_kg_ha", "ammonium", "nh4")):
        amount = req[key]
        if amount is None:
            continue
        spath = rec.get(node_key)
        if not spath:
            raise ValueError(f"no {node_key.upper()} solute node under {soil}")
        s = _node_params(model, spath)
        thick = initial.as_floats(s.get("Thickness") or p_thick, f"{spath}.Thickness")
        old = initial.as_floats(s.get("InitialValues"), f"{spath}.InitialValues")
        if len(old) != len(thick):
            raise ValueError(f"{spath}: InitialValues has {len(old)} layers but Thickness has "
                             f"{len(thick)}")
        if "InitialValuesUnits" not in s:
            raise ValueError(f"could not read {spath}.InitialValuesUnits (ppm or kg/ha)")
        units = initial.parse_units(s.get("InitialValuesUnits"))
        initial.check_depth(thick, depth)
        bd = initial.map_concentration(p_bd, p_thick, thick)
        res = initial.nitrogen_layers(amount, thick, bd, units, old, depth)
        new = _round_list(res["values"])
        rep = initial.nitrogen_report(thick, bd, units, new, old)
        rep.update({"node": spath, "kg_ha_set_in_depth": round(amount, 1)})
        plan["writes"].append((spath, old, new))
        plan["report"][label] = rep
    return plan


@_session_locked
def set_initial_conditions(
    session_id: str, water_fraction_full: Optional[float] = None,
    water_mm: Optional[float] = None, nitrate_kg_ha: Optional[float] = None,
    ammonium_kg_ha: Optional[float] = None, depth_cm: Optional[float] = None,
    filled_from: str = "top",
) -> InitialConditionsResult:
    """Set the soil's starting water and mineral N from the totals a grower knows, e.g.
    "the profile is 60% full" or "80 kg nitrate N in the top 90 cm".

    Water: ``water_fraction_full`` (0-1 of plant available water capacity) or ``water_mm``
    (mm of plant available water above LL15), not both. ``filled_from='top'`` fills layers
    to DUL from the surface down (a wetting front); ``'evenly'`` gives every layer the same
    fraction. Nitrogen: ``nitrate_kg_ha`` / ``ammonium_kg_ha`` are kg N/ha, spread in
    proportion to layer thickness and written in the node's own units (ppm or kg/ha).
    ``depth_cm`` limits every change to the top of the profile (default: whole profile);
    layers below keep their current values. Applies to every soil in the model.

    Writes Water.InitialValues and NO3/NH4 InitialValues, logs each as an edit, and returns
    the per-layer values plus total mm PAW and kg N/ha. Nothing is written if any check
    fails. These are start-of-simulation values: they apply once, on the Clock start date."""
    sess, err = _get_session(session_id)
    if err:
        return InitialConditionsResult(ok=False, session_id=session_id, error=err)
    try:
        req = initial.validate_request(water_fraction_full, water_mm, nitrate_kg_ha,
                                       ammonium_kg_ha, depth_cm, filled_from)
    except ValueError as e:
        return InitialConditionsResult(ok=False, session_id=session_id, error=str(e))
    try:
        records = engine.soil_nodes(sess.model)
    except Exception as e:
        return InitialConditionsResult(
            ok=False, session_id=session_id,
            error=f"could not find the soil nodes: {format_error(e, limit=800)}")
    if not records:
        return InitialConditionsResult(
            ok=False, session_id=session_id,
            error="no Soil node found in this model. Attach one with set_soil, or check "
                  "inspect(session_id, node_type='Models.Soils.Soil').")

    plans = []
    for rec in records:
        try:
            plans.append(_plan_soil(sess.model, rec, req))
        except Exception as e:
            reason = str(e) if isinstance(e, ValueError) else format_error(e, limit=800)
            return InitialConditionsResult(
                ok=False, session_id=session_id,
                error=reason, notes=["Nothing was changed."])

    written: list[tuple[str, list[float], list[float]]] = []
    for plan in plans:
        for path, old, new in plan["writes"]:
            try:
                engine.edit_by_path(sess.model, path, {"InitialValues": new})
            except Exception as e:
                rollback_failed = []
                for wpath, wold, _ in reversed(written):
                    try:
                        engine.edit_by_path(sess.model, wpath, {"InitialValues": wold})
                    except Exception:
                        rollback_failed.append(wpath)
                notes = ["Earlier writes in this call were undone."]
                if rollback_failed:
                    notes = [f"Could not undo the write to: {', '.join(rollback_failed)}. "
                             "Reopen the model to be safe."]
                return InitialConditionsResult(
                    ok=False, session_id=session_id,
                    error=f"APSIM rejected InitialValues on {path}: "
                          f"{format_error(e, limit=800)}",
                    notes=notes)
            written.append((path, old, new))

    applied: list[dict[str, Any]] = []
    asked = {k: v for k, v in (("water_fraction_full", water_fraction_full),
                               ("water_mm", water_mm), ("nitrate_kg_ha", nitrate_kg_ha),
                               ("ammonium_kg_ha", ammonium_kg_ha), ("depth_cm", depth_cm))
             if v is not None}
    if water_fraction_full is not None or water_mm is not None:
        asked["filled_from"] = filled_from
    for path, old, new in written:
        entry = {"target": path, "property": "InitialValues",
                 "from": _round_list(old, 4), "to": _round_list(new, 4)}
        applied.append(entry)
        sess.log_edit(path, {"property": "InitialValues", "from": entry["from"],
                             "to": entry["to"], "via": "set_initial_conditions",
                             "request": asked})

    notes = list(_IC_NOTES)
    if req["depth_mm"] is not None:
        notes.append(f"Only the top {req['depth_mm'] / 10:g} cm was changed; deeper layers "
                     "kept their values. A layer that crosses that depth is a mix of new "
                     "and old, by thickness.")
        for p in plans:
            w = p["report"].get("water")
            if w and w.get("fraction_full") is not None:
                notes.append(
                    f"{p['soil']}: {w['paw_mm_set_in_depth']:g} mm PAW set in the top "
                    f"{req['depth_mm'] / 10:g} cm; the whole profile now holds "
                    f"{w['total_paw_mm']:g} mm ({w['fraction_full']:.0%} full).")
    if len(plans) > 1:
        notes.append(f"Applied to all {len(plans)} soils in the model.")
    return InitialConditionsResult(ok=True, session_id=session_id,
                                   soils=[p["report"] for p in plans],
                                   applied=applied, notes=notes)


# ---------------------------------------------------------------------------
# SILO (Australian climate)
# ---------------------------------------------------------------------------
def _set_weather_silo(sess: Any, lat: Optional[float], lon: Optional[float],
                      start: Optional[int], end: Optional[int], station: Any) -> EditResult:
    """Download a SILO .met (DataDrill at lat/lon, or PatchedPoint for a station), attach it,
    and set the clock to the days the file covers."""
    import os

    sid = sess.id
    has_station = station not in (None, "")
    if not has_station and (lat is None or lon is None):
        return EditResult(ok=False, session_id=sid,
                          error="source='silo' needs lat and lon, or a station number "
                                "(find one with find_weather_stations).")
    try:
        dl = silo.fetch_met(os.path.join(sess.scratch_dir, "weather"), lat=lat, lon=lon,
                            station=station if has_station else None,
                            start_year=start, end_year=end)
    except silo.SiloError as e:
        return EditResult(ok=False, session_id=sid, error=f"SILO weather failed: {e}")
    try:
        engine.set_weather_met(sess.model, dl.path)
    except Exception as e:
        return EditResult(ok=False, session_id=sid, error=silo.redact(
            f"set_weather failed attaching the SILO file: {format_error(e, limit=800)}"))
    n_clocks = engine.align_clock(sess.model, dl.start.isoformat(), dl.finish.isoformat())
    entry = {"source": dl.label, "years": dl.years, "start": dl.start.isoformat(),
             "end": dl.finish.isoformat(), "file": os.path.basename(dl.path),
             "attribution": silo.ATTRIBUTION}
    if dl.dataset == "DataDrill" and dl.info.latitude is not None:
        entry["grid_cell"] = [dl.info.latitude, dl.info.longitude]
    sess.weather_source, sess.weather_years = silo.redact(dl.label), dl.years
    sess.log_edit("weather", entry)
    notes = list(dl.notes)
    if n_clocks:
        notes.append(f"Clock set to {dl.start.isoformat()} .. {dl.finish.isoformat()} to "
                     "match the SILO file.")
    else:
        notes.append("Could not find a Clock to align. Set its Start/End with edit so the "
                     f"run stays inside {dl.start.isoformat()} .. {dl.finish.isoformat()}.")
    notes.append(f"tav {dl.info.tav} and amp {dl.info.amp} come from SILO's full record.")
    notes.append(silo.ATTRIBUTION)
    applied = {"target": "weather", "source": dl.label, "years": dl.years}
    return EditResult(ok=True, session_id=sid, applied=[applied], notes=notes)


def _silo_point_weather(start: Optional[int], end: Optional[int]) -> Any:
    """The per-point weather step run_points uses for SILO: DataDrill, attach, align."""
    def attach(model: Any, lat: float, lon: float, scratch: str) -> dict[str, Any]:
        dl = silo.fetch_met(scratch, lat=lat, lon=lon, start_year=start, end_year=end)
        engine.set_weather_met(model, dl.path)
        if not engine.align_clock(model, dl.start.isoformat(), dl.finish.isoformat()):
            raise RuntimeError("SILO weather attached but no Clock could be set to "
                               f"{dl.start.isoformat()} .. {dl.finish.isoformat()}")
        return {"years": dl.years, "label": dl.label, "notes": dl.notes}
    return attach


# ---------------------------------------------------------------------------
# downloaded daily weather (sources that serve tables, turned into .met here)
# ---------------------------------------------------------------------------
# source name -> module following the metsource contract (LABEL, ATTRIBUTION,
# setup_problem, fetch_met, redact). Each source PR adds its own entry.
_MET_DOWNLOADS: dict[str, Any] = {}
_MET_DOWNLOADS["daymet"] = daymet
_MET_DOWNLOADS["era5"] = era5
_MET_DOWNLOADS["chirps"] = chirps


def _weather_sources() -> tuple[str, ...]:
    return ("nasa", "silo", *_MET_DOWNLOADS)


def _weather_sources_text() -> str:
    names = [f"'{n}'" for n in _weather_sources()]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def _set_weather_download(sess: Any, source: str, lat: Optional[float], lon: Optional[float],
                          start: Optional[int], end: Optional[int]) -> EditResult:
    """Download daily weather from a registered source, write a .met, attach it, and set the
    clock to the days the file covers."""
    import os

    mod = _MET_DOWNLOADS[source]
    sid = sess.id
    if lat is None or lon is None:
        return EditResult(ok=False, session_id=sid,
                          error=f"source='{source}' needs both lat and lon.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return EditResult(ok=False, session_id=sid, error=f"lat/lon out of range: {lat}, {lon}")
    problem = mod.setup_problem()
    if problem:
        return EditResult(ok=False, session_id=sid, error=problem)
    try:
        dl = mod.fetch_met(os.path.join(sess.scratch_dir, "weather"), lat=lat, lon=lon,
                           start_year=start, end_year=end)
    except metsource.WeatherDownloadError as e:
        return EditResult(ok=False, session_id=sid,
                          error=mod.redact(f"{mod.LABEL} weather failed: {e}"))
    try:
        engine.set_weather_met(sess.model, dl.path)
    except Exception as e:
        return EditResult(ok=False, session_id=sid, error=mod.redact(
            f"set_weather failed attaching the {mod.LABEL} file: {format_error(e, limit=800)}"))
    n_clocks = engine.align_clock(sess.model, dl.start.isoformat(), dl.finish.isoformat())
    entry: dict[str, Any] = {"source": dl.label, "years": dl.years,
                             "start": dl.start.isoformat(), "end": dl.finish.isoformat(),
                             "file": os.path.basename(dl.path), "attribution": dl.attribution}
    if dl.lat is not None and (dl.lat, dl.lon) != (lat, lon):
        entry["grid_cell"] = [dl.lat, dl.lon]
    if dl.tav is not None:
        entry["tav"], entry["amp"] = dl.tav, dl.amp
    sess.weather_source, sess.weather_years = mod.redact(dl.label), dl.years
    sess.log_edit("weather", entry)
    notes = list(dl.notes)
    if n_clocks:
        notes.append(f"Clock set to {dl.start.isoformat()} .. {dl.finish.isoformat()} to "
                     f"match the {mod.LABEL} file.")
    else:
        notes.append("Could not find a Clock to align. Set its Start/End with edit so the "
                     f"run stays inside {dl.start.isoformat()} .. {dl.finish.isoformat()}.")
    if dl.tav is not None:
        notes.append(f"tav {dl.tav} and amp {dl.amp} were computed from the downloaded days.")
    notes.append(dl.attribution)
    applied = {"target": "weather", "source": dl.label, "years": dl.years}
    return EditResult(ok=True, session_id=sid, applied=[applied], notes=notes)


def _download_point_weather(source: str, start: Optional[int], end: Optional[int]) -> Any:
    """The per-point weather step run_points uses for a registered download source."""
    mod = _MET_DOWNLOADS[source]

    def attach(model: Any, lat: float, lon: float, scratch: str) -> dict[str, Any]:
        try:
            dl = mod.fetch_met(scratch, lat=lat, lon=lon, start_year=start, end_year=end)
        except metsource.WeatherDownloadError as e:
            raise RuntimeError(mod.redact(f"{mod.LABEL} weather failed: {e}")) from None
        engine.set_weather_met(model, dl.path)
        if not engine.align_clock(model, dl.start.isoformat(), dl.finish.isoformat()):
            raise RuntimeError(f"{mod.LABEL} weather attached but no Clock could be set to "
                               f"{dl.start.isoformat()} .. {dl.finish.isoformat()}")
        return {"years": dl.years, "label": mod.redact(dl.label),
                "notes": [mod.redact(n) for n in dl.notes]}
    return attach


def find_weather_stations(query: Any = None, lat: Optional[float] = None,
                          lon: Optional[float] = None, limit: int = 10) -> dict[str, Any]:
    """Find SILO weather stations (Australian Bureau of Meteorology sites).

    ``query`` text searches station names ('Dalby'); a number lists stations near that
    station. ``lat``/``lon`` alone lists the nearest stations; with ``query`` it sorts the
    name matches by distance. Returns ``{ok, stations: [{id, name, lat, lon, state,
    elevation_m, distance_km?}], notes}``. No email needed."""
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        return {"ok": False, "stations": [], "error": "limit must be a whole number."}
    q = (str(query).strip() if query is not None else "")
    has_point = lat is not None and lon is not None
    if (lat is None) != (lon is None):
        return {"ok": False, "stations": [], "error": "give both lat and lon, or neither."}
    if has_point and not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return {"ok": False, "stations": [], "error": f"lat/lon out of range: {lat}, {lon}"}
    if not q and not has_point:
        return {"ok": False, "stations": [],
                "error": "give a name to search (query='Dalby'), a station number, or lat/lon."}
    notes: list[str] = []
    try:
        if q.isdigit():
            found = silo.stations_near_station(q, radius_km=50)
            notes.append(f"Stations within 50 km of station {silo.normalise_station(q)}.")
        elif q:
            found = silo.search_stations(q)
            frag = silo.name_fragment(q)
            if frag != q:
                notes.append(f"SILO searches at most 10 characters with no spaces, so the "
                             f"search used '{frag}'.")
        else:
            found = silo.nearest_stations(lat, lon, limit=limit)
        if has_point and q:
            found = silo.nearest_stations(lat, lon, limit=len(found) or limit, stations=found)
    except silo.SiloError as e:
        return {"ok": False, "stations": [], "error": f"SILO station search failed: {e}"}
    if has_point and not silo.in_grid(lat, lon):
        notes.append("That point is outside Australia; SILO only covers Australia.")
    n = len(found)
    if n > limit:
        notes.append(f"Showing {limit} of {n} stations.")
    if not found:
        notes.append("No stations matched. Try a shorter name, or search by lat/lon.")
    else:
        notes.append("Use one with set_weather(session_id, station=<id>).")
    return {"ok": True, "stations": found[:limit], "n_found": n, "notes": notes}
