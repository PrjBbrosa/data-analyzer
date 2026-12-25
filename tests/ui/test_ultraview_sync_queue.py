"""UltraView preview queue boundaries against the real MainWindow."""
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QToolButton

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.ultraview_state import STATUS_FRESH, STATUS_MISSING, UltraViewRef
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
