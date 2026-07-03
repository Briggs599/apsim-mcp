# Decisions — apsim-mcp

Calls **only you (or an agronomist) can make**. **D1, D2, D3 are now RESOLVED and
built** (2026-07-03 pass); the remaining open items are **D4–D9 plus two follow-ups
(D2b soil-proximity, chickpea clean series)**. See "What changed" at the bottom.

---

## ✅ Resolved in this pass (your calls)
- **D1 — Licence: NON-COMMERCIAL / free MCP for farmers.** No blocker. (Detail in D1.)
- **D2 — Localize climate: DONE.** Real **SILO** DataDrill climate is now wired
  (1980–2024, cached), driving every run. Soil is now **read back** from the model
  and reported honestly (the examples already ship real Darling Downs Vertosols —
  Hermitage, Bongeen). *Open follow-up D2b: pick the APSoil profile nearest the
  user's paddock (with proximity distance).* Validation datasets researched →
  [docs/validation_datasets.md](docs/validation_datasets.md).
- **D3 — One long continuous climate run: DONE for sorghum & wheat** (clean 42- and
  37-year localized series). *Open follow-up: chickpea still runs its 3× time-of-
  sowing factorial (honestly flagged at runtime); a clean single series needs a
  config rebuild.*

## TL;DR — what's still open (most important first)
1. **D4 — Agronomist sign-off on defaults** (cultivar, sowing, N rate, initial
   water/N). Climate + soil are now real; management defaults still need a domain check.
2. **D2b — APSoil nearest-paddock soil** (with proximity distance) — the soil-fidelity
   upgrade over the example's (already-reasonable) Vertosol.
3. **D6/D7 — Gold answers + live eval agent** (needs an agronomist + ANTHROPIC_API_KEY).
4. **Chickpea clean series** — rebuild the chickpea config as one continuous run.

---

## D1. APSIM licence  ✅ RESOLVED: non-commercial
**Your call:** non-commercial — a **free MCP for farmers**, not a commercial product.
No blocker. The repo (Apache-2.0, Python only, no APSIM binaries) is fine to keep
public under APSIM's non-commercial terms. Revisit only if this ever becomes a paid
service. (One tidy-up worth doing before promoting it: a short LICENSE/usage note
stating the non-commercial APSIM dependency and the "insight, not advice" posture.)

## D2. Localize climate + soil  ✅ climate DONE · soil read-back DONE · D2b open
**Built this pass:** `resolve_climate` now fetches a real **SILO DataDrill `.met`**
for the point (1980–2024, cached to the workdir) and `_localize` swaps it into every
run and aligns the Clock — so all crops run the same real Darling Downs climate. The
SILO auth turned out to be `username=<email> + password=apirequest` (free/public);
the JWT you saved isn't accepted by DataDrill, so I added `SILO_USERNAME` to `.env`
and used that. Soil is now **read back** from the model and reported with its real
name + PAWC (e.g. chickpea = *Black Vertosol-Mywybilla (Bongeen No001)*, ~334 mm — an
actual Darling Downs APSoil profile). **Still open — D2b:** select the APSoil profile
*nearest the user's specific paddock* (ASRIS API) and disclose the distance.
<details><summary>original context</summary>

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
</details>

## D3. P10/P50/P90 over one continuous climate run  ✅ DONE (sorghum, wheat)
**Your call:** yes — run all crops as one continuous long series over the same
window. **Built:** with SILO wired, `_localize` sets each crop's Clock to 1980–2024,
so **sorghum (42 yr) and wheat (37 yr)** are now clean, comparable, real-climate
decile series. **Still open:** chickpea's example is a Time-of-Sowing *factorial*
(3 sowings × 45 yr = 135 rows). Attaching the real climate works and the tool
honestly flags it ("135 rows span 45 climate years"), but a **clean single chickpea
series needs the config rebuilt** as one continuous simulation (removing the factor
node breaks its FactorialReport, so it's a real rebuild, not a one-liner).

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

## D5. Initial soil water & mineral N  ✅ water read-back DONE · override deferred (by design)
**Built:** starting soil water is now **read back** and reported (e.g. sorghum starts
at *7% of PAWC, ~12 mm* — the examples begin dry). **Deferred, on purpose:** an
*override* of initial water/N is NOT wired because in a **continuous** run they only
affect season 1 and wash out (verified: overriding barely moves the 42-year P50) — so
it's low value and would mislead. Initial mineral N kg/ha isn't reported yet (the
model exposes it as per-layer ppm and the kg/ha conversion isn't available pre-run);
low priority for the same wash-out reason. If we ever add a **single-season** mode,
initial water/N become first-class overrides then.

## D5b. Sowing-date override  ✅ DONE (bonus this pass)
Sowing window/date is now a real override (`options["sowing_window"]="1-sep to 30-sep"`
or a single `"20-may"`), applied to the crop's sowing manager and read back. It's
high-value because it shifts **every** season and exposes establishment risk: e.g.
sorghum sown early-September on the Downs only establishes in **19 of 42 years**
(reported as a smaller `n_years`). Enables the sowing-comparison evals (E06/E09/E17).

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

## What changed — sowing + initial-water pass (2026-07-03)
- **Sowing-date override wired** (D5b): `sowing_window` now edits the sowing manager
  and is read back. Surfaces establishment risk — early-Sep sorghum establishes in
  only 19/42 years (`n_years` drops). Enables sowing-comparison evals.
- **Initial soil water read-back** (D5): reported honestly (sorghum starts ~7% PAWC).
  Initial water/N *override* deferred by design (washes out in a continuous run).
- **Tests: 43 green** (40 pure + 3 engine).

## What changed — localization pass (2026-07-03, your D1/D2/D3 calls)
- **Real SILO climate** wired end-to-end (`resolve_climate` → `_localize`): every
  run now uses actual Darling Downs weather (1980–2024, cached). Auth is the free
  `username=email + password=apirequest` method; `SILO_USERNAME` added to `.env`.
- **Soil read-back**: the reported soil is now the model's real profile + PAWC
  (sorghum *HRS* 176 mm, wheat 361 mm, chickpea *Bongeen Black Vertosol* 334 mm).
- **D3 clean series** for sorghum (42 yr) & wheat (37 yr); chickpea localized +
  factorial flagged (clean-series rebuild is the follow-up).
- **Validation datasets** researched → `docs/validation_datasets.md` (top pick:
  CSIRO Northern Farming Systems / Pampas, on the Darling Downs).

## Earlier pass (engine + overrides)
- Real overrides (fertiliser N / cultivar / population) with management read-back;
  sorghum N-response 0→160 kg N lifts P50 ≈ 0.6 → 8.4 t/ha. Distribution-honesty
  factorial flag. Eval harness grading dispatch. Question bank 30 → 45.

## What I'll do next
- **D2b** → APSoil nearest-paddock profile (with proximity distance) via ASRIS API.
  *(unsupervised-doable; next on my list unless you redirect)*
- **Chickpea** → rebuild as one continuous simulation for a clean decile series.
- **D4 values given** → set real management defaults (cultivar/sowing/N).
- **D7 key given** (`ANTHROPIC_API_KEY`) → wire the live eval agent + run E3/E4 gates.
