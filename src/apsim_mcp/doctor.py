"""Setup self-check: `python -m apsim_mcp.doctor` (or the `apsim-mcp-doctor` script).

Reports what's configured and what's missing, with a fix hint for each, so a new user
reaches first-use fast. Ordered so the cheap, stdlib-only checks (disk, workdir, bin) run
BEFORE the apsimNGpy import — on a near-full disk that import can HANG, so doctor surfaces
the disk row first and skips the import when disk is too low.
"""

from __future__ import annotations


def check() -> list[tuple[str, bool, str]]:
    """Return (label, ok, detail) rows for each setup requirement."""
    from .engine import (
        examples_beside_bin,
        find_apsim_bin,
        low_disk_volumes,
        min_free_gb,
        workdir,
    )

    rows: list[tuple[str, bool, str]] = []

    # 1. Disk (stdlib, never hangs) — FIRST, so a full-disk box gets a clear answer instead
    #    of doctor itself hanging on the apsimNGpy import below.
    min_free = min_free_gb()
    low = low_disk_volumes(min_free)
    disk_ok = not low
    if low:
        path, free = min(low, key=lambda pf: pf[1])
        disk_detail = (f"only {free:.2f} GB free on {path} (need >= {min_free:g} GB) -- APSIM's "
                       ".NET runtime will HANG on a full disk. Free space, or set "
                       "APSIM_MCP_WORKDIR / TEMP to a roomier drive.")
    else:
        disk_detail = f">= {min_free:g} GB free on the workdir and system drive"
    rows.append(("Disk free", disk_ok, disk_detail))

    # 2. Work dir (env/glob, no import)
    try:
        wd = workdir()
    except Exception as e:
        rows.append(("Work dir (APSIM_MCP_WORKDIR)", False, str(e)))
    else:
        synced = any(s in wd.lower() for s in ("onedrive", "dropbox", "google drive"))
        rows.append((
            "Work dir (APSIM_MCP_WORKDIR)", not synced,
            wd + (" -- WARNING: looks cloud-synced; the results DB can corrupt mid-run. "
                  "Set APSIM_MCP_WORKDIR to a LOCAL dir." if synced else " (local; ok)"),
        ))

    # 3. APSIM bin (env/glob, no import)
    bin_path = find_apsim_bin()
    rows.append((
        "APSIM Next Gen bin", _bin_detail(bin_path) == bin_path and bool(bin_path),
        _bin_detail(bin_path) or "not found -> install APSIM Next Gen (registration.apsim.info); "
        "apsimNGpy may still find it via PATH, or set APSIM_BIN_PATH",
    ))
    if bin_path:
        ex = examples_beside_bin(bin_path)
        rows.append((
            "APSIM examples", bool(ex),
            ex or "no Examples folder beside the bin folder -> opening a bundled example "
            "by name will fail (the Docker image has none: mount them at /opt/Examples)",
        ))

    # 4. The engine itself, with the same check the server uses, plus starting .NET (a
    #    plain `import apsimNGpy` does not). SKIP it when disk is low: loading it on a
    #    near-full disk can hang the whole check (the exact failure this ordering guards).
    if disk_ok:
        from .engine import check_engine_ready, engine_version

        reason = check_engine_ready(load_clr=True)
        if reason:
            rows.append(("apsimNGpy + .NET (engine)", False, reason))
        else:
            ver = engine_version()
            rows.append(("apsimNGpy + .NET (engine)", True,
                         f"loads; APSIM {ver}" if ver else "loads"))
    else:
        rows.append(("apsimNGpy (engine binding)", False,
                     "SKIPPED -- importing apsimNGpy on a near-full disk can hang; free disk first."))

    # 5. fastmcp (transport)
    try:
        import fastmcp  # noqa: F401
        rows.append(("fastmcp (MCP transport)", True, "installed"))
    except Exception:
        rows.append(("fastmcp (MCP transport)", False,
                     'not installed -> pip install -e ".[serve]"'))
    return rows


def _bin_detail(bin_path: str | None) -> str | None:
    """Detail text for the bin row: the path, or why a set path is unusable."""
    import os

    if bin_path and not os.path.isdir(bin_path):
        return f"{bin_path} is not a folder -> fix or unset APSIM_BIN_PATH"
    return bin_path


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
    # The engine row runs the server's own readiness check, so it decides. (The bin row can
    # be "--" while apsimNGpy's own config still knows where APSIM is.)
    engine_ready = all(ok for label, ok, _ in rows if label.startswith("apsimNGpy"))
    if engine_ready:
        print("Engine ready. You can open, run and read models.")
    else:
        print("Engine NOT ready (see '--' rows). Tools fail-closed with a clear reason "
              "until the blocker is resolved.")
    # Non-zero exit when the engine is not ready, so scripts and CI can gate on it.
    raise SystemExit(0 if engine_ready else 1)


if __name__ == "__main__":
    main()
