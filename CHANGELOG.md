# Changelog

All notable changes to apsim-mcp are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

When you cut a release, replace "Unreleased" in the version heading with the release date
(YYYY-MM-DD), then push a `v<version>` tag. The release workflow copies that section into the
GitHub release notes.

## [0.1.0] - Unreleased

### Security

- `inspect(node_type=...)` only accepts a plain class name. apsimNGpy passed an unknown type to
  `eval`, so a crafted value could run code on your computer.
- With `--http`, requests addressed to another host name are refused, so a web page can't reach the
  server through your browser. Behind a tunnel, pass its host name with `--allowed-host`.
- Weather files used as factor levels must be inside `APSIM_MCP_UPLOAD_DIR`, like any other file.

### Added

- Agent evals in `evals/`: 114 on Inspect AI, split into a regression set (34), a hill-climb set (48) and
  a frontier set (32). Code grades 94, a second model helps to grade the 20 where code can't tell a
  good reply from a bad one, and 15 are conversations of several turns. They run through Claude Code
  on an ordinary Claude account, on a stand-in engine or on real APSIM. A benchmark compares versions
  of Claude on score, cost and time, and a review page lets people check the evals and the judge.
  Where code does the grading, CI checks that the reference answer passes and a known mistake fails.
  For the judge, `judge_check` does the same on your own account.
- `apsim-mcp --http` serves MCP over streamable HTTP (default `http://127.0.0.1:8000/mcp`), for
  apps that connect to a URL, such as ChatGPT custom MCP servers and web front ends.
- Set-up instructions for apps beyond Claude: Cursor, LM Studio, Gemini CLI, VS Code with
  GitHub Copilot, OpenAI Codex CLI, and URL-based apps.
- Daymet as a weather source for the United States, Canada, Mexico, Hawaii and Puerto Rico:
  `set_weather(source="daymet")` and `run_points(weather_source="daymet")`. Daily from 1980 on
  a 1 km grid from NASA ORNL DAAC, no key. Results carry the Daymet citation.
- ERA5 as a worldwide weather source through Open-Meteo: `set_weather(source="era5")` and
  `run_points(weather_source="era5")`. Daily from 1940 on a grid of about 10-25 km, finer and
  longer than NASA POWER. No key for non-commercial use; optional `OPEN_METEO_API_KEY` for
  commercial use. Results carry the CC BY 4.0 credit.
- CHIRPS rain with NASA POWER temperature and radiation as a weather source for Africa, Latin
  America and South and Southeast Asia: `set_weather(source="chirps")` and
  `run_points(weather_source="chirps")`. 50 S to 50 N, from 1984, rain on a 5 km grid, no key.
  Results carry both credits.
- Shared plumbing (`metsource.py`) that turns any daily weather table into an APSIM `.met` file,
  so new weather sources plug into `set_weather` and `run_points` the same way.
- CI on every push and pull request: the pure tests on Ubuntu and Windows with Python 3.11 to
  3.13, and a ruff lint job. CI installs from `uv.lock` and fails if the lock is out of date.
- ruff config, a `uv.lock` and Dependabot (uv, GitHub Actions).
- `CONTRIBUTING.md`, bug report and feature request forms, and a pull request template.
- Engine tests in CI (`.github/workflows/engine.yml`). On every pull request and push to `main`
  they install APSIM Next Gen 2026.7.8065.0 from the official Linux .deb and run
  `pytest -m engine` against it. The job fails if any engine test is skipped. Tests that call
  NASA POWER or SoilGrids carry a new `network` marker and run in a separate step that never
  fails the job.
- `apsim-mcp-doctor` has an "APSIM examples" row and exits with code 1 when the engine is not
  ready.
- PyPI release workflow (`.github/workflows/release.yml`). Pushing a `v*` tag runs the tests,
  builds the sdist and wheel, publishes to PyPI with Trusted Publishing, creates a GitHub release
  with these notes and the Claude Desktop bundle, and publishes `server.json` to the MCP Registry.
- `server.json` for the MCP Registry as `io.github.Briggs599/apsim-mcp`, with the PyPI package and
  its main environment variables.
- `manifest.json` for a Claude Desktop extension (MCPB, `uv` server type). It asks for the
  APSIM bin folder, a working folder, a models folder and a SILO email in Claude Desktop's settings.
- A test that keeps the version in `server.json`, `manifest.json` and the plugin manifest in step
  with the package version.
- `export_output` writes a whole result table to a `.csv` file. It will not replace an existing
  file unless `overwrite=True`.
- Read-only MCP resources: `apsim://examples` and `apsim://sessions/{session_id}/edits`.
- Progress notifications: one per site in `run_points`, one per stage in a factorial
  `run_model`.
- `plot_output` draws a chart of a results table (line, box, scatter, bar or exceedance curve)
  and returns it as an image in the chat, with a short text summary of the numbers. `to_file`
  also saves a `.png` or `.svg`, and will not replace an existing file unless
  `overwrite=True`.
- Run history. Every successful `run_model` is kept with its factors, edit log and result
  tables (the last 20 per session; `APSIM_MCP_MAX_RUNS` to change). `list_runs` lists them,
  and `read_output` and `plot_output` take `run_id` to read an older run.
- `compare_runs` compares one variable between two runs, matched by year and shared factors:
  a, b, diff and % change per group, overall stats, and the edits that differ.
- `n_response` answers "how much N should I put on?" from an N-rate factorial. It fits
  linear-plateau and quadratic-plateau curves per season and pooled, and gives the agronomic
  optimum. With a grain price and an N price you give it, it also gives the economic optimum
  (EONR) and margin per rate, plus P10/P50/P90 yield and margin per rate across seasons.
- `set_initial_conditions` sets a paddock's starting soil water and mineral N from grower
  numbers: "60% full" or mm of plant available water, and kg N/ha of nitrate and ammonium,
  optionally to a depth such as a 0-90 cm soil test. It writes the per-layer values in each
  node's own units, logs them as edits, and writes nothing if a value is out of range.
- SILO, the Queensland Government's daily climate record, as a weather source for Australian
  sites: `set_weather(source="silo")` for a grid cell or `station=<BoM number>` for a station,
  and `run_points(weather_source="silo")`. Needs `SILO_EMAIL`. Results carry SILO's CC BY 4.0
  attribution.
- `find_weather_stations` finds SILO stations by name, near a station, or nearest to a point.
- APSoil soils, characterised in the field and mostly Australian, with measured crop lower
  limits. `find_soils` lists the nearest soils with PAWC per crop, and
  `set_soil(source="apsoil")` replaces the model's soil by name or nearest point. It checks the
  soil the way APSIM does before writing anything, and refuses a soil that lacks values for a
  crop the model grows.
- US soils from SSURGO (USDA NRCS Soil Data Access): `set_soil(source="ssurgo", lat, lon)` takes
  the main component of the map unit at the point (or the one `soil_name` names), layers it to
  2 m, fills blank water limits and BD with Saxton & Rawls (2006), keeps SAT, DUL and LL15
  consistent with APSIM's checks, and gives every crop LL = LL15 with generic KL and XF. No key.
- A Claude Code skill, `apsim-modelling`, shipped with the plugin: the usual workflow, the
  checks that stop wrong answers (clock vs weather, report events, units, sowing rules,
  factorials), how to report results, and worked examples.
- Five MCP prompts: `nitrogen_rate_trial`, `sowing_date_comparison`, `yield_at_locations`,
  `explain_model` and `soil_water_balance`. Each one lists the tools to call in order and the
  checks to make.

### Changed

- The top level of the repository is shorter, so the README shows sooner on GitHub. Release
  packaging moved into `packaging/`: the Claude Desktop bundle manifest, `server.json` for
  the MCP Registry, the Dockerfile, and the Claude Code plugin with its skill
  (`packaging/claude-code`). The plugin now starts the server with `uvx`. CONTRIBUTING.md moved
  to `.github/`.

- The README and docs are model-provider agnostic: apsim-mcp works with any MCP app and model,
  with Claude used for the examples. The warning that AI models aren't natively good APSIM
  drivers is back at the top of the README.

- The `dev` extra now includes ruff and pytest-cov.
- Finding APSIM: a folder counts only if it holds `Models.dll`, the newest install wins by
  version number (2026.10 beats 2026.7), and the Linux .deb, macOS app, Docker image and
  Windows per-user layouts are found. The Examples folder beside `bin` is checked first, which
  needs no .NET.
- `fastmcp`, `apsimNGpy` and `pandas` are now core dependencies, so `uvx apsim-mcp` and
  `pip install apsim-mcp` give a server that can run models (APSIM Next Gen itself is still a
  separate install). The `serve` and `engine` extras are now empty and kept only so older
  commands such as `pip install "apsim-mcp[engine,serve]"` still work. The tests still run
  without APSIM or .NET.
- Version 0.1.0. The version now lives only in `src/apsim_mcp/__init__.py`; `pyproject.toml`
  reads it from there.
- Python 3.11 to 3.14 is supported (`requires-python = ">=3.11,<3.15"`). Python 3.10 is dropped:
  it reached end of life in October 2026, and fastmcp 4 and pythonnet 3.2 need 3.11.
- Package metadata: SPDX licence expression, author, classifiers, keywords, and Homepage, Issues
  and Changelog links.
- Plugin and marketplace manifests updated to the current schema.
- Dockerfile: multi-stage build with uv on `python:3.13-slim`, runs as a non-root user, adds OCI
  labels. It has the Python package but not APSIM or .NET, for MCP directories that start the
  server to list its tools.
- The server uses fastmcp 4. Every tool has a title, correct annotations (reads are read-only),
  a typed result with a real output schema, and per-argument descriptions. A result with
  `ok=false` is flagged as an MCP error (`isError: true`); the body is the same.
- `read_output` no longer takes `to_file`, so it is read-only. Use `export_output`.
- `select`, `group_by` and `events` take a list or one plain string, e.g. `select="Yield"`.
- The engine label in provenance reads `APSIM Next Gen 2026.7.8065.0 via apsimNGpy` and is
  worked out once per bin folder, not with a new `Models --version` process on every call.
- `apsim-mcp-doctor` and the startup warm-up now start .NET, so "Engine ready" means a run can
  really start. The engine row alone decides it and shows the APSIM version.
- `set_weather` refuses NASA POWER years before 1984 (where its solar radiation starts) or an end
  year that is not complete yet, and says which years to pass. It never changes the run period
  on its own.
- SoilGrids soils have six layers to 1 m, the depth SoilGrids covers, and record Latitude,
  Longitude and DataSource on the Soil node.
- Downloaded `.met` files go to a uniquely named file in the session's scratch folder.

- matplotlib is now a core dependency, so `plot_output` works in every install, including the
  Claude Code plugin and the Claude Desktop bundle. The `plot` extra stays as an empty alias.
- The Claude Desktop bundle lists all 21 tools, asks for an optional SILO email, and names the
  Queensland Government privacy policy for SILO.
- `.env.example` is rewritten in plain language.

### Fixed

- `APSIM_MCP_UPLOAD_DIR` now also covers weather files named inside a model. `open_model` refuses a
  model whose weather lies outside the folder.
- A NASA POWER download refused for missing days no longer stays attached to the model.
- `compare_runs` warns when harvest moved across 1 January, so that one year holds two different
  seasons. It reads years from `Clock.Today`, not from a sowing-date factor, and keeps simulations
  and zones apart.
- `n_response` counts harvests on either side of New Year as one season.
- `read_output` splits a table by zone, and no longer shows very small values as 0.
- `set_soil` with SSURGO estimates a blank value from that horizon's own texture, not from the layer
  next to it. Very sandy soils load, and peat keeps its bulk density.
- APSoil search leaves plant available water blank when a layer has no data, instead of too low.
- `export_output` with only misspelt columns is refused. It used to write a blank file.
- `set_weather` refuses your own `.met` file if it lacks a radn, maxt, mint or rain column, or holds
  missing-data codes (-999) in the Clock's years.
- Factor levels can't contain commas, and two factors or two report columns can't share a name.
- Charts no longer label a "Yield" column kg/ha, which was a guess. They say when they pool several
  treatments, and when the model was edited after the run.
- A weather download that is cut off, or a `.env` that can't be read, gives a plain message.
- `read_output(mode="timeseries")` ignored `agg` and always returned means, so a yearly "sum" of rain
  came back as the daily average. It now uses `agg`, as one function or per column.
- `read_output` after a failed `run_model` returned the earlier run's rows without saying so. It now
  says first that the latest run failed.
- `set_weather(mode="met_file")` accepted any file and only failed at run time. It now refuses a file
  it can't read, and says when the Clock runs outside the file's years.
- After a run fails, results still come from the last good run. They could come from the failed
  run's half-written file.
- `edit` refuses a single value or a short list for a per-layer soil property. It used to change
  only the top layers.
- `read_output(mode="aggregate")` fails on an unknown column instead of ignoring it, and the sum of
  an empty column is null instead of 0.
- `n_response` no longer reports a plateau when yield is still rising at the top rate. It also warns
  when seasons are missing at some rates, and when yield falls at high rates.
- NASA POWER weather starts in 1984, the first year with solar radiation. Weather with missing-data
  codes is refused.
- A factorial's factors are listed only with that run, not with later ones.
- Idle time counts from the end of a run, so a long run no longer expires its own session.
- `save_model` copies downloaded weather next to the saved file, and waits for other tools using the
  session.
- `run_model(permutation=False)` is described as what APSIM does: one factor changes at a time.
- `set_soil` with SoilGrids says that it replaces the starting water and nitrogen.
- `compare_runs` no longer matches seasons on day of year.
- `add_output` refuses a column name the report already uses. The docs now say what APSIM does with a
  misspelt report variable or event: it fails the run. They used to say the column would be empty.
- A stalled NASA POWER or SoilGrids download times out.
- The sowing-date advice uses a trigger of -1. With 0, the wheat rule still waits for rain.
- Overlapping tool calls are safe. fastmcp 4 runs tools in worker threads, so every tool that
  touches a session's model now holds that session's lock, and engine calls share one
  process-wide lock. `close_model` and session expiry wait for a running tool before deleting
  its scratch folder.
- `edit` and `add_output` were marked read-only. First reported in the Mage4564/apsim-mcp fork
  (their B11).
- `save_model` no longer rebinds the session to the saved file. Later edits and runs used to
  rewrite it and leave a `.db` beside it. First reported in the Mage4564/apsim-mcp fork (their
  B1).
- Relative weather file names in a model keep working after the model is copied to scratch,
  and in `edit(FileName=...)`. First reported in the Mage4564/apsim-mcp fork (their B2).
- Relative paths in `open_model`, `save_model`, `export_output` and `set_weather(met_path=...)`
  are read from `APSIM_MCP_UPLOAD_DIR` when it is set, else from the folder the server was
  started in, not the engine's work folder. First reported in the Mage4564/apsim-mcp fork
  (their B3).
- The upload jail follows symlinks, ignores drive-letter case on Windows, gives the same error
  whether or not a file outside it exists, and also covers `met_path`. A file path passed as
  `source_type='example'` is rejected.
- Scratch folders no longer leak: a failed load cleans up, open sessions are cleaned at exit, and
  a folder that cannot be deleted is logged. First reported in the Mage4564/apsim-mcp fork
  (their B11).
- A work folder that cannot be created shows as a failing doctor row and as the reason a tool
  fails, instead of a crash. `.env.example` no longer sets `APSIM_MCP_WORKDIR=D:\agr\runs`.
- `.env` is found in the launch folder or the project root, and lines with a BOM, a trailing
  `# comment` or `export ` are read correctly.
- Session ids are random (`sess_` plus 12 hex characters), so an old id from before a restart
  cannot point at a different model.
- Every run has a time limit: single runs, factorials and each `run_points` site.
  `APSIM_MCP_RUN_TIMEOUT` sets it in seconds (default 1800, `0` for none; `600.0` works). First
  reported in the Mage4564/apsim-mcp fork (their B6).
- Engine errors keep the root cause. The innermost .NET exception comes first, stack-frame lines
  are dropped, and up to about 1500 characters are kept. First reported in the
  Mage4564/apsim-mcp fork (their B6).
- `list_models` with no engine returns `ok=false` and the reason, not "0 model(s)".
- Readiness checks report the real import error (for example a missing `clr_loader`) instead
  of "apsimNGpy not installed", and flag an `APSIM_BIN_PATH` that is not a folder.
- A partly applied `edit` names the property that failed, keeps the ones that worked in the edit
  log, and lists the ones not tried.
- On Windows without APSIM, the first tool call no longer waits minutes while apsimNGpy searches
  every drive for an install. The server passes apsimNGpy the folder it found, or reports that
  APSIM is not installed.
- Factor levels come back as numbers, not text, so an N factorial sorts 0, 40, 80, 120.
- Date columns such as `Clock.Today` come back as dates (`1990-11-17`), not timestamp strings.
- `summary` and `timeseries` give stats per simulation or treatment instead of pooling every
  row. `group_by` picks the columns; `group_by=[]` pools. First reported in the
  Mage4564/apsim-mcp fork (their B10).
- Results report the provenance of the run that made them, not the live edit log, and say
  when later edits are not in them.
- A wrong table name in `read_output` fails and lists the real tables. Pages in `rows`,
  `timeseries` and `aggregate` modes name their table. An unknown `mode` fails.
- `select="Yield"` and `group_by="N"` were read one character at a time. `agg` can be one
  function name such as `"mean"`.
- inf, NaN and missing values come back as `null`; fastmcp 4 rejected a whole result holding
  `inf`. Summary stats count inf separately, and text and date columns are no longer counted
  as missing.
- `add_output` to a missing report fails up front and lists the reports; a string `events` is
  one event, and events keep their order. First reported in the Mage4564/apsim-mcp fork (their
  B5).
- `edit` rejects a non-number for a property that holds a number, naming it. First reported in
  the Mage4564/apsim-mcp fork (their B12).
- Range factors (`0 to 1000 step 1`) count every level toward the 64-treatment cap.
- The edit log keeps list values as lists. `inspect` and `list_variables` show the engine's
  error instead of "node not found".
- `set_soil` and `run_points` used the same central Iowa soil wherever you asked, because
  apsimNGpy 1.5.6 ignores the requested point. The soil now comes from the requested point,
  and the call fails if SoilGrids answered for somewhere else or has no data there. SoilCrop
  arrays have one value per layer, not three. First reported in the Mage4564/apsim-mcp fork
  (their B16 and B17).
- Point weather without start and end raised `TypeError`. Give both, or neither to use the
  model's Clock years. First reported in the Mage4564/apsim-mcp fork (their B7).
- Two sites or sessions could share one downloaded `.met` file. First reported in the
  Mage4564/apsim-mcp fork (their B8).
- Downloaded weather had the wrong `amp`. `tav` and `amp` are recomputed the way APSIM does.
  First reported in the Mage4564/apsim-mcp fork (their B14).
- A NASA POWER refusal showed as `KeyError: 'properties'`. It now says POWER returned an error,
  for which point and years.
- Provenance reports `weather_source`, `weather_years` and `soil_source` instead of null.
  `set_weather` says when the Clock could not be aligned.
- `run_points`: no rounding to 3 decimals (their B15), one malformed point fails only that
  point, and each row has `weather_years` and `soil_error`.
- The upload-dir write jail resolves symlinks on both sides, so a link inside the folder cannot
  send a write outside it.

[0.1.0]: https://github.com/Briggs599/apsim-mcp/releases/tag/v0.1.0
