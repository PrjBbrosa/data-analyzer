"""UltraView navigation changes the camera without mutating Board data."""
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtGui import QColor
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.chart_stack.ultraview.board_aux_widgets import FreeGridMinimap
from mf4_analyzer.ui.chart_stack.ultraview.free_grid import screen_grid_metrics
from mf4_analyzer.ui.chart_stack.ultraview.page import BOARD_MENU_OVERVIEW
from mf4_analyzer.ui.ultraview_state import (
    BoardBox, FreeGridPlacement, GridBounds, GridRect, ShapeObject, StickyObject,
    board_to_payload, free_grid_to_template, make_ref, template_to_free_grid,
)
from mf4_analyzer.ui_kit.ultraview_style import titanium_color
from tests.ui.test_ultraview_page import _Harness, _prepare_free_grid, _send_mouse_move


def test_navigation_order_percent_reset_and_board_menu_overview(qtbot):
    h = _Harness(qtbot)
    _prepare_free_grid(h, qtbot, "one")
    nav = h.page.navigation_island()
    keys = ("zoom_out", "reset", "zoom_in", "fit", "minimap")
    assert [nav.layout().itemAt(i).widget() for i in range(nav.layout().count())] == [
        nav.button(k) for k in keys
    ]
    h.page.set_board_zoom(1.6)
    label = nav.zoom_label()
    assert label.text() == "160%"
    assert nav.button("reset").geometry().contains(label.mapTo(nav, label.rect().center()))
    QTest.mouseClick(nav.button("reset"), Qt.LeftButton)
    assert h.page.board_zoom() == 1.0
    menu = h.page.make_board_context_menu()
    next(a for a in menu.actions() if a.text() == BOARD_MENU_OVERVIEW).trigger()
    assert h.page.board_overview().isVisible()


def test_auto_minimap_tracks_real_content_then_honors_manual_choice(qtbot):
    h = _Harness(qtbot)
    _prepare_free_grid(h, qtbot, "one")
    page = h.page
    minimap = page.free_grid_minimap()
    toggle = page.navigation_island().button("minimap")
    page.zoom_fit()
    QApplication.processEvents()
    assert page.board_scroll_area().horizontalScrollBar().maximum() > 0
    assert not minimap.isVisible()
    assert not toggle.isChecked()
    page.set_board_zoom(3)
    QApplication.processEvents()
    assert minimap.isVisible() and toggle.isChecked()
    before = board_to_payload(h.board)
    toggle.click()
    assert not minimap.isVisible()
    page._refresh_minimap()
    assert not minimap.isVisible() and not toggle.isChecked()
    assert board_to_payload(h.board) == before
    page.zoom_fit()
    toggle.click()
    assert minimap.isVisible()
    free_grid_to_template(h.board, h.board.layout_id)
    page.set_board(h.board)
    assert not minimap.isVisible() and not toggle.isEnabled()
    template_to_free_grid(h.board)
    page.set_board(h.board)
    page.zoom_fit()
    QApplication.processEvents()
    assert minimap.isVisible() and toggle.isChecked()


def test_minimap_drag_preserves_grab_offset_and_click_centers(qtbot):
    h = _Harness(qtbot)
    _prepare_free_grid(h, qtbot, "one")
    h.page.set_board_zoom(3)
    QApplication.processEvents()
    m = h.page.free_grid_minimap()
    assert m.isVisible()
    before = m._viewport
    sx, sy = m._scale()
    start = QPoint(round(6 + (before.x() + before.width() * .25) * sx),
                   round(6 + (before.y() + before.height() * .5) * sy))
    end = start + QPoint(4, 3)
    QTest.mousePress(m, Qt.LeftButton, pos=start)
    _send_mouse_move(m, end)
    assert abs(m._viewport.x() - before.x() - 4 / sx) <= 1
    assert abs(m._viewport.y() - before.y() - 3 / sy) <= 1
    moved = QRect(m._viewport)
    QTest.mouseRelease(m, Qt.LeftButton, pos=end)
    assert m._viewport == moved
    QTest.mousePress(m, Qt.LeftButton, pos=end)
    _send_mouse_move(m, start)
    _send_mouse_move(m, end)
    QTest.mouseRelease(m, Qt.LeftButton, pos=end)
    assert m._viewport == moved
    click = start - QPoint(12, 8)
    QTest.mouseClick(m, Qt.LeftButton, pos=click)
    assert abs(m._viewport.center().x() - (click.x() - 6) / sx) <= 2
    assert abs(m._viewport.center().y() - (click.y() - 6) / sy) <= 2


def test_author_only_minimap_hides_for_overview_then_restores(qtbot):
    h = _Harness(qtbot)
    h.board.author_objects = [
        StickyObject("left", "sticky", box=BoardBox(-25, 0, 3, 3)),
        ShapeObject("right", "shape", box=BoardBox(25, 0, 3, 3)),
    ]
    h.page.set_board(h.board)
    h.page.set_board_zoom(1.5)
    QApplication.processEvents()
    m = h.page.free_grid_minimap()
    assert m.isVisible()
    h.page.show_overview()
    assert not m.isVisible()
    h.page.hide_overview()
    assert m.isVisible()


def test_minimap_uses_type_colors_and_signed_author_bounds(qtbot):
    m = FreeGridMinimap()
    qtbot.addWidget(m)
    kinds = ("time", "fft", "fft_time", "frf", "order")
    placements = [
        FreeGridPlacement(make_ref(kind, "same-id"), GridRect(4*i, 0, 4, 4))
        for i, kind in enumerate(kinds)
    ]
    objects = (
        StickyObject("s", "sticky", box=BoardBox(-5, -5, 3, 3)),
        ShapeObject("b", "shape", box=BoardBox(4, -5, 3, 3)),
    )
    m.set_projection(screen_grid_metrics(placements), placements, QRect(0, 0, 80, 80),
                     GridBounds(-6, -6, 28, 13), author_objects=objects)
    m.show()
    image = m.grab().toImage()
    rgba = image.convertToFormat(image.Format_RGBA8888)
    data = rgba.constBits().asstring(rgba.sizeInBytes())
    for kind in kinds:
        assert data.count(bytes(QColor(titanium_color(kind)).getRgb())) > 8
    for x in (20, 73):
        scale = image.devicePixelRatio()
        assert image.pixelColor(round(x * scale), round(26 * scale)) == QColor(titanium_color("line_strong"))
