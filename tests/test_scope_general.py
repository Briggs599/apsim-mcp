"""Tests for the domain-split scope gate (scope.py domain="general") and the
domain-neutral summary.column_stats — the new general-tier surface. All pure.

The au_grain default MUST stay byte-compatible with the historical grain behaviour;
"general" must stop refusing what APSIM can actually model (pasture/grazing) while still
refusing what it genuinely cannot (pests, markets).
"""

from __future__ import annotations

import math

from apsim_mcp.apsim_tools import check_answerability
from apsim_mcp.scope import capabilities, classify_question
from apsim_mcp.summary import column_stats


# --- general domain: stops denying what APSIM can model --------------------
def test_general_allows_pasture_grazing():
    r = classify_question("How much lucerne pasture biomass under grazing?", domain="general")
    assert r.verdict == "in_model"
    assert "pasture/forage" in r.in_model_topics
    assert r.out_of_model_flags == []


def test_general_still_refuses_pests():
    r = classify_question("Should I spray for an aphid infestation?", domain="general")
    assert r.verdict == "out_of_model"
    assert "pest/insect" in r.out_of_model_flags


def test_general_still_refuses_markets():
    r = classify_question("What is the grain price in $/t next month?", domain="general")
    assert r.verdict == "out_of_model"
    assert "market/economic" in r.out_of_model_flags


def test_general_recognises_soil_carbon():
    r = classify_question("Model soil organic carbon sequestration under stubble", domain="general")
    assert r.verdict == "in_model"
    assert "soil_carbon" in r.in_model_topics


def test_general_recognises_n_leaching():
    r = classify_question("Estimate nitrate leaching and N2O loss", domain="general")
    assert r.verdict == "in_model"
    assert "n_environment" in r.in_model_topics


def test_general_mixed_guidance_is_neutral():
    r = classify_question("nitrate leaching but also fungicide for rust", domain="general")
    assert r.verdict == "mixed"
    assert r.in_model_topics and r.out_of_model_flags
    assert "P10/P50/P90" not in r.guidance  # no grain decile framing
    assert "no module for" in r.guidance


def test_general_unclear_names_the_wider_envelope():
    r = classify_question("hello there", domain="general")
    assert r.verdict == "unclear"
    assert "pasture" in r.guidance  # neutral: crop / pasture / tree


# --- au_grain default: byte-compatible with the historical behaviour -------
def test_au_grain_still_refuses_livestock():
    r = check_answerability("What stocking rate for my cattle?")  # public entry, default domain
    assert r.verdict == "out_of_model"
    assert "livestock/grazing" in r.out_of_model_flags


_BYTE_COMPAT_QS = [
    "What sorghum yield can I expect near Dalby?",   # in_model
    "Should I spray for aphids?",                    # out_of_model
    "N rate advice plus helicoverpa control?",       # mixed
    "hello",                                         # unclear
    "What stocking rate for cattle?",                # out_of_model (livestock)
    "When does wheat reach flowering?",              # in_model (phenology)
    "grain price forecast and margins",              # out_of_model (market)
    "irrigation scheduling for chickpea",            # in_model (irrigation)
]


def test_default_domain_matches_explicit_au_grain():
    for q in _BYTE_COMPAT_QS:
        assert classify_question(q).to_dict() == classify_question(q, domain="au_grain").to_dict()


def test_au_grain_and_general_diverge_on_livestock():
    q = "What stocking rate for cattle?"
    assert classify_question(q, domain="au_grain").verdict == "out_of_model"
    assert classify_question(q, domain="general").verdict != "out_of_model"


def test_capabilities_au_grain_lists_livestock_out():
    caps = capabilities()
    assert any("Livestock" in x for x in caps.out_of_model)
    assert capabilities("au_grain").to_dict() == caps.to_dict()  # default == au_grain


def test_capabilities_general_lists_grazing_in():
    caps = capabilities("general")
    assert any("razing" in x or "pasture" in x.lower() for x in caps.in_model)
    assert not any("Livestock" in x for x in caps.out_of_model)


# --- column_stats: domain-neutral per-column summary -----------------------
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
    cs = column_stats("stage", ["emergence", "flowering", "maturity"])
    assert cs.n == 0 and cs.n_missing == 3
    assert cs.min is None and cs.p50 is None


def test_column_stats_round_to():
    cs = column_stats("frac", [1 / 3, 2 / 3], round_to=2)
    assert cs.mean == 0.5 and cs.min == 0.33
