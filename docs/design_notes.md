# Design notes

Decisions made this pass, and why. Prioritised **simplicity** and **stability**.

## Decisions
- **Thin surface (4 tools).** The model sees `check_answerability`,
  `list_capabilities`, `explain_assumptions`, `run_scenario` — never apsimNGpy
  internals. Fewer tools = fewer failure modes and easier grounding.
- **Pure core, lazy engine.** Scope gate, P10/P50/P90 summary, fail-closed and
  assumption assembly are stdlib-only and fully tested without APSIM. apsimNGpy /
  pandas / fastmcp import lazily, so a bare install runs the automatable suite.
- **Two install tiers** (`[dev]` pure, `[engine]`/`[serve]`). Keeps CI and the
  trust-gate tests fast and engine-free.
- **Distribution, never a point.** `run_scenario` always returns P10/P50/P90.
  Convention: P10 = poor year (decile ~1), P50 = median, P90 = good year.
- **Fail-closed everywhere.** Any engine error / empty result → `ok:false`, no
  number. Proven by tests 15-16 and eval E13.
- **Scope gate at the tool layer**, not just the prompt — keyword classifier is
  the first line; the agent prompt is the second. Both pinned by tests + E3.
- **Assumptions are first-class**, including the proximity-chosen soil disclosure.

## Open design questions — status against installed apsimNGpy 1.5.5
- **apsimNGpy entry points: CONFIRMED on 1.5.5.** Load `ApsimModel('<Crop>')`;
  run `.run()`; results via the `.results` property (pandas). Introspect with
  `inspect_model('Models.Manager')` / `inspect_model_parameters(...)`. Edit with
  `edit_model(model_type='Models.Manager', model_name=..., **params)` — note the
  **fully-qualified** `Models.Manager` string (the short `'Manager'` form in the
  docstring is rejected by `validate_model_obj`).
- **Yield variable + unit: RESOLVED.** Each example reports grain differently
  (sorghum `Sorghum.Grain.Wt`, wheat `Wheat.Grain.Total.Wt`, chickpea `GrainWt`),
  all in g/m²; convert ×0.01 → t/ha. See `_YIELD_SOURCE` in `apsim_tools.py`.
- **Overrides: WIRED.** fertiliser N / cultivar / population edit the example's
  managers and are read back so assumptions == reality. Verified: sorghum N-
  response 0→160 kg N lifts P50 ~0.6→~8.4 t/ha (Mitscherlich plateau).
- Climate years for a stable decile distribution — **still open**; the example's
  own multi-year run is used for now (sorghum 96 rows, wheat 77, chickpea 12).
  Australian practice (Yield Prophet) uses a long historical SILO run.
- **SILO/APSoil is still a GAP (not yet wired):** apsimNGpy `get_soil_from_web()`
  is US SSURGO / ISRIC, not APSoil/ASRIS — the AU soil + SILO `.met` path is
  **custom** (ASRIS API + SILO DataDrill). This is why `data_sources.py` is a
  separate boundary; it currently returns honest "not localized" metadata.

## Prior-art scan — result: no duplication
The deep-research job found **no existing APSIM MCP server and no APSIM Next Gen
LLM/agent integration**. Full cited findings, API surface, and the SILO/APSoil gap
are in [research_scope.md](research_scope.md). Note: the one paper claiming
grounding improves agronomic *outcomes* was **refuted** — frame the uplift evals
around answer specificity/honesty, not outcome gains.
