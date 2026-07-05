# apsim-mcp

An MCP server that lets Claude drive the [APSIM Next Gen](https://www.apsim.info) crop simulator
from plain-language questions. Ask about crop yield, nitrogen, or sowing date; it runs the model
and returns a yield range with the assumptions it used. It works anywhere by lat/lon: climate from
SILO in Australia and NASA POWER elsewhere, soil from SoilGrids. Crops: sorghum, wheat, chickpea.

It's a research tool, not farming advice. Outputs are model estimates for an agronomist to
interpret, and when the model can't run it says so rather than inventing a number.

Yields come back as a P10/P50/P90 range across historical climate years, never a single figure.
Management is read back from the model after a run, so what's reported is what ran. Out-of-scope
questions (pests, disease, weeds, markets) are declined with a pointer to a specialist. There's no
built-in local agronomy: each run reports how far to trust each assumption and what to confirm.

## Tools

| Tool | What it does |
|---|---|
| `check_answerability(question)` | Whether APSIM can answer it, or where to send it. |
| `list_capabilities()` | What APSIM can and can't simulate. |
| `list_options(crop)` | Valid levers, defaults, and cultivars for a crop. |
| `explain_assumptions(crop, location, …)` | The assumptions a run would use, without running it. |
| `run_scenario(crop, location, lat?, lon?, options?)` | Run, and return a P10/P50/P90 yield range with reliability and growth. Pass lat/lon for any location. |
| `compare_scenarios(crop, variants, …)` | Up to six option variants side by side. |
| `assess_frost_risk(crop, …)` | A climate frost-risk figure for the Darling Downs (not a simulation). |

All read-only, so a client can allow them without prompting on every call.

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
3. Optional `.env`: `APSIM_MCP_WORKDIR` (a local, non-cloud-synced dir; defaults to temp) and
   `SILO_USERNAME` (any email, for real SILO climate on Australian points).
4. `apsim-mcp-doctor` checks the install and lists anything missing.

Connect to Claude with the plugin: install [uv](https://docs.astral.sh/uv/), then
`/plugin marketplace add Briggs599/apsim-mcp`, install `apsim-mcp`, and restart. (Or add the
`apsim-mcp` console script to `claude_desktop_config.json` by its full path.)

## Usage

Ask in plain language and Claude picks the tool.

- "What sorghum yield near Dalby?" runs a baseline scenario and reports the range and the
  soil/cultivar it used.
- `fertiliser_kg_n_ha` of 0 versus 160 traces the nitrogen response.
- "Run wheat at lat 42.06, lon -93.88" runs anywhere on Earth (NASA POWER climate, SoilGrids soil,
  sowing shifted for the hemisphere).

A result gives `distribution` (APSIM potential), `commercial_estimate` (scaled toward a real
paddock), `assumptions` (what ran), `reliability` (per-assumption confidence), and `ok: false` with
a reason when a run fails.

## How it works

A pure core (the scope gate, crop catalogue, percentile maths, and frost calculation) uses only the
standard library, so the tests run without the engine. The engine parts — apsimNGpy driving APSIM,
plus the data sources — load lazily and fail safe. Management is read back after each run so the
report matches what ran.

## Links

- APSIM Next Gen: [apsim.info](https://www.apsim.info) — register/download at
  [registration.apsim.info](https://registration.apsim.info)
- apsimNGpy (the Python driver): [apsimngpy.readthedocs.io](https://apsimngpy.readthedocs.io)
- Model Context Protocol: [modelcontextprotocol.io](https://modelcontextprotocol.io)
- Climate: [SILO](https://www.longpaddock.qld.gov.au/silo/) · [NASA POWER](https://power.larc.nasa.gov)
- Soil: [SoilGrids / ISRIC](https://soilgrids.org)

## Contributing

Start with the pure tier (no APSIM needed). Keep the design: no hardcoded local agronomy, fail
closed rather than fabricate, every result surfaces its assumptions, biophysical scope only, and a
dependency-free pure core. Add tests and run `pytest -q` before a PR against `main`.

## Licence

Code is Apache-2.0 (see [LICENSE](LICENSE)). APSIM, via apsimNGpy, is free for non-commercial use
under its own licence. Climate (SILO, NASA POWER) and soil (SoilGrids) are CC BY 4.0 or public.
