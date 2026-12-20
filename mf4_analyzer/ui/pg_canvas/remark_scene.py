"""Bridge painted pyqtgraph strokes to the bounded scene-pixel label solver."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from math import ceil, floor
from time import perf_counter
from weakref import ref

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QPoint, QRectF
from PyQt5.QtWidgets import QApplication

from .remark_placement import place_label
from .remarks import RemarkArtist


_MAX_WORK = 49152
_TILE_WIDTH = 2048  # at most 32 KiB of float64 spans per displayed stroke


def _columns(item, left, right):
    """Only inspect the PlotCurveItem geometry already handed to the painter.

    In particular, PlotDataItem.getData can rebuild the display dataset. Do
    not call it here, nor sample from the original channel when zoomed out.
    """
    stroke = item.curve
    xs, ys = stroke.xData, stroke.yData
    if xs is None or ys is None or not len(xs):
        return ()
    transform = stroke.sceneTransform()
    scale = transform.m11()
    if (not scale or xs.shape != ys.shape or xs.ndim != 1
            or len(xs) > _MAX_WORK or transform.m12() or transform.m21()):
        return None
    # One local tile per displayed stroke. PlotCurveItem.updateData creates
    # new xData/yData views on every setData, even for the same source array.
    # Never retain those arrays (or a ViewBox) across a data replacement.
    cached = getattr(stroke, "_remark_columns", None)
    if cached is not None:
        xref, yref, previous, columns = cached
        if (xref() is xs and yref() is ys and previous == transform
                and columns[0] <= left and right <= columns[0] + len(columns[1])):
            return columns
    columns = _display_columns(xs, ys, transform, left, right)
    if columns is not None:
        stroke._remark_columns = ref(xs), ref(ys), transform, columns
    return columns


def _display_columns(xs, ys, transform, left, right):
    scale = transform.m11()
    # Establish order *before* cropping. A folded branch may lie entirely
    # outside an apparently monotone local slice. bisect also avoids copying
    # strided and float32 display arrays for NumPy dtype promotion.
    if xs[-1] < xs[0]:
        xs, ys = xs[::-1], ys[::-1]
    ordered = (xs[:-1] <= xs[1:]).all()
    if ordered:
        x0, x1 = sorted(((left-transform.dx())/scale, (right-transform.dx())/scale))
        lo = max(0, bisect_left(xs, x0)-1)
        hi = min(len(xs), bisect_right(xs, x1)+1)
        xs, ys = xs[lo:hi], ys[lo:hi]
    x = xs * scale + (transform.dx()-left)
    y = ys * transform.m22() + transform.dy()
    width = right-left
    # Include both samples in a repeated column, plus the line connecting
    # sparse samples. Never bridge an explicit gap.
    good = np.isfinite(x) & np.isfinite(y)
    if not good.all():
        y = np.where(good, y, np.nan)
        if not np.isfinite(x).all():
            return None
    if x[-1] < x[0]:
        x, y, good = x[::-1], y[::-1], good[::-1]
    grid = np.arange(width+1)
    if not ordered:
        # Folded custom axes have no single-valued interpolant. Bound the
        # fallback by the same local work limit as picking.
        low = np.full(width, np.inf)
        high = -low
        starts = np.floor(np.minimum(x[1:], x[:-1])).clip(0, width).astype(int)
        ends = (np.floor(np.maximum(x[1:], x[:-1]))+1).clip(0, width).astype(int)
        lengths = (ends-starts) * (good[1:] & good[:-1])
        total = lengths.sum()
        if total > _MAX_WORK:
            return None
        idx = np.repeat(np.arange(len(lengths)), lengths)
        cols = np.arange(total) + (ends-lengths.cumsum())[idx]
        np.minimum.at(low, cols, np.minimum(y[idx], y[idx+1]))
        np.maximum.at(high, cols, np.maximum(y[idx], y[idx+1]))
    else:
        edge = np.interp(grid, x, y, left=np.nan, right=np.nan)
        low = np.fmin(edge[1:], edge[:-1])
        high = np.fmax(edge[1:], edge[:-1])
    inside = good & (x >= 0) & (x < width)
    cols = x[inside].astype(int)
    np.fmin.at(low, cols, y[inside])
    np.fmax.at(high, cols, y[inside])
    return left, low, high


def scene_geometry(canvas, vb, point, *, exclude=None, row_marks=None, deadline=None):
    """Return (bounds, displayed columns, obstacles) in absolute scene pixels."""
    rect = vb.sceneBoundingRect()
    left, right = floor(rect.left()), ceil(rect.right())
    if right - left > _TILE_WIDTH:
        # Overlap neighbouring tiles by half their width. Each query then
        # has at least 512 px on either side, unless clipped by the ViewBox.
        stride = _TILE_WIDTH // 2
        origin = floor(point[0] / stride) * stride - stride // 2
        left = min(max(origin, left), right - _TILE_WIDTH)
        right = left + _TILE_WIDTH
    obstacles = []

    def obstacle(item):
        if item is not None and not sip.isdeleted(item) and item.isVisible():
            box = item.sceneBoundingRect()
            if rect.intersects(box):
                obstacles.append(box.getCoords())

    if hasattr(canvas, "_annotations"):
        marks = canvas._annotations.remarks
        if not canvas._overlay_mode:
            # Split rows clip their children. Measuring every other row's
            # scene bounds is especially costly when confirming a new layout.
            marks = (row_marks if row_marks is not None
                     else (m for m in marks if m["vb"] is vb))
        for item in canvas._inside_label_items:
            obstacle(item)
        curves = (line.plot_data_item for _, _, (handle, line)
                  in canvas._channel_lines.composite_items()
                  if handle.view_box is vb or canvas._overlay_mode)
    else:
        marks = canvas._remarks
        if hasattr(canvas, "_plot_amp"):
            if vb is canvas._plot_amp.vb:
                obstacle(canvas._plot_amp.legend)
                curves = canvas._amp_curves
            else:
                curves = canvas._time_curves
        else:
            curves = (c for c in canvas._interactive_curves() if c.getViewBox() is vb)
    for mark in marks:
        if mark is not exclude:
            obstacle(mark["text"])
            obstacle(mark["dot"])
    for tether in canvas._pinned_overlay._tethers:
        if tether.visible and tether.panel_rect is not None:
            origin = canvas._glw.viewport().mapTo(canvas, QPoint())
            box = QRectF(*tether.panel_rect).translated(-origin)
            obstacles.append(canvas._glw.mapToScene(box.toRect()).boundingRect().getCoords())
    columns = []
    if right > left:
        for i, curve in enumerate(curves):
            if deadline is not None and i % 4 == 0 and perf_counter() >= deadline:
                return rect.getCoords(), None, obstacles
            if sip.isdeleted(curve) or not curve.isVisible():
                continue
            col = _columns(curve, left, right)
            if col is None:
                return rect.getCoords(), None, obstacles
            if col:
                columns.append(col)
    return rect.getCoords(), columns or None, obstacles


def position_remark(canvas, mark, placement=None, *, row_marks=None):
    """Commit a frozen preview verbatim or solve once at stable geometry."""
    size = RemarkArtist.prepare_label(mark)
    if mark["manual"]:
        return
    point = RemarkArtist.anchor(mark)
    vb = mark["vb"]
    if placement is None:
        if not vb.sceneBoundingRect().contains(*point):
            return
        geometry = scene_geometry(canvas, vb, point, exclude=mark, row_marks=row_marks)
        offset = mark["pixel_offset"]
        prior = None if offset is None else (point[0]+offset[0], point[1]+offset[1])
        placement = place_label(point, size, *geometry, previous=prior, keep=True)
    RemarkArtist.move_label(mark, *placement)


def settle_remarks(canvas, marks):
    if not marks or QApplication.mouseButtons():
        return
    by_row = {}
    if hasattr(canvas, "_annotations") and not canvas._overlay_mode:
        for mark in marks:
            by_row.setdefault(mark["vb"], []).append(mark)
    for mark in marks:
        if not sip.isdeleted(mark["vb"]) and mark["vb"].isVisible():
            position_remark(canvas, mark, row_marks=by_row.get(mark["vb"]))
