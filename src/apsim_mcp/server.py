"""MCP server for apsim-mcp, built on fastmcp 4.

This module only registers tools and resources. The logic lives in primitives.py, which is
plain Python and can be called without MCP.

Imports are absolute so the fastmcp CLI can load this file directly, e.g.
``fastmcp list src/apsim_mcp/server.py:build_server``.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from typing import Annotated, Any, Literal, Optional, Union

import anyio.from_thread
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ResourceError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from fastmcp.utilities.json_schema import compress_schema
from mcp_types import ImageContent, TextContent, ToolAnnotations
from pydantic import Field, TypeAdapter
from typing_extensions import TypedDict

from apsim_mcp import __version__, engine, primitives
from apsim_mcp.history import Comparison, RunList
from apsim_mcp.models import (
    EditResult,
    ExampleList,
    InitialConditionsResult,
    ModelSummary,
    NodeInfo,
    NodeList,
    OutputPage,
    PointsResult,
    RunManifest,
    VariableList,
)
from apsim_mcp.nresponse import NResponseResult

INSTRUCTIONS = """\
apsim-mcp runs APSIM Next Gen crop and farming-systems simulations.

Usual workflow:
1. list_models, then open_model. open_model returns a session_id; pass it to every other tool.
2. inspect the model (or one node by path) and list_variables to find real node paths and names.
3. Change the model with edit, set_weather, set_soil and add_output.
4. run_model (pass factors for a factorial). It returns only a list of result tables.
5. read_output, starting with mode='summary'. Use mode='aggregate' with group_by to compare treatments.
   export_output writes a whole table to a .csv file.
6. save_model to keep the configured model, and close_model when you are done.

Pitfalls:
- Take node paths and property names from inspect and list_variables. Do not guess them.
- edit refuses text for a number, and the wrong number of layer values, at once. Most other
  values are checked only when the model runs, so a bad one shows up as a run_model error.
- With point weather, pass start and end years so the clock matches the weather. A clock outside
  the weather years makes the run fail.
- Report only numbers that a tool returned. A result with ok=false produced nothing.
- set_weather, set_soil and run_points use the network; run_points takes about 10-30 s per site.
  Sessions expire after 30 idle minutes, and only the 8 used last stay open.
"""


# --- tool input shapes -----------------------------------------------------------------
class Factor(TypedDict, total=False):
    """One factor of a factorial run. Give path and values, or a full spec."""

    name: Annotated[str, Field(description="Column name for this factor in the results, e.g. 'N'.")]
    path: Annotated[str, Field(description="Property to vary, as [node name].Property and not the "
                                           "full path. Manager settings need .Script, e.g. "
                                           "'[Fertilise at sowing].Script.Amount'.")]
    values: Annotated[list[Any], Field(description="Levels to try, e.g. [0, 75, 150].")]
    spec: Annotated[str, Field(description="Full APSIM factor spec instead of path and values, "
                                           "e.g. '[Sow].Script.Population = 4, 8'.")]


class Point(TypedDict, total=False):
    """One site for run_points."""

    label: Annotated[str, Field(description="Name for the site, e.g. 'Dalby'.")]
    lat: Annotated[float, Field(description="Latitude in decimal degrees.")]
    lon: Annotated[float, Field(description="Longitude in decimal degrees.")]


# --- tool output shapes that the return annotation cannot give -------------------------
# save_model and close_model return plain dicts, so their schemas are written out here.
_SAVE_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "session_id": {"type": "string"},
        "path": {"type": "string", "description": "The file that was written."},
        "edits": {"type": "array", "items": {"type": "object"}},
        "note": {"type": "string"},
        "error": {"type": "string"},
    },
    "required": ["ok", "session_id"],
}
_PLOT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "session_id": {"type": "string"},
        "kind": {"type": "string"},
        "table": {"type": "string"},
        "y": {"type": ["string", "null"]},
        "x": {"type": ["string", "null"]},
        "group_by": {"type": "array", "items": {"type": "string"}},
        "title": {"type": ["string", "null"]},
        "n_points": {"type": "integer", "description": "Rows plotted."},
        "n_dropped": {"type": "integer",
                      "description": "Rows left out for a missing or infinite value."},
        "groups": {"type": "array", "items": {"type": "object"},
                   "description": "Per-group numbers: n and median, mean or exceedance values."},
        "file": {"type": ["string", "null"], "description": "The file written by to_file."},
        "notes": {"type": "array", "items": {"type": "string"}},
        "error": {"type": ["string", "null"]},
    },
    "required": ["ok", "session_id", "kind", "table"],
}
_STATIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "stations": {"type": "array", "items": {"type": "object"},
                     "description": "[{id, name, lat, lon, state, elevation_m, distance_km?}]"},
        "n_found": {"type": "integer"},
        "notes": {"type": "array", "items": {"type": "string"}},
        "error": {"type": "string"},
    },
    "required": ["ok", "stations"],
}
_SOILS_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "lat": {"type": "number"},
        "lon": {"type": "number"},
        "radius_km": {"type": "number"},
        "soils": {"type": "array", "items": {"type": "object"},
                  "description": "Nearest first: name, distance_km, order, layers, depth, "
                                 "crops and PAWC per crop."},
        "source": {"type": "string"},
        "query": {"type": "string", "description": "The APSoil request that was made."},
        "notes": {"type": "array", "items": {"type": "string"}},
        "error": {"type": "string"},
    },
    "required": ["ok"],
}
_CLOSE_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "closed": {"type": "boolean", "description": "False if the session was already gone."},
        "session_id": {"type": "string"},
        "note": {"type": "string"},
    },
    "required": ["ok", "closed", "session_id"],
}


def _union_schema(*types: Any) -> dict[str, Any]:
    """Output schema for a tool that returns one of several object types. MCP wants an
    object at the root, so this is the anyOf of the types plus type=object."""
    schema = TypeAdapter(Union[types]).json_schema(mode="serialization")  # type: ignore[arg-type]
    return compress_schema({"type": "object", **schema}, prune_titles=True)


# --- tool annotations (hints for clients; see the README for what each tool touches) ---
# Read-only: looks at a session or the example library and changes nothing.
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
# Read-only, but calls the network (NASA POWER weather, SoilGrids soil).
READ_NET = ToolAnnotations(read_only_hint=True, open_world_hint=True)
# Changes the session's scratch copy of the model. Never touches your files.
CHANGE = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                         idempotent_hint=False, open_world_hint=False)
# Replaces the session's weather or soil with data fetched from the network.
FETCH = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                        idempotent_hint=True, open_world_hint=True)
# Runs the model and replaces the session's previous results.
RUN = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                      idempotent_hint=True, open_world_hint=False)
# Writes a new file. Refuses to replace an existing one unless asked (overwrite=True).
EXPORT = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                         idempotent_hint=False, open_world_hint=False)
# Overwrites a file on disk or throws away session state.
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                              idempotent_hint=True, open_world_hint=False)


def _as_list(v: Union[list[str], str, None]) -> Optional[list[str]]:
    """A column or event list may come as one plain string, e.g. select="Yield". Wrap it, so
    it is never read one character at a time."""
    return [v] if isinstance(v, str) else v


def _coerce_json(v: Any) -> Any:
    """Some MCP clients send list and dict arguments as JSON strings (seen for factors,
    select, group_by, agg, events). Parse a string back into JSON. Non-strings pass through,
    an empty string becomes None, and a string that is not JSON passes through unchanged so
    the tool can reject it with a clear reason."""
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except Exception:
            return v
    return v


def _allows(schema: dict[str, Any], kinds: set[str], defs: dict[str, Any]) -> bool:
    """True if a JSON schema accepts any of the JSON types in ``kinds``."""
    if "$ref" in schema:
        target = defs.get(schema["$ref"].rsplit("/", 1)[-1], {})
        return _allows(target, kinds, defs)
    t = schema.get("type")
    if isinstance(t, str) and t in kinds:
        return True
    if isinstance(t, list) and kinds.intersection(t):
        return True
    return any(_allows(s, kinds, defs) for s in schema.get("anyOf", []) + schema.get("oneOf", []))


def _coerce_args(args: dict[str, Any], input_schema: dict[str, Any]) -> dict[str, Any]:
    """Apply _coerce_json to string arguments whose parameter takes a list or an object.
    Other string arguments (node paths, expressions) are left alone. A null for an optional
    argument that can't be null is dropped, so the default applies. A whole number for a text
    argument (run_id=2) becomes text."""
    props = input_schema.get("properties", {})
    defs = input_schema.get("$defs", {})
    required = input_schema.get("required", [])
    out = dict(args)
    for key, value in args.items():
        prop = props.get(key)
        if prop is None:
            continue
        if value is None and key not in required and not _allows(prop, {"null"}, defs):
            del out[key]
            continue
        if (isinstance(value, int) and not isinstance(value, bool)
                and _allows(prop, {"string"}, defs)
                and not _allows(prop, {"integer", "number"}, defs)):
            out[key] = str(value)
            continue
        if not isinstance(value, str):
            continue
        if not _allows(prop, {"array", "object"}, defs):
            continue
        parsed = _coerce_json(value)
        if isinstance(parsed, (list, dict)):
            out[key] = parsed
        elif parsed is None and _allows(prop, {"null"}, defs):
            out[key] = None
    return out


class ToolCallMiddleware(Middleware):
    """Two fixes applied to every tool call.

    1. Before the call: JSON-string arguments for list or object parameters are parsed, so
       the typed signatures still accept clients that send '[...]' as a string. Nulls and
       whole numbers are handled too (see _coerce_args).
    2. After the call: a result with ok=false is flagged as an MCP tool error (isError), so
       clients treat it as a failure. The structured body is unchanged.
    """

    def __init__(self, server: FastMCP) -> None:
        self._server = server

    async def on_call_tool(self, context: MiddlewareContext, call_next: Any) -> Any:
        msg = context.message
        tool = await self._server.get_tool(msg.name)
        if tool is not None and msg.arguments:
            args = _coerce_args(msg.arguments, tool.parameters)
            context = context.copy(message=msg.model_copy(update={"arguments": args}))
        result = await call_next(context)
        body = getattr(result, "structured_content", None)
        if isinstance(body, dict) and body.get("ok") is False and not result.is_error:
            result = ToolResult(content=result.content, structured_content=body,
                                meta=result.meta, is_error=True)
        return result


def _progress(ctx: Context) -> engine.ProgressFn:
    """A progress callback for the primitives. Tools run in a worker thread, so the async
    report_progress is called back on the event loop. Clients only get these updates if
    they asked for progress on the call."""

    def send(done: int, total: int, message: str) -> None:
        anyio.from_thread.run(ctx.report_progress, done, total, message)

    return send


def _dotenv_candidates() -> list[str]:
    """Where to look for .env: the folder the server was started in, then the project
    root (the plugin starts the server with `uv run --project <root>`, which does not
    change the cwd). The project root is only used when it holds pyproject.toml."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    out = [os.path.join(engine.LAUNCH_CWD, ".env")]
    if os.path.isfile(os.path.join(root, "pyproject.toml")):
        out.append(os.path.join(root, ".env"))
    return out


def _parse_dotenv_line(line: str) -> Optional[tuple[str, str]]:
    """``KEY=value`` -> (key, value), or None for blanks and comments. Accepts a leading
    ``export``, quoted values, and ``KEY=value  # note`` (the comment is dropped)."""
    line = line.strip()
    if line.startswith("export "):
        line = line[len("export "):].lstrip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    key, raw = line.split("=", 1)
    key, val = key.strip(), raw.strip()
    if not key:
        return None
    if val[:1] in ("'", '"'):
        end = val.find(val[0], 1)
        val = val[1:end] if end != -1 else val[1:]
    else:
        val = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    return key, val


def load_dotenv(path: Optional[str] = None) -> None:
    """Best-effort: load KEY=VALUE lines from .env into os.environ (no third-party
    dependency). Existing env vars win, and the first file found wins over later ones.
    A missing file is a no-op. With no ``path``, looks in the launch folder and then the
    project root. Reads files saved with a BOM (Windows Notepad)."""
    seen: set[str] = set()
    for p in [path] if path else _dotenv_candidates():
        real = os.path.realpath(p)
        if real in seen or not os.path.isfile(p):
            continue
        seen.add(real)
        try:
            with open(p, encoding="utf-8-sig") as fh:
                lines = fh.readlines()
        except (OSError, UnicodeError) as e:
            print(f"apsim-mcp: skipped {p}, which could not be read ({type(e).__name__}). Save "
                  "it as UTF-8 text.", file=sys.stderr)
            continue
        for line in lines:
            kv = _parse_dotenv_line(line)
            if kv:
                os.environ.setdefault(*kv)


def build_server() -> FastMCP:
    """Construct the FastMCP server with every tool and resource registered."""
    mcp = FastMCP(
        "apsim-mcp",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/Briggs599/apsim-mcp",
    )
    mcp.add_middleware(ToolCallMiddleware(mcp))

    # Annotations follow what each tool really does. edit and add_output were marked
    # read-only before; they change the session's model. (First reported in the
    # Mage4564/apsim-mcp fork, their B11.)

    @mcp.tool(title="List example models", annotations=READ)
    def list_models(filter: Optional[str] = None) -> ExampleList:
        """List the bundled APSIM models you can open: crops, pastures, trees, soil-only
        simulations and more. Start here.

        Args:
            filter: Case-insensitive text to match in the model name, e.g. 'wheat'.
        """
        return primitives.list_models(filter)

    @mcp.tool(title="Open a model", annotations=CHANGE)
    def open_model(
        source: str, source_type: Literal["example", "path"] = "example",
    ) -> ModelSummary:
        """Load an APSIM model into a new session and return its structure (node paths,
        simulations, reports, plants). The model is copied to a scratch folder, so your
        file is never changed.

        Args:
            source: A bundled example name from list_models (e.g. 'Wheat'), or a path to a
                .apsimx file.
            source_type: 'example' for a bundled name, 'path' for a .apsimx file.
        """
        return primitives.open_model(source, source_type)

    @mcp.tool(
        title="Inspect a model", annotations=READ,
        output_schema=_union_schema(ModelSummary, NodeInfo, NodeList),
    )
    def inspect(
        session_id: str, path: Optional[str] = None, node_type: Optional[str] = None,
    ) -> Union[ModelSummary, NodeInfo, NodeList]:
        """Look at the loaded model. With no path or node_type: the whole structure. With
        path: that node's editable parameters and current values. With node_type: the names
        of every node of that APSIM type, to find valid cultivars, managers or reports.
        Give path or node_type, not both.

        Args:
            session_id: The id from open_model.
            path: A node path from the structure, e.g. '.Simulations.Simulation.Clock'.
            node_type: An APSIM class name, e.g. 'Models.PMF.Cultivar' or 'Models.Manager'.
        """
        return primitives.inspect(session_id, path=path, node_type=node_type)

    @mcp.tool(title="Edit a model node", annotations=CHANGE)
    def edit(
        session_id: str, node_path: str, changes: dict[str, Any], replace: bool = False,
    ) -> EditResult:
        """Set properties on one node: a manager parameter, a soil layer array, the clock,
        the weather file. Each change is added to the session's edit log. Text for a
        number, and the wrong number of layer values, are refused at once. Most other values are
        checked only when the model runs, so a bad one shows up as a run_model error.

        Args:
            session_id: The id from open_model.
            node_path: The node's path from inspect.
            changes: Property names and new values, e.g. {"Start": "1990-01-01"}.
            replace: Clear an array property (e.g. a report's VariableNames) before setting
                it, instead of appending to it.
        """
        # A list inside changes may come as JSON text too. Other text is left alone.
        changes = {k: p if isinstance(p := _coerce_json(v), list) else v
                   for k, v in changes.items()}
        return primitives.edit(session_id, node_path, changes, replace=replace)

    @mcp.tool(title="Add report outputs", annotations=CHANGE)
    def add_output(
        session_id: str, variables: Union[list[str], str], report_name: str = "Report",
        events: Union[list[str], str, None] = None,
    ) -> EditResult:
        """Add variables to a report so the next run outputs them. Any APSIM reporting
        expression works, e.g. '[Soil].SoilWater.Drainage as drainage'. A per-layer soil
        array such as '[Soil].SoilWater.SWmm' becomes one column per layer.

        Args:
            session_id: The id from open_model.
            variables: One expression or a list of them. Find names with list_variables.
            report_name: The report to add to.
            events: When the report writes a row, e.g. ["[Clock].EndOfDay"] for a daily
                time series instead of one row per harvest.
        """
        return primitives.add_output(session_id, variables, report_name, _as_list(events))

    @mcp.tool(title="Run the model", annotations=RUN)
    def run_model(
        session_id: str, ctx: Context, factors: Optional[list[Factor]] = None,
        permutation: bool = True,
    ) -> RunManifest:
        """Run the loaded model. Returns only a list of the result tables (names, row counts,
        columns), never the data; read it with read_output. If the engine fails you get
        ok=false and the reason.

        With factors, runs a factorial: every factor is crossed with the others and each
        result table gets a column per factor. Then use read_output(mode='aggregate',
        group_by=['N']) to compare treatments. Progress is reported per stage.

        Args:
            session_id: The id from open_model.
            factors: Factors to cross, e.g. [{"name": "N", "path":
                "[Fertilise at sowing].Script.Amount", "values": [0, 75, 150]}].
                At most 4 factors and 64 treatments.
            permutation: Cross every level of every factor (True), or change one factor at a
                time with the others left at the model's own values (False). To compare fixed
                packages of settings, edit and run each package instead.
        """
        return primitives.run_model(
            session_id, factors=factors, permutation=permutation, on_progress=_progress(ctx))

    @mcp.tool(title="Read results", annotations=READ)
    def read_output(
        session_id: str, table: str = "Report", select: Union[list[str], str, None] = None,
        mode: Literal["summary", "rows", "timeseries", "aggregate"] = "summary",
        group_by: Union[list[str], str, None] = None,
        agg: Union[dict[str, str], str, None] = None,
        resample: Literal["none", "daily", "monthly", "yearly", "seasonal"] = "none",
        limit: int = 200, offset: int = 0, run_id: Optional[str] = None,
    ) -> OutputPage:
        """Read results from the last run. Start with the summary. The reply always says
        what was left out (columns, rows). To save a whole table to a file, use
        export_output.

        Args:
            session_id: The id from open_model.
            table: A table name from run_model's result.
            select: Columns to return, e.g. ["Yield", "N"] or "Yield". Default: all.
            mode: 'summary' (stats per column), 'rows' (raw rows, paged),
                'timeseries' (rows resampled by the date column) or 'aggregate'
                (group_by plus agg).
            group_by: Columns to group by, e.g. ["N"] or "N". In aggregate mode, required.
                In summary and timeseries modes, a table with several simulations or
                factorial treatments is split by them automatically; pass [] to pool all
                rows.
            agg: Column to function, e.g. {"Yield": "mean"}, or one function name for every
                numeric column: mean, sum, min, max, median, count, std or var (sample
                variance). Works in aggregate mode and, per period, in timeseries mode, where
                the default is the mean. Use sum for rain, drainage or runoff.
            resample: Period for timeseries mode. Each value is a mean unless agg says otherwise.
                'none' gives the raw rows. 'seasonal' means calendar quarters.
            limit: Rows per page (max 1000).
            offset: First row of the page.
            run_id: Read an older run of this session (see list_runs), e.g. 'run1' or
                'previous'. Default: the latest run.
        """
        return primitives.read_output(
            session_id, table=table, select=_as_list(select), mode=mode,
            group_by=_as_list(group_by), agg=agg,
            resample=resample, limit=limit, offset=offset, run_id=run_id,
        )

    @mcp.tool(title="Plot results", annotations=EXPORT, output_schema=_PLOT_SCHEMA)
    def plot_output(
        session_id: str, kind: Literal["line", "box", "scatter", "bar", "cdf"], y: str,
        x: Optional[str] = None, group_by: Union[list[str], str, None] = None,
        table: str = "Report", title: Optional[str] = None, to_file: Optional[str] = None,
        overwrite: bool = False, run_id: Optional[str] = None,
    ) -> ToolResult:
        """Draw a chart of results from the last run and show it in the chat as an image.
        Use this instead of writing chart code or SVG by hand. Returns the PNG and a short
        text summary (points, groups, per-group median or mean), so you can quote numbers
        without reading them off the image. Rows with a missing or infinite value are left
        out and counted. At most 40 groups; number-like levels ("0", "80") sort by value.

        Kinds:
        - 'line': y over x, one line per group. x defaults to the date column (Clock.Today),
          so a daily report gives a time series, e.g. soil water by N rate.
        - 'box': spread of y in each group, median marked. Best for factorials, e.g.
          kind='box', y='Yield', group_by='N'.
        - 'scatter': y against x (x required).
        - 'bar': mean of y in each group.
        - 'cdf': chance of exceeding each y value, one curve per group (yield exceedance).

        Args:
            session_id: The id from open_model.
            kind: 'line', 'box', 'scatter', 'bar' or 'cdf'.
            y: A numeric column from run_model's manifest, e.g. 'Yield'.
            x: The x column for 'line' and 'scatter'. Default for 'line': the date column.
            group_by: One column or a list, e.g. 'N' or ["N", "Cultivar"].
            table: A table name from run_model's result.
            title: Chart title. Default: made from y and group_by.
            to_file: Also save the chart to this .png or .svg path. If
                APSIM_MCP_UPLOAD_DIR is set, the path must be inside it.
            overwrite: Replace to_file if it already exists.
            run_id: Plot an older run of this session (see list_runs). Default: the latest.
        """
        res = primitives.plot_output(
            session_id, kind=kind, y=y, x=x, group_by=group_by, table=table, title=title,
            to_file=to_file, overwrite=overwrite, run_id=run_id,
        )
        content: list[Any] = [TextContent(type="text", text=res.summary_text())]
        if res.ok:
            content.append(ImageContent(type="image", mimeType="image/png",
                                        data=base64.b64encode(res.image).decode("ascii")))
        return ToolResult(content=content, structured_content=res.to_dict())

    @mcp.tool(title="List stored runs", annotations=READ)
    def list_runs(session_id: str) -> RunList:
        """List the runs stored in this session, oldest first: run_id, time, factors, tables
        with row counts, and the edits made since the previous run. Use the run ids with
        read_output(run_id=...), plot_output(run_id=...) or compare_runs. A session keeps
        its last 20 runs.

        Args:
            session_id: The id from open_model.
        """
        return primitives.list_runs(session_id)

    @mcp.tool(title="Compare two runs", annotations=READ)
    def compare_runs(
        session_id: str, run_a: str, run_b: str, variable: str, table: str = "Report",
        by: Union[list[str], str, None] = None,
        agg: Literal["mean", "median", "sum", "min", "max", "first", "last"] = "mean",
    ) -> Comparison:
        """Compare one output variable between two runs of this session, e.g. a baseline and
        a run with a later sowing date. Returns one row per group with a, b, diff (b - a) and
        pct_change, plus stats (mean_a, mean_b, mean_diff, median_diff, n_b_greater,
        n_b_less) and the edits that differ between the two runs. At most 100 rows; the
        stats cover every matched group.

        Args:
            session_id: The id from open_model.
            run_a: The baseline run: 'S1-run2', 'run2', '2', 'latest' or 'previous'.
            run_b: The run to compare with run_a.
            variable: The output column to compare, e.g. 'Yield'.
            table: A table name from run_model's result.
            by: Columns to match rows on, e.g. ["year"] or "N". Default: the factor columns
                both runs share, plus the year (from a year column or a date such as
                Clock.Today). These are calendar years: if the change moves harvest across
                1 January, the same year is a different season in each run.
            agg: How to reduce each group in each run before matching.
        """
        return primitives.compare_runs(
            session_id, run_a, run_b, variable, table=table, by=_as_list(by), agg=agg)

    @mcp.tool(title="Export results to CSV", annotations=EXPORT)
    def export_output(
        session_id: str, path: str, table: str = "Report",
        select: Union[list[str], str, None] = None, overwrite: bool = False,
    ) -> OutputPage:
        """Write every row of a result table to a .csv file, for results too big to read
        inline. Will not replace an existing file unless overwrite is true. If
        APSIM_MCP_UPLOAD_DIR is set, the path must be inside it.

        Args:
            session_id: The id from open_model.
            path: Where to write the .csv file.
            table: A table name from run_model's result.
            select: Columns to write, as a list or one name. Default: all.
            overwrite: Replace the file if it already exists.
        """
        return primitives.export_output(
            session_id, path, table=table, select=_as_list(select), overwrite=overwrite)

    @mcp.tool(title="Attach weather", annotations=FETCH)
    def set_weather(
        session_id: str, mode: Literal["point", "met_file"] = "point",
        lat: Optional[float] = None, lon: Optional[float] = None,
        start: Optional[int] = None, end: Optional[int] = None,
        met_path: Optional[str] = None,
        source: Literal["nasa", "silo", "daymet", "era5", "chirps"] = "nasa",
        station: Union[str, int, None] = None,
    ) -> EditResult:
        """Attach weather to the loaded model: daily NASA POWER data for a point, or your own
        .met file. For a point, give both start and end years (every Clock is then set to
        1 Jan start to 31 Dec end) or neither (the model's Clock years are downloaded and the
        Clock is left alone). NASA POWER has solar radiation from 1984, so a Clock that starts
        earlier needs explicit years. The download goes to the session's scratch folder.

        For Australian sites use source='silo': SILO is the Queensland Government's climate
        record (daily from 1889, about 5 km grid) and the usual choice for Australian APSIM
        work. With lat/lon it uses the grid cell; with station (a BoM number, e.g. 41023 for
        Dalby) it uses that station's record. With no years it takes the last 30 complete
        years, and every Clock is set to the dates in the file. Needs SILO_EMAIL set on the
        server.

        For the United States, Canada, Mexico, Hawaii and Puerto Rico use source='daymet':
        Daymet (NASA ORNL DAAC) is daily weather on a 1 km grid from 1980, no key needed.
        With no years it takes the last 30 full years, and every Clock is set to the dates
        in the file.

        For Europe and anywhere else not named here, source='era5' uses ERA5, the
        Copernicus reanalysis, through Open-Meteo: daily from 1940 on a grid of about
        10-25 km, finer than NASA POWER. No key for non-commercial use; commercial use needs
        OPEN_METEO_API_KEY. With no years it takes the last 30 full years, and every Clock is
        set to the dates in the file.

        For Africa, Latin America and South and Southeast Asia (50 S to 50 N), source='chirps'
        takes rain from CHIRPS (satellite plus gauges, about 5 km, the usual rain record for
        African cropping) and temperature and radiation from NASA POWER. From 1984, no key.
        With no years it takes the last 30 full years CHIRPS has, and every Clock is set to
        the dates in the file.

        Args:
            session_id: The id from open_model.
            mode: 'point' to download data for a place, 'met_file' to use a .met file.
            lat: Latitude for mode='point'.
            lon: Longitude for mode='point'.
            start: First year, for mode='point'. For NASA POWER, 1984 or later. Give start and
                end, or neither.
            end: Last year, for mode='point'.
            met_path: Path to a .met file for mode='met_file'.
            source: 'nasa' (NASA POWER, worldwide), 'silo' (SILO, Australia only),
                'daymet' (Daymet, North America, Hawaii and Puerto Rico), 'era5' (ERA5 via
                Open-Meteo, worldwide, from 1940) or 'chirps' (CHIRPS rain + NASA POWER,
                50 S to 50 N, from 1984).
            station: A SILO station number, e.g. 41023. Implies source='silo'. Find one with
                find_weather_stations.
        """
        return primitives.set_weather(
            session_id, mode=mode, lat=lat, lon=lon, start=start, end=end, met_path=met_path,
            source=source, station=station)

    @mcp.tool(title="Find weather stations", annotations=READ_NET,
              output_schema=_STATIONS_SCHEMA)
    def find_weather_stations(
        query: Union[str, int, None] = None, lat: Optional[float] = None,
        lon: Optional[float] = None, limit: int = 10,
    ) -> dict:
        """Find Australian weather stations in SILO (Bureau of Meteorology sites). Pass a
        station's id to set_weather(station=...). No SILO_EMAIL needed.

        Args:
            query: A name to search, e.g. 'Dalby' (SILO uses up to 10 characters), or a
                station number, which lists stations within 50 km of it.
            lat: Latitude. With lon alone, lists the nearest stations with distance_km;
                with query, sorts the matches by distance.
            lon: Longitude.
            limit: How many stations to return (1-100).
        """
        return primitives.find_weather_stations(query=query, lat=lat, lon=lon, limit=limit)

    @mcp.tool(title="Attach soil", annotations=FETCH)
    def set_soil(
        session_id: str, lat: Optional[float] = None, lon: Optional[float] = None,
        source: Literal["isric", "apsoil", "ssurgo"] = "isric", soil_name: Optional[str] = None,
        fraction_full: Optional[float] = None,
    ) -> EditResult:
        """Replace the loaded model's soil.

        source='isric' (default): ISRIC SoilGrids at lat/lon, a 250 m global grid. Six
        layers to 1 m, the depth SoilGrids covers, with generic crop values.
        source='apsoil': a soil characterised in the field, from APSoil (mostly Australia),
        with measured crop lower limits. Pass soil_name (a full name from find_soils) or
        lat/lon for the nearest soil within 30 km. Fails, and changes nothing, if the soil
        has no LL/KL/XF for a crop the model grows.
        source='ssurgo': the US soil survey (USDA NRCS SSURGO) at lat/lon, the map unit's
        main component unless soil_name names another, layered down to 2 m with generic crop
        values. US and territories only.

        Call this before set_initial_conditions, because a new soil rewrites the starting water.
        'apsoil' and 'ssurgo' keep the model's overall fraction full, spread evenly over the
        new layers, unless you pass fraction_full.
        'isric' replaces the starting water and the starting N.

        Args:
            session_id: The id from open_model.
            lat: Latitude in decimal degrees.
            lon: Longitude in decimal degrees.
            source: 'isric' (SoilGrids), 'apsoil' (APSoil) or 'ssurgo' (US soil survey).
            soil_name: For source='apsoil', a full soil name from find_soils. For
                source='ssurgo', a component (soil series) name in the map unit at lat/lon.
            fraction_full: For source='apsoil' or 'ssurgo', starting water from 0 (LL15)
                to 1 (DUL).
        """
        return primitives.set_soil(
            session_id, lat=lat, lon=lon, source=source, soil_name=soil_name,
            fraction_full=fraction_full,
        )

    @mcp.tool(title="Find APSoil soils", annotations=READ_NET, output_schema=_SOILS_SCHEMA)
    def find_soils(lat: float, lon: float, radius_km: float = 30, limit: int = 10) -> dict:
        """List APSoil soils near a point, closest first: full name, distance (km), soil
        order, layers, depth, the crops each has LL/KL/XF for, and PAWC (mm) per crop. Use
        it before set_soil(source='apsoil', soil_name=...) to pick a soil. No session needed.

        Args:
            lat: Latitude in decimal degrees.
            lon: Longitude in decimal degrees.
            radius_km: How far to search.
            limit: How many soils to return (at most 50).
        """
        return primitives.find_soils(lat, lon, radius_km=radius_km, limit=limit)

    @mcp.tool(title="Set starting soil water and N", annotations=CHANGE)
    def set_initial_conditions(
        session_id: str, water_fraction_full: Optional[float] = None,
        water_mm: Optional[float] = None, nitrate_kg_ha: Optional[float] = None,
        ammonium_kg_ha: Optional[float] = None, depth_cm: Optional[float] = None,
        filled_from: Literal["top", "evenly"] = "top",
    ) -> InitialConditionsResult:
        """Set the soil's starting water and mineral N from what a grower knows at sowing,
        instead of editing per-layer arrays by hand. Writes Water.InitialValues and the
        NO3/NH4 InitialValues of every soil in the model, logs them as edits, and returns the
        per-layer values with total mm PAW and kg N/ha. Nothing is written if a value is out
        of range. These are start values: APSIM applies them once, on the Clock start date,
        not again each season in a multi-year run.

        Args:
            session_id: The id from open_model.
            water_fraction_full: 0-1 of plant available water capacity, e.g. 0.6 for "60%
                full". Use this or water_mm, not both.
            water_mm: mm of plant available water above LL15, up to the soil's capacity.
            nitrate_kg_ha: Nitrate N in kg N/ha, e.g. 80 from a soil test.
            ammonium_kg_ha: Ammonium N in kg N/ha.
            depth_cm: Limit every change in this call, water and N alike, to the top of the
                profile, e.g. 90 for a 0-90 cm soil test. Deeper layers keep their values.
                Use two calls when water and N go to different depths. Default: the whole
                profile.
            filled_from: 'top' fills layers to DUL from the surface down; 'evenly' gives
                every layer the same fraction.
        """
        return primitives.set_initial_conditions(
            session_id, water_fraction_full=water_fraction_full, water_mm=water_mm,
            nitrate_kg_ha=nitrate_kg_ha, ammonium_kg_ha=ammonium_kg_ha, depth_cm=depth_cm,
            filled_from=filled_from,
        )

    @mcp.tool(title="Save model to file", annotations=DESTRUCTIVE, output_schema=_SAVE_SCHEMA)
    def save_model(session_id: str, path: str) -> dict:
        """Write the current model, with every edit applied, to a .apsimx file you can
        reopen or share. Overwrites an existing file. If APSIM_MCP_UPLOAD_DIR is set, the
        path must be inside it.

        Args:
            session_id: The id from open_model.
            path: Where to write the .apsimx file.
        """
        return primitives.save_model(session_id, path)

    @mcp.tool(title="Close a session", annotations=DESTRUCTIVE, output_schema=_CLOSE_SCHEMA)
    def close_model(session_id: str) -> dict:
        """Close a session and delete its scratch files. Unsaved edits are lost. Closing a
        closed session is fine.

        Args:
            session_id: The id from open_model.
        """
        return primitives.close_model(session_id)

    @mcp.tool(title="List reportable variables", annotations=READ)
    def list_variables(session_id: str, node_path: str) -> VariableList:
        """List the variable names under a node (e.g. LAI, SWmm) so you can build
        add_output expressions from real names, e.g. '[Wheat].Leaf.LAI'. Some names are
        child nodes; inspect those to go a level deeper.

        Args:
            session_id: The id from open_model.
            node_path: A node path from inspect, e.g. '.Simulations.Simulation.Field.Wheat.Leaf'.
        """
        return primitives.list_variables(session_id, node_path)

    @mcp.tool(title="N rate response", annotations=READ)
    def n_response(
        session_id: str, rate_column: str = "N", yield_column: str = "Yield",
        table: str = "Report", grain_price: Optional[float] = None,
        n_price: Optional[float] = None, by: Union[list[str], str, None] = None,
    ) -> NResponseResult:
        """Answer "how much N should I put on?" from a factorial run over N rates (run_model
        with an N factor over several seasons first). Fits linear-plateau and
        quadratic-plateau curves per season and pooled, uses the better fit each time, and
        returns the agronomic optimum (the rate where yield levels off). With grain_price and n_price it also gives the
        economic optimum N rate (EONR) and margin per rate (grain income minus N cost).
        Never make prices up; ask the user. Per rate it gives P10/P50/P90 yield and margin
        across seasons and the share of seasons where the next rate step paid. Each group
        has a ready `text` table; pass on the `caveats` with the numbers.

        Args:
            session_id: The id from open_model.
            rate_column: The N factor's column name.
            yield_column: The yield column, in kg/ha.
            table: A table name from run_model's result.
            grain_price: Grain price in $/t.
            n_price: N price in $/kg N (not $/kg of product).
            by: Run the analysis separately for each value of another column, e.g. a
                cultivar factor. A list or one name; at most 12 groups.
        """
        return primitives.n_response(
            session_id, rate_column=rate_column, yield_column=yield_column, table=table,
            grain_price=grain_price, n_price=n_price, by=_as_list(by),
        )

    @mcp.tool(title="Run at many sites", annotations=READ_NET)
    def run_points(
        source: str, points: list[Point], ctx: Context, variable: str = "Yield",
        agg: Literal["mean", "median", "min", "max", "sum", "last"] = "mean",
        source_type: Literal["example", "path"] = "example",
        start: Optional[int] = None, end: Optional[int] = None,
        with_soil: bool = True, report_name: Optional[str] = None,
        weather_source: Literal["nasa", "silo", "daymet", "era5", "chirps"] = "nasa",
    ) -> PointsResult:
        """Run one base model at many sites and return one number per site, ready to map.
        Each site gets a fresh copy of the model, daily weather for start-end from
        weather_source and, if with_soil, a SoilGrids soil. Give both years or neither.
        Neither means the base model's Clock years for NASA POWER, and the last 30 full
        years for the other sources. soil_ok and soil_error say when a site fell back to
        the base soil, and weather_notes what was filled in. A site that fails gets ok=false and does not stop the others.
        APSIM is a point model, so this is many separate runs. Expect 10-30 s per site;
        progress is reported per site. Does not use or change any session.

        Args:
            source: A bundled example name or a .apsimx path.
            points: Up to 60 sites, e.g. [{"label": "Dalby", "lat": -27.18, "lon": 151.26}].
            variable: A column the base model already reports, e.g. 'Yield'.
            agg: How to reduce each site's rows to one number.
            source_type: 'example' or 'path'.
            start: First weather year, 1984 or later for NASA POWER. Give start and end, or neither.
            end: Last weather year.
            with_soil: Fetch SoilGrids soil for each site (default true).
            report_name: The report table to read. Default: the first table.
            weather_source: 'nasa' (NASA POWER), 'silo' (SILO grid, Australian sites
                only; needs SILO_EMAIL on the server), 'daymet' (Daymet 1 km grid, North
                America), 'era5' (ERA5 via Open-Meteo, worldwide; its free limit is about 16
                sites an hour at 30 years each, and more with fewer years) or 'chirps' (CHIRPS
                rain + NASA POWER, 50 S to 50 N).
        """
        return primitives.run_points(
            source, points, variable=variable, agg=agg, source_type=source_type,
            start=start, end=end, with_soil=with_soil, report_name=report_name,
            on_progress=_progress(ctx), weather_source=weather_source,
        )

    # --- resources (read-only) -----------------------------------------------------------
    @mcp.resource("apsim://examples", title="Example models", mime_type="application/json")
    def examples() -> dict:
        """The bundled APSIM example models, as list_models returns them."""
        return primitives.list_models().to_dict()

    @mcp.resource("apsim://sessions/{session_id}/edits", title="Session edit log",
                  mime_type="application/json")
    def session_edits(session_id: str) -> dict:
        """The source model and every edit applied in a session so far."""
        log = primitives.edit_log(session_id)
        if not log["ok"]:
            raise ResourceError(log["error"])
        return log

    from .prompts import register_prompts  # step-by-step study plans (MCP prompts)
    register_prompts(mcp)

    return mcp


def _warm_engine() -> None:
    """Load the engine once on the main thread at startup. pythonnet starts the .NET runtime
    most reliably there, and the first tool call then doesn't pay the cold start (fastmcp 4
    runs sync tools in worker threads). ``ensure_engine`` checks disk space first (it never
    hangs on a full disk) and pins scratch off the system drive, so a missing or low-disk
    engine just logs and lets the server start; tools then fail closed per call. Skip with
    APSIM_MCP_NO_WARMUP=1 (e.g. to serve non-engine use faster)."""
    import time

    if os.environ.get("APSIM_MCP_NO_WARMUP"):
        return
    try:
        t = time.time()
        engine.ensure_engine()  # disk-gate + pin scratch + import apsimNGpy (CLR) on main thread
        print(f"[apsim-mcp] engine warmed in {time.time() - t:.1f}s.", file=sys.stderr, flush=True)
    except Exception as e:
        print(f"[apsim-mcp] engine not warmed ({type(e).__name__}: {e}); tools "
              "that need APSIM will return this error until it is fixed.", file=sys.stderr, flush=True)


def _parse_args(argv: Optional[list[str]] = None):
    import argparse

    parser = argparse.ArgumentParser(
        prog="apsim-mcp",
        description="Run the apsim-mcp server. By default it talks MCP over stdio, which is what "
                    "desktop and command-line AI apps expect.")
    parser.add_argument(
        "--http", action="store_true",
        help="Serve MCP over streamable HTTP instead of stdio, for apps that connect to a URL.")
    parser.add_argument(
        "--host", default="127.0.0.1",
        help="Address to listen on with --http (default 127.0.0.1, this computer only). "
             "The server has no login: don't expose it to a network you don't trust.")
    parser.add_argument("--port", type=int, default=8000,
                        help="Port to listen on with --http (default 8000).")
    parser.add_argument("--path", default="/mcp",
                        help="URL path of the MCP endpoint with --http (default /mcp).")
    parser.add_argument("--allowed-host", action="append", metavar="HOST",
                        help="With --http, also accept requests addressed to this host name, "
                             "such as your tunnel's or this computer's name on your network. "
                             "Repeat for more than one.")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> None:
    args = _parse_args(argv)
    load_dotenv()   # convenience: pick up a local .env if present
    _warm_engine()  # load the engine on the main thread before serving
    server = build_server()
    if args.http:
        # Refuse requests a web page could send to this computer under another host name.
        server.run(transport="http", host=args.host, port=args.port, path=args.path,
                   host_origin_protection=True, allowed_hosts=args.allowed_host)
    else:
        server.run()


if __name__ == "__main__":
    main()
