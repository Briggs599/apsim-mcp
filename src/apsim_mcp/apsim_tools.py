"""The thin APSIM tool surface (4 tools) + the run orchestration.

The model sees exactly four tools:
  1. check_answerability(question)          -- biophysical-scope gate
  2. list_capabilities()                    -- what APSIM can / cannot do
  3. explain_assumptions(crop, location...) -- surface a run's assumptions
  4. run_scenario(crop, location...)        -- run APSIM -> P10/P50/P90 yield

It never exposes apsimNGpy. The implementation is split into focused modules that
this file orchestrates:
  crops.py     -- per-crop catalog + build_assumptions (pure)
  engine.py    -- build/localize/run the model + read yields (lazy apsimNGpy)
  overrides.py -- apply user management overrides
  readback.py  -- read soil/management/water back from the model
The engine helpers are re-exported here under their historical ``_name`` so
run_scenario calls them as bare names (and tests can monkeypatch them).

Posture: insight, not prescription. Fail-closed: any error or empty result returns
ok=False with no fabricated number.
"""

from __future__ import annotations

from typing import Any, Optional

from . import data_sources as ds
from . import frost
from .models import (
    Assumptions,
    Capabilities,
    FrostRiskAdvisory,
    RunContext,
    ScopeResult,
    SimulationResult,
)
from .scope import capabilities as _capabilities
from .scope import classify_question

from .crops import (
    DEFAULT_INITIAL_N_KG_HA,
    DEFAULT_INITIAL_SOIL_WATER,
    SUPPORTED_CROPS,
    build_assumptions,
)
from .engine import (
    build_model as _build_model,
    distinct_years as _distinct_years,
    extract_phenology as _extract_phenology,
    extract_yield_values as _extract_yield_values,
    localize as _localize,
    run_model as _run,
    summarize as _summarize,
)
from .overrides import apply_overrides as _apply_overrides
from .readback import (
    read_initial_water as _read_initial_water,
    read_management as _read_management,
    soil_resolution_from_model as _soil_resolution_from_model,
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
# Public tools (the model sees only these four)
# ---------------------------------------------------------------------------
def check_answerability(question: str) -> ScopeResult:
    """Decide whether APSIM can legitimately answer a question.

    Returns a verdict of in_model / out_of_model / mixed / unclear plus guidance.
    Out-of-model topics (pests, disease, weeds, frost/storm, markets, post-harvest,
    machinery, livestock) must never be simulated.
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
    source & years, initial soil water & nitrogen, cultivar, sowing window) without
    running the model."""
    crop_l = crop.lower().strip()
    notes: list[str] = []
    if crop_l not in SUPPORTED_CROPS:
        notes.append(
            f"Crop '{crop}' is not supported (supported: "
            f"{', '.join(sorted(SUPPORTED_CROPS))})."
        )
    soil = ds.resolve_soil()
    climate = ds.resolve_climate()
    assumptions = build_assumptions(crop, soil, climate, sowing_window=sowing_window)
    notes.append(
        "These are the assumptions a run would use, matching the shipped APSIM "
        "example's management; an agronomist should confirm cultivar, sowing window, "
        "fertiliser, and initial soil water/N for the Darling Downs."
    )
    return RunContext(crop=crop, location=location, assumptions=assumptions, notes=notes)


def run_scenario(
    crop: str,
    location: str = "Darling Downs, QLD",
    sowing_window: Optional[str] = None,
    options: Optional[dict[str, Any]] = None,
) -> SimulationResult:
    """Run APSIM across historical climate years and return a P10/P50/P90 yield
    distribution with all assumptions surfaced. Never returns a single deterministic
    number. Fail-closed: any error or empty result -> ok=False, no fabricated yield."""
    options = dict(options or {})
    if sowing_window is not None:  # the explicit param is an override too
        options.setdefault("sowing_window", sowing_window)
    crop_l = crop.lower().strip()
    if crop_l not in SUPPORTED_CROPS:
        return _fail_closed(
            crop, location, None,
            f"Unsupported crop '{crop}'. Supported: "
            f"{', '.join(sorted(SUPPORTED_CROPS))}.",
        )

    # Resolve data sources + a BASELINE assumption set BEFORE touching the engine, so
    # that even if the engine later fails we still surface what the run WOULD have used
    # (assumptions are never silently dropped on an engine error).
    try:
        soil = ds.resolve_soil()
        climate = ds.resolve_climate()
    except Exception as e:
        return _fail_closed(
            crop, location, None,
            f"Could not resolve data sources: {type(e).__name__}: {e}",
        )
    assumptions = build_assumptions(
        crop, soil, climate,
        sowing_window=options.get("sowing_window"),
        cultivar=options.get("cultivar"),
    )

    applied: list[str] = []
    skipped: list[str] = []
    try:
        model = _build_model(crop, soil, climate)
        loc_notes = _localize(model, climate)  # swap in real SILO climate + clock
        applied, skipped = _apply_overrides(model, crop_l, options)
        applied = loc_notes + applied
        # Read the ACTUAL soil + management + starting water back from the (possibly
        # edited) model so the reported assumptions equal what ran (refine baseline).
        soil = _soil_resolution_from_model(model) or soil
        mgmt = _read_management(model, crop_l)
        assumptions = build_assumptions(
            crop, soil, climate,
            sowing_window=mgmt.get("sowing_window") or options.get("sowing_window"),
            cultivar=mgmt.get("cultivar") or options.get("cultivar"),
            initial_soil_water=_read_initial_water(model) or DEFAULT_INITIAL_SOIL_WATER,
            initial_nitrogen_kg_ha=DEFAULT_INITIAL_N_KG_HA,
            fertiliser_kg_n_ha=mgmt.get("fertiliser_kg_n_ha"),
        )
        results = _run(model)
        distribution = _summarize(results, crop_l)  # raises if the yield col is absent
    except Exception as e:  # fail-closed on ANY engine error, surfacing assumptions
        return _fail_closed(
            crop, location, assumptions, f"APSIM run failed: {type(e).__name__}: {e}"
        )

    if distribution is None:
        return _fail_closed(
            crop, location, assumptions,
            "APSIM ran but produced no yield rows (empty results).",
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
            "Yields are model estimates across climate years, framed as insight not "
            "prescription. An agronomist must interpret them.",
            _localization_note(assumptions),
            (
                "Overrides applied: " + "; ".join(applied)
                if applied
                else "No user overrides applied; ran the example's shipped management."
            ),
        ]
        + ([f"Overrides NOT applied: {'; '.join(skipped)}"] if skipped else [])
        + _year_coverage_notes(results, distribution),
    )


_MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
           "Oct", "Nov", "Dec"]

_FROST_DISCLAIMER = (
    "CLIMATE STATISTIC ONLY - this is NOT an APSIM simulation and NOT a frost-damage "
    "prediction. APSIM does not model frost. It is the historical frequency of a "
    "screen frost in the crop's flowering window; an agronomist must interpret it."
)


def assess_frost_risk(
    crop: str, location: str = "Darling Downs, QLD"
) -> FrostRiskAdvisory:
    """CLIMATE-derived frost-risk advisory (NOT an APSIM simulation, NOT a damage
    prediction). Reports how often, historically, a screen frost fell in the crop's
    flowering/grain-set window at this point, from the SILO climate. APSIM cannot
    model frost, so this is a separate, clearly-labelled climate statistic - use it to
    compare sowing timing, not as a yield-loss forecast. Summer crops (sorghum) return
    applicable=False."""
    import os

    crop_l = crop.lower().strip()
    if crop_l not in SUPPORTED_CROPS:
        return FrostRiskAdvisory(
            ok=False, crop=crop, location=location, applicable=False, window=None,
            n_years=None, p_frost_year=None, mean_frost_days_per_year=None,
            threshold_c=None, climate_source="", notes=[_FROST_DISCLAIMER],
            error=f"Unsupported crop '{crop}'. Supported: "
            f"{', '.join(sorted(SUPPORTED_CROPS))}.",
        )
    window = frost.window_for(crop_l)
    if window is None:
        return FrostRiskAdvisory(
            ok=True, crop=crop, location=location, applicable=False, window=None,
            n_years=None, p_frost_year=None, mean_frost_days_per_year=None,
            threshold_c=None, climate_source="", notes=[
                _FROST_DISCLAIMER,
                f"{crop} is a summer crop here; flowering frost is not a risk.",
            ],
        )
    try:
        climate = ds.resolve_climate()
    except Exception as e:
        return FrostRiskAdvisory(
            ok=False, crop=crop, location=location, applicable=True, window=None,
            n_years=None, p_frost_year=None, mean_frost_days_per_year=None,
            threshold_c=None, climate_source="", notes=[_FROST_DISCLAIMER],
            error=f"could not resolve climate: {type(e).__name__}: {e}",
        )
    mp = getattr(climate, "met_path", "") or ""
    if not mp or not os.path.exists(mp):
        return FrostRiskAdvisory(
            ok=False, crop=crop, location=location, applicable=True, window=None,
            n_years=None, p_frost_year=None, mean_frost_days_per_year=None,
            threshold_c=None, climate_source=climate.source, notes=[_FROST_DISCLAIMER],
            error="no localized SILO .met available - set SILO_USERNAME to fetch real "
            "climate for a frost-risk read-out.",
        )
    r = frost.compute_frost_risk(mp, window)
    if not r:
        return FrostRiskAdvisory(
            ok=False, crop=crop, location=location, applicable=True, window=None,
            n_years=None, p_frost_year=None, mean_frost_days_per_year=None,
            threshold_c=None, climate_source=climate.source, notes=[_FROST_DISCLAIMER],
            error="no in-window climate rows found in the .met.",
        )
    win_str = f"{_MONTHS[window[0]]}-{_MONTHS[window[1]]}"
    return FrostRiskAdvisory(
        ok=True, crop=crop, location=location, applicable=True, window=win_str,
        n_years=r["n_years"], p_frost_year=r["p_frost_year"],
        mean_frost_days_per_year=r["mean_frost_days_per_year"],
        threshold_c=r["threshold_c"], climate_source=climate.source,
        notes=[
            _FROST_DISCLAIMER,
            f"In {r['n_years']} years of SILO climate, {r['p_frost_year'] * 100:.0f}% "
            f"had at least one screen frost (<= {r['threshold_c']:g} C) during "
            f"{win_str} (mean {r['mean_frost_days_per_year']:g} frost days/yr in the "
            "window).",
            "Frost risk depends on cultivar, sowing date and paddock; use this to "
            "compare timing, not as a damage forecast.",
        ],
    )


# ---------------------------------------------------------------------------
# Honesty notes (small pure helpers used by run_scenario)
# ---------------------------------------------------------------------------
def _localization_note(assumptions: Assumptions) -> str:
    """One-line honest status of how localized this run is (climate + soil)."""
    if "SILO" in (assumptions.climate_source or ""):
        return (
            "Climate is REAL SILO data for the point. Soil + management were read back "
            "from the model, so they equal what ran: the soil is a real characterised "
            "Australian Vertosol shipped with the example (reasonable for the Darling "
            "Downs) but NOT yet the APSoil profile nearest your specific paddock."
        )
    return (
        "Climate is the example's own (NOT localized - see the climate note). Soil + "
        "management were read back from the model; the soil is a real characterised "
        "Australian Vertosol but not paddock-specific."
    )


def _year_coverage_notes(results: Any, distribution: Any) -> list[str]:
    """Flag when the row count is NOT a clean set of independent climate years (a
    factorial), or when the climate-year count can't be verified."""
    notes: list[str] = []
    years = _distinct_years(results)
    if years is not None:
        if years < distribution.n_years:
            notes.append(
                f"CAUTION: the {distribution.n_years} yield rows span only {years} "
                "distinct climate years - this example is a factorial (e.g. multiple "
                "sowing times), so the distribution mixes a management factor with "
                "climate variability rather than being a clean climate-year decile set."
            )
        if years < 10:
            notes.append(
                f"CAUTION: only {years} distinct climate years - treat the deciles as "
                "indicative, not a stable long-run distribution."
            )
    elif hasattr(results, "columns"):
        notes.append(
            "Note: distinct climate years could not be verified (no date column in the "
            "results), so the factorial-vs-clean-series check was skipped."
        )
    return notes
