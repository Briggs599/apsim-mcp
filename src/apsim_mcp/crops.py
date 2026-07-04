"""Per-crop catalog + assumption assembly (pure; stdlib only).

Single source of truth for everything we know per supported crop — the bundled
example name, the yield column, the management levers, and the surfaced defaults —
plus ``build_assumptions`` which assembles the reported assumption set. Kept pure
(no apsimNGpy) so it imports and tests without the engine. Adding a crop = add its
entry to each map here (and nothing else needs per-crop data).
"""

from __future__ import annotations

from typing import Any, Optional

from . import data_sources as ds
from .models import Assumptions

SUPPORTED_CROPS = {"sorghum", "wheat", "chickpea"}

# DEFAULTS are the simulation configuration surfaced to the user. They are NOT
# recommendations. Cultivar / sowing / fertiliser match the shipped APSIM 2026.7
# example for each crop (confirmed via inspect_model_parameters). run_scenario reads
# these back from the model at run time, so these are the FALLBACK when read-back is
# unavailable. An agronomist still owns whether they suit the Darling Downs.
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

# Raw southern-hemisphere sowing dates (the Darling Downs / APSIM-example profile).
# sowing_window_for() derives a hemisphere-appropriate default from these: for a
# NORTHERN-hemisphere point it shifts them +6 months so a bare global run sows in the
# right local season (S-hemisphere winter May → N-hemisphere winter Nov; S summer Nov →
# N summer May). Values mirror DEFAULT_SOWING_WINDOW; second item None = single date.
_SOUTHERN_SOWING = {
    "sorghum": ("1-nov", "10-jan"),
    "wheat": ("1-may", "10-jul"),
    "chickpea": ("25-apr", None),
}
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _shift_date(date_str: str, months: int) -> str:
    """Shift a 'D-mon' date by whole months, day preserved. Returns the input unchanged
    if it doesn't parse or months == 0 (so a bad string degrades, never raises)."""
    if not months:
        return date_str
    parts = date_str.strip().split("-")
    if len(parts) != 2:
        return date_str
    day, mon = parts[0], parts[1].strip().lower()[:3]
    if mon not in _MONTHS:
        return date_str
    return f"{day}-{_MONTHS[(_MONTHS.index(mon) + months) % 12]}"


def sowing_window_for(crop: str, lat: Optional[float]) -> Optional[str]:
    """Hemisphere-appropriate default sowing window as a 'start to end' (or single-date)
    string. The stored dates are southern-hemisphere (the Darling Downs profile); for a
    northern point (lat >= 0) they shift +6 months so the crop sows in the correct local
    season. lat=None → southern (the curated default). Returns None for an unknown crop.
    Still an example-derived default an agronomist must confirm for a specific region."""
    raw = _SOUTHERN_SOWING.get(crop.lower().strip())
    if raw is None:
        return None
    shift = 6 if (lat is not None and lat >= 0) else 0
    start = _shift_date(raw[0], shift)
    if raw[1] is None:
        return start
    return f"{start} to {_shift_date(raw[1], shift)}"
# Per-crop N applied at sowing in the shipped example (kg N/ha). Chickpea is a
# legume — the example has no N fertiliser manager, so 0.
DEFAULT_FERTILISER_N_KG_HA = {"sorghum": 160.0, "wheat": 160.0, "chickpea": 0.0}

# CALIBRATION (a): the shipped example applies ~160 kg N — high, which inflates
# yields. These are realistic APPLIED-N defaults near the agronomic optimum for
# Darling Downs Vertosols: wheat yield response plateaus ~80 kg N/ha and sorghum
# responds to ~80 kg N/ha short-fallow (Lester, Birch & Dowling 2010, Crop & Pasture
# Sci 61:24; DAF 2024 ~45 kg N/t wheat). run_scenario applies these by default unless
# the user passes fertiliser_kg_n_ha. Chickpea is a legume (0). Agronomist to confirm.
REALISTIC_N_KG_HA = {"sorghum": 100.0, "wheat": 80.0, "chickpea": 0.0}

# CALIBRATION (b): APSIM yields are WATER-LIMITED POTENTIAL (well-managed, no pest/
# disease/weed losses), which run ~20–50% above commercial paddocks (the yield gap;
# Hochman & Horan 2018, Field Crops Research 228:20 — actual ≈ 50–80% of potential).
# run_scenario reports a rough commercial-scale estimate = potential × this factor,
# ALONGSIDE the potential (never instead of). 0.7 sits mid-range and best fits the DD
# benchmarks across crops (calibrated: wheat commercial P50 ≈ regional 2.1; sorghum ≈
# 4.2 vs median 3.7; chickpea ≈ 2.4 vs 2.2). The gap really varies BY crop — a per-crop
# factor is a future refinement. A first-order adjustment, configurable via
# options["commercial_factor"]; an agronomist should confirm.
COMMERCIAL_FACTOR = 0.7
# Fallback when the season-1 soil water can't be read back (run_scenario reads the
# real value from the model via readback._read_initial_water).
DEFAULT_INITIAL_SOIL_WATER = "as configured in the example (season-1 start read at run time)"
DEFAULT_INITIAL_N_KG_HA = None  # initial mineral N is not read back yet (see DECISIONS D5)

# Per-crop management levers, discovered from the APSIM 2026.7 examples via
# inspect_model_parameters. Manager + parameter NAMES are example-specific, so this
# map is what lets overrides edit the right node and readback report what actually
# ran. sowing_date is a tuple: 2 items = (start, end) window, 1 item = single fixed
# date. fertiliser_manager=None => legume, no N lever.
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

# Per-crop yield source: (results column, multiplier -> t/ha). APSIM biomass .Wt is
# g/m² and 1 g/m² = 0.01 t/ha. CONFIRMED against the APSIM 2026.7 examples:
#   sorghum  -> Sorghum.Grain.Wt
#   wheat    -> Wheat.Grain.Total.Wt (== the example's kg/ha 'Yield' column / 10)
#   chickpea -> GrainWt (GrainWt/AboveGround.Wt gives HI≈0.38, so it is g/m² too)
_G_M2_TO_T_HA = 0.01
_YIELD_SOURCE = {
    "sorghum": ("Sorghum.Grain.Wt", _G_M2_TO_T_HA),
    "wheat": ("Wheat.Grain.Total.Wt", _G_M2_TO_T_HA),
    "chickpea": ("GrainWt", _G_M2_TO_T_HA),
}

# Above-ground biomass column per crop (g/m², ×_G_M2_TO_T_HA -> t/ha), for the biomass +
# Harvest-Index outputs. Confirmed present in every example's HarvestReport. NOTE: LAI at
# harvest is post-senescence (~0), so peak LAI / flowering date are NOT derivable from the
# harvest rows - they need a daily report variable added to the .apsimx (future work).
_BIOMASS_SOURCE = {
    "sorghum": "Sorghum.AboveGround.Wt",
    "wheat": "Wheat.AboveGround.Wt",
    "chickpea": "Chickpea.AboveGround.Wt",
}

# Bundled APSIM example per supported crop (…/APSIM<ver>/Examples/<Name>.apsimx).
_CROP_EXAMPLE = {"sorghum": "Sorghum", "wheat": "Wheat", "chickpea": "Chickpea"}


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
    args (cultivar/sowing_window/fertiliser) override the per-crop example default;
    run_scenario passes read-back-from-model values so the assumptions equal what
    actually ran."""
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
