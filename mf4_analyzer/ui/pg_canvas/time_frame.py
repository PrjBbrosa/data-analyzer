"""A single frame for the interactive time-domain plot."""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPen

from . import _binding  # noqa: F401

import pyqtgraph as pg

from mf4_analyzer.qt_plot_helpers import BorderAlignedAxisItem, GridLabelSlackAxisItem

from .viewbox import _ModifierWheelViewBox


class _TimeFrameViewBox(_ModifierWheelViewBox):
    def paint(self, p, opt, widget=None):
        # pg 0.14 already draws borderRect over the data. ViewBox.paint also
        # strokes shape(), which extends 0.5 px beyond rect() on right/bottom.
        # Keep shape() intact for hit testing. Older pg may lack borderRect.
        if not hasattr(self, "borderRect") and self.border is not None:
            p.setPen(self.border)
            p.drawRect(self.rect())


class _FrameEdge:
    """The main ViewBox owns this edge, even for axes linked to auxiliary views."""

    def drawPicture(self, p, axisSpec, tickSpecs, textSpecs):
        # Leave the axis pen in place for ticks, grids and theme changes.
        _, start, end = axisSpec
        super().drawPicture(p, (QPen(Qt.NoPen), start, end), tickSpecs, textSpecs)


class _TimeLeftAxis(_FrameEdge, GridLabelSlackAxisItem):
    pass


class _TimeBottomAxis(_FrameEdge, BorderAlignedAxisItem):
    pass


class _TimeRightAxis(_FrameEdge, pg.AxisItem):
    pass
