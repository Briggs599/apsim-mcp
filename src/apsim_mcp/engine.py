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
# a normal install needs NO configuration (time-to-first-use).
_BIN_GLOBS = [
    r"C:\Program Files\APSIM*\bin",
    r"C:\Program Files (x86)\APSIM*\bin",
    "~/APSIM*/bin",
    "/Applications/APSIM*.app/Contents/Resources/bin",
    "/usr/local/lib/apsim*/bin",
    "/usr/local/APSIM*/bin",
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


def ensure_engine() -> None:
    """Configure the engine before apsimNGpy is imported. chdir to the workdir so
    apsimNGpy's SCRATCH (`<cwd>/.scratch`, resolved at import) lands there and not in
    the repo/cloud; point apsimNGpy at the APSIM bin (auto-detected if not set); and
    bound network reads so a stalled climate/soil fetch can't freeze a call forever."""
    import os
    import socket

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
