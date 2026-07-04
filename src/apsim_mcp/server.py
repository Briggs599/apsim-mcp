"""FastMCP transport. Thin wrapper: registers the seven tools, no logic here.

The tool layer (apsim_tools) is plain typed Python so it also runs via the
Messages API. fastmcp is imported lazily so the pure tools/tests need no
transport dependency.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from . import apsim_tools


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

    @mcp.tool(annotations=READ_NET)
    def assess_frost_risk(
        crop: str,
        location: str = "Darling Downs, QLD",
        lat: Optional[float] = None,
        lon: Optional[float] = None,
    ) -> dict:
        """CLIMATE-based frost-risk advisory (NOT an APSIM simulation, NOT a damage
        prediction): historical frost frequency in the crop's flowering window. Curated
        for the Darling Downs only; a lat/lon returns applicable=False."""
        return apsim_tools.assess_frost_risk(crop, location, lat=lat, lon=lon).to_dict()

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

    return mcp


def main() -> None:
    load_dotenv()  # convenience: pick up a local .env if present
    build_server().run()


if __name__ == "__main__":
    main()
