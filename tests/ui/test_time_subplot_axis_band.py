"""Mouse gestures on the fixed X-axis band match the ordinary bottom axis.

Tests parametrized over ``ROWS`` run the same assertions on a canvas whose rows
fit (the native axis) and on one that scrolls (the painted band).
"""

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QMenu, QWidget

from mf4_analyzer.ui import _axis_interaction
from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from tests.ui.test_pinned_cursor_interaction import _send_mouse

ROWS = pytest.mark.parametrize("rows", [3, 14])


@pytest.fixture
def window(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(860, 510)
    QHBoxLayout(window)
    window.show()
    return window


def _canvas(window, rows, scroll=.5):
    canvas = TimeDomainCanvasPG(window)
    canvas._subplot_viewport.enabled = True
    window.layout().addWidget(canvas)
    QApplication.processEvents()
    t = np.linspace(0.0, 4.0, 201)
    canvas.plot_channels([
        (f"row {i}", True, t, np.sin(t) + i, "#357ac4", "V", "source")
        for i in range(rows)
    ], mode="subplot")
    for i, handle in enumerate(canvas.axes_list):
        handle.set_ylim(i - 2.0, i + 2.0)  # Turn off the curve-driven Y refit.
    QApplication.processEvents()
    bar = canvas._subplot_viewport.bar
    assert bar.isVisible() is (rows > 3)
    bar.setValue(round(bar.maximum() * scroll))
    return canvas


def _axis_rect(canvas):
    band = canvas.subplot_axis_rect()
    if band is not None:
        return band
    axis = canvas.axes_list[-1].plot_item.getAxis("bottom")
    return canvas._glw.mapFromScene(axis.mapRectToScene(axis.rect())).boundingRect()


def _bounds(canvas):
    return [(h.get_xlim(), h.get_ylim()) for h in canvas.axes_list]


def _y(bounds):
    return [pair[1] for pair in bounds]


def _drag(canvas, start, end, button=Qt.LeftButton):
    vp = canvas._glw.viewport()
    _send_mouse(vp, QEvent.MouseMove, start, button=Qt.NoButton, buttons=Qt.NoButton)
    _send_mouse(vp, QEvent.MouseButtonPress, start, button=button)
    for step in (.5, 1):
        QTest.qWait(12)  # pyqtgraph drops moves above 100 Hz.
        _send_mouse(vp, QEvent.MouseMove, start + (end - start) * step,
                    button=Qt.NoButton, buttons=button)
    _send_mouse(vp, QEvent.MouseButtonRelease, end, button=button)


def _assert_panned(canvas, before, pixels):
    after = _bounds(canvas)
    lo, hi = before[0][0]
    shift = pixels * (hi - lo) / canvas.axes_list[-1].view_box.width()
    assert after[0][0] == pytest.approx((lo - shift, hi - shift))
    # A fractional row height can change the last bit of the linked view's
    # inverse transform. Keep the tolerance near floating-point precision.
    for x, _ in after:
        assert x == pytest.approx(after[0][0], abs=1e-14)
    assert _y(after) == _y(before)


@pytest.fixture
def dialogs(monkeypatch):
    opened = []

    def record(_parent, handle):
        opened.append(handle)
        return False

    monkeypatch.setattr(_axis_interaction, "edit_chart_options_dialog", record)
    return opened


@pytest.fixture
def menus(monkeypatch):
    boxes = []
    monkeypatch.setattr(QMenu, "popup", lambda *args: None)
    monkeypatch.setattr(TimeDomainCanvasPG, "_redesign_context_menu_for_viewbox",
                        lambda canvas, box, menu: boxes.append(box))
    return boxes


@ROWS
@pytest.mark.parametrize("button", [Qt.LeftButton, Qt.MiddleButton])
@pytest.mark.parametrize("scroll", [0, .5, 1])
def test_axis_drag_pans_shared_x_only(window, rows, button, scroll):
    canvas = _canvas(window, rows, scroll)
    offset = canvas._subplot_viewport.bar.value()
    rect = _axis_rect(canvas)
    for y in (rect.top() + 1, rect.center().y(), rect.bottom() - 1):
        before = _bounds(canvas)
        start = QPoint(rect.center().x(), y)
        _drag(canvas, start, start + QPoint(60, 0), button)
        _assert_panned(canvas, before, 60)
    assert canvas._subplot_viewport.bar.value() == offset


@ROWS
def test_axis_drag_stays_an_x_pan_after_leaving_the_axis(window, rows):
    canvas = _canvas(window, rows)
    start = _axis_rect(canvas).center()
    before = _bounds(canvas)
    _drag(canvas, start, start + QPoint(-80, -200))
    _assert_panned(canvas, before, -80)
    # The gesture is over. Moving on must not keep panning.
    before = _bounds(canvas)
    _send_mouse(canvas._glw.viewport(), QEvent.MouseMove, start + QPoint(50, -100),
                button=Qt.NoButton, buttons=Qt.NoButton)
    assert _bounds(canvas) == before


@ROWS
@pytest.mark.parametrize("mode", ["zoom", "single", "dual", "annotation"])
def test_axis_drag_pans_x_in_every_tool_mode(window, rows, mode):
    canvas = _canvas(window, rows)
    if mode == "zoom":
        for handle in canvas.axes_list:
            handle.view_box.setMouseMode(handle.view_box.RectMode)
    elif mode == "annotation":
        canvas.set_remark_enabled(True)
    else:
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(mode == "dual")
    start = _axis_rect(canvas).center()
    before = _bounds(canvas)
    _drag(canvas, start, start + QPoint(60, 0))
    _assert_panned(canvas, before, 60)
    assert canvas.remark_count() == 0
    assert canvas._cursor._ax is None


@ROWS
def test_axis_right_drag_scales_shared_x_only(window, rows, menus):
    canvas = _canvas(window, rows)
    start = _axis_rect(canvas).center()
    before = _bounds(canvas)
    _drag(canvas, start, start + QPoint(40, 20), Qt.RightButton)
    after = _bounds(canvas)
    assert after[0][0][1] - after[0][0][0] < before[0][0][1] - before[0][0][0]
    assert all(x == after[0][0] for x, _ in after)
    np.testing.assert_allclose(_y(after), _y(before), atol=1e-12)
    assert menus == []


@ROWS
def test_axis_double_click_opens_options_for_the_active_chart(window, rows, dialogs):
    canvas = _canvas(window, rows)
    vp = canvas._glw.viewport()
    pos = _axis_rect(canvas).center()
    before = _bounds(canvas)
    QTest.mouseDClick(vp, Qt.LeftButton, pos=pos)
    assert dialogs == [canvas._primary_xaxis_ax]
    canvas._chart_options_ax = canvas.axes_list[1]
    QTest.mouseDClick(vp, Qt.LeftButton, pos=pos)
    assert dialogs[1:] == [canvas.axes_list[1]]
    assert _bounds(canvas) == before


@ROWS
def test_axis_right_click_opens_the_menu_of_the_row_that_owns_the_axis(
    window, rows, menus, dialogs, monkeypatch,
):
    canvas = _canvas(window, rows)
    vp = canvas._glw.viewport()
    places = []
    monkeypatch.setattr(QMenu, "popup", lambda _menu, pos: places.append(pos))
    pos = _axis_rect(canvas).center()
    for press in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
        _send_mouse(vp, press, pos, button=Qt.RightButton)
        _send_mouse(vp, QEvent.MouseButtonRelease, pos, button=Qt.RightButton)
    assert menus == [canvas.axes_list[-1].view_box] * 2
    assert places == [vp.mapToGlobal(pos)] * 2
    assert dialogs == []


@ROWS
def test_corner_below_the_y_axes_only_answers_double_click(window, rows, dialogs, menus):
    canvas = _canvas(window, rows)
    vp = canvas._glw.viewport()
    rect = _axis_rect(canvas)
    pos = QPoint(rect.left() // 2, rect.center().y())
    before = _bounds(canvas)
    _drag(canvas, pos, pos + QPoint(60, -40))
    QTest.mouseClick(vp, Qt.RightButton, pos=pos)
    assert (_bounds(canvas), menus, dialogs) == (before, [], [])
    QTest.mouseDClick(vp, Qt.LeftButton, pos=pos)
    assert dialogs == [canvas._primary_xaxis_ax]


@ROWS
def test_axis_hover_and_click_leave_cursors_alone(window, rows):
    canvas = _canvas(window, rows)
    vp = canvas._glw.viewport()
    canvas.set_cursor_visible(True)
    canvas.set_dual_cursor_mode(False)
    pos = _axis_rect(canvas).center()
    _send_mouse(vp, QEvent.MouseMove, pos, button=Qt.NoButton, buttons=Qt.NoButton)
    assert canvas._cursor._keyboard.hover_x is None
    assert canvas._cursor._pending_hover is None
    canvas.set_dual_cursor_mode(True)
    QTest.mouseClick(vp, Qt.LeftButton, pos=pos)
    assert (canvas._cursor._ax, canvas._cursor._bx) == (None, None)


def _add_remark(canvas, row, x):
    box = canvas.axes_list[row].view_box
    y = float(np.sin(x) + row)
    canvas._annotations._add_remark(
        canvas._glw.mapFromScene(box.mapViewToScene(QPointF(x, y))))
    remark, = canvas._annotations.remarks
    assert remark["vb"] is box
    return remark


def test_band_never_reaches_a_remark_on_the_row_behind_it(window):
    canvas = _canvas(window, 14, 0)
    remark = _add_remark(canvas, 1, 2.0)
    text = remark["text"].textItem
    vp = canvas._glw.viewport()
    visible = canvas._glw.mapFromScene(text.sceneBoundingRect().center())
    # Shrink the window until the label is painted over by the band.
    band = canvas.subplot_axis_rect().center().y()
    window.resize(window.width(), window.height() - (band - visible.y()))
    QApplication.processEvents()
    scene_y = text.sceneBoundingRect().center().y()
    canvas._subplot_viewport.bar.setValue(
        round(scene_y - canvas.subplot_axis_rect().center().y()))
    behind = canvas._glw.mapFromScene(text.sceneBoundingRect().center())
    assert canvas.subplot_axis_rect().contains(behind)

    before, placed = _bounds(canvas), remark["text"].pos()
    _drag(canvas, behind, behind + QPoint(50, -30))
    assert remark["text"].pos() == placed
    _assert_panned(canvas, before, 50)
    canvas.set_remark_enabled(True)
    for button in (Qt.LeftButton, Qt.RightButton):
        QTest.mouseClick(vp, button, pos=behind)
    assert canvas._annotations.remarks == [remark]


def test_press_in_the_band_ignores_the_label_hovered_just_before(window):
    canvas = _canvas(window, 14, 0)
    remark = _add_remark(canvas, 1, 2.0)
    label = canvas._glw.mapFromScene(remark["text"].textItem.sceneBoundingRect().center())
    _send_mouse(canvas._glw.viewport(), QEvent.MouseMove, label,
                button=Qt.NoButton, buttons=Qt.NoButton)
    before, placed = _bounds(canvas), remark["text"].pos()
    start = canvas.subplot_axis_rect().center()
    _drag(canvas, start, start + QPoint(50, 0))
    assert remark["text"].pos() == placed
    _assert_panned(canvas, before, 50)


def test_drag_from_the_plot_into_the_band_keeps_its_row(window):
    canvas = _canvas(window, 14)
    row = canvas._subplot_viewport._active[-1]
    start = canvas._glw.mapFromScene(
        canvas.axes_list[row].view_box.sceneBoundingRect().center())
    end = canvas.subplot_axis_rect().center()
    end.setX(start.x() + 40)
    before = _bounds(canvas)
    _drag(canvas, start, end)
    after = _bounds(canvas)
    assert after[0][0] != before[0][0]
    assert [i for i in range(14) if after[i][1] != before[i][1]] == [row]


def test_second_button_over_the_band_does_not_join_a_plot_drag(window, menus):
    canvas = _canvas(window, 14)
    vp = canvas._glw.viewport()
    start = canvas.subplot_cursor_host_rect().center()
    band = canvas.subplot_axis_rect().center()
    both = Qt.LeftButton | Qt.RightButton
    _send_mouse(vp, QEvent.MouseButtonPress, start)
    _send_mouse(vp, QEvent.MouseMove, band, button=Qt.NoButton)
    _send_mouse(vp, QEvent.MouseButtonPress, band, button=Qt.RightButton, buttons=both)
    _send_mouse(vp, QEvent.MouseButtonRelease, band, button=Qt.RightButton,
                buttons=Qt.LeftButton)
    _send_mouse(vp, QEvent.MouseButtonRelease, band)
    assert menus == []


def test_lost_release_does_not_capture_the_next_plot_drag(window):
    canvas = _canvas(window, 14)
    vp = canvas._glw.viewport()
    band = canvas.subplot_axis_rect().center()
    _send_mouse(vp, QEvent.MouseButtonPress, band)
    # No release arrives, e.g. because a dialog took the mouse.
    pos = canvas.subplot_cursor_host_rect().center()
    canvas.set_remark_enabled(True)
    QTest.mouseClick(vp, Qt.LeftButton, pos=pos)
    assert canvas.remark_count() == 1


def test_band_drag_stays_in_its_own_pane_and_reports_the_range(window, qtbot):
    window.resize(1400, 510)
    left, right = _canvas(window, 14), _canvas(window, 14)
    QApplication.processEvents()
    peer = _bounds(right)
    before = _bounds(left)
    start = left.subplot_axis_rect().center()
    with qtbot.waitSignal(left.xrange_changed) as seen:
        _drag(left, start, start + QPoint(60, 0))
    _assert_panned(left, before, 60)
    assert seen.args == pytest.approx(left.axes_list[0].get_xlim())
    assert _bounds(right) == peer
