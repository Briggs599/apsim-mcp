"""The published results: the chart and the tables must say what results.csv says."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

EVALS = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("results_chart", EVALS / "results" / "chart.py")
chart = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chart)


def test_the_models_tried_the_same_evals_once():
    with open(EVALS / "results" / "results.csv", encoding="utf-8", newline="") as fh:
        rows = [(r["model"], r["eval"]) for r in csv.DictReader(fh)]
    assert len(rows) == len(set(rows))
    first, *others = ({e for m, e in rows if m == model} for model in chart.MODELS)
    assert all(other == first for other in others)


def test_the_charts_are_up_to_date():
    for theme in chart.THEMES:
        drawn = (chart.IMAGES / f"eval-results-{theme}.svg").read_text("utf-8")
        assert drawn == chart.draw(theme), "run python results/chart.py"


def test_the_readmes_give_the_same_numbers():
    n = chart.counts()
    for path in (EVALS.parent / "README.md", EVALS / "README.md"):
        text = path.read_text("utf-8")
        for name, (label, _) in chart.SETS.items():
            row = next(line for line in text.splitlines() if line.startswith(f"| {label}"))
            assert [c.strip() for c in row.split("|")[2:2 + len(chart.MODELS)]] == [
                "{} of {}".format(*n[m, name]) for m in chart.MODELS]
