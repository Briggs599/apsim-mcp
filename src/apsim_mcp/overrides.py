"""Apply user-provided management overrides to an APSIM model.

Only options the user actually supplied are touched; everything else runs as the
example ships. Each lever edits the crop's manager via the ``_MANAGEMENT`` map and
records a human-readable note, so run_scenario can report exactly what took effect
(``applied``) and what didn't (``skipped``). Operates on the passed model, so it is
testable with a fake model. Levers: fertiliser N, cultivar, population, sowing date.
"""

from __future__ import annotations

import re
from typing import Any

from .crops import _MANAGEMENT

_DATE_RE = re.compile(r"^\d{1,2}[-/](?:[A-Za-z]{3,}|\d{1,2})$")


def parse_sowing_window(sw: Any) -> tuple[list[str], bool]:
    """Split a sowing spec into date parts and validate their shape. Accepts a window
    ``"1-sep to 30-sep"`` (also ``".."`` or ``","`` separators) or a single fixed
    ``"25-apr"``. Returns (parts, looks_like_dates)."""
    parts = [p.strip() for p in re.split(r"\s+to\s+|\.\.|,", str(sw)) if p.strip()]
    looks_date = bool(parts) and all(_DATE_RE.match(p) for p in parts)
    return parts, looks_date


def apply_overrides(
    model: Any, crop: str, options: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Apply supplied options to the model's management. Returns (applied, skipped)
    note lists. Anything not provided runs as the example ships."""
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
                f"fertiliser N ignored: {crop} is a legume and the example has no N "
                "fertiliser manager"
            )

    # Cultivar (best-effort: must be a valid cultivar, else the run fail-closes)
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

    # Sowing window / date (affects EVERY season). A window too dry/cold to meet the
    # sowing criteria establishes in fewer years -> a smaller n_years, itself a signal.
    sw = options.get("sowing_window")
    if sw:
        parts, looks_date = parse_sowing_window(sw)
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
    # season 1 (the water + N balance carries over), so overriding barely moves the
    # distribution; run_scenario reports the actual season-1 start instead.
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
