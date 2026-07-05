# apsim-mcp

An MCP server that lets Claude drive the [APSIM Next Gen](https://www.apsim.info) farming-systems
simulator in plain language. Open a bundled model — a crop, a pasture, a plantation, a bare
soil-water balance — or your own `.apsimx` file, then inspect it, edit any node, attach weather and
soil for a location, add the outputs you want, run it, and read the results back. Each model is a
session that records every edit, so what's reported is what actually ran.

On top of the primitives sits a small grain-yield pack for **sorghum, wheat, and chickpea**: ask for
a yield near a place and it configures and runs a scenario, returning a P10/P50/P90 range across
historical climate years with the assumptions it used and a per-assumption reliability read-out.
Climate comes from SILO in Australia and NASA POWER elsewhere; soil from SoilGrids.

It's a research tool, not farming advice. When a run can't complete it says so rather than inventing
a number, and results carry their provenance — the model, the weather and soil sources, and the
edits applied. The grain pack declines out-of-scope questions (pests, disease, weeds, markets) with a
pointer to a specialist.

## Tools

Work any model through a session:

| Tool | What it does |
|---|---|
| `list_models(filter?)` | List bundled example models to open. |
| `open_model(source, source_type?)` | Load an example or a `.apsimx` file; returns its structure. |
| `inspect(session_id, path?, node_type?)` | The whole structure, one node's parameters, or every node of a type. |
| `edit(session_id, node_path, changes)` | Set properties on a node (a manager, a soil layer, the clock). |
| `set_weather(session_id, …)` | Attach NASA POWER climate for a point, or your own `.met`. |
| `set_soil(session_id, lat, lon)` | Attach a SoilGrids profile for a point. |
| `add_output(session_id, variables, …)` | Add report variables so a run produces the outputs you need. |
| `run_model(session_id, factors?)` | Run; returns a manifest of the result tables. Pass `factors` to run a factorial. |
| `read_output(session_id, …)` | Read results — summarise, page rows, resample, aggregate, or write a CSV. |
| `save_model(session_id, path)` | Write the configured model to a `.apsimx` file. |
| `close_model(session_id)` | Close the session and free its scratch. |

Grain-yield convenience pack:

| Tool | What it does |
|---|---|
| `check_answerability(question)` | Whether APSIM can answer it, or where to send it. |
| `list_capabilities()` | What APSIM can and can't simulate. |
| `run_scenario(crop, location, lat?, lon?, options?)` | Run a scenario; returns a P10/P50/P90 range with reliability and growth. |

Most tools are read-only or touch only the local engine; `save_model` writes a file you name.

## Setup

The pure tier (tool logic and tests) needs only Python. The engine tier adds APSIM to simulate.

Pure tier:

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"   # Windows: .venv\Scripts\pip
python -m pytest -q
```

Engine tier:

1. Install [APSIM Next Gen](https://registration.apsim.info) (free, non-commercial; ships its own
   .NET). A standard install is auto-detected; set `APSIM_BIN_PATH` if not.
2. `pip install -e ".[engine,serve]"`
3. Optional `.env`: `APSIM_MCP_WORKDIR` (a local, non-cloud-synced dir; defaults to temp),
   `APSIM_MCP_UPLOAD_DIR` (a directory to allow reading and saving your own `.apsimx` files under),
   and `SILO_USERNAME` (any email, for real SILO climate on Australian points).
4. `apsim-mcp-doctor` checks the install and lists anything missing.

Connect to Claude with the plugin: install [uv](https://docs.astral.sh/uv/), then
`/plugin marketplace add Briggs599/apsim-mcp`, install `apsim-mcp`, and restart. (Or add the
`apsim-mcp` console script to `claude_desktop_config.json` by its full path.)

## Usage

Ask in plain language; Claude picks and chains the tools.

- **Drive any model.** "Open the Maize example, attach NASA POWER weather at lat -27.5, lon 151.9,
  add daily soil water and drainage as outputs, run it, and summarise the drainage." Claude chains
  `open_model` → `set_weather` → `add_output` → `run_model` → `read_output`, and can `save_model` the
  result to reopen or share.
- **Compare treatments.** Give `run_model` a `factors` list — say nitrogen rate crossed with sowing
  date — to run the whole factorial in one call. Each result row is tagged with its treatment, so
  `read_output(mode='aggregate', group_by=['N'])` compares them.
- **Grain yield, quickly.** "What sorghum yield near Dalby?" runs a baseline scenario and reports the
  range and the soil and cultivar it used. Setting `fertiliser_kg_n_ha` to 0 versus 160 traces the
  nitrogen response; passing lat/lon runs any point on Earth.
- **Your own file.** Point `open_model` at a `.apsimx` path (set `APSIM_MCP_UPLOAD_DIR` first).

A grain result gives `distribution` (APSIM potential), `commercial_estimate` (scaled toward a real
paddock), `assumptions` (what ran), `reliability` (per-assumption confidence), and `ok: false` with a
reason when a run fails.

## How it works

A pure core — the scope gate, crop catalogue, percentile maths, and the session bookkeeping — uses
only the standard library, so the tests run without the engine. The engine parts (apsimNGpy driving
APSIM, plus the weather and soil sources) load lazily and fail safe. Each model runs in a session
that logs its edits, so the report matches what ran.

## Links

- APSIM Next Gen: [apsim.info](https://www.apsim.info) — register/download at
  [registration.apsim.info](https://registration.apsim.info)
- apsimNGpy (the Python driver): [apsimngpy.readthedocs.io](https://apsimngpy.readthedocs.io)
- Model Context Protocol: [modelcontextprotocol.io](https://modelcontextprotocol.io)
- Climate: [SILO](https://www.longpaddock.qld.gov.au/silo/) · [NASA POWER](https://power.larc.nasa.gov)
- Soil: [SoilGrids / ISRIC](https://soilgrids.org)

## Contributing

Start with the pure tier (no APSIM needed). Keep the design: no baked-in local agronomy, fail closed
rather than fabricate, results carry their provenance, and a dependency-free pure core. Add tests and
run `pytest -q` before a PR against `main`.

## Licence

Code is Apache-2.0 (see [LICENSE](LICENSE)). APSIM, via apsimNGpy, is free for non-commercial use
under its own licence. Climate (SILO, NASA POWER) and soil (SoilGrids) are CC BY 4.0 or public.
