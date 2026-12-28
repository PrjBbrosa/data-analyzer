import pytest
from PyQt5.QtCore import QEvent, QEventLoop, QPoint, QPointF, QRectF, QSettings, Qt, QTimer
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PyQt5.QtWidgets import QApplication
from PyQt5.QtWidgets import (
    QAbstractButton,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsSimpleTextItem,
    QGraphicsTextItem,
    QMessageBox,
    QPushButton,
    QShortcut,
    QToolButton,
    QWidget,
)

from mf4_analyzer.ui import hints
from mf4_analyzer.ui.markup.editor import MarkupEditor
from mf4_analyzer.ui.markup.items import _ArrowAnnotationItem


def _pixmap(width=120, height=80, color="#f7f7f7"):
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor(color))
    return pixmap


def _drag_scene(qtbot, editor, start, end, modifiers=Qt.NoModifier):
    editor.show()
    start_pos = editor._view.mapFromScene(QPointF(*start))
    end_pos = editor._view.mapFromScene(QPointF(*end))
    viewport = editor._view.viewport()
    QApplication.sendEvent(
        viewport,
        QMouseEvent(
            QEvent.MouseButtonPress,
            QPointF(start_pos),
            Qt.LeftButton,
            Qt.LeftButton,
            modifiers,
        ),
    )
    QApplication.sendEvent(
        viewport,
        QMouseEvent(
            QEvent.MouseMove,
            QPointF(end_pos),
            Qt.NoButton,
            Qt.LeftButton,
            modifiers,
        ),
    )
    QApplication.sendEvent(
        viewport,
        QMouseEvent(
            QEvent.MouseButtonRelease,
            QPointF(end_pos),
            Qt.LeftButton,
            Qt.NoButton,
            modifiers,
        ),
    )


def _click_scene(qtbot, editor, point):
    editor.show()
    pos = editor._view.mapFromScene(QPointF(*point))
    qtbot.mouseClick(editor._view.viewport(), Qt.LeftButton, pos=pos)
    QApplication.processEvents()


def _markup_items(editor):
    return [
        item for item in editor._scene.items()
        if (
            item is not editor._background_item
            and item.data(0) not in {"editor_handle", "crop_overlay"}
            and item.parentItem() is None
        )
    ]


def _first_item(editor, item_type):
    for item in _markup_items(editor):
        if isinstance(item, item_type):
            return item
    raise AssertionError(f"missing {item_type.__name__}")


def _style_panel(editor):
    return editor._style_button.menu().actions()[0].defaultWidget()


def _drag_scene_points(qtbot, editor, start: QPointF, end: QPointF):
    _drag_scene(qtbot, editor, (start.x(), start.y()), (end.x(), end.y()))


def test_initial_scene_uses_source_pixmap_pixel_size(qtbot):
    pixmap = _pixmap(160, 90)

    editor = MarkupEditor(pixmap)
    qtbot.addWidget(editor)

    assert editor._background_item.pixmap().size() == pixmap.size()
    assert editor._scene.sceneRect() == QRectF(0, 0, 160, 90)


def test_apply_crop_rect_resizes_background_and_translates_items(qtbot):
    editor = MarkupEditor(_pixmap(120, 80))
    qtbot.addWidget(editor)
    rect_item = editor.add_rect_item(QRectF(20, 30, 40, 25))

    editor.apply_crop_rect(QRectF(10, 15, 70, 50))

    assert editor._background_item.pixmap().size().width() == 70
    assert editor._background_item.pixmap().size().height() == 50
    assert editor._scene.sceneRect() == QRectF(0, 0, 70, 50)
    assert rect_item.pos().x() == -10
    assert rect_item.pos().y() == -15


def test_apply_crop_rect_is_undoable(qtbot):
    editor = MarkupEditor(_pixmap(120, 80))
    qtbot.addWidget(editor)
    rect_item = editor.add_rect_item(QRectF(20, 30, 40, 25))

    editor.apply_crop_rect(QRectF(10, 15, 70, 50))
    editor._undo_stack.undo()

    assert editor._background_item.pixmap().size().width() == 120
    assert editor._background_item.pixmap().size().height() == 80
    assert editor._scene.sceneRect() == QRectF(0, 0, 120, 80)
    assert rect_item.pos() == QPointF(0, 0)


def test_render_result_matches_current_background_size(qtbot):
    editor = MarkupEditor(_pixmap(120, 80))
    qtbot.addWidget(editor)
    editor.add_line_item(QRectF(5, 5, 80, 40))
    editor.apply_crop_rect(QRectF(10, 10, 64, 48))

    rendered = editor.render_result()

    assert rendered.size().width() == 64
    assert rendered.size().height() == 48
    assert not rendered.isNull()


def test_finish_and_copy_calls_on_done_with_rendered_pixmap(qtbot):
    seen = []
    editor = MarkupEditor(_pixmap(100, 60), on_done=seen.append)
    qtbot.addWidget(editor)
    editor.add_arrow_item(QRectF(10, 10, 80, 40))

    editor.finish_and_copy()

    assert len(seen) == 1
    assert seen[0].size().width() == 100
    assert seen[0].size().height() == 60


def test_minimum_annotation_tools_create_independent_items(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    items = [
        editor.add_rect_item(QRectF(5, 5, 30, 20)),
        editor.add_line_item(QRectF(10, 15, 80, 20)),
        editor.add_arrow_item(QRectF(15, 20, 90, 45)),
        editor.add_number_item(QRectF(40, 30, 0, 0)),
    ]

    assert len({id(item) for item in items}) == 4
    assert all(item.scene() is editor._scene for item in items)
    assert all(item.zValue() >= 1 for item in items)


def test_drag_rect_tool_creates_undoable_item(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("rect")

    _drag_scene(qtbot, editor, (10, 10), (50, 35))

    assert any(isinstance(item, QGraphicsRectItem) for item in _markup_items(editor))
    editor._undo_stack.undo()
    assert not any(isinstance(item, QGraphicsRectItem) for item in _markup_items(editor))


def test_zoom_controls_change_view_scale_without_changing_render_size(qtbot):
    editor = MarkupEditor(_pixmap(160, 90))
    qtbot.addWidget(editor)
    before = editor._view.transform().m11()

    editor.zoom_in()
    zoomed = editor._view.transform().m11()
    editor.actual_size()
    actual = editor._view.transform().m11()

    assert zoomed > before
    assert actual == 1.0
    assert editor.render_result().size().width() == 160
    assert editor.render_result().size().height() == 90


def test_editor_initial_show_fits_entire_large_image(qtbot):
    editor = MarkupEditor(_pixmap(2400, 1600))
    qtbot.addWidget(editor)
    editor.resize(620, 420)

    editor.show()
    QApplication.processEvents()

    assert editor._view.transform().m11() < 1.0
    assert editor._view.transform().m22() < 1.0


def test_markup_tool_window_participates_in_windows_first_frame_protection(qtbot):
    from mf4_analyzer.ui_kit import native_window

    host = QWidget()
    qtbot.addWidget(host)
    editor = MarkupEditor(_pixmap(), parent=host)
    # Unlike the other protected tools, the editor is not a QDialog.
    assert native_window.has_native_frame(editor)
    assert native_window._wait_for_content(editor)


def test_reduced_preview_keeps_single_pixel_grid_and_original_export(qtbot):
    source = _pixmap(1200, 800, "#ffffff")
    painter = QPainter(source)
    columns = range(100, 1100, 57)
    rows = range(80, 750, 49)
    for x in columns:
        painter.fillRect(x, 0, 1, source.height(), Qt.black)
    for y in rows:
        painter.fillRect(0, y, source.width(), 1, Qt.black)
    painter.end()
    source.setDevicePixelRatio(2)
    editor = MarkupEditor(source)
    qtbot.addWidget(editor)
    editor.resize(780, 540)
    editor.show()
    QApplication.processEvents()
    view = editor._view
    viewport = view.viewport()
    dpr = viewport.devicePixelRatioF()

    # Sample each line in the unbroken margin before the perpendicular grid.
    # Adjacent zooms change which lines nearest-neighbour sampling misses.
    for scale in (0.301, 0.302):
        editor.set_zoom(scale / dpr)
        preview = viewport.grab().toImage()

        def has_ink(x, y):
            point = (view.viewportTransform().map(QPointF(x, y)) * dpr).toPoint()
            return any(
                preview.pixelColor(point.x() + dx, point.y() + dy).red() < 240
                for dx in range(-2, 3) for dy in range(-2, 3)
            )

        assert all(has_ink(x, 40) for x in columns)
        assert all(has_ink(40, y) for y in rows)
        assert not has_ink(40, 40)
    source.setDevicePixelRatio(1)
    assert editor.render_result().toImage() == source.toImage()


def test_same_size_preview_refreshes_on_crop_and_undo(qtbot):
    source = _pixmap(1000, 600, "#ffffff")
    painter = QPainter(source)
    painter.fillRect(500, 300, 500, 300, Qt.black)
    painter.end()
    editor = MarkupEditor(source)
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()
    view = editor._view
    viewport = view.viewport()

    def sample():
        # Keep the preview width fixed as the source changes.
        dpr = viewport.devicePixelRatioF()
        editor.set_zoom(320 / (editor._scene.width() * dpr))
        point = (view.viewportTransform().map(QPointF(100, 100)) * dpr).toPoint()
        return viewport.grab().toImage().pixelColor(point)

    assert sample() == QColor(Qt.white)
    editor.apply_crop_rect(QRectF(500, 300, 500, 300))
    assert sample() == QColor(Qt.black)
    editor._undo_stack.undo()
    assert sample() == QColor(Qt.white)


def test_editor_refits_image_when_window_grows_in_fit_mode(qtbot):
    editor = MarkupEditor(_pixmap(2400, 1600))
    qtbot.addWidget(editor)
    editor.resize(620, 420)
    editor.show()
    QApplication.processEvents()
    before = editor._view.transform().m11()

    editor.resize(1240, 840)
    QApplication.processEvents()
    QApplication.processEvents()

    assert editor._view.transform().m11() > before * 1.5


def test_editor_scene_rect_matches_hidpi_pixmap_display_bounds(qtbot):
    pixmap = _pixmap(1000, 600)
    pixmap.setDevicePixelRatio(2.0)

    editor = MarkupEditor(pixmap)
    qtbot.addWidget(editor)

    assert editor._current_pixmap.devicePixelRatioF() == 1.0
    assert editor._background_item.boundingRect() == QRectF(0, 0, 1000, 600)
    assert editor._scene.sceneRect() == editor._background_item.boundingRect()


def test_style_controls_apply_to_new_and_selected_items(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    editor.set_color(QColor("#2563eb"))
    editor.set_stroke_width(8)
    rect_item = editor.add_rect_item(QRectF(5, 5, 30, 20))

    assert rect_item.pen().color().name() == "#2563eb"
    assert rect_item.pen().width() == 8

    rect_item.setSelected(True)
    editor.set_color(QColor("#059669"))
    editor.set_stroke_width(2)

    assert rect_item.pen().color().name() == "#059669"
    assert rect_item.pen().width() == 2


def test_style_controls_are_compact_not_placeholder_buttons(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    style_buttons = [
        button for button in _style_panel(editor).findChildren(QToolButton)
        if button.objectName().startswith(("markupColor_", "markupWidth_"))
    ]

    assert style_buttons
    assert all(button.width() <= 34 for button in style_buttons)
    assert all(button.height() <= 34 for button in style_buttons)
    assert all(button.text() == "" for button in style_buttons)


def test_color_and_width_collapsed_into_style_menu(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    toolbar = editor.findChild(QWidget, "markupEditorToolbar")
    permanent = [
        button for button in toolbar.findChildren(QToolButton)
        if button.objectName().startswith(("markupColor_", "markupWidth_"))
        and button.parent() is toolbar
    ]

    assert permanent == []
    style_btn = editor.findChild(QToolButton, "markupStyleButton")
    assert style_btn is not None
    assert style_btn.menu() is not None
    panel = _style_panel(editor)
    assert panel.findChild(QToolButton, "markupColor_059669") is not None


def test_style_menu_rounding_uses_translucent_background(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    menu = editor.findChild(QToolButton, "markupStyleButton").menu()

    assert menu.objectName() == "markupStyleMenu"
    assert menu.testAttribute(Qt.WA_TranslucentBackground), (
        "rounded QMenu popups need WA_TranslucentBackground, "
        "otherwise the native rectangular backing shows outside the radius"
    )
    flags = menu.windowFlags()
    assert bool(flags & Qt.NoDropShadowWindowHint), (
        "rounded QMenu popups on macOS need NoDropShadowWindowHint, "
        "otherwise the native rectangular shadow can remain behind the radius"
    )
    assert bool(flags & Qt.FramelessWindowHint), (
        "rounded QMenu popups need FramelessWindowHint so the platform frame "
        "does not draw square corners around the transparent shell"
    )


def test_style_menu_still_drives_set_color(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)
    swatch = _style_panel(editor).findChild(QToolButton, "markupColor_059669")
    assert swatch is not None

    swatch.click()

    assert rect.pen().color().name() == "#059669"


def test_select_tool_drags_existing_item(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect_item = editor.add_rect_item(QRectF(10, 10, 30, 20))
    editor.set_tool("select")

    _drag_scene(qtbot, editor, (20, 20), (55, 45))

    assert rect_item.isSelected()
    assert rect_item.pos().x() >= 30
    assert rect_item.pos().y() >= 20


def test_draw_tool_press_on_existing_item_draws_instead_of_moving(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect_item = editor.add_rect_item(QRectF(10, 10, 30, 20))
    editor.set_tool("arrow")
    before_pos = QPointF(rect_item.pos())
    before_rect = QRectF(rect_item.rect())

    _drag_scene(qtbot, editor, (20, 20), (55, 45))

    assert rect_item.pos() == before_pos
    assert rect_item.rect() == before_rect
    assert not rect_item.isSelected()
    assert editor._tool == "arrow"
    assert any(isinstance(item, _ArrowAnnotationItem) for item in _markup_items(editor))


def test_arrow_shape_has_clickable_width(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    arrow = editor.add_arrow_item(QRectF(10, 10, 80, 0))
    assert arrow.shape().contains(QPointF(40, 12))


def test_markup_item_at_uses_fuzzy_tolerance_for_thin_line(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    line = editor.add_line_item(QRectF(20, 20, 60, 0))
    editor.set_zoom(1.0)
    assert editor.markup_item_at(QPointF(40, 24)) is line


def test_draw_tool_click_on_stroke_does_not_select_or_move_the_line(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    line = editor.add_line_item(QRectF(20, 20, 60, 0))
    editor.set_zoom(1.0)
    editor.set_tool("arrow")
    before = len(_markup_items(editor))
    before_pos = QPointF(line.pos())
    editor.show()
    pos = editor._view.mapFromScene(QPointF(40, 23))
    qtbot.mousePress(editor._view.viewport(), Qt.LeftButton, pos=pos)
    assert editor._view._dragging_tool == "arrow"
    qtbot.mouseRelease(editor._view.viewport(), Qt.LeftButton, pos=pos)
    QApplication.processEvents()
    assert not line.isSelected()
    assert line.pos() == before_pos
    # A stationary click starts the draw but does not commit a zero-length arrow.
    assert len(_markup_items(editor)) == before


def test_handles_shown_under_any_tool_not_only_select(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(20, 20, 40, 30))
    rect.setSelected(True)

    editor.set_tool("pen")
    editor.refresh_handles()

    assert editor._handles


def test_path_and_number_have_scale_handles(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    path = QPainterPath(QPointF(10, 10))
    path.lineTo(40, 40)
    pen_item = editor.add_path_item(path)
    number_item = editor.add_number_item(QRectF(70, 30, 0, 0))

    for item in (pen_item, number_item):
        editor.clear_selection()
        item.setSelected(True)
        editor.refresh_handles()
        handle = next(
            h for h in editor._handles
            if getattr(h, "_target", None) is item and getattr(h, "_role", "") == "scale"
        )
        before = item.scale()
        editor.drag_handle(handle, item.mapToScene(QPointF(120, 90)))
        assert item.scale() > before


def test_number_scale_handle_grows_in_place(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    number = editor.add_number_item(QRectF(40, 30, 0, 0))
    number.setSelected(True)
    editor.refresh_handles()
    handle = next(
        h for h in editor._handles
        if getattr(h, "_target", None) is number and getattr(h, "_role", "") == "scale"
    )
    before_center = number.sceneBoundingRect().center()
    before_width = number.sceneBoundingRect().width()

    editor.drag_handle(handle, handle.pos() + QPointF(20, 20))

    after_center = number.sceneBoundingRect().center()
    assert number.sceneBoundingRect().width() > before_width * 1.8
    assert abs(after_center.x() - before_center.x()) < 0.5
    assert abs(after_center.y() - before_center.y()) < 0.5


def test_scale_handle_preserves_existing_scale_when_dragged_at_handle_position(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    path = QPainterPath(QPointF(10, 10))
    path.lineTo(40, 40)
    item = editor.add_path_item(path)
    item.setScale(2.0)
    item.setSelected(True)
    editor.refresh_handles()
    handle = next(
        h for h in editor._handles
        if getattr(h, "_target", None) is item and getattr(h, "_role", "") == "scale"
    )

    editor.drag_handle(handle, handle.pos())

    assert item.scale() == 2.0


def test_near_line_endpoint_drag_edits_endpoint_not_whole_item(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    line_item = editor.add_line_item(QRectF(20, 20, 80, 0))
    line_item.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    handle = next(
        h for h in editor._handles
        if getattr(h, "_target", None) is line_item and getattr(h, "_role", "") == "p1"
    )
    before_pos = QPointF(line_item.pos())
    before_p1 = QPointF(line_item.line().p1())

    _drag_scene_points(
        qtbot,
        editor,
        handle.pos() + QPointF(10, 0),
        handle.pos() + QPointF(10, 18),
    )

    assert line_item.pos() == before_pos
    assert line_item.line().p1() != before_p1


def test_near_rect_corner_drag_resizes_not_moves(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect_item = editor.add_rect_item(QRectF(20, 20, 40, 30))
    rect_item.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    handle = next(
        h for h in editor._handles
        if getattr(h, "_target", None) is rect_item and getattr(h, "_role", "") == "br"
    )
    before_pos = QPointF(rect_item.pos())
    before_rect = QRectF(rect_item.rect())

    _drag_scene_points(
        qtbot,
        editor,
        handle.pos() + QPointF(-7, -7),
        handle.pos() + QPointF(20, 20),
    )

    assert rect_item.pos() == before_pos
    assert rect_item.rect().right() > before_rect.right()
    assert rect_item.rect().bottom() > before_rect.bottom()


def test_near_scale_handle_drag_scales_path_not_moves(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    path = QPainterPath(QPointF(10, 10))
    path.lineTo(40, 40)
    path_item = editor.add_path_item(path)
    path_item.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    handle = next(
        h for h in editor._handles
        if getattr(h, "_target", None) is path_item and getattr(h, "_role", "") == "scale"
    )
    before_pos = QPointF(path_item.pos())
    before_scale = path_item.scale()

    _drag_scene_points(
        qtbot,
        editor,
        handle.pos() + QPointF(-10, -10),
        handle.pos() + QPointF(35, 35),
    )

    assert path_item.pos() == before_pos
    assert path_item.scale() > before_scale


def test_pen_path_scale_handle_anchors_top_left(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    path = QPainterPath(QPointF(40, 30))
    path.lineTo(80, 60)
    item = editor.add_path_item(path)
    item.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    handle = next(h for h in editor._handles if getattr(h, "_role", "") == "scale")

    before = item.mapToScene(item.boundingRect().topLeft())
    editor.drag_handle(handle, item.mapToScene(QPointF(160, 120)))
    after = item.mapToScene(item.boundingRect().topLeft())

    assert item.scale() > 1.0
    assert abs(after.x() - before.x()) < 1.0
    assert abs(after.y() - before.y()) < 1.0


def test_starting_new_shape_clears_prior_selection(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(5, 5, 18, 12))
    rect.setSelected(True)
    editor.set_tool("rect")

    _drag_scene(qtbot, editor, (60, 55), (95, 72))

    assert not rect.isSelected()


def test_delete_is_undoable(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)

    editor.delete_selected_annotations()

    assert len(_markup_items(editor)) == 0
    editor._undo_stack.undo()
    assert len(_markup_items(editor)) == 1


def test_move_is_undoable(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)

    editor.move_selection_by(7, 3)

    assert rect.pos() == QPointF(7, 3)
    editor._undo_stack.undo()
    assert rect.pos() == QPointF(0, 0)


def test_resize_handle_is_undoable(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    before = QRectF(rect.rect())
    handle = next(h for h in editor._handles if getattr(h, "_role", "") == "br")

    editor._view._resize_handle = handle
    editor._view._resize_before = editor._geometry_snapshot(rect)
    editor.drag_handle(handle, rect.mapToScene(QPointF(80, 70)))
    after = QRectF(rect.rect())
    assert after != before
    editor._view._commit_resize()
    editor._undo_stack.undo()

    assert QRectF(rect.rect()) == before


def test_style_change_is_undoable(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_color(QColor("#2563eb"))
    editor.set_stroke_width(4)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)

    editor.set_color(QColor("#059669"))

    assert rect.pen().color().name() == "#059669"
    editor._undo_stack.undo()
    assert rect.pen().color().name() == "#2563eb"


def test_paste_is_single_undo(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)

    editor.copy_selected_annotations()
    editor.paste_annotations()

    assert len(_markup_items(editor)) == 2
    editor._undo_stack.undo()
    assert len(_markup_items(editor)) == 1


def test_paste_redo_restores_offset_position(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect.setSelected(True)

    editor.copy_selected_annotations()
    editor.paste_annotations()
    pasted = next(item for item in _markup_items(editor) if item is not rect)
    assert pasted.pos() == QPointF(12, 12)
    editor._undo_stack.undo()
    editor._undo_stack.redo()
    pasted_after_redo = next(item for item in _markup_items(editor) if item is not rect)

    assert pasted_after_redo.pos() == QPointF(12, 12)


def test_number_copy_paste_is_single_undo_and_preserves_label(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    number = editor.add_number_item(QRectF(40, 30, 0, 0))
    number.setSelected(True)

    editor.copy_selected_annotations()
    editor.paste_annotations()

    items = [item for item in _markup_items(editor) if item is not number]
    assert len(items) == 1
    pasted = items[0]
    labels = [
        child.text() for child in pasted.childItems()
        if hasattr(child, "text")
    ]
    assert labels == ["1"]
    editor._undo_stack.undo()
    assert _markup_items(editor) == [number]


def test_paste_with_empty_serialized_clipboard_does_not_add_undo_step(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor._annotation_clipboard = [None]
    before = editor._undo_stack.count()

    assert editor.paste_annotations() == []

    assert editor._undo_stack.count() == before


def test_cursor_reflects_handle_item_and_empty(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_zoom(1.0)
    rect = editor.add_rect_item(QRectF(20, 20, 40, 30))
    rect.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    corner = next(h for h in editor._handles if getattr(h, "_role", "") == "br")

    assert editor._cursor_for(corner.pos()) == Qt.SizeFDiagCursor
    assert editor._cursor_for(QPointF(40, 35)) == Qt.SizeAllCursor
    assert editor._cursor_for(QPointF(5, 5)) == Qt.ArrowCursor
    editor.set_tool("rect")
    assert editor._cursor_for(QPointF(5, 5)) == Qt.CrossCursor


def test_cursor_uses_expanded_handle_hit_zone(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(20, 20, 40, 30))
    rect.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    corner = next(h for h in editor._handles if getattr(h, "_role", "") == "br")

    assert editor._cursor_for(corner.pos() + QPointF(-7, -7)) == Qt.SizeFDiagCursor


def test_double_click_text_in_select_tool_reedits(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    text = editor.add_text_item(QPointF(20, 20), "peak")
    text.clearFocus()
    text.setSelected(False)
    editor.clear_selection()
    editor.set_tool("select")
    editor.set_zoom(1.0)
    editor.show()
    before = len([
        item for item in _markup_items(editor)
        if isinstance(item, QGraphicsTextItem)
    ])
    pos = editor._view.mapFromScene(QPointF(24, 24))

    qtbot.mouseDClick(editor._view.viewport(), Qt.LeftButton, pos=pos)
    QApplication.processEvents()
    after = len([
        item for item in _markup_items(editor)
        if isinstance(item, QGraphicsTextItem)
    ])

    assert text.hasFocus()
    assert text.isSelected()
    assert any(getattr(h, "_target", None) is text for h in editor._handles)
    assert after == before


def test_shift_drag_line_constrains_to_horizontal_or_vertical(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("line")

    _drag_scene(qtbot, editor, (10, 10), (90, 45), modifiers=Qt.ShiftModifier)

    line_item = _first_item(editor, QGraphicsLineItem)
    line = line_item.line()
    assert line.dx() == 0 or line.dy() == 0


def test_drag_crop_tool_resizes_background_and_undo_restores(qtbot):
    editor = MarkupEditor(_pixmap(120, 80))
    qtbot.addWidget(editor)
    editor.set_tool("crop")

    _drag_scene(qtbot, editor, (10, 15), (70, 55))

    assert editor._background_item.pixmap().size().width() == 120
    assert editor._background_item.pixmap().size().height() == 80
    assert editor.active_crop_rect().isValid()

    editor.apply_active_crop()

    assert editor._background_item.pixmap().size().width() == 60
    assert editor._background_item.pixmap().size().height() == 40
    editor._undo_stack.undo()
    assert editor._background_item.pixmap().size().width() == 120
    assert editor._background_item.pixmap().size().height() == 80


def test_markup_items_exclude_number_children_and_crop_overlay(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    number = editor.add_number_item(QRectF(40, 30, 0, 0))
    editor.set_active_crop_rect(QRectF(5, 5, 20, 20))

    items = editor._markup_items()

    assert number in items
    assert all(item.parentItem() is None for item in items)
    assert all(item.data(0) != "crop_overlay" for item in items)
    assert len(items) == 1


def test_crop_does_not_translate_number_children_independently(qtbot):
    editor = MarkupEditor(_pixmap(120, 80))
    qtbot.addWidget(editor)
    number = editor.add_number_item(QRectF(40, 30, 0, 0))
    child_positions = [QPointF(child.pos()) for child in number.childItems()]

    editor.apply_crop_rect(QRectF(10, 15, 70, 50))

    assert [child.pos() for child in number.childItems()] == child_positions
    assert number.sceneBoundingRect().center() == QPointF(30, 15)


def test_click_text_tool_adds_inline_editable_label(qtbot, monkeypatch):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    assert not hasattr(editor, "_get_text_value")
    editor.set_tool("text")

    _click_scene(qtbot, editor, (20, 20))

    text_items = [
        item for item in _markup_items(editor)
        if isinstance(item, QGraphicsTextItem)
    ]
    assert len(text_items) == 1
    assert text_items[0].textInteractionFlags() & Qt.TextEditorInteraction
    assert text_items[0].hasFocus()


def test_text_tool_click_existing_text_reopens_it_without_adding_new_item(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("text")

    _click_scene(qtbot, editor, (20, 20))
    text_item = _first_item(editor, QGraphicsTextItem)
    text_item.setPlainText("peak")
    text_item.clearFocus()
    QApplication.processEvents()
    _click_scene(qtbot, editor, (22, 22))

    text_items = [
        item for item in _markup_items(editor)
        if isinstance(item, QGraphicsTextItem)
    ]
    assert text_items == [text_item]
    assert text_item.hasFocus()


def test_text_tool_press_on_existing_text_edits_instead_of_moving(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    text_item = editor.add_text_item(QPointF(20, 20), "peak")
    editor.set_tool("text")
    editor.show()
    editor.activateWindow()
    editor._view.setFocus()
    QApplication.processEvents()
    text_item.clearFocus()
    QApplication.processEvents()
    assert not text_item.hasFocus()
    before = QPointF(text_item.pos())

    _drag_scene(qtbot, editor, (24, 24), (58, 44))

    assert text_item.pos() == before
    assert text_item.hasFocus()
    assert text_item.textInteractionFlags() & Qt.TextEditorInteraction
    assert [
        item for item in _markup_items(editor) if isinstance(item, QGraphicsTextItem)
    ] == [text_item]


def test_selected_text_has_resize_handle_that_scales_text(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    text_item = editor.add_text_item(QPointF(20, 20), "peak")
    text_item.setSelected(True)
    editor.set_tool("select")
    editor.refresh_handles()
    handle = next(handle for handle in editor._handles if handle._target is text_item)

    editor.drag_handle(handle, text_item.mapToScene(QPointF(120, 80)))

    assert text_item.scale() > 1.0


def test_default_text_font_scales_with_image_and_beats_qt_default(qtbot):
    editor = MarkupEditor(_pixmap(1600, 900))
    qtbot.addWidget(editor)

    text_item = editor.add_text_item(QPointF(20, 20), "peak")

    # ~3.5% of image height, far larger than Qt's ~12px default for a copy
    # grabbed at hi-DPI.
    assert text_item.font().pixelSize() >= 30


def test_empty_text_box_is_discarded_on_focus_out(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("text")

    _click_scene(qtbot, editor, (20, 20))
    text_item = _first_item(editor, QGraphicsTextItem)
    text_item.clearFocus()
    QApplication.processEvents()

    text_items = [
        item for item in _markup_items(editor)
        if isinstance(item, QGraphicsTextItem)
    ]
    assert text_items == []


def test_selected_text_box_can_be_deleted(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    text_item = editor.add_text_item(QPointF(20, 20), "peak")
    text_item.clearFocus()
    QApplication.processEvents()

    editor.set_tool("select")
    text_item.setSelected(True)
    editor.delete_selected_annotations()

    assert text_item.scene() is None
    assert text_item not in _markup_items(editor)
    # ...and the deletion is undoable.
    editor._undo_stack.undo()
    assert text_item.scene() is editor._scene


def test_text_focus_out_clears_selection_and_leaves_edit_mode(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.show()  # focus events are only delivered to a shown window
    QApplication.processEvents()  # let the window expose before focusing
    text_item = editor.add_text_item(QPointF(20, 20), "peak")
    cursor = text_item.textCursor()
    cursor.select(cursor.Document)
    text_item.setTextCursor(cursor)
    assert text_item.textCursor().hasSelection()

    text_item.clearFocus()
    QApplication.processEvents()

    # The grey highlight band must not persist once the box loses focus...
    assert not text_item.textCursor().hasSelection()
    # ...and the box stops swallowing keys so Delete can remove it.
    assert text_item.textInteractionFlags() == Qt.NoTextInteraction


def test_number_badge_default_font_scales_with_image(qtbot):
    editor = MarkupEditor(_pixmap(1600, 900))
    qtbot.addWidget(editor)

    group = editor.add_number_item(QRectF(40, 30, 0, 0))

    label = next(
        child for child in group.childItems()
        if isinstance(child, QGraphicsSimpleTextItem)
    )
    assert label.font().pixelSize() >= 24


def test_number_counter_survives_undo_without_duplicating(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.add_number_item(QRectF(10, 10, 0, 0))  # 1
    editor.add_number_item(QRectF(30, 10, 0, 0))  # 2
    editor._undo_stack.undo()  # remove the "2" badge
    editor.add_number_item(QRectF(50, 10, 0, 0))  # must be 2 again, not 3

    labels = sorted(
        int(child.text())
        for item in editor._markup_items()
        for child in item.childItems()
        if isinstance(child, QGraphicsSimpleTextItem)
    )
    assert labels == [1, 2]


def test_stroke_width_change_on_text_adds_no_undo_step(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    text_item = editor.add_text_item(QPointF(20, 20), "peak")
    text_item.clearFocus()
    QApplication.processEvents()
    editor.set_tool("select")
    text_item.setSelected(True)
    before = editor._undo_stack.index()

    editor.set_stroke_width(8)

    assert editor._undo_stack.index() == before


def test_enter_does_not_finish_copy(qtbot):
    calls = []
    editor = MarkupEditor(_pixmap(), on_done=lambda pix: calls.append(pix))
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()

    qtbot.keyClick(editor, Qt.Key_Return)

    assert calls == []
    assert editor.isVisible()


def test_style_panel_marks_active_color_and_width(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    # Default state: red (#e53935) and width 4 are pre-selected.
    assert editor._color_buttons["#e53935"].isChecked()
    assert editor._width_buttons[4].isChecked()

    editor.set_color(QColor("#2563eb"))
    editor.set_stroke_width(8)

    assert editor._color_buttons["#2563eb"].isChecked()
    assert not editor._color_buttons["#e53935"].isChecked()
    assert editor._width_buttons[8].isChecked()
    assert not editor._width_buttons[4].isChecked()
    # exactly one of each row is highlighted
    assert sum(b.isChecked() for b in editor._color_buttons.values()) == 1
    assert sum(b.isChecked() for b in editor._width_buttons.values()) == 1


def test_delete_arrow_keys_and_copy_paste_operate_on_selection(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect_item = editor.add_rect_item(QRectF(10, 10, 30, 20))
    rect_item.setSelected(True)

    editor.move_selection_by(5, 0)
    assert rect_item.pos() == QPointF(5, 0)

    editor.copy_selected_annotations()
    editor.paste_annotations()
    assert len(_markup_items(editor)) == 2
    assert sum(1 for item in _markup_items(editor) if item.isSelected()) == 1

    editor.delete_selected_annotations()
    assert len(_markup_items(editor)) == 1


def test_toolbar_omits_delete_and_single_copy_buttons(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    labels = {
        button.text().replace("&", "").strip()
        for button in editor.findChildren(QAbstractButton)
        if button.text().strip()
    }

    assert "完成复制" in labels
    assert "保存" in labels
    assert labels.isdisjoint({"删除", "垃圾桶", "清除", "复制", "单独复制"})


def test_toolbar_layout_groups_align_roles(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    left = editor.findChild(QWidget, "markupToolbarLeftGroup")
    center = editor.findChild(QWidget, "markupToolbarCenterGroup")
    right = editor.findChild(QWidget, "markupToolbarRightGroup")

    assert left is not None
    assert center is not None
    assert right is not None
    assert editor.findChild(QAbstractButton, "markupCloseButton").parent() is left
    assert editor.findChild(QToolButton, "markupStyleButton").parent() is center
    assert editor.findChild(QAbstractButton, "markupUndoButton").parent() is center
    assert editor.findChild(QAbstractButton, "markupRedoButton").parent() is center
    assert editor.findChild(QAbstractButton, "markupSaveButton").parent() is right
    assert editor.findChild(QAbstractButton, "markupDoneButton").parent() is right
    assert all(
        button.parent() is center
        for button in editor.findChildren(QToolButton)
        if button.objectName().startswith("markupTool_")
    )


def test_close_undo_redo_are_icon_tool_buttons_and_still_work(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    close = editor.findChild(QToolButton, "markupCloseButton")
    undo = editor.findChild(QToolButton, "markupUndoButton")
    redo = editor.findChild(QToolButton, "markupRedoButton")

    for button in (close, undo, redo):
        assert button is not None
        assert button.text() == ""
        assert not button.icon().isNull()

    editor.add_rect_item(QRectF(10, 10, 30, 20))
    assert len(_markup_items(editor)) == 1
    undo.click()
    assert len(_markup_items(editor)) == 0
    redo.click()
    assert len(_markup_items(editor)) == 1


def test_toolbar_icon_buttons_are_large_enough_to_read(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    icon_buttons = [
        button for button in editor.findChildren(QToolButton)
        if button.objectName().startswith("markupTool_")
        or button.objectName() in {
            "markupCloseButton",
            "markupUndoButton",
            "markupRedoButton",
        }
    ]

    assert icon_buttons
    assert all(button.iconSize().width() >= 18 for button in icon_buttons)
    assert all(button.width() >= 36 for button in icon_buttons)


def test_toolbar_uses_icons_and_primary_done_button(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)

    tool_buttons = editor.findChildren(QToolButton)
    assert tool_buttons
    assert all(not button.icon().isNull() for button in tool_buttons)
    assert all(button.text() == "" for button in tool_buttons)

    done = editor.findChild(QPushButton, "markupDoneButton")
    assert done.property("variant") == "primary"


def test_markup_editor_has_no_dead_arrow_head_method(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    assert not hasattr(MarkupEditor, "_arrow_head")


def test_toolbar_buttons_expose_their_shortcuts(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    tips = {
        name: editor.findChild(QToolButton, name).toolTip()
        for name in (
            "markupCloseButton",
            "markupUndoButton",
            "markupRedoButton",
            "markupStyleButton",
        )
    }
    assert tips["markupCloseButton"] == "关闭（有未完成标注时会确认）"
    assert tips["markupUndoButton"] == "撤销 (Ctrl+Z)"
    assert tips["markupRedoButton"] == "重做 (Ctrl+Y)"
    assert tips["markupStyleButton"] == "样式（颜色 / 线宽） · [ ] 调线宽"


def _standard_binding_texts(standard_key):
    texts = set()
    for seq in QKeySequence.keyBindings(standard_key):
        if seq.isEmpty():
            continue
        portable = seq.toString(QKeySequence.PortableText)
        if portable:
            texts.add(portable)
    return texts


def test_markup_registers_every_qt_undo_redo_binding_once(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    wanted = _standard_binding_texts(QKeySequence.Undo) | _standard_binding_texts(
        QKeySequence.Redo
    )
    found = {}
    for shortcut in editor.findChildren(QShortcut):
        text = shortcut.key().toString(QKeySequence.PortableText)
        if text in wanted:
            found.setdefault(text, []).append(shortcut)
    assert set(found) == wanted
    assert all(len(shortcuts) == 1 for shortcuts in found.values())


def test_markup_text_edit_disables_history_shortcuts(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()
    for shortcut in (*editor._undo_shortcuts, *editor._redo_shortcuts):
        assert shortcut.isEnabled()

    text_item = editor.add_text_item(QPointF(20, 20), "peak")
    assert text_item.textInteractionFlags() & Qt.TextEditorInteraction
    for shortcut in (*editor._undo_shortcuts, *editor._redo_shortcuts):
        assert not shortcut.isEnabled()

    text_item.clearFocus()
    QApplication.processEvents()
    for shortcut in (*editor._undo_shortcuts, *editor._redo_shortcuts):
        assert shortcut.isEnabled()


def _temp_hint_settings(tmp_path):
    return QSettings(str(tmp_path / "markup-hints.ini"), QSettings.IniFormat)


def test_first_open_shows_capability_toast_and_retires_it(qtbot, tmp_path):
    settings = _temp_hint_settings(tmp_path)
    assert "markup.capabilities" not in hints.load_discovered(settings)

    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_hint_settings(settings)
    editor.show()
    QApplication.processEvents()

    assert editor._hint_toast is not None
    assert editor._hint_toast.isVisible()
    assert "markup.capabilities" in hints.load_discovered(settings)


def test_capability_toast_not_shown_when_already_discovered(qtbot, tmp_path):
    settings = _temp_hint_settings(tmp_path)
    hints.mark_discovered(settings, "markup.capabilities")

    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_hint_settings(settings)
    editor.show()
    QApplication.processEvents()

    assert editor._hint_toast is None


def _ready(editor):
    editor.show()
    QApplication.processEvents()
    editor.set_zoom(1.0)
    return editor


_CLOSE_LABELS = {
    QMessageBox.Save: "完成复制",
    QMessageBox.Discard: "放弃",
    QMessageBox.Cancel: "取消",
}


def _release_tracked_widget(qtbot, widget):
    """Drop qtbot's close hook once a native close has already destroyed it.

    ``windowHandle().close()`` makes the deferred delete visible to the next
    ``processEvents`` flush. pytest-qt then calls ``close()`` on the corpse.
    """
    node = qtbot._request.node
    tracked = getattr(node, "qt_widgets", None)
    if not tracked:
        return
    node.qt_widgets = [entry for entry in tracked if entry[0]() is not widget]


def _choose_close(editor, button):
    def fire():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        assert box.parent() is editor
        for standard, text in _CLOSE_LABELS.items():
            assert text in box.button(standard).text()
        box.button(button).click()

    QTimer.singleShot(0, fire)


def _dirty_editor(qtbot):
    calls = []
    editor = MarkupEditor(_pixmap(), on_done=calls.append)
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(12, 12, 36, 20))
    _ready(editor)
    assert not editor._undo_stack.isClean()
    return editor, rect, calls


def test_hollow_rect_interior_is_not_a_stroke_hit(qtbot):
    editor = MarkupEditor(_pixmap(200, 140))
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 160, 100))
    editor.set_zoom(1.0)

    assert editor.markup_item_at(QPointF(90, 60)) is None
    assert editor.hollow_markup_containing(QPointF(90, 60)) is rect
    assert editor.markup_item_at(QPointF(90, 10)) is rect


@pytest.mark.parametrize("tool", ["arrow", "line", "rect", "pen", "number", "text"])
def test_draw_tool_inside_hollow_rect_creates_a_new_item(qtbot, tool):
    editor = MarkupEditor(_pixmap(200, 140))
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 160, 100))
    editor.set_tool(tool)
    _ready(editor)
    before_pos = QPointF(rect.pos())
    before_rect = QRectF(rect.rect())

    if tool in {"number", "text"}:
        _click_scene(qtbot, editor, (90, 60))
    else:
        _drag_scene(qtbot, editor, (70, 45), (120, 80))

    others = [item for item in _markup_items(editor) if item is not rect]
    assert len(others) == 1
    assert rect.pos() == before_pos
    assert rect.rect() == before_rect
    assert not rect.isSelected()
    assert others[0].isSelected()
    assert editor._handles
    assert any(getattr(handle, "_target", None) is others[0] for handle in editor._handles)
    assert editor._tool == tool


def test_text_tool_on_a_line_creates_text_and_leaves_the_line(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    line = editor.add_line_item(QRectF(20, 40, 70, 0))
    editor.set_tool("text")
    _ready(editor)
    before = QPointF(line.pos())

    _click_scene(qtbot, editor, (40, 40))

    assert line.pos() == before
    assert not line.isSelected()
    assert any(isinstance(item, QGraphicsTextItem) for item in _markup_items(editor))


@pytest.mark.parametrize(
    "tool", ["select", "arrow", "line", "rect", "pen", "text", "number"]
)
def test_press_on_active_handle_resizes_instead_of_using_the_tool(qtbot, tool):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(20, 20, 40, 30))
    rect.setSelected(True)
    editor.set_tool(tool)
    editor.refresh_handles()
    _ready(editor)
    handle = next(h for h in editor._handles if str(getattr(h, "_role", "")).endswith("br"))
    before = QRectF(rect.rect())
    before_count = len(_markup_items(editor))

    _drag_scene_points(qtbot, editor, handle.pos(), handle.pos() + QPointF(16, 12))

    assert len(_markup_items(editor)) == before_count
    assert rect.rect().right() > before.right()
    assert rect.rect().bottom() > before.bottom()
    assert editor._tool == tool


def test_crop_press_inside_hollow_rect_starts_a_crop_and_handle_resizes_it(qtbot):
    editor = MarkupEditor(_pixmap(200, 140))
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 160, 100))
    editor.set_tool("crop")
    _ready(editor)
    before_pos = QPointF(rect.pos())
    before_rect = QRectF(rect.rect())

    _drag_scene(qtbot, editor, (40, 40), (100, 80))

    assert rect.pos() == before_pos
    assert rect.rect() == before_rect
    assert editor.active_crop_rect().isValid()
    assert len(_markup_items(editor)) == 1
    handle = next(
        h for h in editor._handles if str(getattr(h, "_role", "")).endswith("br")
    )
    before_crop = editor.active_crop_rect()
    _drag_scene_points(qtbot, editor, handle.pos(), handle.pos() + QPointF(18, 14))
    grown = editor.active_crop_rect()
    assert grown.left() == pytest.approx(before_crop.left())
    assert grown.top() == pytest.approx(before_crop.top())
    assert grown.right() > before_crop.right()
    assert grown.bottom() > before_crop.bottom()
    assert len(_markup_items(editor)) == 1
    assert rect.pos() == before_pos


def test_select_tool_moves_stroke_and_selected_interior_but_not_unselected_interior(qtbot):
    editor = MarkupEditor(_pixmap(200, 140))
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(10, 10, 160, 100))
    editor.set_tool("select")
    _ready(editor)

    _drag_scene(qtbot, editor, (90, 60), (120, 80))

    assert rect.pos() == QPointF(0, 0)
    rect.setSelected(False)
    editor.refresh_handles()
    # (40, 10) is on the top stroke and away from the edge-midpoint handle.
    _drag_scene(qtbot, editor, (40, 10), (70, 30))
    assert rect.isSelected()
    assert rect.pos().x() >= 20
    assert rect.pos().y() >= 12

    rect.setPos(0, 0)
    rect.setSelected(True)
    editor.refresh_handles()
    _drag_scene(qtbot, editor, (90, 60), (112, 78))
    assert rect.pos().x() >= 15
    assert rect.pos().y() >= 12


def test_select_tool_rubber_band_selects_intersections_and_shift_adds(qtbot):
    editor = MarkupEditor(_pixmap(160, 100))
    qtbot.addWidget(editor)
    line_a = editor.add_line_item(QRectF(10, 15, 40, 0))
    line_b = editor.add_line_item(QRectF(10, 70, 40, 0))
    editor.set_tool("select")
    _ready(editor)
    line_a.setSelected(True)

    _drag_scene(qtbot, editor, (5, 60), (80, 88))

    assert line_b.isSelected()
    assert not line_a.isSelected()
    assert line_a.pos() == QPointF(0, 0)
    assert line_b.pos() == QPointF(0, 0)

    line_a.setSelected(True)
    line_b.setSelected(False)
    _drag_scene(qtbot, editor, (5, 60), (80, 88), modifiers=Qt.ShiftModifier)

    assert line_a.isSelected()
    assert line_b.isSelected()


def test_just_drawn_item_stays_active_until_the_next_press_or_right_click(qtbot):
    editor = MarkupEditor(_pixmap(160, 100))
    qtbot.addWidget(editor)
    editor.set_tool("rect")
    _ready(editor)

    _drag_scene(qtbot, editor, (15, 15), (55, 40))
    first = _first_item(editor, QGraphicsRectItem)
    assert first.isSelected()
    assert editor._handles
    assert editor._tool == "rect"
    handle = next(h for h in editor._handles if getattr(h, "_role", "") == "br")
    before = QRectF(first.rect())
    _drag_scene_points(qtbot, editor, handle.pos(), handle.pos() + QPointF(18, 12))
    assert len(_markup_items(editor)) == 1
    assert first.rect().right() > before.right()

    _drag_scene(qtbot, editor, (20, 75), (70, 92))
    rects = [item for item in _markup_items(editor) if isinstance(item, QGraphicsRectItem)]
    assert len(rects) == 2
    second = next(item for item in rects if item is not first)
    assert not first.isSelected()
    assert second.isSelected()
    assert any(getattr(h, "_target", None) is second for h in editor._handles)

    pos = editor._view.mapFromScene(QPointF(2, 2))
    qtbot.mouseClick(editor._view.viewport(), Qt.RightButton, pos=pos)
    assert not second.isSelected()
    assert editor._handles == []
    assert editor.isVisible()
    assert editor._tool == "rect"


def test_hollow_ellipse_interior_does_not_move_and_filled_ellipse_does_hit(qtbot):
    editor = MarkupEditor(_pixmap(180, 120))
    qtbot.addWidget(editor)
    ellipse = QGraphicsEllipseItem(QRectF(20, 20, 100, 60))
    ellipse.setPen(QPen(QColor("#e53935"), 4))
    ellipse.setBrush(QBrush(Qt.NoBrush))
    ellipse.setFlag(ellipse.ItemIsSelectable, True)
    editor._scene.addItem(ellipse)
    editor.set_zoom(1.0)

    assert editor.markup_item_at(QPointF(70, 50)) is None
    assert editor.hollow_markup_containing(QPointF(70, 50)) is ellipse
    assert editor.markup_item_at(QPointF(70, 20)) is ellipse

    editor.set_tool("select")
    _ready(editor)
    _drag_scene(qtbot, editor, (70, 50), (95, 70))
    assert ellipse.pos() == QPointF(0, 0)

    ellipse.setBrush(QBrush(QColor("#e53935")))
    assert editor.markup_item_at(QPointF(70, 50)) is ellipse


def test_number_hit_normalizes_to_the_group_and_draw_tools_do_not_move_it(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    number = editor.add_number_item(QRectF(40, 30, 0, 0))
    center = number.sceneBoundingRect().center()
    assert editor.markup_item_at(center) is number
    assert number.childItems()
    assert all(editor._as_markup_item(child) is number for child in number.childItems())
    editor.set_tool("select")
    _ready(editor)
    origin = QPointF(number.pos())

    _drag_scene(
        qtbot,
        editor,
        (center.x(), center.y()),
        (center.x() + 16, center.y() + 10),
    )

    assert number.pos() != origin
    assert editor._markup_items() == [number]
    editor._undo_stack.undo()
    assert number.pos() == origin
    editor.set_tool("arrow")
    _drag_scene(
        qtbot,
        editor,
        (center.x(), center.y()),
        (center.x() + 24, center.y() + 16),
    )
    assert number.pos() == origin
    assert any(isinstance(item, _ArrowAnnotationItem) for item in _markup_items(editor))
    assert editor._markup_items().count(number) == 1


def test_escape_cancels_a_crop_draft_before_the_crop_itself(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("crop")
    _ready(editor)
    _drag_scene(qtbot, editor, (10, 10), (50, 40))
    assert editor.active_crop_rect().isValid()
    viewport = editor._view.viewport()
    pos = editor._view.mapFromScene(QPointF(70, 60))
    qtbot.mousePress(viewport, Qt.LeftButton, pos=pos)
    assert editor._view._dragging_tool == "crop"
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    qtbot.mouseRelease(viewport, Qt.LeftButton, pos=pos)
    assert editor._view._dragging_tool is None
    assert editor.active_crop_rect().isValid()
    assert editor.isVisible()
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert not editor.active_crop_rect().isValid()
    assert editor.isVisible()


def test_escape_ladder_leaves_text_then_crop_then_selection(qtbot):
    calls = []
    editor = MarkupEditor(_pixmap(160, 100), on_done=calls.append)
    qtbot.addWidget(editor)
    _ready(editor)
    editor.set_active_crop_rect(QRectF(70, 12, 40, 24))
    text = editor.add_text_item(QPointF(16, 16), "peak")
    text.setSelected(True)
    assert editor._text_item_is_editing()

    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert not editor._text_item_is_editing()
    assert editor.active_crop_rect().isValid()
    assert text.isSelected()
    assert editor.isVisible()

    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert not editor.active_crop_rect().isValid()
    assert text.isSelected()

    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert not text.isSelected()
    assert text.scene() is editor._scene
    assert editor.isVisible()
    assert QApplication.activeModalWidget() is None
    QApplication.processEvents()
    assert not editor._undo_stack.isClean()

    _choose_close(editor, QMessageBox.Cancel)
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert editor.isVisible()
    assert text.toPlainText() == "peak"
    assert calls == []


def test_dirty_escape_cancel_keeps_annotations(qtbot):
    editor, rect, calls = _dirty_editor(qtbot)
    _choose_close(editor, QMessageBox.Cancel)
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert editor.isVisible()
    assert rect.scene() is editor._scene
    assert calls == []
    assert QApplication.activeModalWidget() is None


def test_dirty_escape_discard_closes_without_on_done(qtbot):
    editor, _rect, calls = _dirty_editor(qtbot)
    _choose_close(editor, QMessageBox.Discard)
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert not editor.isVisible()
    assert calls == []


def test_dirty_escape_finish_copy_calls_on_done_once(qtbot):
    editor, _rect, calls = _dirty_editor(qtbot)
    _choose_close(editor, QMessageBox.Save)
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert len(calls) == 1
    assert not calls[0].isNull()
    assert not editor.isVisible()
    assert editor._undo_stack.isClean()


def test_clean_escape_closes_without_a_dialog(qtbot):
    calls = []
    editor = MarkupEditor(_pixmap(), on_done=calls.append)
    qtbot.addWidget(editor)
    _ready(editor)
    assert editor._undo_stack.isClean()
    qtbot.keyClick(editor._view, Qt.Key_Escape)
    assert not editor.isVisible()
    assert calls == []
    assert QApplication.activeModalWidget() is None


def test_toolbar_close_on_dirty_editor_cancel_keeps_work(qtbot):
    editor, rect, calls = _dirty_editor(qtbot)
    _choose_close(editor, QMessageBox.Cancel)
    editor.findChild(QToolButton, "markupCloseButton").click()
    assert editor.isVisible()
    assert rect.scene() is editor._scene
    assert calls == []


def test_title_bar_close_confirms_and_cancel_keeps_the_editor(qtbot):
    editor, rect, calls = _dirty_editor(qtbot)
    handle = editor.windowHandle()
    assert handle is not None
    _choose_close(editor, QMessageBox.Cancel)
    handle.close()
    assert editor.isVisible()
    assert rect.scene() is editor._scene
    assert calls == []


def test_title_bar_finish_copy_calls_on_done_once(qtbot):
    editor, _rect, calls = _dirty_editor(qtbot)
    try:
        _choose_close(editor, QMessageBox.Save)
        editor.windowHandle().close()
        assert len(calls) == 1
        assert not editor.isVisible()
        assert editor._undo_stack.isClean()
    finally:
        _release_tracked_widget(qtbot, editor)


def test_title_bar_discard_closes_without_on_done(qtbot):
    editor, _rect, calls = _dirty_editor(qtbot)
    try:
        _choose_close(editor, QMessageBox.Discard)
        editor.windowHandle().close()
        assert not editor.isVisible()
        assert calls == []
    finally:
        _release_tracked_widget(qtbot, editor)


def test_programmatic_close_of_dirty_editor_does_not_prompt(qtbot):
    editor, _rect, calls = _dirty_editor(qtbot)
    editor.close()
    assert not editor.isVisible()
    assert calls == []
    assert QApplication.activeModalWidget() is None


def test_plain_enter_confirms_only_a_crop_and_ctrl_enter_finishes(qtbot):
    calls = []
    editor = MarkupEditor(_pixmap(120, 80), on_done=calls.append)
    qtbot.addWidget(editor)
    editor.add_rect_item(QRectF(8, 8, 20, 12))
    editor.set_tool("crop")
    _ready(editor)

    qtbot.keyClick(editor._view, Qt.Key_Return)
    qtbot.keyClick(editor._view, Qt.Key_Enter)
    assert calls == []
    assert editor.isVisible()
    assert not editor._undo_stack.isClean()

    _drag_scene(qtbot, editor, (10, 12), (70, 52))
    assert editor.active_crop_rect().isValid()
    qtbot.keyClick(editor._view, Qt.Key_Return)
    assert calls == []
    assert editor.isVisible()
    assert not editor.active_crop_rect().isValid()
    assert editor._background_item.pixmap().size().width() == 60
    assert editor._background_item.pixmap().size().height() == 40

    qtbot.keyClick(editor._view, Qt.Key_Return, modifier=Qt.ControlModifier)
    assert len(calls) == 1
    assert not editor.isVisible()
    assert editor._undo_stack.isClean()


def _show_zoomed(qtbot, width=1600, height=1200, zoom=2.0):
    """A view with scroll range on both axes, parked away from either limit."""
    editor = MarkupEditor(_pixmap(width, height))
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()
    editor.set_zoom(zoom)
    QApplication.processEvents()
    view = editor._view
    horizontal = view.horizontalScrollBar()
    vertical = view.verticalScrollBar()
    horizontal.setValue((horizontal.minimum() + horizontal.maximum()) // 2)
    vertical.setValue((vertical.minimum() + vertical.maximum()) // 2)
    QApplication.processEvents()
    return editor


def _send_viewport_mouse(viewport, kind, pos, button, buttons, modifiers=Qt.NoModifier):
    QApplication.sendEvent(
        viewport,
        QMouseEvent(kind, QPointF(pos), button, buttons, modifiers),
    )


def _send_viewport_wheel(
    viewport,
    pos,
    *,
    angle_y=120,
    pixel=QPoint(0, 0),
    modifiers=Qt.NoModifier,
):
    local = QPoint(int(pos.x()), int(pos.y()))
    QApplication.sendEvent(
        viewport,
        QWheelEvent(
            QPointF(local),
            QPointF(viewport.mapToGlobal(local)),
            pixel,
            QPoint(0, angle_y),
            Qt.NoButton,
            modifiers,
            Qt.NoScrollPhase,
            False,
        ),
    )


def _scroll_room(view, margin=40):
    horizontal = view.horizontalScrollBar()
    vertical = view.verticalScrollBar()
    return (
        horizontal.maximum() - horizontal.minimum() > margin
        and vertical.maximum() - vertical.minimum() > margin
        and horizontal.minimum() + margin < horizontal.value() < horizontal.maximum() - margin
        and vertical.minimum() + margin < vertical.value() < vertical.maximum() - margin
    )


def test_middle_drag_and_space_left_drag_scroll_with_the_pointer(qtbot):
    editor = _show_zoomed(qtbot)
    editor.set_tool("rect")
    view = editor._view
    viewport = view.viewport()
    before_items = len(_markup_items(editor))
    horizontal = view.horizontalScrollBar()
    vertical = view.verticalScrollBar()
    start = QPoint(220, 180)
    end = QPoint(256, 158)
    dx = end.x() - start.x()
    dy = end.y() - start.y()

    h0 = horizontal.value()
    v0 = vertical.value()
    scene_at_press = view.mapToScene(start)
    _send_viewport_mouse(
        viewport, QEvent.MouseButtonPress, start, Qt.MiddleButton, Qt.MiddleButton
    )
    _send_viewport_mouse(
        viewport, QEvent.MouseMove, end, Qt.NoButton, Qt.MiddleButton
    )
    _send_viewport_mouse(
        viewport, QEvent.MouseButtonRelease, end, Qt.MiddleButton, Qt.NoButton
    )

    assert horizontal.value() - h0 == -dx
    assert vertical.value() - v0 == -dy
    landed = view.mapFromScene(scene_at_press)
    assert abs(landed.x() - end.x()) <= 1
    assert abs(landed.y() - end.y()) <= 1
    assert len(_markup_items(editor)) == before_items

    h0 = horizontal.value()
    v0 = vertical.value()
    scene_at_press = view.mapToScene(start)
    QApplication.sendEvent(
        viewport, QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier)
    )
    _send_viewport_mouse(
        viewport, QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton
    )
    _send_viewport_mouse(
        viewport, QEvent.MouseMove, end, Qt.NoButton, Qt.LeftButton
    )
    _send_viewport_mouse(
        viewport, QEvent.MouseButtonRelease, end, Qt.LeftButton, Qt.NoButton
    )
    QApplication.sendEvent(
        viewport, QKeyEvent(QEvent.KeyRelease, Qt.Key_Space, Qt.NoModifier)
    )

    assert horizontal.value() - h0 == -dx
    assert vertical.value() - v0 == -dy
    landed = view.mapFromScene(scene_at_press)
    assert abs(landed.x() - end.x()) <= 1
    assert abs(landed.y() - end.y()) <= 1
    assert len(_markup_items(editor)) == before_items
    assert editor._tool == "rect"


def test_space_left_press_does_not_create_an_annotation(qtbot):
    editor = _show_zoomed(qtbot)
    editor.set_tool("rect")
    view = editor._view
    viewport = view.viewport()
    existing = editor.add_rect_item(QRectF(40, 40, 80, 50))
    origin = QPointF(existing.pos())
    before = len(_markup_items(editor))
    QApplication.sendEvent(
        viewport, QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier)
    )
    _drag_scene(qtbot, editor, (30, 30), (90, 80))
    assert len(_markup_items(editor)) == before
    assert existing.pos() == origin
    assert editor._view._dragging_tool is None
    QApplication.sendEvent(
        viewport, QKeyEvent(QEvent.KeyRelease, Qt.Key_Space, Qt.NoModifier)
    )

    _drag_scene(qtbot, editor, (30, 30), (90, 80))
    assert len(_markup_items(editor)) == before + 1


def test_shift_wheel_pans_horizontally(qtbot):
    editor = _show_zoomed(qtbot)
    view = editor._view
    viewport = view.viewport()
    horizontal = view.horizontalScrollBar()
    vertical = view.verticalScrollBar()
    zoom = editor._zoom
    width = editor._stroke_width
    lines = QApplication.wheelScrollLines()
    step = horizontal.singleStep()
    assert lines >= 1 and step >= 1
    notch = 120 * lines * step // 120
    pos = QPoint(viewport.width() // 3, viewport.height() // 3)

    h0 = horizontal.value()
    v0 = vertical.value()
    _send_viewport_wheel(viewport, pos, angle_y=120, modifiers=Qt.ShiftModifier)
    assert horizontal.value() - h0 == -notch
    assert vertical.value() == v0
    assert editor._zoom == zoom
    assert editor._stroke_width == width

    h1 = horizontal.value()
    _send_viewport_wheel(viewport, pos, angle_y=-120, modifiers=Qt.ShiftModifier)
    assert horizontal.value() - h1 == notch
    assert vertical.value() == v0
    assert editor._zoom == zoom


def test_trackpad_pixel_delta_without_ctrl_pans(qtbot):
    editor = _show_zoomed(qtbot)
    view = editor._view
    viewport = view.viewport()
    horizontal = view.horizontalScrollBar()
    vertical = view.verticalScrollBar()
    zoom = editor._zoom
    pos = QPoint(viewport.width() // 2, viewport.height() // 2)
    h0 = horizontal.value()
    v0 = vertical.value()
    _send_viewport_wheel(
        viewport,
        pos,
        angle_y=120,
        pixel=QPoint(24, -15),
        modifiers=Qt.NoModifier,
    )
    assert horizontal.value() - h0 == -24
    assert vertical.value() - v0 == 15
    assert editor._zoom == zoom
    assert editor._stroke_width == 4


def test_wheel_zoom_keeps_the_scene_point_under_the_pointer(qtbot):
    editor = _show_zoomed(qtbot, width=2400, height=1600, zoom=1.5)
    view = editor._view
    viewport = view.viewport()
    pos = QPoint(int(viewport.width() * 0.37), int(viewport.height() * 0.42))
    scene_point = view.mapToScene(pos)
    stroke = editor._stroke_width

    for modifiers in (Qt.NoModifier, Qt.ControlModifier):
        for _ in range(3):
            assert _scroll_room(view)
            before = editor._zoom
            _send_viewport_wheel(viewport, pos, angle_y=120, modifiers=modifiers)
            assert editor._zoom == pytest.approx(before * 1.15, rel=1e-9)
            landed = view.mapFromScene(scene_point)
            assert abs(landed.x() - pos.x()) <= 1
            assert abs(landed.y() - pos.y()) <= 1
            assert editor._stroke_width == stroke


def _press_and_move(editor, start, points):
    editor.show()
    viewport = editor._view.viewport()

    def _send(kind, scene_point, button, buttons):
        pos = editor._view.mapFromScene(QPointF(scene_point[0], scene_point[1]))
        QApplication.sendEvent(
            viewport,
            QMouseEvent(kind, QPointF(pos), button, buttons, Qt.NoModifier),
        )

    _send(QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton)
    for point in points:
        _send(QEvent.MouseMove, point, Qt.NoButton, Qt.LeftButton)


def _screen_square(editor, handle):
    rect = editor._view.transform().mapRect(handle.mapRectToScene(handle.rect()))
    return rect.width(), rect.height()


@pytest.mark.parametrize("zoom", [0.25, 1.0, 4.0])
def test_handles_are_nine_screen_pixels_at_every_zoom(qtbot, zoom):
    editor = MarkupEditor(_pixmap(400, 300))
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(80, 60, 90, 70))
    rect.setSelected(True)
    editor.set_zoom(zoom)
    editor.refresh_handles()
    assert editor._handles
    widths = set()
    heights = set()
    for handle in editor._handles:
        width, height = _screen_square(editor, handle)
        assert width == pytest.approx(9.0, abs=0.01)
        assert height == pytest.approx(9.0, abs=0.01)
        widths.add(round(width, 4))
        heights.add(round(height, 4))
    assert len(widths) == 1
    assert len(heights) == 1


def test_handle_hit_pad_stays_14_screen_pixels_across_zoom(qtbot):
    from mf4_analyzer.ui.markup.editor import _HANDLE_HIT_SCREEN_PX

    assert _HANDLE_HIT_SCREEN_PX == 14.0
    editor = MarkupEditor(_pixmap(400, 300))
    qtbot.addWidget(editor)
    rect = editor.add_rect_item(QRectF(80, 60, 90, 70))
    rect.setSelected(True)
    for zoom in (0.25, 1.0, 4.0):
        editor.set_zoom(zoom)
        editor.refresh_handles()
        corner = next(handle for handle in editor._handles if handle._role == "br")
        center = corner.sceneBoundingRect().center()
        tolerance = 14.0 / zoom
        assert editor.handle_at(center + QPointF(tolerance * 0.5, 0)) is not None
        assert editor.handle_at(center + QPointF(tolerance + 1.0, 0)) is None


@pytest.mark.parametrize(
    "tool,item_type",
    [
        ("arrow", _ArrowAnnotationItem),
        ("line", QGraphicsLineItem),
        ("rect", QGraphicsRectItem),
        ("pen", QGraphicsPathItem),
    ],
)
def test_draw_preview_matches_the_finished_mark(qtbot, tool, item_type):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_color(QColor("#059669"))
    editor.set_stroke_width(6)
    editor.set_tool(tool)
    _press_and_move(editor, (12, 14), [(70, 48)])
    preview = editor._view._preview
    assert type(preview) is item_type
    pen = preview.pen()
    finished = editor._pen()
    assert pen.style() == Qt.SolidLine
    assert pen.widthF() == pytest.approx(finished.widthF())
    assert pen.color().rgba() == finished.color().rgba()
    if tool == "arrow":
        head = preview._arrow_head()
        assert head.count() == 3
        assert head.at(0) != head.at(1)
    if tool == "rect":
        assert preview.brush().style() == Qt.NoBrush


def test_pen_preview_appends_each_new_segment(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("pen")
    _press_and_move(editor, (10, 10), [(20, 12), (28, 30), (40, 36)])
    path = editor._view._path
    assert path.elementCount() == 4
    assert path.elementAt(0).x == pytest.approx(10)
    assert path.elementAt(0).y == pytest.approx(10)
    assert path.elementAt(1).x == pytest.approx(20)
    assert path.elementAt(3).x == pytest.approx(40)
    assert path.elementAt(3).y == pytest.approx(36)


def test_crop_preview_and_rubber_band_stay_dashed(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.set_tool("crop")
    _press_and_move(editor, (8, 8), [(40, 30)])
    assert editor._view._preview.pen().style() == Qt.DashLine
    editor._view.cancel_in_progress_draft()

    editor.set_tool("select")
    _press_and_move(editor, (8, 8), [(50, 36)])
    band = editor._view._rubber_band
    assert band is not None
    assert band.pen().style() == Qt.DashLine


def test_stroke_width_is_clamped_to_1_through_24(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    for raw, expected in ((0, 1), (-3, 1), (1, 1), (24, 24), (25, 24), (100, 24)):
        editor.set_stroke_width(raw)
        assert editor._stroke_width == expected
    rect = editor.add_rect_item(QRectF(4, 4, 20, 12))
    rect.setSelected(True)
    editor.set_stroke_width(40)
    assert editor._stroke_width == 24
    assert rect.pen().widthF() == pytest.approx(24)


def test_bracket_keys_stay_inside_the_stroke_range(qtbot):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.show()
    editor.set_stroke_width(1)
    qtbot.keyClick(editor._view, Qt.Key_BracketLeft)
    assert editor._stroke_width == 1
    editor.set_stroke_width(24)
    qtbot.keyClick(editor._view, Qt.Key_BracketRight)
    assert editor._stroke_width == 24
    qtbot.keyClick(editor._view, Qt.Key_BracketLeft)
    assert editor._stroke_width == 23


def test_more_colors_applies_an_alpha_color_for_this_editor_session(qtbot, monkeypatch):
    from PyQt5.QtWidgets import QColorDialog

    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    chosen = QColor(12, 34, 56, 128)
    seen = {}

    def _fake_get_color(*args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs
        return QColor(chosen)

    monkeypatch.setattr(QColorDialog, "getColor", _fake_get_color)
    button = editor.findChild(QAbstractButton, "markupMoreColorsButton")
    assert button is not None and button.text() == "更多颜色…"
    button.click()

    options = seen["args"][3] if len(seen["args"]) > 3 else seen["kwargs"].get("options")
    assert int(options) & int(QColorDialog.ShowAlphaChannel)
    assert editor._color.rgba() == chosen.rgba()
    first = editor.add_rect_item(QRectF(2, 2, 10, 8))
    second = editor.add_rect_item(QRectF(20, 2, 10, 8))
    assert first.pen().color().rgba() == chosen.rgba()
    assert second.pen().color().rgba() == chosen.rgba()

    other = MarkupEditor(_pixmap())
    qtbot.addWidget(other)
    assert other._color.name().lower() == "#e53935"
    assert other._color.alpha() == 255


def test_more_colors_cancel_keeps_the_current_color(qtbot, monkeypatch):
    from PyQt5.QtWidgets import QColorDialog

    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    before = QColor(editor._color)

    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args, **_kwargs: QColor())
    editor.findChild(QAbstractButton, "markupMoreColorsButton").click()
    assert editor._color.rgba() == before.rgba()


def test_ctrl_s_marks_the_stack_clean_only_when_save_succeeds(qtbot, tmp_path, monkeypatch):
    editor = MarkupEditor(_pixmap())
    qtbot.addWidget(editor)
    editor.add_rect_item(QRectF(8, 8, 24, 16))
    _ready(editor)
    monkeypatch.setattr(MarkupEditor, "_get_save_path", lambda self: "")
    qtbot.keyClick(editor._view, Qt.Key_S, modifier=Qt.ControlModifier)
    assert not editor._undo_stack.isClean()
    assert editor.isVisible()

    dest = tmp_path / "marked.png"
    monkeypatch.setattr(MarkupEditor, "_get_save_path", lambda self, path=str(dest): path)
    qtbot.keyClick(editor._view, Qt.Key_S, modifier=Qt.ControlModifier)
    assert dest.is_file()
    assert editor._undo_stack.isClean()
    assert editor.isVisible()


def _stub_markup_work_area(monkeypatch, width, height):
    from mf4_analyzer.ui_kit.dialog_geometry import FrameInsets, IntRect

    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.dialog_geometry.resolve_available_rect",
        lambda **_kwargs: IntRect(0, 0, width, height),
    )
    monkeypatch.setattr(
        "mf4_analyzer.ui_kit.dialog_geometry.frame_insets_of",
        lambda _widget: FrameInsets(),
    )


def _return_to_event_loop():
    """WA_DeleteOnClose posts a deferred delete the plain processEvents flush skips."""
    loop = QEventLoop()
    QTimer.singleShot(0, loop.quit)
    loop.exec_()


def test_small_image_opens_at_zoom_one(qtbot, monkeypatch):
    _stub_markup_work_area(monkeypatch, 1920, 1080)
    editor = MarkupEditor(_pixmap(400, 300))
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()

    assert editor._zoom == pytest.approx(1.0)
    assert editor._view.transform().m11() == pytest.approx(1.0)
    assert editor._view.transform().m22() == pytest.approx(1.0)


def test_large_image_opens_inside_the_work_area_at_fit_zoom(qtbot, monkeypatch):
    from mf4_analyzer.ui_kit.dialog_geometry import SCREEN_MARGIN

    _stub_markup_work_area(monkeypatch, 1600, 900)
    editor = MarkupEditor(_pixmap(3840, 2160))
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()

    budget_w = 1600 - 2 * SCREEN_MARGIN
    budget_h = 900 - 2 * SCREEN_MARGIN
    assert editor.width() <= budget_w
    assert editor.height() <= budget_h
    assert editor.width() == budget_w
    assert editor.height() == budget_h
    assert editor._zoom < 1.0
    opened_at = editor._zoom
    editor._view.fitInView(editor._scene.sceneRect(), Qt.KeepAspectRatio)
    fitted = editor._view.transform().m11()
    assert fitted < 1.0
    assert opened_at == pytest.approx(fitted, rel=1e-6)


def test_markup_editor_content_minimum_is_720_by_480(qtbot, monkeypatch):
    _stub_markup_work_area(monkeypatch, 1920, 1080)
    editor = MarkupEditor(_pixmap(400, 300))
    qtbot.addWidget(editor)

    assert editor.minimumWidth() == 720
    assert editor.minimumHeight() == 480
    editor.resize(50, 50)
    assert editor.width() >= 720
    assert editor.height() >= 480


def test_close_destroys_editor_and_clears_the_main_window_handle(qtbot):
    from PyQt5 import sip

    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win._open_markup_editor(_pixmap(80, 60))
    editor = win._markup_editor
    assert editor is not None
    assert editor.testAttribute(Qt.WA_DeleteOnClose)
    handle = editor.windowHandle()
    assert handle is not None
    assert handle.transientParent() is None

    editor.close()
    assert not editor.isVisible()
    _return_to_event_loop()
    assert sip.isdeleted(editor)
    assert win._markup_editor is None

    win._open_markup_editor(_pixmap(90, 40))
    replacement = win._markup_editor
    assert replacement is not None
    assert not sip.isdeleted(replacement)
    win._markup_editor = editor
    win._open_markup_editor(_pixmap(70, 50))
    assert win._markup_editor is not editor
    assert not sip.isdeleted(win._markup_editor)


def test_second_open_while_dirty_shows_the_existing_confirm(qtbot):
    from PyQt5 import sip

    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win._open_markup_editor(_pixmap(400, 300))
    editor = win._markup_editor
    editor.add_rect_item(QRectF(12, 12, 36, 20))
    assert not editor._undo_stack.isClean()

    _choose_close(editor, QMessageBox.Cancel)
    win._open_markup_editor(_pixmap(320, 200, color="#abcabc"))
    assert win._markup_editor is editor
    assert editor.isVisible()
    assert QApplication.activeModalWidget() is None

    _choose_close(editor, QMessageBox.Discard)
    win._open_markup_editor(_pixmap(320, 200, color="#abcabc"))
    replacement = win._markup_editor
    assert replacement is not editor
    assert replacement._background_item.pixmap().size().width() == 320
    assert replacement._background_item.pixmap().size().height() == 200
    _return_to_event_loop()
    assert sip.isdeleted(editor)
    assert win._markup_editor is replacement


@pytest.mark.parametrize('event_type', [QEvent.FocusOut, QEvent.WindowDeactivate, QEvent.Hide])
@pytest.mark.parametrize('target', ['view', 'editor'])
def test_space_pan_clears_when_view_loses_focus_or_visibility(qtbot, event_type, target):
    editor = MarkupEditor(_pixmap(600, 400))
    qtbot.addWidget(editor)
    editor.show()
    QApplication.processEvents()
    editor.set_tool('rect')
    view = editor._view
    viewport = view.viewport()
    QApplication.sendEvent(viewport, QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier))
    _send_viewport_mouse(viewport, QEvent.MouseButtonPress, QPoint(100, 100), Qt.LeftButton, Qt.LeftButton)
    QApplication.sendEvent(view if target == "view" else editor, QEvent(event_type))
    assert not view._space_down
    assert view._pan_button is None
    assert view._pan_pos is None
    _send_viewport_mouse(viewport, QEvent.MouseButtonPress, QPoint(100, 100), Qt.LeftButton, Qt.LeftButton)
    assert view._pan_button is None
    assert view._dragging_tool == 'rect'
    view.cancel_in_progress_draft()
