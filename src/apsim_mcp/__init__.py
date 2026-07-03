"""apsim-mcp: operate the APSIM Next Gen crop simulator in natural language.

Biophysical only (yield, phenology, soil water, nitrogen, sowing, fertiliser,
rotation, irrigation). Insight, not prescription. Fail-closed.
"""

from __future__ import annotations

from .apsim_tools import (
    assess_frost_risk,
    check_answerability,
    explain_assumptions,
    list_capabilities,
    run_scenario,
)

__all__ = [
    "check_answerability",
    "list_capabilities",
    "explain_assumptions",
    "run_scenario",
    "assess_frost_risk",
]

__version__ = "0.0.1"
