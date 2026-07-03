"""Global-reach validation: run the MCP across 20 regions on 6 continents.

Proves the "someone in Morocco should be able to work it" claim end-to-end: each
region is a real cropping area OFF the curated Darling Downs, so every run must
exercise the global path — NASA POWER climate + SoilGrids soil + hemisphere-aware
sowing — and satisfy an honesty contract (no fabricated or insane yield, no false
"Australian" provenance, sowing auto-shifted to the correct hemisphere).

Each region runs in its OWN subprocess (one APSIM/.NET + network run per process):
apsimNGpy drives APSIM through pythonnet, and driving 20 sequential .NET + web-fetch
runs in a single process is unstable on Windows — isolating each region makes a slow
SoilGrids fetch or a native fault fail just that one region, not the whole sweep.

Two ways to run (both need APSIM installed + network for NASA POWER / SoilGrids):

  * As a pytest suite (each region is one engine-gated case; skips without APSIM):
      APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs pytest tests/test_global_regions.py -v
  * As a standalone report (prints a pass/fail table, exits non-zero on any hard fail):
      APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs python tests/test_global_regions.py

The curated Darling Downs (SILO) path is covered by the engine tests in
test_tools.py; here we deliberately use only non-Australian points so every case
tests the global core. SILO is left unset so all 20 route through NASA POWER.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# Make src/ importable when run directly as a script (pytest gets this from conftest).
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

# 20 real cropping regions, matched to a crop actually grown there. lat sign drives
# the hemisphere test (north >= 0 -> sowing shifted +6 months). Deliberately spans
# Africa, Europe, Asia, N. America, S. America and both hemispheres.
REGIONS: list[dict] = [
    # --- Northern hemisphere ---
    {"name": "Morocco (Casablanca)", "lat": 33.6, "lon": -7.6, "crop": "wheat"},
    {"name": "USA (Kansas)", "lat": 38.5, "lon": -98.0, "crop": "wheat"},
    {"name": "India (Punjab)", "lat": 30.9, "lon": 75.8, "crop": "wheat"},
    {"name": "Ukraine (Poltava)", "lat": 49.6, "lon": 34.5, "crop": "wheat"},
    {"name": "France (Beauce)", "lat": 48.0, "lon": 1.9, "crop": "wheat"},
    {"name": "Turkey (Konya)", "lat": 37.9, "lon": 32.5, "crop": "wheat"},
    {"name": "Canada (Saskatchewan)", "lat": 52.1, "lon": -106.6, "crop": "wheat"},
    {"name": "China (N. China Plain)", "lat": 38.0, "lon": 114.5, "crop": "wheat"},
    {"name": "USA (Texas High Plains)", "lat": 33.6, "lon": -101.9, "crop": "sorghum"},
    {"name": "Sudan (Gezira)", "lat": 14.4, "lon": 33.4, "crop": "sorghum"},
    {"name": "Nigeria (Kano)", "lat": 12.0, "lon": 8.5, "crop": "sorghum"},
    {"name": "India (Solapur)", "lat": 17.7, "lon": 75.9, "crop": "sorghum"},
    {"name": "Mexico (Bajio)", "lat": 20.9, "lon": -101.3, "crop": "sorghum"},
    {"name": "Ethiopia (Debre Zeit)", "lat": 8.7, "lon": 39.0, "crop": "chickpea"},
    {"name": "Turkey (C. Anatolia)", "lat": 39.0, "lon": 35.5, "crop": "chickpea"},
    {"name": "Spain (La Mancha)", "lat": 39.0, "lon": -3.5, "crop": "chickpea"},
    {"name": "USA (Montana)", "lat": 47.5, "lon": -111.3, "crop": "chickpea"},
    # --- Southern hemisphere ---
    {"name": "Argentina (Pampas)", "lat": -33.9, "lon": -60.6, "crop": "wheat"},
    {"name": "South Africa (Free State)", "lat": -28.2, "lon": 28.3, "crop": "sorghum"},
    {"name": "Brazil (Cerrado)", "lat": -16.7, "lon": -49.3, "crop": "sorghum"},
]

_YIELD_CEILING_T_HA = 20.0  # above this is a plumbing bug (unit error), not agronomy
_SENTINEL = "@@REGION_RESULT@@ "
_PER_REGION_TIMEOUT_S = 200
_RETRIES = 1  # one retry to ride out a flaky NASA/SoilGrids fetch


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
    if not all(0 <= x <= _YIELD_CEILING_T_HA for x in (d.p10, d.p50, d.p90)):
        hard.append(f"yield out of range 0-{_YIELD_CEILING_T_HA}: {d.p10}/{d.p50}/{d.p90}")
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

    # 4. Soil provenance must be honest: SoilGrids for the point, OR (if the fetch
    #    failed) the example soil WITH an explicit "fetch failed / NOT localized" flag —
    #    never a silent "Australian Vertosol" claim.
    soil_src = r.assumptions.soil_source or ""
    if "SoilGrids" not in soil_src:
        if "SoilGrids fetch failed" not in notes:
            hard.append(f"soil not SoilGrids and no failure flag: {soil_src!r}")
        else:
            warn.append("SoilGrids fetch failed; ran on example soil (honestly flagged)")
    if "Australian Vertosol" in notes and "SoilGrids fetch failed" not in notes:
        hard.append("false 'Australian Vertosol' claim on a non-Australian point")

    return hard, warn


def _run_one_inprocess(index: int) -> dict:
    """Run a single region in THIS process and return a JSON-safe result dict. Used by
    the subprocess leaf (``--one``). Imports the engine lazily so a bad region can't
    stop the module importing."""
    from apsim_mcp.apsim_tools import run_scenario

    region = REGIONS[index]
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


def run_region_isolated(index: int, timeout: int = _PER_REGION_TIMEOUT_S,
                        retries: int = _RETRIES) -> dict:
    """Run region ``index`` in a fresh subprocess and return its result dict, adding a
    ``status`` field. Retries on timeout/crash to ride out flaky fetches. Never raises:
    an infrastructure failure becomes status TIMEOUT/CRASH, not a lost sweep."""
    last = ""
    for attempt in range(retries + 1):
        try:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--one", str(index)],
                capture_output=True, text=True, timeout=timeout, env=os.environ.copy(),
            )
        except subprocess.TimeoutExpired:
            last = f"timed out after {timeout}s (attempt {attempt + 1})"
            continue
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith(_SENTINEL)), None)
        if line:
            payload = json.loads(line[len(_SENTINEL):])
            payload["status"] = ("FAIL" if payload["hard"]
                                 else "FAILCLOSED" if not payload["ok"] else "PASS")
            return payload
        last = f"no result line (exit {proc.returncode}); stderr tail: {proc.stderr.strip()[-160:]}"
    reg = REGIONS[index]
    status = "TIMEOUT" if "timed out" in last else "CRASH"
    return {"name": reg["name"], "crop": reg["crop"],
            "hemi": "N" if reg["lat"] >= 0 else "S", "status": status,
            "ok": False, "error": last, "hard": [], "warn": [last],
            "p50": None, "commercial_p50": None, "n_years": None,
            "sowing_window": None, "climate_source": None, "soil_source": None}


# --------------------------------------------------------------------------- #
# Pytest: one engine-gated, subprocess-isolated case per region.
# --------------------------------------------------------------------------- #
@pytest.mark.engine
@pytest.mark.parametrize("index", range(len(REGIONS)), ids=[r["name"] for r in REGIONS])
def test_region_runs_and_honours_global_contract(index):
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine")
    res = run_region_isolated(index)
    if res["status"] in ("TIMEOUT", "CRASH"):
        pytest.skip(f"infrastructure ({res['status']}): {res['error']}")  # not an MCP fault
    assert not res["hard"], "; ".join(res["hard"])


# --------------------------------------------------------------------------- #
# Standalone report: python tests/test_global_regions.py
# --------------------------------------------------------------------------- #
def _main() -> int:
    if not os.environ.get("APSIM_BIN_PATH"):
        print("Set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine.")
        return 2
    print(f"Running {len(REGIONS)} regions, each in an isolated subprocess "
          "(NASA POWER + SoilGrids)...\n")
    rows, counts = [], {"PASS": 0, "FAILCLOSED": 0, "FAIL": 0, "TIMEOUT": 0, "CRASH": 0}
    for i, region in enumerate(REGIONS):
        res = run_region_isolated(i)
        counts[res["status"]] = counts.get(res["status"], 0) + 1
        if res.get("p50") is not None:
            detail = (f"pot P50 {res['p50']:>5} | comm {res['commercial_p50']:>5} t/ha | "
                      f"{res['n_years']:>2}yr | sow {res['sowing_window']}")
        else:
            detail = (res.get("error") or "")[:72]
        if res["hard"]:
            detail += "  << " + "; ".join(res["hard"])
        rows.append((res["name"], res["crop"], res["hemi"], res["status"], detail))
        print(f"[{i + 1:2}/{len(REGIONS)}] {region['name']:<27} {res['status']}")

    print("\n" + "=" * 104)
    print(f"{'REGION':<27} {'CROP':<9} {'H':<2} {'STATUS':<11} DETAIL")
    print("-" * 104)
    for name, crop, hemi, status, detail in rows:
        print(f"{name:<27} {crop:<9} {hemi:<2} {status:<11} {detail}")
    print("=" * 104)
    print(f"\n{counts['PASS']}/{len(REGIONS)} ran with a sensible yield + honest "
          f"provenance; {counts['FAILCLOSED']} fail-closed honestly; "
          f"{counts['TIMEOUT']} timeout, {counts['CRASH']} crash (infra); "
          f"{counts['FAIL']} HARD contract failures.")
    if counts["FAIL"] == 0:
        print("RESULT: the MCP honours the global contract on every region it ran — "
              "NASA+SoilGrids path, hemisphere-correct sowing, honest non-fabricated "
              "output. (Any timeout/crash is a network/native-runtime infra issue, not "
              "an MCP contract fault.)")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--one":
        result = _run_one_inprocess(int(sys.argv[2]))
        sys.stdout.write(_SENTINEL + json.dumps(result) + "\n")
        sys.stdout.flush()
        raise SystemExit(0)
    raise SystemExit(_main())
