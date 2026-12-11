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

### Changed

- Python 3.11 or newer is required. fastmcp 4 and pythonnet 3.2 need it.
- The `dev` extra now includes ruff, pytest-cov and pandas, so the DataFrame tests run.

[0.1.0]: https://github.com/Briggs599/apsim-mcp/releases/tag/v0.1.0
