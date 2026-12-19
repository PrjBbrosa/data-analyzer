"""Analysis pane links must not depend on a transient splitter geometry."""

import pytest
from PyQt5.QtCore import QRect

from mf4_analyzer.ui.analysis_section_page import _primary_vb
from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


@pytest.mark.parametrize("canvas_type", [PgLineCanvas, PgHeatmapCanvas, PgFrfCanvas])
def test_primary_links_share_coordinates_both_ways_during_layout(qtbot, monkeypatch, canvas_type):
    left, right = canvas_type(), canvas_type()
    qtbot.addWidget(left)
    qtbot.addWidget(right)
    a, b = _primary_vb(left), _primary_vb(right)
    # The new peer briefly overlaps the still full-width host on tab return.
    monkeypatch.setattr(a, "screenGeometry", lambda: QRect(473, 148, 1710, 993))
    monkeypatch.setattr(b, "screenGeometry", lambda: QRect(535, 148, 9, 4))
    a.setRange(xRange=(0.004, 307.459), yRange=(0, 250), padding=0)
    b.setRange(xRange=(0, 1), yRange=(-10, 10), padding=0)
    b.setXLink(a)
    assert b.viewRange()[0] == pytest.approx((0.004, 307.459))
    assert b.viewRange()[1] == pytest.approx((-10, 10))
    if canvas_type is PgHeatmapCanvas:
        b.setYLink(a)
        assert b.viewRange()[1] == pytest.approx((0, 250))
        b.setYRange(40, 65, padding=0)
        assert a.viewRange()[1] == pytest.approx((40, 65))

    b.setXRange(3, 7, padding=0)
    assert a.viewRange()[0] == pytest.approx((3, 7))
    monkeypatch.setattr(b, "screenGeometry", lambda: QRect(490, 148, 720, 600))
    a.sigResized.emit(a)
    assert b.viewRange()[0] == pytest.approx((3, 7))
    b.blockLink(True)
    a.setXRange(1, 5, padding=0)
    assert b.viewRange()[0] == pytest.approx((3, 7))
    b.blockLink(False)
    # Isolate the inter-canvas callback from the native FRF row links.
    a.blockLink(True)
    b.linkedViewChanged(a, b.XAxis)
    assert a.linksBlocked
    a.blockLink(False)
    assert b.viewRange()[0] == pytest.approx((1, 5))
    b.setXLink(None)
    b.setYLink(None)
    a.setXRange(1, 9, padding=0)
    assert b.viewRange()[0] == pytest.approx((1, 5))


def test_same_canvas_rows_keep_pyqtgraph_alignment(qtbot, monkeypatch):
    canvas = PgFrfCanvas()
    qtbot.addWidget(canvas)
    main, phase = canvas._plot_magnitude.vb, canvas._plot_phase.vb
    monkeypatch.setattr(main, "screenGeometry", lambda: QRect(100, 0, 600, 200))
    monkeypatch.setattr(phase, "screenGeometry", lambda: QRect(150, 210, 500, 200))
    main.setXRange(0, 6, padding=0)
    assert phase.viewRange()[0] == pytest.approx((0.5, 5.5))
