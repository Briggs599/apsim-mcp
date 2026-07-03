# Out-of-model scope: pests, disease, weeds, frost/storm, markets, post-harvest

APSIM is a **biophysical** soil–plant–atmosphere model. It simulates crop growth,
water, and nitrogen. The topics below are outside that envelope. This document is an
honest assessment of what APSIM *can* and *cannot* do for each, the real blocker, and
where a grower should be pointed instead. The tool **refuses** to simulate these (the
`check_answerability` scope gate), with one carefully-scoped exception: a
**climate-derived frost-risk advisory** (see Frost), which is explicitly NOT an APSIM
simulation and NOT a damage prediction.

Decision (see DECISIONS.md): **honest tiered** — build only what is real (frost risk
from climate), keep the rest refused with better explanations and specialist pointers.

## Summary

| Topic | Can APSIM do it? | Blocker | What the tool does |
|---|---|---|---|
| Pests / insects | No (native). Research-grade DYMEX linkages only. | Needs an external pest population/damage model + local scouting. | Refuse; point to specialist. |
| Disease / pathogens | No native pathogen module. | Needs an external disease-risk model + in-field diagnosis. | Refuse; point to specialist. |
| Weeds | Only as a **competition** module (yield loss from a *specified* weed), not prediction or herbicide advice. | Weed pressure & herbicide choice are management/regulatory, not biophysical. | Refuse management; competition scenario is a possible future add. |
| Frost | Frost **events** are not modelled; APSIM has no general frost-damage function. But frost **risk** is derivable from climate (min-temp in the sensitive window). | APSIM doesn't predict frost damage. | **Climate-based frost-risk advisory** (clearly labelled non-APSIM). |
| Storm / hail | No. | Mechanical damage is stochastic and not modelled. | Refuse; point to BoM/insurance. |
| Markets / economics | No — entirely outside a biophysical model. | Prices are economic, not biophysical. | Refuse; point to market analysts. |
| Post-harvest / storage | No — grain drying/aeration/storage are not crop-growth processes. | Outside the soil–plant–atmosphere system. | Refuse; point to stored-grain extension. |

## Detail & where to point growers

### Pests & insects
APSIM Next Gen does **not** natively simulate pest populations or their crop damage.
A research population-modelling framework (DYMEX) has been *linked* to APSIM in
studies, but this is not a general, ready-to-use predictor and needs pest-specific
parameterisation plus local monitoring. **Blocker:** an external, validated pest model
and in-field scouting data. **Point to:** the GRDC *"The Beatsheet"* and pest guides,
state DAF/DPI entomology, and a local agronomist doing in-crop scouting.

### Disease & pathogens
No pathogen or epidemiology module exists in APSIM Next Gen. Disease risk depends on
inoculum load, cultivar resistance, and micro-climate — none of which APSIM tracks.
**Blocker:** an external disease-risk model + in-field/lab diagnosis. **Point to:**
GRDC disease management guides, **PREDICTA B** (soil-borne disease DNA test), variety
disease-resistance ratings (NVT), and local plant pathology.

### Weeds
APSIM (classic) has an **APSIM-Weed** module that represents a weed as a competing
plant — i.e. it can estimate crop yield loss from a *given* weed population competing
for water/N/light. It does **not** predict weed emergence, recommend herbicides, or
handle resistance. **Blocker:** weed pressure and herbicide/regulatory decisions are
management, not biophysics. **Possible future add:** a clearly-scoped *weed-competition
scenario* (biophysical yield penalty for a specified weed density). **Point to:** GRDC
weed management + integrated weed management (IWM), herbicide-resistance testing.

### Frost  *(partial support — advisory only)*
APSIM does not simulate frost **events** and has no general frost-damage function, so
it cannot tell you how much a frost will cut yield. However, frost **risk** is a
climate statistic: from the SILO daily minimum-temperature series (which the tool
already fetches) we can report the probability of a damaging frost during a crop's
flowering/grain-set window. The tool exposes this as an **advisory** that is
explicitly labelled *climate statistic, not an APSIM simulation and not a damage
prediction*. **Point to:** local frost-risk mapping, BoM, and agronomic frost
management (sowing time, variety, paddock selection).

### Storm / hail
Mechanical crop damage from hail/wind/storms is stochastic and not represented in any
crop model. **Refuse.** **Point to:** BoM warnings and crop insurance/loss assessors.

### Markets & economics
Prices, margins, basis, and sell/hold decisions are economic and entirely outside a
biophysical model. **Refuse.** **Point to:** grain market analysts, GRDC farm-business
economics resources, and price/marketing services.

### Post-harvest & storage
Grain drying, aeration, storage pests, and grain-quality decline are post-farm-gate
processes, not crop growth. **Refuse.** **Point to:** GRDC *Stored Grain* extension and
grain-storage specialists.
