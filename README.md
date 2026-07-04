# apsim-mcp

An MCP server that lets an LLM (Claude) operate the **APSIM Next Gen** crop simulator in
plain language — **for any point on Earth**. Ask about crop yield, nitrogen, sowing date,
or rotations and it runs the real biophysical model and returns a **P10/P50/P90** yield
range with every assumption surfaced. Climate comes from **SILO** (Australia) or **NASA
POWER** (global) and soil from **SoilGrids** (global), all by lat/lon. The **Darling Downs,
QLD** is the one fully-*curated* region (tuned management, cited calibration, frost); anywhere
else runs the global core with honest "not-localized" flags. Crops: **sorghum, wheat, chickpea**.

> ⚠️ **Research/insight tool — not farming advice.** Outputs are model estimates that need an
> agronomist's interpretation. It never fabricates a number: if the model can't run, it says so.

## Why it's useful
An LLM alone will happily invent a yield figure. A crop model won't — but it's hard to drive.
apsim-mcp puts a real, validated simulator behind the LLM so answers are **grounded in
biophysics, not guessed**, and honestly scoped:

- **Real engine, real response.** A fertiliser-N override produces a proper N-response curve
  (sorghum P50 ≈ 0.6 t/ha at 0 kg N → ≈ 8.4 t/ha at 160 kg N). Management is **read back from
  the model**, so what's reported equals what actually ran.
- **Honest by construction.** Yields are a range across climate years, never a single number;
  every run carries a `reliability` signal and provenance; out-of-model asks (pests, disease,
  weeds, markets, post-harvest) are **refused** with a pointer to the right specialist.
- **A thin connector, not an agronomist.** It bakes in *no* local agronomy — no regional
  planting calendars, no "smart" defaults (that's the knowledge that varies most). Instead each
  run flags how much to trust each assumption and hints what to confirm, so **Claude and the
  grower** supply the local agronomy.

## The 7 tools
| Tool | Purpose |
|---|---|
| `check_answerability(question)` | Is this in APSIM's biophysical envelope? Points out-of-model asks to a specialist. |
| `list_capabilities()` | What APSIM can / cannot simulate. |
| `list_options(crop)` | Discover valid `options` (levers + defaults) and cultivar names. |
| `explain_assumptions(crop, location, …)` | The assumptions a run would use — without running. |
| `run_scenario(crop, location, lat?, lon?, options?)` | **Main tool.** Run → P10/P50/P90 yield + `reliability` + `growth` (biomass, harvest index). Pass **lat/lon** for any point on Earth. |
| `compare_scenarios(crop, variants, …)` | Run up to 6 option-variants side-by-side (e.g. N rates, sowing dates). |
| `assess_frost_risk(crop, …)` | **Climate** frost-risk advisory (Darling Downs only) — NOT an APSIM sim. |

All tools are **read-only** (MCP `readOnlyHint`); the ones that fetch climate/soil are flagged
`openWorldHint` so a client can auto-allow reads while still surfacing which touch the network.

## Install & setup
Two tiers: the **pure** tier (tool logic + tests) needs only Python; the **engine** tier adds
APSIM to actually simulate.

### 1. Pure tier — any OS
```bash
# Windows (PowerShell)
python -m venv .venv; .venv\Scripts\pip install -e ".[dev]"; python -m pytest -q

# macOS / Linux
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && python -m pytest -q
```
Engine-gated tests auto-skip without APSIM.

### 2. Engine tier — to simulate
1. **Install APSIM Next Gen** — free non-commercial registration at
   [registration.apsim.info](https://registration.apsim.info). It bundles its own .NET runtime.
   A standard install is **auto-detected** on all three OSes (`C:\Program Files\APSIM*`,
   `/Applications/APSIM*.app`, `/usr/local/lib/apsim*`); set `APSIM_BIN_PATH` only if detection misses.
2. Install engine + transport: `pip install -e ".[engine,serve]"`
3. Configure the environment — copy `.env.example` → `.env` (auto-loaded):

   | Var | Set to |
   |---|---|
   | `APSIM_MCP_WORKDIR` | a **local** dir for runs — **never** OneDrive/Dropbox/iCloud (cloud sync corrupts the SQLite results DB mid-run). Win `D:\apsim-runs` · mac/Linux `~/apsim-runs` |
   | `SILO_USERNAME` | any email — enables real SILO climate (free DataDrill tier, no key). Unset → NASA POWER fallback. |

4. **Verify:** `apsim-mcp-doctor` — checks APSIM, workdir, SILO and deps, each with a fix hint.

### 3. Connect to Claude
**Easiest — install as a plugin** (this repo ships a manifest; launches via
[`uv`](https://docs.astral.sh/uv/) — cross-platform, no manual venv). Install `uv` once
(`winget install astral-sh.uv`, or the astral installer), then in Claude Code/Desktop:
```
/plugin marketplace add Briggs599/apsim-mcp   →  install apsim-mcp  →  restart
```
The pure tools work immediately; engine tools fail-closed with a clear message until APSIM is
installed (step 2) — then set the `.mcp.json` extra to `--extra serve --extra engine`.

**Or wire it manually** into `claude_desktop_config.json`, pointing `command` at the console
script's **full path** (bare `apsim-mcp` isn't on a GUI app's PATH):
```json
{
  "mcpServers": {
    "apsim-mcp": {
      "command": "/full/path/to/.venv/bin/apsim-mcp",
      "env": { "APSIM_MCP_WORKDIR": "~/apsim-runs", "SILO_USERNAME": "you@example.com" }
    }
  }
}
```
On Windows, `command` = `C:/path/to/.venv/Scripts/apsim-mcp.exe`. The config file lives at
`%APPDATA%\Claude\` (Windows), `~/Library/Application Support/Claude/` (macOS), or
`~/.config/Claude/` (Linux). Fully restart Claude after editing.

## Usage
Drive it in natural language; the agent picks the tool. A few patterns:

- **Baseline yield** — *"What sorghum yield near Dalby?"* → `run_scenario("sorghum")` →
  P10/P50/P90 across ~42 climate years, soil + cultivar read back.
- **N response** — `options={"fertiliser_kg_n_ha": 0}` vs `160` → the Mitscherlich curve (≈ 0.6 → 8.4 t/ha).
- **Sowing risk** — `options={"sowing_window": "1-sep to 30-sep"}`, and watch `n_years`: fewer
  years established = real establishment risk, not just a yield change.
- **Any point on Earth** — *"run wheat at lat 42.06, lon -93.88"*. Climate = NASA POWER,
  soil = SoilGrids; sowing auto-adjusts for the hemisphere; cultivar/N flagged not-localized.
- **Out of scope** — *"Should I spray for helicoverpa?"* → a clear refusal + specialist pointer,
  never an invented number.

**Reading the output:** `distribution` is APSIM's well-managed, water-limited *potential*;
`commercial_estimate` (potential × 0.7, the published yield gap) is the closer figure for a real
paddock. `assumptions` = what actually ran (read back from the model). `reliability` =
per-assumption confidence + a `steer` hint. `ok:false` = couldn't run, reason given, nothing faked.

## Architecture
NL question → LLM agent → MCP (JSON-RPC over stdio) → **apsim-mcp** (FastMCP, 7 tools). A
**pure core** (stdlib only — scope gate, crop catalog, percentile math, frost) imports with zero
third-party deps, so the test suite runs green without the engine. **Engine-facing** modules
(`apsimNGpy` → APSIM Next Gen, plus SILO / NASA POWER / SoilGrids data by lat/lon) load **lazily**
and **fail-safe** — a missing engine or climate degrades to an honest note, never a fabricated
number. Every result is fail-closed with assumptions read back so what's reported equals what ran.

## Validation & status
Live engine (APSIM Next Gen 2026.7 via `apsimNGpy`) on real localized climate:

- Sorghum / wheat / chickpea run end-to-end on **real SILO Darling Downs climate** (1980–2024),
  P10/P50/P90 over a consistent window (sorghum 42 yr, wheat 37 yr).
- Overrides (N, sowing date, cultivar, population) apply to the model; soil + management are
  **read back**; calibrated to DD benchmarks (wheat commercial P50 ≈ 2.1 t/ha ≈ regional average).
- **20-region global sweep** (6 continents, both hemispheres): 18/20 ran with sensible yields +
  honest NASA-POWER/SoilGrids provenance, 2 fail-closed honestly, **0 fabrications**.
- **121 tests** (95 pure + 26 engine-gated) · 20 evals + a 45-question bank with 19 cited gold
  answers · network fetches timeout-bounded · coordinates validated · engine errors made actionable.

Known not-done (disclosed in every result): soil is the example's real Vertosol, not the APSoil
profile nearest your paddock; chickpea runs a flagged time-of-sowing factorial; management defaults
await agronomist sign-off. (Detailed design log, benchmarks and the hand-validation guide live in
the git history — this README consolidated them.)

## Contributing
Contributions welcome — this is open source under Apache-2.0. Good first areas: more crops, an
APSoil nearest-profile lookup, additional curated regions, more cited gold answers.

1. Fork and set up the **pure tier** above — no APSIM needed to work on tool logic.
2. Keep the **posture**: a *thin connector* (no hardcoded local agronomy), fail-closed over
   fabricate, every result surfaces its assumptions, biophysical scope only (see `check_answerability`).
3. Keep the tool surface **thin** (7 tools) and the **pure core dependency-free** so `pytest -q`
   runs without the engine.
4. Add tests for new logic; run `python -m pytest -q` and `apsim-mcp-doctor` before opening a PR.
5. PR against `main` with a clear description — and be honest about what's validated vs indicative.

By contributing you agree your contribution is licensed under Apache-2.0.

## License & data
- **Code:** Apache-2.0 — see [LICENSE](LICENSE).
- **Engine:** APSIM Next Gen via `apsimNGpy` — **non-commercial** use (a free tool for growers);
  its licence is separate from this repo's and you accept it at registration.
- **Climate:** SILO DataDrill (Australia, CC BY 4.0, any email) · NASA POWER (global, public, no key).
- **Soil:** SoilGrids / ISRIC (global, CC BY 4.0); the Darling Downs uses its curated Vertosol.
- Never commit `.env` or secrets — they're git-ignored and read from the environment only.
