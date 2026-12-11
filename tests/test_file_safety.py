"""File-safety tests: saving, path resolution, the upload jail, scratch cleanup, .env
loading and session ids. All pure: fakes stand in for apsimNGpy, using its real method
signatures (apsimNGpy 1.5.6), so no engine is needed.
"""
from __future__ import annotations

import pytest

from apsim_mcp import engine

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
