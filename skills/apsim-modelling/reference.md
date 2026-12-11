# apsim-mcp reference

Detail behind [SKILL.md](SKILL.md). Read the section you need.

## Tools at a glance

| Tool | Key arguments | Returns | Watch for |
|---|---|---|---|
| `list_models` | `filter` | example names | Names are file stems, e.g. `Wheat`. |
| `open_model` | `source`, `source_type` (`example` or `path`) | `session_id`, node paths, reports, plants | A path must be a `.apsimx` inside `APSIM_MCP_UPLOAD_DIR` if that is set. |
| `inspect` | `path` or `node_type` | tree, one node's parameters, or names of a type | An empty result means a wrong path, not an empty node. |
| `edit` | `node_path`, `changes`, `replace` | old and new values | Not checked until the run. `replace=True` resets an array instead of appending. |
| `set_weather` | `mode`, `lat`, `lon`, `start`, `end`, `met_path` | source used | Point mode needs both years. Met mode leaves the clock alone. |
| `set_soil` | `lat`, `lon` | source used | Unreliable for now: apsimNGpy 1.5.6 returns the same Iowa soil for any point. |
| `list_variables` | `node_path` (full path from `inspect`) | member names | Some members are sub-nodes; inspect them a level deeper. |
| `add_output` | `variables`, `report_name`, `events` | added variables | Report must exist. `events` replaces the report's events. |
| `run_model` | `factors`, `permutation` | table names, row counts, columns | Never returns data. Max 4 factors, 64 treatments. |
| `run_points` | `source`, `points`, `variable`, `agg`, `start`, `end`, `with_soil` | one value per point | Reloads the base model at every point, so session edits do not apply. Max 60 points, ~10-30 s each. Use `with_soil=false` until the soil fetch is fixed. |
| `read_output` | `table`, `mode`, `select`, `group_by`, `agg`, `to_file` | stats, rows or a CSV path | `summary` pools all treatments. Max 1000 rows per page. |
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
soil-water conditions to zero first so sowing happens on the window's first day. State which.

## Report expressions

- Alias with `as`: `[Wheat].Grain.Total.Wt*10 as Yield`.
- Arithmetic is allowed: `[Wheat].Grain.Total.N*10 as GrainN_kgha`.
- Date parts (`.Year` checked on APSIM 2026.7): `[Clock].Today.Year as year`, `[Clock].Today.Month as month`,
  `[Clock].Today.DayOfYear as doy`. Handy as `group_by` keys.
- Sowing date: `[Wheat].SowingDate as sow_date` (checked on APSIM 2026.7).
- Temporal aggregation, not yet checked with these tools:
  `sum of [Soil].SoilWater.Drainage from [Clock].StartOfYear to [Clock].EndOfYear as drainage_yr`
  with `events=["[Clock].EndOfYear"]`. Prefer a daily report plus `read_output(mode="aggregate")`
  until it is confirmed.
- Array members such as `[Soil].SoilWater.SWmm` expand to one column per layer.
- A path that does not resolve gives an empty column, not an error. Check the manifest columns and
  the `n_missing` count in `read_output` summaries.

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
- **SILO** (Australia): station-based gridded and patched-point data, usually better than NASA
  POWER for Australian sites. The tools do not fetch it; the user can download a SILO `.met`
  and pass it with `set_weather(mode="met_file", met_path=...)`.
- **SoilGrids/ISRIC** (`set_soil`): global 250 m soil property maps, converted to an APSIM
  profile with pedotransfer functions. In apsimNGpy 1.5.6 the fetch ignores the coordinates and
  always returns an Iowa soil, so do not use it until that is fixed.
- **APSoil** (Australia): characterised soils with measured lower limits per crop. Use one in the
  user's `.apsimx` for paddock-level work.

## Errors and fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| Run fails mentioning weather dates or "no data for date" | Clock outside the weather record | Align the clock (`edit` the Clock) or fetch weather for the clock years. |
| Run fails naming a cultivar | Cultivar not defined for that crop | `inspect(node_type="Models.PMF.Cultivar")` and pick a listed name. |
| Run fails after `set_soil` | Fetched soil lacks parameters for the crop, or bad layer values | Report the engine message. Use the example soil or the user's soil. |
| Same soil at every site | apsimNGpy 1.5.6 SoilGrids fetch ignores lat/lon | Do not use `set_soil` or `with_soil=true`; use a local soil. |
| 77 harvests from 1900 in a fresh Wheat run | The example's own clock and weather file | Call `set_weather` with your years, or `edit` the clock inside the weather file. |
| Column present but all empty | Report variable path did not resolve | Fix the name with `list_variables`. |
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
