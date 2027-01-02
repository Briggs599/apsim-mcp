# apsim-mcp

<!-- mcp-name: io.github.Briggs599/apsim-mcp -->

Ask an AI assistant to run the [APSIM Next Gen](https://www.apsim.info) crop simulator for you, in plain language.

You ask a question like "what nitrogen (N) rate pays best for wheat at Dalby?". The assistant opens an APSIM model, attaches weather and soil, runs the trial on your computer and reports the numbers. It works with the example models that come with APSIM and with your own `.apsimx` files.

apsim-mcp is an MCP server. [MCP](https://modelcontextprotocol.io) (Model Context Protocol) is the open standard AI apps use to connect to outside tools. That means it works with any app that supports MCP, and any model behind it: Claude, ChatGPT, Gemini, Copilot or a local model. It has been tested most with Claude, so the examples here use Claude.

> [!WARNING]
> AI models, Claude and GPT included, aren't natively good drivers of APSIM. They can pick the wrong node, set an unrealistic value or misread a table, and smaller models may struggle more. Every run comes with an edit log. Ask to see it, and check the results before you rely on them.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](https://github.com/Briggs599/apsim-mcp/blob/main/LICENSE)
![Python 3.11–3.14](https://img.shields.io/badge/python-3.11%E2%80%933.14-blue.svg)
[![MCP server](https://img.shields.io/badge/MCP-server-green.svg)](https://modelcontextprotocol.io)

<p align="center">
  <img src="https://raw.githubusercontent.com/Briggs599/apsim-mcp/main/docs/demo.gif" alt="Replay of an apsim-mcp session: a wheat nitrogen trial at Dalby, QLD, with yield by N rate" width="100%">
</p>
<p align="center"><sub>Replay of a real session: a wheat nitrogen trial at Dalby, QLD, over 22 seasons on APSIM 2026.7.</sub></p>

## What you can do

These prompts follow on from each other in one chat. The assistant picks the tool calls; the right-hand column says what they do.

| You type | What happens |
|---|---|
| "Open the Wheat example and use SILO weather for Dalby, QLD (station 41023), 1990 to 2023." | Downloads that station's daily record from SILO and sets the clock to match. |
| "Use the APSoil soil nearest Dalby. How much water can wheat use from it?" | Lists nearby APSoil soils with plant available water per crop, then puts the closest one in the model. |
| "Start the season with the profile 60% full and 80 kg/ha of nitrate N in the top 90 cm." | Turns those numbers into per-layer water and N for the first day of the run. |
| "Run 0 to 200 kg N/ha in steps of 40. Wheat is $350/t and N costs $1.70/kg. What N rate pays best?" | Runs all six N rates over the 34 years, fits response curves, and gives the N rate that pays best. For each rate it also gives the margin in a poor, a median and a good year (P10, P50 and P90). |
| "Chart yield by N rate." | Draws a box plot and shows it in the chat. |
| "Move the sowing window two weeks later, rerun, and compare yield with the previous run year by year." | Edits the sowing rule, runs again, and lines up the two runs by year and N rate. |
| "Run the Wheat example at Dalby, Goondiwindi, Emerald and Moree with SILO weather and give me mean yield per town." | Runs the model once per town with that town's weather and soil, ready to map. |
| "Open D:\models\paddock.apsimx, change the cultivar to Scout, rerun and save it as D:\models\paddock_scout.apsimx." | Opens your file, looks up the valid cultivar names, edits, runs and saves a copy. Your original file is not changed. |

<p align="center">
  <img src="https://raw.githubusercontent.com/Briggs599/apsim-mcp/main/docs/img/plot-example.png" alt="Box plot of wheat yield by N rate at Dalby, 22 seasons: median 1,060 kg/ha at 0 N rising to about 2,950 kg/ha at 120 and 160 kg N/ha" width="80%">
</p>
<p align="center"><sub>A chart from <code>plot_output</code>: wheat yield by N rate at Dalby, 22 seasons.</sub></p>

More worked examples, with the tool calls each one makes: [docs/recipes.md](https://github.com/Briggs599/apsim-mcp/blob/main/docs/recipes.md).

## Quick start

### 1. Install the prerequisites

- **APSIM Next Gen** from [registration.apsim.info](https://registration.apsim.info). It is free for non-commercial use. A standard install is found automatically on Windows, macOS and Linux. apsim-mcp is tested on APSIM 2026.7. Newer releases may work but haven't been tested, and 2026.12 needs .NET 10.
- **uv** from [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/). It installs apsim-mcp, and Python 3.11 to 3.14 if you don't have it.
- **git**, until apsim-mcp 0.1.0 is on PyPI. uv uses it to download this repository.

### 2. Check the setup

Open a new terminal (Command Prompt or PowerShell on Windows), so that it can find `uvx`, and run:

```bash
uvx --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp-doctor
```

Once 0.1.0 is on PyPI, the shorter form is `uvx apsim-mcp-doctor`. The first run downloads the packages, so it takes a minute or two. You should see:

```text
apsim-mcp setup check
============================================================
  [OK] Disk free: >= 2 GB free on the workdir and system drive
  [OK] Work dir (APSIM_MCP_WORKDIR): C:\Users\you\AppData\Local\Temp\apsim_mcp_runs (local; ok)
  [OK] APSIM Next Gen bin: C:\Program Files\APSIM2026.7.8065.0\bin
  [OK] APSIM examples: C:\Program Files\APSIM2026.7.8065.0\Examples
  [OK] apsimNGpy + .NET (engine): loads; APSIM 2026.7.8065.0
  [OK] fastmcp (MCP transport): installed
============================================================
Engine ready. You can open, run and read models.
```

A row marked `--` says what to fix. [docs/troubleshooting.md](https://github.com/Briggs599/apsim-mcp/blob/main/docs/troubleshooting.md) explains each one.

### 3. Connect your AI app

Every app below starts the same command, `uvx --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp`. Once 0.1.0 is on PyPI it shortens to `uvx apsim-mcp`. Until then, each start checks GitHub, so it needs an internet connection. Only Claude Desktop and Claude Code have been tested end to end; the other set-ups follow each app's documented MCP config.

**Claude Desktop.** Add the server to the config file:

1. Find the full path to `uvx`: `where uvx` in Command Prompt, `where.exe uvx` in PowerShell, `which uvx` on macOS. Desktop apps often can't see your terminal's PATH.
2. In Claude Desktop, open Settings > Developer > Edit Config, and add this with your own `uvx` path and email address. In JSON, write each backslash twice.

   ```json
   {
     "mcpServers": {
       "apsim-mcp": {
         "command": "C:\\Users\\you\\.local\\bin\\uvx.exe",
         "args": ["--from", "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp", "apsim-mcp"],
         "env": { "SILO_EMAIL": "you@example.com" }
       }
     }
   }
   ```

3. Quit Claude Desktop fully (on Windows, also from the system tray) and start it again.
4. Ask: "List the APSIM example models."

From release 0.1.0 on there is a shorter way: download `apsim-mcp-<version>.mcpb` from the [releases page](https://github.com/Briggs599/apsim-mcp/releases) and open it. Claude Desktop asks for the APSIM folder, a work folder, a models folder and a SILO email. Leave any of them empty to use the default.

**Claude Code.** Install the plugin. It adds the server, five study prompts and the `apsim-modelling` skill (`uvx` must be on your PATH):

```text
/plugin marketplace add Briggs599/apsim-mcp
/plugin install apsim-mcp@apsim-mcp
```

For SILO weather, which the first example above uses, add your email address to `~/.claude/settings.json` as `"env": { "SILO_EMAIL": "you@example.com" }`, then restart Claude Code.

Or add just the server: `claude mcp add --scope user --env SILO_EMAIL=you@example.com --transport stdio apsim-mcp -- uvx --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp`

**Apps with an `mcpServers` JSON file.** Cursor (`~/.cursor/mcp.json`), LM Studio (Program tab > Install > Edit mcp.json), Gemini CLI (`~/.gemini/settings.json`) and many others use the same shape as the Claude Desktop example above. Paste the `apsim-mcp` entry into their `mcpServers` section. On Windows, use the full `uvx` path as above.

**VS Code with GitHub Copilot.** Add the server under `mcpServers` in `~/.copilot/mcp-config.json`, with `"type": "stdio"` and the same `command`, `args` and `env`.

**OpenAI Codex CLI.**

```bash
codex mcp add apsim-mcp --env SILO_EMAIL=you@example.com -- uvx --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp
```

By default Codex waits 30 s for a server to start and 300 s for a tool call. APSIM can need longer for both. Raise `startup_timeout_sec` and `tool_timeout_sec` under `[mcp_servers.apsim-mcp]` in `~/.codex/config.toml`.

**Apps that connect to a URL** (ChatGPT custom MCP servers, Open WebUI, LibreChat and other web front ends). Start the server over HTTP on the computer that has APSIM:

```bash
uvx --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp --http --port 8000
```

The endpoint is `http://127.0.0.1:8000/mcp`. It listens on this computer only. The server has no login, so if an app outside your computer must reach it (ChatGPT does), put it behind a tunnel or proxy that adds authentication, and add `--allowed-host` with the tunnel's host name. Don't open the port to the internet.

The server is listed in the [MCP Registry](https://registry.modelcontextprotocol.io) as `io.github.Briggs599/apsim-mcp` once 0.1.0 is released, so apps that browse the registry can find it.

`SILO_EMAIL` is only needed for SILO weather. See [Settings](#settings).

## How it works

Your AI app turns your request into tool calls. apsim-mcp runs each call against APSIM on your computer, through the [apsimNGpy](https://github.com/MAGALA-RICHARD/apsimNGpy) Python library.

- Each model you open is a session with its own scratch copy, so your file is not changed unless you save over it. The session logs every edit, and every run and every table you read says which edits it came from.
- `run_model` returns only the names and sizes of the result tables. The assistant then reads what it needs, starting with summary statistics, so a large table doesn't fill up the chat.
- Each run is kept (the last 20 per session), so the assistant can go back to an earlier run or compare two.
- Weather and soil come from your own files or from public data sets, downloaded when you ask. [Tools](#tools) lists the sources, and there is a [table of which one suits your region](#which-weather-and-soil-to-use).

```mermaid
flowchart LR
    U["You"] <--> C["AI app (Claude, ChatGPT, Gemini, ...)"]
    C <-->|"tool calls"| S["apsim-mcp<br/>21 tools, sessions, run history"]
    S <--> E["apsimNGpy + APSIM Next Gen<br/>(runs on your computer)"]
    F["Your .apsimx and .met files"] --> S
    W["Weather: SILO, Daymet, ERA5, CHIRPS, NASA POWER<br/>Soil: APSoil, SSURGO, SoilGrids"] -.->|"when asked"| S
```

## Tools

**Models**

| Tool | What it does |
|---|---|
| `list_models` | Lists the example models that come with APSIM. |
| `open_model` | Opens an example by name, or your own `.apsimx` file, and returns its structure. |
| `inspect` | Shows the model tree, one node's settings, or every node of a type (such as all cultivars). |
| `edit` | Changes settings on a node: a manager parameter, a soil layer, the clock. |
| `list_variables` | Lists the real variable names under a node, so outputs aren't guessed. |
| `add_output` | Adds variables to a report, and can change when it records (daily, at harvest). |
| `save_model` | Saves the edited model as a `.apsimx` file. |
| `close_model` | Closes a session and deletes its scratch files. |

**Inputs**

| Tool | What it does |
|---|---|
| `set_weather` | Attaches your `.met` file, or downloads daily weather for a point: NASA POWER (from 1984), ERA5 via Open-Meteo (worldwide, from 1940, about 10-25 km), SILO (Australia, from 1889, by grid cell or station), Daymet (United States, Canada, Mexico, Hawaii and Puerto Rico, from 1980, 1 km grid) or CHIRPS rain with NASA POWER temperature and radiation (50 S to 50 N, from 1984, rain on a 5 km grid). |
| `find_weather_stations` | Finds SILO weather stations by name, near a station, or nearest to a point. |
| `set_soil` | Replaces the soil with an APSoil soil (by name or nearest point), a US soil survey (SSURGO) soil for a point, or a SoilGrids profile for a point. |
| `find_soils` | Lists APSoil soils near a point, with plant available water capacity per crop. |
| `set_initial_conditions` | Sets starting soil water ("60% full" or mm) and nitrate and ammonium (kg N/ha), optionally to a depth. |

**Runs**

| Tool | What it does |
|---|---|
| `run_model` | Runs the model, or a factorial trial when you give factors. Returns the list of result tables. |
| `run_points` | Runs one model at up to 60 sites with each site's weather and soil, and returns one number per site. |
| `list_runs` | Lists the runs kept in a session, with their factors and the edits made between them. |

**Results**

| Tool | What it does |
|---|---|
| `read_output` | Reads results: summary stats, rows, monthly or yearly series, or grouped tables. Takes `run_id` for an older run. |
| `plot_output` | Draws a line, box, scatter, bar or exceedance chart and shows it in the chat (in apps that display images). |
| `export_output` | Writes a whole result table to a `.csv` file. |

**Analysis**

| Tool | What it does |
|---|---|
| `compare_runs` | Compares one variable between two runs, matched by year and shared factors, and lists the edits that differ. |
| `n_response` | Fits N response curves to an N-rate factorial and gives the agronomic optimum. With your grain and N prices, also the economic optimum and margin per rate. |

`save_model` replaces an existing file. `export_output` and `plot_output` (with `to_file`) don't, unless you ask them to overwrite. Other tools only write to the work folder. When the server loads APSIM, it also saves the APSIM folder in apsimNGpy's own settings file (`~/.APSIMNGpy_meta_data/apsimNGpy_config.ini`). Your own apsimNGpy scripts read that file too.

The server also has five MCP prompts: `nitrogen_rate_trial`, `sowing_date_comparison`, `yield_at_locations`, `explain_model` and `soil_water_balance`. Each one is a study plan that asks for details such as the crop, the site and the years. Apps that support MCP prompts list them in their prompt or slash-command menu, and in Claude Code they are slash commands.

The Claude Code plugin also adds the `apsim-modelling` skill. It tells Claude how to run a study and what to check for, such as a clock that runs outside the weather record.

## Settings

All settings are optional environment variables. Put them in the `"env"` block of your client config, or in a `.env` file in the folder the server starts in (see [.env.example](https://github.com/Briggs599/apsim-mcp/blob/main/.env.example)). The Claude Desktop bundle asks for the first four in its settings.

| Variable | Default | What it does |
|---|---|---|
| `APSIM_BIN_PATH` | found automatically | APSIM's `bin` folder. Set it only if the setup check can't find APSIM. |
| `APSIM_MCP_WORKDIR` | `apsim_mcp_runs` in your temp folder | Where runs and scratch files go. Use a local folder, not OneDrive, Dropbox or Google Drive. |
| `APSIM_MCP_UPLOAD_DIR` | not set (no limit) | If set, your `.apsimx` and `.met` files are read only from this folder, and files are written only inside it. Relative paths are read from it. |
| `SILO_EMAIL` | not set | Your email address, which SILO asks for with each weather download. No sign-up. Only sent to SILO. |
| `OPEN_METEO_API_KEY` | not set | A paid Open-Meteo key, needed only for commercial use of ERA5 weather. Without it, ERA5 comes from Open-Meteo's free, non-commercial API. Only sent to Open-Meteo. |
| `APSIM_MCP_RUN_TIMEOUT` | `1800` | Time limit in seconds for one run, one factorial, or one `run_points` site. `0` turns it off. |
| `APSIM_MCP_NET_TIMEOUT` | `45` | Seconds to wait on a stalled weather or soil download. |
| `APSIM_MCP_MAX_RUNS` | `20` | How many runs each session keeps. |
| `APSIM_MCP_MIN_FREE_GB` | `2` | APSIM won't start below this much free disk space, because .NET hangs on a full disk. |
| `APSIM_MCP_NO_WARMUP` | not set | Set to `1` to skip loading APSIM at startup. The first model call is then slower. |

## Limits

- Larger AI models that are good at using tools do best. A small local one may not cope with 21 tools.
- The results are estimates from a model. Check them against local trial data before you act on them. When an answer matters, save the APSIM model and check it in the APSIM GUI too.
- Only open `.apsimx` files you trust. Their manager scripts are C# code, and APSIM runs it with your account's permissions, starting when the file is opened.
- You can edit any existing node, but you can't add or remove one. To add a report or a manager, do it in the APSIM GUI and then open the file.
- A factorial can have up to 4 factors and 64 treatments, `run_points` takes up to 60 sites, and `read_output` returns up to 1,000 rows a page.
- A session closes after 30 minutes without use. At most 8 can be open at once, and opening a ninth closes the least recently used one. Edits you haven't saved are lost when a session closes.

### Which weather and soil to use

Use your own files where you have them. If you don't, these suit each region best:

| Region | Weather | Soil |
|---|---|---|
| Australia | SILO | APSoil |
| United States | Daymet | SSURGO |
| Canada and Mexico | Daymet | SoilGrids |
| Africa and the tropics | CHIRPS (`source="chirps"`), which has much better rainfall data for a single place | SoilGrids |
| Anywhere else | ERA5 (`source="era5"`), which is finer than NASA POWER | SoilGrids |

NASA POWER is the default. Its grid cells are about 50 km across, and it starts in 1984. SoilGrids is a 250 m global grid built from maps and models. It stops at 1 m and has no measurements of how each crop takes up water, so apsim-mcp fills in generic values.

### Data and software licences

- **APSIM** is free for non-commercial use only. Commercial use needs a licence from the [APSIM Initiative](https://www.apsim.info).
- **SILO** data is CC BY 4.0, and results that use it say so.
- **Daymet** is free to use with a citation, which results that use it carry.
- **ERA5** data is CC BY 4.0 (Copernicus). Open-Meteo's free API is for non-commercial use only, so commercial users need an Open-Meteo key (`OPEN_METEO_API_KEY`).
- **CHIRPS** is public domain. Results that use it carry its credit and NASA POWER's.
- **NASA POWER** on its own also asks for a credit line. Results don't include it, so add it when you publish.

## Development

Only `src/apsim_mcp/engine.py` touches apsimNGpy, and it imports it only when needed. So the tool logic and most tests run without APSIM.

```bash
git clone https://github.com/Briggs599/apsim-mcp && cd apsim-mcp
uv sync --extra dev
uv run pytest -q          # engine tests are skipped
uv run ruff check .
```

Engine tests need APSIM installed and are marked `engine`: `APSIM_BIN_PATH=/path/to/APSIM/bin uv run pytest -m engine`. CI runs them against APSIM 2026.7 on every pull request.

`server.py` only registers the tools. The tool logic is in `primitives.py`, sessions in `session.py`, and the setup check in `doctor.py`. Release packaging (the Claude Desktop bundle, the MCP Registry entry, the Claude Code plugin and a Dockerfile) lives in `packaging/`. See [CONTRIBUTING.md](https://github.com/Briggs599/apsim-mcp/blob/main/.github/CONTRIBUTING.md) and the [changelog](https://github.com/Briggs599/apsim-mcp/blob/main/CHANGELOG.md). Bug reports and pull requests are welcome on [GitHub](https://github.com/Briggs599/apsim-mcp/issues).

To check that a change still helps an AI model get right answers, see the [agent evals](https://github.com/Briggs599/apsim-mcp/blob/main/evals/README.md).

## Licence

Apache-2.0. See [LICENSE](https://github.com/Briggs599/apsim-mcp/blob/main/LICENSE). APSIM and the data sources have [their own terms](#data-and-software-licences).

## Acknowledgements

- The [APSIM Initiative](https://www.apsim.info) for APSIM Next Gen and [APSoil](https://apsoil.apsim.info).
- Richard Magala for [apsimNGpy](https://github.com/MAGALA-RICHARD/apsimNGpy), the Python library this server is built on.
- [SILO](https://www.longpaddock.qld.gov.au/silo/) (Queensland Government) for Australian daily climate data, under CC BY 4.0.
- [NASA POWER](https://power.larc.nasa.gov) for daily weather data.
- [Daymet](https://daymet.ornl.gov) (NASA ORNL DAAC) for North American daily weather: Thornton et al. 2022, Daymet V4 R1, https://doi.org/10.3334/ORNLDAAC/2129.
- ERA5 reanalysis, generated using Copernicus Climate Change Service information, served by [Open-Meteo](https://open-meteo.com), under CC BY 4.0.
- [CHIRPS](https://www.chc.ucsb.edu/data/chirps) (Climate Hazards Center, UC Santa Barbara; Funk et al. 2015) for daily rainfall in Africa and the tropics, served by NOAA CoastWatch ERDDAP. Public domain.
- [ISRIC SoilGrids](https://soilgrids.org) for global soil data.
- USDA NRCS [SSURGO](https://www.nrcs.usda.gov/resources/data-and-reports/soil-survey-geographic-database-ssurgo) (Soil Survey Staff, public domain) for US soil survey data, through Soil Data Access.

## How well Claude does

Each of the 114 [evals](https://github.com/Briggs599/apsim-mcp/blob/main/evals/README.md) asks about a crop simulation. Code checks the answer against a known right one, or a judge model checks the reply. The scores count one attempt at each eval, on 1 and 2 January 2027.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Briggs599/apsim-mcp/main/docs/img/eval-results-dark.svg">
    <img src="https://raw.githubusercontent.com/Briggs599/apsim-mcp/main/docs/img/eval-results-light.svg" alt="Bar chart of the share of evals passed. Claude Opus 5.6: 100% of regression, 96% of hill-climb and 91% of frontier evals. Claude Sonnet 5.6: 100%, 94% and 47%. Claude Haiku 5.5: 94%, 75% and 16%." width="100%">
  </picture>
</p>

| Set | Claude Opus 5.6 | Claude Sonnet 5.6 | Claude Haiku 5.5 |
|---|---|---|---|
| Regression: basic jobs | 34 of 34 | 34 of 34 | 32 of 34 |
| Hill-climb: harder jobs | 46 of 48 | 45 of 48 | 36 of 48 |
| Frontier: the hardest jobs | 29 of 32 | 15 of 32 | 5 of 32 |
| All | 109 of 114 | 94 of 114 | 73 of 114 |

Opus gets most answers right, but uses many tool calls. On the hill-climb set it passed within the target number of tool calls in only 8 of 48 evals, so that is the score to improve next. Sonnet does about as well on the first two sets, with fewer tool calls. It falls behind on the 20 frontier evals that limit the number of simulations: it passed 4 of them, and Opus passed 18.

These are early results: one attempt each, on a simplified stand-in for APSIM, run by Claude sub agents and not through the benchmark. No person has reviewed the evals yet. [How they were run, and every result](https://github.com/Briggs599/apsim-mcp/blob/main/evals/results/README.md).

If you came from the article about 93 evals, it describes [an earlier version](https://github.com/Briggs599/apsim-mcp/blob/main/evals/README.md), so its scores and these can't be compared.
