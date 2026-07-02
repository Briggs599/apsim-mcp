# Observed-yield datasets for validating APSIM simulations — Darling Downs / northern grains region

**Purpose:** Candidate open / publicly accessible datasets of **observed (measured) crop yields** for **sorghum, wheat, chickpea** that we can compare against APSIM point-simulation output (P10 / P50 / P90 or mean yields) for the **Darling Downs, Queensland** (falling back to the broader northern grains region / Queensland / national where needed).

**Compiled:** 2026-07-02. All URLs and access facts below were checked via web search/fetch on that date. Where a site blocked automated fetching (HTTP 403), that is stated explicitly and the facts come from search-result snippets and the source's own public pages — those entries are marked **(fetch-blocked; verify in browser)**.

**Scope note / big caveat up front:** There is *no single open dataset of paddock-level measured yields for the Darling Downs*. The realistic validation strategy is a **two-tier** one:
- **Trial/experimental plot yields** (NVT, DAF Queensland Grains Research, farming-systems experiments, published papers, APSIM's own validation sets) — these are true measured yields at known sites with known management, ideal for point validation, but plot-scale and management-specific.
- **Regional statistical yields** (ABS, ABARES) — broad spatial averages (SA2/SA4/region). Useful as a sanity check on the *distribution* of simulated yields across years, but they average over many soils/paddocks/management and so will not match a single point simulation exactly.

---

## 1. GRDC National Variety Trials (NVT)

- **Host:** Grains Research and Development Corporation (GRDC).
- **URLs:** Portal https://nvt.grdc.com.au/ · Results https://nvt.grdc.com.au/trials/results · Long-Term Yield (MET) Reporter app https://app.nvt.grdc.com.au/ · Harvest Reports https://grdc.com.au/resources-and-publications/all-publications/nvt-harvest-reports
- **Contains:** Independently measured **cultivar grain-yield trial data** from replicated field trials. 10 crop species including **wheat, sorghum, chickpea**. Two analysis levels are published: Single-Site Analysis (SSA) and Multi-Environment Trial (MET) analysis. Trial-plot scale (small replicated plots at managed trial sites).
- **Spatial coverage:** National — ~300 sites Australia-wide; Queensland sites include the Darling Downs region and e.g. Roma. Individual trial sites are geolocated, so you can pick sites near the Darling Downs.
- **Temporal coverage:** Harvest Reports carry the **past 5 years** per trial; the Long-Term Yield Reporter aggregates **many years** of MET results.
- **Access:** **Free and publicly viewable.** Results and Harvest Reports are free; some interactive features prompt you to set up a (free) MyGRDC account. Data is delivered through interactive web tools and PDF Harvest Reports — there is **no advertised bulk CSV / open API export** for end users (the API is internal, live-feeding GRDC's own apps). So expect to **scrape/transcribe** yields from the web tool or PDFs rather than download a tidy file. **(main nvt.grdc.com.au fetch-blocked (403) to our tool; existence and "free" status confirmed via GRDC/GroundCover pages — verify export options in a browser.)**
- **Format:** Interactive web app (Long-Term Yield Reporter, interactive map), **PDF** Harvest Reports.
- **Licence:** GRDC content is **© GRDC**; NVT data is provided for grower decision-making. No open (CC) licence is stated for the trial data — **treat as viewable-but-not-freely-redistributable** unless GRDC confirms otherwise. Do not assume you can re-host the raw data.
- **Suitability (★★★★★):** The single best source of *measured* yields we can align to APSIM points near the Darling Downs — same crops, known sites, multi-year so it exposes seasonal spread. Caveats: plot-scale (not commercial paddocks); management (sowing date, N, irrigation status) must be read from trial metadata to configure matching APSIM runs; redistribution of the raw data is likely restricted.

## 2. ABS — Australian Agriculture: Broadacre Crops (regional, SA2)

- **Host:** Australian Bureau of Statistics (ABS).
- **URLs:** Latest release https://www.abs.gov.au/statistics/industry/agriculture/australian-agriculture-broadacre-crops/latest-release · Methodology https://www.abs.gov.au/methodologies/australian-agriculture-broadacre-crops-methodology/2024-25 · Data via **ABS Data Explorer** (linked from the release) and the **ABS Data API** (SDMX).
- **Contains:** Crop **area, production (tonnes), local value, and business counts** for key summer/winter broadacre crops and sugarcane — includes **wheat, sorghum, chickpeas**. **Important: YIELD (t/ha) is *not* published directly** — you would derive yield = production ÷ area yourself. Built from Levy Payer Register data + satellite-derived crop mapping.
- **Spatial coverage:** National, state/territory, and down to **SA2** (Statistical Area Level 2) — fine enough to isolate Darling Downs SA2s. (Custom SA4 available on request in some vintages.)
- **Temporal coverage:** Current modern regional series **2022-23, 2023-24, 2024-25**; ABS agricultural production has a long history (state-level back many decades) but the SA2 satellite-based series is recent.
- **Access:** **Fully open, no login.** Downloads (XLSX; CSV via Data Explorer) plus **programmatic SDMX API** returning SDMX-ML (XML), **SDMX-JSON**, and **SDMX-CSV**.
- **Format:** XLSX, CSV, SDMX (XML/JSON/CSV) via API.
- **Licence:** **Creative Commons Attribution 4.0 International (CC BY 4.0)** — ABS applies CC BY 4.0 by default to website material and most data. Freely redistributable with attribution.
- **Suitability (★★★★☆):** Best *open, machine-readable, redistributable* regional benchmark. We can derive an SA2-level observed yield (production/area) per crop-year and compare against the *spatial distribution* of our point P10/P50/P90. Caveats: (1) it's a **regional average**, so it hides paddock/soil variability a point sim represents; (2) production is **"levied (sold)" only** — sorghum and oats have significant on-farm use, so production (and any derived yield) can be **biased low**, while the satellite *area* captures all plantings; reconcile carefully before treating derived yield as ground truth.

## 3. Queensland DAF — "Queensland Grains Research" (Regional Agronomy) + Open Data

- **Host:** Queensland Department of Agriculture and Fisheries (DAF) / Department of Primary Industries (DPI). Published via the Queensland Government Publications portal and the Queensland Open Data Portal.
- **URLs:** Dataset landing https://www.publications.qld.gov.au/dataset/queensland-grains-research · DAF open data https://www.data.qld.gov.au/dataset?organization=agriculture-and-fisheries · Grain production & market data (Central QLD) https://www.publications.qld.gov.au/dataset/grain-production-and-market-data-central-queensland · DAF eResearch Archive (ERA) https://era.dpi.qld.gov.au/
- **Contains:** Annual **"Queensland Grains Research"** compendia (2015, 2016, 2017-18, 2018-19, 2019-20, 2020-21) reporting DAF regional-agronomy **variety and agronomy trials** across Queensland including the Darling Downs (Toowoomba/Warwick–Hermitage) — measured yields for wheat, sorghum, chickpea and others. "Grain production and market data – Central Queensland" provides production volumes (XLS).
- **Spatial coverage:** Queensland, with explicit Darling Downs / southern QLD trial sites (Hermitage Research Facility, Warwick; Regional Agronomy Network out of Toowoomba).
- **Temporal coverage:** ~2015–2021 for the Grains Research series (annual reports).
- **Access:** **Fully open, no login.** The Grains Research reports are **PDF** (yields are in tables inside the PDF — expect transcription/parsing); the Central QLD production data is **XLS**.
- **Format:** PDF (trial reports); XLS (production/market data); some DAF datasets on data.qld.gov.au are CSV.
- **Licence:** Queensland Government open data is standard **CC BY 4.0** (confirm the licence field on each specific dataset record). Redistributable with attribution.
- **Suitability (★★★★☆):** Real measured trial yields at named Darling Downs sites with documented management — excellent for point validation once transcribed. Caveat: primarily **PDF**, so it needs manual/programmatic extraction; coverage is by trial, not continuous.

## 4. CSIRO Data Access Portal — "Northern Farming Systems Data" (collection csiro:52128)

- **Host:** CSIRO (Data Access Portal).
- **URLs:** Collection **https://data.csiro.au/collection/csiro:52128** · APSIM category browse https://data.csiro.au/categories/kw/APSIM · project background https://research.csiro.au/nfsr/
- **Contains:** The GRDC/CSIRO/DAF **Northern Farming Systems** experimental data across 8 farming-systems experiments — **measured grain YIELD, yield components and grain quality**, plus crop establishment, **soil water and soil mineral N measured to 2 m** (pre-sowing and post-harvest each year), sowing/agrochemical records, biotic stress, economics and daily weather. Crop **sequences** for the northern region span wheat, chickpea, sorghum and other rotation crops. The collection *also* bundles APSIM modelling output (66-yr 1959–2023 long-term runs + per-plot 2018–2023) — for validation we want the **experimental** sheets, not the model output.
- **Spatial coverage:** Northern grains region — QLD sites at **Pampas / eastern Darling Downs (the CSIRO factorial core site near Toowoomba)**, **Billa Billa / western Darling Downs**, **Emerald**, **Mungindi**; plus NSW sites Spring Ridge, Trangie, Narrabri. **Directly on-target for the Darling Downs.**
- **Temporal coverage:** **2014 – present** (experimental data); APSIM modelling 1959–2023 / 2018–2023.
- **Access:** CSIRO DAP default is **open download with a DOI (10.25919/ prefix)**, but the specific per-record status for csiro:52128 — DOI string, licence, file formats, open-vs-request — **could not be confirmed remotely** (portal is 403 to automated fetch, and at least one sibling collection gates its files). **Action: open the record in a browser and confirm before relying on it.** **(data.csiro.au fetch-blocked (403); collection identity, contents, sites and dates confirmed via search snippets; licence/format/open-status UNCONFIRMED.)**
- **Format:** Expected CSV / XLSX + APSIM files + weather (confirm on record).
- **Licence:** CSIRO DAP commonly **CC BY 4.0**, but **not guaranteed** per collection (some carry a restrictive CSIRO Data Licence) — confirm on the record.
- **Suitability (★★★★★ if the experimental yields are open):** This is the closest thing to a purpose-built Darling Downs APSIM-validation dataset — measured grain yields with full management, soil water/N and weather at Pampas and other northern-QLD sites, designed for modelling. Openness of the raw files is the one thing still to verify.

  *Other CSIRO DAP collections seen (lower relevance):* **csiro:64345** "Improving farming system efficiency in Southern NSW" (same rich structure incl. measured yield, but **Southern NSW**, not QLD); **csiro:72614** "Drought and thermal stress simulations for wheat 1970–2024" (DOI 10.25919/ck7t-yj44 — APSIM **model output**, not measured yield); a BNI APSIM collection (model output only); **csiro:66393** "Tabbita 2024 Long Coleoptile Wheat Sowing Depth Trial" (DOI 10.25919/n2na-xp53 — **NSW, wheat establishment/penetrometer**, grain yield not confirmed, and **files are request-gated, not open download**).

## 5. Peer-reviewed APSIM validation studies (northern region / Darling Downs)

Measured-vs-simulated yield data sometimes ships as supplements or in repositories; often it must be requested from authors. Verified, relevant items:

- **Bell, Whish, Lester, Lawrence, Gentry & Horan (2023) — "Through the looking glass: Relative performance of future farming systems on the Darling Downs."** GRDC Update Paper. URL: https://grdc.com.au/resources-and-publications/grdc-update-papers/tab-content/grdc-update-papers/2023/07/through-the-looking-glass-relative-performance-of-future-farming-systems-on-the-darling-downs — APSIM simulations of Darling Downs farming systems benchmarked against the **2015–2020 Pampas experiment**. Sorghum/wheat/chickpea in-system. Open web page (GRDC © content). **(GRDC fetch-blocked (403); confirmed via search.)** Underlying measured yields tie back to the Northern Farming Systems experiment (see #4).
- **APSIM chickpea validation classics — Carberry (1996) and Robertson et al. (2002)** (Aust. J. Agric. Res.): APSIM-Chickpea tested across the northern Australian wheatbelt (cultivar × sowing date × irrigation × soil × row spacing). Foundational validation; data mostly in-paper.
- **Nitrogen/15N recovery in dryland sorghum & wheat, eastern Darling Downs & South Burnett** — Springer, *Nutrient Cycling in Agroecosystems* (2025), DOI **10.1007/s10705-025-10403-x**. Nine N-rate sorghum trials over three years; useful for N-limited yield behaviour (paywalled journal; check for data availability statement).
- **APSIM NextGen continental wheat validation vs GRDC NVT (2005–2022)** — *Field Crops Research*, https://www.sciencedirect.com/science/article/pii/S1161030124001333 (mirror: https://www.apsim.info/how-well-does-apsim-nextgen-simulate-wheat-yields-across-australia-using-gridded-input-data-validating-continental-scale-crop-model-simulations/). Benchmarks APSIM wheat against NVT nationally (R²≈0.5, bias≈6.9%) — a strong methodological template for our own NVT comparison.
- **Row-configuration sorghum yield reliability, north-eastern Australia** — CSIRO *ar04128* (https://www.publish.csiro.au/cp/ar04128) and DAF ERA copy https://era.dpi.qld.gov.au/id/eprint/8451/ — sorghum modelling/observations relevant to the region.
- **Licence:** Papers are journal-copyright; **check each paper's Data Availability Statement** for a repository/supplement. Do not assume redistribution rights.
- **Suitability (★★★☆☆):** High scientific value and directly regional, but measured yields are frequently embedded in papers or must be requested — variable effort, variable openness.

## 6. Long-Term Farming Systems experiments (GRDC / DAF Northern Farming Systems)

- **Host:** GRDC + CSIRO + Queensland DAF/DPI (data curated on CSIRO DAP — see #4; results written up in GRDC Update Papers).
- **URLs (results write-ups, open):** Pampas/core + regional analyses e.g. https://grdc.com.au/resources-and-publications/grdc-update-papers/tab-content/grdc-update-papers/2024/08/farming-system-performance-over-the-short-and-long-term-impacts-on-profitability-and-sustainability-indicators-on-the-eastern-darling-downs-qld and https://grdc.com.au/resources-and-publications/grdc-update-papers/tab-content/grdc-update-papers/2018/07/can-systems-performance-be-improved-by-modifying-farming-systems (Billa Billa).
- **Contains:** Long-term (2015–2024) **measured grain yields**, soil water, soil mineral N across 34–38 farming systems at the **Pampas core site (near Toowoomba, Darling Downs)** plus regional sites (Billa Billa near Goondiwindi, Emerald, etc.). Paddock/experimental-plot scale with detailed management.
- **Spatial coverage:** Northern grains region; **Pampas is on the Darling Downs.**
- **Temporal coverage:** 2015–2024 (decade of data).
- **Access:** Results/analysis are **open** as GRDC Update Papers (PDF/web, GRDC ©). The **raw measured dataset** is the CSIRO DAP collection in #4 (openness pending confirmation). **(GRDC pages fetch-blocked (403); confirmed via search.)**
- **Format:** GRDC Update Papers (PDF/web); raw data CSV via CSIRO DAP.
- **Licence:** Update papers © GRDC; raw CSIRO DAP data per-collection (likely CC BY 4.0 — confirm).
- **Suitability (★★★★★ for Pampas raw data; ★★★☆☆ if only the PDFs):** The Pampas experiment is arguably the closest thing to a purpose-built Darling Downs APSIM-validation dataset. Value hinges on obtaining the raw measured yields (via #4) rather than just summary tables in papers.

## 7. Climate & soil INPUTS (not yield — needed to *drive* the validation runs)

These are not observed-yield data, but they are the standard open inputs so that simulated points are physically comparable to the observed sites.

### 7a. SILO — climate inputs
- **Host:** Queensland Government (LongPaddock). URL: https://www.longpaddock.qld.gov.au/silo/ · API docs https://www.longpaddock.qld.gov.au/silo/api-documentation/ · also on AWS Open Data https://registry.opendata.aws/silo/
- **Contains:** Daily Australian climate (1889–yesterday): rainfall, min/max temp, radiation, VP, evaporation, etc. Point (station **PatchedPointDataset**) and gridded (**DataDrillDataset**, ~5 km) time series.
- **Access:** **Fully open, free.** REST API — encode the request in a URL; auth is `username=<your email>` and `password=apirequest` (no real registration). **Outputs an APSIM `.met` file directly** (also CSV/JSON). Example: `https://www.longpaddock.qld.gov.au/cgi-bin/silo/PatchedPointDataset.php?start=20110101&finish=20110110&station=31010&format=apsim&username=you@example.com&password=apirequest`
- **Licence:** **CC BY 4.0.** Redistributable with attribution.
- **Suitability:** This is the correct, programmatic weather input for every APSIM run and to build weather for each observed trial site. Essential companion to all yield sources above.

### 7b. APSoil / ASRIS — soil inputs
- **Host:** APSIM Initiative / CSIRO. URLs: https://www.apsim.info/apsim-model/apsoil/ · ASRIS Soil Data Web API https://asris.csiro.au/ASRISApi/swagger/ui/index · ASRIS collection https://data.csiro.au/collection/csiro:62790
- **Contains:** **900+ characterised soil profiles** across Australian cropping regions (incl. Queensland/Darling Downs) with **plant-available water capacity (PAWC)** and layer properties, formatted as **APSIM soil inputs**. Accessible in-app (APSoil toolbox inside APSIM Next Gen), via Google Earth, or via **ASRIS web services**.
- **Access:** **Free.** Standalone APSoil app + downloadable `.soil` database; ASRIS web API. In APSIM Next Gen, soils can be pulled from the APSoil web service.
- **Licence:** ASRIS web services state **CC BY** licensing; confirm per-record.
- **Suitability:** The standard soil parameterisation for APSIM points — pick the APSoil profile matching each observed trial site's soil for a fair simulated-vs-observed comparison.

---

## Other sources checked (lower priority)

- **ABARES Farm Data Portal / AGSURF** — https://www.agriculture.gov.au/abares/data · portal https://apps.agriculture.gov.au/agsurf/ · Farm Data Portal (broadacre surveys, farmpredict). Contains **farm-survey** financial + physical data (broadacre incl. grains) and modelled results; yields are **survey-based regional aggregates**, not paddock. AGSURF is being retired (last updated 2022, to 2019-20). ABARES **Australian Crop Report** gives **state-level** area/yield/production forecasts (not sub-state). Open, CC BY. Useful only as a coarse cross-check.
- **ABS Agricultural Commodities, Australia (the older annual publication)** — https://www.abs.gov.au/statistics/industry/agriculture/agricultural-commodities-australia/latest-release — state-level production; superseded for regional work by the SA2 Broadacre Crops release in #2.
- **APSIM's own bundled validation datasets (APSIMInitiative/ApsimX on GitHub)** — https://github.com/APSIMInitiative/ApsimX. APSIM Next Gen ships **validation `.apsimx` files** with embedded observed data used in CI (e.g. `Tests/Validation/Wheat`, Sorghum, Chickpea). These contain measured yields (often international + Australian sites) already paired with the model. **Open source (mostly, check repo LICENSE).** Great for *checking our engine reproduces the shipped validation*, though not Darling-Downs-specific.

---

## Top 3 recommendations

1. **GRDC National Variety Trials (NVT)** — https://nvt.grdc.com.au/ (Long-Term Yield Reporter). *Measured* cultivar yields for wheat/sorghum/chickpea at geolocated sites including the Darling Downs, multi-year so it directly exposes the seasonal spread our P10/P50/P90 represents. Free to view. Main friction: no clean bulk export (scrape/transcribe) and GRDC-copyright data (viewable, redistribution restricted).

2. **CSIRO "Northern Farming Systems Data" — collection csiro:52128** — https://data.csiro.au/collection/csiro:52128 (see #4/#6). Purpose-built (2014–present) **measured grain yields + soil water + soil mineral N (to 2 m) + full management** at Darling Downs sites (Pampas core, Billa Billa) and other northern-QLD sites — as close to an ideal point-validation set as exists, and the underlying data for the open Bell/Whish 2023 Darling Downs paper. **Action: open the record in a browser to confirm licence, file formats, and that the raw yields are open-download (CSIRO DAP default is CC BY 4.0 + open, but not guaranteed per collection).**

3. **ABS Australian Agriculture: Broadacre Crops (SA2) via Data Explorer / SDMX API** — https://www.abs.gov.au/statistics/industry/agriculture/australian-agriculture-broadacre-crops/latest-release. The only fully-open, machine-readable, **CC BY 4.0** (redistributable) regional benchmark; derive yield = production/area at Darling Downs SA2 level for a distribution-level sanity check. Caveats: yield not published (derive it); production is "sold" only, so watch the sorghum on-farm-use bias; regional averaging hides paddock variability.

**Pair any of the above with SILO (`.met`, CC BY 4.0) for weather and APSoil/ASRIS for soils** so each simulated point is driven by inputs consistent with the observed site.

### Licence quick-reference (what we may redistribute)
| Source | Licence | Redistribute? |
|---|---|---|
| NVT (GRDC) | © GRDC, no open licence stated | No (viewable only; confirm with GRDC) |
| ABS Broadacre Crops | CC BY 4.0 | Yes, with attribution |
| QLD DAF Grains Research / data.qld | CC BY 4.0 (per-record) | Yes, with attribution (check each) |
| CSIRO DAP collections | Usually CC BY 4.0 (per-collection) | Usually yes (confirm each) |
| Peer-reviewed papers | Journal copyright | No (unless open data statement) |
| GRDC Update Papers | © GRDC | No (cite only) |
| SILO | CC BY 4.0 | Yes, with attribution |
| APSoil / ASRIS | CC BY (per-record) | Yes, with attribution (confirm) |
| ABARES | CC BY | Yes, with attribution |
| APSIM ApsimX validation | Open source (check repo LICENSE) | Yes (per repo licence) |
