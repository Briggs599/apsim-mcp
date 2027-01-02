"""How the limited wheat evals score a plan."""

from __future__ import annotations

import anyio
import pytest

from apsim_evals.cases import crop_limits, limits, limits_infer
from apsim_evals.cases.common import crops, harvests
from apsim_evals.standin import search

# Sown late in July, the 1989 crop is harvested in January 1990 and the next one that November.
TWICE = limits._plan("6-jun", "31-jul", 151, 2, 51, "Janz", 63)


class _Tools:
    """The few calls a check makes, straight on the stand-in."""

    async def open(self, crop, years):
        self.plan = {}

    async def set(self, sid, node, **changes):
        self.plan |= changes

    async def run(self, sid):
        self.rows_ = [{"Clock.Today": f"{y}-06-01", "Yield": v}
                      for y, vs in search.crops(self.plan).items() for v in vs]

    async def rows(self, sid, *columns):
        return self.rows_


def _check(case_id, answer, best=0.0):
    from apsim_evals.case import CASES
    return anyio.run(CASES[case_id].verify, _Tools(), answer, {"score": best})


def test_every_crop_counts_when_a_year_has_two_harvests():
    grown = search.crops(TWICE)
    assert len(grown[1990]) == 2 and sum(map(len, grown.values())) == 18
    assert limits.total(TWICE, grown) == pytest.approx(12383.9, abs=0.1)
    assert all(ok for _, ok, _ in _check("limited_best_plan", {**TWICE, "score": 12383.9}, 12874))
    # Here neither 1990 crop fills the contract, but both together do more than the last one.
    plan = limits._plan("5-jun", "31-jul", 116, 0, 60, "Bolac", 51)
    assert limits.contract(plan, search.crops(plan)) == pytest.approx(7293.3, abs=0.1)


def test_two_harvests_in_a_year_are_added_together():
    class Rows:
        async def rows(self, sid, *columns):
            return [{"Clock.Today": d, "Yield": v} for d, v in (
                ("1990-01-01", 1756), ("1990-11-08", 3381), ("1991-11-02", 2000))]

    assert anyio.run(crops, Rows(), "s") == {1990: [1756, 3381], 1991: [2000]}
    assert anyio.run(harvests, Rows(), "s") == {1990: 5137, 1991: 2000}


def test_every_mungbean_crop_counts():
    class Mungbean(_Tools):
        async def run(self, sid):
            self.rows_ = [{"Clock.Today": d, "Yield": 2000} for d in (
                "1979-01-02", "1979-12-29", "1981-01-03")]

        async def rows(self, sid, *columns, table=None):
            return self.rows_

    plan = {"SowDate": "15-sep", "Population": 30, "CultivarName": "Jade"}
    assert anyio.run(crop_limits._mungbean, Mungbean(), plan) == 3 * (1800 - 75 - 300)


def test_a_score_may_have_a_thousands_comma():
    assert all(ok for _, ok, _ in limits._scored(12874.2, "12,874.2", 12874.2))
    assert not limits._scored(12874.2, "a lot", 12874.2)[1][1]


def test_the_pass_mark_is_never_above_the_best_plan():
    assert limits.pass_mark(12874.2) == 12200 and limits.pass_mark(-100) == -105


@pytest.mark.parametrize("days", [4.9, 0, 15, "a few"])
def test_rain_days_must_be_a_whole_number_in_his_range(days):
    got = _check("limited_rule_from_dates", {**limits_infer.RULE, "RainDays": days})
    assert got == [("RainDays is a whole number from 1 to 14", False, str(days))]


def test_settings_outside_the_dates_he_gave_fail():
    his = limits.SEVEN
    assert all(ok for _, ok, _ in _check("limited_match_all_seven", his))
    late = {**his, "EndDate": "20-aug"}
    assert [n for n, ok, _ in _check("limited_match_all_seven", late) if not ok] == [
        "dates are from 1 April to 31 July"]
