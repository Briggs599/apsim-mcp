# Decisions for review — apsim-mcp

Prepared overnight for your morning review. These are calls **only you (or an
agronomist) can make** — I've taken each as far as I safely can and given a
recommendation. Nothing here is blocking the code from running today; they're
about turning a working engine into a *trustworthy, localized* tool.

Context on tonight's progress is at the bottom ("What changed tonight").

---

## TL;DR — the four that matter most
1. **D2 — Localize climate + soil (SILO key + soil source).** Biggest gap between
   "demo" and "real". I need a free SILO API key from you and a soil-source call.
2. **D4 — Agronomist sign-off on defaults** (cultivar, sowing, N rate, initial
   water/N). Right now these are the APSIM *example's* values, not Darling Downs.
3. **D3 — How we produce P10/P50/P90** (esp. chickpea, which is currently only
   4 climate years). A modelling call.
4. **D1 — APSIM licence** (non-commercial vs Special Use). Blocks any commercial
   or distributed use.

---

## D1. APSIM licence: non-commercial vs Special Use  ⚠️ blocks distribution
**Context.** APSIM Next Gen needs a licence to use. The repo itself (Apache-2.0,
Python only, no APSIM binaries) is already public, but *running* APSIM is governed
by APSIM's licence.
**Options.** (a) **Non-commercial** — free; fine for research, a portfolio piece,
internal insight. (b) **Special Use** — required if this becomes a paid product or
a service offered to third parties (negotiated with APSIM Initiative).
**My recommendation.** Non-commercial for now (this is a research/insight tool).
Revisit only if you decide to commercialize. Also worth a 5-min check that the
public repo is compliant (I believe it is — no binaries shipped).
**What it unblocks.** Any external sharing / commercial deployment.

## D2. Localize climate + soil  ⭐ biggest functional gap
**Context.** Every run today uses the bundled example's *own* climate and soil, not
the actual Darling Downs paddock. The tool already says so in every result. To be
genuinely useful it needs real local data.
**Sub-decisions I need from you:**
- **D2a — SILO API key.** SILO (longpaddock.qld.gov.au/silo) now requires a free
  registered key for DataDrill `.met` weather. Please register and drop the key in
  the env as `SILO_API_KEY` (never commit it). Then I build the `.met` fetcher.
- **D2b — Soil source.** Pick one:
  - **APSoil nearest-profile** *(recommended)* — ~1000 curated AU profiles incl.
    Darling Downs Vertosols; I disclose the distance to the chosen profile.
  - **ASRIS grids** — national coverage, less locally curated.
  - **apsimNGpy `get_soil_from_web`** — ISRIC/global; lowest AU fidelity (avoid).
**My recommendation.** SILO DataDrill for climate + APSoil nearest-profile for soil,
with the proximity distance surfaced (the assumption plumbing for this already
exists in `data_sources.py`).
**What it unblocks.** Location-specific accuracy; evals E07/E10/E11 that assume a
localized soil/climate; real grower relevance.

## D3. How we produce the P10/P50/P90 distribution  (modelling call)
**Context (measured tonight).** The examples differ:
- Sorghum: 1 site × **96 climate years (1901–2000)** → clean deciles ✓
- Wheat: 1 site × **77 climate years (1900–2000)** → clean deciles ✓
- Chickpea: a **Time-of-Sowing factorial, only 4 years (1992–1995)** → 12 rows =
  4 years × 3 sowing times. **Not** a clean climate-year distribution. The tool now
  emits a CAUTION note for this, but it's not a real fix.
**Options.** (a) *(recommended)* Once SILO is wired, run **all three crops as one
continuous long single-site series over the same window** (e.g. 1980–2023) so
P10/P50/P90 means the same thing for every crop and comparisons are fair.
(b) Keep each example's shipped design (inconsistent; chickpea stays weak).
**My recommendation.** (a). It also makes cross-crop evals (E18: "wheat vs chickpea
in a dry year") legitimate.
**What it unblocks.** Trustworthy chickpea deciles; cross-crop comparability.

## D4. Agronomist sign-off on defaults  (domain truth — I must not invent)
**Context.** Cultivar / sowing / fertiliser now come from the APSIM example and are
*read back* so we report exactly what ran — but they are not validated for the
Darling Downs:
| Lever | Current (example) value | Needs |
|---|---|---|
| Cultivar | sorghum Buster · wheat Hartog · chickpea Amethyst | confirm/replace for region |
| Sowing | sorghum 1-Nov→10-Jan · wheat 1-May→10-Jul · chickpea 25-Apr | confirm realistic windows |
| Fertiliser N | sorghum & wheat **160 kg N/ha** · chickpea 0 (legume) | 160 looks high — confirm a default |
| Initial soil water | not yet read/applied | set a convention (e.g. % PAW) |
| Initial mineral N | not yet read/applied | set a convention (e.g. kg N/ha) |
**My recommendation.** Give me the agronomist's values and I wire them as the
defaults; until then the tool honestly labels these "example default, agronomist to
confirm." (The N-response mechanism is proven — see tonight's notes — so a better
default N is a one-line change.)

## D5. Read + apply initial soil water & mineral N  (pairs with D4)
**Context.** These materially affect dryland yield and are currently neither read
from nor written to the model (honestly flagged). Wiring them is straightforward
once D4 gives a default convention.
**My recommendation.** Approve a convention in D4 and I'll wire read-back + editing
(soil Water node + NO3/NH4 solutes), same pattern as the fertiliser lever.

## D6. Question-bank gold answers  (agronomist owns)
**Context.** 45 biophysical questions are drafted; all `gold_answer: null`. Numeric
correctness must come from an expert, not me.
**My recommendation.** Have the agronomist attach expected yield bands / directional
answers to a starter subset (the 10 assertion-graded evals + ~10 headline
questions). That flips on accuracy scoring in the eval harness.

## D7. Wire the eval agent for live runs  (needs a key)
**Context.** The harness grading dispatch is implemented and unit-tested against a
fake agent. To grade the *real* grounded agent end-to-end it needs
`ANTHROPIC_API_KEY` + a small agent loop (Messages API + the 4 tools), and the
LLM-judged evals need a judge model.
**My recommendation.** Provide `ANTHROPIC_API_KEY` and I'll wire the agent loop so
`python eval/harness.py run` executes the E3/E4 trust gates for real.

## D8. Product scope: crops & region  (confirm or expand)
**Context.** Currently sorghum / wheat / chickpea on the Darling Downs. APSIM ships
examples for many more crops (barley, maize, mungbean, canola, cotton…).
**My recommendation.** Keep the 3-crop Darling Downs focus for depth now; tell me
the priority additions and I can extend the `_MANAGEMENT`/`_YIELD_SOURCE` maps
per crop (each needs the same inspect-and-verify pass I did tonight).

## D9. Deployment target & audience  (product)
**Context.** The MCP server (FastMCP, stdio) is wired for Claude Desktop/Code. Who
are the users — you (portfolio/demo) or actual growers?
**My recommendation.** Local MCP server first. If real growers are ever in scope,
we tighten the "insight not advice" disclaimers and add a usage boundary doc before
any release (ties back to D1 OBA/approval).

---

## What changed tonight (engine iteration)
- **Real overrides.** `run_scenario` now edits the example's managers for
  **fertiliser N, cultivar, and plant population**, and reads management back so
  the reported assumptions equal what actually ran. Verified N-response (sorghum
  0→160 kg N lifts P50 ≈ 0.6 → 8.4 t/ha; textbook plateau by 250).
- **Fixed a standing honesty bug:** chickpea cultivar default was `Jimbour`; the
  example actually runs `Amethyst` — now read from the model, not guessed.
- **Distribution honesty:** the tool now counts distinct climate years and flags
  when a "distribution" is really a small factorial (chickpea).
- **Eval harness:** grading dispatch implemented + unit-tested (fake agent).
- **Question bank:** 30 → 45 (incl. cultivar/population levers). All gold=null.
- **Tests:** 34 green (32 pure + 2 engine-gated). README/design_notes/TODO updated.
- Housekeeping: dead code removed, typing fixed, all engine I/O kept off C:/OneDrive.

## What I'll do next once you decide
- **D2 approved** → build SILO `.met` + APSoil nearest-profile resolvers.
- **D4 values given** → set real defaults + wire initial water/N (D5).
- **D3 = long series** → switch all crops to one continuous climate-year run.
- **D7 key given** → wire the live eval agent and run the E3/E4 trust gates.
