"""Theme recoloring changes paint colors only, never render quality."""
import numpy as np
import pyqtgraph as pg

from mf4_analyzer.ui.data_color import remember_stored_color
from mf4_analyzer.ui.pg_canvas.theme_refresh import recolor_curve


def test_recolor_keeps_the_settled_curve_antialias(qapp):
    # PlotDataItem.setPen re-applies the item's own antialias option to its
    # inner curve; a theme switch used to leave every settled curve jagged.
    item = pg.PlotDataItem(np.arange(10.0), np.arange(10.0) % 3, pen=pg.mkPen("#2563eb"))
    remember_stored_color(item, "#2563eb")
    item.curve.opts["antialias"] = True

    recolor_curve(item)
    assert item.curve.opts["antialias"] is True

    item.curve.opts["antialias"] = False
    recolor_curve(item)
    assert item.curve.opts["antialias"] is False
