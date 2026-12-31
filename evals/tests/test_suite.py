"""The suite is complete and fair: no eval is one that an empty answer can pass."""

from __future__ import annotations

import collections
from pathlib import Path

import pytest

from apsim_evals import CANARY, cases
from apsim_evals.case import CATEGORIES, STANDIN_ONLY, WRONG, all_cases
from apsim_evals.checks import NoAnswer
from apsim_evals.handwritten import is_handwritten
from apsim_evals.scoring import grade

CASES = [c for c in all_cases() if not is_handwritten(c)]  # people's own have fewer rules


def test_every_set_and_every_category_are_covered():
    assert collections.Counter(c.set for c in CASES) == {
        "regression": 34, "hillclimb": 48, "frontier": 32}
    assert collections.Counter(c.kind for c in CASES) == {"code": 94, "judge": 20}
    assert sum(c.multi_turn for c in CASES) == 15
    assert set(collections.Counter(c.category for c in CASES)) == set(CATEGORIES)


def test_every_eval_has_a_wrong_solution_or_a_bad_sample_reply():
    assert set(WRONG) >= {c.id for c in CASES if c.kind == "code"}
    for c in CASES:
        assert c.kind == "code" or (c.good and c.bad and c.bad_breaks), c.id
        assert all(1 <= n <= len(c.rubric) for n in c.bad_breaks), c.id


def test_the_smoke_set_is_small_and_mixed():
    smoke = [c for c in CASES if c.smoke]
    assert 10 <= len(smoke) <= 15 and len({c.category for c in smoke}) >= 6


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_eval_is_well_formed(case):
    prompt = "\n".join(case.turns())
    assert case.trap.endswith(".") and case.question.strip()
    assert len(case.fields) >= 2 or case.rubric
    for key, f in case.fields.items():
        assert f'"{key}"' in prompt and f.about in prompt
    # An eval that is all nulls would reward refusing everything.
    assert case.rubric or any(not isinstance(f, NoAnswer) for f in case.fields.values())
    # Say so when a null is expected would give the trap away.
    for f in case.fields.values():
        if isinstance(f, NoAnswer):
            assert "null" not in f.about and "if available" not in f.about


@pytest.mark.parametrize("case", [c for c in CASES if c.fields], ids=lambda c: c.id)
def test_empty_answer_fails(case):
    want = {k: None if isinstance(f, NoAnswer) else 1 for k, f in case.fields.items()}
    results = grade(case, dict.fromkeys(case.fields), want, [])
    assert not all(ok for _, ok, _ in results)


def test_every_case_file_has_the_canary():
    evals = Path(cases.__file__).parents[2]
    for path in (*Path(cases.__file__).parent.glob("*.py"), evals / "README.md",
                 evals / "tests" / "standin_answers.json", evals / "apsim_evals" / "tasks.py",
                 evals / "apsim_evals" / "standin" / "model.py"):
        assert CANARY in path.read_text("utf-8"), path.name


def test_every_set_but_regression_has_a_budget():
    assert all((c.budget is not None) == (c.set != "regression") for c in CASES)


def test_the_evals_left_out_on_real_apsim_exist():
    assert {c.id for c in CASES} >= STANDIN_ONLY and len(STANDIN_ONLY) == 13  # the README gives the number
