"""Read-only channel preview shared by both heatmap inspectors."""
from PyQt5.QtCore import QEvent, QRect, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QAbstractItemView, QFrame, QLabel, QListWidget, QListWidgetItem,
    QSizePolicy, QStyle, QStyledItemDelegate,
)

from ...ui_kit.themed_icon import themed_qta
from ...ui_kit.themes.active import SURFACE_COLORS


def signal_icon(index):
    """Use the same positional accents in the preview and its snapshot dialog."""
    keys = ("SURFACE_APPLIED_ACCENT", "CURSOR_POPOVER_RING", "SURFACE_WARNING_TEXT")
    key = keys[index % len(keys)]
    return themed_qta("mdi6.pulse", lambda: SURFACE_COLORS[key])


class SelectionTitle(QLabel):
    """Keep the complete source summary accessible beside the compact header."""

    def full_text(self):
        return self.accessibleName()


class _ChannelDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(1, self.parent().row_height())

    def paint(self, painter, option, index):
        row = index.data(Qt.UserRole)
        rect = option.rect
        painter.save()
        painter.setClipRect(rect)
        if option.state & (QStyle.State_MouseOver | QStyle.State_HasFocus):
            painter.fillRect(rect, QColor(SURFACE_COLORS["SURFACE_SELECTED_BG"]))
        icon_rect = QRect(rect.x(), rect.center().y() - 8, 16, 16)
        index.data(Qt.DecorationRole).paint(painter, icon_rect)
        left = rect.x() + 21
        if row.filtered_out:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(SURFACE_COLORS["SURFACE_WARNING_TEXT"]))
            painter.drawEllipse(left, rect.center().y() - 2, 5, 5)
            left += 9

        # Keep source and unit columns aligned, including rows with long names.
        unit_width = min(50, rect.width() // 6)
        source_width = rect.width() // 3
        source_left = rect.right() - unit_width - source_width - 6
        signal_rect = QRect(left, rect.y(), max(0, source_left - left - 6), rect.height())
        painter.setFont(option.font)
        painter.setPen(QColor(SURFACE_COLORS["SURFACE_BODY_TEXT"]))
        painter.drawText(signal_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         option.fontMetrics.elidedText(row.signal, Qt.ElideMiddle, signal_rect.width()))
        small = QFont(option.font)
        if small.pixelSize() > 0:
            small.setPixelSize(max(11, small.pixelSize() - 1))
        painter.setFont(small)
        painter.setPen(QColor(SURFACE_COLORS["SURFACE_CAPTION_TEXT"]))
        for text, x, width in (
            (row.source, source_left, source_width),
            (row.unit, rect.right() - unit_width, unit_width),
        ):
            painter.drawText(QRect(x, rect.y(), width, rect.height()), Qt.AlignRight | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(text, Qt.ElideMiddle, width))
        painter.restore()


class SelectionScrollMixin:
    """Handle trackpad deltas once for the two pixel-scrolling item views."""

    def wheelEvent(self, event):
        bar = self.verticalScrollBar()
        if not bar.maximum():
            event.ignore()
            return
        # Qt 5 can discard wheel events with only a pixel delta.
        if event.pixelDelta().y():
            bar.setValue(bar.value() - event.pixelDelta().y())
        else:
            super().wheelEvent(event)
        # Reaching the last row must not pan the surrounding inspector.
        event.accept()


class HeatmapSelectionPreview(SelectionScrollMixin, QListWidget):
    """Only the visible row index leaves the preview, never a channel label."""

    inspect_row = pyqtSignal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("heatmapSelectionPreview")
        self.setAccessibleName("已选通道列表")
        self.setFrameShape(QFrame.NoFrame)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setItemDelegate(_ChannelDelegate(self))
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.viewport().setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self._open_index)
        self.hide()

    def _open_index(self, index):
        self.inspect_row.emit(index.row())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.currentRow() >= 0:
            self.inspect_row.emit(self.currentRow())
            return
        super().keyPressEvent(event)

    def row_height(self):
        return max(28, self.fontMetrics().height() + 8)

    def _fit_rows(self):
        self.setFixedHeight(min(3, self.count()) * self.row_height())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._fit_rows()

    def set_rows(self, rows):
        # Update in place on parameter and filter refreshes so the viewport
        # and keyboard focus survive a trip through the details dialog.
        changed = self.count() != len(rows)
        while self.count() > len(rows):
            self.takeItem(self.count() - 1)
        for i, row in enumerate(rows):
            item = self.item(i)
            if item is None:
                item = QListWidgetItem(signal_icon(i), row.signal, self)
                item.setFlags(Qt.ItemIsEnabled)
            if item.data(Qt.UserRole) == row:
                continue
            changed = True
            item.setText(row.signal)
            item.setData(Qt.UserRole, row)
            label = f"{row.signal}  ·  {row.source}  ·  {row.unit}"
            if row.filtered_out:
                label += "  ·  筛选外"
            item.setData(Qt.AccessibleTextRole, label)
            item.setToolTip(f"{label}\n{row.source_tooltip}")
        self._fit_rows()
        self.setVisible(bool(rows))
        if changed and rows:
            # QListView may defer dataChanged until its next layout. Include
            # the channel names in the same update as the new View title.
            self.viewport().update()
