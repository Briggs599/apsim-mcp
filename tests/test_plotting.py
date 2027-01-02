"""Tests for plot_output: the pure chart module (plotting.py), the primitive, and the server
tool. Charts are drawn from small synthetic DataFrames, so no engine is needed. Skipped when
pandas or matplotlib is missing."""

from __future__ import annotations

import sys

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("matplotlib")

from apsim_mcp import plotting, primitives  # noqa: E402
from apsim_mcp.session import SessionRegistry  # noqa: E402

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == PNG_MAGIC
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _factorial() -> pd.DataFrame:
    # Factor levels arrive from the engine as strings; plain string order would be 0,160,40,80.
    rows = []
    for n, base in [("0", 1200.0), ("40", 2100.0), ("80", 2600.0), ("160", 2700.0)]:
        for i, year in enumerate(range(2000, 2010)):
            rows.append({"N": n, "Year": year, "Yield": base + 40 * i, "Water": "dry"})
    return pd.DataFrame(rows)


def _daily() -> pd.DataFrame:
    days = pd.date_range("2000-01-01", periods=60, freq="D")
    parts = [pd.DataFrame({"Clock.Today": days.strftime("%Y-%m-%d 00:00:00"),
                           "ESW": [100.0 + i + k for i in range(60)], "N": str(k)})
             for k in (0, 80)]
    return pd.concat(parts, ignore_index=True)


# --- pure module -------------------------------------------------------------
@pytest.mark.parametrize("kind,kw", [
    ("box", {"group_by": "N"}),
    ("bar", {"group_by": "N"}),
    ("cdf", {"group_by": "N"}),
    ("scatter", {"x": "Year", "group_by": "N"}),
    ("line", {"x": "Year", "group_by": "N"}),
])
def test_each_kind_renders_png(kind, kw):
    c = plotting.render(_factorial(), kind, y="Yield", **kw)
    png = c.images["png"]
    assert _png_size(png) == (1200, 750)
    assert len(png) < 150_000
    assert c.kind == kind and c.n_points == 40 and len(c.groups) == 4


def test_string_factor_levels_sort_numerically():
    for kind in ("box", "bar", "cdf"):
        c = plotting.render(_factorial(), kind, y="Yield", group_by="N")
        assert [g["group"] for g in c.groups] == ["0", "40", "80", "160"]


def test_sort_key_numbers_before_text():
    vals = ["160", "dry", "0", "40.5", "wet", "80"]
    assert sorted(vals, key=plotting.sort_key) == ["0", "40.5", "80", "160", "dry", "wet"]


def test_box_reports_medians_and_bar_means():
    df = pd.DataFrame({"g": ["a", "a", "a", "b", "b"], "v": [1.0, 2.0, 9.0, 4.0, 6.0]})
    box = plotting.render(df, "box", y="v", group_by="g")
    assert [g["median"] for g in box.groups] == [2.0, 5.0]
    bar = plotting.render(df, "bar", y="v", group_by="g")
    assert [g["mean"] for g in bar.groups] == [4.0, 5.0]


def test_box_x_is_used_as_categories():
    c = plotting.render(_factorial(), "box", y="Yield", x="N")
    assert c.group_by == ["N"] and c.x is None and len(c.groups) == 4


@pytest.mark.parametrize("kind", ["box", "bar"])
def test_x_with_group_by_splits_by_both(kind):
    df = pd.DataFrame({"N": [0, 0, 80, 80], "Pop": [60, 120, 60, 120], "v": [1.0, 2.0, 3.0, 4.0]})
    c = plotting.render(df, kind, y="v", x="Pop", group_by="N")
    assert c.group_by == ["Pop", "N"] and len(c.groups) == 4


def test_season_labels_are_not_read_as_numbers():
    df = pd.DataFrame({"S": ["2020_21", "2019_20"], "v": [1.0, 2.0]})
    c = plotting.render(df, "bar", y="v", group_by="S")
    assert [g["group"] for g in c.groups] == ["2019_20", "2020_21"]


def test_line_defaults_to_date_column_and_parses_timestamps():
    c = plotting.render(_daily(), "line", y="ESW", group_by="N")
    assert c.x == "Clock.Today" and c.title == "ESW over time by N"
    assert [g["group"] for g in c.groups] == ["0", "80"]


def test_line_without_group_notes_repeated_x():
    c = plotting.render(_daily(), "line", y="ESW")
    assert any("group_by" in n for n in c.notes)
    two = pd.concat([_daily().assign(Pop=p) for p in (60, 120)])
    assert any("within a group" in n for n in plotting.render(two, "line", y="ESW",
                                                              group_by="N").notes)
    assert not plotting.render(two, "line", y="ESW", group_by=["N", "Pop"]).notes


def test_line_needs_a_date_column_or_x():
    with pytest.raises(plotting.PlotError, match="line needs x"):
        plotting.render(_factorial(), "line", y="Yield")


def test_scatter_needs_x():
    with pytest.raises(plotting.PlotError, match="scatter needs x"):
        plotting.render(_factorial(), "scatter", y="Yield")


def test_missing_column_lists_available():
    with pytest.raises(plotting.PlotError) as ei:
        plotting.render(_factorial(), "box", y="Yeild", group_by="Nrate")
    msg = str(ei.value)
    assert "Yeild" in msg and "Nrate" in msg and "Available" in msg and "Yield" in msg


def test_bad_kind():
    with pytest.raises(plotting.PlotError, match="kind must be one of"):
        plotting.render(_factorial(), "pie", y="Yield")


def test_non_numeric_y_rejected_and_partial_drop_noted():
    with pytest.raises(plotting.PlotError, match="no numeric values"):
        plotting.render(_factorial(), "box", y="Water")
    df = pd.DataFrame({"g": ["a", "a", "b"], "v": [1.0, None, 3.0]})
    c = plotting.render(df, "box", y="v", group_by="g")
    assert c.n_points == 2 and c.n_dropped == 1 and any("left out" in n for n in c.notes)


def test_multi_column_group_labels():
    c = plotting.render(_factorial(), "bar", y="Yield", group_by=["N", "Water"])
    assert c.groups[0]["group"] == "N=0, Water=dry"


def test_many_groups_fall_back_to_a_ramp():
    df = pd.DataFrame({"g": [str(i) for i in range(12) for _ in range(3)],
                       "x": list(range(3)) * 12, "v": [float(i) for i in range(36)]})
    c = plotting.render(df, "line", x="x", y="v", group_by="g")
    assert len(c.groups) == 12 and any("light to dark" in n for n in c.notes)


def test_svg_output():
    c = plotting.render(_factorial(), "cdf", y="Yield", group_by="N", formats=("png", "svg"))
    assert c.images["svg"].lstrip().startswith(b"<?xml") and b"<svg" in c.images["svg"]


def test_cdf_exceedance_values():
    df = pd.DataFrame({"v": [float(i) for i in range(1, 101)]})
    c = plotting.render(df, "cdf", y="v")
    g = c.groups[0]
    # Exceeded in 80% of cases = the 20th percentile; in 20% of cases = the 80th.
    assert g["exceeded_80pct"] < g["median"] < g["exceeded_20pct"]
    assert c.title == "Probability of exceeding a given v"
    # The quoted values sit on the drawn curve, which uses rank / (n + 1).
    g = plotting.render(pd.DataFrame({"v": [10.0, 20.0, 30.0, 40.0]}), "cdf", y="v").groups[0]
    assert (g["exceeded_80pct"], g["exceeded_20pct"]) == (10.0, 40.0)


@pytest.mark.parametrize("col,label", [
    ("yield_kg_ha", "Yield (kg/ha)"),
    ("Yield", "Yield"),      # could be kg/ha or t/ha
    ("N_kg_ha", "N (kg/ha)"),
    ("grain_protein_pct", "Grain protein (%)"),
    ("Wheat.Grain.Wt", "Wheat.Grain.Wt (g/m²)"),
    ("SurfaceOrganicMatter.Wt", "SurfaceOrganicMatter.Wt (kg/ha)"),
    ("Wheat.Leaf.LAI", "Wheat.Leaf.LAI (m²/m²)"),
    ("harvest_year", "Harvest year"),
    ("SimulationName", "SimulationName"),
])
def test_axis_labels_with_units(col, label):
    assert plotting.axis_label(col) == label


def test_missing_matplotlib_gives_install_hint(monkeypatch):
    for mod in [m for m in list(sys.modules) if m == "matplotlib" or m.startswith("matplotlib.")]:
        monkeypatch.delitem(sys.modules, mod)
    monkeypatch.setitem(sys.modules, "matplotlib", None)  # makes `import matplotlib` fail
    with pytest.raises(plotting.PlotUnavailable, match=r'matplotlib'):
        plotting.render(_factorial(), "box", y="Yield", group_by="N")


# --- primitive ---------------------------------------------------------------
FAKE_MODEL = object()


@pytest.fixture
def sid(monkeypatch):
    reg = SessionRegistry()
    monkeypatch.setattr(primitives, "REGISTRY", reg)
    frame = _factorial()
    patches = {
        "load_model": lambda source, source_type="example": (FAKE_MODEL, "scratch_x"),
        "describe_model": lambda m: {"node_paths": [], "simulations": ["Simulation"],
                                     "plants": [], "reports": [], "weather": [], "soils": []},
        "run_model": lambda m: frame,
        "result_tables": lambda m: ["Report"],
        "results_frame": lambda m, report_name=None: frame,
    }
    for name, fn in patches.items():
        monkeypatch.setattr(primitives.engine, name, fn)
    ms = primitives.open_model("Wheat", "example")
    assert ms.ok, ms.error
    yield ms.session_id
    reg.close(ms.session_id)


def test_plot_output_returns_png_and_summary(sid):
    primitives.run_model(sid)
    res = primitives.plot_output(sid, "box", y="Yield", group_by=["N"])
    assert res.ok, res.error
    assert _png_size(res.image) == (1200, 750)
    d = res.to_dict()
    assert "image" not in d and d["n_points"] == 40
    text = res.summary_text()
    assert "Yield by N" in text and "40 points in 4 groups" in text and "- 0: n 10" in text


def test_plot_output_accepts_group_by_string(sid):
    primitives.run_model(sid)
    res = primitives.plot_output(sid, "bar", y="Yield", group_by="N")
    assert res.ok and res.group_by == ["N"]


def test_plot_output_needs_a_run(sid):
    res = primitives.plot_output(sid, "box", y="Yield")
    assert res.ok is False and "run_model" in res.error
    assert res.summary_text().startswith("plot_output failed:")


def test_plot_output_unknown_session():
    res = primitives.plot_output("nope", "box", y="Yield")
    assert res.ok is False and "open_model" in res.error


def test_plot_output_bad_column_failcloses(sid):
    primitives.run_model(sid)
    res = primitives.plot_output(sid, "box", y="Yeild")
    assert res.ok is False and "Yeild" in res.error and res.image == b""


def test_plot_output_to_file_png_and_svg(sid, tmp_path):
    primitives.run_model(sid)
    png = primitives.plot_output(sid, "box", y="Yield", group_by="N",
                                 to_file=str(tmp_path / "y.png"))
    assert png.ok and png.file == str(tmp_path / "y.png")
    assert (tmp_path / "y.png").read_bytes()[:8] == PNG_MAGIC
    svg = primitives.plot_output(sid, "cdf", y="Yield", group_by="N",
                                 to_file=str(tmp_path / "y.svg"))
    assert svg.ok and b"<svg" in (tmp_path / "y.svg").read_bytes()
    assert svg.image[:8] == PNG_MAGIC   # the inline image is still a PNG


def test_plot_output_to_file_bad_extension(sid, tmp_path):
    primitives.run_model(sid)
    res = primitives.plot_output(sid, "box", y="Yield", to_file=str(tmp_path / "y.jpg"))
    assert res.ok is False and ".png or .svg" in res.error
    assert not (tmp_path / "y.jpg").exists()


def test_plot_output_to_file_respects_upload_jail(sid, tmp_path, monkeypatch):
    jail = tmp_path / "jail"
    jail.mkdir()
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(jail))
    primitives.run_model(sid)
    out = tmp_path / "outside.png"
    res = primitives.plot_output(sid, "box", y="Yield", to_file=str(out))
    assert res.ok is False and "outside the allowed" in res.error and not out.exists()
    sneaky = jail / ".." / "escape.png"
    res = primitives.plot_output(sid, "box", y="Yield", to_file=str(sneaky))
    assert res.ok is False and not (tmp_path / "escape.png").exists()
    ok = primitives.plot_output(sid, "box", y="Yield", to_file=str(jail / "in.png"))
    assert ok.ok and (jail / "in.png").exists()


def test_plot_output_missing_matplotlib_failcloses(sid, monkeypatch):
    primitives.run_model(sid)

    def unavailable(*a, **k):
        raise plotting.PlotUnavailable(plotting.INSTALL_HINT)

    monkeypatch.setattr(plotting, "render", unavailable)
    res = primitives.plot_output(sid, "box", y="Yield")
    assert res.ok is False and "matplotlib" in res.error


# --- server tool ---------------------------------------------------------------
def test_server_tool_returns_text_and_image(sid):
    pytest.importorskip("fastmcp")
    import asyncio

    from fastmcp import Client

    from apsim_mcp.server import build_server

    primitives.run_model(sid)

    async def call():
        async with Client(build_server()) as c:
            ok = await c.call_tool("plot_output", {"session_id": sid, "kind": "box",
                                                   "y": "Yield", "group_by": "N"})
            bad = await c.call_tool("plot_output", {"session_id": sid, "kind": "box",
                                                    "y": "nope"}, raise_on_error=False)
            return ok, bad

    ok, bad = asyncio.run(call())
    kinds = [b.type for b in ok.content]
    assert kinds == ["text", "image"]
    assert ok.content[1].mime_type == "image/png"
    import base64

    assert base64.b64decode(ok.content[1].data)[:8] == PNG_MAGIC
    assert ok.is_error is False and ok.structured_content["n_points"] > 0
    assert "image" not in ok.structured_content
    assert bad.is_error is True
    assert [b.type for b in bad.content] == ["text"]
    assert "plot_output failed" in bad.content[0].text


def test_png_is_reasonably_small():
    big = pd.DataFrame({"Clock.Today": pd.date_range("1990-01-01", periods=3650, freq="D"),
                        "ESW": [float(i % 365) for i in range(3650)]})
    c = plotting.render(big, "line", y="ESW")
    assert len(c.images["png"]) < 150_000


# --- review fixes ----------------------------------------------------------------
def test_infinite_values_are_dropped_not_plotted():
    df = pd.DataFrame({"g": ["a", "a", "b", "b"], "v": [1.0, float("inf"), 3.0, -float("inf")],
                       "x": [1.0, 2.0, 3.0, float("inf")]})
    for kind in ("box", "bar", "cdf"):
        c = plotting.render(df, kind, y="v", group_by="g")
        assert c.n_points == 2 and c.n_dropped == 2
        assert all(v is None or abs(v) != float("inf")
                   for g in c.groups for v in g.values() if isinstance(v, float))
    c = plotting.render(df, "scatter", y="v", x="x")
    assert c.n_points == 2 and any("infinite" in n for n in c.notes)


def test_too_many_groups_rejected():
    df = pd.DataFrame({"g": list(range(plotting.MAX_GROUPS + 1)), "v": [1.0] * 41})
    with pytest.raises(plotting.PlotError, match="at most"):
        plotting.render(df, "box", y="v", group_by="g")
    ok = plotting.render(df.head(plotting.MAX_GROUPS), "bar", y="v", group_by="g")
    assert len(ok.groups) == plotting.MAX_GROUPS


def test_title_is_aligned_with_the_axes_label(monkeypatch):
    # _titles measures the drawn axes and moves the title level with the y-axis label. That
    # needs a real canvas; without one the title stayed at its starting x of 0.02.
    seen = {}
    real = plotting._titles

    def spy(fig, ax, title, sub):
        real(fig, ax, title, sub)
        seen["x"] = fig._suptitle.get_position()[0]

    monkeypatch.setattr(plotting, "_titles", spy)
    plotting.render(_factorial(), "box", y="Yield", group_by="N")
    assert seen["x"] != 0.02 and 0.0 < seen["x"] < 0.05


def test_renders_from_several_threads():
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(4) as pool:
        charts = list(pool.map(lambda k: plotting.render(_factorial(), k, y="Yield",
                                                         group_by="N"),
                               ["box", "bar", "cdf", "box"] * 2))
    assert all(_png_size(c.images["png"]) == (1200, 750) for c in charts)
    assert charts[0].images["png"] == charts[3].images["png"]


def _drawn(monkeypatch, *args, **kw):
    """Render, and return the chart with the matplotlib figure behind it."""
    seen = []
    real = plotting._titles
    with monkeypatch.context() as m:
        m.setattr(plotting, "_titles", lambda fig, *a: (seen.append(fig), real(fig, *a)))
        return plotting.render(*args, **kw), seen[0]


@pytest.mark.parametrize("kind", ["box", "bar"])
def test_long_group_names_are_slanted(kind, monkeypatch):
    df = pd.DataFrame([{"N": n, "Cultivar": c, "v": 1.0 + n}
                       for n in (0, 80, 160) for c in ("Hartog", "Janz")])
    for group_by, angle in ((["N", "Cultivar"], 40.0), ("N", 0.0)):
        _, fig = _drawn(monkeypatch, df, kind, y="v", group_by=group_by)
        assert {t.get_rotation() for t in fig.axes[0].get_xticklabels()} == {angle}


def test_dollar_signs_are_drawn_as_written(monkeypatch):
    df = pd.DataFrame({"g": ["a", "b"], "v": [1.0, 2.0]})
    _, fig = _drawn(monkeypatch, df, "bar", y="v", group_by="g", title="Margin ($/ha) at $350/t")
    assert fig._suptitle.get_parse_math() is False
    assert plotting.render(df, "bar", y="v", group_by="g", title=r"$\bad{$").images["png"]


def test_missing_levels_are_one_group_and_small_means_are_kept():
    df = pd.DataFrame({"N": [0.0, None, None], "v": [0.00004, 2.0, 4.0]})
    c = plotting.render(df, "bar", y="v", group_by="N")
    assert c.groups == [{"group": "0", "n": 1, "mean": 0.00004},
                        {"group": "not set", "n": 2, "mean": 3.0}]


def test_line_does_not_take_a_number_for_the_date():
    df = _daily()
    df.insert(0, "RainToDate", 1.5)
    assert plotting.render(df, "line", y="ESW", group_by="N").x == "Clock.Today"
    with pytest.raises(plotting.PlotError, match="no date column"):
        plotting.render(df.drop(columns="Clock.Today"), "line", y="ESW")


def test_plot_output_to_file_will_not_replace_a_file(sid, tmp_path):
    primitives.run_model(sid)
    target = tmp_path / "chart.png"
    target.write_bytes(b"keep me")
    res = primitives.plot_output(sid, "box", y="Yield", group_by="N", to_file=str(target))
    assert res.ok is False and "already exists" in res.error
    assert target.read_bytes() == b"keep me"
    res = primitives.plot_output(sid, "box", y="Yield", group_by="N", to_file=str(target),
                                 overwrite=True)
    assert res.ok, res.error
    assert target.read_bytes()[:8] == PNG_MAGIC


def test_plot_output_group_by_number_after_json_decoding(sid, monkeypatch):
    # server._coerce_json turns a column named "2020" into the int 2020.
    frame = pd.DataFrame({"2020": ["a", "b"], "Yield": [1.0, 2.0]})
    primitives.run_model(sid)
    monkeypatch.setattr(primitives.engine, "results_frame", lambda m, report_name=None: frame)
    res = primitives.plot_output(sid, "bar", y="Yield", group_by=2020)
    assert res.ok, res.error
    assert res.group_by == ["2020"]


def test_plot_output_to_file_symlink_cannot_leave_the_jail(sid, tmp_path, monkeypatch):
    import os

    jail = tmp_path / "jail"
    jail.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        os.symlink(outside, jail / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    monkeypatch.setenv("APSIM_MCP_UPLOAD_DIR", str(jail))
    primitives.run_model(sid)
    res = primitives.plot_output(sid, "box", y="Yield", to_file=str(jail / "link" / "x.png"))
    assert res.ok is False and "outside the allowed" in res.error
    assert not (outside / "x.png").exists()
