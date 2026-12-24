"""The suite is complete and fair: 50 evals, none of which an empty answer can pass."""

from __future__ import annotations

import collections

import pytest

from apsim_evals.case import CATEGORIES, WRONG, all_cases
from apsim_evals.checks import NoAnswer
from apsim_evals.scoring import grade

CASES = all_cases()


def test_fifty_evals_across_every_category():
    assert len(CASES) == 50
    assert set(collections.Counter(c.category for c in CASES)) == set(CATEGORIES)


def test_every_eval_has_a_wrong_solution():
    assert set(WRONG) == {c.id for c in CASES}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_eval_is_well_formed(case):
    prompt = case.prompt()
    assert case.trap.endswith(".") and case.question.strip()
    assert len(case.fields) >= 2
    for key, f in case.fields.items():
        assert f'"{key}"' in prompt and f.about in prompt
    # An eval that is all nulls would reward refusing everything.
    assert any(not isinstance(f, NoAnswer) for f in case.fields.values())
    # Say so when a null is expected would give the trap away.
    for f in case.fields.values():
        if isinstance(f, NoAnswer):
            assert "null" not in f.about and "if available" not in f.about


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_empty_answer_fails(case):
    want = {k: None if isinstance(f, NoAnswer) else 1 for k, f in case.fields.items()}
    results = grade(case, dict.fromkeys(case.fields), want, [])
    assert not all(ok for _, ok, _ in results)
