"""T7: the window draws a multi-output pane's applied group as one overlay.

Spec S6.1/S6.5: pairs in selection order (not completion order), colors by
selection index, failed pairs only as status, the user's legend actions are
display preferences that never compute, and the facts card follows the
current output.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QAbstractButton

from mf4_analyzer.ui.frf_overlay_model import frf_pair_color
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")
H_DELAY = ("hammer", "resp_delay")
GROUP = (H_2F, H_HALF, H_DELAY)


@pytest.fixture
def frf_win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.files.clear()
    case = fx.frf_broadband_case()
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values()])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    return window, state


def _select(win, state, outputs):
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources(list(outputs))
    win._apply_frf_sources(state, pane_idx=0)
    return pane


def _compute(win, qtbot, *, submits=True):
    # ``do_frf`` reports whether a worker was submitted (False on all-hit).
    assert win.do_frf() is submits
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("frf"), timeout=10000)
    qtbot.wait(5)


def _open_outputs(canvas, qtbot):
    legend = canvas._legend
    qtbot.waitUntil(legend.btn_all.isVisible)
    assert legend.btn_all.menu() is None
    qtbot.mouseClick(legend.btn_all, Qt.LeftButton)
    qtbot.waitUntil(lambda: legend._popup is not None and legend._popup.isVisible())
    return legend._popup


def _row_button(popup, name, key):
    (button,) = (
        button for button in popup.findChildren(QAbstractButton, name)
        if button.property("outputKey") == key and button.isVisible()
    )
    return button


def test_group_result_is_drawn_as_one_ordered_overlay(frf_win, qtbot):
    win, state = frf_win
    win.show()
    qtbot.waitExposed(win)
    pane = _select(win, state, GROUP)
    _compute(win, qtbot)

    canvas = win.chart_stack.page_frf.pane_canvas(0)
    assert canvas.overlay_mode() is True
    assert canvas.pair_outputs() == GROUP
    assert canvas.drawn_pairs() == tuple((H_IN, output) for output in GROUP)
    keys = win.frf_bound_pair_keys(pane)
    for index, key in enumerate(keys):
        result = win.analysis_caches["frf"].get(key)
        slot = canvas._slots[index]
        positive = result.frequencies[result.frequencies > 0]
        np.testing.assert_array_equal(slot.magnitude.xData, positive)
        assert canvas._pair_draws[index].color == frf_pair_color(index)
    status, _detail = canvas.overlay_status()
    assert status == "已完成 3/3"
    assert not canvas._legend.isHidden()
    assert "Hammer_Force" in canvas._legend.lbl_input.text()


@pytest.mark.parametrize("width", (1100, 1440))
def test_eight_outputs_summary_is_not_clipped_in_the_inspector(frf_win, qtbot, width):
    """The whole selection lives in the tooltip; the row stays readable."""
    win, state = frf_win
    case = fx.frf_broadband_case()
    base = case.outputs["resp_2f"]
    names = [f"Motor_Housing_Acceleration_{i}" for i in range(8)]
    fx.register_series_file(
        win, "eight", [case.input, *(replace(base, name=name) for name in names)],
    )
    state.attached_file_ids = ["eight"]
    win._refresh_analysis_candidates("frf")
    pane = state.panes[0]
    pane.input_source = ("eight", case.input.name)
    pane.set_output_sources([("eight", name) for name in names])
    win._apply_frf_sources(state, pane_idx=0)
    win.resize(width, 820)
    win.show()
    qtbot.waitExposed(win)
    qtbot.wait(50)

    ctx = win.inspector.frf_ctx
    label = ctx.lbl_outputs
    assert "已选 8" in label.text()
    assert all(name in label.toolTip() for name in names)
    assert label.height() >= label.heightForWidth(label.width())
    for button in (ctx.btn_outputs, ctx.btn_swap):
        assert button.height() >= button.sizeHint().height()


def test_cache_hits_merge_into_one_redraw(frf_win, qtbot, monkeypatch):
    win, state = frf_win
    _select(win, state, GROUP)
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    calls = []
    original = canvas.set_results
    monkeypatch.setattr(
        canvas, "set_results",
        lambda *args, **kwargs: (calls.append(1), original(*args, **kwargs))[1],
    )
    _compute(win, qtbot, submits=False)   # all three pairs are cache hits
    assert len(calls) == 1
    assert canvas.pair_outputs() == GROUP


def test_a_failed_pair_is_status_only_and_keeps_the_others_colors(frf_win, qtbot):
    win, state = frf_win
    short = fx.frf_noncompliant_outputs(fx.frf_broadband_case())["one_segment"]
    fx.register_series_file(win, "short", [short])
    state.attached_file_ids = ["hammer", "short"]
    win._refresh_analysis_candidates("frf")
    bad = ("hammer", "missing_channel")
    pane = _select(win, state, (H_2F, bad, H_DELAY))
    # The missing channel has no unit: the user confirms this one
    # submission (T8 enforces the unit gate at the compute entry too).
    win.inspector.frf_ctx.chk_confirm_units.setChecked(True)
    _compute(win, qtbot)

    canvas = win.chart_stack.page_frf.pane_canvas(0)
    assert canvas.pair_outputs() == (H_2F, H_DELAY)
    # Colors are by selection index: the failed second output does not
    # shift the third output's color.
    assert canvas._pair_draws[1].color == frf_pair_color(2)
    status, detail = canvas.overlay_status()
    assert status.startswith("已完成 2/3") and "1 对未完成" in status
    assert "missing_channel" in detail
    assert win.frf_bound_pair_keys(pane)


def test_legend_actions_persist_display_preferences_without_computing(frf_win, qtbot):
    win, state = frf_win
    win.show()
    qtbot.waitExposed(win)
    pane = _select(win, state, GROUP)
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    submitted = []
    win._analysis_jobs.submit_batch = lambda *a, **k: submitted.append(a) or 1
    win._analysis_jobs.submit = lambda *a, **k: submitted.append(a) or 1
    revision = pane.request_revision
    binding = pane.result_binding

    popup = _open_outputs(canvas, qtbot)
    qtbot.mouseClick(_row_button(popup, "frfLegendName", H_HALF), Qt.LeftButton)
    qtbot.mouseClick(_row_button(popup, "frfLegendEye", H_DELAY), Qt.LeftButton)
    assert popup.isVisible()
    old_eye = _row_button(popup, "frfLegendEye", H_2F)

    assert pane.frf_focus_output == H_HALF
    assert pane.frf_hidden_outputs == (H_DELAY,)
    assert submitted == []
    assert pane.request_revision == revision
    assert pane.result_binding is binding and not binding.stale
    # The facts card now describes the current output.
    focus_key = win.frf_bound_pair_keys(pane)[1]
    focus_result = win.analysis_caches["frf"].get(focus_key)
    assert canvas.focus_result() is focus_result
    assert f"{focus_result.effective.segments}" in win.inspector.frf_ctx.effective_facts_text()

    # Restoring the same keys must retire the open controls. Even a click
    # before deferred deletion cannot change the replacement's preferences.
    win._render_frf_view_from_cache(state)
    assert sip.isdeleted(popup) or not popup.isVisible()
    if not sip.isdeleted(old_eye):
        old_eye.click()
    assert canvas.focus_output() == H_HALF
    assert canvas.hidden_outputs() == (H_DELAY,)
    assert pane.frf_hidden_outputs == (H_DELAY,)
    assert submitted == []


def test_split_popup_targets_applied_outputs_with_a_pending_edit(frf_win, qtbot):
    win, state = frf_win
    win.show()
    qtbot.waitExposed(win)
    win._on_analysis_split("frf", True)
    page = win.chart_stack.page_frf
    page.set_focused_index(0)
    left = _select(win, state, GROUP)
    _compute(win, qtbot)
    right = state.panes[1]
    page.set_focused_index(1)
    right.input_source = H_IN
    right.set_output_sources(list(GROUP))
    win._apply_frf_sources(state, pane_idx=1)
    _compute(win, qtbot, submits=False)

    # Editing the Inspector does not replace the result being inspected.
    draft = (H_2F, H_HALF)
    win._on_frf_outputs_changed(draft)
    canvas = page.pane_canvas(1)
    assert right.result_binding.stale
    assert "上次结果" in canvas.overlay_status()[0]
    popup = _open_outputs(canvas, qtbot)
    qtbot.mouseClick(_row_button(popup, "frfLegendName", H_DELAY), Qt.LeftButton)
    qtbot.mouseClick(_row_button(popup, "frfLegendEye", H_HALF), Qt.LeftButton)
    assert canvas.focus_output() == H_DELAY
    assert canvas.hidden_outputs() == (H_HALF,)
    assert tuple(right.output_sources) == draft
    assert right.result_binding.stale
    assert left.frf_hidden_outputs == ()
    assert page.pane_canvas(0).focus_output() == H_2F
    qtbot.keyClick(popup, Qt.Key_Escape)
    assert sip.isdeleted(popup) or not popup.isVisible()


def test_live_cursor_facts_reach_the_stack_with_every_visible_pair(frf_win, qtbot):
    win, state = frf_win
    _select(win, state, GROUP)
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    canvas.set_cursor_mode("single")
    canvas.set_cursor_frequency(50.0)

    cached = win.chart_stack._cursor_rows_by_canvas[canvas]
    facts = cached[2]
    assert [reading.output_key for reading in facts.pairs] == list(GROUP)
    canvas._legend.visibility_toggled.emit(H_DELAY, False)
    facts = win.chart_stack._cursor_rows_by_canvas[canvas][2]
    assert [reading.output_key for reading in facts.pairs] == [H_2F, H_HALF]


def test_view_in_time_domain_uses_the_current_output_and_its_own_range(frf_win, qtbot):
    win, state = frf_win
    pane = _select(win, state, GROUP)
    _compute(win, qtbot)
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    canvas._legend.focus_requested.emit(H_HALF)

    assert win.frf_selected_pair(state, 0) == (H_IN, H_HALF)
    target = win._view_frf_pair_in_time_domain()
    assert target >= 0
    view = win.view_manager.get(target)
    signature = view.axis_opts["frf_source_signature"]
    assert signature["output"] == list(H_HALF) and signature["input"] == list(H_IN)
    key = next(k for k in win.frf_bound_pair_keys(pane) if k.output_channel == H_HALF[1])
    assert tuple(signature["effective_time_range"]) == pytest.approx(key.effective_time_range)
