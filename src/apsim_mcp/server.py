"""FastMCP transport. Thin wrapper: registers the general primitive tools, no logic here.

The tool layer (primitives) is plain typed Python so it also runs via the Messages API.
fastmcp is imported lazily so the pure tools/tests need no transport dependency.
"""

from __future__ import annotations

import json
import os
from typing import Any, Optional, Union

from . import primitives


def _coerce_json(v: Any) -> Any:
    """Some MCP clients serialise list/dict arguments as JSON strings (seen in the wild for
    factors / select / group_by / agg / events). Accept a string and parse it back so array
    and object params work regardless of how the client encodes them. Non-strings pass
    through; an unparseable string passes through for the primitive to reject with a reason."""
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except Exception:
            return v
    return v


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
    """Construct the FastMCP server with the general primitive tools registered."""
    from fastmcp import FastMCP  # lazy: transport dep only needed to serve

    mcp = FastMCP("apsim-mcp")

    # Tool safety hints (MCP annotations). Most tools are READ-ONLY: they run a simulation
    # or read data and return numbers, never mutating any external system (only a local
    # scratch dir); save_model is the one WRITE (a file you name). `openWorldHint` flags the
    # ones that may reach the network (NASA POWER climate, SoilGrids soil), so a client can
    # auto-allow reads while still surfacing which tools touch the internet.
    READ = {"readOnlyHint": True, "openWorldHint": False}
    READ_NET = {"readOnlyHint": True, "openWorldHint": True}
    WRITE = {"readOnlyHint": False, "openWorldHint": False}  # writes a file the user asked for

    # -- General "APSIM over MCP" primitives -------------------------------------
    # Domain-neutral: drive ANY model / node / output over a stateful session
    # (list_examples -> open_model -> describe/inspect -> edit/add_output -> run -> read).
    # All are read-only w.r.t. external systems; open/run touch the disk/engine (openWorld).
    @mcp.tool(annotations=READ)
    def list_models(filter: Optional[str] = None) -> dict:
        """List bundled APSIM models to open — crops, pastures, trees, soil-only sims and
        more. Optional case-insensitive name filter. Start here to discover what you can
        load."""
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
    def edit(
        session_id: str, node_path: str, changes: Union[dict, str], replace: bool = False,
    ) -> dict:
        """Set arbitrary properties on a node (a manager param, a soil-layer array, the clock,
        weather), addressed by its node_path from inspect. Recorded to the session edit log;
        APSIM validates physical consistency at run time, so an inconsistent edit fails-closed
        in run_model. Pass replace=True to RESET an array property (e.g. a report's
        VariableNames) instead of appending to it."""
        return primitives.edit(
            session_id, node_path, _coerce_json(changes), replace=replace
        ).to_dict()

    @mcp.tool(annotations=READ)
    def add_output(
        session_id: str, variables: Union[list, str], report_name: str = "Report",
        events: Union[list, str, None] = None,
    ) -> dict:
        """Add report variables (any APSIM expression, e.g. '[Soil].SoilWater.Drainage as
        drainage') so a run produces the outputs you need — not just the model's shipped
        columns. `events` (e.g. ["[Clock].EndOfDay"]) sets WHEN the report fires — this is how
        you turn a harvest-only report into a DAILY time series. A per-layer soil array like
        '[Soil].SoilWater.SWmm' expands to one column per layer (swmm(1), swmm(2), …)."""
        return primitives.add_output(
            session_id, _coerce_json(variables), report_name, _coerce_json(events)
        ).to_dict()

    @mcp.tool(annotations=READ_NET)
    def run_model(
        session_id: str, factors: Union[list, str, None] = None, permutation: bool = True,
    ) -> dict:
        """Run the loaded model. Returns ONLY a manifest of the result tables (names, row
        counts, columns) — never the data. Read it deliberately with read_output. Fail-closed:
        an engine error returns ok=False with the reason. Pass `factors` to run a FACTORIAL:
        a list like [{"name": "N", "path": "[Fertilise at sowing].Script.Amount",
        "values": [0, 75, 150]}, ...] (or {"name": ..., "spec": "[Node].Prop = a, b"}). Every
        factor is crossed and each result table gains a column per factor, so
        read_output(mode='aggregate', group_by=['N']) compares treatments."""
        return primitives.run_model(
            session_id, factors=_coerce_json(factors), permutation=permutation
        ).to_dict()

    @mcp.tool(annotations=READ)
    def read_output(
        session_id: str, table: str = "Report", select: Union[list, str, None] = None,
        mode: str = "summary", group_by: Union[list, str, None] = None,
        agg: Union[dict, str, None] = None, resample: str = "none",
        limit: int = 200, offset: int = 0, to_file: Optional[str] = None,
    ) -> dict:
        """Read results from the last run — summarise by default, opt into detail. mode=
        'summary' (per-column stats over all rows, default), 'rows' (paginated raw rows),
        'timeseries' (resample by a date column), or 'aggregate' (group_by + agg). `select`
        picks columns. `to_file` (a .csv path) writes the full selected columns to disk
        instead — for results too big to return inline. Bounded, honest about what's elided."""
        return primitives.read_output(
            session_id, table=table, select=_coerce_json(select), mode=mode,
            group_by=_coerce_json(group_by), agg=_coerce_json(agg), resample=resample,
            limit=limit, offset=offset, to_file=to_file,
        ).to_dict()

    @mcp.tool(annotations=READ_NET)
    def set_weather(
        session_id: str, mode: str = "point", lat: Optional[float] = None,
        lon: Optional[float] = None, start: Optional[int] = None,
        end: Optional[int] = None, met_path: Optional[str] = None,
    ) -> dict:
        """Attach climate to the loaded model. mode='point' downloads daily NASA POWER data for
        lat/lon; mode='met_file' attaches your own .met file. For a point, give both start and
        end years (the Clock is then set to that span) or neither (the model's Clock years are
        downloaded and the Clock is left alone)."""
        return primitives.set_weather(
            session_id, mode=mode, lat=lat, lon=lon, start=start, end=end, met_path=met_path
        ).to_dict()

    @mcp.tool(annotations=READ_NET)
    def set_soil(session_id: str, lat: float, lon: float) -> dict:
        """Attach a soil profile for lat/lon from ISRIC SoilGrids (a 250 m global grid) to the
        loaded model. Six layers to 1 m, the depth SoilGrids covers."""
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

    @mcp.tool(annotations=READ)
    def list_variables(session_id: str, node_path: str) -> dict:
        """List the reportable member names under a node (the real names like LAI, SWmm) so you
        build add_output expressions without guessing. Get node_path from inspect; then use
        names like '[Maize].Leaf.LAI'. Some members are sub-nodes — inspect them deeper."""
        return primitives.list_variables(session_id, node_path).to_dict()

    @mcp.tool(annotations=READ_NET)
    def run_points(
        source: str, points: Union[list, str], variable: str = "Yield", agg: str = "mean",
        source_type: str = "example", start: Optional[int] = None, end: Optional[int] = None,
        with_soil: bool = True, report_name: Optional[str] = None,
    ) -> dict:
        """Run a base model at MANY georeferenced points and return ONE metric per point — a
        mappable table for a choropleth / site map. points = [{"label": "Ames", "lat": 42.0,
        "lon": -93.6}, …]. Each point is reloaded fresh, gets NASA POWER weather for start-end
        (both or neither; neither = the base model's Clock years) and a SoilGrids soil for that
        point (soil_ok/soil_error say if it fell back to the base soil), runs, and its
        `variable` column (must be one the base model reports,
        e.g. 'Yield') is reduced by `agg` (mean/median/min/max/sum/last). Fail-closes PER POINT.
        APSIM is a point model, so this is many site runs, not native spatial output; ~10–30 s
        per point (network-bound). Render the map from the returned table."""
        return primitives.run_points(
            source, _coerce_json(points), variable=variable, agg=agg, source_type=source_type,
            start=start, end=end, with_soil=with_soil, report_name=report_name,
        ).to_dict()

    return mcp


def _warm_engine() -> None:
    """Load the engine ONCE on the MAIN thread at startup, so the first tool call doesn't pay
    a cold apsimNGpy/CLR init inside FastMCP's async request handler — where it blocks the
    event loop and the response never gets sent (the same import on a plain thread is fine;
    inside the running loop it wedges the call past the client's timeout). ``ensure_engine``
    disk-gates first (never hangs on a full disk) and pins scratch off the system drive, so a
    missing/low-disk engine just logs and lets the server start — tools then fail-closed per
    call. Skip with APSIM_MCP_NO_WARMUP=1 (e.g. to serve non-engine use faster)."""
    import sys
    import time

    if os.environ.get("APSIM_MCP_NO_WARMUP"):
        return
    try:
        from . import engine

        t = time.time()
        engine.ensure_engine()  # disk-gate + pin scratch + import apsimNGpy (CLR) on main thread
        print(f"[apsim-mcp] engine warmed in {time.time() - t:.1f}s.", file=sys.stderr, flush=True)
    except Exception as e:
        print(f"[apsim-mcp] engine not warmed ({type(e).__name__}: {e}); tools fail-closed "
              "until it is available.", file=sys.stderr, flush=True)


def main() -> None:
    load_dotenv()   # convenience: pick up a local .env if present
    _warm_engine()  # eager main-thread engine load so the first tool call doesn't wedge the loop
    build_server().run()


if __name__ == "__main__":
    main()
