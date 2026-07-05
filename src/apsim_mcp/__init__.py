"""apsim-mcp: operate the APSIM Next Gen crop simulator in natural language.

Two tiers: a GENERAL interface (load any model, inspect/edit any node, add any report
variable, run, read arbitrary outputs — registered in server.py) and a grain-yield
DOMAIN PACK (the tools re-exported here). Fail-closed; results surface their provenance.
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
