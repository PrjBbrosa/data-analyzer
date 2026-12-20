"""Move real viewport events through the competing time and FFT tools."""

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


@pytest.fixture(params=("time", "amp", "preview"))
def graph(request, qtbot, qapp):
    panel = request.param
    canvas = TimeDomainCanvasPG() if panel == "time" else PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(830, 600)
    canvas.show()
    t = np.linspace(0, 10, 101)
    y = np.sin(t)
    if panel == "time":
        canvas.plot_channels([("speed", True, t, y, "#138663", "rpm", "a")], mode="subplot")
        vb = canvas.axes_list[0].view_box
    else:
        entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                     freq=t, amp=y, time=t, signal=y)
        canvas.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
        vb = (canvas._plot_amp if panel == "amp" else canvas._plot_time).vb
    qapp.processEvents()
    point = canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(t[45], y[45])))
    return canvas, point


def send(canvas, pos, kind=QEvent.MouseMove, down=False):
    viewport = canvas._glw.viewport()
    btn = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(pos), QPointF(viewport.mapToGlobal(pos)), btn,
                        Qt.LeftButton if down else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(viewport, event)


def mode(canvas, value):
    if isinstance(canvas, PgLineCanvas):
        canvas.set_cursor_mode(value)
    else:
        canvas.set_cursor_visible(value != "off")
        canvas.set_dual_cursor_mode(value == "dual")


def reveal(canvas, point):
    send(canvas, point)
    hover = canvas._curve_hover
    assert hover.timer.isActive()
    hover.timer.stop()
    hover.refresh()
    assert hover.isVisible() and hover.sample is not None
    return hover.action_rect.center()


@pytest.mark.parametrize("value", ["single", "dual"])
def test_cursor_stops_shortcut_even_when_no_cursor_line_is_visible(graph, value, monkeypatch):
    c, p = graph
    send(c, p)
    h = c._curve_hover
    assert h.timer.isActive()
    mode(c, value)
    assert not h.timer.isActive()
    mode(c, "off")
    assert not h.timer.isActive()
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    mode(c, value)
    assert not h.isVisible() and h.sample is None
    c.hide_live_cursor_items()
    monkeypatch.setattr("mf4_analyzer.ui.pg_canvas.curve_hover.pick_sample",
                        lambda *a, **k: pytest.fail("unexpected shortcut query"))
    send(c, pos, QEvent.MouseButtonRelease)
    for dx in range(10):
        send(c, p + QPoint(dx, 0))
        assert not h.timer.isActive()
    h.refresh()
    assert c.remark_count() == 0 and not h.isVisible()
    mode(c, "off")
    assert not h.timer.isActive() and not h.isVisible()


def test_move_to_icon_creates_one_regular_remark_and_delete_only_it(graph, monkeypatch):
    c, p = graph
    pos = reveal(c, p)
    h = c._curve_hover
    expected = h.sample
    for j in range(1, 11):
        send(c, p + (pos - p) * (j / 10))
        assert h.sample is expected
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert c.remark_count() == 1 and not h.isVisible()
    assert c.snapshot_remarks()[0]["x"] == pytest.approx(expected.x)
    assert c.snapshot_remarks()[0]["y"] == pytest.approx(expected.y)
    send(c, pos, QEvent.MouseButtonDblClick, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert c.remark_count() == 1
    remarks = c._remarks if isinstance(c, PgLineCanvas) else c._annotations.remarks
    text = remarks[0]["text"]
    assert "X=" in text.textItem.toPlainText()
    QApplication.processEvents()
    label = c._glw.mapFromScene(text.sceneBoundingRect().center())
    send(c, label)
    if h.timer.isActive():
        h.timer.stop()
        h.refresh()
    assert h.isVisible() and h.sample is None
    pos = h.action_rect.center()
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert not c.snapshot_remarks() and c.remark_count() == 0


def test_cancel_drag_and_expire_without_intercepting_normal_input(graph):
    c, p = graph
    pos = reveal(c, p)
    h = c._curve_hover
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos + QPoint(60, 0), down=True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert c.remark_count() == 0 and not h.isVisible()
    send(c, p)
    c.set_remark_enabled(True)
    send(c, p)
    assert not h.timer.isActive()
    c.set_remark_enabled(False)
    send(c, p, down=True)
    assert not h.timer.isActive()
    send(c, p)
    h.set_focused(False)
    assert not h.timer.isActive()
    h.set_focused(True)
    assert not h.timer.isActive()
    send(c, p)
    c.hide()
    assert not h.timer.isActive()


def test_sweep_then_dwell_and_leave_no_stale_work(graph, monkeypatch, qtbot):
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    h = c._curve_hover
    calls = []
    original = curve_hover.pick_sample

    def spy(canvas, pos, **kwargs):
        calls.append(pos)
        return original(canvas, pos, **kwargs)

    monkeypatch.setattr(curve_hover, "pick_sample", spy)
    for n in range(60, -1, -1):
        send(c, p + QPoint(n * 4, 0))
    assert not calls and h.timer.isActive() and h.timer.interval() == 180
    qtbot.waitUntil(h.isVisible, timeout=900)
    assert calls == [p]
    send(c, p + QPoint(0, -90))
    assert h.timer.interval() == 33
    qtbot.waitUntil(h.isHidden, timeout=900)
    assert len(calls) == 2 and not h.timer.isActive()
    reveal(c, p)
    qtbot.keyClick(c._glw, Qt.Key_Escape)
    assert not h.isVisible() and not h.timer.isActive()
    h.set_enabled(False)
    send(c, p)
    assert not h.timer.isActive()


def test_capture_excludes_shortcut_and_does_not_clear_regular_remark(graph):
    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    from mf4_analyzer.ui.ultraview_capture_facts import hide_transient_overlays

    with hide_transient_overlays(c):
        assert not h.isVisible()
    assert h.isVisible()
    screenshot = c.grab_pixmap(scale=1).toImage()
    h.cancel()
    assert c.grab_pixmap(scale=1).toImage() == screenshot
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert c.grab_pixmap(scale=1).toImage() != screenshot
    assert c.remark_count() == 1


def test_action_cannot_open_options_change_preview_or_replay(graph, monkeypatch):
    c, p = graph
    leaked = []
    if isinstance(c, PgLineCanvas):
        monkeypatch.setattr(c, "select_time_entry", leaked.append)
        monkeypatch.setattr(c, "_handle_time_or_amp_double_click", leaked.append)
    else:
        monkeypatch.setattr(c, "_handle_viewport_double_click", leaked.append)
    pos = reveal(c, p)
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
        send(c, pos, kind, True)
        send(c, pos, QEvent.MouseButtonRelease)
    assert not leaked and c.remark_count() == 1
    c.clear_remarks()
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    c._curve_hover.set_focused(False)
    send(c, pos, QEvent.MouseButtonRelease)
    assert not leaked and c.remark_count() == 0


def test_split_restore_and_zoom_stop_queries_independently(qtbot, qapp):
    from mf4_analyzer.ui.chart_stack import ChartStack

    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1260, 700)
    stack.show()
    stack.enter_split()
    qapp.processEvents()
    first, second = stack.canvas_time, stack._secondary_card.canvas
    pos = QPoint(50, 70)
    stack.set_focused_card(stack._time_card)
    stack.restore_cursor_mode_for_canvas(first, "off")
    stack.restore_cursor_mode_for_canvas(second, "single")
    send(first, pos)
    send(second, pos)
    assert first._curve_hover.timer.isActive() and not second._curve_hover.timer.isActive()
    stack.set_focused_card(stack._secondary_card)
    assert not first._curve_hover.timer.isActive()
    send(second, pos)
    assert not second._curve_hover.timer.isActive()
    stack.restore_cursor_mode_for_canvas(second, "off")
    send(second, pos)
    assert second._curve_hover.timer.isActive()
    stack._time_toolbar.set_mouse_mode_broadcast("zoom")
    send(second, pos)
    assert not second._curve_hover.timer.isActive()
    stack._time_toolbar.set_mouse_mode_broadcast("pan")
    stack._time_card.cursor_display_popover().curve_hover_switch.setChecked(False)
    assert not first._curve_hover.enabled and not second._curve_hover.enabled
    assert not stack.canvas_fft._curve_hover.enabled
    assert not stack._fft_card.cursor_display_popover().curve_hover_switch.isChecked()
    stack._fft_card.cursor_display_popover().curve_hover_switch.setChecked(True)
    send(second, pos)
    assert second._curve_hover.timer.isActive()
    stack.exit_split()
    assert not second._curve_hover.timer.isActive()


def test_fft_split_focus_retirement_and_legend_priority(qtbot, qapp):
    from mf4_analyzer.ui.chart_stack import ChartStack

    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1200, 700)
    stack.show()
    stack.set_mode("fft")
    page = stack.page_fft
    page.enter_split()
    page.set_focused_index(1)
    c = page.pane_canvas(1)
    t = np.arange(10.)
    entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                 freq=t, amp=t, time=t, signal=t)
    c.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
    qapp.processEvents()
    p = c._glw.mapFromScene(c._plot_amp.vb.mapViewToScene(QPointF(4, 4)))
    h = c._curve_hover
    reveal(c, p)
    legend = c._plot_amp.legend
    send(c, c._glw.mapFromScene(legend.sceneBoundingRect().center()))
    assert h.isHidden() and not h.timer.isActive()
    reveal(c, p)
    page.set_focused_index(0)
    assert h.isHidden() and not h.timer.isActive()
    page.set_focused_index(1)
    send(c, p)
    assert h.timer.isActive()
    page.exit_split()
    assert not h.focused and not h.timer.isActive()
    h.refresh()
    assert h.isHidden()


def test_replacement_with_same_source_cancels_pressed_action(graph):
    c, p = graph
    pos = reveal(c, p)
    send(c, pos, QEvent.MouseButtonPress, True)
    t = np.linspace(0, 10, 101)
    if isinstance(c, PgLineCanvas):
        entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                     freq=t, amp=t, time=t, signal=t)
        c.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
    else:
        c.plot_channels([("speed", True, t, t, "#138663", "rpm", "a")], mode="subplot")
    send(c, pos, QEvent.MouseButtonRelease)
    assert not c._curve_hover.timer.isActive() and c._curve_hover.isHidden()
    assert not c.snapshot_remarks()


def test_other_curve_must_stay_closer_before_switching(graph, monkeypatch):
    from dataclasses import replace
    from mf4_analyzer.ui.pg_canvas import curve_hover

    c, p = graph
    reveal(c, p)
    h = c._curve_hover
    first = h.sample
    other = replace(first, key=("second",), name="second")
    clock = [0.]
    monkeypatch.setattr(curve_hover, "monotonic", lambda: clock[0])
    monkeypatch.setattr(curve_hover, "pick_sample", lambda *a, **kw: other)
    h.refresh()
    assert h.sample is first and h.timer.interval() == 100
    clock[0] = .11
    h.timer.stop()
    h.refresh()
    assert h.sample is other
    mode(c, "dual")
    assert not h.isVisible() and not h.timer.isActive()
