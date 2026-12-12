"""CHIRPS rainfall with NASA POWER temperature and radiation, for Africa and the tropics.

Point rainfall is where global weather grids are weakest, and in Africa, Latin America and
South and Southeast Asia rain gauges are sparse. CHIRPS (Climate Hazards Center, UC Santa
Barbara, with USGS) blends satellite rain estimates with station records on a 0.05 degree
grid (about 5 km) between 50 S and 50 N. It is what famine early-warning and most African
crop modelling use for rain.

CHIRPS has rain only, so this source takes daily maximum and minimum temperature and solar
radiation from NASA POWER for the same point. Both are downloaded with the standard
library and merged day by day into one ``.met`` file through ``metsource``:

* CHIRPS daily rain, from NOAA CoastWatch's ERDDAP copy (``chirps20GlobalDailyP05``), as
  CSV. ERDDAP's copy runs some months behind; the last full year is read from it.
* NASA POWER daily ``T2M_MAX``, ``T2M_MIN`` and ``ALLSKY_SFC_SW_DWN`` (MJ/m2/day in the AG
  community), as JSON. POWER's radiation starts in 1984, so this source does too.

No key or sign-up for either.

Data use: CHIRPS is in the public domain; cite Funk et al. 2015. NASA POWER asks for a
credit line. Both are in ``ATTRIBUTION``.
Docs: https://www.chc.ucsb.edu/data/chirps,
https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalDailyP05.html,
https://power.larc.nasa.gov/docs/services/api/temporal/daily/
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime
from typing import Any, Optional
from urllib.parse import quote, urlencode

from . import metsource
from .metsource import DailyRow, MetDownload, WeatherDownloadError

ERDDAP_URL = "https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalDailyP05.csv"
POWER_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"
NAME = "chirps"
LABEL = "CHIRPS rain + NASA POWER"
ATTRIBUTION = ("Rain: CHIRPS v2.0 (Funk et al. 2015, Climate Hazards Center, UC Santa "
               "Barbara), public domain. Temperature and radiation: NASA Langley Research "
               "Center POWER Project, funded through the NASA Earth Science Applied Science "
               "Program")
POWER_PARAMS = "T2M_MAX,T2M_MIN,ALLSKY_SFC_SW_DWN"
# POWER's solar radiation starts in 1984 (CHIRPS in 1981).
FIRST_YEAR = 1984
LAT_MIN, LAT_MAX = -50.0, 50.0
# Years of CHIRPS rain per ERDDAP request, to keep replies small.
CHUNK_YEARS = 10


def setup_problem() -> Optional[str]:
    """Neither service needs a key or sign-up."""
    return None


def redact(text: str) -> str:
    """Nothing secret goes into these requests."""
    return text


def in_coverage(lat: float, lon: float) -> bool:
    return LAT_MIN <= lat <= LAT_MAX and -180 <= lon <= 180


def _http_get(url: str, service: str) -> str:
    return metsource.http_get(url, service)


# ---------------------------------------------------------------------------
# CHIRPS via ERDDAP
# ---------------------------------------------------------------------------
def _griddap(query: str) -> str:
    # ERDDAP wants [ ] ( ) : percent-encoded in the query; commas stay literal.
    return ERDDAP_URL + "?" + quote(query, safe=",")


def chirps_last_url() -> str:
    return _griddap("time[last]")


def chirps_url(lat: float, lon: float, start: date, end: date) -> str:
    return _griddap(f"precip[({start.isoformat()}T00:00:00Z):1:({end.isoformat()}T00:00:00Z)]"
                    f"[({lat:.4f})][({lon:.4f})]")


def _erddap_rows(text: str) -> list[list[str]]:
    """Data rows of an ERDDAP .csv reply (the first line is names, the second units)."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 2 or not lines[0].startswith("time"):
        raise WeatherDownloadError("CHIRPS (ERDDAP) did not return a table. It said: "
                                   f"{metsource.snippet(text) or 'nothing'}")
    return [ln.split(",") for ln in lines[2:]]


def parse_last_date(text: str) -> date:
    rows = _erddap_rows(text)
    try:
        return datetime.strptime(rows[-1][0][:10], "%Y-%m-%d").date()
    except (IndexError, ValueError):
        raise WeatherDownloadError("could not read CHIRPS's last date from ERDDAP.") from None


def parse_chirps(text: str) -> tuple[dict[date, Optional[float]], Optional[tuple[float, float]]]:
    """Rain by day (None where CHIRPS has no value, e.g. over water) and the grid cell."""
    rain: dict[date, Optional[float]] = {}
    cell = None
    for parts in _erddap_rows(text):
        if len(parts) < 4:
            continue
        try:
            day = datetime.strptime(parts[0][:10], "%Y-%m-%d").date()
            cell = (float(parts[1]), float(parts[2]))
            v = float(parts[3])
        except ValueError:
            continue
        rain[day] = v if math.isfinite(v) and v >= 0 else None
    return rain, cell


def last_full_year(last_day: date) -> int:
    return last_day.year if (last_day.month, last_day.day) == (12, 31) else last_day.year - 1


# ---------------------------------------------------------------------------
# NASA POWER
# ---------------------------------------------------------------------------
def power_url(lat: float, lon: float, start: date, end: date) -> str:
    return POWER_URL + "?" + urlencode({
        "parameters": POWER_PARAMS, "community": "AG", "longitude": f"{lon:.4f}",
        "latitude": f"{lat:.4f}", "start": start.strftime("%Y%m%d"),
        "end": end.strftime("%Y%m%d"), "format": "JSON"})


def parse_power(text: str) -> tuple[dict[date, dict[str, Optional[float]]], Optional[float]]:
    """Temperature and radiation by day, and POWER's elevation for the point."""
    try:
        doc: Any = json.loads(text)
    except ValueError:
        raise WeatherDownloadError("NASA POWER did not return JSON. It said: "
                                   f"{metsource.snippet(text) or 'nothing'}") from None
    params = ((doc or {}).get("properties") or {}).get("parameter") if isinstance(doc, dict) \
        else None
    if not isinstance(params, dict):
        msg = doc.get("messages") or doc.get("message") or doc.get("errors") \
            if isinstance(doc, dict) else None
        raise WeatherDownloadError("NASA POWER returned no data"
                                   + (f": {metsource.snippet(str(msg))}" if msg else "."))
    fill = ((doc.get("header") or {}).get("fill_value"))
    fill = float(fill) if isinstance(fill, (int, float)) else -999.0
    out: dict[date, dict[str, Optional[float]]] = {}
    for name, key in (("T2M_MAX", "maxt"), ("T2M_MIN", "mint"), ("ALLSKY_SFC_SW_DWN", "radn")):
        series = params.get(name)
        if not isinstance(series, dict):
            raise WeatherDownloadError(f"NASA POWER's reply has no {name} series.")
        for stamp, v in series.items():
            try:
                day = datetime.strptime(str(stamp), "%Y%m%d").date()
            except ValueError:
                continue
            val = float(v) if isinstance(v, (int, float)) and float(v) != fill else None
            out.setdefault(day, {})[key] = val
    coords = (doc.get("geometry") or {}).get("coordinates") or []
    elev = float(coords[2]) if len(coords) > 2 and isinstance(coords[2], (int, float)) else None
    return out, elev


# ---------------------------------------------------------------------------
def fetch_met(dest_dir: str, *, lat: float, lon: float, start_year: Optional[int] = None,
              end_year: Optional[int] = None, today: Optional[date] = None) -> MetDownload:
    """Download CHIRPS rain and NASA POWER temperature and radiation for one point and
    write a .met file in ``dest_dir``. With no years, the last 30 full years CHIRPS has."""
    if not in_coverage(lat, lon):
        raise WeatherDownloadError(
            f"({lat}, {lon}) is outside CHIRPS's coverage (50 S to 50 N). Use source='era5' "
            "or 'nasa' there.")
    last_day = parse_last_date(_http_get(chirps_last_url(), "CHIRPS (ERDDAP)"))
    last = last_full_year(last_day)
    if today is not None:
        last = min(last, today.year - 1)
    s, e, notes = metsource.resolve_years(start_year, end_year, first_year=FIRST_YEAR,
                                          last_year=last, service="CHIRPS")
    rain: dict[date, Optional[float]] = {}
    cell = None
    for y0 in range(s, e + 1, CHUNK_YEARS):
        y1 = min(e, y0 + CHUNK_YEARS - 1)
        part, cell = parse_chirps(_http_get(chirps_url(lat, lon, date(y0, 1, 1),
                                                       date(y1, 12, 31)), "CHIRPS (ERDDAP)"))
        rain.update(part)
    if not any(v is not None for v in rain.values()):
        raise WeatherDownloadError(
            f"CHIRPS has no rain for ({lat}, {lon}). The point may be over water; move it "
            "onto land.")
    power, elev = parse_power(_http_get(power_url(lat, lon, date(s, 1, 1), date(e, 12, 31)),
                                        "NASA POWER"))
    rows = []
    for day in sorted(set(rain) | set(power)):
        p = power.get(day, {})
        rows.append(DailyRow(day=day, maxt=p.get("maxt"), mint=p.get("mint"),
                             radn=p.get("radn"), rain=rain.get(day)))
    if cell:
        notes.append(f"Rain is the CHIRPS cell centred at ({metsource.fmt_coord(cell[0])}, "
                     f"{metsource.fmt_coord(cell[1])}), about 5 km across. Temperature and "
                     "radiation are NASA POWER's coarser grid (about 50 km).")
    comments = [f"CHIRPS rain + NASA POWER temperature and radiation at "
                f"({metsource.fmt_coord(lat)}, {metsource.fmt_coord(lon)})"]
    if elev is not None:
        comments.append(f"elevation {elev:g} m (NASA POWER)")
    head = f"CHIRPS + NASA POWER ({metsource.fmt_coord(lat)}, {metsource.fmt_coord(lon)})"
    return metsource.build_download(rows, dest_dir=dest_dir, source=NAME, prefix="chirps",
                                    service="CHIRPS + NASA POWER", label_head=head,
                                    attribution=ATTRIBUTION, lat=lat, lon=lon,
                                    start=date(s, 1, 1), finish=date(e, 12, 31),
                                    comments=comments, notes=notes)
