"""FastMCP transport. Thin wrapper: registers the four tools, no logic here.

The tool layer (apsim_tools) is plain typed Python so it also runs via the
Messages API. fastmcp is imported lazily so the pure tools/tests need no
transport dependency.
"""

from __future__ import annotations

from typing import Any, Optional

from . import apsim_tools


def build_server() -> Any:
    """Construct the FastMCP server with the four tools registered."""
    from fastmcp import FastMCP  # lazy: transport dep only needed to serve

    mcp = FastMCP("apsim-mcp")

    @mcp.tool()
    def check_answerability(question: str) -> dict:
        """Decide whether APSIM can answer a question (in/out/mixed/unclear)."""
        return apsim_tools.check_answerability(question).to_dict()

    @mcp.tool()
    def list_capabilities() -> dict:
        """List what APSIM can and cannot simulate, and the posture."""
        return apsim_tools.list_capabilities().to_dict()

    @mcp.tool()
    def explain_assumptions(
        crop: str,
        location: str = "Darling Downs, QLD",
        sowing_window: Optional[str] = None,
    ) -> dict:
        """Surface the assumptions a run would use, without running."""
        return apsim_tools.explain_assumptions(crop, location, sowing_window).to_dict()

    @mcp.tool()
    def run_scenario(
        crop: str,
        location: str = "Darling Downs, QLD",
        sowing_window: Optional[str] = None,
        options: Optional[dict] = None,
    ) -> dict:
        """Run APSIM across climate years -> P10/P50/P90 yield. Fail-closed."""
        return apsim_tools.run_scenario(crop, location, sowing_window, options).to_dict()

    @mcp.tool()
    def assess_frost_risk(crop: str, location: str = "Darling Downs, QLD") -> dict:
        """CLIMATE-based frost-risk advisory (NOT an APSIM simulation, NOT a damage
        prediction): historical frost frequency in the crop's flowering window."""
        return apsim_tools.assess_frost_risk(crop, location).to_dict()

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
