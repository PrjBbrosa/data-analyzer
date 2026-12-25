"""Shared UltraView dot lattice. Export always uses the unzoomed pitch."""
from __future__ import annotations

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter

from mf4_analyzer.ui_kit.themes.active import ULTRAVIEW_COLORS
from mf4_analyzer.ui_kit.ultraview_style import titanium_color


DOT_PITCH_PX = 20
DotTileKey = tuple[str, int, float, int]


def board_bg() -> QColor:
    return QColor(titanium_color("canvas"))


def dot_tile_key(zoom: float = 1.0, dpr: float = 1.0) -> DotTileKey:
    """One zoom bucket per physical pitch, independent of pan and size."""
    pitch = DOT_PITCH_PX * zoom
    if pitch <= 0:
        raise ValueError("dot spacing requires positive zoom")
    while pitch < 14:
        pitch *= 2
    color = QColor(ULTRAVIEW_COLORS["ULTRAVIEW_CANVAS_DOT"])
    return board_bg().name(), color.rgba(), dpr, round(pitch * dpr)


def build_dot_tile(key: DotTileKey) -> QImage:
    """Opaque texture with a two-logical-pixel mark at the cell center."""
    base, rgba, dpr, pitch = key
    tile = QImage(pitch, pitch, QImage.Format_RGB32)
    tile.fill(QColor(base))
    painter = QPainter(tile)
    try:
        dot = QRectF(pitch * 0.5 - dpr, pitch * 0.5 - dpr, 2 * dpr, 2 * dpr)
        color = QColor.fromRgba(rgba)
        if dpr == 1.0:
            painter.fillRect(dot, color)
        else:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(dot)
    finally:
        painter.end()
    tile.setDevicePixelRatio(dpr)
    return tile
