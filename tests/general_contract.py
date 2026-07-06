"""Shared honesty-contract oracle for the GENERAL primitive surface, reused by the example
smoke sweep (test_general_examples.py) and its standalone ``_main``. Kept out of a ``test_``
module (no collection side-effects) so the gate and the sweep import the SAME contract — two
copies would drift and could let the sweep pass under a weaker rule. This is the
general-surface analogue of ``region_contract`` for the grain path.
"""
from __future__ import annotations

import time
from typing import Any

from apsim_mcp import primitives


def run_example_inprocess(name: str) -> dict[str, Any]:
    """Drive one bundled example through open -> run -> read and return a result dict.
    A raised exception is captured as ``crash``: the primitive tools are contracted to
    fail-closed, so a raise is itself a violation, not an error to propagate."""
    t0 = time.time()
    sid = None
    try:
        opened = primitives.open_model(name, "example")
        if not opened.ok:
            return {"name": name, "opened": False, "reason": opened.error, "dt": time.time() - t0}
        sid = opened.session_id
        run = primitives.run_model(sid)
        out: dict[str, Any] = {
            "name": name, "opened": True, "ran": bool(run.ok), "reason": run.error,
            "n_tables": len(run.tables), "tables": run.tables,
            "model_source": (run.provenance or {}).get("model_source"),
        }
        if run.ok and run.tables:
            page = primitives.read_output(sid, table=run.tables[0]["name"], mode="summary")
            out["read_ok"] = bool(page.ok)
            out["read_summary"] = bool(page.ok and page.summary)
        out["dt"] = time.time() - t0
        return out
    except Exception as e:  # a raise == the tool did NOT fail-close
        return {"name": name, "crash": f"{type(e).__name__}: {e}"[:160], "dt": time.time() - t0}
    finally:
        if sid:
            try:
                primitives.close_model(sid)
            except Exception:
                pass


def check_general_contract(res: dict[str, Any]) -> tuple[str, list[str]]:
    """The honesty oracle. Returns ``(status, violations)``:

    * ``PASS``       — opened, ran, produced real tables (n_rows + columns) with provenance,
      and read_output summarised them;
    * ``FAILCLOSED`` — could not open or run, but said so honestly (a reason, no fabricated
      tables) — allowed, since some bundled examples need extra config to run;
    * ``FAIL``       — a hard violation: the tool raised, fabricated tables on a failed run,
      or reported success without real tables/provenance.
    """
    v: list[str] = []
    if res.get("crash"):
        return "FAIL", [f"tool raised instead of fail-closing: {res['crash']}"]

    if not res.get("opened"):
        if not res.get("reason"):
            v.append("open failed with no reason")
        return ("FAIL" if v else "FAILCLOSED"), v

    if res.get("ran"):
        if not res.get("n_tables"):
            v.append("run ok=True but produced no tables")
        for t in res.get("tables", []):
            if t.get("n_rows") is None or "columns" not in t:
                v.append(f"table {t.get('name')!r} missing n_rows/columns")
        if not res.get("model_source"):
            v.append("provenance missing model_source")
        if res.get("n_tables") and not res.get("read_ok"):
            v.append("produced tables but read_output failed")
        return ("FAIL" if v else "PASS"), v

    # opened but did not run — must be an honest fail-close
    if not res.get("reason"):
        v.append("run failed with no reason (fabricated silence)")
    if res.get("n_tables"):
        v.append("run failed yet reported tables (fabrication)")
    return ("FAIL" if v else "FAILCLOSED"), v
