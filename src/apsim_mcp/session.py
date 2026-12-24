"""In-process session registry for the general (primitive) APSIM interface.

The general workflow is stateful: ``open_model -> describe -> edit -> add_output -> run ->
read``. A :class:`Session` holds a live apsimNGpy model object plus its isolated scratch
dir, an append-only **edit log** (the provenance backbone — the general form of "report
what actually ran"), and last-run bookkeeping. The :class:`SessionRegistry` keys sessions
by an opaque id, evicts idle ones (TTL) and the least-recently-used when over capacity, and
cleans each evicted session's scratch dir.

Deliberately dependency-free: it holds NO apsimNGpy import (the model object is created by
``engine.py`` and handed in as an opaque value), so this module imports in the pure test
suite. The clock and id generator are injectable for deterministic tests.
"""

from __future__ import annotations

import atexit
import logging
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Session:
    """One loaded model and everything a general run needs to stay honest about it."""

    id: str
    model: Any                       # apsimNGpy model object (opaque to this module)
    source: str                      # example name / uploaded path / server path
    scratch_dir: str                 # isolated, non-cloud-synced working dir
    created_at: float
    last_used: float
    edits: list[dict[str, Any]] = field(default_factory=list)   # append-only edit log
    last_run_id: Optional[str] = None
    n_runs: int = 0
    # The newest run_model call failed, so stored results are older than the model's state.
    last_attempt_failed: bool = False
    # Taken when the last successful run finished: its provenance (edits included) and the
    # factor columns it added. read_output reports these, not edits made since.
    run_provenance: Optional[dict[str, Any]] = None
    run_factor_columns: list[str] = field(default_factory=list)
    # After a factorial run, the ExperimentManager that holds the results (its frames
    # carry a column per factor). None => read results from `model` (a single run).
    results_model: Any = None
    # Where the attached weather and soil came from, for provenance. Set by
    # set_weather / set_soil; None means the shipped model's own.
    weather_source: Optional[str] = None
    weather_years: Optional[str] = None
    soil_source: Optional[str] = None
    # Stored runs, oldest first (history.RunRecord). Capped by history.max_runs(); each
    # run's tables live under scratch_dir/runs/, so closing the session deletes them too.
    runs: list[Any] = field(default_factory=list)

    def __post_init__(self) -> None:
        # One tool at a time per session. fastmcp 4 runs tools in worker threads, so without
        # this an edit or save could change the model mid-run, or a close could delete the
        # scratch dir under a run. Every primitive that touches the model holds it (see
        # primitives._session_locked). Re-entrant, so a locked tool can call another.
        # Not a dataclass field so it never leaks into asdict/serialisation.
        self.run_lock = threading.RLock()

    def busy(self) -> bool:
        """True if another thread is using this session right now."""
        if self.run_lock.acquire(blocking=False):
            self.run_lock.release()
            return False
        return True

    def log_edit(self, target: str, change: dict[str, Any]) -> None:
        """Append an edit to the provenance log."""
        entry = {"target": target}
        entry.update(change)
        self.edits.append(entry)


class SessionRegistry:
    """Thread-safe registry of open sessions with TTL + LRU eviction."""

    def __init__(
        self,
        *,
        max_sessions: int = 8,
        ttl_seconds: float = 1800.0,
        clock: Callable[[], float] = time.time,
        id_gen: Optional[Callable[[], str]] = None,
    ) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()
        self._max = max_sessions
        self._ttl = ttl_seconds
        self._clock = clock
        self._id_gen = id_gen

    def _new_id(self) -> str:
        """A short random id. Counting from 1 made a new process reuse the ids of the
        last one, so a client holding 'sess_0001' from before a restart silently got a
        different model."""
        if self._id_gen:
            return self._id_gen()
        while True:
            sid = f"sess_{uuid.uuid4().hex[:12]}"
            if sid not in self._sessions:
                return sid

    def open(self, model: Any, source: str, scratch_dir: str) -> Session:
        """Register a freshly-loaded model and return its Session handle."""
        now = self._clock()
        with self._lock:
            sess = Session(
                id=self._new_id(), model=model, source=source,
                scratch_dir=scratch_dir, created_at=now, last_used=now,
            )
            self._sessions[sess.id] = sess
            self._evict_locked(now, keep=sess.id)  # enforce TTL + capacity, never on the new one
            return sess

    def get(self, session_id: str) -> Optional[Session]:
        """Return a live session and mark it used, or None if unknown/expired."""
        now = self._clock()
        with self._lock:
            self._evict_locked(now)
            sess = self._sessions.get(session_id)
            if sess is not None:
                sess.last_used = now
            return sess

    def touch(self, sess: Session) -> None:
        """Mark a session used now. Called when a tool ends, so the idle time after a long
        run counts from its end, not its start."""
        with self._lock:
            sess.last_used = self._clock()

    def close(self, session_id: str) -> bool:
        """Close a session and clean its scratch dir. True if it existed. If a tool is using
        the session, this waits for it to finish before deleting anything."""
        with self._lock:
            sess = self._sessions.pop(session_id, None)
        if sess is None:
            return False
        with sess.run_lock:
            _cleanup(sess)
        return True

    def close_all(self) -> int:
        """Close every session and clean its scratch dir. Runs at interpreter exit so a
        normal shutdown leaves no scratch behind. Returns how many were closed."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for sess in sessions:
            _cleanup(sess)
        return len(sessions)

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def _evict_locked(self, now: float, keep: Optional[str] = None) -> None:
        """Caller must hold self._lock. Drop TTL-expired sessions, then LRU over cap.
        A busy session (a tool is using it) is never evicted; the registry may run over
        its cap until that tool finishes."""
        for sid in [s.id for s in self._sessions.values()
                    if now - s.last_used > self._ttl and not s.busy()]:
            _cleanup(self._sessions.pop(sid))
        while len(self._sessions) > self._max:
            idle = [s for s in self._sessions.values() if s.id != keep and not s.busy()]
            if not idle:
                break
            lru = min(idle, key=lambda s: s.last_used)
            _cleanup(self._sessions.pop(lru.id))


_log = logging.getLogger("apsim_mcp")


def remove_dir(path: Optional[str]) -> bool:
    """Delete a scratch dir; never raises. Logs a warning when something is left behind
    (on Windows a results DB can still be locked), so leaks are visible. True if gone."""
    if not path:
        return True
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass
    if os.path.exists(path):
        _log.warning("could not fully remove scratch dir %s (a file may still be open); "
                     "delete it by hand once the server stops.", path)
        return False
    return True


def _cleanup(sess: Session) -> None:
    """Best-effort removal of a session's scratch dir; never raises."""
    remove_dir(sess.scratch_dir)


# Module-level default registry the primitive tools use. Tests may construct their own
# SessionRegistry with an injected clock/id_gen for determinism.
REGISTRY = SessionRegistry()
atexit.register(REGISTRY.close_all)
