"""apsim-mcp: operate the APSIM Next Gen farming-systems simulator in natural language.

A general "APSIM over MCP" interface — load any model (a bundled example or your own
`.apsimx`), inspect and edit any node, attach weather and soil, add report variables, run
(including factorials), and read arbitrary outputs over a stateful session. The tools are
registered in server.py; every run carries its provenance so what's reported is what ran.
"""

from __future__ import annotations

__version__ = "0.1.0"
