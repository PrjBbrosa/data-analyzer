"""Qt 5 splitters with narrow, padded handles."""

from PyQt5.QtCore import QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QSplitter, QSplitterHandle


class _PaneHandle(QSplitterHandle):
    def mousePressEvent(self, event):
        # Qt 5 extends a thin handle's hit area into the adjacent panes.
        # Its drag offset must start at the pane boundary, inside that padding.
        inset = self.contentsRect().topLeft()
        if event.button() != Qt.LeftButton or inset.isNull():
            return super().mousePressEvent(event)
        press = QMouseEvent(
            event.type(), QPointF(event.pos() - inset), event.windowPos(),
            event.screenPos(), event.button(), event.buttons(), event.modifiers(),
            event.source(),
        )
        super().mousePressEvent(press)
        event.setAccepted(press.isAccepted())


class PaneSplitter(QSplitter):
    def createHandle(self):
        return _PaneHandle(self.orientation(), self)
