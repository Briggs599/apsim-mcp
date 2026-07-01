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

## B. Sync with me, then I build (needs the engine present / your input)
- [ ] **Confirm the researched apsimNGpy API on installed v1.5.5** and resolve the
      `# VERIFY` markers. Entry points are now researched (ApsimModel,
      edit_model_by_path, run, get_simulated_output/.results, inspect_model) but
      NOT checked against a pinned build. Still open: yield report variable + unit.
- [ ] **Build the AU data path (custom).** Research found apsimNGpy's
      `get_soil_from_web()` is US SSURGO — NOT APSoil/ASRIS. So:
      `resolve_soil` → ASRIS API nearest profile (+distance); `resolve_climate` →
      SILO DataDrill `.met` (weatherOz `get_data_drill_apsim` is a reference).
- [ ] **Decide the P10/P50/P90 production method** (open question): long historical
      climate-year run (Yield Prophet style) vs factorial. Needs a modelling call.
- [ ] **Wire the eval agent** (Messages API + 4 tools) so `harness.py run` executes
      E3/E4 end-to-end. (apsimNGpy.validation.evaluator can back accuracy metrics.)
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
- Deep-research scoping job (prior-art verdict: no duplication) — docs/research_scope.md.
