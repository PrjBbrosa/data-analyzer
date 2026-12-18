import subprocess
import sys

import pytest
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QFocusEvent, QHelpEvent
from PyQt5.QtWidgets import QStyle, QWidget

from mf4_analyzer.ui_kit.dialog_geometry import IntRect, SCREEN_MARGIN, as_rect
from mf4_analyzer.ui_kit.glass_tooltip import (
    EMPHASIZED_TOOLTIP_PROPERTY,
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


def test_tooltip_wake_policy_is_shared_and_preserves_fall_asleep_delay(qapp, qtbot):
    qapp.setStyle("Fusion")
    style_name_before = qapp.style().objectName()
    fall_asleep_before = qapp.style().styleHint(
        QStyle.SH_ToolTip_FallAsleepDelay,
    )

    style = _install_tooltip_wake_policy(qapp)

    assert style.styleHint(QStyle.SH_ToolTip_WakeUpDelay) == 350
    button = QWidget()
    qtbot.addWidget(button)
    button.setProperty(EMPHASIZED_TOOLTIP_PROPERTY, True)
    assert style.styleHint(QStyle.SH_ToolTip_WakeUpDelay, widget=button) == 0
    assert style.styleHint(QStyle.SH_ToolTip_FallAsleepDelay) == fall_asleep_before
    assert style.objectName() == style_name_before
    assert _install_tooltip_wake_policy(qapp) is style


def test_cocoa_tooltips_keep_fusion_and_install_once_under_global_qss():
    # Exercise application-wide filters and style destruction in a fresh Qt
    # process. Offscreen uses the Cocoa branch but cannot model Mac geometry.
    code = """
from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt, QTimer
from PyQt5.QtGui import QFocusEvent
from PyQt5.QtWidgets import QApplication, QStyle, QWidget
from mf4_analyzer.ui_kit import glass_tooltip as gt, load_stylesheet

app = QApplication([])
app.setStyle('Fusion')
load_stylesheet(app)
if app.platformName() != 'cocoa':
    app.platformName = lambda: 'cocoa'
gt.install_glass_tooltips(app)
proxy = gt._tooltip_wake_style
assert proxy.baseStyle().metaObject().className() == 'QFusionStyle'
gt.install_glass_tooltips(app)
assert gt._tooltip_wake_style is proxy
app.setStyleSheet('')
assert app.style() is proxy
load_stylesheet(app)
assert app.style().styleHint(QStyle.SH_ToolTip_WakeUpDelay) == 350
button = QWidget()
button.setProperty(gt.EMPHASIZED_TOOLTIP_PROPERTY, True)
button.setToolTip('test')
assert button.style().styleHint(QStyle.SH_ToolTip_WakeUpDelay, widget=button) == 0
calls = []
gt._GlassTooltipPopup.show_for = lambda self, text, *args, **kwargs: calls.append(text)
app.sendEvent(button, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
assert calls == ['test'], calls
app.setStyle('Fusion')
app.sendPostedEvents(None, QEvent.DeferredDelete)
assert sip.isdeleted(proxy)
assert gt._tooltip_wake_style is None
gt.install_glass_tooltips(app)
assert gt._tooltip_wake_style.baseStyle().metaObject().className() == 'QFusionStyle'
app.setStyle('Fusion')
gt.install_glass_tooltips(app)
replacement = gt._tooltip_wake_style
app.sendPostedEvents(None, QEvent.DeferredDelete)
assert gt._tooltip_wake_style is replacement and not sip.isdeleted(replacement)
app.sendEvent(button, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
assert calls == ['test', 'test'], calls
button.deleteLater()
QTimer.singleShot(0, app.quit)
raise SystemExit(app.exec_())
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)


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
    popup = _GlassTooltipPopup.instance()
    qtbot.addWidget(popup)
    assert popup.windowFlags() & Qt.WindowTransparentForInput
    assert popup.testAttribute(Qt.WA_TransparentForMouseEvents)


@pytest.mark.parametrize("keyboard", [False, True])
def test_filter_anchors_on_the_whole_widget(qapp, qtbot, monkeypatch, keyboard):
    seen = []

    def capture(_popup, text, anchor, cursor=None, *, emphasized=False):
        seen.append((text, anchor, cursor, emphasized))

    monkeypatch.setattr(_GlassTooltipPopup, "show_for", capture)
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.resize(57, 22)
    widget.setToolTip("检查更新")
    widget.setProperty(EMPHASIZED_TOOLTIP_PROPERTY, keyboard)
    widget.show()
    qapp.processEvents()
    centre = widget.rect().center()
    if keyboard:
        event = QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason)
    else:
        event = QHelpEvent(QEvent.ToolTip, centre, widget.mapToGlobal(centre))
    assert _TooltipEventFilter().eventFilter(widget, event) is (not keyboard)
    text, anchor, cursor, emphasized = seen[-1]
    assert text == "检查更新"
    assert anchor == QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
    assert cursor == (None if keyboard else widget.mapToGlobal(centre))
    assert emphasized is keyboard


def test_emphasized_tooltip_prefers_above_when_both_sides_fit(qapp, qtbot, monkeypatch):
    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.glass_tooltip.resolve_available_rect",
        lambda **_kwargs: IntRect(0, 0, 800, 600),
    )
    popup = _GlassTooltipPopup.instance()
    qtbot.addWidget(popup)
    trigger = QRect(600, 250, 65, 26)
    popup.show_for("检查更新\nGC02689", trigger, trigger.center(), emphasized=True)
    assert popup.frameGeometry().bottom() < trigger.top()
    assert popup._label.text() == "检查更新\nGC02689"
    assert popup._label.font().pixelSize() == 13

    popup.show_for("软件说明", trigger, trigger.center())
    assert popup.frameGeometry().top() > trigger.bottom()
    assert popup._label.font().pixelSize() == 12
