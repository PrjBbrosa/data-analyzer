from __future__ import annotations

import logging
import math

from PyQt5.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt5.QtWidgets import QGraphicsItem, QGraphicsPixmapItem, QGraphicsTextItem
from ...diagnostics import throttled
from ...ui_kit.themes.active import WORKSPACE_COLORS

_HIT_TOLERANCE = 12.0


class _MarkupBackgroundItem(QGraphicsPixmapItem):
    """Keep the scene and export at source resolution, downsample only the view."""

    def __init__(self, pixmap):
        super().__init__(pixmap)
        self._preview = QPixmap()

    def setPixmap(self, pixmap):
        # A crop or undo can replace the source at the same fitted size.
        self._preview = QPixmap()
        super().setPixmap(pixmap)

    def paint(self, painter, option, widget=None):
        # The editor only translates and uniformly scales the source. Include
        # the screen DPR here so a 50% view on a 2x screen remains pixel exact.
        scale = painter.deviceTransform().m11()
        if widget is None or scale >= 1.0:
            if widget is not None and not self._preview.isNull():
                self._preview = QPixmap()
            super().paint(painter, option, widget)
            return

        # Bilinear sampling at draw time still skips hairlines below 50%.
        # Smooth scaling before drawing filters the entire source footprint.
        source = self.pixmap()
        width = max(1, round(source.width() * scale))
        height = max(1, round(source.height() * scale))
        if (self._preview.width(), self._preview.height()) != (width, height):
            # Release the previous size first. Zooming a large export can
            # otherwise keep two nearly full-resolution previews resident.
            self._preview = QPixmap()
            self._preview = source.scaled(
                width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation,
            )
            if self._preview.isNull():
                throttled(
                    logging.getLogger(__name__), "markup-preview", logging.WARNING,
                    "Could not scale markup preview to %dx%d, drawing source", width, height,
                )
                super().paint(painter, option, widget)
                return
        painter.drawPixmap(self.boundingRect(), self._preview, QRectF(self._preview.rect()))


class _ArrowAnnotationItem(QGraphicsItem):
    """Selectable arrow item with editable local endpoints."""

    def __init__(self, start: QPointF, end: QPointF, pen: QPen, color: QColor):
        super().__init__()
        self.start = QPointF(start)
        self.end = QPointF(end)
        self._pen = QPen(pen)
        self._color = QColor(color)
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)

    def boundingRect(self):
        return QRectF(self.start, self.end).normalized().adjusted(-14, -14, 14, 14)

    def shape(self):
        path = QPainterPath()
        path.moveTo(self.start)
        path.lineTo(self.end)
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self._pen.widthF(), _HIT_TOLERANCE))
        shape = stroker.createStroke(path)
        shape.addPolygon(self._arrow_head())
        return shape

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(self._pen)
        painter.drawLine(QLineF(self.start, self.end))
        painter.setBrush(QBrush(self._color))
        painter.drawPolygon(self._arrow_head())
        if self.isSelected():
            handle_pen = QPen(QColor(WORKSPACE_COLORS["WORKSPACE_MARKUP_HANDLE_EDGE"]), 1)
            painter.setPen(handle_pen)
            painter.setBrush(QBrush(QColor(WORKSPACE_COLORS["WORKSPACE_MARKUP_HANDLE_BG"])))
            for point in (self.start, self.end):
                painter.drawRect(QRectF(point.x() - 4, point.y() - 4, 8, 8))

    def pen(self):
        return QPen(self._pen)

    def set_pen(self, pen: QPen, color: QColor | None = None):
        self.prepareGeometryChange()
        self._pen = QPen(pen)
        if color is not None:
            self._color = QColor(color)
        self.update()

    def set_endpoint(self, role: str, point: QPointF):
        self.prepareGeometryChange()
        if role == "p1":
            self.start = QPointF(point)
        else:
            self.end = QPointF(point)
        self.update()

    def _arrow_head(self):
        angle = math.atan2(self.end.y() - self.start.y(), self.end.x() - self.start.x())
        length = max(10.0, self._pen.widthF() * 4.0)
        spread = math.radians(26)
        p1 = QPointF(
            self.end.x() - length * math.cos(angle - spread),
            self.end.y() - length * math.sin(angle - spread),
        )
        p2 = QPointF(
            self.end.x() - length * math.cos(angle + spread),
            self.end.y() - length * math.sin(angle + spread),
        )
        return QPolygonF([self.end, p1, p2])


class _TextAnnotationItem(QGraphicsTextItem):
    """Text annotation that leaves edit mode cleanly.

    A plain ``QGraphicsTextItem`` keeps ``TextEditorInteraction`` on forever,
    so once you click away it still swallows ``Delete`` (you can never remove
    the box) and its text-selection highlight stays painted (the grey band
    that "won't go away"). This subclass, on focus-out:

    * drops the text-cursor selection so the highlight band disappears,
    * switches to ``NoTextInteraction`` so ``Delete`` removes the whole box
      while it is graphics-selected, and
    * asks the editor to discard the box if it was left empty.

    ``Delete``/``Backspace`` on an already-empty box exits edit mode, which
    triggers the same empty-box discard.
    """

    def __init__(self, text: str, editor: "MarkupEditor"):
        super().__init__(text)
        self._editor = editor
        self._committed = False

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        self._editor._on_text_focus_out(self)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and not self.toPlainText():
            # Empty box: leave edit mode; the editor discards empty boxes on
            # focus-out, which also pulls it out of the scene.
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)
