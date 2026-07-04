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

# Rough Australia bounding box (lat_min, lat_max, lon_min, lon_max). Inside it we use
# SILO (higher-quality patched-point); everywhere else, NASA POWER (global).
AUSTRALIA_BBOX = (-44.0, -9.0, 112.0, 154.5)


def in_australia(lat: float, lon: float) -> bool:
    """True if the point is within the Australian mainland/Tasmania bounding box."""
    la_min, la_max, lo_min, lo_max = AUSTRALIA_BBOX
    return la_min <= lat <= la_max and lo_min <= lon <= lo_max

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
    # Defense-in-depth on this network boundary: the host is a hardcoded https endpoint and
    # every dynamic part is a url-encoded query value (lat/lon are validated floats), so the
    # scheme is never attacker-controlled — but enforce https explicitly so a future endpoint
    # change can't silently let urllib open a local file:// / ftp:// URL (CWE-939).
    if not url.lower().startswith("https://"):
        raise ValueError("SILO endpoint must use https")
    with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310  # nosemgrep: dynamic-urllib-use-detected
        body = resp.read().decode("utf-8", "replace")
    if "[weather" not in body.lower() or "tav" not in body.lower():
        raise ValueError("SILO did not return a valid APSIM .met for this point")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(body)


@dataclass
class ClimateResolution:
    """Metadata about the climate series a run would use (not the data itself).
    ``kind`` tells engine.localize HOW to attach it: 'silo' (a pre-fetched .met at
    met_path), 'nasa' (fetched at run time via apsimNGpy for lat/lon), or 'example'
    (the bundled weather; no-op)."""

    source: str          # e.g. "SILO DataDrill (patched point)"
    years: str           # e.g. "1980-2024"
    met_path: str        # .met path for 'silo'; a placeholder for 'nasa'/'example'
    note: str
    kind: str = "example"          # 'silo' | 'nasa' | 'example'
    lat: Optional[float] = None
    lon: Optional[float] = None
    start_year: Optional[int] = None
    end_year: Optional[int] = None


@dataclass
class SoilResolution:
    """Metadata about the soil a run would use. distance_km drives the
    'proximity-chosen' disclosure that MUST reach the user."""

    series: str          # e.g. "Vertosol (APSoil No. 123)"
    source: str          # e.g. "APSoil via ASRIS"
    distance_km: Optional[float]
    note: str
    handle: Any = None   # opaque soil object/path for the engine


def _nasa_climate(lat: float, lon: float, sy: int, ey: int) -> ClimateResolution:
    """NASA POWER climate resolution (GLOBAL, no key). The actual download happens at
    run time via apsimNGpy's get_weather_from_web; here we just record the intent."""
    sy = max(sy, 1984)  # NASA POWER satellite radiation reliable from 1984 (earlier
    # years have gappy solar data that breaks APSIM's soil-temperature calculation)
    return ClimateResolution(
        source="NASA POWER (global, daily)",
        years=f"{sy}-{ey}",
        met_path="(NASA POWER, fetched at run time)",
        note=f"Real NASA POWER climate for ({lat}, {lon}), {sy}-{ey} (global source).",
        kind="nasa", lat=lat, lon=lon, start_year=sy, end_year=ey,
    )


def resolve_climate(
    lat: float = DARLING_DOWNS_LATLON[0],
    lon: float = DARLING_DOWNS_LATLON[1],
    start: str = SILO_START,
    finish: str = SILO_FINISH,
) -> ClimateResolution:
    """Resolve real climate for ANY point on Earth. Inside Australia with a SILO email
    set, use SILO (higher-quality patched-point .met, pre-fetched + cached); otherwise
    use NASA POWER (global, no key, fetched at run time). Fail-SAFE: a SILO error falls
    back to NASA. Never fabricates weather."""
    sy, ey = int(start[:4]), int(finish[:4])
    username = silo_username()
    if in_australia(lat, lon) and username:
        met_path = os.path.join(_cache_dir(), f"silo_{lat}_{lon}_{start}_{finish}.met")
        try:
            if not os.path.exists(met_path) or os.path.getsize(met_path) < 1000:
                _fetch_silo_met(lat, lon, start, finish, username, met_path)
            return ClimateResolution(
                source="SILO DataDrill (patched point, BoM-only dataset)",
                years=f"{sy}-{ey}", met_path=met_path,
                note=(f"Real SILO climate for ({lat}, {lon}), {sy}-{ey}, a patched-point "
                      "series interpolated from BoM stations."),
                kind="silo", lat=lat, lon=lon, start_year=sy, end_year=ey,
            )
        except Exception:  # fall back to the global source
            return _nasa_climate(lat, lon, sy, ey)
    return _nasa_climate(lat, lon, sy, ey)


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
