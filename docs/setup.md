# Setup

Two install tiers. The **pure** tier needs only Python and runs the tool logic,
tests, and eval summary. The **engine** tier adds APSIM and is required to
actually simulate.

## Pure tier (works today)
```
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # Windows;  .venv/bin/pip on macOS/Linux
python -m pytest -q                        # 20/20 green
python eval/harness.py summary
```

## Engine tier (to simulate) — requires supervision (licence choice)
1. Install **.NET 8 SDK**.
2. Install **APSIM Next Gen** (licence decision pending — see supervision_boundary.md).
3. `pip install -e ".[engine,serve]"`
4. Point apsimNGpy at the binaries:
   ```python
   from apsimNGpy.core.config import set_apsim_bin_path
   set_apsim_bin_path(r"C:\Program Files\APSIM<version>\bin")   # VERIFY path/version
   ```
5. Resolve the `# VERIFY` markers in `apsim_tools.py` / `data_sources.py` against
   the **installed** apsimNGpy (its API shifts between releases).

## Secrets (env only — never commit)
```
setx SILO_API_KEY "..."          # SILO climate (.met)
setx ANTHROPIC_API_KEY "..."     # eval agent runs
```

## Gotcha
Keep `.apsimx` files **out of OneDrive/Dropbox/iCloud** — cloud sync corrupts
the SQLite results DB mid-run. Use a local path.
