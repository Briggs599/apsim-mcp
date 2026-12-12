"""SessionRegistry tests (session.py) — pure: no engine, no pandas.

An injectable clock + deterministic id_gen make TTL/LRU eviction fully deterministic;
scratch dirs are real tmp_path subdirs so _cleanup's rmtree acts on something and we can
assert removal. Session carries a non-serialisable run_lock, so we assert fields (never asdict).
"""

from __future__ import annotations

import itertools
import os

from apsim_mcp.session import SessionRegistry


class _Clock:
    """A settable clock callable for deterministic TTL/LRU tests."""

    def __init__(self, t: float = 1000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t


def _idgen(prefix: str = "S"):
    c = itertools.count(1)
    return lambda: f"{prefix}{next(c)}"


def _scratch(tmp_path, name: str) -> str:
    d = tmp_path / name
    d.mkdir()
    return str(d)


def test_open_registers_and_sets_fields(tmp_path):
    clk = _Clock(1000.0)
    reg = SessionRegistry(clock=clk, id_gen=_idgen())
    scr = _scratch(tmp_path, "a")
    s = reg.open("MODEL", "Maize", scr)
    assert s.id == "S1"
    assert s.model == "MODEL" and s.source == "Maize" and s.scratch_dir == scr
    assert s.created_at == 1000.0 and s.last_used == 1000.0
    assert s.edits == [] and s.n_runs == 0 and s.last_run_id is None
    assert reg.count() == 1
    assert reg.get("S1") is s


def test_default_id_scheme_without_idgen(tmp_path):
    reg = SessionRegistry()  # no id_gen -> short random ids
    s1 = reg.open("m", "src", _scratch(tmp_path, "a"))
    s2 = reg.open("m", "src", _scratch(tmp_path, "b"))
    assert s1.id.startswith("sess_") and len(s1.id) == len("sess_") + 12
    assert s1.id != s2.id


def test_ids_differ_across_registries(tmp_path):
    # A restart builds a new registry; its first id must not match the old one's.
    first = SessionRegistry().open("m", "src", _scratch(tmp_path, "a")).id
    again = SessionRegistry().open("m", "src", _scratch(tmp_path, "b")).id
    assert first != again


def test_get_unknown_returns_none():
    assert SessionRegistry().get("nope") is None


def test_get_refreshes_last_used(tmp_path):
    clk = _Clock(1000.0)
    reg = SessionRegistry(clock=clk, id_gen=_idgen())
    reg.open("m", "src", _scratch(tmp_path, "a"))
    clk.t = 1234.0
    s = reg.get("S1")
    assert s is not None and s.last_used == 1234.0


def test_close_idempotent_and_cleans_scratch(tmp_path):
    reg = SessionRegistry(id_gen=_idgen())
    scr = _scratch(tmp_path, "a")
    reg.open("m", "src", scr)
    assert os.path.isdir(scr)
    assert reg.close("S1") is True
    assert reg.count() == 0
    assert not os.path.isdir(scr)  # scratch removed on close
    assert reg.close("S1") is False  # idempotent


def test_close_unknown_returns_false():
    assert SessionRegistry().close("nope") is False


def test_ttl_eviction_on_get(tmp_path):
    clk = _Clock(1000.0)
    reg = SessionRegistry(ttl_seconds=100, clock=clk, id_gen=_idgen())
    scr = _scratch(tmp_path, "a")
    reg.open("m", "src", scr)
    clk.t = 1101.0  # now - last_used = 101 > ttl
    assert reg.get("S1") is None
    assert reg.count() == 0
    assert not os.path.isdir(scr)


def test_ttl_boundary_is_strict_gt(tmp_path):
    clk = _Clock(1000.0)
    reg = SessionRegistry(ttl_seconds=100, clock=clk, id_gen=_idgen())
    reg.open("m", "src", _scratch(tmp_path, "a"))
    clk.t = 1100.0  # exactly ttl: 100 is NOT > 100 -> still alive
    assert reg.get("S1") is not None


def test_ttl_eviction_runs_inside_open(tmp_path):
    clk = _Clock(1000.0)
    reg = SessionRegistry(ttl_seconds=100, clock=clk, id_gen=_idgen())
    scr_a = _scratch(tmp_path, "a")
    reg.open("m", "A", scr_a)
    clk.t = 1200.0
    reg.open("m", "B", _scratch(tmp_path, "b"))  # eviction happens on open, not only get
    assert reg.get("S1") is None  # A expired + swept
    assert reg.count() == 1
    assert not os.path.isdir(scr_a)


def test_lru_eviction_picks_least_recently_used(tmp_path):
    clk = _Clock(1000.0)
    reg = SessionRegistry(max_sessions=2, ttl_seconds=10 ** 9, clock=clk, id_gen=_idgen())
    reg.open("m", "A", _scratch(tmp_path, "a"))            # S1 @1000
    clk.t = 1001.0
    scr_b = _scratch(tmp_path, "b")
    reg.open("m", "B", scr_b)                              # S2 @1001
    clk.t = 1002.0
    reg.get("S1")                                          # touch A -> A MRU (1002), B LRU (1001)
    clk.t = 1003.0
    reg.open("m", "C", _scratch(tmp_path, "c"))            # S3 @1003 -> evict LRU (B/S2)
    assert reg.get("S1") is not None                       # A survives
    assert reg.get("S2") is None                           # B evicted
    assert reg.get("S3") is not None                       # newly-added MRU never evicted
    assert reg.count() == 2
    assert not os.path.isdir(scr_b)                        # B's scratch cleaned


def test_lru_evicts_one_per_insert(tmp_path):
    reg = SessionRegistry(max_sessions=2, ttl_seconds=10 ** 9, id_gen=_idgen())
    reg.open("m", "A", _scratch(tmp_path, "a"))
    reg.open("m", "B", _scratch(tmp_path, "b"))
    reg.open("m", "C", _scratch(tmp_path, "c"))  # one over cap -> exactly one eviction
    assert reg.count() == 2


def test_log_edit_is_append_only(tmp_path):
    reg = SessionRegistry(id_gen=_idgen())
    s = reg.open("m", "src", _scratch(tmp_path, "a"))
    s.log_edit("[Clock]", {"property": "Start", "from": "2000", "to": "1995"})
    s.log_edit("Report", {"added_variables": ["x"], "events": None})
    assert s.edits == [
        {"target": "[Clock]", "property": "Start", "from": "2000", "to": "1995"},
        {"target": "Report", "added_variables": ["x"], "events": None},
    ]


def test_cleanup_never_raises_on_missing_dir():
    reg = SessionRegistry(id_gen=_idgen())
    s = reg.open("m", "src", "/no/such/dir/apsim_mcp_xyz_does_not_exist")
    assert reg.close(s.id) is True  # ignore_errors=True -> no exception
