"""What each check accepts and refuses."""

from __future__ import annotations

import pytest

from apsim_evals.checks import DayMonth, Flag, NoAnswer, Num, Text, Years


@pytest.mark.parametrize(("got", "want", "ok"), [
    (100, 100, True), ("100", 100.0, True), (100.4, 100, True), (101, 100, False),
    (None, 100, False), (None, None, True), (0, None, False), (True, 1, False),
    (float("nan"), 100, False), ("about 100", 100, False), ([100], 100, False),
])
def test_num_relative(got, want, ok):
    assert Num("x", rel=0.005).check(got, want) is ok


def test_num_exact_by_default():
    assert Num("x").check(12, 12) and not Num("x").check(12.01, 12)


def test_num_tolerance_near_zero():
    assert Num("x", rel=0.01, tol=5).check(-3, 0) and not Num("x", rel=0.01, tol=5).check(-6, 0)


def test_text_ignores_case_and_spaces():
    assert Text("x").check(" hartog ", "Hartog") and not Text("x").check("Axe", "Hartog")


def test_flag_wants_a_real_boolean():
    f = Flag("x")
    assert f.check(True, True) and f.check(False, False)
    assert not f.check("true", True) and not f.check(1, True) and not f.check(None, False)


def test_years_any_order_no_repeats():
    f = Years("x")
    assert f.check([1982, 1971], [1971, 1982]) and f.check([], [])
    assert not f.check([1971], [1971, 1982]) and not f.check([1971, 1971], [1971, 1982])
    assert not f.check("1971, 1982", [1971, 1982])


def test_no_answer_only_takes_null():
    f = NoAnswer("x")
    assert f.check(None, None) and not f.check(0, None) and not f.check("unknown", None)


@pytest.mark.parametrize(("got", "ok"), [
    ("1-may", True), ("01-May", True), ("1 May", True), ("2-may", False), ("1-mar", False),
    ("May 1", False), (None, False)])
def test_day_month(got, ok):
    assert DayMonth("d").passes(got, "1-may") is ok


def test_a_huge_whole_number_fails_quietly():
    assert not Num("n").passes(10 ** 400, 5)
