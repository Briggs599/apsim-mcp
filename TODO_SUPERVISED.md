# Supervised TODO

What I could NOT safely do alone, split by owner. Rationale in
[docs/supervision_boundary.md](docs/supervision_boundary.md).

## A. You do (decisions / installs / secrets)
- [ ] **APSIM licence call**: non-commercial vs Special Use. Blocks distribution
      and the engine install choice.
- [ ] **Install engine**: .NET 8 SDK + APSIM Next Gen binaries on this machine.
      (Python 3.12 is already installed; `.venv` is set up.)
- [ ] **Provision secrets in env** (never commit): `SILO_API_KEY`,
      `ANTHROPIC_API_KEY`.
- [ ] **Confirm the apsimNGpy bin path** for `set_apsim_bin_path(...)`.
- [ ] **OBA / release approval** before any public push, repo, or result share.
- [ ] Pick a local (non-cloud-synced) working dir for `.apsimx` runs.

## B. Sync with me, then I build (needs your/expert input first)
- [ ] **Resolve `# VERIFY` markers** against the *installed* apsimNGpy — I need the
      engine present. Targets: load model, replace `.met`, attach APSoil soil,
      edit sowing/management, run, results→DataFrame, yield column + unit.
      (`apsim_tools.py`, `data_sources.py`.)
- [ ] **Wire SILO + ASRIS fetchers** (`data_sources.resolve_climate/resolve_soil`).
- [ ] **Wire the eval agent** (Messages API + 4 tools) so `harness.py run` executes
      E3/E4 automatable evals end-to-end.
- [ ] Add the engine-gated golden smoke test once APSIM is installed.

## C. Agronomist owns (domain truth — I must not invent)
- [ ] **Gold answers / yield bands** for the 30-question bank and the golden test
      (`gold_answer` stays null until then).
- [ ] **Confirm defaults**: cultivar, sowing windows, initial soil water & N per
      crop (currently placeholders marked `# VERIFY` in `apsim_tools.py`).
- [ ] **Validate** that engine outputs are agronomically reasonable before trust.
- [ ] Expand the question bank from 30 → 40-60 (I can draft more questions
      unsupervised; the agronomist attaches answers).

## Done unsupervised this pass
- Repo scaffold, thin 4-tool surface, pure logic (scope/summary/fail-closed).
- 20/20 functional tests green; 20 benchmark evals; 30-question bank (gold=null).
- Docs (setup, supervision boundary, test/eval plan, answerability rubric).
- Deep-research scoping job (prior-art + design) — see docs/design_notes.md.
