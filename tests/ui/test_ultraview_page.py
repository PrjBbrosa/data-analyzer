"""UltraView page harness: library, cards, tray, drag, focus (UV-A02/A06–A12)."""
from __future__ import annotations

import ast
import logging
from dataclasses import dataclass
from pathlib import Path

import pytest
from PyQt5 import sip
from PyQt5.QtCore import QByteArray, QCoreApplication, QEvent, QMimeData, QPoint, QRect, QSize, Qt
from PyQt5.QtGui import QColor, QContextMenuEvent, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QImage, QKeySequence, QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QGraphicsDropShadowEffect,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QToolButton,
    QWidget,
)

from mf4_analyzer.ui.chart_stack.ultraview.layouts import (
    BOARD_PADDING,
    MIN_CARD_CHROME_HEIGHT,
    SLOT_GUTTER,
    slot_rects,
)
from mf4_analyzer.ui.chart_stack.ultraview import widgets as uv_widgets
from mf4_analyzer.ui.chart_stack.ultraview import free_grid_board as uv_free_grid
from mf4_analyzer.ui.chart_stack.ultraview.free_grid import (
    LAYOUT_MOVE,
    LayoutPlan,
    LayoutRejectReason,
    clamp_rect,
    legal_grid_rect,
    rect_to_pixels,
)
from mf4_analyzer.ui.chart_stack.ultraview.floating_layout import (
    BOARD_ISLAND_MAX_WIDTH,
    DEFAULT_NAVIGATION_ISLAND_SIZE,
    GLOBAL_ISLAND_WIDTH,
    ISLAND_HEIGHT,
    RAIL_CONTENT_HEIGHT,
    RAIL_WIDTH,
    STATUS_ISLAND_WIDTH,
)
from mf4_analyzer.ui.chart_stack.ultraview.chrome import PANEL_FILTER, PANEL_LAYOUT, PANEL_LIBRARY, PANEL_UNPLACED, PANEL_BOARDS
from mf4_analyzer.ui.chart_stack.ultraview.feedback import COPY, CONTINUE_EXPAND, format_rearranged
from mf4_analyzer.ui.chart_stack.ultraview.ghost_overlay import PREVIEW_DISPLACED_WARNING
from mf4_analyzer.ui.chart_stack.ultraview.page import (
    BOARD_MENU_ARRANGE,
    BOARD_MENU_COMPACT,
    BOARD_MENU_COPY,
    BOARD_MENU_EXPORT,
    BOARD_MENU_FIT,
    BOARD_MENU_OBJECT_NAME,
    BOARD_MENU_OVERVIEW,
    BOARD_MENU_RESET,
    BOARD_MENU_UNDO_ARRANGE,
    UltraViewPage,
)
from mf4_analyzer.ui.chart_stack.ultraview.widgets import (
    BoardSwitcher,
    FEEDBACK_NO_LEGAL_LAYOUT,
    FEEDBACK_OUT_OF_GRID,
    LIBRARY_DEFAULT_WIDTH,
    MISSING_CARD_COPY,
    LibraryRow,
    UltraViewCard,
    UnplacedTray,
    extract_ref_strings,
    make_ref_mime,
)
from mf4_analyzer.ui.ultraview_state import (
    MAX_UI_BOARDS,
    SAFETY_COLUMN_MAX,
    SAFETY_COLUMN_MIN,
    SAFETY_ROW_MAX,
    LAYOUT_SLOTS,
    SOURCE_SECTIONS,
    STATUS_MISSING,
    STATUS_ORPHANED,
    STATUS_STALE,
    STATUS_FRESH,
    ULTRAVIEW_REF_MIME,
    FreeGridPlacement,
    GridRect,
    LAYOUT_MODE_FREE_GRID,
    LAYOUT_MODE_TEMPLATE,
    UltraViewRef,
    _legal_grid_rect,
    add_ref,
    board_to_payload,
    create_board,
    default_board,
    default_workspace,
    first_empty_slot,
    free_grid_placement_for,
    free_grid_to_template,
    make_ref,
    membership_set,
    move_to_unplaced,
    place_free_grid_from_unplaced,
    place_from_unplaced,
    rebind_ref,
    remove_ref,
    reorder_board,
    replace_slot,
    set_layout,
    slot_occupant,
    swap_slots,
    template_to_free_grid,
)
from mf4_analyzer.ui_kit import load_stylesheet

PAGE_DIR = (
    Path(__file__).resolve().parents[2]
    / "mf4_analyzer"
    / "ui"
    / "chart_stack"
    / "ultraview"
)


@dataclass
class FakePreview:
    ref: UltraViewRef
    image: QImage | None = None
    captured_digest: str | None = None
    title: str = ""
    source_summary: str = ""
    tab_color: str = "#2d7ff9"
    axis_kind: str = "time"
    x_unit: str = "s"
    x_range: tuple[float, float] | None = (0.0, 10.0)


def _image(width=48, height=32, color="#2d7ff9") -> QImage:
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(QColor(color))
    return image


def _rows() -> list[LibraryRow]:
    rows = []
    names = {
        "time": "道路输入",
        "fft": "共振检查",
        "fft_time": "瞬态频移",
        "frf": "基线 H1",
        "order": "2–8 阶总览",
    }
    for section in SOURCE_SECTIONS:
        rows.append(
            LibraryRow(
                section=section,
                view_id=f"{section}-1",
                name=names[section],
                tab_color="#2d7ff9",
                status=STATUS_MISSING,
                on_board=False,
                source_summary=f"{section}-src",
            )
        )
        rows.append(
            LibraryRow(
                section=section,
                view_id=f"{section}-2",
                name=f"{names[section]} B",
                tab_color="#1098ad",
                status=STATUS_MISSING,
                on_board=False,
                source_summary=f"{section}-alt",
            )
        )
    return rows


def _mime(section: str, view_id: str) -> QMimeData:
    return make_ref_mime(section, view_id)


def _enter(mime: QMimeData, pos: QPoint | None = None) -> QDragEnterEvent:
    event = QDragEnterEvent(
        pos or QPoint(8, 8), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    event._mime_ref = mime
    return event


def _drop(mime: QMimeData, pos: QPoint | None = None) -> QDropEvent:
    event = QDropEvent(
        pos or QPoint(8, 8), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    event._mime_ref = mime
    return event


def _move(mime: QMimeData, pos: QPoint | None = None) -> QDragMoveEvent:
    event = QDragMoveEvent(
        pos or QPoint(8, 8), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    event._mime_ref = mime
    return event


def _leave() -> QDragLeaveEvent:
    return QDragLeaveEvent()


def _is_drop_active(widget: QWidget) -> bool:
    return widget.property("dropActive") in (True, "true")


def _sample_pixel(widget: QWidget, x: int, y: int) -> QColor:
    image = widget.grab().toImage()
    return QColor(image.pixel(max(0, min(x, image.width() - 1)), max(0, min(y, image.height() - 1))))


def _centre_pixel(widget: QWidget) -> QColor:
    return _sample_pixel(widget, widget.width() // 2, widget.height() // 2)


def _chroma(color: QColor) -> float:
    """How loud a colour reads, as Qt-HSV ``S * V`` == ``(max - min) / 255`` of RGB.

    Saturation alone cannot express "calm": a dark forest green and a Tailwind alert
    green both sit near S 0.5-0.8, and the alert one is loud only because it is *also*
    bright. ``S * V`` separates them, and it is linear in RGB so antialiased blends
    between two calm colours stay calm (no overshoot).
    """
    return color.saturationF() * color.valueF()


def _loudest_pixel(widget: QWidget) -> QColor:
    """The most colourful pixel anywhere in ``widget`` — fill, border and ink alike."""
    image = widget.grab().toImage()
    worst = QColor(image.pixel(0, 0))
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = QColor(image.pixel(x, y))
            if _chroma(pixel) > _chroma(worst):
                worst = pixel
    return worst


def _hue_gap(left: QColor, right: QColor) -> float:
    """Shortest distance between two hues on the colour wheel, in degrees."""
    assert left.hue() >= 0, f"{left.name()} is achromatic, it has no hue to compare"
    assert right.hue() >= 0, f"{right.name()} is achromatic, it has no hue to compare"
    delta = abs(left.hue() - right.hue()) % 360
    return min(delta, 360 - delta)


def _dense_rows() -> list[LibraryRow]:
    """The shape from the plan's §1 probe: 4 time Views plus one of each other kind.

    Concentrating rows in one section is what exposed the clipping — a section card
    tall enough to be the one QVBoxLayout squeezes when the body minimum is too small.
    """
    meta = "Rte_TAS_mTorsionBarTorque_xds16, Rte_TLC_mSumLimMotorTorque_xds16"
    rows = [
        LibraryRow(
            section="time",
            view_id=f"t{index}",
            name=f"View {index + 1}",
            tab_color="#3B82F6",
            status=STATUS_MISSING,
            on_board=False,
            source_summary=meta,
        )
        for index in range(4)
    ]
    rows += [
        LibraryRow(
            section=section,
            view_id=f"{section}-only",
            name="View 1",
            tab_color="#3B82F6",
            status=STATUS_MISSING,
            on_board=False,
            source_summary="EPS_1_CRC",
        )
        for section in ("fft", "fft_time", "frf", "order")
    ]
    return rows


class _Harness:
    def __init__(self, qtbot):
        self.board = default_board()
        self.page = UltraViewPage()
        qtbot.addWidget(self.page)
        self.page.resize(1600, 900)
        self.page.show()
        self.added: list[tuple[str, str]] = []
        self.replaced: list[tuple[str, str, str]] = []
        self.swapped: list[tuple[str, str]] = []
        self.placed: list[tuple[str, str, str]] = []
        self.grid_replaced: list[tuple[str, str, str, str]] = []
        self.grid_inserted: list[tuple[str, str, object]] = []
        self.unplaced: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str]] = []
        self.opened: list[tuple[str, str]] = []
        self.synced: list[tuple[str, str]] = []
        self.focused: list[tuple[str, str]] = []
        self.armed: list[tuple[str, str]] = []
        self.rebound: list[tuple[str, str, str, str]] = []
        self.located: list[tuple[str, str]] = []
        self.copied_cards: list[tuple[str, str]] = []
        self.copied_board = 0
        self.exports: list[int] = []
        self.auto_arrange = 0
        self.compact_arrange = 0
        self.grid_undo = 0
        self.filters: list[str] = []
        self.layouts: list[str] = []
        self.free_grid: list[bool] = []
        self.ratio_steps: list[int] = []
        self.page.add_ref_requested.connect(self._on_add)
        self.page.replace_slot_requested.connect(self._on_replace)
        self.page.swap_slots_requested.connect(self._on_swap)
        self.page.place_from_unplaced_requested.connect(self._on_place)
        self.page.free_grid_insert_requested.connect(self._on_grid_insert)
        self.page.free_grid_replace_requested.connect(self._on_grid_replace)
        self.page.move_to_unplaced_requested.connect(self._on_unplaced)
        self.page.remove_ref_requested.connect(self._on_remove)
        self.page.open_source_requested.connect(self._record_open)
        self.page.sync_requested.connect(self._record_sync)
        self.page.focus_requested.connect(self._record_focus)
        self.page.rebind_arm_requested.connect(self._record_arm)
        self.page.rebind_ref_requested.connect(self._on_rebind)
        self.page.locate_ref_requested.connect(self._record_locate)
        self.page.copy_card_image_requested.connect(self._record_copy_card)
        self.page.copy_board_requested.connect(self._record_copy_board)
        self.page.export_png_requested.connect(self._record_export)
        self.page.auto_arrange_requested.connect(self._record_auto_arrange)
        self.page.compact_arrange_requested.connect(self._record_compact_arrange)
        self.page.free_grid_undo_requested.connect(self._record_grid_undo)
        self.page.compare_filter_changed.connect(self._record_filter)
        self.page.layout_changed.connect(self._record_layout)
        self.page.free_grid_toggled.connect(self._record_free_grid)
        self.page.ratio_nudge_requested.connect(self._record_ratio)
        self.page.set_library_rows(_rows())
        self.page.set_board(self.board)

    def _on_add(self, section: str, view_id: str) -> None:
        self.added.append((section, view_id))
        add_ref(self.board, make_ref(section, view_id))
        self.page.set_board(self.board)

    def _on_replace(self, slot_id: str, section: str, view_id: str) -> None:
        self.replaced.append((slot_id, section, view_id))
        replace_slot(self.board, slot_id, make_ref(section, view_id))
        self.page.set_board(self.board)

    def _on_swap(self, slot_a: str, slot_b: str) -> None:
        self.swapped.append((slot_a, slot_b))
        swap_slots(self.board, slot_a, slot_b)
        self.page.set_board(self.board)

    def _on_place(self, slot_id: str, section: str, view_id: str) -> None:
        self.placed.append((slot_id, section, view_id))
        place_from_unplaced(self.board, slot_id, make_ref(section, view_id))
        self.page.set_board(self.board)

    def _on_grid_insert(self, section: str, view_id: str, anchor: object) -> None:
        self.grid_inserted.append((section, view_id, anchor))
        ref = make_ref(section, view_id)
        if ref in self.board.unplaced:
            place_free_grid_from_unplaced(self.board, ref, preferred_anchor=anchor)
        else:
            add_ref(self.board, ref, preferred_anchor=anchor)
        self.page.set_board(self.board)

    def _on_grid_replace(
        self, target_section: str, target_view_id: str, source_section: str, source_view_id: str
    ) -> None:
        self.grid_replaced.append(
            (target_section, target_view_id, source_section, source_view_id)
        )

    def _on_unplaced(self, section: str, view_id: str) -> None:
        self.unplaced.append((section, view_id))
        move_to_unplaced(self.board, make_ref(section, view_id))
        self.page.set_board(self.board)

    def _on_remove(self, section: str, view_id: str) -> None:
        self.removed.append((section, view_id))
        remove_ref(self.board, make_ref(section, view_id))
        self.page.set_board(self.board)

    def _record_open(self, section: str, view_id: str) -> None:
        self.opened.append((section, view_id))

    def _record_sync(self, section: str, view_id: str) -> None:
        self.synced.append((section, view_id))

    def _record_focus(self, section: str, view_id: str) -> None:
        self.focused.append((section, view_id))

    def _record_arm(self, section: str, view_id: str) -> None:
        self.armed.append((section, view_id))

    def _on_rebind(
        self, old_section: str, old_view_id: str, new_section: str, new_view_id: str
    ) -> None:
        self.rebound.append((old_section, old_view_id, new_section, new_view_id))
        rebind_ref(
            self.board,
            make_ref(old_section, old_view_id),
            make_ref(new_section, new_view_id),
        )
        self.page.set_board(self.board)

    def _record_locate(self, section: str, view_id: str) -> None:
        self.located.append((section, view_id))

    def _record_copy_card(self, section: str, view_id: str) -> None:
        self.copied_cards.append((section, view_id))

    def _record_copy_board(self) -> None:
        self.copied_board += 1

    def _record_export(self, scale: int) -> None:
        self.exports.append(int(scale))

    def _record_auto_arrange(self) -> None:
        self.auto_arrange += 1

    def _record_compact_arrange(self) -> None:
        self.compact_arrange += 1

    def _record_grid_undo(self) -> None:
        self.grid_undo += 1

    def _record_filter(self, filter_id: str) -> None:
        self.filters.append(filter_id)

    def _record_layout(self, layout_id: str) -> None:
        self.layouts.append(layout_id)
        set_layout(self.board, layout_id)
        self.page.set_board(self.board)

    def _record_free_grid(self, enabled: bool) -> None:
        self.free_grid.append(bool(enabled))

    def _record_ratio(self, steps: int) -> None:
        self.ratio_steps.append(int(steps))

    def fill_board(self, count: int = 4) -> None:
        for index in range(count):
            add_ref(self.board, make_ref("time", f"fill-{index}"))
        self.page.set_board(self.board)


def _set_card_actions_pinned(harness: _Harness) -> None:
    """Project the workspace preference for tests about the action bar itself."""
    workspace = default_workspace()
    workspace.boards = [harness.board]
    workspace.active_board_id = harness.board.board_id
    workspace.show_card_actions = True
    harness.page.set_workspace(workspace)


def test_chrome_size_fallbacks_track_floating_layout_constants(qtbot, monkeypatch):
    harness = _Harness(qtbot)
    page = harness.page
    assert page._chrome_sizes() == {
        "board_island": (
            page._board_island.sizeHint().width(),
            page._board_island.sizeHint().height(),
        ),
        "global_island": (
            page._global_island.sizeHint().width(),
            page._global_island.sizeHint().height(),
        ),
        "status_island": (
            page._status_island.sizeHint().width(),
            page._status_island.sizeHint().height(),
        ),
        "navigation_island": (
            page._navigation_island.sizeHint().width(),
            page._navigation_island.sizeHint().height(),
        ),
        "rail": (
            page._tool_rail.sizeHint().width(),
            page._tool_rail.sizeHint().height(),
        ),
    }
    assert DEFAULT_NAVIGATION_ISLAND_SIZE == (
        page._navigation_island.sizeHint().width(),
        page._navigation_island.sizeHint().height(),
    )
    for widget in (
        page._board_island,
        page._global_island,
        page._status_island,
        page._navigation_island,
        page._tool_rail,
    ):
        monkeypatch.setattr(type(widget), "sizeHint", lambda _self: QSize(0, 0))

    assert page._chrome_sizes() == {
        "board_island": (BOARD_ISLAND_MAX_WIDTH, ISLAND_HEIGHT),
        "global_island": (GLOBAL_ISLAND_WIDTH, ISLAND_HEIGHT),
        "status_island": (STATUS_ISLAND_WIDTH, ISLAND_HEIGHT),
        "navigation_island": DEFAULT_NAVIGATION_ISLAND_SIZE,
        "rail": (RAIL_WIDTH, RAIL_CONTENT_HEIGHT),
    }


def _imported_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
                names.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names.add(module)
            names.add(module.split(".")[0])
            for alias in node.names:
                names.add(alias.name)
    return names


def test_page_modules_do_not_import_main_window():
    for name in (
        "page.py",
        "widgets.py",
        "template_board.py",
        "board_aux_widgets.py",
        "free_grid_board.py",
        "layouts.py",
        "gesture.py",
        "ghost_overlay.py",
    ):
        imported = _imported_names(PAGE_DIR / name)
        assert "MainWindow" not in imported
        assert "main_window" not in imported
        source = (PAGE_DIR / name).read_text(encoding="utf-8")
        assert "QGraphicsScene" not in source
        assert "QGraphicsItem" not in source
        assert "QGraphicsProxyWidget" not in source


def test_library_grouped_by_five_sections_search_and_full_tooltip(qtbot):
    harness = _Harness(qtbot)
    library = harness.page.library_panel()
    assert tuple(library.section_widgets()) == SOURCE_SECTIONS
    assert library.pin_button().objectName() == "ultraViewLibraryPin"
    assert library.is_pinned() is False
    assert "钉住" in library.pin_button().toolTip()
    assert len(library.row_widgets()) == 10
    row = next(widget for widget in library.row_widgets() if widget.row().view_id == "time-1")
    tip = row.toolTip()
    assert "道路输入" in tip
    assert "time-src" in tip
    library.search_field().setText("共振")
    visible = library.visible_rows()
    assert {item.view_id for item in visible} == {"fft-1", "fft-2"}
    library.search_field().setText("FFT")
    assert any(item.section == "fft" for item in library.visible_rows())


def test_library_sections_collapse_expand_and_survive_rebuild(qtbot):
    harness = _Harness(qtbot)
    library = harness.page.library_panel()
    assert tuple(library.section_headers()) == SOURCE_SECTIONS
    header = library.section_headers()["time"]
    rows = [widget for widget in library.row_widgets() if widget.row().section == "time"]
    assert rows
    assert all(not widget.isHidden() for widget in rows)
    assert header.arrowType() == Qt.DownArrow
    header.click()
    assert library.is_section_expanded("time") is False
    assert header.arrowType() == Qt.RightArrow
    assert all(widget.isHidden() for widget in rows)

    header.click()
    assert library.is_section_expanded("time") is True
    assert all(not widget.isHidden() for widget in rows)

    header.click()
    library.set_rows(_rows())
    assert library.is_section_expanded("time") is False
    rows = [widget for widget in library.row_widgets() if widget.row().section == "time"]
    assert rows
    assert all(widget.isHidden() for widget in rows)

    add_ref(harness.board, make_ref("fft", "fft-1"))
    harness.page.set_board(harness.board)
    assert library.is_section_expanded("time") is False
    rows = [widget for widget in library.row_widgets() if widget.row().section == "time"]
    assert all(widget.isHidden() for widget in rows)


def test_library_empty_section_keeps_header_and_search_expands_matches(qtbot):
    harness = _Harness(qtbot)
    library = harness.page.library_panel()
    library.set_rows([row for row in _rows() if row.section == "time"])
    headers = library.section_headers()
    assert tuple(headers) == SOURCE_SECTIONS
    assert "  0" in headers["fft"].text()
    assert headers["fft"].findChild(QLabel, "ultraViewLibrarySectionTitle").text() == "频谱"
    assert headers["fft"].findChild(QLabel, "ultraViewLibrarySectionCount") is None
    assert headers["fft"].findChild(QLabel, "ultraViewLibrarySectionMeta") is None
    assert headers["fft"].isHidden() is False
    assert library.section_widgets()["fft"] is not None

    library.set_rows(_rows())
    fft_header = library.section_headers()["fft"]
    fft_header.click()
    assert library.is_section_expanded("fft") is False
    library.search_field().setText("共振")
    assert library.is_section_expanded("fft") is True
    fft_rows = [widget for widget in library.row_widgets() if widget.row().section == "fft"]
    assert fft_rows
    assert all(not widget.isHidden() for widget in fft_rows)


def test_library_has_one_grouped_browse_path_without_mode_or_catalog_controls(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    library = harness.page.library_panel()
    harness.page.set_library_visible(True)
    qapp.processEvents()
    assert library.findChild(QToolButton, "ultraViewLibraryModeGroups") is None
    assert library.findChild(QToolButton, "ultraViewLibraryModeCompact") is None
    assert library.findChild(QWidget, "ultraViewLibraryModeTree") is None
    assert library.findChild(QWidget, "ultraViewLibraryIntro") is None
    assert library.findChild(QToolButton, "ultraViewLibraryToggleAll") is None
    assert library.findChild(QWidget, "ultraViewLibraryCompactCaption") is None
    assert library.findChild(QWidget, "ultraViewLibraryCompactHost") is None
    assert library.browse_mode() == "groups"
    assert tuple(library.section_widgets()) == SOURCE_SECTIONS
    assert all(frame.isVisible() for frame in library.section_widgets().values())


def test_library_on_board_button_removes_instead_of_locating(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    qapp.processEvents()
    add_ref(harness.board, make_ref("frf", "frf-1"))
    harness.page.set_board(harness.board)
    qapp.processEvents()
    row = next(
        widget
        for widget in harness.page.library_panel().row_widgets()
        if widget.row().view_id == "frf-1"
    )
    button = row.findChild(QToolButton, "ultraViewLibraryAdd")
    assert button is not None
    assert button.text() == "−"
    assert button.property("action") == "remove"
    assert "移除" in button.toolTip()
    # Was `<= 20`, which pinned the size the code and the QSS used to disagree about
    # (setFixedSize(18) vs min-width 18px + 1px border). Plan §4 makes it a contract.
    assert button.width() == uv_widgets.LIBRARY_ROW_ACTION_SIZE
    assert button.height() == uv_widgets.LIBRARY_ROW_ACTION_SIZE
    assert button.height() < row.height()
    button.click()
    assert harness.removed == [("frf", "frf-1")]
    assert harness.located == []
    assert harness.added == []


def test_library_add_remove_and_selection_colors_are_distinct(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    library = harness.page.library_panel()
    library.set_selected("time", "time-1")
    library.resize(240, 640)
    qapp.processEvents()

    add_row = next(
        widget for widget in library.row_widgets() if widget.row().view_id == "fft-1"
    )
    remove_row = next(
        widget for widget in library.row_widgets() if widget.row().view_id == "time-1"
    )
    add_btn = add_row.findChild(QToolButton, "ultraViewLibraryAdd")
    remove_btn = remove_row.findChild(QToolButton, "ultraViewLibraryAdd")
    header = library.section_headers()["time"]
    assert add_btn.property("action") == "add"
    assert remove_btn.property("action") == "remove"
    assert add_btn.text() == "+"
    assert remove_btn.text() == "−"

    plus = _sample_pixel(add_btn, 2, 2)
    minus = _sample_pixel(remove_btn, 2, 2)
    # The old fixed channel deltas (+20/+8) were sized for the Tailwind palette that
    # plan §3.3 deliberately desaturates, so they measured loudness, not distinctness.
    # Direction plus hue separation says the same thing without pinning a hex string.
    assert plus.green() > plus.red()
    assert minus.red() > minus.green()
    assert _hue_gap(plus, minus) > 40

    selected_fill = _sample_pixel(remove_row, 8, remove_row.height() // 2)
    assert selected_fill.lightness() >= 230
    assert selected_fill.blue() >= selected_fill.red()
    assert isinstance(remove_row.graphicsEffect(), QGraphicsDropShadowEffect)
    assert add_row.graphicsEffect() is None


def test_library_selection_is_single_elevated_projection_and_survives_rebuild(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)
    page.show()
    qtbot.waitExposed(page)
    page.set_library_visible(True)
    qapp.processEvents()
    library = page.library_panel()

    library.set_selected("time", "time-1")
    first = next(row for row in library.row_widgets() if row.row().view_id == "time-1")
    assert library.selected_ref() == ("time", "time-1")
    assert isinstance(first.graphicsEffect(), QGraphicsDropShadowEffect)
    assert [row.row().view_id for row in library.row_widgets() if row.property("selected") == "true"] == [
        "time-1"
    ]

    library.set_selected("time", "time-2")
    second = next(row for row in library.row_widgets() if row.row().view_id == "time-2")
    assert first.property("selected") == "false"
    assert first.graphicsEffect() is None
    assert second.property("selected") == "true"
    assert isinstance(second.graphicsEffect(), QGraphicsDropShadowEffect)

    library.set_rows(_rows())
    qapp.processEvents()
    rebuilt = next(row for row in library.row_widgets() if row.row().view_id == "time-2")
    assert rebuilt is not second
    assert library.selected_ref() == ("time", "time-2")
    assert rebuilt.property("selected") == "true"
    assert isinstance(rebuilt.graphicsEffect(), QGraphicsDropShadowEffect)
    assert sum(row.graphicsEffect() is not None for row in library.row_widgets()) == 1


def test_add_paths_share_one_intent(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    harness.page.set_board(harness.board)
    page = harness.page
    library = page.library_panel()
    library.set_selected("fft", "fft-1")
    page.request_add("fft", "fft-1")
    assert harness.added == [("fft", "fft-1")]

    harness.added.clear()
    library.set_selected("frf", "frf-1")
    add_btn = next(
        widget
        for widget in library.row_widgets()
        if widget.row().view_id == "frf-1"
    )
    add_btn.findChild(QWidget, "ultraViewLibraryAdd").click()
    assert harness.added == [("frf", "frf-1")]

    harness.added.clear()
    harness.replaced.clear()
    library.set_selected("order", "order-1")
    empty = page.slot_widget("aux_1")
    empty.add_clicked.emit("aux_1")
    assert harness.replaced == [("aux_1", "order", "order-1")]
    assert harness.added == []

    harness.added.clear()
    mime = _mime("fft_time", "fft_time-1")
    empty = page.slot_widget("aux_2")
    empty.dragEnterEvent(_enter(mime))
    empty.dropEvent(_drop(mime))
    assert harness.added == [("fft_time", "fft_time-1")]


def test_duplicate_add_locates_instead_of_adding(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.request_add("time", "time-1")
    assert harness.added == []
    assert harness.located == [("time", "time-1")]
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    assert card.property("selected") == "true"


def test_unplaced_badge_and_overlay_preserve_tray_actions(qtbot):
    harness = _Harness(qtbot)
    tray = harness.page.unplaced_tray()
    rail = harness.page.tool_rail()
    assert rail.badge_text(PANEL_UNPLACED) == "0"
    assert not tray.isVisible()
    set_layout(harness.board, "hero_left_4")
    harness.fill_board(4)
    add_ref(harness.board, make_ref("fft", "overflow-1"))
    harness.page.set_board(harness.board)
    assert [ref.view_id for ref in harness.board.unplaced] == ["overflow-1"]
    assert rail.badge_text(PANEL_UNPLACED) == "1"
    rail.panel_button(PANEL_UNPLACED).click()
    assert harness.page.active_panel() == PANEL_UNPLACED
    assert tray.isVisible()
    assert tray.body().isVisible()
    assert [item.ref() for item in tray.item_widgets()] == [("fft", "overflow-1")]
    restored = default_board()
    add_ref(restored, make_ref("time", "keep"))
    set_layout(restored, "split_horizontal")
    add_ref(restored, make_ref("fft", "a"))
    add_ref(restored, make_ref("fft", "b"))
    add_ref(restored, make_ref("order", "tray-restored"))
    page = UltraViewPage()
    qtbot.addWidget(page)
    page.set_board(restored)
    assert page.tool_rail().badge_text(PANEL_UNPLACED) == str(len(restored.unplaced))
    assert not page.unplaced_tray().isVisible()
    assert ("order", "tray-restored") in [item.ref() for item in page.unplaced_tray().item_widgets()]


def test_tray_set_refs_skips_rebuild_when_signature_matches(qtbot):
    tray = UnplacedTray()
    qtbot.addWidget(tray)
    ref = make_ref("time", "tray-1")
    titles = {("time", "tray-1"): "道路输入"}
    tray.set_refs([ref], titles=titles, statuses={("time", "tray-1"): STATUS_STALE})
    first = tray.item_widgets()[0]
    tray.set_refs([ref], titles=titles, statuses={("time", "tray-1"): STATUS_STALE})
    assert tray.item_widgets()[0] is first
    tray.set_refs([ref], titles=titles, statuses={("time", "tray-1"): STATUS_ORPHANED})
    rebuilt = tray.item_widgets()[0]
    assert rebuilt is not first


def test_set_preview_and_status_noop_skips_projection(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    preview = FakePreview(ref=ref, image=_image(), title="道路输入")
    harness.page.set_preview(ref, preview)
    harness.page.set_ref_status(ref, STATUS_STALE, True)
    calls = []
    orig = harness.page._refresh_projection

    def counted():
        calls.append(1)
        orig()

    harness.page._refresh_projection = counted
    harness.page.set_preview(ref, preview)
    harness.page.set_ref_status(ref, STATUS_STALE, True)
    harness.page.apply_preview_and_status(ref, preview, STATUS_STALE, True)
    assert calls == []


def test_apply_preview_and_status_projects_once_when_changed(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    calls = []
    original = harness.page._refresh_free_grid_projection

    def counted():
        calls.append(1)
        original()

    harness.page._refresh_free_grid_projection = counted
    harness.page.apply_preview_and_status(
        ref,
        FakePreview(ref=ref, image=_image(), title="道路输入"),
        STATUS_STALE,
        True,
    )
    assert calls == [1]


def test_projection_batch_collapses_multiple_preview_updates(qtbot):
    harness = _Harness(qtbot)
    refs = [make_ref("time", f"time-{index}") for index in range(6)]
    for ref in refs:
        add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    calls = []
    original = harness.page._refresh_free_grid_projection

    def counted():
        calls.append(1)
        original()

    harness.page._refresh_free_grid_projection = counted
    with harness.page.projection_batch():
        with harness.page.projection_batch():
            for ref in refs:
                harness.page.apply_preview_and_status(
                    ref,
                    FakePreview(ref=ref, image=_image(), title=ref.view_id),
                    STATUS_STALE,
                    True,
                )
    assert calls == [1]


def test_library_add_rebuilds_once_with_final_membership(qtbot, qapp, monkeypatch):
    harness = _Harness(qtbot)
    page = harness.page
    page.set_library_visible(True)
    qapp.processEvents()
    panel = page.library_panel()
    row = next(w for w in panel.row_widgets() if w.row().view_id == "time-1")
    rebuilds = []
    rebuild = panel._rebuild

    def counted():
        rebuild()
        rebuilds.append(panel._groups_host)

    monkeypatch.setattr(panel, "_rebuild", counted)
    # Coordinator refreshes rows before the active Board in the same batch.
    with page.projection_batch():
        page.set_library_rows(_rows())
        QTest.mouseClick(row._add, Qt.LeftButton)
    assert len(rebuilds) == 1
    current = next(w for w in panel.row_widgets() if w.row().view_id == "time-1")
    assert current.row().on_board and current._add.property("action") == "remove"
    assert page.card_widget("time", "time-1") is not None


def test_library_queued_show_cannot_promote_retired_group_to_window(qtbot, qapp):
    harness = _Harness(qtbot)
    harness.page.set_library_visible(True)
    qapp.processEvents()
    panel = harness.page.library_panel()
    # Replace a new group before Qt delivers the layout's queued show.
    panel.search_field().setText("道路")
    retired = panel._groups_host
    panel.search_field().clear()
    QCoreApplication.sendPostedEvents(retired, QEvent.MetaCall)
    assert not retired.isWindow()
    assert not retired.isVisible()
    QCoreApplication.sendPostedEvents(retired, QEvent.DeferredDelete)
    assert sip.isdeleted(retired)
    qapp.processEvents()
    assert panel._groups_host.isVisible()


def test_projection_batch_delays_library_rows_until_exit(qtbot):
    harness = _Harness(qtbot)
    calls = []
    original = harness.page.library_panel().set_rows

    def counted(rows):
        calls.append(tuple(row.view_id for row in rows))
        original(rows)

    harness.page.library_panel().set_rows = counted
    with harness.page.projection_batch():
        harness.page.set_library_rows(_rows())
        assert calls == []
    assert calls == [tuple(row.view_id for row in _rows())]


def test_clear_runtime_caches_drops_preview_shadows(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    preview = FakePreview(ref=ref, image=_image(), title="道路输入")
    harness.page.set_preview(ref, preview)
    harness.page.set_ref_status(ref, STATUS_STALE, True)
    assert harness.page._previews
    harness.page.clear_runtime_caches()
    assert harness.page._previews == {}
    assert harness.page._statuses == {}
    assert harness.page._ref_exists == {}
    assert harness.page._status_for(ref) == STATUS_MISSING


def test_drop_event_copies_strings_before_mime_is_destroyed(qapp, qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    harness.page.set_board(harness.board)
    mime = _mime("time", "time-2")
    empty = harness.page.slot_widget("primary")
    event = _drop(mime)
    empty.dropEvent(event)
    assert harness.added == [("time", "time-2")]
    event._mime_ref = None
    del event
    sip.delete(mime)
    qapp.processEvents()
    assert harness.added == [("time", "time-2")]
    assert extract_ref_strings(make_ref_mime("fft", "x")) == ("fft", "x")
    bad = QMimeData()
    bad.setData(ULTRAVIEW_REF_MIME, QByteArray(b"not-json"))
    assert extract_ref_strings(bad) is None


def test_card_visual_properties_and_accessible_name(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    preview = FakePreview(
        ref=ref,
        image=_image(),
        title="道路输入",
        source_summary="A-Drive",
        axis_kind="time",
        captured_digest="abc",
    )
    harness.page.set_preview(ref, preview)
    harness.page.set_ref_status(ref, STATUS_STALE, True)
    card = harness.page.card_widget("time", "time-1")
    assert isinstance(card, UltraViewCard)
    card.selected.emit("time", "time-1")
    card = harness.page.card_widget("time", "time-1")
    assert card.property("selected") == "true"
    assert "源已变化" in card.accessibleName()
    assert "已选中" in card.accessibleName()
    assert "可同步" in card.accessibleName()
    sync_btn = card.findChild(QToolButton, "ultraViewCardSyncButton")
    assert sync_btn is not None
    assert sync_btn.isHidden()
    assert harness.page.selection_toolbar().button("sync").isVisible()

    harness.page.compare_rail()._buttons["frequency"].click()
    card = harness.page.card_widget("time", "time-1")
    assert card.property("dimmed") == "true"
    assert "已弱化" in card.accessibleName()
    effect = card.graphicsEffect()
    assert effect is not None
    assert effect.opacity() < 0.5

    harness.page.set_ref_status(ref, STATUS_ORPHANED, False)
    card = harness.page.card_widget("time", "time-1")
    assert card.property("orphaned") == "true"
    assert "源已删除" in card.accessibleName()
    assert card.findChild(QPushButton, "ultraViewCardRebindButton") is not None
    sync_btn = card.findChild(QToolButton, "ultraViewCardSyncButton")
    assert sync_btn is not None
    assert not sync_btn.isVisible()
    assert not harness.page.selection_toolbar().button("sync").isEnabled()
    assert not harness.page.selection_toolbar().button("open").isEnabled()

    harness.page.arm_replacement("time", "time-1")
    card = harness.page.card_widget("time", "time-1")
    assert card.property("replacementArmed") == "true"
    assert "等待替换" in card.accessibleName()


def test_menu_double_click_and_keyboard_share_intents(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("fft", "fft-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="共振检查", axis_kind="frequency"),
    )
    card = harness.page.card_widget("fft", "fft-1")
    menu = card.make_context_menu()
    by_text = {action.text(): action for action in menu.actions()}
    assert "打开原 View" not in by_text
    assert "放大查看" not in by_text
    assert not any("移除" in text for text in by_text)
    card.action_button("open").click()
    card.action_button("focus").click()
    by_text["替换为…"].trigger()
    by_text["移到未放置"].trigger()
    by_text["复制本卡图像"].trigger()
    assert harness.opened == [("fft", "fft-1")]
    assert harness.focused == [("fft", "fft-1")]
    assert harness.armed == [("fft", "fft-1")]
    assert harness.unplaced == [("fft", "fft-1")]
    assert harness.copied_cards == [("fft", "fft-1")]
    harness.page.focus_layer().close_layer()
    harness.page.clear_replacement_arm()

    add_ref(harness.board, make_ref("frf", "frf-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("frf", "frf-1")
    from PyQt5.QtCore import QEvent
    from PyQt5.QtGui import QMouseEvent

    event = QMouseEvent(
        QEvent.MouseButtonDblClick,
        QPoint(8, 8),
        Qt.LeftButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    card.mouseDoubleClickEvent(event)
    assert ("frf", "frf-1") not in harness.focused
    assert harness.page.board_zoom() > 0.25

    card.mouseDoubleClickEvent(event)
    assert ("frf", "frf-1") in harness.focused
    assert harness.page.focus_layer().isVisible()
    card.mouseDoubleClickEvent(event)
    assert harness.page.focus_layer().isVisible()
    assert harness.focused[-1] == ("frf", "frf-1")

    card.setFocus()
    qtbot.keyClick(card, Qt.Key_Return)
    qtbot.keyClick(card, Qt.Key_O)
    qtbot.keyClick(card, Qt.Key_Delete)
    assert ("frf", "frf-1") in harness.opened
    assert ("frf", "frf-1") in harness.removed


def _dblclick(card) -> None:
    from PyQt5.QtCore import QEvent
    from PyQt5.QtGui import QMouseEvent

    event = QMouseEvent(
        QEvent.MouseButtonDblClick,
        QPoint(8, 8),
        Qt.LeftButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    card.mouseDoubleClickEvent(event)


def test_second_double_click_on_filled_card_opens_inspect_not_jitter(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "fill-0")
    del free
    _dblclick(card)
    assert harness.focused == []
    assert harness.page._filled_card == ("time", "fill-0")
    first_zoom = harness.page.board_zoom()
    _dblclick(card)
    assert harness.focused == [("time", "fill-0")]
    assert harness.page.focus_layer().isVisible()
    assert harness.page.board_zoom() == pytest.approx(first_zoom)
    _dblclick(card)
    assert harness.page.focus_layer().current_ref() == ("time", "fill-0")
    assert len(harness.focused) == 1


def test_filled_double_click_keeps_selection(qtbot):
    harness = _Harness(qtbot)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "sel-0")
    QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    _dblclick(card)
    _dblclick(card)
    assert harness.page.selected_ref() == ("time", "sel-0")
    assert harness.page.focus_layer().isVisible()


def test_armed_replacement_blocks_inspect_on_filled_double_click(qtbot):
    harness = _Harness(qtbot)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "arm-0")
    _dblclick(card)
    harness.page.arm_replacement("time", "arm-0")
    _dblclick(card)
    assert harness.focused == []
    assert not harness.page.focus_layer().isVisible()
    assert harness.page.replacement_ref() == ("time", "arm-0")


def test_stale_card_sync_button_emits_page_intent(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="道路输入", captured_digest="old"),
    )
    harness.page.set_ref_status(ref, STATUS_STALE, True)
    card = harness.page.card_widget("time", "time-1")
    assert isinstance(card, UltraViewCard)
    menu = card.make_context_menu()
    by_text = {action.text(): action for action in menu.actions()}
    assert "更新" in by_text
    by_text["更新"].trigger()
    assert harness.synced == [("time", "time-1")]
    sync_btn = card.findChild(QToolButton, "ultraViewCardSyncButton")
    assert sync_btn is not None and sync_btn.isVisible()
    QTest.mouseClick(sync_btn, Qt.LeftButton)
    assert harness.synced == [("time", "time-1"), ("time", "time-1")]
    harness.page.set_ref_status(ref, STATUS_MISSING, True)
    card = harness.page.card_widget("time", "time-1")
    menu = card.make_context_menu()
    assert "更新" not in {action.text(): action for action in menu.actions()}
    sync_btn = card.findChild(QToolButton, "ultraViewCardSyncButton")
    assert sync_btn is not None
    assert not sync_btn.isVisible()


def test_sync_all_rail_emits_placed_and_unplaced_stale_refs(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "stale-a", "fresh-b")
    tray_ref = make_ref("time", "stale-tray")
    add_ref(harness.board, tray_ref)
    move_to_unplaced(harness.board, tray_ref)
    harness.page.set_board(harness.board)
    placed_stale = make_ref("time", "stale-a")
    placed_fresh = make_ref("time", "fresh-b")
    for ref, title in (
        (placed_stale, "过期甲"),
        (placed_fresh, "最新乙"),
        (tray_ref, "托盘过期"),
    ):
        harness.page.set_preview(
            ref,
            FakePreview(ref=ref, image=_image(), title=title, captured_digest="old"),
        )
    harness.page.set_ref_status(placed_stale, STATUS_STALE, True)
    harness.page.set_ref_status(placed_fresh, STATUS_FRESH, True)
    harness.page.set_ref_status(tray_ref, STATUS_STALE, True)

    rail = harness.page.tool_rail()
    button = rail.sync_all_button()
    assert rail.stale_count() == 2
    assert button.isEnabled()
    badge = rail.findChild(QLabel, "ultraViewRailSyncAllBadge")
    assert badge is not None and badge.isVisible()
    assert badge.text() == "2"
    QTest.mouseClick(button, Qt.LeftButton)
    assert harness.synced == [("time", "stale-a"), ("time", "stale-tray")]


def test_sync_all_rail_without_stale_emits_feedback(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "fresh-0")
    ref = make_ref("time", "fresh-0")
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="道路输入", captured_digest="now"),
    )
    harness.page.set_ref_status(ref, STATUS_FRESH, True)
    messages: list[str] = []
    harness.page.feedback_requested.connect(messages.append)
    rail = harness.page.tool_rail()
    assert rail.stale_count() == 0
    assert not rail.sync_all_button().isEnabled()
    harness.page._on_sync_all_requested()
    assert messages == ["没有需要更新的预览"]
    assert harness.synced == []


def test_focus_layer_caps_at_raw_100_percent_and_has_open_button(qtbot, qapp):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    preview = FakePreview(ref=ref, image=_image(24, 16), title="道路输入")
    harness.page.set_preview(ref, preview)
    harness.page._on_focus("time", "time-1")
    qapp.processEvents()
    layer = harness.page.focus_layer()
    assert layer.isVisible()
    button = layer.open_source_button()
    assert isinstance(button, QPushButton)
    assert button.text() == "打开原 View"
    shown = layer.displayed_pixmap_size()
    raw = layer.raw_image_size()
    assert shown.width() <= raw.width()
    assert shown.height() <= raw.height()
    assert shown.width() <= 24
    assert shown.height() <= 16
    button.click()
    assert harness.opened == [("time", "time-1")]
    qtbot.keyClick(layer, Qt.Key_Escape)
    assert not layer.isVisible()


def test_escape_clears_replacement_after_focus(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    harness.page.set_preview(ref, FakePreview(ref=ref, image=_image(), title="道路输入"))
    harness.page._on_focus("time", "time-1")
    harness.page.arm_replacement("time", "time-1")
    assert harness.page.focus_layer().isVisible()
    assert harness.page.replacement_slot() == "primary"
    harness.page.handle_escape()
    assert not harness.page.focus_layer().isVisible()
    assert harness.page.replacement_slot() == "primary"
    assert harness.page.active_panel() == PANEL_LIBRARY
    harness.page.handle_escape()
    assert harness.page.active_panel() is None
    assert harness.page.replacement_slot() == "primary"
    harness.page.handle_escape()
    assert harness.page.replacement_slot() is None


def test_compare_filter_and_axis_warnings_do_not_mutate_board(qtbot):
    harness = _Harness(qtbot)
    time_ref = make_ref("time", "time-1")
    fft_ref = make_ref("fft", "fft-1")
    add_ref(harness.board, time_ref)
    add_ref(harness.board, fft_ref)
    harness.page.set_board(harness.board)
    harness.page.set_preview(
        time_ref,
        FakePreview(ref=time_ref, image=_image(), axis_kind="time", x_unit="s", x_range=(0.0, 1.0)),
    )
    harness.page.set_preview(
        fft_ref,
        FakePreview(
            ref=fft_ref,
            image=_image(),
            axis_kind="frequency",
            x_unit="Hz",
            x_range=(0.0, 800.0),
        ),
    )
    before = board_to_payload(harness.board)
    harness.page.compare_rail()._buttons["frequency"].click()
    after = board_to_payload(harness.page.board())
    assert after == before
    assert harness.filters == ["frequency"]
    time_card = harness.page.card_widget("time", "time-1")
    fft_card = harness.page.card_widget("fft", "fft-1")
    assert time_card.property("dimmed") == "true"
    assert fft_card.property("dimmed") == "false"


def test_missing_copy_and_no_zero_jobs_badge(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("fft_time", "fft_time-1"))
    harness.page.set_board(harness.board)
    harness.page.set_ref_status(make_ref("fft_time", "fft_time-1"), STATUS_MISSING, True)
    card = harness.page.card_widget("fft_time", "fft_time-1")
    assert MISSING_CARD_COPY in card.findChild(QWidget, "ultraViewCardImage").text()
    texts = []
    for widget in harness.page.findChildren(QWidget):
        for attr in ("text", "accessibleName", "toolTip", "windowTitle"):
            getter = getattr(widget, attr, None)
            if callable(getter):
                texts.append(str(getter()))
    blob = "\n".join(texts)
    assert "0 JOBS" not in blob
    assert "0 jobs" not in blob.lower()
    assert "0 次计算" not in blob


def test_chrome_height_stays_readable_at_supported_window_sizes(qtbot, qapp):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.set_preview(
        make_ref("time", "time-1"),
        FakePreview(ref=make_ref("time", "time-1"), image=_image(), title="道路输入"),
    )
    heights = []
    for width, height in ((1600, 900), (1280, 800)):
        harness.page.resize(width, height)
        qapp.processEvents()
        card = harness.page.card_widget("time", "time-1")
        heights.append((card.header_height(), card.footer_height()))
        assert card.header_height() == 34
        assert card.footer_height() == 0
        assert card.header_height() + card.footer_height() >= MIN_CARD_CHROME_HEIGHT
    assert heights[0] == heights[1]


def test_hint_bar_exists_for_later_chart_stack_take(qtbot):
    harness = _Harness(qtbot)
    bar = harness.page.hint_bar()
    assert isinstance(bar, QWidget)
    assert bar.objectName() == "chartHintBar"
    assert bar.height() == 28
    assert "0 JOBS" not in bar.findChild(QWidget, "chartHintContext").text()


def test_replacement_armed_next_add_rebinds(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.arm_replacement("time", "time-1")
    harness.page.request_add("fft", "fft-1")
    assert harness.replaced == [("primary", "fft", "fft-1")]
    assert harness.page.replacement_slot() is None


def test_object_names_are_stable(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    assert page.objectName() == "ultraViewPage"
    assert page.library_panel().objectName() == "ultraViewLibrary"
    assert page.board_grid().objectName() == "ultraViewBoardGrid"
    assert page.board_scroll_area().objectName() == "ultraViewBoardScrollArea"
    assert page.board_switcher().objectName() == "ultraViewBoardSwitcher"
    assert page.board_overview().objectName() == "ultraViewBoardOverview"
    assert page.unplaced_tray().objectName() == "ultraViewUnplacedTray"
    assert page.compare_rail().objectName() == "ultraViewCompareRail"
    assert page.board_toolbar().objectName() == "ultraViewBoardToolbar"
    toolbar = page.board_toolbar()
    assert toolbar.findChild(QToolButton, "ultraViewDisplayButton") is not None
    assert toolbar.findChild(QPushButton, "ultraViewCopyBoardButton") is not None
    assert toolbar.findChild(QPushButton, "ultraViewBoardOverviewButton") is not None
    assert toolbar.findChild(QPushButton, "ultraViewAddButton") is None
    assert toolbar.findChild(QToolButton, "ultraViewRatioDown") is None
    assert toolbar.findChild(QToolButton, "ultraViewRatioUp") is None
    assert page.focus_layer().objectName() == "ultraViewFocusLayer"


def test_board_name_is_keyboard_editable(qtbot):
    harness = _Harness(qtbot)
    names = []
    harness.page.board_name_changed.connect(names.append)
    edit = harness.page.board_toolbar().board_name_edit()
    edit.setText("整车问题总览")
    edit.editingFinished.emit()
    assert names == ["整车问题总览"]


def test_show_titles_and_sources_hide_chrome_without_empty_band(qtbot, qapp):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.board.show_titles = False
    harness.board.show_sources = False
    harness.page.set_preview(
        make_ref("time", "time-1"),
        FakePreview(ref=make_ref("time", "time-1"), image=_image(), title="道路输入"),
    )
    harness.page.set_board(harness.board)
    qapp.processEvents()
    card = harness.page.card_widget("time", "time-1")
    assert card._title.isVisible() is False
    assert card.footer_height() == 0
    assert "道路输入" in card.accessibleName()


def test_board_toolbar_display_menu_emits_show_flags(qtbot):
    harness = _Harness(qtbot)
    titles = []
    sources = []
    card_actions = []
    harness.page.show_titles_toggled.connect(titles.append)
    harness.page.show_sources_toggled.connect(sources.append)
    harness.page.show_card_actions_toggled.connect(card_actions.append)
    toolbar = harness.page.board_toolbar()
    assert toolbar._act_card_actions.isChecked() is False
    assert harness.page._display_card_actions.isChecked() is False
    toolbar._act_titles.setChecked(False)
    toolbar._act_sources.setChecked(False)
    toolbar._act_card_actions.setChecked(True)
    toolbar._act_card_actions.setChecked(False)
    assert titles == [False]
    assert sources == [False]
    assert card_actions == [True, False]
    harness.board.show_titles = False
    harness.board.show_sources = True
    harness.page.set_board(harness.board)
    assert toolbar._act_titles.isChecked() is False
    assert toolbar._act_sources.isChecked() is True
    assert toolbar._act_card_actions.isChecked() is False
    assert harness.page._display_card_actions.isChecked() is False


def test_workspace_card_actions_preference_projects_to_both_display_entries(qtbot):
    harness = _Harness(qtbot)
    workspace = default_workspace()
    assert workspace.show_card_actions is False

    harness.page.set_workspace(workspace)
    toolbar = harness.page.board_toolbar()
    assert toolbar._act_card_actions.isChecked() is False
    assert harness.page._display_card_actions.isChecked() is False
    note = harness.page.findChild(QLabel, "ultraViewDisplayPreferenceNote")
    assert note is not None
    assert note.text() == "适用于当前工程的所有 Board；保存项目后保留。"

    def apply_preference(checked: bool) -> None:
        workspace.show_card_actions = checked
        harness.page.set_workspace(workspace)

    harness.page.show_card_actions_toggled.connect(apply_preference)
    toolbar._act_card_actions.setChecked(True)
    assert workspace.show_card_actions is True
    assert toolbar._act_card_actions.isChecked() is True
    assert harness.page._display_card_actions.isChecked() is True

    harness.page._display_card_actions.setChecked(False)
    assert workspace.show_card_actions is False
    assert toolbar._act_card_actions.isChecked() is False
    assert harness.page._display_card_actions.isChecked() is False


def test_display_card_action_visibility_reaches_card_projection(qtbot, qapp):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_preview(
        make_ref("time", "time-1"),
        FakePreview(ref=make_ref("time", "time-1"), image=_image(), title="道路输入"),
    )
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    assert card.model().show_card_actions is False
    QApplication.sendEvent(card, QEvent(QEvent.Leave))
    qapp.processEvents()
    assert card.action_bar().isHidden()
    QApplication.sendEvent(card, QEvent(QEvent.Enter))
    qapp.processEvents()
    assert card.action_bar().isVisible()


def test_reset_sheet_session_clears_compare_filter_and_library_pin(qtbot, qapp):
    harness = _Harness(qtbot)
    harness.board.show_titles = False
    harness.board.show_sources = False
    workspace = default_workspace()
    workspace.boards = [harness.board]
    workspace.active_board_id = harness.board.board_id
    workspace.show_card_actions = True
    harness.page.set_workspace(workspace)
    harness.page.set_compare_filter("frequency")
    harness.page.set_library_visible(True)
    qapp.processEvents()
    library = harness.page.library_panel()
    library.set_pinned(True)
    assert harness.page.compare_filter() == "frequency"
    assert harness.page.compare_rail().filter_id() == "frequency"
    assert library.is_pinned() is True
    assert harness.page.canvas_host().overlay_closes_on_canvas(PANEL_LIBRARY) is False

    harness.page.reset_sheet_session()

    assert harness.page.compare_filter() == "all"
    assert harness.page.compare_rail().filter_id() == "all"
    assert library.is_pinned() is False
    assert harness.page.canvas_host().overlay_closes_on_canvas(PANEL_LIBRARY) is True
    assert workspace.show_card_actions is True
    assert harness.board.show_titles is False
    assert harness.board.show_sources is False


def test_global_copy_and_export_choices_share_resolution_options(qtbot):
    harness = _Harness(qtbot)
    island = harness.page.global_island()
    assert island.findChild(QToolButton, "ultraViewGlobalPresentationButton") is None
    assert island.copy_button().isVisible()
    scaled = []
    harness.page.copy_scaled_requested.connect(scaled.append)
    island.copy_button().click()
    assert harness.copied_board == 1
    for suffix in ("Original", "1x", "2x", "4x"):
        for action in ("Copy", "Png"):
            island.export_button().click()
            menu = harness.page.canvas_host().overlay("export")
            button = menu.findChild(QPushButton, f"ultraViewExport{action}{suffix}Button")
            assert button.isVisible() and menu.rect().contains(button.geometry())
            button.click()
            assert not menu.isVisible()
    assert harness.copied_board == 2
    assert scaled == [1, 2, 4]
    assert harness.exports == [0, 1, 2, 4]


def test_live_card_chrome_prefers_library_over_stale_preview(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="旧预览名", tab_color="#111111"),
    )
    harness.page.set_ref_status(ref, STATUS_STALE, True)
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card.model().title == "道路输入"
    assert card.model().tab_color == "#2d7ff9"


def test_orphaned_card_chrome_prefers_preview_record(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="孤儿旧名", tab_color="#abcdef"),
    )
    harness.page.set_ref_status(ref, STATUS_ORPHANED, False)
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card.model().title == "孤儿旧名"
    assert card.model().tab_color == "#abcdef"


def test_orphan_rebind_via_replacement_arm_removes_orphan_from_placed(qtbot):
    harness = _Harness(qtbot)
    orphan = make_ref("time", "time-1")
    add_ref(harness.board, orphan)
    harness.page.set_board(harness.board)
    harness.page.set_ref_status(orphan, STATUS_ORPHANED, False)
    harness.page.arm_replacement("time", "time-1")
    harness.page.request_add("fft", "fft-1")
    assert harness.rebound == [("time", "time-1", "fft", "fft-1")]
    assert harness.replaced == []
    assert orphan not in membership_set(harness.board)
    assert make_ref("fft", "fft-1") in membership_set(harness.board)
    assert harness.page.replacement_ref() is None


def test_orphan_rebind_from_tray_removes_old_ref(qtbot):
    harness = _Harness(qtbot)
    orphan = make_ref("time", "time-1")
    add_ref(harness.board, orphan)
    move_to_unplaced(harness.board, orphan)
    harness.page.set_board(harness.board)
    harness.page.set_ref_status(orphan, STATUS_ORPHANED, False)
    harness.page.arm_replacement("time", "time-1")
    assert harness.page.replacement_slot() is None
    assert harness.page.replacement_ref() == ("time", "time-1")
    harness.page.request_add("fft", "fft-1")
    assert harness.rebound == [("time", "time-1", "fft", "fft-1")]
    assert orphan not in membership_set(harness.board)
    assert make_ref("fft", "fft-1") in membership_set(harness.board)
    assert harness.replaced == []


def test_escape_cancels_rebind_arm_without_board_mutation(qtbot):
    harness = _Harness(qtbot)
    orphan = make_ref("time", "time-1")
    add_ref(harness.board, orphan)
    harness.page.set_board(harness.board)
    harness.page.set_ref_status(orphan, STATUS_ORPHANED, False)
    harness.page.arm_replacement("time", "time-1")
    assert harness.page.replacement_ref() == ("time", "time-1")
    members = set(membership_set(harness.board))
    harness.page.handle_escape()
    assert harness.page.active_panel() is None
    assert harness.page.replacement_ref() == ("time", "time-1")
    harness.page.handle_escape()
    assert harness.page.replacement_ref() is None
    assert harness.page.replacement_slot() is None
    assert membership_set(harness.board) == members
    assert harness.rebound == []
    assert harness.replaced == []


def _gutter_point(grid) -> QPoint:
    content = (
        BOARD_PADDING,
        BOARD_PADDING,
        max(0, grid.width() - 2 * BOARD_PADDING),
        max(0, grid.height() - 2 * BOARD_PADDING),
    )
    rects = slot_rects(grid.layout_id(), content, grid._ratio)
    first, second = list(rects.values())[:2]
    ax, ay, aw, ah = first
    bx, by, _bw, _bh = second
    if bx >= ax + aw:
        gx = ax + aw + max(1, (bx - ax - aw) // 2)
        gy = ay + max(1, ah // 2)
    else:
        gx = ax + max(1, aw // 2)
        gy = ay + ah + max(1, (by - ay - ah) // 2)
    return QPoint(int(gx), int(gy))


@pytest.mark.parametrize("layout_id", tuple(LAYOUT_SLOTS))
def test_empty_slot_click_places_into_clicked_slot(qtbot, layout_id):
    """UVL-A01: empty-slot click keeps slot X; first_empty_slot must not win."""
    harness = _Harness(qtbot)
    set_layout(harness.board, layout_id)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    slots = LAYOUT_SLOTS[layout_id]
    clicked = slots[-1]
    assert slot_occupant(harness.board, slots[0]) == make_ref("time", "time-1")
    if len(slots) > 2:
        assert first_empty_slot(harness.board) != clicked
    harness.page.library_panel().set_selected("fft", "fft-1")
    empty = harness.page.slot_widget(clicked)
    empty.add_clicked.emit(clicked)
    assert harness.replaced == [(clicked, "fft", "fft-1")]
    assert harness.added == []
    assert slot_occupant(harness.board, clicked) == make_ref("fft", "fft-1")
    assert slot_occupant(harness.board, slots[0]) == make_ref("time", "time-1")


def test_empty_slot_click_while_tray_armed_uses_clicked_slot(qtbot):
    """UVL-A01: tray-armed replacement has no slot; the clicked empty slot is the target."""
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    move_to_unplaced(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.arm_replacement("time", "time-1")
    assert harness.page.replacement_slot() is None
    assert harness.page.replacement_ref() == ("time", "time-1")
    harness.page.library_panel().set_selected("fft", "fft-1")
    harness.page._on_empty_slot("aux_1")
    assert harness.replaced == [("aux_1", "fft", "fft-1")]
    assert harness.added == []
    assert slot_occupant(harness.board, "aux_1") == make_ref("fft", "fft-1")
    assert harness.page.replacement_ref() is None
    assert harness.page.replacement_slot() is None


def test_empty_slot_click_while_board_armed_keeps_armed_slot(qtbot):
    """UVL-A01: a board-armed slot is not retargeted by clicking a different empty slot."""
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.arm_replacement("time", "time-1")
    assert harness.page.replacement_slot() == "primary"
    harness.page.library_panel().set_selected("fft", "fft-1")
    harness.page._on_empty_slot("aux_2")
    assert harness.replaced == [("primary", "fft", "fft-1")]
    assert slot_occupant(harness.board, "primary") == make_ref("fft", "fft-1")
    assert slot_occupant(harness.board, "aux_2") is None


def test_drop_on_board_padding_or_gutter_is_noop(qtbot, qapp):
    """UVL-A02: drop on BOARD_PADDING or slot gutter must not emit board intents."""
    harness = _Harness(qtbot)
    qapp.processEvents()
    grid = harness.page.board_grid()
    dropped = []

    def _capture_drop(slot, section, view_id):
        dropped.append((slot, section, view_id))

    grid.ref_dropped.connect(_capture_drop)
    padding = QPoint(1, 1)
    gutter = _gutter_point(grid)
    assert 0 <= padding.x() < BOARD_PADDING
    assert SLOT_GUTTER >= 1
    assert grid.slot_id_at(padding) is None
    assert grid.slot_id_at(gutter) is None
    mime = _mime("fft", "fft-1")
    grid.dropEvent(_drop(mime, padding))
    grid.dropEvent(_drop(mime, gutter))
    assert dropped == []
    assert harness.added == []
    assert harness.replaced == []
    assert harness.swapped == []
    assert harness.placed == []


def test_empty_slot_and_card_drop_active_until_leave_or_drop(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    harness.page.set_board(harness.board)
    empty = harness.page.slot_widget("aux_0")
    mime = _mime("fft", "fft-1")
    empty.dragEnterEvent(_enter(mime))
    assert _is_drop_active(empty) is True
    empty.dragLeaveEvent(_leave())
    assert _is_drop_active(empty) is False

    empty.dragEnterEvent(_enter(mime))
    assert _is_drop_active(empty) is True
    empty.dropEvent(_drop(mime))
    if not sip.isdeleted(empty):
        assert _is_drop_active(empty) is False

    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    replace_mime = _mime("order", "order-1")
    card.dragEnterEvent(_enter(replace_mime))
    assert _is_drop_active(card) is True
    card.dragLeaveEvent(_leave())
    assert _is_drop_active(card) is False
    card.dragEnterEvent(_enter(replace_mime))
    card.dropEvent(_drop(replace_mime))
    assert _is_drop_active(card) is False


def test_card_focus_button_fits_inside_rounded_chrome(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    _set_card_actions_pinned(harness)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.resize(1600, 900)
    qapp.processEvents()
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    bar = card.action_bar()
    assert bar is not None and bar.isVisible()
    assert bar.objectName() == "ultraViewCardActionBar"
    mapped = QRect(bar.mapTo(card, QPoint(0, 0)), bar.size())
    assert card.rect().adjusted(1, 1, -1, -1).contains(mapped)
    assert mapped.top() >= 2
    assert mapped.right() <= card.width() - 4
    assert mapped.bottom() <= card.header_height()
    for action in ("open", "focus", "fit", "remove", "more"):
        button = card.action_button(action)
        assert button is not None
        assert button.isVisible()
        assert button.text() == ""
        assert button.toolTip()
        assert button.accessibleName()
        assert button.focusPolicy() == Qt.TabFocus
        assert not button.icon().isNull()
        assert button.width() == 26
        assert button.height() == 26
    assert harness.page.card_context_island().isHidden()


def test_card_swap_clears_replacement_arm_then_add_is_pure(qtbot):
    """UVL-A03: card-drag swap is not an armed completion; later add is a pure add."""
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    add_ref(harness.board, make_ref("fft", "fft-1"))
    harness.page.set_board(harness.board)
    harness.page.arm_replacement("time", "time-1")
    harness.page._drag_kind = "card"
    harness.page._on_ref_dropped("aux_0", "time", "time-1")
    assert harness.swapped == [("primary", "aux_0")]
    assert harness.page.replacement_slot() is None
    assert harness.page.replacement_ref() is None
    harness.page.request_add("order", "order-1")
    assert harness.added == [("order", "order-1")]
    assert harness.replaced == []
    assert slot_occupant(harness.board, "aux_1") == make_ref("order", "order-1")


def test_tray_place_drop_clears_replacement_arm_then_add_is_pure(qtbot):
    """UVL-A03: tray drop onto an empty slot clears arm; later add is a pure add."""
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    move_to_unplaced(harness.board, make_ref("time", "time-1"))
    add_ref(harness.board, make_ref("fft", "fft-1"))
    harness.page.set_board(harness.board)
    harness.page.arm_replacement("fft", "fft-1")
    harness.page._drag_kind = "tray"
    harness.page._on_ref_dropped("aux_0", "time", "time-1")
    assert harness.placed == [("aux_0", "time", "time-1")]
    assert harness.page.replacement_slot() is None
    assert harness.page.replacement_ref() is None
    harness.page.request_add("order", "order-1")
    assert harness.added == [("order", "order-1")]
    assert harness.replaced == []
    assert slot_occupant(harness.board, "primary") == make_ref("fft", "fft-1")
    assert slot_occupant(harness.board, "aux_1") == make_ref("order", "order-1")


def test_board_full_tray_place_emits_feedback(qtbot):
    """UVL-A04: tray place on a full board emits visible Board-full feedback."""
    harness = _Harness(qtbot)
    messages = []
    harness.page.feedback_requested.connect(messages.append)
    set_layout(harness.board, "hero_left_4")
    harness.fill_board(4)
    add_ref(harness.board, make_ref("fft", "overflow-1"))
    harness.page.set_board(harness.board)
    assert first_empty_slot(harness.board) is None
    harness.page._on_tray_place("fft", "overflow-1")
    assert harness.placed == []
    assert len(messages) == 1
    assert "已满" in messages[0]
    assert "换布局" in messages[0]
    assert "移除" in messages[0]


def test_add_without_library_selection_emits_feedback(qtbot):
    """UVL-A04: toolbar add / empty-slot click with no library selection asks to pick a View."""
    harness = _Harness(qtbot)
    messages = []
    harness.page.feedback_requested.connect(messages.append)
    assert harness.page.library_panel().selected_ref() is None
    harness.page._on_toolbar_add()
    harness.page._on_empty_slot("aux_0")
    assert harness.added == []
    assert harness.replaced == []
    assert messages == ["先打开 View 库并选择一个 View"] * 2


def test_large_grid_uses_logical_canvas_and_scrolls_without_misplacing_cards(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_4x3")
    for index in range(12):
        add_ref(harness.board, make_ref("time", f"large-{index}"))
    harness.page.set_board(harness.board)
    harness.page.resize(1000, 720)
    qtbot.wait(10)
    scroll = harness.page.board_scroll_area()
    grid = harness.page.board_grid()
    assert grid.width() > scroll.viewport().width()
    assert scroll.horizontalScrollBar().maximum() > 0
    card = harness.page.card_widget("time", "large-11")
    assert card is not None
    scroll.ensureWidgetVisible(card)
    assert scroll.horizontalScrollBar().value() > 0
    point = card.geometry().center()
    assert grid.slot_id_at(point) == "r2c3"


def test_free_grid_projects_cards_preserves_scroll_and_emits_keyboard_geometry(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_3x2")
    for index in range(6):
        add_ref(harness.board, make_ref("time", f"free-{index}"))
    template_to_free_grid(harness.board)
    harness.page.set_board(harness.board)
    harness.page.resize(1000, 720)
    qtbot.wait(10)
    free = harness.page._free_grid
    scroll = harness.page.board_scroll_area()
    assert free.width() > scroll.viewport().width()
    assert scroll.horizontalScrollBar().maximum() > 0
    assert harness.page.free_grid_minimap().isVisible()
    assert not harness.page.free_grid_minimap()._placements[0].ref.view_id == ""
    card = harness.page.card_widget("time", "free-0")
    assert card is not None
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    card.layout_key_requested.emit("time", "free-0", 0, 12, False)
    assert requested == [("time", "free-0", 0, 12, 8, 6, "keyboard-move")]
    harness.page.show_overview()
    overview = harness.page.board_overview()
    assert overview.isVisible()
    assert overview._free_metrics is not None
    harness.page._on_overview_ref("time", "free-5")
    assert not overview.isVisible()


def test_board_overview_click_returns_to_reading_slot(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_3x3")
    for index in range(9):
        add_ref(harness.board, make_ref("time", f"overview-{index}"))
    harness.page.set_board(harness.board)
    harness.page.resize(1000, 720)
    harness.page.show_overview()
    qtbot.wait(10)
    overview = harness.page.board_overview()
    assert overview.isVisible()
    slot = harness.page.slot_widget("r2c2")
    assert slot is not None
    harness.page._on_overview_slot("r2c2")
    assert not overview.isVisible()
    assert harness.page.board_scroll_area().horizontalScrollBar().value() > 0
    scroll = harness.page.board_scroll_area()
    assert scroll.viewport().rect().contains(
        slot.mapTo(scroll.viewport(), slot.rect().center())
    )


def test_board_switcher_projects_ids_and_emits_typed_intents(qtbot):
    one = default_board()
    one.board_id = "one"
    one.name = "第一条问题线"
    two = default_board()
    two.board_id = "two"
    two.name = "第二条问题线"
    switcher = BoardSwitcher()
    qtbot.addWidget(switcher)
    switcher.resize(320, 40)
    switcher.show()
    selected = []
    reordered = []
    created = []
    switcher.board_selected.connect(selected.append)
    switcher.reorder_requested.connect(lambda board_id, index: reordered.append((board_id, index)))
    switcher.create_requested.connect(lambda: created.append(True))
    switcher.set_boards([one, two], "one")
    assert switcher.board_ids() == ("one", "two")
    assert switcher.current_board_id() == "one"
    switcher.tab_bar().setCurrentIndex(1)
    assert selected == ["two"]
    switcher.tab_bar().moveTab(1, 0)
    assert reordered == [("two", 0)]
    qtbot.mouseClick(switcher.add_button(), Qt.LeftButton)
    assert created == [True]


def test_library_rebuild_is_deferred_until_drag_finishes(qtbot):
    """Drop refresh must not deleteLater the library row still inside QDrag.exec_."""
    harness = _Harness(qtbot)
    source = harness.page.library_panel().row_widgets()[0]
    assert not sip.isdeleted(source)
    harness.page._on_drag_started("library")
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_library_rows(_rows())
    harness.page.set_board(harness.board)
    assert not sip.isdeleted(source)
    assert source is harness.page.library_panel().row_widgets()[0]
    harness.page._on_drag_finished()
    qtbot.wait(20)
    rebuilt = harness.page.library_panel().row_widgets()
    assert source not in rebuilt
    assert sip.isdeleted(source)


def test_card_rebuild_is_deferred_until_drag_finishes(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    harness.page._on_drag_started("card")
    move_to_unplaced(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    assert not sip.isdeleted(card)
    assert harness.page.card_widget("time", "time-1") is card
    harness.page._on_drag_finished()
    qtbot.wait(20)
    assert harness.page.card_widget("time", "time-1") is None
    assert sip.isdeleted(card)


def test_free_grid_drop_clamps_span_inside_safety_bounds(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_2x2")
    add_ref(harness.board, make_ref("time", "time-1"))
    template_to_free_grid(harness.board)
    harness.page.set_board(harness.board)
    free = harness.page._free_grid
    span = harness.board.free_grid[0].rect
    pos = QPoint(max(0, free.width() - 2), 20)
    column, row = free._grid_at(pos, column_span=span.column_span, row_span=span.row_span)
    legal = legal_grid_rect(
        (pos.x(), pos.y()),
        free.metrics(),
        column_span=span.column_span,
        row_span=span.row_span,
    )
    assert (column, row) == (legal.column, legal.row)
    clamped = GridRect(column, row, span.column_span, span.row_span)
    assert clamp_rect(clamped) == clamped
    assert clamp_rect(clamped) == _legal_grid_rect(clamped)
    # The canonical 12×48 base frame is a scale reference, not a drag wall.
    # The widget can project its session extent well past it, but its resolver
    # still cannot emit a rect beyond the engineering guard.
    assert column + span.column_span <= SAFETY_COLUMN_MAX
    assert row + span.row_span <= SAFETY_ROW_MAX


def test_hidden_overview_defers_compose_until_shown(qtbot):
    harness = _Harness(qtbot)
    overview = harness.page.board_overview()
    assert not overview.isVisible()
    assert overview._image.isNull()
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    assert overview._image.isNull()
    harness.page.show_overview()
    assert overview.isVisible()
    assert not overview._image.isNull()


def test_clearing_preview_pixels_drops_card_raw_image(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    harness.page.set_board(harness.board)
    harness.page.set_preview(ref, FakePreview(ref, image=_image()))
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    assert card._raw_image is not None
    harness.page.set_preview(ref, FakePreview(ref, image=None))
    assert card._raw_image is None


def test_free_grid_alt_arrow_uses_real_key_event(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "key-0"))
    template_to_free_grid(harness.board)
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "key-0")
    assert card is not None
    card.setFocus(Qt.OtherFocusReason)
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    qtbot.keyClick(card, Qt.Key_Right, Qt.AltModifier)
    assert requested
    assert requested[0][0] == "time"
    assert requested[0][1] == "key-0"
    assert requested[0][6] == "keyboard-move"


def _prepare_free_grid(harness, qtbot, *view_ids):
    set_layout(harness.board, "grid_2x2")
    for view_id in view_ids:
        add_ref(harness.board, make_ref("time", view_id))
    template_to_free_grid(harness.board)
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    free = harness.page._free_grid
    cards = [harness.page.card_widget("time", view_id) for view_id in view_ids]
    assert all(card is not None and card.width() > 20 for card in cards)
    return free, cards


def _zoom_out_so_columns_stay_visible(harness, free, last_column: int) -> None:
    """Fit-on-open can zoom in so a 6-column push lands off-screen.

    Quiet-rearrange tests need the post-move rect inside the viewport, so
    park at ``ZOOM_MIN`` from the origin after the contract Fit.
    """
    from mf4_analyzer.ui.chart_stack.ultraview.viewport import ZOOM_MIN

    harness.page.set_board_zoom(ZOOM_MIN)
    harness.page._board_scroll.horizontalScrollBar().setValue(0)
    harness.page._board_scroll.verticalScrollBar().setValue(0)
    QApplication.processEvents()
    target = QRect(
        *rect_to_pixels(
            GridRect(0, 0, last_column, 3),
            free.metrics(),
            free._workspace_origin_offset(),
        )
    )
    visible = free._visible_board_rect()
    assert visible.contains(target), (
        f"post-Fit zoom-out still misses columns 0–{last_column}: "
        f"visible={visible} target={target}"
    )


def _send_mouse_move(
    widget, pos: QPoint, buttons=Qt.LeftButton, modifiers=Qt.NoModifier
) -> None:
    # QTest.mouseMove() is cursor-based and a no-op on offscreen; send the same
    # QMouseEvent through the widget so press/move/release stay a real sequence.
    event = QMouseEvent(
        QEvent.MouseMove,
        pos,
        widget.mapToGlobal(pos),
        Qt.NoButton,
        buttons,
        modifiers,
    )
    QApplication.sendEvent(widget, event)
    # FreeGrid move/resize coalesces pointer samples onto a 0 ms timer.
    # Offscreen tests that send raw QMouseEvent must pump once so the board
    # consumes the latest sample before the next assertion.
    QApplication.processEvents()


def _drag_card(
    card,
    start: QPoint,
    end: QPoint,
    *,
    release: bool = True,
    modifiers=Qt.NoModifier,
) -> None:
    QTest.mousePress(card, Qt.LeftButton, modifiers, start)
    QTest.mouseMove(card, end)
    _send_mouse_move(card, end, modifiers=modifiers)
    if release:
        QTest.mouseRelease(card, Qt.LeftButton, modifiers, end)


def _select_card(card) -> None:
    QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(40, 40))


def _size_submenu(menu: QMenu) -> QMenu:
    for action in menu.actions():
        if action.text() == "自由网格尺寸" and action.menu() is not None:
            return action.menu()
    raise AssertionError("missing 自由网格尺寸 submenu")


def _assert_rounded_menu_shell(menu: QMenu) -> None:
    assert menu.testAttribute(Qt.WA_TranslucentBackground)
    flags = menu.windowFlags()
    assert bool(flags & Qt.NoDropShadowWindowHint)
    assert bool(flags & Qt.FramelessWindowHint)


def test_free_grid_size_context_submenu_uses_rounded_popup_shell(qtbot):
    harness = _Harness(qtbot)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "size-ctx")
    menu = card.make_context_menu()
    _assert_rounded_menu_shell(menu)
    size_menu = _size_submenu(menu)
    _assert_rounded_menu_shell(size_menu)
    assert "按原图比例" not in {
        action.text() for action in size_menu.actions() if action.text()
    }


def test_free_grid_size_overflow_submenu_uses_rounded_popup_shell(qtbot, monkeypatch):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "size-more")
    captured: list[QMenu] = []

    def _fake_popup(self, *args, **kwargs):
        captured.append(self)
        return None

    monkeypatch.setattr(QMenu, "popup", _fake_popup)
    harness.page._show_card_more_menu("time", "size-more")
    assert captured
    _assert_rounded_menu_shell(captured[0])
    _assert_rounded_menu_shell(_size_submenu(captured[0]))


def _east_handle_pos(card) -> QPoint:
    return QPoint(max(0, card.width() - 4), max(0, card.height() // 2))


def test_press_on_type_chip_still_arms_the_drag_gesture(qtbot):
    """§4.3: the header's type chip must not create a drag dead zone.

    Real mouse hit-testing resolves to whichever widget ``childAt`` finds at
    the click position; before the fix the chip (a ``QToolButton``) sat
    there and consumed the press without it ever reaching the card, so a
    press on the chip's strip of the header (left ~22-97px) could never arm
    a card drag.
    """
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "chip-0")
    chip = card._type_chip
    assert chip.isVisible()
    chip_center_global = chip.mapToGlobal(chip.rect().center())
    local_in_card = card.mapFromGlobal(chip_center_global)
    # This is exactly what real Qt hit-testing resolves to for a click at
    # the chip's on-screen position: skip it once WA_TransparentForMouseEvents
    # is set, land on it (swallowing the press) beforehand.
    target = card.childAt(local_in_card)
    assert target is not None
    local = target.mapFromGlobal(chip_center_global)

    QTest.mousePress(target, Qt.LeftButton, Qt.NoModifier, local)
    assert free.gesture().is_armed()
    QTest.mouseRelease(target, Qt.LeftButton, Qt.NoModifier, local)
    assert not free.gesture().is_armed()


def test_free_grid_click_within_threshold_does_not_move(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "click-0")
    requested = []
    selected = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    card.selected.connect(lambda section, view_id: selected.append((section, view_id)))
    start = QPoint(12, 12)
    stay = max(1, QApplication.startDragDistance() - 1)
    _drag_card(card, start, QPoint(start.x() + stay, start.y()))
    assert selected == [("time", "click-0")]
    assert requested == []
    assert not free.gesture().is_armed()
    assert free.ghost_overlay()._handles_rect is not None
    assert free.ghost_overlay()._ghost_rect is None


def test_free_grid_drag_past_threshold_shows_ghost_and_commits_legal_move(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "move-0")
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    mid = QPoint(start.x() + unit * 6, start.y())
    _drag_card(card, start, mid, release=False)
    assert free.gesture().is_active()
    assert free.ghost_overlay().is_showing()
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, mid)
    assert requested == [("time", "move-0", 12, 0, 12, 6, "drag-move")]
    assert not free.gesture().is_armed()
    assert free.ghost_overlay()._ghost_rect is None
    assert free.ghost_overlay()._handles_rect is not None


def test_card_release_does_not_touch_wrapper_after_sync_rebuild(qtbot, monkeypatch):
    """A synchronous geometry slot may delete the card before release returns."""
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "sync-rebuild")
    unit = free.metrics().column_width + free.metrics().gutter
    start = QPoint(16, 16)
    end = QPoint(start.x() + unit * 6, start.y())
    _drag_card(card, start, end, release=False)
    assert free.gesture().is_active()

    state = {"commit_barrier_crossed": False}
    geometry = []
    finished = []
    mouse_releases = []
    release_mouse = free._release_mouse_if_grabbed

    def release_mouse_once() -> None:
        mouse_releases.append(True)
        release_mouse()

    monkeypatch.setattr(free, "_release_mouse_if_grabbed", release_mouse_once)

    class _ReleaseEvent(QMouseEvent):
        def _assert_before_commit_barrier(self) -> None:
            assert not state["commit_barrier_crossed"], (
                "release accessed the QMouseEvent after a synchronous rebuild"
            )

        def button(self):
            self._assert_before_commit_barrier()
            return super().button()

        def modifiers(self):
            self._assert_before_commit_barrier()
            return super().modifiers()

        def pos(self):
            self._assert_before_commit_barrier()
            return super().pos()

        def globalPos(self):
            self._assert_before_commit_barrier()
            return super().globalPos()

    def rebuild_card_synchronously(*payload) -> None:
        geometry.append(payload)
        state["commit_barrier_crossed"] = True
        free.set_free_grid((), {})
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        assert sip.isdeleted(card)

    free.geometry_requested.connect(rebuild_card_synchronously)
    free.drag_finished.connect(lambda: finished.append(True))
    release = _ReleaseEvent(
        QEvent.MouseButtonRelease,
        end,
        card.mapToGlobal(end),
        Qt.LeftButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    free.handle_card_mouse_release(card, release)

    assert geometry == [("time", "sync-rebuild", 12, 0, 12, 6, "drag-move")]
    assert finished == [True]
    assert mouse_releases == [True]
    assert not free.gesture().is_armed()
    assert not free._pointer_coalesce_timer.isActive()
    assert not free.ghost_overlay().is_showing()


def test_free_grid_overlap_drop_moves_blocker_without_modal(qtbot, monkeypatch):
    harness = _Harness(qtbot)
    free, (card, other) = _prepare_free_grid(harness, qtbot, "block-0", "block-1")
    _zoom_out_so_columns_stay_visible(harness, free, 18)
    boxes = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: boxes.append(a) or QMessageBox.Yes
    )
    group = []
    requested = []
    toasts = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    harness.page.feedback_requested.connect(toasts.append)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    mid = QPoint(16 + unit * 6, 16)
    _drag_card(card, start, mid, release=False)
    overlay = free.ghost_overlay()
    assert overlay.is_showing()
    assert overlay._legal is True
    assert overlay._reject_mark is False
    assert len(overlay._highlights) == 2
    ghost_geoms = [
        (item.x(), item.y(), item.width(), item.height()) for item in overlay._highlights
    ]
    session = free.gesture().session()
    assert session is not None and session.plan is not None
    planned = [
        (rect.column, rect.row, rect.column_span, rect.row_span)
        for _ref, rect in session.plan.preview_rects()
    ]
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, mid)
    assert boxes == []
    assert requested == []
    assert group == [
        (
            ("time", "block-0", 12, 0, 12, 6),
            ("time", "block-1", 24, 0, 12, 6),
        )
    ]
    assert toasts == [format_rearranged(2)]
    committed = [(12, 0, 12, 6), (24, 0, 12, 6)]
    assert planned == committed
    assert len(ghost_geoms) == 2


def test_drag_over_neighbour_and_back_leaves_no_dim_behind(qtbot):
    """Dragging across a neighbour and back must not leave a drag effect.

    Recovery R1 stopped allocating ``QGraphicsOpacityEffect`` mid-gesture.
    Live cards stay intact; origin wash and displaced previews paint on
    the overlay. Leaving the plan must not leave a dim/effect behind.
    """
    harness = _Harness(qtbot)
    free, (card, other) = _prepare_free_grid(harness, qtbot, "dim-0", "dim-1")
    requested = []
    group = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    over = QPoint(start.x() + unit * 6, start.y())
    QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, start)
    _send_mouse_move(card, over)
    assert free.gesture().is_active()
    assert other.graphicsEffect() is None
    assert other._drag_shell_only is False
    assert card._drag_shell_only is False
    assert len(free._overlay._highlights) >= 2
    assert PREVIEW_DISPLACED_WARNING in free._overlay.preview_roles()
    _send_mouse_move(card, start)
    session = free.gesture().session()
    assert session is not None and session.plan is not None
    assert [ref for ref, _rect in session.plan.preview_rects()] == [
        make_ref("time", "dim-0")
    ]
    assert other.graphicsEffect() is None
    assert other._drag_shell_only is False
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, start)
    assert requested == [] and group == []
    assert other.graphicsEffect() is None
    assert card.graphicsEffect() is None
    assert card._drag_shell_only is False
    assert free._dimmed_refs == set()


def test_cancelled_drag_restores_every_dimmed_card(qtbot):
    """Esc is the path where nothing re-applies the model, so the board's own
    placeholder bookkeeping is the only thing that can undo it."""
    harness = _Harness(qtbot)
    free, (card, other) = _prepare_free_grid(harness, qtbot, "esc-dim-0", "esc-dim-1")
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, start)
    _send_mouse_move(card, QPoint(start.x() + unit * 6, start.y()))
    assert card._drag_shell_only is False
    assert other.graphicsEffect() is None
    assert other._drag_shell_only is False
    assert free.cancel_gesture() is True
    assert other.graphicsEffect() is None
    assert card.graphicsEffect() is None
    assert card._drag_shell_only is False
    assert free._dimmed_refs == set()


def test_free_grid_overlap_drop_does_not_construct_message_box(qtbot, monkeypatch):
    harness = _Harness(qtbot)
    free, (card, _other) = _prepare_free_grid(harness, qtbot, "spy-0", "spy-1")
    seen = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: seen.append(("question", a)) or QMessageBox.Yes
    )
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: seen.append(("warning", a)) or QMessageBox.Ok
    )
    monkeypatch.setattr(
        QMessageBox, "information", lambda *a, **k: seen.append(("info", a)) or QMessageBox.Ok
    )
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    _drag_card(card, QPoint(16, 16), QPoint(16 + unit * 6, 16))
    assert seen == []


def test_free_grid_overlap_past_base_frame_rearranges_without_modal(qtbot):
    harness = _Harness(qtbot)
    ids = tuple(f"pack-{index}" for index in range(6))
    harness.board.layout_mode = LAYOUT_MODE_FREE_GRID
    harness.board.placements.clear()
    harness.board.unplaced.clear()
    harness.board.free_grid = [
        FreeGridPlacement(make_ref("time", view_id), GridRect(0, index * 8, 12, 8))
        for index, view_id in enumerate(ids)
    ]
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    free = harness.page._free_grid
    card = harness.page.card_widget("time", "pack-0")
    assert card is not None and card.width() > 20
    group = []
    toasts = []
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    harness.page.feedback_requested.connect(toasts.append)
    unit = free.metrics().row_height + free.metrics().gutter
    _drag_card(card, QPoint(16, 16), QPoint(16, 16 + unit))
    assert group == [
        (
            ("time", "pack-0", 0, 2, 12, 8),
            ("time", "pack-1", 0, 48, 12, 8),
        )
    ]
    assert toasts == [
        format_rearranged(2),
        uv_widgets.FEEDBACK_DISPLACED_OFFSCREEN,
    ]


def test_displacing_a_card_out_of_the_viewport_hints_and_logs(qtbot, caplog):
    """Blockers slide along the drag axis (spec D9.3, 2026-08-15 annotation), so a
    pushed card can land below everything on screen.  Scroll follow is out of
    scope; saying so is not (review 2026-08-15 §4.3 blocker 落点)."""
    harness = _Harness(qtbot)
    harness.board.layout_mode = LAYOUT_MODE_FREE_GRID
    harness.board.placements.clear()
    harness.board.unplaced.clear()
    harness.board.free_grid = [
        FreeGridPlacement(make_ref("time", "far-0"), GridRect(0, 0, 12, 8)),
        FreeGridPlacement(make_ref("time", "far-1"), GridRect(0, 8, 12, 8)),
    ]
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    free = harness.page._free_grid
    visible = free._visible_board_rect()
    assert not visible.isEmpty()
    toasts = []
    harness.page.feedback_requested.connect(toasts.append)
    with caplog.at_level(logging.INFO, logger=uv_free_grid.__name__):
        assert (
            free._request_geometry(
                make_ref("time", "far-0"), GridRect(0, 8, 12, 8), "keyboard-move"
            )
            is True
        )
    pushed = QRect(
        *rect_to_pixels(
            GridRect(0, 16, 12, 8),
            free.metrics(),
            free._workspace_origin_offset(),
        )
    )
    assert not visible.intersects(pushed)
    assert uv_widgets.FEEDBACK_DISPLACED_OFFSCREEN in toasts
    assert any(
        "outside the viewport" in record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.INFO
    )


def test_displacement_inside_the_viewport_stays_quiet(qtbot):
    harness = _Harness(qtbot)
    free, (card, _other) = _prepare_free_grid(harness, qtbot, "near-0", "near-1")
    _zoom_out_so_columns_stay_visible(harness, free, 18)
    toasts = []
    harness.page.feedback_requested.connect(toasts.append)
    assert (
        free._request_geometry(
            make_ref("time", "near-0"), GridRect(6, 0, 6, 3), "keyboard-move"
        )
        is True
    )
    assert toasts == [format_rearranged(2)]


def test_search_budget_reject_has_its_own_copy_and_a_warning_trace(qtbot, monkeypatch, caplog):
    """"The planner gave up" and "it does not fit" are different facts, and the
    give-up must leave a trace (review 2026-08-15 P1-4: both mapped to the same
    sentence and only ``logger.debug``)."""
    harness = _Harness(qtbot)
    free, (card, _other) = _prepare_free_grid(harness, qtbot, "cap-0", "cap-1")
    ref = make_ref("time", "cap-0")
    starved = LayoutPlan(
        accepted=False,
        reason=LayoutRejectReason.SEARCH_CAP,
        mover_before=free._placements[ref].rect,
        mover_after=free._placements[ref].rect,
        displaced_before_after=(),
        operation=LAYOUT_MOVE,
        based_on_layout_revision=free._layout_revision,
        mover_ref=ref,
        search_visits=768,
    )
    monkeypatch.setattr(uv_free_grid, "plan_layout", lambda *args, **kwargs: starved)
    toasts = []
    requested = []
    harness.page.feedback_requested.connect(toasts.append)
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    monkeypatch.setattr(uv_free_grid, "_PLANNER_LOG_MONO", 0.0, raising=False)
    with caplog.at_level(logging.DEBUG, logger=uv_free_grid.__name__):
        assert (
            free._request_geometry(ref, GridRect(6, 6, 2, 2), "keyboard-move") is False
        )
    assert requested == []
    assert toasts == [uv_widgets.FEEDBACK_SEARCH_BUDGET]
    assert uv_widgets.FEEDBACK_SEARCH_BUDGET != FEEDBACK_NO_LEGAL_LAYOUT
    warnings = [
        record for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert warnings, "a blown search budget must not be a debug-only event"
    assert "search_cap" in warnings[0].getMessage()


def test_reject_reasons_map_to_distinct_user_copy():
    assert uv_widgets._reject_feedback(LayoutRejectReason.OUT_OF_BOUNDS) == FEEDBACK_OUT_OF_GRID
    assert (
        uv_widgets._reject_feedback(LayoutRejectReason.NO_LEGAL_LAYOUT)
        == FEEDBACK_NO_LEGAL_LAYOUT
    )
    assert (
        uv_widgets._reject_feedback(LayoutRejectReason.SEARCH_CAP)
        == uv_widgets.FEEDBACK_SEARCH_BUDGET
    )
    assert uv_widgets._reject_feedback(None) == FEEDBACK_NO_LEGAL_LAYOUT


def test_free_grid_escape_cancels_active_move_without_commit(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "esc-0")
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    mid = QPoint(start.x() + unit * 6, start.y())
    _drag_card(card, start, mid, release=False)
    assert free.gesture().is_active()
    assert harness.page.handle_escape() is True
    assert requested == []
    assert not free.gesture().is_armed()
    assert free.ghost_overlay()._ghost_rect is None


def test_free_grid_selected_card_shows_handles_and_east_cursor(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "handle-0")
    _select_card(card)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "handle-0")
    assert card is not None
    assert card.model().selected
    overlay = free.ghost_overlay()
    assert overlay._handles_rect is not None
    _send_mouse_move(card, _east_handle_pos(card), buttons=Qt.NoButton)
    assert card.cursor().shape() == Qt.SizeHorCursor


def test_free_grid_resize_handle_snaps_shows_badge_and_commits(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "resize-0")
    _select_card(card)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "resize-0")
    assert card is not None
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = _east_handle_pos(card)
    end = QPoint(start.x() + unit * 2, start.y())
    _drag_card(card, start, end, release=False)
    session = free.gesture().session()
    assert session is not None and session.handle == "e"
    assert session.badge() == "16×6"
    assert free.ghost_overlay()._badge == "16×6"
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, end)
    assert requested == [("time", "resize-0", 0, 0, 16, 6, "drag-resize")]


def test_free_grid_shift_resize_keeps_aspect_ratio(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "ratio-0")
    _select_card(card)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "ratio-0")
    assert card is not None
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = _east_handle_pos(card)
    end = QPoint(start.x() + unit * 2, start.y())
    _drag_card(card, start, end, modifiers=Qt.ShiftModifier)
    assert requested == [("time", "ratio-0", 0, 0, 16, 8, "drag-resize")]


def test_free_grid_resize_span_clamps_to_grid_limits(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "clamp-0")
    _select_card(card)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "clamp-0")
    assert card is not None
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = _east_handle_pos(card)
    _drag_card(card, start, QPoint(start.x() + unit * 20, start.y()))
    assert requested == [("time", "clamp-0", 0, 0, 24, 6, "drag-resize")]
    _select_card(card)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "clamp-0")
    requested.clear()
    start = _east_handle_pos(card)
    _drag_card(card, start, QPoint(start.x() - unit * 20, start.y()))
    assert requested == [("time", "clamp-0", 0, 0, 4, 6, "drag-resize")]


def test_free_grid_overlap_resize_moves_blocker_without_modal(qtbot):
    harness = _Harness(qtbot)
    free, (card, _other) = _prepare_free_grid(harness, qtbot, "hit-0", "hit-1")
    _select_card(card)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "hit-0")
    assert card is not None
    group = []
    toasts = []
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    harness.page.feedback_requested.connect(toasts.append)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = _east_handle_pos(card)
    _drag_card(card, start, QPoint(start.x() + unit * 2, start.y()))
    assert toasts == [format_rearranged(2)]
    assert group == [
        (
            ("time", "hit-0", 0, 0, 16, 6),
            ("time", "hit-1", 16, 0, 12, 6),
        )
    ]


def test_free_grid_alt_shift_arrow_uses_keyboard_resize(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "key-1")
    card = harness.page.card_widget("time", "key-1")
    assert card is not None
    card.setFocus(Qt.OtherFocusReason)
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    qtbot.keyClick(card, Qt.Key_Right, Qt.AltModifier | Qt.ShiftModifier)
    assert requested == [("time", "key-1", 0, 0, 13, 6, "keyboard-resize")]


def _selection_view_ids(free) -> set[str]:
    return {ref.view_id for ref in free.gesture().selection()}


def _marquee(board, start: QPoint, end: QPoint, *, shift: bool = False) -> None:
    modifiers = Qt.ShiftModifier if shift else Qt.NoModifier
    QTest.mousePress(board, Qt.LeftButton, modifiers, start)
    _send_mouse_move(board, end, modifiers=modifiers)
    QTest.mouseRelease(board, Qt.LeftButton, modifiers, end)


def test_free_grid_marquee_selects_intersecting_cards(qtbot):
    harness = _Harness(qtbot)
    free, (left, right) = _prepare_free_grid(harness, qtbot, "box-0", "box-1")
    start = QPoint(8, max(left.geometry().bottom(), right.geometry().bottom()) + 16)
    end = QPoint(
        max(left.geometry().right(), right.geometry().right()) - 8,
        min(left.geometry().top(), right.geometry().top()) + 8,
    )
    assert start.y() < free.height()
    _marquee(free, start, end)
    assert _selection_view_ids(free) == {"box-0", "box-1"}
    assert left.model().selected and right.model().selected
    assert free.ghost_overlay()._handles_rect is None
    assert len(free.ghost_overlay()._selection_rects) == 2


def test_free_grid_shift_click_toggles_selection(qtbot):
    harness = _Harness(qtbot)
    free, (left, right) = _prepare_free_grid(harness, qtbot, "shift-0", "shift-1")
    _select_card(left)
    QTest.mouseClick(right, Qt.LeftButton, Qt.ShiftModifier, QPoint(40, 40))
    assert _selection_view_ids(free) == {"shift-0", "shift-1"}
    QTest.mouseClick(left, Qt.LeftButton, Qt.ShiftModifier, QPoint(40, 40))
    assert _selection_view_ids(free) == {"shift-1"}
    assert not left.model().selected
    assert right.model().selected


def test_free_grid_group_move_commits_once_and_keeps_relative_layout(qtbot):
    harness = _Harness(qtbot)
    free, (left, right) = _prepare_free_grid(harness, qtbot, "grp-0", "grp-1")
    _select_card(left)
    QTest.mouseClick(right, Qt.LeftButton, Qt.ShiftModifier, QPoint(40, 40))
    requested = []
    group = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    metrics = free.metrics()
    unit = metrics.row_height + metrics.gutter
    _drag_card(left, QPoint(24, 24), QPoint(24, 24 + unit))
    assert requested == []
    assert group == [
        (
            ("time", "grp-0", 0, 2, 12, 6),
            ("time", "grp-1", 12, 2, 12, 6),
        )
    ]


def test_free_grid_group_move_past_base_frame_commits_without_warning(qtbot):
    harness = _Harness(qtbot)
    free, (left, right) = _prepare_free_grid(harness, qtbot, "bad-0", "bad-1")
    _select_card(left)
    QTest.mouseClick(right, Qt.LeftButton, Qt.ShiftModifier, QPoint(40, 40))
    group = []
    toasts = []
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    harness.page.feedback_requested.connect(toasts.append)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    _drag_card(left, QPoint(24, 24), QPoint(24 + unit, 24))
    assert group == [
        (
            ("time", "bad-0", 2, 0, 12, 6),
            ("time", "bad-1", 14, 0, 12, 6),
        )
    ]
    assert toasts == [format_rearranged(2)]


def test_free_grid_delete_and_backspace_apply_to_whole_selection(qtbot):
    harness = _Harness(qtbot)
    free, (left, right) = _prepare_free_grid(harness, qtbot, "del-0", "del-1")
    _select_card(left)
    QTest.mouseClick(right, Qt.LeftButton, Qt.ShiftModifier, QPoint(40, 40))
    left.setFocus(Qt.OtherFocusReason)
    qtbot.keyClick(left, Qt.Key_Backspace)
    assert set(harness.unplaced) == {("time", "del-0"), ("time", "del-1")}


def test_free_grid_escape_clears_selection(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "esc-sel")
    _select_card(card)
    island = harness.page.card_context_island()
    assert _selection_view_ids(free) == {"esc-sel"}
    assert harness.page.selected_ref() == ("time", "esc-sel")
    assert island.isHidden()
    assert card.action_bar().isHidden()
    assert harness.page.selection_toolbar().isVisible()
    assert harness.page.handle_escape() is True
    assert _selection_view_ids(free) == set()
    assert harness.page.selected_ref() is None
    assert island.isHidden()
    assert not harness.page.selection_toolbar().isVisible()
    assert card.action_bar().isVisible()
    assert free.ghost_overlay()._handles_rect is None
    assert harness.page.handle_escape() is False
    assert not island.isVisible()


def test_template_escape_hides_card_context_island(qtbot):
    harness = _Harness(qtbot)
    _set_card_actions_pinned(harness)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    _select_card(card)
    island = harness.page.card_context_island()
    assert harness.page.selected_ref() == ("time", "time-1")
    assert island.isHidden()
    assert card.action_bar().isHidden()
    assert harness.page.selection_toolbar().isVisible()
    assert card.model().selected
    assert harness.page.handle_escape() is True
    assert harness.page.selected_ref() is None
    assert island.isHidden()
    assert not harness.page.selection_toolbar().isVisible()
    assert card.action_bar().isVisible()
    assert not card.model().selected
    assert harness.page.handle_escape() is False


def _blank_board_point(board) -> QPoint:
    for y in range(4, max(5, board.height() - 4), 8):
        for x in range(4, max(5, board.width() - 4), 8):
            pos = QPoint(x, y)
            if board._card_at(pos) is None:
                return pos
    raise AssertionError("free grid has no blank interior point")


def test_free_grid_empty_click_hides_card_context_island(qtbot):
    harness = _Harness(qtbot)
    _set_card_actions_pinned(harness)
    free, (card,) = _prepare_free_grid(harness, qtbot, "empty-click")
    _select_card(card)
    island = harness.page.card_context_island()
    assert island.isHidden()
    assert card.action_bar().isHidden()
    assert harness.page.selection_toolbar().isVisible()
    QTest.mouseClick(free, Qt.LeftButton, Qt.NoModifier, QPoint(4, 4))
    assert harness.page.selected_ref() is None
    assert _selection_view_ids(free) == set()
    assert island.isHidden()
    assert not harness.page.selection_toolbar().isVisible()
    assert card.action_bar().isVisible()


def test_free_grid_blank_press_dismisses_the_library(qtbot):
    harness = _Harness(qtbot)
    free, _cards = _prepare_free_grid(harness, qtbot, "lib-blank")
    harness.page.set_library_visible(True)
    assert harness.page.is_library_visible() is True
    QTest.mousePress(free, Qt.LeftButton, Qt.NoModifier, _blank_board_point(free))
    assert harness.page.is_library_visible() is False


def test_pinned_library_survives_a_blank_canvas_press(qtbot):
    harness = _Harness(qtbot)
    free, _cards = _prepare_free_grid(harness, qtbot, "lib-pin")
    harness.page.set_library_visible(True)
    harness.page.library_panel().set_pinned(True)
    QTest.mousePress(free, Qt.LeftButton, Qt.NoModifier, _blank_board_point(free))
    assert harness.page.is_library_visible() is True
    assert harness.page.active_panel() == PANEL_LIBRARY


def test_blank_press_during_drag_defers_the_dismiss(qtbot):
    harness = _Harness(qtbot)
    free, _cards = _prepare_free_grid(harness, qtbot, "lib-drag")
    harness.page.set_library_visible(True)
    harness.page._on_drag_started("ref")
    QTest.mousePress(free, Qt.LeftButton, Qt.NoModifier, _blank_board_point(free))
    assert harness.page.is_library_visible() is True
    assert harness.page._deferred_panel_close is not None
    harness.page._on_drag_finished()
    assert harness.page.is_library_visible() is False


def test_card_press_does_not_dismiss_the_library(qtbot):
    harness = _Harness(qtbot)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "lib-card")
    harness.page.set_library_visible(True)
    QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, QPoint(40, 40))
    assert harness.page.is_library_visible() is True


def test_blank_press_still_clears_selection_and_starts_marquee(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "lib-marq")
    _select_card(card)
    pos = _blank_board_point(free)
    QTest.mousePress(free, Qt.LeftButton, Qt.NoModifier, pos)
    assert _selection_view_ids(free) == set()
    assert harness.page.selected_ref() is None
    assert free.gesture().marquee() is not None


def test_template_blank_press_dismisses_the_library(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_2x2")
    add_ref(harness.board, make_ref("time", "time-1"))
    add_ref(harness.board, make_ref("time", "time-2"))
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    harness.page.set_library_visible(True)
    grid = harness.page.board_grid()
    QTest.mousePress(grid, Qt.LeftButton, Qt.NoModifier, _gutter_point(grid))
    assert harness.page.is_library_visible() is False


def test_template_gutter_click_hides_card_context_island(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_2x2")
    add_ref(harness.board, make_ref("time", "time-1"))
    add_ref(harness.board, make_ref("time", "time-2"))
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    _select_card(card)
    island = harness.page.card_context_island()
    assert island.isHidden()
    assert card.action_bar().isHidden()
    assert harness.page.selection_toolbar().isVisible()
    grid = harness.page.board_grid()
    QTest.mouseClick(grid, Qt.LeftButton, Qt.NoModifier, _gutter_point(grid))
    assert harness.page.selected_ref() is None
    assert island.isHidden()
    assert not harness.page.selection_toolbar().isVisible()
    assert card.action_bar().isVisible()


def test_board_host_padding_click_hides_card_context_island(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "host-pad")
    card = harness.page.card_widget("time", "host-pad")
    assert card is not None
    _select_card(card)
    island = harness.page.card_context_island()
    assert island.isHidden()
    assert card.action_bar().isHidden()
    assert harness.page.selection_toolbar().isVisible()
    QTest.mouseClick(
        harness.page._board_host, Qt.LeftButton, Qt.NoModifier, QPoint(2, 2)
    )
    assert harness.page.selected_ref() is None
    assert island.isHidden()
    assert not harness.page.selection_toolbar().isVisible()
    assert card.action_bar().isVisible()


def test_make_layout_mime_has_no_product_references():
    forbidden = {"make_layout_mime", "ULTRAVIEW_LAYOUT_MIME", "extract_layout_strings"}
    hits = []
    product_root = Path(__file__).resolve().parents[2] / "mf4_analyzer"
    for path in product_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Name):
                name = node.id
            elif isinstance(node, ast.Attribute):
                name = node.attr
            if name in forbidden:
                hits.append(f"{path.name}:{name}")
    assert hits == []


def test_library_drop_on_occupied_card_requires_replace_ring(qtbot, monkeypatch):
    monkeypatch.setattr(
        "mf4_analyzer.ui.chart_stack.ultraview.card_widgets.REPLACE_HOVER_MS", 1
    )
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    mime = _mime("order", "order-1")
    card.dragEnterEvent(_enter(mime))
    card.dropEvent(_drop(mime))
    assert harness.replaced == []
    card.dragEnterEvent(_enter(mime))
    qtbot.wait(30)
    overlay = harness.page.board_grid()._overlay
    assert overlay._ring_rect is not None
    card.dropEvent(_drop(mime))
    assert harness.replaced == [("primary", "order", "order-1")]


def test_library_drop_outside_replace_ring_cancels(qtbot, monkeypatch):
    monkeypatch.setattr(
        "mf4_analyzer.ui.chart_stack.ultraview.card_widgets.REPLACE_HOVER_MS", 1
    )
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    mime = _mime("order", "order-1")
    card.dragEnterEvent(_enter(mime))
    qtbot.wait(30)
    card.dragLeaveEvent(_leave())
    card.dropEvent(_drop(mime))
    assert harness.replaced == []
    assert harness.added == []


def test_free_grid_library_drop_on_card_without_ring_does_not_replace(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "ring-0")
    mime = _mime("order", "order-1")
    pos = card.geometry().center()
    expected_anchor = free.grid_anchor_at(pos)
    free.dragEnterEvent(_enter(mime, pos))
    free.dragMoveEvent(_move(mime, pos))
    assert free.ghost_overlay()._ghost_rect is not None
    free.dropEvent(_drop(mime, pos))
    assert harness.grid_replaced == []
    assert harness.grid_inserted == [("order", "order-1", expected_anchor)]
    inserted = free_grid_placement_for(harness.board, make_ref("order", "order-1"))
    assert inserted is not None
    assert inserted.rect != GridRect(0, 0, 4, 3)


def test_free_grid_add_without_pointer_uses_current_scroll_viewport_center(qtbot):
    harness = _Harness(qtbot)
    harness.page.resize(1000, 720)
    qtbot.wait(10)
    expected_anchor = harness.page.current_free_grid_insert_anchor()
    assert expected_anchor is not None

    harness.page.request_add("order", "centered-1")

    assert harness.grid_inserted == [("order", "centered-1", expected_anchor)]
    placed = free_grid_placement_for(harness.board, make_ref("order", "centered-1"))
    assert placed is not None
    assert placed.rect != GridRect(0, 0, 4, 3)


def test_free_grid_library_drop_on_ring_replaces(qtbot, monkeypatch):
    monkeypatch.setattr(
        "mf4_analyzer.ui.chart_stack.ultraview.card_widgets.REPLACE_HOVER_MS", 1
    )
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "ring-1")
    mime = _mime("order", "order-1")
    pos = card.geometry().center()
    free.dragEnterEvent(_enter(mime, pos))
    free.dragMoveEvent(_move(mime, pos))
    qtbot.wait(30)
    assert free.ghost_overlay()._ring_rect is not None
    free.dropEvent(_drop(mime, pos))
    assert harness.grid_replaced == [("time", "ring-1", "order", "order-1")]


def test_template_card_drag_to_empty_moves_and_to_occupied_swaps(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    source = harness.page.card_widget("time", "time-1")
    empty = harness.page.slot_widget("aux_0")
    assert source is not None and empty is not None
    grid = harness.page.board_grid()
    start = QPoint(20, 20)
    end = source.mapFrom(grid, empty.geometry().center())
    _drag_card(source, start, end)
    assert harness.swapped == [("primary", "aux_0")]

    add_ref(harness.board, make_ref("fft", "fft-1"))
    harness.page.set_board(harness.board)
    source = harness.page.card_widget("time", "time-1")
    other = harness.page.card_widget("fft", "fft-1")
    assert source is not None and other is not None
    harness.swapped.clear()
    end = source.mapFrom(grid, other.geometry().center())
    _drag_card(source, start, end)
    assert harness.swapped
    assert set(harness.swapped[0]) == {"aux_0", other.model().slot_id}


def test_overview_reuses_compositor_image_when_shown(qtbot):
    from mf4_analyzer.ui.chart_stack.ultraview.compositor import compose_board

    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.show_overview()
    overview = harness.page.board_overview()
    expected = compose_board(harness.board, {}, {}, scale=1, title=False)
    assert (overview._image.width(), overview._image.height()) == (
        expected.width(),
        expected.height(),
    )


def test_same_board_refresh_keeps_overview_visible(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    harness.page.show_overview()
    assert harness.page.board_overview().isVisible()
    harness.page.set_board(harness.board)
    assert harness.page.board_overview().isVisible()


def test_page_runtime_caches_shrink_after_remove_board_switch_and_reset(qtbot):
    harness = _Harness(qtbot)
    kept = make_ref("time", "time-1")
    dropped = make_ref("fft", "fft-1")
    add_ref(harness.board, kept)
    add_ref(harness.board, dropped)
    harness.page.set_board(harness.board)
    harness.page.set_preview(kept, FakePreview(kept, image=_image()))
    harness.page.set_preview(dropped, FakePreview(dropped, image=_image()))
    harness.page.set_ref_status(kept, STATUS_MISSING, True)
    harness.page.set_ref_status(dropped, STATUS_MISSING, True)
    assert set(harness.page._previews) == {kept, dropped}
    assert set(harness.page._statuses) == {kept, dropped}
    assert set(harness.page._ref_exists) == {kept, dropped}

    remove_ref(harness.board, dropped)
    harness.page.set_board(harness.board)
    assert set(harness.page._previews) == {kept}
    assert set(harness.page._statuses) == {kept}
    assert set(harness.page._ref_exists) == {kept}

    other = default_board()
    harness.page.set_board(other)
    assert harness.page._previews == {}
    assert harness.page._statuses == {}
    assert harness.page._ref_exists == {}

    harness.page.set_preview(kept, FakePreview(kept, image=_image()))
    harness.page.set_ref_status(kept, STATUS_MISSING, True)
    harness.page.clear_runtime_caches()
    assert harness.page._previews == {}
    assert harness.page._statuses == {}
    assert harness.page._ref_exists == {}


def test_board_switcher_does_not_rebuild_tabs_while_reordering(qtbot):
    switcher = BoardSwitcher()
    qtbot.addWidget(switcher)

    class _Board:
        def __init__(self, board_id: str, name: str) -> None:
            self.board_id = board_id
            self.name = name

    boards = [_Board("a", "A"), _Board("b", "B"), _Board("c", "C")]
    switcher.set_boards(boards, "a")
    tab = switcher.tab_bar()
    assert tab.count() == 3
    switcher._reordering = True
    switcher.set_boards(boards[:1], "a")
    assert tab.count() == 3
    assert switcher._pending_boards is not None
    QCoreApplication.processEvents()
    assert tab.count() == 1
    assert switcher._reordering is False
    assert switcher.board_ids() == ("a",)


def test_middle_pan_does_not_consume_left_release_during_card_drag(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "pan-0")
    requested = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    start = QPoint(16, 16)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    _drag_card(card, start, QPoint(start.x() + unit * 2, start.y()), release=False)
    assert free.gesture().is_active()
    mid_press = QMouseEvent(
        QEvent.MouseButtonPress,
        start,
        card.mapToGlobal(start),
        Qt.MiddleButton,
        Qt.MiddleButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(card, mid_press)
    assert harness.page.is_board_panning()
    assert not free.gesture().is_armed()
    left_release = QMouseEvent(
        QEvent.MouseButtonRelease,
        start,
        card.mapToGlobal(start),
        Qt.LeftButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(card, left_release)
    assert harness.page.is_board_panning()
    assert requested == []
    mid_release = QMouseEvent(
        QEvent.MouseButtonRelease,
        start,
        card.mapToGlobal(start),
        Qt.MiddleButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(card, mid_release)
    assert not harness.page.is_board_panning()
    assert requested == []


def test_free_grid_drag_can_drop_on_unplaced_rail(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "tray-0")
    rail = harness.page.tool_rail()
    qtbot.wait(10)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    _drag_card(card, start, QPoint(start.x() + unit, start.y()), release=False)
    rail_pos = QPoint(max(8, rail.width() // 2), max(8, rail.height() // 2))
    global_pos = rail.mapToGlobal(rail_pos)
    local = free.mapFromGlobal(global_pos)
    QApplication.sendEvent(
        free,
        QMouseEvent(
            QEvent.MouseButtonRelease,
            local,
            global_pos,
            Qt.LeftButton,
            Qt.NoButton,
            Qt.NoModifier,
        ),
    )
    assert harness.unplaced == [("time", "tray-0")]


def test_template_slot_drag_escape_cancels_without_swap(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_2x2")
    add_ref(harness.board, make_ref("time", "slot-a"))
    add_ref(harness.board, make_ref("time", "slot-b"))
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    card = harness.page.card_widget("time", "slot-a")
    assert card is not None
    start = QPoint(20, 20)
    QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, start)
    _send_mouse_move(
        card, QPoint(start.x() + QApplication.startDragDistance() + 24, start.y())
    )
    assert harness.page.board_grid().is_slot_drag_armed()
    assert harness.page.handle_escape() is True
    assert not harness.page.board_grid().is_slot_drag_armed()
    assert harness.swapped == []


def test_free_grid_move_past_base_frame_commits_without_warning(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "oob-0")
    requested = []
    toasts = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.feedback_requested.connect(toasts.append)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    _drag_card(card, start, QPoint(start.x() - unit * 8, start.y()))
    assert requested == [("time", "oob-0", -16, 0, 12, 6, "drag-move")]
    assert toasts == []


def test_free_grid_edge_drop_rejects_without_shrinking_neighbors(qtbot):
    harness = _Harness(qtbot)
    harness.board.layout_mode = LAYOUT_MODE_FREE_GRID
    harness.board.placements.clear()
    harness.board.unplaced.clear()
    harness.board.free_grid = [
        FreeGridPlacement(
            make_ref("time", "left-0"), GridRect(SAFETY_COLUMN_MIN, 0, 4, 3)
        ),
        FreeGridPlacement(
            make_ref("time", "left-1"), GridRect(SAFETY_COLUMN_MIN, 3, 4, 3)
        ),
        FreeGridPlacement(
            make_ref("time", "right-0"), GridRect(SAFETY_COLUMN_MIN + 4, 0, 8, 6)
        ),
    ]
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    free = harness.page._free_grid
    card = harness.page.card_widget("time", "right-0")
    assert card is not None and card.width() > 20
    origin = QRect(card.geometry())
    group = []
    requested = []
    toasts = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    harness.page.feedback_requested.connect(toasts.append)
    unit = free.metrics().column_width + free.metrics().gutter
    start = QPoint(24, 24)
    # The mover begins four cells inside the safety edge, so cross five cells
    # to reach the only real wall rather than the old 12-column base frame.
    mid = QPoint(24 - unit * 5, 24)
    _drag_card(card, start, mid, release=False)
    overlay = free.ghost_overlay()
    assert overlay.is_showing()
    assert overlay._legal is False
    assert overlay._safety_wall is True
    assert overlay._reject_mark is False
    assert overlay.edge_hint_mode() == "safety"
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, mid)
    assert requested == []
    assert group == []
    assert toasts == [FEEDBACK_OUT_OF_GRID]
    assert card.geometry().topLeft() == origin.topLeft()


def test_continuation_hint_copy_appears_once_per_workspace_gesture(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    free = page._free_grid
    clock = {"now": 0.0}
    page._monotonic = lambda: clock["now"]
    viewport = page.board_scroll_area().viewport()
    pointer = viewport.mapToGlobal(QPoint(1, max(1, viewport.height() // 2)))
    toasts = []
    page.feedback_requested.connect(toasts.append)

    free.workspace_gesture_changed.emit(True, pointer)
    overlay = free.ghost_overlay()
    assert overlay.edge_hint_mode() == "continue"
    assert overlay.edge_hint_copy() == ""
    assert "left" in overlay.edge_hint_sides()

    clock["now"] = 0.4
    page._edge_pan_tick_for_global(pointer)
    assert overlay.edge_hint_copy() == COPY[CONTINUE_EXPAND]
    assert toasts == []

    clock["now"] = 0.8
    page._edge_pan_tick_for_global(pointer)
    assert overlay.edge_hint_copy() == COPY[CONTINUE_EXPAND]
    assert toasts == []

    free.workspace_gesture_changed.emit(False, None)
    assert overlay.edge_hint_copy() == ""
    assert overlay.edge_hint_mode() is None


def test_crossing_base_frame_is_not_a_safety_red_wall(qtbot):
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "base-12")
    toasts = []
    harness.page.feedback_requested.connect(toasts.append)
    unit = free.metrics().column_width + free.metrics().gutter
    start = QPoint(16, 16)
    _drag_card(card, start, QPoint(start.x() + unit * 12, start.y()), release=False)
    overlay = free.ghost_overlay()
    assert overlay.is_showing()
    assert overlay.edge_hint_mode() != "safety"
    assert overlay._legal is True
    assert overlay._reject_mark is False
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, QPoint(start.x() + unit * 12, start.y()))
    assert toasts == []


def test_safety_bounds_use_copper_wall_not_base_frame(qtbot):
    harness = _Harness(qtbot)
    harness.board.layout_mode = LAYOUT_MODE_FREE_GRID
    harness.board.placements.clear()
    harness.board.unplaced.clear()
    harness.board.free_grid = [
        FreeGridPlacement(make_ref("time", "wall-0"), GridRect(SAFETY_COLUMN_MIN, 0, 4, 3))
    ]
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    free = harness.page._free_grid
    card = harness.page.card_widget("time", "wall-0")
    assert card is not None
    unit = free.metrics().column_width + free.metrics().gutter
    start = QPoint(24, 24)
    _drag_card(card, start, QPoint(24 - unit * 2, 24), release=False)
    overlay = free.ghost_overlay()
    assert overlay.is_showing()
    assert overlay.edge_hint_mode() == "safety"
    assert overlay._legal is False
    assert overlay._safety_wall is True
    assert overlay._reject_mark is False
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, QPoint(24 - unit * 2, 24))


def test_card_drag_near_viewport_edge_starts_page_edge_timer(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    free, (card,) = _prepare_free_grid(harness, qtbot, "edge-timer")
    geometry = []
    finished = []
    page.free_grid_geometry_requested.connect(lambda *payload: geometry.append(payload))
    free.drag_finished.connect(lambda: finished.append(True))
    page.set_board_zoom(1.0)
    viewport = page.board_scroll_area().viewport()
    start = QPoint(16, 16)
    QTest.mousePress(card, Qt.LeftButton, Qt.NoModifier, start)
    overlay = page._free_grid.ghost_overlay()
    ghost_before = overlay._ghost_rect
    bar = page.board_scroll_area().horizontalScrollBar()
    bar.setValue(bar.maximum())
    before = bar.value()
    edge_global = viewport.mapToGlobal(QPoint(2, max(1, viewport.height() // 2)))
    edge_local = card.mapFromGlobal(edge_global)
    _send_mouse_move(card, edge_local)
    assert page._edge_pan_timer.isActive()
    assert page._edge_pan_active
    page._edge_pan_tick_for_global(edge_global)
    page._edge_pan_tick_for_global(edge_global)
    assert bar.value() < before
    ghost_after = overlay._ghost_rect
    assert ghost_after is not None
    if ghost_before is not None:
        assert ghost_after != ghost_before
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, edge_local)
    assert not page._edge_pan_timer.isActive()
    assert not page._edge_pan_active
    assert len(geometry) <= 1
    assert len(finished) <= 1
    assert not free._pointer_coalesce_timer.isActive()
    assert not free.ghost_overlay().is_showing()


def test_library_drop_over_board_starts_edge_timer(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    free = page._free_grid
    mime = _mime("time", "time-1")
    viewport = page.board_scroll_area().viewport()
    pos = free.mapFromGlobal(viewport.mapToGlobal(QPoint(2, max(1, viewport.height() // 2))))
    free.dragEnterEvent(_enter(mime, pos))
    assert page._edge_pan_timer.isActive()
    free.dragLeaveEvent(_leave())
    assert not page._edge_pan_timer.isActive()


def _arm_free_grid_move(harness, qtbot, name):
    free, (card,) = _prepare_free_grid(harness, qtbot, name)
    requested = []
    group = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    mid = QPoint(start.x() + unit * 6, start.y())
    _drag_card(card, start, mid, release=False)
    assert free.gesture().is_active()
    return free, requested, group


def _assert_move_cancelled(free, requested, group) -> None:
    assert requested == []
    assert group == []
    assert not free.gesture().is_armed()
    assert free.ghost_overlay()._ghost_rect is None


def test_free_grid_focus_loss_cancels_active_move_without_commit(qtbot):
    """Both real delivery paths cancel a drag and do not commit it.

    ``changeEvent(WindowDeactivate)`` never runs for a window-system
    deactivation. ``sendEvent`` hits ``event()``. A foreign
    ``focusWindowChanged`` is what Alt-Tab delivers to a child page.
    """
    from PyQt5.QtGui import QWindow

    harness = _Harness(qtbot)
    free, requested, group = _arm_free_grid_move(harness, qtbot, "blur-0")
    QApplication.sendEvent(harness.page, QEvent(QEvent.WindowDeactivate))
    _assert_move_cancelled(free, requested, group)

    free, requested, group = _arm_free_grid_move(harness, qtbot, "blur-0b")
    foreign = QWindow()
    foreign.setObjectName("foreign-focus")
    harness.page._on_focus_window_changed(foreign)
    _assert_move_cancelled(free, requested, group)
    assert harness.page._viewport_router._installed
    assert not harness.page._viewport_router_is_active()


def test_deactivation_clears_space_pan_and_suspends_new_gestures(qtbot):
    from PyQt5.QtGui import QWindow

    harness = _Harness(qtbot)
    page = harness.page
    viewport = page.board_scroll_area().viewport()
    page.note_space(True)
    assert page.board_viewport().space_down()
    assert viewport.cursor().shape() == Qt.OpenHandCursor
    QApplication.sendEvent(page, QEvent(QEvent.WindowDeactivate))
    assert not page.board_viewport().space_down()
    assert viewport.cursor().shape() not in (Qt.OpenHandCursor, Qt.ClosedHandCursor)
    # Offscreen often leaves focusWindow at None. Re-showing is the
    # supported way back to an effective router.
    page.show()
    qtbot.wait(10)
    assert page._viewport_router._installed
    assert page._viewport_router_is_active()

    page.note_space(True)
    foreign = QWindow()
    page._on_focus_window_changed(foreign)
    assert not page.board_viewport().space_down()
    assert viewport.cursor().shape() not in (Qt.OpenHandCursor, Qt.ClosedHandCursor)
    assert page._viewport_router._installed
    assert not page._viewport_router_is_active()
    page._on_focus_window_changed(foreign)
    assert not page.board_viewport().space_down()

    viewport.setFocus(Qt.OtherFocusReason)
    QTest.keyPress(viewport, Qt.Key_Space)
    assert not page.board_viewport().space_down()

    page._on_focus_window_changed(page.window().windowHandle())
    assert page._viewport_router_is_active()
    QTest.keyPress(viewport, Qt.Key_Space)
    assert page.board_viewport().space_down()
    QTest.keyRelease(viewport, Qt.Key_Space)

    page._on_focus_window_changed(foreign)
    assert not page._viewport_router_is_active()
    page.hide()
    page.show()
    qtbot.wait(10)
    assert page._viewport_router._installed
    assert page._viewport_router_is_active()


def test_top_level_deactivate_clears_space_on_child_page(qtbot):
    """WindowDeactivate is delivered to the top-level window, then forwarded."""
    from PyQt5.QtWidgets import QVBoxLayout

    from mf4_analyzer.ui.chart_stack.ultraview.page import UltraViewPage

    host = QWidget()
    qtbot.addWidget(host)
    page = UltraViewPage(host)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(page)
    host.resize(1200, 800)
    host.show()
    qtbot.wait(10)
    assert not page.isWindow()
    page.note_space(True)
    assert page.board_viewport().space_down()
    QApplication.sendEvent(host, QEvent(QEvent.WindowDeactivate))
    assert not page.board_viewport().space_down()
    assert page.board_scroll_area().viewport().cursor().shape() not in (
        Qt.OpenHandCursor,
        Qt.ClosedHandCursor,
    )


def test_app_focus_changed_to_none_no_longer_cancels_active_move(qtbot):
    """focusChanged(now=None) is not window deactivation.

    It also fires when a popup hides mid-drag. Real deactivation is
    event(WindowDeactivate) and QGuiApplication.focusWindowChanged
    (see test_free_grid_focus_loss_cancels_active_move_without_commit).
    """
    harness = _Harness(qtbot)
    free, (card,) = _prepare_free_grid(harness, qtbot, "blur-none-0")
    metrics = free.metrics()
    unit = metrics.column_width + metrics.gutter
    start = QPoint(16, 16)
    mid = QPoint(start.x() + unit * 6, start.y())
    _drag_card(card, start, mid, release=False)
    assert free.gesture().is_active()

    harness.page._on_app_focus_changed(card, None)

    assert free.gesture().is_active()
    QTest.mouseRelease(card, Qt.LeftButton, Qt.NoModifier, mid)


def test_free_grid_move_to_signed_empty_cell_without_toast(qtbot):
    harness = _Harness(qtbot)
    harness.board.layout_mode = LAYOUT_MODE_FREE_GRID
    harness.board.placements.clear()
    harness.board.unplaced.clear()
    harness.board.free_grid = [
        FreeGridPlacement(make_ref("time", "clamp-1"), GridRect(4, 0, 8, 6)),
    ]
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    free = harness.page._free_grid
    card = harness.page.card_widget("time", "clamp-1")
    assert card is not None and card.width() > 20
    group = []
    requested = []
    toasts = []
    harness.page.free_grid_geometry_requested.connect(lambda *args: requested.append(args))
    harness.page.free_grid_group_geometry_requested.connect(group.append)
    harness.page.feedback_requested.connect(toasts.append)
    unit = free.metrics().column_width + free.metrics().gutter
    _drag_card(card, QPoint(16, 16), QPoint(16 - unit * 4, 16))
    assert toasts == []
    assert group == []
    assert requested == [("time", "clamp-1", -4, 0, 8, 6, "drag-move")]


def test_inactive_canvas_drops_stale_cards_when_mode_switches(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("time", "stale-0"))
    harness.page.set_board(harness.board)
    assert harness.page.board_grid().card_widgets()
    template_to_free_grid(harness.board)
    harness.page.set_board(harness.board)
    assert harness.page.board_grid().card_widgets() == []
    assert harness.page._free_grid.card_widgets()


def test_line_edit_focus_disables_board_shortcuts_and_clears_space_pan(qtbot):
    harness = _Harness(qtbot)
    search = harness.page.library_panel()._search
    harness.page.note_space(True)
    assert harness.page.board_viewport().space_down()
    harness.page._on_app_focus_changed(None, search)
    assert not harness.page.board_viewport().space_down()
    assert not harness.page._esc.isEnabled()
    assert not harness.page._grid_undo.isEnabled()
    for shortcut in (*harness.page._grid_undo_shortcuts, *harness.page._grid_redo_shortcuts):
        assert not shortcut.isEnabled()
    harness.page._on_app_focus_changed(search, harness.page)
    assert harness.page._esc.isEnabled()
    for shortcut in (*harness.page._grid_undo_shortcuts, *harness.page._grid_redo_shortcuts):
        assert shortcut.isEnabled()


def test_ultraview_registers_every_qt_undo_redo_binding_once(qtbot):
    harness = _Harness(qtbot)
    page = harness.page

    def _wanted(standard_key):
        texts = set()
        for seq in QKeySequence.keyBindings(standard_key):
            if seq.isEmpty():
                continue
            portable = seq.toString(QKeySequence.PortableText)
            if portable:
                texts.add(portable)
        return texts

    wanted = _wanted(QKeySequence.Undo) | _wanted(QKeySequence.Redo)
    found = {}
    for shortcut in page.findChildren(QShortcut):
        text = shortcut.key().toString(QKeySequence.PortableText)
        if text in wanted:
            found.setdefault(text, []).append(shortcut)
    assert set(found) == wanted
    assert all(len(shortcuts) == 1 for shortcuts in found.values())
    assert page._grid_undo in page._grid_undo_shortcuts
    assert page._grid_redo in page._grid_redo_shortcuts
    for shortcut in page._grid_undo_shortcuts:
        assert shortcut.context() == Qt.WidgetWithChildrenShortcut
    for shortcut in page._grid_redo_shortcuts:
        assert shortcut.context() == Qt.WidgetWithChildrenShortcut


def test_arm_replacement_opens_library_search(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    assert harness.page.active_panel() is None
    harness.page.arm_replacement("time", "time-1")
    assert harness.page.active_panel() == PANEL_LIBRARY
    assert harness.page.library_panel().isVisible()
    assert harness.page.library_panel().search_field().isVisible()
    assert harness.armed == [("time", "time-1")]


def test_locate_unplaced_view_opens_tray_body(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    move_to_unplaced(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    assert harness.page.active_panel() is None
    harness.page._on_locate("time", "time-1")
    assert harness.page.active_panel() == PANEL_UNPLACED
    tray = harness.page.unplaced_tray()
    assert tray.isVisible()
    assert tray.body().isVisible()
    assert tray.item_widgets()[0].ref() == ("time", "time-1")


def test_open_unplaced_tray_focuses_first_item(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "time-1"))
    move_to_unplaced(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    assert harness.page.active_panel() is None
    harness.page.open_unplaced_tray()
    assert harness.page.active_panel() == PANEL_UNPLACED
    tray = harness.page.unplaced_tray()
    assert tray.isVisible()
    assert tray.body().isVisible()
    assert tray.item_widgets()[0].ref() == ("time", "time-1")


def test_empty_slot_without_selection_opens_library(qtbot):
    harness = _Harness(qtbot)
    feedback = []
    harness.page.feedback_requested.connect(feedback.append)
    harness.page._on_empty_slot("primary")
    assert harness.page.active_panel() == PANEL_LIBRARY
    assert harness.page.library_panel().isVisible()
    assert feedback == ["先打开 View 库并选择一个 View"]
    assert harness.added == []


def test_layout_picker_exposes_template_thumbnails(qtbot):
    harness = _Harness(qtbot)
    picker = harness.page._layout_popover
    assert picker.thumb_button("hero_left_4") is not None
    assert picker.thumb_button("grid_4x3") is not None
    assert picker.findChild(QToolButton, "ultraViewLayoutPopoverFreeGrid").isChecked()
    picker.thumb_button("grid_2x2").click()
    assert harness.layouts == ["grid_2x2"]


def test_display_and_export_overlays_anchor_under_global_island(qtbot):
    harness = _Harness(qtbot)
    qtbot.wait(20)
    host = harness.page.canvas_host()
    island = harness.page.global_island()
    rail = harness.page.tool_rail()

    QTest.mouseClick(island.display_button(), Qt.LeftButton)
    overlay = host.overlay("display")
    assert harness.page.active_panel() == "display"
    assert overlay is not None and overlay.isVisible()
    assert overlay.geometry().top() >= island.geometry().bottom()
    assert abs(overlay.geometry().right() - island.geometry().right()) <= 2
    assert overlay.geometry().left() > rail.geometry().right()
    assert overlay.height() <= overlay.sizeHint().height() + 24

    QTest.mouseClick(island.export_button(), Qt.LeftButton)
    overlay = host.overlay("export")
    assert harness.page.active_panel() == "export"
    assert overlay is not None and overlay.isVisible()
    assert overlay.geometry().top() >= island.geometry().bottom()
    assert abs(overlay.geometry().right() - island.geometry().right()) <= 2
    assert overlay.geometry().left() > rail.geometry().right()
    assert overlay.height() <= overlay.sizeHint().height() + 24
    assert overlay.height() < 220


def _floating_chrome_geometry(page):
    host = page.canvas_host()
    widgets = {
        "scroll": page._board_scroll,
        "rail": page.tool_rail(),
        "board": page.board_island(),
        "global": page.global_island(),
        "status": page.status_island(),
        "navigation": page.navigation_island(),
        "hint": page._empty_board_hint,
        "minimap": page._minimap,
    }
    widgets.update({f"overlay:{k}": w for k, w in host._overlays.items()})
    rects = {
        name: widget.geometry().getRect()
        for name, widget in widgets.items()
        if widget.isVisible()
    }
    for key, button in page.tool_rail()._buttons.items():
        origin = button.mapTo(host, QPoint(0, 0))
        rects[f"rail:{key}"] = (
            origin.x(), origin.y(), button.width(), button.height())
    return rects


@pytest.mark.parametrize("panel", [None, PANEL_LIBRARY, PANEL_UNPLACED])
def test_page_resize_settles_floating_chrome_once_in_the_same_frame(qtbot, panel):
    """Crossing the compact-stage boundary must not paint the old rail first.

    The rail's height, and the y of a panel anchored to a rail button, both
    depend on the rail density chosen for the NEW stage. One pass per resize
    has to settle all of it, with no queued corrective pass.
    """
    harness = _Harness(qtbot)
    page = harness.page
    qtbot.wait(20)
    if panel is not None:
        assert page._open_panel(panel)
        qtbot.wait(20)
    passes = []
    apply = page._floating_chrome.apply
    page._floating_chrome.apply = lambda *args: (passes.append(1), apply(*args))

    rail = page.tool_rail()
    seen = set()
    for size in ((1600, 639), (1600, 900), (1600, 700), (800, 560), (1280, 800)):
        passes.clear()
        page.resize(*size)
        assert page.canvas_host().size() == page.size()
        same_frame = _floating_chrome_geometry(page)
        seen.add(rail.is_compact())
        qtbot.wait(20)
        assert _floating_chrome_geometry(page) == same_frame, size
        assert len(passes) == 1, size
    assert seen == {True, False}


@pytest.mark.parametrize("width,height", [(1280, 800), (800, 560)])
def test_floating_chrome_projects_edge_rhythm_and_compact_tool_rail(qtbot, width, height):
    """The page maps the pure layout to a content-height, centred ToolRail."""
    harness = _Harness(qtbot)
    harness.page.resize(width, height)
    qtbot.wait(20)

    host = harness.page.canvas_host()
    rail = harness.page.tool_rail()
    board_island = harness.page.board_island()
    status_island = harness.page.status_island()
    global_island = harness.page.global_island()
    navigation_island = harness.page.navigation_island()
    layout = harness.page._floating_layout()

    def geometry(widget):
        rect = widget.geometry()
        return (rect.x(), rect.y(), rect.width(), rect.height())

    assert geometry(rail) == (
        layout.rail.x,
        layout.rail.y,
        layout.rail.width,
        layout.rail.height,
    )
    assert rail.x() == board_island.x() == status_island.x()
    assert global_island.x() + global_island.width() == navigation_island.x() + navigation_island.width()
    assert rail.height() == layout.rail.height
    assert rail.height() <= rail.sizeHint().height()
    assert rail.height() < host.height()
    if height >= 640:
        assert rail.height() == rail.sizeHint().height()
        assert abs((2 * rail.y() + rail.height()) - host.height()) <= 1


def test_empty_board_library_cta_and_canvas_hint_retract_after_cards(qtbot):
    harness = _Harness(qtbot)
    qtbot.wait(20)
    page = harness.page
    library = page.tool_rail().panel_button(PANEL_LIBRARY)
    hint = page.canvas_host().findChild(QLabel, "ultraViewEmptyBoardHint")
    assert library is not None and hint is not None
    assert library.property("emptyCta") == "true"
    assert hint.isVisible()
    assert "View 库" in hint.text()

    QTest.mouseClick(library, Qt.LeftButton)
    qtbot.wait(20)
    assert page.active_panel() == PANEL_LIBRARY
    assert library.property("emptyCta") == "true"
    assert not hint.isVisible()

    QTest.mouseClick(library, Qt.LeftButton)
    qtbot.wait(20)
    assert page.active_panel() is None
    assert hint.isVisible()

    add_ref(harness.board, make_ref("time", "time-1"))
    page.set_board(harness.board)
    assert library.property("emptyCta") != "true"
    assert not hint.isVisible()


def test_library_overlay_keeps_section_and_row_height(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    qtbot.wait(20)
    library = harness.page.library_panel()
    button = harness.page.tool_rail().panel_button(PANEL_LIBRARY)
    assert button is not None
    QTest.mouseClick(button, Qt.LeftButton)
    qapp.processEvents()
    assert harness.page.active_panel() == PANEL_LIBRARY
    assert library.isVisible()
    assert library.width() >= LIBRARY_DEFAULT_WIDTH
    assert library.height() >= 400
    headers = [library.section_headers()[section] for section in SOURCE_SECTIONS]
    assert len(headers) == 5
    header_y = []
    for header in headers:
        # Pinned, not bracketed: the old 22..40 window was wide enough to sit still
        # while the time card was being clipped by 51px. Section heads are a fixed
        # outer-box height now (plan §4).
        assert header.height() == uv_widgets.LIBRARY_SECTION_HEAD_HEIGHT
        title = header.findChild(QLabel, "ultraViewLibrarySectionTitle")
        assert title is not None
        assert "个 View" not in title.text()
        assert header.findChild(QLabel, "ultraViewLibrarySectionCount") is None
        assert header.text()
        header_y.append(header.mapTo(library, QPoint(0, 0)).y())
    for previous, current in zip(header_y, header_y[1:]):
        assert current >= previous + 22
    rows = [widget for widget in library.row_widgets() if widget.isVisible()]
    assert len(rows) >= 6
    for row in rows:
        assert row.height() == uv_widgets.LIBRARY_ROW_HEIGHT


def test_library_overlay_height_is_constant_across_content_changes(qtbot, qapp):
    """The panel's outer rect must not follow its own content (plan §1.1, R1 + R2).

    Recorded before the fix in
    ``docs/analyzer/verify/2026-08-15-ultraview-library-probes/baseline.txt``: the
    height walked 656 -> 356 -> 488 -> 530 as the content changed, and because the
    anchor centres the panel on the trigger button, that shrinkage came back out as
    an 83px slide of the *top edge*. Both mechanisms have to die for the jumping to
    stop, so this asserts the rect field-by-field rather than just the height.
    """
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)  # the plan's §3.2 reference size
    page.show()
    qtbot.waitExposed(page)
    page.set_library_rows(_dense_rows())
    qapp.processEvents()
    button = page.tool_rail().panel_button(PANEL_LIBRARY)
    assert button is not None
    QTest.mouseClick(button, Qt.LeftButton)
    qapp.processEvents()
    assert page.active_panel() == PANEL_LIBRARY
    library = page.library_panel()
    assert library.isVisible()

    def rect_now() -> tuple[int, int, int, int]:
        # The product only re-places the overlay on resize / reopen / set_board, so
        # the jump lands later than the operation that caused it. Forcing a re-place
        # after every step is what makes that delayed jump observable here.
        page._apply_floating_layout()
        qapp.processEvents()
        geometry = library.geometry()
        return (geometry.x(), geometry.y(), geometry.width(), geometry.height())

    opened = rect_now()
    # §3.2: at this window size nothing clamps, so the panel shows its design height.
    assert opened[3] == uv_widgets.LIBRARY_OVERLAY_HEIGHT

    library.section_headers()["time"].click()
    qapp.processEvents()
    assert library.is_section_expanded("time") is False
    assert rect_now() == opened, "折叠时域"

    library.section_headers()["time"].click()
    qapp.processEvents()
    assert library.is_section_expanded("time") is True
    assert rect_now() == opened, "展开时域"

    library.search_field().setText("View 1")
    qapp.processEvents()
    assert rect_now() == opened, "搜索 View 1"

    library.search_field().setText("")
    qapp.processEvents()
    assert rect_now() == opened, "清空搜索"


def test_library_section_frames_are_never_shorter_than_their_minimum(qtbot, qapp):
    """No section card may be squeezed below the height its own children need.

    Plan §1.2: the time card rendered at 164 against a minimumSizeHint of 215, so the
    fourth View row was sliced by the card's bottom border. The cause is a hand-written
    body-height formula that undercounts what Qt already knows (528 vs 579).
    """
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)
    page.show()
    qtbot.waitExposed(page)
    page.set_library_rows(_dense_rows())
    page.set_library_visible(True)
    qapp.processEvents()
    library = page.library_panel()
    assert library.browse_mode() == "groups"

    frames = library.section_widgets()
    assert tuple(frames) == SOURCE_SECTIONS
    clipped = {
        section: (frame.height(), frame.minimumSizeHint().height())
        for section, frame in frames.items()
        if frame.height() < frame.minimumSizeHint().height()
    }
    assert not clipped, f"section cards clipped below their own minimum: {clipped}"


def test_library_add_refresh_keeps_all_sections_scrollable_without_reopen(qtbot, qapp):
    """Adding a View must not squeeze five fresh section frames into one viewport.

    The add signal triggers the same membership refresh as the coordinator.  A
    rebuild cannot read a newly-created layout's temporary 22px minimum and
    overwrite the scroll body's last valid minimum before Qt has polished the
    new section widgets.  Reopening the Library used to repair that by chance.
    """
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)
    page.show()
    qtbot.waitExposed(page)
    rows = [
        LibraryRow(
            section=section,
            view_id=f"{section}-1",
            name="View 1",
            tab_color="#3B82F6",
            source_summary="Rte_TAS_mTorsionBarTorque_xds16",
        )
        for section in SOURCE_SECTIONS
    ]
    page.set_library_rows(rows)
    page.set_library_visible(True)
    qapp.processEvents()
    library = page.library_panel()
    time_row = next(row for row in library.row_widgets() if row.row().section == "time")
    add_button = time_row.findChild(QToolButton, "ultraViewLibraryAdd")
    assert add_button is not None
    QTest.mouseClick(add_button, Qt.LeftButton)
    assert harness.added == []
    assert [(section, view_id) for section, view_id, _anchor in harness.grid_inserted] == [
        ("time", "time-1")
    ]
    qtbot.wait(20)

    assert library._body.minimumHeight() > library._scroll.viewport().height()
    assert library._scroll.verticalScrollBar().maximum() > 0
    clipped = {
        section: (frame.height(), frame.minimumSizeHint().height())
        for section, frame in library.section_widgets().items()
        if frame.height() < frame.minimumSizeHint().height()
    }
    assert not clipped, f"add refresh squeezed library sections: {clipped}"


def test_library_width_contract_and_selected_row_gutter_have_no_crossing_rule(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)
    page.show()
    qtbot.waitExposed(page)
    page.set_library_visible(True)
    qapp.processEvents()
    library = page.library_panel()

    assert library.width() == uv_widgets.LIBRARY_DEFAULT_WIDTH == 296
    assert library.maximumWidth() == uv_widgets.LIBRARY_MAX_WIDTH == 296
    library.set_selected("time", "time-1")
    qapp.processEvents()
    section = library.section_widgets()["time"]
    rows = [row for row in library.row_widgets() if row.row().section == "time"]
    first, second = rows[:2]
    gutter = second.geometry().top() - first.geometry().bottom() - 1
    assert gutter >= uv_widgets.LIBRARY_SELECTED_ROW_GUTTER
    rule = section.findChild(QWidget, "ultraViewLibrarySectionRule")
    assert rule is not None
    assert rule.geometry().bottom() < first.geometry().top()

    # The only valid rule is between the section header and body.  The selected
    # row's lower gutter has no sibling separator to cut across its roundness.
    image = section.grab().toImage()
    y = first.geometry().bottom() + max(1, gutter // 2)
    pixels = [
        QColor(image.pixel(x, y))
        for x in range(16, max(17, section.width() - 16), max(1, section.width() // 9))
    ]
    spread = max(
        max(pixel.red() for pixel in pixels) - min(pixel.red() for pixel in pixels),
        max(pixel.green() for pixel in pixels) - min(pixel.green() for pixel in pixels),
        max(pixel.blue() for pixel in pixels) - min(pixel.blue() for pixel in pixels),
    )
    assert spread < 18, [pixel.name() for pixel in pixels]


def test_library_sections_share_the_panel_surface(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)
    page.show()
    qtbot.waitExposed(page)
    page.set_library_visible(True)
    qapp.processEvents()
    library = page.library_panel()
    from mf4_analyzer.ui_kit.ultraview_style import ULTRAVIEW_TITANIUM

    fills = []
    for section in SOURCE_SECTIONS:
        frame = library.section_widgets()[section]
        header = library.section_headers()[section]
        image = frame.grab().toImage()
        point = header.mapTo(frame, QPoint(header.width() - 34, header.height() // 2))
        fill = QColor(image.pixel(point))
        expected = QColor(ULTRAVIEW_TITANIUM["surface_solid"])
        assert max(
            abs(fill.red() - expected.red()),
            abs(fill.green() - expected.green()),
            abs(fill.blue() - expected.blue()),
        ) <= 8
        fills.append(fill)
    assert {fill.name() for fill in fills} == {"#ffffff"}
    assert all(fill.lightness() >= 230 for fill in fills)


def test_library_row_actions_are_square_and_use_status_ink(qtbot, qapp):
    """Check actual geometry and ink after polishing the full application QSS."""
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("frf", "frf-1"))
    harness.page.set_board(harness.board)
    harness.page.resize(1280, 800)
    harness.page.show()
    qtbot.waitExposed(harness.page)
    harness.page.set_library_visible(True)
    qapp.processEvents()
    library = harness.page.library_panel()

    add_row = next(widget for widget in library.row_widgets() if widget.row().view_id == "fft-1")
    remove_row = next(widget for widget in library.row_widgets() if widget.row().view_id == "frf-1")
    add_button = add_row.findChild(QToolButton, "ultraViewLibraryAdd")
    remove_button = remove_row.findChild(QToolButton, "ultraViewLibraryAdd")
    assert add_button.property("action") == "add"
    assert remove_button.property("action") == "remove"

    size = uv_widgets.LIBRARY_ROW_ACTION_SIZE
    assert size == 28
    for button in (add_button, remove_button):
        assert (button.width(), button.height()) == (size, size), (
            button.property("action"), button.width(), button.height()
        )

    for button, ink in ((add_button, "#2F7D5C"), (remove_button, "#B4493F")):
        assert button.palette().color(button.foregroundRole()) == QColor(ink)
        # A partially covered glyph pixel may blend with its background.
        assert round(_chroma(_loudest_pixel(button)) * 255) <= round(_chroma(QColor(ink)) * 255)

    assert _hue_gap(_centre_pixel(add_button), _centre_pixel(remove_button)) > 40


def test_library_pin_keeps_overlay_open_on_canvas_click(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    harness.page.resize(1600, 900)
    harness.page.show()
    qtbot.waitExposed(harness.page)
    harness.page.set_library_visible(True)
    qapp.processEvents()
    library = harness.page.library_panel()
    host = harness.page.canvas_host()
    assert library.isVisible()
    library.set_pinned(True)
    assert library.is_pinned() is True
    assert host.overlay_closes_on_canvas(PANEL_LIBRARY) is False
    QTest.mouseClick(host.canvas_widget(), Qt.LeftButton)
    qapp.processEvents()
    assert library.isVisible()
    assert harness.page.active_panel() == PANEL_LIBRARY
    harness.page.handle_escape()
    qapp.processEvents()
    assert library.isVisible() is False
    assert library.is_pinned() is True


def test_library_section_headers_use_the_opaque_panel_surface(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    harness.page.set_library_visible(True)
    qapp.processEvents()
    library = harness.page.library_panel()
    header = library.section_headers()["time"]
    pos = header.mapTo(library, QPoint(max(12, header.width() - 8), header.height() // 2))
    image = library.grab().toImage()
    pixel = QColor(image.pixel(min(pos.x(), image.width() - 1), min(pos.y(), image.height() - 1)))
    from mf4_analyzer.ui_kit.ultraview_style import ULTRAVIEW_TITANIUM

    expected = QColor(ULTRAVIEW_TITANIUM["surface_solid"])
    assert max(
        abs(pixel.red() - expected.red()),
        abs(pixel.green() - expected.green()),
        abs(pixel.blue() - expected.blue()),
    ) <= 8
    assert pixel.lightness() >= 235


def test_library_outer_corner_pixels_stay_with_the_overlay_shell(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    page.resize(1280, 800)
    page.show()
    qtbot.waitExposed(page)
    page.set_library_visible(True)
    qapp.processEvents()
    library = page.library_panel()
    image = page.grab().toImage()
    origin = library.mapTo(page, QPoint(0, 0))
    probes = (
        (origin.x(), origin.y(), origin.x() - 2, origin.y() - 2),
        (origin.x() + library.width() - 1, origin.y(), origin.x() + library.width() + 1, origin.y() - 2),
        (origin.x(), origin.y() + library.height() - 1, origin.x() - 2, origin.y() + library.height() + 1),
        (
            origin.x() + library.width() - 1,
            origin.y() + library.height() - 1,
            origin.x() + library.width() + 1,
            origin.y() + library.height() + 1,
        ),
    )
    for corner_x, corner_y, outside_x, outside_y in probes:
        corner = QColor(image.pixel(corner_x, corner_y))
        outside = QColor(image.pixel(outside_x, outside_y))
        assert max(
            abs(corner.red() - outside.red()),
            abs(corner.green() - outside.green()),
            abs(corner.blue() - outside.blue()),
        ) <= 18, (corner.name(), outside.name())


def test_unplaced_overlay_stacks_items_vertically(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "tray-a"))
    add_ref(harness.board, make_ref("fft", "tray-b"))
    move_to_unplaced(harness.board, make_ref("time", "tray-a"))
    move_to_unplaced(harness.board, make_ref("fft", "tray-b"))
    harness.page.set_board(harness.board)
    qtbot.wait(20)
    tray = harness.page.unplaced_tray()
    QTest.mouseClick(harness.page.tool_rail().panel_button(PANEL_UNPLACED), Qt.LeftButton)
    qapp.processEvents()
    assert harness.page.active_panel() == PANEL_UNPLACED
    assert tray.isVisible()
    items = tray.item_widgets()
    assert len(items) == 2
    assert items[1].y() > items[0].y()
    assert items[1].geometry().top() >= items[0].geometry().bottom() - 2
    assert tray.body().horizontalScrollBar().maximum() == 0
    assert tray.width() >= 320
    assert tray.height() >= 140
    for item in items:
        assert item.height() >= 36
        assert item.width() >= items[0].width() - 2
        assert item.width() >= 240


def test_filter_overlay_is_a_vertical_stack(qtbot):
    harness = _Harness(qtbot)
    qtbot.wait(20)
    filter_button = harness.page.tool_rail().panel_button(PANEL_FILTER)
    assert filter_button is not None
    QTest.mouseClick(filter_button, Qt.LeftButton)
    overlay = harness.page.compare_rail()
    assert harness.page.active_panel() == PANEL_FILTER
    assert overlay.isVisible()
    assert overlay.height() >= 160
    assert overlay.width() <= 320
    buttons = [
        child
        for child in overlay.findChildren(QPushButton)
        if child.objectName() == "ultraViewCompareButton"
    ]
    assert len(buttons) == 5
    for previous, current in zip(buttons, buttons[1:]):
        assert current.y() > previous.y()


def test_free_grid_toggle_is_inside_layout_panel(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    page.tool_rail().panel_button(PANEL_LAYOUT).click()
    template = page._layout_popover.findChild(QToolButton, "ultraViewLayoutPopoverTemplate")
    assert template.isVisible() and template.accessibleName() and template.toolTip()
    QTest.mouseClick(template, Qt.LeftButton)
    assert harness.free_grid == [False]
    assert page.active_panel() == PANEL_LAYOUT
    assert not page.compare_rail().isVisible()


def test_free_grid_to_template_overflow_opens_unplaced(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "split_horizontal")
    add_ref(harness.board, make_ref("time", "keep-0"))
    add_ref(harness.board, make_ref("fft", "keep-1"))
    add_ref(harness.board, make_ref("frf", "overflow-0"))
    template_to_free_grid(harness.board)
    harness.page.set_board(harness.board)
    assert harness.page.active_panel() is None
    free_grid_to_template(harness.board, "split_horizontal")
    harness.page.set_board(harness.board)
    qtbot.wait(20)
    assert harness.board.unplaced
    assert harness.page.active_panel() == PANEL_UNPLACED
    assert harness.page.unplaced_tray().body().isVisible()


def test_minimap_hides_when_free_grid_fits_and_on_template(qtbot):
    harness = _Harness(qtbot)
    harness.page.resize(1600, 900)
    harness.page.zoom_fit()
    qtbot.wait(20)
    assert not harness.page.free_grid_minimap().isVisible()
    _prepare_free_grid(harness, qtbot, "fit-0")
    harness.page.set_board_zoom(3.0)
    qtbot.wait(20)
    scroll = harness.page.board_scroll_area()
    assert harness.page.card_widget("time", "fit-0").width() > scroll.viewport().width()
    assert (
        scroll.horizontalScrollBar().maximum() > 0
        or scroll.verticalScrollBar().maximum() > 0
    )
    assert harness.page.free_grid_minimap().isVisible()
    free_grid_to_template(harness.board, harness.board.layout_id)
    harness.page.set_board(harness.board)
    qtbot.wait(10)
    assert not harness.page.free_grid_minimap().isVisible()


def test_closing_layout_panel_does_not_change_layout_mode(qtbot):
    harness = _Harness(qtbot)
    rail = harness.page.tool_rail()
    layout = rail.panel_button(PANEL_LAYOUT)
    assert layout is not None
    assert harness.page._layout_popover.findChild(QToolButton, "ultraViewLayoutPopoverFreeGrid").isChecked()
    assert layout.property("modeActive") != "true"
    QTest.mouseClick(layout, Qt.LeftButton)
    qtbot.wait(10)
    assert harness.page.active_panel() == PANEL_LAYOUT
    assert layout.property("panelOpen") == "true"
    assert layout.property("modeActive") != "true"
    QTest.mouseClick(layout, Qt.LeftButton)
    qtbot.wait(10)
    assert harness.page.active_panel() is None
    assert layout.property("panelOpen") != "true"
    assert layout.property("modeActive") != "true"
    assert harness.page.board().layout_mode == LAYOUT_MODE_FREE_GRID


def test_new_board_first_show_fits_the_working_frame(qtbot):
    harness = _Harness(qtbot)
    fill = harness.page._content_fill_rect()
    from mf4_analyzer.ui.chart_stack.ultraview.free_grid import screen_grid_metrics
    from mf4_analyzer.ui.chart_stack.ultraview.viewport import (
        BOARD_FIT_ZOOM_MAX,
        board_fit_zoom,
        two_card_working_frame,
    )

    expected = board_fit_zoom(
        two_card_working_frame(screen_grid_metrics(())),
        (float(fill.width), float(fill.height)),
    )
    assert harness.page.board_zoom() == pytest.approx(expected)
    assert expected <= BOARD_FIT_ZOOM_MAX
    assert harness.page.board().layout_mode == LAYOUT_MODE_FREE_GRID


def test_autofit_button_disabled_in_template_mode(qtbot):
    harness = _Harness(qtbot)
    _set_card_actions_pinned(harness)
    set_layout(harness.board, "grid_2x2")
    add_ref(harness.board, make_ref("time", "a"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "a")
    assert card is not None
    button = card.action_button("fit")
    assert button is not None
    assert button.isVisible()
    assert not button.isEnabled()
    assert "自由网格" in button.toolTip()
    assert harness.page.board().layout_mode == LAYOUT_MODE_TEMPLATE


def test_autofit_button_enabled_on_free_grid_without_selecting(qtbot):
    harness = _Harness(qtbot)
    _set_card_actions_pinned(harness)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "fit-ready")
    button = card.action_button("fit")
    assert button is not None
    assert button.isVisible()
    assert button.isEnabled()
    assert "按原图比例" in button.toolTip()
    requested = []
    harness.page.free_grid_autofit_requested.connect(
        lambda section, view_id: requested.append((section, view_id))
    )
    QTest.mouseClick(button, Qt.LeftButton)
    assert requested == [("time", "fit-ready")]


def test_card_context_residents_do_not_overlap_at_800px(qtbot):
    harness = _Harness(qtbot)
    _set_card_actions_pinned(harness)
    harness.page.resize(800, 560)
    add_ref(harness.board, make_ref("time", "time-1"))
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("time", "time-1")
    assert card is not None
    qtbot.wait(20)
    assert harness.page.card_context_island().isHidden()
    bar = card.action_bar()
    assert bar.isVisible()
    visible_actions = [
        button.property("contextAction")
        for button in bar.findChildren(QToolButton)
        if button.isVisible()
    ]
    assert visible_actions == ["open", "focus", "fit", "remove", "more"]
    boxes = [
        button.geometry()
        for button in bar.findChildren(QToolButton)
        if button.isVisible()
    ]
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            assert not first.intersects(second)
    mapped = QRect(bar.mapTo(card, QPoint(0, 0)), bar.size())
    assert card.rect().contains(mapped)


def test_template_title_only_lod_hides_preview_backing_and_keeps_type(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "hero_left_4")
    add_ref(harness.board, make_ref("order", "View 1"))
    ref = make_ref("order", "View 1")
    harness.page.set_library_rows(
        [
            LibraryRow(
                section="order",
                view_id="View 1",
                name="View 1",
                tab_color="#9b6bd0",
                status=STATUS_MISSING,
                on_board=True,
                source_summary="order-src",
            )
        ]
    )
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="View 1", captured_digest="order-digest"),
    )
    harness.page.set_board(harness.board)
    card = harness.page.card_widget("order", "View 1")
    assert card is not None
    geom_before = QRect(card.geometry())
    harness.page.set_board_zoom(0.35)
    qtbot.wait(10)
    chip = card.findChild(QToolButton, "ultraViewCardTypeChip")
    assert chip is not None and chip.isVisible()
    assert "阶次" in (chip.text() + chip.toolTip() + chip.accessibleName())
    assert card._title.full_text() == "View 1"
    assert not card._image.isVisible() or card._image.height() == 0
    assert card.footer_height() == 0
    assert card.isVisible()
    assert card.focusPolicy() == Qt.StrongFocus
    assert slot_occupant(harness.page.board(), card.slot_id()) == ref
    del geom_before
    assert harness.page._previews[ref].captured_digest == "order-digest"


def test_lod_matrix_keeps_type_chip_across_window_widths(qtbot):
    harness = _Harness(qtbot)
    add_ref(harness.board, make_ref("time", "View 1"))
    ref = make_ref("time", "View 1")
    harness.page.set_library_rows(
        [
            LibraryRow(
                section="time",
                view_id="View 1",
                name="View 1",
                tab_color="#2d7ff9",
                status=STATUS_MISSING,
                on_board=True,
                source_summary="time-src",
            )
        ]
    )
    harness.page.set_preview(
        ref,
        FakePreview(ref=ref, image=_image(), title="View 1"),
    )
    harness.page.set_board(harness.board)
    for width, height in ((800, 560), (1280, 800), (1440, 900)):
        harness.page.resize(width, height)
        qtbot.wait(10)
        card = harness.page.card_widget("time", "View 1")
        assert card is not None
        for zoom, expect_preview in (
            (1.0, True),
            (0.55, True),
            (0.35, False),
        ):
            harness.page.set_board_zoom(zoom)
            qtbot.wait(10)
            chip = card.findChild(QToolButton, "ultraViewCardTypeChip")
            assert chip is not None and chip.isVisible(), (width, zoom)
            assert "时域" in (chip.text() + chip.toolTip() + chip.accessibleName())
            assert card._title.full_text() == "View 1"
            if expect_preview:
                assert card._image.isVisible() and card._image.height() > 0
            else:
                assert not card._image.isVisible() or card._image.height() == 0
            assert card.footer_height() == 0


def _panel_trigger(page, panel_id):
    if panel_id == PANEL_LIBRARY:
        return page.tool_rail().panel_button(PANEL_LIBRARY)
    if panel_id == "display":
        return page.global_island().display_button()
    if panel_id == "export":
        return page.global_island().export_button()
    raise AssertionError(panel_id)


@pytest.mark.parametrize("panel_id", [PANEL_LIBRARY, "display", "export"])
def test_blank_canvas_click_closes_panel_without_leaving_trigger_focus(qtbot, qapp, panel_id):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    trigger = _panel_trigger(page, panel_id)
    assert page._open_panel(panel_id)
    qapp.processEvents()
    assert page.active_panel() == panel_id
    QTest.mouseClick(page.canvas_host().canvas_widget(), Qt.LeftButton)
    qapp.processEvents()
    assert page.active_panel() is None
    assert trigger.hasFocus() is False
    assert trigger.property("panelOpen") != "true"
    if trigger.isCheckable():
        assert trigger.isChecked() is False


@pytest.mark.parametrize("panel_id", [PANEL_LIBRARY, "display", "export"])
def test_toggle_close_does_not_leave_trigger_focus(qtbot, qapp, panel_id):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    trigger = _panel_trigger(page, panel_id)
    QTest.mouseClick(trigger, Qt.LeftButton)
    qapp.processEvents()
    assert page.active_panel() == panel_id
    QTest.mouseClick(trigger, Qt.LeftButton)
    qapp.processEvents()
    assert page.active_panel() is None
    assert trigger.hasFocus() is False


@pytest.mark.parametrize("panel_id", [PANEL_LIBRARY, "display", "export"])
def test_escape_returns_focus_to_the_panel_trigger(qtbot, qapp, panel_id):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    trigger = _panel_trigger(page, panel_id)
    assert page._open_panel(panel_id)
    qapp.processEvents()
    page.handle_escape()
    qapp.processEvents()
    assert page.active_panel() is None
    assert trigger.hasFocus() is True


def _workspace_with_boards(*names: str):
    workspace = default_workspace()
    workspace.boards[0].name = names[0]
    for name in names[1:]:
        created = create_board(workspace, name=name)
        assert created is not None
    return workspace


def test_board_popover_click_switches_and_row_actions_copy_delete(qtbot, qapp, monkeypatch):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    workspace = _workspace_with_boards("全局对比", "台架 vs 路试", "NVH 复查")
    selected: list[str] = []
    duplicated: list[str] = []
    deleted: list[str] = []
    page.select_board_requested.connect(selected.append)
    page.duplicate_board_requested.connect(duplicated.append)
    page.delete_board_requested.connect(deleted.append)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.Yes),
    )
    page.set_workspace(workspace)
    page.board_island().menu_button().click()
    qapp.processEvents()
    popover = page.board_popover()
    assert page.active_panel() == PANEL_BOARDS
    assert popover.isVisible()
    assert popover.current_board_id() == workspace.active_board_id
    target = workspace.boards[1].board_id
    item = next(
        popover.list_widget().item(index)
        for index in range(popover.list_widget().count())
        if popover.list_widget().item(index).data(Qt.UserRole) == target
    )
    popover.list_widget().itemClicked.emit(item)
    qapp.processEvents()
    assert selected == [target]
    assert page.active_panel() is None

    page._open_panel(PANEL_BOARDS)
    qapp.processEvents()
    popover.duplicate_requested.emit(target)
    qapp.processEvents()
    assert duplicated == [target]
    assert page.active_panel() == PANEL_BOARDS
    popover.delete_requested.emit(target)
    qapp.processEvents()
    assert deleted == [target]
    assert not hasattr(page, "_make_board_item_menu")


def test_board_popover_drag_reorder_emits_and_survives_workspace_roundtrip(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    workspace = _workspace_with_boards("A", "B", "C")
    moved: list[tuple[str, int]] = []

    def _apply(board_id: str, new_index: int) -> None:
        moved.append((board_id, new_index))
        reorder_board(workspace, board_id, new_index)
        page.set_workspace(workspace)

    page.reorder_board_requested.connect(_apply)
    page.set_workspace(workspace)
    page._open_panel(PANEL_BOARDS)
    qapp.processEvents()
    first_id = workspace.boards[0].board_id
    page.board_popover().apply_internal_move(first_id, 2)
    qapp.processEvents()
    assert moved == [(first_id, 2)]
    assert [board.board_id for board in workspace.boards][-1] == first_id
    assert page.board_popover().board_ids()[-1] == first_id
    assert page.board_popover().isVisible()


def test_board_popover_create_disables_at_cap_and_delete_cancel_keeps_board(qtbot, qapp, monkeypatch):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    workspace = default_workspace()
    while len(workspace.boards) < MAX_UI_BOARDS:
        assert create_board(workspace, name=f"Board {len(workspace.boards) + 1}") is not None
    page.set_workspace(workspace)
    page._open_panel(PANEL_BOARDS)
    qapp.processEvents()
    assert page.board_popover().create_button().isEnabled() is False
    assert "20" in page.board_popover().create_button().toolTip()

    deleted: list[str] = []
    page.delete_board_requested.connect(deleted.append)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *args, **kwargs: QMessageBox.Cancel),
    )
    page._confirm_delete_board(workspace.boards[0].board_id)
    assert deleted == []
    assert len(workspace.boards) == MAX_UI_BOARDS


def test_board_popover_blank_click_closes_without_chevron_residue(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    chevron = page.board_island().menu_button()
    page._open_panel(PANEL_BOARDS)
    qapp.processEvents()
    assert chevron.property("panelOpen") == "true"
    QTest.mouseClick(page.canvas_host().canvas_widget(), Qt.LeftButton)
    qapp.processEvents()
    assert page.active_panel() is None
    assert page.board_popover().isVisible() is False
    assert chevron.hasFocus() is False
    assert chevron.property("panelOpen") != "true"


def test_board_popover_delete_key_does_not_remove_a_board(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    workspace = _workspace_with_boards("A", "B", "C")
    deleted: list[str] = []
    page.delete_board_requested.connect(deleted.append)
    page.set_workspace(workspace)
    page._open_panel(PANEL_BOARDS)
    qapp.processEvents()
    QTest.keyClick(page.board_popover().list_widget(), Qt.Key_Delete)
    qapp.processEvents()
    assert deleted == []
    assert page.board_popover().board_ids() == tuple(board.board_id for board in workspace.boards)
    assert page.active_panel() == PANEL_BOARDS


def test_board_popover_grows_with_new_board_and_keeps_first_row_visible(qtbot, qapp):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    harness = _Harness(qtbot)
    page = harness.page
    workspace = _workspace_with_boards("全局对比")
    page.set_workspace(workspace)
    page._open_panel(PANEL_BOARDS)
    qapp.processEvents()
    popover = page.board_popover()
    first_id = workspace.boards[0].board_id
    height_before = popover.height()
    created = create_board(workspace, name="全局对比 2")
    assert created is not None
    page.set_workspace(workspace)
    qapp.processEvents()
    assert popover.isVisible()
    assert popover.height() > height_before
    assert abs(popover.height() - popover.sizeHint().height()) <= 2
    list_bottom = popover.list_widget().geometry().bottom()
    create_top = popover.create_button().geometry().top()
    assert 0 <= create_top - list_bottom <= 8
    first = popover.list_widget().item(0)
    assert first is not None and first.data(Qt.UserRole) == first_id
    rect = popover.list_widget().visualItemRect(first)
    assert rect.top() >= 0
    assert rect.bottom() <= popover.list_widget().viewport().height()
    last = popover.list_widget().item(popover.list_widget().count() - 1)
    assert last is not None
    last_rect = popover.list_widget().visualItemRect(last)
    assert last_rect.top() >= 0
    assert last_rect.bottom() <= popover.list_widget().viewport().height()


def _send_context_menu(widget, pos: QPoint) -> None:
    event = QContextMenuEvent(QContextMenuEvent.Mouse, pos, widget.mapToGlobal(pos))
    QApplication.sendEvent(widget, event)
    QApplication.processEvents()


def _visible_menus(object_name: str) -> list[QMenu]:
    return [
        widget
        for widget in QApplication.topLevelWidgets()
        if isinstance(widget, QMenu)
        and widget.objectName() == object_name
        and widget.isVisible()
    ]


def _close_named_menus(object_name: str) -> None:
    for menu in _visible_menus(object_name):
        menu.close()
    QApplication.processEvents()


def _empty_free_grid_pos(free) -> QPoint:
    for x, y in (
        (free.width() - 16, free.height() - 16),
        (free.width() - 16, 8),
        (8, free.height() - 16),
    ):
        pos = QPoint(max(4, x), max(4, y))
        child = free.childAt(pos)
        current = child
        on_card = False
        while current is not None and current is not free:
            if isinstance(current, UltraViewCard):
                on_card = True
                break
            current = current.parentWidget()
        if not on_card:
            return pos
    pytest.fail("no empty free-grid point for board context menu")


def _menu_texts(menu: QMenu) -> list[str]:
    return [action.text() for action in menu.actions() if action.text()]


def test_viewport_router_swallows_context_menu_but_does_not_open_one():
    from mf4_analyzer.ui.chart_stack.ultraview.viewport_router import ViewportGestureRouter

    assert QEvent.ContextMenu in ViewportGestureRouter._HANDLED_TYPES
    source = Path(
        __file__
    ).resolve().parents[2] / "mf4_analyzer" / "ui" / "chart_stack" / "ultraview" / "viewport_router.py"
    text = source.read_text(encoding="utf-8")
    assert "QMenu" not in text
    assert ".popup(" not in text


def test_board_context_menu_labels_and_visibility_matrix(qtbot):
    harness = _Harness(qtbot)
    menu = harness.page.make_board_context_menu()
    assert menu.objectName() == BOARD_MENU_OBJECT_NAME
    assert _menu_texts(menu) == [
        BOARD_MENU_FIT,
        BOARD_MENU_RESET,
        BOARD_MENU_OVERVIEW,
        BOARD_MENU_COPY,
        BOARD_MENU_EXPORT,
    ]
    assert BOARD_MENU_ARRANGE not in _menu_texts(menu)

    _prepare_free_grid(harness, qtbot, "only")
    one = harness.page.make_board_context_menu()
    assert BOARD_MENU_ARRANGE not in _menu_texts(one)

    _prepare_free_grid(harness, qtbot, "a", "b")
    two = harness.page.make_board_context_menu()
    assert _menu_texts(two)[:3] == [
        BOARD_MENU_FIT,
        BOARD_MENU_RESET,
        BOARD_MENU_OVERVIEW,
    ]
    assert BOARD_MENU_ARRANGE in _menu_texts(two)
    assert BOARD_MENU_COMPACT in _menu_texts(two)
    assert BOARD_MENU_UNDO_ARRANGE not in _menu_texts(two)
    harness.page.can_undo_auto_arrange = lambda: True
    with_undo = harness.page.make_board_context_menu()
    assert BOARD_MENU_UNDO_ARRANGE in _menu_texts(with_undo)

    set_layout(harness.board, "grid_2x2")
    harness.page.set_board(harness.board)
    template = harness.page.make_board_context_menu()
    assert harness.board.layout_mode == LAYOUT_MODE_TEMPLATE
    assert BOARD_MENU_ARRANGE not in _menu_texts(template)
    assert BOARD_MENU_FIT in _menu_texts(template)


def test_blank_canvas_context_menu_opens_board_menu(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "a", "b")
    free = harness.page._free_grid
    _send_context_menu(free, _empty_free_grid_pos(free))
    menus = _visible_menus(BOARD_MENU_OBJECT_NAME)
    assert len(menus) == 1
    assert BOARD_MENU_ARRANGE in _menu_texts(menus[0])
    _close_named_menus(BOARD_MENU_OBJECT_NAME)


def test_right_click_without_drag_opens_board_menu(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "a", "b")
    free = harness.page._free_grid
    pos = _empty_free_grid_pos(free)
    QTest.mousePress(free, Qt.RightButton, pos=pos)
    assert harness.page.is_board_panning()
    assert not harness.page.board_viewport().pan_committed()
    QTest.mouseRelease(free, Qt.RightButton, pos=pos)
    QApplication.processEvents()
    menus = _visible_menus(BOARD_MENU_OBJECT_NAME)
    assert len(menus) == 1
    _close_named_menus(BOARD_MENU_OBJECT_NAME)


def test_right_drag_does_not_open_board_menu(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "a", "b")
    harness.page.set_board_zoom(2.0)
    free = harness.page._free_grid
    pos = _empty_free_grid_pos(free)
    QTest.mousePress(free, Qt.RightButton, pos=pos)
    end = QPoint(max(4, pos.x() - 48), pos.y())
    move = QMouseEvent(
        QEvent.MouseMove,
        end,
        free.mapToGlobal(end),
        Qt.NoButton,
        Qt.RightButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(free, move)
    assert harness.page.board_viewport().pan_committed()
    QTest.mouseRelease(free, Qt.RightButton, pos=end)
    QApplication.processEvents()
    assert _visible_menus(BOARD_MENU_OBJECT_NAME) == []


def test_card_context_menu_does_not_open_board_menu(qtbot):
    harness = _Harness(qtbot)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "card-ctx")
    _send_context_menu(card, QPoint(8, 8))
    assert _visible_menus(BOARD_MENU_OBJECT_NAME) == []
    card_menus = _visible_menus("ultraViewCardMenu")
    assert card_menus
    _close_named_menus("ultraViewCardMenu")


def test_right_click_on_card_without_drag_opens_card_menu(qtbot):
    harness = _Harness(qtbot)
    _free, (card,) = _prepare_free_grid(harness, qtbot, "card-right")
    pos = card.rect().center()
    QTest.mousePress(card, Qt.RightButton, pos=pos)
    assert harness.page.is_board_panning()
    QTest.mouseRelease(card, Qt.RightButton, pos=pos)
    QApplication.processEvents()
    assert _visible_menus(BOARD_MENU_OBJECT_NAME) == []
    assert _visible_menus("ultraViewCardMenu")
    _close_named_menus("ultraViewCardMenu")


def test_board_context_menu_suppressed_during_overview_and_drag(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "a", "b")
    free = harness.page._free_grid
    pos = _empty_free_grid_pos(free)

    harness.page.show_overview()
    _send_context_menu(free, pos)
    assert _visible_menus(BOARD_MENU_OBJECT_NAME) == []
    harness.page.hide_overview()

    harness.page._drag_kind = "card"
    _send_context_menu(free, pos)
    assert _visible_menus(BOARD_MENU_OBJECT_NAME) == []
    harness.page._drag_kind = None


def test_board_zoom_fit_does_not_mutate_placements(qtbot):
    harness = _Harness(qtbot)
    set_layout(harness.board, "grid_2x2")
    add_ref(harness.board, make_ref("time", "fit-a"))
    add_ref(harness.board, make_ref("fft", "fit-b"))
    harness.page.set_board(harness.board)
    template_to_free_grid(harness.board)
    before = tuple((item.ref, item.rect) for item in harness.board.free_grid)
    authors = tuple(harness.board.author_objects)
    unplaced = tuple(harness.board.unplaced)
    assert before
    harness.page.zoom_fit()
    qtbot.wait(10)
    after = tuple((item.ref, item.rect) for item in harness.board.free_grid)
    assert after == before
    assert tuple(harness.board.author_objects) == authors
    assert tuple(harness.board.unplaced) == unplaced
    assert harness.auto_arrange == 0
    assert harness.grid_undo == 0


def test_board_context_menu_escape_closes_and_actions_emit(qtbot):
    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "a", "b")
    free = harness.page._free_grid
    _send_context_menu(free, _empty_free_grid_pos(free))
    assert _visible_menus(BOARD_MENU_OBJECT_NAME)
    assert harness.page.handle_escape() is True
    QApplication.processEvents()
    assert _visible_menus(BOARD_MENU_OBJECT_NAME) == []

    menu = harness.page.make_board_context_menu()
    by_text = {action.text(): action for action in menu.actions()}
    by_text[BOARD_MENU_FIT].trigger()
    by_text[BOARD_MENU_COPY].trigger()
    by_text[BOARD_MENU_EXPORT].trigger()
    by_text[BOARD_MENU_ARRANGE].trigger()
    by_text[BOARD_MENU_COMPACT].trigger()
    assert harness.copied_board == 1
    assert harness.exports == [0]
    assert harness.auto_arrange == 1
    assert harness.compact_arrange == 1
    harness.page.can_undo_auto_arrange = lambda: True
    undo_menu = harness.page.make_board_context_menu()
    undo_by_text = {action.text(): action for action in undo_menu.actions()}
    undo_by_text[BOARD_MENU_UNDO_ARRANGE].trigger()
    assert harness.grid_undo == 1


def test_hidden_connector_and_stroke_still_render_and_delete(qtbot):
    """Hiding Connector/Draw from the rail must not orphan persisted objects."""
    from mf4_analyzer.ui.chart_stack.ultraview.author_edits import apply_author_delete
    from mf4_analyzer.ui.chart_stack.ultraview.author_tools import AuthorDeleteIntent
    from mf4_analyzer.ui.ultraview_state import (
        BoardPoint,
        ConnectorEndpoint,
        ConnectorObject,
        StrokeObject,
    )

    harness = _Harness(qtbot)
    _prepare_free_grid(harness, qtbot, "keep-0")
    rail = harness.page.tool_rail()
    assert rail.tool_button("connector") is None
    assert rail.tool_button("draw") is not None
    line = ConnectorObject(
        "keep-line",
        "connector",
        start=ConnectorEndpoint(BoardPoint(1.0, 1.0)),
        end=ConnectorEndpoint(BoardPoint(6.0, 1.0)),
        route="straight",
        end_head="arrow",
    )
    ink = StrokeObject(
        "keep-ink",
        "stroke",
        points=(BoardPoint(2.0, 4.0), BoardPoint(5.0, 6.0)),
        tool="pen",
        palette="ink",
        width_px_100=4,
    )
    harness.board.author_objects = [line, ink]
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    ids = {getattr(item, "object_id", "") for item in harness.page._free_grid._author_objects}
    assert {"keep-line", "keep-ink"} <= ids
    layer = harness.page._free_grid.author_paint_layer()
    painted = {getattr(item, "object_id", "") for item in layer.model().objects}
    assert {"keep-line", "keep-ink"} <= painted
    deleted: list[object] = []
    harness.page.author_delete_requested.connect(deleted.append)

    def _apply(intent) -> None:
        apply_author_delete(harness.board, intent)
        harness.page.set_board(harness.board)

    harness.page.author_delete_requested.connect(_apply)
    harness.page.interaction().select_only_author("keep-line")
    harness.page._free_grid.sync_selection_projection()
    harness.page._delete_selection()
    QApplication.processEvents()
    remaining = {getattr(item, "object_id", "") for item in harness.board.author_objects}
    assert "keep-line" not in remaining
    assert "keep-ink" in remaining
    harness.page.interaction().select_only_author("keep-ink")
    harness.page._free_grid.sync_selection_projection()
    harness.page._delete_selection()
    QApplication.processEvents()
    assert harness.board.author_objects == []


def test_missing_preview_drops_the_old_image_only_after_update_finishes(qtbot):
    harness = _Harness(qtbot)
    ref = make_ref("time", "time-1")
    add_ref(harness.board, ref)
    page = harness.page
    page.set_board(harness.board)
    preview = FakePreview(ref=ref, image=_image(), title="道路输入", source_summary="old.csv")
    page.apply_preview_and_status(ref, preview, STATUS_STALE, True)
    page.apply_preview_and_status(ref, None, "updating", True)
    assert page.card_widget("time", "time-1").model().image is preview.image
    page.apply_preview_and_status(ref, None, STATUS_MISSING, True)
    card = page.card_widget("time", "time-1")
    assert card.model().image is None and card.model().source_summary == ""
    assert card._open_btn.isVisible()
    assert "暂无结果" in card._image.text()
