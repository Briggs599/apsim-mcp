"""MCP prompts: step-by-step study plans for common APSIM questions.

Each prompt returns one user message that names the tools to call, in order, and the checks
to make along the way. Any MCP client that supports prompts can use them (in Claude Code they
show up as slash commands).

The builders are plain functions with string arguments, because MCP sends prompt arguments as
strings. They parse and check their own inputs and raise ValueError with a clear message.
``register_prompts(mcp)`` adds them to a FastMCP server; nothing here imports fastmcp.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from collections.abc import Callable
from typing import Any, Optional

# NASA POWER daily data: meteorology from 1981, solar radiation from 1984.
_POWER_MET_START = 1981
_POWER_SOLAR_START = 1984
_MAX_POINTS = 60  # matches primitives._MAX_POINTS for run_points


# ---------------------------------------------------------------------------
# argument parsing
# ---------------------------------------------------------------------------
def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _num(value: Any) -> str:
    """Format a number without a trailing .0 (80.0 -> '80', 27.5 -> '27.5')."""
    f = float(value)
    return str(int(f)) if f.is_integer() else repr(f)


def _parse_float(value: Any, name: str, lo: float, hi: float) -> float:
    try:
        f = float(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}.") from None
    if not lo <= f <= hi:
        raise ValueError(f"{name} must be between {_num(lo)} and {_num(hi)}, got {_num(f)}.")
    return f


def _parse_year(value: Any, name: str) -> int:
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}", text):
        raise ValueError(f"{name} must be a four-digit year, got {value!r}.")
    return int(text)


def _parse_years(start: Any, end: Any) -> tuple[int, int]:
    s, e = _parse_year(start, "start_year"), _parse_year(end, "end_year")
    if e < s:
        raise ValueError(f"end_year ({e}) is before start_year ({s}).")
    return s, e


def _parse_numbers(text: Any, name: str) -> list[float]:
    """'0, 40, 80' or '[0, 40, 80]' or '0 40 80' -> [0.0, 40.0, 80.0]."""
    parts = [p for p in re.split(r"[\s,;\[\]]+", str(text or "")) if p]
    if not parts:
        raise ValueError(f"{name} needs at least one number, e.g. '0, 40, 80'.")
    out = []
    for p in parts:
        try:
            out.append(float(p))
        except ValueError:
            raise ValueError(f"{name}: {p!r} is not a number.") from None
    if any(v < 0 for v in out):
        raise ValueError(f"{name} cannot be negative.")
    return out


def _parse_list(text: Any) -> list[str]:
    """'1-may, 15-may; 1-jun' -> ['1-may', '15-may', '1-jun']."""
    return [p.strip() for p in re.split(r"[,;\n]+", str(text or "")) if p.strip()]


def _parse_locations(text: Any) -> list[dict[str, Any]]:
    """Accept a JSON list of {label, lat, lon} objects, or one site per line or per ';' as
    'label lat lon' (label optional, commas allowed): 'Dalby -27.18 151.26; Emerald, -23.52,
    148.16'."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("locations is empty. Give sites as 'Dalby -27.18 151.26; Emerald "
                         "-23.52 148.16' or a JSON list of {label, lat, lon}.")
    points: list[dict[str, Any]] = []
    if raw.startswith("["):
        try:
            items = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ValueError(f"locations looks like JSON but does not parse: {e}.") from None
        if not isinstance(items, list):
            raise ValueError("locations JSON must be a list of {label, lat, lon} objects.")
        for i, it in enumerate(items):
            if not isinstance(it, dict) or "lat" not in it or "lon" not in it:
                raise ValueError(f"location {i + 1} needs 'lat' and 'lon'.")
            points.append({
                "label": str(it.get("label") or f"site_{i + 1}"),
                "lat": _parse_float(it["lat"], f"location {i + 1} lat", -90, 90),
                "lon": _parse_float(it["lon"], f"location {i + 1} lon", -180, 180),
            })
    else:
        for i, chunk in enumerate(c for c in re.split(r"[;\n]+", raw) if c.strip()):
            tokens = [t for t in re.split(r"[\s,]+", chunk.strip()) if t]
            numeric = [bool(re.fullmatch(r"[-+]?\d+(\.\d+)?", t)) for t in tokens]
            if len(tokens) < 2 or not (numeric[-1] and numeric[-2]):
                raise ValueError(f"location {chunk.strip()!r} needs a latitude and a longitude, "
                                 "e.g. 'Dalby -27.18 151.26'.")
            if any(numeric[j] and numeric[j + 1] for j in range(len(numeric) - 3)):
                raise ValueError(f"location {chunk.strip()!r} looks like more than one site. "
                                 "Separate sites with ';' or a new line.")
            label = " ".join(tokens[:-2]) or f"site_{i + 1}"
            points.append({
                "label": label,
                "lat": _parse_float(tokens[-2], f"{label} lat", -90, 90),
                "lon": _parse_float(tokens[-1], f"{label} lon", -180, 180),
            })
    if len(points) > _MAX_POINTS:
        raise ValueError(f"too many locations ({len(points)}); run_points takes at most "
                         f"{_MAX_POINTS} per call.")
    return points


def _source_type(source: str) -> str:
    return "path" if source.strip().lower().endswith(".apsimx") else "example"


# ---------------------------------------------------------------------------
# shared text
# ---------------------------------------------------------------------------
def _weather_notes(start: int, end: int, this_year: Optional[int] = None) -> str:
    """Checks on a NASA POWER year range, as text for the prompt."""
    this_year = this_year or _dt.date.today().year
    notes = []
    other = ("Tell me, and keep my years by using SILO in Australia (`silo`, from 1889) or ERA5 "
             "elsewhere (`era5`, from 1940) as the weather source instead.")
    if start < _POWER_MET_START:
        notes.append(f"NASA POWER has no daily data before {_POWER_MET_START}. {other}")
    elif start < _POWER_SOLAR_START:
        notes.append(f"NASA POWER solar radiation starts in {_POWER_SOLAR_START}. {other}")
    if end >= this_year:
        notes.append(f"{end} is not a complete year in NASA POWER yet. End at {this_year - 1} "
                     "and tell me.")
    return " ".join(notes) if notes else "The years are inside the NASA POWER record."


def _reporting(crop_yield: bool = True) -> str:
    """The reporting rules attached to every prompt that runs a model."""
    lines = [
        "When you report:",
        "- Say what ran: model, crop, cultivar, sowing rule, clock years, weather source and "
        "location,\n  soil source, and every edit and factor (the provenance block lists them).",
    ]
    if crop_yield:
        lines += [
            "- Say how many seasons each number comes from. Fewer seasons than years usually "
            "means the\n  sowing rule skipped dry years. A yield near zero is a failed crop and "
            "stays in the numbers.",
            "- Show the spread (median, p10, p90 or min and max), not only the mean.",
            "- Say the yield unit and how you know it (the report expression).",
        ]
    else:
        lines += ["- Show the spread between years, not only the long-run average."]
    lines += [
        "- Say that these are model estimates, and do not turn them into a recommendation. Say what "
        "is\n  still needed before using them for a decision: checking against local measurements, a "
        "measured\n  soil, and measured soil water and N at the start.",
        "- If a tool returns ok=false, show the error and fix the cause. Do not fill gaps with "
        "numbers\n  from memory.",
        "- Close the session with `close_model` when you are done.",
    ]
    return "\n".join(lines)


def _open_crop_steps(crop: str) -> str:
    return f"""\
1. Call `list_models(filter="{crop}")` and open the base {crop} example with
   `open_model(source=<name>, source_type="example")`. If there is no {crop} example, stop and
   tell me which crops are available.
2. Call `inspect(session_id, node_type="Models.Manager")`, then `inspect(session_id, path=...)`
   on each manager. Note the sowing rule (window, rain and soil water conditions, cultivar,
   density), the fertiliser manager (its name, the parameter that sets the amount, and when it
   applies N), any irrigation, and the harvest rule. Manager parameters are strings. The examples
   carry demo settings: sowing dates are for the southern hemisphere, Sorghum is irrigated, and
   Barley is sown at 6 plants/m2. If they do not suit my site, ask me before you run."""


# ---------------------------------------------------------------------------
# prompts
# ---------------------------------------------------------------------------
def nitrogen_rate_trial(
    crop: str, lat: str, lon: str, start_year: str, end_year: str,
    rates: str = "0, 40, 80, 120, 160",
) -> str:
    """Plan and run a nitrogen rate factorial for one crop at one site, then report the
    yield response with season counts, spread and caveats.

    Args:
        crop: Crop with a bundled APSIM example, e.g. Wheat, Maize, Sorghum, Barley.
        lat: Site latitude in decimal degrees, e.g. -27.18.
        lon: Site longitude in decimal degrees, e.g. 151.26.
        start_year: First year of the run, e.g. 1990. NASA POWER solar data starts in 1984.
        end_year: Last full year of the run, e.g. 2023.
        rates: N rates in kg N/ha, comma separated. Default: 0, 40, 80, 120, 160.
    """
    crop = crop.strip()
    la = _parse_float(lat, "lat", -90, 90)
    lo = _parse_float(lon, "lon", -180, 180)
    s, e = _parse_years(start_year, end_year)
    levels = _parse_numbers(rates, "rates")
    values = "[" + ", ".join(_num(v) for v in levels) + "]"
    rate_text = ", ".join(_num(v) for v in levels)
    return f"""\
Run a nitrogen rate trial for {crop} at latitude {_num(la)}, longitude {_num(lo)}, {s} to {e}, \
with N rates of {rate_text} kg N/ha. Use the apsim-mcp tools and follow these steps.

{_open_crop_steps(crop)}
3. Call `set_weather(session_id, mode="point", lat={_num(la)}, lon={_num(lo)}, start={s}, \
end={e})`. This sets the clock to 1 Jan {s} to 31 Dec {e}. {_weather_notes(s, e)}
4. Soil: keep the example soil and say so, unless I asked for a local one. In Australia,
   `find_soils(lat={_num(la)}, lon={_num(lo)})` lists nearby APSoil soils with measured crop
   lower limits; attach one with `set_soil(session_id, source="apsoil", soil_name=<name>)`.
5. Check the report with `inspect(session_id)`: it should fire at harvest and have a yield
   column. Note the yield expression and its unit (`Grain.Total.Wt*10` is kg/ha).
6. Run the factorial:
   `run_model(session_id, factors=[{{"name": "N", "path": "[<fertiliser manager>].Script.\
<amount parameter>", "values": {values}}}])`
   using the names from step 2. Check `ok`, the table name and the row count.
7. Read the results by treatment (summary mode also splits by the N factor, but aggregate gives
   one clean row per rate):
   - `read_output(session_id, table=<report>, mode="aggregate", group_by=["N"],
     agg={{"Yield": "mean"}})` (use the yield column name from step 5)
   - the same call with `agg={{"Yield": "count"}}` for the number of seasons per rate
   - `read_output(session_id, table=<report>, mode="rows", select=["N", "Yield"])`, paging with
     `offset` if needed, for the spread and the worst years
8. Call `n_response(session_id, rate_column="N", yield_column=<yield column>, table=<report>)`
   for the response curve, where yield levels off, and P10/P50/P90 yield per rate. Pass
   `grain_price` ($/t) and `n_price` ($/kg N) only if I gave them; never make prices up.
9. Answer with a table: N rate, seasons, mean, median, p10 and p90 yield, and the extra yield per
   extra kg of N between neighbouring rates. Say where the response levels off and how much that
   point moves between good and poor seasons. If I want a chart, use
   `plot_output(session_id, kind="box", y=<yield column>, group_by="N", table=<report>)`.

{_reporting()}"""


def sowing_date_comparison(
    crop: str, lat: str, lon: str, start_year: str, end_year: str, sowing_dates: str = "",
) -> str:
    """Compare sowing dates for one crop at one site with a factorial, and report yield by
    date with the real sowing dates, season counts and caveats.

    Args:
        crop: Crop with a bundled APSIM example, e.g. Wheat, Maize, Sorghum.
        lat: Site latitude in decimal degrees, e.g. -27.18.
        lon: Site longitude in decimal degrees, e.g. 151.26.
        start_year: First year of the run, e.g. 1990. NASA POWER solar data starts in 1984.
        end_year: Last full year of the run, e.g. 2023.
        sowing_dates: Dates in APSIM's d-mmm form, comma separated, e.g. 1-may, 15-may, 1-jun.
            Leave empty to let the model pick 3 or 4 dates across the example's sowing window.
    """
    crop = crop.strip()
    la = _parse_float(lat, "lat", -90, 90)
    lo = _parse_float(lon, "lon", -180, 180)
    s, e = _parse_years(start_year, end_year)
    dates = _parse_list(sowing_dates)
    for d in dates:
        if not re.fullmatch(r"\d{1,2}-[A-Za-z]{3}", d):
            raise ValueError(f"sowing date {d!r} is not in d-mmm form, e.g. 15-may.")
    if dates:
        date_text = f"these sowing dates: {', '.join(dates)}"
        date_values = "[" + ", ".join(f'"{d.lower()}"' for d in dates) + "]"
        choose = "Use the dates I gave."
    else:
        date_text = "3 or 4 sowing dates that you choose"
        date_values = '["<date 1>", "<date 2>", "<date 3>"]'
        choose = ("I did not give dates. Pick 3 or 4 dates, about two weeks apart, across the "
                  "sowing window in the example's sowing rule, and tell me which you picked.")
    return f"""\
Compare {date_text} for {crop} at latitude {_num(la)}, longitude {_num(lo)}, {s} to {e}. \
Use the apsim-mcp tools and follow these steps.

{_open_crop_steps(crop)}
3. Call `set_weather(session_id, mode="point", lat={_num(la)}, lon={_num(lo)}, start={s}, \
end={e})`. {_weather_notes(s, e)}
4. Choose the dates. {choose} Dates use APSIM's d-mmm form, e.g. 15-may.
5. Decide how to set the date, and tell me which way you chose:
   - If there is a fixed-date sowing manager, vary its date parameter.
   - If sowing is rule-based (a window plus rain and soil water conditions), vary the window's
     start date (often `StartDate`). Make sure the window's end date is after the latest date;
     `edit` it if not. This compares the earliest allowed sowing date: the rule can still wait
     for rain. To compare the dates themselves, first `edit` the rain and soil water conditions
     to "-1" so the crop is sown on the first day of the window ("0" still waits for rain,
     because the rule needs more than its trigger). Say which you did.
6. Add the real sowing date to the report so you can see when the crop went in:
   `add_output(session_id, ["[{crop}].SowingDate as sow_date"], report_name=<report>)`. If the
   run fails on that name, check it with `list_variables` on the {crop} node.
7. Run the factorial:
   `run_model(session_id, factors=[{{"name": "SowDate", "path": "[<sowing manager>].Script.\
<date parameter>", "values": {date_values}}}])`. Check `ok` and the row count.
8. Read the results by treatment:
   - `read_output(session_id, table=<report>, mode="aggregate", group_by=["SowDate"],
     agg={{"Yield": "mean"}})`, then with `agg={{"Yield": "count"}}` for seasons per date
   - `mode="rows"` with `select=["SowDate", "sow_date", "Yield"]` for the spread and the real
     sowing dates
   Sort the dates by calendar order, not as text.
9. Answer with a table: target date, seasons sown, typical real sowing date, mean, median, p10
   and p90 yield. Note the years where nothing was sown.
10. Add this caveat: the APSIM crop models may not include frost or heat damage around
    flowering, which often decides early versus late sowing in practice. Check whether this
    crop model does before you draw a conclusion about the earliest dates.

{_reporting()}"""


def yield_at_locations(
    crop: str, locations: str, start_year: str = "1990", end_year: str = "2020",
) -> str:
    """Run one crop at several sites with run_points and compare mean yield between them.

    Args:
        crop: Crop with a bundled APSIM example, e.g. Wheat, Maize, Sorghum.
        locations: Sites as 'label lat lon', separated by ';' or new lines, e.g.
            'Dalby -27.18 151.26; Emerald -23.52 148.16'. A JSON list of {label, lat, lon}
            also works. Up to 60 sites.
        start_year: First year of the run. Default 1990.
        end_year: Last full year of the run. Default 2020.
    """
    crop = crop.strip()
    points = _parse_locations(locations)
    s, e = _parse_years(start_year, end_year)
    pts_json = json.dumps(points)
    minutes = max(1, round(len(points) * 20 / 60))
    return f"""\
Compare simulated {crop} yield at {len(points)} site(s), {s} to {e}. Use the apsim-mcp tools \
and follow these steps.

Sites: {pts_json}

1. Call `list_models(filter="{crop}")` and pick the base {crop} example. If there is none, stop
   and tell me which crops are available.
2. Open it with `open_model` and check its report with `inspect(session_id)`. `run_points` reads
   one column by name, and this plan uses `Yield`.
   - If `Yield` is there and the report fires at harvest, note its expression and unit, then
     `close_model`.
   - If not, call `add_output(session_id, ["[{crop}].Grain.Total.Wt*10 as Yield"],
     report_name=<report>, events=["[{crop}].Harvesting"])` (kg/ha). Some examples, such as
     Canola, report every day, and `run_points` would average every day of the run. Save it with
     `save_model(session_id, <path>.apsimx)`, and use that file below with `source_type="path"`.
3. Weather years: {_weather_notes(s, e)}
4. Soil: with `with_soil=true` (the default) each site gets a SoilGrids soil for its own point,
   six layers to 1 m with generic crop values. With `with_soil=false` every site keeps the
   example soil, so differences between sites are climate only. Use `true` unless I asked to
   compare climate alone, and tell me which you used.
5. Call `run_points(source=<example name or saved path>, points=<the sites above>,
   variable="Yield", agg="mean", start={s}, end={e}, with_soil=true)`. For Australian sites,
   add `weather_source="silo"` if the server has SILO set up. Expect about {minutes}
   minute(s): each site downloads weather and runs on its own.
6. Check every site: `ok`, `n_rows` (seasons with a harvest), `soil_ok` and `soil_error`. List
   failed sites, and sites that fell back to the example soil, with the reason. Do not drop
   them silently.
7. Answer with a table: site, lat, lon, mean yield and seasons. Rank the sites. If I want a
   map, draw it from this table. `run_points` returns one number per site, so there is no
   spread per site. Say so. If I want the spread at one site, run that site with `run_model`.
8. Add these caveats. Each site is its own run on gridded weather, so name the source. NASA POWER,
   the default, has a coarse grid and rainfall is its weakest part. Compare sites with each other,
   and do not read the numbers as expected paddock yields. SoilGrids soils come from a coarse
   global map. Every site uses the example's demo management (cultivar, density, any irrigation,
   and sowing dates for the southern hemisphere), which may not suit all of them.

{_reporting()}"""


def explain_model(source: str) -> str:
    """Open an APSIM model and explain in plain words what it simulates and how, without
    running it.

    Args:
        source: A bundled example name (e.g. Wheat) or a path to a .apsimx file.
    """
    source = source.strip()
    if not source:
        raise ValueError("source is empty. Give an example name like Wheat or a .apsimx path.")
    st = _source_type(source)
    return f"""\
Explain what the APSIM model "{source}" does. Use the apsim-mcp tools, read it, and do not run \
it unless I ask.

1. Call `open_model(source={json.dumps(source)}, source_type="{st}")`. If a path is refused, it
   is outside the allowed upload folder (APSIM_MCP_UPLOAD_DIR); tell me.
2. Call `inspect(session_id)` for the tree: simulations, zones, crops, reports, weather and soil.
   Also try `inspect(session_id, node_type="Models.Factorial.Experiment")` to see whether it is
   an experiment with factors.
3. Read the clock (`inspect(session_id, path=<Clock path>)`) and the weather node. Note the
   weather file and whether the clock years sit inside it.
4. Call `inspect(session_id, node_type="Models.Manager")`, then `inspect(session_id, path=...)`
   on each manager. Pull out the sowing rule (window, rain and soil water conditions, cultivar,
   density, depth, row spacing), fertiliser (amount, timing), irrigation, tillage and harvest.
5. For each report, note its variables and the events that trigger it (harvest only, or daily).
   Note the yield expression and its unit.
6. Look at the soil: `inspect(session_id, path=<Soil path>)` and its Physical, Water, NO3 and
   NH4 children if present. Note depth, number of layers, plant available water if shown, and
   starting water and N.
7. Explain it to me in plain words, in this order: what crop(s) and where, which years, how the
   crop is managed, what the soil is, what the model reports and when, and what questions it
   is set up to answer.
8. List anything missing or odd: a clock outside the weather file, no N applied, a cultivar not
   suited to the location, a report that never fires, a very shallow soil.
9. Call `close_model(session_id)`."""


def soil_water_balance(
    source: str = "Wheat", lat: str = "", lon: str = "", start_year: str = "",
    end_year: str = "",
) -> str:
    """Run a model with a daily water report and give annual rain, runoff, drainage and soil
    evaporation, with a water balance check.

    Args:
        source: A bundled example name (default Wheat) or a path to a .apsimx file.
        lat: Optional site latitude. With lon, fetches NASA POWER weather for the site.
        lon: Optional site longitude.
        start_year: First year. Needed with lat and lon; otherwise optional.
        end_year: Last full year. Needed with lat and lon; otherwise optional.
    """
    source = (source or "Wheat").strip()
    st = _source_type(source)
    has_site = not (_blank(lat) and _blank(lon))
    has_years = not (_blank(start_year) and _blank(end_year))
    if has_site:
        if _blank(lat) or _blank(lon):
            raise ValueError("give both lat and lon, or neither.")
        la = _parse_float(lat, "lat", -90, 90)
        lo = _parse_float(lon, "lon", -180, 180)
        if not has_years:
            raise ValueError("with lat and lon, also give start_year and end_year.")
    if has_years:
        s, e = _parse_years(start_year, end_year)

    if has_site:
        where = f" at latitude {_num(la)}, longitude {_num(lo)}, {s} to {e}"
        weather_step = (
            f"Call `set_weather(session_id, mode=\"point\", lat={_num(la)}, lon={_num(lo)}, "
            f"start={s}, end={e})`. {_weather_notes(s, e)}")
    elif has_years:
        where = f", {s} to {e}, on the model's own weather"
        weather_step = (
            "Keep the model's own weather. Read the weather node and clock with `inspect`. "
            f"`edit` the clock to Start \"{s}-01-01\", End \"{e}-12-31\", but only if the weather "
            "file covers those years; if not, tell me the years it does cover.")
    else:
        where = " on the model's own weather and clock"
        weather_step = ("Keep the model's own weather and clock. Read both with `inspect` and "
                        "check the clock sits inside the weather file's years.")

    return f"""\
Work out the soil water balance for the APSIM model "{source}"{where}. Use the apsim-mcp tools \
and follow these steps.

1. Call `open_model(source={json.dumps(source)}, source_type="{st}")`, then `inspect(session_id)`
   for the tree. Find the Soil node and its water balance child (often `SoilWater`).
2. {weather_step}
3. Call `list_variables(session_id, <SoilWater node path>)` and confirm the names for drainage,
   runoff, soil evaporation and layer water (often `Drainage`, `Runoff`, `Es`, `SWmm`). Also find
   the crop's water uptake or transpiration: names differ between crop models, so look with
   `list_variables` on the crop's leaf or root node. Do not guess names. If the model has no
   crop, leave that term out.
4. Make the report daily. `add_output` only edits an existing report and its `events` replace
   the old ones, so the harvest report becomes a daily one. Call:
   `add_output(session_id, ["[Clock].Today", "[Clock].Today.Year as year",
   "[Weather].Rain as rain", "[Soil].SoilWater.Runoff as runoff",
   "[Soil].SoilWater.Drainage as drainage", "[Soil].SoilWater.Es as soil_evap",
   "[Soil].SoilWater.SWmm", <crop uptake> as crop_uptake], report_name=<report>,
   events=["[Clock].EndOfDay"])`
   using the names you confirmed in step 3.
5. Call `run_model(session_id)`. Check `ok`, the row count (about 365 per year), and that every
   new column is listed. `SWmm` comes back as one column per layer.
6. Annual totals: `read_output(session_id, table=<report>, mode="aggregate", group_by=["year"],
   agg={{"rain": "sum", "runoff": "sum", "drainage": "sum", "soil_evap": "sum",
   "crop_uptake": "sum"}})`. `mode="timeseries"` averages unless you pass `agg`, so
   without it you get mm/day, not totals.
7. Change in storage: read the first and last rows (`mode="rows"`, `limit=1`, `offset=0` and
   `offset=<rows - 1>`) and add up the `SWmm` layer columns on each day.
8. Check the balance over the whole run: rain - runoff - drainage - soil_evap - crop_uptake
   should be close to the change in storage. If the gap is more than about 5% of rain, find the
   missing term (for example a missing uptake variable, or irrigation) before you report.
9. Answer with a table by year (rain, runoff, drainage, soil evaporation, crop uptake, all in
   mm) and the long-run averages. Give the share of rain lost to drainage, runoff and soil
   evaporation, and the balance check result. Offer the daily data as a CSV via
   `export_output(session_id, <path>.csv, table=<report>)`.

{_reporting(crop_yield=False)}"""


PROMPTS: tuple[Callable[..., str], ...] = (
    nitrogen_rate_trial,
    sowing_date_comparison,
    yield_at_locations,
    explain_model,
    soil_water_balance,
)


def register_prompts(mcp: Any) -> None:
    """Add every prompt in PROMPTS to a FastMCP server. The function name is the prompt name
    and its docstring is the description."""
    for fn in PROMPTS:
        mcp.prompt(fn)
