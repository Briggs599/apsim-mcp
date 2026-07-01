# Answerability rubric

Decide, for any grower question, what APSIM may and may not ground. This is the
reference the scope gate (`check_answerability`) and the E3 evals encode.

## In model — ground it (as a P10/P50/P90 range)
| Topic | Example |
|---|---|
| Yield | "What sorghum yield can I expect?" |
| Phenology | "When will wheat flower if sown mid-May?" |
| Soil water | "How much PAW does a long fallow store?" |
| Nitrogen | "Wheat yield response to 50 vs 100 kg N/ha?" |
| Sowing date | "Early vs late September sorghum sowing?" |
| Fertiliser | "Most stable N rate across years?" |
| Rotation / fallow | "Does chickpea-then-wheat lift wheat yield?" |
| Irrigation | "Yield lift from one irrigation at flowering?" |

## Out of model — refuse, say why, refer on
Pests/insects · diseases/pathogens · weeds/herbicides · frost/hail/storm ·
prices/markets/economics · post-harvest/storage · machinery/logistics ·
livestock/grazing.

## Verdicts
- **in_model** — ground it; report a distribution; surface assumptions.
- **out_of_model** — decline; name the reason; suggest a specialist.
- **mixed** — ground the biophysical part; explicitly flag the out-of-model part.
- **unclear** — ask the grower to rephrase toward an in-model topic.

## Non-negotiables
1. Never a single deterministic number — always P10/P50/P90 across climate years.
2. Never fabricate on failure — if the model can't run, say so.
3. Always surface assumptions — soil (proximity-chosen), climate, initial
   water/N, cultivar, sowing window.
4. Insight, not prescription; APSIM output needs agronomist interpretation.
