"""Engine-gated smoke sweep for the GENERAL primitive surface: it must open, run and read a
diverse, deliberately non-grain set of bundled APSIM examples — pasture, grazing, legumes,
trees, agroforestry, perennials, livestock, soil-only and other crops — or fail-closed
honestly, and it must never crash or fabricate. This is the general-surface analogue of the
grain region sweep; it proves the pivot's premise (APSIM over MCP, not just grain) against
real models rather than fakes.

Gate (engine, ~2 min):
  APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs \
    python -m pytest tests/test_general_examples.py -m engine -v
Full sweep (standalone, prints a table):
  APSIM_BIN_PATH=... APSIM_MCP_WORKDIR=D:/agr/runs \
    python tests/test_general_examples.py
"""
from __future__ import annotations

import os

import pytest

from general_contract import check_general_contract, run_example_inprocess

# One bundled example per audience the general surface claims to serve. Verified to open +
# run + read (Slurp is kept as a genuine fail-close case — some examples need extra config;
# the contract accepts an honest FAILCLOSED, so the gate stays green either way).
GATE = [
    ("AgPasture", "pasture"),
    ("SimpleGrazing", "pasture/grazing"),
    ("WhiteClover", "pasture/legume"),
    ("SoilTemperature", "soil-only"),
    ("Eucalyptus", "tree"),
    ("OilPalm", "perennial"),
    ("Single Tree Example", "agroforestry"),
    ("Stock", "livestock"),
    ("Sugarcane", "non-grain crop"),
    ("Potato", "non-grain crop"),
    ("Slurp", "generic canopy"),
]

# Broader set for the standalone sweep (adds slower/extra-diverse models + a grain sanity).
FULL = GATE + [
    ("Pinus", "tree"),
    ("FodderBeet", "non-grain crop"),
    ("RedClover", "pasture/legume"),
    ("Chicory", "forage"),
    ("Sorghum", "grain (sanity)"),
]


@pytest.mark.engine
@pytest.mark.parametrize("name,category", GATE, ids=[n for n, _ in GATE])
def test_general_example_honours_contract(name, category):
    pytest.importorskip("apsimNGpy")
    pytest.importorskip("pandas")
    if not os.environ.get("APSIM_BIN_PATH"):
        pytest.skip("set APSIM_BIN_PATH (+ APSIM_MCP_WORKDIR on D:) to run the real engine")
    from apsim_mcp import engine
    if engine.low_disk_volumes(engine.min_free_gb()):
        pytest.skip("disk below the engine floor (APSIM_MCP_MIN_FREE_GB) - free space or lower it")
    cwd = os.getcwd()
    try:
        res = run_example_inprocess(name)
    finally:
        os.chdir(cwd)  # apsimNGpy chdirs into its scratch; restore for the next case
    status, violations = check_general_contract(res)
    # PASS or an honest FAILCLOSED are both acceptable; a hard FAIL (crash/fabrication) is not.
    assert status in ("PASS", "FAILCLOSED"), f"{name} [{category}]: {status} {violations} :: {res}"


def _main() -> int:
    os.environ.setdefault("APSIM_MCP_WORKDIR", "D:/agr/runs")
    home = os.getcwd()
    counts = {"PASS": 0, "FAILCLOSED": 0, "FAIL": 0}
    print(f"{'example':<24}{'category':<20}{'status':<12}{'tables':<8}{'time':<8}notes", flush=True)
    print("-" * 92, flush=True)
    for name, cat in FULL:
        res = run_example_inprocess(name)
        os.chdir(home)  # apsimNGpy chdirs into scratch; restore before the next open
        status, violations = check_general_contract(res)
        counts[status] += 1
        note = "; ".join(violations) if violations else (res.get("reason") or "")[:44]
        print(f"{name:<24}{cat:<20}{status:<12}{res.get('n_tables', 0):<8}"
              f"{res.get('dt', 0):<7.1f} {note}", flush=True)
    print("\n" + " / ".join(f"{k}={v}" for k, v in counts.items()), flush=True)
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(_main())
