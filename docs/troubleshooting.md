# Troubleshooting

Start with the setup check. It runs the same checks the server runs before it loads APSIM:

```bash
uvx --from "apsim-mcp[serve,engine] @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp-doctor
```

From a clone, run `apsim-mcp-doctor` inside your virtual environment instead. Each `--` row names the problem. The sections below explain each one, then cover problems the check can't see.

The server also prints a line to stderr when it starts: `engine warmed in N s` if APSIM loaded, or `engine not warmed (...)` with the reason. Your client's MCP log shows it. In Claude Desktop, that is Settings > Developer, or the `mcp-server-apsim-mcp.log` file in Claude's logs folder.

## "APSIM Next Gen is not installed or could not be found"

The server looks for APSIM's `bin` folder in these places, and picks the newest version it finds:

- Windows: `C:\Program Files\APSIM*\bin`, `C:\Program Files (x86)\APSIM*\bin`
- macOS: `/Applications/APSIM*.app/Contents/Resources/bin`
- Linux: `/usr/local/lib/apsim*/bin`, `/usr/local/lib/apsim/*/bin`, `/usr/local/APSIM*/bin`, `/opt/apsim*/bin`, `/opt/APSIM*/bin`
- Your home folder: `~/APSIM*/bin`, `~/.local/lib/apsim*/bin`

If APSIM is somewhere else, set `APSIM_BIN_PATH` to its `bin` folder, for example `C:\Program Files\APSIM2026.7.8065.0\bin`. If APSIM isn't installed, get it from [registration.apsim.info](https://registration.apsim.info).

## "the APSIM engine binding (apsimNGpy) is not installed"

The server was installed without the `engine` extra. Use `apsim-mcp[serve,engine]` in the `uvx --from` argument, or `pip install -e ".[serve,engine]"` in a clone. Restart the client afterwards. The Claude Code plugin installs the engine extra for you; if you installed it from an older copy, update it from the Installed tab in `/plugin`.

## The server hangs, or "only N GB free"

APSIM runs on .NET, and .NET hangs on startup when the disk is full. It does not raise an error, so nothing can recover from it. To avoid this, the server checks free space before it loads APSIM and refuses to start the engine if any of these has less than 2 GB free:

- the work folder (`APSIM_MCP_WORKDIR`)
- the system temp folder
- on Windows, the system drive (usually `C:`), even if TEMP points elsewhere

To fix it, free some space, or point `APSIM_MCP_WORKDIR` at a drive with room. On startup the server also moves .NET's extraction folder (`DOTNET_BUNDLE_EXTRACT_BASE_DIR`), and TMP/TEMP if they are unset or on the system drive, into the work folder. If you have moved all scratch off a full drive and still get refused, lower the floor with `APSIM_MCP_MIN_FREE_GB`, for example `1`.

The setup check reads disk space before it imports apsimNGpy, so it still answers on a full disk.

## The work folder is in OneDrive, Dropbox or Google Drive

APSIM writes its results to a SQLite database during the run. A sync client that touches that file mid-run can corrupt it. The setup check warns if the work folder path contains `onedrive`, `dropbox` or `google drive`.

Set `APSIM_MCP_WORKDIR` to a plain local folder such as `C:\apsim\runs` or `~/apsim-runs`. If you don't set it, the server uses `apsim_mcp_runs` inside your system temp folder, which is fine.

## The first start or first call is slow

Two things make the first start slow:

1. **Installing.** The first `uvx` or plugin start downloads about 130 Python packages. Run the setup check command once before you connect the client, so the packages are already cached.
2. **Loading APSIM.** The server loads the .NET runtime and APSIM when it starts, before it answers the client. This takes from a few seconds to over a minute on a cold machine. It happens at startup on purpose: loading APSIM inside the first tool call can block the server until the client gives up.

If Claude Code reports that the server failed to start, raise its startup timeout, for example `MCP_TIMEOUT=120000 claude` (milliseconds). Don't set `APSIM_MCP_NO_WARMUP` to work around a slow start: it moves the slow load into the first tool call, which is worse.

## A tool call times out

Clients stop waiting for a tool after a fixed time. The limit varies by client and is often around a minute. APSIM keeps running on the server, but the result is lost.

- **Long runs.** Shorten the clock, use fewer factor levels, or split a factorial into smaller ones. Up to 64 treatments over 30 years is a lot of simulation.
- **`run_points`.** Each site downloads weather (and soil) and runs, about 10 to 30 seconds per site. Ten sites can take five minutes. Send fewer sites per call.
- **Claude Code.** Raise the tool limit with `MCP_TOOL_TIMEOUT` (milliseconds).
- **Stuck downloads.** A NASA POWER or SoilGrids download that stops sending data fails after `APSIM_MCP_NET_TIMEOUT` seconds (45 by default) and returns an error instead of hanging.
- **Runaway runs.** `APSIM_MCP_RUN_TIMEOUT` stops a factorial or a `run_points` site after that many seconds. It does not apply to a plain single `run_model`.

## Windows paths

- **In JSON** (Claude Desktop config), double every backslash: `"C:\\apsim\\runs"`. Forward slashes also work: `"C:/apsim/runs"`.
- **In `.env`**, write paths as-is with single backslashes. Quotes around a value are removed.
- **Use absolute paths** for `.apsimx`, `.met` and `.csv` files. Once APSIM loads, the server's working folder is the work folder, so a relative path won't point where you expect.
- **`APSIM_MCP_UPLOAD_DIR` and drives.** With an upload folder set, a file on a different drive is always refused. Keep your models on the same drive as the upload folder.
- **`.env` location.** The server reads `.env` from the folder it starts in. Claude Desktop starts it in a folder you don't choose, so put settings in the config's `env` block instead.

## "Unknown or expired session"

A session closes after 30 minutes without a call, and only 8 can be open at once (the least recently used closes first). Restarting the server closes all of them. Ask Claude to open the model again and repeat the edits; the edit log from the earlier session lists them. Save a model you care about with `save_model`.

## A run fails right after an edit

`edit` records a change but APSIM only checks it when the model runs. If `run_model` fails after an edit, the error is usually APSIM rejecting that value (a soil array with the wrong number of layers, a date in the wrong format, a factor that names a node that doesn't exist). The run result includes the full edit log, so you can see which change to undo.

## An output column is empty

`add_output` accepts any expression, and a name that doesn't exist gives an empty column rather than an error. Use `list_variables` on the node first to get real names. Some names are sub-nodes rather than values; inspect one level deeper to reach the value.

## Weather download fails

- Give both a start and an end year. apsimNGpy needs both for a NASA POWER download.
- NASA POWER daily data starts in 1981, so start in 1981 or later.
- The server needs internet access to `power.larc.nasa.gov`. A proxy or firewall that blocks it makes the download fail after `APSIM_MCP_NET_TIMEOUT` seconds.
