"""Small painted marks shared by the alignment panel and its chart prompt."""
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from ...ui_kit.themes.active import SURFACE_COLORS, page_accent_colors
from ..data_color import display_data_color

BADGE = 19


def paint_badge(painter, rect, text, *, edge, ink, fill=None):
    """A numbered circle. ``✓`` is drawn, so no font can drop or shift it."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(edge), 1.))
    painter.setBrush(QColor(fill) if fill is not None else Qt.NoBrush)
    painter.drawEllipse(QRectF(rect).adjusted(.5, .5, -.5, -.5))
    painter.setPen(QPen(QColor(ink), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if text == "✓":
        center = QRectF(rect).center()
        painter.drawPolyline(*(center + QPointF(x, y) for x, y in
                               ((-3.6, .2), (-1.1, 2.7), (3.8, -2.7))))
    else:
        font = painter.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(rect), Qt.AlignCenter, text)
    painter.restore()


class StepBadge(QWidget):
    """Outlined while waiting, filled for the current step, ticked when done."""

    def __init__(self, number, parent=None):
        super().__init__(parent)
        self._number, self.state = str(number), "idle"
        self.setFixedSize(BADGE, BADGE)

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.update()

    def paintEvent(self, _event):
        accent = page_accent_colors("time")
        if self.state == "now":
            style = dict(edge=accent.ink, ink=accent.base, fill=accent.ink)
        elif self.state == "ok":
            style = dict(edge=accent.ink, ink=accent.ink)
        else:
            muted = SURFACE_COLORS["SURFACE_CAPTION_TEXT"]
            style = dict(edge=muted, ink=muted)
        painter = QPainter(self)
        paint_badge(painter, self.rect(), "✓" if self.state == "ok" else self._number, **style)


class CurveDot(QWidget):
    """The color of a file's first drawn curve; hollow when none is drawn."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.color = None
        self.setFixedSize(9, 9)

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.color is None:
            painter.setPen(QPen(QColor(SURFACE_COLORS["SURFACE_CAPTION_TEXT"]), 1.))
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(display_data_color(self.color)))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 2.5, 2.5)
