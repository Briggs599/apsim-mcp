"""Typed I/O models for the APSIM MCP tool surface.

Plain dataclasses (stdlib only) so the pure logic imports with zero third-party
dependencies. FastMCP derives tool schemas from the type hints on the tool
functions; these dataclasses are the return shapes the model sees.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Literal, Optional

Verdict = Literal["in_model", "out_of_model", "mixed", "unclear"]


@dataclass
class ScopeResult:
    """Result of the biophysical-scope gate (see scope.classify_question)."""

    verdict: Verdict
    in_model_topics: list[str] = field(default_factory=list)
    out_of_model_flags: list[str] = field(default_factory=list)
    guidance: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Capabilities:
    """Static statement of what APSIM can and cannot simulate here."""

    in_model: list[str]
    out_of_model: list[str]
    posture: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Assumptions:
    """Every assumption a run rests on. ALL fields must be surfaced to the user."""

    soil_series: str
    soil_source: str
    soil_proximity_km: Optional[float]
    soil_proximity_note: str
    climate_source: str
    climate_years: str
    initial_soil_water: str
    initial_nitrogen_kg_ha: Optional[float]
    cultivar: str
    sowing_window: str
    fertiliser_kg_n_ha: Optional[float]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class YieldDistribution:
    """A yield distribution across climate years. NEVER a single number."""

    p10: float
    p50: float
    p90: float
    unit: str
    n_years: int
    mean: float
    min: float
    max: float
    decile_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Reliability:
    """How much to trust a run, in STRUCTURED form (not buried in prose notes), so the
    calling agent can steer the grower. ``level`` is the overall verdict; ``assumptions``
    lists each thing the tool assumed with its confidence and — crucially — a ``steer``
    hint telling the agent what to confirm with the grower. This tool is a thin connector:
    it does NOT bake in local agronomy; it exposes its assumptions so the agent + grower
    supply it."""

    level: str  # "high" | "medium" | "low"
    summary: str
    distribution_kind: str  # "clean_series" | "factorial" | "survivor_subset"
    established_years: Optional[int]
    available_years: Optional[int]
    assumptions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunContext:
    """What explain_assumptions returns: the assumption set a run WOULD use."""

    crop: str
    location: str
    assumptions: Optional[Assumptions]
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SimulationResult:
    """What run_scenario returns. ok=False means we could not run — fabricate nothing."""

    ok: bool
    crop: str
    location: str
    distribution: Optional[YieldDistribution]
    assumptions: Optional[Assumptions]
    phenology: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None
    # `distribution` is APSIM's water-limited POTENTIAL. commercial_estimate is a rough
    # paddock-scale figure (potential × a yield-gap factor), reported alongside it.
    commercial_estimate: Optional[dict[str, Any]] = None
    # Structured trust signal (level + per-assumption confidence + steer hints), so the
    # agent can see what to confirm with the grower rather than parsing prose notes.
    reliability: Optional[Reliability] = None
    # Extra APSIM outputs beyond grain yield (above-ground biomass, harvest index),
    # medians across the same climate years. {} if the columns weren't produced.
    growth: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FrostRiskAdvisory:
    """What assess_frost_risk returns. A CLIMATE STATISTIC (historical frost
    frequency in the crop's flowering window) — NOT an APSIM simulation and NOT a
    frost-damage prediction. ``applicable`` is False for summer crops where
    flowering frost is not a risk."""

    ok: bool
    crop: str
    location: str
    applicable: bool
    window: Optional[str]
    n_years: Optional[int]
    p_frost_year: Optional[float]
    mean_frost_days_per_year: Optional[float]
    threshold_c: Optional[float]
    climate_source: str
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CropOptions:
    """What list_options returns: the override levers valid for a crop (to pass in
    run_scenario's `options`), their example defaults, and the valid cultivar names."""

    ok: bool
    crop: str
    levers: list[dict[str, Any]] = field(default_factory=list)
    cultivars: Optional[list[str]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScenarioComparison:
    """What compare_scenarios returns: several option-variants of one crop run
    side-by-side, so an agent compares (e.g. N rates or sowing windows) in one call."""

    ok: bool
    crop: str
    location: str
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# GENERAL (domain-neutral) surface — the "APSIM over MCP" primitive tier.
#
# These return shapes carry NO grain-agronomy assumptions (no deciles, no
# "commercial paddock", no cultivar/fertiliser fields). They describe, edit and
# read back ANY APSIM model and ANY output variable, so a soil scientist,
# hydrologist, pasture/forestry modeller or BYO-.apsimx user is served the same
# way a grain grower is. The grain-specific shapes above become one domain pack
# built on top of these.
# ---------------------------------------------------------------------------
@dataclass
class Provenance:
    """Domain-neutral provenance for ANY run: where the model, weather, soil and
    engine came from, plus the exact list of edits applied to the shipped file
    (the session edit-log). This is the general form of the grain ``Assumptions``
    honesty — 'report what actually ran' without a grain worldview."""

    model_source: str                       # example name / uploaded path / server path
    engine: str                             # "APSIM Next Gen <ver> via apsimNGpy"
    weather_source: Optional[str] = None
    weather_years: Optional[str] = None
    soil_source: Optional[str] = None
    edits: list[dict[str, Any]] = field(default_factory=list)   # append-only edit log
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ColumnStat:
    """Per-column summary statistics for ONE output variable. Domain-neutral:
    identical machinery for grain yield, deep drainage, N leached, LAI, ET — any
    numeric APSIM output. ``percentile`` fields are None for non-numeric columns."""

    column: str
    n: int
    n_missing: int
    min: Optional[float] = None
    p10: Optional[float] = None
    p50: Optional[float] = None
    mean: Optional[float] = None
    p90: Optional[float] = None
    max: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OutputPage:
    """One page of results from ``read_output``: summarize-by-default + opt-in
    detail, with HONEST disclosure of anything elided so truncation can never
    masquerade as the whole answer (the output-side analogue of fail-closed)."""

    ok: bool
    table: str
    mode: str                               # "summary" | "rows" | "timeseries" | "aggregate"
    columns: list[dict[str, Any]] = field(default_factory=list)   # [{name, dtype}]
    summary: Optional[list[dict[str, Any]]] = None                # ColumnStat dicts (mode=summary)
    rows: Optional[list[dict[str, Any]]] = None                   # rows/timeseries/aggregate
    n_total_rows: int = 0
    n_returned: int = 0
    offset: int = 0
    has_more: bool = False
    # {columns_omitted: [...], rows_omitted: int, reason: str} — NEVER hide truncation.
    elided: dict[str, Any] = field(default_factory=dict)
    provenance: Optional[dict[str, Any]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ModelSummary:
    """What ``open_model`` / ``describe_model`` return: the structure of a loaded
    model so an LLM can navigate it (node paths, simulations, reports + their
    variables, plants, weather/soil) before editing anything."""

    ok: bool
    session_id: Optional[str]
    source: str
    simulations: list[str] = field(default_factory=list)
    node_paths: list[str] = field(default_factory=list)
    reports: list[dict[str, Any]] = field(default_factory=list)   # [{path, variables, events}]
    plants: list[str] = field(default_factory=list)
    weather: Optional[dict[str, Any]] = None
    soil: Optional[dict[str, Any]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NodeInfo:
    """What ``inspect_node`` returns: one node's editable parameters + current
    values (so the LLM edits real properties, never guesses)."""

    ok: bool
    session_id: Optional[str]
    node_path: str
    model_type: str = ""
    name: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EditResult:
    """What ``edit_node`` / ``set_weather`` / ``set_soil`` / ``add_output`` return:
    what changed (old->new for provenance) and what was skipped, fail-closed."""

    ok: bool
    session_id: Optional[str]
    applied: list[dict[str, Any]] = field(default_factory=list)   # [{target, from, to}]
    skipped: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunManifest:
    """What ``run_model`` returns: ONLY a manifest of the result tables (names, row
    counts, columns) — never the data itself. The caller then pulls deliberately
    with ``read_output``, so no single call can return an unbounded blob."""

    ok: bool
    session_id: Optional[str]
    run_id: Optional[str]
    status: str = ""                        # "ok" | "failed"
    tables: list[dict[str, Any]] = field(default_factory=list)    # [{name, n_rows, columns}]
    provenance: Optional[dict[str, Any]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExampleList:
    """What ``list_examples`` returns: the bundled APSIM example library (starting
    points beyond the three grain crops — pastures, trees, soil-only, other crops)."""

    ok: bool
    examples: list[dict[str, Any]] = field(default_factory=list)  # [{name, path}]
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
