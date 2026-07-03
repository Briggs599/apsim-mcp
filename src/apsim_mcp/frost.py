"""Climate-derived frost-risk advisory.

IMPORTANT: this is a CLIMATE STATISTIC computed from the SILO daily minimum-
temperature series — it is NOT an APSIM simulation and NOT a frost-damage
prediction. APSIM does not model frost events or their yield impact (see
docs/out_of_model_scope.md). This module answers only: "how often, historically,
did a damaging frost occur during this crop's flowering/grain-set window at this
point?" Interpreting that into a yield/management decision needs an agronomist.

Pure (stdlib only): it parses an already-fetched .met file, so it is testable
without the engine and without the network.
"""

from __future__ import annotations

import datetime
from typing import Optional

# Screen (Stevenson-shield) minimum-temperature threshold used as a canopy-frost
# proxy. Canopy/head temperature at flowering runs ~2 °C BELOW screen minimum, so a
# screen min <= ~2 °C is the conventional "frost risk" cut for cereal head frost.
FROST_THRESHOLD_C = 2.0

# Per-crop frost-sensitive window on the Darling Downs, as inclusive calendar-month
# ranges. Winter crops (wheat, chickpea) are frost-exposed at flowering/pod-set in
# late winter–spring; sorghum is a summer crop (Nov sowing) so flowering frost is not
# a risk. VALUES ARE PROVISIONAL typical windows (see docs/darling_downs_benchmarks.md
# for the sourced phenology); an agronomist should confirm per cultivar/sowing.
_FROST_WINDOW: dict[str, Optional[tuple[int, int]]] = {
    "wheat": (9, 10),      # Sep–Oct flowering (frost-sensitive at heading)
    "chickpea": (8, 9),    # Aug–Sep flowering/early podding
    "sorghum": None,       # summer crop; flowering frost is not a risk
}


def window_for(crop: str) -> Optional[tuple[int, int]]:
    """Frost-sensitive month range for the crop, or None if frost isn't a flowering
    risk (e.g. summer sorghum)."""
    return _FROST_WINDOW.get(crop.lower().strip())


def _iter_min_temps(met_path: str):
    """Yield (year, month, min_temp_C) for each daily row of an APSIM .met. Columns:
    year day radn maxt mint rain evap vp code (mint is index 4)."""
    with open(met_path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 5 or not parts[0].isdigit() or not parts[1].isdigit():
                continue  # header / units / comment lines
            try:
                year, doy, mint = int(parts[0]), int(parts[1]), float(parts[4])
            except (ValueError, IndexError):
                continue
            if not (1800 <= year <= 2100 and 1 <= doy <= 366):
                continue
            month = (datetime.date(year, 1, 1) + datetime.timedelta(days=doy - 1)).month
            yield year, month, mint


def compute_frost_risk(
    met_path: str, months: tuple[int, int], threshold: float = FROST_THRESHOLD_C
) -> Optional[dict]:
    """From the .met, the historical frost frequency in the inclusive month range.
    Returns None if no in-window data. Keys: n_years, p_frost_year (fraction of years
    with >=1 frost day in the window), mean_frost_days_per_year, threshold_c."""
    lo, hi = months
    by_year: dict[int, list[float]] = {}
    for year, month, mint in _iter_min_temps(met_path):
        if lo <= month <= hi:
            by_year.setdefault(year, []).append(mint)
    if not by_year:
        return None
    n_years = len(by_year)
    frost_years = sum(1 for mins in by_year.values() if any(m <= threshold for m in mins))
    frost_days = sum(sum(1 for m in mins if m <= threshold) for mins in by_year.values())
    return {
        "n_years": n_years,
        "p_frost_year": round(frost_years / n_years, 3),
        "mean_frost_days_per_year": round(frost_days / n_years, 2),
        "threshold_c": threshold,
    }
