"""_coerce_json and _coerce_args: some MCP clients send list/dict tool arguments as JSON
strings, which the typed schema would reject. ToolCallMiddleware parses them back for list
and object parameters only, so factors / select / group_by / agg / events work either way."""
from __future__ import annotations

import pytest

pytest.importorskip("fastmcp")

from apsim_mcp.server import _coerce_args, _coerce_json  # noqa: E402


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


_SCHEMA = {
    "properties": {
        "node_path": {"type": "string"},
        "factors": {"anyOf": [{"type": "array", "items": {"$ref": "#/$defs/Factor"}},
                              {"type": "null"}]},
        "changes": {"type": "object"},
        "variables": {"anyOf": [{"type": "array"}, {"type": "string"}]},
        "point": {"$ref": "#/$defs/Point"},
    },
    "$defs": {"Factor": {"type": "object"}, "Point": {"type": "object"}},
}


def test_coerce_args_only_touches_list_and_object_params():
    args = {"node_path": "[1]", "factors": '[{"name": "N"}]', "changes": '{"A": 1}',
            "point": '{"lat": 1}'}
    assert _coerce_args(args, _SCHEMA) == {
        "node_path": "[1]", "factors": [{"name": "N"}], "changes": {"A": 1}, "point": {"lat": 1},
    }


def test_coerce_args_keeps_a_plain_string_where_a_string_is_allowed():
    assert _coerce_args({"variables": "[Clock].Today"}, _SCHEMA) == {"variables": "[Clock].Today"}
    assert _coerce_args({"variables": '["a", "b"]'}, _SCHEMA) == {"variables": ["a", "b"]}


def test_coerce_args_empty_string_becomes_null_only_if_allowed():
    assert _coerce_args({"factors": ""}, _SCHEMA) == {"factors": None}
    assert _coerce_args({"changes": ""}, _SCHEMA) == {"changes": ""}  # left for validation


def test_coerce_args_drops_null_only_for_an_optional_argument():
    schema = {**_SCHEMA, "required": ["node_path"]}
    assert _coerce_args({"changes": None, "factors": None, "node_path": None}, schema) == {
        "factors": None, "node_path": None}  # the required one is left for validation


def test_coerce_args_makes_a_whole_number_text_only_for_a_text_argument():
    schema = {"properties": {"run_id": {"type": "string"}, "limit": {"type": "integer"},
                             "station": {"anyOf": [{"type": "string"}, {"type": "integer"}]}}}
    assert _coerce_args({"run_id": 2, "limit": 2, "station": 2}, schema) == {
        "run_id": "2", "limit": 2, "station": 2}
    assert _coerce_args({"run_id": True}, schema) == {"run_id": True}
