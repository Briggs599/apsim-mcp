"""Tests for metfile.py: tav/amp recomputed the way APSIM defines them.

Bug B14 (first reported in the Mage4564/apsim-mcp fork): apsimNGpy writes ``amp`` as the
mean daily range. APSIM's ``amp`` is the warmest monthly mean minus the coldest.
"""

from __future__ import annotations

import datetime as dt
import math

import pytest

from apsim_mcp import metfile


def _month_temp(month: int) -> float:
    """Monthly mean temperature: 20 oC on average, warmest (28) in Jan, coldest (12) in Jul."""
    return 20.0 + 8.0 * math.cos(2 * math.pi * (month - 1) / 12)


def _met(years=(1990, 1991), header=("tav =20.0", "amp =12.0"), fill=None, date_col=False,
         nl="\n") -> str:
    """A .met file like apsimNGpy writes: daily range 12 oC, so its amp would be 12."""
    lines = ["!site: Not stated", "latitude = -27.18 ", "longitude = 151.26", *header]
    if date_col:
        lines += ["date radn maxt mint rain", "() (MJ/m2/day) (oC) (oC) (mm)"]
    else:
        lines += ["year day radn maxt mint rain", "() () (MJ/m2/day) (oC) (oC) (mm)"]
    for y in years:
        d = dt.date(y, 1, 1)
        while d.year == y:
            t = _month_temp(d.month)
            maxt, mint = t + 6.0, t - 6.0
            if fill and (d.month, d.day) in fill:
                maxt = fill[(d.month, d.day)]
            doy = d.timetuple().tm_yday
            lead = d.isoformat() if date_col else f"{y} {doy}"
            lines.append(f"{lead} 20.0 {maxt} {mint} 0.0")
            d += dt.timedelta(days=1)
    return nl.join(lines) + nl


def test_compute_matches_apsim_definition():
    tav, amp = metfile.compute_tav_amp(_met())
    assert tav == pytest.approx(20.0, abs=1e-9)
    assert amp == pytest.approx(16.0, abs=1e-9)   # 28 - 12, not the 12 oC daily range


def test_fix_rewrites_apsimngpy_header():
    text, tav, amp = metfile.fix_tav_amp(_met())
    assert (tav, amp) == (20.0, 16.0)
    lines = text.splitlines()
    assert "tav = 20.00 (oC) ! annual average ambient temperature" in lines
    assert "amp = 16.00 (oC) ! annual amplitude in mean monthly temperature" in lines
    assert "amp =12.0" not in text and "tav =20.0" not in text
    # header lines stay above the column line, and data is untouched
    assert lines.index("amp = 16.00 (oC) ! annual amplitude in mean monthly temperature") < \
        lines.index("year day radn maxt mint rain")
    assert len(lines) == len(_met().splitlines())


def test_fix_inserts_missing_header_lines():
    text, tav, amp = metfile.fix_tav_amp(_met(header=()))
    lines = text.splitlines()
    col = lines.index("year day radn maxt mint rain")
    assert lines[col - 2].startswith("tav = 20.00") and lines[col - 1].startswith("amp = 16.00")


def test_fix_keeps_crlf_line_endings():
    text, _, _ = metfile.fix_tav_amp(_met(nl="\r\n"))
    assert "amp = 16.00 (oC) ! annual amplitude in mean monthly temperature\r\n" in text
    assert "\n" not in text.replace("\r\n", "")


def test_fill_values_and_nan_are_skipped():
    # A -999 fill and a nan in January would drag the mean down if they were used.
    text = _met(fill={(1, 5): -999.0, (1, 6): float("nan")})
    tav, amp = metfile.compute_tav_amp(text)
    assert tav == pytest.approx(20.0, abs=1e-9) and amp == pytest.approx(16.0, abs=1e-9)


def test_date_column_format():
    tav, amp = metfile.compute_tav_amp(_met(date_col=True))
    assert tav == pytest.approx(20.0) and amp == pytest.approx(16.0)


def test_partial_years_are_ignored_when_a_full_year_exists():
    full = _met(years=(1990,))
    extra = "\n".join(f"1991 {d} 20.0 40.0 30.0 0.0" for d in range(1, 32)) + "\n"
    tav, amp = metfile.compute_tav_amp(full + extra)   # a hot partial January in 1991
    assert tav == pytest.approx(20.0) and amp == pytest.approx(16.0)


def test_too_little_data_leaves_text_unchanged():
    short = "\n".join(_met().splitlines()[:40]) + "\n"  # about a month of data
    assert metfile.compute_tav_amp(short) is None
    assert metfile.fix_tav_amp(short) == (short, None, None)
    assert metfile.fix_tav_amp("not a met file") == ("not a met file", None, None)


def test_year_range():
    assert metfile.year_range(_met(years=(1995, 1996, 1997))) == (1995, 1997)
    assert metfile.year_range("") is None


def test_fix_file_in_place(tmp_path):
    p = tmp_path / "w.met"
    p.write_text(_met(), encoding="utf-8")
    assert metfile.fix_tav_amp_file(str(p)) == (20.0, 16.0)
    assert "amp = 16.00" in p.read_text(encoding="utf-8")
