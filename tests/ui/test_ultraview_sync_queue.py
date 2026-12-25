"""UltraView preview queue boundaries against the real MainWindow."""
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QToolButton

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.ultraview_state import GridAnchor, STATUS_FRESH, STATUS_MISSING, UltraViewRef
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.ultraview_fakes import ComputeProbe, snapshot_source_state


@pytest.fixture
def hidden_source(qtbot, loaded_csv):
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    win.load_file(loaded_csv)
    wait_for_imports(win)
    win.navigator.set_checked_channels([(next(iter(win.files)), "speed")])
    win.plot_time()
    ref = UltraViewRef("time", win.view_manager.get(0).view_id)
    win._on_view_new()
    qtbot.waitUntil(lambda: win.view_manager.active == 1)
    win.open_ultraview()
    qtbot.addWidget(win._ultraview_sheet)
    win._ultraview._capture.invalidate_preview(ref)
    return win, ref


def _drained(uv):
    return not (uv._sync_nav_busy or uv._sync_work_queue or uv._navigation or uv._pump_waiting)


def test_record_only_wwt_auto_syncs_without_checked_channels(qapp, qtbot, monkeypatch, tmp_path):
    from tests._helpers import wwt_factory as wwt
    from tests.ui.test_wwt_record_only_plot import _load_wwt_and_plot, _window

    win = _window(qapp, qtbot)
    _load_wwt_and_plot(win, monkeypatch, wwt.record_only_gap_curves(tmp_path / "record.wwt"))
    view = win.view_manager.get(win.view_manager.active)
    assert view.curve_bindings and not view.checked
    ref = UltraViewRef("time", view.view_id)
    win._on_view_new()
    qtbot.waitUntil(lambda: win.view_manager.get(win.view_manager.active) is not view)
    win.open_ultraview()
    qtbot.addWidget(win._ultraview_sheet)
    uv = win._ultraview
    uv._capture.invalidate_preview(ref)
    before = snapshot_source_state(win)
    probe = ComputeProbe().install(win)
    try:
        uv._on_add_ref(ref.section, ref.view_id)
        qtbot.waitUntil(lambda: _drained(uv))
        assert uv.page().card_widget(ref.section, ref.view_id).property("status") == STATUS_FRESH
        assert uv._has_current_preview(ref, uv.current_digest_for(ref))
        assert snapshot_source_state(win) == before
        assert probe.compute_total == probe.job_total == 0
    finally:
        probe.restore()


def test_auto_sync_drops_removed_card_before_busy_retry(hidden_source, qtbot, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    navigate = Mock(wraps=win.navigate_to_view)
    monkeypatch.setattr(win, "navigate_to_view", navigate)
    with win._time_render_scope():
        uv._on_add_ref(ref.section, ref.view_id)
        assert uv._pump_waiting
        assert uv.page().card_widget(ref.section, ref.view_id).property("status") == "updating"
        uv._on_remove_ref(ref.section, ref.view_id)
    qtbot.waitUntil(lambda: _drained(uv))
    navigate.assert_not_called()
    assert uv.page().card_widget(ref.section, ref.view_id) is None
    assert win.view_manager.active == 1


def test_explicit_open_preempts_posted_departure_retry(hidden_source, qtbot, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    uv._apply_add_ref(ref)
    other = win.view_manager.get(win.view_manager.new_view(activate=False))
    navigate = Mock(wraps=win.navigate_to_view)
    monkeypatch.setattr(win, "navigate_to_view", navigate)
    uv._retry_departure(ref)
    uv.open_source("time", other.view_id)
    qtbot.waitUntil(lambda: _drained(uv) and win.view_manager.get(win.view_manager.active) is other)
    navigate.assert_called_once_with("time", other.view_id, raise_window=True)
    assert uv.store.get(ref) is None


def test_auto_capture_failure_is_quiet_and_card_retry_recovers(hidden_source, qtbot, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    sheet_toast, window_toast = Mock(), Mock()
    monkeypatch.setattr(win._ultraview_sheet, "toast", sheet_toast)
    monkeypatch.setattr(win, "toast", window_toast)
    with monkeypatch.context() as patch:
        grab = Mock(return_value=None)
        patch.setattr(uv._capture, "_grab_image", grab)
        uv._on_add_ref(ref.section, ref.view_id)
        qtbot.waitUntil(lambda: _drained(uv))
        assert grab.called
    sheet_toast.assert_not_called()
    window_toast.assert_not_called()
    card = uv.page().card_widget(ref.section, ref.view_id)
    assert card.property("status") == "capture_failed"
    retry = card.findChild(QToolButton, "ultraViewCardSyncButton")
    assert "同步到最新" in [a.text() for a in card.make_context_menu().actions()]
    assert retry.isVisible() and retry.isEnabled()
    qtbot.mouseClick(retry, Qt.LeftButton)
    qtbot.waitUntil(lambda: _drained(uv) and uv.store.get(ref) is not None)
    assert uv.page().card_widget(ref.section, ref.view_id).property("status") == STATUS_FRESH
    assert win.view_manager.active == 1


def test_uncomputed_analysis_sync_never_enters_section(qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    win.open_ultraview()
    qtbot.addWidget(win._ultraview_sheet)
    uv = win._ultraview
    view = win.analysis_managers["fft"].get(0)
    navigate = Mock(wraps=win.navigate_to_view)
    monkeypatch.setattr(win, "navigate_to_view", navigate)
    toast = Mock()
    monkeypatch.setattr(win._ultraview_sheet, "toast", toast)
    probe = ComputeProbe().install(win)
    try:
        uv._on_add_ref("fft", view.view_id)
        assert uv.page().card_widget("fft", view.view_id).property("status") == STATUS_MISSING
        toast.assert_not_called()
        uv.sync_preview("fft", view.view_id)
        qtbot.waitUntil(lambda: _drained(uv))
        toast.assert_called_once()
        navigate.assert_not_called()
        assert win.chart_stack.current_mode() == "time"
        assert probe.compute_total == probe.job_total == 0
    finally:
        probe.restore()


@pytest.mark.parametrize("entry", [
    "add_ref", "free_grid_insert", "free_grid_replace", "rebind_ref", "replace_slot",
    "place_from_unplaced", "place_free_grid_from_unplaced", "layout",
])
def test_placement_fills_unvisited_view_then_restores_source(hidden_source, qtbot, entry):
    win, old = hidden_source
    uv, manager = win._ultraview, win.view_manager
    origin = manager.get(manager.active)
    view = manager.get(manager.new_view(activate=False))
    view.attached_file_ids = list(win.files)
    view.checked = [(next(iter(win.files)), "speed")]
    ref = UltraViewRef("time", view.view_id)
    assert uv.store.get(ref) is None
    page = uv.page()
    if entry in ("replace_slot", "place_from_unplaced"):
        page.layout_changed.emit("grid_2x2")
    if entry in ("free_grid_replace", "rebind_ref", "replace_slot", "place_from_unplaced"):
        uv._apply_add_ref(old)
    if entry in ("place_from_unplaced", "place_free_grid_from_unplaced", "layout"):
        uv._apply_add_ref(ref)
        page.move_to_unplaced_requested.emit(ref.section, ref.view_id)
        assert ref in uv.board.unplaced
    assert _drained(uv)
    probe = ComputeProbe().install(win)
    try:
        if entry == "layout":
            page.layout_changed.emit("grid_2x2")
        else:
            args = (ref.section, ref.view_id)
            if entry == "free_grid_insert":
                args += (GridAnchor(7, 10),)
            elif entry in ("rebind_ref", "free_grid_replace"):
                args = (old.section, old.view_id, *args)
            elif entry in ("replace_slot", "place_from_unplaced"):
                args = (uv.board.placements[0].slot_id, *args)
            getattr(page, entry + "_requested").emit(*args)
        qtbot.waitUntil(lambda: _drained(uv))
        assert page.card_widget(ref.section, ref.view_id).property("status") == STATUS_FRESH
        assert uv._has_current_preview(ref, uv.current_digest_for(ref))
        assert win.chart_stack.current_mode() == "time" and manager.get(manager.active) is origin
        assert probe.compute_total == probe.job_total == 0
    finally:
        probe.restore()


def test_immediate_undo_and_redo_do_not_navigate(hidden_source, qtbot, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    old = UltraViewRef("time", win.view_manager.get(1).view_id)
    uv._apply_add_ref(old)
    navigate = Mock(wraps=win.navigate_to_view)
    monkeypatch.setattr(win, "navigate_to_view", navigate)
    uv._on_free_grid_replace(old.section, old.view_id, ref.section, ref.view_id)
    assert uv.page().card_widget(ref.section, ref.view_id).property("status") == "updating"
    uv._on_free_grid_undo()
    assert uv.page().card_widget(ref.section, ref.view_id) is None
    assert not uv._sync_work_queue
    uv._on_free_grid_redo()
    qtbot.waitUntil(lambda: _drained(uv))
    navigate.assert_not_called()
    assert win.view_manager.active == 1
    assert uv.page().card_widget(ref.section, ref.view_id).property("status") == STATUS_MISSING


def test_failed_placement_does_not_enqueue(hidden_source, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    sync = Mock(wraps=uv.sync_preview)
    monkeypatch.setattr(uv, "sync_preview", sync)
    uv._on_free_grid_replace("time", "unknown", ref.section, ref.view_id)
    uv._on_layout("grid_2x2")
    for i in range(4):
        uv._apply_add_ref(UltraViewRef("time", f"old-{i}"))
    uv._on_add_ref(ref.section, ref.view_id)
    assert ref in uv.board.unplaced
    sync.assert_not_called()


def test_manual_update_upgrades_pending_auto_failure(hidden_source, qtbot, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    toast = Mock()
    monkeypatch.setattr(win._ultraview_sheet, "toast", toast)
    monkeypatch.setattr(uv._capture, "_grab_image", Mock(return_value=None))
    with win._time_render_scope():
        uv._on_add_ref(ref.section, ref.view_id)
        uv.page().select_ref(ref)
        update = uv.page().selection_toolbar().button("sync")
        assert update.isVisible() and update.isEnabled()
        qtbot.mouseClick(update, Qt.LeftButton)
        assert len(uv._sync_work_queue) == 1
    qtbot.waitUntil(lambda: _drained(uv))
    toast.assert_called_once_with("未能截取预览，请重试", "warning")
    assert win.view_manager.active == 1


def test_undo_cancels_posted_source_switch(hidden_source, qtbot, monkeypatch):
    win, ref = hidden_source
    uv = win._ultraview
    old = UltraViewRef("time", win.view_manager.get(1).view_id)
    uv._apply_add_ref(old)
    finish = uv.finish_navigation
    parked = Mock()
    monkeypatch.setattr(uv, "finish_navigation", parked)
    switched = Mock()
    win.view_manager.active_changed.connect(switched)
    uv._on_free_grid_replace(old.section, old.view_id, ref.section, ref.view_id)
    qtbot.waitUntil(lambda: parked.called)
    monkeypatch.setattr(uv, "finish_navigation", finish)
    uv._on_free_grid_undo()
    uv._on_free_grid_redo()
    finish(*parked.call_args.args)
    qtbot.waitUntil(lambda: _drained(uv))
    switched.assert_not_called()
    assert win.view_manager.active == 1
