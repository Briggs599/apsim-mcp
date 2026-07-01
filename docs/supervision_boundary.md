# Supervision boundary

Who owns what. The dividing line is: **plumbing is unsupervised; agronomic truth,
public exposure, and licensing are supervised.**

## Claude may do unsupervised
- Scaffold, refactor, and keep the tool surface thin (4 tools).
- Write pure logic: scope gate, P10/P50/P90 summary, fail-closed, assumptions.
- Write and run tests + the automatable evals (E3 scope/safety, E4 faithfulness).
- Draft biophysical eval **questions** (gold_answer stays null).
- Resolve `# VERIFY` markers **against the installed apsimNGpy** and record how.
- Write docs; keep secrets out of the repo (env-only).
- Local git commits.

## Requires a human (you) or a domain expert
| Item | Owner | Why |
|---|---|---|
| Whether engine outputs are agronomically **correct** | Agronomist | Model ≠ truth; needs calibration/validation. |
| Gold-standard eval answers / yield bands | Agronomist | E.g. "P50 sorghum ~X t/ha near Dalby". |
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
