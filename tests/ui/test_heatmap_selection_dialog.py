"""Read-only heatmap snapshot and row navigation in the shared dialog."""
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QAbstractItemView, QLabel, QWidget

from mf4_analyzer.ui.dialogs.heatmap_targets import HeatmapSelectionDialog, SelectionRow


def _dialog(qtbot, notes, **kwargs):
    parent = QWidget()
    qtbot.addWidget(parent)
    rows = [
        SelectionRow(f"run_{i}.mf4", "Acc_X", f"/data/run_{i}.mf4 [file_{i}]",
                     target=f"Acc_X · run_{i}", unit="m/s²", fs="12800 Hz",
                     filtered_out=i == 7, target_action="新建")
        for i in range(8)
    ]
    dialog = HeatmapSelectionDialog(parent, rows, notes, **kwargs)
    dialog.resize(740, 390)
    dialog.show()
    qtbot.waitExposed(dialog)
    return parent, dialog


def test_snapshot_opens_last_same_named_channel_and_keeps_header_fixed(qtbot, qapp):
    parent, dialog = _dialog(qtbot, ["View 1 · 窗格 1"], initial_row=7, hidden_count=1)
    table = dialog.table
    assert table.currentRow() == 7
    assert table.selectionModel().isRowSelected(7, table.rootIndex())
    assert table.viewport().rect().contains(table.visualItemRect(table.item(7, 1)))
    assert "筛选外" in table.item(7, 1).toolTip()
    assert "file_7" in table.item(7, 1).toolTip()
    assert "新建" in table.item(7, 2).toolTip()
    assert table.editTriggers() == QAbstractItemView.NoEditTriggers
    assert table.horizontalScrollBar().maximum() == 0
    header = table.horizontalHeader().geometry()
    table.scrollToTop()
    assert table.rowAt(0) == 0 and table.horizontalHeader().geometry() == header
    pos = table.viewport().rect().center()
    qapp.sendEvent(table.viewport(), QWheelEvent(
        pos, table.viewport().mapToGlobal(pos), QPoint(0, -13), QPoint(),
        Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False,
    ))
    assert table.verticalScrollBar().value() == 13
    qtbot.keyClick(table, Qt.Key_Escape)
    assert not dialog.isVisible()


def test_snapshot_clamps_notes_and_preserves_actual_count_and_context(qtbot):
    action = "请减少选择"
    notes = ["View 2 · 窗格 1", "转速 1800 rpm", action, "另有 40 项"]
    notes.extend(f"Acc_{i} · 区间超限" for i in range(12))
    parent, dialog = _dialog(qtbot, notes, count=48, action_text=action, hidden_count=22)
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert "48" in labels and "筛选外 22" in labels
    assert labels.count(action) == 1
    assert dialog.height() <= 390
    assert dialog.table.viewport().height() >= dialog.table.rowHeight(0)
    assert dialog.table.rowCount() == 8 and not dialog.table.selectedItems()


def test_table_header_uses_the_dialog_fill_not_the_global_header_rule(qtbot, qapp):
    """Qt resolves a table header's rules in the constructor, before the table is named."""
    from PyQt5.QtGui import QColor

    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.themes.active import SURFACE_COLORS

    load_stylesheet(qapp)
    _parent, dialog = _dialog(qtbot, [])
    header = dialog.table.horizontalHeader().grab().toImage()
    assert header.pixelColor(3, 3) == QColor(SURFACE_COLORS["SURFACE_MUTED_FILL"])
