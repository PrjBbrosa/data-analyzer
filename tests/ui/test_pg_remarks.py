from __future__ import annotations

import numpy as np
import pytest
from PyQt5.QtCore import QPoint, QPointF, Qt
import pyqtgraph as pg

from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas
from mf4_analyzer.ui.pg_canvas.remarks import (
    RemarkArtist,
    RemarkPoint,
    format_remark_label,
)


def test_heatmap_keeps_xyz_but_plain_labels_use_quiet_values(qapp):
    point = RemarkPoint(
        vb=None,
        x=1.25,
        y=42.5,
        z=-18.75,
        color="#00b894",
        unit_x="s",
        unit_y="Hz",
        unit_z="dB",
    )

    html = format_remark_label(point, heatmap=True).lower()
    assert "x=<b>1.25 s" in html
    assert "y=<b>42.5 hz" in html
    assert "z=<b>-18.75 db" in html
    html = format_remark_label(point, heatmap=False).lower()

    assert "x=" not in html and "y=" not in html
    assert html.index("42.5") < html.index("1.25 s")
    assert "−18.75 db" in html
    assert "#00b894" in html


def test_remark_artist_creates_dot_leader_movable_text(qapp):
    widget = pg.GraphicsLayoutWidget()
    plot = widget.addPlot()
    point = RemarkPoint(
        vb=plot.vb,
        x=1.0,
        y=2.0,
        color="#2563eb",
        unit_x="s",
        unit_y="",
    )

    remark = RemarkArtist().add(point)

    assert remark["dot"].opts["brush"].color().name() == "#2563eb"
    assert remark["leader"].opts["pen"].style() == Qt.SolidLine
    assert remark["text"].flags() & remark["text"].ItemIsMovable
    assert remark["label"] is remark["text"]
    assert remark["data_x"] == 1.0
    assert remark["data_y"] == 2.0
    widget.deleteLater()


def test_automatic_label_tracks_anchor_without_user_edit(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvas.remarks import remark_label_offset
    widget = pg.GraphicsLayoutWidget()
    qtbot.addWidget(widget)
    plot = widget.addPlot()
    widget.show()
    qapp.processEvents()
    events = []
    artist = RemarkArtist(lambda: events.append(True))
    item = artist.add(RemarkPoint(plot.vb, 0.5, 0.5, name="signal 1"))
    label = item["text"]
    assert "signal 1" in label.toolTip()
    ax, ay = artist.anchor(item)
    artist.move_label(item, ax + 40, ay, False)
    assert item["leader"].isVisible()
    assert not item["manual"] and remark_label_offset(item) is None
    plot.vb.setXRange(0, 2, padding=0)
    artist.follow_anchor(item)
    pos = label.sceneBoundingRect().topLeft()
    assert pos.x() - artist.anchor(item)[0] == pytest.approx(40)
    assert not events
    label.setPos(label.pos() + QPointF(.01, 0))
    assert item["manual"] and remark_label_offset(item) is not None
    assert events == [True]


# ---------------------------------------------------------------------------
# Viewport hit-testing, asserted identically on both analysis canvases.
#
# ``_viewport_pos_to_scene`` and ``_remark_item_at_viewport_pos`` were carried
# byte-for-byte by PgLineCanvas and PgHeatmapCanvas (5 and 45 lines). These
# tests pin the behaviour of BOTH before it is extracted, so a hit-priority or
# fallback-radius regression cannot slip through on one canvas only.
# ---------------------------------------------------------------------------


def _line_canvas(qapp):
    c = PgLineCanvas()
    c.resize(640, 480)
    c.plot_spectra(
        [{
            'label': 'f1 · steering torque',
            'color': '#2563eb',
            'freq': np.array([0.0, 1.0, 2.0]),
            'amp': np.array([0.0, 100.0, 0.0]),
            'time': np.linspace(0.0, 1.0, 32),
            'signal': np.zeros(32),
        }],
        xlim=(0.0, 2.0), amp_label='Amplitude', title='FFT',
        y_auto=False, y_min=0.0, y_max=100.0,
    )
    c.show()
    qapp.processEvents()
    c.set_remark_enabled(True)
    return c, c._plot_amp.vb


def _heatmap_canvas(qapp):
    c = PgHeatmapCanvas()
    c.resize(640, 480)
    c.plot_or_update_heatmap(
        matrix=np.arange(16, dtype=float).reshape(4, 4),
        x_extent=(0.0, 10.0), y_extent=(0.0, 8.0),
        amplitude_mode='amplitude', z_auto=True,
    )
    c.show()
    qapp.processEvents()
    c.set_remark_enabled(True)
    return c, c._plot.vb


@pytest.fixture(params=[
    pytest.param(_line_canvas, id='line'),
    pytest.param(_heatmap_canvas, id='heatmap'),
])
def hit_canvas(request, qapp):
    canvas, vb = request.param(qapp)
    yield canvas, vb
    canvas.deleteLater()


def _viewport_pos_of(canvas, vb, x, y):
    """Viewport-space QPoint for a data-space point on ``vb``."""
    return canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(x, y)))


def _place_remark(canvas, vb, x, y, color='#dc2626'):
    """Attach a remark directly, bypassing each canvas's differing add path."""
    remark = RemarkArtist().add(
        RemarkPoint(vb=vb, x=float(x), y=float(y), color=color, unit_x='s')
    )
    canvas._remarks.append(remark)
    return remark


def test_viewport_pos_to_scene_matches_the_view_mapping(hit_canvas):
    canvas, _vb = hit_canvas

    pos = QPoint(120, 90)

    assert canvas._viewport_pos_to_scene(pos) == canvas._glw.mapToScene(pos)


def test_viewport_pos_to_scene_swallows_a_bad_position(hit_canvas):
    canvas, _vb = hit_canvas

    assert canvas._viewport_pos_to_scene(object()) is None


def test_no_remarks_means_no_hit(hit_canvas):
    canvas, vb = hit_canvas
    canvas.clear_remarks()

    pos = _viewport_pos_of(canvas, vb, 1.0, 4.0)

    assert canvas._remark_item_at_viewport_pos(pos) is None


def test_click_on_the_remark_dot_hits_it(hit_canvas):
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    remark = _place_remark(canvas, vb, 1.0, 4.0)

    pos = _viewport_pos_of(canvas, vb, 1.0, 4.0)

    assert canvas._remark_item_at_viewport_pos(pos) is remark


def test_click_on_the_label_hits_it(hit_canvas):
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    remark = _place_remark(canvas, vb, 1.0, 4.0)
    label_pos = remark['text'].pos()

    pos = _viewport_pos_of(canvas, vb, label_pos.x(), label_pos.y())

    assert canvas._remark_item_at_viewport_pos(pos) is remark


def test_click_far_away_misses(hit_canvas):
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    _place_remark(canvas, vb, 1.0, 4.0)

    # Well outside the 12px label fallback radius and off every item.
    assert canvas._remark_item_at_viewport_pos(QPoint(2, 2)) is None


@pytest.mark.parametrize(
    'offset,expected_hit',
    [((0, 0), True), ((8, 8), True), ((30, 30), False)],
)
def test_label_anchor_fallback_radius(hit_canvas, monkeypatch, offset,
                                      expected_hit):
    """Stage two of the hit test, isolated.

    Stage one (scene item under the cursor) is disabled so the 12px
    label-anchor radius is what decides; sqrt(8^2+8^2)=11.3 is inside it and
    sqrt(30^2+30^2)=42.4 is not.
    """
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    remark = _place_remark(canvas, vb, 1.0, 4.0)
    label_pos = remark['text'].pos()
    anchor = canvas._glw.mapFromScene(
        vb.mapViewToScene(QPointF(label_pos.x(), label_pos.y())))
    monkeypatch.setattr(
        canvas._glw.scene(), 'items', lambda *_a, **_k: [])

    hit = canvas._remark_item_at_viewport_pos(
        QPoint(anchor.x() + offset[0], anchor.y() + offset[1]))

    assert (hit is remark) is expected_hit


def test_overlapping_remarks_resolve_to_the_topmost_scene_item(hit_canvas):
    """Two remarks stacked at one point: the scene's own stacking order
    decides, because stage one iterates scene items in the outer loop."""
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    lower = _place_remark(canvas, vb, 1.0, 4.0, color='#2563eb')
    upper = _place_remark(canvas, vb, 1.0, 4.0, color='#16a34a')
    pos = _viewport_pos_of(canvas, vb, 1.0, 4.0)

    hit = canvas._remark_item_at_viewport_pos(pos)

    assert hit in (lower, upper)
    owners = {
        id(it): r
        for r in (lower, upper)
        for it in (r['dot'], r['leader'], r['text'],
                   getattr(r['text'], 'textItem', None))
        if it is not None
    }
    items = canvas._glw.scene().items(canvas._glw.mapToScene(pos))
    first_owned = next(
        (owners[id(it)] for it in items if id(it) in owners), None)
    assert hit is first_owned


def test_hit_survives_a_remark_with_no_viewbox(hit_canvas):
    """The fallback loop skips malformed entries instead of raising."""
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    remark = _place_remark(canvas, vb, 1.0, 4.0)
    canvas._remarks.insert(0, {'vb': None, 'text': None})

    pos = _viewport_pos_of(canvas, vb, 1.0, 4.0)

    assert canvas._remark_item_at_viewport_pos(pos) is remark
    canvas._remarks.clear()


def test_unmappable_position_misses_without_raising(hit_canvas):
    canvas, vb = hit_canvas
    canvas.clear_remarks()
    _place_remark(canvas, vb, 1.0, 4.0)

    assert canvas._remark_item_at_viewport_pos(object()) is None


def test_quiet_label_capture_and_delete_button(qtbot, qapp):
    from PyQt5.QtTest import QTest
    from mf4_analyzer.ui.pg_canvas.remarks import quiet_capture

    view = pg.GraphicsLayoutWidget()
    qtbot.addWidget(view)
    view.resize(480, 300)
    plot = view.addPlot()
    view.show()
    qapp.processEvents()
    artist = RemarkArtist()
    mark = artist.add(RemarkPoint(plot.vb, .5, .5, name="转向扭矩"))
    text = mark["text"]
    text.enable_delete()
    removed = []
    text.delete_requested.connect(lambda: removed.append(1))
    ax, ay = artist.anchor(mark)
    artist.move_label(mark, ax + 40, ay - 50)
    qapp.processEvents()
    viewport = view.viewport()
    quiet = viewport.grab().toImage()
    center = view.mapFromScene(text.sceneBoundingRect().center())
    QTest.mouseMove(viewport, center)
    qapp.processEvents()
    assert text._hot and text._close.isVisible()
    assert viewport.grab().toImage() != quiet
    with quiet_capture():
        assert viewport.grab().toImage() == quiet
    target = view.mapFromScene(text._close.sceneBoundingRect().center())
    QTest.mouseMove(viewport, target)
    qapp.processEvents()
    assert text._close.isVisible()
    QTest.mouseClick(viewport, Qt.LeftButton, pos=target)
    assert removed == [1]
    artist.remove(mark)
    assert text._remark is None


@pytest.mark.parametrize("compact", [False, True])
def test_preview_layout_keeps_the_same_value_spans(compact, qapp):
    from mf4_analyzer.ui.pg_canvas.remarks import remark_layout
    point = RemarkPoint(None, .125, -52.1, unit_y="Nm", unit_x="s")
    layout = remark_layout(point, compact=compact)
    preview = remark_layout(point, compact=compact, name="转向扭矩", kind="峰")
    assert preview.height - preview.name_height == layout.height
    for base, ghost in zip(layout.spans, preview.spans[1:]):
        assert base[0] == ghost[0]
        assert base[1] == ghost[1] - preview.name_height
        assert base[2:] == ghost[2:]
    assert "−52.1" in format_remark_label(point)


@pytest.mark.parametrize("scale", [1, 2])
@pytest.mark.parametrize("compact", [False, True])
def test_preview_and_final_text_share_pixels_at_both_densities(qapp, scale, compact):
    from PyQt5.QtGui import QImage, QPainter
    from mf4_analyzer.ui.pg_canvas.remarks import remark_layout

    point = RemarkPoint(None, .125, -52.1, unit_y="Nm", unit_x="s")
    layout = remark_layout(point, compact=compact, name="转向扭矩")
    size = layout.width * scale, layout.height * scale

    def render(draw):
        image = QImage(*size, QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(scale)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            draw(painter, 0, 0)
        finally:
            painter.end()
        return np.frombuffer(image.constBits().asstring(image.sizeInBytes()),
                             dtype=np.uint8).reshape(size[1], size[0], 4).copy()

    preview = render(layout.paint_preview)
    assert np.any(preview[:15*scale])
    assert np.any(preview[15*scale:])
    assert np.array_equal(preview, render(layout.paint_preview))
    final = remark_layout(point, compact=compact)
    fixed = render(final.paint)[:final.height*scale, :final.width*scale]
    # The header changes the frame's top edge. Compare the glyphs inside it.
    value = preview[15*scale:, :final.width*scale]
    inside = np.s_[2*scale:-2*scale, 4*scale:-4*scale]
    assert np.array_equal(value[inside], fixed[inside])
    edge = fixed[0, fixed.shape[1] // 2]
    assert edge[3] > 0 and not np.array_equal(edge, fixed[2*scale, 2*scale])
    assert fixed[0, 0, 3] == 0


def test_fft_hover_uses_scene_order_and_visible_plot_only(qapp, qtbot, monkeypatch):
    c, vb = _line_canvas(qapp)
    qtbot.addWidget(c)
    c.set_remark_enabled(False)
    upper = _place_remark(c, vb, .8, 50)
    lower = _place_remark(c, vb, .8, 50)
    text = upper["text"]
    text.setZValue(lower["text"].zValue() + 1)
    qapp.processEvents()
    hover = c._curve_hover
    center = c._glw.mapFromScene(text.sceneBoundingRect().center())
    with monkeypatch.context() as m:
        m.setattr(c._glw.scene(), "items", lambda *_: pytest.fail("scene query on miss"))
        assert not hover._label_at(center - QPoint(100, 0))
    assert hover._label_at(center)
    assert hover._remark is upper
    assert c._glw.mapFromScene(vb.sceneBoundingRect()).boundingRect().contains(hover.action_rect)
    hover.hide()
    pos = c._plot_time.vb.sceneBoundingRect().center()
    text.setPos(vb.mapSceneToView(pos))
    assert not hover._label_at(c._glw.mapFromScene(text.sceneBoundingRect().center()))


def test_fft_keyboard_delete_needs_visible_keyboard_selection(qapp, qtbot):
    from PyQt5.QtTest import QSignalSpy

    c, vb = _line_canvas(qapp)
    qtbot.addWidget(c)
    c.set_remark_enabled(False)
    label = _place_remark(c, vb, .8, 50)["text"]
    requested = QSignalSpy(label.delete_requested)
    c.activateWindow()
    c._glw.setFocus()
    qapp.processEvents()
    center = c._glw.mapFromScene(label.sceneBoundingRect().center())
    qtbot.mouseClick(c._glw.viewport(), Qt.LeftButton, pos=center)
    qtbot.keyClick(c._glw, Qt.Key_Delete)
    assert len(requested) == 0
    label.clearFocus()
    label.setFocus(Qt.TabFocusReason)
    qtbot.keyClick(c._glw, Qt.Key_Backspace)
    assert len(requested) == 1
    label.setPos(vb.mapSceneToView(c._plot_time.vb.sceneBoundingRect().center()))
    qtbot.keyClick(c._glw, Qt.Key_Backspace)
    assert len(requested) == 1
    # A clipped label near the plot's edge must not leave a live cross inside.
    box = vb.sceneBoundingRect()
    label.setPos(vb.mapSceneToView(QPointF(box.right() + 2, box.center().y())))
    label.setFocus(Qt.TabFocusReason)
    assert not label._close.isVisible()
