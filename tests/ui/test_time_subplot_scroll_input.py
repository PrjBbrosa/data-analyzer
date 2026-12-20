"""Time-domain wheel navigation and the per-channel Y-axis hit area."""

from math import floor

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent, QWheelEvent
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QWidget

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG


def _canvas(parent):
    canvas = TimeDomainCanvasPG(parent)
    canvas._subplot_viewport.enabled = True
    parent.layout().addWidget(canvas)
    return canvas


def _plot(canvas):
    t = np.linspace(0.0, 4.0, 201)
    canvas.plot_channels([
        (f"row {i}", True, t, np.sin(t) + i, "#357ac4", "V", "source")
        for i in range(14)
    ], mode="subplot")
    QApplication.processEvents()
    bar = canvas._subplot_viewport.bar
    assert bar.isVisible() and bar.maximum() > 0
    return bar


@pytest.fixture
def pane(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(860, 510)
    QHBoxLayout(window)
    canvas = _canvas(window)
    window.show()
    window.activateWindow()
    QApplication.processEvents()
    yield canvas, _plot(canvas)


def _wheel(widget, *, pos=None, angle=0, pixels=0, horizontal=0,
           phase=Qt.NoScrollPhase, modifiers=Qt.NoModifier, buttons=Qt.NoButton):
    local = pos if pos is not None else widget.rect().center()
    event = QWheelEvent(
        QPointF(local), QPointF(widget.mapToGlobal(local)),
        QPoint(horizontal, pixels), QPoint(0, angle),
        buttons, modifiers, phase, False,
    )
    QApplication.sendEvent(widget, event)


def _plot_pos(canvas, index=1):
    center = canvas.axes_list[index].view_box.sceneBoundingRect().center()
    pos = canvas._glw.mapFromScene(center)
    assert canvas._glw.viewport().rect().contains(pos)
    return pos


def _bounds(canvas):
    return [(h.get_xlim(), h.get_ylim()) for h in canvas.axes_list]


def test_rail_signed_fractional_and_guarded_input(pane):
    canvas, bar = pane
    bounds = _bounds(canvas)
    assert bar.width() == 14
    for x in (0, 13):
        _wheel(bar, pos=QPoint(x, 20), angle=-120)
    assert bar.value() == 2 * bar.singleStep()
    _wheel(bar, angle=120)
    assert bar.value() == bar.singleStep()
    _wheel(bar, pixels=-17)
    assert bar.value() == bar.singleStep() + 17
    _wheel(bar, pixels=17)
    for _ in range(120):
        _wheel(bar, angle=-1)
    assert bar.value() == 2 * bar.singleStep()
    for kwargs in (
        {"horizontal": 20}, {"angle": 0},
        {"angle": 120, "modifiers": Qt.ShiftModifier},
        {"pixels": -25, "modifiers": Qt.ControlModifier},
        {"pixels": -25, "buttons": Qt.LeftButton},
    ):
        _wheel(bar, **kwargs)
    assert bar.value() == 2 * bar.singleStep()
    for edge, delta in ((0, 120), (bar.maximum(), -120)):
        bar.setValue(edge)
        _wheel(bar, angle=delta)
        assert bar.value() == edge
    assert _bounds(canvas) == bounds


def _axis_pos(canvas, index, inset=None):
    axis = canvas.axes_list[index].y_axis_item()
    rect = axis.mapRectToScene(axis.rect())
    point = rect.center()
    if inset is not None:
        point.setX(rect.right() + inset if axis.orientation == "left" else rect.left() - inset)
    return canvas._glw.mapFromScene(point)


def _zone_edge_pos(canvas, index, *, inside):
    """The last whole pixel inside the Y-axis hot zone, or the first outside.

    The axis column width follows the font and is usually fractional, so a
    fixed offset of 8 px can round to either side of the boundary.
    """
    axis = canvas.axes_list[index].y_axis_item()
    assert axis.orientation == "left"
    limit = axis.mapRectToScene(axis.rect()).right() + 8
    pos = _axis_pos(canvas, index)
    pos.setX(floor(limit) if inside else floor(limit) + 1)
    x = canvas._glw.mapToScene(pos).x()
    assert (limit - 1 < x <= limit) if inside else (limit < x <= limit + 1)
    return pos


def test_plot_and_gutter_wheel_target_visible_row_after_scroll(pane):
    canvas, bar = pane
    bar.setValue(round(2 * canvas._subplot_viewport.row_height))
    initial = bar.value()
    vp = canvas._glw.viewport()
    target = canvas.axes_list[3]
    before = _bounds(canvas)
    pos = _plot_pos(canvas, 3)
    _wheel(vp, pos=_zone_edge_pos(canvas, 3, inside=True), angle=120)
    lo, hi = before[3][1]
    assert target.get_ylim() == pytest.approx(np.array([lo, hi]) - .1 * (hi - lo))
    new = _bounds(canvas)
    assert new[:3] + new[4:] == before[:3] + before[4:]
    gutter = _axis_pos(canvas, 3)
    _wheel(vp, pos=gutter, pixels=-12)
    assert target.get_ylim() == pytest.approx((lo, hi))
    _wheel(vp, pos=pos, angle=120, modifiers=Qt.ShiftModifier)
    after = _bounds(canvas)
    assert after[3][1][1] - after[3][1][0] < hi - lo
    assert after[3][0] == before[3][0]
    _wheel(vp, pos=pos, angle=120, modifiers=Qt.ControlModifier)
    assert target.get_xlim() != before[3][0]
    assert all(h.get_xlim() == target.get_xlim() for h in canvas.axes_list)
    assert bar.value() == initial


def test_momentum_stays_with_starting_surface_and_end_releases(pane):
    canvas, bar = pane
    vp = canvas._glw.viewport()
    bounds = _bounds(canvas)
    pos = _plot_pos(canvas)
    _wheel(bar, phase=Qt.ScrollBegin)
    _wheel(bar, pixels=-10, phase=Qt.ScrollUpdate)
    _wheel(vp, pos=pos, pixels=-15, phase=Qt.ScrollMomentum)
    _wheel(vp, pos=pos, phase=Qt.ScrollEnd)
    assert bar.value() == 25
    assert _bounds(canvas) == bounds
    _wheel(vp, pos=_axis_pos(canvas, 1), phase=Qt.ScrollBegin)
    _wheel(bar, pixels=9, phase=Qt.ScrollMomentum)
    _wheel(bar, phase=Qt.ScrollEnd)
    assert bar.value() == 25
    assert canvas.axes_list[1].get_ylim() != bounds[1][1]
    after = _bounds(canvas)
    _wheel(vp, pos=pos, pixels=-10, phase=Qt.ScrollBegin)
    _wheel(vp, pos=_axis_pos(canvas, 1), pixels=-10, phase=Qt.ScrollMomentum)
    assert bar.value() == 45
    assert _bounds(canvas) == after
    QApplication.sendEvent(canvas, QEvent(QEvent.WindowDeactivate))
    _wheel(vp, pos=_axis_pos(canvas, 1), pixels=-10)
    assert bar.value() == 45
    assert _bounds(canvas) != after


def test_drag_on_thumb_and_track_click_leave_data_ranges_untouched(pane, qtbot):
    canvas, bar = pane
    bounds = _bounds(canvas)
    origin = bar._slider_rect().center()
    qtbot.mousePress(bar, Qt.LeftButton, pos=origin)
    assert bar.isSliderDown()
    _wheel(bar, angle=-120, buttons=Qt.LeftButton)
    assert bar.value() == 0
    dest = origin + QPoint(0, bar.height() // 3)
    move = QMouseEvent(QEvent.MouseMove, QPointF(dest), Qt.NoButton,
                       Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(bar, move)
    qtbot.mouseRelease(bar, Qt.LeftButton, pos=dest)
    assert not bar.isSliderDown()
    assert bar.value() > 0
    previous = bar.value()
    qtbot.mouseClick(bar, Qt.LeftButton, pos=QPoint(6, 1))
    assert bar.value() < previous
    assert _bounds(canvas) == bounds


def test_page_keys_target_only_focused_pane_and_keep_one_row(pane, qtbot):
    canvas, bar = pane
    window = canvas.parentWidget()
    second = _canvas(window)
    editor = QLineEdit(window)
    window.layout().addWidget(editor)
    editor.setFixedWidth(70)
    second_bar = _plot(second)
    before = _bounds(canvas)
    canvas.setFocus()
    qtbot.keyClick(canvas, Qt.Key_PageDown)
    expected = round(bar.pageStep() - canvas._subplot_viewport.row_height)
    assert bar.value() == expected
    assert second_bar.value() == 0
    second._glw.setFocus()
    qtbot.keyClick(second._glw, Qt.Key_PageDown)
    assert second_bar.value() > 0
    assert bar.value() == expected
    editor.setFocus()
    qtbot.keyClick(editor, Qt.Key_PageDown)
    assert bar.value() == expected
    canvas.setFocus()
    qtbot.keyClick(canvas, Qt.Key_PageUp)
    assert bar.value() == 0
    assert _bounds(canvas) == before


def test_hovered_pane_scrolls_independently_of_keyboard_focus(pane):
    canvas, bar = pane
    second = _canvas(canvas.parentWidget())
    peer = _plot(second)
    canvas.setFocus()
    before = _bounds(canvas), _bounds(second)
    _wheel(second._glw.viewport(), pos=_plot_pos(second), angle=-120)
    assert peer.value() == peer.singleStep()
    assert bar.value() == 0
    assert (_bounds(canvas), _bounds(second)) == before


def test_clipped_row_axis_hit_stops_at_the_row_edge(pane):
    canvas, bar = pane
    vp = canvas._glw.viewport()
    axis = canvas.axes_list[2].y_axis_item()
    rect = axis.mapRectToScene(axis.rect())
    bar.setValue(round(rect.bottom()) - 10)
    pos = canvas._glw.mapFromScene(rect.bottomLeft()) + QPoint(10, -4)
    before = _bounds(canvas)
    _wheel(vp, pos=pos, angle=120)
    after = _bounds(canvas)
    assert after[2][1] != before[2][1]
    assert after[:2] + after[3:] == before[:2] + before[3:]
    value = bar.value()
    _wheel(vp, pos=pos + QPoint(0, 6), angle=-120)
    assert _bounds(canvas) == after
    assert bar.value() == value + bar.singleStep()


def test_fixed_x_band_never_hits_offscreen_y_or_scrolls_while_zooming(pane):
    canvas, bar = pane
    vp = canvas._glw.viewport()
    for offset in (0, bar.maximum() // 2, bar.maximum()):
        bar.setValue(offset)
        pos = canvas.subplot_axis_rect().center()
        assert vp.rect().contains(pos)
        before = _bounds(canvas)
        _wheel(vp, pos=pos, angle=-120)
        _wheel(vp, pos=pos, pixels=16, modifiers=Qt.ShiftModifier)
        _wheel(vp, pos=pos, horizontal=18)
        _wheel(vp, pos=vp.rect().center(), horizontal=18)
        assert _bounds(canvas) == before
        _wheel(vp, pos=pos, pixels=9, modifiers=Qt.ControlModifier)
        after = _bounds(canvas)
        left, right = before[0][0]
        assert left < after[0][0][0] < after[0][0][1] < right
        assert all(bounds[0] == after[0][0] for bounds in after)
        assert [b[1] for b in after] == [b[1] for b in before]
        assert bar.value() == offset


def test_thumb_pixels_widen_in_place_and_drag_tip_stays_beside_plot(
    pane, qtbot, monkeypatch,
):
    from PyQt5.QtWidgets import QToolTip

    _canvas, bar = pane
    tips = []
    monkeypatch.setattr(QToolTip, "showText", lambda point, label, widget: tips.append((point, label)))

    def ink_width():
        image = bar.grab().toImage()
        y = round(bar._slider_rect().center().y() * image.devicePixelRatio())
        bg = image.pixelColor(0, y)
        count = sum(image.pixelColor(i, y) != bg for i in range(image.width()))
        return count / image.devicePixelRatio()

    bar.setAttribute(Qt.WA_UnderMouse, False)
    assert ink_width() == 5
    bar.setAttribute(Qt.WA_UnderMouse, True)
    assert ink_width() == 8
    y = bar._slider_rect().center().y()
    qtbot.mousePress(bar, Qt.LeftButton, pos=QPoint(0, y))
    assert bar.isSliderDown()
    QApplication.sendEvent(bar, QMouseEvent(
        QEvent.MouseMove, QPointF(-40, y + 60),
        Qt.NoButton, Qt.LeftButton, Qt.NoModifier,
    ))
    qtbot.mouseRelease(bar, Qt.LeftButton, pos=QPoint(0, y + 60))
    assert len(tips) == 2
    assert tips[-1][0].x() >= bar.mapToGlobal(QPoint(bar.width(), 0)).x()
    assert "行" in tips[-1][1]


def test_unphased_wheel_timeout_releases_plot_legend_and_rail(pane, monkeypatch):
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas import time_wheel

    canvas, bar = pane
    now = 100.0
    monkeypatch.setattr(time_wheel, "time", SimpleNamespace(monotonic=lambda: now))
    vp = canvas._glw.viewport()
    before = _bounds(canvas)
    _wheel(bar, pixels=-8)
    pos = canvas._glw.mapFromScene(canvas._inside_label_items[1].sceneBoundingRect().center())
    now += .04
    _wheel(vp, pos=pos, pixels=-8)
    assert bar.value() == 16
    assert _bounds(canvas) == before
    now += .17
    _wheel(vp, pos=pos, angle=120)
    assert _bounds(canvas) == before
    assert bar.value() == 0


def test_scroll_started_on_fixed_band_does_not_transfer_to_plot(pane):
    canvas, bar = pane
    vp = canvas._glw.viewport()
    bounds = _bounds(canvas)
    _wheel(vp, pos=canvas.subplot_axis_rect().center(), phase=Qt.ScrollBegin)
    _wheel(vp, pos=_plot_pos(canvas), pixels=-12, phase=Qt.ScrollUpdate)
    _wheel(bar, pixels=-9, phase=Qt.ScrollMomentum)
    _wheel(bar, phase=Qt.ScrollEnd)
    assert _bounds(canvas) == bounds
    assert bar.value() == 0


def test_plot_wheel_browses_without_focus_and_never_hands_off_at_edges(pane, qtbot):
    canvas, bar = pane
    editor = QLineEdit(canvas.parentWidget())
    canvas.parentWidget().layout().addWidget(editor)
    editor.setFixedWidth(70)
    editor.setFocus()
    QApplication.processEvents()
    vp = canvas._glw.viewport()
    pos = _plot_pos(canvas)
    before = _bounds(canvas)
    _wheel(vp, pos=pos, angle=-120, buttons=Qt.LeftButton)
    _wheel(vp, pos=pos, horizontal=20)
    assert bar.value() == 0
    _wheel(vp, pos=pos, angle=-120)
    assert bar.value() == bar.singleStep()
    _wheel(vp, pos=pos, angle=120)
    _wheel(vp, pos=pos, angle=120)
    assert bar.value() == 0
    bar.setValue(bar.maximum())
    _wheel(vp, pos=pos, angle=-120)
    assert bar.value() == bar.maximum()
    assert _bounds(canvas) == before
    qtbot.keyClick(editor, Qt.Key_Space)
    assert editor.text() == " "


def test_notches_switch_immediately_between_band_browse_and_zoom(pane):
    canvas, bar = pane
    vp = canvas._glw.viewport()
    before = _bounds(canvas)
    _wheel(vp, pos=_zone_edge_pos(canvas, 1, inside=False), angle=-120)
    assert bar.value() == bar.singleStep()
    assert _bounds(canvas) == before
    _wheel(vp, pos=_zone_edge_pos(canvas, 1, inside=True), angle=120)
    panned = _bounds(canvas)
    assert panned[1][1] != before[1][1]
    assert bar.value() == bar.singleStep()
    pos = _plot_pos(canvas)
    _wheel(vp, pos=pos, angle=120, modifiers=Qt.ShiftModifier)
    assert _bounds(canvas)[1][1] != panned[1][1]
    _wheel(vp, pos=pos, angle=120, modifiers=Qt.ControlModifier)
    zoomed = _bounds(canvas)
    assert zoomed[1][0] != panned[1][0]
    _wheel(vp, pos=pos, angle=-120)
    assert bar.value() == 2 * bar.singleStep()
    assert _bounds(canvas) == zoomed


def test_pixel_tail_without_phases_expires(pane, monkeypatch):
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas import time_wheel

    now = 100.0
    monkeypatch.setattr(time_wheel, "time", SimpleNamespace(monotonic=lambda: now))
    canvas, bar = pane
    vp = canvas._glw.viewport()
    before = _bounds(canvas)
    _wheel(vp, pixels=-15)
    now += .04
    _wheel(vp, pos=_axis_pos(canvas, 1), pixels=-10)
    assert bar.value() == 25
    assert _bounds(canvas) == before
    now += .17
    _wheel(vp, pos=_axis_pos(canvas, 1), pixels=-10)
    assert bar.value() == 25
    assert _bounds(canvas) != before


@pytest.mark.parametrize("mode", ["overlay", "subplot"])
def test_no_scrollbar_only_axis_wheel_pans_one_channel(pane, mode):
    canvas, bar = pane
    t = np.linspace(0, 2, 101)
    canvas.plot_channels([
        (f"signal {i}", True, t, np.sin(t) + i, "#357ac4", "V", "source")
        for i in range(2)
    ], mode=mode)
    QApplication.processEvents()
    assert not bar.isVisible()
    vp = canvas._glw.viewport()
    before = _bounds(canvas)
    _wheel(vp, pos=_plot_pos(canvas, 0), angle=120)
    assert _bounds(canvas) == before
    for i in range(2):
        before = _bounds(canvas)
        _wheel(vp, pos=_axis_pos(canvas, i, 6), angle=120)
        after = _bounds(canvas)
        assert after[i][1] != before[i][1]
        assert after[i][0] == before[i][0]
        assert after[1 - i] == before[1 - i]
    assert bar.value() == 0


def test_remark_rail_locates_visible_source_and_updates_on_removal(pane, qtbot, monkeypatch):
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QToolTip

    canvas, bar = pane
    canvas.restore_remarks([
        {"source": ["source", "row 12"], "x": x, "y": np.sin(x) + 12}
        for x in (2., 1.)
    ])
    assert len(canvas._annotations.remarks) == 2
    points = bar.remark_points()
    assert len(points) == 2
    pos, marks = points[0]
    assert marks[0]["data_x"] == 1
    image = bar.grab().toImage()
    assert image.pixelColor(pos * image.devicePixelRatio()) == QColor("#357ac4")
    tips = []
    monkeypatch.setattr(QToolTip, "showText", lambda pt, msg, widget: tips.append(msg))
    from PyQt5.QtGui import QHelpEvent
    QApplication.sendEvent(bar, QHelpEvent(QEvent.ToolTip, pos, bar.mapToGlobal(pos)))
    assert "row 12" in tips[-1] and "V" in tips[-1]
    qtbot.mouseClick(bar, Qt.LeftButton, pos=pos)
    assert bar.value() > 0
    assert 12 in canvas._subplot_viewport._active
    assert canvas._subplot_viewport._outline.isVisible()
    canvas.clear_remarks()
    assert not bar.remark_points()


def test_rail_overflow_merges_without_stealing_thumb_drag(pane, qtbot):
    canvas, bar = pane
    canvas.restore_remarks([
        {"source": ["source", "row 1"], "x": x, "y": np.sin(x) + 1}
        for x in np.linspace(2., 1., 12)
    ])
    [(pos, marks)] = bar.remark_points()
    assert len(marks) == 12
    assert bar._over_slider(pos)
    assert not bar._marks_at(pos + QPoint(4, 0))
    qtbot.mousePress(bar, Qt.LeftButton, pos=pos)
    assert bar.isSliderDown()
    end = pos + QPoint(0, 60)
    QApplication.sendEvent(bar, QMouseEvent(
        QEvent.MouseMove, QPointF(end), Qt.NoButton, Qt.LeftButton, Qt.NoModifier,
    ))
    qtbot.mouseRelease(bar, Qt.LeftButton, pos=end)
    assert bar.value() > 0
    assert not canvas._subplot_viewport._outline.isVisible()


def test_rail_marks_follow_reordered_and_hidden_channels(pane):
    canvas, bar = pane
    t = np.linspace(0., 4., 201)
    rows = [(f"row {i}", True, t, np.sin(t) + i, "#357ac4", "V", "source")
            for i in range(14)]
    mark = {"source": ["source", "row 12"], "x": 1., "y": np.sin(1.) + 12}
    canvas.restore_remarks([mark])
    assert bar.remark_points()[0][0].y() > bar.height() / 2
    rows.reverse()
    canvas.plot_channels(rows, mode="subplot")
    canvas.restore_remarks([mark])
    assert bar.remark_points()[0][0].y() < bar.height() / 2
    rows[1] = (rows[1][0], False, *rows[1][2:])
    canvas.plot_channels(rows, mode="subplot")
    canvas.restore_remarks([mark])
    assert not bar.remark_points()


def test_dense_rail_prefers_nearest_center(pane, monkeypatch):
    canvas, bar = pane
    canvas.restore_remarks([{"source": ["source", f"row {i}"], "x": 1., "y": np.sin(1.) + i}
                            for i in (2, 3)])
    # Equivalent to 84 rows on a 240 px rail. Hit areas overlap by 3 pixels.
    one, two = bar.remark_points()
    a, b = QPoint(3, 7), QPoint(3, 10)
    monkeypatch.setattr(bar, "remark_points", lambda: [(a, one[1]), (b, two[1])])
    assert bar._marks_at(a) == one[1]
    assert bar._marks_at(b) == two[1]
    assert bar._marks_at(b - QPoint(0, 1)) == two[1]
    assert not bar._marks_at(b + QPoint(4, 0))


def test_dense_rail_aggregates_with_source_labels(pane, monkeypatch):
    from PyQt5.QtGui import QHelpEvent
    from PyQt5.QtWidgets import QToolTip

    canvas, bar = pane
    t = np.linspace(0.0, 4.0, 201)
    rows = [(f"row {i}", True, t, np.sin(t) + i, "#357ac4", "V", "source")
            for i in range(13)]
    rows.extend(("speed", True, t, np.sin(t), "#357ac4", "V", fid, {"axis_group": 1})
                for fid in ("f0", "f1"))
    canvas.plot_channels(rows, mode="subplot")
    bar.resize(14, 14 * 15)
    canvas.set_source_label_resolver({"f0": "Run A", "f1": "Run B"}.get)
    canvas.restore_remarks([{"source": [fid, "speed"], "x": x, "y": np.sin(x)}
                            for fid, x in (("f0", 1.), ("f1", 2.))])
    [(pos, marks)] = bar.remark_points()
    assert len(marks) == 2
    tips = []
    monkeypatch.setattr(QToolTip, "showText", lambda pt, msg, widget: tips.append(msg))
    QApplication.sendEvent(bar, QHelpEvent(QEvent.ToolTip, pos, bar.mapToGlobal(pos)))
    assert all(name in tips[-1] for name in ("Run A", "Run B"))
    assert tips[-1].count("speed") == 2
    assert "f0" not in tips[-1] and "f1" not in tips[-1]
