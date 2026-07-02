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
- [x] **apsimNGpy API confirmed on installed v1.5.5**; `# VERIFY` engine markers
      resolved. Yield variable + unit resolved (grain g/m² → t/ha per crop).
- [x] **Overrides wired + verified** (fertiliser N / cultivar / population edit the
      example managers; assumptions read back from the model). Sorghum N-response
      validated (0→160 kg N: P50 ~0.6→~8.4 t/ha).
- [x] Engine-gated golden + N-response tests added (skip without `APSIM_BIN_PATH`).
- [ ] **Build the AU data path (custom).** apsimNGpy `get_soil_from_web()` is US
      SSURGO/ISRIC — NOT APSoil/ASRIS. So: `resolve_soil` → ASRIS API nearest
      profile (+distance); `resolve_climate` → SILO DataDrill `.met` (weatherOz
      `get_data_drill_apsim` is a reference). Needs your SILO key + source calls —
      see DECISIONS.md.
- [ ] **Read/edit initial soil water + mineral N** from the profile (currently
      reported as "not yet read"). Needs an agronomic default — see DECISIONS.md.
- [ ] **Decide the P10/P50/P90 production method**: the example's own multi-year
      run vs a long historical SILO climate-year run (Yield Prophet style). Needs
      a modelling call — see DECISIONS.md.
- [ ] **Wire the eval agent** (Messages API + 4 tools) so `harness.py run` executes
      E3/E4 end-to-end. Grading dispatch is now implemented; needs `ANTHROPIC_API_KEY`
      + an agent callable.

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
- Docs (setup, supervision boundary, test/eval plan, answerability rubric).
- Deep-research scoping job (prior-art verdict: no duplication) — docs/research_scope.md.

## Done unsupervised (engine pass)
- Live APSIM engine wired: `run_scenario` runs sorghum/wheat/chickpea and returns
  real P10/P50/P90 (all artifacts forced off C:/OneDrive onto a local workdir).
- Real overrides: fertiliser N / cultivar / population edit the example managers;
  management read back so assumptions == what ran. N-response verified.
- Fixed a standing honesty bug: chickpea cultivar default was `Jimbour`; the
  example actually runs `Amethyst` — now read from the model.
- Test suite: **28 green** (26 pure + 2 engine-gated). README/design_notes updated.
