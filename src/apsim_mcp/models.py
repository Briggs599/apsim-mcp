"""Typed I/O models for the APSIM MCP tool surface.

Plain dataclasses (stdlib only) so the pure logic imports with zero third-party
dependencies. FastMCP derives tool schemas from the type hints on the tool
functions; these dataclasses are the return shapes the model sees.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


# ---------------------------------------------------------------------------
# The "APSIM over MCP" surface — domain-neutral return shapes.
#
# These carry NO agronomy assumptions (no deciles, cultivars, or yield framing). They
# describe, edit and read back ANY APSIM model and ANY output variable, so a soil
# scientist, hydrologist, pasture/forestry modeller or BYO-.apsimx user is served the
# same way. Every run reports its provenance (model/weather/soil sources + the exact
# edit log), so what is reported is what actually ran.
# ---------------------------------------------------------------------------
@dataclass
class Provenance:
    """Domain-neutral provenance for ANY run: where the model, weather, soil and
    engine came from, plus the exact list of edits applied to the loaded file
    (the session edit-log). The honesty contract: report what actually ran."""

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
    numeric APSIM output. ``percentile`` fields are None for non-numeric columns.

    ``kind`` is 'numeric', 'date', 'text' or 'empty'. ``n`` counts the values present and
    ``n_missing`` the real gaps (None, NaN, NaT), whatever the kind. Dates report ``first``
    and ``last``; text and dates report ``n_unique``; ``n_infinite`` counts inf values left
    out of the numeric stats."""

    column: str
    n: int
    n_missing: int
    min: Optional[float] = None
    p10: Optional[float] = None
    p50: Optional[float] = None
    mean: Optional[float] = None
    p90: Optional[float] = None
    max: Optional[float] = None
    kind: str = "numeric"
    first: Optional[str] = None
    last: Optional[str] = None
    n_unique: Optional[int] = None
    n_infinite: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("first", "last", "n_unique", "n_infinite"):  # only when they say something
            if d[k] is None:
                del d[k]
        return d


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
    file: Optional[str] = None                                    # path written when mode="file"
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
class PlotResult:
    """What ``plot_output`` returns: a chart of one results table as PNG bytes, plus what
    was plotted. ``image`` is left out of ``to_dict``; the server sends it as MCP image
    content next to ``summary_text()``."""

    ok: bool
    session_id: str
    kind: str
    table: str
    y: Optional[str] = None
    x: Optional[str] = None
    group_by: list[str] = field(default_factory=list)
    title: Optional[str] = None
    n_points: int = 0
    n_dropped: int = 0
    groups: list[dict[str, Any]] = field(default_factory=list)   # [{group, n, median|mean, ...}]
    file: Optional[str] = None                                    # path written by to_file
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None
    image: bytes = field(default=b"", repr=False)                 # PNG, not serialised

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("image", None)
        return d

    def summary_text(self) -> str:
        """A short plain-text account of the chart, so the model can talk about the numbers
        without reading them off the image."""
        if not self.ok:
            return f"plot_output failed: {self.error}"
        lines = [f"{self.title} ({self.kind} chart of table '{self.table}'): "
                 f"{self.n_points} points"
                 + (f" in {len(self.groups)} groups by {', '.join(self.group_by)}."
                    if self.group_by else ".")]
        for g in self.groups[:20]:
            stats = ", ".join(f"{k} {v:g}" if isinstance(v, (int, float)) else f"{k} {v}"
                              for k, v in g.items() if k != "group" and v is not None)
            lines.append(f"- {g['group']}: {stats}")
        if len(self.groups) > 20:
            lines.append(f"- ... {len(self.groups) - 20} more groups")
        if self.file:
            lines.append(f"Saved to {self.file}")
        lines.extend(f"Note: {n}" for n in self.notes)
        return "\n".join(lines)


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
    # Applied factorial design (empty for a single run): [{spec, name?}]. Each factor
    # becomes a column in every result table, so read_output can aggregate by treatment.
    factors: list[dict[str, Any]] = field(default_factory=list)
    provenance: Optional[dict[str, Any]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExampleList:
    """What ``list_models`` returns: the bundled APSIM example library (crops, pastures,
    trees, soil-only sims and more) — the starting points to open."""

    ok: bool
    examples: list[dict[str, Any]] = field(default_factory=list)  # [{name, path}]
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NodeList:
    """What ``inspect(node_type=...)`` returns: the names of every node of an APSIM type,
    so an LLM can discover valid cultivars / managers / reports before referencing them."""

    ok: bool
    session_id: Optional[str]
    node_type: str
    nodes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VariableList:
    """What ``list_variables`` returns: the reportable member names under a node (LAI, SWmm,
    …) so an LLM builds add_output expressions from real names instead of guessing."""

    ok: bool
    node_path: str
    variables: list[str] = field(default_factory=list)
    example: Optional[str] = None                # a ready-to-paste expression, e.g. '[Leaf].LAI'
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PointsResult:
    """What ``run_points`` returns: one reduced metric per georeferenced point, ready to map.
    APSIM is a point model, so this is many independent site runs — not a spatial grid. Each
    point fail-closes on its own (ok/error per row) so a bad point never aborts the batch."""

    ok: bool
    variable: str
    agg: str
    points: list[dict[str, Any]] = field(default_factory=list)   # [{label,lat,lon,<var>,ok,error,n_rows,soil_ok}]
    provenance: Optional[dict[str, Any]] = None
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InitialConditionsResult:
    """What ``set_initial_conditions`` returns: per soil, the starting water and mineral N
    now in the model, layer by layer, with totals (mm of plant available water, kg N/ha)."""

    ok: bool
    session_id: Optional[str]
    soils: list[dict[str, Any]] = field(default_factory=list)   # [{soil, water?, nitrate?, ammonium?}]
    applied: list[dict[str, Any]] = field(default_factory=list)  # [{target, property, from, to}]
    notes: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
