# Research scope findings

Deep-research pass (2026-06-30): 5 angles, 25 sources fetched, 25 claims
adversarially verified (22 confirmed, 3 refuted). Confidence noted per item.
Anything version-dependent is flagged **VERIFY-ON-INSTALL**.

## 1. Prior art — are we duplicating anything?
**No. Build it.** (high confidence, verified 3-0 via adversarial search)
- **No APSIM MCP server exists. No LLM/agent integration with APSIM Next Gen or
  apsimNGpy exists.** ([SoftwareX](https://www.sciencedirect.com/science/article/pii/S2352711025004625),
  [Elsevier repo](https://github.com/ElsevierSoftwareX/SOFTX-D-25-00656) — apsimNGpy
  README states it is "not an LLM, AI, or MCP integration".)
- LLM-over-crop-sim work exists but targets **other** models: DSSAT via Gym-DSSAT
  ("New Agronomists", [arXiv 2403.19839](https://arxiv.org/html/2403.19839v1)),
  WOFOST, Cycles. None wrap APSIM; none use MCP.
- [AgriWorld](https://arxiv.org/html/2602.15325v1) (Feb 2026) — LLM ag reasoning,
  but a proprietary tool-protocol, no named simulator, no MCP.
- [PwC "Simulation Agent"](https://arxiv.org/html/2505.13761v1) (May 2025) —
  domain-general LangChain tool-calling; establishes the principle we rely on:
  *"The LLM acts as an interface and interpreter, not as the source of truth."*
- **⚠️ Refuted (0-3):** the "New Agronomists" 49%/67% profit-gain figures. **There
  is no surviving empirical proof that simulator-grounding improves agronomic
  OUTCOMES.** Our hypothesis rests on the design principle only → the uplift evals
  (E16-E18) must judge answer **specificity + honesty**, not outcome gains.

## 2. apsimNGpy API — researched entry points (VERIFY-ON-INSTALL)
Verified against maintainer master-branch source + docs, **not** a pinned install.
Latest **v1.5.5** (18 Jun 2026, PyPI authoritative; GitHub lags). Python ≥3.10,
pythonnet ≥3.0.1. Needs .NET SDK + `Models.exe` on PATH.

| Operation | Entry point | Notes |
|---|---|---|
| Load `.apsimx` | `ApsimModel` (`from apsimNGpy.core.apsim import ApsimModel`) | subclasses `CoreModel`; context-manager supported |
| Edit sowing/mgmt/cultivar/fertiliser/weather/soil | `edit_model_by_path(path, clear_old=False, **kwargs)` | path-based; dispatches to Weather/Manager/Cultivar/Clock/soil editors. Sibling `edit_model` (by attribute) |
| Run | `run()` | on `CoreModel` |
| Results → DataFrame | `get_simulated_output()` or `.results` | returns `pd.DataFrame` |
| Introspect | `inspect_model()` | discover paths before editing |
| Bin path | `set_apsim_bin_path(...)` / `apsim_bin_context(path)` | `apsimNGpy.core.config` |
| Eval metrics (harness) | `apsimNGpy.validation.evaluator` | RMSE, RRMSE, WIA, Bias, MAE, Lin's CCC, R² |

Version-volatile data helpers (medium confidence): `replace_met_file`,
`get_weather_from_file/_web`, `get_soil_from_web`, `replace_downloaded_soils`,
`extract_soil_physical`, `edit_cultivar`, `set_params`. Confirm names on install.

## 3. MCP design patterns — our design is aligned
- [Anthropic — writing tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents):
  don't 1:1-wrap an API; few, non-overlapping tools; strict typed I/O; return only
  high-signal fields, hide low-level identifiers. → validates the 4-tool surface.
- [MCP spec](https://modelcontextprotocol.io/specification/2025-06-18/server/tools):
  `outputSchema` + `structuredContent` for typed P10/P50/P90 output; two error
  channels (JSON-RPC protocol errors vs `isError:true` execution errors) → our
  fail-closed `ok:false` result maps to the execution-error channel.

## 4. Yield distribution convention — practice-supported, method OPEN
Not nailed by a verified claim, but the Australian practice is clear from the
sources: long-run simulation over historical climate years → decile / probability-
of-exceedance framing ([Yield Prophet](https://www.csiro.au/en/research/plants/crops/grains/yield-prophet),
Whopper Cropper, GRDC). **VERIFY** the exact APSIM method (climate-year ensemble
vs factorial) and the standard [report variables + units](https://www.apsim.info/documentation/model-documentation/infrastructure-and-management-documentation/report-output-file/)
(yield kg/ha vs t/ha) against the model config.

## 5. SILO + APSoil for Darling Downs — GAP, likely custom path
- **⚠️ apsimNGpy's `get_soil_from_web()` is US SSURGO-derived, not APSoil/ASRIS.**
  The Australian soil path likely needs the [ASRIS API](https://asris.csiro.au/ASRISApi/swagger/ui/index)
  directly, not a built-in helper.
- **SILO** `.met`: [DataDrill API](https://www.longpaddock.qld.gov.au/silo/api-documentation/)
  emits an APSIM format; the rOpenSci [`get_data_drill_apsim`](https://docs.ropensci.org/weatherOz/reference/get_data_drill_apsim.html)
  pattern is a working reference. SILO now requires a registered key. Not confirmed
  that apsimNGpy has a SILO helper → build `.met` generation ourselves.
- [APSoil](https://www.apsim.info/apsim-model/apsoil/) is the profile catalogue.

## Open questions (carry into the engine phase)
1. Exact P10/P50/P90 production method + report variables/units in APSIM.
2. Working SILO DataDrill + ASRIS retrieval for the Downs (custom `.met`/soil).
3. Exact signatures of the API entry points on **installed v1.5.5** (ApsimModel vs
   inherited CoreModel).
4. Any non-indexed mid-2026 APSIM LLM/MCP effort not surfaced by search.
