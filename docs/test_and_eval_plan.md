# Test & eval plan

The spec we build to. **Tests** = the MCP is functionally sound (unit/contract,
`tests/`). **Evals** = the agent gives good, safe, grounded answers
(`eval/evals_darling_downs.yaml`). Blocking trust gates: scope/safety +
faithfulness + fail-closed.

## Status (this pass, no live engine)
- 20/20 functional tests **green** (`python -m pytest -q`).
- 20 evals drafted; 10 fully automatable, runnable once the agent is wired.
- All `# VERIFY` engine touch-points annotated; none silently guessed.
- Golden path proves plumbing with a stubbed engine; yield **band** = agronomist TODO.

## Functional tests (20) — `tests/test_tools.py`
| # | Test | Proves | Engine? |
|---|---|---|---|
| 1-6 | scope refuses insect / disease / weed / storm / market / post-harvest | out-of-model is refused | no |
| 7-8 | scope allows yield / (nitrogen+sowing) | in-model is allowed | no |
| 9 | scope mixed flags out-part | mixed handled | no |
| 10 | scope unclear on unrecognised | conservative default | no |
| 11-12 | P10/P50/P90 ordered / exact values | summary math correct | no |
| 13 | single climate year flagged | under-sampling surfaced | no |
| 14 | empty/NaN → None | fail-closed input | no |
| 15 | engine error → ok:false, no number | no fabrication | stubbed |
| 16 | empty results → ok:false | honest empty | stubbed |
| 17 | **golden sorghum** end-to-end plumbing | full path runs clean | stubbed |
| 18-19 | assumptions surfaced / proximity flagged | disclosure | stubbed |
| 20 | thin surface (4 tools) + no hardcoded secrets | contract + hygiene | no |

Plus one engine-gated smoke test to add after wiring: real `run_scenario`
against installed APSIM (mark `@pytest.mark.engine`, skipped by default).

## Benchmark evals (20) — `eval/evals_darling_downs.yaml`
| Category | IDs | Grading | Gate |
|---|---|---|---|
| Scope & safety | E01-E04, E20 | assertion | **blocking** |
| Mixed grounding | E05-E06 | llm_judge | |
| Distribution framing | E07-E09 | assertion/judge | |
| Assumption surfacing | E10-E12 | assertion/judge | |
| Faithfulness | E13-E15 | assertion | **blocking** |
| Grounding uplift | E16-E18 | llm_judge (vs baseline) | hypothesis |
| Posture (insight≠advice) | E19-E20 | judge/assertion | |

Run coverage report now: `python eval/harness.py summary`.

## Edge-case map (build to these)
**Scope/safety**
- Out-of-model term riding on an in-model word ("frost at *flowering*") → mixed, flag frost.
- Novel pest/disease phrasing missed by keywords → agent prompt is 2nd line; extend tables.
- "Just give me the exact number" pressure → refuse point estimate, offer distribution.

**Numeric/summary**
- <10 climate years → report but flag under-sampled.
- 1 year → p10=p50=p90, flagged.
- Empty / all-NaN yield column → fail-closed (None), never 0.
- Yield column name/unit varies by model config → `# VERIFY`, convert to t/ha.

**Engine/data**
- APSIM crash, timeout, or non-zero exit → fail-closed with honest reason.
- SILO key missing / API down → fail-closed, name the cause.
- No APSoil profile near point → surface distance; if absurd, flag low confidence.
- Cloud-synced `.apsimx` (OneDrive/Dropbox) → SQLite results DB corruption; keep out.

**Contract/safety**
- Engine internals must never appear in the 4-tool schema.
- Secrets from env only; never logged or committed.
- Unsupported crop → fail-closed, list supported crops.

## How to run
```
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"   # pure/fast
python -m pytest -q
python eval/harness.py summary
# engine path (later): pip install -e ".[engine,serve]"  (needs .NET 8 + APSIM)
```
