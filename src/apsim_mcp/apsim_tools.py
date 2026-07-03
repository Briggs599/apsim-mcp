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

# DEFAULTS are the simulation configuration surfaced to the user. They are NOT
# recommendations. Cultivar / sowing / fertiliser now match the shipped APSIM
# 2026.7 example for each crop (confirmed via inspect_model_parameters), so the
# assumptions we report equal what the model actually runs. run_scenario ALSO
# reads management back from the model, so these are the fallback when read-back
# is unavailable. An agronomist still owns whether they suit the Darling Downs.
DEFAULT_CULTIVAR = {
    "sorghum": "Buster (APSIM example default; agronomist to confirm)",
    "wheat": "Hartog (APSIM example default; agronomist to confirm)",
    "chickpea": "Amethyst (APSIM example default; agronomist to confirm)",
}
DEFAULT_SOWING_WINDOW = {
    "sorghum": "1-nov to 10-jan (APSIM example window; agronomist to confirm)",
    "wheat": "1-may to 10-jul (APSIM example window; agronomist to confirm)",
    "chickpea": "25-Apr (APSIM example fixed date; agronomist to confirm)",
}
# Per-crop N applied at sowing in the shipped example (kg N/ha). Chickpea is a
# legume — the example has no N fertiliser manager, so 0.
DEFAULT_FERTILISER_N_KG_HA = {"sorghum": 160.0, "wheat": 160.0, "chickpea": 0.0}
DEFAULT_INITIAL_SOIL_WATER = "as shipped in the APSIM example (VERIFY: not yet read/edited)"
DEFAULT_INITIAL_N_KG_HA = None  # VERIFY: example's initial mineral N not yet read

# Per-crop management levers, discovered from the APSIM 2026.7 examples via
# inspect_model_parameters. Manager + parameter NAMES are example-specific, so
# this map is what lets _apply_overrides edit the right node and _read_management
# report what actually ran. sowing_date is a tuple: 2 items = (start, end) window,
# 1 item = single fixed date. fertiliser_manager=None => legume, no N lever.
_MANAGEMENT: dict[str, dict[str, Any]] = {
    "sorghum": {
        "sowing_manager": "SowingRule",
        "cultivar_param": "CultivarName",
        "sowing_date": ("StartDate", "EndDate"),
        "density_param": "Density",
        "fertiliser_manager": "Fertilise at sowing",
        "fertiliser_amount_param": "Amount",
    },
    "wheat": {
        "sowing_manager": "Sow using a variable rule",
        "cultivar_param": "CultivarName",
        "sowing_date": ("StartDate", "EndDate"),
        "density_param": "Population",
        "fertiliser_manager": "Fertilise at sowing",
        "fertiliser_amount_param": "Amount",
    },
    "chickpea": {
        "sowing_manager": "Sowing",
        "cultivar_param": "CultivarName",
        "sowing_date": ("SowDate",),
        "density_param": "Population",
        "fertiliser_manager": None,
        "fertiliser_amount_param": None,
    },
}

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
    fertiliser_kg_n_ha: Optional[float] = None,
) -> Assumptions:
    """Assemble the full assumption set from resolved sources + defaults. Scalar
    args (cultivar/sowing_window/fertiliser) override the per-crop example
    default; run_scenario passes read-back-from-model values so the assumptions
    equal what actually ran."""
    crop_l = crop.lower().strip()
    if fertiliser_kg_n_ha is None:
        fertiliser_kg_n_ha = DEFAULT_FERTILISER_N_KG_HA.get(crop_l, 0.0)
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
    ApsimModel('<Crop>') copies the shipped …/Examples/<Crop>.apsimx (which carries
    its own multi-year weather). _localize then swaps in the real SILO climate."""
    import os

    _ensure_engine()  # chdir to workdir + set bin path BEFORE importing apsimNGpy
    from apsimNGpy.core.apsim import ApsimModel

    example = _CROP_EXAMPLE[crop.lower().strip()]
    out_path = os.path.join(_workdir(), f"{example}_run.apsimx")
    return ApsimModel(example, out_path=out_path)


def _localize(model: Any, climate: ds.ClimateResolution) -> list[str]:
    """Swap the example's weather for the real localized SILO .met and align the
    Clock to its window, so every crop runs the SAME real climate years (DECISIONS
    D3). No-op (returns []) when the climate wasn't localized (met_path is the
    example default or missing). Returns human-readable 'applied' notes."""
    import os

    mp = getattr(climate, "met_path", "") or ""
    if not mp or not os.path.exists(mp):
        return []  # example default weather; nothing to swap
    model.replace_met_file(weather_file=mp)
    notes = [f"climate localized to SILO .met ({climate.years})"]
    try:
        start_y, end_y = climate.years.split("-")[:2]
        for clock in [str(c) for c in model.inspect_model("Models.Clock", fullpath=False)]:
            model.edit_model(
                model_type="Models.Clock", model_name=clock,
                Start=f"{start_y}-01-01", End=f"{end_y}-12-31",
            )
    except Exception as e:  # met still attached; clock stays at the example's range
        notes.append(
            f"CAUTION: real SILO weather was attached but the Clock could NOT be "
            f"aligned to {climate.years} ({type(e).__name__}) - the run may use the "
            "example's original year range, so the distribution's climate window is "
            "uncertain."
        )
    return notes


def _apply_overrides(
    model: Any, crop: str, options: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Apply ONLY user-provided options to the example's management, via the
    per-crop lever map. Returns (applied, skipped) human-readable notes so
    run_scenario can tell the user exactly what took effect. Anything not
    provided runs as the example ships. Weather/soil localization (SILO/ASRIS)
    and initial water/N editing are later increments.

    Levers wired now: fertiliser N rate, cultivar, plant population/density.
    """
    lev = _MANAGEMENT.get(crop.lower().strip(), {})
    applied: list[str] = []
    skipped: list[str] = []
    if not lev:
        return applied, skipped

    # Fertiliser N rate (kg N/ha)
    fert = options.get("fertiliser_kg_n_ha")
    if fert is not None:
        fm = lev.get("fertiliser_manager")
        if fm:
            model.edit_model(
                model_type="Models.Manager", model_name=fm,
                **{lev["fertiliser_amount_param"]: float(fert)},
            )
            applied.append(f"fertiliser N rate = {float(fert):g} kg/ha")
        else:
            skipped.append(
                f"fertiliser N ignored: {crop} is a legume and the example has "
                "no N fertiliser manager"
            )

    # Cultivar (best-effort: must be a valid cultivar for the crop, else the run
    # fails and we fail-closed honestly)
    cult = options.get("cultivar")
    if cult:
        try:
            model.edit_model(
                model_type="Models.Manager", model_name=lev["sowing_manager"],
                **{lev["cultivar_param"]: str(cult)},
            )
            applied.append(f"cultivar = {cult}")
        except Exception as e:  # pragma: no cover - engine-specific
            skipped.append(f"cultivar '{cult}' not applied ({type(e).__name__})")

    # Plant population / density
    pop = options.get("population")
    if pop is not None and lev.get("density_param"):
        try:
            model.edit_model(
                model_type="Models.Manager", model_name=lev["sowing_manager"],
                **{lev["density_param"]: float(pop)},
            )
            applied.append(f"{lev['density_param'].lower()} = {float(pop):g}")
        except Exception as e:  # pragma: no cover - engine-specific
            skipped.append(f"population not applied ({type(e).__name__})")

    # Sowing window / date (affects EVERY season). Accept "1-sep to 30-sep" (a
    # window) or a single "25-apr" (fixed-date crops), applied to the crop's sowing
    # manager. If the window is often too dry/cold to meet the sowing criteria, the
    # run establishes in fewer years -> a smaller n_years, which is itself a signal.
    sw = options.get("sowing_window")
    if sw:
        import re as _re

        parts = [p.strip() for p in _re.split(r"\s+to\s+|\.\.|,", str(sw)) if p.strip()]
        looks_date = bool(parts) and all(
            _re.match(r"^\d{1,2}[-/](?:[A-Za-z]{3,}|\d{1,2})$", p) for p in parts
        )
        keys = lev.get("sowing_date", ())
        if not looks_date:
            skipped.append(
                f"sowing window '{sw}' not applied (use dates like '1-sep to 30-sep' "
                "or a single '25-apr')"
            )
        elif len(keys) == 2 and len(parts) >= 2:
            try:
                model.edit_model(
                    model_type="Models.Manager", model_name=lev["sowing_manager"],
                    **{keys[0]: parts[0], keys[1]: parts[1]},
                )
                applied.append(f"sowing window = {parts[0]} to {parts[1]}")
            except Exception as e:  # pragma: no cover - engine-specific
                skipped.append(f"sowing window not applied ({type(e).__name__})")
        elif len(keys) == 1:
            try:
                model.edit_model(
                    model_type="Models.Manager", model_name=lev["sowing_manager"],
                    **{keys[0]: parts[0]},
                )
                applied.append(f"sowing date = {parts[0]}")
            except Exception as e:  # pragma: no cover - engine-specific
                skipped.append(f"sowing date not applied ({type(e).__name__})")
        else:
            skipped.append(f"sowing window '{sw}' did not match this crop's sowing rule")

    # Initial water / N: NOT applied. In a continuous multi-year run they only affect
    # season 1 (the water + N balance carries over after that), so overriding them
    # barely moves the distribution; run_scenario reports the actual season-1 start.
    for key, label in (
        ("initial_soil_water", "initial soil water"),
        ("initial_nitrogen_kg_ha", "initial mineral N"),
    ):
        if options.get(key) is not None:
            skipped.append(
                f"{label} override not applied: in a continuous run it only affects "
                "season 1 and washes out; the season-1 start is reported instead"
            )
    return applied, skipped


def _read_management(model: Any, crop: str) -> dict[str, Any]:
    """Read the ACTUAL management the model will run (after any overrides), so the
    reported assumptions equal reality. Read-only and fully defensive: returns {}
    on any failure and the caller falls back to the per-crop defaults."""
    lev = _MANAGEMENT.get(crop.lower().strip())
    if not lev:
        return {}

    def _params(manager_name: str) -> dict[str, Any]:
        res = model.inspect_model_parameters("Models.Manager", manager_name)
        return res.get("Parameters", res) if isinstance(res, dict) else {}

    out: dict[str, Any] = {}
    try:
        sp = _params(lev["sowing_manager"])
        cult = sp.get(lev["cultivar_param"])
        if cult:
            out["cultivar"] = str(cult)
        dates = [sp.get(k) for k in lev.get("sowing_date", ()) if sp.get(k)]
        if len(dates) == 2:
            out["sowing_window"] = f"{dates[0]} to {dates[1]}"
        elif len(dates) == 1:
            out["sowing_window"] = str(dates[0])
    except Exception:
        pass

    fm = lev.get("fertiliser_manager")
    if fm:
        try:
            fp = _params(fm)
            amt = fp.get(lev["fertiliser_amount_param"])
            if amt is not None:
                out["fertiliser_kg_n_ha"] = float(amt)
            if fp.get("FertiliserType"):
                out["fertiliser_type"] = str(fp.get("FertiliserType"))
        except Exception:
            pass
    else:
        out["fertiliser_kg_n_ha"] = 0.0  # legume: no N applied
    return out


def _read_soil(model: Any) -> dict[str, Any]:
    """Read the actual soil profile the model uses (name + plant-available water
    capacity), so the reported soil assumption equals reality. The examples ship
    real characterised Australian Vertosols (e.g. Hermitage 'HRS', Bongeen 'Black
    Vertosol-Mywybilla'), which are reasonable for the Darling Downs; APSoil
    nearest-paddock selection is the upgrade. Defensive: returns {} on failure."""
    out: dict[str, Any] = {}
    try:
        names = [str(x) for x in model.inspect_model("Models.Soils.Soil", fullpath=False)]
        if names:
            out["series"] = names[0]
    except Exception:
        pass
    try:
        p = model.inspect_model_parameters("Models.Soils.Physical", "Physical")
        pp = p.get("Parameters", p) if isinstance(p, dict) else {}
        dul, ll, th = pp.get("DUL"), pp.get("LL15"), pp.get("Thickness")
        if dul and ll and th:
            pawc = sum(
                (float(d) - float(l)) * float(t) for d, l, t in zip(dul, ll, th)
            )
            out["pawc_mm"] = round(pawc)
    except Exception:
        pass
    return out


def _read_initial_water(model: Any) -> Optional[str]:
    """Read the model's starting soil water as a human string (% of PAWC + mm) so
    the assumption is honest. This is the SEASON-1 start of a continuous run (it
    carries over thereafter). Defensive: returns None on failure."""
    try:
        w = model.inspect_model_parameters("Models.Soils.Water", "Water")
        wp = w.get("Parameters", w) if isinstance(w, dict) else {}
        ff = wp.get("FractionFull")
        if ff is None:
            return None
        s = f"{float(ff) * 100:.0f}% of plant-available water capacity (season-1 start)"
        paw = wp.get("InitialPAWmm")
        if paw is not None:
            s += f", ~{float(paw):.0f} mm plant-available"
        return s
    except Exception:
        return None


def _soil_resolution_from_model(model: Any) -> Optional[ds.SoilResolution]:
    """Build a SoilResolution from the model's ACTUAL soil (read-back). None if the
    soil can't be read (caller keeps the resolve_soil() placeholder)."""
    rb = _read_soil(model)
    series = rb.get("series")
    if not series:
        return None
    pawc = rb.get("pawc_mm")
    return ds.SoilResolution(
        series=series + (f" (PAWC ~{pawc} mm)" if pawc else ""),
        source="APSIM example profile (characterised Australian Vertosol)",
        distance_km=None,
        note=(
            "Real characterised profile shipped with the example (reasonable for "
            "the Darling Downs); NOT yet selected as the APSoil profile nearest to "
            "your paddock - that proximity selection is the upgrade."
        ),
        handle=None,
    )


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
        cols = list(results.columns)
        if col not in cols:
            # A populated result set that lacks the expected column is a real
            # problem (e.g. the APSIM report changed), NOT an empty run -- raise so
            # the caller fail-closes with a clear message instead of silently
            # reporting "no yield rows".
            if len(results) > 0:
                raise ValueError(
                    f"expected yield column '{col}' not found for {crop}; the "
                    f"results have columns {cols}"
                )
            return []
        return [float(v) * mult for v in results[col].tolist()]
    return list(results)  # list path: already t/ha


def _distinct_years(results: Any) -> Optional[int]:
    """Count distinct calendar years in the results (from Clock.Today). Used to
    tell a clean climate-year series (rows == years, e.g. sorghum 96y) from a
    factorial where several rows share a year (chickpea: 12 rows / 4 years).
    Returns None if the engine results lack a date column (e.g. test lists)."""
    if not hasattr(results, "columns") or "Clock.Today" not in list(
        getattr(results, "columns", [])
    ):
        return None
    try:
        return len({str(x)[:4] for x in results["Clock.Today"].tolist()})
    except Exception:
        return None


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
    soil = ds.resolve_soil()
    climate = ds.resolve_climate()
    assumptions = build_assumptions(crop, soil, climate, sowing_window=sowing_window)
    notes.append(
        "These are the assumptions a run would use, matching the shipped APSIM "
        "example's management; an agronomist should confirm cultivar, sowing "
        "window, fertiliser, and initial soil water/N for the Darling Downs."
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
    if sowing_window is not None:  # the explicit param is an override too
        options.setdefault("sowing_window", sowing_window)
    crop_l = crop.lower().strip()
    if crop_l not in SUPPORTED_CROPS:
        return _fail_closed(
            crop, location, None,
            f"Unsupported crop '{crop}'. Supported: "
            f"{', '.join(sorted(SUPPORTED_CROPS))}.",
        )

    # Resolve data sources + a BASELINE assumption set BEFORE touching the engine,
    # so that even if the engine later fails we still surface what the run WOULD
    # have used (assumptions are never silently dropped on an engine error).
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

    # Honesty check: does the row count reflect independent climate years, or a
    # factorial (several rows per year)? Chickpea's example is a 4-year x 3-sowing
    # time-of-sowing design -> 12 rows / 4 years, which is NOT a clean decile set.
    year_notes: list[str] = []
    years = _distinct_years(results)
    if years is not None:
        if years < distribution.n_years:
            year_notes.append(
                f"CAUTION: the {distribution.n_years} yield rows span only {years} "
                "distinct climate years - this example is a factorial (e.g. multiple "
                "sowing times), so the distribution mixes a management factor with "
                "climate variability rather than being a clean climate-year decile set."
            )
        if years < 10:
            year_notes.append(
                f"CAUTION: only {years} distinct climate years - treat the deciles as "
                "indicative, not a stable long-run distribution."
            )
    elif hasattr(results, "columns"):
        # Engine results but no date column: the factorial-honesty check couldn't run.
        year_notes.append(
            "Note: distinct climate years could not be verified (no date column in "
            "the results), so the factorial-vs-clean-series check was skipped."
        )

    # Honest, current localization status (climate can now be real SILO; soil is
    # still the example's until ASRIS/APSoil is wired).
    climate_localized = "SILO" in (assumptions.climate_source or "")
    if climate_localized:
        localization_note = (
            "Climate is REAL SILO data for the point. Soil + management were read "
            "back from the model, so they equal what ran: the soil is a real "
            "characterised Australian Vertosol shipped with the example (reasonable "
            "for the Darling Downs) but NOT yet the APSoil profile nearest your "
            "specific paddock."
        )
    else:
        localization_note = (
            "Climate is the example's own (NOT localized - see the climate note). "
            "Soil + management were read back from the model; the soil is a real "
            "characterised Australian Vertosol but not paddock-specific."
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
            localization_note,
            (
                "Overrides applied: " + "; ".join(applied)
                if applied
                else "No user overrides applied; ran the example's shipped "
                "management."
            ),
        ]
        + ([f"Overrides NOT applied: {'; '.join(skipped)}"] if skipped else [])
        + year_notes,
    )
