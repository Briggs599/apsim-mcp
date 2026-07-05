"""APSIM engine boundary: build, localize, run, and read yields from a model.

apsimNGpy (and pandas) import LAZILY inside the functions, so importing this module
costs nothing and the pure test suite runs without the engine installed. Tests
monkeypatch the orchestration entry points (build_model / localize / run_model) via
their re-exported names in apsim_tools, so the engine is never touched in the pure
suite.
"""

from __future__ import annotations

from typing import Any, Optional

from . import data_sources as ds
from .crops import _BIOMASS_SOURCE, _CROP_EXAMPLE, _YIELD_SOURCE
from .summary import summarize_distribution


def workdir() -> str:
    """Directory for .apsimx runs AND apsimNGpy's .scratch. MUST NOT be cloud-synced
    (OneDrive/Dropbox corrupts the SQLite results DB mid-run). Override via
    APSIM_MCP_WORKDIR; otherwise a temp subdir."""
    import os
    import tempfile

    wd = os.environ.get("APSIM_MCP_WORKDIR") or os.path.join(
        tempfile.gettempdir(), "apsim_mcp_runs"
    )
    os.makedirs(wd, exist_ok=True)
    return wd


# Standard APSIM Next Gen install locations, searched when APSIM_BIN_PATH is unset so
# a normal install needs NO configuration (time-to-first-use). Covers Windows, macOS and
# Linux (flat and version-nested layouts) plus user-local installs.
_BIN_GLOBS = [
    # Windows
    r"C:\Program Files\APSIM*\bin",
    r"C:\Program Files (x86)\APSIM*\bin",
    # macOS (.dmg app bundle)
    "/Applications/APSIM*.app/Contents/Resources/bin",
    # Linux (.deb / tarball) — flat and <version>-nested layouts
    "/usr/local/lib/apsim*/bin",
    "/usr/local/lib/apsim/*/bin",
    "/usr/local/APSIM*/bin",
    "/opt/apsim*/bin",
    "/opt/APSIM*/bin",
    # user-local (any OS)
    "~/APSIM*/bin",
    "~/.local/lib/apsim*/bin",
]


def _newest(paths: list[str]) -> Optional[str]:
    """Pick the last path by name (newest version for APSIM<ver> dirs). None if empty."""
    return sorted(paths)[-1] if paths else None


def find_apsim_bin() -> Optional[str]:
    """The APSIM Next Gen bin directory: APSIM_BIN_PATH if set, else auto-detected from
    a standard install. None if nothing is found (apsimNGpy may still locate it via its
    own config / the APSIM env var / PATH)."""
    import glob
    import os

    env = os.environ.get("APSIM_BIN_PATH")
    if env:
        return env
    hits: list[str] = []
    for pat in _BIN_GLOBS:
        hits.extend(g for g in glob.glob(os.path.expanduser(pat)) if os.path.isdir(g))
    return _newest(hits)


def check_engine_ready() -> Optional[str]:
    """None if a real run can proceed on THIS device; otherwise a clear, cross-platform
    reason plus the fix. Two things are needed: the apsimNGpy Python binding (the ``engine``
    extra) and the APSIM Next Gen binaries. Called from ``ensure_engine`` so run_scenario
    fail-closes with an actionable message instead of a raw ImportError/FileNotFoundError."""
    try:
        import apsimNGpy  # noqa: F401
    except Exception:
        return (
            "the APSIM engine binding (apsimNGpy) is not installed. Add the engine extra - "
            'pip install -e ".[serve,engine]", or set the plugin .mcp.json extra to '
            "--extra serve --extra engine - then restart."
        )
    if find_apsim_bin() is None:
        # Our globs missed it; let apsimNGpy's own config have the final say before we
        # declare APSIM absent (avoids a false negative when it is on PATH / configured).
        try:
            from apsimNGpy.config import get_apsim_bin_path

            if get_apsim_bin_path():
                return None
        except Exception:
            pass
        return (
            "APSIM Next Gen is not installed or could not be found on this device. Install "
            "it (free non-commercial: https://registration.apsim.info); a standard install "
            "is auto-detected on Windows, macOS and Linux, or set APSIM_BIN_PATH to its bin "
            "directory."
        )
    return None


def ensure_engine() -> None:
    """Configure the engine before apsimNGpy is imported. Fail-closed early with an
    actionable message if the engine isn't set up (``check_engine_ready``); chdir to the
    workdir so apsimNGpy's SCRATCH (`<cwd>/.scratch`, resolved at import) lands there and
    not in the repo/cloud; point apsimNGpy at the APSIM bin (auto-detected if not set); and
    bound network reads so a stalled climate/soil fetch can't freeze a call forever."""
    import os
    import socket

    reason = check_engine_ready()
    if reason:
        raise RuntimeError(reason)

    # Cap every socket read (NASA POWER climate + SoilGrids soil fetch inside apsimNGpy
    # have no timeout of their own). Per-operation, so a slow-but-progressing download is
    # fine; only a wedged read trips it -> the fetch raises -> we fail-closed with a note
    # instead of hanging the user's tool call. Override via APSIM_MCP_NET_TIMEOUT (s).
    try:
        socket.setdefaulttimeout(float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "90")))
    except (TypeError, ValueError):
        socket.setdefaulttimeout(90.0)

    os.chdir(workdir())
    bin_path = find_apsim_bin()
    if bin_path:
        from apsimNGpy.config import set_apsim_bin_path

        set_apsim_bin_path(bin_path)


def build_model(crop: str, soil: ds.SoilResolution, climate: ds.ClimateResolution) -> Any:
    """Load the bundled APSIM example for the crop (apsimNGpy ApsimModel). It carries
    its own multi-year weather; ``localize`` then swaps in the real SILO climate."""
    import os

    ensure_engine()  # chdir to workdir + set bin path BEFORE importing apsimNGpy
    from apsimNGpy.core.apsim import ApsimModel

    example = _CROP_EXAMPLE[crop.lower().strip()]
    out_path = os.path.join(workdir(), f"{example}_run.apsimx")
    return ApsimModel(example, out_path=out_path)


def list_cultivars(crop: str) -> Optional[list[str]]:
    """Valid cultivar names for the crop, read from the bundled example model. None on
    any failure (engine unavailable etc.), so callers stay fail-safe."""
    try:
        model = build_model(crop, None, None)  # build doesn't use soil/climate
        names = [str(x) for x in model.inspect_model("Models.PMF.Cultivar", fullpath=False)]
        return sorted(set(names)) or None
    except Exception:
        return None


def _align_clock(model: Any, climate: ds.ClimateResolution, notes: list[str]) -> None:
    """Align the model Clock to the climate window so every run covers the same years."""
    try:
        start_y, end_y = climate.years.split("-")[:2]
        for clock in [str(c) for c in model.inspect_model("Models.Clock", fullpath=False)]:
            model.edit_model(
                model_type="Models.Clock", model_name=clock,
                Start=f"{start_y}-01-01", End=f"{end_y}-12-31",
            )
    except Exception as e:
        notes.append(
            f"CAUTION: real weather was attached but the Clock could NOT be aligned to "
            f"{climate.years} ({type(e).__name__}) - the run may use the example's "
            "original year range, so the climate window is uncertain."
        )


def localize(model: Any, climate: ds.ClimateResolution) -> list[str]:
    """Swap the example's weather for the real localized climate and align the Clock,
    routing by climate.kind: 'silo' (attach a pre-fetched SILO .met), 'nasa' (fetch
    NASA POWER for lat/lon at run time, apsimNGpy get_weather_from_web), or 'example'
    (no-op). Returns human-readable 'applied' notes."""
    import os

    kind = getattr(climate, "kind", "example")
    if kind == "silo":
        mp = getattr(climate, "met_path", "") or ""
        if not mp or not os.path.exists(mp):
            return []
        model.replace_met_file(weather_file=mp)
        notes = [f"climate localized to SILO .met ({climate.years})"]
        _align_clock(model, climate, notes)
        return notes
    if kind == "nasa":
        notes = [f"climate localized to NASA POWER ({climate.years}, global)"]
        _align_clock(model, climate, notes)  # match the clock BEFORE fetching
        try:
            model.get_weather_from_web(
                lonlat=(climate.lon, climate.lat),
                start=climate.start_year, end=climate.end_year, source="nasa",
            )
        except Exception as e:
            notes.append(
                f"CAUTION: NASA POWER weather fetch failed ({type(e).__name__}); the run "
                "used the example's own climate - NOT localized to this point."
            )
        return notes
    return []  # example / unknown -> no-op


def localize_soil(model: Any, lat: float, lon: float) -> str:
    """Attach a global SoilGrids (ISRIC) soil profile for the point (apsimNGpy
    get_soil_from_web). Fail-safe: keeps the example soil with a CAUTION on error."""
    try:
        model.get_soil_from_web(lonlat=(lon, lat), source="isric")
        return "soil localized to SoilGrids (ISRIC, global) for the point"
    except Exception as e:
        return (
            f"CAUTION: SoilGrids soil fetch failed ({type(e).__name__}); kept the "
            "example's soil - NOT localized to this point."
        )


def run_model(model: Any) -> Any:
    """Run the model and return the results DataFrame (apsimNGpy: run() then the
    .results property, per-year harvest rows)."""
    model.run(verbose=False)
    return model.results


def extract_yield_values(results: Any, crop: str) -> list[float]:
    """Pull the per-year yield series (DataFrame or list), converted to t/ha via the
    crop's entry in _YIELD_SOURCE. A plain list (tests/fakes) is assumed to already be
    t/ha and passed through. Raises if a populated result set lacks the yield column
    (a real error, not an empty run)."""
    if results is None:
        return []
    if hasattr(results, "columns"):  # pandas DataFrame from the engine
        src = _YIELD_SOURCE.get(crop.lower().strip())
        if src is None:
            return []
        col, mult = src
        cols = list(results.columns)
        if col not in cols:
            if len(results) > 0:
                raise ValueError(
                    f"expected yield column '{col}' not found for {crop}; the results "
                    f"have columns {cols}"
                )
            return []
        return [float(v) * mult for v in results[col].tolist()]
    return list(results)  # list path: already t/ha


def distinct_years(results: Any) -> Optional[int]:
    """Count distinct calendar years (from Clock.Today). Tells a clean climate-year
    series (rows == years) from a factorial where several rows share a year. None if
    the results lack a date column (e.g. test lists)."""
    if not hasattr(results, "columns") or "Clock.Today" not in list(
        getattr(results, "columns", [])
    ):
        return None
    try:
        return len({str(x)[:4] for x in results["Clock.Today"].tolist()})
    except Exception:
        return None


def summarize(results: Any, crop: str, unit: str = "t/ha"):
    """Extract yields and summarize to P10/P50/P90 (None if nothing valid)."""
    return summarize_distribution(extract_yield_values(results, crop), unit=unit)


def extract_growth(results: Any, crop: str) -> dict[str, Any]:
    """Above-ground biomass (t/ha) and harvest index (grain / above-ground biomass), as
    medians across the harvested years - real APSIM outputs beyond grain yield, useful to
    a physiologist/agronomist. Fully fail-safe: {} if the columns aren't present (e.g. a
    fake/list result, or a crop whose example lacks the biomass column)."""
    crop_l = crop.lower().strip()
    src = _YIELD_SOURCE.get(crop_l)
    bcol = _BIOMASS_SOURCE.get(crop_l)
    if not hasattr(results, "columns") or src is None or not bcol:
        return {}
    cols = list(results.columns)
    gcol, mult = src
    if gcol not in cols or bcol not in cols:
        return {}
    try:
        import statistics

        grain = [float(v) for v in results[gcol].tolist()]
        bio = [float(v) for v in results[bcol].tolist()]
        if not bio:
            return {}
        out: dict[str, Any] = {
            "biomass_p50_t_ha": round(statistics.median(b * mult for b in bio), 3),
            "biomass_note": "above-ground biomass at harvest (median across climate years)",
        }
        hi = [g / b for g, b in zip(grain, bio) if b > 0]
        if hi:
            out["harvest_index"] = round(statistics.median(hi), 3)
        return out
    except Exception:
        return {}


def extract_phenology(results: Any) -> dict[str, Any]:
    """Best-effort phenology (final growth stage, sample harvest dates). {} if the
    columns aren't present."""
    if not hasattr(results, "columns"):
        return {}
    out: dict[str, Any] = {}
    cols = list(results.columns)
    stage_col = next((c for c in cols if c.endswith("CurrentStageName")), None)
    if stage_col is not None:
        try:
            out["final_stage"] = str(results[stage_col].iloc[-1])
        except Exception:
            pass
    if "Clock.Today" in cols:
        try:
            out["harvest_dates_sample"] = [
                str(x) for x in results["Clock.Today"].tolist()[:3]
            ]
        except Exception:
            pass
    return out


# ===========================================================================
# GENERAL PRIMITIVES — the "APSIM over MCP" engine boundary.
#
# These re-expose apsimNGpy's GENERIC model-tree operations (enumerate examples,
# load any model, inspect the tree / any node, edit any node property, add any
# report variable, run, read arbitrary result tables). The grain helpers above use
# a fixed slice of these; here they are exposed in full so ANY model, node and
# output is reachable. apsimNGpy imports lazily inside each function, so this module
# still imports with no engine in the pure test suite; the tool layer monkeypatches
# these by name. API choices follow what was verified against APSIM 2026.7: use
# get_model_paths / inspect_model (NOT the version-broken simulation_names), and
# ExperimentManager for factorials (NOT the broken ApsimModel.create_experiment).
# ===========================================================================
def _sessions_root() -> str:
    """Parent dir for per-session scratch (under the non-cloud-synced workdir)."""
    import os

    root = os.path.join(workdir(), "sessions")
    os.makedirs(root, exist_ok=True)
    return root


def examples_dir() -> Optional[str]:
    """Directory holding the bundled APSIM example .apsimx files, or None."""
    import os

    try:
        from apsimNGpy.core.base_data import EXAMPLES_DATA

        if EXAMPLES_DATA and os.path.isdir(str(EXAMPLES_DATA)):
            return str(EXAMPLES_DATA)
    except Exception:
        pass
    bin_path = find_apsim_bin()
    if bin_path:
        cand = os.path.join(os.path.dirname(bin_path.rstrip("/\\")), "Examples")
        if os.path.isdir(cand):
            return cand
    return None


def list_examples() -> list[dict[str, str]]:
    """Every bundled example model as ``[{name, path}]`` (name = file stem). These are
    the starting points beyond the three grain crops — pastures, trees, soil-only, other
    crops. Empty list if the examples dir can't be located."""
    import glob
    import os

    d = examples_dir()
    if not d:
        return []
    out: list[dict[str, str]] = []
    for p in sorted(glob.glob(os.path.join(d, "**", "*.apsimx"), recursive=True)):
        out.append({"name": os.path.splitext(os.path.basename(p))[0], "path": p})
    return out


def load_model(source: str, source_type: str = "example") -> tuple[Any, str]:
    """Load a model into a fresh isolated scratch dir. ``source_type`` is 'example' (a
    bundled short name like 'Maize') or 'path' (a .apsimx on disk). Returns
    ``(model, scratch_dir)``; the caller registers the session and owns cleanup.
    ``ensure_engine`` runs first, so a missing engine fails-closed with an actionable
    message rather than a raw ImportError."""
    import os
    import uuid

    ensure_engine()
    from apsimNGpy.core.apsim import ApsimModel

    scratch = os.path.join(_sessions_root(), uuid.uuid4().hex[:12])
    os.makedirs(scratch, exist_ok=True)
    out_path = os.path.join(scratch, "model.apsimx")
    model = ApsimModel(source, out_path=out_path)  # accepts a short name OR a full path
    return model, scratch


def model_paths(model: Any) -> list[str]:
    """Every node's APSIM path (the LLM's map of the tree). [] on failure."""
    try:
        return [str(p) for p in model.get_model_paths()]
    except Exception:
        return []


def list_of_type(model: Any, model_type: str, fullpath: bool = False) -> list[str]:
    """Names (or full paths) of every node of an APSIM type, e.g. 'Models.PMF.Plant',
    'Models.Manager', 'Models.Report', 'Models.Core.Simulation'. [] on failure."""
    try:
        return [str(x) for x in model.inspect_model(model_type, fullpath=fullpath)]
    except Exception:
        return []


def inspect_params(model: Any, model_type: str, name: Optional[str] = None) -> dict[str, Any]:
    """A node's editable parameters + current values (wraps inspect_model_parameters).
    {} on failure so callers stay fail-safe."""
    try:
        if name is not None:
            res = model.inspect_model_parameters(model_type, model_name=name)
        else:
            res = model.inspect_model_parameters(model_type)
        return dict(res) if isinstance(res, dict) else {"value": res}
    except Exception:
        return {}


def inspect_params_by_path(model: Any, path: str) -> dict[str, Any]:
    """A node's parameters addressed by APSIM path. {} on failure."""
    try:
        res = model.inspect_model_parameters_by_path(path)
        return dict(res) if isinstance(res, dict) else {"value": res}
    except Exception:
        return {}


def edit_by_path(model: Any, path: str, changes: dict[str, Any]) -> None:
    """Set arbitrary node properties addressed by APSIM path (wraps edit_model_by_path).
    Raises on an unsupported node type / bad property so the tool can fail-closed."""
    model.edit_model_by_path(path=path, **changes)


def add_report_vars(
    model: Any, variables: list[str], report_name: str = "Report",
    events: Optional[list[str]] = None,
) -> None:
    """Add report variables (any APSIM reporting expression, e.g.
    '[Soil].SoilWater.Drainage as drainage') to a report node so arbitrary outputs are
    produced. Raises on failure."""
    kw: dict[str, Any] = {"variable_spec": list(variables), "report_name": report_name}
    if events:
        kw["set_event_names"] = list(events)
    model.add_report_variable(**kw)


def result_tables(model: Any) -> list[str]:
    """Names of the result tables the last run produced. Falls back to ['Report']."""
    try:
        tl = list(model.tables_list)
        return [str(t) for t in tl] if tl else ["Report"]
    except Exception:
        return ["Report"]


def results_frame(model: Any, report_name: Optional[str] = None) -> Any:
    """The results DataFrame for a report table (default: the model's combined results).
    Uses get_simulated_output for a named table, else the .results property."""
    if report_name:
        try:
            return model.get_simulated_output(report_names=[report_name], axis=0)
        except Exception:
            pass
    return model.results


def describe_model(model: Any) -> dict[str, Any]:
    """Assemble a structural summary of a loaded model: node paths, simulations, plants,
    each report + its current variables/events, and weather/soil presence. All parts are
    fail-safe ([] / {} on any single failure) so a partial model still describes."""
    reports: list[dict[str, Any]] = []
    for rname in list_of_type(model, "Models.Report"):
        rp = inspect_params(model, "Models.Report", rname)
        params = rp.get("Parameters", rp) if isinstance(rp, dict) else {}
        reports.append({
            "name": rname,
            "variables": params.get("VariableNames") or params.get("Variables") or [],
            "events": params.get("EventNames") or params.get("Events") or [],
        })
    return {
        "node_paths": model_paths(model),
        "simulations": list_of_type(model, "Models.Core.Simulation"),
        "plants": list_of_type(model, "Models.PMF.Plant"),
        "reports": reports,
        "weather": list_of_type(model, "Models.Climate.Weather"),
        "soils": list_of_type(model, "Models.Soils.Soil"),
    }


def _align_clock_years(model: Any, start: int, end: int) -> None:
    """Set every Clock to span [start, end] whole years, so a freshly-attached weather
    record covers the simulated period. Best-effort."""
    try:
        for clock in [str(c) for c in model.inspect_model("Models.Clock", fullpath=False)]:
            model.edit_model(model_type="Models.Clock", model_name=clock,
                             Start=f"{int(start)}-01-01", End=f"{int(end)}-12-31")
    except Exception:
        pass


def set_weather_web(model: Any, lat: float, lon: float,
                    start: Optional[int] = None, end: Optional[int] = None,
                    source: str = "nasa") -> None:
    """Fetch real climate for a point (NASA POWER by default) and attach it, aligning the
    clock to [start, end] when both are given so the run covers the fetched period."""
    kw: dict[str, Any] = {"lonlat": (lon, lat), "source": source}
    if start is not None:
        kw["start"] = int(start)
    if end is not None:
        kw["end"] = int(end)
    model.get_weather_from_web(**kw)
    if start is not None and end is not None:
        _align_clock_years(model, start, end)


def set_weather_met(model: Any, met_path: str) -> None:
    """Attach a user-supplied .met weather file."""
    model.replace_met_file(weather_file=met_path)


def set_soil_web(model: Any, lat: float, lon: float, source: str = "isric") -> None:
    """Fetch a soil profile for a point (SoilGrids/ISRIC) and attach it."""
    model.get_soil_from_web(lonlat=(lon, lat), source=source)


# NOTE: structural node add/remove (apsimNGpy add_model / remove_model) is intentionally
# NOT exposed: both are broken in APSIM 2026.7 — add_model raises on a removed .NET API
# (FindDescendant) and remove_model silently no-ops. Revisit when the binding is fixed.


def save_model_to(model: Any, path: str) -> str:
    """Write the current (edited) model to a .apsimx file at ``path``; returns the path."""
    model.save(path)
    return path


def run_factorial(
    base_path: str, factor_specs: list[dict[str, Any]], out_path: str,
    permutation: bool = True,
) -> Any:
    """Run a factorial experiment built from a saved base model and return the
    ExperimentManager (which holds the results). ``base_path`` is a .apsimx file — the
    session's edited model, persisted first so every prior edit is inherited.
    ``factor_specs`` is ``[{'spec': '[Node].Property = v1, v2', 'name': 'label'}]``; each
    becomes a crossed factor. Uses ``core.experiment.ExperimentManager`` (the 2026.7
    replacement for the deprecated ApsimModel.create_experiment). Raises on failure so the
    caller fail-closes. Results carry one column per factor (named by 'name'), read back
    with results_frame like any other run. Honours APSIM_MCP_RUN_TIMEOUT (seconds)."""
    import os

    ensure_engine()
    from apsimNGpy.core.experiment import ExperimentManager

    em = ExperimentManager(base_path, out_path=out_path)
    em.init_experiment(permutation=permutation)
    for fs in factor_specs:
        em.add_factor(specification=fs["spec"], factor_name=fs.get("name"))
    to = os.environ.get("APSIM_MCP_RUN_TIMEOUT")
    em.run(verbose=False, timeout=int(to) if to else None)
    return em
