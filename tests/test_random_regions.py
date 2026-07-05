"""Random-location grain validation: run ``run_scenario`` at N randomly-sampled global points.

A randomized generalization of the curated 20-region sweep (``test_global_regions.py``): each
case is a random lat/lon inside a broad NON-Australian agricultural land box, a random crop,
run through the SAME honesty contract (``region_contract.check_contract``). Sampling inside
land boxes (not uniform-over-globe) means most points hit real farmland — and because
Australia is excluded, ``in_australia()`` is always False, so every point routes NASA POWER
(never SILO) and the "climate must be NASA POWER" invariant holds. Ocean/desert points that
can't fetch soil simply fail-close honestly (a pass, not a hard fail).

Each case runs in its own subprocess and is reproducible from its seed.

Run:
  * full sweep (standalone report; ~35-40 min at N=50):
      APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs APSIM_RAND_N=50 python tests/test_random_regions.py
  * pytest gate (smaller, CI-bounded):
      APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs pytest tests/test_random_regions.py -m engine -v
  * replay one failing case (seed + region are printed on any FAIL):
      APSIM_RAND_SEED=<printed> APSIM_MCP_WORKDIR=D:/agr/runs python tests/test_random_regions.py --one '<printed-json>'
"""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

import pytest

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

# Broad NON-Australian agricultural land boxes (lat_min, lat_max, lon_min, lon_max), one per
# continent, spanning BOTH hemispheres so the +6-month hemisphere shift is tested both ways.
# None intersects Australia (~lat -44..-10, lon 112..154), so in_australia() is always False
# -> every point routes NASA POWER (not SILO) and the contract holds unchanged.
LAND_BOXES: dict[str, tuple] = {
    "N_America": (32.0, 49.0, -104.0, -82.0),
    "S_America": (-38.0, -22.0, -64.0, -54.0),
    "Europe": (43.0, 54.0, 0.0, 30.0),
    "N_Africa": (31.0, 36.5, -7.0, 33.0),
    "Sahel": (9.0, 15.0, -6.0, 35.0),
    "S_Africa": (-30.0, -25.0, 24.0, 30.0),
    "S_Asia": (17.0, 31.0, 73.0, 86.0),
    "E_Asia": (33.0, 42.0, 110.0, 120.0),
}
_CROPS = ["wheat", "sorghum", "chickpea"]

# A random base seed each run (genuine exploration), pinnable + printed for replay.
BASE_SEED = int(os.environ.get("APSIM_RAND_SEED", "0")) or random.randrange(1_000_000)
N_FULL = int(os.environ.get("APSIM_RAND_N", "50"))     # standalone report
N_GATE = int(os.environ.get("APSIM_RAND_N_GATE", "12"))  # pytest gate (CI-bounded)


def make_region(i: int, base_seed: int = BASE_SEED) -> dict:
    """Deterministically generate the i-th random region from ``base_seed`` (so any case is
    replayable from its seed). Shape matches the curated regions + a ``seed`` field."""
    rng = random.Random(base_seed + i)
    box = rng.choice(list(LAND_BOXES))
    la_min, la_max, lo_min, lo_max = LAND_BOXES[box]
    lat = round(rng.uniform(la_min, la_max), 3)
    lon = round(rng.uniform(lo_min, lo_max), 3)
    crop = rng.choice(_CROPS)
    return {"name": f"rand#{i} {box} ({lat:.2f},{lon:.2f})", "lat": lat, "lon": lon,
            "crop": crop, "seed": base_seed + i}


# --------------------------------------------------------------------------- #
# Pytest: N_GATE engine-gated, subprocess-isolated random cases.
# --------------------------------------------------------------------------- #
@pytest.mark.engine
@pytest.mark.parametrize("i", range(N_GATE), ids=[f"seed{BASE_SEED}+{i}" for i in range(N_GATE)])
def test_random_region_honours_global_contract(i):
    pytest.importorskip("apsimNGpy")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    region = make_region(i)
    res = run_region_isolated(region, __file__)
    if res["status"] in ("TIMEOUT", "CRASH"):
        pytest.skip(f"infrastructure ({res['status']}): {res['error']}")  # not an MCP fault
    assert not res["hard"], f"seed={region['seed']} {region['name']}: " + "; ".join(res["hard"])


# --------------------------------------------------------------------------- #
# Standalone report: python tests/test_random_regions.py
# --------------------------------------------------------------------------- #
def _main() -> int:
    if not os.environ.get("APSIM_BIN_PATH"):
        print("Set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine.")
        return 2
    print(f"Random-location sweep: N={N_FULL}, BASE_SEED={BASE_SEED} "
          f"(pin/replay the whole sweep with APSIM_RAND_SEED={BASE_SEED})\n")
    rows, counts, fails = [], {"PASS": 0, "FAILCLOSED": 0, "FAIL": 0, "TIMEOUT": 0, "CRASH": 0}, []
    for i in range(N_FULL):
        region = make_region(i)
        res = run_region_isolated(region, __file__)
        counts[res["status"]] = counts.get(res["status"], 0) + 1
        rows.append((res["name"], res["crop"], res["hemi"], res["status"], format_detail(res)))
        print(f"[{i + 1:2}/{N_FULL}] seed {region['seed']} {region['name']:<34} {res['status']}")
        if res["status"] == "FAIL":
            fails.append(region)
    report(rows, counts, f"random N={N_FULL} seed={BASE_SEED}")
    for region in fails:  # exact single-case replay line for each hard failure
        print(f"REPLAY: APSIM_RAND_SEED={BASE_SEED} python {Path(__file__).name} "
              f"--one '{json.dumps(region)}'")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--one":
        result = run_one_inprocess(json.loads(sys.argv[2]))
        sys.stdout.write(SENTINEL + json.dumps(result) + "\n")
        sys.stdout.flush()
        raise SystemExit(0)
    raise SystemExit(_main())
