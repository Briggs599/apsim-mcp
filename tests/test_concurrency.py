"""Locking tests. fastmcp 4 runs sync tools in worker threads, so tool calls can overlap.

- Per session: a tool waits while another tool is using the same session, close waits for a
  running tool, and eviction skips a busy session.
- Process-wide: engine calls that load, edit or run a model hold engine.ENGINE_LOCK.
"""

from __future__ import annotations

import threading

from apsim_mcp import engine, primitives
from apsim_mcp.session import SessionRegistry
from test_primitives import _FRAME, _wire


def _reg(monkeypatch, **kw) -> SessionRegistry:
    r = SessionRegistry(**kw)
    monkeypatch.setattr(primitives, "REGISTRY", r)
    return r


def _blocking_run(monkeypatch):
    """Wire the fake engine so run_model blocks until ``release`` is set."""
    started, release = threading.Event(), threading.Event()

    def slow_run(model):
        started.set()
        assert release.wait(5)
        return _FRAME()

    _wire(monkeypatch, run_model=slow_run)
    # Provenance asks apsimNGpy for the APSIM version. A cold import of apsimNGpy can take
    # several seconds on CI, longer than these tests wait for a thread, so stub it.
    monkeypatch.setattr(primitives, "_engine_label", lambda: "APSIM Next Gen (test)")
    return started, release


def _in_thread(fn, *args, **kwargs):
    out: dict = {}
    t = threading.Thread(target=lambda: out.setdefault("r", fn(*args, **kwargs)))
    t.start()
    return t, out


def test_edit_waits_for_a_running_model(monkeypatch):
    _reg(monkeypatch)
    started, release = _blocking_run(monkeypatch)
    sid = primitives.open_model("Maize").session_id

    run_t, _ = _in_thread(primitives.run_model, sid)
    assert started.wait(5)
    edit_t, edit_out = _in_thread(primitives.edit, sid, ".Clock", {"Start": "1990-01-01"})
    edit_t.join(0.2)
    assert edit_t.is_alive(), "edit ran while the model was running"

    release.set()
    run_t.join(5)
    edit_t.join(5)
    assert edit_out["r"].ok


def test_other_sessions_are_not_blocked(monkeypatch):
    _reg(monkeypatch)
    started, release = _blocking_run(monkeypatch)
    busy = primitives.open_model("Maize").session_id
    free = primitives.open_model("Maize").session_id

    run_t, _ = _in_thread(primitives.run_model, busy)
    assert started.wait(5)
    assert primitives.edit(free, ".Clock", {"Start": "1990-01-01"}).ok  # returns at once
    release.set()
    run_t.join(5)


def test_close_waits_for_a_running_model(monkeypatch, tmp_path):
    reg = _reg(monkeypatch)
    started, release = _blocking_run(monkeypatch)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (object(), str(scratch)))
    sid = primitives.open_model("Maize").session_id

    run_t, run_out = _in_thread(primitives.run_model, sid)
    assert started.wait(5)
    close_t, _ = _in_thread(primitives.close_model, sid)
    close_t.join(0.2)
    assert close_t.is_alive() and scratch.exists(), "scratch deleted under a running model"

    release.set()
    run_t.join(5)
    close_t.join(5)
    assert run_out["r"].ok and not scratch.exists() and reg.count() == 0


def test_eviction_skips_a_busy_session(monkeypatch):
    reg = _reg(monkeypatch, max_sessions=1)
    started, release = _blocking_run(monkeypatch)
    busy = primitives.open_model("Maize").session_id

    run_t, run_out = _in_thread(primitives.run_model, busy)
    assert started.wait(5)
    newer = primitives.open_model("Maize")  # over the cap: the busy session must survive
    assert newer.ok and reg.count() == 2
    assert reg.get(busy) is not None

    release.set()
    run_t.join(5)
    assert run_out["r"].ok
    primitives.open_model("Maize")  # now idle sessions can be evicted again
    assert reg.count() == 1


# --- process-wide engine lock ---------------------------------------------------------------
def _held_elsewhere() -> bool:
    """True if some other thread holds ENGINE_LOCK."""
    out = {}

    def probe():
        got = engine.ENGINE_LOCK.acquire(blocking=False)
        if got:
            engine.ENGINE_LOCK.release()
        out["held"] = not got

    t = threading.Thread(target=probe)
    t.start()
    t.join()
    return out["held"]


class _LockCheckingModel:
    def __init__(self):
        self.held: dict[str, bool] = {}

    def edit_model_by_path(self, path, clear_old=False, **changes):
        self.held["edit"] = _held_elsewhere()

    def add_report_variable(self, **kw):
        self.held["add_output"] = _held_elsewhere()

    def save(self, path, reload=True):
        self.held["save"] = _held_elsewhere()

    def run(self, verbose=False, timeout=None):
        self.held["run"] = _held_elsewhere()

    @property
    def results(self):
        return None


def test_engine_calls_hold_the_engine_lock():
    m = _LockCheckingModel()
    engine.edit_by_path(m, ".Clock", {"Start": "1990-01-01"})
    engine.add_report_vars(m, ["[Clock].Today"])
    engine.save_model_to(m, "x.apsimx")
    engine.run_model(m)
    assert m.held == {"edit": True, "add_output": True, "save": True, "run": True}
    assert not _held_elsewhere()  # released afterwards


def test_run_points_holds_the_engine_lock_while_running(monkeypatch):
    m = _LockCheckingModel()
    monkeypatch.setattr(engine, "ensure_engine", lambda: None)
    monkeypatch.setattr(engine, "load_model", lambda s, t="example": (m, None))
    monkeypatch.setattr(engine, "set_weather_web", lambda *a, **k: {"start": 1990, "end": 2000})
    monkeypatch.setattr(engine, "result_tables", lambda model: ["Report"])
    monkeypatch.setattr(engine, "results_frame", lambda model, name=None: None)
    rows = engine.run_points("Wheat", [{"lat": -27.2, "lon": 151.3}], "Yield", with_soil=False)
    assert m.held["run"] is True
    assert rows[0]["ok"] is False  # the fake produced no results; fail-closed per point
