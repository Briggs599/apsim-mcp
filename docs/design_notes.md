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

## Open design questions (confirm with research + installed engine)
- Exact apsimNGpy entry points for load / edit / met / soil / run / results
  (`# VERIFY` markers). API shifts between releases.
- APSIM report variable + unit for harvestable yield (convert to t/ha).
- How many climate years to run for a stable decile distribution.
- SILO access shape (DataDrill params, key handling) and APSoil nearest-profile call.

## Prior-art scan
A deep-research job was run to check for an existing APSIM MCP / LLM-over-crop-model
solution and to pin the apsimNGpy API and yield-distribution conventions.
**Findings: see the research report (pasted into this section once the job completes).**
Until then, treat the API specifics above as unverified.
