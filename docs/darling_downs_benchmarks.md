# Darling Downs agronomic benchmarks (cited) — eval gold-answer basis

Real, published Darling Downs / southern-Queensland figures used as **authoritative
gold answers** in the eval suite (DECISIONS Q2). Every number is traceable to a cited
source. **TRIAL** = GRDC NVT small-plot or APSIM point-potential (runs high);
**REGIONAL** = ABS/ABARES/QAAFI-simulated commercial paddock (runs lower). Trial plots
out-yield commercial paddocks by ~20–50%.

> Sourcing honesty: GRDC/NVT pages block automated fetch, so several numbers were
> transcribed from downloaded source PDFs (2020 Qld Winter Crop Sowing Guide, GrowNotes,
> QAAFI outlooks). Weak/uncertain items are flagged. This is a research reference, not a
> substitute for a local agronomist ratifying values per paddock/cultivar.

## 1. Dryland grain yield (t/ha)

| Crop | Decile-1 (poor) | Median (typical) | Decile-9 (good) | Basis | Source |
|---|---|---|---|---|---|
| Sorghum | ~1.6 (trial) | **3.66 (SEQ regional)** / ~4–5 (trial) | 9.75 (trial) / 8–10 (2024-25 paddock) | REGIONAL median, TRIAL extremes | QAAFI *National Sorghum Outlook* (SEQ Lt median 3.66); GRDC NVT Sorghum Harvest Report (1.57→9.75) |
| Wheat | ~2.0 (trial) | ~3.5–4.0 (trial) / ~2.1 (Qld regional) | ~5.4–5.6 (trial) | TRIAL series; regional avg lower | GRDC *2020 Qld Winter Crop Sowing Guide* NVT SEQ (2014-18: 1.99–5.56); ABARES; Hochman & Horan 2018 |
| Chickpea | **1.16 (Dalby sim)** / 1.57 (trial) | **2.20 (Dalby sim)** / 1.33 (commercial) | **~3.4 (Dalby sim)** / 3.22 (trial) | APSIM Dalby potential; trial cross-check | GRDC GrowNotes Chickpea (Northern), Table 5/6, M. Robertson CSIRO; GRDC NVT SEQ |

Sources: QAAFI National Sorghum Outlook (qaafi.uq.edu.au); GRDC NVT Sorghum Harvest
Report (nvt.grdc.com.au/harvest-reports/sorghum); GRDC 2020 Qld Winter Crop Sowing Guide
(era.dpi.qld.gov.au/id/eprint/7140); GRDC GrowNotes Chickpea Northern §4; Hochman & Horan
(2018) *Field Crops Research* 228:20–30. **Do NOT use** the erroneous chickpea "4–5.75
t/ha" NVT numbers a search summary produced — verified chickpea NVT is ~1.5–3.2 t/ha.

## 2. Phenology (typical sowing)

- **Wheat** — sow mid-Apr to mid-Jun (bulk May–Jun); optimal flowering period (OFP) in
  hot northern environments **late-Aug to mid-Sep** (Moree ≈ late Aug; the Downs a touch
  later). Sow→maturity ~135–165 d main-season (inferred). Source: GRDC "Developing a
  nationally validated flowering model" (2020); GRDC "Time of sowing — Northern region"
  (James Hunt, CSIRO).
- **Sorghum** — thermal-time driven (APSIM base 11 °C; flowering→maturity 695 °Cd).
  Sow mid-late Aug–Oct (main) keyed to 13 °C soil temp (Dalby opens ~late Aug); flowering
  ~Nov–Dec; **avoid flowering in the late-Dec–late-Jan heat**; 4–5 month crop. Source: GRDC
  "Optimising sorghum production in variable climates" (Dalby section); Sorghum GrowNotes
  Northern; APSIM Sorghum docs.
- **Chickpea** — Dalby, cv. Amethyst (J. Whish, CSIRO): **50% flowering 78–83 days**,
  **maturity 129–161 days** after sowing (May–Jul sowings). Pod-set needs mean temp ≥15 °C
  (effective pod-set waits until late Aug–Sep). Source: GRDC GrowNotes Chickpea Northern §4,
  Tables 2–3.

## 3. Nitrogen response (Vertosols)

- **Wheat** — yield response plateaus ~**80 kg N/ha** per crop (long-fallow Darling Downs
  black Vertosol, Colonsay/Formartin); ~**45 kg N/ha per t grain** at 13% protein; N lifts
  protein after yield plateaus. Source: Lester, Birch & Dowling (2010) *Crop & Pasture Sci.*
  61:24–31; Strong et al. (1996b) *AJEA* 36:665; Gentry et al. GRDC Update 2024.
- **Sorghum** — first **40 kg N/ha ≈ +1.4 t/ha** in depleted soil; response to ~**80 kg N/ha**
  (short fallow); economic "N-bank" optimum ~**170 kg N/ha** total; **no yield response when
  starting soil N is already high** (Allora 2020-21: 0 vs 400 kg N ≈ 11.4 t/ha). Removal
  ~15–19 kg N/t. Source: Lester et al. (2010); Serafin et al. GRDC Update 2024; Philp GRDC
  Update 2023. **The controlling variable is starting soil N / fallow length, not the rate.**

## 4. Soil water (cracking-clay Vertosols)

- **PAWC** (Hochman, Dalgliesh & Bell 2001, *AJAR* 52(10):955): wheat **233 mm**, sorghum
  **225 mm**, chickpea **197 mm**; Black Vertosol mean **~224 mm**, Grey **~182 mm** (to 1.8 m).
  Darling Downs field range: black >250 mm, grey 200–250 mm. Crop-dependent (different CLL).
- **Long fallow** — fallow efficiency **20–25%** of fallow rain stored as PAW (up to ~30%
  no-till); stubble retention ≈ **+30 mm** stored water. Source: GRDC WUE fact sheet (north);
  FAO/Gardner et al. (1986). No single published "typical mm gained" for the Downs.

## 5. Trial vs commercial paddock gap
NVT/trial and APSIM-potential yields run **~20–50% above commercial paddock** yields
(management, plot scale, no pest/disease/weed losses). National wheat yield gap ~50%
(actual ~1.7 vs water-limited potential ~3.5 t/ha; Hochman & Horan 2018).

## 6. ⚠️ Simulated-vs-benchmark cross-check (a real calibration finding)
The tool's current runs use the example's **well-fertilised (160 kg N) management** and
have **no yield-limiting biotic stress** (APSIM models none), so they produce **potential /
trial-scale yields that run HIGH vs commercial benchmarks**:

| Crop | Sim P10 / P50 / P90 (t/ha) | Benchmark median | Read |
|---|---|---|---|
| Sorghum | 6.9 / 8.4 / 9.6 | 3.66 (regional) / ~9.75 trial high | Sim P50 ≈ a *good trial* year; ~2× the regional median. P10 (6.9) is far above real drought (~1.6). |
| Wheat | 3.4 / 4.3 / 5.7 | ~3.5–4.0 trial / ~2.1 regional | Sim ≈ NVT trial scale; above commercial. |
| Chickpea | 1.8 / 3.5 / 5.5* | 2.20 (Dalby sim) / ~3.4 decile-9 | Sim P50/P90 well above Dalby potential (*and it's the 3× TOS factorial). |

**Implication:** treat current outputs as **water-limited / well-managed POTENTIAL**, not a
commercial-paddock forecast. **Calibration to close this gap (a TODO):** (a) set a realistic
default N per the N-response evidence instead of 160 kg; (b) surface a "commercial haircut"
(potential × ~0.7–0.8) or clearly label outputs as potential; (c) an agronomist ratifies the
per-crop bands. Until then the tool honestly frames yields as model estimates, but the P10
in particular over-states poor-season reality.
