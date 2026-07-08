"""Server transport-layer tests. Chiefly _coerce_json: some MCP clients serialise list/dict
tool arguments as JSON strings, which the FastMCP schema would otherwise reject — this lets
factors / select / group_by / agg / events arrive either way. Pure (no fastmcp import: the
transport dep is loaded lazily inside build_server, not when importing the module)."""
from __future__ import annotations

from apsim_mcp.server import _coerce_json


def test_coerce_json_parses_stringified_list():
    assert _coerce_json('[{"name": "N", "values": [0, 1]}]') == [{"name": "N", "values": [0, 1]}]


def test_coerce_json_parses_stringified_dict():
    assert _coerce_json('{"Yield": "mean"}') == {"Yield": "mean"}


def test_coerce_json_passes_through_real_list_and_dict():
    assert _coerce_json([1, 2]) == [1, 2]
    assert _coerce_json({"a": 1}) == {"a": 1}


def test_coerce_json_empty_string_is_none():
    assert _coerce_json("") is None
    assert _coerce_json("   ") is None


def test_coerce_json_unparseable_string_passes_through():
    # left as-is so the primitive rejects it with a clear reason, not an opaque schema error
    assert _coerce_json("not json") == "not json"


def test_coerce_json_none_and_scalars_passthrough():
    assert _coerce_json(None) is None
    assert _coerce_json(5) == 5
    assert _coerce_json(True) is True
