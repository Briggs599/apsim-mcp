# Recipes

Worked examples. Each one has a prompt you can paste, the tool calls it usually leads to, and tips. The AI chooses the calls itself, so yours may differ a little. The prompts work in any MCP app. The node paths and manager names below come from the example models that ship with APSIM 2026.7.

1. [Find your way around a model](#1-find-your-way-around-a-model)
2. [SILO weather for an Australian site](#2-silo-weather-for-an-australian-site)
3. [A local soil from APSoil](#3-a-local-soil-from-apsoil)
4. [Starting soil water and N](#4-starting-soil-water-and-n)
5. [Nitrogen rate trial and the economic N rate](#5-nitrogen-rate-trial-and-the-economic-n-rate)
6. [Change one thing and compare with the last run](#6-change-one-thing-and-compare-with-the-last-run)
7. [Compare sowing windows in one factorial](#7-compare-sowing-windows-in-one-factorial)
8. [Yield in bad, median and good years](#8-yield-in-bad-median-and-good-years)
9. [Daily soil water and drainage](#9-daily-soil-water-and-drainage)
10. [Run one model at many towns](#10-run-one-model-at-many-towns)
11. [Your own .apsimx: change the cultivar](#11-your-own-apsimx-change-the-cultivar)
12. [Your own weather file, then save the model](#12-your-own-weather-file-then-save-the-model)

## General tips

- **Be specific.** Name the crop, the site (with coordinates if you have them), the years and the units. "Dalby, QLD (-27.18, 151.26), 1990 to 2020" is easier to act on than "somewhere on the Darling Downs".
- **Ask for the edit log.** Every run and read returns the list of edits applied. Ask the assistant to show it when you want to check what actually ran.
- **Check where a number came from.** If the assistant quotes a yield, it should come from a table it just read.
- **Use `inspect` before `edit`.** Manager and report names differ between models. The assistant should look them up, not guess.
- **Give prices yourself.** `n_response` only works out margins from prices you give it.

## 1. Find your way around a model

> List the wheat models, open Wheat, and tell me its managers, report columns and clock dates.

```text
list_models(filter="wheat")
open_model(source="Wheat")
inspect(session_id, node_type="Models.Manager")
inspect(session_id, path=".Simulations.Simulation.Field.Sow using a variable rule")
inspect(session_id, path=".Simulations.Simulation.Clock")
```

Tips:
- `open_model` already returns the report names and their columns, so the assistant often doesn't need more calls for those.
- `inspect(node_type=...)` takes an APSIM class name. Useful ones: `Models.Manager`, `Models.Report`, `Models.Clock`, `Models.PMF.Cultivar`, `Models.Soils.Soil`.
- The Wheat example has three managers: `Sow using a variable rule` (sowing window, cultivar, density), `Fertilise at sowing` (N amount) and `Harvest`. Its clock runs 1900 to 2000 on the Dalby weather file that ships with APSIM.
- For a plain-words tour of a model without running it, use the `explain_model` prompt.

## 2. SILO weather for an Australian site

> Open the Wheat example and use SILO weather for Dalby, QLD, 1990 to 2023. Use the station record, not the grid.

```text
open_model(source="Wheat")
find_weather_stations(query="Dalby")
set_weather(session_id, station=41023, start=1990, end=2023)
```

Tips:
- SILO is the Queensland Government's daily climate record for Australia, from 1889. It needs `SILO_EMAIL` set on the server; `find_weather_stations` does not.
- `station=` uses a Bureau of Meteorology station's record. `source="silo"` with `lat` and `lon` uses the 5 km grid cell instead, which works anywhere in Australia: `set_weather(session_id, source="silo", lat=-27.18, lon=151.26, start=1990, end=2023)`.
- With no years, SILO gives the last 30 complete years. Either way, the clock is set to the dates in the file.
- `find_weather_stations(lat=-27.18, lon=151.26)` lists the nearest stations with their distance.
- Results that use SILO carry its CC BY 4.0 attribution. Keep it when you publish them.
- Outside Australia, the default is NASA POWER: `set_weather(session_id, lat=..., lon=..., start=1990, end=2020)`. Its solar radiation starts in 1984, so give years from 1984 on. The Wheat example's clock starts in 1900, so a NASA POWER call without years is refused. `source="daymet"` (North America) and `"era5"` (anywhere) use finer grids, and `"chirps"` (Africa and the tropics) has more detailed rainfall.

## 3. A local soil from APSoil

> Find APSoil soils within 30 km of Dalby (-27.18, 151.26). Which one holds the most water for wheat? Put it in the model.

```text
find_soils(lat=-27.18, lon=151.26)
set_soil(session_id, source="apsoil", soil_name="<full name from find_soils>")
inspect(session_id, path=".Simulations.Simulation.Field.Soil.Physical")
```

Tips:
- APSoil holds about 1,000 soils characterised in the field, mostly in Australia, with measured crop lower limits. `find_soils` lists name, distance, soil order, depth, and plant available water capacity (PAWC, mm) per crop.
- `set_soil(source="apsoil", lat=..., lon=...)` takes the nearest soil within 30 km instead of a name.
- It refuses a soil that has no crop values for a crop the model grows, and changes nothing. Pick another soil, or ask which crops each soil covers.
- Starting water keeps the model's fraction full. Pass `fraction_full` (0 to 1) to change it, or see recipe 4.
- In the US, `set_soil(session_id, source="ssurgo", lat=..., lon=...)` takes the county soil survey's main soil at the point, to 2 m. A crop's lower limit is how dry it can make the soil. SSURGO doesn't have one for each crop, so every crop gets LL15, the soil's general wilting point. Check these if you have local data.
- Outside APSoil's coverage, `set_soil(session_id, lat=..., lon=...)` builds a soil from ISRIC SoilGrids: six layers to 1 m, with generic crop values. It comes from a global map, so treat it as a starting point.
- The soil can change the results a lot, so check it before you compare runs or sites.

## 4. Starting soil water and N

> The profile is about 60% full and a soil test shows 80 kg/ha of nitrate N in the top 90 cm. Set that as the starting point.

```text
set_initial_conditions(session_id, water_fraction_full=0.6)
set_initial_conditions(session_id, nitrate_kg_ha=80, depth_cm=90)
```

Tips:
- Give water as a fraction of plant available water capacity (`water_fraction_full`) or as mm (`water_mm`), not both. Add `ammonium_kg_ha` if the test has it.
- `depth_cm` limits every change in that call to the top of the profile, water included. Deeper layers keep their values. That is why this takes two calls.
- `filled_from="top"` (the default) fills layers to the drained upper limit from the surface down, like a wetting front. `"evenly"` gives every layer the same fraction.
- The reply has the per-layer values and the totals in mm and kg N/ha. Nothing is written if a value is out of range.
- APSIM applies these once, on the first day of the run. In a 30-year run, later seasons start from whatever the previous season left, unless the model has a reset manager.

## 5. Nitrogen rate trial and the economic N rate

> Run 0 to 200 kg N/ha in steps of 40 on this wheat model. Wheat is $350/t and N costs $1.70/kg N. What N rate pays best, and how much does that change between seasons? Chart yield by N rate.

```text
run_model(session_id, factors=[
  {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 40, 80, 120, 160, 200]}
])
read_output(session_id, mode="aggregate", group_by=["N"], agg={"Yield": "median"})
n_response(session_id, rate_column="N", yield_column="Yield", grain_price=350, n_price=1.7)
plot_output(session_id, kind="box", y="Yield", group_by="N")
```

Tips:
- Manager parameters live under `.Script`, so the factor path is `[Manager name].Script.Parameter`. Each factor adds a column named after its `name`.
- `n_response` fits two kinds of curve, linear-plateau and quadratic-plateau, for each season and for all seasons together. Both rise with N and then level off. Each time it uses the curve that fits better. For a season where yield falls at high N, it uses the best tested rate instead of a curve. It gives the agronomic optimum, which is the rate where yield levels off. With prices it also gives the economic optimum N rate (EONR) and the margin at each rate. P10, P50 and P90 show the yield and margin in a poor, a median and a good season. Its reply includes caveats, so read them with the numbers.
- `n_price` is per kg of N, not per kg of product. Urea is 46% N, so urea at $800/t is about $1.74/kg N.
- `plot_output` shows the chart in the chat and returns a short text summary, so the assistant can quote numbers without reading them off the image. Add `to_file="D:\\out\\n_trial.png"` to also save it.
- The `nitrogen_rate_trial` prompt runs this study step by step.

## 6. Change one thing and compare with the last run

> Move the sowing window two weeks later, run the same N rates again, and compare yield with the previous run year by year.

```text
edit(session_id, node_path=".Simulations.Simulation.Field.Sow using a variable rule",
     changes={"StartDate": "15-may", "EndDate": "24-jul"})
run_model(session_id, factors=[
  {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 40, 80, 120, 160, 200]}
])
compare_runs(session_id, run_a="previous", run_b="latest", variable="Yield")
```

Tips:
- Each session keeps its last 20 runs (`APSIM_MCP_MAX_RUNS`). `list_runs` shows them, with the edits made between runs.
- `compare_runs` matches rows on the factor columns both runs share, plus the year. It returns a, b, the difference and % change per group, overall stats, and the edits that differ between the two runs.
- It returns at most 100 rows, but the stats cover every group. Six N rates over more than 16 seasons go past that. Pass `by=["N"]` or `by=["year"]` for a shorter table, or run fewer years.
- Run ids look like `run2`. `latest` and `previous` also work. `read_output` and `plot_output` take `run_id` to read an older run.
- Use the same factors in both runs, or the rows won't line up.

## 7. Compare sowing windows in one factorial

> In the Wheat example, compare sowing windows that open on 1 May, 1 June and 1 July. Which gives the highest median yield, and which the smallest spread?

```text
edit(session_id, node_path=".Simulations.Simulation.Field.Sow using a variable rule",
     changes={"EndDate": "31-jul"})
run_model(session_id, factors=[
  {"name": "SowStart", "spec": "[Sow using a variable rule].Script.StartDate = 1-may, 1-jun, 1-jul"}
])
read_output(session_id, mode="aggregate", group_by=["SowStart"], agg={"Yield": "median"})
read_output(session_id, mode="aggregate", group_by=["SowStart"], agg={"Yield": "std"})
```

Tips:
- This rule does not sow on a fixed date. It sows on the first day in the window with enough rain and soil water. The window shipped is 1 May to 10 July, so a 1 July start would leave only 10 days. Widen `EndDate` first, as above.
- Factors are crossed. If you add `EndDate` as a second factor you get every start with every end, not matched pairs. To compare matched pairs, edit both dates and run each pair on its own.
- Use the `spec` form when values are text, like dates.
- The `sowing_date_comparison` prompt runs this study step by step.

## 8. Yield in bad, median and good years

> Run the Wheat example at Dalby with SILO weather for 1985 to 2020. What yield do I get in a 1-in-10 bad year, a median year and a 1-in-10 good year?

```text
open_model(source="Wheat")
set_weather(session_id, source="silo", lat=-27.18, lon=151.26, start=1985, end=2020)
run_model(session_id)
read_output(session_id, select="Yield")
```

Tips:
- The default `summary` mode returns n, min, p10, p50, mean, p90 and max. p10 and p90 are your 1-in-10 bad and good years. In a factorial, it gives these per treatment.
- Seasons that failed to sow or harvest can be missing. Check `n` against the number of years you asked for.
- `plot_output(session_id, kind="cdf", y="Yield")` draws the chance of beating each yield.
- For a year-by-year table, ask for `mode="rows"` with `select=["Clock.Today", "Yield"]`.

## 9. Daily soil water and drainage

> Add daily soil water and drainage to the Maize example, run it, give me monthly averages and a chart of drainage over time, and save the daily table to D:\out\maize_daily.csv.

```text
open_model(source="Maize")
list_variables(session_id, node_path=".Simulations.Simulation.Field.Soil.SoilWater")
add_output(session_id,
  variables=["[Soil].SoilWater.SWmm", "[Soil].SoilWater.Drainage as drainage"],
  events=["[Clock].EndOfDay"])
run_model(session_id)
read_output(session_id, mode="timeseries", resample="monthly", select=["drainage"])
plot_output(session_id, kind="line", y="drainage")
export_output(session_id, path="D:\\out\\maize_daily.csv")
```

Tips:
- Call `list_variables` before `add_output`. A name or event that doesn't exist makes the next run fail.
- `events=["[Clock].EndOfDay"]` makes the report record every day. It replaces the report's events, so the whole report becomes daily, including columns like Yield. Read your harvest results first; they stay readable as the previous run.
- `SWmm` is a per-layer array and becomes one column per layer.
- `resample` (`daily`, `monthly`, `seasonal` for calendar quarters, `yearly`) gives means unless you pass `agg`. For monthly drainage totals, add `agg={"drainage": "sum"}`.
- Daily output is large (over 4,000 rows for the 11-year Maize run). Export it rather than paging rows into the chat.
- `export_output` won't replace an existing file unless you pass `overwrite=True`. The path must end in `.csv`.
- The report name defaults to `Report`. Other models use other names (the Sorghum example has `HarvestReport`), so pass `report_name` when needed.
- The `soil_water_balance` prompt adds the usual water balance outputs and checks that they add up.

## 10. Run one model at many towns

> Run the Wheat example at these towns with SILO weather for 1990 to 2020, and give me mean yield per town as a table I can map: Dalby (-27.18, 151.26), Toowoomba (-27.56, 151.95), Goondiwindi (-28.55, 150.31), Roma (-26.57, 148.79), Moree (-29.47, 149.84), Emerald (-23.53, 148.16).

```text
run_points(source="Wheat", variable="Yield", agg="mean", start=1990, end=2020,
  weather_source="silo", points=[{"label": "Dalby", "lat": -27.18, "lon": 151.26}, ...])
```

Tips:
- `run_points` doesn't need a session. It opens a fresh copy of the base model for each site, attaches that site's weather and a SoilGrids soil, runs it, and reduces `variable` to one number with `agg` (`mean`, `median`, `min`, `max`, `sum`, `last`).
- Pass `with_soil=False` to keep the model's own soil at every site, so differences come from weather only. `soil_ok` and `soil_error` show when a site fell back to the model's soil.
- `variable` must be a column the base model already reports. Wheat and Maize report `Yield`. To map something else, use your own `.apsimx` with that column (`source_type="path"`).
- Each site takes about 10 to 30 seconds. The limit is 60 sites per call, but a client may time out well before that. A site that fails returns `ok: false` with the reason, and the others still run.
- Ask the assistant to draw the map from the returned table.
- APSIM simulates one point at a time, so this is one run per town. Use it to compare the towns with each other. The numbers aren't forecasts.
- The `yield_at_locations` prompt runs this study step by step.

## 11. Your own .apsimx: change the cultivar

> Open D:\models\paddock.apsimx and run it. Then list the wheat cultivars, change the cultivar to Scout, run again and compare yield with the first run.

```text
open_model(source="D:\\models\\paddock.apsimx", source_type="path")
run_model(session_id)
inspect(session_id, node_type="Models.PMF.Cultivar")
inspect(session_id, node_type="Models.Manager")
edit(session_id, node_path="<path to the sowing manager>", changes={"CultivarName": "Scout"})
run_model(session_id)
compare_runs(session_id, run_a="previous", run_b="latest", variable="Yield")
```

Tips:
- `open_model` works on a scratch copy, so your file is not changed until you `save_model` over it.
- For both cultivars in one table, make the cultivar a factor: `{"name": "Cultivar", "spec": "[Sow using a variable rule].Script.CultivarName = Hartog, Scout"}`.
- `node_type="Models.PMF.Cultivar"` lists every cultivar for every crop in the model, which can be a long list. Ask the assistant to filter it.
- Use an absolute path. A relative path is read from `APSIM_MCP_UPLOAD_DIR` if set, else from the folder the server started in. If `APSIM_MCP_UPLOAD_DIR` is set, the file must be inside it.
- Your file runs with the weather, soil and management you built into it. Nothing is downloaded unless you ask.

## 12. Your own weather file, then save the model

> Use my weather file D:\met\emerald.met with the Sorghum example, run 1995 to 2020, and save it as D:\models\sorghum_emerald.apsimx.

```text
open_model(source="Sorghum")
set_weather(session_id, mode="met_file", met_path="D:\\met\\emerald.met")
inspect(session_id, node_type="Models.Clock")
edit(session_id, node_path=".Simulations.Continuous_Sorghum.Clock",
     changes={"Start": "1995-01-01", "End": "2020-12-31"})
run_model(session_id)
read_output(session_id, table="HarvestReport")
save_model(session_id, path="D:\\models\\sorghum_emerald.apsimx")
```

Tips:
- Attaching a `.met` file does not change the clock. Set the clock to years your file covers.
- `save_model` writes the model with every edit applied, and replaces a file that is already there. Open it in the APSIM GUI to check it, or reopen it later with `open_model(source_type="path")`.
- If `APSIM_MCP_UPLOAD_DIR` is set, the `.met` file and the save path must be inside it.
