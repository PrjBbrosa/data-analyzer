"""Shared plot-surface host for stacked system-identification charts.

FRF owns the response curves and their data semantics.  This module owns the
common pyqtgraph surface contract used by the other analysis canvases: framed
axes, modifier-aware ViewBoxes, linked X navigation and axis-width alignment.
Keeping that chrome here prevents FRF from becoming a second, divergent canvas
implementation every time the analysis plotting contract evolves.
"""
from __future__ import annotations

from contextlib import contextmanager

from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS
from PyQt5.QtCore import QTimer

from .analysis_axes import _apply_neutral_axis_frame, _make_analysis_plot
from .theme_refresh import recolor_axis_frame
from ._shared import show_major_grid_left_bottom_only
from .viewbox import _ModifierWheelViewBox, _WheelDeltaGraphicsLayoutWidget
from mf4_analyzer.ui_kit.axis_metrics import (
    activate_item_layouts,
    left_axis_width_for_ticks,
    pin_left_axes_to_common_width,
)


class FrfStackedPlotHost:
    """Build and align the three FRF analysis rows for one owner canvas."""

    def __init__(self, owner):
        self._owner = owner
        self.widget = _WheelDeltaGraphicsLayoutWidget(owner, owner_canvas=owner)
        self.widget.setBackground(PLOT_COLORS["PLOT_BG"])
        self.widget.ci.setContentsMargins(2, 2, 2, 2)
        self.widget.ci.setSpacing(2)
        self.plots = tuple(
            _make_analysis_plot(
                self.widget, row, 0, _ModifierWheelViewBox(owner_canvas=owner),
                frf_bottom_axis=True,
            )
            for row in range(3)
        )
        self._alignment_pending = False
        for plot in self.plots:
            _apply_neutral_axis_frame(plot)
            show_major_grid_left_bottom_only(plot, alpha=0.28)

        # Keep a real one-pixel bottom frame on the upper rows.  ``hideAxis``
        # removes that side of the rectangle completely, which was the visible
        # missing-border regression in FRF.
        for plot in self.plots[:-1]:
            axis = plot.getAxis("bottom")
            axis.setStyle(showValues=False, tickLength=0, maxTickLevel=0)
            axis.setHeight(1)
            axis.setLabel("")

        self.plots[1].setXLink(self.plots[0])
        self.plots[2].setXLink(self.plots[0])
        self._alignment_timer = QTimer(owner)
        self._alignment_timer.setSingleShot(True)
        self._alignment_timer.setInterval(0)
        self._alignment_timer.timeout.connect(self.reset_alignment)

    def refresh_theme(self):
        self.widget.setBackground(PLOT_COLORS["PLOT_BG"])
        for plot in self.plots:
            recolor_axis_frame(plot)
        self.widget.update()

    def schedule_alignment(self) -> None:
        if self._alignment_pending:
            return
        self._alignment_pending = True
        self._alignment_timer.start()

    @contextmanager
    def _laying_out(self):
        """Hold captions back from the half-aligned rows inside one pass."""
        outer = self.widget.laying_out
        self.widget.laying_out = True
        try:
            yield
        finally:
            self.widget.laying_out = outer

    def align_resized(self) -> None:
        """Re-pin the left axes within a resize step, only if the need changed.

        Releasing and re-pinning a turn later repainted every step twice more.
        """
        if self._alignment_pending:
            return  # New content still owns the next, full alignment.
        axes = self._left_axes()
        if (not self.widget.viewport().isVisible()
                or any(axis.fixedWidth is None for axis in axes)):
            # A page being shown has painted no ticks to size this step from.
            self.schedule_alignment()
            return
        for plot in self.plots:
            plot.vb.prepareForPaint()  # Measure the ticks this step will draw.
        width = max(map(self._left_width_need, axes))
        if width > 0.0 and any(axis.fixedWidth != width for axis in axes):
            self.apply_alignment(left_axis_width=width)

    @staticmethod
    def _left_width_need(axis) -> float:
        """The width ``reset_alignment`` reaches, measured without a release."""
        ticks = float(left_axis_width_for_ticks(axis))
        if ticks <= 0.0:
            return ticks
        style = axis.style
        painted = (float(axis.textWidth) + style["tickTextOffset"][0]
                   + max(0, style["tickLength"]))
        if axis.label.isVisible():
            painted += axis.label.boundingRect().height() * 0.8
        # AxisItem keeps its painted text width until ticks shrink by over 10 px.
        return painted if 0.0 < painted - ticks <= 10.0 else ticks

    def _left_axes(self):
        return [plot.getAxis("left") for plot in self.plots]

    def _layout_owners(self):
        return [self.widget.ci, *self.plots]

    def prepare_alignment(self) -> None:
        with self._laying_out():
            for axis in self._left_axes():
                try:
                    axis.setWidth(None)
                except (RuntimeError, TypeError):
                    pass
            activate_item_layouts(self._layout_owners())

    def reset_alignment(self) -> None:
        self._alignment_pending = False
        try:
            self._alignment_timer.stop()
        except RuntimeError:
            pass
        with self._laying_out():
            self.prepare_alignment()
            pin_left_axes_to_common_width(
                self._left_axes(), layout_owners=self._layout_owners()
            )

    def layout_metrics(self) -> dict:
        widths = []
        for axis in self._left_axes():
            try:
                widths.append(max(
                    float(left_axis_width_for_ticks(axis)), float(axis.width())
                ))
            except (RuntimeError, TypeError):
                pass
        return {"left_axis_width": max(widths) if widths else 0.0}

    def apply_alignment(self, *, left_axis_width: float) -> None:
        # A queued local settle must not overwrite the page's cross-pane pin.
        self._alignment_timer.stop()
        self._alignment_pending = False
        with self._laying_out():
            for axis in self._left_axes():
                try:
                    axis.setWidth(float(left_axis_width))
                except (RuntimeError, TypeError):
                    pass
            activate_item_layouts(self._layout_owners())
