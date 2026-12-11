# apsim-mcp

Run the [APSIM Next Gen](https://www.apsim.info) crop simulator by asking Claude, or any [MCP](https://modelcontextprotocol.io) client, in plain language.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python 3.10–3.13](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue.svg)
[![MCP server](https://img.shields.io/badge/MCP-server-green.svg)](https://modelcontextprotocol.io)

<p align="center">
  <img src="docs/demo.gif" alt="Replay of an apsim-mcp session: a wheat nitrogen trial at Dalby, QLD, with yield by N rate" width="100%">
</p>
<p align="center"><sub>Replay of a real session: a wheat nitrogen trial at Dalby, QLD, over 22 seasons on APSIM 2026.7.</sub></p>

## What you can do

Type a request. Claude picks the tools, runs APSIM on your machine, and reads the results back.

| You type | What happens |
|---|---|
| "Run a nitrogen trial on the Wheat example at Dalby, QLD: 0, 40, 80, 120 and 160 kg N/ha, 1990 to 2020 NASA POWER weather. Show median yield per rate." | Opens the example, fetches 31 years of weather, runs a 5-level factorial, groups yield by rate. |
| "Compare sowing windows opening 1 May, 1 June and 1 July for that wheat. Which is most stable?" | Finds the sowing rule, runs its start date as a factor, compares the spread of yield per window. |
| "Add daily soil water and drainage to the Maize example, run it and save the daily table to D:\out\maize_daily.csv." | Looks up the real variable names, switches the report to daily, runs, writes the full table to CSV. |
| "Run the Wheat example at Dalby, Goondiwindi, Emerald, Moree and six other grain towns and map mean yield." | Runs one site per town with its own weather and soil, returns a table of label, lat, lon and yield to map. |
| "Open D:\models\paddock.apsimx, list the wheat cultivars, change the cultivar to Scout and rerun." | Opens your file, lists valid cultivar names, edits the sowing rule, runs again. |
| "Use my weather file D:\met\emerald.met with the Sorghum example, run 1995 to 2020, and save it as D:\models\sorghum_emerald.apsimx." | Attaches your `.met`, sets the clock, saves a `.apsimx` you can open in the APSIM GUI. |

More worked examples, with the tool calls each one makes: [docs/recipes.md](docs/recipes.md).

## Quick start

### 1. Install the prerequisites

- **APSIM Next Gen** from [registration.apsim.info](https://registration.apsim.info). Free for non-commercial use. It ships its own .NET runtime. A standard install is found automatically on Windows, macOS and Linux.
- **uv** from [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/). It installs the Python packages, and a Python 3.10 to 3.13 if you don't have one.
- **git** on your PATH. uv uses it to fetch this repository.

### 2. Connect your client

**Claude Code** (plugin). In a Claude Code session:

```text
/plugin marketplace add Briggs599/apsim-mcp
/plugin install apsim-mcp@apsim-mcp
```

Run `/reload-plugins` if Claude Code asks you to.

Or add the server directly, without the plugin:

```bash
claude mcp add apsim-mcp -- uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp
```

**Claude Desktop.** Open Settings > Developer > Edit Config, or edit `claude_desktop_config.json` directly (`%APPDATA%\Claude\` on Windows, `~/Library/Application Support/Claude/` on macOS). Use the full path to `uvx`: Claude Desktop does not always see your shell's PATH. Find it with `where uvx` (Windows) or `which uvx` (macOS).

```json
{
  "mcpServers": {
    "apsim-mcp": {
      "command": "C:\\Users\\you\\.local\\bin\\uvx.exe",
      "args": [
        "--from", "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp",
        "apsim-mcp"
      ],
      "env": { "APSIM_MCP_WORKDIR": "C:\\apsim\\runs" }
    }
  }
}
```

On macOS the command is usually `/Users/you/.local/bin/uvx`. Restart Claude Desktop after saving.

**Any other MCP client.** The server speaks MCP over stdio. Point the client at:

```bash
uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp
```

or, from a clone of this repository, `uv run --directory /path/to/apsim-mcp --extra serve --extra engine apsim-mcp`. Only Claude Code and Claude Desktop have been tested.

The first start downloads about 130 packages and loads the APSIM engine, so it can take a minute or two. Later starts take seconds.

### 3. Check the setup

```bash
uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp-doctor
```

```text
apsim-mcp setup check
============================================================
  [OK] Disk free: >= 2 GB free on the workdir and system drive
  [OK] Work dir (APSIM_MCP_WORKDIR): C:\apsim\runs (local; ok)
  [OK] APSIM Next Gen bin: C:\Program Files\APSIM2026.7.8065.0\bin
  [OK] apsimNGpy (engine binding): installed
  [OK] fastmcp (MCP transport): installed
============================================================
Engine ready. You can open, run and read models.
```

Any `--` row says what to fix. Then ask Claude: "List the APSIM example models." If something goes wrong, see [docs/troubleshooting.md](docs/troubleshooting.md).

## How it works

You ask in plain language. The client turns that into tool calls, and apsim-mcp runs each one against APSIM through [apsimNGpy](https://github.com/MAGALA-RICHARD/apsimNGpy). Each model you open lives in a session that keeps a log of every edit, and every run and read returns that log, so you can check exactly what ran. `run_model` returns only a list of result tables; Claude then reads the numbers it needs with `read_output`, which summarises by default so large outputs don't flood the conversation. Weather and soil come from your own files, or from NASA POWER and SoilGrids when you ask for a point.

```mermaid
flowchart LR
    U["You"] <--> C["Claude or another MCP client"]
    C <-->|"tool calls over stdio"| S["apsim-mcp<br/>13 tools, sessions, edit log"]
    S <--> E["apsimNGpy + APSIM Next Gen<br/>(runs on your machine)"]
    F["Your .apsimx and .met files"] --> S
    E -.->|"optional"| W["NASA POWER weather<br/>SoilGrids soil"]
```

## Tools

| Tool | What it does |
|---|---|
| `list_models` | Lists the example models that ship with APSIM (crops, pastures, trees, soil-only and more). |
| `open_model` | Opens an example by name or your own `.apsimx` file and returns its structure. |
| `inspect` | Shows the model tree, one node's settings, or every node of a type (such as all cultivars). |
| `edit` | Changes settings on a node: a manager parameter, a soil layer, the clock. |
| `set_weather` | Attaches your `.met` file, or fetches NASA POWER weather for a point and sets the clock to match. |
| `set_soil` | Fetches a SoilGrids soil profile for a point. |
| `list_variables` | Lists the real variable names under a node, so outputs aren't guessed. |
| `add_output` | Adds variables to a report, and can change when it records (daily, at harvest). |
| `run_model` | Runs the model, or a factorial when you pass factors. Returns the list of result tables. |
| `run_points` | Runs one model at many locations and returns one number per site, ready to map. |
| `read_output` | Reads results: summary stats, rows, monthly or yearly series, grouped tables, or a CSV file. |
| `save_model` | Saves the edited model as a `.apsimx` file. |
| `close_model` | Closes a session and deletes its scratch files. |

`open_model`, `run_model`, `set_weather`, `set_soil` and `run_points` are marked as possibly using the network. `save_model` and `read_output(to_file=...)` write files you name.

## Configuration

All settings are optional environment variables. Set them in your client's `env` block, or in a `.env` file in the directory the server starts in (see [.env.example](.env.example)).

| Variable | Default | What it does |
|---|---|---|
| `APSIM_BIN_PATH` | auto-detected | APSIM's `bin` folder. Set it only if the doctor can't find APSIM. |
| `APSIM_MCP_WORKDIR` | `<temp>/apsim_mcp_runs` | Where runs and scratch files go. Use a local folder, not OneDrive, Dropbox or Google Drive. |
| `APSIM_MCP_UPLOAD_DIR` | unset (no limit) | If set, `.apsimx` files can only be opened from, and `.apsimx`/`.csv` files only saved to, this folder. |
| `APSIM_MCP_RUN_TIMEOUT` | unset (no limit) | Time limit in seconds for a factorial run and for each `run_points` site. Plain single runs are not limited. |
| `APSIM_MCP_NET_TIMEOUT` | `45` | Seconds to wait on a stalled weather or soil download before giving up. |
| `APSIM_MCP_MIN_FREE_GB` | `2` | The engine refuses to start below this much free disk, because .NET hangs on a full disk. |
| `APSIM_MCP_NO_WARMUP` | unset | Set to `1` to skip loading the engine at startup. The first model call is then slower. |

## Limits and caveats

- **Language models can drive APSIM badly.** Claude can pick the wrong node, set an unrealistic value, or misread a table. Check the edit log that comes back with each result, and open saved models in the APSIM GUI when it matters.
- **Outputs are model estimates, not measurements.** Validate against local trial data before you act on them.
- **Fetched inputs are coarse.** NASA POWER weather is on a grid of roughly 50 km, and daily data starts in 1981. SoilGrids is a global grid, not a paddock soil survey. For real work, bring your own `.met` file and a model with a local soil (for example from APSoil). Check a fetched soil with `inspect` before trusting it.
- **No adding or removing nodes.** You can edit any existing node but not add a new report or manager, because those calls are broken in apsimNGpy against APSIM 2026.7. Build the structure in the APSIM GUI, then open the file.
- **Size limits.** Up to 4 factors and 64 treatments per factorial, 60 sites per `run_points` call, 1,000 rows per `read_output` page. A session closes after 30 minutes idle, and at most 8 are open at once.
- **Licences.** APSIM is free for non-commercial use only; commercial use needs a licence from the [APSIM Initiative](https://www.apsim.info). This project's code is Apache-2.0.

## Development

The code splits into a pure layer and an engine layer. Only `src/apsim_mcp/engine.py` touches apsimNGpy, and it imports it lazily, so the tool logic and most tests run without APSIM.

```bash
git clone https://github.com/Briggs599/apsim-mcp && cd apsim-mcp
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -q          # pure tests; engine tests skip
```

Engine tests need APSIM installed, are marked `engine`, and skip unless `APSIM_BIN_PATH` is set:

```bash
.venv/bin/pip install -e ".[dev,serve,engine]"
APSIM_BIN_PATH="/path/to/APSIM/bin" .venv/bin/python -m pytest -m engine -v
```

`src/apsim_mcp/server.py` only registers tools. The tool logic is in `primitives.py`, sessions in `session.py`, and the setup check in `doctor.py`.

## Contributing

Bug reports and pull requests are welcome on [GitHub](https://github.com/Briggs599/apsim-mcp/issues). Please run the pure tests before you open a pull request, and say which APSIM version you used for anything engine-related.

## Licence

Apache-2.0. See [LICENSE](LICENSE). APSIM itself has its own licence (see above).

## Acknowledgements

- The [APSIM Initiative](https://www.apsim.info) for APSIM Next Gen.
- Richard Magala for [apsimNGpy](https://github.com/MAGALA-RICHARD/apsimNGpy), the Python binding this server is built on.
- [NASA POWER](https://power.larc.nasa.gov) for daily weather data.
- [ISRIC SoilGrids](https://soilgrids.org) for global soil data.
