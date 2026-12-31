"""Pure tests for the disk-preflight hardening: a full disk HANGS the CLR import (which no
try/except can unstick), so the engine must refuse up front with a clear, recoverable error,
doctor must stay import-safe, and scratch must be pinned off a possibly-full system drive.
All stdlib — no engine needed.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from collections import namedtuple

import pytest

from apsim_mcp import doctor, engine, server

_DU = namedtuple("usage", "total used free")
G = 1024 ** 3


# --- min_free_gb -----------------------------------------------------------
def test_min_free_gb_default_and_override(monkeypatch):
    monkeypatch.delenv("APSIM_MCP_MIN_FREE_GB", raising=False)
    assert engine.min_free_gb() == 2.0
    monkeypatch.setenv("APSIM_MCP_MIN_FREE_GB", "0.5")
    assert engine.min_free_gb() == 0.5
    monkeypatch.setenv("APSIM_MCP_MIN_FREE_GB", "junk")
    assert engine.min_free_gb() == 2.0  # bad value falls back, never raises


# --- low_disk_volumes ------------------------------------------------------
def test_low_disk_volumes_flags_below_threshold(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "workdir", lambda: str(tmp_path))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.delenv("SystemDrive", raising=False)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: _DU(100 * G, 99 * G, int(0.3 * G)))
    low = engine.low_disk_volumes(2.0)
    assert len(low) == 1 and low[0][1] == 0.3  # workdir + tempdir dedup to one volume


def test_low_disk_volumes_empty_when_ample(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "workdir", lambda: str(tmp_path))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.delenv("SystemDrive", raising=False)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: _DU(100 * G, 0, 50 * G))
    assert engine.low_disk_volumes(2.0) == []


def test_low_disk_volumes_unstatable_volume_is_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "workdir", lambda: str(tmp_path))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.delenv("SystemDrive", raising=False)

    def boom(p):
        raise OSError("cannot stat")

    monkeypatch.setattr(shutil, "disk_usage", boom)
    assert engine.low_disk_volumes(2.0) == []  # a volume we can't stat never blocks a run


@pytest.mark.skipif(os.name != "nt", reason="SystemDrive semantics are Windows-specific")
def test_low_disk_volumes_includes_system_drive(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "workdir", lambda: str(tmp_path))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("SystemDrive", "C:")

    def fake_du(p):
        anchor = os.path.splitdrive(os.path.abspath(p))[0].upper()
        return _DU(200 * G, 0, int(0.3 * G if anchor == "C:" else 80 * G))

    monkeypatch.setattr(shutil, "disk_usage", fake_du)
    drives = {os.path.splitdrive(os.path.abspath(p))[0].upper()
              for p, _ in engine.low_disk_volumes(2.0)}
    assert "C:" in drives  # checked even if TEMP/workdir were redirected elsewhere


# --- _pin_scratch_dirs -----------------------------------------------------
def test_pin_scratch_dirs_sets_dotnet_and_unset_temp(monkeypatch, tmp_path):
    wd = str(tmp_path / "wd")
    os.makedirs(wd, exist_ok=True)
    monkeypatch.setattr(engine, "workdir", lambda: wd)
    for v in ("DOTNET_BUNDLE_EXTRACT_BASE_DIR", "TMP", "TEMP"):
        monkeypatch.delenv(v, raising=False)
    engine._pin_scratch_dirs()
    assert os.environ["DOTNET_BUNDLE_EXTRACT_BASE_DIR"] == os.path.join(wd, "dotnet")
    assert os.path.isdir(os.path.join(wd, "dotnet"))
    assert os.environ["TMP"] == wd and os.environ["TEMP"] == wd  # unset -> workdir


@pytest.mark.skipif(os.name != "nt", reason="system-drive TEMP handling is Windows-specific")
def test_pin_scratch_dirs_moves_only_system_drive_temp(monkeypatch, tmp_path):
    wd = str(tmp_path / "wd")
    os.makedirs(wd, exist_ok=True)
    monkeypatch.setattr(engine, "workdir", lambda: wd)
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setenv("TEMP", "D:\\my-temp")        # explicit, off C: -> keep
    monkeypatch.setenv("TMP", "C:\\Windows\\Temp")   # on C: -> move to the workdir volume
    engine._pin_scratch_dirs()
    assert os.environ["TEMP"] == "D:\\my-temp"
    assert os.environ["TMP"] == wd


# --- check_engine_ready disk gate ------------------------------------------
def test_check_engine_ready_refuses_on_low_disk(monkeypatch):
    monkeypatch.setattr(engine, "min_free_gb", lambda: 2.0)
    monkeypatch.setattr(engine, "low_disk_volumes", lambda mg: [("C:\\", 0.30)])
    reason = engine.check_engine_ready()
    # returns the disk message BEFORE importing apsimNGpy (which is installed here, so a
    # non-short-circuit would have returned None / the bin message instead)
    assert reason and "0.30 GB free" in reason and "hangs" in reason


# --- doctor: disk-first + import-safe --------------------------------------
def test_doctor_low_disk_skips_apsim_import(monkeypatch):
    monkeypatch.setattr(engine, "min_free_gb", lambda: 2.0)
    monkeypatch.setattr(engine, "low_disk_volumes", lambda mg: [("C:\\", 0.30)])
    d = {label: (ok, detail) for label, ok, detail in doctor.check()}
    assert d["Disk free"][0] is False and "0.30 GB" in d["Disk free"][1]
    ap = next(v for k, v in d.items() if k.startswith("apsimNGpy"))
    assert ap[0] is False and "SKIP" in ap[1].upper()  # import not attempted on a full disk


def test_doctor_disk_ok_row(monkeypatch):
    import sys
    import types

    monkeypatch.setattr(engine, "min_free_gb", lambda: 2.0)
    monkeypatch.setattr(engine, "low_disk_volumes", lambda mg: [])
    # stub the heavy import so this stays a pure, fast test
    monkeypatch.setitem(sys.modules, "apsimNGpy", types.ModuleType("apsimNGpy"))
    # doctor's engine row runs the server's own readiness check (with .NET loading)
    monkeypatch.setattr(engine, "check_engine_ready", lambda load_clr=False: None)
    monkeypatch.setattr(engine, "engine_version", lambda: "2026.7.8065.0")
    d = {label: (ok, detail) for label, ok, detail in doctor.check()}
    assert d["Disk free"][0] is True and "free" in d["Disk free"][1]
    ap = next(v for k, v in d.items() if k.startswith("apsimNGpy"))
    assert ap[0] is True


# --- server._warm_engine: eager main-thread load ---------------------------
def test_warm_engine_calls_ensure_engine(monkeypatch):
    monkeypatch.delenv("APSIM_MCP_NO_WARMUP", raising=False)
    called = []
    monkeypatch.setattr(engine, "ensure_engine", lambda: called.append(1))
    server._warm_engine()
    assert called == [1]  # warms the engine on the (main) thread that calls it


def test_warm_engine_skipped_by_env(monkeypatch):
    monkeypatch.setenv("APSIM_MCP_NO_WARMUP", "1")
    called = []
    monkeypatch.setattr(engine, "ensure_engine", lambda: called.append(1))
    server._warm_engine()
    assert called == []  # opt-out never touches the engine


def test_warm_engine_swallows_errors(monkeypatch):
    monkeypatch.delenv("APSIM_MCP_NO_WARMUP", raising=False)

    def boom():
        raise RuntimeError("engine unavailable")

    monkeypatch.setattr(engine, "ensure_engine", boom)
    server._warm_engine()  # best-effort: must NOT raise, so the server still starts
