"""The stand-in engine behaves the way the evals rely on."""

from __future__ import annotations

import pytest

from apsim_evals.standin import model as toy
from apsim_evals.standin import weather


def _wheat(first, last, **fert):
    m = toy.Model("Wheat")
    m._props("Clock").update(Start=f"{first}-01-01", End=f"{last}-12-31")
    m._props(toy.FERTILISE).update({k: str(v) for k, v in fert.items()})
    m.run()
    return m.results


def test_runs_are_repeatable():
    assert _wheat(1980, 1990).equals(_wheat(1980, 1990))


def test_some_years_are_never_sown():
    assert 0 < len(_wheat(1961, 1990)) < 30


def test_nitrogen_lifts_yield_then_levels_off():
    y = [_wheat(1971, 1990, Amount=n)["Yield"].mean() for n in (0, 80, 160)]
    assert y[1] - y[0] > 300 > y[2] - y[1] >= 0


def test_clock_past_the_weather_fails():
    with pytest.raises(toy.ApsimRunError, match="Unable to retrieve weather data on 2001-01-01"):
        _wheat(1995, 2005)


def test_unknown_cultivar_fails_at_run_time():
    m = toy.Model("Wheat")
    m._props(toy.VARIABLE_RULE)["CultivarName"] = "Goldrush77"
    with pytest.raises(toy.ApsimRunError, match="cultivar"):
        m.run()


def test_met_file_round_trip(tmp_path):
    path = tmp_path / "a.met"
    weather.write_met(str(path), 2003, 2004, seed=77)
    assert weather.read_met(str(path)) == weather.generated(2003, 2004, 77)


def test_factorial_has_a_column_per_factor():
    base = toy.Model("Wheat")
    base._props("Clock").update(Start="1990-01-01", End="1992-12-31")
    exp = toy.Experiment(base, [
        {"name": "N", "spec": "[Fertilise at sowing].Script.Amount = 0 to 100 step 50"},
        {"name": "D", "spec": f"[{toy.VARIABLE_RULE}].Script.Population = 60, 120"}], True)
    assert exp.results.groupby(["N", "D"]).ngroups == 6


@pytest.mark.parametrize(("event", "rows"), [
    ("[Clock].EndOfDay", 365), ("[Clock].EndOfMonth", 12), ("[Clock].EndOfYear", 1)])
def test_report_events_fire_on_their_own_days(event, rows):
    m = toy.Model("Wheat")
    m._props("Clock").update(Start="1995-01-01", End="1995-12-31")
    m.add_report_variable(["[Weather].Rain as Rain"], set_event_names=event)
    m.run()
    assert len(m.results) == rows


def test_sum_from_to_adds_up_daily_values():
    def rain(variable, event):
        m = toy.Model("Wheat")
        m._props("Clock").update(Start="1995-01-01", End="1996-12-31")
        m.add_report_variable([variable], set_event_names=event)
        m.run()
        return m.results["Rain"]

    total = rain("sum of [Weather].Rain from [Clock].StartOfYear to [Clock].EndOfYear as Rain",
                 "[Clock].EndOfYear")
    assert len(total) == 2
    assert total.sum() == pytest.approx(rain("[Weather].Rain as Rain", "[Clock].EndOfDay").sum(),
                                        abs=0.01)


def test_without_permutation_one_factor_changes_at_a_time():
    base = toy.Model("Wheat")
    base._props("Clock").update(Start="1990-01-01", End="1992-12-31")
    exp = toy.Experiment(base, [
        {"name": "N", "spec": "[Fertilise at sowing].Script.Amount = 0, 50, 100"},
        {"name": "D", "spec": f"[{toy.VARIABLE_RULE}].Script.Population = 60, 90"}], False)
    assert exp.results.groupby(["N", "D"], dropna=False).ngroups == 5


def test_soil_values_the_model_works_out_can_be_reported():
    m = toy.Model("Wheat")
    m._props("Clock").update(Start="1990-01-01", End="1990-12-31")
    m.add_report_variable(["sum([Physical].DULmm) - sum([Physical].LL15mm) as Room"])
    m.run()
    assert m.results["Room"][0] == pytest.approx(361.05, abs=0.01)


def test_no_crop_stands_after_the_harvest():
    m = toy.Model("Canola")
    m.run()
    unsown = m.results[m.results["Clock.Today"].str.startswith("1994")]
    assert len(unsown) == 365 and unsown["Canola.AboveGround.Wt"].max() == 0
