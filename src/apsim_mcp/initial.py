"""Starting soil water and mineral N, from the numbers a grower knows.

A grower says "the profile is about 60% full" or "the soil test showed 80 kg nitrate N in
the top 90 cm". APSIM wants per-layer arrays instead:

* ``Models.Soils.Water.InitialValues``: volumetric water per layer (mm/mm).
* ``Models.Soils.Solute.InitialValues`` on the NO3 and NH4 nodes: per layer, in the units
  named by ``InitialValuesUnits`` (``ppm`` or ``kgha``).

This module turns the grower's totals into those arrays. It is pure Python (no engine) so
every conversion is unit-tested.

Conventions, all taken from the ApsimX source (Models/Soils/Water.cs, Solute.cs and
APSIM.Shared/Utilities/SoilUtilities.cs):

* Layer thickness is in mm. Bulk density (BD) is in g/cc.
* kg/ha = ppm * BD * thickness_mm / 100 (``SoilUtilities.ppm2kgha``).
* Plant available water (PAW) is water above LL15. PAW capacity (PAWC) is DUL - LL15.
* "Fraction full" is PAW / PAWC, relative to LL15.

Depth handling. ``depth_mm`` limits the change to the top of the profile. Layers below it
keep their current values. A layer that straddles ``depth_mm`` is split: the part above the
line gets the new value, the part below keeps the old one, and the layer stores the
thickness-weighted mix.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Optional

_TOL = 1e-6


# ---------------------------------------------------------------------------
# small numeric helpers
# ---------------------------------------------------------------------------
def as_floats(values: Any, name: str) -> list[float]:
    """Turn a list-like of numbers (Python, numpy or .NET) into floats. Raises ValueError
    with the property name if it is missing, empty or holds a non-number."""
    if values is None or isinstance(values, (str, bytes)):
        raise ValueError(f"{name} is missing")
    try:
        out = [float(v) for v in values]
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a list of numbers") from None
    if not out:
        raise ValueError(f"{name} is empty")
    if any(math.isnan(v) or math.isinf(v) for v in out):
        raise ValueError(f"{name} has a missing (NaN) value")
    return out


def layer_bounds(thickness: Sequence[float]) -> list[tuple[float, float]]:
    """(top_mm, bottom_mm) for each layer."""
    out, top = [], 0.0
    for t in thickness:
        out.append((top, top + t))
        top += t
    return out


def depth_label(top_mm: float, bottom_mm: float) -> str:
    """'0-15 cm' style label."""
    def cm(x: float) -> str:
        v = x / 10.0
        return str(int(round(v))) if abs(v - round(v)) < 1e-9 else f"{v:g}"
    return f"{cm(top_mm)}-{cm(bottom_mm)} cm"


def fraction_in_depth(thickness: Sequence[float], depth_mm: Optional[float]) -> list[float]:
    """For each layer, the share of its thickness that lies above ``depth_mm`` (0..1).
    None means the whole profile (all 1.0)."""
    if depth_mm is None:
        return [1.0] * len(thickness)
    out = []
    for top, bottom in layer_bounds(thickness):
        inside = max(0.0, min(bottom, depth_mm) - top)
        out.append(inside / (bottom - top) if bottom > top else 0.0)
    return out


def map_concentration(values: Sequence[float], from_thickness: Sequence[float],
                      to_thickness: Sequence[float]) -> list[float]:
    """Map a per-layer concentration (BD, LL15, DUL...) from one layer structure to another
    by thickness-weighted average. Below the source profile the last value is used, as
    APSIM's ``SoilUtilities.MapConcentration`` does. Identical layers map to themselves."""
    vals = list(values)
    src = list(from_thickness)
    dst = list(to_thickness)
    if len(vals) != len(src):
        raise ValueError("values and thickness have different lengths")
    if len(src) == len(dst) and all(abs(a - b) < _TOL for a, b in zip(src, dst, strict=False)):
        return vals
    src_bounds = layer_bounds(src)
    out = []
    for top, bottom in layer_bounds(dst):
        total, covered = 0.0, 0.0
        for (s_top, s_bottom), v in zip(src_bounds, vals, strict=False):
            overlap = max(0.0, min(bottom, s_bottom) - max(top, s_top))
            total += overlap * v
            covered += overlap
        missing = (bottom - top) - covered
        if missing > _TOL:
            total += missing * vals[-1]
        out.append(total / (bottom - top) if bottom > top else vals[-1])
    return out


def ppm_to_kg_ha(ppm: Sequence[float], thickness: Sequence[float],
                 bd: Sequence[float]) -> list[float]:
    """APSIM's ppm2kgha: kg/ha = ppm * BD * thickness_mm / 100."""
    return [p * b * t / 100.0 for p, b, t in zip(ppm, bd, thickness, strict=False)]


def kg_ha_to_ppm(kg_ha: Sequence[float], thickness: Sequence[float],
                 bd: Sequence[float]) -> list[float]:
    """APSIM's kgha2ppm: ppm = kg/ha * 100 / (BD * thickness_mm)."""
    return [k * 100.0 / (b * t) for k, b, t in zip(kg_ha, bd, thickness, strict=False)]


def parse_units(raw: Any) -> str:
    """Normalise a Solute ``InitialValuesUnits`` value to 'ppm' or 'kgha'. Accepts the enum
    name ('ppm', 'kgha'), its display text ('kg/ha'), the saved integer (0 = ppm, 1 = kgha)
    or a .NET enum whose str() is one of those. Raises ValueError otherwise."""
    if isinstance(raw, bool):
        raise ValueError(f"unrecognised InitialValuesUnits: {raw!r}")
    if isinstance(raw, (int, float)) and raw in (0, 1):
        return "ppm" if int(raw) == 0 else "kgha"
    text = str(raw).strip().lower().replace("/", "").replace(" ", "")
    text = text.rsplit(".", 1)[-1]  # 'UnitsEnum.ppm' -> 'ppm'
    if text in ("ppm", "0"):
        return "ppm"
    if text in ("kgha", "1"):
        return "kgha"
    raise ValueError(f"unrecognised InitialValuesUnits: {raw!r}")


# ---------------------------------------------------------------------------
# validation of the grower's inputs
# ---------------------------------------------------------------------------
def _number(v: Any, name: str) -> float:
    if isinstance(v, bool):
        raise ValueError(f"{name} must be a number, got {v!r}")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {v!r}") from None
    if math.isnan(f) or math.isinf(f):
        raise ValueError(f"{name} must be a finite number, got {v!r}")
    return f


def validate_request(
    water_fraction_full: Any = None, water_mm: Any = None, nitrate_kg_ha: Any = None,
    ammonium_kg_ha: Any = None, depth_cm: Any = None, filled_from: Any = "top",
) -> dict[str, Any]:
    """Check the inputs that do not depend on the soil. Returns them as floats (None where
    not given) plus ``depth_mm``. Raises ValueError with a plain reason."""
    if all(v is None for v in (water_fraction_full, water_mm, nitrate_kg_ha, ammonium_kg_ha)):
        raise ValueError("give at least one of water_fraction_full, water_mm, nitrate_kg_ha "
                         "or ammonium_kg_ha.")
    if water_fraction_full is not None and water_mm is not None:
        raise ValueError("give water_fraction_full or water_mm, not both.")
    out: dict[str, Any] = {"water_fraction_full": None, "water_mm": None,
                           "nitrate_kg_ha": None, "ammonium_kg_ha": None, "depth_mm": None}
    if water_fraction_full is not None:
        f = _number(water_fraction_full, "water_fraction_full")
        if not 0.0 <= f <= 1.0:
            hint = " (looks like a percentage: divide by 100)" if 1.0 < f <= 100.0 else ""
            raise ValueError(f"water_fraction_full must be between 0 and 1, got {f:g}{hint}.")
        out["water_fraction_full"] = f
    if water_mm is not None:
        mm = _number(water_mm, "water_mm")
        if mm < 0:
            raise ValueError(f"water_mm must be 0 or more, got {mm:g}.")
        out["water_mm"] = mm
    for key, v in (("nitrate_kg_ha", nitrate_kg_ha), ("ammonium_kg_ha", ammonium_kg_ha)):
        if v is not None:
            n = _number(v, key)
            if n < 0:
                raise ValueError(f"{key} must be 0 or more, got {n:g}.")
            out[key] = n
    if depth_cm is not None:
        d = _number(depth_cm, "depth_cm")
        if d <= 0:
            raise ValueError(f"depth_cm must be more than 0, got {d:g}.")
        out["depth_mm"] = d * 10.0
    if filled_from not in ("top", "evenly"):
        raise ValueError(f"filled_from must be 'top' or 'evenly', got {filled_from!r}.")
    out["filled_from"] = filled_from
    return out


def check_depth(thickness: Sequence[float], depth_mm: Optional[float]) -> None:
    """Raise if ``depth_mm`` is deeper than the profile."""
    if depth_mm is None:
        return
    total = sum(thickness)
    if depth_mm > total + _TOL:
        raise ValueError(f"depth_cm {depth_mm / 10:g} is deeper than the soil profile "
                         f"({total / 10:g} cm).")


# ---------------------------------------------------------------------------
# water
# ---------------------------------------------------------------------------
def pawc_mm(thickness: Sequence[float], ll15: Sequence[float], dul: Sequence[float],
            depth_mm: Optional[float] = None) -> float:
    """Plant available water capacity (mm) from the surface to ``depth_mm`` (None = whole
    profile)."""
    frac = fraction_in_depth(thickness, depth_mm)
    return sum(f * t * max(0.0, d - lo) for f, t, lo, d in zip(frac, thickness, ll15, dul, strict=False))


def water_layers(
    thickness: Sequence[float], ll15: Sequence[float], dul: Sequence[float],
    current: Optional[Sequence[float]] = None, *, fraction_full: Optional[float] = None,
    paw_mm: Optional[float] = None, depth_mm: Optional[float] = None,
    filled_from: str = "top",
) -> dict[str, Any]:
    """Per-layer volumetric water (mm/mm) for a target amount of plant available water.

    Give ``fraction_full`` (0-1 of PAWC) or ``paw_mm`` (mm above LL15), applied from the
    surface to ``depth_mm`` (None = whole profile). ``filled_from='top'`` fills layers to
    DUL from the surface down until the water runs out; ``'evenly'`` sets every layer to
    the same fraction of its PAWC. Layers below ``depth_mm`` keep ``current`` (LL15 if
    there is no current value).

    Returns ``{'values': [...], 'paw_mm_target': float, 'pawc_mm_in_depth': float}``.
    Raises ValueError if the amount is more than the PAWC in that depth."""
    n = len(thickness)
    if not (len(ll15) == len(dul) == n):
        raise ValueError("thickness, LL15 and DUL have different lengths")
    if (fraction_full is None) == (paw_mm is None):
        raise ValueError("give exactly one of fraction_full or paw_mm")
    old = list(current) if current is not None and len(current) == n else list(ll15)
    frac_in = fraction_in_depth(thickness, depth_mm)
    cap_layer = [f * t * max(0.0, d - lo)
                 for f, t, lo, d in zip(frac_in, thickness, ll15, dul, strict=False)]
    cap = sum(cap_layer)
    where = "the whole profile" if depth_mm is None else f"the top {depth_mm / 10:g} cm"

    if fraction_full is not None:
        if not 0.0 <= fraction_full <= 1.0:
            raise ValueError(f"water_fraction_full must be between 0 and 1, got {fraction_full:g}.")
        target = fraction_full * cap
    else:
        if paw_mm < 0:
            raise ValueError(f"water_mm must be 0 or more, got {paw_mm:g}.")
        if paw_mm > cap + 0.0501:  # PAWC is reported to 0.1 mm, so take that number back
            raise ValueError(f"water_mm {paw_mm:g} is more than this soil can hold as plant "
                             f"available water in {where} (PAWC {cap:.1f} mm).")
        target = min(paw_mm, cap)

    # PAW (mm) placed in the in-depth part of each layer.
    placed = [0.0] * n
    if filled_from == "evenly":
        share = target / cap if cap > 0 else 0.0
        placed = [share * c for c in cap_layer]
    elif filled_from == "top":
        left = target
        for i in range(n):
            take = min(left, cap_layer[i])
            placed[i] = take
            left -= take
    else:
        raise ValueError(f"filled_from must be 'top' or 'evenly', got {filled_from!r}.")

    values = []
    for i in range(n):
        f = frac_in[i]
        if f <= 0.0:
            values.append(old[i])
            continue
        inside_mm = f * thickness[i]
        new_vol = ll15[i] + placed[i] / inside_mm
        values.append(f * new_vol + (1.0 - f) * old[i])
    return {"values": values, "paw_mm_target": target, "pawc_mm_in_depth": cap}


def water_report(thickness: Sequence[float], ll15: Sequence[float], dul: Sequence[float],
                 values: Sequence[float], old: Optional[Sequence[float]] = None) -> dict[str, Any]:
    """Per-layer table and totals for a water array."""
    layers = []
    for (top, bottom), t, lo, d, v, o in zip(
            layer_bounds(thickness), thickness, ll15, dul, values,
            old if old is not None and len(old) == len(values) else [None] * len(values),
            strict=False):
        row = {"depth": depth_label(top, bottom), "thickness_mm": round(t, 3),
               "sw_mm_per_mm": round(v, 4), "paw_mm": round((v - lo) * t, 2),
               "pawc_mm": round(max(0.0, d - lo) * t, 2)}
        if o is not None:
            row["was_sw_mm_per_mm"] = round(o, 4)
        layers.append(row)
    paw = sum((v - lo) * t for v, lo, t in zip(values, ll15, thickness, strict=False))
    cap = pawc_mm(thickness, ll15, dul)
    return {"layers": layers, "total_paw_mm": round(paw, 1), "profile_pawc_mm": round(cap, 1),
            "fraction_full": round(paw / cap, 3) if cap > 0 else None}


# ---------------------------------------------------------------------------
# mineral nitrogen
# ---------------------------------------------------------------------------
def nitrogen_layers(
    total_kg_ha: float, thickness: Sequence[float], bd: Sequence[float], units: str,
    current: Optional[Sequence[float]] = None, depth_mm: Optional[float] = None,
) -> dict[str, Any]:
    """Spread ``total_kg_ha`` of N from the surface to ``depth_mm`` in proportion to layer
    thickness (the same rule APSIM's ``Solute.AddToDepth`` uses), and express it in the
    node's ``units`` ('ppm' or 'kgha'). Layers below ``depth_mm`` keep ``current`` (0 if
    there is none). Returns ``{'values': [...in node units], 'kg_ha': [...]}``."""
    if total_kg_ha < 0:
        raise ValueError(f"N amount must be 0 or more, got {total_kg_ha:g}.")
    n = len(thickness)
    if len(bd) != n:
        raise ValueError("thickness and BD have different lengths")
    if units not in ("ppm", "kgha"):
        raise ValueError(f"units must be 'ppm' or 'kgha', got {units!r}")
    if units == "ppm" and any(b <= 0 for b in bd):
        raise ValueError("BD must be more than 0 to convert kg/ha to ppm")
    old_vals = list(current) if current is not None and len(current) == n else [0.0] * n
    old_kg = old_vals if units == "kgha" else ppm_to_kg_ha(old_vals, thickness, bd)
    frac_in = fraction_in_depth(thickness, depth_mm)
    depth_total = sum(f * t for f, t in zip(frac_in, thickness, strict=False))
    if depth_total <= 0:
        raise ValueError("no soil layers within depth_cm")
    kg = [total_kg_ha * f * t / depth_total + (1.0 - f) * o
          for f, t, o in zip(frac_in, thickness, old_kg, strict=False)]
    values = kg if units == "kgha" else kg_ha_to_ppm(kg, thickness, bd)
    return {"values": values, "kg_ha": kg}


def nitrogen_report(thickness: Sequence[float], bd: Sequence[float], units: str,
                    values: Sequence[float],
                    old: Optional[Sequence[float]] = None) -> dict[str, Any]:
    """Per-layer table and totals for a solute array in its node units."""
    kg = list(values) if units == "kgha" else ppm_to_kg_ha(values, thickness, bd)
    ppm = list(values) if units == "ppm" else kg_ha_to_ppm(values, thickness, bd)
    old_kg = None
    if old is not None and len(old) == len(values):
        old_kg = list(old) if units == "kgha" else ppm_to_kg_ha(old, thickness, bd)
    layers = []
    for i, ((top, bottom), t) in enumerate(zip(layer_bounds(thickness), thickness, strict=False)):
        row = {"depth": depth_label(top, bottom), "thickness_mm": round(t, 3),
               "kg_ha": round(kg[i], 2), "ppm": round(ppm[i], 3)}
        if old_kg is not None:
            row["was_kg_ha"] = round(old_kg[i], 2)
        layers.append(row)
    return {"layers": layers, "units_in_model": "kg/ha" if units == "kgha" else "ppm",
            "total_kg_ha": round(sum(kg), 1)}


# ---------------------------------------------------------------------------
# grouping the engine's node paths into one record per soil
# ---------------------------------------------------------------------------
def _parent(path: str) -> str:
    return path.rsplit(".", 1)[0] if "." in path.strip(".") else ""


def group_soil_nodes(soils: Sequence[str], physicals: Sequence[str], waters: Sequence[str],
                     solutes: Sequence[str]) -> list[dict[str, Optional[str]]]:
    """Group full node paths by their parent Soil: one
    ``{soil, physical, water, no3, nh4}`` record per soil. A node that is missing is None.
    Solutes are matched by name (NO3, NH4), ignoring case."""
    out = []
    for soil in soils:
        def child(paths: Sequence[str], name: Optional[str] = None,
                  soil: str = soil) -> Optional[str]:
            for p in paths:
                if _parent(p) != soil:
                    continue
                if name is None or p.rsplit(".", 1)[-1].lower() == name:
                    return p
            return None
        out.append({"soil": soil, "physical": child(physicals), "water": child(waters),
                    "no3": child(solutes, "no3"), "nh4": child(solutes, "nh4")})
    return out
