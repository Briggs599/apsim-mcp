"""APSIM engine boundary: the general primitive operations over a loaded model.

apsimNGpy (and pandas) import LAZILY inside the functions, so importing this module
costs nothing and the pure test suite runs without the engine installed. The tool layer
(primitives.py) monkeypatches these entry points by name, so the engine is never touched
in the pure suite.
"""

from __future__ import annotations

import threading
from typing import Any, Optional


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
    # Windows (machine-wide and per-user installers)
    r"C:\Program Files\APSIM*\bin",
    r"C:\Program Files (x86)\APSIM*\bin",
    "~/AppData/Local/Programs/APSIM*/bin",
    # macOS (.dmg app bundle)
    "/Applications/APSIM*.app/Contents/Resources/bin",
    # Linux .deb from builds.apsim.info: /usr/local/lib/apsim/<version>/bin
    "/usr/local/lib/apsim/*/bin",
    "/usr/local/lib/apsim*/bin",
    "/usr/local/APSIM*/bin",
    "/opt/apsim*/bin",
    "/opt/APSIM*/bin",
    # Official Docker image (apsiminitiative/apsimng): binaries sit directly in /opt/apsim
    "/opt/apsim",
    # user-local (any OS)
    "~/APSIM*/bin",
    "~/.local/lib/apsim*/bin",
]


def _is_apsim_bin(path: str) -> bool:
    """True if ``path`` holds the APSIM engine (Models.dll). This skips a leftover bin
    folder after an uninstall, and any unrelated /opt/apsim* folder."""
    import os

    return os.path.isfile(os.path.join(path, "Models.dll"))


def _version_key(path: str) -> tuple:
    """Sort key: the last dotted version number in the path, compared as numbers, so
    2026.10.8100.0 sorts after 2026.7.8065.0. Paths with no version sort first."""
    import re

    found = re.findall(r"\d+(?:\.\d+)+", path)
    return (tuple(int(x) for x in found[-1].split(".")) if found else (), path)


def _newest(paths: list[str]) -> Optional[str]:
    """Pick the path with the highest APSIM version. None if empty."""
    return max(paths, key=_version_key) if paths else None


def find_apsim_bin() -> Optional[str]:
    """The APSIM Next Gen bin directory: APSIM_BIN_PATH if set, else the newest standard
    install that has Models.dll in it. None if nothing is found (apsimNGpy may still
    locate it via its own config / the APSIM env var / PATH)."""
    import glob
    import os

    env = os.environ.get("APSIM_BIN_PATH")
    if env:
        return env
    hits: list[str] = []
    for pat in _BIN_GLOBS:
        hits.extend(os.path.normpath(g) for g in glob.glob(os.path.expanduser(pat))
                    if _is_apsim_bin(g))
    return _newest(sorted(set(hits)))


def min_free_gb() -> float:
    """Free-space floor (GB) under which the engine refuses to start. A full disk HANGS the
    CLR import (which no try/except can unstick), so we convert it to an instant, clear,
    recoverable error. Override with APSIM_MCP_MIN_FREE_GB (e.g. lower it once you've pinned
    all scratch off the full drive)."""
    import os

    try:
        return float(os.environ.get("APSIM_MCP_MIN_FREE_GB", "2"))
    except (TypeError, ValueError):
        return 2.0


def low_disk_volumes(min_gb: float) -> list[tuple[str, float]]:
    """The volumes that matter for a run — the workdir, the system temp dir, and (on
    Windows) the system drive — that have LESS than ``min_gb`` free, as ``(path, free_gb)``.
    The system drive is checked even when TEMP is redirected, because the .NET runtime / JIT
    / DLL load still needs it (TEMP=D: alone did NOT prevent the hang). Uses only stdlib
    ``shutil.disk_usage``, so this can never hang on the engine import."""
    import os
    import shutil
    import tempfile

    candidates = [workdir(), tempfile.gettempdir()]
    sysdrive = os.environ.get("SystemDrive")
    if sysdrive:
        candidates.append(sysdrive + os.sep)
    low: list[tuple[str, float]] = []
    seen: set[str] = set()
    for p in candidates:
        try:
            anchor = os.path.splitdrive(os.path.abspath(p))[0].upper() or os.path.abspath(p)
        except Exception:
            continue
        if anchor in seen:
            continue
        seen.add(anchor)
        try:
            free_gb = shutil.disk_usage(p).free / (1024 ** 3)
        except Exception:
            continue  # a volume we can't stat is not one we should block on
        if free_gb < min_gb:
            low.append((p, round(free_gb, 2)))
    return low


def _pin_scratch_dirs() -> None:
    """Point .NET single-file extraction (DOTNET_BUNDLE_EXTRACT_BASE_DIR) and TMP/TEMP at
    the workdir volume so engine scratch avoids a possibly-full system drive. Moves TMP/TEMP
    only when unset or still on the system drive — an explicit off-system-drive choice (a
    launcher's TEMP=D:\\...) is left alone. Best-effort; never raises."""
    import os

    wd = workdir()
    try:
        dot = os.path.join(wd, "dotnet")
        os.makedirs(dot, exist_ok=True)
    except Exception:
        return
    os.environ.setdefault("DOTNET_BUNDLE_EXTRACT_BASE_DIR", dot)
    sysdrive = (os.environ.get("SystemDrive") or "").upper()
    for var in ("TMP", "TEMP"):
        cur = os.environ.get(var)
        if not cur:
            os.environ[var] = wd
            continue
        try:
            on_sysdrive = bool(sysdrive) and (
                os.path.splitdrive(os.path.abspath(cur))[0].upper() == sysdrive
            )
        except Exception:
            on_sysdrive = False
        if on_sysdrive:  # e.g. the Windows default C:\...\Temp — move it off C:
            os.environ[var] = wd


def check_engine_ready() -> Optional[str]:
    """None if a real run can proceed on THIS device; otherwise a clear, cross-platform
    reason plus the fix. Two things are needed: the apsimNGpy Python binding (the ``engine``
    extra) and the APSIM Next Gen binaries. Called from ``ensure_engine`` so a run
    fail-closes with an actionable message instead of a raw ImportError/FileNotFoundError.
    Refuses up front when disk is critically low, since that HANGS the CLR import rather than
    raising (no try/except can unstick a wedged native import)."""
    # 0. Disk preflight FIRST — before the CLR-loading apsimNGpy import that a full disk
    #    hangs. low_disk_volumes uses only stdlib shutil, so this step can never hang.
    min_free = min_free_gb()
    low = low_disk_volumes(min_free)
    if low:
        path, free = min(low, key=lambda pf: pf[1])
        return (
            f"only {free:.2f} GB free on {path} - APSIM's .NET runtime needs >= {min_free:g} GB "
            "of scratch and will HANG (not error) on a full disk. Free space, or point "
            "APSIM_MCP_WORKDIR / TEMP / DOTNET_BUNDLE_EXTRACT_BASE_DIR at a roomier drive; if "
            "you have already pinned all scratch off the full drive, lower the bar with "
            "APSIM_MCP_MIN_FREE_GB."
        )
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
    actionable message if the engine isn't set up OR disk is critically low
    (``check_engine_ready``); pin .NET/temp scratch off a possibly-full system drive
    (``_pin_scratch_dirs``); chdir to the workdir so apsimNGpy's SCRATCH (`<cwd>/.scratch`,
    resolved at import) lands there and not in the repo/cloud; point apsimNGpy at the APSIM
    bin (auto-detected if not set); and bound network reads so a stalled climate/soil fetch
    can't freeze a call forever."""
    import os
    import socket

    # Pin .NET single-file extraction + temp off a possibly-full system drive BEFORE
    # anything imports apsimNGpy (the CLR extracts to the bundle dir / TEMP on load).
    _pin_scratch_dirs()
    reason = check_engine_ready()
    if reason:
        raise RuntimeError(reason)

    # Cap every socket read (NASA POWER climate + SoilGrids soil fetch inside apsimNGpy have
    # no timeout of their own). Per-operation, so a slow-but-progressing download is fine;
    # only a wedged read trips it -> the fetch raises -> we fail-closed. Kept BELOW a typical
    # MCP client request timeout so a stalled fetch fails cleanly server-side (ok=False)
    # instead of the client giving up and losing the session. Override via APSIM_MCP_NET_TIMEOUT (s).
    try:
        socket.setdefaulttimeout(float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "45")))
    except (TypeError, ValueError):
        socket.setdefaulttimeout(45.0)

    os.chdir(workdir())
    bin_path = find_apsim_bin()
    if bin_path:
        from apsimNGpy.config import set_apsim_bin_path

        set_apsim_bin_path(bin_path)


def run_model(model: Any) -> Any:
    """Run the model and return the results DataFrame (apsimNGpy: run() then the
    .results property, per-year harvest rows)."""
    model.run(verbose=False)
    return model.results


# ===========================================================================
# GENERAL PRIMITIVES — the "APSIM over MCP" engine boundary.
#
# These re-expose apsimNGpy's GENERIC model-tree operations (enumerate examples,
# load any model, inspect the tree / any node, edit any node property, add any
# report variable, run, read arbitrary result tables) so ANY model, node and output is
# reachable. apsimNGpy imports lazily inside each function, so this module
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


def examples_beside_bin(bin_path: Optional[str]) -> Optional[str]:
    """The Examples folder next to an APSIM bin folder, or None. Every official layout
    puts it there: <install>/bin + <install>/Examples on Windows and the Linux .deb,
    Contents/Resources/{bin,Examples} on macOS. apsimNGpy looks in the same place when
    it opens an example by name. The Docker image ships no Examples; mount them at
    /opt/Examples (beside /opt/apsim)."""
    import os

    if not bin_path:
        return None
    cand = os.path.join(os.path.dirname(bin_path.rstrip("/\\")), "Examples")
    return cand if os.path.isdir(cand) else None


def examples_dir() -> Optional[str]:
    """Directory holding the bundled APSIM example .apsimx files, or None. Checks beside
    the bin folder first, which needs no engine import; falls back to apsimNGpy's own
    setting (which loads .NET)."""
    import os

    found = examples_beside_bin(find_apsim_bin())
    if found:
        return found
    try:
        from apsimNGpy.core.base_data import EXAMPLES_DATA

        if EXAMPLES_DATA and os.path.isdir(str(EXAMPLES_DATA)):
            return str(EXAMPLES_DATA)
    except Exception:
        pass
    return None


def list_examples() -> list[dict[str, str]]:
    """Every bundled example model as ``[{name, path}]`` (name = file stem). These are the
    starting points to open — crops, pastures, trees, soil-only sims and more. Empty list
    if the examples dir can't be located."""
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


def edit_by_path(model: Any, path: str, changes: dict[str, Any], replace: bool = False) -> None:
    """Set arbitrary node properties addressed by APSIM path (wraps edit_model_by_path).
    ``replace=True`` clears the node's existing value first (clear_old) — needed to RESET an
    array property such as a report's VariableNames, which otherwise APPENDS. Raises on an
    unsupported node type / bad property so the tool can fail-closed."""
    model.edit_model_by_path(path=path, clear_old=replace, **changes)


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


def _year_of(value: Any) -> Optional[int]:
    """The year of a Clock date as apsimNGpy returns it: a datetime, a .NET DateTime
    (``.Year``) or a string such as '1990-01-01T00:00:00'. None if unreadable."""
    import re

    for attr in ("year", "Year"):
        y = getattr(value, attr, None)
        if isinstance(y, int):
            return y
    m = re.match(r"\s*(\d{4})", str(value)) if value is not None else None
    return int(m.group(1)) if m else None


def clock_years(model: Any) -> Optional[tuple[int, int]]:
    """The (first, last) calendar years the model's Clock nodes cover, or None if no
    Clock can be read. With several clocks, the widest span."""
    starts: list[int] = []
    ends: list[int] = []
    for name in list_of_type(model, "Models.Clock"):
        params = inspect_params(model, "Models.Clock", name)
        if "Start" not in params:  # some versions nest the values one level down
            params = next((v for v in params.values()
                           if isinstance(v, dict) and "Start" in v), params)
        s, e = _year_of(params.get("Start")), _year_of(params.get("End"))
        if s is not None and e is not None:
            starts.append(s)
            ends.append(e)
    if not starts:
        return None
    return min(starts), max(ends)


def _align_clock_years(model: Any, start: int, end: int) -> tuple[bool, Optional[str]]:
    """Set every Clock to run from 1 Jan ``start`` to 31 Dec ``end`` so the fetched
    weather covers the simulated period. Returns ``(aligned, reason_if_not)``."""
    try:
        clocks = [str(c) for c in model.inspect_model("Models.Clock", fullpath=False)]
    except Exception as e:
        return False, f"could not list Clock nodes ({type(e).__name__}: {e})"
    if not clocks:
        return False, "the model has no Clock node"
    for clock in clocks:
        try:
            model.edit_model(model_type="Models.Clock", model_name=clock,
                             Start=f"{int(start)}-01-01", End=f"{int(end)}-12-31")
        except Exception as e:
            return False, f"could not edit Clock '{clock}' ({type(e).__name__}: {e})"
    return True, None


def _resolve_years(model: Any, start: Optional[int], end: Optional[int]) -> tuple[int, int, str]:
    """Weather years to fetch: the ones given (both or neither), else the Clock's.
    Returns ``(start, end, 'request' | 'clock')``. Raises ValueError with the fix."""
    if (start is None) != (end is None):
        raise ValueError("give both start and end years, or neither (then the model's "
                         "Clock years are used)")
    if start is None:
        years = clock_years(model)
        if years is None:
            raise ValueError("no start/end given and the model's Clock dates could not be "
                             "read; pass start and end years")
        s, e = years
        how = "clock"
    else:
        s, e = int(start), int(end)
        how = "request"
    if s > e:
        raise ValueError(f"start year {s} is after end year {e}")
    return s, e, how


def set_weather_web(model: Any, lat: float, lon: float,
                    start: Optional[int] = None, end: Optional[int] = None,
                    source: str = "nasa", out_dir: Optional[str] = None) -> dict[str, Any]:
    """Download daily weather for a point (NASA POWER by default) and attach it.

    Years: pass both ``start`` and ``end``, or neither. With neither, the model's Clock
    years are fetched and the Clock is left alone. With both, every Clock is set to
    1 Jan ``start`` to 31 Dec ``end``.

    The .met file goes to a new, uniquely named file under ``out_dir`` (the session's
    scratch dir), so two sites or two sessions never share a file, and apsimNGpy's
    download cache (keyed on the file name) cannot hand back another site's weather.
    Its ``tav`` and ``amp`` header values are then recomputed from the data.

    Returns what happened: ``{path, start, end, years_from, clock_aligned,
    clock_error, tav, amp}``. ``clock_aligned`` is None when the Clock was not touched.
    """
    import os
    import uuid

    from . import metfile

    s, e, how = _resolve_years(model, start, end)
    folder = os.path.join(out_dir or workdir(), "weather")
    os.makedirs(folder, exist_ok=True)
    name = f"{source}_{float(lat):.4f}_{float(lon):.4f}_{s}-{e}_{uuid.uuid4().hex[:8]}.met"
    path = os.path.abspath(os.path.join(folder, name))
    model.get_weather_from_web(lonlat=(float(lon), float(lat)), start=s, end=e,
                               source=source, filename=path)
    tav = amp = None
    if os.path.isfile(path):
        tav, amp = metfile.fix_tav_amp_file(path)
    aligned: Optional[bool] = None
    why: Optional[str] = None
    if how == "request":
        aligned, why = _align_clock_years(model, s, e)
    return {"path": path, "start": s, "end": e, "years_from": how,
            "clock_aligned": aligned, "clock_error": why, "tav": tav, "amp": amp}


def set_weather_met(model: Any, met_path: str) -> None:
    """Attach a user-supplied .met weather file."""
    model.replace_met_file(weather_file=met_path)


# --- Soil from ISRIC SoilGrids ----------------------------------------------
#
# apsimNGpy 1.5.6 has two bugs on this path (both first reported in the
# Mage4564/apsim-mcp fork):
#
# * apsimNGpy/soils/soilgrid.py base_soil_grid_data() ignores the lat/lon it is
#   given and queries its module default (lat 42.0, lon -92.5, central Iowa).
#   Every SoilGrids soil was Iowa's, wherever you asked for.
# * soil_crop_params() builds one KL/LL/XF column per default crop (three crops), so
#   each SoilCrop array came out three times the layer count.
#
# While get_soil_from_web runs, we swap the profile builder that apsimNGpy's
# SoilManager calls (apsimNGpy.core.soiler.get_soil_profile_soil_grid) for one that
# calls the low-level fetch (soilgrid.get_soil_grid_by_lonlat) with the real lat/lon,
# reuses apsimNGpy's own transform/aggregate steps, and keeps one KL/LL/XF column.
# The swap is undone afterwards and held under a lock. We also record every fetch
# and refuse to report success unless SoilGrids was queried at the requested point.

# SoilGrids publishes depth bands down to 100 cm (0-5, 5-15, 15-30, 30-60, 60-100).
# apsimNGpy interpolates between band bottoms (5..100 cm) at each layer's mid-point
# and extrapolates outside that range. These layers keep every mid-point inside it
# (5, 15, 30, 50, 70, 90 cm), so nothing is extrapolated and the profile stops at
# the 1 m the data covers.
SOILGRIDS_LAYERS_MM: tuple[int, ...] = (100, 100, 200, 200, 200, 200)
SOILGRIDS_MAX_DEPTH_MM = 1000
_SOILGRIDS_COORD_TOL = 0.01  # degrees; the response echoes the queried point

_SOILGRIDS_LOCK = threading.Lock()

_AGGREGATE_KW = ("top_finert", "top_fom", "top_fbiom", "fom_cnr", "soil_cnr", "swcon",
                 "top_urea", "top_nh3", "top_nh4")


def _soilgrids_wide(data: Any) -> Any:
    """Turn soilgrid.get_soil_grid_by_lonlat's per-property layer lists into one row per
    depth band (sorted top to bottom), as apsimNGpy's base_soil_grid_data does. Raises
    if any value is missing: SoilGrids has no data over water, cities or rock."""
    import pandas as pd

    rows = [r for layer in data for r in layer]
    missing = sorted({r["name"] for r in rows if r.get("value") is None})
    if not rows or missing:
        raise ValueError("SoilGrids has no data at this point (missing "
                         f"{', '.join(missing) or 'all properties'}); it may be water, "
                         "urban or outside SoilGrids coverage")
    wide = pd.DataFrame(rows).pivot(index="depth", columns="name", values="value")
    order = sorted(wide.index, key=lambda d: int(str(d).split("-")[1].replace("cm", "")))
    return wide.loc[order].reset_index()


def _check_soilgrids_point(meta: Any, lat: float, lon: float) -> None:
    """Raise if the SoilGrids response says it is for a different point."""
    try:
        rlon, rlat = (float(v) for v in meta["geometry"]["coordinates"][:2])
    except Exception:
        return  # no coordinates in the response; the request itself is checked
    if abs(rlat - lat) > _SOILGRIDS_COORD_TOL or abs(rlon - lon) > _SOILGRIDS_COORD_TOL:
        raise RuntimeError(f"SoilGrids answered for ({rlat}, {rlon}), not the requested "
                           f"({lat}, {lon})")


def _one_column_each(frame: Any) -> Any:
    """Drop repeated column names (apsimNGpy's soil_crop frame has KL/LL/XF once per
    default crop) so each SoilCrop property gets one value per layer."""
    return frame.loc[:, ~frame.columns.duplicated()]


def _make_soilgrids_profile(soilgrid: Any, fetched: list[tuple[float, float]]) -> Any:
    """A drop-in for apsimNGpy's get_soil_profile_soil_grid that honours ``lonlat``."""

    def get_soil_profile_soil_grid(lonlat, thickness_values_mm, **kw):
        import datetime as dt

        lon, lat = float(lonlat[0]), float(lonlat[1])
        query = dict(soilgrid.params)
        query["lat"], query["lon"] = lat, lon
        data, meta = soilgrid.get_soil_grid_by_lonlat(**query)
        fetched.append((query["lat"], query["lon"]))
        _check_soilgrids_point(meta, lat, lon)
        transformed = soilgrid.transform_soil_grid_data(_soilgrids_wide(data))
        today = dt.date.today().isoformat()
        metadata = {
            "Latitude": lat, "Longitude": lon,
            "DataSource": f"ISRIC SoilGrids 2.0 at ({lat}, {lon}), 0-100 cm, "
                          f"downloaded {today} by apsim-mcp via apsimNGpy",
        }
        profile = soilgrid.aggregate_data(
            transformed, thickness_mm=list(thickness_values_mm), metadata=metadata,
            **{k: v for k, v in kw.items() if k in _AGGREGATE_KW})
        if profile.get("soil_crop") is not None:
            profile["soil_crop"] = _one_column_each(profile["soil_crop"])
        return profile

    return get_soil_profile_soil_grid


def set_soil_web(model: Any, lat: float, lon: float, source: str = "isric") -> dict[str, Any]:
    """Download a soil profile for a point from ISRIC SoilGrids and attach it.

    Works around two apsimNGpy 1.5.6 bugs (see the comment above): the fixed Iowa
    query point and the 3x-long SoilCrop arrays. The profile is six layers to 1 m
    (``SOILGRIDS_LAYERS_MM``), the depth SoilGrids covers. Raises unless SoilGrids was
    queried at the requested point. Returns ``{source, lat, lon, depth_mm, layers_mm}``.
    """
    if source != "isric":
        raise ValueError("only source='isric' (SoilGrids) is supported")
    from apsimNGpy.core import soiler
    from apsimNGpy.soils import soilgrid

    needed = (getattr(soiler, "get_soil_profile_soil_grid", None),
              getattr(soilgrid, "get_soil_grid_by_lonlat", None),
              getattr(soilgrid, "transform_soil_grid_data", None),
              getattr(soilgrid, "aggregate_data", None))
    if not all(callable(f) for f in needed) or not isinstance(getattr(soilgrid, "params", None), dict):
        raise RuntimeError("this apsimNGpy version's SoilGrids code is not the one apsim-mcp "
                           "knows how to correct, so the soil could not be confirmed as local")
    lat, lon = float(lat), float(lon)
    fetched: list[tuple[float, float]] = []
    with _SOILGRIDS_LOCK:
        original = soiler.get_soil_profile_soil_grid
        soiler.get_soil_profile_soil_grid = _make_soilgrids_profile(soilgrid, fetched)
        try:
            model.get_soil_from_web(lonlat=(lon, lat), source="isric",
                                    thickness_sequence=list(SOILGRIDS_LAYERS_MM),
                                    max_depth=SOILGRIDS_MAX_DEPTH_MM)
        finally:
            soiler.get_soil_profile_soil_grid = original
    if not fetched:
        raise RuntimeError("SoilGrids was not queried, so the soil could not be confirmed "
                           f"as the one at ({lat}, {lon})")
    wrong = [p for p in fetched if (p[0], p[1]) != (lat, lon)]
    if wrong:
        raise RuntimeError(f"SoilGrids was queried at {wrong[0]}, not ({lat}, {lon})")
    return {"source": "ISRIC SoilGrids 2.0", "lat": lat, "lon": lon,
            "depth_mm": SOILGRIDS_MAX_DEPTH_MM, "layers_mm": list(SOILGRIDS_LAYERS_MM)}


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


def _reduce(vals: list[float], agg: str) -> Optional[float]:
    """Reduce a point's per-row values to one metric, unrounded. None if empty."""
    import statistics

    if not vals:
        return None
    fn = {"mean": statistics.fmean, "median": statistics.median, "min": min,
          "max": max, "sum": sum, "last": lambda v: v[-1]}.get(agg)
    return float(fn(vals)) if fn else None


def run_points(
    source: str, points: list[dict[str, Any]], variable: str, agg: str = "mean",
    source_type: str = "example", start: Optional[int] = None, end: Optional[int] = None,
    with_soil: bool = True, report_name: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Run a base model at many georeferenced points, one reduced metric per point, for a
    mappable table. The base is reloaded fresh per point (a bad point can't poison its
    neighbours). Each point gets NASA POWER weather for ``start``-``end`` (both or
    neither; neither means the base model's Clock years) and, with ``with_soil``, a
    SoilGrids soil for that point. Then it runs and its ``variable`` column is reduced by
    ``agg``. A failed point (including a malformed one) becomes a row with ok=False and a
    reason; it never stops the batch. Per-point scratch is deleted so a big grid can't fill
    the disk. Returns ``[{label, lat, lon, <variable>, ok, error, n_rows, weather_years,
    soil_ok, soil_error}]``."""
    import os
    import shutil

    if (start is None) != (end is None):
        raise ValueError("give both start and end years, or neither")
    ensure_engine()  # disk preflight + net timeout once, up front (idempotent per point)
    out: list[dict[str, Any]] = []
    for i, pt in enumerate(points):
        row: dict[str, Any] = {"label": f"point_{i + 1}", "lat": None, "lon": None,
                               variable: None, "ok": False, "error": None, "n_rows": 0,
                               "weather_years": None, "soil_ok": None, "soil_error": None}
        scratch = None
        try:
            if not isinstance(pt, dict):
                raise TypeError("each point must be an object like "
                                f'{{"label": "A", "lat": -27.18, "lon": 151.26}}, got {pt!r}'[:200])
            row["label"] = str(pt.get("label") or row["label"])
            lat, lon = pt.get("lat"), pt.get("lon")
            row["lat"], row["lon"] = lat, lon
            latf, lonf = float(lat), float(lon)
            if not (-90 <= latf <= 90 and -180 <= lonf <= 180):
                raise ValueError(f"lat/lon out of range: {lat}, {lon}")
            model, scratch = load_model(source, source_type)
            wx = set_weather_web(model, latf, lonf, start=start, end=end, out_dir=scratch)
            row["weather_years"] = f"{wx['start']}-{wx['end']}"
            if wx.get("clock_aligned") is False:
                raise RuntimeError(f"weather attached but the Clock was not aligned: "
                                   f"{wx.get('clock_error')}")
            if with_soil:
                try:
                    set_soil_web(model, latf, lonf)
                    row["soil_ok"] = True
                except Exception as e:
                    row["soil_ok"] = False  # run on the base soil, and say so
                    row["soil_error"] = f"{type(e).__name__}: {e}"[:200]
            to = os.environ.get("APSIM_MCP_RUN_TIMEOUT")
            model.run(verbose=False, timeout=int(to) if to else None)
            tables = result_tables(model)
            frame = results_frame(model, report_name or (tables[0] if tables else None))
            if frame is None or not hasattr(frame, "columns"):
                raise ValueError("the run produced no results for this point")
            cols = list(frame.columns)
            if variable not in cols:
                raise KeyError(f"variable '{variable}' not in results columns {cols[:12]}")
            vals = [float(v) for v in frame[variable].tolist()
                    if v is not None and float(v) == float(v)]
            row["n_rows"] = len(vals)
            row[variable] = _reduce(vals, agg)
            row["ok"] = row[variable] is not None
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"[:300]
        finally:
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
        out.append(row)
    return out
