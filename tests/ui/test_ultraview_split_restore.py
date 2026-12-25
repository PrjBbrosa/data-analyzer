"""UltraView may borrow a Time pane without taking its ranges or its focus."""
from functools import partial

import pytest
from PyQt5.QtCore import QTimer

from mf4_analyzer.ui.ultraview_state import UltraViewRef
from tests.ui.test_view_switch_integration import (
    _checked_pairs, _fid, _make_loaded_window, _narrow_xlim, _set_checked,
    _set_distinct_ylims,
)
from tests.ui.ultraview_fakes import snapshot_source_state


@pytest.fixture
def source_window(qtbot, qapp, loaded_csv):
    win = _make_loaded_window(qtbot, qapp, loaded_csv)
    for idx, channel in enumerate(("speed", "torque", "torque")):
        if idx:
            win._on_view_new()
            qtbot.waitUntil(lambda: win.view_manager.active == idx)
            win._attach_files_to_focused_view([_fid(win)])
        _set_checked(win, channel)
        win.chart_stack.set_plot_mode("overlay")
        win.plot_time()
        _narrow_xlim(win, 0.1 * (idx + 1), 0.9)
        _set_distinct_ylims(win, 0.05 * (idx + 1))
        win._capture_current_view()
    win._switch_view(0)
    win.open_ultraview()
    qtbot.addWidget(win._ultraview_sheet)
    return win


def _hidden_ref(win):
    ref = UltraViewRef("time", win.view_manager.get(2).view_id)
    win._ultraview._capture.invalidate_preview(ref)
    return ref


def _drain(qtbot, uv):
    qtbot.waitUntil(lambda: not (
        uv._sync_nav_busy or uv._sync_work_queue or uv._navigation or uv._pump_waiting
    ))


@pytest.mark.parametrize("split", [False, True])
def test_automatic_capture_keeps_ranges_with_original_pane(source_window, qtbot, split):
    win = source_window
    uv = win._ultraview
    if split:
        win.view_manager.set_split(1)
    ref = _hidden_ref(win)
    before = snapshot_source_state(win)
    uv._on_add_ref(ref.section, ref.view_id)
    _drain(qtbot, uv)
    assert uv._has_current_preview(ref, uv.current_digest_for(ref))
    assert snapshot_source_state(win) == before


def test_manual_capture_restores_secondary_focus_and_projection(source_window, qtbot, qapp):
    win = source_window
    uv = win._ultraview
    stack = win.chart_stack
    win.view_manager.set_split(1)
    stack._time_split.setSizes([600, 350])
    stack.set_focused_card(stack._secondary_card)
    qapp.processEvents()
    assert win._focused_view_idx == 1
    sizes = stack._time_split.sizes()
    ref = _hidden_ref(win)
    before = snapshot_source_state(win)
    uv.sync_preview(ref.section, ref.view_id)
    _drain(qtbot, uv)
    # A late resize must not capture the prior View's axes after restoration.
    qtbot.waitUntil(lambda: all(
        not pane._resize_settle_timer.isActive()
        for pane in (win.canvas_time, stack.secondary_canvas())
    ))
    assert win._focused_view_idx == 1
    assert stack.focused_canvas() is stack.secondary_canvas()
    assert _checked_pairs(win) == [(_fid(win), "torque")]
    assert stack._time_split.sizes() == sizes
    assert snapshot_source_state(win) == before


def test_user_switch_supersedes_pending_split_restore(source_window, qtbot):
    win = source_window
    uv = win._ultraview
    win.view_manager.set_split(1)
    win.chart_stack.set_focused_card(win.chart_stack._secondary_card)
    ref = _hidden_ref(win)

    def choose_other_view(index):
        if index == 2:
            QTimer.singleShot(0, partial(win._switch_view, 1))

    win.view_manager.active_changed.connect(choose_other_view)
    uv._on_add_ref(ref.section, ref.view_id)
    _drain(qtbot, uv)
    assert win.view_manager.active == 1
    assert win._focused_view_idx == 1
    assert not win.chart_stack.split_active()
