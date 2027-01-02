# apsim-mcp reference

Detail behind [SKILL.md](SKILL.md). Read the section you need.

## Tools at a glance

| Tool | Key arguments | Returns | Watch for |
|---|---|---|---|
| `list_models` | `filter` | example names | Names are file stems, e.g. `Wheat`. |
| `open_model` | `source`, `source_type` (`example` or `path`) | `session_id`, node paths, reports, plants | A path must be a `.apsimx` inside `APSIM_MCP_UPLOAD_DIR` if that is set. |
| `inspect` | `path` or `node_type` | tree, one node's parameters, or names of a type | A wrong path is an error. An empty `node_type` list means the model has none, or the class name is wrong. |
| `edit` | `node_path`, `changes`, `replace` | old and new values | Text for a number and the wrong number of soil layers are refused at once. Most other values are checked at the run. `replace=True` resets a report's `VariableNames` instead of adding to it. |
| `set_weather` | `mode`, `lat`, `lon`, `start`, `end`, `met_path`, `source`, `station` | source and years | Point mode: both years or neither (then the Clock's years for NASA POWER, the last 30 full years for the rest). NASA POWER from 1984; `source="silo"` for Australia; `source="daymet"` for North America (from 1980); `source="chirps"` for Africa and the tropics (from 1984); `source="era5"` worldwide from 1940. Met mode leaves the clock alone. |
| `find_weather_stations` | `query` or `lat`, `lon` | SILO stations | Australia only. Pass an `id` to `set_weather(station=...)`. |
| `set_soil` | `lat`, `lon`, `source`, `soil_name`, `fraction_full` | source used | `isric`: SoilGrids, 6 layers to 1 m. `apsoil`: a measured Australian soil. `ssurgo`: the US soil survey component at the point, to 2 m. |
| `find_soils` | `lat`, `lon`, `radius_km` | nearest APSoil soils | Names to pass to `set_soil(source="apsoil")`, with PAWC per crop. |
| `set_initial_conditions` | `water_fraction_full` or `water_mm`, `nitrate_kg_ha`, `ammonium_kg_ha`, `depth_cm` | per-layer values | Start values: applied once, on the Clock start date. |
| `list_variables` | `node_path` (full path from `inspect`) | member names | Some members are sub-nodes; inspect them a level deeper. |
| `add_output` | `variables`, `report_name`, `events` | added variables | Report must exist. `events` replaces the report's events. |
| `run_model` | `factors`, `permutation` | table names, row counts, columns | Never returns data. Max 4 factors, 64 treatments. |
| `run_points` | `source`, `points`, `variable`, `agg`, `start`, `end`, `with_soil`, `weather_source` | one value per point | Reloads the base model at every point, so session edits do not apply. Max 60 points, ~10-30 s each. |
| `read_output` | `table`, `mode`, `select`, `group_by`, `agg`, `run_id` | stats or rows | `summary` splits by treatment; `group_by=[]` pools. Max 1000 rows per page. |
| `export_output` | `path`, `table`, `select`, `overwrite` | path written | Whole table to CSV. Will not replace a file unless `overwrite=true`. |
| `plot_output` | `kind`, `y`, `x`, `group_by`, `run_id` | image and a text summary | Kinds: line, box, scatter, bar, cdf. At most 40 groups. |
| `list_runs` | `session_id` | stored runs | The last 20 runs of the session, with edits between them. |
| `compare_runs` | `run_a`, `run_b`, `variable`, `by` | a, b, diff per group | Run ids like `run2`, `latest`, `previous`. |
| `n_response` | `rate_column`, `yield_column`, `grain_price`, `n_price` | curves, optimum N, risk per rate | Needs an N-rate factorial. Never make prices up. |
| `save_model` | `path` (`.apsimx`) | path written | Writes the current edited model. |
| `close_model` | `session_id` | whether a session was closed | Safe to call twice. |

`run_points` and session edits: to run many sites on an edited model, `save_model` it first, then
call `run_points(source=<saved path>, source_type="path", ...)`.

## Addressing nodes

- Tool `node_path` arguments take full tree paths, as printed by `inspect`:
  `.Simulations.Simulation.Clock`, `.Simulations.Simulation.Field.Report`,
  `.Simulations.Simulation.Field.Soil.Physical`, `.Simulations.Simulation.Field.Fertilise at
  sowing` (names can contain spaces).
- Report variables and factor paths use APSIM's bracket form: `[Name].Child.Property`, where
  `Name` is a node name anywhere in scope. Manager parameters live under `.Script`:
  `[Fertilise at sowing].Script.Amount`.
- Managers in the Wheat example (APSIM 2026.7):
  - `Sow using a variable rule`: `Crop`, `StartDate` ("1-may"), `EndDate` ("10-jul"), `MinESW`,
    `MinRain`, `RainDays`, `CultivarName` ("Hartog"), `SowingDepth`, `RowSpacing`, `Population`.
  - `Fertilise at sowing`: `Crop`, `FertiliserType` ("NO3N"), `Amount` ("160.0").
  - `Harvest`.
  Other models and versions use other names. Read them from
  `inspect(node_type="Models.Manager")` every time.
- `inspect(node_type="Models.PMF.Cultivar")` lists every cultivar the crop knows (about 170 for
  wheat: Hartog, Scout, Mace, Suntop, Gladius, ...).

Useful node types for `inspect(node_type=...)`: `Models.Manager`, `Models.Report`,
`Models.PMF.Cultivar`, `Models.PMF.Plant`, `Models.Clock`, `Models.Climate.Weather`,
`Models.Soils.Soil`, `Models.Core.Simulation`.

## Factor specs

Two forms, both crossed with every other factor:

```json
{"name": "N", "path": "[Fertilise at sowing].Script.Amount", "values": [0, 40, 80, 120, 160]}
{"name": "Cultivar", "spec": "[Sow using a variable rule].Script.CultivarName = Hartog, Scout, Mace"}
```

More examples for the Wheat example (check names in your model first):

- Sowing window opening: `[Sow using a variable rule].Script.StartDate = 1-may, 15-may, 1-jun`
- Plant population: `[Sow using a variable rule].Script.Population = 80, 120, 160`
- Row spacing: `[Sow using a variable rule].Script.RowSpacing = 250, 500`

Leave `permutation` at its default (`True`) unless you know why you are changing it.

Factors only vary one parameter each. You cannot tie two parameters together (for example
`StartDate` and `EndDate` of a sowing window). For a sowing-date study either vary `StartDate` and
keep the original `EndDate` (this compares "earliest allowed sowing"), or set the rule's rain and
soil-water conditions to `-1` first so sowing happens on the window's first day. `0` still waits for rain,
because the rule needs more than its trigger. State which.

## Report expressions

- Alias with `as`: `[Wheat].Grain.Total.Wt*10 as Yield`.
- Arithmetic is allowed: `[Wheat].Grain.Total.N*10 as GrainN_kgha`.
- Date parts (`.Year` checked on APSIM 2026.7): `[Clock].Today.Year as year`, `[Clock].Today.Month as month`,
  `[Clock].Today.DayOfYear as doy`. Handy as `group_by` keys.
- Sowing date: `[Wheat].SowingDate as sow_date` (checked on APSIM 2026.7).
- Totals and means over a window, including dates (`from 1-Apr to 31-Oct`) and crop events
  (`from [Wheat].Sowing to [Wheat].Harvesting`), checked on APSIM 2026.7:
  `sum of [Soil].SoilWater.Drainage from [Clock].StartOfYear to [Clock].EndOfYear as drainage_yr`
  with `events=["[Clock].EndOfYear"]`.
- Array members such as `[Soil].SoilWater.SWmm` expand to one column per layer.
- A path or event that does not resolve fails the next run with "Invalid report variables found" or
  "Cannot find event". `add_output` does not check it.

Common events: `[Clock].EndOfDay`, `[Clock].EndOfMonth`, `[Clock].EndOfYear`,
`[Clock].EndOfSimulation`, `[<Crop>].Sowing`, `[<Crop>].Harvesting`.

## Units of common outputs

| Variable | Unit | Note |
|---|---|---|
| `[Crop].Grain.Total.Wt` | g/m² | ×10 for kg/ha |
| `[Crop].AboveGround.Wt` | g/m² | ×10 for kg/ha (biomass) |
| `[Crop].Grain.Total.N`, `[Crop].AboveGround.N` | g/m² | ×10 for kg N/ha |
| `[Crop].Grain.Protein` | % | |
| `[Crop].Grain.Size` | g per grain | |
| `[Crop].Grain.Number` | grains/m² | |
| `[Soil].SoilWater.Drainage`, `.Runoff`, `.Es` | mm/day | Daily fluxes. Sum them, do not average. |
| `[Soil].SoilWater.SWmm` | mm per layer | Sum layers for profile water. |
| `[Weather].Rain` | mm/day | |
| `[Weather].MaxT`, `[Weather].MinT` | °C | |

If the report divides or multiplies an expression, the unit changes with it. Read the expression
before stating a unit.

## Water balance check

Over a whole run, with daily outputs:

rain − runoff − drainage − soil evaporation − crop water uptake ≈ change in profile water

A gap of more than a few percent of rainfall usually means a missing term (crop transpiration
names differ between crop models: find them with `list_variables` on the crop's leaf or root
node) or a report that did not fire daily.

## Data sources

- **NASA POWER** (`set_weather` point mode): satellite and reanalysis grid, about 0.5° for
  meteorology. Meteorology from 1 Jan 1981, solar radiation from 1 Jan 1984. Rainfall is the
  weakest variable at a point. Good for regional and relative comparisons.
- **SILO** (Australia, `set_weather(source="silo")` or `station=<id>`): daily from 1889 on a
  0.05° grid and at Bureau of Meteorology stations. Usually better than NASA POWER for
  Australian sites. Needs `SILO_EMAIL` on the server. Results carry SILO's CC BY 4.0 credit.
- **Daymet** (United States, Canada, Mexico, Hawaii, Puerto Rico; `set_weather(source="daymet")`,
  `run_points(weather_source="daymet")`): daily from 1980 on a 1 km grid, from NASA ORNL DAAC.
  No key. With no years, the last 30 full years. Leap years have no 31 December in Daymet;
  it is filled from 30 December. Results carry the Daymet citation.
- **ERA5 via Open-Meteo** (worldwide; `set_weather(source="era5")`,
  `run_points(weather_source="era5")`): the Copernicus reanalysis, daily from 1940, about
  10-25 km (ERA5-Land blended in). Finer and longer than NASA POWER, so pick it outside
  Australia, North America and the regions CHIRPS suits (below). No vapour pressure column. Free API is non-commercial only;
  commercial use needs `OPEN_METEO_API_KEY`. Results carry the CC BY 4.0 credit.
- **CHIRPS + NASA POWER** (50 S to 50 N; `set_weather(source="chirps")`,
  `run_points(weather_source="chirps")`): rain from CHIRPS (satellite blended with gauges,
  0.05°, the standard rain record for African cropping and early warning); temperature and
  radiation from NASA POWER for the same point. From 1984. No key. Point rain is much better
  than NASA POWER's in sparse-gauge regions. Results carry both credits.
- **SoilGrids/ISRIC** (`set_soil`): global 250 m soil property maps, converted to an APSIM
  profile with pedotransfer functions. Six layers to 1 m. No data over towns and water.
- **APSoil** (Australia, `find_soils`, `set_soil(source="apsoil")`): characterised soils with
  measured lower limits per crop. The best choice for paddock-level work in Australia.
- **SSURGO** (US and territories, `set_soil(source="ssurgo")`): the USDA NRCS county soil
  survey, mapped at 1:12,000 to 1:63,360. Takes the map unit's main component (or `soil_name`),
  averages its horizons onto layers to 2 m, fills blank water limits with Saxton & Rawls (2006)
  and gives every crop LL = LL15. Public domain. No data over water or towns.

## Errors and fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| Run fails mentioning weather dates or "no data for date" | Clock outside the weather record | Align the clock (`edit` the Clock) or fetch weather for the clock years. |
| Run fails naming a cultivar | Cultivar not defined for that crop | `inspect(node_type="Models.PMF.Cultivar")` and pick a listed name. |
| Run fails after `set_soil` | Fetched soil lacks parameters for the crop, or bad layer values | Report the engine message. Use the example soil, an APSoil soil, or the user's soil. |
| `set_soil` says SoilGrids has no data | The point is a town, water or bare rock | Move the point to nearby farmland, or use `find_soils`. |
| `set_weather` refuses the years | NASA POWER starts in 1984 and the Clock starts earlier | Pass `start` and `end`, or use `source="silo"` in Australia or `source="era5"` elsewhere (from 1940). |
| 77 harvests from 1900 in a fresh Wheat run | The example's own clock and weather file | Call `set_weather` with your years, or `edit` the clock inside the weather file. |
| "Invalid report variables found" | A report variable name does not exist | Fix the name with `list_variables`, and reset the report with `edit(..., {"VariableNames": [...]}, replace=True)`. |
| Fewer rows than years | Sowing rule did not sow in some years, or a summer crop cut off by the end date | Count seasons per treatment and report it. |
| One row per day when you expected one per season | Report events set to `[Clock].EndOfDay` | Reopen the model or reset events to the harvest event. |
| `edit` succeeded but run fails | Edit values are only checked at run time | Read the run error; fix the value. |
| "Unknown or expired session" | 30 min idle timeout or the server restarted | `open_model` again and re-apply the edits from the last provenance block. |

## Provenance checklist for an answer

- Model: example name or file path, APSIM version (from `provenance.engine`).
- Crop, cultivar, sowing rule (window and conditions), fertiliser.
- Clock years and the number of seasons that produced a result, per treatment.
- Weather: source, location, years. Soil: source and location, or "example soil".
- Every edit and factor (from `provenance.edits`).
- What has not been checked: validation against observed yields, starting soil water and N.
