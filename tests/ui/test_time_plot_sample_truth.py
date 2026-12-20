"""T10: track provenance from assembled rows to a reused time-domain canvas."""
import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.channel_edit_log import ChannelEditLog, replay
from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
from mf4_analyzer.signal.channel_recipe import make_single
from mf4_analyzer.ui.main_window.window import MainWindow
from mf4_analyzer.ui.time_xaxis import CursorXAxisContext
from tests._helpers.mf4_factory import write_signal_groups_mf4
from tests.ui.test_native_signal_consumers import _plot_host
from tests.ui.test_pg_timedomain_canvas import _sp_canvas, _sp_native_fd, _sp_zoom


@pytest.fixture
def canvas(qapp, qtbot):
    widget = _sp_canvas(qapp)
    qtbot.addWidget(widget)
    return widget


def _draw(canvas, fd, channel, lo, hi, *, x=None):
    built = MainWindow._build_time_plot_data(
        _plot_host(fd, x_channel=x),
        checked=[("f0", channel, "#1769e0")],
        range_enabled=True, range_lo=lo, range_hi=hi,
    )
    assert not built.issues
    row, = built.rows
    context = (
        CursorXAxisContext(mode="channel", identity=(None, x), label=x, unit=built.x_unit)
        if x else CursorXAxisContext(unit="s")
    )
    canvas.plot_channels(built.rows, mode="subplot", x_axis_context=context)
    _sp_zoom(canvas, row[2][0], row[2][-1])
    meta = row[7]
    binding = meta["display_binding"]
    assert (binding.source_fid, binding.channel) == ("f0", channel)
    np.testing.assert_array_equal(row[2], binding.display_x)
    np.testing.assert_array_equal(row[3], binding.display_y)
    return meta


@pytest.fixture
def shared_mf4(tmp_path):
    # Slow samples land on shared slots 0, 4 and 8, each retaining a 5 ms offset.
    time = np.arange(12.) / 10
    path = write_signal_groups_mf4(tmp_path / "shared.mf4", [
        [("angle", np.arange(12.) + 100, time)],
        [("slow", np.array([3., 7., 15.]), np.array([0.005, 0.405, 0.805]))],
    ])
    adapter = SourceAdapterRegistry.default().adapter_for(str(path))
    fd = adapter.load_sources(str(path))[0].file_data
    try:
        yield fd, time
    finally:
        fd.close_source()


def _restore(fd, entries):
    # Like project restore, install the accepted recipes after evaluating them.
    results = replay(fd, entries)
    assert all(result.applied for result in results)
    fd.channel_edits = ChannelEditLog(entries)


def test_shifted_shared_mf4_preserves_measured_slots_after_range_and_custom_x(
    canvas, shared_mf4, request,
):
    fd, time = shared_mf4
    shift = 0.0125
    _restore(fd, [
        make_single("late", "", "time_shift", "slow", shift),
        make_single("late_x", "", "time_shift", "angle", shift),
    ])
    for x in (None, "late_x", None):
        meta = _draw(canvas, fd, "late", 0.2, 1.0, x=x)
        binding = meta["display_binding"]
        np.testing.assert_array_equal(binding.acquisition_time, time + shift)
        np.testing.assert_array_equal(binding.record_indices, np.arange(2, 10))
        assert not meta["sample_points"] and not canvas._sample_points.active_keys()
        assert "native_query" not in meta
        assert meta.get("sample_kind") != "computed"
        if x:
            np.testing.assert_array_equal(binding.display_x, np.arange(102., 110.))
            np.testing.assert_array_equal(
                meta["measured_rows"], [False, False, True, False, False, False, True, False],
            )
            assert "sample_origin" not in meta
            _, (reading,), rings = canvas._cursor._collect_single_cursor(104.)
            assert not rings and reading.sample_time is None
            assert reading.branches[0].current_value == 7.
            interval, = canvas.evaluate_dual_cursor(102., 109.)
            stats = (interval.min_value, interval.max_value, interval.avg_value)
            request.node.user_properties.append(("T10", {
                "case": "custom_statistics", "min_max_avg": stats,
                "measured_min_max_avg": (7., 15., 11.), "consistent": stats == (7., 15., 11.),
            }))
            assert stats == (7., 15., 11.)
            pin = canvas._cursor.evaluate_dual_cursor_sample(102., 109.)
            point, = pin.extrema
            assert (point.min_x, point.min_y, point.max_x, point.max_y) == (104., 7., 108., 15.)
            empty = canvas._cursor.evaluate_dual_cursor_sample(105., 107.)
            assert empty.diagnostic == "无测量点" and not empty.extrema
            row, = empty.channels
            assert (row.min_value, row.max_value, row.avg_value) == (None, None, None)
            continue

        np.testing.assert_array_equal(binding.display_x, time[2:10] + shift)
        origin = meta["sample_origin"]
        assert origin.axis_length == 8
        np.testing.assert_array_equal(origin.slots, [2, 6])
        np.testing.assert_allclose(origin.offset_s, [0.005, 0.005])
        grid_time = time[4] + shift
        _, (reading,), rings = canvas._cursor._collect_single_cursor(grid_time)
        assert reading.read_mode == "shared-sample"
        assert reading.sample_time == pytest.approx(0.405 + shift)
        assert [(r[1], r[2]) for r in rings] == [(grid_time, 7.)]
        pin = canvas._cursor.evaluate_single_cursor_sample(grid_time)
        assert pin.domain == "time" and pin.channels == (reading,)
        _, (between,), rings = canvas._cursor._collect_single_cursor(time[5] + shift)
        assert not rings and between.read_mode == "interpolated"
        assert between.current_value == pytest.approx(9.)
        interval, = canvas.evaluate_dual_cursor(time[2] + shift, time[9] + shift)
        assert (interval.min_value, interval.max_value, interval.avg_value) == (7., 15., 11.)


@pytest.mark.parametrize("shift_again", [False, True])
def test_shifted_computation_keeps_computed_pin_without_measured_ring(
    canvas, shared_mf4, request, shift_again,
):
    fd, time = shared_mf4
    entries = [
        make_single("double", "", "scale", "slow", 2.),
        make_single("late_double", "", "time_shift", "double", 0.0125),
    ]
    shifted = time + 0.0125
    if shift_again:
        entries.append(make_single("twice", "", "time_shift", "late_double", 0.125))
        shifted += 0.125
    _restore(fd, entries)
    meta = _draw(canvas, fd, entries[-1].name, shifted[2], shifted[9])
    binding = meta["display_binding"]
    np.testing.assert_array_equal(binding.display_x, shifted[2:10])
    np.testing.assert_allclose(binding.display_y, [10., 12., 14., 18., 22., 26., 30., 30.])
    x = shifted[5]
    _, (reading,), rings = canvas._cursor._collect_single_cursor(x)
    pinned, = canvas._cursor.evaluate_single_cursor_sample(x).channels
    assert reading.current_value == pinned.current_value == pytest.approx(18.)
    # A shift changes only the clock. Never bless the baseline's measured ring.
    request.node.user_properties.append(("T10", {
        "case": "computed_shift", "shift_again": shift_again, "x": x,
        "sample_kind": meta.get("sample_kind"),
        "value": reading.current_value, "read_mode": reading.read_mode,
        "sample_time": reading.sample_time, "ring_count": len(rings),
        "pin_mode": pinned.read_mode, "pin_value": pinned.current_value,
        "consistent": (
            meta.get("sample_kind") == reading.read_mode == pinned.read_mode == "computed"
            and reading.sample_time is None and not rings
        ),
    }))
    assert meta.get("sample_kind") == "computed"
    assert reading.read_mode == pinned.read_mode == "computed"
    assert reading.sample_time is None and pinned.sample_time is None
    assert not rings and not canvas._cursor._exact_sample_rings([x])


def test_native_shift_without_edit_log_distinguishes_original_and_calculated_values(canvas):
    time = np.arange(9.) / 8
    fd = _sp_native_fd({"input": (time, time * 8, None)})
    try:
        results = replay(fd, [
            make_single("measured", "", "time_shift", "input", 0.125),
            make_single("double", "", "scale", "input", 2.),
            make_single("calculated", "", "time_shift", "double", 0.125),
        ])
        assert all(result.applied for result in results)
        assert not fd.channel_edits.entries
        meta = _draw(canvas, fd, "calculated", 0.25, 1.)
        assert meta["sample_kind"] == "computed" and not meta["sample_points"]
        _, (reading,), rings = canvas._cursor._collect_single_cursor(0.5)
        assert reading.current_value == 6. and reading.read_mode == "computed"
        assert not rings and reading.sample_time is None
        meta = _draw(canvas, fd, "measured", 0.25, 1.)
        assert meta.get("sample_kind") != "computed" and not meta["sample_points"]
        _, (reading,), rings = canvas._cursor._collect_single_cursor(0.5)
        assert reading.sample_time == 0.5 and reading.read_mode == "nearest"
        assert [(r[1], r[2]) for r in rings] == [(0.5, 3.)]
    finally:
        fd.close_source()


@pytest.mark.parametrize("source,channel,offset", [
    ("native", "double", 0.), ("native", "late", 0.125), ("csv", "late", 0.125),
])
def test_computed_cursor_respects_invalid_records_and_selected_range(
    canvas, source, channel, offset,
):
    time = np.arange(9.) / 8
    values = np.array([0., 1., 2., 3., 8., 15., 16., 17., 18.])
    if source == "native":
        fd = _sp_native_fd({"input": (time, values, np.arange(9) == 4)})
    else:
        values[4] = np.nan
        frame = pd.DataFrame({"Time": time, "input": values})
        fd = FileData("gap.csv", frame, list(frame), {})
    try:
        _restore(fd, [
            make_single("double", "", "scale", "input", 2.),
            make_single("late", "", "time_shift", "double", 0.125),
        ])
        meta = _draw(canvas, fd, channel, offset + 0.25, offset + 0.75)
        assert meta["sample_kind"] == "computed"
        np.testing.assert_array_equal(
            meta["display_binding"].display_y, [4., 6., np.nan, 30., 32.],
        )
        gap = offset + 0.5
        _, (missing,), rings = canvas._cursor._collect_single_cursor(gap)
        assert missing.current_value is None and missing.diagnostic == "无数据"
        assert not rings and missing.sample_time is None
        assert canvas._cursor.evaluate_single_cursor_sample(gap).channels == (missing,)
        dual, = canvas.evaluate_dual_cursor(gap, gap + 0.125)
        assert dual.delta is None and dual.avg_value == 30.
        assert canvas._cursor.evaluate_dual_cursor_sample(gap, gap + 0.125).channels == (dual,)

        # Values are from the computed series, including interpolation and
        # endpoint holds at the limits of the selection.
        for t, expected in [(0., 4.), (0.3125, 5.), (0.625, 30.), (1., 32.)]:
            _, (row,), rings = canvas._cursor._collect_single_cursor(offset + t)
            assert row.current_value == expected and row.read_mode == "computed"
            assert row.sample_time is None and not rings
            assert not canvas._cursor._exact_sample_rings([offset + t])
        dual, = canvas.evaluate_dual_cursor(offset + 0.625, offset + 0.75)
        assert dual.delta == 2. and dual.read_mode == "computed"
        _draw(canvas, fd, channel, gap, offset + 0.75)
        assert canvas.evaluate_single_cursor(gap)[0].current_value is None
        assert canvas.evaluate_single_cursor(gap - 0.125)[0].current_value is None
    finally:
        fd.close_source()


@pytest.mark.parametrize("ticks,records", [
    ([0, 1, 2, 3, 0, 1, 2, 3], (1, 5)),
    ([0, 1, 1, 2, 3, 4, 5, 6], (1, 2)),
])
def test_shifted_computation_reports_ambiguous_records(canvas, ticks, records):
    fd = _sp_native_fd({"input": (np.array(ticks) / 8, np.arange(8.), None)})
    try:
        _restore(fd, [
            make_single("double", "", "scale", "input", 2.),
            make_single("late", "", "time_shift", "double", 0.125),
        ])
        # The selection excludes the first row of each run. Diagnostics
        # must still identify the original records, not the plotted rows.
        _draw(canvas, fd, "late", 0.25, 0.5)
        _, (row,), rings = canvas._cursor._collect_single_cursor(0.25)
        assert row.current_value is None and row.record_indices == records
        assert row.diagnostic and row.sample_time is None and not rings
        assert canvas._cursor.evaluate_single_cursor_sample(0.25).channels == (row,)
        dual, = canvas.evaluate_dual_cursor(0.25, 0.375)
        assert dual.delta is None
    finally:
        fd.close_source()


def test_native_invalid_record_and_sample_points_survive_axis_round_trip(canvas):
    time = np.arange(9.) / 8
    invalid = np.arange(9) == 4
    fd = _sp_native_fd({
        "torque": (time, np.array([0., 1., 2., 3., 999., 5., 6., 7., 8.]), invalid),
        "angle": (time, 100 + time * 8, None),
    })
    try:
        for x in (None, "angle", None):
            meta = _draw(canvas, fd, "torque", 0.25, 0.75, x=x)
            binding = meta["display_binding"]
            assert meta["native_query"] is binding
            np.testing.assert_array_equal(binding.series.validity, invalid)
            np.testing.assert_array_equal(binding.record_indices, [2, 3, 4, 5, 6])
            np.testing.assert_array_equal(binding.display_y, [2., 3., np.nan, 5., 6.])
            np.testing.assert_array_equal(binding.acquisition_time, time)
            plotted_x = np.arange(102., 107.) if x else time[2:7]
            np.testing.assert_array_equal(binding.display_x, plotted_x)
            assert meta["sample_points"] is (x is None)
            assert bool(canvas._sample_points.active_keys()) is (x is None)
            _, (missing,), rings = canvas._cursor._collect_single_cursor(plotted_x[2])
            assert missing.current_value is None and not rings
            interval, = canvas.evaluate_dual_cursor(plotted_x[0], plotted_x[-1])
            assert (interval.min_value, interval.max_value, interval.avg_value) == (2., 6., 4.)
            if not x:
                _, (reading,), rings = canvas._cursor._collect_single_cursor(time[3])
                assert reading.record_indices == (3,)
                assert reading.read_mode == "nearest" and reading.sample_time == time[3]
                assert [(r[1], r[2]) for r in rings] == [(time[3], 3.)]
    finally:
        fd.close_source()
