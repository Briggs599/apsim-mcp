"""apsim-mcp: operate the APSIM Next Gen crop simulator in natural language.

Biophysical only (yield, phenology, soil water, nitrogen, sowing, fertiliser,
rotation, irrigation). Insight, not prescription. Fail-closed.
"""

from __future__ import annotations

from .apsim_tools import (
    assess_frost_risk,
    check_answerability,
    compare_scenarios,
    explain_assumptions,
    list_capabilities,
    list_options,
    run_scenario,
)

__all__ = [
    "check_answerability",
    "list_capabilities",
    "explain_assumptions",
    "list_options",
    "run_scenario",
    "compare_scenarios",
    "assess_frost_risk",
]

__version__ = "0.0.1"
