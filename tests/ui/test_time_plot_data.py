"""The time plot payload can be replayed without a window or an event loop."""
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.signal.filters import FilterSpec
from mf4_analyzer.ui.time_curve_bindings import TimeCurveBinding, TimeDataRef
from mf4_analyzer.ui.time_plot_data import build_time_plot_data
from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

pytestmark = pytest.mark.static_source
ANGLE = CustomXAxisSpec(mode="channel", resolver="per_source_name", channel="Angle")
CHECKED = [("b", "Speed", "#4400aa"), ("a", "Speed", "#0055cc")]


def _source(name, offset=0, step=.01, size=400):
    i = np.arange(size, dtype=float)
    df = pd.DataFrame({"time": offset + i * step, "Speed": i + offset, "Angle": 100 + i + offset})
    return FileData(name, df, list(df), {"Speed": "rpm", "Angle": "deg"})


def test_assembly_needs_no_qt_widgets_or_main_window():
    subprocess.run([sys.executable, "-c", """
import sys
from mf4_analyzer.ui.time_plot_data import build_time_plot_data
assert not build_time_plot_data([], {})
for name in ("PyQt5.QtWidgets", "pyqtgraph", "mf4_analyzer.ui.main_window",
             "mf4_analyzer.ui.view_state", "mf4_analyzer.ui.inspector_sections.time_filter"):
    assert name not in sys.modules, name
"""], check=True, timeout=20)


def test_multirate_x_uses_each_files_own_clock_and_source():
    files = {"a": _source("a.csv"), "b": _source("b.csv", 1, .02)}
    built = build_time_plot_data(CHECKED, files, applied_x=ANGLE, time_range=(1., 1.2))
    assert built.applied_x == ANGLE and built.x_unit == "deg"
    assert not built.issues and len(built.rows) == 2
    for row, (fid, name, color) in zip(built.rows, CHECKED):
        fd = files[fid]
        selected = (fd.time_array >= 1) & (fd.time_array <= 1.2)
        assert row[4:7] == (color, "rpm", fid)
        np.testing.assert_array_equal(row[2], fd.data.Angle[selected])
        np.testing.assert_array_equal(row[3], fd.data[name][selected])
    assert len(built.rows[0][2]) != len(built.rows[1][2])


def test_missing_source_keeps_subplot_position_and_overlay_omits_failure():
    fd = _source("a.csv")
    result = build_time_plot_data(CHECKED, {"a": fd})
    assert [issue.code for issue in result.issues] == ["missing_target_channel"]
    assert result.successful_channel_keys == {("a", "Speed")}
    assert [row[6] for row in result.render_rows("overlay")] == ["a"]
    placeholder, row = result.render_rows("subplot")
    assert placeholder[6] == "b" and placeholder[7]["placeholder"]
    assert np.shares_memory(row[2], fd.time_array)
    assert np.shares_memory(row[3], fd.data.Speed.to_numpy(copy=False))
    assert result.x_unit is None


def test_invalid_signal_cannot_hide_filter_rejection():
    fd = _source("a.csv")
    fd.data.loc[20, "Speed"] = np.nan
    source = fd.data.Speed.to_numpy(copy=True)
    result = build_time_plot_data(CHECKED[1:], {"a": fd},
                                  filter_spec=FilterSpec("low", cutoff=10))
    assert len(result.rows) == 1
    assert [issue.code for issue in result.issues] == ["filter_quality"]
    np.testing.assert_array_equal(source, fd.data.Speed)


def test_filtered_companion_identity_and_progress():
    fd = _source("a.csv")
    events = []
    result = build_time_plot_data(
        CHECKED[1:], {"a": fd}, axis_groups={("a", "Speed"): "left"},
        filter_spec=FilterSpec("low", cutoff=10), show_original=False,
        companion_colors={("a", "Speed"): "#00cc44"},
        progress_callback=lambda done, total: events.append((done, total)),
    )
    row, companion = result.rows
    assert not row[1] and row[7]["axis_group"] == "left"
    assert companion[7]["sample_kind"] == "computed"
    assert companion[4] == "#00cc44" and companion[2] is row[2]
    assert result.successful_channel_keys == {("a", "Speed")}
    assert events == [(0, 800), (400, 800), (800, 800), (800, 800)]


def test_wwt_record_visibility_is_independent_of_checked_channels():
    fd = _source("a.csv")
    fd.source_metadata["wwt_record_store"] = {1: np.arange(4.), 2: np.arange(4.) * 2}
    binding = TimeCurveBinding(
        "curve", TimeDataRef("wwt_record", "a", record_index=2),
        TimeDataRef("wwt_record", "a", record_index=1),
        "limit", "rpm", "#0055cc", "left", (0., 10.),
    )
    visible = build_time_plot_data([], {"a": fd}, bindings=[binding])
    assert len(visible.rows) == 1 and not visible.issues
    assert not build_time_plot_data([], {"a": fd}, bindings=[binding],
                                    hidden_binding_ids={"curve"})


def test_missing_x_does_not_borrow_other_sources_axis():
    a, b = _source("a.csv"), _source("b.csv", 1., .02)
    del b.data["Angle"]
    result = build_time_plot_data(CHECKED, {"a": a, "b": b}, applied_x=ANGLE)
    assert [(i.source_fid, i.code) for i in result.issues] == [("b", "missing_x_channel")]
    assert result.successful_channel_keys == {("a", "Speed")}
    np.testing.assert_array_equal(result.rows[0][2], a.data.Angle)


def test_shifted_computed_channel_preserves_provenance_without_canvas():
    from mf4_analyzer.io.channel_edit_log import ChannelEditLog, replay
    from mf4_analyzer.signal.channel_recipe import make_single

    fd = _source("a.csv")
    entries = [
        make_single("double", "", "scale", "Speed", 2.),
        make_single("late", "", "time_shift", "double", .125),
    ]
    assert all(entry.applied for entry in replay(fd, entries))
    fd.channel_edits = ChannelEditLog(entries)
    result = build_time_plot_data([("a", "late", "#112233")], {"a": fd},
                                  time_range=(.125, .15))
    row, = result.rows
    np.testing.assert_allclose(row[2], [.125, .135, .145])
    np.testing.assert_array_equal(row[3], [0., 2., 4.])
    assert row[7]["sample_kind"] == "computed"
    assert not row[7]["sample_points"]


def _wwt_source_and_bindings(*units):
    fd = _source("a.wwt")
    store = fd.source_metadata["wwt_record_store"] = {0: np.arange(4.)}
    bindings = []
    for i, unit in enumerate(units, 1):
        store[i] = SimpleNamespace(unit=unit, values=np.linspace(0., 1., 4))
        bindings.append(TimeCurveBinding(
            f"curve{i}", TimeDataRef("wwt_record", "a", record_index=0),
            TimeDataRef("wwt_record", "a", record_index=i),
            f"limit{i}", "rpm", "#0055cc", "left", (0., 10.),
        ))
    return fd, bindings


@pytest.mark.parametrize("units, label, expected", [
    (("kN",), "Wheel input torque Symmetrie [Nm]", ""),
    (("Nm", "Nm"), "(x) Hysterese Md-Lenkr. [Nm]", "Nm"),
    (("Nm", "kN"), "Hysterese", ""),
    (("Nm",), "Wheel input torque [Nm]", "Nm"),
    (("Nm", "KN"), "Wheel input torque Symmetry [Nm]", ""),
    (("KN",), "Wheel input torque Hysteresis [KN]", "KN"),
    (("kN", "KN"), "Hysterese", "kN"),
    (("°/s", "deg/s"), "Velocity [DEG/S]", "°/s"),
    (("", "Nm"), "Torque [Nm]", ""),
    (("s",), "Zeit [s]", "s"),
])
def test_record_unit_requires_agreement_without_inferring_time(units, label, expected):
    fd, bindings = _wwt_source_and_bindings(*units)
    result = build_time_plot_data([], {"a": fd}, bindings=bindings)
    context = result.binding_x_context(label)
    assert context.mode == "physical"
    assert context.unit == expected and context.label == label
    assert set(context.physical_rows) == {("a", binding.display_name) for binding in bindings}


def test_zeit_and_physical_records_reclassify_after_hide_or_failure():
    fd, bindings = _wwt_source_and_bindings("Nm", "ms")
    fd.source_metadata["zeit_record_indices"] = (2,)

    def build(hidden=()):
        result = build_time_plot_data([], {"a": fd}, bindings=bindings,
                                      hidden_binding_ids=hidden)
        return result.binding_x_context("Torque [Nm]")

    mixed = build()
    assert mixed.mode == "mixed" and mixed.unit == ""
    assert set(mixed.physical_rows) == {("a", "limit1")}
    time = build({"curve1"})
    assert time.mode == "time" and time.unit == "s"
    physical = build({"curve2"})
    assert physical.mode == "physical" and physical.unit == "Nm"
    assert mixed.identity != physical.identity != time.identity
    assert build({"curve1", "curve2"}) is None
    del fd.source_metadata["wwt_record_store"][2]
    assert build() == physical


@pytest.mark.parametrize("mode", ["overlay", "subplot"])
def test_record_and_visible_ordinary_time_rows_share_the_same_render_order(mode):
    fd, bindings = _wwt_source_and_bindings("Nm")
    result = build_time_plot_data(CHECKED[1:], {"a": fd}, bindings=bindings)
    assert [row[0] for row in result.render_rows(mode)] == ["limit1", fd.get_prefixed_channel("Speed")]
    assert result.binding_x_context("").mode == "mixed"
    for kwargs in (dict(show_original=False), dict(time_range=(100., 101.))):
        result = build_time_plot_data(CHECKED[1:], {"a": fd}, bindings=bindings, **kwargs)
        assert result.render_rows(mode)[0][0] == "limit1"
        assert result.binding_x_context("").mode == "physical"


def test_applied_channel_x_retains_its_own_unit_with_record_bindings():
    fd, bindings = _wwt_source_and_bindings("°/s", "grad")
    result = build_time_plot_data(CHECKED[1:], {"a": fd}, bindings=bindings, applied_x=ANGLE)
    assert result.x_unit == "deg"
    assert result.binding_x_context("Angle [deg]") is None


@pytest.mark.parametrize("x, y", [
    ([], []),
    ([np.nan, .1], [10., np.inf]),
])
def test_binding_without_a_finite_xy_pair_cannot_vote_for_a_time_axis(x, y):
    fd, bindings = _wwt_source_and_bindings("Nm", "s")
    fd.source_metadata["zeit_record_indices"] = (2,)
    store = fd.source_metadata["wwt_record_store"]
    store[1].values[0] = np.nan  # A gap must not hide later valid pairs.
    store[2].values = np.asarray(x)
    store[3] = np.asarray(y)
    bindings[1] = replace(bindings[1], y_ref=TimeDataRef("wwt_record", "a", record_index=3))
    result = build_time_plot_data([], {"a": fd}, bindings=bindings)
    assert result.binding_x_context("").mode == "physical"
    assert result.binding_x_context("").unit == "Nm"
