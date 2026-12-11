"""File-safety tests: saving, path resolution, the upload jail, scratch cleanup, .env
loading and session ids. All pure: fakes stand in for apsimNGpy, using its real method
signatures (apsimNGpy 1.5.6), so no engine is needed.
"""
from __future__ import annotations

import pytest

from apsim_mcp import engine, primitives
from apsim_mcp.session import SessionRegistry

_NOT_PROVIDED = object()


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
    assert out["path"] == str(up / "out.apsimx")


def test_open_model_relative_path_reads_launch_folder(reg, launch, monkeypatch):
    (launch / "m.apsimx").write_text("{}")
    seen = {}

    def load(source, source_type="example"):
        seen["source"] = source
        return FAKE_MODEL, "scratch_x"

    _wire(monkeypatch, load_model=load)
    ms = primitives.open_model("m.apsimx", "path")
    assert ms.ok, ms.error
    assert seen["source"] == str(launch / "m.apsimx")


def test_set_weather_relative_met_path_reads_launch_folder(reg, launch, monkeypatch):
    (launch / "Dalby.met").write_text("[weather.met.weather]\n")
    seen = {}
    sid = _open(monkeypatch, set_weather_met=lambda m, met_path: seen.update(p=met_path))
    er = primitives.set_weather(sid, mode="met_file", met_path="Dalby.met")
    assert er.ok, er.error
    assert seen["p"] == str(launch / "Dalby.met")
