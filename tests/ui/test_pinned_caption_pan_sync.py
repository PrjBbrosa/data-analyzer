"""Pinned captions must move in the frame that moves their line.

Resizing and panning the bottom row live in ``test_pinned_cursor_geometry``.
Here the bottom row's X range, or the plot area below the captions, is changed
by something other than a signal from the bottom row.
"""
from __future__ import annotations

import numpy as np
import pytest

from tests.ui.test_pinned_cursor_geometry import (  # noqa: F401 - fixture
    _assert_captions_follow,
    _CaptionSyncTrace,
    _count_placements,
    _make_stack,
    _pin,
    _plot_time,
    _sync_chart,
    _wait_host,
    production_style,
)

STEPS = 8


def _drain(qapp):
    for _ in range(3):
        qapp.processEvents()


def _shift(limits, pixels, width, index):
    low, high = limits
    step = pixels * (high - low) / width * (1 if index % 2 else -1)
    return low + step, high + step


def _run(qapp, trace, calls, act):
    per_step = []
    for index in range(STEPS):
        calls.clear()
        trace.begin_step()
        act(index)
        _drain(qapp)
        per_step.append(len(calls))
    return per_step


@pytest.mark.parametrize("how", ("pan", "zoom", "set_xlim"))
@pytest.mark.parametrize("row", (0, 1, 2))
def test_captions_follow_whichever_row_moves(
    row, how, qapp, qtbot, production_style, monkeypatch,  # noqa: F811
):
    cs = _make_stack(qtbot, qapp, height=820)
    canvas = _sync_chart(cs, qtbot, qapp, "time-rows")
    assert len(canvas.axes_list) == 3
    handle = canvas.axes_list[row]
    vb = handle.view_box
    trace = _CaptionSyncTrace(cs, canvas)
    calls = _count_placements(monkeypatch, canvas)

    def act(index):
        low, high = vb.viewRange()[0]
        if how == "zoom":
            grow = 0.02 * (high - low) * (1 if index % 2 else -1)
            vb.setXRange(low - grow, high + grow, padding=0)
        elif how == "set_xlim":
            handle.set_xlim(*_shift((low, high), 13, vb.width(), index))
        else:
            vb.setXRange(*_shift((low, high), 13, vb.width(), index), padding=0)

    per_step = _run(qapp, trace, calls, act)
    _assert_captions_follow(trace)
    assert per_step == [1] * STEPS
    ranges = {tuple(h.view_box.viewRange()[0]) for h in canvas.axes_list}
    assert len(ranges) == 1


@pytest.mark.parametrize("source", ("master", "channel", "restore"))
def test_overlay_captions_follow_every_x_writer(
    source, qapp, qtbot, production_style, monkeypatch,  # noqa: F811
):
    cs = _make_stack(qtbot, qapp)
    canvas = cs.canvas_time
    t = np.linspace(0.0, 1.0, 200)
    _plot_time(canvas, mode="overlay", extra=[
        ("torque", True, t, np.cos(9 * t), "#d9480f", "Nm", "fid-a"),
    ])
    qapp.processEvents()
    _wait_host(qtbot, canvas)
    _pin(cs, canvas, [0.3, 0.7])
    qtbot.wait(250)
    assert canvas._x_master_handle is not None
    trace = _CaptionSyncTrace(cs, canvas)
    calls = _count_placements(monkeypatch, canvas)
    master = canvas._x_master_handle

    def act(index):
        limits = _shift(master.get_xlim(), 13, master.view_box.width(), index)
        if source == "restore":
            canvas.restore_visible_xlim(limits)
        elif source == "channel":
            canvas.axes_list[-1].set_xlim(*limits)
        else:
            master.set_xlim(*limits)

    before = master.get_xlim()
    act(1)
    assert master.get_xlim() != before
    act(0)
    _drain(qapp)
    trace.painted.clear()
    trace.moves_after_paint = 0
    per_step = _run(qapp, trace, calls, act)
    _assert_captions_follow(trace)
    assert per_step == [1] * STEPS


def test_home_moves_captions_with_their_lines(
    qapp, qtbot, production_style, monkeypatch,  # noqa: F811
):
    cs = _make_stack(qtbot, qapp, height=820)
    canvas = _sync_chart(cs, qtbot, qapp, "time-rows")
    canvas.restore_visible_xlim((0.2, 0.8))
    qtbot.wait(250)
    trace = _CaptionSyncTrace(cs, canvas)
    canvas.reset_view_to_data_extents()
    _drain(qapp)
    _assert_captions_follow(trace)


def test_view_restore_places_once_without_another_refresh(
    qapp, qtbot, production_style, monkeypatch,  # noqa: F811
):
    cs = _make_stack(qtbot, qapp, height=820)
    canvas = _sync_chart(cs, qtbot, qapp, "time-rows")
    trace = _CaptionSyncTrace(cs, canvas)
    calls = _count_placements(monkeypatch, canvas)
    renderer = type(canvas._renderer)
    refreshes = []
    real = renderer._refresh_visible_data

    def counted(self, *args, **kwargs):
        refreshes.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(renderer, "_refresh_visible_data", counted)
    canvas.restore_visible_xlim((0.1, 0.9), flush=False)
    for handle in canvas.axes_list:
        handle.set_ylim(-1.5, 1.5)
    canvas.settle_view_restore()
    assert len(refreshes) == 1
    _drain(qapp)
    assert len(refreshes) == 1
    assert len(calls) == 1
    for dx, dy in trace.painted:
        assert abs(dx) <= 1.0 and abs(dy) < 1e-6
    assert trace.painted and trace.moves_after_paint == 0


def _tall_right_half():
    """Panning right past 100 Hz needs much wider amplitude numbers."""
    freq = np.linspace(0.0, 200.0, 401)
    return [{
        "freq": freq, "amp": np.where(freq > 101.0, 123456.0, 1.0),
        "label": "force", "channel": "force", "fid": "fid-a", "color": "#2563eb",
        "time": np.linspace(0.0, 1.0, 8), "signal": np.zeros(8),
    }]


def test_split_fft_captions_follow_a_widening_axis(
    qapp, qtbot, production_style, monkeypatch,  # noqa: F811
):
    cs = _make_stack(qtbot, qapp, width=1300)
    cs.set_mode("fft")
    cs.page_fft.enter_split()
    canvases = [cs.page_fft.pane_canvas(index) for index in (0, 1)]
    for canvas in canvases:
        canvas.plot_spectra(
            _tall_right_half(), xlim=(0.0, 100.0), amp_label="Amplitude", title="FFT",
        )
    qapp.processEvents()
    for canvas in canvases:
        _wait_host(qtbot, canvas)
        _pin(cs, canvas, [40.0, 60.0], domain="frequency")
    qtbot.wait(250)
    axes = [canvas._plot_amp.getAxis("left") for canvas in canvases]
    before = [axis.width() for axis in axes]
    traces = [_CaptionSyncTrace(cs, canvas) for canvas in canvases]
    calls = _count_placements(monkeypatch, *canvases)
    source = canvases[0]._plot_amp.vb
    per_step = []
    for _ in range(4):
        calls.clear()
        for trace in traces:
            trace.begin_step()
        low, high = source.viewRange()[0]
        step = 13 * (high - low) / source.width()
        source.setXRange(low + step, high + step, padding=0)
        qtbot.wait(40)
        per_step.append(max(calls.count(c._pinned_overlay) for c in canvases))
    # The widening step also places after the axis and after the page aligned
    # both panes. It must not leave extra work to the steps after it.
    assert per_step[0] <= 3 and per_step[1:] == [1, 1, 1]
    assert all(axis.width() > old + 5 for axis, old in zip(axes, before))
    for trace in traces:
        _assert_captions_follow(trace)
