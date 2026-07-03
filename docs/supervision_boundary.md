# Supervision boundary

Who owns what. The dividing line is: **plumbing is unsupervised; agronomic truth,
public exposure, and licensing are supervised.**

## Claude may do unsupervised
- Scaffold, refactor, and keep the tool surface thin (4 tools).
- Write pure logic: scope gate, P10/P50/P90 summary, fail-closed, assumptions.
- Write and run tests + the automatable evals (E3 scope/safety, E4 faithfulness).
- Draft biophysical eval **questions**, and populate `gold_answer` with **cited
  published benchmarks** (NVT/GRDC/ABS/CSIRO/peer-reviewed) sourced acting as an
  ag-scientist — each with a `source:`, or `null` where unsourceable. These are
  **provisional** and a local agronomist should still ratify them (see D6/D4).
- Resolve `# VERIFY` markers **against the installed apsimNGpy** and record how.
- Write docs; keep secrets out of the repo (env-only).
- Local git commits.

## Requires a human (you) or a domain expert
| Item | Owner | Why |
|---|---|---|
| Whether engine outputs are agronomically **correct** | Agronomist | Model ≠ truth; needs calibration/validation. |
| RATIFYING the cited gold answers / yield bands | Agronomist | Claude sourced provisional cited values (docs/darling_downs_benchmarks.md); an expert confirms them for real use. |
| Cultivar / sowing-window / initial water & N defaults | Agronomist | Config that shapes results; must be confirmed. |
| APSIM licence: non-commercial vs Special Use | You | Legal/commercial decision. |
| Any public push, repo, or result publication | You + OBA/release | Internal approval required first. |
| Real farming advice to a real person | Nobody (prohibited) | This is a research/insight tool. |
| Installing .NET 8 SDK + APSIM Next Gen binaries | You | System-level; tied to the licence choice. |
| SILO / Anthropic API keys | You | Provisioned in env, never committed. |

## Rule of thumb
If a task asserts something is **agronomically true**, exposes anything
**publicly**, or makes a **licensing** call — stop and ask. Everything that is
plumbing, safety-gating, or test scaffolding — proceed.
