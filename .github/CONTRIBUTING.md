# Contributing

Thanks for helping. Bug reports, fixes and new ideas are all welcome. For a large change, open an
issue first so we can agree on the approach.

## Setup

You need Python 3.11 to 3.14 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Briggs599/apsim-mcp
cd apsim-mcp
uv sync --extra dev
```

`uv.lock` pins every dependency, so you get the same versions as CI. If you change dependencies in
`pyproject.toml`, run `uv lock` and commit the updated `uv.lock`.

## Tests

There are two kinds of test.

**Pure tests** need only Python. They replace the engine with fakes, so they run anywhere, including
CI on Linux and Windows.

```bash
uv run pytest -q
```

**Engine tests** are marked `@pytest.mark.engine`. They run a real APSIM model, so they need APSIM
Next Gen installed. They skip unless `APSIM_BIN_PATH` is set.

```bash
uv run apsim-mcp-doctor          # check the install first
APSIM_BIN_PATH=... uv run pytest -q -m engine
```

CI also runs the engine tests, on APSIM 2026.7 on Linux, but a failure there doesn't block a PR yet.
If your change touches `engine.py` or anything that talks to APSIM, run them on your own machine too
and say so in the PR.

CI also checks the evals when a PR touches the server or `evals/`. To run their tests yourself:
`cd evals && uv run --extra dev pytest -q`.

Where code goes:

- `engine.py` is the only module that imports apsimNGpy. Keep it that way.
- `primitives.py` holds the tool logic as plain typed functions. Test it with fakes.
- `server.py` only registers tools with FastMCP.

## Style

- Lint with ruff: `uv run ruff check .` (settings are in `pyproject.toml`).
- Tool docstrings are read by the LLM. Keep them precise, complete and short.
- Write docs and comments in plain words and short sentences.

## Pull request checklist

- [ ] `uv run pytest -q` passes.
- [ ] `uv run ruff check .` passes.
- [ ] New behaviour has a test.
- [ ] Engine tests run locally if the change touches the engine (say which APSIM version).
- [ ] README or docstrings updated if a tool's behaviour changed.
