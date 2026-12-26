"""Tile expensive, already AA-approved waveform strokes on Qt's raster engine."""
from __future__ import annotations

import math
from weakref import ref

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QPaintEngine, QPainter, QTransform
from PyQt5.QtWidgets import QGraphicsItem, QWidget

from . import _binding  # noqa: F401
import pyqtgraph as pg

from ..export_render import render_density
from ..time_xaxis import TIME_MODE
from .render_profile import envelope_ink_dev_px
from .renderer import _TIME_CAPTURE

_TILE = 16
# (cap, join) -> (accepted widths, clip margin in device pixels). The margin
# bounds how far a stroke reaches from its vertex. Time, slice and FRF use a
# square cap and bevel: at most sqrt(2)*0.8 px. FFT uses a flat cap
# and mitre: at most Qt's default miter limit of two pen widths, 3.8 px.
# Both margins leave at least one more full AA pixel for rounding.
_PENS = {
    (Qt.SquareCap, Qt.BevelJoin): ((1.2, 1.4, 1.5, 1.6), 4),
    (Qt.FlatCap, Qt.MiterJoin): ((1.35, 1.5, 1.9), 6),
}
# Exports scale the pen with the output density, so its width is open-ended.
# Same reach per pen width as above, rounded up, plus the same AA allowance.
_EXPORT_REACH = {
    (Qt.SquareCap, Qt.BevelJoin): 0.75,
    (Qt.FlatCap, Qt.MiterJoin): 2.0,
}


def bind_time_curve(canvas, curve, key):
    """Keep the original PlotDataItem and all of its curve's Qt connections."""
    if type(curve) is pg.PlotCurveItem:
        curve.__class__ = TimePlotCurveItem
        curve._time_canvas = ref(canvas)
        curve._time_key = key


class TimePlotCurveItem(pg.PlotCurveItem):
    """Time subplots paint into their cache, overlay axes draw directly."""

    def paint(self, painter, option, widget):
        if (_plain_line(self) and render_density() and _export_density(painter.device())
                and draw_tiled_path(painter, self.xData, self.yData, self.opts['pen'])):
            return
        if _plain_line(self) and not _TIME_CAPTURE.get():
            canvas = self._time_canvas()
            if (canvas is not None and not sip.isdeleted(canvas)
                    and ((canvas._selection_mode == 'subplot' and not canvas._overlay_mode
                          and self.cacheMode() == QGraphicsItem.DeviceCoordinateCache)
                         or (canvas._selection_mode == 'overlay' and canvas._overlay_mode
                             and self.cacheMode() == QGraphicsItem.NoCache))
                    and getattr(canvas._cursor.x_axis_context, 'mode', TIME_MODE) == TIME_MODE
                    and canvas._dense_raster.entry_for(self._time_key) is None
                    and draw_tiled_path(painter, self.xData, self.yData, self.opts['pen'])):
                return
        super().paint(painter, option, widget)


def bind_preview_curve(curve):
    """Specialize one FFT raw-signal preview curve, keeping its connections."""
    if type(curve) is pg.PlotCurveItem:
        curve.__class__ = PreviewPlotCurveItem


class PreviewPlotCurveItem(pg.PlotCurveItem):
    """FFT preview trace: tile the cold AA stroke, then blit the Qt cache.

    The cache also keeps the fade of unselected traces out of the stroke,
    because Qt applies item opacity when it blits. Captures may use the same
    route: the pixels are identical to the whole-path stroke.
    """

    def set_antialias(self, on):
        self.opts['antialias'] = bool(on)
        self.setCacheMode(QGraphicsItem.DeviceCoordinateCache if on else QGraphicsItem.NoCache)
        self.update()

    def paint(self, painter, option, widget):
        if (_plain_cached_line(self)
                and draw_tiled_path(painter, self.xData, self.yData, self.opts['pen'])):
            return
        super().paint(painter, option, widget)


def bind_analysis_curve(curve):
    """Specialize a spectrum, slice or FRF stroke without adding a pixmap."""
    if type(curve) is pg.PlotCurveItem:
        curve.__class__ = AnalysisPlotCurveItem


class AnalysisPlotCurveItem(pg.PlotCurveItem):
    def paint(self, painter, option, widget):
        if (_plain_line(self)
                and draw_tiled_path(painter, self.xData, self.yData, self.opts['pen'],
                                    analysis=True)):
            return
        super().paint(painter, option, widget)


def _export_density(device) -> float:
    """Output density when ``device`` is a widget redirected above its own DPR."""
    density = render_density()
    if isinstance(device, QWidget) and density > device.devicePixelRatioF():
        return density
    return 0.0


def _plain_cached_line(curve):
    return curve.cacheMode() == QGraphicsItem.DeviceCoordinateCache and _plain_line(curve)


def _plain_line(curve):
    opts = curve.opts
    return (opts['antialias']
            and curve._exportOpts is False
            and opts['shadowPen'] is None and opts['fillLevel'] is None
            and opts['brush'] is None and not opts['stepMode']
            and opts['compositionMode'] is None and opts['segmentedLineMode'] != 'on'
            # Renderer refreshes use 'finite' even for a gap-free series.
            # draw_tiled_path checks both complete arrays before painting.
            and isinstance(opts['connect'], str) and opts['connect'] in ('all', 'finite'))


def draw_tiled_path(painter, x, y, pen, *, analysis=False):
    """Paint disjoint device columns. A False return never writes pixels."""
    if (x is None or y is None or len(x) < 2 or len(x) != len(y)
            or pen is None or not pen.isCosmetic()
            or pen.style() != Qt.SolidLine or pen.brush().style() != Qt.SolidPattern
            or pen.color().alphaF() != 1.0 or pen.miterLimit() != 2.0
            or painter.opacity() != 1.0 or painter.brush().style() != Qt.NoBrush
            or painter.compositionMode() != QPainter.CompositionMode_SourceOver
            or painter.paintEngine().type() != QPaintEngine.Raster):
        return False
    dev = painter.device()
    width, height = dev.width(), dev.height()
    dpr = dev.devicePixelRatioF()
    style = pen.capStyle(), pen.joinStyle()
    widths, margin = _PENS.get(style, ((), 0))
    exporting = _export_density(dev)
    if exporting and style in _EXPORT_REACH:
        dpr = exporting
        margin = math.ceil(_EXPORT_REACH[style] * pen.widthF()) + 2
    elif pen.widthF() not in widths:
        return False
    # A widget reports logical dimensions. Its backing store may also
    # include a parent offset. Use widget-local device columns for both
    # subdivision and clipping. Pixmap/image dimensions are already pixels.
    if isinstance(dev, QWidget):
        width, height = math.ceil(width * dpr), math.ceil(height * dpr)
    transform = painter.combinedTransform()
    # Never walk the source series. This path only accepts a bounded display
    # envelope and a device within Qt's reliable raster coordinate range.
    if (not 0 < width <= 16384 or not 0 < height <= 16384
            or len(x) > 8 * width or not (exporting or 1 <= dpr <= 2)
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
        # A low-ink FFT peak can still require thousands of joins. The
        # crossover for smooth strokes was near 1k segments on Cocoa and
        # Windows. Nearly horizontal strokes remain cheaper as one path.
        if not analysis or len(x) - 1 < 1024 or ink < 256:
            return False
    xp = x.astype(np.float64, copy=False) * transform.m11() + transform.dx()
    yp = y.astype(np.float64, copy=False) * transform.m22() + transform.dy()
    if not (-16384 <= xp[0] < xp[-1] <= 16384 and np.max(np.abs(yp)) <= 16384):
        return False

    # Cosmetic pens make the margin independent of zoom and DPR. Include the
    # adjacent segment on each side even across a long empty gap.
    start, end = max(0, math.floor(xp[0]) - margin), min(width, math.ceil(xp[-1]) + margin)
    if end - start <= _TILE:
        return False
    edges = np.arange(start, end, _TILE)
    left = np.maximum(0, xp.searchsorted(edges - margin) - 1)
    right = xp.searchsorted(edges + _TILE + margin) + 1
    world = painter.worldTransform()
    painter.save()
    try:
        painter.setWorldTransform(QTransform.fromScale(1 / dpr, 1 / dpr))
        # Only Qt's backing-store offset may remain. Explicit viewport
        # transforms would be applied twice to our local clip columns.
        offset = painter.deviceTransform()
        if (not painter.combinedTransform().isIdentity()
                or offset.type() > QTransform.TxTranslate
                or not offset.dx().is_integer() or not offset.dy().is_integer()):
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
