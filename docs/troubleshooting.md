# Troubleshooting

Start with the setup check. It checks your disk space, work folder and APSIM install, then loads APSIM the way the server does:

```bash
uvx --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp-doctor
```

Once apsim-mcp 0.1.0 is on PyPI, `uvx apsim-mcp-doctor` does the same. From a clone, run `uv run apsim-mcp-doctor`. Each `--` row names the problem, and the check exits with code 1 when the engine is not ready. The sections below explain each row, and cover problems the check can't see.

The server also writes a line to its log when it starts: `engine warmed in N s` if APSIM loaded, or `engine not warmed (...)` with the reason. Where to find that log depends on your app. In Claude Desktop, open Settings > Developer, or read `mcp-server-apsim-mcp.log` in Claude's logs folder (`%APPDATA%\Claude\logs` on Windows, `~/Library/Logs/Claude` on macOS). Most other apps show MCP server output in an MCP or output panel.

## Your app doesn't show the apsim-mcp tools

These steps use Claude Desktop as the example; the same causes apply to most desktop apps.

- **Restart fully.** Most apps, Claude Desktop included, read their MCP config only at startup. On Windows, closing the window can leave it running in the system tray; quit it from there.
- **Use the full path to `uvx`.** Desktop apps often can't see your terminal's PATH. Find the path with `where uvx` (Command Prompt), `where.exe uvx` (PowerShell) or `which uvx` (macOS), and put it in `"command"`.
- **Check the JSON.** A missing comma or a single backslash in a Windows path (`C:\Users` must be written `C:\\Users`) stops the app from reading the file. Paste it into a JSON checker if you're unsure.
- **First start timed out.** If the packages weren't cached yet, the first start can take longer than the app waits. Run the setup check command above once, then restart the app.

## "APSIM Next Gen is not installed or could not be found"

The server looks for APSIM's `bin` folder in these places. A folder counts only if it holds `Models.dll`, and the newest version wins (2026.10 beats 2026.7).

- Windows: `C:\Program Files\APSIM*\bin`, `C:\Program Files (x86)\APSIM*\bin`, `%LOCALAPPDATA%\Programs\APSIM*\bin`
- macOS: `/Applications/APSIM*.app/Contents/Resources/bin`
- Linux: `/usr/local/lib/apsim/*/bin` (the .deb), `/usr/local/lib/apsim*/bin`, `/usr/local/APSIM*/bin`, `/opt/apsim*/bin`, `/opt/APSIM*/bin`
- The official Docker image: `/opt/apsim`
- Your home folder: `~/APSIM*/bin`, `~/.local/lib/apsim*/bin`

If APSIM is somewhere else, set `APSIM_BIN_PATH` to its `bin` folder, for example `C:\Program Files\APSIM2026.7.8065.0\bin`. If APSIM isn't installed, get it from [registration.apsim.info](https://registration.apsim.info).

## "APSIM examples" row fails

Opening an example by name (`open_model(source="Wheat")`) reads APSIM's `Examples` folder beside `bin`. If it's missing, reinstall APSIM, or open your own `.apsimx` files with `source_type="path"`. The Docker image has no examples; mount them at `/opt/Examples`.

## APSIM is found but the engine row fails

The engine row loads apsimNGpy and starts .NET, the same way a run does, and shows the error if that fails.

- **A Python import error**, such as a missing `clr_loader`: the install is broken. Reinstall with `uvx --refresh --from "apsim-mcp @ git+https://github.com/Briggs599/apsim-mcp" apsim-mcp-doctor`, then restart your client.
- **A .NET or `clr` error**: APSIM runs on .NET, and each APSIM release needs a matching .NET runtime. apsim-mcp is tested on APSIM 2026.7. The newest release, 2026.12 (build 8148), needs .NET 10 and has not been tested. Check that the APSIM GUI itself opens, install the .NET runtime your APSIM version asks for, or try APSIM 2026.7.

## The server hangs, or "only N GB free"

APSIM runs on .NET, and .NET hangs on startup when the disk is full. It does not raise an error, so nothing can recover from it. To avoid this, the server checks free space before it loads APSIM and refuses to start the engine if any of these has less than 2 GB free:

- the work folder (`APSIM_MCP_WORKDIR`)
- the system temp folder
- on Windows, the system drive (usually `C:`), even if TEMP points elsewhere

To fix it, free some space, or point `APSIM_MCP_WORKDIR` at a drive with room. On startup the server also moves .NET's extraction folder (`DOTNET_BUNDLE_EXTRACT_BASE_DIR`), and TMP/TEMP if they are unset or on the system drive, into the work folder. If the work and temp folders are already on another drive and the server still refuses, lower the limit with `APSIM_MCP_MIN_FREE_GB`, for example `1`.

The setup check reads disk space before it loads apsimNGpy, so it still answers on a full disk.

## The work folder is in OneDrive, Dropbox or Google Drive

APSIM writes its results to a SQLite database during the run. A sync client that touches that file mid-run can corrupt it. The setup check warns if the work folder path contains `onedrive`, `dropbox` or `google drive`.

Set `APSIM_MCP_WORKDIR` to a plain local folder such as `C:\apsim\runs` or `~/apsim-runs`. If you don't set it, the server uses `apsim_mcp_runs` inside your system temp folder, which is fine.

## The first start or first call is slow

Two things make the first start slow:

1. **Installing.** The first `uvx` or plugin start downloads the Python packages. Run the setup check once before you connect the client, so they are already cached.
2. **Loading APSIM.** The server loads the .NET runtime and APSIM when it starts, before it answers the client. This takes from a few seconds to over a minute on a cold machine. It loads at startup because loading APSIM inside the first tool call can block the server until the client gives up.

If your app reports that the server failed to start, raise its startup timeout: in Claude Code, `MCP_TIMEOUT=120000 claude` (milliseconds); in Codex CLI, `startup_timeout_sec` (default 30 s); in Gemini CLI, the server's `timeout` (milliseconds). Don't set `APSIM_MCP_NO_WARMUP` to work around a slow start: it moves the slow load into the first tool call, which is worse.

## A tool call times out

Clients stop waiting for a tool after a fixed time. The limit varies by client and is often around a minute. APSIM keeps running on the server, but the result is lost.

- **Long runs.** Shorten the clock, use fewer factor levels, or split a factorial into smaller ones. A factorial with 64 treatments over 30 years takes a long time.
- **`run_points`.** Each site downloads weather (and soil) and runs, about 10 to 30 seconds per site. Send fewer sites per call.
- **Raise the app's tool limit** if it has one: `MCP_TOOL_TIMEOUT` (milliseconds) in Claude Code, `tool_timeout_sec` in Codex CLI (default 300 s), the server's `timeout` in Gemini CLI.
- **Stuck downloads.** A weather or soil download that stops sending data fails after `APSIM_MCP_NET_TIMEOUT` seconds (45 by default) and returns an error instead of hanging.
- **Runs that never finish.** `APSIM_MCP_RUN_TIMEOUT` stops a single run, a factorial, or one `run_points` site after that many seconds (1800 by default; `0` turns it off).

## Windows paths

- **In JSON** (Claude Desktop, Cursor and similar configs), double every backslash: `"C:\\apsim\\runs"`. Forward slashes also work: `"C:/apsim/runs"`.
- **In `.env`**, write paths as-is with single backslashes. Quotes around a value are removed.
- **Prefer absolute paths** for `.apsimx`, `.met`, `.csv` and `.png` files. A relative path is read from `APSIM_MCP_UPLOAD_DIR` when it is set, else from the folder the server started in, which you may not have chosen.
- **`APSIM_MCP_UPLOAD_DIR` and drives.** With an upload folder set, a file on a different drive is always refused. Keep your models on the same drive as the upload folder.
- **`.env` location.** The server reads `.env` from the folder it starts in, or from the project folder when run from a clone. Desktop apps start it in a folder you don't choose, so put settings in the config's `env` block instead.

## "Unknown or expired session"

A session closes after 30 minutes without a call, and only 8 can be open at once (the least recently used closes first). Restarting the server closes all of them, with their stored runs. Ask the assistant to open the model again and repeat the edits; the edit log from the earlier session lists them. Save a model you care about with `save_model`, and results with `export_output`.

## A run fails right after an edit

`edit` rejects text for a property that holds a number, or a soil array with the wrong number of layers, and names the property. Most other values are checked only when the model runs. If `run_model` fails after an edit, the error is usually APSIM rejecting that value: a sowing date in the wrong format, a factor that names a node that doesn't exist. The error keeps APSIM's root cause, and the run result includes the full edit log, so you can see which change to undo.

## "Invalid report variables found"

`add_output` accepts any expression, and APSIM checks the names only when the model runs. A name that doesn't exist fails the run, and the error lists it. To drop a bad line, use `edit` on the report with `VariableNames` set to the full list you want and `replace=True`. An event that doesn't exist also fails the run. To fix it, call `add_output` again with the same variable and the right `events`, which replace the old ones. Use `list_variables` on the node first to get real names. Some names are sub-nodes rather than values; inspect one level deeper to reach the value.

## Weather download fails

**NASA POWER**

- Its solar radiation starts in 1984. `set_weather` refuses earlier years, and says which years to pass. With no years it uses the model's clock years, so a model whose clock starts earlier (the Wheat example starts in 1900) needs explicit years.
- The current year is not complete yet. End at the last full year.
- Give both a start and an end year, or neither.

**SILO**

- "SILO needs your email address": set `SILO_EMAIL` in your client's `env` block or the server's `.env`, then restart the server. In the Claude Desktop bundle, fill in the SILO email setting.
- SILO covers Australia only. For other sites use ERA5, NASA POWER or your own `.met` file.
- `find_weather_stations` searches at most 10 characters of a name. If a name finds nothing, try a shorter one, or search by `lat` and `lon`.

**Daymet**

- Daymet covers the United States, Canada, Mexico, Hawaii and Puerto Rico from 1980. A point outside that, or over water, is refused; use ERA5, NASA POWER or your own `.met` file.
- Daymet publishes a year some months after it ends. With no years asked for, the download steps back a year if last year is not out yet. With an end year asked for, pick an earlier one.

**ERA5 (Open-Meteo)**

- Daily from 1940, in whole years up to last year. In the first week of January, last year is not available yet. With no years it takes the last 30 full years.
- "Open-Meteo answered HTTP 429": the free API allows 600 calls a minute, 5,000 an hour and 10,000 a day, and a long download counts as many calls. Thirty years for one site counts as about 310, so you can get about 2 sites a minute, 16 an hour and 32 a day. Ten years counts as about 100. With `run_points`, send fewer sites per call or ask for fewer years. You can also set `OPEN_METEO_API_KEY`, or use `weather_source="nasa"`.
- The free API is for non-commercial use. For commercial work set `OPEN_METEO_API_KEY` with a paid key; requests then go to `customer-archive-api.open-meteo.com`.

**CHIRPS + NASA POWER**

- CHIRPS covers 50 S to 50 N on land. "CHIRPS has no rain for ..." usually means the point is over water or a large lake; move it onto land.
- The CHIRPS copy on NOAA's ERDDAP server runs some months behind. With no years the download ends at the last full year it has; asking for a later year is refused with the years it does have.
- Years start in 1984, when NASA POWER's radiation starts.

Downloads need internet access to `power.larc.nasa.gov`, `www.longpaddock.qld.gov.au`, `daymet.ornl.gov`, `archive-api.open-meteo.com` or `coastwatch.pfeg.noaa.gov`. A proxy or firewall that blocks them makes the download fail after `APSIM_MCP_NET_TIMEOUT` seconds.

## Soil download fails

- **"No APSoil soil within 30 km"**: APSoil soils cluster in cropping regions. Search wider with `find_soils(..., radius_km=100)`, or use SoilGrids with `set_soil(source="isric")`.
- **APSoil soil refused for a crop**: the soil has no crop lower limit for a crop the model grows, so `set_soil` changes nothing. `find_soils` lists the crops each soil covers; pick one that has yours.
- **SSURGO: "no map unit" or "no soil horizon data"**: SSURGO covers the US and its territories only, and has no horizons for water, urban land or rock outcrop. Move the point onto farmland, pick another component with `soil_name` (a name that is not there gives an error listing the ones that are), or use `source="isric"`.
- **SSURGO: "fails APSIM's soil checks"**: the component's data are inconsistent in a way the server could not fix. Try another component with `soil_name`.
- **SoilGrids fails for a point**: SoilGrids has no data for some points, such as over water, and the server refuses an answer that is not for the point you asked for. Move the point into a nearby paddock.

## `plot_output` says it needs matplotlib

matplotlib installs with apsim-mcp, so this means the install is incomplete or out of date. Reinstall with the `uvx --refresh --from ...` command [above](#apsim-is-found-but-the-engine-row-fails) and restart your client.

## Connecting over HTTP

`apsim-mcp --http` serves MCP at `http://127.0.0.1:8000/mcp` for apps that connect to a URL instead of starting the server themselves. Change the port with `--port` and the path with `--path`.

- **The app can't connect.** The server listens on this computer only. An app on another machine, or a web service such as ChatGPT, can't reach `127.0.0.1`. Use a tunnel or reverse proxy that adds authentication, and start the server with `--allowed-host your-tunnel.example.com`; requests for other host names are refused. Don't run `--host 0.0.0.0` on a network you don't trust: the server has no login. Anyone who reaches it can run models, and the scripts in a model are code that runs as you. They can also open and overwrite model files anywhere your account can, unless you set `APSIM_MCP_UPLOAD_DIR`. With `--host 0.0.0.0`, other computers connect by this computer's IP address. To connect by name, or through Docker or port forwarding, add the name or address they use with `--allowed-host`.
- **Settings.** With `--http` there is no client `env` block. Set variables such as `SILO_EMAIL` in the terminal before you start the server, or in a `.env` file in the folder you start it from.
- **Sessions survive reconnects.** Sessions are named by the `session_id` each tool returns, not by the connection, so a dropped connection doesn't lose your model while the server keeps running.
