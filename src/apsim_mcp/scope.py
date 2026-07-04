"""Biophysical-scope gate.

APSIM is a biophysical model. This module decides, from a natural-language
question, whether APSIM can legitimately answer it. It is deliberately pure
(stdlib only) and conservative: keyword matching, erring toward flagging.

Hard rule (non-negotiable): NEVER ground pest / insect / weed / disease /
frost-storm / market / post-harvest questions. Mixed questions get the
biophysical part grounded and the rest explicitly flagged as out-of-model.

Limitation: keyword matching has false negatives. A novel phrasing of a
pest/disease question could slip through as ``unclear`` or ``in_model``. The
agent system prompt (agent_prompt.md) is the second line of defence, and the
E3 evals + scope tests pin the known cases. Extend the keyword tables as gaps
are found rather than loosening the logic.
"""

from __future__ import annotations

from .models import Capabilities, ScopeResult

# --- Out-of-model: refuse (or flag, if mixed). Never simulate these. ---------
OUT_OF_MODEL: dict[str, list[str]] = {
    "pest/insect": [
        "pest", "insect", "aphid", "mite", "heliothis", "helicoverpa",
        "armyworm", "locust", "beetle", "weevil", "thrip", "grub",
        "caterpillar", "midge", "rutherglen", "infestation", "grasshopper",
        "cutworm", "budworm", "nematode", "snail", "slug", "wireworm",
        "insecticide", "pesticide", "pod borer", "stem borer", "borer",
    ],
    "disease": [
        "disease", "fungus", "fungal", "fungicide", "rust", "blight", "mildew",
        "mould", "mold", "virus", "pathogen", "crown rot", "fusarium",
        "ascochyta", "phytophthora", "sclerotinia", "smut", "root rot",
        "yellow spot", "chocolate spot", "net blotch", "septoria",
        "downy mildew", "botrytis", "damping off", "fusarium wilt",
    ],
    "weed": [
        "weed", "herbicide", "ryegrass", "fleabane", "feathertop",
        "milk thistle", "broadleaf weed", "knock-down", "glyphosate",
        "wild oat", "sowthistle", "nutgrass", "barnyard grass",
    ],
    "frost/storm": [
        "frost", "hail", "storm", "cyclone", "wind damage", "flood damage",
        "lodging", "freeze", "cold snap", "windstorm",
    ],
    "market/economic": [
        "price", "market", "sell", "selling", "profit", "margin",
        "gross margin", "economic", "commodity", "futures", "basis", "$/t",
        "dollar", "revenue", "breakeven", "break-even", "hedge", "cash price",
    ],
    "post-harvest/storage": [
        "storage", "store grain", "aeration", "post-harvest", "drying",
        "mycotoxin", "transport", "freight", "grain quality decline",
    ],
    "machinery/operations": [
        "machinery", "tractor", "header", "seeder boot", "spray rig", "fuel",
    ],
    "livestock/grazing": [
        "livestock", "cattle", "sheep", "graze", "grazing", "stocking rate",
    ],
}

# Where to point the user for each out-of-model topic. Refusals cite these so the
# tool is HELPFUL about its limits, not just a wall. REGION-NEUTRAL (works for a grower
# anywhere) — the roles, not country-specific bodies. Frost is special-cased: its RISK
# is a climate statistic (see the frost-risk advisory), though APSIM can't model frost
# damage.
SPECIALIST_POINTERS: dict[str, str] = {
    "pest/insect": "a local agronomist/entomologist scouting the crop + your regional extension service",
    "disease": "a plant pathologist, local variety disease-resistance ratings, and soil-disease testing",
    "weed": "a local agronomist for integrated weed management + herbicide-resistance testing",
    "frost/storm": "the climate-based frost-risk advisory for frost timing; your met service + crop insurer for storm/hail damage",
    "market/economic": "a grain market analyst / marketing service (prices are outside a biophysical model)",
    "post-harvest/storage": "grain-storage extension and storage specialists",
    "machinery/operations": "a machinery dealer / farm operations adviser",
    "livestock/grazing": "a livestock adviser (this tool covers grain crops only)",
}


def _pointers(categories: list[str]) -> str:
    """Join the specialist pointers for the flagged out-of-model categories."""
    seen: list[str] = []
    for cat in categories:
        p = SPECIALIST_POINTERS.get(cat)
        if p and p not in seen:
            seen.append(p)
    return "; ".join(seen)

# --- In-model: APSIM can ground these. ---------------------------------------
IN_MODEL: dict[str, list[str]] = {
    "yield": [
        "yield", "production", "t/ha", "tonnes", "grain yield", "biomass",
        "how much grain", "harvest index",
    ],
    "phenology": [
        "flowering", "maturity", "anthesis", "phenology", "growth stage",
        "days to", "when will it flower", "harvest date", "time to maturity",
    ],
    "soil_water": [
        "soil water", "plant available water", "paw", "moisture", "drainage",
        "runoff", "fallow moisture", "stored water", "water balance",
    ],
    "nitrogen": [
        "nitrogen", "n rate", "urea", "fertiliser", "fertilizer", "mineral n",
        "nitrate", "n uptake", "protein", "kg n",
    ],
    "sowing_date": [
        "sowing date", "sowing window", "planting date", "when to sow",
        "when to plant", "sow early", "sow late", "time of sowing",
    ],
    "irrigation": [
        "irrigation", "irrigate", "irrigated", "supplementary water",
    ],
    "rotation": [
        "rotation", "fallow", "double crop", "previous crop", "stubble",
        "crop sequence",
    ],
}


def _hits(text: str, table: dict[str, list[str]]) -> list[str]:
    return [cat for cat, kws in table.items() if any(k in text for k in kws)]


def classify_question(question: str) -> ScopeResult:
    """Classify a question against APSIM's biophysical envelope."""
    q = (question or "").lower()
    out = _hits(q, OUT_OF_MODEL)
    inn = _hits(q, IN_MODEL)

    if out and inn:
        verdict = "mixed"
        guidance = (
            "Mixed question. Ground ONLY the biophysical part "
            f"({', '.join(inn)}) with APSIM and report it as a P10/P50/P90 "
            "range. Explicitly tell the user APSIM cannot simulate: "
            f"{', '.join(out)}. For those, point them to: {_pointers(out)}."
        )
    elif out:
        verdict = "out_of_model"
        guidance = (
            "Out of model. APSIM is a biophysical crop model and cannot address "
            f"{', '.join(out)} (it has no pest/disease/weed/economic/storage "
            "modules). Decline to simulate and say why; do not guess. Point the "
            f"user to: {_pointers(out)}."
        )
    elif inn:
        verdict = "in_model"
        guidance = (
            f"In model. APSIM can ground {', '.join(inn)}. Report as a "
            "P10/P50/P90 distribution across climate years, framed as insight "
            "not prescription, with all assumptions surfaced."
        )
    else:
        verdict = "unclear"
        guidance = (
            "Unclear. No biophysical topic detected. Ask the user to rephrase "
            "toward yield, phenology, soil water, nitrogen, sowing date, "
            "fertiliser, rotation, or irrigation. Do not answer speculatively."
        )

    return ScopeResult(
        verdict=verdict,
        in_model_topics=inn,
        out_of_model_flags=out,
        guidance=guidance,
    )


def capabilities() -> Capabilities:
    """Static what-can / what-cannot statement for grounding the agent."""
    return Capabilities(
        in_model=[
            "Yield (as a distribution across climate years)",
            "Phenology (flowering, maturity timing)",
            "Soil water balance / plant-available water",
            "Soil & crop nitrogen dynamics",
            "Sowing date / sowing-window comparisons",
            "Fertiliser (N) rate response",
            "Crop rotation & fallow effects",
            "Irrigation scheduling (water amount/timing)",
        ],
        out_of_model=[
            "Pests & insects",
            "Diseases & pathogens",
            "Weeds & herbicides",
            "Frost, hail & storm damage",
            "Prices, markets & economics",
            "Post-harvest & grain storage",
            "Machinery & operational logistics",
            "Livestock & grazing",
        ],
        posture=(
            "Insight, not prescription. APSIM outputs are model estimates that "
            "require expert interpretation; yields are reported as P10/P50/P90 "
            "ranges across historical climate years, never as a single "
            "deterministic number, and always with assumptions surfaced."
        ),
    )
