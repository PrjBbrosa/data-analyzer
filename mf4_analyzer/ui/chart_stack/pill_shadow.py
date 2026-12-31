"""Cached, screen-only shadow painted by a sibling of the cursor pill."""
from functools import lru_cache
from math import ceil, erfc, sqrt

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QRegion
from PyQt5.QtWidgets import QWidget

from ...ui_kit.themes.active import SURFACE_COLORS


_BLUR = 26
_DROP = 5


@lru_cache(maxsize=6)
def _shadow_image(width, height, dpr, radius, color):
    image = QImage(ceil(width * dpr), ceil(height * dpr), QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.transparent)
    ink = QColor(color)
    base = QRectF(_BLUR, _BLUR, width - 2 * _BLUR, height - 2 * _BLUR)
    painter = QPainter(image)
    try:
        # Approximate a Gaussian-blurred edge with rounded contours. Replace
        # each contour's alpha rather than accumulating translucent fills.
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        sigma = _BLUR / 2
        for spread in range(_BLUR, -_DROP - 1, -1):
            opacity = 0.5 * erfc((spread - 0.5) / (sqrt(2) * sigma))
            ink.setAlpha(round(60 * opacity))
            painter.setBrush(ink)
            r = max(0, radius + spread)
            painter.drawRoundedRect(base.adjusted(-spread, -spread, spread, spread), r, r)
    finally:
        painter.end()
    return image


class PillShadow(QWidget):
    def __init__(self, parent, radius=10.0):
        super().__init__(parent)
        self.setObjectName("cursorPillShadow")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self._radius = radius

    def sync(self, pill):
        self.setGeometry(pill.geometry().adjusted(
            -_BLUR, _DROP - _BLUR, _BLUR, _DROP + _BLUR,
        ))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Cursor text changes frequently. Exclude the covered interior from
        # this sibling's damage region so text refreshes skip its paintEvent.
        inset = _BLUR + ceil(self._radius)
        interior = self.rect().adjusted(inset, inset - _DROP, -inset, -inset - _DROP)
        self.setMask(QRegion(self.rect()) - QRegion(interior))

    def paintEvent(self, event):
        image = _shadow_image(self.width(), self.height(), self.devicePixelRatioF(),
                              self._radius, SURFACE_COLORS["CURSOR_PILL_SHADOW"])
        painter = QPainter(self)
        try:
            painter.drawImage(0, 0, image)
        finally:
            painter.end()
