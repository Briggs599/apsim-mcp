# apsim-mcp

Ask Claude to run the [APSIM Next Gen](https://www.apsim.info) crop simulator for you, in plain language.

You type a question like "how does wheat yield respond to nitrogen at Dalby?". Claude opens an APSIM model, sets the weather, runs the trial on your computer and reports the numbers. It works with the example models that come with APSIM and with your own `.apsimx` files.

apsim-mcp is an MCP server. [MCP](https://modelcontextprotocol.io) (Model Context Protocol) is the standard way AI apps such as Claude connect to outside tools. This project is the tool that connects Claude to APSIM.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python 3.11–3.14](https://img.shields.io/badge/python-3.11%E2%80%933.14-blue.svg)
[![MCP server](https://img.shields.io/badge/MCP-server-green.svg)](https://modelcontextprotocol.io)

<p align="center">
  <img src="https://raw.githubusercontent.com/Briggs599/apsim-mcp/main/docs/demo.gif" alt="Replay of an apsim-mcp session: a wheat nitrogen trial at Dalby, QLD, with yield by N rate" width="100%">
</p>
<p align="center"><sub>Replay of a real session: a wheat nitrogen trial at Dalby, QLD, over 22 seasons on APSIM 2026.7.</sub></p>

## What you can ask

| You type | What happens |
|---|---|
| "Run a nitrogen trial on the Wheat example at Dalby, QLD: 0, 40, 80, 120 and 160 kg N/ha, 1990 to 2020 NASA POWER weather. Show median yield per rate." | Opens the example, downloads 31 years of weather, runs all 5 rates, gives median yield per rate. |
| "Compare sowing windows opening 1 May, 1 June and 1 July for that wheat. Which is most stable?" | Finds the sowing rule, runs each opening date, compares the spread of yield per window. |
| "Add daily soil water and drainage to the Maize example, run it and save the daily table to D:\out\maize_daily.csv." | Looks up the real variable names, switches the report to daily, runs, writes the table to CSV. |
| "Run the Wheat example at Dalby, Goondiwindi, Emerald, Moree and six other grain towns, keep the example soil, and map mean yield." | Runs the model once per town with that town's weather, returns a table of town, lat, lon and yield to map. |
| "Open D:\models\paddock.apsimx, list the wheat cultivars, change the cultivar to Scout and rerun." | Opens your file, lists valid cultivar names, edits the sowing rule, runs again. |
| "Use my weather file D:\met\emerald.met with the Sorghum example, run 1995 to 2020, and save it as D:\models\sorghum_emerald.apsimx." | Attaches your `.met` file, sets the start and end dates, saves a `.apsimx` you can open in APSIM. |

More worked examples, with the tool calls each one makes: [docs/recipes.md](docs/recipes.md).

## Set up

### 1. Install the prerequisites

- **APSIM Next Gen** from [registration.apsim.info](https://registration.apsim.info). It is free for non-commercial use. A standard install is found automatically on Windows, macOS and Linux. apsim-mcp is tested on APSIM 2026.7. The newest release, 2026.12 (build 8148), moves to .NET 10 and has not been tested with apsim-mcp yet.
- **uv** from [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/). It installs the Python packages, and Python 3.11 to 3.14 if you don't have it.
- **git**. uv uses it to download this repository.

### 2. Check the setup

Run this in a terminal (Command Prompt or PowerShell on Windows):

```bash
uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp-doctor
```

The first run downloads about 130 packages, so it takes a minute or two. It also caches them, so your AI app starts the server quickly later. You should see:

```text
apsim-mcp setup check
============================================================
  [OK] Disk free: >= 2 GB free on the workdir and system drive
  [OK] Work dir (APSIM_MCP_WORKDIR): C:\Users\you\AppData\Local\Temp\apsim_mcp_runs (local; ok)
  [OK] APSIM Next Gen bin: C:\Program Files\APSIM2026.7.8065.0\bin
  [OK] apsimNGpy (engine binding): installed
  [OK] fastmcp (MCP transport): installed
============================================================
Engine ready. You can open, run and read models.
```

A row marked `--` says what to fix. [docs/troubleshooting.md](docs/troubleshooting.md) explains each one.

### 3. Connect Claude

**Claude Desktop**

1. Find the full path to `uvx`. Claude Desktop often can't see your terminal's PATH, so it needs the full path.
   - Windows, in Command Prompt: `where uvx`. In PowerShell: `where.exe uvx`. It is usually `C:\Users\<you>\.local\bin\uvx.exe`.
   - macOS: `which uvx`. It is usually `/Users/<you>/.local/bin/uvx`.
2. In Claude Desktop, open Settings > Developer > Edit Config. This opens `claude_desktop_config.json`.
3. Add this, with your own `uvx` path. In JSON, every backslash in a Windows path is written twice.

   ```json
   {
     "mcpServers": {
       "apsim-mcp": {
         "command": "C:\\Users\\you\\.local\\bin\\uvx.exe",
         "args": [
           "--from", "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp",
           "apsim-mcp"
         ]
       }
     }
   }
   ```

   If the file already has an `mcpServers` section, add the `"apsim-mcp": {...}` entry inside it.
4. Quit Claude Desktop fully and start it again. On Windows, closing the window can leave it running in the system tray, so quit it from there.
5. Ask Claude: "List the APSIM example models."

**Claude Code**

Install the plugin from inside a Claude Code session:

```text
/plugin marketplace add Briggs599/apsim-mcp
/plugin install apsim-mcp@apsim-mcp
```

Run `/reload-plugins` if Claude Code asks you to. The plugin starts the server with `uv run`, so `uv` must be on your PATH.

Or add the server without the plugin:

```bash
claude mcp add apsim-mcp -- uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp
```

**Other MCP clients**

The server talks MCP over stdio. Set the client's command to:

```bash
uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp
```

From a clone of this repository, use `uv run --directory /path/to/apsim-mcp --extra serve --extra engine apsim-mcp`. Only Claude Code and Claude Desktop have been tested.

## How it works

Claude turns your request into tool calls. apsim-mcp runs each call against APSIM on your computer, through the [apsimNGpy](https://github.com/MAGALA-RICHARD/apsimNGpy) Python library.

- Each model you open becomes a session. The session keeps a log of every edit, and every run and read returns that log, so you can see exactly what ran.
- `run_model` returns only the names and sizes of the result tables. Claude then reads the numbers it needs with `read_output`, which gives summary statistics by default so large outputs don't flood the chat.
- Weather comes from your own `.met` file, or from NASA POWER when you give a location.

```mermaid
flowchart LR
    U["You"] <--> C["Claude or another MCP client"]
    C <-->|"tool calls"| S["apsim-mcp<br/>13 tools, sessions, edit log"]
    S <--> E["apsimNGpy + APSIM Next Gen<br/>(runs on your computer)"]
    F["Your .apsimx and .met files"] --> S
    E -.->|"optional"| W["NASA POWER weather<br/>SoilGrids soil"]
```

## Tools

| Tool | What it does |
|---|---|
| `list_models` | Lists the example models that come with APSIM (crops, pastures, trees, soil-only and more). |
| `open_model` | Opens an example by name, or your own `.apsimx` file, and returns its structure. |
| `inspect` | Shows the model tree, one node's settings, or every node of a type (such as all cultivars). |
| `edit` | Changes settings on a node: a manager parameter, a soil layer, the clock. |
| `set_weather` | Attaches your `.met` file, or downloads NASA POWER weather for a point and sets the clock to match. |
| `set_soil` | Downloads a SoilGrids soil profile for a point. Unreliable for now; see [Limits](#limits). |
| `list_variables` | Lists the real variable names under a node, so outputs aren't guessed. |
| `add_output` | Adds variables to a report, and can change when it records (daily, at harvest). |
| `run_model` | Runs the model, or a factorial trial when you give factors. Returns the list of result tables. |
| `run_points` | Runs one model at many locations and returns one number per site, ready to map. |
| `read_output` | Reads results: summary stats, rows, monthly or yearly series, grouped tables, or a CSV file. |
| `save_model` | Saves the edited model as a `.apsimx` file. |
| `close_model` | Closes a session and deletes its scratch files. |

`save_model` and `read_output(to_file=...)` write files at paths you give. The other tools only write to the work folder.

## Study prompts and skill

The server also offers five ready-made study plans as MCP prompts: `nitrogen_rate_trial`, `sowing_date_comparison`, `yield_at_locations`, `explain_model` and `soil_water_balance`. Each one asks for a few values (crop, site, years) and tells Claude which tools to call and what to check. In Claude Code, type `/mcp__apsim-mcp__nitrogen_rate_trial`. Other clients list them wherever they show MCP prompts.

The Claude Code plugin also adds an `apsim-modelling` skill. It teaches Claude the checks that prevent common wrong answers: keep the clock inside the weather record, know whether a report writes once per harvest or once per day, and state yield units and how many seasons a number comes from.

## Settings

All settings are optional environment variables. Put them in the `"env"` block of your client config, for example `"env": { "APSIM_MCP_WORKDIR": "C:\\apsim\\runs" }`, or in a `.env` file in the folder the server starts in (see [.env.example](.env.example)).

| Variable | Default | What it does |
|---|---|---|
| `APSIM_BIN_PATH` | found automatically | APSIM's `bin` folder. Set it only if the setup check can't find APSIM. |
| `APSIM_MCP_WORKDIR` | `apsim_mcp_runs` in your temp folder | Where runs and scratch files go. Use a local folder, not OneDrive, Dropbox or Google Drive. |
| `APSIM_MCP_UPLOAD_DIR` | not set (no limit) | If set, `.apsimx` files can only be opened from this folder, and `.apsimx` and `.csv` files only saved to it. |
| `APSIM_MCP_RUN_TIMEOUT` | not set (no limit) | Time limit in seconds for a factorial run and for each `run_points` site. Plain single runs have no limit. |
| `APSIM_MCP_NET_TIMEOUT` | `45` | Seconds to wait on a stalled weather or soil download before giving up. |
| `APSIM_MCP_MIN_FREE_GB` | `2` | APSIM won't start below this much free disk space, because .NET hangs on a full disk. |
| `APSIM_MCP_NO_WARMUP` | not set | Set to `1` to skip loading APSIM when the server starts. The first model call is then slower. |

## Limits

- **Claude can drive APSIM badly.** It can pick the wrong node, set an unrealistic value, or misread a table. Check the edit log that comes back with each result, and open saved models in the APSIM GUI when it matters.
- **Results are model estimates, not measurements.** Check them against local trial data before you act on them.
- **Downloaded soil is wrong for now.** apsimNGpy 1.5.6, the library this server uses, returns the same Iowa soil for any point you ask for. A fix is in progress. Until it lands, don't use `set_soil`, and ask for `run_points` with `with_soil=false` (it is on by default). Keep the model's own soil, or use a model with a local soil (for example from APSoil).
- **Downloaded weather is coarse.** NASA POWER is a grid of roughly 50 km. Its daily records start in 1981 and its solar radiation in 1984, so start runs in 1984 or later. For real work, use your own `.met` file (for example from SILO in Australia).
- **No adding or removing nodes.** You can edit any existing node, but not add a new report or manager, because those calls are broken in apsimNGpy with APSIM 2026.7. Build the structure in the APSIM GUI, then open the file.
- **Size limits.** Up to 4 factors and 64 treatments per factorial, 60 sites per `run_points` call, 1,000 rows per `read_output` page. A session closes after 30 minutes without use, and at most 8 are open at once.
- **Licences.** APSIM is free for non-commercial use only; commercial use needs a licence from the [APSIM Initiative](https://www.apsim.info). This project's code is Apache-2.0.

## Development

Only `src/apsim_mcp/engine.py` touches apsimNGpy, and it imports it only when needed. So the tool logic and most tests run without APSIM.

```bash
git clone https://github.com/Briggs599/apsim-mcp && cd apsim-mcp
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -q          # engine tests are skipped
```

Engine tests need APSIM installed, are marked `engine`, and are skipped unless `APSIM_BIN_PATH` is set:

```bash
.venv/bin/pip install -e ".[dev,serve,engine]"
APSIM_BIN_PATH="/path/to/APSIM/bin" .venv/bin/python -m pytest -m engine -v
```

`server.py` only registers the tools. The tool logic is in `primitives.py`, sessions in `session.py`, and the setup check in `doctor.py`.

## Contributing

Bug reports and pull requests are welcome on [GitHub](https://github.com/Briggs599/apsim-mcp/issues). Please run the tests before you open a pull request, and say which APSIM version you used for anything engine-related.

## Licence

Apache-2.0. See [LICENSE](LICENSE). APSIM has its own licence (see [Limits](#limits)).

## Acknowledgements

- The [APSIM Initiative](https://www.apsim.info) for APSIM Next Gen.
- Richard Magala for [apsimNGpy](https://github.com/MAGALA-RICHARD/apsimNGpy), the Python library this server is built on.
- [NASA POWER](https://power.larc.nasa.gov) for daily weather data.
- [ISRIC SoilGrids](https://soilgrids.org) for global soil data.
