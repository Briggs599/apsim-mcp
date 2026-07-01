"""External data sources: SILO climate (.met) and APSoil/ASRIS soil.

These are the network/engine boundaries. The *resolved-metadata* dataclasses
(SoilResolution, ClimateResolution) are pure so that assumption-surfacing is
testable without the network; the fetchers themselves raise NotImplementedError
until wired against the installed apsimNGpy + live services.

Secrets: API keys are read from the environment ONLY. Never hardcode or log them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

# Darling Downs, QLD default coordinates (Toowoomba region). Callers may override.
DARLING_DOWNS_LATLON = (-27.56, 151.95)


def silo_api_key() -> Optional[str]:
    """SILO API key from env only (SILO now requires a registered key)."""
    return os.environ.get("SILO_API_KEY")


@dataclass
class ClimateResolution:
    """Metadata about the climate series a run would use (not the data itself)."""

    source: str          # e.g. "SILO DataDrill (patched point)"
    years: str           # e.g. "1990-2023"
    met_path: str        # opaque path/handle to the generated .met
    note: str


@dataclass
class SoilResolution:
    """Metadata about the soil a run would use. distance_km drives the
    'proximity-chosen' disclosure that MUST reach the user."""

    series: str          # e.g. "Vertosol (APSoil No. 123)"
    source: str          # e.g. "APSoil via ASRIS"
    distance_km: Optional[float]
    note: str
    handle: Any = None   # opaque soil object/path for the engine


# VERIFY: SILO access. Research + installed apsimNGpy must confirm ONE of:
#   (a) apsimNGpy has a SILO/met helper (e.g. a met module or weather downloader), or
#   (b) call SILO DataDrill directly (format=apsim) with SILO_API_KEY and write .met.
# Confirm: endpoint, required key/param names, date-range limits, .met column order.
def resolve_climate(
    lat: float = DARLING_DOWNS_LATLON[0],
    lon: float = DARLING_DOWNS_LATLON[1],
    start: str = "1990-01-01",
    end: Optional[str] = None,
) -> ClimateResolution:
    """Fetch/generate a SILO .met for the point and return its metadata."""
    raise NotImplementedError(
        "VERIFY: wire SILO .met generation (apsimNGpy met helper OR SILO "
        "DataDrill format=apsim). Requires SILO_API_KEY in env."
    )


# VERIFY: soil access. Confirm the maintained path in the installed apsimNGpy:
#   - a downloader that pulls APSoil/ASRIS by lat/lon and returns the nearest
#     profile with a distance, OR
#   - APSIM-NG's own on-the-fly soil download node.
# Confirm: the method name, whether it returns distance, and how the soil is
# attached to the model (see apsim_tools._apply_overrides).
def resolve_soil(
    lat: float = DARLING_DOWNS_LATLON[0],
    lon: float = DARLING_DOWNS_LATLON[1],
) -> SoilResolution:
    """Select the nearest APSoil profile to the point and return its metadata."""
    raise NotImplementedError(
        "VERIFY: wire APSoil/ASRIS nearest-profile lookup and capture the "
        "proximity distance for disclosure."
    )
