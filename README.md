# apsim-mcp

An MCP server that lets Claude drive the [APSIM Next Gen](https://www.apsim.info) farming-systems
simulator in plain language. Open a bundled model — a crop, a pasture, a plantation, a bare
soil-water balance — or your own `.apsimx` file, then inspect it, edit any node, attach weather and
soil, add the outputs you want, run it (single runs or factorials), and read the results back. Each
model is a session that records every edit, so what's reported is what actually ran.

It's a thin driver, not a data pipeline: **you supply the inputs.** Bring a complete `.apsimx`, or
wire in your own weather (`.met`) and soil, and it runs exactly what you give it. The built-in
fetchers (NASA POWER climate, SoilGrids soil) are a convenience for quick, rough localization — a
known limitation, not a source of record. For real work, collect your data and wire it into the
model yourself. Contributions to the data layer are welcome.

## Tools

Work any model through a session:

| Tool | What it does |
|---|---|
| `list_models(filter?)` | List bundled example models to open. |
| `open_model(source, source_type?)` | Load an example or a `.apsimx` file; returns its structure. |
| `inspect(session_id, path?, node_type?)` | The whole structure, one node's parameters, or every node of a type. |
| `edit(session_id, node_path, changes)` | Set properties on a node (a manager, a soil layer, the clock). |
| `set_weather(session_id, …)` | Attach your own `.met`, or fetch NASA POWER climate for a point. |
| `set_soil(session_id, lat, lon)` | Fetch a SoilGrids profile for a point. |
| `add_output(session_id, variables, …)` | Add report variables so a run produces the outputs you need. |
| `run_model(session_id, factors?)` | Run; returns a manifest of the result tables. Pass `factors` to run a factorial. |
| `read_output(session_id, …)` | Read results — summarise, page rows, resample, aggregate, or write a CSV. |
| `save_model(session_id, path)` | Write the configured model to a `.apsimx` file. |
| `close_model(session_id)` | Close the session and free its scratch. |

Most tools are read-only or touch only the local engine; `save_model` writes a file you name, and
`set_weather`/`set_soil` reach the network only when you ask them to fetch.

## Architecture

You talk to Claude in plain language; Claude calls the tools over MCP (stdio) and reads the results
back. The server is a thin two-tier stack — a pure **session layer** over a lazily-loaded **engine**
— so nothing touches APSIM until a tool runs a model, and the pure layer (plus the whole test suite)
works with no engine installed.

```mermaid
flowchart TB
    U["You — plain language"]
    C["Claude — Claude Desktop or Claude Code"]
    U <--> C

    subgraph server["apsim-mcp server · MCP over stdio"]
      direction TB
      T["11 tools:<br/>list_models · open_model · inspect · edit<br/>set_weather · set_soil · add_output<br/>run_model · read_output · save_model · close_model"]
      P["Session layer — primitives.py<br/>loaded models · edit log · bounded output"]
      E["Engine, lazily loaded — engine.py<br/>apsimNGpy → APSIM Next Gen / .NET"]
      T --> P --> E
    end
    C <-->|"tool calls / JSON results"| T

    E -->|"runs the model"| R["APSIM run<br/>results DB → manifest"]
    R -->|"read_output"| P
    Y["Your files:<br/>.apsimx · .met · soil"] --> P
    E -.->|"optional fetch"| NASA["NASA POWER climate"]
    E -.->|"optional fetch"| SG["SoilGrids soil"]
```

A session is a short loop Claude drives for you — **open_model → edit / set_weather / set_soil /
add_output → run_model → read_output** — repeating if a run fails until there's a valid result to
summarise. Every edit is recorded in the session's provenance log, and each run returns only a
manifest (never the raw data), so `read_output` pulls results back deliberately and stays honest
about anything it elides.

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
   `APSIM_MCP_UPLOAD_DIR` (a directory to allow reading and saving your own `.apsimx` files under).
4. `apsim-mcp-doctor` checks the install and lists anything missing.

Connect to Claude with the plugin: install [uv](https://docs.astral.sh/uv/), then
`/plugin marketplace add Briggs599/apsim-mcp`, install `apsim-mcp`, and restart. (Or add the
`apsim-mcp` console script to `claude_desktop_config.json` by its full path.)

## Usage

Ask in plain language; Claude picks and chains the tools.

- **Drive any model.** "Open the Maize example, attach my weather file D:\wagga.met, add daily soil
  water and drainage as outputs, run it, and summarise the drainage." Claude chains `open_model` →
  `set_weather` → `add_output` → `run_model` → `read_output`, and can `save_model` the result to
  reopen or share.
- **Compare treatments.** Give `run_model` a `factors` list — say nitrogen rate crossed with sowing
  date — to run the whole factorial in one call. Each result row is tagged with its treatment, so
  `read_output(mode='aggregate', group_by=['N'])` compares them.
- **Your own file.** Point `open_model` at a `.apsimx` path (set `APSIM_MCP_UPLOAD_DIR` first). It
  runs exactly the weather, soil and management you built into it.

Every run returns a manifest of result tables (never the raw data); `read_output` pulls what you ask
for, summarised by default and honest about anything it elides. When a run can't complete it returns
`ok: false` with a reason — it never fabricates a number.

## Links

- APSIM Next Gen: [apsim.info](https://www.apsim.info) — register/download at
  [registration.apsim.info](https://registration.apsim.info)
- apsimNGpy (the Python driver): [apsimngpy.readthedocs.io](https://apsimngpy.readthedocs.io)
- Model Context Protocol: [modelcontextprotocol.io](https://modelcontextprotocol.io)
- Optional data fetchers: [NASA POWER](https://power.larc.nasa.gov) climate ·
  [SoilGrids / ISRIC](https://soilgrids.org) soil

## Contributing

Start with the pure tier (no APSIM needed). Keep the design: a thin driver with no baked-in
agronomy, fail closed rather than fabricate, every run carries its provenance, and a dependency-free
pure core. The data layer (weather/soil sourcing) is the most useful place to contribute. Add tests
and run `pytest -q` before a PR against `main`.

## Licence

Code is Apache-2.0 (see [LICENSE](LICENSE)). APSIM, via apsimNGpy, is free for non-commercial use
under its own licence. The optional NASA POWER climate and SoilGrids soil data are CC BY 4.0 or
public domain.
