"""Paint chart widgets directly into a bounded device-pixel surface."""
from __future__ import annotations

import math
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPen, QPixmap
from PyQt5.QtWidgets import QGraphicsView, QWidget


MAX_EXPORT_EDGE = 8192
MAX_EXPORT_PIXELS = 32_000_000

_RENDER_DENSITY: ContextVar[float] = ContextVar("chart_render_density", default=0.0)


def render_density() -> float:
    """Pixels per logical pixel of the running off-screen render, else 0.

    A widget painted through ``QWidget.render`` still reports the monitor DPR.
    """
    return _RENDER_DENSITY.get()


def export_density(width: int, height: int, requested: float) -> float:
    """Keep the same density on both axes, including non-integer screen DPR."""
    width, height = max(1, width), max(1, height)
    density = min(requested, MAX_EXPORT_EDGE / max(width, height),
                  math.sqrt(MAX_EXPORT_PIXELS / (width * height)))
    if round(width * density) * round(height * density) > MAX_EXPORT_PIXELS:
        density = min(int(width * density) / width, int(height * density) / height)
    return density


def combined_scale(canvases, scale: float) -> float:
    """Budget side-by-side panes together before allocating individual surfaces."""
    if len(canvases) < 2:
        return scale
    dpr = canvases[0].devicePixelRatioF()
    width = sum(c.width() for c in canvases) + 10 * (len(canvases) - 1)
    height = max(c.height() for c in canvases)
    return export_density(width, height, dpr * scale) / dpr


@contextmanager
def _paint_curves_at_density(view, scale):
    """A warm Qt device cache would blit the old screen stroke into the export."""
    if scale == 1 or not isinstance(view, QGraphicsView):
        yield
        return
    from pyqtgraph import PlotCurveItem, PlotDataItem

    with ExitStack() as restore:
        for curve in view.scene().items():
            if not isinstance(curve, PlotCurveItem) or not curve.isVisible():
                continue
            if curve.cacheMode() != curve.NoCache:
                restore.callback(curve.setCacheMode, curve.cacheMode())
                curve.setCacheMode(curve.NoCache)
            # Cosmetic pens ignore the painter transform. Keep the apparent
            # weight of AA strokes while leaving fast dense hairlines alone.
            pen = curve.opts.get("pen")
            if curve.opts["antialias"] and isinstance(pen, QPen) and pen.isCosmetic():
                scaled = QPen(pen)
                scaled.setWidthF(pen.widthF() * scale)
                restore.callback(curve.opts.__setitem__, "pen", pen)
                curve.opts["pen"] = scaled
                owner = curve.parentItem()
                if isinstance(owner, PlotDataItem) and owner.curve is curve:
                    restore.callback(owner.opts.__setitem__, "pen", owner.opts["pen"])
                    owner.opts["pen"] = scaled
        yield


def render_widget(widget: QWidget, scale: float) -> QPixmap:
    """Render at a multiple of native density without resizing the live chart.

    Set DPR on the destination *before* rendering. Scaling a painter on a
    DPR-1 target can clip child views to the original top-left rectangle.
    Call QWidget's overload explicitly for pyqtgraph's QGraphicsView subclass.
    """
    w, h = widget.width(), widget.height()
    if w <= 0 or h <= 0 or scale <= 0:
        return QPixmap()
    density = export_density(w, h, widget.devicePixelRatioF() * scale)
    pix = QPixmap(round(w * density), round(h * density))
    if pix.isNull():
        return pix
    pix.setDevicePixelRatio(density)
    pix.fill(Qt.transparent)
    view = getattr(widget, "_glw", widget)
    token = _RENDER_DENSITY.set(density)
    try:
        with _paint_curves_at_density(view, density / widget.devicePixelRatioF()):
            QWidget.render(widget, pix)
    finally:
        _RENDER_DENSITY.reset(token)
    pix.setDevicePixelRatio(1.0)
    return pix
