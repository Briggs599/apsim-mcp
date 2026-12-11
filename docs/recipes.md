# Recipes

Worked examples. Each one has a prompt you can paste, the tool calls it usually leads to, and tips. Claude chooses the calls itself, so yours may differ a little. The node paths and manager names below come from the example models that ship with APSIM 2026.7.

1. [Find your way around a model](#1-find-your-way-around-a-model)
2. [Nitrogen rate trial](#2-nitrogen-rate-trial)
3. [Compare sowing windows](#3-compare-sowing-windows)
4. [Bad-year risk from many seasons](#4-bad-year-risk-from-many-seasons)
5. [Daily soil water and drainage](#5-daily-soil-water-and-drainage)
6. [Run one model at many towns and map it](#6-run-one-model-at-many-towns-and-map-it)
7. [Your own .apsimx: change the cultivar](#7-your-own-apsimx-change-the-cultivar)
8. [Your own weather file, then save the model](#8-your-own-weather-file-then-save-the-model)
9. [Check the soil before you trust a run](#9-check-the-soil-before-you-trust-a-run)
10. [Export everything to CSV](#10-export-everything-to-csv)

## General tips

- **Be specific.** Name the crop, the site (with coordinates if you have them), the years and the units. "Dalby, QLD (-27.18, 151.26), 1990 to 2020" beats "somewhere on the Darling Downs".
- **Ask for the edit log.** Every run and read returns the list of edits applied. Ask Claude to show it when you want to check what actually ran.
- **Ask for numbers from `read_output`**, not from memory. If Claude quotes a yield, it should come from a table it just read.
- **Use `inspect` before `edit`.** Manager and report names differ between models. Claude should look them up, not guess.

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
- `open_model` already returns the report names and their columns, so Claude often doesn't need more calls for those.
- `inspect(node_type=...)` takes an APSIM class name. Useful ones: `Models.Manager`, `Models.Report`, `Models.Clock`, `Models.PMF.Cultivar`, `Models.Soils.Soil`.
- The Wheat example has three managers: `Sow using a variable rule` (sowing window, cultivar, density), `Fertilise at sowing` (N amount) and `Harvest`.

## 2. Nitrogen rate trial

> Run a nitrogen trial on the Wheat example at Dalby, QLD (-27.18, 151.26): 0, 40, 80, 120 and 160 kg N/ha, with NASA POWER weather for 1990 to 2020. Show median yield and the spread per rate.

```text
open_model(source="Wheat")
set_weather(session_id, mode="point", lat=-27.18, lon=151.26, start=1990, end=2020)
run_model(session_id, factors=[
  {"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 40, 80, 120, 160]}
])
read_output(session_id, mode="aggregate", group_by=["N"], agg={"Yield": "median"})
read_output(session_id, mode="aggregate", group_by=["N"], agg={"Yield": "std"})
```

Tips:
- Manager parameters live under `.Script`, so the factor path is `[Manager name].Script.Parameter`.
- Each factor adds a column named after its `name`. Group by that name to compare treatments.
- `agg` takes one function per column (`mean`, `median`, `std`, `min`, `max`, `count`). For a second statistic, Claude makes a second read.
- The Wheat example already uses a Dalby weather file and runs 1900 to 2000. Use NASA POWER when you want recent years.
- Always give `set_weather` both `start` and `end`. The clock is then set to match.

## 3. Compare sowing windows

> In the Wheat example, compare sowing windows that open on 1 May, 1 June and 1 July. Which gives the highest median yield, and which the smallest spread?

```text
open_model(source="Wheat")
inspect(session_id, path=".Simulations.Simulation.Field.Sow using a variable rule")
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
- Factors are crossed. If you add `EndDate` as a second factor you get every start with every end, not matched pairs.
- Use the `spec` form when values are text, like dates.

## 4. Bad-year risk from many seasons

> Run the Wheat example at Dalby with 1985 to 2020 weather. What yield do I get in a 1-in-10 bad year, a median year and a 1-in-10 good year?

```text
open_model(source="Wheat")
set_weather(session_id, mode="point", lat=-27.18, lon=151.26, start=1985, end=2020)
run_model(session_id)
read_output(session_id, select=["Yield"])
```

Tips:
- The default `summary` mode returns n, min, p10, p50, mean, p90 and max over every row. p10 and p90 are your 1-in-10 bad and good years.
- Seasons that failed to sow or harvest can be missing. Check `n` against the number of years you asked for.
- For a year-by-year table, ask for `mode="rows"` with `select=["Clock.Today", "Yield"]`.

## 5. Daily soil water and drainage

> Add daily soil water and drainage to the Maize example, run it, and give me monthly averages. Save the daily table to D:\out\maize_daily.csv.

```text
open_model(source="Maize")
list_variables(session_id, node_path=".Simulations.Simulation.Field.Soil.SoilWater")
add_output(session_id,
  variables=["[Soil].SoilWater.SWmm", "[Soil].SoilWater.Drainage as drainage"],
  events=["[Clock].EndOfDay"])
run_model(session_id)
read_output(session_id, mode="timeseries", resample="monthly", select=["drainage"])
read_output(session_id, to_file="D:\\out\\maize_daily.csv")
```

Tips:
- Call `list_variables` before `add_output`. A name that doesn't exist gives an empty column, not an error.
- `events=["[Clock].EndOfDay"]` makes the report record every day. It replaces the report's events, so the whole report becomes daily, including columns like Yield. Read your harvest results before you do this, or open a second session for them.
- `SWmm` is a per-layer array and becomes one column per layer.
- `resample` gives means (`daily`, `monthly`, `seasonal` for calendar quarters, `yearly`). For monthly drainage totals, export the CSV or ask Claude to sum the rows.
- Daily output is large (over 4,000 rows for the 11-year Maize run). Shorten the clock or use `to_file` rather than paging rows into the chat.
- The report name defaults to `Report`. Other models use other names (the Sorghum example has `HarvestReport`), so pass `report_name` when needed.

## 6. Run one model at many towns and map it

> Run the Wheat example at these towns with 1990 to 2020 weather, keeping the example soil, and give me mean yield per town as a table I can map: Dalby (-27.18, 151.26), Toowoomba (-27.56, 151.95), Goondiwindi (-28.55, 150.31), Chinchilla (-26.74, 150.63), Roma (-26.57, 148.79), St George (-28.04, 148.58), Warwick (-28.21, 152.03), Moree (-29.47, 149.84), Narrabri (-30.33, 149.78), Emerald (-23.53, 148.16).

```text
run_points(source="Wheat", variable="Yield", agg="mean", start=1990, end=2020, with_soil=False,
  points=[{"label": "Dalby", "lat": -27.18, "lon": 151.26}, ...])
```

Tips:
- `run_points` doesn't need a session. It reopens the base model fresh for each site, downloads NASA POWER weather, runs it, and reduces `variable` to one number with `agg` (`mean`, `median`, `min`, `max`, `sum`, `last`).
- Pass `with_soil=False`. It is `True` by default, which also downloads a SoilGrids soil per site, and that download is broken for now: apsimNGpy 1.5.6 returns the same Iowa soil for every site. With `False`, every site uses the model's own soil, so the differences come from weather only.
- Always give `start` and `end`.
- `variable` must be a column the base model already reports. Wheat and Maize report `Yield`. To map something else, use your own `.apsimx` with that column (`source_type="path"`).
- Each site takes about 10 to 30 seconds. Ten sites can take five minutes. The limit is 60 per call, but a client may time out well before that.
- A site that fails returns `ok: false` with the reason, and the other sites still run.
- Ask Claude to draw the map from the returned table. The server returns numbers, not images.
- APSIM is a point model. This is ten separate site runs, not a spatial surface. Compare towns with each other rather than reading the absolute numbers as forecasts.

## 7. Your own .apsimx: change the cultivar

> Open D:\models\paddock.apsimx. Run it and show yield. Then list the wheat cultivars, change the cultivar to Scout and run again. Compare the two.

```text
open_model(source="D:\\models\\paddock.apsimx", source_type="path")
run_model(session_id)
read_output(session_id, select=["Yield"])
inspect(session_id, node_type="Models.PMF.Cultivar")
inspect(session_id, node_type="Models.Manager")
edit(session_id, node_path="<path to the sowing manager>", changes={"CultivarName": "Scout"})
run_model(session_id)
read_output(session_id, select=["Yield"])
```

Tips:
- Read the first run's results before you rerun. Each run replaces the session's results.
- For a cleaner comparison in one table, make the cultivar a factor: `{"name": "Cultivar", "spec": "[Sow using a variable rule].Script.CultivarName = Hartog, Scout"}`.
- `node_type="Models.PMF.Cultivar"` lists every cultivar for every crop in the model, which can be a long list. Ask Claude to filter it.
- Use an absolute path. If `APSIM_MCP_UPLOAD_DIR` is set, the file must be inside it.
- Your file runs with the weather, soil and management you built into it. Nothing is fetched unless you ask.

## 8. Your own weather file, then save the model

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
- Use an absolute path for the `.met` file.
- `save_model` writes the model with every edit applied. Open it in the APSIM GUI to check it, or reopen it later with `open_model(source_type="path")`.
- If `APSIM_MCP_UPLOAD_DIR` is set, the save path must be inside it.

## 9. Check the soil before you trust a run

> Open the Wheat example and show me its soil: name, layer depths, DUL, LL15 and how much water the crop can use.

```text
open_model(source="Wheat")
inspect(session_id, node_type="Models.Soils.Soil")
inspect(session_id, path=".Simulations.Simulation.Field.Soil")
inspect(session_id, path=".Simulations.Simulation.Field.Soil.Physical")
```

Tips:
- Soil often matters more than anything else you change. Check it before you compare runs or sites.
- Don't use `set_soil` for now. apsimNGpy 1.5.6 returns the same Iowa soil for any point you ask for. A fix is in progress.
- For Australian work, build the model with an APSoil profile in the APSIM GUI, then open it with `source_type="path"`.
- Even once fixed, SoilGrids is a global grid built from soil maps and models, not a survey of your paddock. Treat it as a starting point.

## 10. Export everything to CSV

> After the nitrogen trial, write the full Report table to D:\out\n_trial.csv so I can analyse it in Python.

```text
read_output(session_id, table="Report", to_file="D:\\out\\n_trial.csv")
```

Tips:
- `to_file` writes every row and skips the 1,000-row page limit. Only a short confirmation comes back to the chat.
- Add `select=[...]` to export only some columns.
- The path must end in `.csv`. If `APSIM_MCP_UPLOAD_DIR` is set, it must be inside that folder.
