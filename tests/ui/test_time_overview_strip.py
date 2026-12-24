"""The overview strip on its own: gestures in, signals out."""
from __future__ import annotations

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QFocusEvent, QKeyEvent, QMouseEvent, QWheelEvent
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.inspector_sections.time_overview import (
    MIN_WINDOW_PX,
    NUDGE_SETTLE_MS,
    OverviewStrip,
    TimeOverview,
)

WIDTH = 240  # with a 120 s extent, one pixel is half a second


@pytest.fixture
def strip(qtbot):
    widget = OverviewStrip()
    qtbot.addWidget(widget)
    widget.resize(WIDTH, widget.height())
    widget.show()
    t = np.linspace(0, 120, 400)
    widget.set_curve(t, np.sin(t), "#336699", (0.0, 120.0))
    widget.set_window(40, 60)
    widget.seen = []
    widget.dragged.connect(lambda lo, hi, sweep: widget.seen.append(("drag", lo, hi, sweep)))
    widget.committed.connect(lambda lo, hi: widget.seen.append(("commit", lo, hi)))
    widget.drag_cancelled.connect(
        lambda undo: widget.seen.append(("undo",) if undo else ("cancel",)))
    widget.full_requested.connect(lambda: widget.seen.append(("full",)))
    return widget


def mouse(widget, kind, x, button=Qt.LeftButton):
    held = Qt.NoButton if kind == QEvent.MouseButtonRelease else button
    pressed = Qt.NoButton if kind == QEvent.MouseMove else button
    QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(x, 20), pressed, held, Qt.NoModifier))


def press_and_drag(widget, *xs, release=True):
    mouse(widget, QEvent.MouseButtonPress, xs[0])
    for x in xs[1:]:
        mouse(widget, QEvent.MouseMove, x)
    if release:
        mouse(widget, QEvent.MouseButtonRelease, xs[-1])


def wheel(widget, x, delta, modifiers=Qt.NoModifier):
    event = QWheelEvent(
        QPointF(x, 20), QPointF(widget.mapToGlobal(QPoint(int(x), 20))), QPoint(0, 0),
        QPoint(0, delta), Qt.NoButton, modifiers, Qt.NoScrollPhase, False,
    )
    event.ignore()
    QApplication.sendEvent(widget, event)
    return event.isAccepted()


def test_dragging_the_box_keeps_its_length_and_commits_once(strip):
    press_and_drag(strip, 100, 110, 120)
    assert [row[0] for row in strip.seen] == ["drag", "drag", "commit"]
    assert strip.seen[-1][1:] == pytest.approx((50, 70))
    assert strip.window_range() == strip.seen[-1][1:]


@pytest.mark.parametrize("start, to, expected", [
    (80, 60, (30, 60)), (120, 140, (40, 70)),
])
def test_dragging_an_edge_changes_one_end(strip, start, to, expected):
    press_and_drag(strip, start, to)
    assert strip.seen[-1][0] == "commit"
    assert strip.seen[-1][1:] == pytest.approx(expected)


def test_pressing_beside_the_box_jumps_there(strip):
    press_and_drag(strip, 200, 200)
    assert strip.seen[-1] == ("commit", 90.0, 110.0)


def test_the_box_stops_at_both_ends_without_shrinking(strip):
    press_and_drag(strip, 100, 1000)
    assert strip.seen[-1] == ("commit", 100.0, 120.0)
    press_and_drag(strip, 220, -500)
    assert strip.seen[-1] == ("commit", 0.0, 20.0)


def test_a_click_on_the_box_selects_nothing(strip):
    press_and_drag(strip, 100, 100)
    assert strip.seen == [("cancel",)]
    assert strip.window_range() == (40, 60)


@pytest.mark.parametrize("active", (True, False))
def test_full_range_is_swept_and_a_small_wobble_is_not(strip, active):
    strip.set_window(0, 120, active=active)
    press_and_drag(strip, 100, 103)
    assert ("commit",) not in {row[:1] for row in strip.seen}
    strip.seen.clear()
    press_and_drag(strip, 160, 130, 100)
    assert strip.seen[-1] == ("commit", 50.0, 80.0)
    assert all(row[3] for row in strip.seen if row[0] == "drag")


def test_a_view_only_box_is_never_moved_it_is_swept(strip):
    strip.set_window(40, 60, active=False)
    press_and_drag(strip, 100, 140)
    assert strip.seen[-1] == ("commit", 50.0, 70.0)


def test_plain_wheel_is_left_to_the_panel(strip):
    assert wheel(strip, 100, 120) is False
    assert strip.seen == []
    assert strip.window_range() == (40, 60)


def test_ctrl_wheel_zooms_around_the_pointer_and_commits_after_a_pause(strip, qtbot):
    assert wheel(strip, 100, 120, Qt.ControlModifier) is True
    wheel(strip, 100, 120, Qt.ControlModifier)
    lo, hi = strip.window_range()
    assert hi - lo == pytest.approx(20 * .64, rel=.01)
    assert (lo + hi) / 2 == pytest.approx(50, abs=.1)
    assert "commit" not in [row[0] for row in strip.seen]
    qtbot.waitUntil(lambda: strip.seen[-1][0] == "commit", timeout=NUDGE_SETTLE_MS * 10)
    assert [row[0] for row in strip.seen].count("commit") == 1


@pytest.mark.parametrize("key, expected", [
    (Qt.Key_Left, (38, 58)), (Qt.Key_Right, (42, 62)),
    (Qt.Key_PageUp, (20, 40)), (Qt.Key_PageDown, (60, 80)),
])
def test_keys_move_the_box(strip, key, expected):
    QApplication.sendEvent(strip, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))
    strip._finish_nudge()
    assert strip.seen[-1] == ("commit", *map(float, expected))


def test_double_click_asks_for_everything(strip):
    mouse(strip, QEvent.MouseButtonDblClick, 100)
    assert strip.seen == [("full",)]


def press_escape(widget):
    QApplication.sendEvent(widget, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))


@pytest.mark.parametrize("interrupt, ending", [
    (lambda s: s.hide(), "cancel"),
    (lambda s: s.set_mode("fft"), "cancel"),
    (lambda s: s.set_curve(None, None, "#336699", (0.0, 10.0)), "cancel"),
    (lambda s: QApplication.sendEvent(s, QFocusEvent(QEvent.FocusOut)), "cancel"),
    (press_escape, "undo"),
])
def test_an_interrupted_drag_commits_nothing(strip, interrupt, ending):
    """Only Esc asks for the state before the drag."""
    press_and_drag(strip, 100, 120, release=False)
    interrupt(strip)
    mouse(strip, QEvent.MouseMove, 130)
    mouse(strip, QEvent.MouseButtonRelease, 130)
    assert [row[0] for row in strip.seen] == ["drag", ending]


def test_projection_waits_for_the_users_own_drag(strip):
    press_and_drag(strip, 100, 120, release=False)
    strip.set_window(0, 5)
    assert strip.window_range() == (50.0, 70.0)
    mouse(strip, QEvent.MouseButtonRelease, 120)
    strip.set_window(0, 5)
    assert strip.window_range() == (0.0, 5.0)


def test_negative_time_and_exact_ends(strip):
    extent = (-3.123456789, 7.987654321)
    t = np.linspace(*extent, 50)
    strip.set_curve(t, t, "#336699", extent)
    strip.set_window(0, 2)
    press_and_drag(strip, strip._x(1), -400)
    assert strip.seen[-1][1] == extent[0]
    press_and_drag(strip, strip._x(-2.1), 4000)
    assert strip.seen[-1][2] == extent[1]


def test_a_tiny_window_can_still_be_seen_and_grabbed(strip):
    strip.set_window(60, 60.001)
    assert strip._window_rect().width() == MIN_WINDOW_PX
    press_and_drag(strip, 120, 130)
    lo, hi = strip.seen[-1][1:]
    assert hi - lo == pytest.approx(.001, rel=.01)
    assert lo == pytest.approx(65, abs=.01)


@pytest.mark.parametrize("values", [
    np.zeros(5), np.full(5, np.nan), np.array([1, np.nan, 2, np.nan, 3.0]),
])
def test_flat_empty_and_broken_curves_paint(strip, values):
    strip.set_curve(np.arange(5.0), values, "#336699", (0.0, 4.0))
    assert not strip.grab().isNull()


def test_a_recorded_gap_is_not_bridged(strip):
    y = np.array([1.0, 2.0, np.nan, 2.0, 1.0])
    strip.set_curve(np.arange(5.0), y, "#336699", (0.0, 4.0))
    assert len(strip._polylines()) == 2


def test_moving_the_box_does_not_redraw_the_curve(strip, monkeypatch):
    drawn = []
    real = strip._polylines
    monkeypatch.setattr(strip, "_polylines", lambda: (drawn.append(1), real())[1])
    strip._backdrop_key = None
    images = []
    for lo in range(0, 60, 10):
        strip.set_window(lo, lo + 20)
        images.append(strip.grab().toImage())
    assert len(drawn) == 1
    assert images[0] != images[1]
    # What does change the picture is drawn again.
    strip.set_plotted((20.0, 80.0))
    strip.grab()
    strip.set_curve(strip._t, strip._y * 2, "#993333", (0.0, 120.0))
    strip.grab()
    strip.resize(WIDTH - 20, strip.height())
    strip.grab()
    assert len(drawn) == 4


def test_without_data_every_gesture_is_inert(strip):
    strip.set_curve(None, None, "#336699", None)
    press_and_drag(strip, 100, 160)
    wheel(strip, 100, 120, Qt.ControlModifier)
    mouse(strip, QEvent.MouseButtonDblClick, 100)
    assert strip.seen == []


def test_caption_names_the_curve_and_flags_an_undrawn_part(qtbot):
    panel = TimeOverview()
    qtbot.addWidget(panel)
    panel.resize(WIDTH, panel.sizeHint().height())
    panel.show()
    panel.set_choices([("a", "方向盘扭矩", "f · 方向盘扭矩"), ("b", "转角", "f · 转角")], "a")
    panel.set_curve(np.arange(3.0), np.arange(3.0), "#336699", (0.0, 120.0))
    panel.set_window(10, 20)
    assert "方向盘扭矩" in panel.name.text()
    assert panel.span.text() == "10 / 120 s"
    panel.set_plotted((10, 20))
    panel.set_window(30, 40)
    assert "未绘图" in panel.span.text()
    chosen = []
    panel.curve_chosen.connect(chosen.append)
    panel._menu.aboutToShow.emit()
    panel._menu.aboutToShow.emit()
    panel._menu.actions()[1].trigger()
    assert chosen == ["b"]


@pytest.fixture
def ends_panel(qtbot):
    """The caption as it is while 开始/结束 are hidden."""
    panel = TimeOverview()
    qtbot.addWidget(panel)
    panel.resize(250, panel.sizeHint().height())
    panel.show()
    panel.set_endpoints_shown(True)

    def show(label, extent, window):
        panel.set_choices([("a", label, f"file · {label}")], "a")
        panel.set_curve(np.linspace(*extent, 5), np.arange(5.0), "#336699", extent)
        panel.set_window(*window)
        QApplication.processEvents()
        return panel

    return show


def test_long_timestamps_show_the_length_and_keep_the_name(ends_panel):
    panel = ends_panel("EPS_Motor_Torque_Request", (1700000001.0, 1700000001.001),
                       (1700000001.0001, 1700000001.0009))
    assert panel.span.text() == "0.0008 / 0.001 s"
    assert panel.span.width() >= panel.span.sizeHint().width()
    assert len(panel.name.text().strip()) > 4
    tip = panel.span.toolTip()
    assert "1700000001.0001 s" in tip and "1700000001.0009 s" in tip
    assert "EPS_Motor_Torque_Request" in panel.name.toolTip()


def test_ends_that_fit_are_spelled_out_and_repeated_in_full(ends_panel):
    panel = ends_panel("方向盘扭矩", (0.0, 120.0), (40.123456, 60.5))
    assert panel.span.text() == "40.1 – 60.5 s"
    assert "方向盘扭矩" in panel.name.text()
    assert "40.123456 s" in panel.span.toolTip()
    assert "60.5 s" in panel.span.toolTip()


def test_ends_come_and_go_with_the_width(ends_panel):
    panel = ends_panel("torque", (0.0, 3600.0), (1000.0, 1000.5))
    forms = {}
    for width in (250, 420, 250):
        panel.resize(width, panel.height())
        QApplication.processEvents()
        assert panel.span.width() >= panel.span.sizeHint().width()
        forms.setdefault(width, set()).add(panel.span.text())
    assert forms == {250: {"0.5 / 3600 s"}, 420: {"1000.000 – 1000.500 s"}}


@pytest.mark.parametrize("width", range(150, 330, 12))
@pytest.mark.parametrize("grab, stops", [
    (50, (20, 5, 60, 100, 149, 30)),       # move across 9.9, 99 and 100 s
    (None, (52, 50.5, 90, 51, 70, 50.4)),  # stretch and shrink the right end
])
def test_a_drag_never_flips_between_the_two_forms(ends_panel, width, grab, stops):
    panel = ends_panel("Motor_Torque_Request", (0.0, 150.0), (45.0, 55.0))
    panel.resize(width, panel.height())
    QApplication.processEvents()
    strip = panel.strip
    mouse(strip, QEvent.MouseButtonPress, strip._x(grab) if grab else strip._x(55) + 1)
    forms, names = [], set()
    for t in stops:
        mouse(strip, QEvent.MouseMove, strip._x(t))
        forms.append("–" in panel.span.text())
        names.add(panel.name.text())
    # A longer or shorter box may drop the ends once, never bring them back.
    assert forms == sorted(forms, reverse=True)
    if grab:
        assert len(set(forms)) == 1
        assert len(names) == 1


def test_stretching_to_the_whole_recording_and_back_keeps_the_ends(ends_panel):
    panel = ends_panel("torque", (0.0, 150.0), (0.0, 100.0))
    strip = panel.strip
    mouse(strip, QEvent.MouseButtonPress, strip._x(100))
    for t in (149, 160, 120, 160):
        mouse(strip, QEvent.MouseMove, strip._x(t))
        assert "–" in panel.span.text()
    mouse(strip, QEvent.MouseButtonRelease, strip._x(160))
    panel.set_window(*strip.window_range())
    assert panel.span.text() == "150 / 150 s"
