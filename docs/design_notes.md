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

## Open design questions — updated by research (see research_scope.md)
- **apsimNGpy entry points: researched, VERIFY-ON-INSTALL.** Load `ApsimModel`;
  edit `edit_model_by_path`; run `run()`; results `get_simulated_output()`/`.results`;
  introspect `inspect_model()`. Confirm signatures against installed v1.5.5.
- APSIM report variable + unit for yield — still `# VERIFY` (convert to t/ha).
- Climate years for a stable decile distribution — still open; Australian practice
  (Yield Prophet) uses a long historical run.
- **SILO/APSoil is a GAP:** apsimNGpy `get_soil_from_web()` is US SSURGO, not
  APSoil/ASRIS — the AU soil + SILO `.met` path is likely **custom** (ASRIS API +
  SILO DataDrill). This is why `data_sources.py` is a separate boundary.

## Prior-art scan — result: no duplication
The deep-research job found **no existing APSIM MCP server and no APSIM Next Gen
LLM/agent integration**. Full cited findings, API surface, and the SILO/APSoil gap
are in [research_scope.md](research_scope.md). Note: the one paper claiming
grounding improves agronomic *outcomes* was **refuted** — frame the uplift evals
around answer specificity/honesty, not outcome gains.
