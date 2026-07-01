"""The thin APSIM tool surface (4 tools) plus the engine internals behind it.

The model sees exactly four tools:
  1. check_answerability(question)          -- biophysical-scope gate
  2. list_capabilities()                    -- what APSIM can / cannot do
  3. explain_assumptions(crop, location...) -- surface a run's assumptions
  4. run_scenario(crop, location...)        -- run APSIM -> P10/P50/P90 yield

It NEVER sees apsimNGpy internals. The internals (_build_model, _apply_overrides,
_run, _summarize) are module-level so they are monkeypatchable in tests; the
network fetchers live in data_sources. Every engine touch-point is a # VERIFY
boundary until wired against the installed apsimNGpy.

Posture: insight, not prescription. Fail-closed: any error or empty result
returns ok=False with no fabricated number.
"""

from __future__ import annotations

from typing import Any, Optional

from . import data_sources as ds
from .models import (
    Assumptions,
    Capabilities,
    RunContext,
    ScopeResult,
    SimulationResult,
    YieldDistribution,
)
from .scope import capabilities as _capabilities
from .scope import classify_question
from .summary import summarize_distribution

SUPPORTED_CROPS = {"sorghum", "wheat", "chickpea"}

# DEFAULTS below are simulation configuration that MUST be surfaced to the user
# and confirmed by an agronomist. They are NOT recommendations. (# VERIFY)
DEFAULT_CULTIVAR = {
    "sorghum": "Buster (VERIFY: agronomist to confirm)",
    "wheat": "Hartog (VERIFY: agronomist to confirm)",
    "chickpea": "Jimbour (VERIFY: agronomist to confirm)",
}
DEFAULT_SOWING_WINDOW = {
    "sorghum": "Sep-Jan (summer) (VERIFY)",
    "wheat": "May-Jun (winter) (VERIFY)",
    "chickpea": "Apr-Jun (winter) (VERIFY)",
}
DEFAULT_INITIAL_SOIL_WATER = "50% of plant-available water capacity (VERIFY)"
DEFAULT_INITIAL_N_KG_HA = 50.0  # VERIFY: starting mineral N
DEFAULT_FERTILISER_N_KG_HA = 0.0  # nil unless the scenario specifies a rate

# Per-crop yield source: (results column, multiplier -> t/ha). APSIM biomass .Wt
# is g/m² and 1 g/m² = 0.01 t/ha. CONFIRMED against the APSIM 2026.7 examples:
#   sorghum  -> Sorghum.Grain.Wt
#   wheat    -> Wheat.Grain.Total.Wt (== the example's kg/ha 'Yield' column / 10)
#   chickpea -> GrainWt (GrainWt/AboveGround.Wt gives HI≈0.38, so it is g/m² too)
# Each example ships different report columns, so this map is explicit per crop.
_G_M2_TO_T_HA = 0.01
_YIELD_SOURCE = {
    "sorghum": ("Sorghum.Grain.Wt", _G_M2_TO_T_HA),
    "wheat": ("Wheat.Grain.Total.Wt", _G_M2_TO_T_HA),
    "chickpea": ("GrainWt", _G_M2_TO_T_HA),
}

# Bundled APSIM example per supported crop (…/APSIM<ver>/Examples/<Name>.apsimx).
_CROP_EXAMPLE = {"sorghum": "Sorghum", "wheat": "Wheat", "chickpea": "Chickpea"}


def _workdir() -> str:
    """Directory for .apsimx runs AND apsimNGpy's .scratch. MUST NOT be cloud-
    synced (OneDrive/Dropbox corrupts the SQLite results DB mid-run). Override
    via APSIM_MCP_WORKDIR; otherwise a temp subdir."""
    import os
    import tempfile

    wd = os.environ.get("APSIM_MCP_WORKDIR") or os.path.join(
        tempfile.gettempdir(), "apsim_mcp_runs"
    )
    os.makedirs(wd, exist_ok=True)
    return wd


def _ensure_engine() -> None:
    """Configure the engine before apsimNGpy is imported. chdir to the workdir so
    apsimNGpy's SCRATCH (`<cwd>/.scratch`, resolved at import) lands there and not
    in the repo/cloud; set the bin path from APSIM_BIN_PATH if provided. Engine-
    only, so it never runs during the pure test suite."""
    import os

    os.chdir(_workdir())
    bin_path = os.environ.get("APSIM_BIN_PATH")
    if bin_path:
        from apsimNGpy.config import set_apsim_bin_path

        set_apsim_bin_path(bin_path)


# ---------------------------------------------------------------------------
# Pure assembly (testable without the engine)
# ---------------------------------------------------------------------------
def build_assumptions(
    crop: str,
    soil: ds.SoilResolution,
    climate: ds.ClimateResolution,
    *,
    sowing_window: Optional[str] = None,
    cultivar: Optional[str] = None,
    initial_soil_water: str = DEFAULT_INITIAL_SOIL_WATER,
    initial_nitrogen_kg_ha: Optional[float] = DEFAULT_INITIAL_N_KG_HA,
    fertiliser_kg_n_ha: Optional[float] = DEFAULT_FERTILISER_N_KG_HA,
) -> Assumptions:
    """Assemble the full assumption set from resolved sources + defaults."""
    crop_l = crop.lower().strip()
    return Assumptions(
        soil_series=soil.series,
        soil_source=soil.source,
        soil_proximity_km=soil.distance_km,
        soil_proximity_note=(
            f"Soil was proximity-chosen: nearest APSoil profile "
            f"({soil.distance_km} km away). {soil.note}"
            if soil.distance_km is not None
            else f"Soil source: {soil.note}"
        ),
        climate_source=climate.source,
        climate_years=climate.years,
        initial_soil_water=initial_soil_water,
        initial_nitrogen_kg_ha=initial_nitrogen_kg_ha,
        cultivar=cultivar or DEFAULT_CULTIVAR.get(crop_l, "unknown (VERIFY)"),
        sowing_window=sowing_window
        or DEFAULT_SOWING_WINDOW.get(crop_l, "unknown (VERIFY)"),
        fertiliser_kg_n_ha=fertiliser_kg_n_ha,
    )


def _fail_closed(
    crop: str, location: str, assumptions: Optional[Assumptions], reason: str
) -> SimulationResult:
    """Build an honest 'could not run' result. Fabricate nothing."""
    return SimulationResult(
        ok=False,
        crop=crop,
        location=location,
        distribution=None,
        assumptions=assumptions,
        notes=["No simulation result was produced; no yield is reported."],
        error=reason,
    )


# ---------------------------------------------------------------------------
# Engine internals (# VERIFY against installed apsimNGpy)
# ---------------------------------------------------------------------------
def _build_model(crop: str, soil: ds.SoilResolution, climate: ds.ClimateResolution) -> Any:
    """Load the bundled APSIM example for the crop. WIRED to apsimNGpy 1.5.5:
    ApsimModel('<Crop>') copies the shipped …/Examples/<Crop>.apsimx (which
    carries its own multi-year weather + soil). Localizing to a specific paddock
    (SILO .met, ASRIS soil) is a later increment — see _apply_overrides."""
    import os

    _ensure_engine()  # chdir to workdir + set bin path BEFORE importing apsimNGpy
    from apsimNGpy.core.apsim import ApsimModel

    example = _CROP_EXAMPLE[crop.lower().strip()]
    out_path = os.path.join(_workdir(), f"{example}_run.apsimx")
    return ApsimModel(example, out_path=out_path)


def _apply_overrides(model: Any, assumptions: Assumptions, options: dict[str, Any]) -> None:
    """No-op for now: the bundled example runs with its shipped management,
    weather and soil, so the golden path is deterministic and offline. NEXT
    INCREMENT (apsimNGpy 1.5.5 entry points, confirmed):
      - localize weather: model.replace_met_file(weather_file=<SILO .met>)
      - localize soil:    model.get_soil_from_web(lonlat=(lon,lat))  # ISRIC (global)
                          — for AU-curated soil use ASRIS/APSoil (data_sources)
      - sowing/cultivar/fertiliser: model.edit_model(model_type, model_name, ...)
    run_scenario flags that the current run is NOT localized to the location."""
    return None


def _run(model: Any) -> Any:
    """Run the model and return the results DataFrame. WIRED to apsimNGpy 1.5.5:
    run() then the .results property (per-year harvest rows)."""
    model.run(verbose=False)
    return model.results


def _extract_yield_values(results: Any, crop: str) -> list[float]:
    """Pull the per-year yield series from engine results (DataFrame or list),
    converted to t/ha via the crop's entry in _YIELD_SOURCE. A plain list
    (tests/fakes) is assumed to already be t/ha and passed through unchanged."""
    if results is None:
        return []
    if hasattr(results, "columns"):  # pandas DataFrame from the engine
        src = _YIELD_SOURCE.get(crop.lower().strip())
        if src is None:
            return []
        col, mult = src
        if col not in list(results.columns):
            return []
        return [float(v) * mult for v in results[col].tolist()]
    return list(results)  # list path: already t/ha


def _summarize(
    results: Any, crop: str, unit: str = "t/ha"
) -> Optional[YieldDistribution]:
    """Extract yields and summarize to P10/P50/P90 (None if nothing valid)."""
    return summarize_distribution(_extract_yield_values(results, crop), unit=unit)


def _extract_phenology(results: Any) -> dict[str, Any]:
    """Best-effort phenology from the results (final growth stage, sample harvest
    dates). Defensive: returns {} if the columns aren't present."""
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


# ---------------------------------------------------------------------------
# Public tools (the model sees only these four)
# ---------------------------------------------------------------------------
def check_answerability(question: str) -> ScopeResult:
    """Decide whether APSIM can legitimately answer a question.

    Returns a verdict of in_model / out_of_model / mixed / unclear plus guidance.
    Out-of-model topics (pests, disease, weeds, frost/storm, markets,
    post-harvest, machinery, livestock) must never be simulated.
    """
    return classify_question(question)


def list_capabilities() -> Capabilities:
    """List what APSIM can and cannot simulate, and the insight-not-prescription
    posture. Use this to ground the user before running anything."""
    return _capabilities()


def explain_assumptions(
    crop: str,
    location: str = "Darling Downs, QLD",
    sowing_window: Optional[str] = None,
) -> RunContext:
    """Surface the assumptions a run WOULD use (soil source & proximity, climate
    source & years, initial soil water & nitrogen, cultivar, sowing window)
    without running the model. Fail-closed if sources cannot be resolved."""
    crop_l = crop.lower().strip()
    notes: list[str] = []
    if crop_l not in SUPPORTED_CROPS:
        notes.append(
            f"Crop '{crop}' is not supported (supported: "
            f"{', '.join(sorted(SUPPORTED_CROPS))})."
        )
    try:
        soil = ds.resolve_soil()
        climate = ds.resolve_climate()
    except NotImplementedError as e:
        notes.append(f"Could not resolve data sources (engine not wired): {e}")
        return RunContext(crop=crop, location=location, assumptions=None, notes=notes)  # type: ignore[arg-type]
    assumptions = build_assumptions(
        crop, soil, climate, sowing_window=sowing_window
    )
    notes.append(
        "These are assumptions/defaults, not recommendations; an agronomist "
        "should confirm cultivar, sowing window, and initial soil water/N."
    )
    return RunContext(crop=crop, location=location, assumptions=assumptions, notes=notes)


def run_scenario(
    crop: str,
    location: str = "Darling Downs, QLD",
    sowing_window: Optional[str] = None,
    options: Optional[dict[str, Any]] = None,
) -> SimulationResult:
    """Run APSIM across historical climate years and return a P10/P50/P90 yield
    distribution with all assumptions surfaced. Never returns a single
    deterministic number. Fail-closed: any error or empty result -> ok=False,
    no fabricated yield."""
    options = dict(options or {})
    crop_l = crop.lower().strip()
    if crop_l not in SUPPORTED_CROPS:
        return _fail_closed(
            crop, location, None,
            f"Unsupported crop '{crop}'. Supported: "
            f"{', '.join(sorted(SUPPORTED_CROPS))}.",
        )

    try:
        soil = ds.resolve_soil()
        climate = ds.resolve_climate()
        assumptions = build_assumptions(
            crop, soil, climate,
            sowing_window=sowing_window,
            cultivar=options.get("cultivar"),
            initial_soil_water=options.get(
                "initial_soil_water", DEFAULT_INITIAL_SOIL_WATER
            ),
            initial_nitrogen_kg_ha=options.get(
                "initial_nitrogen_kg_ha", DEFAULT_INITIAL_N_KG_HA
            ),
            fertiliser_kg_n_ha=options.get(
                "fertiliser_kg_n_ha", DEFAULT_FERTILISER_N_KG_HA
            ),
        )
        model = _build_model(crop, soil, climate)
        _apply_overrides(model, assumptions, options)
        results = _run(model)
    except NotImplementedError as e:
        return _fail_closed(crop, location, None, f"Engine not wired: {e}")
    except Exception as e:  # fail-closed on ANY engine error
        return _fail_closed(
            crop, location, None, f"APSIM run failed: {type(e).__name__}: {e}"
        )

    distribution = _summarize(results, crop_l)
    if distribution is None:
        return _fail_closed(
            crop, location, assumptions,
            "APSIM returned no yield rows (empty results).",
        )

    return SimulationResult(
        ok=True,
        crop=crop,
        location=location,
        distribution=distribution,
        assumptions=assumptions,
        phenology=_extract_phenology(results),
        provenance={
            "soil_source": assumptions.soil_source,
            "climate_source": assumptions.climate_source,
            "climate_years": assumptions.climate_years,
            "engine": "APSIM Next Gen via apsimNGpy",
        },
        notes=[
            "Yields are model estimates across climate years, framed as insight "
            "not prescription. An agronomist must interpret them.",
            "This run uses the bundled APSIM example as shipped (its own climate, "
            "soil AND management) - it is NOT yet localized to the requested "
            "location, nor to the cultivar/sowing/fertiliser assumptions listed "
            "here (those describe the intended configuration, not what ran). Treat "
            "the distribution as a plumbing/illustrative result until SILO + ASRIS "
            "+ management overrides are wired.",
        ],
    )
