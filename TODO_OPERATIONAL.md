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

## ⚠️ Do this before trusting the numbers (calibration — highest priority)
The runs currently produce **potential / trial-scale yields that run HIGH vs
commercial paddocks** (sorghum sim P50 ≈ 8.4 vs regional median ≈ 3.7 t/ha), because
the example uses ~160 kg N and APSIM models no pest/disease/weed losses.
- [ ] **Set a realistic default N** per the N-response evidence (wheat/sorghum plateau
      ~80 kg N/ha; response depends on starting soil N) — I can wire it once you/an
      agronomist pick the number (D4).
- [ ] **Frame outputs as potential**, or add an explicit commercial "haircut"
      (potential × ~0.7–0.8) with the assumption surfaced. *(I can do this unsupervised
      once you approve the approach.)*
- [ ] **Validate simulated vs observed** against NVT / CSIRO Pampas
      ([docs/validation_datasets.md](docs/validation_datasets.md)) and record the bias.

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

## Nice-to-have (later)
- [ ] More crops (barley, mungbean, canola) — each needs the same inspect-and-verify
      pass to add its entry to `crops.py`.
- [ ] More locations (beyond the Darling Downs point) — the SILO fetch is already
      lat/lon-parameterised; needs per-location soil.
- [ ] Package + publish to PyPI so install is `pipx run apsim-mcp` / `uvx apsim-mcp`.

## Functionality ideas (from peer-MCP + APSIM-community research)
Studied **DSSAT-MCP** (a sibling crop-model MCP, same FastMCP/stdio stack) and the
**APSIM GitHub Discussions**. Key gaps/opportunities:
- [ ] **Discovery tools** (DSSAT-MCP has `list_cultivars`/`list_soils`/`list_stations`):
      add `list_crops()` and `list_options(crop)` (valid cultivars + which levers apply)
      so the agent can DISCOVER valid inputs before `run_scenario` — APSIM users
      routinely struggle with "what parameters are valid". **High value, low risk.**
- [ ] **Compare/batch tool** (DSSAT `run_batch`): `compare_scenarios(crop, variants)`
      to run several N rates / sowing windows in one call and return them side-by-side —
      matches how growers actually reason (comparing options), and avoids N serial calls.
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
