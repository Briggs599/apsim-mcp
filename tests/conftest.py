"""Make ``src/`` importable without requiring an editable install."""

import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def _no_leaked_apsim_path(monkeypatch):
    """engine._prepare_apsimngpy_import sets APSIM_PATH for apsimNGpy when it finds an
    install. Undo it after each test, so a fake install from one test can't leak."""
    monkeypatch.delenv("APSIM_PATH", raising=False)


def pytest_runtest_setup(item):
    """Skip engine tests before their body runs when no engine is configured. Their
    pytest.importorskip("apsimNGpy") would otherwise import apsimNGpy, which on Windows
    searches every drive for APSIM and takes minutes."""
    if item.get_closest_marker("engine") and not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH to run the engine tests")
