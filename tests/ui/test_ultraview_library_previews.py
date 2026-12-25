"""T8 — read-only preview rows and Board list geometry."""
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QColor, QImage
from PyQt5.QtTest import QSignalSpy
from PyQt5.QtWidgets import QToolButton

from mf4_analyzer.ui.chart_stack.ultraview.chrome_popovers import BoardPopover
from mf4_analyzer.ui.chart_stack.ultraview.library_widgets import (
    LibraryRow, UnplacedTray, ViewLibraryPanel,
)
from mf4_analyzer.ui.chart_stack.ultraview.preview_store import PreviewStore
from mf4_analyzer.ui.ultraview_state import (
    PreviewMeta, STATUS_ORPHANED, UltraViewRef, add_ref, default_board, move_to_unplaced, set_layout,
)
from tests.ui.ultraview_fakes import ComputeProbe


def _publish(store, ref, color):
    image = QImage(400, 250, QImage.Format_RGB32)
    image.fill(QColor(color))
    assert store.publish(ref, image, digest="same", meta=PreviewMeta(ref))


def _center(widget):
    image = widget.grab().toImage()
    return image.pixelColor(image.rect().center())


def test_open_library_reads_nonmember_store_without_capture_or_calculation(
    qtbot, qapp, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_ultraview()
    qapp.processEvents()
    uv = window._ultraview
    page = uv.page()
    library = page.library_panel()
    row = library.row_widgets()[0]
    ref = UltraViewRef(row.row().section, row.row().view_id)
    _publish(uv.store, ref, Qt.cyan)
    assert ref not in page._previews
    capture = Mock(wraps=uv.request_capture)
    monkeypatch.setattr(uv, "request_capture", capture)
    probe = ComputeProbe().install(window)
    try:
        page.tool_rail().panel_button("library").click()
        qapp.processEvents()
        assert library.isVisible()
        assert _center(row._thumbnail) == QColor(Qt.cyan)
        assert capture.call_count == probe.compute_total == probe.job_total == 0
    finally:
        probe.restore()


def test_library_cache_uses_source_identity_and_retires_evicted_images(qtbot):
    panel = ViewLibraryPanel()
    qtbot.addWidget(panel)
    store = PreviewStore(panel)
    panel.set_preview_lookup(store.get)
    time = UltraViewRef("time", "same")
    fft = UltraViewRef("fft", "same")
    _publish(store, time, Qt.cyan)
    _publish(store, fft, Qt.yellow)
    panel.set_rows([LibraryRow(ref.section, ref.view_id, "同名") for ref in (time, fft)])
    panel.resize(panel.sizeHint())
    panel.show()
    first, second = (row._thumbnail for row in panel.row_widgets())
    assert first.size() == second.size() == QSize(52, 32)
    assert _center(first) == QColor(Qt.cyan)
    assert _center(second) == QColor(Qt.yellow)
    scaled = first._scaled
    assert _center(first) == QColor(Qt.cyan)
    assert first._scaled is scaled
    _publish(store, time, Qt.magenta)
    assert _center(first) == QColor(Qt.magenta)
    store.drop(time)
    assert _center(first) != QColor(Qt.magenta)
    assert first._scaled is None
    store.drop(fft)
    assert first.grab().toImage() != second.grab().toImage()


def test_unplaced_buttons_emit_the_correct_identity_and_locate_keeps_focus(qtbot):
    tray = UnplacedTray()
    qtbot.addWidget(tray)
    store = PreviewStore(tray)
    tray.set_preview_lookup(store.get)
    refs = [UltraViewRef("time", str(i)) for i in range(6)]
    _publish(store, refs[0], Qt.cyan)
    tray.set_refs(refs, statuses={("time", "5"): STATUS_ORPHANED})
    tray.set_overlay_mode(True)
    tray.resize(tray.sizeHint())
    tray.show()
    first, *_, last = tray.item_widgets()
    assert _center(first._thumbnail) == QColor(Qt.cyan)
    assert tray.focus_ref(refs[-1])
    assert tray.focusWidget() is last
    assert tray.body().verticalScrollBar().value() > 0
    assert not first._rebind.isVisible()
    for name, signal in (
        ("Place", tray.place_requested), ("Locate", tray.locate_requested),
        ("Remove", tray.remove_requested), ("Rebind", tray.rebind_arm_requested),
    ):
        button = last.findChild(QToolButton, f"ultraViewTray{name}")
        spy = QSignalSpy(signal)
        assert button.isVisible() and button.accessibleName()
        button.click()
        assert list(spy) == [["time", "5"]]


@pytest.mark.parametrize("template", [False, True])
def test_board_list_thumbnail_counts_only_placed_cards_and_reserves_editor(qtbot, template):
    board = default_board()
    for i in range(3):
        add_ref(board, UltraViewRef("time", str(i)))
    if template:
        set_layout(board, "hero_left_4")
    move_to_unplaced(board, UltraViewRef("time", "1"))
    panel = BoardPopover()
    qtbot.addWidget(panel)
    panel.set_boards([board], board.board_id)
    panel.resize(panel.sizeHint())
    panel.show()
    listing = panel.list_widget()
    item = listing.item(0)
    assert item.text() == board.name
    assert item.data(Qt.AccessibleDescriptionRole) == "2 图"
    panel.begin_inline_rename(board.board_id)
    editor = panel.name_rect_for(board.board_id)
    delegate = listing.itemDelegate()
    row = listing.visualItemRect(item)
    assert delegate.thumbnail_rect(row).right() < editor.left()
    assert delegate.count_rect(row).left() > editor.right()
