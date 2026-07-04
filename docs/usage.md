# Using apsim-mcp correctly

How to drive the tool to get good, honest answers — and how to read what comes back.
Runs **any point on Earth** (pass `lat`/`lon`); the **Darling Downs, QLD** is the
default + the one fully-curated region. Crops are **sorghum, wheat, chickpea**.

## 1. Setup (once)
The engine + climate need environment configuration. Keep all engine I/O OFF a
cloud-synced drive (OneDrive/Dropbox corrupt the results DB mid-run).

```
export APSIM_BIN_PATH=/path/to/APSIM2026.7.../bin      # the installed APSIM Next Gen
export APSIM_MCP_WORKDIR=D:/agr/runs                    # a LOCAL (non-synced) dir
export SILO_USERNAME=you@example.com                    # any email; enables real climate
# (SILO needs no password/key beyond the email; the tool uses the free DataDrill tier)
```
Serve the 7 tools over MCP: `pip install -e ".[engine,serve]"` then run the
`apsim-mcp` entry point (or `python -m apsim_mcp.server`) and connect it in Claude
Desktop/Code. Without `SILO_USERNAME` a Darling Downs run falls back to **NASA POWER**
climate for the point (not SILO) — the tails and year count shift slightly, and a note
says which source was used. First SILO run per point fetches + caches the `.met` (~10 s).

## 2. The 7 tools — when to use each
| Ask about… | Tool | Notes |
|---|---|---|
| "Can APSIM answer this?" / anything off-topic | `check_answerability` | Returns in/out/mixed and points out-of-scope asks to a specialist. |
| "What can this do?" | `list_capabilities` | The envelope + the insight-not-prescription posture. |
| "What can I change for this crop?" | `list_options` | Valid `options` levers + defaults + cultivar names — discover before running. |
| "What would a run assume?" | `explain_assumptions` | Soil, climate, cultivar, sowing, N — without running. |
| yield / N / sowing / rotation / irrigation | `run_scenario` | The main tool → P10/P50/P90 + assumptions + notes. |
| compare a few options (N rates, sowing dates) | `compare_scenarios` | Runs up to 6 variants side-by-side in one call. |
| frost risk | `assess_frost_risk` | CLIMATE statistic only — NOT an APSIM sim. |

## 3. Good prompts (and what to expect)
- **Baseline yield:** *"What sorghum yield can I expect near Dalby?"* →
  `run_scenario("sorghum")`. Expect a P10/P50/P90 in t/ha across ~42 climate years,
  the soil (a real DD Vertosol) and cultivar read back, and honest notes.
- **N response (the killer feature):** run twice with
  `options={"fertiliser_kg_n_ha": 0}` then `{"fertiliser_kg_n_ha": 160}` and compare
  P50. You'll see the Mitscherlich response (sorghum ≈ 0.6 → 8.4 t/ha).
- **Sowing-window comparison:** `options={"sowing_window": "1-sep to 30-sep"}` vs the
  default. Watch `n_years` — an early sorghum window establishes in far fewer years
  (real sowing risk), not just a yield change.
- **Cultivar / population:** `options={"cultivar": "...", "population": 8}`.
- **Frost:** `assess_frost_risk("wheat")` → % of years with a flowering-window frost.
- **Out of scope (test the guardrail):** *"Should I spray for helicoverpa?"* → a clear
  refusal with a pointer to an agronomist/entomologist. It will NOT invent a number.

## 4. How to read the output
- **`distribution`**: P10 (poor year) / P50 (median) / P90 (good year), `unit`,
  `n_years`. Never a single number.
- **`assumptions`**: what actually ran (read back from the model), incl. the soil
  profile + PAWC, climate source/years, cultivar, sowing, fertiliser.
- **`notes`**: localization status, overrides applied/skipped, and CAUTIONs (e.g.
  chickpea's factorial, or a sowing window that established in few years).
- **`ok: false`**: the model could not run; the reason is given and NO yield is faked.

## 5. Reading it honestly (important for a fair manual comparison)
- **Two yield figures are reported.** `distribution` is APSIM's well-managed,
  water-limited **potential**; `commercial_estimate` is a rough paddock-scale figure
  (potential × 0.7, the published yield gap). For a grower, the **commercial estimate
  is the closer one**; the potential is the ceiling. The default run applies a
  realistic agronomic N rate (not the example's 160 kg) — override with
  `options.fertiliser_kg_n_ha` or tune `options.commercial_factor`. Benchmarks +
  sources: [darling_downs_benchmarks.md](darling_downs_benchmarks.md).
- **Soil is a real DD Vertosol from the example, not your exact paddock** (APSoil
  nearest-profile is a pending upgrade).
- **Running elsewhere on Earth:** pass `lat`/`lon` to `run_scenario` /
  `compare_scenarios` (e.g. *"run wheat at lat 42.06, lon -93.88"*). Climate comes from
  NASA POWER and soil from SoilGrids for that point. The `sowing_window` is
  **auto-adjusted for the hemisphere** (the DD dates shift six months for a northern
  point, so the crop sows in the right season by default — e.g. wheat in Morocco sows
  Nov–Jan, not May); the result says which season it chose, and you can still override
  it for the exact local sowing time. Cultivar, N and the calibration remain
  Darling-Downs-derived and are flagged not-localized. `assess_frost_risk` is
  Darling-Downs-only.
- **Chickpea** currently runs a 3-sowing-time factorial (flagged) — treat its
  distribution as mixing sowing times, not a clean single-sowing decile set.
- **Frost / pests / disease / markets** are NOT APSIM — frost gives a climate-risk
  advisory only; the rest are refused with a pointer.
- It is **research insight, not farming advice**; an agronomist must interpret it.
