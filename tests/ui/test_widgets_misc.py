"""Direct coverage for the small ``ui.widgets`` members that so far only had
indirect smoke via the main window: ``Toast``, ``StatsStrip`` and
``StatisticsPanel``.

These three are the pieces the A1 split moves out of
``ui/widgets/__init__.py``; locking their observable behaviour here means the
move is guarded by assertions on text/visibility rather than by "it still
imports".

The Toast cases deliberately drive the fade timers by hand instead of waiting
out the real 3.5s hold: ``_hide_timer.timeout`` is the exact signal the live
timer emits, so triggering it exercises the production path without making the
suite sleep.
"""
import pytest
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.widgets import StatisticsPanel, StatsStrip, Toast


def _stats(**over):
    """One channel's stats dict in the shape canvas.get_statistics emits."""
    base = {'min': -1.0, 'max': 2.0, 'mean': 0.5, 'rms': 1.25, 'std': 0.75,
            'p2p': 3.0}
    base.update(over)
    return base


@pytest.fixture
def host(qtbot):
    """A shown parent so child widgets report isVisible() truthfully.

    Must be a fixture rather than a helper call: pytest keeps the returned
    widget referenced for the whole test, whereas an inline
    ``Toast(_make_parent())`` would let the parent be collected and take its
    C++ children (the Toast) down with it.
    """
    w = QWidget()
    w.resize(400, 300)
    qtbot.addWidget(w)
    w.show()
    return w


# --------------------------------------------------------------------------
# Toast
# --------------------------------------------------------------------------

def test_toast_starts_hidden(qapp, qtbot, host):
    toast = Toast(host)
    assert not toast.isVisible()


def test_long_toast_keeps_both_actions_in_host_after_resize(qapp, qtbot, host):
    from PyQt5.QtCore import QPoint, Qt

    toast = Toast(host)
    text = "DBC_Long_Combination_" * 30
    if toast._msg.fontMetrics().horizontalAdvance(text) <= host.width():
        pytest.skip("no usable font")
    clicked = []

    def change_dbc():
        clicked.append("changed")

    actions = (("更换", change_dbc), ("不再自动", clicked.clear))
    toast.show_message(text, actions=actions)
    host.resize(300, 300)
    qapp.processEvents()
    assert host.rect().contains(toast.geometry())
    assert toast._msg.text() != text and toast._msg.toolTip() == text
    for button in toast._action_buttons:
        x = button.mapTo(host, QPoint()).x()
        assert 0 <= x <= host.width() - button.width()
    qtbot.mouseClick(toast._action_buttons[0], Qt.LeftButton)
    assert clicked == ["changed"]
    toast.show_message(text, actions=actions)
    qtbot.mouseClick(toast._action_buttons[1], Qt.LeftButton)
    assert clicked == []


def test_toast_show_message_sets_text_and_shows(qapp, qtbot, host):
    toast = Toast(host)
    toast.show_message("已保存工程")
    assert toast.isVisible()
    assert toast._msg.text() == "已保存工程"


def test_toast_replacement_reserves_space_for_new_actions(qapp, qtbot, host):
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    host.resize(900, 400)
    toast = Toast(host)
    text = "自动使用 base 等 6 个（fixture 文件夹）· 2 个信号"
    if toast._msg.fontMetrics().horizontalAdvance(text) < 100:
        pytest.skip("no usable font")
    toast.show_message("导入警告" * 20, level="warning")
    toast.show_message(text, "success", actions=(("更换", host.update), ("不再自动", host.update)))
    qapp.processEvents()
    assert toast._msg.text() == text
    assert toast._msg.contentsRect().width() >= toast._msg.fontMetrics().horizontalAdvance(text)
    assert all(toast.rect().contains(button.geometry()) for button in toast._action_buttons)


def test_toast_actions_stay_on_screen_when_the_host_exceeds_the_work_area(qapp, qtbot, host):
    from PyQt5.QtCore import QPoint, QRect

    area = host.screen().availableGeometry()
    host.move(area.topLeft())
    host.resize(area.width() + 160, area.height() + 160)
    toast = Toast(host)
    text = "长名称 CAN 解码组合" * 85
    if toast._msg.fontMetrics().horizontalAdvance(text) <= host.width():
        pytest.skip("no usable font")
    toast.show_message(text, actions=(("更换", host.update), ("不再自动", host.update)))
    qapp.processEvents()
    assert area.contains(QRect(toast.mapToGlobal(QPoint()), toast.size()))


def test_toast_level_sets_property_and_glyph(qapp, qtbot, host):
    toast = Toast(host)
    toast.show_message("磁盘将满", level='warning')
    assert toast.property('level') == 'warning'
    assert toast._icon.text() == Toast._GLYPHS['warning']


def test_toast_unknown_level_falls_back_to_info(qapp, qtbot, host):
    toast = Toast(host)
    toast.show_message("未知等级", level='not-a-level')
    assert toast.property('level') == 'info'
    assert toast._icon.text() == Toast._GLYPHS['info']


def test_toast_hold_duration_is_level_specific(qapp, qtbot, host):
    toast = Toast(host)
    toast.show_message("出错了", level='error')
    # error holds longest so the user can actually read it
    assert toast._hide_timer.isActive()
    assert Toast._HOLD_MS['error'] > Toast._HOLD_MS['info']


def test_toast_auto_hides_when_hold_timer_fires(qapp, qtbot, host):
    toast = Toast(host)
    toast.show_message("稍后自动消失")
    assert toast.isVisible()
    # Fire the hold timer exactly as the real single-shot timer would.
    toast._hide_timer.timeout.emit()
    qtbot.waitUntil(lambda: not toast.isVisible(), timeout=3000)


def test_toast_second_message_replaces_instead_of_stacking(qapp, qtbot, host):
    toast = Toast(host)
    toast.show_message("第一条")
    toast.show_message("第二条")
    assert toast._msg.text() == "第二条"
    assert toast.isVisible()
    # One toast per parent: no extra Toast widgets were spawned.
    assert len(host.findChildren(Toast)) == 1


def test_toast_default_margin_clears_view_tab_strip(qapp, qtbot, host):
    """Fallback margin still clears a typical status+View chrome stack."""
    assert Toast.DEFAULT_BOTTOM_MARGIN >= 100
    toast = Toast(host)
    toast.show_message("已保存工程")
    assert toast.isVisible()
    clearance = host.height() - (toast.y() + toast.height())
    assert clearance == Toast.DEFAULT_BOTTOM_MARGIN
    # Status (40) + ViewTabBar (30) + hint (20) still fit under the toast.
    assert clearance >= 40 + 30 + 20


def test_toast_margin_provider_used_at_show_time(qapp, qtbot, host):
    """Display-time provider beats the DEFAULT fallback (E6)."""
    calls = []

    def provider():
        calls.append(1)
        return 64

    toast = Toast(host, margin_provider=provider)
    toast.show_message("已加入 3 个文件")
    assert calls, "provider must run when showing"
    assert host.height() - (toast.y() + toast.height()) == 64


def test_toast_margin_provider_exception_logs_and_falls_back(qapp, qtbot, host, caplog):
    """A raising provider must not crash show; fall back to 100 and leave a log."""
    import logging

    def boom():
        raise RuntimeError("chrome not ready")

    toast = Toast(host, margin_provider=boom)
    caplog.set_level(logging.WARNING)
    toast.show_message("已保存工程")
    assert toast.isVisible()
    assert host.height() - (toast.y() + toast.height()) == Toast.DEFAULT_BOTTOM_MARGIN
    assert any(
        "margin_provider raised" in rec.message for rec in caplog.records
    )


def test_toast_set_bottom_margin_repositions_visible_toast(qapp, qtbot, host):
    """Hosts re-derive clearance when neighbor chrome changes (sheet footer)."""
    toast = Toast(host, bottom_margin=40)
    toast.show_message("运行中")
    assert host.height() - (toast.y() + toast.height()) == 40
    toast.set_bottom_margin(72)
    assert host.height() - (toast.y() + toast.height()) == 72


def test_toast_custom_bottom_margin_is_honored(qapp, qtbot, host):
    toast = Toast(host, bottom_margin=50)
    toast.show_message("预览不可用")
    assert host.height() - (toast.y() + toast.height()) == 50


def test_toast_reshow_cancels_pending_fade_out(qapp, qtbot, host):
    """Regression: a fade-out in flight must not auto-hide the next message.

    ``_fade_out`` connects ``_anim.finished`` to ``hide``; without the
    disconnect in ``show_message`` the *fade-in* of the replacement message
    would reach full opacity and immediately hide itself.
    """
    toast = Toast(host)
    toast.show_message("第一条")
    toast._fade_out()            # fade-out now in flight, finished->hide armed
    toast.show_message("第二条")  # must drop that stale connection
    qtbot.wait(400)              # comfortably longer than the 180ms animation
    assert toast.isVisible()
    assert toast._msg.text() == "第二条"


def test_main_window_toast_clearance_is_gap_plus_status_plus_tabbar(
    qapp, qtbot, monkeypatch,
):
    """E6: MainWindow clearance is 12 + status + View tabbar (typical 80)."""
    from types import SimpleNamespace

    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    monkeypatch.setattr(w.statusBar, "isVisible", lambda: True)
    monkeypatch.setattr(w.statusBar, "height", lambda: 40)
    monkeypatch.setattr(
        w,
        "_visible_view_tabbar",
        lambda: SimpleNamespace(isVisible=lambda: True, height=lambda: 28),
    )
    assert w._toast_bottom_chrome_clearance() == 12 + 40 + 28


# --------------------------------------------------------------------------
# StatsStrip
# --------------------------------------------------------------------------

def test_stats_strip_starts_collapsed_with_placeholder(qapp, qtbot):
    strip = StatsStrip()
    qtbot.addWidget(strip)
    assert strip._lbl_summary.text() == "— 无通道 —"
    assert not strip._panel.isVisible()


def test_stats_strip_empty_dict_shows_placeholder(qapp, qtbot):
    strip = StatsStrip()
    qtbot.addWidget(strip)
    strip.update_stats({'spd': _stats()})
    strip.update_stats({})
    assert strip._lbl_summary.text() == "— 无通道 —"
    assert strip._panel.tree.topLevelItemCount() == 0


def test_stats_strip_none_does_not_raise(qapp, qtbot):
    strip = StatsStrip()
    qtbot.addWidget(strip)
    strip.update_stats(None)
    assert strip._lbl_summary.text() == "— 无通道 —"


def test_stats_strip_summary_lists_each_channel(qapp, qtbot):
    strip = StatsStrip()
    qtbot.addWidget(strip)
    strip.update_stats({'MotorSpeed': _stats(), 'SteerTorque': _stats(max=9.0)})
    text = strip._lbl_summary.text()
    assert 'MotorSpeed' in text and 'SteerTorque' in text
    assert 'min=-1' in text and 'rms=1.25' in text
    assert '9' in text                    # the overridden max made it through
    assert text.count('●') == 2           # one bullet per channel
    assert ' │ ' in text                  # channels joined, not concatenated


def test_stats_strip_toggle_expands_and_collapses_panel(qapp, qtbot):
    strip = StatsStrip()
    qtbot.addWidget(strip)
    strip.show()
    assert not strip._panel.isVisible()
    strip.toggle()
    assert strip._expanded and strip._panel.isVisible()
    strip.toggle()
    assert not strip._expanded and not strip._panel.isVisible()


def test_stats_strip_update_feeds_expanded_panel(qapp, qtbot):
    strip = StatsStrip()
    qtbot.addWidget(strip)
    strip.update_stats({'MotorSpeed': _stats()})
    assert strip._panel.tree.topLevelItemCount() == 1


# --------------------------------------------------------------------------
# StatisticsPanel
# --------------------------------------------------------------------------

def test_statistics_panel_headers(qapp, qtbot):
    panel = StatisticsPanel()
    qtbot.addWidget(panel)
    header = panel.tree.headerItem()
    labels = [header.text(i) for i in range(panel.tree.columnCount())]
    assert labels == ['Channel', 'Min', 'Max', 'Mean', 'RMS', 'Std', 'P-P']


def test_statistics_panel_populates_row_values(qapp, qtbot):
    panel = StatisticsPanel()
    qtbot.addWidget(panel)
    panel.update_stats({'MotorSpeed': _stats()})
    assert panel.tree.topLevelItemCount() == 1
    item = panel.tree.topLevelItem(0)
    assert item.text(0) == 'MotorSpeed'
    assert item.text(1) == '-1'      # min, %.3g
    assert item.text(2) == '2'       # max
    assert item.text(4) == '1.25'    # rms
    assert item.text(6) == '3'       # p2p


def test_statistics_panel_prefers_display_label(qapp, qtbot):
    """Composite (data_id, name) keys must render their human-readable label."""
    panel = StatisticsPanel()
    qtbot.addWidget(panel)
    key = ('fid-1', 'MotorSpeed')
    panel.update_stats({key: _stats(display_label='MotorSpeed [run1]')})
    assert panel.tree.topLevelItem(0).text(0) == 'MotorSpeed [run1]'


def test_statistics_panel_update_replaces_previous_rows(qapp, qtbot):
    panel = StatisticsPanel()
    qtbot.addWidget(panel)
    panel.update_stats({'a': _stats(), 'b': _stats()})
    assert panel.tree.topLevelItemCount() == 2
    panel.update_stats({'c': _stats()})
    assert panel.tree.topLevelItemCount() == 1
    assert panel.tree.topLevelItem(0).text(0) == 'c'


def test_statistics_panel_empty_stats_clears(qapp, qtbot):
    panel = StatisticsPanel()
    qtbot.addWidget(panel)
    panel.update_stats({'a': _stats()})
    panel.update_stats({})
    assert panel.tree.topLevelItemCount() == 0


@pytest.mark.parametrize("actions", [(), (("撤销", lambda: None),)])
@pytest.mark.parametrize("level", ["info", "success", "warning", "error"])
def test_toast_icon_is_a_circle_with_or_without_a_button(qapp, qtbot, level, actions):
    from mf4_analyzer.ui.widgets.toast import Toast
    from mf4_analyzer.ui_kit import load_stylesheet

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(600, 300)
    old = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        host.show()
        toast = Toast(host)
        toast.show_message("已套用", level, actions)
        qapp.processEvents()
        icon = toast._icon
        assert (icon.width(), icon.height()) == (18, 18)
        # Qt drops a border-radius larger than half the side, leaving a square.
        toast.setGraphicsEffect(None)
        image = toast.grab().toImage()
        dpr = image.devicePixelRatio()
        box = icon.geometry()

        def pixel(x, y):
            return image.pixelColor(int(x * dpr), int(y * dpr))

        background = pixel(box.left() - 3, box.center().y())
        assert pixel(box.left(), box.top()) == background
        assert pixel(box.left() + 2, box.center().y()) != background
        assert abs(icon.geometry().center().y() - toast._msg.geometry().center().y()) <= 1
    finally:
        qapp.setStyleSheet(old)
