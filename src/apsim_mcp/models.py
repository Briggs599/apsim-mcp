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
