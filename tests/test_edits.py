"""Tests for checking edits before they reach the engine, without the engine.

Covers: edit logging of list values (N20), numeric properties (B12), inspect errors (N22),
add_output report and event checks (B5) and factor range counting (N16).

The engine is faked as in test_primitives.py: every `engine` function primitives call is
monkeypatched. No pandas is needed.
"""

from __future__ import annotations

import itertools

import pytest

from apsim_mcp import engine, primitives
from apsim_mcp.session import SessionRegistry

FAKE_MODEL = object()


@pytest.fixture
def reg(monkeypatch):
    c = itertools.count(1)
    r = SessionRegistry(clock=lambda: 1000.0, id_gen=lambda: f"S{next(c)}")
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _wire(monkeypatch, **over):
    """Fake every engine boundary these tools call."""
    fns = {
        "load_model": lambda source, source_type="example": (FAKE_MODEL, "scratch_x"),
        "describe_model": lambda m: {"node_paths": [], "simulations": ["Simulation"],
                                     "plants": [], "reports": [], "weather": [], "soils": []},
        "inspect_params_by_path": lambda m, path: {"Parameters": {"Amount": "80",
                                                                  "CultivarName": "Hartog"}},
        "edit_by_path": lambda m, path, changes, replace=False: None,
        "add_report_vars": lambda m, variables, report_name="Report", events=None: None,
        "list_of_type": lambda m, t, fullpath=False: ["Report", "HarvestReport"],
    }
    fns.update(over)
    for name, fn in fns.items():
        monkeypatch.setattr(primitives.engine, name, fn)


# --- N20: list values are logged as lists -------------------------------------------
def test_edit_logs_list_values_as_lists(reg, monkeypatch):
    _wire(monkeypatch, inspect_params_by_path=lambda m, p: {"Parameters": {"LL15": [0.1, 0.1]}})
    sid = primitives.open_model("Wheat").session_id
    er = primitives.edit(sid, "[Soil].Physical", {"LL15": [0.1, 0.2]})
    assert er.ok and er.applied[0]["to"] == [0.1, 0.2] and er.applied[0]["from"] == [0.1, 0.1]
    assert reg.get(sid).edits[-1]["to"] == [0.1, 0.2]


# --- B12: numeric properties need numeric values ------------------------------------
def test_edit_rejects_text_for_a_numeric_property(reg, monkeypatch):
    calls = []
    _wire(monkeypatch, edit_by_path=lambda m, p, c, replace=False: calls.append(c))
    sid = primitives.open_model("Wheat").session_id
    er = primitives.edit(sid, "[Fertilise at sowing]", {"Amount": "abc"})
    assert er.ok is False and "Amount" in er.error and "abc" in er.error
    assert calls == [] and reg.get(sid).edits == []


@pytest.mark.parametrize("value", ["120", 120, 1.5, " 2e2 "])
def test_edit_accepts_numbers_for_a_numeric_property(reg, monkeypatch, value):
    _wire(monkeypatch)
    sid = primitives.open_model("Wheat").session_id
    assert primitives.edit(sid, "[Fertilise at sowing]", {"Amount": value}).ok


def test_edit_text_property_and_unknown_property_not_checked(reg, monkeypatch):
    _wire(monkeypatch)
    sid = primitives.open_model("Wheat").session_id
    assert primitives.edit(sid, "[Sow]", {"CultivarName": "Scout"}).ok
    assert primitives.edit(sid, "[Sow]", {"NotListed": "abc"}).ok


# --- N22: inspect shows the engine's reason -----------------------------------------
def test_inspect_shows_engine_error(reg, monkeypatch):
    def boom(m, path):
        raise NotImplementedError("type Models.Foo is not supported")
    _wire(monkeypatch, inspect_params_by_path=boom)
    sid = primitives.open_model("Wheat").session_id
    ni = primitives.inspect(sid, path=".Simulations.Foo")
    assert ni.ok is False and "Models.Foo is not supported" in ni.error
    vl = primitives.list_variables(sid, ".Simulations.Foo")
    assert vl.ok is False and "Models.Foo" in vl.error
    # an edit still works when the 'before' read fails; 'from' is just left out
    er = primitives.edit(sid, ".Simulations.Foo", {"X": 1})
    assert er.ok and "from" not in er.applied[0]


def test_list_variables_empty_has_error(reg, monkeypatch):
    _wire(monkeypatch, inspect_params_by_path=lambda m, p: {"Parameters": {"Name": "x"}})
    sid = primitives.open_model("Wheat").session_id
    vl = primitives.list_variables(sid, ".Simulations.Leaf")
    assert vl.ok is False and vl.error


def test_engine_inspect_by_path_raises():
    class M:
        def inspect_model_parameters_by_path(self, path):
            raise ValueError("no node at " + path)
    with pytest.raises(ValueError):
        engine.inspect_params_by_path(M(), ".x")


# --- B5: add_output -----------------------------------------------------------------
def test_add_output_unknown_report_lists_reports(reg, monkeypatch):
    called = []
    _wire(monkeypatch, add_report_vars=lambda *a, **k: called.append(1))
    sid = primitives.open_model("Wheat").session_id
    er = primitives.add_output(sid, "[Clock].Today", report_name="Nope")
    assert er.ok is False and "Report, HarvestReport" in er.error and called == []


def test_add_output_string_event_is_one_event(reg, monkeypatch):
    seen = {}

    def rec(m, variables, report_name="Report", events=None):
        seen["events"] = events
    _wire(monkeypatch, add_report_vars=rec)
    sid = primitives.open_model("Wheat").session_id
    assert primitives.add_output(sid, "[Clock].Today", events="[Clock].EndOfDay").ok
    assert seen["events"] == ["[Clock].EndOfDay"]
    assert primitives.add_output(sid, "x", events=[1, 2]).ok is False


def test_add_output_missing_report_error_is_readable(reg, monkeypatch):
    def boom(*a, **k):
        raise AttributeError("'NoneType' object has no attribute 'VariableNames'")
    _wire(monkeypatch, add_report_vars=boom, list_of_type=lambda m, t, fullpath=False: [])
    sid = primitives.open_model("Wheat").session_id
    er = primitives.add_output(sid, "x", report_name="Daily")
    assert er.ok is False and "no report named 'Daily'" in er.error


class _ReportModel:
    """Mimics apsimNGpy add_report_variable's event handling: list(set(...)), then lines."""

    def add_report_variable(self, variable_spec, report_name=None, set_event_names=None):
        self.kw = {"variable_spec": variable_spec, "report_name": report_name}
        if set_event_names:
            if isinstance(set_event_names, str):
                set_event_names = [set_event_names]
            set_event_names = list(set(set_event_names))
            self.events = "\n".join(set_event_names).strip().splitlines()


def test_engine_add_report_vars_keeps_event_order():
    events = [f"[Clock].Event{i}" for i in range(12)] + ["[Clock].Event3"]
    m = _ReportModel()
    engine.add_report_vars(m, ["a"], report_name="Report", events=events)
    assert m.events == [f"[Clock].Event{i}" for i in range(12)]  # order kept, duplicate dropped
    m2 = _ReportModel()
    engine.add_report_vars(m2, ["a"], events="[Clock].EndOfDay")
    assert m2.events == ["[Clock].EndOfDay"]


# --- report columns that would share a name, and what the edit log says ----------------
def test_two_report_columns_cannot_share_a_name(reg, monkeypatch):
    _wire(monkeypatch,
          inspect_params_by_path=lambda m, p: {"Parameters": {"VariableNames": ["[W].Yield as Yield"]}})
    sid = primitives.open_model("Wheat").session_id
    er = primitives.add_output(sid, ["[W].A as X", "[W].B as X"])
    assert er.ok is False and "column named X" in er.error
    clash = {"VariableNames": ["[W].Biomass as Yield"]}
    er = primitives.edit(sid, ".Sim.Report", clash)
    assert er.ok is False and "column named Yield" in er.error
    assert primitives.edit(sid, ".Sim.Report", clash, replace=True).ok


def test_edit_logs_the_whole_list_when_report_variables_are_added(reg, monkeypatch):
    _wire(monkeypatch, inspect_params_by_path=lambda m, p: {"Parameters": {"VariableNames": ["a"]}})
    sid = primitives.open_model("Wheat").session_id
    er = primitives.edit(sid, ".Sim.Report", {"VariableNames": ["b"]})
    assert er.ok and "added to the report's list" in er.notes[0]
    assert reg.get(sid).edits[-1]["to"] == ["a", "b"]


def test_a_blank_layer_does_not_switch_off_the_layer_check(reg, monkeypatch):
    ks = [float("nan"), 5.0, 5.0]
    _wire(monkeypatch, inspect_params_by_path=lambda m, p: {"Parameters": {"KS": ks}})
    sid = primitives.open_model("Wheat").session_id
    er = primitives.edit(sid, "[Physical]", {"KS": 50})
    assert er.ok is False and "one per layer" in er.error


def test_inspect_says_when_the_clock_has_no_dates(reg, monkeypatch):
    def boom(m, path):
        raise AttributeError("'NoneType' object has no attribute 'Year'")
    _wire(monkeypatch, inspect_params_by_path=boom)
    sid = primitives.open_model("Sorghum").session_id
    ni = primitives.inspect(sid, path=".Sim.Clock")
    assert ni.ok is False and "no date set" in ni.error and "NoneType" not in ni.error
    vl = primitives.list_variables(sid, ".Sim.Clock")
    assert vl.ok is False and vl.error == ni.error


# --- a report's events, and files with several simulations ----------------------------
@pytest.mark.parametrize("key", ["VariableNames", "variable_spec"])
def test_edit_sends_report_events_to_add_output(reg, monkeypatch, key):
    calls = []
    _wire(monkeypatch, edit_by_path=lambda m, p, c, replace=False: calls.append(c),
          inspect_params_by_path=lambda m, p: {"VariableNames": ["a"], "EventNames": ["e"]})
    sid = primitives.open_model("Wheat").session_id
    er = primitives.edit(sid, ".Sim.Report", {key: ["b"], "EventNames": ["[Clock].EndOfDay"]})
    assert er.ok is False and "add_output(report_name='Report'" in er.error
    assert calls == [] and reg.get(sid).edits == []


class _Report:
    def __init__(self):
        self.VariableNames, self.EventNames = ["a"], ["harvest"]

    def set_VariableNames(self, v):
        self.VariableNames = v

    def set_EventNames(self, v):
        self.EventNames = v


class _TwoSims:
    """A file with simulations A and B, and the reports at the given paths."""

    def __init__(self, *paths):
        self.reports = {p: _Report() for p in paths}
        self.Simulations = self
        self.FindByPath = self.reports.get

    def inspect_model(self, model_type, fullpath=True):
        return ([".Simulations.A", ".Simulations.B"] if model_type.endswith("Simulation")
                else list(self.reports))


def test_edit_changes_the_report_of_one_simulation_only():
    a, b = ".Simulations.A.Field.Report", ".Simulations.B.Field.Report"
    m = _TwoSims(a, b)
    engine.edit_by_path(m, b, {"VariableNames": ["b"]}, replace=True)
    assert (m.reports[a].VariableNames, m.reports[b].VariableNames) == (["a"], ["b"])
    engine.add_report_vars(m, ["c"], "Report", events=["day"])  # a name means both
    assert (m.reports[a].VariableNames, m.reports[b].VariableNames) == (["a", "c"], ["b", "c"])
    assert m.reports[a].EventNames == m.reports[b].EventNames == ["day"]


def test_add_output_to_a_report_that_one_simulation_lacks():
    a, b = ".Simulations.A.Field.Wheat", ".Simulations.B.Field.Maize"
    m = _TwoSims(a, b)
    engine.add_report_vars(m, ["b"], "Maize")
    assert (m.reports[a].VariableNames, m.reports[b].VariableNames) == (["a"], ["a", "b"])


# --- N16: range syntax counts every level --------------------------------------------
def test_range_levels_count_toward_the_cap():
    specs, err = primitives._build_factor_specs(
        [{"spec": "[F].Script.Amount = 0 to 1000 step 1"}])
    assert specs == [] and "1001 treatments" in err


def test_range_levels_within_cap():
    specs, err = primitives._build_factor_specs(
        [{"spec": "[F].Script.Amount = 0 to 200 step 50"},
         {"path": "[Sow].Script.Population", "values": ["4 to 8 step 2"]}])
    assert err is None and len(specs) == 2  # 5 x 3 = 15 treatments
    _, err = primitives._build_factor_specs(
        [{"spec": "[F].Script.Amount = 0 to 100 step 1"}, {"path": "[X].Y", "values": [1]}])
    assert "101 treatments" in err


@pytest.mark.parametrize("spec", ["[F].A = 0 to 10 step 0", "[F].A = 10 to 0 step 1",
                                  "[F].A = 0 to ten step 1"])
def test_bad_ranges_rejected(spec):
    specs, err = primitives._build_factor_specs([{"spec": spec}])
    assert specs == [] and err


def test_count_levels():
    assert primitives._count_levels(["0 to 1 step 0.25"]) == (5, None)
    assert primitives._count_levels(["0", " 40", "", "Hartog"]) == (3, None)


@pytest.mark.parametrize(("values", "levels"), [
    (["0 to 100 step 50", 200], "0, 50, 100, 200"), (["0 to 0.3 step 0.1"], "0, 0.1, 0.2, 0.3")])
def test_ranges_are_written_out_as_levels(values, levels):
    """APSIM ignores a level after a range, and loses 0.3 from the second one to rounding."""
    for factor in ({"path": "[F].A", "values": values},
                   {"spec": "[F].A = " + ", ".join(map(str, values))}):
        assert primitives._build_factor_specs([factor]) == ([{"spec": f"[F].A = {levels}"}], None)


def test_a_level_with_a_comma_is_refused():
    specs, err = primitives._build_factor_specs([{"path": "[F].A", "values": ["0,1,2"]}])
    assert specs == [] and "comma" in err


@pytest.mark.parametrize("name", [{}, {"name": "Rate"}])
def test_two_factors_cannot_share_a_column(name):
    specs, err = primitives._build_factor_specs(
        [{"path": "[Sowing].Script.Amount", "values": [0, 80], **name},
         {"path": "[Topdress].Script.Amount", "values": [0, 40], **name}])
    assert specs == [] and "share a result column" in err
