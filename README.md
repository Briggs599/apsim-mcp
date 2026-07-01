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

## Tool surface (the model sees 4)
| Tool | Purpose |
|---|---|
| `check_answerability(question)` | Is this in APSIM's envelope? |
| `list_capabilities()` | What APSIM can / cannot simulate. |
| `explain_assumptions(crop, location, sowing_window?)` | Assumptions a run would use. |
| `run_scenario(crop, location, sowing_window?, options?)` | Run → P10/P50/P90 yield. |

## Status
Pre-engine scaffold. Pure logic + **20/20 tests green**; 20 benchmark evals and a
30-question bank drafted. Engine touch-points are marked `# VERIFY` and wired
after installing APSIM. A research pass confirmed **no existing APSIM-MCP or APSIM
LLM integration** — see [docs/research_scope.md](docs/research_scope.md). Plan:
[docs/test_and_eval_plan.md](docs/test_and_eval_plan.md).

## Quickstart
```
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"
python -m pytest -q
python eval/harness.py summary
```
Engine + climate/soil setup: [docs/setup.md](docs/setup.md).
Who-owns-what: [docs/supervision_boundary.md](docs/supervision_boundary.md).

## Data & licences
Engine: APSIM Next Gen via the `apsimNGpy` package (Apache-2.0). Climate: SILO
(CC BY 4.0, key in env). Soil: APSoil/ASRIS. APSIM licence choice (non-commercial
vs Special Use) is pending — do not distribute until resolved.
