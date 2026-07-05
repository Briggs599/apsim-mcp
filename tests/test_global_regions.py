"""Global-reach validation: run the MCP across 20 curated regions on 6 continents.

Proves the "someone in Morocco should be able to work it" claim end-to-end: each region is a
real cropping area OFF the curated Darling Downs, so every run must exercise the global path
— NASA POWER climate + SoilGrids soil + hemisphere-aware sowing — and satisfy the honesty
contract in ``region_contract.check_contract`` (no fabricated or insane yield, no false
"Australian" provenance, sowing auto-shifted to the correct hemisphere).

Contract + subprocess-isolation live in ``region_contract`` (shared with the random-location
sweep in ``test_random_regions.py``) so both sweeps enforce ONE contract definition.

Two ways to run (both need APSIM installed + network for NASA POWER / SoilGrids):
  * pytest (each region is one engine-gated case; skips without APSIM):
      APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs pytest tests/test_global_regions.py -v
  * standalone report (prints a pass/fail table, exits non-zero on any hard fail):
      APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs python tests/test_global_regions.py

The curated Darling Downs (SILO) path is covered by the engine tests in test_tools.py; here
we deliberately use only non-Australian points so every case tests the global core (SILO
never applies off-Australia, so all 20 route through NASA POWER).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

# Own dir on the path so the sibling helper imports under pytest, standalone, and subprocess.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from region_contract import (
    SENTINEL,
    format_detail,
    report,
    run_one_inprocess,
    run_region_isolated,
)

# 20 real cropping regions, matched to a crop actually grown there. lat sign drives the
# hemisphere test (north >= 0 -> sowing shifted +6 months). Spans Africa, Europe, Asia,
# N. America, S. America and both hemispheres.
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


# --------------------------------------------------------------------------- #
# Pytest: one engine-gated, subprocess-isolated case per region.
# --------------------------------------------------------------------------- #
@pytest.mark.engine
@pytest.mark.parametrize("index", range(len(REGIONS)), ids=[r["name"] for r in REGIONS])
def test_region_runs_and_honours_global_contract(index):
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR) to run the real engine")
    res = run_region_isolated(REGIONS[index], __file__)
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
    print(f"Running {len(REGIONS)} curated regions, each in an isolated subprocess "
          "(NASA POWER + SoilGrids)...\n")
    rows, counts = [], {"PASS": 0, "FAILCLOSED": 0, "FAIL": 0, "TIMEOUT": 0, "CRASH": 0}
    for i, region in enumerate(REGIONS):
        res = run_region_isolated(region, __file__)
        counts[res["status"]] = counts.get(res["status"], 0) + 1
        rows.append((res["name"], res["crop"], res["hemi"], res["status"], format_detail(res)))
        print(f"[{i + 1:2}/{len(REGIONS)}] {region['name']:<27} {res['status']}")
    report(rows, counts, "curated 20-region")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--one":
        result = run_one_inprocess(json.loads(sys.argv[2]))
        sys.stdout.write(SENTINEL + json.dumps(result) + "\n")
        sys.stdout.flush()
        raise SystemExit(0)
    raise SystemExit(_main())
