---
name: apsim-modelling
description: How to drive the APSIM Next Gen crop simulator through the apsim-mcp tools without the usual mistakes. Use when the user asks to simulate a crop, estimate yield, compare nitrogen rates, sowing dates or cultivars, run a factorial, find the economic N rate, look at soil water or drainage, run a model at several locations, chart results, or explain an .apsimx model.
---

# Using APSIM with apsim-mcp

APSIM is a daily, point-scale farming-systems model. The apsim-mcp tools give you a stateful
session over one model. Most bad answers come from a few avoidable mistakes: a clock outside the
weather record, a report that fires at the wrong time, a guessed node name, or a yield read in the
wrong units. Follow the workflow, make the checks, and report what actually ran.

For tool argument shapes, node paths, variables, units and error fixes, see
[reference.md](reference.md).

## Standard workflow

1. `list_models(filter)` to find a starting model. Bundled examples are named by crop
   (`Wheat`, `Maize`, `Sorghum`, `Barley`, `Chickpea`, ...).
2. `open_model(source, source_type)` returns a `session_id` and the model tree. Use
   `source_type="path"` for the user's own `.apsimx`.
3. `inspect(session_id)` for the tree. Then look before you edit:
   - `inspect(session_id, node_type="Models.Manager")` for the management scripts.
   - `inspect(session_id, path=<manager path>)` for a script's parameters and current values.
   - `inspect(session_id, node_type="Models.PMF.Cultivar")` for valid cultivar names.
   - The examples carry demo settings: sowing dates are for the southern hemisphere, Sorghum is
     irrigated, and Barley is sown at 6 plants/m². If they do not suit the site, ask the user.
4. `set_weather` if the user gave a location (`source="silo"` for Australian sites,
   `source="daymet"` for the United States, Canada and Mexico, `source="chirps"` for Africa,
   Latin America and South and Southeast Asia, `source="era5"` elsewhere for a finer grid and
   years from 1940). Skip it if
   the user's own file already has the weather they want. Change the soil only if asked (see
   Soil below). `set_initial_conditions` sets starting soil water and N from numbers
   a grower would know, such as "60% full".
5. `list_variables(session_id, node_path)` to find real output names. Do not guess them.
6. `add_output(session_id, variables, report_name, events)` for anything the shipped report lacks.
7. `run_model(session_id)` or `run_model(session_id, factors=[...])`. It returns a table
   manifest only. Check `ok`, the table names and the row counts.
8. `read_output(...)`: `summary` for stats (split by treatment automatically), `aggregate` with
   `group_by` for one row per treatment, `rows` to see individual seasons. `export_output`
   writes a whole table to CSV. `plot_output` draws a chart the user can see.
9. Every run is kept. `list_runs` lists them, `read_output(run_id=...)` reads an older one, and
   `compare_runs` matches two runs by year and factor. For an N-rate factorial, `n_response`
   gives the response curve and, with prices the user gives, the economic optimum.
10. `save_model(session_id, path)` if the user wants the configured model. `close_model` when done.

Sessions expire after 30 idle minutes. If a call says the session is unknown, open the model again
and re-apply the edits listed in the last provenance block.

## Checks that prevent wrong answers

**Clock inside the weather record.** APSIM stops if the clock runs past the weather data.
- `set_weather(mode="point", lat, lon, start, end)` sets every clock to 1 Jan `start` to 31 Dec
  `end`. Always pass both years.
- A freshly opened example keeps its own clock and weather file. The Wheat example runs from
  1900 and gives 77 harvests before you change anything.
- With `mode="met_file"`, the clock is not changed. Read the clock with `inspect` and, if needed,
  `edit` it (`Start`, `End` as `"YYYY-MM-DD"`) so it sits inside the file's dates.
- NASA POWER weather starts in 1984, when its solar radiation does; earlier years are refused. The
  latest months may be missing, so end at the last full year.
- A crop sown in one calendar year and harvested in the next (summer crops in the southern
  hemisphere, winter wheat in the north) loses its last season at a 31 Dec end date.

**Reports fire on events.** A report writes one row each time its event fires.
- Most crop examples report on harvest (for example `[Wheat].Harvesting`): one row per season.
  Some, such as Canola, report every day, so a mean yield from them is wrong. Check the events.
- For a daily series pass `events=["[Clock].EndOfDay"]` to `add_output`. This replaces the
  report's events; it does not add to them. `add_output` only works on a report that already
  exists, so a harvest report becomes a daily one. Read the per-season results first, or use a
  second session for the daily run.
- Daily output over many years is thousands of rows: aggregate it or use `export_output`.
- A daily flux in a harvest report (drainage, rain) is that one day's value, not a season
  total. For annual totals, report daily with a `[Clock].Today.Year as year` column and sum
  by year with `read_output(mode="aggregate")`.

**Yield units.** `Grain.Total.Wt` is g/m². The examples report `[Wheat].Grain.Total.Wt*10 as
Yield`, which is kg/ha. Divide by 1000 for t/ha. Check the expression in the report (it is in the
`inspect` output) before you state a unit.

**Names must exist.** Cultivars, managers, reports and variables are matched by name. A wrong
cultivar, report variable or report event is accepted at first and then fails the run. Take names
from `inspect`, `inspect(node_type=...)` and `list_variables`. If the cultivar list comes back
empty, keep the cultivar already in the sowing manager and say so.

**Manager parameters are strings.** Script parameters are stored as text: pass `{"Amount": "80"}`,
`{"CultivarName": "Hartog"}`, `{"StartDate": "1-may"}`. Dates in managers use APSIM's `d-mmm`
form. Read the current values first so you keep the same format.

**Sowing rules can skip years.** Rule-based sowing managers sow only when rain and soil water
conditions are met inside a window. In dry years nothing is sown and no harvest row is written.
So the number of seasons can be lower than the number of years, and can differ between
treatments. Always report how many seasons each result is based on. A yield near zero is a real
crop failure and belongs in the statistics; a missing year is a season that was never sown.

**Factorials.** `run_model(factors=[{"name": "N", "path": "[Fertilise at sowing].Script.Amount",
"values": [0, 40, 80]}])`. Rules:
- The path is `[<manager name>].Script.<parameter>`. Manager names can contain spaces. Take
  them from `inspect`; in the Wheat example they are `Sow using a variable rule`,
  `Fertilise at sowing` and `Harvest`.
- Up to 4 factors and 64 treatments. Each factor gets a result column named by `name`.
- Compare treatments with `read_output(mode="aggregate", group_by=["N"], agg={"Yield": "mean"})`,
  then again with `agg={"Yield": "count"}` for the season count. `summary` mode splits by the
  factor columns on its own; `group_by=[]` pools every treatment, which is wrong for a factorial.

**Soil.** The example's soil is rarely the user's. Options, best first:
- The user's own `.apsimx` with a measured soil.
- In Australia, an APSoil soil: `find_soils(lat, lon)` lists nearby soils with measured crop
  lower limits and PAWC per crop; `set_soil(session_id, source="apsoil", soil_name=...)` swaps
  it in. It refuses a soil that has no values for a crop the model grows.
- In the US, `set_soil(session_id, source="ssurgo", lat=..., lon=...)`: the county soil survey
  (SSURGO) component under the point, layered to 2 m. Measured water limits where the survey
  has them, Saxton & Rawls estimates where it doesn't, generic crop values. `soil_name` picks
  another component of the same map unit; the result's notes list them.
- `set_soil(session_id, lat=..., lon=...)`: ISRIC SoilGrids, a coarse 250 m global grid. Six
  layers to 1 m and generic crop values. Use it to compare regions. It is too
  coarse for decisions about one paddock.

`run_points` fetches a SoilGrids soil per site by default (`with_soil=true`); `soil_ok` and
`soil_error` show where a site fell back to the base soil. Always say which soil the numbers
come from.

## Reporting results

Every answer that uses model output should say:
- **What ran.** Model source, crop and cultivar, clock years, weather source and location, soil
  source, and every edit or factor. The `provenance` block in tool results lists the edits.
- **How many seasons** each number comes from, and the spread (p10, median, p90 or min and max),
  not only the mean.
- **Caveats.** Model estimates are not measurements. Name the input you trust least (usually the
  soil, then the starting water and nitrogen).

Do not present model output as a recommendation. "The model suggests yield stops responding above
about 80 kg N/ha at this site" is fine. "Apply 80 kg N/ha" is not, unless the model has been
checked against local trial data and the user has the economics. Say what is still needed
before anyone uses it for a decision.

If a tool returns `ok: false`, quote the error, fix the cause, and retry. Do not fill the gap
with numbers from memory.

## Worked examples

### 1. Nitrogen rate trial, wheat at Dalby QLD

User: "How does wheat yield respond to nitrogen at Dalby, 1990 to 2023?"

1. `list_models("Wheat")`, `open_model("Wheat")`.
2. `inspect(sid, node_type="Models.Manager")` lists `Sow using a variable rule`,
   `Fertilise at sowing` and `Harvest`. `inspect(sid, path=".Simulations.Simulation.Field.Fertilise
   at sowing")` shows `Amount` ("160.0"). The sowing rule sows Hartog between 1-may and 10-jul
   once its rain and soil water conditions are met.
3. `set_weather(sid, mode="point", lat=-27.18, lon=151.26, start=1990, end=2023)`.
4. `run_model(sid, factors=[{"name": "N", "path": "[Fertilise at sowing].Script.Amount",
   "values": [0, 40, 80, 120, 160]}])`.
5. `read_output(sid, table="Report", mode="aggregate", group_by=["N"], agg={"Yield": "mean"})`,
   then `agg={"Yield": "count"}`, then `mode="rows"` with `select=["N", "Yield"]` for the spread.
6. `n_response(sid, rate_column="N", yield_column="Yield")` for where yield levels off. Add
   `grain_price` and `n_price` only if the user gave them. `plot_output(sid, kind="box",
   y="Yield", group_by="N")` if they want a chart.

A real run of this (APSIM 2026.7, NASA POWER, example soil) gave harvests in 22 of the 34 years
from 1990 to 2023. Mean yield rose from about 1,220 kg/ha at 0 N to 2,650 at 80 N, then levelled
off (2,700 at 120 and 160 N). In 2016 and 2023 the crop failed (under 5 kg/ha) at 80 N and above
while the 0 N crop still yielded. A good answer gives those numbers, the 22-season count, the
spread, the failed years, and the caveats: example soil and starting N, no validation against
Dalby trials.

### 2. Daily soil water for one season

User: "Show me daily drainage and soil water for the Maize example in 2000."

1. `open_model("Maize")`, `inspect(sid)` to read the clock and weather.
2. Keep the clock as it is if it covers 2000. A run that starts on 1 January 2000 starts with the
   soil's initial water, which can be nearly full, and reports drainage that never happened. If you
   must shorten the clock, start at least two years early.
3. `list_variables(sid, "<SoilWater node path>")` to confirm `Drainage` and `SWmm`.
4. `add_output(sid, ["[Clock].Today", "[Clock].Today.Year as year", "[Clock].Today.Month as month",
   "[Soil].SoilWater.Drainage as drainage", "[Soil].SoilWater.SWmm"], report_name="Report",
   events=["[Clock].EndOfDay"])`. The report now fires daily, not at harvest.
5. `run_model(sid)`. `SWmm` comes back as one column per layer, numbered `(1)`, `(2)`, ...
   Check the exact column names in the manifest.
6. Monthly drainage totals: `read_output(sid, mode="aggregate", group_by=["year", "month"],
   agg={"drainage": "sum"})`, and report only the 2000 rows. `mode="timeseries"` averages unless
   you pass `agg`, so without it a monthly value is mm/day, not the monthly total.

### 3. Explaining a user's model

User: "What does D:\trials\kingaroy.apsimx actually do?"

1. `open_model("D:\\trials\\kingaroy.apsimx", source_type="path")`. If it is refused, the file
   is outside `APSIM_MCP_UPLOAD_DIR`; tell the user.
2. `inspect(sid)` for the simulations, clock, weather file and soil.
3. `inspect(sid, node_type="Models.Manager")`, then `inspect(sid, path=...)` on each manager for
   its parameters: sowing window and rain rule, cultivar, density, fertiliser amounts, harvest.
4. Read each report's variables and events from the `inspect` output.
5. Explain in plain words: what crop, where, which years, how it is managed, what it reports and
   when. List anything missing or odd (clock outside the weather file, no N applied, a report
   that never fires). Do not run it unless asked. `close_model(sid)`.
