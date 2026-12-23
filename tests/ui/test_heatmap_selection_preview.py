"""Read-only, bounded channel previews inside both heatmap inspectors."""
import pytest
from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QLabel

from mf4_analyzer.ui.dialogs.heatmap_targets import HeatmapSelectionDialog, SelectionRow
from mf4_analyzer.ui.inspector import Inspector
from mf4_analyzer.ui_kit import load_stylesheet


@pytest.fixture(params=["fft_time", "order"])
def inspector(request, qtbot, qapp):
    load_stylesheet(qapp)
    panel = Inspector()
    qtbot.addWidget(panel)
    panel.set_mode(request.param)
    panel.resize(278, 620)
    panel.show()
    qtbot.waitExposed(panel)
    return panel, getattr(panel, request.param + "_ctx")


def _project(ctx, count, *, total=None):
    rows = tuple(
        SelectionRow(f"Run_{i}.mf4", "Motor_DE_X", f"/測量/Run_{i}.mf4", unit="m/s²")
        for i in range(count)
    )
    ctx.set_heatmap_selection("已选通道", rows, "更新当前 View", total or count, True)
    return rows


def test_hidden_frf_does_not_stretch_fs_or_outer_scroll(inspector, qapp, qtbot):
    panel, ctx = inspector
    mode = panel.current_mode()
    scroll = panel._scroll
    bar = scroll.verticalScrollBar()
    label = next(item for item in ctx.findChildren(QLabel) if item.text() == "Fs:")
    panel.set_mode("frf")
    panel.frf_ctx._params_section.set_expanded(True)
    panel.frf_ctx.btn_facts.setChecked(True)
    panel.frf_ctx.set_pair_statuses(["Motor_Housing_Acceleration · 计算完成"] * 20)
    qapp.processEvents()
    long_page = bar.maximum()
    panel.set_mode(mode)
    for count in (1, 3, 8, 1):
        _project(ctx, count)
        ctx.set_pending_preview(count if count > 1 else 0, 100, 256)
        qapp.processEvents()
        field = ctx.pending_fs_label if count > 1 else ctx.spin_fs
        assert field.isVisible()
        max_height = max(ctx.spin_fs.sizeHint().height(), field.sizeHint().height())
        assert field.sizeHint().height() <= field.height() <= max_height
        field_y = field.mapTo(ctx, field.rect().center()).y()
        label_y = label.mapTo(ctx, label.rect().center()).y()
        assert abs(field_y - label_y) <= 2
        needed = (ctx.heightForWidth(ctx.width()) if ctx.hasHeightForWidth()
                  else ctx.sizeHint().height())
        # 14 px: the card gutter plus what the pinned action card covers.
        assert bar.maximum() == max(0, needed + 14 - scroll.viewport().height())
        assert bar.maximum() < long_page
    collapsed = bar.maximum()
    ctx._preview_section.set_expanded(True)
    qtbot.waitUntil(lambda: bar.maximum() > collapsed, timeout=1000)
    ctx._preview_section.set_expanded(False)
    qtbot.waitUntil(lambda: bar.maximum() == collapsed, timeout=1000)
    panel.set_mode("frf")
    qapp.processEvents()
    assert bar.maximum() == long_page


def test_replaced_channel_paints_with_the_first_view_update(inspector, qapp, monkeypatch):
    panel, ctx = inspector
    _project(ctx, 1)
    qapp.processEvents()
    qapp.processEvents()
    delegate = ctx.selection_preview.itemDelegate()
    paint = delegate.paint
    painted = []

    def record(painter, option, index):
        painted.append(index.data(Qt.UserRole))
        paint(painter, option, index)

    monkeypatch.setattr(delegate, "paint", record)
    target = SelectionRow("Other.mf4", "Motor_DE_Y", "/Other.mf4")
    panel.set_analysis_target(panel.current_mode(), "View 2", 0)
    ctx.set_heatmap_selection("已选通道", [target], "更新当前 View", 1, True)
    # Flush just the next backing-store update, before deferred item layouts.
    qapp.sendPostedEvents(panel, QEvent.UpdateRequest)
    assert painted and all(row == target for row in painted)


def test_preview_only_scrolls_beyond_three_rows(inspector, qapp, qtbot):
    panel, ctx = inspector
    preview = ctx.selection_preview
    assert preview.isHidden()
    with qtbot.assertNotEmitted(ctx.signal_changed):
        for count in (1, 3, 8):
            _project(ctx, count)
            qapp.processEvents()
            row_height = preview.visualItemRect(preview.item(0)).height()
            assert row_height >= preview.fontMetrics().height()
            assert preview.viewport().height() == min(count, 3) * row_height
            assert preview.count() == count
            assert preview.verticalScrollBar().isVisible() == (count > 3)
            assert panel._scroll.horizontalScrollBar().maximum() == 0
        assert preview.item(7).toolTip() != preview.item(0).toolTip()
        pos = preview.viewport().rect().center()
        outer_scroll = panel._scroll.verticalScrollBar()
        before = outer_scroll.value()
        qapp.sendEvent(preview.viewport(), QWheelEvent(
            pos, preview.viewport().mapToGlobal(pos), QPoint(), QPoint(0, -120),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
        ))
        assert preview.verticalScrollBar().value() > 0
        assert outer_scroll.value() == before
        preview.verticalScrollBar().setValue(0)
        qapp.sendEvent(preview.viewport(), QWheelEvent(
            pos, preview.viewport().mapToGlobal(pos), QPoint(0, -13), QPoint(),
            Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False,
        ))
        assert preview.verticalScrollBar().value() == 13
        _project(ctx, 8, total=100)
        assert ctx.preview_overflow.isVisible()
        assert "92" in ctx.preview_overflow.text()
        _project(ctx, 0)
        assert preview.isHidden() and preview.count() == 0
        assert not ctx.preview_overflow.isVisible()


def test_preview_locates_clicked_source_and_retains_scroll(inspector, qtbot, qapp):
    panel, ctx = inspector
    rows = _project(ctx, 8)
    qapp.processEvents()
    preview = ctx.selection_preview
    bar = preview.verticalScrollBar()
    bar.setValue(bar.maximum())
    position = bar.value()
    assert position > 0
    point = preview.visualItemRect(preview.item(7)).center()
    qtbot.mouseClick(preview.viewport(), Qt.LeftButton, pos=point)
    dialog = ctx.findChild(HeatmapSelectionDialog)
    assert dialog.isVisible() and dialog.table.currentRow() == 7
    assert dialog.table.item(7, 0).toolTip() == rows[7].source_tooltip
    qtbot.keyClick(dialog, Qt.Key_Escape)
    qapp.processEvents()
    _project(ctx, 8)
    assert bar.value() == position
    qtbot.keyClick(preview, Qt.Key_Up)
    qtbot.keyClick(preview, Qt.Key_Return)
    dialog = next(d for d in ctx.findChildren(HeatmapSelectionDialog) if d.isVisible())
    assert dialog.table.currentRow() == 6
    dialog.close()
