"""External data sources: SILO climate (.met) and APSoil/ASRIS soil.

These are the network boundaries. The *resolved-metadata* dataclasses
(SoilResolution, ClimateResolution) stay pure so assumption-surfacing is testable
without the network. resolve_climate fetches a real SILO DataDrill .met; it is
fail-SAFE (any network/config problem falls back to the example's shipped weather
with an honest note) rather than fail-hard.

Secrets: credentials are read from the environment ONLY, never hardcoded or logged.
"""

from __future__ import annotations

import os
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

# Darling Downs, QLD default coordinates (Toowoomba region). Callers may override.
DARLING_DOWNS_LATLON = (-27.56, 151.95)

# SILO DataDrill point API. The documented auth is username=<email> +
# password="apirequest" (a fixed public string); the free 'apsim' format returns
# a ready-to-use .met with tav/amp. (A registered SILO_API_KEY / JWT exists but is
# NOT accepted by this endpoint, so we use the email method.)
SILO_ENDPOINT = "https://www.longpaddock.qld.gov.au/cgi-bin/silo/DataDrillDataset.php"
SILO_PASSWORD = "apirequest"  # fixed public value per SILO API docs, not a secret
# Fixed 45-year window -> a stable decile distribution, and identical across crops
# so every P10/P50/P90 means the same thing (see DECISIONS.md D3). Override via env.
SILO_START = os.environ.get("SILO_START", "19800101")
SILO_FINISH = os.environ.get("SILO_FINISH", "20241231")


def silo_username() -> Optional[str]:
    """SILO username (an email) from env only. Any email works for the free
    DataDrill tier; SILO asks for it so they can contact heavy users."""
    return os.environ.get("SILO_USERNAME") or os.environ.get("SILO_EMAIL")


def silo_api_key() -> Optional[str]:
    """Registered SILO API key (JWT) from env, if set. Retained for a future
    key-authenticated SILO endpoint; the current DataDrill path does not use it."""
    return os.environ.get("SILO_API_KEY")


def _cache_dir() -> str:
    """Where fetched .met files are cached. Mirrors apsim_tools._workdir (same env
    var) but kept local so data_sources has no dependency on apsim_tools."""
    d = os.environ.get("APSIM_MCP_WORKDIR") or os.path.join(
        tempfile.gettempdir(), "apsim_mcp_runs"
    )
    os.makedirs(d, exist_ok=True)
    return d


def _fetch_silo_met(
    lat: float, lon: float, start: str, finish: str, username: str, out_path: str
) -> None:
    """Fetch a SILO DataDrill .met for the point and write it to out_path. Raises
    on a non-.met response so resolve_climate can fall back honestly."""
    params = {
        "lat": str(lat), "lon": str(lon), "start": start, "finish": finish,
        "format": "apsim", "username": username, "password": SILO_PASSWORD,
    }
    url = SILO_ENDPOINT + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310 (fixed host)
        body = resp.read().decode("utf-8", "replace")
    if "[weather" not in body.lower() or "tav" not in body.lower():
        raise ValueError("SILO did not return a valid APSIM .met for this point")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(body)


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


# VERIFY (researched): SILO support in apsimNGpy is UNCONFIRMED — build .met
# ourselves. Use the SILO DataDrill API (longpaddock.qld.gov.au/silo) which emits
# an APSIM format; the rOpenSci weatherOz get_data_drill_apsim() is a working
# reference for the params. SILO now requires a registered key (SILO_API_KEY).
# Confirm: endpoint, key/param names, date-range limits, .met column order/units.
def _example_climate(note: str) -> ClimateResolution:
    """Fail-safe fallback: run with the example's shipped weather, said honestly."""
    return ClimateResolution(
        source="APSIM bundled example weather (.met as shipped)",
        years="as shipped in the example",
        met_path="(example default)",
        note=note,
    )


def resolve_climate(
    lat: float = DARLING_DOWNS_LATLON[0],
    lon: float = DARLING_DOWNS_LATLON[1],
    start: str = SILO_START,
    finish: str = SILO_FINISH,
) -> ClimateResolution:
    """Fetch (and cache) a real SILO DataDrill .met for the point and return its
    metadata + path. Fail-SAFE: if SILO_USERNAME is unset or the fetch fails, fall
    back to the example's shipped weather with an honest note (never fabricates)."""
    username = silo_username()
    if not username:
        return _example_climate(
            "NOT localized: set SILO_USERNAME (an email) to fetch real SILO "
            "climate for the point; used the example's own weather instead."
        )
    met_path = os.path.join(
        _cache_dir(), f"silo_{lat}_{lon}_{start}_{finish}.met"
    )
    try:
        if not os.path.exists(met_path) or os.path.getsize(met_path) < 1000:
            _fetch_silo_met(lat, lon, start, finish, username, met_path)
        return ClimateResolution(
            source="SILO DataDrill (patched point, BoM-only dataset)",
            years=f"{start[:4]}-{finish[:4]}",
            met_path=met_path,
            note=(
                f"Real SILO climate for ({lat}, {lon}), {start[:4]}-{finish[:4]}, "
                "a patched-point series interpolated from BoM stations."
            ),
        )
    except Exception as e:  # fail-safe: keep the tool working if SILO is down
        return _example_climate(
            f"SILO fetch failed ({type(e).__name__}); used the example's own "
            "weather. Retry later or check SILO_USERNAME / connectivity."
        )


# NOTE (verified): apsimNGpy.get_soil_from_web() is US SSURGO-only (useless for AU),
# and its SoilGrids path is a global model that under-represents Vertosol PAWC. The
# bundled examples already ship real characterised AU Vertosols (sorghum=Hermitage
# 'HRS', chickpea=Bongeen 'Black Vertosol-Mywybilla' - both Darling Downs), so
# run_scenario READS the actual profile back from the model. The upgrade is APSoil
# nearest-paddock selection (asris.csiro.au / APSoil catalogue) WITH the proximity
# distance for disclosure -- see DECISIONS.md D2b. This placeholder is what
# explain_assumptions shows (it has no model to read from).
def resolve_soil(
    lat: float = DARLING_DOWNS_LATLON[0],
    lon: float = DARLING_DOWNS_LATLON[1],
) -> SoilResolution:
    """Placeholder soil metadata for explain_assumptions (no model to read). A real
    run reports the profile read back from the model (a characterised AU Vertosol);
    APSoil nearest-paddock selection with proximity distance is the next increment."""
    return SoilResolution(
        series="a characterised Australian Vertosol (read from the example at run time)",
        source="APSIM example profile",
        distance_km=None,
        note=(
            "The examples ship real Darling Downs-region Vertosols (Hermitage, "
            "Bongeen). NOT yet selected as the APSoil profile nearest your paddock - "
            "that proximity selection is the upgrade (DECISIONS.md D2b)."
        ),
        handle=None,
    )
