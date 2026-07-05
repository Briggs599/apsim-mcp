"""FastMCP transport. Thin wrapper: registers the seven tools, no logic here.

The tool layer (apsim_tools) is plain typed Python so it also runs via the
Messages API. fastmcp is imported lazily so the pure tools/tests need no
transport dependency.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from . import apsim_tools, primitives


def load_dotenv(path: str = ".env") -> None:
    """Best-effort: load KEY=VALUE lines from a .env file into os.environ (no
    third-party dependency). Existing env vars win; missing file is a no-op. Lets a
    local `.env` 'just work' without every launcher passing an env block."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def build_server() -> Any:
    """Construct the FastMCP server with the seven tools registered."""
    from fastmcp import FastMCP  # lazy: transport dep only needed to serve

    mcp = FastMCP("apsim-mcp")

    # Tool safety hints (MCP annotations). Every apsim-mcp tool is READ-ONLY: it runs a
    # simulation or reads data and returns numbers, never mutating any external system
    # (only a local scratch dir). `openWorldHint` flags the ones that may reach the network
    # (NASA POWER climate, SoilGrids soil, SILO), so a client can auto-allow reads while
    # still surfacing which tools touch the internet.
    READ = {"readOnlyHint": True, "openWorldHint": False}
    READ_NET = {"readOnlyHint": True, "openWorldHint": True}
    WRITE = {"readOnlyHint": False, "openWorldHint": False}  # writes a file the user asked for

    @mcp.tool(annotations=READ)
    def check_answerability(question: str) -> dict:
        """Decide whether APSIM can answer a question (in/out/mixed/unclear)."""
        return apsim_tools.check_answerability(question).to_dict()

    @mcp.tool(annotations=READ)
    def list_capabilities() -> dict:
        """List what APSIM can and cannot simulate, and the posture."""
        return apsim_tools.list_capabilities().to_dict()

    @mcp.tool(annotations=READ_NET)
    def explain_assumptions(
        crop: str,
        location: str = "Darling Downs, QLD",
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        sowing_window: Optional[str] = None,
    ) -> dict:
        """Surface the assumptions a run would use, without running. Pass lat/lon for a
        specific point (a non-Darling-Downs location without lat/lon is flagged)."""
        return apsim_tools.explain_assumptions(
            crop, location, lat=lat, lon=lon, sowing_window=sowing_window
        ).to_dict()

    @mcp.tool(annotations=READ_NET)
    def run_scenario(
        crop: str,
        location: str = "Darling Downs, QLD",
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        sowing_window: Optional[str] = None,
        options: Optional[dict] = None,
    ) -> dict:
        """Run APSIM across climate years -> P10/P50/P90 yield. Fail-closed. Pass lat/lon
        to run ANY point on Earth (default: the Darling Downs, QLD). Off the Darling
        Downs, climate=NASA POWER + soil=SoilGrids and management is flagged not-localized."""
        return apsim_tools.run_scenario(
            crop, location, lat=lat, lon=lon, sowing_window=sowing_window, options=options
        ).to_dict()

    @mcp.tool(annotations=READ)
    def list_options(crop: str) -> dict:
        """List the valid run_scenario `options` for a crop (levers + defaults) and its
        valid cultivar names. Call this to discover valid inputs before running."""
        return apsim_tools.list_options(crop).to_dict()

    @mcp.tool(annotations=READ_NET)
    def compare_scenarios(
        crop: str,
        variants: list,
        location: str = "Darling Downs, QLD",
        lat: Optional[float] = None,
        lon: Optional[float] = None,
    ) -> dict:
        """Run several option-variants of one crop side-by-side (e.g. N rates or sowing
        windows). variants = [{"label": str, "options": {...}}, ...] (max 6). Pass
        lat/lon to compare at any point on Earth."""
        return apsim_tools.compare_scenarios(
            crop, variants, location, lat=lat, lon=lon
        ).to_dict()

    # -- General "APSIM over MCP" primitives -------------------------------------
    # Domain-neutral: drive ANY model / node / output over a stateful session
    # (list_examples -> open_model -> describe/inspect -> edit/add_output -> run -> read).
    # All are read-only w.r.t. external systems; open/run touch the disk/engine (openWorld).
    @mcp.tool(annotations=READ)
    def list_models(filter: Optional[str] = None) -> dict:
        """List bundled APSIM models to open — pastures, trees, soil-only sims and crops
        beyond grain. Optional case-insensitive name filter. Start here to discover what you
        can load."""
        return primitives.list_models(filter).to_dict()

    @mcp.tool(annotations=READ_NET)
    def open_model(source: str, source_type: str = "example") -> dict:
        """Load an APSIM model into a session and return its structure (node paths, reports,
        plants). source_type='example' (a bundled name like 'Maize') or 'path' (a .apsimx
        file). The general entry point: open -> inspect -> edit -> add_output -> run -> read."""
        return primitives.open_model(source, source_type).to_dict()

    @mcp.tool(annotations=READ)
    def inspect(session_id: str, path: Optional[str] = None, node_type: Optional[str] = None) -> dict:
        """Inspect the loaded model. No path/node_type: the whole structure (node paths,
        simulations, plants, reports). path: that node's editable parameters + current
        values. node_type (an APSIM class like 'Models.PMF.Cultivar'): the names of every
        node of that type — discover valid cultivars / managers / reports before you use them."""
        return primitives.inspect(session_id, path=path, node_type=node_type).to_dict()

    @mcp.tool(annotations=READ)
    def edit(session_id: str, node_path: str, changes: dict) -> dict:
        """Set arbitrary properties on a node (a manager param, a soil-layer array, the clock,
        weather), addressed by its node_path from inspect. Recorded to the session edit log;
        APSIM validates physical consistency at run time, so an inconsistent edit fails-closed
        in run_model."""
        return primitives.edit(session_id, node_path, changes).to_dict()

    @mcp.tool(annotations=READ)
    def add_output(
        session_id: str, variables: list, report_name: str = "Report",
        events: Optional[list] = None,
    ) -> dict:
        """Add report variables (any APSIM expression, e.g. '[Soil].SoilWater.Drainage as
        drainage') so a run produces the outputs you need — daily series, per-layer soil,
        anything — not just the model's shipped columns."""
        return primitives.add_output(session_id, variables, report_name, events).to_dict()

    @mcp.tool(annotations=READ_NET)
    def run_model(session_id: str) -> dict:
        """Run the loaded model. Returns ONLY a manifest of the result tables (names, row
        counts, columns) — never the data. Read it deliberately with read_output.
        Fail-closed: an engine error returns ok=False with the reason."""
        return primitives.run_model(session_id).to_dict()

    @mcp.tool(annotations=READ)
    def read_output(
        session_id: str, table: str = "Report", select: Optional[list] = None,
        mode: str = "summary", group_by: Optional[list] = None,
        agg: Optional[dict] = None, resample: str = "none",
        limit: int = 200, offset: int = 0, to_file: Optional[str] = None,
    ) -> dict:
        """Read results from the last run — summarise by default, opt into detail. mode=
        'summary' (per-column stats over all rows, default), 'rows' (paginated raw rows),
        'timeseries' (resample by a date column), or 'aggregate' (group_by + agg). `select`
        picks columns. `to_file` (a .csv path) writes the full selected columns to disk
        instead — for results too big to return inline. Bounded, honest about what's elided."""
        return primitives.read_output(
            session_id, table=table, select=select, mode=mode, group_by=group_by,
            agg=agg, resample=resample, limit=limit, offset=offset, to_file=to_file,
        ).to_dict()

    @mcp.tool(annotations=READ_NET)
    def set_weather(
        session_id: str, mode: str = "point", lat: Optional[float] = None,
        lon: Optional[float] = None, start: Optional[int] = None,
        end: Optional[int] = None, met_path: Optional[str] = None,
    ) -> dict:
        """Attach climate to the loaded model. mode='point' fetches real NASA POWER data for
        lat/lon and aligns the clock to start/end years; mode='met_file' attaches your own
        .met file. This is how you set 'standard rainfall' or a connected weather source."""
        return primitives.set_weather(
            session_id, mode=mode, lat=lat, lon=lon, start=start, end=end, met_path=met_path
        ).to_dict()

    @mcp.tool(annotations=READ_NET)
    def set_soil(session_id: str, lat: float, lon: float) -> dict:
        """Attach a soil profile for a point (SoilGrids/ISRIC global grid) to the loaded model."""
        return primitives.set_soil(session_id, lat=lat, lon=lon).to_dict()

    @mcp.tool(annotations=WRITE)
    def save_model(session_id: str, path: str) -> dict:
        """Write the current configured model (every edit applied) to a .apsimx file so it can
        be reopened or shared. Writes to disk; honours APSIM_MCP_UPLOAD_DIR as a write jail."""
        return primitives.save_model(session_id, path)

    @mcp.tool(annotations=READ)
    def close_model(session_id: str) -> dict:
        """Close a session and free its scratch resources. Idempotent."""
        return primitives.close_model(session_id)

    return mcp


def main() -> None:
    load_dotenv()  # convenience: pick up a local .env if present
    build_server().run()


if __name__ == "__main__":
    main()
