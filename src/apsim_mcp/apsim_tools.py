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

# VERIFY: the APSIM report variable that holds harvestable grain yield and its
# UNIT. Configure the report to emit yield in t/ha (or convert in _run). Common
# candidates: a "Yield" column, or "[Crop].Grain.Wt". Confirm against the model.
_YIELD_COLUMN_CANDIDATES = ["Yield", "yield", "GrainYield", "Grain.Wt"]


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
    # VERIFY: loading a base .apsimx template for the crop. Confirm the current
    # apsimNGpy entry point (e.g. ApsimModel(path) / CoreModel / load_default_...).
    raise NotImplementedError(
        "VERIFY: load base .apsimx for crop via installed apsimNGpy."
    )


def _apply_overrides(model: Any, assumptions: Assumptions, options: dict[str, Any]) -> None:
    # VERIFY: the editing API. Confirm how to, on the installed apsimNGpy:
    #   - replace the weather/.met node (climate.met_path)
    #   - attach the resolved APSoil profile (soil.handle)
    #   - edit the sowing rule (date/window, cultivar, population)
    #   - set fertiliser N rate and initial water/N
    # Likely one of: model.edit_model(...), model.replace_met_file(...),
    # replace/inspect helpers, or a Manager-script parameter setter.
    raise NotImplementedError(
        "VERIFY: apply met/soil/sowing/fertiliser overrides via apsimNGpy edit API."
    )


def _run(model: Any) -> Any:
    # VERIFY: running and retrieving results. Confirm the current call
    # (e.g. model.run(); df = model.results / model.get_simulated_output(...)).
    # Must return per-year yield rows (DataFrame with a yield column, or a list).
    raise NotImplementedError(
        "VERIFY: run model and return results DataFrame via apsimNGpy."
    )


def _extract_yield_values(results: Any) -> list[float]:
    """Pull the per-year yield series from engine results (DataFrame or list)."""
    if results is None:
        return []
    if hasattr(results, "columns"):  # pandas-like
        cols = list(results.columns)
        col = next((c for c in _YIELD_COLUMN_CANDIDATES if c in cols), None)
        if col is None:
            return []
        series = results[col]
        return list(series.tolist() if hasattr(series, "tolist") else series)
    return list(results)  # already a sequence of per-year yields


def _summarize(results: Any, unit: str = "t/ha") -> Optional[YieldDistribution]:
    """Extract yields and summarize to P10/P50/P90 (None if nothing valid)."""
    return summarize_distribution(_extract_yield_values(results), unit=unit)


def _extract_phenology(results: Any) -> dict[str, Any]:
    # VERIFY: phenology columns (e.g. flowering/maturity dates or days). Optional.
    return {}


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

    distribution = _summarize(results)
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
            "soil": ds.SoilResolution.__name__,
            "climate_source": assumptions.climate_source,
            "climate_years": assumptions.climate_years,
            "engine": "APSIM Next Gen via apsimNGpy",
        },
        notes=[
            "Yields are model estimates across climate years, framed as insight "
            "not prescription. An agronomist must interpret them.",
        ],
    )
