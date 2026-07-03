"""Setup self-check: `python -m apsim_mcp.doctor` (or the `apsim-mcp-doctor` script).

Reports what's configured and what's missing, with a fix hint for each, so a new user
reaches first-use fast. The pure tools (scope gate, capabilities) work even if the
engine rows fail — only run_scenario/assess_frost_risk need the engine + climate.
"""

from __future__ import annotations

import os


def check() -> list[tuple[str, bool, str]]:
    """Return (label, ok, detail) rows for each setup requirement."""
    rows: list[tuple[str, bool, str]] = []

    try:
        import apsimNGpy  # noqa: F401
        rows.append(("apsimNGpy (engine binding)", True, "installed"))
    except Exception:
        rows.append(("apsimNGpy (engine binding)", False,
                     'not installed -> pip install -e ".[engine,serve]"'))

    from .engine import find_apsim_bin, workdir

    bin_path = find_apsim_bin()
    rows.append((
        "APSIM Next Gen bin", bool(bin_path),
        bin_path or "not found -> install APSIM Next Gen (registration.apsim.info); "
        "apsimNGpy may still find it via PATH, or set APSIM_BIN_PATH",
    ))

    wd = workdir()
    synced = any(s in wd.lower() for s in ("onedrive", "dropbox", "google drive"))
    rows.append((
        "Work dir (APSIM_MCP_WORKDIR)", not synced,
        wd + (" -- WARNING: looks cloud-synced; the results DB can corrupt mid-run. "
              "Set APSIM_MCP_WORKDIR to a LOCAL dir." if synced else " (local; ok)"),
    ))

    silo = os.environ.get("SILO_USERNAME") or os.environ.get("SILO_EMAIL")
    rows.append((
        "SILO climate (SILO_USERNAME)", bool(silo),
        (f"{silo} -- real Darling Downs climate enabled" if silo else
         "unset -> runs use the example's own climate. Set SILO_USERNAME=<your-email> "
         "for real SILO climate (free, no key)."),
    ))

    try:
        import fastmcp  # noqa: F401
        rows.append(("fastmcp (MCP transport)", True, "installed"))
    except Exception:
        rows.append(("fastmcp (MCP transport)", False,
                     'not installed -> pip install -e ".[serve]"'))
    return rows


def main() -> None:
    # Load a local .env first so the check reflects what the server will see.
    from .server import load_dotenv

    load_dotenv()
    rows = check()
    print("apsim-mcp setup check")
    print("=" * 60)
    for label, ok, detail in rows:
        print(f"  [{'OK' if ok else '--'}] {label}: {detail}")
    print("=" * 60)
    engine_ready = all(ok for label, ok, _ in rows
                       if label.startswith(("apsimNGpy", "APSIM Next Gen")))
    if engine_ready:
        print("Engine ready. run_scenario / assess_frost_risk will work.")
    else:
        print("Engine NOT ready (see '--' rows). The scope gate + list_capabilities "
              "still work; run_scenario will fail-closed with a clear reason.")


if __name__ == "__main__":
    main()
