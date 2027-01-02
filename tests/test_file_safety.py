"""File-safety tests: saving, path resolution, the upload jail, scratch cleanup, .env
loading and session ids. All pure: fakes stand in for apsimNGpy, using its real method
signatures (apsimNGpy 1.5.6), so no engine is needed.
"""
from __future__ import annotations

import ntpath
import os
import sys
from pathlib import Path

import pytest

from apsim_mcp import engine, primitives
from apsim_mcp.session import SessionRegistry

_NOT_PROVIDED = object()

MET = ("[weather.met.weather]\nyear day radn maxt mint rain\n() () () () () ()\n2001 1 20 30 15 0\n")


class _FakeApsimModel:
    """Mimics apsimNGpy ``CoreModel.save(file_name=_NOT_PROVIDED, reload=True)``: with
    reload=True it rebinds ``self.path`` to the saved file."""

    def __init__(self, path: str):
        self.path = path
        self.saved: list[tuple[str, bool]] = []

    def save(self, file_name=_NOT_PROVIDED, reload=True):
        if file_name is _NOT_PROVIDED:
            file_name = self.path
        self.saved.append((str(file_name), reload))
        if reload:
            self.path = str(file_name)
        return self


# --- B1: save_model must not rebind the session to the user's file -----------
def test_save_model_to_keeps_model_on_scratch_copy():
    m = _FakeApsimModel("/scratch/abc/model.apsimx")
    out = engine.save_model_to(m, "/x/out.apsimx")
    assert out == "/x/out.apsimx"
    assert m.saved == [("/x/out.apsimx", False)]
    assert m.path == "/scratch/abc/model.apsimx"


# --- shared fakes for the tool layer ------------------------------------------
FAKE_MODEL = object()


def _wire(monkeypatch, **over):
    """Patch the engine calls the tools below use. Override any via kwargs."""
    defaults = {
        "load_model": lambda source, source_type="example": (FAKE_MODEL, "scratch_x"),
        "describe_model": lambda m: {"node_paths": [], "simulations": ["Simulation"],
                                     "plants": [], "reports": [], "weather": ["Weather"],
                                     "soils": []},
        "inspect_params_by_path": lambda m, path: {},
        "edit_by_path": lambda m, path, changes, replace=False: None,
        "set_weather_met": lambda m, met_path: None,
        "save_model_to": lambda m, path: path,
    }
    defaults.update(over)
    for name, fn in defaults.items():
        monkeypatch.setattr(primitives.engine, name, fn)


@pytest.fixture
def reg(monkeypatch):
    r = SessionRegistry()
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


@pytest.fixture
def launch(monkeypatch, tmp_path):
    """Pretend the server was started in tmp/launch, then moved its cwd to tmp/workdir
    (what ensure_engine does)."""
    launch_dir = tmp_path / "launch"
    work = tmp_path / "workdir"
    launch_dir.mkdir()
    work.mkdir()
    monkeypatch.setattr(primitives.engine, "LAUNCH_CWD", str(launch_dir))
    monkeypatch.chdir(work)
    monkeypatch.delenv("APSIM_MCP_UPLOAD_DIR", raising=False)
    return launch_dir


def _open(monkeypatch, **over):
    _wire(monkeypatch, **over)
    ms = primitives.open_model("Maize", "example")
    assert ms.ok, ms.error
    return ms.session_id


# --- B3: relative paths resolve against the upload dir, else the launch folder --
def test_resolve_user_path_uses_upload_dir(launch, monkeypatch, tmp_path):
    up = tmp_path / "uploads"
    up.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(up))
    assert primitives._resolve_user_path("out.apsimx") == str(up / "out.apsimx")


def test_resolve_user_path_falls_back_to_launch_folder(launch):
    assert primitives._resolve_user_path("sub/m.apsimx") == str(launch / "sub" / "m.apsimx")


def test_resolve_user_path_keeps_absolute(launch, tmp_path):
    p = str(tmp_path / "abs.apsimx")
    assert primitives._resolve_user_path(p) == p


def test_save_model_relative_path_lands_in_upload_dir(reg, launch, monkeypatch, tmp_path):
    up = tmp_path / "uploads"
    up.mkdir()
    sid = _open(monkeypatch)
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(up))
    out = primitives.save_model(sid, "out.apsimx")
    assert out["ok"], out
    assert out["path"] == os.path.realpath(up / "out.apsimx")


def test_open_model_relative_path_reads_launch_folder(reg, launch, monkeypatch):
    (launch / "m.apsimx").write_text("{}")
    seen = {}

    def load(source, source_type="example"):
        seen["source"] = source
        return FAKE_MODEL, "scratch_x"

    _wire(monkeypatch, load_model=load)
    ms = primitives.open_model("m.apsimx", "path")
    assert ms.ok, ms.error
    assert seen["source"] == os.path.realpath(launch / "m.apsimx")


def test_set_weather_relative_met_path_reads_launch_folder(reg, launch, monkeypatch):
    (launch / "Dalby.met").write_text(MET)
    seen = {}
    sid = _open(monkeypatch, set_weather_met=lambda m, met_path: seen.update(p=met_path))
    er = primitives.set_weather(sid, mode="met_file", met_path="Dalby.met")
    assert er.ok, er.error
    assert seen["p"] == os.path.realpath(launch / "Dalby.met")


def test_export_output_overwrite_check_uses_the_resolved_path(reg, launch, monkeypatch):
    # A relative path is written under the launch folder, so the "already exists" check
    # must look there too, not in the engine's cwd.
    (launch / "out.csv").write_text("old")
    sid = _open(monkeypatch)
    page = primitives.export_output(sid, "out.csv")
    assert not page.ok
    assert "already exists" in page.error
    assert (launch / "out.csv").read_text() == "old"


# --- N7: the upload jail follows symlinks, ignores case on Windows, leaks nothing --
@pytest.fixture
def jail(monkeypatch, tmp_path, launch):
    j = tmp_path / "jail"
    j.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(j))
    return j


def test_is_within_ignores_case_on_windows_paths():
    assert primitives._is_within(r"d:\my_models\x.apsimx", r"D:\my_models", ntpath)
    assert primitives._is_within(r"D:\My_Models\sub\x.apsimx", r"d:\my_models", ntpath)
    assert not primitives._is_within(r"D:\my_models2\x.apsimx", r"D:\my_models", ntpath)
    assert not primitives._is_within(r"C:\my_models\x.apsimx", r"D:\my_models", ntpath)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need admin rights on Windows")
def test_symlink_inside_jail_cannot_escape(reg, jail, monkeypatch, tmp_path):
    secret = tmp_path / "outside"
    secret.mkdir()
    (secret / "m.apsimx").write_text("{}")
    (jail / "link").symlink_to(secret, target_is_directory=True)

    def must_not_load(*a, **k):
        raise AssertionError("engine.load_model called for a path outside the jail")

    _wire(monkeypatch, load_model=must_not_load)
    ms = primitives.open_model(str(jail / "link" / "m.apsimx"), "path")
    assert ms.ok is False and "outside the allowed" in ms.error
    sid = _open(monkeypatch)
    out = primitives.save_model(sid, str(jail / "link" / "new.apsimx"))
    assert out["ok"] is False and "outside" in out["error"]


def test_jail_check_runs_before_existence_check(reg, jail, monkeypatch, tmp_path):
    _wire(monkeypatch)
    missing = primitives.open_model(str(tmp_path / "missing.apsimx"), "path")
    (tmp_path / "exists.apsimx").write_text("{}")
    present = primitives.open_model(str(tmp_path / "exists.apsimx"), "path")
    # Same answer whether or not the outside file exists.
    assert missing.ok is False and present.ok is False
    assert "outside the allowed" in missing.error and "outside the allowed" in present.error


def test_met_path_is_jailed(reg, jail, monkeypatch, tmp_path):
    (tmp_path / "x.met").write_text("[weather.met.weather]\n")

    def must_not_attach(*a, **k):
        raise AssertionError("set_weather_met called for a path outside the jail")

    sid = _open(monkeypatch, set_weather_met=must_not_attach)
    er = primitives.set_weather(sid, mode="met_file", met_path=str(tmp_path / "x.met"))
    assert er.ok is False and "outside the allowed" in er.error


def test_met_path_inside_jail_is_allowed(reg, jail, monkeypatch):
    (jail / "x.met").write_text(MET)
    sid = _open(monkeypatch)
    assert primitives.set_weather(sid, mode="met_file", met_path="x.met").ok


def _weather_tree(name, prop="FileName"):
    return {"Children": [{"$type": "Models.Climate.Weather, Models", prop: name}]}


def _factor_tree(name):
    return {"Children": [{"$type": "Models.Factorial.Factor, Models",
                          "Specification": f"[Weather].FileName = in.met, {name}"}]}


@pytest.mark.parametrize("tree", [
    _weather_tree("../secret.met"), _weather_tree("..\\secret.met"),
    _weather_tree("../co2.csv", "ConstantsFile"), _factor_tree("../secret.met")])
def test_weather_named_inside_a_model_is_jailed(reg, jail, monkeypatch, tree):
    import json

    def must_not_load(*a, **k):
        raise AssertionError("the engine was given a model that names a file outside the jail")

    _wire(monkeypatch, load_model=must_not_load)
    monkeypatch.setattr(primitives.engine, "run_points", must_not_load)
    (jail / "m.apsimx").write_text(json.dumps(tree))
    ms = primitives.open_model("m.apsimx", "path")
    assert ms.ok is False and "outside the allowed" in ms.error
    r = primitives.run_points("m.apsimx", [{"lat": 0, "lon": 0}], source_type="path")
    assert r.ok is False and "outside the allowed" in r.error


def test_a_model_the_jail_cannot_read_is_refused(reg, jail, monkeypatch):
    _wire(monkeypatch)
    (jail / "m.apsimx").write_text("// not plain JSON\n{}")
    ms = primitives.open_model("m.apsimx", "path")
    assert ms.ok is False and "not valid JSON" in ms.error


def test_models_with_allowed_weather_open_in_the_jail(reg, jail, monkeypatch, tmp_path):
    import json

    _wire(monkeypatch)
    monkeypatch.setenv("APSIM_MCP_WORKDIR", str(tmp_path / "wd"))
    apsim = tmp_path / "apsim"
    (apsim / "Examples").mkdir(parents=True)
    monkeypatch.setenv("APSIM_BIN_PATH", str(apsim / "bin"))
    for name in ("mine.met", str(jail / "mine.met"), "%root%/Examples/WeatherFiles/Dalby.met", None,
                 str(tmp_path / "wd" / "sessions" / "abc" / "weather" / "nasa.met"),
                 str(apsim / "Examples" / "WeatherFiles" / "Dalby.met")):
        (jail / "m.apsimx").write_text(json.dumps(_weather_tree(name)))
        ms = primitives.open_model("m.apsimx", "path")
        assert ms.ok, (name, ms.error)


@pytest.mark.parametrize("name", ["%root%/../../out/secret.met", r"%root%\..\secret.met", "%other%/x.met"])
def test_only_names_that_stay_under_root_skip_the_jail(reg, jail, monkeypatch, name):
    import json

    sid = _open(monkeypatch)
    (jail / "m.apsimx").write_text(json.dumps(_weather_tree(name)))
    ms = primitives.open_model("m.apsimx", "path")
    assert ms.ok is False and "outside the allowed" in ms.error
    er = primitives.edit(sid, "[Weather]", {"FileName": name})
    assert er.ok is False and "outside the allowed" in er.error


@pytest.mark.skipif(os.name == "nt", reason="about Windows paths on other systems")
def test_a_model_from_a_windows_computer_still_opens_in_the_jail(reg, jail, monkeypatch):
    import json

    _wire(monkeypatch)
    (jail / "m.apsimx").write_text(json.dumps(_weather_tree(r"C:\Users\me\x.met")))
    assert primitives.open_model("m.apsimx", "path").ok


def test_saved_model_with_downloaded_weather_opens_again_in_the_jail(reg, jail, monkeypatch, tmp_path):
    import json

    scratch = tmp_path / "wd" / "sessions" / "abc"
    (scratch / "weather").mkdir(parents=True)
    met = scratch / "weather" / "nasa.met"
    met.write_text(MET)

    def save(m, path):
        Path(path).write_text(json.dumps(_weather_tree(str(met))))
        return path

    sid = _open(monkeypatch, save_model_to=save,
                load_model=lambda source, source_type="example": (FAKE_MODEL, str(scratch)))
    assert primitives.save_model(sid, "keep.apsimx")["ok"] and (jail / "nasa.met").is_file()
    assert primitives.open_model("keep.apsimx", "path").ok


def test_export_does_not_say_which_files_exist_outside_the_jail(reg, jail, monkeypatch, tmp_path):
    (tmp_path / "there.csv").write_text("x")
    sid = _open(monkeypatch)
    page = primitives.export_output(sid, str(tmp_path / "there.csv"))
    assert page.ok is False and "outside the allowed" in page.error


# --- N6: a path passed as source_type='example' must not bypass the jail ------
@pytest.mark.parametrize("source", ["/etc/x.apsimx", "C:/any/x.apsimx", r"..\up\Wheat",
                                    "sub/Wheat", "Wheat.APSIMX"])
def test_open_model_example_rejects_paths(reg, jail, monkeypatch, source):
    def must_not_load(*a, **k):
        raise AssertionError("engine.load_model called for a path given as an example")

    _wire(monkeypatch, load_model=must_not_load)
    ms = primitives.open_model(source, "example")
    assert ms.ok is False and "source_type='path'" in ms.error


def test_run_points_example_rejects_paths(monkeypatch):
    def must_not_run(*a, **k):
        raise AssertionError("engine.run_points called for a path given as an example")

    monkeypatch.setattr(primitives.engine, "run_points", must_not_run)
    r = primitives.run_points("/etc/x.apsimx", [{"lat": 0, "lon": 0}], source_type="example")
    assert r.ok is False and "source_type='path'" in r.error


def test_open_model_example_name_still_loads(reg, monkeypatch):
    _wire(monkeypatch)
    assert primitives.open_model("Wheat", "example").ok


# --- B2: relative weather file names survive the copy to scratch --------------
@pytest.mark.parametrize("name, expected", [
    # normpath: on Windows the joined path uses backslashes throughout.
    ("Dalby.met", os.path.normpath(os.path.join("/models", "Dalby.met"))),
    ("../met/Dalby.met", os.path.normpath(os.path.join("/met", "Dalby.met"))),
    ("/abs/Dalby.met", "/abs/Dalby.met"),
    (r"D:\met\Dalby.met", r"D:\met\Dalby.met"),
    ("%root%/Examples/WeatherFiles/Dalby.met", "%root%/Examples/WeatherFiles/Dalby.met"),
    ("", ""),
    (None, None),
])
def test_absolutise_file_name(name, expected):
    assert engine.absolutise_file_name(name, "/models") == expected


def _apsimx(weather_file):
    """A minimal .apsimx tree shaped like APSIM's own JSON."""
    return {
        "$type": "Models.Core.Simulations, Models", "Name": "Simulations",
        "Children": [{
            "$type": "Models.Core.Simulation, Models", "Name": "Simulation",
            "Children": [
                {"$type": "Models.Clock, Models", "Name": "Clock", "Children": []},
                {"$type": "Models.Climate.Weather, Models", "Name": "Weather",
                 "FileName": weather_file, "ConstantsFile": None, "Children": []},
            ],
        }],
    }


def test_prepare_source_file_absolutises_relative_weather(tmp_path):
    import json

    src_dir = tmp_path / "models"
    src_dir.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    src = src_dir / "farm.apsimx"
    src.write_text(json.dumps(_apsimx("Dalby.met")), encoding="utf-8-sig")  # BOM on purpose
    out = engine._prepare_source_file(str(src), str(scratch))
    assert os.path.dirname(out) == str(scratch)
    weather = json.loads(Path(out).read_text(encoding="utf-8"))["Children"][0]["Children"][1]
    assert weather["FileName"] == str(src_dir / "Dalby.met")
    assert weather["ConstantsFile"] is None
    assert json.loads(src.read_text(encoding="utf-8-sig"))["Children"][0]["Children"][1][
        "FileName"] == "Dalby.met"  # the user's file is untouched


def test_weather_files_listed_in_a_factor_are_made_absolute():
    tree = {"Children": [
        {"$type": "Models.Factorial.Factor, Models",
         "Specification": "[Weather].FileName = a.met, %root%/b.met"},
        {"$type": "Models.Factorial.CompositeFactor, Models",
         "Specifications": ["[Weather].FileName = c.met", "[Sow].Script.Population = 4, 8"]},
        {"$type": "Models.Factorial.Factor, Models", "Specification": None}]}
    assert engine._absolutise_weather_files(tree, "/models") == 2
    factor, composite, empty = tree["Children"]
    assert factor["Specification"] == (
        f"[Weather].FileName = {os.path.normpath('/models/a.met')}, %root%/b.met")
    assert composite["Specifications"] == [
        f"[Weather].FileName = {os.path.normpath('/models/c.met')}", "[Sow].Script.Population = 4, 8"]
    assert empty["Specification"] is None


def test_observed_data_files_are_made_absolute():
    node = {"$type": "Models.PostSimulationTools.ExcelInput, Models",
            "FileNames": ["Observed.xlsx", "%root%/b.xlsx"]}
    assert engine._absolutise_weather_files({"Children": [node]}, "/models") == 1
    assert node["FileNames"] == [os.path.normpath("/models/Observed.xlsx"), "%root%/b.xlsx"]


def test_prepare_source_file_leaves_absolute_and_root_alone(tmp_path):
    import json

    for name in ("%root%/Examples/WeatherFiles/Dalby.met", str(tmp_path / "x.met")):
        src = tmp_path / "m.apsimx"
        src.write_text(json.dumps(_apsimx(name)))
        assert engine._prepare_source_file(str(src), str(tmp_path)) == str(src)


def test_prepare_source_file_passes_non_json_through(tmp_path):
    src = tmp_path / "m.apsimx"
    src.write_text("<xml/>")
    assert engine._prepare_source_file(str(src), str(tmp_path)) == str(src)


def _open_path(monkeypatch, path, **over):
    _wire(monkeypatch, **over)
    ms = primitives.open_model(str(path), "path")
    assert ms.ok, ms.error
    return ms.session_id


def test_edit_weather_file_name_is_made_absolute(reg, launch, monkeypatch, tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "farm.apsimx").write_text("{}")
    seen = {}
    sid = _open_path(monkeypatch, models / "farm.apsimx",
                     edit_by_path=lambda m, path, changes, replace=False: seen.update(changes))
    er = primitives.edit(sid, ".Simulations.Simulation.Weather", {"FileName": "Emerald.met"})
    assert er.ok, er.error
    expected = os.path.realpath(models / "Emerald.met")
    assert seen["FileName"] == expected
    assert er.applied[0]["to"] == expected
    assert reg.get(sid).edits[-1]["to"] == expected


def test_edit_weather_file_name_for_example_uses_launch_folder(reg, launch, monkeypatch):
    seen = {}
    sid = _open(monkeypatch,
                edit_by_path=lambda m, path, changes, replace=False: seen.update(changes))
    er = primitives.edit(sid, ".Simulations.Simulation.Weather", {"weather_file": "x.met"})
    assert er.ok, er.error
    assert seen["weather_file"] == os.path.realpath(launch / "x.met")


def test_edit_weather_file_name_outside_jail_rejected(reg, jail, monkeypatch, tmp_path):
    def must_not_edit(*a, **k):
        raise AssertionError("edit_by_path called for a file outside the jail")

    sid = _open(monkeypatch, edit_by_path=must_not_edit)
    er = primitives.edit(sid, ".Simulations.Simulation.Weather",
                         {"FileName": str(tmp_path / "x.met")})
    assert er.ok is False and "outside the allowed" in er.error


def test_edit_non_file_properties_untouched(reg, launch, monkeypatch):
    seen = {}
    sid = _open(monkeypatch,
                edit_by_path=lambda m, path, changes, replace=False: seen.update(changes))
    assert primitives.edit(sid, ".Simulations.Simulation.Clock", {"Start": "1990-01-01"}).ok
    assert seen == {"Start": "1990-01-01"}


@pytest.fixture
def fake_apsim(monkeypatch, tmp_path):
    """Install a fake ``apsimNGpy.core.apsim`` whose ``ApsimModel`` records its inputs
    (real signature: ``ApsimModel(model, out_path=AUTO_PATH, set_wd=None, **kwargs)``),
    and point the engine at a temp workdir with no readiness checks."""
    import types

    calls: list[dict] = []

    class ApsimModel:
        raise_on_init: Exception | None = None

        def __init__(self, model, out_path=None, set_wd=None, **kwargs):
            calls.append({"model": model, "out_path": out_path})
            if ApsimModel.raise_on_init is not None:
                raise ApsimModel.raise_on_init
            self.path = out_path

    pkg = types.ModuleType("apsimNGpy")
    core = types.ModuleType("apsimNGpy.core")
    apsim = types.ModuleType("apsimNGpy.core.apsim")
    apsim.ApsimModel = ApsimModel
    pkg.core = core
    core.apsim = apsim
    monkeypatch.setitem(sys.modules, "apsimNGpy", pkg)
    monkeypatch.setitem(sys.modules, "apsimNGpy.core", core)
    monkeypatch.setitem(sys.modules, "apsimNGpy.core.apsim", apsim)
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    wd = tmp_path / "wd"
    monkeypatch.setenv("APSIM_MCP_WORKDIR", str(wd))
    return types.SimpleNamespace(cls=ApsimModel, calls=calls, workdir=wd)


def test_load_model_path_loads_the_absolutised_copy(fake_apsim, tmp_path):
    import json

    src = tmp_path / "farm.apsimx"
    src.write_text(json.dumps(_apsimx("Dalby.met")))
    model, scratch = engine.load_model(str(src), "path")
    loaded = fake_apsim.calls[0]["model"]
    assert os.path.dirname(loaded) == scratch
    weather = json.loads(Path(loaded).read_text())["Children"][0]["Children"][1]
    assert weather["FileName"] == str(tmp_path / "Dalby.met")


def test_load_model_example_is_passed_through(fake_apsim):
    engine.load_model("Wheat", "example")
    assert fake_apsim.calls[0]["model"] == "Wheat"


# --- B11b: scratch never leaks ------------------------------------------------
def test_load_model_failure_removes_its_scratch(fake_apsim):
    fake_apsim.cls.raise_on_init = ValueError("corrupt model")
    with pytest.raises(ValueError):
        engine.load_model("Wheat", "example")
    assert os.listdir(fake_apsim.workdir / "sessions") == []


def test_run_points_failed_load_leaves_no_scratch(fake_apsim):
    fake_apsim.cls.raise_on_init = ValueError("corrupt model")
    rows = engine.run_points("Wheat", [{"lat": -27.2, "lon": 151.3}], "Yield")
    assert rows[0]["ok"] is False and "corrupt model" in rows[0]["error"]
    assert os.listdir(fake_apsim.workdir / "sessions") == []


def test_close_all_cleans_every_session(tmp_path):
    from apsim_mcp.session import SessionRegistry as Reg

    r = Reg()
    dirs = []
    for name in ("a", "b"):
        d = tmp_path / name
        d.mkdir()
        dirs.append(d)
        r.open("m", "src", str(d))
    assert r.close_all() == 2
    assert r.count() == 0 and not any(d.exists() for d in dirs)


def test_sessions_are_cleaned_at_interpreter_exit(tmp_path):
    import subprocess

    d = tmp_path / "scratch"
    d.mkdir()
    code = ("from apsim_mcp.session import REGISTRY; "
            f"REGISTRY.open('m', 'src', {str(d)!r})")
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    subprocess.run([sys.executable, "-c", code], check=True,
                   env={**os.environ, "PYTHONPATH": src})
    assert not d.exists()


def test_remove_dir_logs_what_it_could_not_delete(monkeypatch, tmp_path, caplog):
    from apsim_mcp import session

    d = tmp_path / "locked"
    d.mkdir()
    monkeypatch.setattr(session.shutil, "rmtree", lambda *a, **k: None)  # like a Windows lock
    with caplog.at_level("WARNING", logger="apsim_mcp"):
        assert session.remove_dir(str(d)) is False
    assert str(d) in caplog.text
    assert session.remove_dir(None) is True


# --- N11: a bad APSIM_MCP_WORKDIR is reported, not a crash --------------------
@pytest.fixture
def bad_workdir(monkeypatch, tmp_path):
    blocker = tmp_path / "a_file"
    blocker.write_text("x")
    monkeypatch.setenv("APSIM_MCP_WORKDIR", str(blocker / "runs"))  # parent is a file
    return blocker / "runs"


def test_workdir_error_names_the_setting(bad_workdir):
    with pytest.raises(RuntimeError, match="APSIM_MCP_WORKDIR"):
        engine.workdir()


def test_check_engine_ready_reports_bad_workdir(bad_workdir):
    reason = engine.check_engine_ready()
    assert reason and "APSIM_MCP_WORKDIR" in reason


def test_low_disk_volumes_survives_bad_workdir(bad_workdir):
    assert isinstance(engine.low_disk_volumes(0.0), list)


def test_doctor_reports_bad_workdir_as_a_row(bad_workdir, monkeypatch):
    from apsim_mcp import doctor

    monkeypatch.setitem(sys.modules, "apsimNGpy", __import__("types").ModuleType("apsimNGpy"))
    rows = {label: (ok, detail) for label, ok, detail in doctor.check()}
    ok, detail = rows["Work dir (APSIM_MCP_WORKDIR)"]
    assert ok is False and "APSIM_MCP_WORKDIR" in detail


def test_ensure_engine_fails_closed_on_bad_workdir(bad_workdir):
    with pytest.raises(RuntimeError, match="APSIM_MCP_WORKDIR"):
        engine.ensure_engine()


@pytest.mark.skipif(os.name == "nt", reason="a drive-letter path is valid on Windows")
def test_windows_workdir_rejected_off_windows(monkeypatch, launch):
    monkeypatch.setenv("APSIM_MCP_WORKDIR", r"D:\agr\runs")
    with pytest.raises(RuntimeError, match="Windows path"):
        engine.workdir()
    assert not (launch / r"D:\agr\runs").exists()


def test_relative_workdir_is_read_from_launch_folder(monkeypatch, launch):
    monkeypatch.setenv("APSIM_MCP_WORKDIR", "runs")
    assert engine.workdir() == str(launch / "runs")
    monkeypatch.chdir(launch / "runs")  # what ensure_engine does
    assert engine.workdir() == str(launch / "runs")  # not runs/runs


def test_env_example_has_no_active_workdir():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, ".env.example"), encoding="utf-8") as fh:
        active = [ln for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]
    assert active == []


# --- N12: .env is found from the project root and parsed like a shell would ---
_ENV_KEYS = ("APSIM_T_BOM", "APSIM_T_COMMENT", "APSIM_T_EXPORT", "APSIM_T_QUOTED",
             "APSIM_T_HASH_IN_QUOTES", "APSIM_T_WIN")


@pytest.fixture
def clean_env(monkeypatch):
    for k in _ENV_KEYS:  # setenv then delenv: monkeypatch restores "absent" afterwards
        monkeypatch.setenv(k, "x")
        monkeypatch.delenv(k)


def test_load_dotenv_handles_bom_comments_and_export(tmp_path, clean_env):
    from apsim_mcp import server

    env = tmp_path / ".env"
    env.write_text(
        "APSIM_T_BOM=first\n"
        "APSIM_T_COMMENT=600  # seconds\n"
        "export APSIM_T_EXPORT=yes\n"
        "APSIM_T_QUOTED=\"a b\"\n"
        "APSIM_T_HASH_IN_QUOTES='x # y'\n"
        "APSIM_T_WIN=D:\\my_models\n"
        "# APSIM_T_IGNORED=1\n",
        encoding="utf-8-sig",  # Notepad-style BOM before the first key
    )
    server.load_dotenv(str(env))
    assert os.environ["APSIM_T_BOM"] == "first"
    assert os.environ["APSIM_T_COMMENT"] == "600"
    assert os.environ["APSIM_T_EXPORT"] == "yes"
    assert os.environ["APSIM_T_QUOTED"] == "a b"
    assert os.environ["APSIM_T_HASH_IN_QUOTES"] == "x # y"
    assert os.environ["APSIM_T_WIN"] == "D:\\my_models"
    assert "APSIM_T_IGNORED" not in os.environ


def test_load_dotenv_existing_env_wins(tmp_path, clean_env, monkeypatch):
    from apsim_mcp import server

    monkeypatch.setenv("APSIM_T_BOM", "from-shell")
    env = tmp_path / ".env"
    env.write_text("APSIM_T_BOM=from-file\n")
    server.load_dotenv(str(env))
    assert os.environ["APSIM_T_BOM"] == "from-shell"


def test_dotenv_candidates_include_launch_folder_and_project_root(monkeypatch, tmp_path):
    from apsim_mcp import server

    monkeypatch.setattr(engine, "LAUNCH_CWD", str(tmp_path))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert server._dotenv_candidates() == [str(tmp_path / ".env"), os.path.join(root, ".env")]


def test_load_dotenv_default_reads_launch_folder(monkeypatch, tmp_path, clean_env):
    from apsim_mcp import server

    (tmp_path / ".env").write_text("APSIM_T_EXPORT=launch\n")
    monkeypatch.setattr(engine, "LAUNCH_CWD", str(tmp_path))
    server.load_dotenv()
    assert os.environ["APSIM_T_EXPORT"] == "launch"


def test_load_dotenv_skips_a_file_it_cannot_read(tmp_path, clean_env, capsys):
    from apsim_mcp import server

    env = tmp_path / ".env"
    env.write_text("APSIM_T_EXPORT=yes\n", encoding="utf-16")  # what PowerShell 5's > writes
    server.load_dotenv(str(env))
    assert "APSIM_T_EXPORT" not in os.environ and "UTF-8" in capsys.readouterr().err


@pytest.mark.parametrize("line, value", [("K=   # not set", ""), ("K=#1", "#1"), ("K=a # b", "a")])
def test_dotenv_comment_after_an_empty_value(line, value):
    from apsim_mcp import server

    assert server._parse_dotenv_line(line) == ("K", value)
