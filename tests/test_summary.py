"""Tests for the domain-neutral per-column summary (summary.column_stats). All pure."""
from __future__ import annotations

import math

from apsim_mcp.summary import column_stats


def test_column_stats_numeric():
    cs = column_stats("yield", [float(i) for i in range(1, 11)])
    assert cs.n == 10 and cs.n_missing == 0
    assert cs.min == 1.0 and cs.max == 10.0
    assert cs.p10 == 1.9 and cs.p50 == 5.5 and cs.p90 == 9.1  # numpy type-7
    assert cs.mean == 5.5


def test_column_stats_handles_none_and_nan():
    cs = column_stats("drainage", [1.0, None, math.nan, 3.0])
    assert cs.n == 2 and cs.n_missing == 2
    assert cs.min == 1.0 and cs.max == 3.0 and cs.p50 == 2.0


def test_column_stats_empty_and_all_missing():
    empty = column_stats("x", [])
    assert empty.n == 0 and empty.n_missing == 0
    assert empty.min is None and empty.p50 is None and empty.mean is None
    allnone = column_stats("x", [None, None])
    assert allnone.n == 0 and allnone.n_missing == 2
    assert allnone.p50 is None  # never a fabricated 0.0


def test_column_stats_non_numeric_column():
    # N5: a text column is not missing data. It is counted, with its distinct values.
    cs = column_stats("stage", ["emergence", "flowering", "maturity", "maturity", None])
    assert cs.kind == "text" and cs.n == 4 and cs.n_missing == 1 and cs.n_unique == 3
    assert cs.min is None and cs.p50 is None


def test_column_stats_round_to():
    cs = column_stats("frac", [1 / 3, 2 / 3], round_to=2)
    assert cs.mean == 0.5 and cs.min == 0.33


def test_small_values_are_not_rounded_to_zero():
    cs = column_stats("n2o", [0.000012344, 0.00003])
    assert cs.min == 0.00001234
    assert cs.max == 0.00003 and cs.mean > 0
    assert column_stats("yield", [1234.56789]).mean == 1234.5679
    assert column_stats("balance", [0.1 + 0.2 - 0.3] * 3).mean == 0
