"""Biophysical-scope gate — universal engine limits + optional domain framing.

APSIM is a biophysical model. This module decides, from a natural-language question,
whether APSIM can legitimately answer it. It separates two very different things:

  * UNIVERSAL exclusions — topics APSIM has NO module for at all (pests, disease,
    weeds, frost/storm *damage*, markets, post-harvest, machinery). These are true at
    the engine level regardless of use case, so they are ALWAYS refused.
  * DOMAIN framing — a domain pack (e.g. ``au_grain``) may narrow further to its own
    product scope (a grain tool not covering livestock) and phrase guidance for its
    audience. APSIM ITSELF can model many such topics — pasture/grazing (AgPasture,
    Stock), trees (SCRUM/STRUM, Eucalyptus), soil-only sims — so the ``general`` domain
    does NOT refuse them. Refusing them as "APSIM can't" was a bug, not a limitation.

``domain`` defaults to ``"au_grain"`` so the historical grain behaviour is unchanged;
pass ``domain="general"`` for the neutral, capability-only gate the general interface uses.

Pure (stdlib only) and conservative: keyword matching, erring toward flagging. Keyword
matching has false negatives (a novel phrasing could slip through) — the agent system
prompt is the second line of defence, and the E3 evals + scope tests pin known cases.
Extend the keyword tables as gaps are found rather than loosening the logic.
"""

from __future__ import annotations

from .models import Capabilities, ScopeResult

# --- Universal out-of-model: APSIM has NO module for these (any use case). -----
UNIVERSAL_OUT: dict[str, list[str]] = {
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
}

# --- Domain product-scope exclusions: APSIM CAN model these, but a domain pack ---
# may choose not to cover them. NOT engine limitations. Empty for "general", so the
# general interface never refuses a topic APSIM can actually simulate.
DOMAIN_OUT: dict[str, dict[str, list[str]]] = {
    "au_grain": {
        "livestock/grazing": [
            "livestock", "cattle", "sheep", "graze", "grazing", "stocking rate",
        ],
    },
    "general": {},
}

# Where to point the user for each out-of-model topic. Refusals cite these so the tool
# is HELPFUL about its limits, not just a wall. REGION-NEUTRAL (the roles, not
# country-specific bodies). Frost is special-cased: its RISK is a climate statistic
# (see the frost-risk advisory), though APSIM can't model frost damage.
SPECIALIST_POINTERS: dict[str, str] = {
    "pest/insect": "a local agronomist/entomologist scouting the crop + your regional extension service",
    "disease": "a plant pathologist, local variety disease-resistance ratings, and soil-disease testing",
    "weed": "a local agronomist for integrated weed management + herbicide-resistance testing",
    "frost/storm": "the climate-based frost-risk advisory for frost timing; your met service + crop insurer for storm/hail damage",
    "market/economic": "a grain market analyst / marketing service (prices are outside a biophysical model)",
    "post-harvest/storage": "grain-storage extension and storage specialists",
    "machinery/operations": "a machinery dealer / farm operations adviser",
    "livestock/grazing": "a livestock adviser (this grain-focused tool doesn't cover it; APSIM itself can via AgPasture/Stock — use the general primitives)",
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

# Extra in-model topics recognised only by the GENERAL domain, reflecting APSIM's real
# envelope beyond grain agronomy so these questions aren't misrouted to "unclear".
IN_MODEL_GENERAL: dict[str, list[str]] = {
    "pasture/forage": [
        "pasture", "forage", "grazing biomass", "clover", "lucerne",
        "ryegrass pasture", "sward", "agpasture",
    ],
    "trees/agroforestry": [
        "agroforestry", "tree", "forestry", "eucalyptus", "pine", "plantation",
    ],
    "soil_carbon": [
        "soil carbon", "soil organic carbon", "carbon sequestration", "soc",
        "surface residue", "organic matter",
    ],
    "n_environment": [
        "n leaching", "nitrate leaching", "denitrification", "n2o",
        "nitrous oxide", "n loss", "leaching",
    ],
    "water_environment": [
        "evapotranspiration", "transpiration", "deep drainage", "percolation",
        "soil temperature", "erosion",
    ],
}


def _out_table(domain: str) -> dict[str, list[str]]:
    return {**UNIVERSAL_OUT, **DOMAIN_OUT.get(domain, {})}


def _in_table(domain: str) -> dict[str, list[str]]:
    return {**IN_MODEL, **IN_MODEL_GENERAL} if domain == "general" else IN_MODEL


def _hits(text: str, table: dict[str, list[str]]) -> list[str]:
    return [cat for cat, kws in table.items() if any(k in text for k in kws)]


def classify_question(question: str, domain: str = "au_grain") -> ScopeResult:
    """Classify a question against APSIM's biophysical envelope.

    ``domain="au_grain"`` (default) reproduces the grain tool's gate (livestock refused,
    grain decile framing). ``domain="general"`` applies only the universal engine limits
    (pests/disease/weeds/frost-damage/markets/storage/machinery), recognises the wider
    APSIM envelope (pasture, trees, soil carbon, N/water environment) and frames guidance
    neutrally — nothing that APSIM can actually simulate is refused."""
    q = (question or "").lower()
    out = _hits(q, _out_table(domain))
    inn = _hits(q, _in_table(domain))
    general = domain == "general"

    if out and inn:
        verdict = "mixed"
        if general:
            guidance = (
                f"Mixed question. APSIM can model the biophysical part ({', '.join(inn)}) "
                f"— load a model, configure the outputs you need, and run. It has no module "
                f"for {', '.join(out)}; for those see: {_pointers(out)}."
            )
        else:
            guidance = (
                "Mixed question. Ground ONLY the biophysical part "
                f"({', '.join(inn)}) with APSIM and report it as a P10/P50/P90 "
                "range. Explicitly tell the user APSIM cannot simulate: "
                f"{', '.join(out)}. For those, point them to: {_pointers(out)}."
            )
    elif out:
        verdict = "out_of_model"
        if general:
            guidance = (
                f"Out of model. APSIM has no module for {', '.join(out)}, so it cannot be "
                f"simulated — do not guess. See: {_pointers(out)}."
            )
        else:
            guidance = (
                "Out of model. APSIM is a biophysical crop model and cannot address "
                f"{', '.join(out)} (it has no pest/disease/weed/economic/storage "
                "modules). Decline to simulate and say why; do not guess. Point the "
                f"user to: {_pointers(out)}."
            )
    elif inn:
        verdict = "in_model"
        if general:
            guidance = (
                f"In model. APSIM can model {', '.join(inn)}. Open a model, add the report "
                "variables you need, run, then read the outputs. Results are model estimates "
                "to validate against local data."
            )
        else:
            guidance = (
                f"In model. APSIM can ground {', '.join(inn)}. Report as a "
                "P10/P50/P90 distribution across climate years, framed as insight "
                "not prescription, with all assumptions surfaced."
            )
    else:
        verdict = "unclear"
        if general:
            guidance = (
                "Unclear. No APSIM biophysical topic detected. APSIM models crop / pasture / "
                "tree growth, soil water & nutrient dynamics, and management (sowing, N, "
                "irrigation, rotation). Rephrase toward one of those, or open a model and "
                "inspect it to see what it reports."
            )
        else:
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


def capabilities(domain: str = "au_grain") -> Capabilities:
    """Static what-can / what-cannot statement for grounding the agent. ``au_grain``
    (default) is the grain-tool statement; ``general`` reflects APSIM's full envelope."""
    if domain == "general":
        return Capabilities(
            in_model=[
                "Crop, pasture and tree growth & yield / biomass",
                "Phenology (flowering, maturity timing)",
                "Soil water balance — plant-available water, drainage, runoff, ET",
                "Soil & plant nitrogen and carbon dynamics (incl. leaching, N2O)",
                "Soil temperature",
                "Management: sowing date, fertiliser, irrigation, residue, rotation",
                "Grazing / pasture systems (AgPasture, Stock)",
                "Any bundled example model or a user-supplied .apsimx",
            ],
            out_of_model=[
                "Pests & insects",
                "Diseases & pathogens",
                "Weeds & herbicides",
                "Frost, hail & storm DAMAGE (frost RISK is a separate climate statistic)",
                "Prices, markets & economics",
                "Post-harvest & grain storage",
                "Machinery & operational logistics",
            ],
            posture=(
                "APSIM outputs are model estimates that require expert interpretation and "
                "validation against local data. This interface runs the engine faithfully "
                "and reports provenance (model/weather/soil source + every edit applied); it "
                "imposes no crop, region or decision framing — you choose the model, the "
                "configuration and the outputs."
            ),
        )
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
