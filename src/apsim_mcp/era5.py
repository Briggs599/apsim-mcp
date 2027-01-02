"""ERA5: worldwide daily weather from the ECMWF reanalysis, served by Open-Meteo.

ERA5 (Copernicus Climate Change Service) covers every land point from 1940 on a grid of
about 0.25 degrees (ERA5-Land, about 0.1 degrees, is blended in where it exists). It is
the usual choice where no national record has an open API: Europe, South America, Asia,
Canada and Africa outside the tropics. Open-Meteo's historical weather API serves it as
daily JSON, about five days behind today.

This module builds the request, downloads it with the standard library and hands the
days to ``metsource`` to write the ``.met`` file. Units already suit APSIM: temperature
in oC, rain in mm, ``shortwave_radiation_sum`` in MJ/m2/day. Open-Meteo has no daily
vapour pressure, so the file has no ``vp`` column.

Terms:
* The data is CC BY 4.0. Credit both Copernicus and Open-Meteo (see ``ATTRIBUTION``).
* Open-Meteo's free API is for non-commercial use only, up to 10,000 calls a day, and 30
  years for one site counts as about 310 calls (variables / 10 x days / 14). For commercial
  use, buy an Open-Meteo API key and set ``OPEN_METEO_API_KEY``: requests then go to the
  customer server. The key goes into the request URL only and is never logged, returned or
  included in an error message.

Docs: https://open-meteo.com/en/docs/historical-weather-api and
https://open-meteo.com/en/terms
"""

from __future__ import annotations

import json
import os
from datetime import date
from typing import Optional
from urllib.parse import urlencode

from . import metsource
from .metsource import DailyRow, MetDownload, WeatherDownloadError

FREE_URL = "https://archive-api.open-meteo.com/v1/archive"
CUSTOMER_URL = "https://customer-archive-api.open-meteo.com/v1/archive"
KEY_ENV = "OPEN_METEO_API_KEY"
NAME = "era5"
LABEL = "ERA5 (Open-Meteo)"
ATTRIBUTION = ("Weather data: ERA5 reanalysis, generated using Copernicus Climate Change "
               "Service information, via Open-Meteo (https://open-meteo.com), CC BY 4.0")
TERMS_NOTE = ("Open-Meteo's free API is for non-commercial use. For commercial work set "
              "OPEN_METEO_API_KEY with a paid Open-Meteo key.")
DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum,shortwave_radiation_sum"
MODEL = "era5_seamless"
FIRST_YEAR = 1940
# Open-Meteo's archive runs about five days behind today.
DELAY_DAYS = 7


def api_key() -> Optional[str]:
    key = (os.environ.get(KEY_ENV) or "").strip()
    return key or None


def setup_problem() -> Optional[str]:
    """No key is needed for non-commercial use."""
    return None


def redact(text: str) -> str:
    """Remove the Open-Meteo key, if one is set, from ``text``."""
    return metsource.scrub(text, [api_key()])


def last_full_year(today: Optional[date] = None) -> int:
    today = today or date.today()
    return today.year - 1 if today.timetuple().tm_yday > DELAY_DAYS else today.year - 2


def archive_url(lat: float, lon: float, start: date, end: date,
                key: Optional[str] = None) -> str:
    params = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
              "start_date": start.isoformat(), "end_date": end.isoformat(),
              "daily": DAILY, "timezone": "auto", "models": MODEL}
    if key:
        params["apikey"] = key
    return (CUSTOMER_URL if key else FREE_URL) + "?" + urlencode(params)


def _http_get(url: str) -> str:
    return metsource.http_get(url, "Open-Meteo", secrets=[api_key()])


def parse_json(text: str) -> tuple[list[DailyRow], dict[str, float]]:
    """Daily rows and the grid cell (``lat``, ``lon``, ``elevation_m``) from a reply."""
    try:
        doc = json.loads(text)
    except ValueError:
        raise WeatherDownloadError("Open-Meteo did not return JSON. It said: "
                                   f"{metsource.snippet(text) or 'nothing'}") from None
    if not isinstance(doc, dict):
        raise WeatherDownloadError("Open-Meteo returned an unexpected reply.")
    if doc.get("error"):
        raise WeatherDownloadError(f"Open-Meteo refused the request: "
                                   f"{metsource.snippet(str(doc.get('reason', '')))}")
    daily = doc.get("daily") or {}
    times = daily.get("time") or []
    if not times:
        raise WeatherDownloadError("Open-Meteo returned no daily values.")
    units = doc.get("daily_units") or {}
    radn_unit = str(units.get("shortwave_radiation_sum", "MJ/m²")).replace(" ", "")
    if radn_unit not in ("MJ/m²", "MJ/m^2", "MJ/m2"):
        raise WeatherDownloadError(f"Open-Meteo gave radiation in {radn_unit}, not MJ/m².")

    def col(name: str) -> list:
        vals = daily.get(name)
        if not isinstance(vals, list) or len(vals) != len(times):
            raise WeatherDownloadError(f"Open-Meteo's reply has no {name} series.")
        return vals

    tmax, tmin = col("temperature_2m_max"), col("temperature_2m_min")
    rain, radn = col("precipitation_sum"), col("shortwave_radiation_sum")
    rows: list[DailyRow] = []
    for i, t in enumerate(times):
        try:
            day = date.fromisoformat(str(t)[:10])
        except ValueError:
            continue
        rows.append(DailyRow(day=day, maxt=tmax[i], mint=tmin[i], radn=radn[i], rain=rain[i]))
    info: dict[str, float] = {}
    for k_in, k_out in (("latitude", "lat"), ("longitude", "lon"), ("elevation", "elevation_m")):
        v = doc.get(k_in)
        if isinstance(v, (int, float)):
            info[k_out] = float(v)
    return rows, info


def fetch_met(dest_dir: str, *, lat: float, lon: float, start_year: Optional[int] = None,
              end_year: Optional[int] = None, today: Optional[date] = None) -> MetDownload:
    """Download ERA5 daily weather for one point and write a .met file in ``dest_dir``.
    With no years, the last 30 full years are used."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise WeatherDownloadError(f"lat/lon out of range: {lat}, {lon}")
    s, e, notes = metsource.resolve_years(start_year, end_year, first_year=FIRST_YEAR,
                                          last_year=last_full_year(today), service="ERA5")
    key = api_key()
    rows, info = parse_json(_http_get(archive_url(lat, lon, date(s, 1, 1), date(e, 12, 31),
                                                  key)))
    if not key:
        notes.append(TERMS_NOTE)
    cell = (round(info["lat"], 4), round(info["lon"], 4)) if "lat" in info and "lon" in info \
        else None
    if cell:
        notes.append(f"ERA5 grid cell centred at ({metsource.fmt_coord(cell[0])}, "
                     f"{metsource.fmt_coord(cell[1])}). ERA5 cells are about 10-25 km across, so "
                     "rain at a single paddock can differ a lot from it.")
    comments = [f"ERA5 via Open-Meteo at ({metsource.fmt_coord(lat)}, "
                f"{metsource.fmt_coord(lon)})"]
    if "elevation_m" in info:
        comments.append(f"elevation {info['elevation_m']:g} m")
    head = f"ERA5 (Open-Meteo) ({metsource.fmt_coord(lat)}, {metsource.fmt_coord(lon)})"
    return metsource.build_download(rows, dest_dir=dest_dir, source=NAME, prefix="era5",
                                    service="ERA5", label_head=head, attribution=ATTRIBUTION,
                                    lat=lat, lon=lon, start=date(s, 1, 1),
                                    finish=date(e, 12, 31), comments=comments, notes=notes,
                                    cell=cell)
