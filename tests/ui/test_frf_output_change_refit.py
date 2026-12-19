"""Changing a pane's outputs refits Y; recomputing the same outputs keeps zoom."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx

IN = ("hammer", "Hammer_Force")
LOW = ("hammer", "resp_half")     # -6 dB
MID = ("hammer", "resp_2f")       # +6 dB
HIGH = ("hammer", "resp_high")    # +26 dB
ZOOM = (-8.0, -4.0)               # shows LOW only
X_ZOOM = (20.0, 60.0)


@pytest.fixture
def frf_win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.files.clear()
    case = fx.frf_broadband_case()
    high = replace(case.outputs["resp_2f"], name=HIGH[1], values=20.0 * case.input.values)
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values(), high])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    window.show()
    qtbot.waitExposed(window)
    state.panes[0].input_source = IN
    return window, state


def _canvas(win):
    return win.chart_stack.page_frf.pane_canvas(0)


def _choose(win, state, outputs):
    """The user's Inspector edit of the output set."""
    win._on_frf_outputs_changed(tuple(outputs))
    win._apply_frf_sources(state, pane_idx=0)


def _compute(win, qtbot, **kwargs):
    win.do_frf(**kwargs)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("frf"), timeout=10000)
    qtbot.wait(20)
    _canvas(win).grab()           # a painted frame settles delayed autorange


def _zoom(win):
    canvas = _canvas(win)
    canvas.set_xlim(*X_ZOOM)
    canvas.set_ylim("magnitude", *ZOOM)
    canvas.set_ylim("phase", -5.0, 5.0)


def _assert_every_curve_is_inside(win, count):
    canvas = _canvas(win)
    lo, hi = canvas.get_ylim("magnitude")
    draws = canvas._pair_draws
    assert len(draws) == count
    for draw in draws:
        values = draw.magnitude[np.isfinite(draw.magnitude)]
        assert lo <= values.min() and values.max() <= hi, (draw.output, lo, hi)


def _assert_zoom_kept(win):
    assert _canvas(win).get_ylim("magnitude") == pytest.approx(ZOOM)
    assert _canvas(win).get_ylim("phase") == pytest.approx((-5.0, 5.0))


@pytest.mark.parametrize("before, after", (
    ((LOW,), (LOW, HIGH)),
    ((LOW,), (HIGH,)),
    ((LOW, MID), (LOW, MID, HIGH)),
    ((LOW, MID, HIGH), (MID, HIGH)),
    ((LOW, MID), (HIGH,)),
))
def test_changed_outputs_refit_y_and_keep_the_frequency_window(frf_win, qtbot, before, after):
    win, state = frf_win
    _choose(win, state, before)
    _compute(win, qtbot)
    _zoom(win)

    _choose(win, state, after)
    # Editing alone never moves the picture that is still on screen.
    _assert_zoom_kept(win)
    _compute(win, qtbot)

    _assert_every_curve_is_inside(win, len(after))
    assert _canvas(win).get_xlim() == pytest.approx(X_ZOOM)


@pytest.mark.parametrize("outputs", ((LOW,), (LOW, MID, HIGH)))
@pytest.mark.parametrize("reorder", (False, True))
def test_recompute_of_the_same_outputs_keeps_the_zoom(frf_win, qtbot, outputs, reorder):
    win, state = frf_win
    _choose(win, state, outputs)
    _compute(win, qtbot)
    _zoom(win)
    if reorder:
        _choose(win, state, outputs[::-1])
    _compute(win, qtbot, force=True)
    _assert_zoom_kept(win)
    assert _canvas(win).get_xlim() == pytest.approx(X_ZOOM)


def test_an_output_that_failed_before_refits_when_it_succeeds(frf_win, qtbot):
    win, state = frf_win
    units = win.files["hammer"].channel_units
    late = ("hammer", "late_channel")
    units[late[1]] = "g"
    _choose(win, state, (LOW, MID, late))
    _compute(win, qtbot)
    assert _canvas(win).pair_outputs() == (LOW, MID)
    _zoom(win)

    frame = win.files["hammer"].data
    frame[late[1]] = np.asarray(frame[HIGH[1]])
    _compute(win, qtbot)
    _assert_every_curve_is_inside(win, 3)


def test_saving_before_the_new_result_is_drawn_does_not_revive_the_old_zoom(frf_win, qtbot):
    win, state = frf_win
    _choose(win, state, (LOW, MID, HIGH))
    _compute(win, qtbot)          # every pair is cached from here on
    _choose(win, state, (LOW, MID))
    _compute(win, qtbot)
    _zoom(win)

    _choose(win, state, (LOW, MID, HIGH))
    win.do_frf()
    win._capture_frf_canvas_ranges(state)     # bound, redraw still queued
    qtbot.wait(20)
    _canvas(win).grab()
    _assert_every_curve_is_inside(win, 3)


def test_restored_ranges_survive_the_first_compute_unless_outputs_change(frf_win, qtbot):
    win, state = frf_win
    pane = state.panes[0]
    _choose(win, state, (LOW,))
    pane.ylims = {"magnitude": ZOOM, "phase": (-5.0, 5.0)}
    pane.ylim = ZOOM
    _compute(win, qtbot)
    _assert_zoom_kept(win)

    pane.result_binding = None
    _canvas(win).full_reset()
    _choose(win, state, (LOW, HIGH))
    _compute(win, qtbot)
    _assert_every_curve_is_inside(win, 2)
