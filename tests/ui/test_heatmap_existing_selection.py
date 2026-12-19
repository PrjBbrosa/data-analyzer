"""Selecting existing heatmaps must not commit the focused range early."""
from copy import copy

import pytest

from tests.ui.test_heatmap_multichannel_entry import _drive, _view_menu
from tests.ui.test_heatmap_multichannel_views import (  # noqa: F401
    TARGETS, _register_tf_sources, _wait_run, win,
)


def _with_draft(win):
    _, host = _register_tf_sources(win)
    ctx = win.inspector.fft_time_ctx
    ctx.combo_sig.setCurrentIndex(next(i for i in range(ctx.combo_sig.count())
                                       if ctx.combo_sig.itemData(i) == TARGETS[0]))
    win._capture_active_analysis_view("fft_time")
    ctrl = win._analysis_context.time_range
    key = ("fft_time", host.view_id, 0)
    signature = win._analysis_source_signature_for_pane("fft_time", host.panes[0], host)
    ctrl.apply_user_edit(*key, (1.0, 3.0), signature)
    return host, ctrl, key


def test_existing_cancel_does_not_confirm_or_write_draft(win, monkeypatch):
    host, ctrl, key = _with_draft(win)
    asked = []
    monkeypatch.setattr(win, "_ask_use_local_time_range",
                        lambda *args: asked.append(args) or "local")
    monkeypatch.setattr(win._heatmap_multi, "_exec_dialog", lambda dlg: dlg.reject())
    win._heatmap_multi.open_picker("fft_time", "existing")
    assert not asked
    assert host.panes[0].time_range is None
    assert ctrl.draft_for(*key).range == (1.0, 3.0)


def test_existing_submit_rechecks_pane_count(win, monkeypatch):
    host, ctrl, key = _with_draft(win)
    ctrl.clear_draft(*key)
    def act(dlg):
        assert dlg.selected_view_ids() == [host.view_id]
        host.add_pane()
        dlg.btn_ok.click()
        assert not dlg.result_value
        assert dlg.lbl_error.text()
    monkeypatch.setattr(win._heatmap_multi, "_exec_dialog", act)
    win._heatmap_multi.open_picker("fft_time", "existing")
    assert win._heatmap_multi.run("fft_time") is None


def test_existing_confirm_only_selected_draft(win, qtbot, monkeypatch):
    host, ctrl, key = _with_draft(win)
    calls = []
    monkeypatch.setattr(win, "_ask_use_local_time_range",
                        lambda *args: calls.append(args) or "local")
    def act(dlg):
        assert not calls
        assert dlg.selected_view_ids() == [host.view_id]
        dlg.btn_ok.click()
        assert dlg.result_value.accepted
    monkeypatch.setattr(win._heatmap_multi, "_exec_dialog", act)
    win._heatmap_multi.open_picker("fft_time", "existing")
    _wait_run(qtbot, win, "fft_time")
    assert len(calls) == 1
    assert host.panes[0].time_range == (1.0, 3.0)
    assert ctrl.draft_for(*key) is None


def test_recompute_another_view_keeps_pending_tree_and_unselected_range(win, qtbot, monkeypatch):
    from tests.ui.test_heatmap_tree_selection import _tree, _check, _checked

    host, ctrl, key = _with_draft(win)
    _tree(win)
    _check(win, TARGETS[1:])
    mgr = win.analysis_managers["fft_time"]
    other = mgr.get(mgr.new_view(activate=False))
    other.attached_file_ids = ["src_a"]
    other.panes[0].sources = TARGETS[1:2]
    other.params = dict(host.params, signal=TARGETS[1])
    asked = []
    monkeypatch.setattr(win, "_ask_use_local_time_range", lambda *args: asked.append(args))
    def select(dialog):
        dialog.clear_selection()
        dialog._set_checked([other.view_id], True)
        dialog.btn_ok.click()
        assert dialog.result_value.accepted
    monkeypatch.setattr(win._heatmap_multi, "_exec_dialog", select)
    win._heatmap_multi.open_picker("fft_time", "existing")
    run = _wait_run(qtbot, win, "fft_time")
    assert run.targets == (other.view_id,)
    assert _checked(win) == TARGETS[1:]
    assert ctrl.draft_for(*key).range == (1., 3.)
    assert host.panes[0].time_range is None and not asked


@pytest.mark.parametrize("change", ["mode", "session", "focus"])
def test_existing_view_menu_rechecks_origin_even_when_target_is_unchanged(
    win, qtbot, monkeypatch, change,
):
    target, ranges, key = _with_draft(win)
    manager = win.analysis_managers["fft_time"]
    origin = manager.get(manager.new_view(activate=False))
    origin.add_pane()
    win._on_analysis_switch("fft_time", 1)
    controller = win._heatmap_multi
    asked = []

    def confirm(*args):
        asked.append(args)
        if change == "mode":
            win.toolbar._set_mode("time")
        return "local"

    def submit(dialog):
        assert dialog.selected_view_ids() == [target.view_id]
        if change == "session":
            controller.end_session()
        if change == "focus":
            win._analysis_page("fft_time").set_focused_index(1)
        dialog.btn_ok.click()

    monkeypatch.setattr(win, "_ask_use_local_time_range", confirm)
    dialogs = _drive(win, monkeypatch, submit)
    _view_menu(win, "fft_time", monkeypatch)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    dialog, = dialogs
    assert dialog.result_value is None and dialog.lbl_error.text()
    assert bool(asked) == (change == "mode")
    assert target.panes[0].time_range is None
    assert ranges.draft_for(*key).range == (1., 3.)
    assert controller.run("fft_time") is None


def test_stale_existing_range_draft_never_silently_computes_full_span(win, qtbot, monkeypatch):
    host, ranges, key = _with_draft(win)
    win.files["src_a"] = copy(win.files["src_a"])
    controller = win._heatmap_multi
    dialogs = _drive(win, monkeypatch, lambda dialog: dialog.btn_ok.click())
    _view_menu(win, "fft_time", monkeypatch)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("fft_time"))
    dialog, = dialogs
    assert dialog.result_value is None and "区间" in dialog.lbl_error.text()
    assert controller.run("fft_time") is None
    assert ranges.draft_for(*key).range == (1., 3.)
    assert host.panes[0].time_range is None and not host.panes[0].result_binding


def test_existing_cancel_second_confirmation_keeps_both_drafts(win, monkeypatch):
    host, ranges, key = _with_draft(win)
    manager = win.analysis_managers["fft_time"]
    other = manager.get(manager.new_view(activate=False))
    other.attached_file_ids = ["src_a"]
    other.panes[0].sources = TARGETS[1:2]
    other.params = dict(host.params, signal=TARGETS[1])
    other_key = ("fft_time", other.view_id, 0)
    signature = win._analysis_source_signature_for_pane("fft_time", other.panes[0], other)
    ranges.apply_user_edit(*other_key, (2., 4.), signature)
    choices = ["local", "cancel"]
    monkeypatch.setattr(win, "_ask_use_local_time_range", lambda *args: choices.pop(0))
    dialogs = _drive(win, monkeypatch, lambda dialog: dialog.btn_ok.click())
    _view_menu(win, "fft_time", monkeypatch)
    assert not choices
    assert dialogs[0].result_value is None and "取消" in dialogs[0].lbl_error.text()
    assert ranges.draft_for(*key).range == (1., 3.)
    assert ranges.draft_for(*other_key).range == (2., 4.)
    assert host.panes[0].time_range is None and other.panes[0].time_range is None
    assert win._heatmap_multi.run("fft_time") is None


def test_order_existing_recompute_confirms_only_selected_rpm_revision(win, qtbot, monkeypatch):
    from tests._helpers import multichannel_fixtures as fx
    from tests.ui.test_heatmap_multichannel_views import _register_order
    from tests.ui.test_heatmap_tree_selection import _tree

    case = fx.variable_speed_order_case()
    manager, host, owner = _register_order(win, case)
    other = manager.get(manager.new_view(activate=False))
    other.attached_file_ids = list(host.attached_file_ids)
    selection = win._heatmap_multi.selection
    for state, name in zip((host, other), case.signals):
        state.panes[0].sources = [(owner[name], name)]
        state.panes[0].rpm_source = ("speed", "n_motor")
        state.params = dict(host.params, signal=(owner[name], name))
        selection.confirm_order_rpm(state.panes[0])
    _tree(win, "order")
    win.files["speed"] = copy(win.files["speed"])
    win._refresh_analysis_candidates("order")
    assert all(selection.order_rpm_changed(v.panes[0]) for v in (host, other))

    def select(dialog):
        dialog.clear_selection()
        dialog._set_checked([other.view_id], True)
        dialog.btn_ok.click()

    dialogs = _drive(win, monkeypatch, select)
    _view_menu(win, "order", monkeypatch)
    assert dialogs[0].result_value.accepted
    run = _wait_run(qtbot, win, "order")
    assert run.targets == (other.view_id,) and other.panes[0].result_binding
    assert selection.order_rpm_changed(host.panes[0])
    assert not selection.order_rpm_changed(other.panes[0])
