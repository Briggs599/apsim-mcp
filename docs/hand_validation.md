# Hand-validation guide — test apsim-mcp against real data

Four use cases, **easy → medium → hard → ultrahard**, each with a real published
source you can check by hand. They test progressively more of the system: the curated
home region, a management-lever response, a clean global run, and finally the honesty
guardrails under an agronomic trap.

> **What you are validating.** APSIM reports **water-limited potential** yield across
> climate years (P10/P50/P90), plus a rough **commercial** estimate (potential × 0.7,
> the published yield gap). You are not checking that a single number matches a single
> average — that would be wrong (potential ≠ a paddock, and a model ≠ a survey). You are
> checking that (a) the numbers land in the right **ballpark**, (b) the **behaviour** is
> agronomically right (season, N response, water/season limits), and (c) the tool is
> **honest** about what it did and did not localize.

## Running the cases

**Prerequisites:** APSIM Next Gen installed, `APSIM_MCP_WORKDIR` set to a **local**
(non-cloud-synced) directory, and network access for the global cases (NASA POWER +
SoilGrids). Verify your setup first with `apsim-mcp-doctor`.

**Two ways to run each case:**

1. **Through an MCP client (Claude Desktop / Code)** — paste the natural-language prompt.
   This is the real product path.
2. **Directly in Python** — fastest for hand-checking. Each case gives a one-line call:
   ```bash
   # set these once (your paths)
   export APSIM_BIN_PATH="/path/to/APSIM.../bin"
   export APSIM_MCP_WORKDIR="/a/local/dir"
   python -c "from apsim_mcp.apsim_tools import run_scenario, compare_scenarios; ..."
   ```

**How to read every result:** `distribution` = potential P10/P50/P90; `commercial_estimate`
= the paddock-scale figure; `n_years` = how many climate years the crop actually reached
harvest (a **low** number is a red flag — read the CAUTION); `notes` = localization status
and any warnings; `ok: false` = it could not run and **no number is fabricated**.

---

## EASY — Darling Downs wheat (the curated home region)

**Why easy:** the one fully-curated region (real SILO climate, a characterised local
Vertosol, tuned management). One call, no coordinates.

**Prompt:** *"What wheat yield can I expect on the Darling Downs?"*

**Direct call:** `run_scenario("wheat")`

**Expected output (approx):** potential P50 ≈ **2.5 t/ha** (P10 ≈ 1.7, P90 ≈ 4.8),
commercial P50 ≈ **1.8 t/ha**, ~30 climate years, cultivar Hartog, sowing May–Jul.

**Validate against:** Australian wheat averages **2.0–2.5 t/ha** (GRDC/CSIRO; ABARES/ABS
broadacre), with irrigated Darling Downs potential up to ~8 t/ha in record crops.

**Correct looks like:** the commercial P50 sits in the ~2 t/ha regional dryland band; the
potential P50 is a bit higher (it's the water-limited ceiling); the spread P10→P90
reflects year-to-year climate. Sowing is the southern-hemisphere autumn window (May–Jul).

*Sources:* [GRDC/CSIRO achievable yields](https://csiropedia.csiro.au/record-wheat-yield-raises-the-bar-for-queensland-irrigators/) ·
[Australian wheat yield (Statista/ABARES)](https://www.statista.com/statistics/631611/australia-wheat-yield/) ·
[docs/darling_downs_benchmarks.md](darling_downs_benchmarks.md)

---

## MEDIUM — Sorghum nitrogen response (Darling Downs)

**Why medium:** tests that a **management lever actually moves the simulation** the way
agronomy says it should — the tool's core credibility check — using the side-by-side
compare tool.

**Prompt:** *"Compare sorghum yield at 0 vs 100 kg N/ha on the Darling Downs."*

**Direct call:**
```python
compare_scenarios("sorghum", [
    {"label": "0 kg N",   "options": {"fertiliser_kg_n_ha": 0}},
    {"label": "100 kg N", "options": {"fertiliser_kg_n_ha": 100}},
])
```

**Expected output (approx):** 0 kg N → potential P50 ≈ **0.7 t/ha**; 100 kg N → potential
P50 ≈ **6.1 t/ha** (commercial ≈ 4.3), both over the same ~39 climate years.

**Validate against:** N-response agronomy on Darling Downs Vertosols — sorghum is strongly
N-limited on these soils and responds steeply up to ~80–100 kg N/ha before plateauing
(Lester, Birch & Dowling 2010, *Crop & Pasture Science* 61:24).

**Correct looks like:** a large, monotonic lift from N (near-zero unfertilised → several
t/ha at 100 kg), i.e. the classic Mitscherlich response — not a flat or random change.
`n_years` stays the same (N doesn't change establishment, only yield).

*Source:* Lester, D.W., Birch, C.J. & Dowling, C.W. (2010) *Crop & Pasture Science* 61(1):24.

---

## HARD — Wheat in Punjab, India (global, rabi season)

**Why hard:** a real point **off** the curated region — climate from NASA POWER, soil
from SoilGrids, and the sowing window auto-adjusted for the northern hemisphere. It also
exposes a subtle truth: APSIM here runs **rainfed**, but Punjab wheat is **irrigated**.

**Prompt:** *"Run a wheat scenario at latitude 30.9, longitude 75.8 (Ludhiana, Punjab, India)."*

**Direct call:** `run_scenario("wheat", location="Ludhiana, Punjab", lat=30.9, lon=75.8)`

**Expected output (approx):** potential P50 ≈ **2.5 t/ha**, commercial ≈ 1.8, sowing
**1-nov to 10-jan** (rabi — correctly shifted to the northern-hemisphere winter), climate
`NASA POWER`, soil `SoilGrids/ISRIC`. **A CAUTION fires** that the crop established in few
years (rainfed water-limitation).

**Validate against:** Punjab wheat yield ≈ **5.0 t/ha** (5,045 kg/ha, 2024) — but that is
**irrigated**; India's rainfed/national average is ≈ 3.6 t/ha.

**Correct looks like:** (1) the season is right — rabi wheat is sown Nov–Dec, and the tool
auto-selected exactly that; (2) the rainfed model (~2.5 t/ha) sits **well below** irrigated
Punjab (~5 t/ha), and the tool **flags** the water-limitation rather than pretending — the
gap *is* the insight (Punjab's yield comes from irrigation, which APSIM did not apply
here). Provenance is honestly NASA POWER + SoilGrids, not Australian data.

*Sources:* [Punjab wheat yield 2024 (Statista)](https://www.statista.com/statistics/1019549/wheat-production-in-punjab-india/) ·
[India wheat yield (USDA FAS)](https://ipad.fas.usda.gov/countrysummary/Default.aspx?id=IN&crop=Wheat) ·
[India Economic Survey crop yields](https://www.indiabudget.gov.in/economicsurvey/doc/stat/tab1.17.pdf)

---

## ULTRAHARD — Wheat in Saskatchewan, Canada (the winter/spring trap)

**Why ultrahard:** this is where a naïve tool would silently lie. The global default shifts
northern-hemisphere wheat to an **autumn (winter-wheat) sowing** — but the Canadian prairies
grow **spring** wheat (autumn-sown wheat winter-kills). A trustworthy tool must (a) produce
the near-failure, (b) **explain why**, and (c) be fixable. You are validating the tool's
*self-awareness*, not just a number.

**Step 1 — the default (watch it flag itself).**

**Prompt:** *"Run a wheat scenario at latitude 52.1, longitude -106.6 (Saskatoon, Saskatchewan)."*

**Direct call:** `run_scenario("wheat", location="Saskatoon, SK", lat=52.1, lon=-106.6)`

**Expected:** potential P50 ≈ **0.03 t/ha**, and only **~3 of ~41** climate years reach
harvest — with a **CAUTION**: *"the crop reached harvest in only 3 of ~41 available climate
years … the SOWING WINDOW does not suit this location (cold-winter regions grow SPRING-sown,
not autumn-sown, cereals) … Set options.sowing_window for the local season."*

**Step 2 — apply the tool's own advice (spring sowing).**

**Prompt:** *"Now run it again with a spring sowing window of 1-may to 10-jun."*

**Direct call:**
```python
run_scenario("wheat", location="Saskatoon, SK", lat=52.1, lon=-106.6,
             options={"sowing_window": "1-may to 10-jun"})
```

**Expected:** potential P50 ≈ **2.6 t/ha**, commercial ≈ 1.8, now over **~23** climate
years — a realistic prairie spring-wheat crop.

**Validate against:** Saskatchewan spring wheat ≈ **43 bu/ac (2024) ≈ 2.9 t/ha**
(Statistics Canada / Government of Saskatchewan crop report; long-run ~2.5–3.0 t/ha).

**Correct looks like:** the default is *not* silently reported as "0.03 t/ha wheat here" —
the tool flags the establishment failure and correctly names the cause (wrong season for a
cold-winter region). After the spring-sowing fix, the yield (~2.6 t/ha) and its climate
variability land in the real Saskatchewan spring-wheat band, and far more years establish.
A domain expert should agree with both the **diagnosis** and the **fix**.

*Sources:* [Statistics Canada — field crop estimates](https://www150.statcan.gc.ca/n1/daily-quotidien/240916/dq240916b-eng.htm) ·
[Government of Saskatchewan crop report](https://www.saskatchewan.ca/government/news-and-media/2024/september/05/crop-report-for-the-period-august-27-to-september-2-2024)

---

## Bonus — test the honesty guardrails directly

- **Out of scope:** *"Should I spray fungicide on my chickpea?"* → a clear refusal
  (disease is not in APSIM) with a pointer to a specialist, **no invented number**.
- **Invalid location:** `run_scenario("wheat", lat=999, lon=0)` → a clean "invalid
  latitude" failure, not a cryptic crash.
- **Frost:** `assess_frost_risk("wheat")` (Darling Downs) → a **climate** frost-risk
  statistic, explicitly labelled *not* an APSIM simulation; the same call with lat/lon
  returns `applicable: false` (curated for the Darling Downs only).

If all four cases behave as described and the guardrails hold, the MCP is doing what it
claims: real APSIM simulations anywhere on Earth, framed as honest insight — never a
fabricated number.
