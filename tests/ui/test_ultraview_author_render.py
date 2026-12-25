"""Deterministic QImage contracts for UltraView author-object rendering."""
from __future__ import annotations

import numpy as np
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QImage, QPainter
from PyQt5.QtWidgets import QApplication, QWidget

from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import board_point_to_pixels
from mf4_analyzer.ui.chart_stack.ultraview.author_render import draw_author_objects
from mf4_analyzer.ui.chart_stack.ultraview.author_widgets import BoardTextEditor, StickyNoteWidget
from mf4_analyzer.ui.chart_stack.ultraview.free_grid import GridMetrics
from mf4_analyzer.ui.chart_stack.ultraview.viewport import scale_grid_metrics
from mf4_analyzer.ui.ultraview_state import (
    BoardBox,
    BoardPoint,
    ConnectorEndpoint,
    ConnectorObject,
    ShapeObject,
    StickyObject,
    StrokeObject,
    TextObject,
)


def _metrics() -> GridMetrics:
    return GridMetrics(
        board_width=640,
        board_height=420,
        column_width=120,
        row_height=88,
        gutter=16,
        padding=20,
        resolution=2,
    )


def _render(objects, *, origin=(-3.0, -2.0), theme="light") -> tuple[QImage, GridMetrics]:
    image = QImage(720, 480, QImage.Format_ARGB32)
    image.fill(QColor(255, 255, 255, 0))
    painter = QPainter(image)
    try:
        draw_author_objects(
            painter,
            objects,
            _metrics(),
            origin_offset=origin,
            theme=theme,
        )
    finally:
        painter.end()
    return image, _metrics()


def test_render_preserves_author_z_order_and_signed_origin_mapping(qapp):
    sticky = StickyObject(
        "sticky", "sticky", box=BoardBox(-2.0, 1.0, 3.0, 2.0), palette="yellow"
    )
    shape = ShapeObject(
        "shape", "shape", box=BoardBox(-1.5, 1.25, 2.0, 1.5),
        shape="rectangle", fill_palette="green", stroke_palette="green",
    )
    image, metrics = _render((sticky, shape))

    mapped = board_point_to_pixels((-1.0, 1.75), metrics, origin_offset=(-3.0, -2.0))
    assert mapped is not None
    color = image.pixelColor(round(mapped[0]), round(mapped[1]))
    # The later green rectangle is above the earlier yellow Sticky.  Its pixel
    # position additionally proves that a negative board coordinate was rebased
    # through the supplied signed origin rather than clamped to zero.
    assert color.green() > color.red()
    assert color.alpha() == 255


def test_highlighter_retains_contract_alpha_in_transparent_qimage(qapp):
    stroke = StrokeObject(
        "highlight", "stroke",
        points=(BoardPoint(0.0, 0.0), BoardPoint(4.0, 0.0)),
        tool="highlighter", palette="blue", width_px_100=8,
    )
    image, metrics = _render((stroke,), origin=(-1.0, -1.0))
    midpoint = board_point_to_pixels((2.0, 0.0), metrics, origin_offset=(-1.0, -1.0))
    assert midpoint is not None
    color = image.pixelColor(round(midpoint[0]), round(midpoint[1]))
    assert color.blue() > color.red()
    assert 75 <= color.alpha() <= 95


def test_cjk_text_and_all_author_primitives_leave_deterministic_ink(qapp):
    objects = (
        TextObject(
            "text", "text", box=BoardBox(-2.5, -1.5, 3.5, 1.5), text="中文标注 ABC",
            font_size=18, text_palette="ink", fill_palette="gray",
        ),
        ShapeObject(
            "diamond", "shape", box=BoardBox(1.0, -1.0, 2.0, 1.5), shape="rhombus",
            fill_palette="cyan", text="形状", stroke_palette="blue",
        ),
        ConnectorObject(
            "elbow", "connector",
            start=ConnectorEndpoint(BoardPoint(-1.0, 2.0)),
            end=ConnectorEndpoint(BoardPoint(3.0, 4.0)),
            route="elbow", elbow_bias=0.5, start_head="arrow", end_head="arrow",
            stroke_palette="red", stroke_width=3,
        ),
    )
    image, _metrics_value = _render(objects)

    dark_ink = 0
    red_ink = 0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha() and max(color.red(), color.green(), color.blue()) < 100:
                dark_ink += 1
            if color.alpha() and color.red() > color.green() + 35 and color.red() > color.blue() + 35:
                red_ink += 1
    assert dark_ink > 20  # CJK text / shape label is actually painted.
    assert red_ink > 20   # Elbow route plus both arrowheads are actually painted.


def test_unknown_or_empty_objects_do_not_break_a_valid_painter(qapp):
    image, _metrics_value = _render((object(),))
    assert image.isNull() is False
    assert image.pixelColor(0, 0).alpha() == 0


def test_graphite_filled_labels_use_the_same_ink_and_fill(qapp):
    from mf4_analyzer.ui.chart_stack.ultraview.author_style import (
        contrast_ratio, fill_colors, ink_color,
    )

    box = BoardBox(0, 0, 5, 3)
    ink = ink_color("ink", "dark")
    fill = fill_colors("yellow", "dark")[0]
    assert contrast_ratio(ink, fill) >= 4.5
    for item in (
        TextObject("text", "text", box=box, text="文字", fill_palette="yellow"),
        ShapeObject("shape", "shape", box=box, text="文字", fill_palette="yellow"),
    ):
        image, _ = _render([item], theme="dark")
        pixels = image.convertToFormat(QImage.Format_RGBA8888)
        data = pixels.constBits().asstring(pixels.sizeInBytes())
        assert data.count(bytes((*fill, 255))) > 100
        assert data.count(bytes((*ink, 255))) > 4


def test_sticky_editor_and_paint_layer_share_paper_color_and_short_corner(qtbot):
    from mf4_analyzer.ui.chart_stack.ultraview.author_style import sticky_colors

    host = QWidget()
    qtbot.addWidget(host)
    host.show()
    editor = StickyNoteWidget(host)
    note = StickyObject("note", "sticky", box=BoardBox(0, 0, 3, 2), palette="yellow")
    metrics = _metrics()
    for theme in ("light", "dark"):
        editor.apply_object(note, metrics, theme=theme)
        paper = QColor(*sticky_colors("yellow", theme)[0])
        rendered = QImage(640, 420, QImage.Format_ARGB32)
        rendered.fill(Qt.transparent)
        painter = QPainter(rendered)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            draw_author_objects(painter, [note], metrics, theme=theme)
        finally:
            painter.end()
        live = QImage(editor.size(), QImage.Format_ARGB32)
        live.fill(Qt.transparent)
        painter = QPainter(live)
        try:
            editor.render(painter, flags=QWidget.DrawChildren)
        finally:
            painter.end()
        for surface in (rendered.copy(editor.geometry()), live):
            assert surface.pixelColor(6, 6) == paper
            assert surface.pixelColor(0, 0).alpha() < 200
            assert surface.pixelColor(3, 0).alpha() >= 240

_ZOOMS = (0.4, 0.5, 0.75, 1.0, 2.0)
_SHORT_BOX = BoardBox(0, 0, 3, 0.7)
_LABELS = (
    TextObject("text", "text", box=_SHORT_BOX, text="HgM", fill_palette="yellow"),
    StickyObject("fixed", "sticky", box=_SHORT_BOX, text="HgM", font_size=14),
    StickyObject("auto", "sticky", box=BoardBox(0, 0, 3, 3), text="HgM"),
    StickyObject("small", "sticky", box=_SHORT_BOX, text="HgM"),
    StickyObject("medium", "sticky", box=BoardBox(0, 0, 3, 1.5), text="HgM"),
    ShapeObject("shape", "shape", box=_SHORT_BOX, text="HgM", stroke_palette="red"),
    ConnectorObject("line", "connector", text="HgM", stroke_palette="red",
                    end=ConnectorEndpoint(BoardPoint(2, 1))),
)


def _ink_bounds(item, metrics, widget=None):
    # Dark text on pale paper, with coloured outlines and connector strokes.
    image = QImage(520, 390, QImage.Format_RGBA8888)
    image.fill(Qt.white)
    painter = QPainter(image)
    try:
        if widget is None:
            draw_author_objects(painter, [item], metrics, theme="light")
        else:
            painter.translate(widget.pos())
            widget.render(painter, flags=QWidget.DrawChildren)
    finally:
        painter.end()
    rgba = np.frombuffer(image.constBits().asstring(image.sizeInBytes()), np.uint8)
    rgb = rgba.reshape(image.height(), image.width(), 4)[:, :, :3]
    y, x = np.nonzero(rgb.max(axis=2) < 150)
    assert x.size, (item.object_id, metrics.scale)
    return x.min(), y.min(), x.max() - x.min() + 1, y.max() - y.min() + 1


@pytest.mark.parametrize("item", _LABELS, ids=lambda item: item.object_id)
def test_label_ink_tracks_zoom_without_clipping(qapp, item):
    base = _ink_bounds(item, _metrics())
    for zoom in _ZOOMS:
        metrics = scale_grid_metrics(_metrics(), zoom)
        bounds = _ink_bounds(item, metrics)
        # Integer QFont pixel sizes plus glyph hinting cost up to two pixels.
        assert bounds == pytest.approx(tuple(v * zoom for v in base), abs=2)
        if not isinstance(item, ConnectorObject):
            bottom = board_point_to_pixels((0, item.box.height), metrics)[1]
            assert bounds[1] + bounds[3] < bottom


@pytest.mark.parametrize("item", _LABELS[:-1], ids=lambda item: item.object_id)
def test_live_editor_ink_matches_committed_label_after_zoom(qtbot, item):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(520, 390)
    host.show()
    if isinstance(item, StickyObject):
        widget = StickyNoteWidget(host)
        widget.apply_object(item, _metrics(), theme="light")
        editor = widget.editor()
    else:
        widget = editor = BoardTextEditor(host)
        style = (item if isinstance(item, TextObject) else
                 TextObject(item.object_id, "text", box=item.box, **item.text_style.to_dict()))
        widget.begin_edit(object_id=item.object_id, text=item.text, box=item.box,
                          metrics=_metrics(), style=style, theme="light")
    # The three auto notes exercise both clamps and a 78 px tall note at 1×.
    base_px = {"auto": 22, "small": 10, "medium": 78 * 0.19}.get(item.object_id, 14)
    editor.setCursorWidth(0)
    for zoom in _ZOOMS:
        metrics = scale_grid_metrics(_metrics(), zoom)
        widget.update_board_geometry(metrics)
        QApplication.processEvents()
        assert editor.font().pixelSize() == round(base_px * zoom)
        actual = _ink_bounds(item, metrics, widget)
        expected = _ink_bounds(item, metrics)
        assert actual[:2] == pytest.approx(expected[:2], abs=1), (zoom, actual, expected)
        assert abs(actual[3] - expected[3]) <= 1
        assert abs(actual[2] - expected[2]) <= 2


@pytest.mark.parametrize("route, style, width, start, end", [
    ("straight", "solid", 136, "arrow", "none"),
    ("straight", "solid", 136, "none", "arrow"),
    ("straight", "solid", 136, "arrow", "arrow"),
    ("straight", "dashed", 136, "arrow", "arrow"),
    ("elbow", "solid", 136, "arrow", "arrow"),
    ("elbow", "dashed", 136, "arrow", "arrow"),
    ("straight", "solid", 8, "arrow", "arrow"),
])
def test_connector_stroke_stops_at_arrow_bases(qapp, route, style, width, start, end):
    pitch_x, _ = _metrics().exact_pitch()
    item = ConnectorObject(
        "arrows", "connector", start=ConnectorEndpoint(BoardPoint(0, 0)),
        end=ConnectorEndpoint(BoardPoint(width / pitch_x, 1 if route == "elbow" else 0)),
        route=route, line_style=style, stroke_width=4, start_head=start, end_head=end,
    )
    image, metrics = _render([item], origin=(0, 0))
    x0, y0 = board_point_to_pixels((0, 0), metrics)
    x1, y1 = board_point_to_pixels((item.end.point.x, item.end.point.y), metrics)
    alpha = image.convertToFormat(QImage.Format_RGBA8888)
    pixels = np.frombuffer(alpha.constBits().asstring(alpha.sizeInBytes()), np.uint8)
    mask = pixels.reshape(image.height(), image.width(), 4)[:, :, 3] > 0
    # The tips narrow to a point, even if both heads share a very short shaft.
    if start == "arrow":
        assert not mask[:, :int(x0)].any()
        assert mask[:, int(x0) + 1].sum() < item.stroke_width
        assert mask[int(y0), int(x0) + 2]
    else:
        assert mask[int(y0), int(x0) - 1]  # Keep the open end round.
    if end == "arrow":
        assert not mask[:, int(x1):].any()
        assert mask[:, int(x1) - 2].sum() < item.stroke_width
        assert mask[int(y1), int(x1) - 3]
    else:
        assert mask[int(y1), int(x1)]
    if route == "elbow":
        body = mask[int(y0):int(y1), int((x0 + x1) / 2)]
    else:
        body = mask[int(y0), int(x0) + 2:int(x1) - 2]
    assert body.any() and body.all() == (style == "solid")
