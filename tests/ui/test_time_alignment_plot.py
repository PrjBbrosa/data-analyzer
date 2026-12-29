"""Plot-level alignment checks with live Qt cursor evaluators."""
import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.signal_access import read_signal
from mf4_analyzer.ui.time_plot_data import build_time_plot_data
from tests.ui.test_native_signal_consumers import native_file


@pytest.mark.parametrize("kind", ["native", "table"])
def test_fixed_cursor_coordinates_follow_two_successive_shifts(qtbot, native_file, kind):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    fd = native_file
    if kind == "table":
        df = pd.DataFrame(dict(time=np.arange(5) / 4., fast=np.arange(5, dtype=float)))
        fd = FileData("table.csv", df, list(df), {})
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(640, 360)
    canvas.show()
    revisions = set()
    for delta, expected in ((0., 2.), (.25, 1.), (-.25, 3.)):
        result = build_time_plot_data([("f", "fast", "#1769e0")], {"f": fd},
                                      time_shifts={"f": delta})
        canvas.plot_channels(result.rows, mode="overlay")
        cursor = canvas._cursor
        row, = cursor.evaluate_single_cursor(.5)
        assert row.current_value == expected
        assert row.sample_time == .5 - delta
        pinned = cursor.evaluate_single_cursor_sample(.5)
        assert pinned.channels[0].current_value == expected
        dual, = cursor.evaluate_dual_cursor(.5, .75)
        assert dual.min_value == expected and dual.max_value == expected + 1
        assert cursor.evaluate_dual_cursor_sample(.5, .75).channels[0].avg_value == expected + .5
        revisions.add(row.content_revision)
    if kind == "native":
        assert len(revisions) == 3


@pytest.mark.parametrize("channel", ["flagged", "reset", "other"])
def test_native_irregular_and_invalid_clocks_keep_sample_truth(native_file, channel):
    delta = -1.16
    checked = [("f", channel, "#1769e0")]
    original = read_signal(native_file, channel)
    raw, = build_time_plot_data(checked, {"f": native_file}).rows
    moved, = build_time_plot_data(checked, {"f": native_file}, time_shifts={"f": delta}).rows
    query = moved[7]["native_query"]
    assert query.revision != original.revision
    np.testing.assert_array_equal(query.series.time, original.time + delta)
    np.testing.assert_array_equal(query.series.validity, original.validity)
    np.testing.assert_array_equal(moved[2], raw[2] + delta)
    np.testing.assert_array_equal(moved[3], raw[3])
    np.testing.assert_array_equal(query.record_indices, raw[7]["native_query"].record_indices)


def test_shifted_curve_hide_and_reshow_use_selection_delta(qtbot):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG
    from mf4_analyzer.ui.time_plot_data import ShiftedClockCache

    df = pd.DataFrame(dict(time=np.arange(10) / 4., fast=np.arange(10, dtype=float)))
    fd = FileData("table.csv", df, list(df), {})
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    cache = ShiftedClockCache()

    def rows(visible):
        return build_time_plot_data(
            [("f", "fast", "#1769e0")], {"f": fd}, time_shifts={"f": -.51},
            clock_cache=cache, show_original=visible,
        ).rows

    canvas.plot_channels(rows(True), mode="overlay")
    for visible in (False, True):
        outcome = canvas.try_apply_selection_delta(rows(visible), mode="overlay")
        assert outcome["applied"], outcome


def test_native_jittered_filter_uses_unshifted_clock_and_selected_records(tmp_path):
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.signal.filters import FilterSpec
    from tests.ui.test_time_filter_overlay import _burst_stamped_time, _two_tone_on_records, _write_mf4

    t = _burst_stamped_time()
    path = _write_mf4(tmp_path / "jitter.mf4", t, _two_tone_on_records(t.size))
    fd = DataLoader.load_mf4_native(str(path))
    try:
        def build(delta, window):
            return build_time_plot_data(
                [("f", "torque", "#1769e0")], {"f": fd}, filter_spec=FilterSpec("low", cutoff=50),
                time_shifts={"f": delta}, time_range=window,
            )

        raw = build(0., (.2 - .1, 5.9 - .1))
        moved = build(.1, (.2, 5.9))
        assert not moved.issues and len(moved.rows) == len(raw.rows) == 2
        assert moved.filter_notes == raw.filter_notes
        for a, b in zip(raw.rows, moved.rows):
            assert a[3].tobytes() == b[3].tobytes()
            np.testing.assert_array_equal(b[2], a[2] + .1)
    finally:
        fd.close_source()
