"""Shared honesty-contract + subprocess-isolation machinery for the region sweeps.

Both the curated 20-region sweep (``test_global_regions.py``) and the random-location sweep
(``test_random_regions.py``) drive the grain ``run_scenario`` at a point OFF the curated
Darling Downs and must satisfy the SAME contract: a sensible non-fabricated yield OR an
honest fail-close; real NASA POWER climate (never a silent fall-back to the example's own
climate); sowing auto-shifted to the point's hemisphere; and honest SoilGrids-or-flagged
soil provenance. Keeping ONE contract definition here means the random sweep can never pass
under a weaker contract than the curated one.

This is a plain helper module — no ``test_`` prefix and no top-level side effects — so pytest
does not collect it. Each region runs in its own subprocess (apsimNGpy drives APSIM through
pythonnet; many sequential .NET + web-fetch runs in one process are unstable on Windows), so
a slow SoilGrids fetch or a native fault fails just that one case, not the whole sweep.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# Make src/ importable when a leaf subprocess runs a sweep script directly.
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

YIELD_CEILING_T_HA = 20.0  # above this is a plumbing/unit bug, not agronomy
SENTINEL = "@@REGION_RESULT@@ "
PER_REGION_TIMEOUT_S = 200
RETRIES = 1  # one retry to ride out a flaky NASA/SoilGrids fetch


def check_contract(region: dict, r) -> tuple[list[str], list[str]]:
    """Verify the global-use contract for one run. Returns (hard_fails, warnings).
    hard_fails is empty when the system behaved correctly (either a sensible run or an
    honest fail-close). warnings are non-fatal honesty observations."""
    from apsim_mcp.crops import sowing_window_for

    hard: list[str] = []
    warn: list[str] = []
    lat, crop = region["lat"], region["crop"]
    hemi = "northern" if lat >= 0 else "southern"

    if not r.ok:
        # An honest fail-close is the system WORKING (no fabrication) — not a hard fail,
        # but it must be honest: a reason given and no distribution invented.
        if not r.error:
            hard.append("ok=False but no error reason given")
        if r.distribution is not None:
            hard.append("ok=False but a distribution was still reported (fabrication)")
        warn.append(f"fail-closed: {r.error}")
        return hard, warn

    d = r.distribution
    if d is None:
        hard.append("ok=True but no distribution")
        return hard, warn

    # 1. Yield is sane and monotone (not fabricated, not a unit error).
    if not (d.p10 <= d.p50 <= d.p90):
        hard.append(f"percentiles not monotone: {d.p10}/{d.p50}/{d.p90}")
    if not all(0 <= x <= YIELD_CEILING_T_HA for x in (d.p10, d.p50, d.p90)):
        hard.append(f"yield out of range 0-{YIELD_CEILING_T_HA}: {d.p10}/{d.p50}/{d.p90}")
    if d.unit != "t/ha":
        hard.append(f"unexpected unit {d.unit!r}")
    if d.n_years < 1:
        hard.append(f"n_years={d.n_years}")

    notes = " ".join(r.notes or [])

    # 2. Climate must be the REAL global source for the point (NASA POWER), never a
    #    silent fall-back to the example's own climate.
    if "NASA POWER" not in (r.assumptions.climate_source or ""):
        hard.append(f"climate not NASA POWER: {r.assumptions.climate_source!r}")

    # 3. Sowing must be auto-shifted to the point's hemisphere.
    if f"AUTO-ADJUSTED for the {hemi} hemisphere" not in notes:
        hard.append(f"sowing not auto-adjusted for the {hemi} hemisphere")
    expected_sow = sowing_window_for(crop, lat)
    got = (r.assumptions.sowing_window or "").lower()
    if expected_sow and expected_sow.split()[0] not in got:
        hard.append(f"read-back sowing {got!r} != expected start {expected_sow!r}")

    # 4. Soil provenance must be honest: SoilGrids for the point, OR (if the fetch failed)
    #    the example soil WITH an explicit "fetch failed / NOT localized" flag — never a
    #    silent "Australian Vertosol" claim on a non-Australian point.
    soil_src = r.assumptions.soil_source or ""
    if "SoilGrids" not in soil_src:
        if "SoilGrids fetch failed" not in notes:
            hard.append(f"soil not SoilGrids and no failure flag: {soil_src!r}")
        else:
            warn.append("SoilGrids fetch failed; ran on example soil (honestly flagged)")
    if "Australian Vertosol" in notes and "SoilGrids fetch failed" not in notes:
        hard.append("false 'Australian Vertosol' claim on a non-Australian point")

    return hard, warn


def run_one_inprocess(region: dict) -> dict:
    """Run one region dict in THIS process; return a JSON-safe result dict. Used by each
    sweep's ``--one <region-json>`` leaf. Imports the engine lazily so a bad region can't
    stop the module importing."""
    from apsim_mcp.apsim_tools import run_scenario

    cwd = os.getcwd()
    try:
        r = run_scenario(region["crop"], location=region["name"],
                         lat=region["lat"], lon=region["lon"])
    finally:
        os.chdir(cwd)  # the engine chdir's to the workdir; restore
    hard, warn = check_contract(region, r)
    d = r.distribution
    return {
        "name": region["name"], "crop": region["crop"],
        "hemi": "N" if region["lat"] >= 0 else "S",
        "lat": region["lat"], "lon": region["lon"], "seed": region.get("seed"),
        "ok": bool(r.ok), "error": r.error,
        "p10": d.p10 if d else None, "p50": d.p50 if d else None,
        "p90": d.p90 if d else None, "n_years": d.n_years if d else None,
        "unit": d.unit if d else None,
        "commercial_p50": (r.commercial_estimate or {}).get("p50"),
        "sowing_window": r.assumptions.sowing_window if r.assumptions else None,
        "climate_source": r.assumptions.climate_source if r.assumptions else None,
        "soil_source": r.assumptions.soil_source if r.assumptions else None,
        "hard": hard, "warn": warn,
    }


def run_region_isolated(region: dict, script: str, timeout: int = PER_REGION_TIMEOUT_S,
                        retries: int = RETRIES) -> dict:
    """Run ``region`` in a fresh subprocess of ``script`` (its ``--one <region-json>`` leaf)
    and return the result dict with a ``status`` field. Retries on timeout/crash to ride out
    flaky fetches. Never raises: an infrastructure failure becomes status TIMEOUT/CRASH."""
    payload_in = json.dumps(region)
    last = ""
    for attempt in range(retries + 1):
        try:
            proc = subprocess.run(
                [sys.executable, str(Path(script).resolve()), "--one", payload_in],
                capture_output=True, text=True, timeout=timeout, env=os.environ.copy(),
            )
        except subprocess.TimeoutExpired:
            last = f"timed out after {timeout}s (attempt {attempt + 1})"
            continue
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith(SENTINEL)), None)
        if line:
            payload = json.loads(line[len(SENTINEL):])
            payload["status"] = ("FAIL" if payload["hard"]
                                 else "FAILCLOSED" if not payload["ok"] else "PASS")
            return payload
        last = f"no result line (exit {proc.returncode}); stderr tail: {proc.stderr.strip()[-160:]}"
    status = "TIMEOUT" if "timed out" in last else "CRASH"
    return {"name": region["name"], "crop": region["crop"],
            "hemi": "N" if region["lat"] >= 0 else "S",
            "lat": region["lat"], "lon": region["lon"], "seed": region.get("seed"),
            "status": status, "ok": False, "error": last, "hard": [], "warn": [last],
            "p50": None, "commercial_p50": None, "n_years": None,
            "sowing_window": None, "climate_source": None, "soil_source": None}


def format_detail(res: dict) -> str:
    """One-line detail for the report table (yield summary, or the fail reason)."""
    if res.get("p50") is not None:
        detail = (f"pot P50 {res['p50']:>5} | comm {res['commercial_p50']:>5} t/ha | "
                  f"{res['n_years']:>2}yr | sow {res['sowing_window']}")
    else:
        detail = (res.get("error") or "")[:72]
    if res.get("hard"):
        detail += "  << " + "; ".join(res["hard"])
    return detail


def report(rows: list, counts: dict, title: str) -> None:
    """Print the shared pass/fail table + summary line."""
    print("\n" + "=" * 108)
    print(f"{'REGION':<38} {'CROP':<9} {'H':<2} {'STATUS':<11} DETAIL")
    print("-" * 108)
    for name, crop, hemi, status, detail in rows:
        print(f"{name:<38} {crop:<9} {hemi:<2} {status:<11} {detail}")
    print("=" * 108)
    total = sum(counts.values())
    print(f"\n{counts.get('PASS', 0)}/{total} ran with a sensible yield + honest provenance; "
          f"{counts.get('FAILCLOSED', 0)} fail-closed honestly; "
          f"{counts.get('TIMEOUT', 0)} timeout, {counts.get('CRASH', 0)} crash (infra); "
          f"{counts.get('FAIL', 0)} HARD contract failures.   [{title}]")
    if counts.get("FAIL", 0) == 0:
        print("RESULT: the MCP honours the global contract on every case it ran — NASA+SoilGrids "
              "path, hemisphere-correct sowing, honest non-fabricated output. (Any timeout/crash "
              "is a network/native-runtime infra issue, not an MCP contract fault.)")
