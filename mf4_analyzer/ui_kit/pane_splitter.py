"""Qt 5 splitters with narrow, padded handles."""

from PyQt5.QtCore import QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QSplitter, QSplitterHandle

from .resize_session import resize_session_for


class _PaneHandle(QSplitterHandle):
    def mousePressEvent(self, event):
        session = resize_session_for(self)
        if session is not None and event.button() == Qt.LeftButton:
            session.begin(self)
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

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self._end_resize(cancelled=False)

    def hideEvent(self, event):
        # A hidden handle never gets its release.
        super().hideEvent(event)
        self._end_resize(cancelled=True)

    def _end_resize(self, *, cancelled):
        session = resize_session_for(self)
        if session is not None:
            session.end(self, cancelled=cancelled)


class PaneSplitter(QSplitter):
    def createHandle(self):
        return _PaneHandle(self.orientation(), self)
