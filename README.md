# apsim-mcp

An MCP server that lets Claude drive the APSIM Next Gen crop simulator from plain-language
questions. Ask about crop yield, nitrogen, or sowing date and it runs the model and returns a
yield range with the assumptions it used. It works anywhere by lat/lon: climate comes from SILO
in Australia and NASA POWER elsewhere, and soil from SoilGrids. The Darling Downs in Queensland
is the one region with curated management and calibration; everywhere else uses the global
defaults and flags what isn't localised. Crops are sorghum, wheat, and chickpea.

This is a research and insight tool, not farming advice. The numbers are model estimates that an
agronomist needs to interpret, and when the model can't run it says so instead of inventing a figure.

## Why

An LLM on its own will guess a yield number. A crop model won't, but it's fiddly to drive.
apsim-mcp sits between the two: Claude asks, APSIM answers, and the answer comes back with the
assumptions behind it.

A few specifics:

- Yields come back as a P10/P50/P90 range across historical climate years, not a single number.
- After a run, the management settings are read back from the model, so what's reported is what
  actually ran. Change the nitrogen rate and the yield response follows.
- Questions outside APSIM's scope (pests, disease, weeds, markets, storage) are declined with a
  pointer to the right specialist rather than answered with a made-up figure.
- There's no built-in local agronomy. Rather than guess a region's planting calendar or lean on
  "smart" defaults, each run says how far to trust each assumption and what to confirm, and leaves
  the local knowledge to you and the grower.

## Tools

| Tool | Purpose |
|---|---|
| `check_answerability(question)` | Whether APSIM can answer the question, or where to send it if not. |
| `list_capabilities()` | What APSIM can and can't simulate here. |
| `list_options(crop)` | Valid options (levers, defaults, cultivar names) for a crop. |
| `explain_assumptions(crop, location, …)` | The assumptions a run would use, without running it. |
| `run_scenario(crop, location, lat?, lon?, options?)` | Run the model and return a P10/P50/P90 yield range plus reliability and growth outputs. Pass lat/lon for any location. |
| `compare_scenarios(crop, variants, …)` | Run up to six option variants side by side (N rates, sowing dates). |
| `assess_frost_risk(crop, …)` | A climate-based frost-risk figure for the Darling Downs. Not an APSIM simulation. |

The tools are read-only, so a client can allow them without prompting on every call.

## Setup

There are two tiers. The pure tier is the tool logic and tests and needs only Python. The engine
tier adds APSIM so it can actually simulate.

### Pure tier

```bash
# Windows (PowerShell)
python -m venv .venv; .venv\Scripts\pip install -e ".[dev]"; python -m pytest -q

# macOS / Linux
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && python -m pytest -q
```

Engine tests skip automatically when APSIM isn't installed.

### Engine tier

1. Install APSIM Next Gen from [registration.apsim.info](https://registration.apsim.info) (free,
   non-commercial). It ships its own .NET runtime, and a standard install is found automatically
   on Windows, macOS and Linux. Set `APSIM_BIN_PATH` only if that fails.
2. `pip install -e ".[engine,serve]"`
3. Copy `.env.example` to `.env` if you want to change anything. Two settings matter:
   - `APSIM_MCP_WORKDIR` is where runs are written. Keep it on a local disk, not OneDrive/Dropbox/
     iCloud, since cloud sync corrupts the results database mid-run. It defaults to a temp directory.
   - `SILO_USERNAME` is any email address; it turns on real SILO climate for Australian points.
     Without it, those points fall back to NASA POWER.
4. Run `apsim-mcp-doctor`. It lists what's set up and what's missing, with a fix for each.

### Connect to Claude

The simplest route is the plugin. Install [uv](https://docs.astral.sh/uv/) (`winget install
astral-sh.uv`, or the astral installer), then in Claude:

```
/plugin marketplace add Briggs599/apsim-mcp
```

Install `apsim-mcp` and restart. The pure tools work right away; the engine tools return a clear
message until APSIM is installed.

To wire it up by hand instead, add this to `claude_desktop_config.json`, using the full path to the
console script (the bare name isn't on a GUI app's PATH):

```json
{
  "mcpServers": {
    "apsim-mcp": {
      "command": "/full/path/to/.venv/bin/apsim-mcp",
      "env": { "SILO_USERNAME": "you@example.com" }
    }
  }
}
```

On Windows the command is `C:/path/to/.venv/Scripts/apsim-mcp.exe`. The config file lives in
`%APPDATA%\Claude\` on Windows, `~/Library/Application Support/Claude/` on macOS, and
`~/.config/Claude/` on Linux. Restart Claude after editing.

## Usage

Ask in plain language and Claude picks the tool. Some examples:

- "What sorghum yield can I expect near Dalby?" runs a baseline scenario and reports the range
  across climate years, with the soil and cultivar it used.
- Comparing `fertiliser_kg_n_ha` of 0 against 160 traces the nitrogen response.
- Changing `sowing_window` and watching `n_years` shows sowing risk: a window that establishes in
  fewer years is riskier, not just lower-yielding.
- "Run wheat at lat 42.06, lon -93.88" runs anywhere on Earth, with NASA POWER climate, SoilGrids
  soil, and sowing shifted for the hemisphere. Cultivar and nitrogen stay flagged as not localised.
- "Should I spray for helicoverpa?" is declined with a pointer to an agronomist, not a number.

A result carries two yield figures. `distribution` is APSIM's water-limited potential, and
`commercial_estimate` (potential scaled by a yield-gap factor) is closer to a real paddock.
`assumptions` is what actually ran, `reliability` scores each assumption and suggests what to
confirm, and `ok: false` means the run failed, with the reason, and no yield.

## How it works

A question travels from Claude over MCP (JSON-RPC on stdio) to the server. A pure core (the scope
gate, crop catalogue, percentile maths, and frost calculation) uses only the standard library,
which is why the tests run without the engine. The engine-facing parts (apsimNGpy driving APSIM,
plus the SILO, NASA POWER and SoilGrids data sources) load lazily and fail safe: a missing engine
or a failed fetch becomes an honest note rather than a fabricated result. After each run the
management is read back from the model, so the report matches what ran.

## Contributing

Contributions are welcome. Good places to start are more crops, an APSoil nearest-profile lookup,
more curated regions, or more cited reference yields.

Set up the pure tier above; you don't need APSIM to work on the tool logic. Keep the design as it
is: no hardcoded local agronomy, fail closed rather than fabricate, every result surfaces its
assumptions, and biophysical scope only. Keep the pure core free of third-party dependencies so
the tests run without the engine. Add tests for new logic, and run `pytest -q` and `apsim-mcp-doctor`
before opening a PR against `main`. Contributions are licensed under Apache-2.0.

## Licence and data

- Code is Apache-2.0 (see [LICENSE](LICENSE)).
- APSIM Next Gen, driven through apsimNGpy, is free for non-commercial use under its own licence,
  which you accept when you register.
- Climate: SILO DataDrill (Australia, CC BY 4.0) and NASA POWER (global, public).
- Soil: SoilGrids / ISRIC (global, CC BY 4.0).
- `.env` and secrets are git-ignored and read from the environment only.
