"""A single frame for the interactive time-domain plot."""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPen

from . import _binding  # noqa: F401

import pyqtgraph as pg

from mf4_analyzer.qt_plot_helpers import BorderAlignedAxisItem, GridLabelSlackAxisItem

from .context_menu import _localize_pg_context_menu
from .viewbox import _ModifierWheelViewBox


class _TimeViewBox(_ModifierWheelViewBox):
    """Defer pyqtgraph's two axis forms per time row until a menu is used."""

    def __init__(self, *, owner_canvas):
        super().__init__(owner_canvas=owner_canvas, enableMenu=False)
        # Keep native right-click routing and saved state enabled. Only the
        # widget construction is deferred, never the view's range or links.
        self.state["enableMenu"] = True

    def getMenu(self, ev):
        if self.menuEnabled() and self.menu is None:
            super().setMenuEnabled(True)
            _localize_pg_context_menu(self.menu)
        return super().getMenu(ev)

    def getContextMenus(self, event):
        # The native child-item route reads self.menu.actions() directly.
        self.getMenu(event)
        return super().getContextMenus(event)


class _TimeFrameViewBox(_TimeViewBox):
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
