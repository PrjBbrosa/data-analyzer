import pytest
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, QPoint
from PyQt5.QtWidgets import QStyle, QWidget

from mf4_analyzer.ui_kit.dialog_geometry import IntRect, SCREEN_MARGIN, as_rect
from mf4_analyzer.ui_kit.glass_tooltip import (
    _GlassTooltipPopup,
    _TooltipEventFilter,
    _install_tooltip_wake_policy,
)


def _discard_popup():
    popup = _GlassTooltipPopup._instance
    if popup is not None and not sip.isdeleted(popup):
        sip.delete(popup)
    _GlassTooltipPopup._instance = None


@pytest.fixture(autouse=True)
def clean_popup_singleton():
    _discard_popup()
    yield
    _discard_popup()


def test_popup_singleton_recreates_deleted_qt_object(qapp):
    popup = _GlassTooltipPopup.instance()
    sip.delete(popup)

    assert _GlassTooltipPopup._instance is None

    replacement = _GlassTooltipPopup.instance()

    assert replacement is not popup
    assert not sip.isdeleted(replacement)


def test_hide_event_ignores_deleted_popup_without_recreating(qapp):
    popup = _GlassTooltipPopup.instance()
    sip.delete(popup)

    event_filter = _TooltipEventFilter()
    watched = QWidget()

    assert event_filter.eventFilter(watched, QEvent(QEvent.Hide)) is False
    assert _GlassTooltipPopup._instance is None


def test_shutdown_stops_hide_timer_and_rejects_late_show(qapp):
    popup = _GlassTooltipPopup.instance()
    popup.show_for("提示", QPoint(100, 100))
    popup.schedule_hide()
    assert popup._hide_timer.isActive()

    popup._shutdown()
    popup.show_for("退出期间的迟到提示", QPoint(100, 100))
    popup.schedule_hide()
    assert not popup.isVisible()
    assert not popup._hide_timer.isActive()

    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert sip.isdeleted(popup)
    assert _GlassTooltipPopup.existing() is None


def test_tooltip_wake_policy_is_shared_and_preserves_fall_asleep_delay(qapp):
    qapp.setStyle("Fusion")
    style_name_before = qapp.style().objectName()
    fall_asleep_before = qapp.style().styleHint(
        QStyle.SH_ToolTip_FallAsleepDelay,
    )

    style = _install_tooltip_wake_policy(qapp)

    assert style.styleHint(QStyle.SH_ToolTip_WakeUpDelay) == 350
    assert style.styleHint(QStyle.SH_ToolTip_FallAsleepDelay) == fall_asleep_before
    assert style.objectName() == style_name_before
    assert _install_tooltip_wake_policy(qapp) is style


def test_long_tooltip_stays_inside_injected_work_area(qapp, qtbot, monkeypatch):
    available = IntRect(0, 0, 800, 600)
    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.dialog_geometry.resolve_available_rect",
        lambda **_kwargs: available,
    )
    popup = _GlassTooltipPopup.instance()
    qtbot.addWidget(popup)
    text = "C:/" + ("很长路径段" * 24) + "/file.mf4"
    popup.show_for(text, QPoint(760, 560))
    qapp.processEvents()
    frame = as_rect(popup.frameGeometry())
    safe = available.adjusted(
        SCREEN_MARGIN, SCREEN_MARGIN, -SCREEN_MARGIN, -SCREEN_MARGIN,
    )
    assert safe.contains_rect(frame)
    assert popup._label.text()


def test_status_bar_tooltip_clears_the_button_and_the_cursor(qapp, qtbot, monkeypatch):
    """2026-12-12 Cocoa: a status-bar button at the work-area bottom got a
    tooltip flipped onto itself, covering the cursor."""
    from PyQt5.QtCore import QRect

    available = IntRect(0, 34, 1470, 922)
    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.dialog_geometry.resolve_available_rect",
        lambda **_kwargs: available,
    )
    popup = _GlassTooltipPopup.instance()
    qtbot.addWidget(popup)
    trigger = QRect(1412, 932, 57, 22)
    cursor = trigger.center()
    popup.show_for("检查更新\nTraceLab", trigger, cursor)
    qapp.processEvents()
    frame = popup.frameGeometry()
    safe = available.adjusted(SCREEN_MARGIN, SCREEN_MARGIN, -SCREEN_MARGIN, -SCREEN_MARGIN)
    assert safe.contains_rect(as_rect(frame))
    assert not frame.contains(cursor)
    assert not frame.intersects(trigger)


def test_tooltip_popup_lets_mouse_input_through(qapp, qtbot):
    from PyQt5.QtCore import Qt

    popup = _GlassTooltipPopup.instance()
    qtbot.addWidget(popup)
    assert popup.windowFlags() & Qt.WindowTransparentForInput
    assert popup.testAttribute(Qt.WA_TransparentForMouseEvents)


def test_filter_passes_the_whole_widget_and_the_cursor(qapp, qtbot, monkeypatch):
    from PyQt5.QtCore import QRect
    from PyQt5.QtGui import QHelpEvent

    seen = []
    monkeypatch.setattr(
        _GlassTooltipPopup, "show_for",
        lambda self, text, anchor, cursor=None: seen.append((text, anchor, cursor)),
    )
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.resize(57, 22)
    widget.setToolTip("检查更新")
    widget.show()
    qapp.processEvents()
    centre = widget.rect().center()
    event = QHelpEvent(QEvent.ToolTip, centre, widget.mapToGlobal(centre))
    assert _TooltipEventFilter().eventFilter(widget, event) is True
    text, anchor, cursor = seen[-1]
    assert text == "检查更新"
    assert anchor == QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
    assert cursor == widget.mapToGlobal(centre)
