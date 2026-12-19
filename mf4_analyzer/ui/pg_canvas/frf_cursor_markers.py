"""Screen-space overlays for the three live FRF cursor panels."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt

from .._color_utils import FRF_COHERENCE_COLOR, FRF_RESPONSE_COLOR
from ..cursor_display_model import FrfCursorDisplayOptions, cursor_marker_color
from ..data_color import display_data_color
from ...ui_kit.themes.active import PLOT_COLORS


class _MarkerLayer(pg.ScatterPlotItem):
    """A passive scatter layer. Pyqtgraph dispatches clicks separately from Qt."""

    def __init__(self, plot, z):
        super().__init__(pxMode=True, brush=None, tip=None)
        self.setZValue(z)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.hide()
        plot.vb.addItem(self, ignoreBounds=True)

    def mouseClickEvent(self, event):
        event.ignore()


class FrfCursorMarkers:
    """Reuse one batch per panel for all visible output keys and both sides."""

    def __init__(self, plots):
        self.rings = tuple(_MarkerLayer(plot, 53) for plot in plots)
        self.edges = tuple(_MarkerLayer(plot, 52) for plot in plots)
        self.extrema = _MarkerLayer(plots[0], 54)
        self.options = FrfCursorDisplayOptions()
        self._pens = {}
        self._interval = None

    def _pen(self, color, width):
        # ScatterPlotItem keys its symbol atlas by pen identity.
        key = (color, width)
        if key not in self._pens:
            self._pens[key] = pg.mkPen(color, width=width)
        return self._pens[key]

    def clear(self):
        self._interval = None
        for item in (*self.rings, *self.edges, self.extrema):
            item.hide()
            if len(item.data):
                item.clear()

    def set_options(self, options, draw, view_x):
        previous = self.options
        self.options = options
        changed = False
        if previous.show_rings != options.show_rings:
            for item in (*self.rings, *self.edges):
                if len(item.data):
                    item.setVisible(options.show_rings)
                    changed = True
        if (self._interval is not None
                and (previous.show_max_point, previous.show_min_point)
                != (options.show_max_point, options.show_min_point)):
            self._update_extrema(draw, view_x)
            changed = True
        return changed

    def project(self, draw, view_x, *, dual, a, b=None, pairs=()):
        # a and b are the current pair's *actual* points. A reference line
        # outside the current grid has no point, but peers can still have one.
        points = []
        if pairs:
            for row in sorted(pairs, key=lambda row: row.focus):
                points.append((row.output_key, row.focus, row.color, row.point, row.b))
        else:
            points.append((draw.output, True, None, a, b))
        spots = [[], [], []]
        edges = [[], [], []]
        for output, focus, color, left, right in points:
            size = 10 if focus else 7
            for side, point in (("a" if dual else "single", left), ("b", right)):
                if point is None:
                    continue
                x = view_x(point.frequency_hz)
                edge = PLOT_COLORS["PLOT_FREQ_CURSOR_" + side.upper()] if dual else PLOT_COLORS["PLOT_BG"]
                for index, value in enumerate((point.magnitude, point.phase_deg, point.coherence)):
                    if value is None:
                        continue
                    fallback = FRF_COHERENCE_COLOR if index == 2 and not pairs else FRF_RESPONSE_COLOR
                    stroke = display_data_color(color or fallback)
                    pos = (x, value)
                    spots[index].append(dict(
                        pos=pos, size=size, pen=self._pen(stroke, 2),
                        data=(output, side),
                    ))
                    edges[index].append(dict(
                        pos=pos, size=size + 2 if dual else size,
                        pen=self._pen(edge, 1.5 if dual else 4),
                    ))
        for layers, batches in ((self.rings, spots), (self.edges, edges)):
            for item, batch in zip(layers, batches):
                item.setData(spots=batch)
                item.setVisible(bool(batch) and self.options.show_rings)
        self._interval = (
            sorted((a.frequency_hz, b.frequency_hz))
            if a is not None and b is not None else None
        )
        self._update_extrema(draw, view_x)

    def _update_extrema(self, draw, view_x):
        self.extrema.hide()
        if len(self.extrema.data):
            self.extrema.clear()
        if self._interval is None or not (self.options.show_max_point or self.options.show_min_point):
            return
        lo, hi = self._interval
        freq, values = draw.frequencies, draw.magnitude
        valid = (lo <= freq) & (freq <= hi) & np.isfinite(values)
        if not np.any(valid):
            return
        # Resolve equal extrema by lowest physical frequency, even for B < A.
        batch = []
        for enabled, fn, kind, shape in (
            (self.options.show_max_point, np.max, "max", "t1"),
            (self.options.show_min_point, np.min, "min", "t"),
        ):
            if not enabled:
                continue
            y = fn(values[valid])
            hz = np.min(freq[valid & (values == y)])
            pos = (view_x(hz), float(y))
            if batch and batch[0]["pos"] == pos:
                batch[0].update(symbol="d", data="both")
                break
            batch.append(dict(
                pos=pos, size=17, pen=self._pen(cursor_marker_color(kind), 2),
                symbol=shape, data=kind,
            ))
        self.extrema.setData(spots=batch)
        self.extrema.show()
