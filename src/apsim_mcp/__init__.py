"""apsim-mcp: operate the APSIM Next Gen crop simulator in natural language.

Two tiers: a GENERAL interface (load any model, inspect/edit any node, add any report
variable, run, read arbitrary outputs — registered in server.py) and a grain-yield
DOMAIN PACK (the tools re-exported here). Fail-closed; results surface their provenance.
"""

from __future__ import annotations

from .apsim_tools import (
    check_answerability,
    list_capabilities,
    run_scenario,
)

__all__ = [
    "check_answerability",
    "list_capabilities",
    "run_scenario",
]

__version__ = "0.0.1"
