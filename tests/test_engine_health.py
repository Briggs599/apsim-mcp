"""Engine health without the engine: run time limits, readable errors, the cached engine
label, honest readiness checks, and edits that fail part-way. Fakes stand in for apsimNGpy
and APSIM throughout.
"""
from __future__ import annotations

import builtins
import os
import sys
import types

import pytest

from apsim_mcp import doctor, engine, errors, primitives
from apsim_mcp.session import SessionRegistry

# A failure shaped like apsimNGpy's ApsimRuntimeError text: the useful line is near the end,
# after a long stack trace, so a plain [:400] cut loses it.
_FRAMES = "\n".join(f"   at Models.Core.Thing{i}.Run() in /src/Models/Thing{i}.cs:line {i}"
                    for i in range(80))
_LONG_APSIM_ERROR = (
    "APSIM failed with exit code 1\nSTDERR:\n"
    "System.Exception: Error has occurred in simulation: Simulation\n"
    " ---> Models.Core.ApsimXException: Error in Clock\n"
    " ---> System.Exception: Cannot find soil water parameters for crop 'Wheat'\n"
    + _FRAMES + "\n   --- End of inner exception stack trace ---\n" + _FRAMES +
    "\nSTDOUT:\nRunning simulation Simulation\n"
)
_CAUSE = "Cannot find soil water parameters for crop 'Wheat'"


# --- errors.format_error ----------------------------------------------------
def test_format_error_keeps_root_cause_from_long_message():
    assert len(_LONG_APSIM_ERROR) > 5000
    msg = errors.format_error(RuntimeError(_LONG_APSIM_ERROR))
    assert msg.startswith("Root cause: System.Exception: " + _CAUSE)
    assert len(msg) <= 1600
    assert "APSIM failed with exit code 1" in msg  # the head survives too
    assert "stack-frame lines dropped" in msg
    assert "   at Models.Core" not in msg


def test_format_error_keeps_head_and_tail_when_clipping():
    text = "HEAD-MARK " + ("x" * 6000) + " TAIL-MARK ValueError: the real problem"
    msg = errors.format_error(RuntimeError(text), limit=1500)
    assert "HEAD-MARK" in msg and "the real problem" in msg
    assert "characters cut" in msg and len(msg) <= 1600


def test_format_error_short_message_unchanged():
    assert errors.format_error(ValueError("bad value")) == "ValueError: bad value"


def test_format_error_follows_python_cause_chain():
    try:
        try:
            raise KeyError("Models.dll")
        except KeyError as inner:
            raise RuntimeError("load failed") from inner
    except RuntimeError as e:
        msg = errors.format_error(e)
    assert msg.startswith("Root cause: KeyError: 'Models.dll'")
    assert "load failed" in msg


def test_root_cause_without_nesting_is_first_exception_line():
    text = "exit code 1\nSTDERR:\nSystem.IO.FileNotFoundException: no file x.met\n   at A.B()"
    assert errors.root_cause(text) == "System.IO.FileNotFoundException: no file x.met"
    assert errors.root_cause("nothing useful here") is None


def test_is_timeout():
    assert errors.is_timeout(RuntimeError("APSIM execution exceeded timeout (1800.0s)"))
    assert errors.is_timeout(TimeoutError())
    assert not errors.is_timeout(RuntimeError("other"))


# --- engine.run_timeout ------------------------------------------------------
@pytest.mark.parametrize("raw, want", [
    (None, 1800.0), ("", 1800.0), ("600", 600.0), ("600.0", 600.0), (" 90.5 ", 90.5),
    ("junk", 1800.0), ("nan", 1800.0), ("0", None), ("-1", None), ("inf", None),
])
def test_run_timeout_parsing(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("APSIM_MCP_RUN_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("APSIM_MCP_RUN_TIMEOUT", raw)
    assert engine.run_timeout() == want


class _RunRecorder:
    """Fake apsimNGpy model: records run() kwargs; optionally raises."""

    def __init__(self, exc: Exception | None = None):
        self.calls: list[dict] = []
        self.exc = exc
        self.results = "FRAME"

    def run(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self


def test_single_run_has_a_time_limit(monkeypatch):
    monkeypatch.setenv("APSIM_MCP_RUN_TIMEOUT", "600.0")
    m = _RunRecorder()
    assert engine.run_model(m) == "FRAME"
    assert m.calls == [{"verbose": False, "timeout": 600.0}]


def test_single_run_default_time_limit(monkeypatch):
    monkeypatch.delenv("APSIM_MCP_RUN_TIMEOUT", raising=False)
    m = _RunRecorder()
    engine.run_model(m)
    assert m.calls[0]["timeout"] == 1800.0


def _fake_apsimngpy(monkeypatch, **submodules: dict) -> None:
    """Install a fake apsimNGpy package (plus submodules with the given attributes)."""
    root = types.ModuleType("apsimNGpy")
    root.__path__ = []
    monkeypatch.setitem(sys.modules, "apsimNGpy", root)
    for dotted, attrs in submodules.items():
        parts = dotted.split(".")
        for i in range(1, len(parts) + 1):
            name = "apsimNGpy." + ".".join(parts[:i])
            if not getattr(sys.modules.get(name), "_fake", False):
                mod = types.ModuleType(name)
                mod.__path__ = []
                mod._fake = True
                monkeypatch.setitem(sys.modules, name, mod)
        mod = sys.modules["apsimNGpy." + dotted]
        for k, v in attrs.items():
            setattr(mod, k, v)


def test_factorial_uses_the_shared_time_limit(monkeypatch):
    monkeypatch.setenv("APSIM_MCP_RUN_TIMEOUT", "600.0")  # int("600.0") used to raise here
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    runs: list[dict] = []

    class FakeEM:
        def __init__(self, base, out_path=None):
            pass

        def init_experiment(self, permutation=True):
            pass

        def add_factor(self, specification, factor_name=None):
            pass

        def run(self, **kw):
            runs.append(kw)

    _fake_apsimngpy(monkeypatch, **{"core.experiment": {"ExperimentManager": FakeEM}})
    engine.run_factorial("base.apsimx", [{"spec": "[F].N = 0, 80"}], out_path="exp.apsimx")
    assert runs == [{"verbose": False, "timeout": 600.0}]


def test_run_points_limits_each_site_and_keeps_root_cause(monkeypatch):
    monkeypatch.setenv("APSIM_MCP_RUN_TIMEOUT", "300")
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    models: list[_RunRecorder] = []

    def load(source, source_type="example"):
        models.append(_RunRecorder(RuntimeError(_LONG_APSIM_ERROR)))
        return models[-1], None

    monkeypatch.setattr(engine, "load_model", load)
    monkeypatch.setattr(engine, "set_weather_web", lambda *a, **k: {"start": 1990, "end": 2000})
    monkeypatch.setattr(engine, "set_soil_web", lambda *a, **k: None)
    rows = engine.run_points("Wheat", [{"lat": -27.2, "lon": 151.3},
                                       {"lat": -27.5, "lon": 151.9}], "Yield")
    assert [m.calls[0]["timeout"] for m in models] == [300.0, 300.0]
    for r in rows:
        assert r["ok"] is False and _CAUSE in r["error"] and len(r["error"]) <= 700


def test_run_points_skips_values_json_cannot_hold(monkeypatch):
    pd = pytest.importorskip("pandas")
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    monkeypatch.setattr(engine, "load_model", lambda *a, **k: (_RunRecorder(), None))
    monkeypatch.setattr(engine, "set_weather_web", lambda *a, **k: {"start": 1990, "end": 2000})
    monkeypatch.setattr(engine, "results_frame", lambda *a, **k: pd.DataFrame(
        {"Yield": [float("inf"), float("nan"), 2.0]}))
    row = engine.run_points("Wheat", [{"lat": -27.2, "lon": 151.3}], "Yield", with_soil=False)[0]
    assert row["Yield"] == 2.0 and row["n_rows"] == 1, row


# --- engine_version / _engine_label (N8) ------------------------------------
def _fake_version(monkeypatch, result="APSIM 2026.7.8065.0"):
    calls: list = []

    def apsim_version(bin_path=None, release_number=False):
        calls.append(bin_path)
        if isinstance(result, Exception):
            raise result
        return result

    _fake_apsimngpy(monkeypatch, config={"apsim_version": apsim_version})
    monkeypatch.setattr(engine, "_VERSION_CACHE", {})
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: "/opt/apsim/bin")
    return calls


def test_engine_label_is_cached_and_not_doubled(monkeypatch):
    calls = _fake_version(monkeypatch)
    sess = types.SimpleNamespace(source="Wheat", edits=[])
    p1 = primitives._provenance(sess)
    p2 = primitives._provenance(sess)
    assert p1["engine"] == p2["engine"] == "APSIM Next Gen 2026.7.8065.0 via apsimNGpy"
    assert "APSIM Next Gen APSIM" not in p1["engine"]
    assert calls == ["/opt/apsim/bin"]  # one `Models --version`, not one per call


def test_engine_version_failure_is_not_cached(monkeypatch):
    calls = _fake_version(monkeypatch, result=RuntimeError("Models --version failed"))
    assert engine.engine_version() is None
    assert engine.engine_version() is None
    assert len(calls) == 2
    assert primitives._engine_label() == "APSIM Next Gen via apsimNGpy"


# --- check_engine_ready (N10) -----------------------------------------------
@pytest.fixture
def disk_ok(monkeypatch):
    monkeypatch.setattr(engine, "low_disk_volumes", lambda mg: [])


def _import_raising(monkeypatch, target: str, exc: Exception):
    real = builtins.__import__

    def fake(name, globals=None, locals=None, fromlist=(), level=0):
        if name == target:
            raise exc
        return real(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, target, raising=False)
    monkeypatch.setattr(builtins, "__import__", fake)
    # Let the import run on any OS. On Windows with no APSIM found, check_engine_ready
    # otherwise skips the import (see test_windows_without_apsim_...) and never sees it fail.
    monkeypatch.setattr(engine, "_prepare_apsimngpy_import", lambda: None)


def test_ready_shows_the_real_import_error(monkeypatch, disk_ok):
    _import_raising(monkeypatch, "apsimNGpy", ImportError("No module named clr_loader"))
    reason = engine.check_engine_ready()
    assert "failed to import" in reason and "clr_loader" in reason
    assert "not installed" not in reason.split("failed")[0]


def test_ready_says_not_installed_only_when_it_is_not(monkeypatch, disk_ok):
    _import_raising(monkeypatch, "apsimNGpy",
                    ModuleNotFoundError("No module named 'apsimNGpy'", name="apsimNGpy"))
    assert "is not installed" in engine.check_engine_ready()


def test_ready_missing_dependency_is_not_reported_as_missing_apsimngpy(monkeypatch, disk_ok):
    _import_raising(monkeypatch, "apsimNGpy",
                    ModuleNotFoundError("No module named 'psutil'", name="psutil"))
    reason = engine.check_engine_ready()
    assert "psutil" in reason and "failed to import" in reason


def test_ready_rejects_a_bin_path_that_is_not_a_folder(monkeypatch, disk_ok):
    _fake_apsimngpy(monkeypatch)
    monkeypatch.setenv("APSIM_BIN_PATH", "/nope/not/here")
    reason = engine.check_engine_ready()
    assert reason and "APSIM_BIN_PATH" in reason and "/nope/not/here" in reason


def test_ready_respects_apsimngpy_configured_bin(monkeypatch, disk_ok, tmp_path):
    monkeypatch.delenv("APSIM_BIN_PATH", raising=False)
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: None)
    _fake_apsimngpy(monkeypatch, config={"get_apsim_bin_path": lambda: str(tmp_path)})
    assert engine.check_engine_ready() is None


def test_ready_ignores_a_stale_apsimngpy_bin(monkeypatch, disk_ok, tmp_path):
    monkeypatch.delenv("APSIM_BIN_PATH", raising=False)
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: None)
    gone = str(tmp_path / "uninstalled" / "bin")
    _fake_apsimngpy(monkeypatch, config={"get_apsim_bin_path": lambda: gone})
    assert "not installed or could not be found" in engine.check_engine_ready()


def test_ready_load_clr_reports_dotnet_failure_and_restores_cwd(monkeypatch, disk_ok, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wd = tmp_path / "wd"
    wd.mkdir()
    set_calls: list = []
    monkeypatch.setenv("APSIM_BIN_PATH", str(bin_dir))
    monkeypatch.setattr(engine, "workdir", lambda: str(wd))
    _fake_apsimngpy(monkeypatch, config={"set_apsim_bin_path": set_calls.append})
    _import_raising(monkeypatch, "apsimNGpy.core.apsim",
                    RuntimeError("Failed to create CLR instance: libhostfxr.so not found"))
    monkeypatch.chdir(tmp_path)
    reason = engine.check_engine_ready(load_clr=True)
    assert ".NET runtime could not start" in reason and "libhostfxr" in reason
    assert set_calls == [str(bin_dir)]  # pointed apsimNGpy at our bin before loading
    assert os.getcwd() == str(tmp_path)


def test_ready_without_load_clr_does_not_start_dotnet(monkeypatch, disk_ok, tmp_path):
    monkeypatch.setenv("APSIM_BIN_PATH", str(tmp_path))
    _fake_apsimngpy(monkeypatch)
    _import_raising(monkeypatch, "apsimNGpy.core.apsim", AssertionError("must not load .NET"))
    assert engine.check_engine_ready() is None


def test_ensure_engine_fails_closed_when_dotnet_will_not_load(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(engine, "_pin_scratch_dirs", lambda: None)
    monkeypatch.setattr(engine, "check_engine_ready", lambda load_clr=False: None)
    monkeypatch.setattr(engine, "workdir", lambda: str(tmp_path))
    monkeypatch.setattr(engine, "_point_apsimngpy_at_bin", lambda: None)
    monkeypatch.setattr(engine, "_load_clr", lambda: "APSIM's .NET runtime could not start: x")
    with pytest.raises(RuntimeError, match=".NET runtime could not start"):
        engine.ensure_engine()


# --- doctor reuses check_engine_ready (N10) ----------------------------------
def test_doctor_flags_a_bad_bin_path(monkeypatch, disk_ok):
    monkeypatch.setenv("APSIM_BIN_PATH", "/nope")
    _fake_apsimngpy(monkeypatch)
    rows = {label: (ok, detail) for label, ok, detail in doctor.check()}
    assert rows["APSIM Next Gen bin"][0] is False
    assert "not a folder" in rows["APSIM Next Gen bin"][1]
    eng = next(v for k, v in rows.items() if k.startswith("apsimNGpy"))
    assert eng[0] is False and "APSIM_BIN_PATH" in eng[1]


def test_doctor_engine_row_loads_dotnet(monkeypatch, disk_ok):
    seen: list = []

    def ready(load_clr=False):
        seen.append(load_clr)
        return None

    monkeypatch.setattr(engine, "check_engine_ready", ready)
    monkeypatch.setattr(engine, "engine_version", lambda: "2026.7.8065.0")
    rows = {label: (ok, detail) for label, ok, detail in doctor.check()}
    eng = next(v for k, v in rows.items() if k.startswith("apsimNGpy"))
    assert seen == [True]
    assert eng == (True, "loads; APSIM 2026.7.8065.0")


def test_doctor_ready_when_only_apsimngpy_config_knows_bin(monkeypatch, disk_ok, capsys):
    monkeypatch.delenv("APSIM_BIN_PATH", raising=False)
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: None)
    monkeypatch.setattr(engine, "check_engine_ready", lambda load_clr=False: None)
    monkeypatch.setattr(engine, "engine_version", lambda: None)
    try:
        doctor.main()
    except SystemExit:
        pass
    assert "Engine ready" in capsys.readouterr().out


# --- primitives: list_models (N9), edit (N15), run errors (B6) --------------
@pytest.fixture
def reg(monkeypatch):
    r = SessionRegistry(clock=lambda: 1000.0, id_gen=iter(f"S{i}" for i in range(1, 99)).__next__)
    monkeypatch.setattr(primitives, "REGISTRY", r)
    monkeypatch.setattr(engine, "engine_version", lambda: "2026.7.8065.0")
    return r


def test_list_models_without_engine_is_not_ok(monkeypatch):
    monkeypatch.setattr(engine, "list_examples", lambda: [])
    monkeypatch.setattr(engine, "check_engine_ready",
                        lambda: "the APSIM engine binding (apsimNGpy) is not installed.")
    el = primitives.list_models()
    assert el.ok is False and "apsimNGpy" in el.error and el.examples == []


def test_list_models_no_examples_but_engine_ready(monkeypatch):
    monkeypatch.setattr(engine, "list_examples", lambda: [])
    monkeypatch.setattr(engine, "check_engine_ready", lambda: None)
    el = primitives.list_models()
    assert el.ok is False and "Examples folder" in el.error


def test_list_models_filter_with_no_match_is_still_ok(monkeypatch):
    monkeypatch.setattr(engine, "list_examples",
                        lambda: [{"name": "Wheat", "path": "/x/Wheat.apsimx"}])
    el = primitives.list_models(filter="sugarcane")
    assert el.ok is True and el.examples == []


def _open(monkeypatch, edit_by_path, run_model=None):
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (object(), "scratch"))
    monkeypatch.setattr(engine, "describe_model", lambda m: {})
    monkeypatch.setattr(engine, "inspect_params_by_path",
                        lambda m, p: {"Parameters": {"Start": "1990-01-01", "End": "2000-12-31"}})
    monkeypatch.setattr(engine, "edit_by_path", edit_by_path)
    if run_model:
        monkeypatch.setattr(engine, "run_model", run_model)
    ms = primitives.open_model("Wheat")
    assert ms.ok, ms.error
    return ms.session_id


def test_partial_edit_logs_what_was_applied_and_names_the_failure(reg, monkeypatch):
    calls: list[dict] = []

    def edit_by_path(m, path, changes, replace=False):
        calls.append(dict(changes))
        if "Bad" in changes:
            raise AttributeError("'Clock' object has no attribute 'Bad'")

    sid = _open(monkeypatch, edit_by_path)
    er = primitives.edit(sid, "[Clock]", {"Start": "1991-01-01", "Bad": 1, "End": "1995-12-31"})
    assert calls == [{"Start": "1991-01-01"}, {"Bad": 1}]  # one key per call; stops at Bad
    assert er.ok is False and "'Bad'" in er.error and "no attribute 'Bad'" in er.error
    assert [a["property"] for a in er.applied] == ["Start"]
    assert er.applied[0]["from"] == "1990-01-01"
    assert [s["property"] for s in er.skipped] == ["Bad", "End"]
    assert any("Applied and logged" in n for n in er.notes)
    assert any("Not attempted: ['End']" in n for n in er.notes)
    log = reg.get(sid).edits
    assert [(e["target"], e["property"]) for e in log] == [("[Clock]", "Start")]


def test_edit_failing_on_first_key_applies_nothing(reg, monkeypatch):
    def edit_by_path(m, path, changes, replace=False):
        raise ValueError("{'Bad'} is not a valid parameter")

    sid = _open(monkeypatch, edit_by_path)
    er = primitives.edit(sid, "[Sow]", {"Bad": 1})
    assert er.ok is False and er.applied == [] and "No change was applied." in er.notes
    assert reg.get(sid).edits == []


def test_cultivar_edit_goes_as_one_call(reg, monkeypatch):
    calls: list[dict] = []
    sid = _open(monkeypatch, lambda m, p, c, replace=False: calls.append(dict(c)))
    changes = {"plant": "Wheat", "commands": {"[Phenology].X": 1}, "rename": "Hartog2"}
    er = primitives.edit(sid, ".Simulations.Wheat.Hartog", changes)
    assert er.ok and calls == [changes]


def test_run_model_error_keeps_root_cause(reg, monkeypatch):
    def boom(m):
        raise RuntimeError(_LONG_APSIM_ERROR)

    sid = _open(monkeypatch, lambda *a, **k: None, run_model=boom)
    rm = primitives.run_model(sid)
    assert rm.ok is False and _CAUSE in rm.error and len(rm.error) <= 1650
    assert rm.provenance["engine"] == "APSIM Next Gen 2026.7.8065.0 via apsimNGpy"


def test_run_model_timeout_says_how_to_raise_the_limit(reg, monkeypatch):
    monkeypatch.setenv("APSIM_MCP_RUN_TIMEOUT", "1800")

    def slow(m):
        raise RuntimeError("APSIM execution exceeded timeout (1800.0s)")

    sid = _open(monkeypatch, lambda *a, **k: None, run_model=slow)
    rm = primitives.run_model(sid)
    assert rm.ok is False and "exceeded timeout" in rm.error
    assert "1800 s" in rm.notes[0] and "APSIM_MCP_RUN_TIMEOUT" in rm.notes[0]


# --- importing apsimNGpy without a drive scan ------------------------------------
def _no_apsimngpy_import(monkeypatch):
    import builtins

    real = builtins.__import__

    def guard(name, *a, **k):
        if name.split(".")[0] == "apsimNGpy":
            raise AssertionError("apsimNGpy was imported")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", guard)
    for mod in [m for m in sys.modules if m.split(".")[0] == "apsimNGpy"]:
        monkeypatch.delitem(sys.modules, mod)


def test_windows_without_apsim_does_not_import_apsimngpy(monkeypatch, tmp_path):
    # apsimNGpy walks every drive on its first import when it knows of no APSIM install.
    # On a Windows machine without APSIM that takes minutes, so we must not import it.
    for k in engine._APSIMNGPY_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("APSIM_MCP_WORKDIR", str(tmp_path))
    monkeypatch.setattr(engine, "_is_windows", lambda: True)
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: None)
    monkeypatch.setattr(engine, "_apsimngpy_config_bin", lambda: None)
    monkeypatch.setattr(engine, "_apsimngpy_installed", lambda: True)
    monkeypatch.setattr(engine, "low_disk_volumes", lambda gb: [])
    _no_apsimngpy_import(monkeypatch)
    assert "could not be found" in engine.check_engine_ready()
    assert engine.engine_version() is None
    assert engine._apsimngpy_bin() is None


def test_found_install_is_handed_to_apsimngpy(monkeypatch, tmp_path):
    import os

    for k in engine._APSIMNGPY_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: str(tmp_path))
    for mod in [m for m in sys.modules if m.split(".")[0] == "apsimNGpy"]:
        monkeypatch.delitem(sys.modules, mod)
    assert engine._prepare_apsimngpy_import() is None
    assert os.environ["APSIM_PATH"] == str(tmp_path)
