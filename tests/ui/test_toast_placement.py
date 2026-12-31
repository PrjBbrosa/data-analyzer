"""The main window opts in to quiet info notices inside its status row."""
import weakref

import pytest
from PyQt5.QtCore import QEvent, QRect, Qt
from PyQt5.QtGui import QHelpEvent
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.widgets.toast import Toast
from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.ui_kit.glass_tooltip import _GlassTooltipPopup, _TooltipEventFilter


@pytest.fixture
def host(qapp, qtbot):
    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.resize(620, 320)
    widget.show()
    qapp.processEvents()
    try:
        yield widget
    finally:
        qapp.setStyleSheet(previous)


def _assert_in_status(toast, area):
    assert toast.property("placement") == "status"
    assert toast.height() == 23
    assert area.contains(toast.geometry())
    assert (toast.geometry().center() - area.center()).manhattanLength() <= 1
    for child in (toast._msg, toast._icon):
        assert toast.rect().contains(child.geometry())
        assert child.height() >= child.fontMetrics().height()


def test_info_reflows_on_host_resize_without_changing_its_hold(host):
    def area():
        return QRect(32, host.height() - 30, host.width() - 196, 27)

    toast = Toast(host, quiet_area_provider=area)
    toast.show_message("时间轴已对齐")
    _assert_in_status(toast, area())
    assert toast._hide_timer.interval() == Toast._HOLD_MS["info"]
    assert toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    toast._hide_timer.setInterval(1234)
    host.resize(480, 270)
    _assert_in_status(toast, area())
    assert toast._hide_timer.interval() == 1234


@pytest.mark.parametrize("level", ["success", "warning", "error", "info"])
def test_important_and_action_notices_keep_the_original_float_after_info(host, level):
    area = QRect(60, 288, 420, 28)
    legacy = Toast(host, bottom_margin=64)
    toast = Toast(host, bottom_margin=64, quiet_area_provider=lambda: area)
    calls = []
    actions = [("撤销", calls.clear)] if level == "info" else ()
    legacy.show_message("已加载", level, actions)
    toast.show_message("普通提示")
    _assert_in_status(toast, area)
    toast.show_message("已加载", level, actions)
    assert toast.property("placement") == "floating"
    assert toast.geometry() == legacy.geometry()
    assert toast._hide_timer.interval() == legacy._hide_timer.interval()
    assert toast.testAttribute(Qt.WA_TransparentForMouseEvents) == (not actions)
    if actions:
        calls.append("undo")
        toast._action_buttons[0].click()
        assert not calls
    toast.show_message("再显示普通提示")
    _assert_in_status(toast, area)
    assert toast.testAttribute(Qt.WA_TransparentForMouseEvents)


def test_narrow_status_exposes_full_text_to_the_mouse_then_restores_pass_through(
    host, qapp, monkeypatch,
):
    area = QRect(42, 288, 178, 28)
    text = "已切换到 View " + "ABC12345" * 5 + " 末尾"
    toast = Toast(host, quiet_area_provider=lambda: area)
    toast.show_message(text)
    qapp.processEvents()
    _assert_in_status(toast, area)
    assert "…" in toast._msg.text()
    assert toast._msg.text().startswith("已") and toast._msg.text().endswith("尾")
    assert toast._msg.accessibleName() == text
    msg_center = toast._msg.rect().center()
    target = host.childAt(toast._msg.mapTo(host, msg_center))
    assert target is toast._msg
    seen = []

    def capture(_self, message, *_args, **_kwargs):
        seen.append(message)

    monkeypatch.setattr(_GlassTooltipPopup, "show_for", capture)
    event = QHelpEvent(QEvent.ToolTip, msg_center, target.mapToGlobal(msg_center))
    assert _TooltipEventFilter().eventFilter(target, event)
    assert seen == [text]

    area.setWidth(540)
    toast.refresh_placement()
    _assert_in_status(toast, area)
    assert toast._msg.text() == text
    assert not toast._msg.toolTip()
    assert toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    area.setWidth(178)
    toast.refresh_placement()
    assert not toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    toast.show_message("已复制", "success")
    assert toast.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert not toast._msg.toolTip()


def test_lost_or_too_small_status_area_falls_back_and_can_recover(host):
    area = QRect(52, 288, 340, 23)
    legacy = Toast(host)
    legacy.show_message("窗口布局已恢复")
    toast = Toast(host, quiet_area_provider=lambda: area)
    toast.show_message("窗口布局已恢复")
    _assert_in_status(toast, area)
    for area in (None, QRect(), QRect(50, 290, 25, 25), QRect(50, 290, 270, 22)):
        toast.refresh_placement()
        assert toast.geometry() == legacy.geometry()
        assert toast.property("placement") == "floating"
    area = QRect(38, 284, 320, 25)
    toast.refresh_placement()
    _assert_in_status(toast, area)


def test_quiet_provider_does_not_retain_its_owner(host):
    class Provider:
        def area(self):
            return QRect(40, 286, 290, 26)

    provider = Provider()
    ref = weakref.ref(provider)
    toast = Toast(host, quiet_area_provider=provider.area)
    toast.show_message("切换 View")
    _assert_in_status(toast, provider.area())
    del provider
    assert ref() is None
    toast.refresh_placement()
    assert toast.property("placement") == "floating"


def test_narrowing_the_slot_does_not_jump_between_rows_at_glyph_boundaries(host):
    area = QRect(32, 284, 360, 28)
    toast = Toast(host, quiet_area_provider=lambda: area)
    toast.show_message("WWW123456789 长路径变化。 " * 5)
    for width in range(360, 120, -1):
        area.setWidth(width)
        toast.refresh_placement()
        _assert_in_status(toast, area)
        assert toast._msg.text().strip() not in ("", "…")
