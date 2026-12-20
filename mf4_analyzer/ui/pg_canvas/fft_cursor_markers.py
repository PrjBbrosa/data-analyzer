"""Live FFT markers use the original frequency grids, never display decimation."""
from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt

from ..cursor_display_model import FftCursorDisplayOptions
from ..data_color import display_data_color
from ...ui_kit.themes.active import PLOT_COLORS
from .frf_cursor_markers import _MarkerLayer


def nearest_bin(series, hz):
    """Original array index. Preserve the first bin on equal distances."""
    x = series.x
    if not x.size or not math.isfinite(hz):
        return None
    if not series.ordered:
        if not np.any(series.finite_x):
            return None
        return int(np.argmin(np.where(series.finite_x, np.abs(x - hz), np.inf)))
    i = int(x.searchsorted(hz))
    if i and (i == x.size or hz - x[i - 1] <= x[i] - hz):
        i -= 1
        if i and x[i] == x[i - 1]:
            i = int(x.searchsorted(x[i]))
    return i


def interval_max(series, lo, hi, log_x, log_y):
    """Highest finite displayed sample in the closed interval, or no point."""
    x, y, valid = series.x, series.y, series.valid
    if series.ordered:
        start, stop = x.searchsorted(lo), x.searchsorted(hi, side="right")
        x, y, valid = x[start:stop], y[start:stop], valid[start:stop]
    else:
        valid = valid & (x >= lo) & (x <= hi)
    if log_x:
        valid = valid & (x > 0)
    if log_y:
        valid = valid & (y > 0)
    if not np.any(valid):
        return None
    idx = int(np.argmax(y if valid.all() else np.where(valid, y, -np.inf)))
    return float(x[idx]), float(y[idx])


class FftCursorMarkers:
    def __init__(self, plot):
        self.options = FftCursorDisplayOptions()
        self.dots = _MarkerLayer(plot, 53)
        self.peak = _MarkerLayer(plot, 54)
        self.label = pg.TextItem(anchor=(0.5, 1.35), fill=PLOT_COLORS["PLOT_BG"])
        self.label.setAcceptedMouseButtons(Qt.NoButton)
        self.label.setZValue(55)
        plot.vb.addItem(self.label, ignoreBounds=True)
        self._log_x = self._log_y = False
        self._brushes = {}
        self._edge = None
        self.clear()
        plot.vb.sigTransformChanged.connect(self._position_label)

    def clear(self):
        self.dots.hide()
        self.peak.hide()
        self.label.hide()
        self.points = ()
        self._brushes.clear()
        self._edge = None
        self._series = ()

    def project(self, series, frequencies, *, log_x, log_y):
        self._series = series
        self._log_x, self._log_y = log_x, log_y
        self.points = tuple((hz, nearest_bin(series[0][0], hz)) for hz in frequencies)
        spots = []
        for hz, _ in self.points:
            for data, color in series:
                i = nearest_bin(data, hz)
                if i is None or not data.valid[i]:
                    continue
                x, y = data.x[i], data.y[i]
                if (log_x and x <= 0) or (log_y and y <= 0):
                    continue
                # Reuse brushes and the outline pen across hover events. The
                # scatter atlas keys sprites by their Qt object identities.
                if color not in self._brushes:
                    self._brushes[color] = pg.mkBrush(display_data_color(color))
                spots.append(dict(pos=self._view(x, y), brush=self._brushes[color]))
        if self._edge is None:
            self._edge = pg.mkPen(PLOT_COLORS["PLOT_BG"], width=1.8)
        self.dots.setData(spots=spots, size=10, pen=self._edge)
        self.dots.setVisible(bool(spots) and self.options.show_dots)
        self._update_peak()

    def set_options(self, options):
        previous = self.options
        self.options = options
        self.dots.setVisible(bool(self.points and len(self.dots.data)) and options.show_dots)
        if previous.show_max_point != options.show_max_point:
            self._update_peak()

    def _view(self, x, y):
        return math.log10(x) if self._log_x else x, math.log10(y) if self._log_y else y

    def _update_peak(self):
        self.peak.hide()
        self.label.hide()
        if len(self.points) != 2 or not self.options.show_max_point:
            return
        lo, hi = sorted(hz for hz, _ in self.points)
        best = None
        for data, color in self._series:
            point = interval_max(data, lo, hi, self._log_x, self._log_y)
            if point is not None and (best is None or point[1] > best[1]):
                best = (*point, color)
        if best is None:
            return
        hz, amp, color = best
        stroke = display_data_color(color)
        pos = self._view(hz, amp)
        self.peak.setData(pos=[pos], size=16, pen=pg.mkPen(stroke, width=2))
        self.peak.show()
        self.label.setText(f"峰值 {hz:g} Hz · {amp:.4g}", color=stroke)
        self.label.setPos(*pos)
        # TextItem.setVisible refreshes the pixel transform before culling.
        self.label.fill = pg.mkBrush(PLOT_COLORS["PLOT_BG"])
        self.label.setVisible(True)
        self._position_label()

    def _position_label(self):
        if not self.label.isVisible():
            return
        bounds = self.label.getViewBox().sceneBoundingRect()
        point = self.label.scenePos()
        width = max(1., self.label.textItem.boundingRect().width())
        anchor_x = max(0., min(.5, (point.x() - bounds.left()) / width))
        anchor_x = max(anchor_x, min(1., 1 - (bounds.right() - point.x()) / width))
        # Auto range often leaves less than one label above the highest bin.
        below = point.y() - bounds.top() < 61
        self.label.setAnchor((anchor_x, -.45 if below else 1.35))
