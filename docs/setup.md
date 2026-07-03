# Setup

Two tiers. The **pure** tier needs only Python (tool logic, tests, eval summary). The
**engine** tier adds APSIM to actually simulate. Everything is designed for a fast
time-to-first-use: the APSIM install is auto-detected and a local `.env` is auto-loaded.

## Pure tier (no engine)
```
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # Windows;  .venv/bin/pip on macOS/Linux
python -m pytest -q                        # engine tests auto-skip without APSIM
```

## Engine tier (to simulate)
1. **Install APSIM Next Gen** from [registration.apsim.info](https://registration.apsim.info)
   (free non-commercial registration). It bundles its own .NET runtime — no separate
   SDK needed just to run. A standard install (e.g. `C:\Program Files\APSIM<ver>\bin`)
   is **auto-detected**, so you normally set no path.
2. `pip install -e ".[engine,serve]"`  (installs `apsimNGpy` + `pandas` + `fastmcp`).
3. `cp .env.example .env` and set:
   - `APSIM_MCP_WORKDIR` — a **local** dir for runs (NOT OneDrive/Dropbox; see Gotcha).
   - `SILO_USERNAME` — any email; enables real SILO climate (free DataDrill tier, no key).
   - `APSIM_BIN_PATH` — only if auto-detect misses your install.
4. **Verify:** `apsim-mcp-doctor` (or `python -m apsim_mcp.doctor`). It reports APSIM,
   workdir, SILO, and deps, each with a fix hint. Then `python -m pytest -q` runs the
   engine-gated tests too.

## Run it as an MCP server
`apsim-mcp` (console script) or `python -m apsim_mcp.server`. Register with an MCP
client — for Claude Desktop, add to `claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "apsim-mcp": {
      "command": "apsim-mcp",
      "env": { "APSIM_MCP_WORKDIR": "C:/apsim_runs", "SILO_USERNAME": "you@example.com" }
    }
  }
}
```
See [usage.md](usage.md) for how to drive the 7 tools and read the output honestly.

## Secrets (env only — never commit)
`.env` is gitignored. `SILO_USERNAME` is an email (not a secret). For the live eval
agent later, `ANTHROPIC_API_KEY` goes in the env too — never in the repo.

## Gotcha
Keep the work dir (`.apsimx` runs + apsimNGpy's `.scratch`) **off OneDrive/Dropbox/
iCloud** — cloud sync corrupts the SQLite results DB mid-run. Use a local path;
`apsim-mcp-doctor` warns if `APSIM_MCP_WORKDIR` looks cloud-synced.
