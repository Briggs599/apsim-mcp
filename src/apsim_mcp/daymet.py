"""Daymet: daily weather on a 1 km grid for North America, Hawaii and Puerto Rico.

Daymet (NASA ORNL DAAC) covers the United States, Canada and Mexico from 1980 (Puerto
Rico from 1950) to the end of the most recent full calendar year. Its single-pixel web
service returns one point's daily record as CSV with no key or sign-up.

This module builds the request, downloads it with the standard library, converts it to
APSIM units and hands the days to ``metsource`` to write the ``.met`` file:

* ``radn`` (MJ/m2/day) = ``srad`` (W/m2, the mean over daylight hours) x ``dayl`` (s) / 1e6
* ``vp`` (hPa) = ``vp`` (Pa) / 100
* Daymet keeps a 365-day year: in leap years 31 December is left out. It is filled here
  from 30 December (rain 0) and the notes say so.

Data use: Daymet is NASA Earth science data, free to use with no restrictions. Cite the
dataset wherever the data is used (see ``ATTRIBUTION``).
Docs: https://daymet.ornl.gov/web_services and
https://daac.ornl.gov/DAYMET/guides/Daymet_SPET.html
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional
from urllib.parse import urlencode

from . import metsource
from .metsource import DailyRow, MetDownload, WeatherDownloadError

API_URL = "https://daymet.ornl.gov/single-pixel/api/data"
NAME = "daymet"
LABEL = "Daymet"
ATTRIBUTION = ("Weather data: Daymet V4 R1 (Thornton et al. 2022, ORNL DAAC), "
               "https://doi.org/10.3334/ORNLDAAC/2129")
VARS = "tmax,tmin,prcp,srad,dayl,vp"
FIRST_YEAR = 1980
# A loose box around continental North America, Hawaii and Puerto Rico. Points inside it
# can still fall on Daymet's water mask; the service then refuses them.
LAT_MIN, LAT_MAX = 14.0, 84.0
LON_MIN, LON_MAX = -180.0, -52.0


def setup_problem() -> Optional[str]:
    """Daymet needs no key or sign-up."""
    return None


def redact(text: str) -> str:
    """Nothing secret goes into a Daymet request."""
    return text


def in_coverage(lat: float, lon: float) -> bool:
    return LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX


def last_full_year(today: Optional[date] = None) -> int:
    """Daymet runs to the end of the most recent full calendar year."""
    return (today or date.today()).year - 1


def data_url(lat: float, lon: float, start: date, end: date) -> str:
    return API_URL + "?" + urlencode({
        "lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "vars": VARS,
        "start": start.isoformat(), "end": end.isoformat()})


def _http_get(url: str) -> str:
    return metsource.http_get(url, "Daymet")


_HEADER_NUM = r"(-?\d+(?:\.\d+)?)"


def parse_csv(text: str) -> tuple[list[DailyRow], dict[str, float]]:
    """Daily rows and header facts (``lat``, ``lon``, ``elevation_m``) from a Daymet CSV."""
    lines = (text or "").splitlines()
    head_at = next((i for i, ln in enumerate(lines)
                    if ln.replace(" ", "").lower().startswith("year,yday")), None)
    if head_at is None:
        raise WeatherDownloadError("Daymet did not return a data table. It said: "
                                   f"{metsource.snippet(text) or 'nothing'}")
    info: dict[str, float] = {}
    for ln in lines[:head_at]:
        m = re.search(r"Latitude:\s*" + _HEADER_NUM + r"\s+Longitude:\s*" + _HEADER_NUM, ln)
        if m:
            info["lat"], info["lon"] = float(m.group(1)), float(m.group(2))
        m = re.search(r"Elevation:\s*" + _HEADER_NUM, ln)
        if m:
            info["elevation_m"] = float(m.group(1))
    cols = [c.strip().split(" ")[0].lower() for c in lines[head_at].split(",")]
    need = ("year", "yday", "dayl", "prcp", "srad", "tmax", "tmin")
    missing = [c for c in need if c not in cols]
    if missing:
        raise WeatherDownloadError(f"Daymet's table has no {', '.join(missing)} column.")
    at = {c: cols.index(c) for c in cols}
    rows: list[DailyRow] = []
    for ln in lines[head_at + 1:]:
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) < len(cols) or not parts[0].isdigit():
            continue
        try:
            year, yday = int(parts[at["year"]]), int(float(parts[at["yday"]]))
            num = {c: float(parts[at[c]]) for c in cols if c not in ("year", "yday")}
        except ValueError:
            continue
        day = date(year, 1, 1) + timedelta(days=yday - 1)
        radn = num["srad"] * num["dayl"] / 1e6
        vp = num["vp"] / 100.0 if "vp" in num else None
        rows.append(DailyRow(day=day, maxt=num["tmax"], mint=num["tmin"],
                             radn=round(radn, 2), rain=num["prcp"],
                             vp=round(vp, 2) if vp is not None else None))
    if not rows:
        raise WeatherDownloadError("Daymet's reply had a header but no daily rows.")
    return rows, info


def fill_leap_dec31(rows: list[DailyRow]) -> tuple[list[DailyRow], int]:
    """Add 31 December in leap years from 30 December, with no rain. Returns the count."""
    have = {r.day for r in rows}
    added = 0
    for r in list(rows):
        if r.day.month == 12 and r.day.day == 30 and (r.day.year % 4 == 0 and (
                r.day.year % 100 != 0 or r.day.year % 400 == 0)):
            d31 = date(r.day.year, 12, 31)
            if d31 not in have:
                rows.append(DailyRow(day=d31, maxt=r.maxt, mint=r.mint, radn=r.radn,
                                     rain=0.0, vp=r.vp))
                added += 1
    rows.sort(key=lambda r: r.day)
    return rows, added


def fetch_met(dest_dir: str, *, lat: float, lon: float, start_year: Optional[int] = None,
              end_year: Optional[int] = None, today: Optional[date] = None) -> MetDownload:
    """Download Daymet for one point and write a .met file in ``dest_dir``.

    With no years, the last 30 full years are used. If Daymet has not published last year
    yet and no end year was asked for, the year before is used instead."""
    if not in_coverage(lat, lon):
        raise WeatherDownloadError(
            f"({lat}, {lon}) is outside Daymet's coverage (the United States, Canada, Mexico, "
            "Hawaii and Puerto Rico). Use source='era5' or 'nasa' elsewhere.")
    last = last_full_year(today)
    s, e, notes = metsource.resolve_years(start_year, end_year, first_year=FIRST_YEAR,
                                          last_year=last, service="Daymet")
    try:
        text = _http_get(data_url(lat, lon, date(s, 1, 1), date(e, 12, 31)))
    except WeatherDownloadError as err:
        refused = "answered HTTP 400" in str(err)  # not a timeout or a server fault
        if end_year is not None or e != last or s >= e or not refused:
            raise
        # Last year may not be published yet: step back one year once.
        s = s - 1 if start_year is None and s > FIRST_YEAR else s
        e -= 1
        text = _http_get(data_url(lat, lon, date(s, 1, 1), date(e, 12, 31)))
        notes = [f"Daymet has not published {e + 1} yet, so the data covers {s}-{e}."]
    rows, info = parse_csv(text)
    got_s, got_e = rows[0].day.year, rows[-1].day.year
    if (got_s, got_e) != (s, e) and s <= got_s <= got_e <= e:
        notes.append(f"Daymet returned {got_s}-{got_e}, not all of {s}-{e}; the file covers "
                     "the years it returned.")
        s, e = got_s, got_e
    rows, added = fill_leap_dec31(rows)
    if added:
        notes.append(f"Daymet leaves out 31 December in leap years; {added} such day(s) "
                     "copied 30 December's temperature and radiation, with no rain.")
    cell = (info["lat"], info["lon"]) if "lat" in info else None
    comments = [f"Daymet single pixel at ({metsource.fmt_coord(lat)}, "
                f"{metsource.fmt_coord(lon)})"]
    if "elevation_m" in info:
        comments.append(f"elevation {info['elevation_m']:g} m")
    head = f"Daymet ({metsource.fmt_coord(lat)}, {metsource.fmt_coord(lon)})"
    return metsource.build_download(rows, dest_dir=dest_dir, source=NAME, prefix="daymet",
                                    service="Daymet", label_head=head,
                                    attribution=ATTRIBUTION, lat=lat, lon=lon,
                                    start=date(s, 1, 1), finish=date(e, 12, 31),
                                    comments=comments, notes=notes, cell=cell)
