"""The grain-yield domain-pack tools (3) + the run orchestration.

The model sees three grain tools (the general primitives live in server.py):
  1. check_answerability(question)          -- biophysical-scope gate
  2. list_capabilities()                    -- what APSIM can / cannot do
  3. run_scenario(crop, location...)        -- run APSIM -> P10/P50/P90 yield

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
from .models import (
    Assumptions,
    Capabilities,
    Reliability,
    ScopeResult,
    SimulationResult,
)
from .scope import capabilities as _capabilities
from .scope import classify_question

from .crops import (
    COMMERCIAL_FACTOR,
    DEFAULT_CULTIVAR,
    DEFAULT_FERTILISER_N_KG_HA,
    DEFAULT_INITIAL_N_KG_HA,
    DEFAULT_INITIAL_SOIL_WATER,
    DEFAULT_SOWING_WINDOW,
    REALISTIC_N_KG_HA,
    SUPPORTED_CROPS,
    _MANAGEMENT,
    build_assumptions,
    sowing_window_for,
)
from .engine import (
    build_model as _build_model,
    distinct_years as _distinct_years,
    extract_growth as _extract_growth,
    extract_phenology as _extract_phenology,
    extract_yield_values as _extract_yield_values,
    localize as _localize,
    localize_soil as _localize_soil,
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


def _validate_latlon(lat: Optional[float], lon: Optional[float]) -> Optional[str]:
    """Return an error string if lat/lon are unusable, else None. Both None is fine (the
    curated Darling Downs default); one-without-the-other or out-of-range is rejected so
    a typo fails cleanly instead of firing a cryptic network error."""
    if (lat is None) != (lon is None):
        return "provide BOTH lat and lon, or neither (neither = the curated Darling Downs)"
    if lat is not None and not (-90.0 <= lat <= 90.0):
        return f"latitude {lat} is out of range (must be -90 to 90)"
    if lon is not None and not (-180.0 <= lon <= 180.0):
        return f"longitude {lon} is out of range (must be -180 to 180)"
    return None


def _humanize_engine_error(raw: str) -> str:
    """Map known APSIM/engine failure signatures to an actionable, non-cryptic message.
    Falls back to the trimmed raw text for anything unrecognised (never hides the cause)."""
    low = raw.lower()
    # Engine not set up on this device: ensure_engine raised an already-actionable,
    # cross-platform setup message — surface it cleanly (strip the "ExcType: " prefix).
    if "registration.apsim.info" in low or "engine binding (apsimngpy)" in low:
        head, sep, tail = raw.partition(": ")
        return (tail if sep and head.endswith("Error") else raw).strip()
    if "soil physical node" in low or ("soiltemp" in low and "inconsistent" in low):
        return (
            "the SoilGrids soil profile for this exact point is not self-consistent for "
            "APSIM's soil-temperature model (a known SoilGrids-to-APSIM data-quality issue "
            "affecting a minority of points). No yield is reported. Try a nearby lat/lon - "
            "even ~5-10 km away usually resolves to a clean profile."
        )
    if "timed out" in low or "timeout" in low:
        return (
            "a climate/soil data fetch (NASA POWER / SoilGrids) timed out. No yield is "
            "reported. Retry - the services are occasionally slow - or raise "
            "APSIM_MCP_NET_TIMEOUT."
        )
    return raw.strip()[:400]


# ---------------------------------------------------------------------------
# Public tools (the model sees only these seven)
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


def run_scenario(
    crop: str,
    location: str = "Darling Downs, QLD",
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    sowing_window: Optional[str] = None,
    options: Optional[dict[str, Any]] = None,
) -> SimulationResult:
    """Run APSIM across historical climate years and return a P10/P50/P90 yield
    distribution with all assumptions surfaced. Works for ANY point: pass lat/lon (else
    it defaults to the Darling Downs, the one fully-curated region). Off the Darling
    Downs it uses global climate (NASA POWER) + soil (SoilGrids) and flags that the
    management defaults are NOT localized. Fail-closed: any error/empty -> ok=False."""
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
    latlon_err = _validate_latlon(lat, lon)
    if latlon_err:
        return _fail_closed(crop, location, None, f"Invalid location: {latlon_err}.")
    # No lat/lon -> the curated Darling Downs profile (example soil, DD management).
    # A lat/lon -> a "global" run (SoilGrids soil, management flagged not-localized).
    curated = lat is None and lon is None
    if curated:
        lat, lon = ds.DARLING_DOWNS_LATLON

    # CALIBRATION (a): default to a realistic agronomic N rate (not the example's high
    # ~160) unless the user set one, for crops that have an N fertiliser lever.
    if (
        "fertiliser_kg_n_ha" not in options
        and _MANAGEMENT.get(crop_l, {}).get("fertiliser_manager")
        and crop_l in REALISTIC_N_KG_HA
    ):
        options["fertiliser_kg_n_ha"] = REALISTIC_N_KG_HA[crop_l]

    # GLOBAL-BY-DESIGN: off the curated Darling Downs, a point needs a sowing window
    # suited to ITS hemisphere, or a bare run sows in the wrong season (the example's
    # own window is southern-hemisphere). Auto-inject a hemisphere-shifted default
    # (northern points get the DD window + 6 months) unless the user supplied one.
    auto_sow: Optional[str] = None
    if not curated and "sowing_window" not in options:
        hemi_sow = sowing_window_for(crop_l, lat)
        if hemi_sow:
            options["sowing_window"] = hemi_sow
            auto_sow = hemi_sow
    # Where the sowing window came from, for the reliability signal: a tool-side hemisphere
    # GUESS (least trustworthy), the user (most), or the shipped example default.
    sow_source = ("hemisphere_guess" if auto_sow
                  else "user" if options.get("sowing_window") else "example_default")

    # Resolve data sources + a BASELINE assumption set BEFORE touching the engine, so
    # that even if the engine later fails we still surface what the run WOULD have used
    # (assumptions are never silently dropped on an engine error).
    try:
        soil = ds.resolve_soil()
        climate = ds.resolve_climate(lat, lon)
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
        loc_notes: list[str] = []
        soil_localized = False
        if not curated:  # global point: SoilGrids soil FIRST (on the pristine model,
            # before weather/clock edits), then flag that management is DD-default.
            soil_note = _localize_soil(model, lat, lon)
            soil_localized = soil_note.startswith("soil localized")  # fetch succeeded
            loc_notes.append(soil_note)
            hemi = "northern" if lat >= 0 else "southern"
            if auto_sow:
                sow_line = (
                    f"Sowing window was AUTO-ADJUSTED for the {hemi} hemisphere "
                    f"(default '{auto_sow}') so the crop sows in the right season; "
                    "confirm it suits the local sowing time, cultivar and agronomy."
                )
            else:
                sow_line = (
                    f"Using your supplied sowing window ({hemi} hemisphere); confirm "
                    "it matches the local season."
                )
            loc_notes.append(
                "OUTSIDE the curated Darling Downs region: soil is SoilGrids for this "
                "point, but cultivar, N and the calibration (realistic-N default, "
                "commercial factor) remain Darling-Downs-derived and are NOT localized. "
                + sow_line
            )
        loc_notes += _localize(model, climate)  # swap in real climate + align clock
        applied, skipped = _apply_overrides(model, crop_l, options)
        applied = loc_notes + applied
        # Read the ACTUAL soil + management + starting water back from the (possibly
        # edited) model so the reported assumptions equal what ran (refine baseline).
        soil = _soil_resolution_from_model(model, localized=soil_localized) or soil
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
            crop, location, assumptions,
            f"APSIM run failed: {_humanize_engine_error(f'{type(e).__name__}: {e}')}",
        )

    if distribution is None:
        return _fail_closed(
            crop, location, assumptions,
            "APSIM ran but produced no yield rows (empty results).",
        )

    # CALIBRATION (b): the distribution is water-limited POTENTIAL; derive a rough
    # commercial-paddock estimate (potential x yield-gap factor), reported alongside.
    factor = float(options.get("commercial_factor", COMMERCIAL_FACTOR))
    factor = min(max(factor, 0.1), 1.0)  # sanity clamp
    commercial_estimate = {
        "factor": factor,
        "p10": round(distribution.p10 * factor, 3),
        "p50": round(distribution.p50 * factor, 3),
        "p90": round(distribution.p90 * factor, 3),
        "unit": distribution.unit,
        "basis": (
            f"rough commercial-paddock estimate = APSIM potential x {factor}. APSIM "
            "yields are well-managed, water-limited POTENTIAL with no pest/disease/weed "
            "losses, which run ~20-50% above commercial paddocks (yield gap; Hochman & "
            "Horan 2018). A first-order adjustment, NOT a paddock forecast."
        ),
    }
    calibration_note = (
        f"TWO figures: (1) APSIM 'potential' P50 {distribution.p50} {distribution.unit} "
        f"(well-managed, no biotic losses); (2) a rough 'commercial' estimate P50 "
        f"{commercial_estimate['p50']} {distribution.unit} (potential x {factor}). For a "
        "grower, the commercial estimate is closer to a paddock; both are model insight, "
        "not a forecast. Default N was set to a realistic agronomic rate (not the "
        "example's ~160 kg); pass options.fertiliser_kg_n_ha / commercial_factor to change."
    )

    reliability = _assess_reliability(
        curated=curated, climate=climate, soil_localized=soil_localized,
        distribution=distribution, results=results, sow_source=sow_source,
        assumptions=assumptions, commercial_factor=factor,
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
        commercial_estimate=commercial_estimate,
        reliability=reliability,
        growth=_extract_growth(results, crop_l),
        notes=[
            "Yields are model estimates across climate years, framed as insight not "
            "prescription. An agronomist must interpret them.",
            calibration_note,
            _localization_note(climate, curated, soil_localized),
            (
                "Overrides applied: " + "; ".join(applied)
                if applied
                else "No user overrides applied; ran the example's shipped management."
            ),
        ]
        + ([f"Overrides NOT applied: {'; '.join(skipped)}"] if skipped else [])
        + _year_coverage_notes(results, distribution, climate, crop_l),
    )


# ---------------------------------------------------------------------------
# Honesty notes (small pure helpers used by run_scenario)
# ---------------------------------------------------------------------------
def _assess_reliability(
    *, curated: bool, climate: Any, soil_localized: bool, distribution: Any, results: Any,
    sow_source: str, assumptions: Assumptions, commercial_factor: float,
) -> Reliability:
    """Structured trust signal: an overall level plus every assumption with a confidence
    and a STEER hint (what the agent should confirm with the grower). Starts at 'high' and
    downgrades on each weak assumption. This is the thin-connector posture made explicit -
    the tool bakes in NO local agronomy; it reports how much to trust what it assumed so
    the agent + grower supply the rest."""
    kind = getattr(climate, "kind", "") or ""
    avail = _available_climate_years(climate)
    n = distribution.n_years
    est = (n / avail) if avail else None
    distinct = _distinct_years(results)
    factorial = distinct is not None and distinct < n
    dkind = ("factorial" if factorial
             else "survivor_subset" if (est is not None and est < 0.7)
             else "clean_series")

    _rank = {"high": 2, "medium": 1, "low": 0}
    level = "high"
    reasons: list[str] = []

    def down(to: str, why: str) -> None:
        nonlocal level
        if _rank[to] < _rank[level]:
            level = to
        reasons.append(why)

    if kind == "silo":
        clim = ("high", "real SILO climate for the point", "")
    elif kind == "nasa":
        clim = ("medium", "real NASA POWER reanalysis for the point (global, from 1984)", "")
    else:
        clim = ("low", "the example's own climate - NOT localized",
                "set SILO_USERNAME, or pass lat/lon for NASA POWER")
        down("low", "climate is not localized")

    if curated:
        soil = ("medium", "a real characterised Darling Downs Vertosol from the example "
                "(not your paddock)", "supply local soil for a specific paddock")
    elif soil_localized:
        soil = ("medium", "a SoilGrids global-grid profile for this point (coarse; not "
                "your paddock)", "confirm against local soil data if available")
    else:
        soil = ("low", "SoilGrids fetch FAILED - ran on the example's Australian soil, NOT "
                "this location", "re-run (often transient) or try a lat/lon a few km away")
        down("low", "soil is not localized (SoilGrids fetch failed)")

    if sow_source == "user":
        sow = ("high", "set explicitly for this run", "")
    elif sow_source == "example_default":
        sow = ("medium", "the shipped Darling Downs example window",
               "confirm the local planting window with the grower")
    else:  # hemisphere_guess
        sow = ("low", "a generic +6-month hemisphere shift off the example - NOT validated "
               "against this location's real planting calendar",
               "ask the grower when they normally plant and pass options.sowing_window")
        down("medium", "sowing window is an unvalidated hemisphere guess")

    if curated:
        mgmt_conf = "medium"
        mgmt_basis = "the example's Darling Downs management (an agronomist should confirm)"
        mgmt_steer = "confirm cultivar and N rate with a local agronomist"
    else:
        mgmt_conf = "low"
        mgmt_basis = "Darling-Downs-derived, NOT localized to this region"
        mgmt_steer = ("ask the grower their variety and fertiliser practice; pass "
                      "options.cultivar / options.fertiliser_kg_n_ha")
        down("medium", "cultivar/N are Darling-Downs-derived, not localized")

    if est is not None and est < 0.5:
        down("low", f"crop established in only {n} of ~{avail} years - management likely "
             "doesn't suit this location/season")
    elif est is not None and est < 0.7:
        down("medium", f"crop established in only {n} of ~{avail} years - the low "
             "percentiles understate downside")
    if factorial:
        down("medium", "the distribution is a time-of-sowing factorial, not a clean "
             "climate-year series")

    assumptions_list = [
        {"factor": "climate", "assumed": assumptions.climate_source,
         "confidence": clim[0], "basis": clim[1], "steer": clim[2]},
        {"factor": "soil", "assumed": assumptions.soil_source,
         "confidence": soil[0], "basis": soil[1], "steer": soil[2]},
        {"factor": "sowing_window", "assumed": assumptions.sowing_window,
         "confidence": sow[0], "basis": sow[1], "steer": sow[2]},
        {"factor": "cultivar", "assumed": assumptions.cultivar,
         "confidence": mgmt_conf, "basis": mgmt_basis, "steer": mgmt_steer},
        {"factor": "fertiliser_kg_n_ha", "assumed": assumptions.fertiliser_kg_n_ha,
         "confidence": mgmt_conf, "basis": mgmt_basis, "steer": mgmt_steer},
        {"factor": "commercial_factor", "assumed": commercial_factor, "confidence": "medium",
         "basis": "a single global yield-gap factor (Darling-Downs-calibrated); the real "
         "gap varies a lot by production system",
         "steer": "tune options.commercial_factor for the local system"},
    ]
    summary = {
        "high": "Curated run on real climate; management is the validated example. Model "
                "insight, not advice.",
        "medium": "Real localized climate + soil, but MANAGEMENT (sowing/cultivar/N) is "
                  "Darling-Downs-derived - have the grower confirm the local planting "
                  "window and variety.",
        "low": "Low confidence: " + "; ".join(reasons[:2]) + ". Indicative only - steer the "
               "grower to supply local inputs.",
    }[level]
    return Reliability(
        level=level, summary=summary, distribution_kind=dkind,
        established_years=n, available_years=avail, assumptions=assumptions_list,
    )


def _localization_note(climate: Any, curated: bool, soil_localized: bool) -> str:
    """One-line honest status of how localized this run is (climate + soil), correct for
    the curated Darling Downs AND any global point. Driven by the ACTUAL climate source
    and whether a SoilGrids soil was attached - never assumes Australian data."""
    kind = getattr(climate, "kind", "") or ""
    if kind == "silo":
        clim = "Climate is REAL SILO data for the point."
    elif kind == "nasa":
        clim = "Climate is REAL NASA POWER data for the point."
    else:
        clim = "Climate is the example's own (NOT localized - see the climate note)."
    if curated:
        soil = (
            " Soil + management were read back from the model so they equal what ran: a "
            "real characterised Australian Vertosol shipped with the example (reasonable "
            "for the Darling Downs) but NOT yet the APSoil profile nearest your paddock."
        )
    elif soil_localized:
        soil = (
            " Soil is a SoilGrids/ISRIC profile for THIS point (read back from the "
            "model); cultivar, N and calibration remain Darling-Downs-derived (flagged "
            "above), not localized."
        )
    else:
        soil = (
            " SoilGrids fetch failed, so the run kept the example's Australian Vertosol "
            "- NOT localized to this point; treat the soil as indicative only."
        )
    return clim + soil


def _available_climate_years(climate: Any) -> Optional[int]:
    """Years in the climate record (e.g. 'years=1984-2024' -> 41), for an establishment-
    rate check. None if it can't be parsed."""
    try:
        parts = [int(p) for p in (getattr(climate, "years", "") or "").replace("/", "-")
                 .split("-") if p.strip().isdigit()]
        if len(parts) >= 2 and parts[1] >= parts[0]:
            return parts[1] - parts[0] + 1
    except Exception:
        pass
    return None


def _year_coverage_notes(
    results: Any, distribution: Any, climate: Any = None, crop: str = ""
) -> list[str]:
    """Flag when the row count is NOT a clean set of independent climate years (a
    factorial), when the climate-year count can't be verified, or when the crop reached
    harvest in fewer years than were available (an establishment/season problem, which
    also means the reported deciles cover only the survivor years)."""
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
    # Establishment / survivorship. Harvested years below the available record means the
    # crop failed to establish or mature in the rest - AND the reported deciles cover only
    # the survivor years, so the low percentiles understate true downside. Two bands so we
    # catch the middle (~50-70%) too, where a naive P10 looks safe but isn't. Crop-aware:
    # the winter-kill/spring hint is wheat-specific, not applied to summer crops.
    avail = _available_climate_years(climate)
    n = distribution.n_years
    if avail and (years is None or years >= n):
        rate = n / avail
        if rate < 0.5 and n < avail - 2:
            hint = (
                " In cold-winter regions autumn-sown wheat can winter-kill - try a SPRING "
                "sowing_window." if crop.lower().strip() == "wheat" else ""
            )
            notes.append(
                f"CAUTION: the crop reached harvest in only {n} of ~{avail} available "
                "climate years - it failed to establish or mature in most. Likely causes: "
                "the SOWING WINDOW does not suit this location/season, or the crop is badly "
                "water-limited here (APSIM runs RAINFED - irrigated systems yield far "
                f"more).{hint} The reported deciles cover ONLY the years that established, "
                "so the low percentiles UNDERSTATE the true downside. Set "
                "options.sowing_window for the local season; treat this yield as low-confidence."
            )
        elif rate < 0.7:
            notes.append(
                f"NOTE: the crop established in only {n} of ~{avail} climate years "
                f"(~{round(rate * 100)}%); the distribution covers only harvested years, so "
                "the low percentiles (P10) understate downside from establishment failures. "
                "Check that the sowing window suits this location's season."
            )
    return notes
