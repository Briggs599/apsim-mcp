# Changelog

All notable changes to apsim-mcp are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [semantic versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - Unreleased

The first release. apsim-mcp lets an AI assistant open, change and run APSIM Next Gen models on your computer, and read the results. You need Python 3.11 to 3.14 and APSIM Next Gen, which is a separate install. It is tested on APSIM 2026.7.

To set it up, see the [quick start](https://github.com/Briggs599/apsim-mcp#quick-start).

### Added

- 21 tools to open an APSIM example or your own `.apsimx` file, look inside it, change it, run it, and read, chart, compare or export the results. The [README](https://github.com/Briggs599/apsim-mcp#tools) lists them.
- Daily weather for a point: NASA POWER (worldwide, from 1984), ERA5 through Open-Meteo (worldwide, from 1940), SILO (Australia, from 1889), Daymet (United States, Canada, Mexico, Hawaii and Puerto Rico, from 1980), or CHIRPS rain with NASA POWER temperature and radiation (50 S to 50 N, from 1984). Your own `.met` files work too.
- Soils from APSoil (mostly Australia), the US soil survey (SSURGO) and SoilGrids (worldwide). `set_initial_conditions` sets starting water and nitrogen from numbers a grower would know, such as "60% full".
- Factorial trials with up to 4 factors and 64 treatments, and `run_points` for up to 60 sites in one call.
- `n_response`, which fits nitrogen response curves and gives the agronomic optimum rate. With your grain and nitrogen prices it also gives the economic optimum.
- Run history. Each session keeps its last 20 runs, and `compare_runs` matches two of them by year and treatment.
- An edit log with every run, so you can see what the assistant changed.
- Five MCP prompts for common studies, and a skill for Claude Code with the checks that stop common wrong answers.
- A Claude Desktop bundle, a Claude Code plugin, an MCP Registry entry, and `apsim-mcp --http` for apps that connect to a URL.
- `apsim-mcp-doctor`, which checks your setup and says what to fix.
- 114 [evals](https://github.com/Briggs599/apsim-mcp/tree/main/evals) that test whether an AI model gets crop simulations right with these tools. They run through Claude Code on an ordinary Claude account, and don't need APSIM.

### Fixed

These matter only if you installed from GitHub before this release. Most of them could give wrong numbers, so rerun anything you relied on.

- `set_soil` and `run_points` with SoilGrids used the same soil from central Iowa for every site.
- `read_output(mode="timeseries")` ignored `agg` and always returned means, so a yearly "sum" of rain was the daily average.
- After a failed run, `read_output` returned the earlier run's rows without saying so.
- In `summary` and `timeseries` modes, `read_output` pooled every treatment of a factorial together.
- `edit` changed only the top layers when you gave one value or a short list for a per-layer soil property.
- Two sites or sessions could share one downloaded weather file.
- `compare_runs` and `n_response` could mix two seasons when harvest moved across 1 January.
- NASA POWER years before 1984, which have no solar radiation, were accepted, and a refused download could stay attached to the model.
- SSURGO soils with blank values took them from the wrong layer.
- Downloaded weather files had the wrong `amp` value.
- `n_response` could report a plateau when yield was still rising at the top rate.
- `save_model` left the session tied to the saved file, so later edits and runs changed that file.

Several of these were first reported in the Mage4564/apsim-mcp fork. Thank you.

### Security

- `inspect(node_type=...)` accepts only a plain class name. apsimNGpy passes a name it doesn't know to `eval`, so a crafted value could run code on your computer.
- If you set `APSIM_MCP_UPLOAD_DIR`, it now also covers weather files, including those named inside a model.
- With `--http`, requests addressed to another host name are refused, so a web page can't reach the server through your browser.

[0.1.0]: https://github.com/Briggs599/apsim-mcp/releases/tag/v0.1.0
