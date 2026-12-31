"""Made-up daily weather, the same on every machine.

``generated`` stands in for the weather file the bundled examples ship with (1900-2000).
``write_met`` writes the same kind of data as a .met file, which real APSIM reads too.
"""

from __future__ import annotations

import datetime as dt
import functools
import math

FIRST_YEAR, LAST_YEAR = 1900, 2000


class _Rng:
    """A plain linear congruential generator. Python's ``random`` would do, but this keeps
    the numbers fixed whatever the Python version."""

    def __init__(self, seed: int) -> None:
        x = (seed * 2654435761 + 12345) % 2**32
        for _ in range(2):  # without this, one year's weather follows from the last's
            x = ((x ^ (x >> 16)) * 0x45D9F3B) % 2**32
        self.x = x ^ (x >> 16)

    def next(self) -> float:
        self.x = (1664525 * self.x + 1013904223) % 2**32
        return self.x / 2**32


def _year(year: int, seed: int) -> list[dict[str, float]]:
    rng = _Rng(year * 7919 + seed)
    for _ in range(5):
        rng.next()
    wetness = 0.45 + 1.1 * rng.next()          # some years are far wetter than others
    winter = 0.5 + 1.2 * rng.next()
    days, wet = [], False
    n = 366 if dt.date(year, 12, 31).timetuple().tm_yday == 366 else 365
    for doy in range(1, n + 1):
        season = math.cos(2 * math.pi * (doy - 15) / 365.25)  # +1 mid January, -1 mid July
        chance = (0.17 + 0.09 * season) * (wetness if season > 0 else wetness * winter)
        wet = rng.next() < (min(0.75, chance + 0.28) if wet else chance)
        rain = -(9.5 + 3.5 * season) * math.log(1 - 0.999 * rng.next()) if wet else 0.0
        maxt = 26.4 + 6.6 * season + 5.0 * (rng.next() - 0.5) - (2.5 if wet else 0.0)
        mint = maxt - 13.5 - 3.0 * (rng.next() - 0.5) + (3.0 if wet else 0.0)
        mint -= max(0.0, -3.5 * season)            # colder, clearer winter nights
        radn = (19.0 + 6.5 * season) * (0.55 if wet else 1.0) * (0.9 + 0.2 * rng.next())
        days.append({"rain": round(rain, 1), "maxt": round(maxt, 1), "mint": round(mint, 1),
                     "radn": round(radn, 1)})
    return days


@functools.lru_cache(maxsize=4)
def generated(first: int = FIRST_YEAR, last: int = LAST_YEAR,
              seed: int = 0) -> dict[dt.date, dict[str, float]]:
    out: dict[dt.date, dict[str, float]] = {}
    for year in range(first, last + 1):
        day = dt.date(year, 1, 1)
        for rec in _year(year, seed):
            out[day] = rec
            day += dt.timedelta(days=1)
    return out


@functools.lru_cache(maxsize=1)
def wagga() -> dict[dt.date, dict[str, float]]:
    """For the canola example, whose real weather file is just as short. 1994 has a dry autumn and
    winter, so nothing is sown, as happens with the real file."""
    out = {d: dict(r) for d, r in generated(1991, 1996, seed=13).items()
           if dt.date(1991, 7, 1) <= d <= dt.date(1996, 6, 30)}
    for d, r in out.items():
        r["rain"] = round(r["rain"] * (1.5 if 4 <= d.month <= 10 else 0.8), 1)  # wetter winters
        if d.year == 1994 and 4 <= d.month <= 9:
            r["rain"] = round(min(r["rain"] * 0.35, 5.0), 1)
    return out


def write_met(path: str, first: int, last: int, seed: int,
              data: dict[dt.date, dict[str, float]] | None = None) -> None:
    """Write a valid APSIM .met file, from ``data`` if given."""
    data = data or generated(first, last, seed)
    by_month: dict[int, list[float]] = {}
    for day, r in data.items():
        by_month.setdefault(day.month, []).append((r["maxt"] + r["mint"]) / 2)
    means = [sum(v) / len(v) for v in by_month.values()]
    lines = ["[weather.met.weather]", "latitude = -27.50 (DECIMAL DEGREES)",
             "longitude = 151.50 (DECIMAL DEGREES)", f"tav = {sum(means) / 12:.2f} (oC)",
             f"amp = {max(means) - min(means):.2f} (oC)", "year day radn maxt mint rain",
             "() () (MJ/m^2) (oC) (oC) (mm)"]
    for day, r in data.items():
        lines.append(f"{day.year} {day.timetuple().tm_yday} {r['radn']} {r['maxt']} "
                     f"{r['mint']} {r['rain']}")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


def read_met(path: str) -> dict[dt.date, dict[str, float]]:
    """Read a .met file written by ``write_met`` (or any with the same column names)."""
    out: dict[dt.date, dict[str, float]] = {}
    cols: list[str] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if not cols:
                if "year" in parts and "day" in parts:
                    cols = parts
                continue
            if len(parts) < len(cols) or parts[0].startswith("("):
                continue
            row = dict(zip(cols, parts, strict=False))
            day = dt.date(int(row["year"]), 1, 1) + dt.timedelta(days=int(row["day"]) - 1)
            out[day] = {k: float(row[k]) for k in ("rain", "maxt", "mint", "radn")}
    if not out:
        raise ValueError(f"{path} is not a readable .met file")
    return out
