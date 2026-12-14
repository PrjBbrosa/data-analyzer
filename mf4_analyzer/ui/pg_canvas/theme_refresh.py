"""Recolor existing plot graphics without changing their data or geometry."""

import pyqtgraph as pg
from PyQt5.QtGui import QColor, QPen

from mf4_analyzer.ui._axis_handle import PG_AXIS_NEUTRAL_WIDTH, pg_axis_neutral_color
from mf4_analyzer.ui.data_color import display_data_color, stored_curve_color
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS


def recolor_pen(pen, color):
    themed = QPen(pen)
    themed.setColor(QColor(color))
    return themed


def recolor_curve(curve, *, stored=None):
    stored = stored_curve_color(curve) if stored is None else stored
    pen = curve.opts.get("pen")
    if stored is not None and isinstance(pen, QPen):
        # PlotDataItem.setPen re-applies its own (off) antialias option to the
        # inner curve, wiping the AA the quality manager settled; a recolor
        # must leave the render quality exactly as it was.
        inner = getattr(curve, "curve", None)
        inner_opts = getattr(inner, "opts", None)
        settled_aa = inner_opts.get("antialias") if isinstance(inner_opts, dict) else None
        curve.setPen(recolor_pen(pen, display_data_color(stored)))
        if settled_aa is not None:
            inner_opts["antialias"] = settled_aa


def recolor_axis_frame(plot):
    """Re-pen the neutral four-sided frame. Grid lines and tick labels
    derive from the axis pen, so this recolors them too."""
    pen = pg.mkPen(color=pg_axis_neutral_color(), width=PG_AXIS_NEUTRAL_WIDTH)
    for side in ("left", "bottom", "top", "right"):
        plot.getAxis(side).setPen(pen)
    view_box = plot.getViewBox()
    # Time-domain plots frame with the ViewBox border; analysis plots clear it
    # and must keep it cleared.
    if getattr(view_box, "border", None) is not None:
        view_box.setBorder(pen)


def recolor_lines(lines, role, *, alpha=None):
    color = QColor(PLOT_COLORS[role])
    if alpha is not None:
        color.setAlpha(alpha)
    for line in lines:
        line.setPen(recolor_pen(line.pen, color))


def recolor_frequency_cursors(canvas):
    recolor_lines(canvas._cursor_lines, "PLOT_CURSOR_HOVER")
    recolor_lines(canvas._cursor_a_lines, "PLOT_FREQ_CURSOR_A")
    recolor_lines(canvas._cursor_b_lines, "PLOT_FREQ_CURSOR_B")
