# apsim-mcp

An MCP server that lets an LLM operate the **APSIM Next Gen** crop simulator in
natural language, **for any point on Earth** — climate from SILO (Australia) or
**NASA POWER** (global) and soil from **SoilGrids** (global), all by lat/lon. The
**Darling Downs, QLD** is the one fully-*curated* region (tuned management, cited
calibration, benchmarks, frost); anywhere else runs the global core with honest
"not-localized" flags. Crops: **sorghum, wheat, chickpea**. Ships with an eval
harness testing whether tool-grounding improves agronomic answers.

> Research/insight tool — **not** farming advice. Outputs are model estimates
> that need an agronomist's interpretation.

## What it does
APSIM is a **biophysical** model. This server answers only: yield, phenology,
soil water, nitrogen, sowing date, fertiliser, rotation, irrigation — and
**refuses** pests, disease, weeds, storm/hail, markets, and post-harvest (with
pointers to the right specialist). Yields are reported as a **P10/P50/P90** range
across climate years, never a single number, always with assumptions surfaced. If
the model can't run, it says so and fabricates nothing.

`run_scenario` runs the real APSIM engine and responds to inputs: a fertiliser-N
override, for example, produces a proper N-response curve (sorghum P50 ≈ 0.6 t/ha
at 0 kg N → ≈ 8.4 t/ha at 160 kg N). Management assumptions are **read back from
the model**, so what the tool reports equals what actually ran.

**Design posture — a thin connector, not an agronomist.** The server bakes in *no*
local agronomy (no regional planting calendars, no "smart" regional defaults — that
would be hardcoding the very knowledge that varies most). Instead every run returns a
structured **`reliability`** signal: an overall level, and for each assumption
(sowing window, cultivar, soil, N…) a `confidence` and a **`steer`** hint. Off the
curated Darling Downs the sowing window is flagged *low confidence* with a hint like
*"ask the grower when they normally plant"* — so **Claude and the grower** supply the
agronomy and do the steering; the tool just runs APSIM faithfully and says how much to
trust what it assumed.

## Tool surface (7 tools)
| Tool | Purpose |
|---|---|
| `check_answerability(question)` | Is this in APSIM's envelope? (points out-of-model asks to a specialist) |
| `list_capabilities()` | What APSIM can / cannot simulate. |
| `list_options(crop)` | Discover valid `options` (levers + defaults) and cultivar names for a crop. |
| `explain_assumptions(crop, location, sowing_window?)` | Assumptions a run would use. |
| `run_scenario(crop, location, lat?, lon?, sowing_window?, options?)` | Run → P10/P50/P90 yield + a **`reliability`** signal (level + per-assumption confidence + `steer` hints) + `growth` (biomass, harvest index). Pass **lat/lon** for any point on Earth. |
| `compare_scenarios(crop, variants, location?, lat?, lon?)` | Run several option-variants side-by-side (e.g. N rates). |
| `assess_frost_risk(crop, location?, lat?, lon?)` | **Climate** frost-risk advisory (Darling Downs only) — NOT an APSIM sim. |

## System architecture
A grower's natural-language question flows through the LLM agent to the MCP server,
which orchestrates a **pure core** (no engine needed) plus a **lazily-loaded engine**
and **data sources**. Every result is fail-closed with assumptions read back from the
model, so what's reported equals what actually ran.

```
   Grower's question (natural language)
              │
              ▼
     LLM agent (Claude)          ← agent_prompt.md: biophysical-only, insight-not-advice
              │  MCP protocol (JSON-RPC over stdio)
              ▼
 ┌──────────────────────────────────────────────────────────────────┐
 │  apsim-mcp server   (FastMCP · server.py)  → 7 tools               │
 │  apsim_tools.py  — orchestration + fail-closed (thin surface)      │
 │                                                                    │
 │  PURE CORE (stdlib only; the test suite runs without APSIM):       │
 │    scope.py     in/out-of-model gate + specialist pointers         │
 │    crops.py     per-crop catalog + build_assumptions               │
 │    summary.py   P10/P50/P90 percentile math                        │
 │    frost.py     climate frost-risk from the SILO min-temp series   │
 │                                                                    │
 │  ENGINE-FACING (operate on the model / network, imported lazily):  │
 │    overrides.py apply user levers (N, sowing, cultivar, density)   │
 │    readback.py  read soil / management / water back from the model │
 │    engine.py ──────────────┐         data_sources.py ────────┐     │
 └────────────────────────────┼──────────────────────────────── ┼─────┘
                              ▼                                  ▼
                   apsimNGpy → APSIM Next Gen      climate: SILO (AU) / NASA POWER
                   runs the .apsimx, returns       (global) · soil: SoilGrids (global)
                   per-year yields (pandas)        — all by lat/lon
```

Design invariants: the pure core imports with **zero third-party deps** (so
`pytest` runs green without the engine); `apsimNGpy`/`pandas` and the SILO fetch load
**lazily** and **fail-safe** (a missing engine or climate degrades to an honest note,
never a fabricated number); the model sees only the 7 tools.

## Status
**Live engine + real localized climate.** APSIM Next Gen (2026.7) via `apsimNGpy`
runs sorghum, wheat and chickpea end-to-end against **real SILO climate for the
Darling Downs** (1980–2024), returning P10/P50/P90 over a consistent window
(sorghum 42 yr, wheat 37 yr). Overrides (fertiliser N, **sowing date**, cultivar,
population) apply to the model, and soil + management are **read back** so the
reported assumptions equal what ran (the examples ship real Darling Downs Vertosols —
Hermitage, Bongeen). Scenario comparison is real: shifting sorghum sowing to early
September drops establishment to 19 of 42 years — surfaced as a smaller `n_years`.
`assess_frost_risk` reports the climate frost risk in a crop's flowering window
(wheat ≈ 69% of years, Sep–Oct) — a climate statistic, not an APSIM simulation.
Discovery (`list_options`) and `compare_scenarios` let an agent find valid inputs and
compare option-variants in one call. **Worldwide:** pass lat/lon to run anywhere — off
the Darling Downs the sowing window is **auto-adjusted for the hemisphere** (so a bare
Morocco wheat run sows Nov–Jan, not May) and the tool flags that cultivar/N/calibration
aren't localized. A **20-region global validation sweep** (6 continents, both
hemispheres) confirms the contract holds everywhere: 18/20 ran with sensible yields +
honest NASA-POWER/SoilGrids provenance, 2 fail-closed honestly (a known SoilGrids→APSIM
soil-consistency edge), **0 fabrications**. Readiness-hardened: network fetches are
timeout-bounded (no hung calls), coordinates are validated, engine errors are made
actionable, and a **low-establishment CAUTION** flags wrong-season/water-limited runs
(e.g. Saskatchewan winter-wheat default → advises spring sowing). **107 tests** (81 pure
+ 26 engine-gated, incl. the 20-region sweep); 20 evals + a 45-question bank with **19
cited gold answers**. To validate by hand: [docs/hand_validation.md](docs/hand_validation.md).

**Calibration (potential vs commercial):** APSIM yields are well-managed, water-limited
**potential** and run high vs commercial paddocks. So the default run now (a) applies a
**realistic agronomic N rate** (not the example's 160 kg) and (b) reports **two
figures** — the APSIM *potential* yield and a rough *commercial-scale estimate*
(potential × 0.7, the published yield gap). Calibrated to the Darling Downs benchmarks
(e.g. wheat commercial P50 ≈ 2.1 t/ha ≈ the regional average). Both are model insight,
not a paddock forecast — see [docs/darling_downs_benchmarks.md](docs/darling_downs_benchmarks.md).
Other not-done-yet items (disclosed in every result): soil is the example's Vertosol,
not the **APSoil profile nearest your paddock**; initial soil water/N aren't edited;
chickpea runs a time-of-sowing factorial (flagged); defaults await agronomist
sign-off. See [DECISIONS.md](DECISIONS.md) and [TODO_OPERATIONAL.md](TODO_OPERATIONAL.md)
for what's left, [docs/out_of_model_scope.md](docs/out_of_model_scope.md) for the
refused topics, and [docs/research_scope.md](docs/research_scope.md) (no existing
APSIM-MCP / APSIM LLM integration).

## Quickstart
Pure logic + tests, **no engine needed**:
```
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"
python -m pytest -q                 # engine tests auto-skip without APSIM
```

**Fastest path to first use of the MCP:**
1. Install APSIM Next Gen ([registration.apsim.info](https://registration.apsim.info)) —
   a standard install is **auto-detected**, so no path to configure.
2. `pip install -e ".[engine,serve]"`
3. `cp .env.example .env`, then set `SILO_USERNAME` (any email — enables real climate)
   and `APSIM_MCP_WORKDIR` (a **local**, non-cloud-synced dir).
4. Verify: **`apsim-mcp-doctor`** (checks APSIM, workdir, SILO, deps with fix hints).
5. Register with Claude Desktop — add to `claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "apsim-mcp": {
      "command": "apsim-mcp",
      "env": { "APSIM_MCP_WORKDIR": "C:/apsim_runs", "SILO_USERNAME": "you@example.com" }
    }
  }
}
```
`APSIM_BIN_PATH` is optional (auto-detected); a local `.env` is auto-loaded too.
Detail: [docs/setup.md](docs/setup.md) · [docs/usage.md](docs/usage.md) ·
[docs/hand_validation.md](docs/hand_validation.md) (test it against real data) ·
[docs/supervision_boundary.md](docs/supervision_boundary.md).

## Data & licences
Engine: APSIM Next Gen via `apsimNGpy` (Apache-2.0), **non-commercial** use (a free
tool for growers). Climate: **SILO DataDrill** (Australia, CC BY 4.0, any email) and
**NASA POWER** (global, public, no key). Soil: **SoilGrids/ISRIC** (global, CC BY 4.0)
for any point; the Darling Downs uses its curated Vertosol. Never commit `.env`/secrets
(gitignored).
