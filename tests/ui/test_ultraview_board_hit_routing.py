"""Select-tool hit routing: Connector/Stroke go through classify_press."""
from __future__ import annotations

from pathlib import Path
import ast

import pytest

from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QContextMenuEvent, QMouseEvent
from PyQt5.QtTest import QSignalSpy, QTest
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.chart_stack.ultraview.author_edits import (
    apply_author_intent,
    apply_author_update,
)
from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import board_point_to_pixels
from mf4_analyzer.ui.chart_stack.ultraview.author_selection import translate_object
from mf4_analyzer.ui.chart_stack.ultraview.author_tools import (
    HIT_RESIZE_HANDLE,
    TOOL_DRAW,
    TOOL_SELECT,
    AuthorKey,
    AuthorNudgeIntent,
)
from mf4_analyzer.ui.ultraview_state import (
    BoardBox,
    BoardPoint,
    ConnectorEndpoint,
    ConnectorObject,
    ShapeObject,
    StickyObject,
    StrokeObject,
    TextObject,
)
from tests.ui.test_ultraview_page import _Harness, _prepare_free_grid, _send_mouse_move


def _send(widget, etype, pos: QPoint, *, buttons=Qt.LeftButton, mods=Qt.NoModifier) -> None:
    event = QMouseEvent(
        etype,
        pos,
        widget.mapToGlobal(pos),
        Qt.LeftButton,
        buttons,
        mods,
    )
    QApplication.sendEvent(widget, event)
    QApplication.processEvents()


def _pixel(free, x: float, y: float) -> QPoint:
    mapped = board_point_to_pixels(
        (x, y),
        free.metrics(),
        origin_offset=free.author_paint_layer().model().origin_offset,
    )
    assert mapped is not None
    return QPoint(int(round(mapped[0])), int(round(mapped[1])))


def test_select_hits_connector_over_card_and_card_beside_it(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "hit-0")
    placement = harness.board.free_grid[0]
    rect = placement.rect
    mid_y = float(rect.row) + float(rect.row_span) / 2.0
    start_x = max(0.25, float(rect.column) - 3.0)
    end_x = float(rect.column) + float(rect.column_span) + 4.0
    line = ConnectorObject(
        "line-cross",
        "connector",
        start=ConnectorEndpoint(BoardPoint(start_x, mid_y)),
        end=ConnectorEndpoint(BoardPoint(end_x, mid_y)),
        route="straight",
        end_head="arrow",
    )
    harness.board.author_objects = [line]
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    harness.page.interaction().set_active_tool(TOOL_SELECT)
    past_card = float(rect.column) + float(rect.column_span) + 2.0
    QTest.mouseClick(free, Qt.LeftButton, Qt.NoModifier, _pixel(free, past_card, mid_y))
    QApplication.processEvents()
    assert harness.page.interaction().author_selection_ids() == frozenset({"line-cross"})
    # Click the card well above the connector corridor.
    local = QPoint(40, 12)
    QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, local)
    QApplication.processEvents()
    refs = harness.page.interaction().card_selection()
    assert any(ref.view_id == "hit-0" for ref in refs)
    assert "line-cross" not in harness.page.interaction().author_selection_ids()


def test_select_clicks_stroke_and_shows_ink_toolbar(qtbot):
    harness = _Harness(qtbot)
    free, _cards = _prepare_free_grid(harness, qtbot, "ink-0")
    stroke = StrokeObject(
        "ink-1",
        "stroke",
        points=(BoardPoint(1.0, 1.0), BoardPoint(6.0, 1.0)),
        tool="pen",
        palette="ink",
        width_px_100=8,
    )
    harness.board.author_objects = [stroke]
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    harness.page.interaction().set_active_tool(TOOL_SELECT)
    QTest.mouseClick(free, Qt.LeftButton, Qt.NoModifier, _pixel(free, 3.0, 1.0))
    QApplication.processEvents()
    harness.page._refresh_author_toolbar()
    QApplication.processEvents()
    assert harness.page.interaction().author_selection_ids() == frozenset({"ink-1"})
    toolbar = harness.page.selection_toolbar()
    assert toolbar.isVisible()
    assert toolbar.kind() == "stroke"


def _apply_updates(harness) -> None:
    def _on_update(intent) -> None:
        # Mirror UltraViewCoordinator._on_author_update: a body drag emits an
        # AuthorNudgeIntent on this signal and production routes it to the
        # batch path (apply_author_intent), not apply_author_update.
        if isinstance(intent, AuthorNudgeIntent):
            apply_author_intent(harness.board, intent)
        else:
            apply_author_update(harness.board, intent)
        harness.page.set_board(harness.board)

    harness.page.author_update_requested.connect(_on_update)


def test_select_connector_end_handle_classifies_and_drags(qtbot):
    harness = _Harness(qtbot)
    free, _cards = _prepare_free_grid(harness, qtbot, "h-0")
    _apply_updates(harness)
    line = ConnectorObject(
        "line-h",
        "connector",
        start=ConnectorEndpoint(BoardPoint(1.0, 18.0)),
        end=ConnectorEndpoint(BoardPoint(8.0, 18.0)),
        route="straight",
        end_head="arrow",
    )
    harness.board.author_objects = [line]
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    harness.page.interaction().set_active_tool(TOOL_SELECT)
    harness.page.interaction().select_only_author("line-h")
    free.sync_selection_projection()
    QApplication.processEvents()
    end = _pixel(free, 8.0, 18.0)
    hit = free.classify_press(end)
    assert hit.kind == HIT_RESIZE_HANDLE
    assert isinstance(hit.item, AuthorKey)
    assert hit.item.object_id == "line-h"
    assert hit.handle == "end"
    dest = end + QPoint(120, 40)
    _send(free, QEvent.MouseButtonPress, end, mods=Qt.ControlModifier)
    _send(free, QEvent.MouseMove, dest, buttons=Qt.LeftButton, mods=Qt.ControlModifier)
    _send(free, QEvent.MouseButtonRelease, dest, buttons=Qt.NoButton, mods=Qt.ControlModifier)
    item = next(
        obj for obj in harness.board.author_objects if getattr(obj, "object_id", "") == "line-h"
    )
    assert item.end.point.x > 8.0
    assert item.end.target is None


def test_select_text_body_drag_moves_box(qtbot):
    harness = _Harness(qtbot)
    free, _cards = _prepare_free_grid(harness, qtbot, "txt-0")
    _apply_updates(harness)
    note = TextObject(
        "text-h",
        "text",
        box=BoardBox(2.0, 12.0, 6.0, 2.0),
        text="拖动",
    )
    harness.board.author_objects = [note]
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    harness.page.interaction().set_active_tool(TOOL_SELECT)
    start = _pixel(free, 5.0, 13.0)
    dest = start + QPoint(80, 0)
    _send(free, QEvent.MouseButtonPress, start)
    _send(free, QEvent.MouseMove, dest, buttons=Qt.LeftButton)
    _send(free, QEvent.MouseButtonRelease, dest, buttons=Qt.NoButton)
    item = next(
        obj for obj in harness.board.author_objects if getattr(obj, "object_id", "") == "text-h"
    )
    assert item.box.x > 2.0


def _page_class_bases() -> list[str]:
    path = (
        Path(__file__).resolve().parents[2]
        / "mf4_analyzer"
        / "ui"
        / "chart_stack"
        / "ultraview"
        / "page.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "UltraViewPage":
            names = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    names.append(base.id)
                elif isinstance(base, ast.Attribute):
                    names.append(base.attr)
            return names
    raise AssertionError("UltraViewPage class not found")


def test_ultraview_page_does_not_inherit_board_pointer_mixin():
    assert _page_class_bases() == ["QWidget"]
    from mf4_analyzer.ui.chart_stack.ultraview.page import UltraViewPage
    from mf4_analyzer.ui.chart_stack.ultraview.board_pointer import PointerRouter

    assert PointerRouter not in UltraViewPage.__mro__
    assert UltraViewPage.__bases__[0].__name__ == "QWidget"


def test_page_pointer_tool_armed_forwarder(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    page.interaction().set_active_tool(TOOL_SELECT)
    assert page._pointer_tool_armed(TOOL_SELECT)
    assert not page._pointer_tool_armed(TOOL_DRAW)
    page.interaction().set_active_tool(TOOL_DRAW)
    assert page._pointer_tool_armed(TOOL_DRAW)
    assert page.pointer_router() is page._pointer_router
    assert page.pointer_router()._interaction is page.interaction()


def _over_card(qtbot, item):
    harness = _Harness(qtbot)
    free, _ = _prepare_free_grid(harness, qtbot, "below")
    harness.board.author_objects = [item]
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    _apply_updates(harness)
    return harness, free, harness.page.card_widget("time", "below")


def _receiver(free, point):
    child = free.childAt(point)
    assert child is not None and child.objectName() == "ultraViewCardImage"
    return child, child.mapFrom(free, point)


@pytest.mark.parametrize("item", [
    StickyObject("top", "sticky", box=BoardBox(3, 2, 6, 3), text="11"),
    TextObject("top", "text", box=BoardBox(3, 2, 6, 3), text="label"),
    ShapeObject("top", "shape", shape="rounded_rectangle", box=BoardBox(3, 2, 6, 3)),
    StrokeObject("top", "stroke", points=(BoardPoint(3, 3), BoardPoint(9, 3))),
    ConnectorObject("top", "connector", start=ConnectorEndpoint(BoardPoint(3, 3)),
                    end=ConnectorEndpoint(BoardPoint(9, 3))),
], ids=lambda item: type(item).__name__)
def test_card_image_press_and_drag_choose_visible_component(qtbot, item):
    h, free, card = _over_card(qtbot, item)
    before = tuple(h.board.free_grid)
    signals = QSignalSpy(card.selected)
    child, pos = _receiver(free, _pixel(free, 5, 3))
    _send_mouse_move(child, pos, buttons=Qt.NoButton)
    assert child.cursor().shape() != Qt.SizeAllCursor
    QTest.mouseClick(child, Qt.LeftButton, pos=pos)
    QApplication.processEvents()
    assert h.page.interaction().selection() == {AuthorKey("top")}
    assert not free.author_controller().has_geometry_session()
    _send_mouse_move(child, pos, buttons=Qt.NoButton)
    assert child.cursor().shape() == Qt.SizeAllCursor
    assert not signals
    QTest.mouseClick(child, Qt.LeftButton, Qt.ShiftModifier, pos)
    assert not h.page.interaction().selection()
    assert child.cursor().shape() != Qt.SizeAllCursor
    QTest.mousePress(child, Qt.LeftButton, pos=pos)
    assert not free.gesture().is_armed()
    dest = child.mapFrom(free, _pixel(free, 6, 3))
    _send_mouse_move(child, dest)
    QTest.mouseRelease(child, Qt.LeftButton, pos=dest)
    QApplication.processEvents()
    assert h.board.author_objects[0] == translate_object(item, 1.0, 0.0)
    assert tuple(h.board.free_grid) == before
    assert not free.author_controller().has_geometry_session()
    assert not signals


def test_component_across_card_edge_moves_and_resizes_from_image(qtbot):
    item = ShapeObject("top", "shape", shape="rounded_rectangle", box=BoardBox(3, 2, 6, 6))
    h, free, card = _over_card(qtbot, item)
    h.page.interaction().select_only_author("top")
    free.sync_selection_projection()
    _send_mouse_move(free, _pixel(free, 6, 7), buttons=Qt.NoButton)
    assert free.cursor().shape() == Qt.SizeAllCursor
    child, pos = _receiver(free, _pixel(free, 6, 2))
    _send_mouse_move(child, pos, buttons=Qt.NoButton)
    assert child.cursor().shape() == Qt.SizeVerCursor
    QTest.mousePress(child, Qt.LeftButton, pos=pos)
    dest = _pixel(free, 6, 3)
    _send_mouse_move(free, dest)
    QTest.mouseRelease(free, Qt.LeftButton, pos=dest)
    assert h.board.author_objects[0].box.height < 6
    assert not card.model().selected
    _send_mouse_move(free, _pixel(free, 10, 7), buttons=Qt.NoButton)
    assert free.cursor().shape() == Qt.ArrowCursor


def test_card_image_double_click_edits_sticky_and_right_click_uses_author_actions(qtbot, monkeypatch):
    h, free, card = _over_card(qtbot, StickyObject("top", "sticky", box=BoardBox(3, 2, 6, 3), text="11"))
    child, pos = _receiver(free, _pixel(free, 5, 3))
    menus = []

    def capture(menu, point, **kwargs):
        menus.append((point, [action.data() for action in menu.actions()]))
        menu.deleteLater()

    monkeypatch.setattr(h.page, "_exec_native_menu", capture)
    point = child.mapToGlobal(pos)
    QApplication.sendEvent(card, QContextMenuEvent(QContextMenuEvent.Mouse, card.mapFromGlobal(point), point))
    assert menus and menus[0][0] == point and "z_front" in menus[0][1]
    assert h.page.interaction().selection() == {AuthorKey("top")}
    QTest.mouseDClick(child, Qt.LeftButton, pos=pos)
    assert free.sticky_note_widget().is_editing()
    assert h.page._filled_card is None
    free.sticky_note_widget().cancel()


def test_locked_component_over_card_does_not_offer_move(qtbot):
    h, free, _ = _over_card(qtbot, StickyObject("top", "sticky", locked=True,
                                               box=BoardBox(3, 2, 6, 3), text="11"))
    child, pos = _receiver(free, _pixel(free, 5, 3))
    QTest.mouseClick(child, Qt.LeftButton, pos=pos)
    _send_mouse_move(child, pos, buttons=Qt.NoButton)
    assert h.page.interaction().selection() == {AuthorKey("top")}
    assert child.cursor().shape() != Qt.SizeAllCursor


def test_lost_button_cancels_component_move_over_card(qtbot):
    item = ShapeObject("top", "shape", box=BoardBox(3, 2, 6, 3))
    h, free, _ = _over_card(qtbot, item)
    child, pos = _receiver(free, _pixel(free, 5, 3))
    QTest.mousePress(child, Qt.LeftButton, pos=pos)
    dest = _pixel(free, 6, 3)
    _send_mouse_move(free, dest)
    assert free.author_controller().has_geometry_session()
    _send_mouse_move(free, dest, buttons=Qt.NoButton)
    assert not free.author_controller().has_geometry_session()
    QTest.mouseRelease(free, Qt.LeftButton, pos=dest)
    assert h.board.author_objects == [item]


@pytest.mark.parametrize("point", [(6, 7), (6, 3)], ids=["blank-board", "over-card"])
def test_component_press_closes_open_panels_wherever_it_is_hit(qtbot, point):
    item = ShapeObject("top", "shape", shape="rounded_rectangle", box=BoardBox(3, 2, 6, 6))
    h, free, _ = _over_card(qtbot, item)
    h.page._author_ui.show_sticky_popover()
    QApplication.processEvents()
    assert h.page.canvas_host().active_overlay() is not None
    target = _pixel(free, *point)
    child = free.childAt(target) or free
    QTest.mouseClick(child, Qt.LeftButton, pos=child.mapFrom(free, target))
    assert h.page.canvas_host().active_overlay() is None
    assert h.page.interaction().selection() == {AuthorKey("top")}
