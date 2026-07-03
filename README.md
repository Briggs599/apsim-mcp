# apsim-mcp

An MCP server that lets an LLM operate the **APSIM Next Gen** crop simulator in
natural language for Australian grain growers. Region: **Darling Downs, QLD**.
Crops: **sorghum, wheat, chickpea**. Ships with an eval harness testing whether
tool-grounding improves agronomic answers.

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

## Tool surface (5 tools)
| Tool | Purpose |
|---|---|
| `check_answerability(question)` | Is this in APSIM's envelope? (points out-of-model asks to a specialist) |
| `list_capabilities()` | What APSIM can / cannot simulate. |
| `explain_assumptions(crop, location, sowing_window?)` | Assumptions a run would use. |
| `run_scenario(crop, location, sowing_window?, options?)` | Run → P10/P50/P90 yield. |
| `assess_frost_risk(crop, location?)` | **Climate** frost-risk advisory — explicitly NOT an APSIM sim. |

## Status
**Live engine + real localized climate.** APSIM Next Gen (2026.7) via `apsimNGpy`
runs sorghum, wheat and chickpea end-to-end against **real SILO climate for the
Darling Downs** (1980–2024), returning P10/P50/P90 over a consistent window
(sorghum 42 yr, wheat 37 yr). Overrides (fertiliser N, **sowing date**, cultivar,
population) apply to the model, and soil + management are **read back** so the
reported assumptions equal what ran (the examples ship real Darling Downs Vertosols —
Hermitage, Bongeen). Scenario comparison is real: shifting sorghum sowing to early
September drops establishment to 19 of 42 years — surfaced as a smaller `n_years`.
A 5th tool, `assess_frost_risk`, reports the climate frost risk in a crop's
flowering window (wheat ≈ 69% of years, Sep–Oct) — clearly labelled a climate
statistic, not an APSIM simulation. **56 tests green** (50 pure + 6 engine-gated);
20 evals + a 45-question bank with **19 cited gold answers**.

**⚠️ Calibration note (be critical):** the runs use the example's well-fertilised
(160 kg N) management and model no biotic losses, so yields are **potential /
trial-scale and run HIGH vs commercial paddocks** (sorghum sim P50 ≈ 8.4 vs a
regional median ≈ 3.7 t/ha). See [docs/darling_downs_benchmarks.md](docs/darling_downs_benchmarks.md).
Other not-done-yet items (disclosed in every result): soil is the example's Vertosol,
not the **APSoil profile nearest your paddock**; initial soil water/N aren't edited;
chickpea runs a time-of-sowing factorial (flagged); defaults await agronomist
sign-off. See [DECISIONS.md](DECISIONS.md) and [TODO_OPERATIONAL.md](TODO_OPERATIONAL.md)
for what's left, [docs/out_of_model_scope.md](docs/out_of_model_scope.md) for the
refused topics, and [docs/research_scope.md](docs/research_scope.md) (no existing
APSIM-MCP / APSIM LLM integration).

## Quickstart
Pure logic + tests, no engine needed:
```
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"
python -m pytest -q                 # engine tests auto-skip without APSIM
python eval/harness.py summary
```
With the engine (see [docs/setup.md](docs/setup.md) for install + a non-synced
working dir — the results DB must not sit on OneDrive/Dropbox):
```
pip install -e ".[engine,serve]"
export APSIM_BIN_PATH=/path/to/APSIM/bin
export APSIM_MCP_WORKDIR=/some/local/dir     # NOT cloud-synced
python -m pytest -q                          # now runs the engine tests too
```
Who-owns-what: [docs/supervision_boundary.md](docs/supervision_boundary.md).

## Data & licences
Engine: APSIM Next Gen via the `apsimNGpy` package (Apache-2.0). Climate: SILO
(CC BY 4.0, key in env) — not yet wired. Soil: APSoil/ASRIS — not yet wired.
APSIM licence choice (non-commercial vs Special Use) is pending — do not
distribute until resolved.
