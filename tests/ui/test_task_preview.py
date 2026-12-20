"""Status progress disclosure is lazy and never takes over cancellation."""
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)


@pytest.fixture
def progress(qtbot):
    from mf4_analyzer.ui.widgets.task_preview import TaskPreview

    window = QWidget()
    qtbot.addWidget(window)
    window.resize(720, 400)
    layout = QVBoxLayout(window)
    layout.addStretch(1)
    host = QWidget(window)
    row = QHBoxLayout(host)
    host.label = QLabel("导入 1/3", host)
    host.bar = QProgressBar(host)
    host.cancel = QPushButton("取消", host)
    row.addWidget(host.label)
    row.addWidget(host.bar)
    row.addWidget(host.cancel)
    layout.addWidget(host)
    host.preview = TaskPreview(host)
    window.show()
    qtbot.waitExposed(window)
    yield host


def test_preview_clicks_and_escape_leave_cancel_independent(progress, qtbot):
    preview = progress.preview
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    assert preview.popup is None
    preview.set_content("当前文件", "sample.csv", "/a/sample.csv")
    assert preview.popup is None
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    popup = preview.popup
    assert popup.isVisible()
    qtbot.mouseClick(progress.bar, Qt.LeftButton)
    assert not popup.isVisible()
    qtbot.mouseClick(progress.bar, Qt.LeftButton)
    assert popup.isVisible()
    popup.copy_button.setFocus()
    clicks = Mock()
    progress.cancel.clicked.connect(clicks)
    qtbot.keyClick(popup.copy_button, Qt.Key_Escape)
    assert not popup.isVisible()
    assert not clicks.called
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    qtbot.mouseClick(progress.cancel, Qt.LeftButton)
    assert not popup.isVisible()
    clicks.assert_called_once()
    qtbot.mouseClick(progress.bar, Qt.LeftButton)
    qtbot.mouseClick(popup.close_button, Qt.LeftButton)
    assert not popup.isVisible()


def test_copy_uses_latest_path_and_preserves_selection_on_progress(
    progress, qtbot, monkeypatch,
):
    clipboard = Mock()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    preview = progress.preview
    preview.set_content("当前文件", "same.csv", "/a/same.csv")
    qtbot.mouseClick(progress.bar, Qt.LeftButton)
    popup = preview.popup
    popup.name.selectAll()
    preview.set_content("当前文件", "same.csv", "/a/same.csv")
    assert popup.name.textCursor().selectedText() == "same.csv"
    qtbot.mouseClick(popup.copy_button, Qt.LeftButton)
    clipboard.setText.assert_called_once_with("/a/same.csv")
    preview.set_content("当前文件", "same.csv", "/b/same.csv")
    assert popup.isVisible()
    assert popup.name.toolTip() == "/b/same.csv"
    popup.name.setToolTip("custom tooltip")
    qtbot.mouseClick(popup.copy_button, Qt.LeftButton)
    clipboard.setText.assert_called_with("/b/same.csv")
    preview.clear()
    assert not popup.isVisible() and not popup.name.toPlainText()
    preview.set_content("窗格 2 所在视图", "Run 2")
    assert not popup.name.toPlainText()
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    assert popup.title.text() == "窗格 2 所在视图"
    assert popup.name.toPlainText() == "Run 2"
    assert not popup.copy_button.isVisible()


def test_preview_claims_escape_before_window_shortcut_and_closes_on_hide(progress, qtbot):
    from PyQt5.QtGui import QKeySequence
    from PyQt5.QtWidgets import QShortcut

    shortcut = QShortcut(QKeySequence(Qt.Key_Escape), progress.window())
    handler = Mock()
    shortcut.activated.connect(handler)
    progress.preview.set_content("当前文件", "abc")
    qtbot.mouseClick(progress.bar, Qt.LeftButton)
    popup = progress.preview.popup
    popup.name.setFocus()
    popup.name.selectAll()
    qtbot.keyClick(popup.name, Qt.Key_Escape)
    assert popup.isHidden()
    handler.assert_not_called()
    qtbot.keyClick(progress.cancel, Qt.Key_Escape)
    handler.assert_called_once()
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    progress.hide()
    assert popup.isHidden()


def test_task_card_wraps_within_host_and_paints_rounded_corners(progress, qtbot, qapp):
    from PyQt5.QtGui import QImage
    from mf4_analyzer.ui_kit import load_stylesheet

    before = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        window = progress.window()
        name = "EPS_MotorTorque_" * 13 + "<原始>.mf4"
        preview = progress.preview
        preview.set_content("当前文件", name, "/a/" + name)
        qtbot.mouseClick(progress.label, Qt.LeftButton)
        popup = preview.popup
        for width in (720, 380):
            window.resize(width, 400)
            qapp.processEvents()
            assert window.rect().contains(popup.geometry())
            assert popup.geometry().bottom() < progress.mapTo(window, QPoint()).y()
            assert popup.name.toPlainText() == name
            assert popup.name.horizontalScrollBar().maximum() == 0
            assert popup.name.verticalScrollBar().maximum() == 0
            assert popup.name.document().size().height() > popup.name.fontMetrics().height()
        image = QImage(popup.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        popup.render(image)
        for x in (0, image.width() - 1):
            for y in (0, image.height() - 1):
                assert image.pixelColor(x, y).alpha() < 8
        assert image.pixelColor(image.width() // 2, 3).alpha() > 220
        preview.set_content("当前文件", "a.csv", "/a/a.csv")
        qapp.processEvents()
        assert popup.geometry().bottom() < progress.mapTo(window, QPoint()).y()
        preview.set_content("窗格 1 所在视图", "View" * 500)
        qapp.processEvents()
        assert window.rect().contains(popup.geometry())
        assert popup.name.verticalScrollBar().maximum() > 0
    finally:
        qapp.setStyleSheet(before)


def test_inner_click_stays_open_and_destroyed_card_is_not_reused(progress, qtbot):
    from PyQt5 import sip

    preview = progress.preview
    preview.set_content("当前文件", "test.blf", "/a/test.blf")
    qtbot.mouseClick(progress.bar, Qt.LeftButton)
    popup = preview.popup
    qtbot.mouseClick(popup.title, Qt.LeftButton)
    assert popup.isVisible()
    popup.deleteLater()
    qtbot.waitUntil(lambda: sip.isdeleted(popup))
    assert preview.popup is None
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    assert preview.popup is not popup and preview.popup.isVisible()
