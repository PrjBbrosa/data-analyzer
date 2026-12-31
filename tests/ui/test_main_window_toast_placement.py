"""Verify the main window's live hint slot and independent floating toast hosts."""
import pytest
from PyQt5.QtCore import QPoint, QRect, QSettings, Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui_kit import load_stylesheet


@pytest.fixture
def window(qapp, qtbot):
    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1440, 900)
    win.show()
    qtbot.waitExposed(win)
    qapp.processEvents()
    yield win
    win.close()
    qapp.setStyleSheet(previous)


def _rect(win, widget):
    return QRect(widget.mapTo(win, QPoint()), widget.size())


def _check_status(win):
    bar = win._status_hint_bar
    toast = win._toast
    box = toast.geometry()
    assert toast.isVisible() and toast.property("placement") == "status"
    assert box.height() == 23
    assert _rect(win, win.statusBar).contains(box)
    assert _rect(win, bar).contains(box)
    quick = bar.findChild(QWidget, "chartHintQuickrefButton")
    for widget in (quick, win._plot_risk_label, win._compute_progress,
                   win._help_btn, win._update_btn, win._visible_view_tabbar()):
        if widget is not None and widget.isVisible():
            assert not _rect(win, widget).intersects(box), widget.objectName()
    left = _rect(win, bar.findChild(QWidget, "chartHintContext")).left()
    right = _rect(win, bar.findChild(QWidget, "chartHintDiscovery")).right()
    assert abs(left + right - box.left() - box.right()) <= 1
    assert abs(box.center().y() - _rect(win, win.statusBar).center().y()) <= 1
    return box


def test_info_only_uses_status_slot_through_page_switches_and_resize(window, qapp):
    win = window
    win.toast("游标已重置")
    original = _check_status(win)
    for mode in ("fft", "fft_time", "order", "frf", "time"):
        win.chart_stack.set_mode(mode)
        qapp.processEvents()
        _check_status(win)
    win.resize(1180, 750)
    qapp.processEvents()
    smaller = _check_status(win)
    assert smaller.x() < original.x() and smaller.y() < original.y()
    for level in ("success", "warning", "error"):
        win.toast("已复制", level=level)
        assert win._toast.property("placement") == "floating"
        assert win._toast.height() > 23
        assert win._toast.geometry().bottom() < _rect(win, win.statusBar).top()
        win.toast("游标已重置")
        _check_status(win)

    # Keep the bottom bar on screen even on the shorter offscreen display.
    area = win.screen().availableGeometry()
    win.move(area.right() - win.width() - 40, area.bottom() - win.height() - 40)
    qapp.processEvents()
    win.toast("已对齐", actions=[("撤销", win.close)])
    toast = win._toast
    assert toast.height() == 30 and _rect(win, win.statusBar).contains(toast.geometry())
    assert toast.rect().contains(_rect(toast, toast._action_buttons[0]))
    assert not toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    win.toast("游标已重置")
    _check_status(win)


def test_progress_and_risk_reflow_without_resizing_or_restarting_toast(window, qapp):
    win = window
    toast = win._toast
    message = "当前视图的通道已更新，" * 8
    win.toast(message)
    initial = _check_status(win)
    assert toast._msg.text() == message
    timer = toast._hide_timer.timerId()
    token = win._begin_compute_progress("计算进度", 100, process_events=False)
    progress = _check_status(win)
    assert progress.center().x() < initial.center().x()
    win._plot_risk_label.setText("绘图风险较高 " * 5)
    win._plot_risk_label.show()
    qapp.processEvents()
    risk = _check_status(win)
    assert risk.center().x() < progress.center().x()
    assert toast._msg.text() != message and toast._msg.toolTip() == message
    assert not toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    win._finish_compute_progress(token=token)
    qapp.processEvents()
    assert _check_status(win).center().x() > risk.center().x()
    win._plot_risk_label.hide()
    qapp.processEvents()
    assert _check_status(win) == initial
    assert toast._msg.text() == message and not toast._msg.toolTip()
    assert toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    win.resize(1100, 700)
    qapp.processEvents()
    _check_status(win)
    assert "…" in toast._msg.text() and toast._msg.toolTip() == message
    win.resize(1440, 900)
    qapp.processEvents()
    assert _check_status(win) == initial
    assert toast._msg.text() == message and not toast._msg.toolTip()
    assert toast._hide_timer.timerId() == timer


def test_hidden_or_cramped_bar_falls_back_then_recovers(window, qapp):
    win = window
    win.toast("当前视图已切换")
    _check_status(win)
    win.statusBar.hide()
    qapp.processEvents()
    assert win._toast.property("placement") == "floating"
    win.statusBar.show()
    qapp.processEvents()
    _check_status(win)
    win._status_hint_bar.setFixedWidth(66)
    qapp.processEvents()
    assert win._toast.property("placement") == "floating"
    win._status_hint_bar.setFixedWidth(500)
    qapp.processEvents()
    _check_status(win)


def test_batch_channel_and_markup_info_keep_their_floating_hosts(qtbot, tmp_path, qapp):
    from mf4_analyzer.ui.drawers.batch import BatchSheet
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.markup.editor import MarkupEditor
    from tests.ui.test_channel_editor_export import _make_files

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet.show()
    sheet._toast("正在预览", kind="info")
    drawer = ChannelEditorDrawer(None, _make_files(tmp_path), "f0")
    qtbot.addWidget(drawer)
    drawer.show()
    drawer.toast("通道已更新")
    image = QPixmap(320, 160)
    image.fill(Qt.white)
    editor = MarkupEditor(image)
    qtbot.addWidget(editor)
    editor.set_hint_settings(QSettings(str(tmp_path / "hints.ini"), QSettings.IniFormat))
    editor.show()
    qapp.processEvents()
    for host, toast in ((sheet, sheet._own_toast), (drawer, drawer._own_toast),
                        (editor, editor._hint_toast)):
        assert toast.parentWidget() is host and toast.isVisible()
        assert toast.property("placement") != "status"
        assert toast.height() > 23
