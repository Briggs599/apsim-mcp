# Changelog

All notable changes to apsim-mcp are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - Unreleased

### Added

- CI on every push and pull request: the pure tests on Ubuntu and Windows with Python 3.11 to
  3.13, and a ruff lint job. CI installs from `uv.lock` and fails if the lock is out of date.
- ruff config, a `uv.lock`, Dependabot (uv, GitHub Actions, pre-commit) and a pre-commit config.
- `CONTRIBUTING.md`, bug report and feature request forms, and a pull request template.
- Engine tests in CI (`.github/workflows/engine.yml`). On every pull request and push to `main`
  they install APSIM Next Gen 2026.7.8065.0 from the official Linux .deb and run
  `pytest -m engine` against it. The job fails if any engine test is skipped. Tests that call
  NASA POWER or SoilGrids carry a new `network` marker and run in a separate step that never
  fails the job.
- `apsim-mcp-doctor` has an "APSIM examples" row and exits with code 1 when the engine is not
  ready.

### Changed

- Python 3.11 or newer is required. fastmcp 4 and pythonnet 3.2 need it.
- The `dev` extra now includes ruff, pytest-cov and pandas, so the DataFrame tests run.
- Finding APSIM: a folder counts only if it holds `Models.dll`, the newest install wins by
  version number (2026.10 beats 2026.7), and the Linux .deb, macOS app, Docker image and
  Windows per-user layouts are found. The Examples folder beside `bin` is checked first, which
  needs no .NET.

[0.1.0]: https://github.com/Briggs599/apsim-mcp/releases/tag/v0.1.0
