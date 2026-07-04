# Ag-scientist panel design review (2026-07-03)

Six independent ag-scientist personas each used the **live engine** for their own random
research purpose, then critiqued the design. Findings below, plus the fixes applied and
the prioritized roadmap. (Method: 6 subagents with isolated workdirs; several spawned
their own literature fact-checks against ICRISAT / FAO GIEWS / FEWS NET / peer-reviewed
APSIM papers.)

## Verdict
**Core sound, presentation weak.** The adversarial APSIM modeler — who tried hard to
break it — concluded it is *"a legitimate, honest APSIM front-end… I could not get it to
fabricate a number."* Read-back is genuine (verified live: set N=0/150/cultivar=MR43 →
exactly those returned), units/percentile math are textbook, fail-closed held against
every bad input, and soil provenance is never mislabeled. The weaknesses are in how the
honesty is *presented*, and one systematic agronomic error.

## Strengths (cross-validated by multiple reviewers)
- Real APSIM, correct yield extraction / unit conversion / percentile math (adversarial).
- Genuine read-back of what actually ran, not echoed inputs (adversarial, physiologist).
- Fail-closed everywhere; no fabrication under any adversarial input (all).
- Soil provenance honest — SoilGrids never mislabeled as an Australian Vertosol (soil sci).
- Cultivar lever real + meaningful, rank-consistent GxE across environments (physiologist).
- Two-number (potential vs commercial) framing read as a genuine safety feature (extension).
- Pest/disease refusal with a specialist pointer (extension, systems).
- Unusually candid `DECISIONS.md` self-documentation (soil sci, systems).

## Finding 1 — honesty lives in prose; structured fields look uniformly confident
The single most-repeated theme (5 of 6 reviewers, same root from different angles):
- **Survivorship P10** (climate-risk): a run that established in 22/41 years reports a P10
  computed over *survivor years only* — downside biased upward, and the caution didn't fire
  (it only triggered below 50%).
- **Factorial hidden** (systems): chickpea's 3×-sowing factorial shows as a clean
  `n_years: 123` / `sowing_window: "25-apr"`; the structured fields don't reveal it.
- **Ocean point** (adversarial): `(0,-160)` → `ok=True`, P50 2.7 t/ha; honest only if you
  read the notes.
- **Buried localization flag** (extension) and **bare/stale soil name** (soil sci,
  physiologist).

→ **Fix direction (roadmap):** promote honesty into *structured* fields — a
`reliability`/`confidence` enum, `distribution_kind` (clean_series/factorial/survivor),
establishment ratio, `soil_localized` — so a downstream LLM can't miss what a human skims.

## Finding 2 — the +6-month sowing shift is agronomically wrong off validated regions
Confirmed against authoritative sources by the panel's own literature checks:
- **Ethiopia chickpea:** tool says **25-Oct**; real optimum **early Aug–early Sept**
  (ICRISAT/Bejiga; Ada'a district 28 Aug–5 Sept). ~7–8 weeks too late.
- **Maradi (Niger) sorghum:** tool says **1-May**; real onset **mid-June**, safe sowing
  **Jun–mid-Jul** (FEWS NET; Sivakumar 1988 names Maradi; Mali APSIM paper). 1-May sows
  into the dry season.

The low-establishment caution catches *extreme* failures (Saskatchewan), not
subtle-but-wrong dates that still establish. **And the 20-region sweep only checks
*mechanical* honesty, not calendar correctness** — it would pass with every Sahel date 6
weeks off. → **Roadmap:** real per-region sowing calendars / region profiles; until then,
a louder structural "sowing window is a generic hemisphere guess, not locally validated"
signal for un-validated points.

## Concrete bugs found → FIXED this pass
1. **`fungicide`/pesticide guardrail gap** (systems) — the documented safety example
   returned `unclear` not a refusal. Added the chemical-control keywords.
2. **Stale/bare soil name** (physiologist, soil sci) — a SoilGrids run reported the
   example's stale node name ("HRS") 2,500 km away; wheat/global showed a bare "Soil".
   Now labelled by true provenance ("SoilGrids/ISRIC global profile" / "characterised
   APSIM example profile").
3. **Miscued establishment caution** (physiologist) — southern summer sorghum got
   wheat/winter-kill text. Now crop-aware; also **broadened to the 50–70% band** so the
   survivorship gap (Finding 1) warns that P10 covers only survivor years.
4. **`explain_assumptions` silently ignored location** (soil sci) — "what would Iowa
   assume?" returned Darling Downs data. Now takes lat/lon and flags a non-DD location
   given without coordinates.
5. **Doc bug** (climate-risk) — usage.md said the no-SILO fallback is "the example's own
   climate"; corrected to NASA POWER.
- Non-bug: `list_options` levers reported as `name: None` did **not** reproduce (levers
  use the `option` key, correctly populated).

## Roadmap
1. **Structured-honesty / `reliability` layer** (Finding 1) — **DONE**. `run_scenario`
   returns a `reliability` object: `level` (high/medium/low), `distribution_kind`
   (clean_series/factorial/survivor_subset), established-vs-available years, and an
   `assumptions` list where each item has a `confidence` and a **`steer`** hint. Separates
   "it ran" (`ok`) from "it's trustworthy". agent_prompt.md tells the agent to steer the
   grower on low-confidence assumptions.
2. **Real sowing calendars / region profiles** (Finding 2) — **DECLINED BY DESIGN.** The
   project is a *thin connector*: it must bake in NO local agronomy (regional calendars =
   more hardcoding, the opposite of the goal). Instead the reliability layer (#1) surfaces
   the sowing window as a LOW-confidence assumption with a steer hint, so **Claude + the
   grower** supply the real planting date. This is the deliberate resolution of Finding 2.
3. **Expose biomass · harvest index** (physiologist) — **DONE**. `run_scenario` returns a
   `growth` object (above-ground biomass t/ha + harvest index, medians across years) from
   the `AboveGround.Wt` column. (Peak LAI / flowering date still need a daily report
   variable in the `.apsimx` — deferred.)
4. **Risk framing** (climate-risk) — return periods (1-in-N-year), CIs on P10, detrending;
   frost beyond the Darling Downs. *(open)*
5. **Land/no-data gate** (adversarial) — an ocean/ice coordinate should not return
   `ok=True` on fallback soil. *(open; partly mitigated — such runs now report
   `reliability.level: low`.)*
6. **Systems mode** (systems) — a single-season mode with initial soil-water/N levers is
   the path to real rotation/carryover modelling; until then scope rotation questions as
   "partial", not clean in-model. *(open)*
7. **Governance — resolve DECISIONS D9** (extension): audience is **growers, via Claude**
   (per the maintainer) — the tool is a connector and Claude does the steering. Plain-
   language risk translation is Claude's job; the tool's contribution is the structured
   `reliability`/`steer` signal it now emits. *(clarified)*
