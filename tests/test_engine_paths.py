"""Pure tests for finding APSIM on disk: the bin folder (find_apsim_bin) and the bundled
Examples (examples_dir). Each test builds a fake install under tmp_path and points the
real search patterns at it, so no APSIM is needed.
"""
from __future__ import annotations

import os
import sys

import pytest

from apsim_mcp import doctor, engine

POSIX_GLOBS = [p for p in engine._BIN_GLOBS if p.startswith("/")]


def _fake_bin(path, with_dll=True):
    """Make an APSIM-like bin folder. Models.dll is what marks a real install."""
    path.mkdir(parents=True, exist_ok=True)
    if with_dll:
        (path / "Models.dll").write_bytes(b"")
    return path


@pytest.fixture
def root(tmp_path, monkeypatch):
    """Re-root the absolute POSIX search patterns under tmp_path."""
    monkeypatch.delenv("APSIM_BIN_PATH", raising=False)
    monkeypatch.setattr(engine, "_BIN_GLOBS", [str(tmp_path) + p for p in POSIX_GLOBS])
    return tmp_path


# --- find_apsim_bin ---------------------------------------------------------
def test_env_var_wins(root, monkeypatch):
    _fake_bin(root / "usr/local/lib/apsim/2026.7.8065.0/bin")
    monkeypatch.setenv("APSIM_BIN_PATH", "/somewhere/else/bin")
    assert engine.find_apsim_bin() == "/somewhere/else/bin"


def test_nothing_installed(root):
    assert engine.find_apsim_bin() is None


def test_linux_deb_layout(root):
    b = _fake_bin(root / "usr/local/lib/apsim/2026.7.8065.0/bin")
    assert engine.find_apsim_bin() == str(b)


def test_macos_app_bundle(root):
    b = _fake_bin(root / "Applications/APSIM2026.7.8065.0.app/Contents/Resources/bin")
    assert engine.find_apsim_bin() == str(b)


def test_docker_image_flat_layout(root):
    b = _fake_bin(root / "opt/apsim")  # apsiminitiative/apsimng: no bin/ subfolder
    assert engine.find_apsim_bin() == str(b)


def test_skips_folder_without_models_dll(root):
    _fake_bin(root / "usr/local/lib/apsim/2026.10.8100.0/bin", with_dll=False)  # uninstalled
    keep = _fake_bin(root / "usr/local/lib/apsim/2026.7.8065.0/bin")
    _fake_bin(root / "opt/apsim-tools/bin", with_dll=False)  # unrelated folder
    assert engine.find_apsim_bin() == str(keep)


def test_newest_version_wins_numerically(root):
    _fake_bin(root / "usr/local/lib/apsim/2026.7.8065.0/bin")
    _fake_bin(root / "usr/local/lib/apsim/2025.12.7990.0/bin")
    newest = _fake_bin(root / "usr/local/lib/apsim/2026.10.8100.0/bin")
    # A plain string sort would pick 2026.7 here, because "7" > "1".
    assert engine.find_apsim_bin() == str(newest)


def test_versioned_install_beats_unversioned(root):
    _fake_bin(root / "opt/apsim")
    deb = _fake_bin(root / "usr/local/lib/apsim/2026.7.8065.0/bin")
    assert engine.find_apsim_bin() == str(deb)


def test_user_local_install(tmp_path, monkeypatch):
    monkeypatch.delenv("APSIM_BIN_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # expanduser on Windows
    monkeypatch.setattr(engine, "_BIN_GLOBS", [p for p in engine._BIN_GLOBS if p.startswith("~")])
    b = _fake_bin(tmp_path / "APSIM2026.7.8065.0" / "bin")
    assert engine.find_apsim_bin() == str(b)


def test_version_key():
    assert engine._version_key("/x/APSIM2026.10.8100.0/bin") > engine._version_key(
        "/x/APSIM2026.7.8065.0/bin")
    assert engine._version_key("/opt/apsim") < engine._version_key("/x/2020.1.1.0/bin")
    assert engine._newest([]) is None


# --- examples_dir -----------------------------------------------------------
@pytest.fixture
def no_apsimngpy(monkeypatch):
    """Make the apsimNGpy fallback unavailable, so only our own lookup is tested."""
    monkeypatch.setitem(sys.modules, "apsimNGpy.core.base_data", None)


def test_examples_beside_deb_bin(root, no_apsimngpy):
    _fake_bin(root / "usr/local/lib/apsim/2026.7.8065.0/bin")
    ex = root / "usr/local/lib/apsim/2026.7.8065.0/Examples"
    ex.mkdir()
    (ex / "Wheat.apsimx").write_text("{}")
    assert engine.examples_dir() == str(ex)
    assert engine.list_examples() == [{"name": "Wheat", "path": str(ex / "Wheat.apsimx")}]


def test_examples_beside_docker_bin(root, no_apsimngpy):
    _fake_bin(root / "opt/apsim")
    (root / "opt/Examples").mkdir()
    assert engine.examples_dir() == str(root / "opt/Examples")


def test_examples_missing(root, no_apsimngpy):
    _fake_bin(root / "opt/apsim")
    assert engine.examples_dir() is None
    assert engine.list_examples() == []


def test_examples_beside_bin_tolerates_trailing_slash(tmp_path):
    (tmp_path / "Examples").mkdir()
    assert engine.examples_beside_bin(str(tmp_path / "bin") + os.sep) == str(tmp_path / "Examples")
    assert engine.examples_beside_bin(None) is None


# --- doctor -----------------------------------------------------------------
def _doctor_env(monkeypatch, bin_path):
    monkeypatch.setattr(engine, "low_disk_volumes", lambda mg: [])
    monkeypatch.setattr(engine, "find_apsim_bin", lambda: bin_path)
    monkeypatch.setattr("apsim_mcp.server.load_dotenv", lambda *a, **k: None)


def test_doctor_reports_examples_row(tmp_path, monkeypatch):
    _doctor_env(monkeypatch, str(tmp_path / "bin"))
    (tmp_path / "Examples").mkdir()
    rows = {label: (ok, detail) for label, ok, detail in doctor.check()}
    assert rows["APSIM examples"] == (True, str(tmp_path / "Examples"))


def test_doctor_exits_nonzero_when_engine_missing(monkeypatch):
    _doctor_env(monkeypatch, None)
    with pytest.raises(SystemExit) as exc:
        doctor.main()
    assert exc.value.code == 1


def test_doctor_exits_zero_when_ready(tmp_path, monkeypatch):
    import types

    _doctor_env(monkeypatch, str(tmp_path / "bin"))
    monkeypatch.setitem(sys.modules, "apsimNGpy", types.ModuleType("apsimNGpy"))
    monkeypatch.setattr(engine, "check_engine_ready", lambda load_clr=False: None)
    monkeypatch.setattr(engine, "engine_version", lambda: None)
    with pytest.raises(SystemExit) as exc:
        doctor.main()
    assert exc.value.code == 0
