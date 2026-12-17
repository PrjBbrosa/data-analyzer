"""Exercise Qt tool delivery after changing the time subplot viewport."""

import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtWidgets import QMenu

from tests.ui.test_pinned_cursor_geometry import _tether_points_in_canvas
from tests.ui.test_pinned_cursor_interaction import _axis_label_for, _records, _send_mouse
from tests.ui.test_time_channel_drop import _channel_mime, _drop_on
from tests.ui.test_time_subplot_cursor_scope import _keys, _rows, _scrolling_stack


@pytest.fixture
def scrolled(qapp, qtbot):
    stack, canvas = _scrolling_stack(qapp, qtbot, _rows(16), mode="off")
    bar = canvas._subplot_viewport.bar
    bar.setValue(bar.maximum() // 2)
    qapp.processEvents()
    return stack, canvas


def _point(canvas, row):
    vb = canvas.axes_list[row].view_box
    pos = canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(.5, 10 * (row + 1) + .5)))
    assert canvas.subplot_cursor_host_rect().contains(pos)
    return pos


@pytest.mark.parametrize("zoom", [False, True])
def test_pan_and_rect_zoom_only_change_target_y(scrolled, qapp, zoom):
    _, canvas = scrolled
    toolbar = canvas._mouse_mode_controller
    if zoom:
        toolbar.set_zoom_mode()
    else:
        toolbar.set_pan_mode()
    vp = canvas._glw.viewport()
    pos = _point(canvas, 8)
    before = [h.get_ylim() for h in canvas.axes_list]
    start, end = pos - QPoint(76, 16), pos + QPoint(76, 16)
    _send_mouse(vp, QEvent.MouseButtonPress, start)
    _send_mouse(vp, QEvent.MouseMove, pos, button=Qt.NoButton)
    _send_mouse(vp, QEvent.MouseMove, end, button=Qt.NoButton)
    _send_mouse(vp, QEvent.MouseButtonRelease, end)
    qapp.processEvents()
    after = [h.get_ylim() for h in canvas.axes_list]
    assert [i for i, pair in enumerate(after) if pair != pytest.approx(before[i])] == [8]
    span = after[8][1] - after[8][0]
    old_span = before[8][1] - before[8][0]
    if zoom:
        assert span < old_span
    else:
        assert span == pytest.approx(old_span)


def test_annotation_right_click_does_not_delete_a_scrolled_away_row(scrolled, qtbot):
    _, canvas = scrolled
    vp = canvas._glw.viewport()
    canvas.set_remark_enabled(True)
    remarks = canvas._annotations.remarks
    qtbot.mouseClick(vp, Qt.LeftButton, pos=_point(canvas, 8))
    assert [r["vb"] for r in remarks] == [canvas.axes_list[8].view_box]
    bar = canvas._subplot_viewport.bar
    bar.setValue(bar.maximum())
    target = _point(canvas, 15)
    qtbot.mouseClick(vp, Qt.RightButton, pos=target)
    assert len(remarks) == 1
    qtbot.mouseClick(vp, Qt.LeftButton, pos=target)
    assert remarks[-1]["vb"] is canvas.axes_list[15].view_box
    qtbot.mouseClick(vp, Qt.RightButton, pos=target)
    assert [r["vb"] for r in remarks] == [canvas.axes_list[8].view_box]


def test_context_menu_and_channel_drop_follow_visible_plot_and_fixed_axis(
    scrolled, qapp, qtbot, monkeypatch,
):
    stack, canvas = scrolled
    vp = canvas._glw.viewport()
    hit_boxes = []
    drops = []
    monkeypatch.setattr(QMenu, "popup", lambda *args: None)
    monkeypatch.setattr(canvas, "_redesign_context_menu_for_viewbox",
                        lambda vb, menu: hit_boxes.append(vb))
    stack.channel_drop_requested.connect(lambda c, key, zone: drops.append((c, key, zone)))
    plot = _point(canvas, 8)
    axis = canvas.subplot_axis_rect().center()
    for point in (plot, axis):
        qtbot.mouseClick(vp, Qt.RightButton, pos=point)
        _, drop = _drop_on(qapp, vp, _channel_mime("fa", "Speed"), point)
        assert drop.isAccepted()
    # The fixed axis belongs to the last row, never to the row behind it.
    assert hit_boxes == [canvas.axes_list[8].view_box, canvas.axes_list[-1].view_box]
    assert drops == [(canvas, ("fa", "Speed"), zone) for zone in ("plot", "xaxis")]


def test_cursor_snaps_on_actual_mouse_move_after_scroll(scrolled, qtbot):
    stack, canvas = scrolled
    stack.set_cursor_mode_for_canvas(canvas, "single")
    vp = canvas._glw.viewport()
    bar = canvas._subplot_viewport.bar
    for row, offset in ((8, bar.value()), (15, bar.maximum())):
        bar.setValue(offset)
        _send_mouse(vp, QEvent.MouseMove, _point(canvas, row) + QPoint(2, 0),
                    button=Qt.NoButton, buttons=Qt.NoButton)
        qtbot.waitUntil(lambda: canvas._cursor._keyboard.reference_key == _keys(canvas)[row])
        assert canvas._cursor._keyboard.hover_x == pytest.approx(.5)


def _pin_single(stack, canvas, qapp):
    controller = stack._pinned_cursors
    stack.set_cursor_mode_for_canvas(canvas, "single")
    controller._pin_single(controller._owner(canvas), canvas, "time", None, x=.4)
    qapp.processEvents()
    controller.flush_layout(canvas)
    original, = _records(stack)
    return original


def test_pin_label_stays_above_fixed_axis(scrolled, qapp):
    stack, canvas = scrolled
    original = _pin_single(stack, canvas, qapp)
    label = _axis_label_for(stack, canvas, original.record_id, "x")
    label_rect = label.geometry().translated(-canvas.mapTo(stack, QPoint()))
    assert canvas.subplot_cursor_host_rect().contains(label_rect)


def test_pin_drag_uses_visible_row(scrolled, qtbot, qapp):
    stack, canvas = scrolled
    original = _pin_single(stack, canvas, qapp)
    # Expose just the top 16 px of a row. Its center is behind the fixed
    # axis, and the very last data row is entirely off screen.
    bar = canvas._subplot_viewport.bar
    handle = canvas.axes_list[10]
    bar.setValue(round(handle.view_box.sceneBoundingRect().top()) - bar.pageStep() + 16)
    mapped = canvas._pinned_overlay.bottom_axis_viewport_pos_for_physical(original.x)
    assert canvas.subplot_cursor_host_rect().contains(mapped)
    assert canvas._axis_handle_at_scene_pos(canvas._glw.mapToScene(mapped)) is handle
    label = _axis_label_for(stack, canvas, original.record_id, "x")
    start = label.rect().center()
    qtbot.mousePress(label, Qt.LeftButton, pos=start)
    qtbot.mouseRelease(label, Qt.LeftButton, pos=start + QPoint(100, 0))
    qapp.processEvents()
    moved, = _records(stack)
    assert moved.x > original.x
    assert not moved.panel_expanded


def test_pin_tether_remains_with_panel_during_partial_row_scroll(scrolled, qapp):
    stack, canvas = scrolled
    original = _pin_single(stack, canvas, qapp)
    controller = stack._pinned_cursors
    controller.toggle_record_panel(canvas, original.record_id)
    qapp.processEvents()
    controller.flush_layout(canvas)
    records = _records(stack)
    before = _tether_points_in_canvas(canvas)
    assert before
    bar = canvas._subplot_viewport.bar
    bar.setValue(bar.value() + 20)
    assert _tether_points_in_canvas(canvas) == before
    assert _records(stack) == records
