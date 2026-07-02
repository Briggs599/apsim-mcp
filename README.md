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
**refuses** pests, disease, weeds, frost/storm, markets, and post-harvest.
Yields are reported as a **P10/P50/P90** range across climate years, never a
single number, always with assumptions surfaced. If the model can't run, it
says so and fabricates nothing.

`run_scenario` runs the real APSIM engine and responds to inputs: a fertiliser-N
override, for example, produces a proper N-response curve (sorghum P50 ≈ 0.6 t/ha
at 0 kg N → ≈ 8.4 t/ha at 160 kg N). Management assumptions are **read back from
the model**, so what the tool reports equals what actually ran.

## Tool surface (the model sees 4)
| Tool | Purpose |
|---|---|
| `check_answerability(question)` | Is this in APSIM's envelope? |
| `list_capabilities()` | What APSIM can / cannot simulate. |
| `explain_assumptions(crop, location, sowing_window?)` | Assumptions a run would use. |
| `run_scenario(crop, location, sowing_window?, options?)` | Run → P10/P50/P90 yield. |

## Status
**Live engine wired.** APSIM Next Gen (2026.7) via `apsimNGpy` runs sorghum,
wheat and chickpea end-to-end, returning real P10/P50/P90 across the example's
climate years. Overrides (fertiliser N, cultivar, population) apply to the model
and are read back into the assumptions. **28 tests green** (26 pure + 2
engine-gated); 20 benchmark evals + a 30-question bank drafted.

**Not done yet (disclosed in every result):** runs use the bundled example's own
climate and soil — **not yet localized** to a paddock via SILO/ASRIS — and initial
soil water/N are not yet read or edited. See [DECISIONS.md](DECISIONS.md) for the
open calls and [docs/test_and_eval_plan.md](docs/test_and_eval_plan.md) for the
plan. A research pass confirmed **no existing APSIM-MCP or APSIM LLM integration**
([docs/research_scope.md](docs/research_scope.md)).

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
