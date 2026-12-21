"""Analysis titles belong to the ViewBox column, even in a narrow split."""
from __future__ import annotations

from html import escape
import math

import pyqtgraph as pg
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontMetricsF, QTextCursor


class _PlotTitle(pg.LabelItem):
    """Keep LabelItem.text as the original chart-options and project value."""

    def updateMin(self):
        # The stock LabelItem uses the *entire* string as its minimum width
        # on every resize. The plot column must determine the text width.
        # PlotItem.setTitle owns the row height, including collapse to zero.
        self._sizeHint = {Qt.MaximumSize: (-1, -1)}

    def resizeEvent(self, event):
        if self.text:
            doc = self.item.document()
            cursor = QTextCursor(doc)
            metrics = QFontMetricsF(cursor.charFormat().font())
            room = max(0, self.width() - 2 * doc.documentMargin())
            single_line = " ".join(self.text.splitlines())
            display = metrics.elidedText(single_line, Qt.ElideMiddle, room)
            # A title applied before show may have a zero-width cell. Keep
            # its formatted document intact until there's room to elide it.
            self.item.setVisible(bool(display))
            if display and self.item.toPlainText() != display:
                cursor.select(QTextCursor.Document)
                cursor.insertText(display, cursor.charFormat())
            self.setToolTip(self.text if display != self.text else "")
        else:
            self.setToolTip("")
        super().resizeEvent(event)

    def setText(self, text, **kwargs):
        # pg builds an HTML span. Chart options hold literal user text.
        escaped = escape(text, quote=False)
        super().setText(escaped, **kwargs)
        if escaped != text:
            self.text = text
            self.resizeEvent(None)
        if text:
            height = max(30, math.ceil(self.item.boundingRect().height()))
            self.setMaximumHeight(height)
            self.parentItem().layout.setRowFixedHeight(0, height)


def install_plot_title(plot, geometry_changed):
    """Replace only the analysis title cell, leaving shared pg plots alone."""
    previous = plot.titleLabel
    plot.layout.removeItem(previous)
    previous.deleteLater()
    label = _PlotTitle("", parent=plot, size="11pt")
    plot.titleLabel = label
    plot.layout.addItem(label, 0, 1)
    plot.setTitle(None)
    label.visibleChanged.connect(geometry_changed)


def align_title_rows(plots):
    """Reserve the tallest visible title without exposing a blank pane title."""
    height = max((p.titleLabel.maximumHeight() for p in plots
                  if p.titleLabel.isVisible()), default=0)
    for plot in plots:
        plot.layout.setRowFixedHeight(0, height)
