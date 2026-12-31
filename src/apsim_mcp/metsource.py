"""Shared plumbing for daily weather downloads that apsim-mcp turns into APSIM .met files.

SILO serves ready-made .met files (see ``silo.py``). Other services serve daily tables, so
each of their modules parses a reply into :class:`DailyRow` records and hands them here.
This module fills short gaps, writes the .met text, recomputes ``tav`` and ``amp`` the way
APSIM does, and saves the file under a unique name. It also holds the HTTP helper and the
year rules those modules share.

A weather source module registered in ``primitives._MET_DOWNLOADS`` provides:

* ``LABEL``: a short name for messages, e.g. ``"Daymet"``.
* ``ATTRIBUTION``: the credit line results must carry.
* ``setup_problem() -> Optional[str]``: None when the source can be used, else how to set
  it up (for example a missing key).
* ``fetch_met(dest_dir, *, lat, lon, start_year, end_year, today=None) -> MetDownload``.
* ``redact(text) -> str``: removes any key the source uses from text.

Stdlib only. Nothing here touches APSIM.
"""

from __future__ import annotations

import math
import os
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Optional

from . import metfile

MET_HEADER = "[weather.met.weather]"
DEFAULT_YEARS = 30
# Days in a row a value may be missing before the download is refused.
MAX_GAP_DAYS = 7
_USER_AGENT = "apsim-mcp (+https://github.com/Briggs599/apsim-mcp)"


class WeatherDownloadError(Exception):
    """A weather download failed. The message is safe to show: it never holds a key."""


@dataclass
class DailyRow:
    """One day of weather. None means the service had no value for that day."""

    day: date
    maxt: Optional[float] = None        # oC
    mint: Optional[float] = None        # oC
    radn: Optional[float] = None        # MJ/m2/day
    rain: Optional[float] = None        # mm
    vp: Optional[float] = None          # hPa


@dataclass
class MetDownload:
    """A .met file on disk, plus what to record about it."""

    path: str
    source: str                          # registry key, e.g. "daymet"
    label: str                           # provenance line, never holds a key
    start: date                          # first day in the file
    finish: date                         # last day in the file
    n_days: int
    tav: Optional[float]
    amp: Optional[float]
    attribution: str
    notes: list[str] = field(default_factory=list)
    lat: Optional[float] = None          # the cell or point the service answered for
    lon: Optional[float] = None

    @property
    def years(self) -> str:
        return f"{self.start.year}-{self.finish.year}"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def net_timeout() -> float:
    """Seconds to wait on a weather service, from APSIM_MCP_NET_TIMEOUT (default 45)."""
    try:
        return float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "45"))
    except (TypeError, ValueError):
        return 45.0


def snippet(body: str, n: int = 300) -> str:
    """The first ``n`` characters of a reply as plain text (tags and runs of space removed)."""
    text = re.sub(r"<[^>]+>", " ", body or "")
    return " ".join(text.split())[:n]


def scrub(text: str, secrets: Iterable[Optional[str]] = ()) -> str:
    """Replace each non-empty secret in ``text`` with ``<hidden>``."""
    for s in secrets:
        if s:
            text = text.replace(s, "<hidden>")
    return text


def http_get(url: str, service: str, *, data: Optional[bytes] = None,
             headers: Optional[dict[str, str]] = None,
             secrets: Iterable[Optional[str]] = ()) -> str:
    """GET ``url`` (or POST ``data``) and return the body as text.

    Raises WeatherDownloadError naming ``service``. Each secret is removed from the
    message, so a key in the URL never reaches the user."""
    import http.client
    import urllib.error
    import urllib.request

    secrets = list(secrets)
    hdrs = {"User-Agent": _USER_AGENT}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs)
    timeout = net_timeout()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https hosts)
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        detail = snippet(body) or e.reason
        raise WeatherDownloadError(scrub(f"{service} answered HTTP {e.code}: {detail}",
                                         secrets)) from None
    except TimeoutError:
        raise WeatherDownloadError(f"{service} did not answer within {timeout:g} s. Try again, "
                                   "or raise APSIM_MCP_NET_TIMEOUT.") from None
    except urllib.error.URLError as e:
        raise WeatherDownloadError(scrub(f"could not reach {service} ({e.reason}).",
                                         secrets)) from None
    except (OSError, http.client.HTTPException) as e:  # the second: a reply cut off part way
        raise WeatherDownloadError(scrub(f"could not reach {service} ({type(e).__name__}: {e}).",
                                         secrets)) from None


# ---------------------------------------------------------------------------
# years
# ---------------------------------------------------------------------------
def resolve_years(start_year: Optional[int], end_year: Optional[int], *, first_year: int,
                  last_year: int, service: str,
                  default_years: int = DEFAULT_YEARS) -> tuple[int, int, list[str]]:
    """Turn optional start/end years into a whole-year range inside the service's record.

    Neither given: the last ``default_years`` years ending at ``last_year``. Only start:
    through ``last_year``. Only end: the ``default_years`` years ending then. Raises
    WeatherDownloadError for a year outside ``first_year``..``last_year`` or start > end."""
    notes: list[str] = []
    for name, y in (("start", start_year), ("end", end_year)):
        if y is None:
            continue
        try:
            y = int(y)
        except (TypeError, ValueError):
            raise WeatherDownloadError(f"{name} must be a whole year, e.g. 1995.") from None
        if not first_year <= y <= last_year:
            raise WeatherDownloadError(
                f"{name} year {y} is outside {service}'s record ({first_year}-{last_year}).")
    if start_year is None and end_year is None:
        end_year = last_year
        start_year = max(first_year, last_year - default_years + 1)
        notes.append(f"No years given, so {service} data covers {start_year}-{end_year}, the "
                     f"last {end_year - start_year + 1} complete years it has.")
    elif start_year is None:
        start_year = max(first_year, int(end_year) - default_years + 1)
    elif end_year is None:
        end_year = last_year
    start_year, end_year = int(start_year), int(end_year)
    if start_year > end_year:
        raise WeatherDownloadError(f"start ({start_year}) is after end ({end_year}).")
    return start_year, end_year, notes


# ---------------------------------------------------------------------------
# daily rows -> complete record
# ---------------------------------------------------------------------------
_FIELDS = ("maxt", "mint", "radn", "rain", "vp")


def _finite(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def complete_days(rows: Iterable[DailyRow], start: date, finish: date, service: str,
                  max_gap: int = MAX_GAP_DAYS,
                  optional: tuple[str, ...] = ("vp",)) -> tuple[list[DailyRow], list[str]]:
    """One row per day from ``start`` to ``finish``, with short gaps filled.

    A missing temperature or radiation value takes the previous day's value (the next
    day's at the very start); missing rain is 0. Runs of more than ``max_gap`` missing
    days in a required field raise WeatherDownloadError. Fields in ``optional`` are
    dropped (set to None everywhere) when any day lacks them. Returns ``(rows, notes)``."""
    by_day: dict[date, DailyRow] = {}
    for r in rows:
        if start <= r.day <= finish:
            by_day[r.day] = r
    n = (finish - start).days + 1
    if n <= 0:
        raise WeatherDownloadError(f"{service}: the date range is empty.")
    days = [start + timedelta(days=i) for i in range(n)]
    out = [DailyRow(day=d, **{f: _finite(getattr(by_day.get(d), f, None)) for f in _FIELDS})
           for d in days]
    if not by_day:
        raise WeatherDownloadError(f"{service} returned no daily values for "
                                   f"{start.isoformat()} .. {finish.isoformat()}.")
    notes: list[str] = []
    for f in _FIELDS:
        missing = [i for i, r in enumerate(out) if getattr(r, f) is None]
        if not missing:
            continue
        if f in optional:
            for r in out:
                setattr(r, f, None)
            continue
        run = longest = 0
        for r in out:
            run = run + 1 if getattr(r, f) is None else 0
            longest = max(longest, run)
        if longest > max_gap:
            first_gap = out[missing[0]].day.isoformat()
            raise WeatherDownloadError(
                f"{service} has no {f} for {longest} days in a row (first missing day "
                f"{first_gap}). Pick other years, or another source.")
        if f == "rain":
            for i in missing:
                out[i].rain = 0.0
            notes.append(f"{service} had no rain value on {len(missing)} day(s); they were set "
                         "to 0 mm.")
            continue
        for i in missing:
            prev = next((getattr(out[j], f) for j in range(i - 1, -1, -1)
                         if getattr(out[j], f) is not None), None)
            if prev is None:
                prev = next(getattr(out[j], f) for j in range(i + 1, n)
                            if getattr(out[j], f) is not None)
            setattr(out[i], f, prev)
        notes.append(f"{service} had no {f} value on {len(missing)} day(s); each took the "
                     "nearest earlier day's value.")
    swapped = 0
    for r in out:
        if r.maxt is not None and r.mint is not None and r.maxt < r.mint:
            r.maxt, r.mint = r.mint, r.maxt
            swapped += 1
        if r.radn is not None and r.radn < 0:
            r.radn = 0.0
        if r.rain is not None and r.rain < 0:
            r.rain = 0.0
    if swapped:
        notes.append(f"{swapped} day(s) had maxt below mint; the two were swapped.")
    return out, notes


# ---------------------------------------------------------------------------
# .met text and file
# ---------------------------------------------------------------------------
def _fmt(v: Optional[float], nd: int = 1) -> str:
    return "NaN" if v is None else f"{v:.{nd}f}"


def met_text(rows: list[DailyRow], *, lat: float, lon: float,
             comments: Iterable[str] = ()) -> tuple[str, Optional[float], Optional[float]]:
    """An APSIM .met file for complete daily rows. ``tav`` and ``amp`` are computed from the
    rows the way APSIM does (``metfile.fix_tav_amp``). Returns ``(text, tav, amp)``."""
    has_vp = all(r.vp is not None for r in rows)
    lines = [MET_HEADER]
    lines += [f"! {c}" for c in comments]
    lines += [f"latitude = {lat:.4f} (DECIMAL DEGREES)",
              f"longitude = {lon:.4f} (DECIMAL DEGREES)"]
    cols = ["year", "day", "radn", "maxt", "mint", "rain"] + (["vp"] if has_vp else [])
    units = ["()", "()", "(MJ/m^2)", "(oC)", "(oC)", "(mm)"] + (["(hPa)"] if has_vp else [])
    lines.append(" ".join(f"{c:>8}" for c in cols))
    lines.append(" ".join(f"{u:>8}" for u in units))
    for r in rows:
        vals = [f"{r.day.year:>8d}", f"{r.day.timetuple().tm_yday:>8d}", f"{_fmt(r.radn):>8}",
                f"{_fmt(r.maxt):>8}", f"{_fmt(r.mint):>8}", f"{_fmt(r.rain):>8}"]
        if has_vp:
            vals.append(f"{_fmt(r.vp):>8}")
        lines.append(" ".join(vals))
    text = "\n".join(lines) + "\n"
    return metfile.fix_tav_amp(text)


def _stem(prefix: str, lat: float, lon: float) -> str:
    return f"{prefix}_{lat:.2f}_{lon:.2f}".replace("-", "m")


def save_met(dest_dir: str, prefix: str, lat: float, lon: float, text: str,
             first: date, last: date) -> str:
    """Write ``text`` to a new, uniquely named .met file in ``dest_dir``; return its path."""
    os.makedirs(dest_dir, exist_ok=True)
    name = (f"{_stem(prefix, lat, lon)}_{first.strftime('%Y%m%d')}_{last.strftime('%Y%m%d')}_"
            f"{uuid.uuid4().hex[:8]}.met")
    path = os.path.abspath(os.path.join(dest_dir, name))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def fmt_coord(v: float) -> str:
    """-27.1800 -> '-27.18'."""
    return f"{float(v):.4f}".rstrip("0").rstrip(".")


def build_download(rows: Iterable[DailyRow], *, dest_dir: str, source: str, prefix: str,
                   service: str, label_head: str, attribution: str, lat: float, lon: float,
                   start: date, finish: date, comments: Iterable[str] = (),
                   notes: Optional[list[str]] = None,
                   cell: Optional[tuple[float, float]] = None) -> MetDownload:
    """Complete the rows, write the .met file and describe it. ``label_head`` is the start
    of the provenance label (the years are added), e.g. 'Daymet (41.9, -93.6)'."""
    done, fill_notes = complete_days(rows, start, finish, service)
    text, tav, amp = met_text(done, lat=cell[0] if cell else lat, lon=cell[1] if cell else lon,
                              comments=[*comments, attribution])
    first, last = done[0].day, done[-1].day
    path = save_met(dest_dir, prefix, lat, lon, text, first, last)
    return MetDownload(path=path, source=source, label=f"{label_head} {first.year}-{last.year}",
                       start=first, finish=last, n_days=len(done), tav=tav, amp=amp,
                       attribution=attribution, notes=[*(notes or []), *fill_notes],
                       lat=cell[0] if cell else lat, lon=cell[1] if cell else lon)
