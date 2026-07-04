"""Read the ACTUAL configuration back from a (possibly edited) APSIM model, so the
reported assumptions equal what really ran.

Every function here takes an already-built model object and inspects it. All are
read-only and fully defensive: on any failure they return an empty/None fallback so
the caller drops back to the per-crop defaults. No apsimNGpy import is needed (the
model is passed in), so this module is testable with a fake model.
"""

from __future__ import annotations

from typing import Any, Optional

from . import data_sources as ds
from .crops import _MANAGEMENT


def _params(model: Any, model_type: str, name: str) -> dict[str, Any]:
    """inspect_model_parameters -> the flat {param: value} dict (shared helper)."""
    res = model.inspect_model_parameters(model_type, name)
    return res.get("Parameters", res) if isinstance(res, dict) else {}


def read_management(model: Any, crop: str) -> dict[str, Any]:
    """Read the management the model will run (cultivar, sowing window, fertiliser
    N + type) after any overrides. {} on failure -> caller uses per-crop defaults."""
    lev = _MANAGEMENT.get(crop.lower().strip())
    if not lev:
        return {}
    out: dict[str, Any] = {}
    try:
        sp = _params(model, "Models.Manager", lev["sowing_manager"])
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
            fp = _params(model, "Models.Manager", fm)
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


def read_soil(model: Any) -> dict[str, Any]:
    """Read the soil profile name + plant-available water capacity (mm). The
    examples ship real characterised Australian Vertosols (Hermitage 'HRS', Bongeen
    'Black Vertosol-Mywybilla'). {} on failure."""
    out: dict[str, Any] = {}
    try:
        names = [str(x) for x in model.inspect_model("Models.Soils.Soil", fullpath=False)]
        if names:
            out["series"] = names[0]
    except Exception:
        pass
    try:
        pp = _params(model, "Models.Soils.Physical", "Physical")
        dul, ll, th = pp.get("DUL"), pp.get("LL15"), pp.get("Thickness")
        if dul and ll and th:
            pawc = sum((float(d) - float(l)) * float(t) for d, l, t in zip(dul, ll, th))
            out["pawc_mm"] = round(pawc)
    except Exception:
        pass
    return out


def read_initial_water(model: Any) -> Optional[str]:
    """Read the starting soil water as a human string (% of PAWC + mm). This is the
    SEASON-1 start of a continuous run (it carries over thereafter). None on failure."""
    try:
        wp = _params(model, "Models.Soils.Water", "Water")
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


def soil_resolution_from_model(
    model: Any, localized: bool = False
) -> Optional[ds.SoilResolution]:
    """Build a SoilResolution from the model's ACTUAL soil (read-back). None if the
    soil can't be read (caller keeps the resolve_soil() placeholder). ``localized``
    True means a SoilGrids/ISRIC profile was attached for this point (a global run);
    False means the run kept the bundled Darling Downs example Vertosol."""
    rb = read_soil(model)
    series = rb.get("series")
    if not series:
        return None
    pawc = rb.get("pawc_mm")
    pawc_str = f" (PAWC ~{pawc} mm)" if pawc else ""
    # The node NAME is unreliable: get_soil_from_web does not rename it, so a localized
    # SoilGrids soil keeps the example's stale name (e.g. sorghum's "HRS"), and the wheat
    # example's node is just the generic "Soil". Label by TRUE provenance instead of the
    # stale/blank node name, so we never report "HRS" for a profile 2,500 km from it.
    generic = str(series).strip().lower() in ("", "soil")
    if localized:
        label = f"SoilGrids/ISRIC global profile{pawc_str}"
        source = "SoilGrids/ISRIC global soil model (this point)"
        note = (
            "Soil for this point from the SoilGrids global model (read back from the "
            "model). A global gridded product: usable anywhere, but coarser than a "
            "locally characterised profile - confirm against local soil data."
        )
    else:
        label = (f"characterised APSIM example profile{pawc_str}" if generic
                 else f"{series}{pawc_str}")
        source = "APSIM example profile (characterised Australian Vertosol)"
        note = (
            "Real characterised profile shipped with the example (reasonable for the "
            "Darling Downs); NOT yet selected as the APSoil profile nearest to your "
            "paddock - that proximity selection is the upgrade."
        )
    return ds.SoilResolution(
        series=label,
        source=source,
        distance_km=None,
        note=note,
        handle=None,
    )
