# TODO: to a fully-operational, useful APSIM MCP connector

Status snapshot and the path to "fully operational." Grouped by who can do it.
See [DECISIONS.md](DECISIONS.md) for the decisions already made and their rationale.

## ✅ Operational now
- **5 MCP tools** served (FastMCP): `check_answerability`, `list_capabilities`,
  `explain_assumptions`, `run_scenario`, `assess_frost_risk`.
- **Live APSIM engine** for sorghum/wheat/chickpea → real P10/P50/P90 in t/ha.
- **Real SILO climate** (1980–2024) localized to the Darling Downs point; consistent
  window across crops (sorghum 42 yr, wheat 37 yr).
- **Overrides that move results**: fertiliser N, sowing date, cultivar, population —
  edited into the model and **read back**, so assumptions == what ran. N-response and
  sowing-window establishment risk both verified against the engine.
- **Frost-risk advisory** from climate (clearly non-APSIM).
- **Honest scope gate** with specialist pointers; **fail-closed** everywhere.
- **56 tests** (50 pure + 6 engine-gated); clean 5-module structure; pushed to GitHub.
- Cited benchmarks ([docs/darling_downs_benchmarks.md](docs/darling_downs_benchmarks.md))
  and 19 gold-answer eval targets.

## Calibration (potential vs commercial) — DONE (a) + (b)
APSIM yields are well-managed water-limited POTENTIAL and run high vs commercial.
- [x] **(a) Realistic default N** — `REALISTIC_N_KG_HA` (sorghum 100, wheat 80,
      chickpea 0) applied by default instead of the example's ~160 kg (Lester 2010 /
      DAF 2024). Lowered sorghum potential P50 8.4→6.0, wheat 4.3→2.6.
- [x] **(b) Commercial estimate** — every result reports `commercial_estimate` =
      potential × 0.7 (yield gap; Hochman & Horan 2018), ALONGSIDE the potential.
      Calibrated to the DD benchmarks (wheat commercial P50 ≈ 2.1 ≈ regional; sorghum
      ≈ 4.2 vs 3.7; chickpea ≈ 2.4 vs 2.2). Configurable via options["commercial_factor"].
- [ ] **Per-crop yield-gap factors** (the gap varies by crop) — a refinement once an
      agronomist ratifies; a single 0.7 is the current best all-round fit.
- [ ] **Validate simulated vs observed** against NVT / CSIRO Pampas
      ([docs/validation_datasets.md](docs/validation_datasets.md)) and record the bias
      (the DSSAT-style `evaluate` tool would formalise this).

## I can do next, unsupervised (no new inputs needed)
- [ ] **Initial soil water / N read + edit** — currently read (water) / not read (N);
      wire initial mineral-N read-back (ppm→kg/ha via bulk density) and expose an
      initial-water lever for a future single-season mode.
- [ ] **Potential-vs-commercial framing** (above) once the approach is chosen.
- [ ] **More gold answers** for the remaining eval questions where a source exists.
- [ ] **Weed-competition scenario** (APSIM weed module) — a real biophysical add.
- [ ] Minor: friendlier sowing-window parser (`1-10-sep`), SILO cache-refresh env flag.

## Needs a decision / external input from YOU
- [ ] **D2b — APSoil nearest-paddock soil** (with proximity distance) via the ASRIS
      API. External API + marginal gain (example soils are already DD Vertosols) — say
      go/skip. *(soil matters every season, unlike initial water.)*
- [ ] **D4 — agronomist sign-off** on cultivar / sowing / **N rate** defaults for the
      Darling Downs. This unblocks the calibration above.
- [ ] **D6 — ratify the cited gold answers** (I sourced provisional cited values; a
      local agronomist confirms them).
- [ ] **D7 — `ANTHROPIC_API_KEY`** in `.env` → I wire the live eval agent (Messages
      API + the 5 tools) so `python eval/harness.py run` executes the E3/E4 trust
      gates against the real grounded agent (grading dispatch is already built + tested).
- [ ] **Chickpea clean series** — needs a rebuild of the example (the TOS factorial is
      structural; a single-sowing series needs an agronomist-chosen sowing time).
- [ ] **Release** — a short LICENSE/usage note (non-commercial APSIM dependency +
      "insight not advice") before promoting the repo.

## Worldwide (location) — CORE DONE
- [x] **Any point on Earth**: `run_scenario(crop, lat=, lon=)` uses SILO (AU) / NASA
      POWER (global) climate + SoilGrids soil. Verified Darling Downs / Iowa / Punjab.
- [ ] **Region profiles**: the Darling Downs is the one CURATED profile (tuned
      management, calibration, benchmarks, frost). Other regions need their own
      sowing windows / cultivars / calibration to be first-class rather than flagged
      "not localized". A `RegionProfile` abstraction + a couple of seeded regions
      (e.g. US Corn Belt, Indian rabi) would formalise this.
- [x] **Auto-localize sowing by hemisphere** — DONE: off the curated Darling Downs,
      `run_scenario` injects a hemisphere-appropriate sowing window (the southern DD
      dates shifted +6 months for a northern point) unless the user supplies one, so a
      bare global run sows in the right season. Verified: Morocco wheat now sows Nov–Jan
      (P50 3.78 t/ha over 36 yr) vs the old May window (established in only 10 yr).
      Cultivar / N / calibration are still DD-derived and flagged. (`crops.sowing_window_for`.)
- [ ] **Place-name geocoding** (free Nominatim/OSM) so "wheat near Lincoln, Nebraska"
      resolves to lat/lon without the user looking it up.
- [ ] **Frost worldwide**: latitude/hemisphere-aware flowering windows + a NASA .met
      path so `assess_frost_risk` works beyond the Darling Downs.

## Nice-to-have (later)
- [ ] More crops (barley, mungbean, canola) — each needs the same inspect-and-verify
      pass to add its entry to `crops.py`.
- [ ] Package + publish to PyPI so install is `pipx run apsim-mcp` / `uvx apsim-mcp`.

## Functionality ideas (from peer-MCP + APSIM-community research)
Studied **DSSAT-MCP** (a sibling crop-model MCP, same FastMCP/stdio stack) and the
**APSIM GitHub Discussions**. Key gaps/opportunities:
- [x] **Discovery tool** — DONE: `list_options(crop)` returns the valid levers +
      defaults and the real cultivar names (read from the model, fail-safe). Lets the
      agent discover valid inputs before `run_scenario`.
- [x] **Compare/batch tool** — DONE: `compare_scenarios(crop, variants)` runs up to 6
      option-variants (e.g. N rates / sowing windows) side-by-side in one call, with a
      "compare relative, yields run high" note.
- [ ] **Validate-vs-observed** (DSSAT `evaluate_simulation` returns RMSE/NSE/d-index/R²):
      a tool/report comparing simulated vs NVT / CSIRO-Pampas observed yields — builds
      trust and serves the technical audience (ties to the calibration work above).
- **Audience read:** the APSIM community is technical (researchers, PhD students,
  agronomists, consultants) and their top pains are **weather/soil data acquisition and
  installation** — we already solve data acquisition (auto SILO fetch + bundled DD soils)
  and now setup (auto-detect + `apsim-mcp-doctor`). Our NL layer additionally opens APSIM
  to **non-modeller growers/agronomists** — the honesty guardrails (fail-closed, scope
  refusals, potential-not-commercial framing) matter most for that newer audience.
- **Setup lesson from DSSAT-MCP:** it makes users manually copy weather/soil/cultivar
  files into the engine dir — brittle. We avoid that entirely (SILO auto-fetch, bundled
  examples, auto-detected bin path), which is our biggest onboarding advantage.
