"""APSIM engine boundary: the general primitive operations over a loaded model.

apsimNGpy (and pandas) import LAZILY inside the functions, so importing this module
costs nothing and the pure test suite runs without the engine installed. The tool layer
(primitives.py) monkeypatches these entry points by name, so the engine is never touched
in the pure suite.
"""

from __future__ import annotations

import functools
import os
import re
import threading
import uuid
from collections.abc import Callable
from typing import Any, Optional, TypeVar

_F = TypeVar("_F", bound=Callable[..., Any])

# One APSIM call at a time, process-wide. fastmcp 4 runs sync tools in worker threads, so two
# tool calls (for two sessions) can reach the engine at once. apsimNGpy is not documented as
# thread safe: it shares the process cwd, its config file and the .NET runtime, and a run
# shells out to Models with files on disk. Every function below that loads, edits, attaches
# data to, saves or runs a model holds this lock. Read-only inspection of a loaded model does
# not. It is re-entrant so a locked helper can call another (run_points calls load_model).
# The per-session lock in session.py is separate: it stops two tools using one session at once.
ENGINE_LOCK = threading.RLock()


def _engine_locked(fn: _F) -> _F:
    """Run ``fn`` while holding ENGINE_LOCK."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with ENGINE_LOCK:
            return fn(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


# A progress callback: (done, total, message). The server passes one that sends an MCP
# progress notification; plain Python callers can pass None.
ProgressFn = Callable[[int, int, str], None]


def report_progress(on_progress: Optional[ProgressFn], done: int, total: int, message: str) -> None:
    """Call ``on_progress`` if given. Progress is best effort, so errors are ignored."""
    if on_progress is None:
        return
    try:
        on_progress(done, total, message)
    except Exception:
        pass


def _startup_cwd() -> str:
    try:
        return os.getcwd()
    except OSError:  # the launch folder was deleted under us
        return os.path.expanduser("~")


# The folder the server was started from. ensure_engine() later changes the process cwd
# to the workdir, so relative user paths are resolved against this, never os.getcwd().
LAUNCH_CWD = _startup_cwd()


def workdir() -> str:
    """Directory for .apsimx runs AND apsimNGpy's .scratch. MUST NOT be cloud-synced
    (OneDrive/Dropbox corrupts the SQLite results DB mid-run). Override via
    APSIM_MCP_WORKDIR; otherwise a temp subdir."""
    import re
    import tempfile

    raw = os.environ.get("APSIM_MCP_WORKDIR")
    if raw:
        raw = os.path.expanduser(raw)
        if os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]", raw):
            raise RuntimeError(
                f"APSIM_MCP_WORKDIR={raw} is a Windows path, but this is not Windows. "
                "Set it to a local folder on this machine, or remove it to use a temp folder.")
        # A relative value is read from the launch folder; never from os.getcwd(),
        # which is the workdir itself once the engine has started.
        wd = os.path.normpath(os.path.join(LAUNCH_CWD, raw))
    else:
        wd = os.path.join(tempfile.gettempdir(), "apsim_mcp_runs")
    try:
        os.makedirs(wd, exist_ok=True)
    except OSError as e:
        raise RuntimeError(
            f"cannot create the work folder {wd} ({type(e).__name__}: {e}). Set "
            "APSIM_MCP_WORKDIR to a local folder you can write to, or remove it to use a "
            "temp folder.") from e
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
    import shutil
    import tempfile

    candidates = [tempfile.gettempdir()]
    try:
        candidates.insert(0, workdir())
    except Exception:
        pass  # a bad workdir is reported by check_engine_ready / doctor, not here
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
    try:
        wd = workdir()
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


_NOT_FOUND = (
    "APSIM Next Gen is not installed or could not be found on this device. Install "
    "it from https://registration.apsim.info (free for non-commercial use). A standard install "
    "is found automatically on Windows, macOS and Linux. For any other, set APSIM_BIN_PATH to "
    "its bin folder."
)
# Environment variables apsimNGpy reads for the APSIM bin folder when it is first imported.
_APSIMNGPY_ENV = ("APSIM_BIN_PATH", "APSIM_PATH", "APSIM", "Models")


def _is_windows() -> bool:
    import platform

    return platform.system() == "Windows"


def _apsimngpy_config_bin() -> Optional[str]:
    """The APSIM_LOCATION in apsimNGpy's own config file, read without importing apsimNGpy.
    None if it is not set or not a folder."""
    import configparser
    cfg = os.path.join(os.path.expanduser("~"), ".APSIMNGpy_meta_data", "apsimNGpy_config.ini")
    parser = configparser.ConfigParser()
    try:
        parser.read(cfg)
        loc = parser.get("Paths", "APSIM_LOCATION", fallback="")
    except Exception:
        return None
    return loc if loc and os.path.isdir(loc) else None


def _prepare_apsimngpy_import() -> Optional[str]:
    """Run before anything imports apsimNGpy. Its first import looks for APSIM: in its
    config file, then the environment, and on Windows it then walks every drive, which
    takes minutes when APSIM is not installed. If we found the bin folder, hand it over in
    APSIM_PATH (only apsimNGpy reads it). If nothing would be found on Windows, return the
    not-found reason so the caller skips the import. None when importing is safe."""
    import sys

    if "apsimNGpy.config" in sys.modules:
        return None  # already imported: its lookup has run
    if any(os.path.isdir(os.environ.get(k) or "") for k in _APSIMNGPY_ENV):
        return None
    found = find_apsim_bin()
    if found and os.path.isdir(found):
        os.environ["APSIM_PATH"] = found
        return None
    if _is_windows() and _apsimngpy_config_bin() is None:
        return _NOT_FOUND
    return None


def _apsimngpy_installed() -> bool:
    """True if apsimNGpy can be imported, without importing it (its import searches for
    APSIM)."""
    import importlib.util
    import sys

    if "apsimNGpy" in sys.modules:
        return True
    try:
        return importlib.util.find_spec("apsimNGpy") is not None
    except (ImportError, ValueError):
        return False


# How to repair a broken install, whichever app starts the server.
REINSTALL = ("Reinstall apsim-mcp: add `--refresh` after `uvx` in the command you start it with, "
             "run that once, then restart your app.")


def check_engine_ready(load_clr: bool = False) -> Optional[str]:
    """None if a real run can proceed on THIS device; otherwise a clear, cross-platform
    reason plus the fix. Two things are needed: the apsimNGpy Python binding (the ``engine``
    extra) and the APSIM Next Gen binaries. Called from ``ensure_engine`` so a run
    fail-closes with an actionable message instead of a raw ImportError/FileNotFoundError.
    Refuses up front when disk is critically low, since that HANGS the CLR import rather than
    raising (no try/except can unstick a wedged native import).

    ``import apsimNGpy`` alone does not start .NET. With ``load_clr=True`` this also points
    apsimNGpy at the bin folder and imports ``apsimNGpy.core.apsim``, which does start it,
    so a missing or broken .NET runtime shows up here (doctor uses this)."""
    try:
        workdir()
    except Exception as e:  # e.g. APSIM_MCP_WORKDIR on a drive this machine lacks
        return str(e)
    # 0. Disk preflight FIRST — before the CLR-loading apsimNGpy import that a full disk
    #    hangs. low_disk_volumes uses only stdlib shutil, so this step can never hang.
    min_free = min_free_gb()
    low = low_disk_volumes(min_free)
    if low:
        path, free = min(low, key=lambda pf: pf[1])
        return (
            f"only {free:.2f} GB free on {path}. APSIM needs at least {min_free:g} GB, because its "
            ".NET runtime hangs on a full disk and gives no error. Free some space, or point "
            "APSIM_MCP_WORKDIR, TEMP and DOTNET_BUNDLE_EXTRACT_BASE_DIR at a drive with more room. "
            "If they are already on another drive, lower the limit with APSIM_MCP_MIN_FREE_GB."
        )
    if not _apsimngpy_installed():
        return (
            "the APSIM engine binding (apsimNGpy) is not installed. It installs with apsim-mcp. "
            + REINSTALL
        )
    env_bin = os.environ.get("APSIM_BIN_PATH")
    if env_bin and not os.path.isdir(env_bin):
        return (
            f"APSIM_BIN_PATH is set to '{env_bin}', which is not a folder on this device. "
            "Point it at the APSIM bin folder (the one that holds Models.dll), or unset it "
            "to auto-detect a standard install."
        )
    skip = _prepare_apsimngpy_import()
    if skip:
        return skip
    try:
        import apsimNGpy  # noqa: F401
    except ModuleNotFoundError as e:
        if (e.name or "").split(".")[0] == "apsimNGpy":
            return (
                "the APSIM engine binding (apsimNGpy) is not installed. It installs with "
                "apsim-mcp. " + REINSTALL
            )
        return _import_failed(e)
    except Exception as e:
        return _import_failed(e)

    if find_apsim_bin() is None and _apsimngpy_bin() is None:
        return _NOT_FOUND
    if load_clr:
        # apsimNGpy fixes its scratch folder to the current directory when it loads, so
        # load from the workdir (as ensure_engine does), then step back.
        cwd = os.getcwd()
        try:
            os.chdir(workdir())
            return _point_apsimngpy_at_bin() or _load_clr()
        finally:
            os.chdir(cwd)
    return None


def _import_failed(e: BaseException) -> str:
    """Reason text when apsimNGpy is installed but its import raised."""
    from .errors import format_error

    return (
        f"apsimNGpy is installed but failed to import: {format_error(e, limit=600)}. "
        + REINSTALL
    )


def _apsimngpy_bin() -> Optional[str]:
    """The bin folder apsimNGpy's own config knows about, if it exists. Lets a user who
    configured apsimNGpy directly (set_apsim_bin_path) run without APSIM_BIN_PATH."""
    if _prepare_apsimngpy_import():
        return None
    try:
        from apsimNGpy.config import get_apsim_bin_path

        p = get_apsim_bin_path()
    except Exception:
        return None
    return str(p) if p and os.path.isdir(str(p)) else None


def _point_apsimngpy_at_bin() -> Optional[str]:
    """Tell apsimNGpy which bin folder to use (ours wins when we found one; otherwise
    apsimNGpy keeps its own setting). None on success, else a reason."""
    bin_path = find_apsim_bin()
    if not bin_path:
        return None
    try:
        from apsimNGpy.config import set_apsim_bin_path

        set_apsim_bin_path(bin_path)
    except Exception as e:
        from .errors import format_error

        return (
            f"apsimNGpy rejected the APSIM bin folder '{bin_path}': {format_error(e, limit=600)}. "
            "It must hold Models.dll and the Models executable; fix APSIM_BIN_PATH or "
            "reinstall APSIM."
        )
    return None


def _load_clr() -> Optional[str]:
    """Import the part of apsimNGpy that starts .NET and loads APSIM's Models.dll. None on
    success (later calls are free: Python caches the module), else a reason."""
    try:
        import apsimNGpy.core.apsim  # noqa: F401
    except Exception as e:
        from .errors import format_error

        return (
            f"APSIM's .NET runtime could not start: {format_error(e, limit=800)}. Check that "
            "the .NET runtime APSIM needs is installed (on Linux and macOS it is a separate "
            "install) and that the bin folder is a complete APSIM Next Gen install."
        )
    return None


def _bound_requests() -> None:
    """Give every ``requests`` call without a timeout the socket default. apsimNGpy calls
    ``requests.get(url)`` for POWER and SoilGrids, and requests ignores the socket default,
    so a stalled server would block the call, and the engine lock, for good."""
    import functools
    import socket

    try:
        from requests.sessions import Session
    except ImportError:
        return
    original = Session.request
    if getattr(original, "_apsim_mcp_bounded", False):
        return

    @functools.wraps(original)
    def request(self: Any, method: Any, url: Any, *args: Any, **kwargs: Any) -> Any:
        # timeout is the 7th optional argument of Session.request
        if len(args) < 7 and kwargs.get("timeout") is None:
            kwargs["timeout"] = socket.getdefaulttimeout()
        return original(self, method, url, *args, **kwargs)

    request._apsim_mcp_bounded = True  # type: ignore[attr-defined]
    Session.request = request  # type: ignore[method-assign]


def ensure_engine() -> None:
    """Configure the engine and start it. Fail-closed early with an actionable message if
    the engine isn't set up OR disk is critically low (``check_engine_ready``); pin
    .NET/temp scratch off a possibly-full system drive (``_pin_scratch_dirs``); chdir to the
    workdir so apsimNGpy's SCRATCH (`<cwd>/.scratch`, resolved at import) lands there and
    not in the repo/cloud; point apsimNGpy at the APSIM bin (auto-detected if not set);
    start .NET; and bound network reads so a stalled climate/soil fetch can't freeze a call
    forever."""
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
    socket.setdefaulttimeout(net_timeout())
    _bound_requests()

    os.chdir(workdir())
    reason = _point_apsimngpy_at_bin() or _load_clr()
    if reason:
        raise RuntimeError(reason)


_DEFAULT_RUN_TIMEOUT = 1800.0


def net_timeout() -> float:
    """Seconds to wait on a stalled download, from APSIM_MCP_NET_TIMEOUT. Anything that isn't a
    positive number means the default of 45."""
    import math
    try:
        seconds = float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "45"))
    except ValueError:
        return 45.0
    return seconds if seconds > 0 and math.isfinite(seconds) else 45.0


def run_timeout() -> Optional[float]:
    """Seconds one APSIM run may take before it is stopped: a single run, a factorial, or
    one run_points site. Set APSIM_MCP_RUN_TIMEOUT to change it ("600" and "600.0" both
    work); 0 or a negative number turns the limit off. Unset or unreadable values give the
    default of 1800 s (30 minutes)."""
    import math
    raw = (os.environ.get("APSIM_MCP_RUN_TIMEOUT") or "").strip()
    if not raw:
        return _DEFAULT_RUN_TIMEOUT
    try:
        val = float(raw)
    except ValueError:
        return _DEFAULT_RUN_TIMEOUT
    if math.isnan(val):
        return _DEFAULT_RUN_TIMEOUT
    if val <= 0 or math.isinf(val):
        return None
    return val


_VERSION_CACHE: dict[str, str] = {}


def engine_version() -> Optional[str]:
    """The APSIM release number, e.g. '2026.7.8065.0', or None if it can't be read.

    apsimNGpy gets it by running ``Models --version`` (a new .NET process), so the answer
    is cached per bin folder for the life of the server. Failures are not cached."""
    bin_path = find_apsim_bin() or ""
    if bin_path in _VERSION_CACHE:
        return _VERSION_CACHE[bin_path]
    if _prepare_apsimngpy_import():
        return None
    try:
        from apsimNGpy.config import apsim_version

        raw = apsim_version(bin_path=bin_path) if bin_path else apsim_version()
    except Exception:
        return None
    ver = str(raw or "").strip()
    if ver.upper().startswith("APSIM"):
        ver = ver[len("APSIM"):].strip()
    if not ver:
        return None
    _VERSION_CACHE[bin_path] = ver
    return ver


def _delete_run_files(path: str) -> None:
    """Delete a run's .apsimx file and its results database. Best effort: Windows keeps a file
    that is still open, and closing the session deletes the whole folder anyway."""
    stem = os.path.splitext(path)[0]
    for name in (path, *(stem + end for end in (".db", ".db-wal", ".db-shm", ".db-journal"))):
        try:
            os.remove(name)
        except OSError:
            pass


@_engine_locked
def run_model(model: Any) -> Any:
    """Run the model and return the results DataFrame (apsimNGpy: run() then the
    .results property, per-year harvest rows). Stopped after ``run_timeout()`` seconds.

    Every run gets its own file, and so its own results database. This process still has the
    last run's database open. When APSIM wrote to it again, reads could return the old rows
    with no error, or fail with "database disk image is malformed"."""
    path, store = getattr(model, "path", None), getattr(model, "_DataStore", None)
    if not path:
        model.run(verbose=False, timeout=run_timeout())
        return model.results
    last = str(path)
    # run() saves the model to ``path`` first, and APSIM names the database after it.
    model.path = os.path.join(os.path.dirname(last), f"model_{uuid.uuid4().hex[:8]}.apsimx")
    try:
        model.run(verbose=False, timeout=run_timeout())
        return model.results
    finally:
        try:
            store.Dispose()
        except Exception:
            pass
        _delete_run_files(last)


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
    root = os.path.join(workdir(), "sessions")
    os.makedirs(root, exist_ok=True)
    return root


def examples_beside_bin(bin_path: Optional[str]) -> Optional[str]:
    """The Examples folder next to an APSIM bin folder, or None. Every official layout
    puts it there: <install>/bin + <install>/Examples on Windows and the Linux .deb,
    Contents/Resources/{bin,Examples} on macOS. apsimNGpy looks in the same place when
    it opens an example by name. The Docker image ships no Examples; mount them at
    /opt/Examples (beside /opt/apsim)."""
    if not bin_path:
        return None
    cand = os.path.join(os.path.dirname(bin_path.rstrip("/\\")), "Examples")
    return cand if os.path.isdir(cand) else None


def examples_dir() -> Optional[str]:
    """Directory holding the bundled APSIM example .apsimx files, or None. Checks beside
    the bin folder first, which needs no engine import; falls back to apsimNGpy's own
    setting (which loads .NET)."""
    found = examples_beside_bin(find_apsim_bin())
    if found:
        return found
    if _prepare_apsimngpy_import():
        return None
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
    d = examples_dir()
    if not d:
        return []
    out: list[dict[str, str]] = []
    for p in sorted(glob.glob(os.path.join(d, "**", "*.apsimx"), recursive=True)):
        out.append({"name": os.path.splitext(os.path.basename(p))[0], "path": p})
    return out


def absolutise_file_name(name: Any, base_dir: str) -> Any:
    """Join a relative weather file name to ``base_dir``. Absolute paths (POSIX or
    Windows style), APSIM's ``%root%`` macro, empty values and non-strings come back
    unchanged. APSIM reads a relative name from the folder of the .apsimx, so once a
    model is copied to scratch it has to be absolute."""
    import re

    if not isinstance(name, str) or not name.strip():
        return name
    s = name.strip()
    if s.startswith(("%", "/", "\\")) or os.path.isabs(s) or re.match(r"^[A-Za-z]:[\\/]", s):
        return name
    return os.path.normpath(os.path.join(base_dir, s))


# Weather properties that hold a file name.
_WEATHER_FILE_PROPS = ("FileName", "ConstantsFile")


def _absolutise_levels(spec: Any, base_dir: str) -> Any:
    """A factor's '[Weather].FileName = a.met, b.met' with each file name made absolute.
    Any other value comes back unchanged."""
    target, _, levels = spec.partition("=") if isinstance(spec, str) else ("", "", "")
    if target.strip().split(".")[-1] not in _WEATHER_FILE_PROPS:
        return spec
    return f"{target}= " + ", ".join(
        absolutise_file_name(x.strip(), base_dir) for x in levels.split(","))


def _absolutise_weather_files(node: Any, base_dir: str) -> int:
    """Walk an .apsimx JSON tree in place and absolutise the file names on every
    Models.Climate.Weather node, in every factor that lists weather files, and on every node
    that reads observed data (ExcelInput, Input). Returns how many values changed."""
    changed = 0
    if isinstance(node, dict):
        if str(node.get("$type", "")).split(",")[0].strip() == "Models.Climate.Weather":
            for prop in _WEATHER_FILE_PROPS:
                old = node.get(prop)
                new = absolutise_file_name(old, base_dir)
                if new != old:
                    node[prop] = new
                    changed += 1
        observed = node.get("FileNames")
        if isinstance(observed, list):
            node["FileNames"] = [absolutise_file_name(x, base_dir) for x in observed]
            changed += node["FileNames"] != observed
        for prop in ("Specification", "Specifications"):  # Factor has one, CompositeFactor a list
            old = node.get(prop)
            new = ([_absolutise_levels(x, base_dir) for x in old] if isinstance(old, list)
                   else _absolutise_levels(old, base_dir))
            if new != old:
                node[prop] = new
                changed += 1
        for child in node.get("Children") or []:
            changed += _absolutise_weather_files(child, base_dir)
    return changed


def _prepare_source_file(source: str, scratch: str) -> str:
    """apsimNGpy copies only the .apsimx into scratch, so a weather file named relative
    to the original model would no longer be found. If the model has such names, write
    a copy into ``scratch`` with them made absolute and return its path; else return
    ``source``. A file that is not JSON is passed through for apsimNGpy to handle."""
    import json
    try:
        with open(source, encoding="utf-8-sig") as fh:
            tree = json.load(fh)
    except (OSError, ValueError):
        return source
    if not _absolutise_weather_files(tree, os.path.dirname(os.path.abspath(source))):
        return source
    patched = os.path.join(scratch, "source.apsimx")
    with open(patched, "w", encoding="utf-8") as fh:
        json.dump(tree, fh, indent=2)
    return patched


@_engine_locked
def load_model(source: str, source_type: str = "example") -> tuple[Any, str]:
    """Load a model into a fresh isolated scratch dir. ``source_type`` is 'example' (a
    bundled short name like 'Maize') or 'path' (a .apsimx on disk). Returns
    ``(model, scratch_dir)``; the caller registers the session and owns cleanup.
    ``ensure_engine`` runs first, so a missing engine fails-closed with an actionable
    message rather than a raw ImportError."""

    from .session import remove_dir

    ensure_engine()
    from apsimNGpy.core.apsim import ApsimModel

    scratch = os.path.join(_sessions_root(), uuid.uuid4().hex[:12])
    os.makedirs(scratch, exist_ok=True)
    try:
        out_path = os.path.join(scratch, "model.apsimx")
        if source_type == "path":
            source = _prepare_source_file(source, scratch)
        model = ApsimModel(source, out_path=out_path)  # accepts a short name OR a full path
    except Exception:
        remove_dir(scratch)  # no session owns it yet, so nobody else would clean it
        raise
    return model, scratch


def model_paths(model: Any) -> list[str]:
    """Every node's APSIM path (the LLM's map of the tree). [] on failure."""
    try:
        return [str(p) for p in model.get_model_paths()]
    except Exception:
        return []


_TYPE_NAME_RE = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")


def list_of_type(model: Any, model_type: str, fullpath: bool = False) -> list[str]:
    """Names (or full paths) of every node of an APSIM type, e.g. 'Models.PMF.Plant',
    'Models.Manager', 'Models.Report', 'Models.Core.Simulation'. [] on failure.

    Raises ValueError unless ``model_type`` is a plain dotted class name: apsimNGpy passes
    a string it does not know to ``eval``, so anything else could run code."""
    if not _TYPE_NAME_RE.fullmatch(str(model_type)):
        raise ValueError("node_type must be an APSIM class name such as 'Models.Manager'")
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
    """A node's parameters addressed by APSIM path. Raises on engine errors (a bad path,
    a node type apsimNGpy cannot read) so the caller can show the real reason."""
    res = model.inspect_model_parameters_by_path(path)
    if res is None:
        return {}
    return dict(res) if isinstance(res, dict) else {"value": res}


def _report_nodes(model: Any, report: str) -> list[Any]:
    """In a file with several simulations, the live reports that ``report`` (a path or a name)
    means. apsimNGpy finds reports by name only: it changes the report of that name in every
    simulation, and fails if one has none. [] means leave it to apsimNGpy: the file has one
    simulation, or the report is in a Replacements folder, which apsimNGpy edits itself."""
    sims = list_of_type(model, "Models.Core.Simulation", fullpath=True)
    if len(sims) < 2:
        return []
    name = report.rsplit(".", 1)[-1]
    paths = [p for p in list_of_type(model, "Models.Report", fullpath=True)
             if p.rsplit(".", 1)[-1] == name]
    if not all(any(p.startswith(s + ".") for s in sims) for p in paths):
        return []
    return [node_at(model, p) for p in paths if report in (p, name)]


def _set_reports(nodes: list[Any], variables: Any, events: Any, replace: bool = False) -> None:
    """Add lines to each report (or reset its list), and set its events if any are given."""
    variables = [variables] if isinstance(variables, str) else list(variables)
    events = events.splitlines() if isinstance(events, str) else list(events or [])
    for node in nodes:
        now = [] if replace else list(node.VariableNames or [])
        node.set_VariableNames(list(dict.fromkeys(now + variables)))
        if events:
            node.set_EventNames(events)


@_engine_locked
def edit_by_path(model: Any, path: str, changes: dict[str, Any], replace: bool = False) -> None:
    """Set arbitrary node properties addressed by APSIM path (wraps edit_model_by_path).
    ``replace=True`` clears the node's existing value first (clear_old) — needed to RESET an
    array property such as a report's VariableNames, which otherwise APPENDS. Raises on an
    unsupported node type / bad property so the tool can fail-closed."""
    variables = changes.get("variable_spec") or changes.get("VariableNames")
    nodes = _report_nodes(model, path) if variables else []
    if nodes:
        _set_reports(nodes, variables, changes.get("set_event_names"), replace)
        return
    model.edit_model_by_path(path=path, clear_old=replace, **changes)


@_engine_locked
def add_report_vars(
    model: Any, variables: list[str], report_name: str = "Report",
    events: Optional[list[str]] = None,
) -> None:
    """Add report variables (any APSIM reporting expression, e.g.
    '[Soil].SoilWater.Drainage as drainage') to a report node so arbitrary outputs are
    produced. Raises on failure.

    ``events`` keep their order. apsimNGpy passes a list of events through ``set()``, which
    scrambles it, but splits a single string on new lines after that, so the events go in
    as one newline-joined string."""
    kw: dict[str, Any] = {"variable_spec": list(variables), "report_name": report_name}
    if events:
        if isinstance(events, str):
            events = [events]
        ordered = list(dict.fromkeys(str(e).strip() for e in events if str(e).strip()))
        if ordered:
            kw["set_event_names"] = "\n".join(ordered)
    nodes = _report_nodes(model, report_name)
    if nodes:
        _set_reports(nodes, variables, kw.get("set_event_names"))
        return
    model.add_report_variable(**kw)


def result_tables(model: Any) -> list[str]:
    """Names of the result tables the last run produced. Falls back to ['Report']."""
    try:
        tl = list(model.tables_list)
        return [str(t) for t in tl] if tl else ["Report"]
    except Exception:
        return ["Report"]


class UnknownTableError(LookupError):
    """A result table name that the model does not have. ``tables`` lists the real ones."""

    def __init__(self, name: str, tables: list[str]):
        self.name = name
        self.tables = list(tables)
        super().__init__(f"no result table named '{name}'. Tables: {', '.join(self.tables)}")


def _known_tables(model: Any) -> Optional[list[str]]:
    """The model's report (table) names, or None when they cannot be read."""
    try:
        return [str(t) for t in model.tables_list]
    except Exception:
        return None


def results_frame(model: Any, report_name: Optional[str] = None) -> Any:
    """The results DataFrame for a report table (default: the model's combined results).
    Uses get_simulated_output for a named table, else the .results property.

    A table name the model does not have raises :class:`UnknownTableError` listing the real
    tables. Other read errors propagate. Neither falls back to every table stacked."""
    if not report_name:
        return model.results
    known = _known_tables(model)
    if known and report_name.lower() not in {t.lower() for t in known}:
        raise UnknownTableError(report_name, known)
    return model.get_simulated_output(report_names=[report_name], axis=0)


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


# NASA POWER's daily temperature and rain start on 1 Jan 1981, but its solar radiation starts
# on 1 Jan 1984. Before that radiation comes back as the fill value -999, and a crop can't grow.
NASA_POWER_FIRST_YEAR = 1984


def check_power_years(start: int, end: int, how: str) -> None:
    """Raise ValueError if NASA POWER has no full daily record for ``start``-``end``.
    ``how`` is 'clock' when the years came from the model's Clock. The run period is never
    changed silently: the caller passes explicit years instead."""
    import datetime as dt

    last = dt.date.today().year - 1
    where = ("the model's Clock runs" if how == "clock" else "you asked for") + f" {start}-{end}"
    if start < NASA_POWER_FIRST_YEAR:
        raise ValueError(
            f"NASA POWER has solar radiation only from {NASA_POWER_FIRST_YEAR}; {where}. Pass start "
            f"and end years from {NASA_POWER_FIRST_YEAR} on, e.g. start=1990, end=2020, or "
            "use source='silo' in Australia (from 1889) or source='era5' elsewhere (from 1940).")
    if end > last:
        raise ValueError(
            f"NASA POWER has complete years only up to {last}; {where}. Pass an end year of "
            f"{last} or earlier.")


def _weather_files(model: Any) -> dict[str, str]:
    """``{node path: file name}`` for every Weather node. {} if they can't be read."""
    try:
        return {p: node_at(model, p).FileName
                for p in list_of_type(model, "Models.Climate.Weather", fullpath=True)}
    except Exception:
        return {}


class WeatherNotRestored(RuntimeError):
    """A download was refused, and the model is left pointing at the unusable file."""


def _restore_weather_files(model: Any, files: dict[str, str]) -> bool:
    """Put back the names ``_weather_files`` read. False if that wasn't possible. They are set
    on the nodes because apsimNGpy's own setters can't take a shipped '%root%...' name."""
    try:
        for path, name in files.items():
            node_at(model, path).FileName = name
    except Exception:
        return False
    return bool(files) and _weather_files(model) == files


@_engine_locked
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

    from . import metfile

    s, e, how = _resolve_years(model, start, end)
    if source == "nasa":
        check_power_years(s, e, how)
    folder = os.path.join(out_dir or workdir(), "weather")
    os.makedirs(folder, exist_ok=True)
    name = f"{source}_{float(lat):.4f}_{float(lon):.4f}_{s}-{e}_{uuid.uuid4().hex[:8]}.met"
    path = os.path.abspath(os.path.join(folder, name))
    before = _weather_files(model)
    try:
        model.get_weather_from_web(lonlat=(float(lon), float(lat)), start=s, end=e,
                                   source=source, filename=path)
    except Exception as exc:
        # apsimNGpy reads POWER's JSON without checking for an error reply, so a refusal
        # shows up as KeyError: 'properties' or a JSON decode error. Say who refused.
        detail = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, KeyError) or "JSON" in type(exc).__name__:
            detail += " (POWER sent an error reply instead of data)"
        name = "NASA POWER" if source == "nasa" else source
        raise RuntimeError(f"{name} returned an error for ({float(lat)}, {float(lon)}) "
                           f"{s}-{e}: {detail}") from exc
    tav = amp = None
    if os.path.isfile(path):
        gaps = metfile.fill_value_days(path)
        if gaps:
            # get_weather_from_web has already attached the file, so put the old one back.
            restored = _restore_weather_files(model, before)
            kept = ("The model keeps the weather it had" if restored
                    else "The model now points at that unusable file, so attach other weather "
                         "or reopen the model before you run it")
            raise (RuntimeError if restored else WeatherNotRestored)(
                f"{source} returned no data for " + ", ".join(
                    f"{c} on {n} day(s)" for c, n in gaps.items())
                + f" in {s}-{e}. The weather was not usable; try other years. {kept}.")
        tav, amp = metfile.fix_tav_amp_file(path)
    aligned: Optional[bool] = None
    why: Optional[str] = None
    if how == "request":
        aligned, why = _align_clock_years(model, s, e)
    return {"path": path, "start": s, "end": e, "years_from": how,
            "clock_aligned": aligned, "clock_error": why, "tav": tav, "amp": amp}


@_engine_locked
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
#
# The replacement also corrects three things in the values (see _make_soilgrids_profile):
# columns APSIM has under another name, depths, and KS.

# SoilGrids publishes depth bands down to 100 cm (0-5, 5-15, 15-30, 30-60, 60-100).
# Each layer gets the depth-weighted mean of the bands it covers, and the profile stops at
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


# apsimNGpy's column -> APSIM's property. apsimNGpy skips a column APSIM has no property for, so
# without this the old soil's values stay, one per old layer.
_SOILGRIDS_RENAME = {"organic": {"FBIOM": "FBiom"},
                     "physical": {"Clay": "ParticleSizeClay", "Sand": "ParticleSizeSand",
                                  "Silt": "ParticleSizeSilt"}}


def _band_means(var: str, soil_data: Any, thickness_mm: Any, kind: str = "linear") -> Any:
    """The depth-weighted mean of the SoilGrids bands in each layer. Stands in for apsimNGpy's
    extend_soil_profile, which treats each band's mean as the value at the band's bottom."""
    import numpy as np

    from .apsoil import map_concentration

    edges = [[float(x) * 10 for x in str(d).replace("cm", "").split("-")]
             for d in soil_data["depth"]]
    return np.array(map_concentration([float(v) for v in soil_data[var]],
                                      [b - a for a, b in edges],
                                      [float(t) for t in thickness_mm]))


def _make_soilgrids_profile(soilgrid: Any, fetched: list[tuple[float, float]]) -> Any:
    """A drop-in for apsimNGpy's get_soil_profile_soil_grid that honours ``lonlat``, averages
    the bands by depth, works KS out from texture, and uses APSIM's property names."""

    def get_soil_profile_soil_grid(lonlat, thickness_values_mm, **kw):
        import datetime as dt

        from .ssurgo import saxton_rawls

        lon, lat = float(lonlat[0]), float(lonlat[1])
        query = dict(soilgrid.params)
        query["lat"], query["lon"] = lat, lon
        data, meta = soilgrid.get_soil_grid_by_lonlat(**query)
        fetched.append((query["lat"], query["lon"]))
        _check_soilgrids_point(meta, lat, lon)
        transformed = soilgrid.transform_soil_grid_data(_soilgrids_wide(data))
        if {"Sand", "Clay", "soc"} <= set(transformed.columns):
            # apsimNGpy's own KS comes out at its 1000 mm/day limit for sand and clay alike.
            transformed["KS"] = [
                max(saxton_rawls(sand, clay, carbon * 1.724)["KS"], 0.1) for sand, clay, carbon
                in zip(transformed["Sand"], transformed["Clay"], transformed["soc"], strict=True)]
        today = dt.date.today().isoformat()
        metadata = {
            "Latitude": lat, "Longitude": lon,
            "DataSource": f"ISRIC SoilGrids 2.0 at ({lat}, {lon}), 0-100 cm, "
                          f"downloaded {today} by apsim-mcp via apsimNGpy",
        }
        interpolate = getattr(soilgrid, "extend_soil_profile", None)
        soilgrid.extend_soil_profile = _band_means
        try:
            profile = soilgrid.aggregate_data(
                transformed, thickness_mm=list(thickness_values_mm), metadata=metadata,
                **{k: v for k, v in kw.items() if k in _AGGREGATE_KW})
        finally:
            soilgrid.extend_soil_profile = interpolate
        for section, names in _SOILGRIDS_RENAME.items():
            if profile.get(section) is not None:
                profile[section] = profile[section].rename(columns=names)
        if profile.get("soil_crop") is not None:
            profile["soil_crop"] = _one_column_each(profile["soil_crop"])
        return profile

    return get_soil_profile_soil_grid


@_engine_locked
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
    _check_layer_structure(model, SOILGRIDS_MAX_DEPTH_MM)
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


def soil_nodes(model: Any) -> list[dict[str, Optional[str]]]:
    """Full paths of the nodes that hold a soil's starting state, one record per Soil:
    ``{soil, physical, water, no3, nh4}`` (None where a node is missing). Built from
    ``list_of_type`` so it needs nothing beyond the existing inspect calls."""
    from .initial import group_soil_nodes

    return group_soil_nodes(
        list_of_type(model, "Models.Soils.Soil", fullpath=True),
        list_of_type(model, "Models.Soils.Physical", fullpath=True),
        list_of_type(model, "Models.Soils.Water", fullpath=True),
        list_of_type(model, "Models.Soils.Solute", fullpath=True),
    )


# ---------------------------------------------------------------------------
# APSoil soil swap. The arrays come from apsoil.map_soil (pure). They are written straight
# onto the live .NET nodes, the way apsimNGpy's own soil download does (setattr with a
# .NET double[]), because edit_model_by_path -> replace_soils_values_by_path can't change
# the number of layers: longer arrays raise, shorter ones leave the old tail in place.
# ---------------------------------------------------------------------------
_SOIL_NODE_TYPES = {
    "physical": "Models.Soils.Physical",
    "soil_crop": "Models.Soils.SoilCrop",
    "organic": "Models.Soils.Organic",
    "chemical": "Models.Soils.Chemical",
    "water": "Models.Soils.Water",
    "water_balance": "Models.WaterModel.WaterBalance",
    "layer_structure": "Models.Soils.LayerStructure",
}


def node_at(model: Any, path: str) -> Any:
    """The live node at an APSIM path (e.g. '.Simulations.Simulation.Field.Soil.Physical'),
    as its concrete type so its properties can be set. Raises if there is none."""
    sims = model.Simulations
    if hasattr(sims, "FindByPath"):
        found = sims.FindByPath(path)
        obj = getattr(found, "Value", found) if found is not None else None
    else:
        from apsimNGpy.core.model_loader import get_node_by_path

        obj = get_node_by_path(sims, path, cast_as="auto")
    if obj is None:
        raise ValueError(f"no node at {path}")
    return obj


def _to_net(value: Any) -> Any:
    """A Python list -> .NET double[] (or string[]); anything else unchanged."""
    if not isinstance(value, (list, tuple)):
        return value
    from System import Array, Double, String  # type: ignore[import-not-found]

    if value and all(isinstance(v, str) or v is None for v in value):
        return Array[String]([v or "" for v in value])
    return Array[Double]([float(v) for v in value])


def _floats(arr: Any) -> Optional[list[float]]:
    return None if arr is None else [float(x) for x in arr]


def _check_layer_structure(model: Any, depth_mm: float, soil: str = "") -> None:
    """Raise if a LayerStructure (under ``soil``, or anywhere) goes deeper than a new soil of
    ``depth_mm``. APSIM stops such a run."""
    for path in list_of_type(model, _SOIL_NODE_TYPES["layer_structure"], fullpath=True):
        if soil and not path.startswith(soil + "."):
            continue
        deep = sum(_floats(node_at(model, path).Thickness) or [])
        if deep > depth_mm + 1e-6:
            raise ValueError(f"{path} sets layers down to {deep:g} mm, but this soil stops at "
                             f"{depth_mm:g} mm, and APSIM will not run that. Pick a soil that "
                             "is at least as deep.")


def _set_enum(node: Any, attr: str, name: str) -> None:
    """Set an enum property (Organic.CarbonUnits, Chemical.PHUnits) by member name."""
    cur = getattr(node, attr)
    if str(cur).split(".")[-1] == name:
        return
    try:
        setattr(node, attr, getattr(type(cur), name))
    except Exception:
        from System import Enum  # type: ignore[import-not-found]

        setattr(node, attr, Enum.Parse(cur.GetType(), name))
    if str(getattr(node, attr)).split(".")[-1] != name:
        raise RuntimeError(f"could not set {attr} to {name}")


def _set_props(node: Any, props: dict[str, Any], skip: tuple[str, ...] = ()) -> None:
    """Write each property the node has. None clears it. Membership is tested with dir()
    so no .NET getter runs (a throwing getter would escape hasattr)."""
    names = set(dir(node))
    for key, val in props.items():
        if key in skip or key not in names:
            continue
        if key in ("CarbonUnits", "PHUnits"):
            _set_enum(node, key, val)
        else:
            setattr(node, key, None if val is None else _to_net(val))


@_engine_locked
def set_soil_apsoil(model: Any, profile: dict[str, Any],
                    fraction_full: Optional[float] = None) -> dict[str, Any]:
    """Replace every Soil in the model with a mapped APSoil profile (apsoil.map_soil).

    Writes Physical (layers, BD, AirDry, LL15, DUL, SAT, KS), each SoilCrop (LL/KL/XF from
    APSoil, or APSIM's defaults for crops the model doesn't grow and the soil lacks),
    Organic, Chemical, WaterBalance and the Soil's descriptive fields. Starting water keeps
    the model's fraction full (relative to LL15) unless ``fraction_full`` is given, spread
    evenly over the new layers. Everything is checked before the first write, so a soil
    that lacks the model's crop, or would fail APSIM's soil checks, leaves the model as it
    was. Returns ``{soils, crops, fraction_full, notes}``."""
    from . import apsoil

    soils = list_of_type(model, "Models.Soils.Soil", fullpath=True)
    if not soils:
        raise ValueError("this model has no Soil node to replace")
    plants = list_of_type(model, "Models.PMF.Plant")
    all_paths = {k: list_of_type(model, t, fullpath=True) for k, t in _SOIL_NODE_TYPES.items()}

    def under(kind: str, parent: str) -> list[str]:
        return [p for p in all_paths[kind] if p.startswith(parent + ".")]

    # 1. plan: work out every write, read the old starting water, check the data.
    plans: list[dict[str, Any]] = []
    crops_used: set[str] = set()
    notes: list[str] = list(profile.get("notes", []))
    for sp in soils:
        phys = under("physical", sp)
        if not phys:
            raise ValueError(f"{sp} has no Physical node")
        crop_paths = under("soil_crop", phys[0])
        assign, missing = apsoil.match_crops(
            profile, [p.rsplit(".", 1)[-1] for p in crop_paths], plants)
        if missing:
            raise ValueError(apsoil.missing_crop_message(profile, missing))
        crops_used.update(k for k in assign.values() if k)
        _check_layer_structure(model, sum(profile["physical"]["Thickness"]), sp)
        water = under("water", sp)
        frac = fraction_full
        if water and frac is None:
            try:
                old_p, old_w = node_at(model, phys[0]), node_at(model, water[0])
                frac = apsoil.fraction_full(
                    _floats(old_p.Thickness), _floats(old_p.LL15), _floats(old_p.DUL),
                    _floats(old_w.InitialValues), _floats(old_w.Thickness))
            except Exception:
                frac = None
            if frac is None:
                frac = 1.0
                notes.append(f"Could not read the starting water of {sp}; it now starts full (DUL).")
        plans.append({"soil": sp, "physical": phys[0], "crops": dict(zip(crop_paths, assign.values(), strict=False)),
                      "organic": under("organic", sp), "chemical": under("chemical", sp),
                      "water": water, "water_balance": under("water_balance", sp),
                      "layer_structure": under("layer_structure", sp), "fraction": frac})
    problems = apsoil.check_profile(profile, crops=sorted(crops_used))
    if problems:
        raise ValueError(f"APSoil soil '{profile['full_name']}' fails APSIM's soil checks: "
                         + "; ".join(problems[:8]))

    # 2. write.
    phys_vals = profile["physical"]
    crop_report: dict[str, str] = {}
    fractions: list[float] = []
    for plan in plans:
        _set_props(node_at(model, plan["physical"]), phys_vals)
        for cpath, key in plan["crops"].items():
            vals = profile["crops"][key] if key else apsoil.default_crop(profile)
            _set_props(node_at(model, cpath), vals, skip=("Thickness",))
            crop_report[cpath.rsplit(".", 1)[-1]] = key or "APSIM defaults (LL=LL15, KL=0.06, XF=1)"
        for kind in ("organic", "chemical"):
            if plan[kind]:
                _set_props(node_at(model, plan[kind][0]), profile[kind])
            else:
                notes.append(f"{plan['soil']} has no {kind.title()} node; APSoil {kind} data not applied.")
        if plan["water_balance"] and profile.get("water_balance"):
            _set_props(node_at(model, plan["water_balance"][0]), profile["water_balance"])
        elif profile.get("water_balance"):
            notes.append(f"{plan['soil']} uses a soil water model other than WaterBalance; APSoil "
                         "runoff and evaporation settings were not applied.")
        if plan["water"]:
            w = node_at(model, plan["water"][0])
            _set_props(w, {"Thickness": phys_vals["Thickness"],
                           "InitialValues": apsoil.initial_water(
                               phys_vals["LL15"], phys_vals["DUL"], plan["fraction"])})
            fractions.append(plan["fraction"])
        _set_props(node_at(model, plan["soil"]), profile.get("soil", {}))
        if plan["layer_structure"]:
            notes.append(f"{plan['soil']} has a LayerStructure node; APSIM maps the soil onto "
                         "those layers at run time.")
    notes.append("Starting nitrate, ammonium and urea keep their old layers; APSIM maps them "
                 "onto the new layers when the run starts.")
    if not fractions:
        frac_out: Any = None
    else:
        frac_out = fractions[0] if len(set(fractions)) == 1 else fractions
    return {"soils": soils, "crops": crop_report, "fraction_full": frac_out, "notes": notes}


# NOTE: structural node add/remove (apsimNGpy add_model / remove_model) is intentionally
# NOT exposed: both are broken in APSIM 2026.7 — add_model raises on a removed .NET API
# (FindDescendant) and remove_model silently no-ops. Revisit when the binding is fixed.


@_engine_locked
def save_model_to(model: Any, path: str) -> str:
    """Write the current (edited) model to a .apsimx file at ``path``; returns the path.

    ``reload=False`` keeps the live model bound to its scratch copy. apsimNGpy's default
    (``reload=True``) sets ``model.path`` to the saved file, so later edits and runs would
    rewrite the user's file and put a results ``.db`` next to it."""
    model.save(path, reload=False)
    return path


@_engine_locked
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
    with results_frame like any other run. Stopped after ``run_timeout()`` seconds."""
    ensure_engine()
    from apsimNGpy.core.experiment import ExperimentManager

    em = ExperimentManager(base_path, out_path=out_path)
    em.init_experiment(permutation=permutation)
    for fs in factor_specs:
        em.add_factor(specification=fs["spec"], factor_name=fs.get("name"))
    em.run(verbose=False, timeout=run_timeout())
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
    on_progress: Optional[ProgressFn] = None, weather: Optional[Any] = None,
) -> list[dict[str, Any]]:
    """Run a base model at many georeferenced points, one reduced metric per point, for a
    mappable table. The base is reloaded fresh per point (a bad point can't poison its
    neighbours). Each point gets NASA POWER weather for ``start``-``end`` (both or
    neither; neither means the base model's Clock years) and, with ``with_soil``, a
    SoilGrids soil for that point. Then it runs and its ``variable`` column is reduced by
    ``agg``. A failed point (including a malformed one) becomes a row with ok=False and a
    reason; it never stops the batch. Per-point scratch is deleted so a big grid can't fill
    the disk. Returns ``[{label, lat, lon, <variable>, ok, error, n_rows, weather_years,
    soil_ok, soil_error}]``, plus ``weather_notes`` where a download had something to say.
    ``on_progress`` is called as (done, total, message) before each point and once at the end. ``weather``, if given, replaces the NASA POWER step: it
    is called as ``weather(model, lat, lon, scratch)``, must attach climate and align the
    Clock, and returns ``{"years": "YYYY-YYYY", "notes": [...]}``."""
    from .errors import format_error
    from .session import remove_dir

    if (start is None) != (end is None):
        raise ValueError("give both start and end years, or neither")
    ensure_engine()  # disk preflight + net timeout once, up front (idempotent per point)
    timeout = run_timeout()  # per site, so one stuck site can't hold the whole batch
    out: list[dict[str, Any]] = []
    for i, pt in enumerate(points):
        row: dict[str, Any] = {"label": f"point_{i + 1}", "lat": None, "lon": None,
                               variable: None, "ok": False, "error": None, "n_rows": 0,
                               "weather_years": None, "soil_ok": None, "soil_error": None}
        label = str(pt.get("label") or row["label"]) if isinstance(pt, dict) else row["label"]
        report_progress(on_progress, i, len(points), f"point {i + 1}/{len(points)}: {label}")
        scratch = None
        try:
            if not isinstance(pt, dict):
                raise TypeError("each point must be an object like "
                                f'{{"label": "A", "lat": -27.18, "lon": 151.26}}, got {pt!r}'[:200])
            row["label"] = str(pt.get("label") or row["label"])
            lat, lon = pt.get("lat"), pt.get("lon")
            row["lat"], row["lon"] = lat, lon
            if lat is None or lon is None:
                raise ValueError("this point needs both lat and lon")
            latf, lonf = float(lat), float(lon)
            if not (-90 <= latf <= 90 and -180 <= lonf <= 180):
                raise ValueError(f"lat/lon out of range: {lat}, {lon}")
            model, scratch = load_model(source, source_type)
            if weather is not None:
                wx = weather(model, latf, lonf, scratch) or {}
                row["weather_years"] = wx.get("years")
                if wx.get("notes"):
                    row["weather_notes"] = list(wx["notes"])
            else:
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
                    row["soil_error"] = format_error(e, limit=300)
            with ENGINE_LOCK:
                model.run(verbose=False, timeout=timeout)
            tables = result_tables(model)
            frame = results_frame(model, report_name or (tables[0] if tables else None))
            if frame is None or not hasattr(frame, "columns"):
                raise ValueError("the run produced no results for this point")
            cols = list(frame.columns)
            if variable not in cols:
                raise KeyError(f"variable '{variable}' not in results columns {cols[:12]}")
            vals = [float(v) for v in frame[variable].tolist()
                    if v is not None and abs(float(v)) < float("inf")]  # no NaN or inf
            row["n_rows"] = len(vals)
            row[variable] = _reduce(vals, agg)
            row["ok"] = row[variable] is not None
            if not row["ok"]:
                row["error"] = f"the run finished but '{variable}' has no values (no harvest?)"
        except Exception as e:
            # Shorter than a single run's error: up to 60 of these share one response.
            row["error"] = format_error(e, limit=600)
        finally:
            remove_dir(scratch)
        out.append(row)
    report_progress(on_progress, len(points), len(points), "all points done")
    return out


@_engine_locked
def align_clock(model: Any, start: str, end: str) -> int:
    """Set every Clock to run from ``start`` to ``end`` (ISO dates, e.g. '1990-01-01'), so
    the simulation covers exactly the days in an attached weather file. Returns how many
    clocks were set; 0 means none was found or the edit failed."""
    n = 0
    try:
        for clock in [str(c) for c in model.inspect_model("Models.Clock", fullpath=False)]:
            model.edit_model(model_type="Models.Clock", model_name=clock, Start=start, End=end)
            n += 1
    except Exception:
        return n
    return n
