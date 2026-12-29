"""Real viewport gestures during a two-point time alignment."""

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from tests.ui.test_curve_hover_remark import click, send


@pytest.fixture
def chart(qtbot, qapp):
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(900, 590)
    canvas.show()
    qtbot.waitExposed(canvas)
    return canvas


def _draw(c, mode="subplot", offset=0.):
    x = np.arange(101) / 10
    c.plot_channels([
        ("v", True, x, np.sin(x), "#138663", "Nm", "a"),
        ("v", True, x + offset, 1000 * np.cos(x), "#ed3b0b", "rpm", "b"),
    ], mode=mode)
    QApplication.processEvents()
    c.grab()
    QApplication.processEvents()


def _at(c, axis, x, y):
    vb = c.axes_list[axis].view_box
    return c._glw.mapFromScene(vb.mapViewToScene(QPointF(x, y)))


@pytest.mark.parametrize("mode", ["subplot", "overlay"])
def test_eligible_axes_real_samples_and_blank(chart, mode):
    c = chart
    _draw(c, mode)
    p = c.align_pick
    hits, moves = [], []
    p.picked.connect(hits.append)
    p.hovered.connect(moves.append)
    p.begin("选第 1 点")
    assert p.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert p.visible_fids() == ("a", "b")
    assert p.intervals() == pytest.approx(dict(a=.1, b=.1))
    first = _at(c, 0, 3, np.sin(3))
    second = _at(c, 1, 3, 1000 * np.cos(3))
    click(c, first)
    one, = hits
    assert one.source == ("a", "v") and one.x == 3
    assert one.interval == pytest.approx(.1)
    p.begin("选第 2 点", {"b"}, one)
    click(c, first)
    click(c, QPoint(0, 0))
    assert hits == [one]
    send(c, second)
    assert moves[-1].source == ("b", "v")
    assert moves[-1].y == pytest.approx(1000 * np.cos(3))
    p.set_preview(moves[-1], "B 左移 1.000 s")
    assert not p.grab().isNull()
    send(c, QPoint(0, 0))
    assert moves[-1] is None
    click(c, second)
    assert hits[-1].source == ("b", "v")
    p.end()
    assert not p.isVisible()


@pytest.mark.parametrize("filtered", [False, True])
def test_no_synthetic_holds_and_only_visible_y(chart, qapp, filtered):
    x = np.arange(6.)
    y = np.arange(6.) * 2
    rows = [("t", not filtered, x, y, "#138663", "N", "a",
             {"sample_kind": "held", "measured_rows": np.array([1, 0, 1, 0, 0, 1], bool)})]
    if filtered:
        rows.append(("smooth", True, x, y + 1., "#138663", "N", "a",
                     {"companion_of": "t", "sample_kind": "computed", "dash": True}))
    chart.plot_channels(rows, mode="subplot")
    qapp.processEvents()
    p = chart.align_pick
    p.begin("选点")
    hits = []
    p.picked.connect(hits.append)
    click(chart, _at(chart, 0, 1, y[1] + filtered))
    assert not hits
    click(chart, _at(chart, 0, 2, y[2] + filtered))
    hit, = hits
    assert hit.source == ("a", "t")
    assert hit.x == 2. and hit.y == 4. + filtered
    assert hit.interval == 2.5


def test_pan_wheel_cursor_zoom_and_remark_exclusion(chart, monkeypatch):
    import pyqtgraph as pg

    c = chart
    _draw(c)
    vb = c.axes_list[0].view_box
    vb.setMouseMode(pg.ViewBox.RectMode)
    c.set_cursor_visible(True)
    c.set_dual_cursor_mode(True)
    c.set_remark_enabled(True)
    previous = c.snapshot_cursor_placement()
    options, hits = [], []
    monkeypatch.setattr(c, "_handle_viewport_double_click", options.append)
    p = c.align_pick
    p.picked.connect(hits.append)
    p.begin("选点")
    pos = _at(c, 0, 2, np.sin(2))
    before = c.get_visible_xlim()
    send(c, pos, QEvent.MouseButtonPress, True)
    send(c, pos + QPoint(30, 0), down=True)
    send(c, pos + QPoint(30, 0), QEvent.MouseButtonRelease)
    after = c.get_visible_xlim()
    assert after[0] < before[0] and np.ptp(after) == pytest.approx(np.ptp(before))
    assert not hits and not vb.rbScaleBox.isVisible()
    viewport = c._glw.viewport()
    event = QWheelEvent(QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
                        QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    QApplication.sendEvent(viewport, event)
    assert np.ptp(c.get_visible_xlim()) < np.ptp(after)
    assert not hits
    pos = _at(c, 0, 2, np.sin(2))
    click(c, pos)
    send(c, pos, QEvent.MouseButtonDblClick, True)
    send(c, pos, QEvent.MouseButtonRelease)
    assert len(hits) == 1
    assert not options and not c.remark_count()
    assert c.snapshot_cursor_placement() == previous
    p.end()
    assert c._annotations.enabled and vb.state["mouseMode"] == pg.ViewBox.RectMode
    assert c._cursor.visible and c._cursor.dual
    send(c, pos, QEvent.MouseButtonDblClick, True)
    assert options == [pos]


def test_ghost_reprojects_after_rebuild_without_joining_data(chart, qapp):
    c = chart
    _draw(c)
    p = c.align_pick
    p.begin("选点")
    _draw(c, offset=-100)
    p.remember_ghost({"b"})
    _draw(c, offset=100)
    assert p.active and p.isVisible()
    assert len(c._channel_lines) == len(c.channel_data) == 2
    assert len(p._ghosts) == 1
    c.reset_view_to_data_extents()
    assert c.get_visible_xlim() == pytest.approx((0., 110.))
    assert all(len(xs) == 101 for _, _, (xs, *_) in c.channel_data.composite_items())
    assert all(ghost.path is not None for ghost in p._ghosts.values())
    c.resize(680, 400)
    qapp.processEvents()
    assert p.size() == c._glw.viewport().size()
    c.full_reset()
    assert not p.active and not p._ghosts


def test_pick_radius_no_extremum_snap_and_line_stops_above_axis(chart, qapp, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import hover_sampling

    monkeypatch.setattr(hover_sampling, "snap_extremum", lambda *_a, **_kw: pytest.fail("peak snap"))
    x = np.arange(5.)
    chart.plot_channels([("v", True, x, x, "#138663", "N", "a")])
    qapp.processEvents()
    p = chart.align_pick
    p.begin("选点")
    hits = []
    p.picked.connect(hits.append)
    pos = _at(chart, 0, 2, 2)
    click(chart, pos + QPoint(35, 0))
    assert not hits
    click(chart, pos + QPoint(33, 0))
    marker, = hits
    p.begin("另一条曲线", first=marker)
    img = p.grab().toImage()
    assert img.pixelColor(round(marker.pos.x() * img.devicePixelRatio()), img.height() - 2).alpha() == 0


def test_dense_near_hit_survives_oversized_outer_disk(chart, qapp):
    # 34 px projects over >49k records. The near disk can still prove an
    # exact nearest sample at a small vertical distance from a flat line.
    x = np.linspace(0., 10., 1_000_001)
    chart.plot_channels([("v", True, x, np.zeros_like(x), "#138663", "N", "a")])
    qapp.processEvents()
    p = chart.align_pick
    p.begin("选点")
    hits = []
    p.picked.connect(hits.append)
    click(chart, _at(chart, 0, 5, 0) + QPoint(0, 6))
    hit, = hits
    assert hit.y == 0.
