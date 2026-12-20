"""Rasterize an expensive, already AA-approved Time subplot into its Qt cache."""
from __future__ import annotations

import math
import sys
from weakref import ref

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QPaintEngine, QPainter, QTransform
from PyQt5.QtWidgets import QGraphicsItem

from . import _binding  # noqa: F401
import pyqtgraph as pg

from ..time_xaxis import TIME_MODE
from .render_profile import envelope_ink_dev_px
from .renderer import _TIME_CAPTURE

_WINDOWS = sys.platform == 'win32'
_TILE = 16


def bind_time_curve(canvas, curve, key):
    """Keep the original PlotDataItem and all of its curve's Qt connections."""
    if _WINDOWS and type(curve) is pg.PlotCurveItem:
        curve.__class__ = TimePlotCurveItem
        curve._time_canvas = ref(canvas)
        curve._time_key = key


class TimePlotCurveItem(pg.PlotCurveItem):
    """Local specialization of only the native subplot cache paint."""

    def paint(self, painter, option, widget):
        opts = self.opts
        if (opts['antialias'] and self.cacheMode() == QGraphicsItem.DeviceCoordinateCache
                and self._exportOpts is False and not _TIME_CAPTURE.get()
                and opts['shadowPen'] is None and opts['fillLevel'] is None
                and opts['brush'] is None and not opts['stepMode']
                and opts['compositionMode'] is None and opts['segmentedLineMode'] != 'on'
                # Renderer refreshes use 'finite' even for a gap-free series.
                # draw_tiled_path checks both complete arrays before painting.
                and isinstance(opts['connect'], str) and opts['connect'] in ('all', 'finite')):
            canvas = self._time_canvas()
            if (canvas is not None and not sip.isdeleted(canvas)
                    and canvas._selection_mode == 'subplot'
                    and not canvas._overlay_mode
                    and getattr(canvas._cursor.x_axis_context, 'mode', TIME_MODE) == TIME_MODE
                    and canvas._dense_raster.entry_for(self._time_key) is None
                    and draw_tiled_path(painter, self.xData, self.yData, opts['pen'])):
                return
        super().paint(painter, option, widget)


def draw_tiled_path(painter, x, y, pen):
    """Paint disjoint device columns. A False return never writes pixels."""
    if (x is None or y is None or len(x) < 2 or len(x) != len(y)
            or pen is None or not pen.isCosmetic() or pen.widthF() != 1.5
            or pen.style() != Qt.SolidLine or pen.brush().style() != Qt.SolidPattern
            or pen.color().alphaF() != 1.0 or pen.capStyle() != Qt.SquareCap
            or pen.joinStyle() != Qt.BevelJoin
            or painter.opacity() != 1.0 or painter.brush().style() != Qt.NoBrush
            or painter.compositionMode() != QPainter.CompositionMode_SourceOver
            or painter.paintEngine().type() != QPaintEngine.Raster):
        return False
    dev = painter.device()
    width, height = dev.width(), dev.height()
    dpr = dev.devicePixelRatioF()
    transform = painter.deviceTransform()
    # Never walk the source series. This path only accepts a bounded display
    # envelope and a cache within Qt's reliable raster coordinate range.
    if (not 0 < width <= 16384 or not 0 < height <= 16384
            or len(x) > 8 * width or not 1 <= dpr <= 2
            or transform.type() > QTransform.TxScale or not transform.isInvertible()
            or transform.m11() <= 0 or x.ndim != 1 or y.ndim != 1
            or x.dtype.kind != 'f' or y.dtype.kind != 'f'
            or not np.isfinite(y).all() or not np.isfinite(x).all()
            or not (x[1:] > x[:-1]).all()):
        return False
    # Compare drawing costs only. Both routes use the same original AA pen.
    ink = envelope_ink_dev_px(y, y_span=height / abs(transform.m22()),
                             row_height_px=height, dpr=1.)
    if ink < max(16000, 8 * width):
        return False
    xp = x.astype(np.float64, copy=False) * transform.m11() + transform.dx()
    yp = y.astype(np.float64, copy=False) * transform.m22() + transform.dy()
    if not (-16384 <= xp[0] < xp[-1] <= 16384 and np.max(np.abs(yp)) <= 16384):
        return False

    # A cosmetic 1.5 px bevel join stays within 0.75 px of the vertex.
    # A square cap reaches at most sqrt(2)*0.75 px. Four pixels include
    # another full AA pixel and rounding clearance, independent of zoom/DPR.
    # Include the adjacent segment on each side even across a long empty gap.
    start, end = max(0, math.floor(xp[0]) - 4), min(width, math.ceil(xp[-1]) + 4)
    if end - start <= _TILE:
        return False
    edges = np.arange(start, end, _TILE)
    left = np.maximum(0, xp.searchsorted(edges - 4) - 1)
    right = xp.searchsorted(edges + _TILE + 4) + 1
    world = painter.worldTransform()
    painter.save()
    try:
        painter.setWorldTransform(QTransform.fromScale(1 / dpr, 1 / dpr))
        if not painter.deviceTransform().isIdentity():
            return False
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(pen)
        for a, i, j in zip(edges.tolist(), left.tolist(), right.tolist()):
            path = pg.functions.arrayToQPath(x[i:j], y[i:j], connect='all', finiteCheck=False)
            painter.save()
            try:
                clip = QRect(a, 0, min(_TILE, end - a), height)
                painter.setClipRect(clip, Qt.IntersectClip)
                painter.setWorldTransform(world)
                painter.drawPath(path)
            finally:
                painter.restore()
    finally:
        painter.restore()
    return True
