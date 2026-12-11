"""SILO: Australian daily climate from the Queensland Government (LongPaddock).

SILO has records from 1889, on a 0.05 degree grid (DataDrill) and at Bureau of
Meteorology stations (PatchedPoint). With ``format=apsim`` it returns a ready APSIM
``.met`` file whose ``tav`` and ``amp`` are computed over the full record.

This module builds the request URLs, downloads with the standard library, checks the
reply, and writes the ``.met`` file. It never touches APSIM. Tests replace
``_http_get`` with canned replies.

SILO asks for your email address as ``username`` on data requests. Set it in the
``SILO_EMAIL`` environment variable. The address goes into the request URL only: it is
never logged, returned, written to provenance, or included in an error message.

Data licence: CC BY 4.0. Credit SILO wherever the data is used (see ``ATTRIBUTION``).
API reference: https://www.longpaddock.qld.gov.au/silo/api-documentation/reference
"""

from __future__ import annotations

import math
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlencode

BASE_URL = "https://www.longpaddock.qld.gov.au/cgi-bin/silo/"
DATADRILL = BASE_URL + "DataDrillDataset.php"
PATCHED_POINT = BASE_URL + "PatchedPointDataset.php"

ATTRIBUTION = ("Climate data: SILO (Queensland Government), CC BY 4.0, "
               "https://www.longpaddock.qld.gov.au/silo/")
EMAIL_ENV = "SILO_EMAIL"
MET_HEADER = "[weather.met.weather]"

FIRST_DATE = date(1889, 1, 1)
# The DataDrill grid covers mainland Australia and Tasmania.
LAT_MIN, LAT_MAX = -44.0, -10.0
LON_MIN, LON_MAX = 112.0, 154.0
DEFAULT_YEARS = 30
# SILO's own example password. The API does not check it, but the docs list it.
_PASSWORD = "apirequest"
# SILO has no "stations near a lat/lon" query. Ask for every station within 10,000 km
# of Finke Post Office (central Australia), once, and measure distances locally.
_ALL_STATIONS_FROM = "15526"
_ALL_STATIONS_RADIUS_KM = 10000
_EARTH_RADIUS_KM = 6371.0088
# Queensland has no daylight saving, so SILO's "today" is always UTC+10.
_BRISBANE = timezone(timedelta(hours=10))
_USER_AGENT = "apsim-mcp (+https://github.com/Briggs599/apsim-mcp)"
_ERROR_WORDS = ("Sorry", "Request Rejected")


class SiloError(Exception):
    """A SILO request failed. The message is safe to show: it never holds the email."""


# ---------------------------------------------------------------------------
# email (the only credential SILO asks for)
# ---------------------------------------------------------------------------
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def email_problem() -> Optional[str]:
    """None if ``SILO_EMAIL`` holds a usable address, else a message on how to set it."""
    raw = (os.environ.get(EMAIL_ENV) or "").strip()
    if not raw:
        return (f"SILO needs your email address. Set the {EMAIL_ENV} environment variable "
                f"(for example {EMAIL_ENV}=you@example.com in the server's .env file or in "
                "your MCP client's env block), then restart the server. SILO uses it only "
                "to contact heavy users; it is not a sign-up.")
    if not _EMAIL_RE.match(raw):
        return (f"{EMAIL_ENV} is set but does not look like an email address. Set it to "
                "the address SILO can reach you at, then restart the server.")
    return None


def _email() -> str:
    problem = email_problem()
    if problem:
        raise SiloError(problem)
    return os.environ[EMAIL_ENV].strip()


def redact(text: str, email: Optional[str] = None) -> str:
    """Remove the email (plain or URL-encoded) and any ``username=`` value from text."""
    email = email if email is not None else (os.environ.get(EMAIL_ENV) or "").strip()
    if email:
        for form in {email, urlencode({"u": email})[2:]}:
            text = text.replace(form, "<SILO_EMAIL>")
    return re.sub(r"(username=)[^&\s\"']+", r"\1<SILO_EMAIL>", text)


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------
def yesterday(now: Optional[datetime] = None) -> date:
    """The last day SILO can serve: yesterday in Queensland time."""
    now = now or datetime.now(timezone.utc)
    return now.astimezone(_BRISBANE).date() - timedelta(days=1)


def resolve_dates(start_year: Optional[int], end_year: Optional[int],
                  today: Optional[date] = None) -> tuple[date, date, list[str]]:
    """Turn optional start/end years into SILO ``start``/``finish`` dates.

    Neither given: the last 30 complete years. Only ``start``: through yesterday. Only
    ``end``: the 30 years ending then. ``finish`` is capped at yesterday. Returns
    ``(start, finish, notes)``; raises SiloError on an impossible range."""
    last = today - timedelta(days=1) if today else yesterday()
    notes: list[str] = []
    for name, y in (("start", start_year), ("end", end_year)):
        if y is not None and not (FIRST_DATE.year <= int(y) <= last.year):
            raise SiloError(f"{name} year {y} is outside SILO's record "
                            f"({FIRST_DATE.year}-{last.year}). Pass whole years, e.g. 1990.")
    if start_year is None and end_year is None:
        end_year = last.year - 1 if last < date(last.year, 12, 31) else last.year
        start_year = end_year - DEFAULT_YEARS + 1
        notes.append(f"No years given, so SILO data covers the last {DEFAULT_YEARS} "
                     f"complete years ({start_year}-{end_year}).")
    elif start_year is None:
        start_year = max(FIRST_DATE.year, int(end_year) - DEFAULT_YEARS + 1)
    elif end_year is None:
        end_year = last.year
    start = date(int(start_year), 1, 1)
    finish = date(int(end_year), 12, 31)
    if finish > last:
        finish = last
        notes.append(f"SILO has data up to yesterday, so the record ends {last.isoformat()}.")
    if start > finish:
        raise SiloError(f"start ({start.isoformat()}) is after end ({finish.isoformat()}).")
    return start, finish, notes


def _ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


# ---------------------------------------------------------------------------
# URLs
# ---------------------------------------------------------------------------
def in_grid(lat: float, lon: float) -> bool:
    """True if lat/lon falls inside SILO's Australian grid box."""
    return LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX


def normalise_station(station: Any) -> str:
    """'041023', 41023 or ' 41023 ' -> '41023'. Raises SiloError if not a station number."""
    s = str(station).strip()
    if not s.isdigit():
        raise SiloError(f"station must be a SILO/BoM station number like 41023, got {station!r}. "
                        "Use find_weather_stations to look one up.")
    return str(int(s))


def datadrill_url(lat: float, lon: float, start: date, finish: date, email: str) -> str:
    """Gridded data for any point in Australia, as an APSIM .met file."""
    q = {"lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "start": _ymd(start), "finish": _ymd(finish),
         "format": "apsim", "username": email, "password": _PASSWORD}
    return DATADRILL + "?" + urlencode(q)


def patched_point_url(station: Any, start: date, finish: date, email: str) -> str:
    """Station data (gaps filled by interpolation), as an APSIM .met file."""
    q = {"station": normalise_station(station), "start": _ymd(start), "finish": _ymd(finish),
         "format": "apsim", "username": email, "password": _PASSWORD}
    return PATCHED_POINT + "?" + urlencode(q)


def name_fragment(query: str) -> str:
    """SILO's name search takes at most 10 characters and no spaces ('_' is a wildcard)."""
    frag = re.sub(r"\s+", "_", query.strip())
    frag = re.sub(r"[^A-Za-z0-9_'\-]", "", frag)[:10]
    if not frag:
        raise SiloError("query needs at least one letter or digit, e.g. 'Dalby'.")
    return frag


def name_search_url(query: str) -> str:
    return PATCHED_POINT + "?" + urlencode({"format": "name", "nameFrag": name_fragment(query)})


def near_station_url(station: Any, radius_km: float = 50) -> str:
    q = {"format": "near", "station": normalise_station(station),
         "radius": f"{float(radius_km):g}", "sortby": "dist"}
    return PATCHED_POINT + "?" + urlencode(q)


def all_stations_url() -> str:
    q = {"format": "near", "station": _ALL_STATIONS_FROM, "radius": str(_ALL_STATIONS_RADIUS_KM)}
    return PATCHED_POINT + "?" + urlencode(q)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def net_timeout() -> float:
    """Seconds to wait on SILO, from APSIM_MCP_NET_TIMEOUT (default 45)."""
    try:
        return float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "45"))
    except (TypeError, ValueError):
        return 45.0


def _snippet(body: str, n: int = 300) -> str:
    text = re.sub(r"<[^>]+>", " ", body)        # SILO and CloudFront errors can be HTML
    return " ".join(text.split())[:n]


def _http_get(url: str) -> str:
    """GET ``url`` and return the body as text. Raises SiloError with no email in it."""
    import socket
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    timeout = net_timeout()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        detail = _snippet(body) or e.reason
        raise SiloError(redact(f"SILO answered HTTP {e.code}: {detail}")) from None
    except (socket.timeout, TimeoutError):
        raise SiloError(f"SILO did not answer within {timeout:g} s. Try again, or raise "
                        "APSIM_MCP_NET_TIMEOUT.") from None
    except urllib.error.URLError as e:
        raise SiloError(redact(f"could not reach SILO ({e.reason}).")) from None
    except OSError as e:
        raise SiloError(redact(f"could not reach SILO ({type(e).__name__}: {e}).")) from None


def _get(url: str) -> str:
    """Fetch through ``_http_get`` and scrub the email from anything that escapes."""
    try:
        return _http_get(url)
    except SiloError as e:
        raise SiloError(redact(str(e))) from None
    except Exception as e:  # a test double or an unexpected library error
        raise SiloError(redact(f"SILO request failed ({type(e).__name__}: {e}).")) from None


# ---------------------------------------------------------------------------
# .met replies
# ---------------------------------------------------------------------------
@dataclass
class MetInfo:
    """What a valid SILO .met reply says about itself."""

    latitude: Optional[float] = None
    longitude: Optional[float] = None
    tav: Optional[float] = None
    amp: Optional[float] = None
    station_number: Optional[str] = None
    station_name: Optional[str] = None
    first_date: Optional[date] = None
    last_date: Optional[date] = None
    n_days: int = 0


def _header_number(text: str, key: str) -> Optional[float]:
    m = re.search(rf"^\s*{key}\s*=\s*(-?\d+(?:\.\d+)?)", text, re.MULTILINE | re.IGNORECASE)
    return float(m.group(1)) if m else None


def _yd(year: str, doy: str) -> date:
    return date(int(year), 1, 1) + timedelta(days=int(doy) - 1)


def validate_met(text: str) -> MetInfo:
    """Check a SILO ``format=apsim`` reply and read its header.

    SILO reports bad requests as HTTP 200 with a plain message, so a reply is good only if
    its first line is ``[weather.met.weather]``, it has no SILO error words, it carries
    ``tav``/``amp`` and a ``year day ...`` column header, and has at least one data row."""
    body = (text or "").lstrip("﻿ \t\r\n")
    first = body.splitlines()[0] if body else ""
    if not first.startswith(MET_HEADER):
        detail = _snippet(body) or "an empty reply"
        raise SiloError(redact(f"SILO did not return weather data. It said: {detail}"))
    if any(w in body[:2000] for w in _ERROR_WORDS):
        raise SiloError(redact(f"SILO rejected the request: {_snippet(body)}"))
    info = MetInfo(
        latitude=_header_number(body, "latitude"),
        longitude=_header_number(body, "longitude"),
        tav=_header_number(body, "tav"),
        amp=_header_number(body, "amp"),
    )
    m = re.search(r"^!\s*station number\s*=\s*(\d+)", body, re.MULTILINE | re.IGNORECASE)
    if m:
        info.station_number = str(int(m.group(1)))
    m = re.search(r"^!\s*station name\s*=\s*(.+?)\s*$", body, re.MULTILINE | re.IGNORECASE)
    if m:
        info.station_name = " ".join(m.group(1).split()).title()
    if info.tav is None or info.amp is None:
        raise SiloError("SILO's .met file has no tav/amp header; not attaching it.")
    lines = body.splitlines()
    try:
        hdr = next(i for i, ln in enumerate(lines) if ln.split()[:2] == ["year", "day"])
    except StopIteration:
        raise SiloError("SILO's .met file has no 'year day ...' column header.") from None
    rows = []
    for ln in lines[hdr + 2:]:          # skip the column names and the units line
        parts = ln.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            rows.append(parts)
    if not rows:
        raise SiloError("SILO's .met file has no daily rows for the requested dates.")
    info.n_days = len(rows)
    info.first_date = _yd(rows[0][0], rows[0][1])
    info.last_date = _yd(rows[-1][0], rows[-1][1])
    return info


@dataclass
class MetDownload:
    """A SILO .met file on disk, plus what to record about it."""

    path: str
    dataset: str                       # "DataDrill" | "PatchedPoint"
    label: str                         # provenance line, never holds the email
    start: date                        # first day in the file
    finish: date                       # last day in the file
    info: MetInfo
    notes: list[str] = field(default_factory=list)

    @property
    def years(self) -> str:
        return f"{self.start.year}-{self.finish.year}"


def _fmt_coord(v: float) -> str:
    return f"{float(v):.4f}".rstrip("0").rstrip(".")


def fetch_met(dest_dir: str, *, lat: Optional[float] = None, lon: Optional[float] = None,
              station: Any = None, start_year: Optional[int] = None,
              end_year: Optional[int] = None, today: Optional[date] = None) -> MetDownload:
    """Download a SILO .met file and write it to a new, uniquely named file in ``dest_dir``.

    ``station`` set: PatchedPoint for that station. Otherwise DataDrill at ``lat``/``lon``.
    Raises SiloError (email-free) on a missing email, bad input, network failure, or a reply
    that is not a valid .met file."""
    start, finish, notes = resolve_dates(start_year, end_year, today=today)
    if station is not None and str(station).strip() != "":
        sid = normalise_station(station)
        url = patched_point_url(sid, start, finish, _email())
        dataset, stem = "PatchedPoint", f"silo_stn{sid}"
    else:
        if lat is None or lon is None:
            raise SiloError("SILO needs lat and lon, or a station number.")
        lat, lon = float(lat), float(lon)
        if not in_grid(lat, lon):
            raise SiloError(f"({lat}, {lon}) is outside SILO's Australian grid (lat {LAT_MIN:g} "
                            f"to {LAT_MAX:g}, lon {LON_MIN:g} to {LON_MAX:g}). Use source='nasa' "
                            "for sites outside Australia.")
        url = datadrill_url(lat, lon, start, finish, _email())
        dataset, stem = "DataDrill", f"silo_{lat:.2f}_{lon:.2f}".replace("-", "m")
    body = _get(url)
    info = validate_met(body)

    if info.last_date and info.last_date < finish:
        notes.append(f"SILO's file ends {info.last_date.isoformat()}, before the requested "
                     f"{finish.isoformat()}.")
    first = info.first_date or start
    last = info.last_date or finish
    span = f"{first.year}-{last.year}"
    if dataset == "PatchedPoint":
        name = f" {info.station_name}" if info.station_name else ""
        label = f"SILO station {info.station_number or sid}{name} {span}"
    else:
        label = f"SILO DataDrill ({_fmt_coord(lat)}, {_fmt_coord(lon)}) {span}"

    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.abspath(os.path.join(
        dest_dir, f"{stem}_{_ymd(first)}_{_ymd(last)}_{uuid.uuid4().hex[:8]}.met"))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(redact(body.lstrip("\ufeff \t\r\n")))
    return MetDownload(path=path, dataset=dataset, label=label, start=first, finish=last,
                       info=info, notes=notes)


# ---------------------------------------------------------------------------
# stations
# ---------------------------------------------------------------------------
def parse_stations(text: str) -> list[dict[str, Any]]:
    """Parse SILO's pipe-separated station list (``format=name`` or ``format=near``).

    Columns: Number | Station name | Latitude | Longitud | Stat | Elevat. | Distance (km).
    Lines that do not start with a station number (the header) are skipped."""
    body = text or ""
    if any(w in body[:2000] for w in _ERROR_WORDS) or "<html" in body[:500].lower():
        raise SiloError(redact(f"SILO rejected the station search: {_snippet(body)}"))
    out: list[dict[str, Any]] = []
    for ln in body.splitlines():
        parts = [p.strip() for p in ln.split("|")]
        if len(parts) < 4 or not parts[0].isdigit():
            continue
        try:
            lat, lon = float(parts[2]), float(parts[3])
        except ValueError:
            continue
        st: dict[str, Any] = {
            "id": str(int(parts[0])),
            "name": " ".join(parts[1].split()).title(),
            "lat": lat,
            "lon": lon,
            "state": parts[4] if len(parts) > 4 and parts[4] else None,
            "elevation_m": _float_or_none(parts[5]) if len(parts) > 5 else None,
        }
        if len(parts) > 6 and _float_or_none(parts[6]) is not None:
            st["distance_km"] = _float_or_none(parts[6])
        out.append(st)
    return out


def _float_or_none(s: str) -> Optional[float]:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def search_stations(query: str) -> list[dict[str, Any]]:
    """Stations whose name contains ``query`` (SILO name search; no email needed)."""
    return parse_stations(_get(name_search_url(query)))


def stations_near_station(station: Any, radius_km: float = 50) -> list[dict[str, Any]]:
    """Stations within ``radius_km`` of a station, nearest first, with distance_km."""
    return parse_stations(_get(near_station_url(station, radius_km)))


_STATIONS: Optional[list[dict[str, Any]]] = None
_STATIONS_LOCK = threading.Lock()


def all_stations() -> list[dict[str, Any]]:
    """Every SILO station. Fetched once per server process, then cached."""
    global _STATIONS
    with _STATIONS_LOCK:
        if _STATIONS is None:
            got = parse_stations(_get(all_stations_url()))
            if not got:
                raise SiloError("SILO returned an empty station list. Try again later.")
            _STATIONS = got
        return list(_STATIONS)


def clear_station_cache() -> None:
    global _STATIONS
    with _STATIONS_LOCK:
        _STATIONS = None


def nearest_stations(lat: float, lon: float, limit: int = 10,
                     stations: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """The ``limit`` stations closest to lat/lon, nearest first, with distance_km."""
    pool = stations if stations is not None else all_stations()
    ranked = []
    for st in pool:
        d = dict(st)
        d["distance_km"] = round(haversine_km(lat, lon, st["lat"], st["lon"]), 1)
        ranked.append(d)
    ranked.sort(key=lambda s: (s["distance_km"], s["id"]))
    return ranked[:max(0, int(limit))]
