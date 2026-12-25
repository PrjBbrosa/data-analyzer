"""UltraView's monochrome paths on the 20-unit grid of the approved prototype.

Use stroke coordinates for the outline and a second path for filled details.
No SVG parser, external resource or GUI object is needed at import time.
"""
from __future__ import annotations

from functools import lru_cache

from PyQt5.QtCore import QRectF
from PyQt5.QtGui import QPainterPath, QTransform


@lru_cache(maxsize=None)
def icon_paths(name: str) -> tuple[QPainterPath, QPainterPath]:
    """Return shared, read-only paths centered with a 15–16 unit ink span."""
    p = QPainterPath()
    fill = QPainterPath()

    def line(x, y, *points):
        p.moveTo(x, y)
        for i in range(0, len(points), 2):
            p.lineTo(points[i], points[i+1])

    def box(x, y, w, h, r):
        p.addRoundedRect(QRectF(x, y, w, h), r, r)

    def circle(x, y, r, *, solid=False):
        (fill if solid else p).addEllipse(QRectF(x-r, y-r, 2*r, 2*r))

    if name == "library":
        for y in (3.5, 11):
            box(3, y, 5.5, 5.5, 1.4)
            line(11.6, y+1.5, 17, y+1.5)
            line(11.6, y+4.1, 14.8, y+4.1)
    elif name == "layout":
        box(3, 3.5, 14, 13, 2)
        line(9.6, 3.5, 9.6, 16.5)
        line(9.6, 10, 17, 10)
    elif name == "free_grid":
        box(3, 3.5, 6, 7.5, 1.4)
        box(11.5, 3.5, 5.5, 4.5, 1.4)
        box(11.5, 10.5, 5.5, 6, 1.4)
        line(3.7, 14.2, 8.3, 14.2)
    elif name == "chevron_down":
        line(5.5, 7.8, 10, 12.3, 14.5, 7.8)
    elif name == "chevron_right":
        line(7.8, 5.5, 12.3, 10, 7.8, 14.5)
    elif name == "filter":
        line(3.5, 5.5, 16.5, 5.5)
        line(6, 10, 14, 10)
        line(8.4, 14.5, 11.6, 14.5)
    elif name == "pin":
        line(7.3, 3.5, 12.7, 3.5)
        line(8, 3.5, 8, 8.2, 5.7, 10.8, 5.7, 11.8, 14.3, 11.8, 14.3, 10.8, 12, 8.2, 12, 3.5)
        line(10, 11.8, 10, 16.8)
    elif name == "author_select":
        line(4.6, 4.2, 16, 8.7, 11, 10.7, 8.9, 15.7)
        p.closeSubpath()
    elif name == "author_sticky":
        line(5.2, 3.5, 14.8, 3.5)
        p.quadTo(16.5, 3.5, 16.5, 5.2)
        p.lineTo(16.5, 11.5)
        p.lineTo(11.5, 16.5)
        p.lineTo(5.2, 16.5)
        p.quadTo(3.5, 16.5, 3.5, 14.8)
        p.lineTo(3.5, 5.2)
        p.quadTo(3.5, 3.5, 5.2, 3.5)
        line(16.5, 11.5, 13.2, 11.5)
        p.quadTo(11.5, 11.5, 11.5, 13.2)
        p.lineTo(11.5, 16.5)
    elif name == "author_text":
        line(4.5, 6.3, 4.5, 4.5, 15.5, 4.5, 15.5, 6.3)
        line(10, 4.5, 10, 15.5)
        line(8, 15.5, 12, 15.5)
    elif name == "author_shapes":
        circle(7.2, 7.2, 3.9)
        line(13.6, 8.9, 15.3, 8.9)
        p.quadTo(17, 8.9, 17, 10.6)
        p.lineTo(17, 15.3)
        p.quadTo(17, 17, 15.3, 17)
        p.lineTo(10.6, 17)
        p.quadTo(8.9, 17, 8.9, 15.3)
        p.lineTo(8.9, 13.6)
    elif name == "author_connector":
        circle(4.8, 15.2, 1.7)
        line(6.5, 15.2, 8.2, 15.2)
        p.quadTo(10.2, 15.2, 10.2, 13.2)
        p.lineTo(10.2, 6.8)
        p.quadTo(10.2, 4.8, 12.2, 4.8)
        p.lineTo(16.4, 4.8)
        line(14, 2.4, 16.5, 4.8, 14, 7.2)
    elif name == "draw_pen":
        line(12.8, 4.2, 15.8, 7.2, 7.3, 15.7, 3.5, 16.5, 4.3, 12.7)
        p.closeSubpath()
        line(11, 6, 14, 9)
    elif name == "draw_highlighter":
        line(12.2, 3.4, 16.6, 7.8, 11.9, 12.4, 8.7, 12.4, 7.6, 11.3, 7.6, 8)
        p.closeSubpath()
        line(7.8, 12, 5, 14.6, 8.3, 14.6, 9.3, 13.6)
        line(4, 17, 16, 17)
    elif name == "draw_eraser":
        line(11.2, 3.9, 16.1, 8.8, 9.4, 15.5, 6.6, 15.5, 3.9, 12.8)
        p.quadTo(3, 11.95, 3.9, 11.1)
        p.closeSubpath()
        line(7.4, 7.7, 12.3, 12.6)
        line(9.4, 15.5, 16.4, 15.5)
    elif name == "draw_lasso":
        p.moveTo(5.2, 11.5)
        p.cubicTo(3.9, 10.8, 3, 9.7, 3, 8.4)
        p.cubicTo(3, 5.8, 6.1, 3.8, 10, 3.8)
        p.cubicTo(13.9, 3.8, 17, 5.8, 17, 8.4)
        p.cubicTo(17, 11, 13.9, 13, 10, 13)
        p.cubicTo(9.3, 13, 8.6, 12.9, 8, 12.8)
        circle(6.5, 12.4, 1.6)
        p.moveTo(6.6, 14)
        p.cubicTo(6.7, 15.3, 6, 16.3, 4.7, 16.8)
    elif name == "unplaced":
        line(3.5, 11.6, 3.5, 14.6)
        p.quadTo(3.5, 16.6, 5.5, 16.6)
        p.lineTo(14.5, 16.6)
        p.quadTo(16.5, 16.6, 16.5, 14.6)
        p.lineTo(16.5, 11.6)
        p.lineTo(13.2, 11.6)
        p.cubicTo(12, 11.6, 12.5, 13.7, 10, 13.7)
        p.cubicTo(7.5, 13.7, 8, 11.6, 6.8, 11.6)
        p.closeSubpath()
        line(10, 3.4, 10, 8.8)
        line(7.7, 6.6, 10, 8.9, 12.3, 6.6)
    elif name == "sync":
        p.moveTo(4, 8.8)
        p.cubicTo(5, 3.3, 12, 1.7, 15.3, 6.6)
        p.lineTo(16.5, 8.2)
        line(16.5, 4.4, 16.5, 8.2, 12.7, 8.2)
        p.addPath(QTransform(-1, 0, 0, -1, 20, 20).map(p))
    elif name == "display":
        line(3.5, 6.5, 10.3, 6.5)
        line(15, 6.5, 16.5, 6.5)
        line(3.5, 13.5, 5, 13.5)
        line(9.7, 13.5, 16.5, 13.5)
        circle(12.6, 6.5, 2.1)
        circle(7.4, 13.5, 2.1)
    elif name == "export":
        line(10, 12.4, 10, 3.6)
        line(6.9, 6.6, 10, 3.5, 13.1, 6.6)
        line(3.5, 12, 3.5, 14.6)
        p.quadTo(3.5, 16.6, 5.5, 16.6)
        p.lineTo(14.5, 16.6)
        p.quadTo(16.5, 16.6, 16.5, 14.6)
        p.lineTo(16.5, 12)
    elif name == "presentation":
        box(3, 3.8, 14, 9.6, 1.7)
        line(10, 13.4, 10, 16.4)
        line(7, 16.6, 13, 16.6)
        fill.moveTo(8.7, 6.5)
        fill.lineTo(8.7, 10.7)
        fill.lineTo(12.1, 8.6)
        fill.closeSubpath()
    elif name == "overview":
        box(3, 3.5, 14, 13, 2)
        box(9.2, 9.2, 5, 4.4, .9)
    elif name == "fit":
        for sx in (-1, 1):
            for sy in (-1, 1):
                line(10+6.5*sx, 10+3*sy, 10+6.5*sx, 10+4.8*sy)
                p.quadTo(10+6.5*sx, 10+6.5*sy, 10+4.8*sx, 10+6.5*sy)
                p.lineTo(10+3*sx, 10+6.5*sy)
    elif name == "fit_to_image":
        box(3, 4.5, 14, 11, 1.7)
        line(5.8, 9.6, 5.8, 7.3, 8.1, 7.3)
        line(14.2, 10.4, 14.2, 12.7, 11.9, 12.7)
    elif name in ("zoom_in", "zoom_out"):
        line(4.5, 10, 15.5, 10)
        if name == "zoom_in":
            line(10, 4.5, 10, 15.5)
    elif name == "reset_zoom":
        p.arcMoveTo(QRectF(3, 3, 14, 14), 135)
        p.arcTo(QRectF(3, 3, 14, 14), 135, -286)
        line(4.8, 2.5, 4.8, 6.2, 8.5, 6.2)
    elif name == "help":
        circle(10, 10, 6.8)
        p.moveTo(8.1, 8)
        p.cubicTo(8.6, 5.6, 11.9, 6, 11.9, 8.5)
        p.cubicTo(11.9, 9.8, 10, 10.1, 10, 11.3)
        circle(10, 13.6, .9, solid=True)
    elif name == "copy":
        line(13, 7, 13, 5.2)
        p.quadTo(13, 3.5, 11.3, 3.5)
        p.lineTo(5.2, 3.5)
        p.quadTo(3.5, 3.5, 3.5, 5.2)
        p.lineTo(3.5, 11.3)
        p.quadTo(3.5, 13, 5.2, 13)
        p.lineTo(7, 13)
        box(7, 7, 9.5, 9.5, 1.7)
    elif name == "open_source":
        line(8.6, 4.5, 5.4, 4.5)
        p.quadTo(3.5, 4.5, 3.5, 6.4)
        p.lineTo(3.5, 14.6)
        p.quadTo(3.5, 16.5, 5.4, 16.5)
        p.lineTo(13.6, 16.5)
        p.quadTo(15.5, 16.5, 15.5, 14.6)
        p.lineTo(15.5, 11.4)
        line(12, 3.5, 16.5, 3.5, 16.5, 8)
        line(16.2, 3.8, 9.6, 10.4)
    elif name == "remove_from_board":
        line(5.5, 5.5, 14.5, 14.5)
        line(14.5, 5.5, 5.5, 14.5)
    elif name == "trash":
        line(3.8, 5.8, 16.2, 5.8)
        line(8, 5.6, 8, 4.3)
        p.quadTo(8, 3.5, 8.8, 3.5)
        p.lineTo(11.2, 3.5)
        p.quadTo(12, 3.5, 12, 4.3)
        p.lineTo(12, 5.6)
        line(5.3, 5.8, 6, 14.9)
        p.quadTo(6.2, 16.5, 7.7, 16.5)
        p.lineTo(12.3, 16.5)
        p.quadTo(13.8, 16.5, 14, 14.9)
        p.lineTo(14.7, 5.8)
    elif name == "more":
        for x in (4.8, 10, 15.2):
            circle(x, 10, 1.35, solid=True)
    elif name == "stack":
        line(10, 3.5, 16.8, 6.9, 10, 10.3, 3.2, 6.9)
        p.closeSubpath()
        for y in (10.2, 13.3):
            line(3.6, y, 10, y+3.2, 16.4, y)
    elif name in ("lock", "unlock"):
        box(4.5, 9, 11, 7.5, 1.7)
        line(7, 9, 7, 6.6)
        p.arcTo(QRectF(7, 3.6, 6, 6), 180, -180 if name == "lock" else -160)
        if name == "lock":
            p.lineTo(13, 9)
    elif name == "alert":
        circle(10, 10, 6.8)
        line(10, 6.6, 10, 10.6)
        circle(10, 13.2, 0.9, solid=True)
    elif name == "focus":
        line(11.8, 3.5, 16.5, 3.5, 16.5, 8.2)
        line(16.3, 3.7, 11.4, 8.6)
        line(8.2, 16.5, 3.5, 16.5, 3.5, 11.8)
        line(3.7, 16.3, 8.6, 11.4)
    elif name in ("align_left", "align_center", "align_right"):
        for y, w in ((5.5, 13), (10, 8), (14.5, 10.5)):
            x = {"align_left": 3.5, "align_center": 10-w/2, "align_right": 16.5-w}[name]
            line(x, y, x+w, y)
    elif name in ("align_top", "align_middle", "align_bottom"):
        y = {"align_top": 3.5, "align_middle": 10, "align_bottom": 16.5}[name]
        line(3.5, y, 16.5, y)
        for x, h in ((5, 10), (11.4, 6)):
            top = {"align_top": 6, "align_middle": 10-h/2, "align_bottom": 14-h}[name]
            box(x, top, 3.6, h, 1)
    elif name in ("distribute_h", "distribute_v"):
        line(3.5, 4, 3.5, 16)
        line(16.5, 4, 16.5, 16)
        box(7.6, 6, 4.8, 8, 1)
        if name == "distribute_v":
            p = QTransform().rotate(90).map(p)
    elif name == "list_style":
        for y in (5, 10, 15):
            circle(4.5, y, .3)
            line(8, y, 16.5, y)
    elif name == "link":
        p.moveTo(8.4, 7)
        p.cubicTo(7, 2, 15, 1.5, 14, 7)
        p.lineTo(14, 10)
        p.cubicTo(14, 13, 10, 13, 10, 10)
        p.addPath(QTransform(-1, 0, 0, -1, 22.4, 20).map(p))
        p = QTransform().rotate(45).map(p)
    elif name == "label":
        line(3, 10, 3, 3, 10, 3, 17, 10, 10, 17)
        p.closeSubpath()
        circle(6.7, 6.7, 1)
    elif name == "route":
        line(3, 16, 10, 16, 10, 4, 17, 4)
    elif name in ("start_head", "end_head"):
        line(3, 10, 17, 10)
        line(7, 6, 3, 10, 7, 14)
        if name == "end_head":
            p = QTransform().scale(-1, 1).map(p)
    elif name == "corner":
        line(3.5, 3.5, 10, 3.5)
        p.quadTo(16.5, 3.5, 16.5, 10)
        p.lineTo(16.5, 16.5)
    elif name == "bold":
        for y, w in ((4, 4.6), (10, 5.4)):
            line(6, y, 6+w, y)
            p.arcTo(QRectF(3+w, y, 6, 6), 90, -180)
            p.lineTo(6, y+6)
            p.closeSubpath()
    elif name == "italic":
        line(8.5, 4, 13.5, 4)
        line(6.5, 16, 11.5, 16)
        line(11.4, 4, 8.6, 16)
    elif name == "underline":
        line(5.8, 3.8, 5.8, 9.2)
        p.arcTo(QRectF(5.8, 5, 8.4, 8.4), 180, 180)
        p.lineTo(14.2, 3.8)
        line(5, 16.6, 15, 16.6)
    elif name == "time":
        p.moveTo(2.8, 10)
        p.cubicTo(4.4, 10, 4.5, 4.6, 6.4, 4.6)
        p.cubicTo(8.3, 4.6, 8.6, 15.4, 10.4, 15.4)
        p.cubicTo(12.2, 15.4, 12.2, 7, 14, 7)
        p.cubicTo(15.8, 7, 15.5, 10, 17.2, 10)
    elif name == "fft":
        line(3, 16, 17, 16)
        for x, y in ((5, 12), (7.8, 4.5), (10.6, 9), (13.4, 10.6), (16, 13.4)):
            line(x, 16, x, y)
    elif name == "fft_time":
        box(3, 3.5, 14, 13, 2)
        p.moveTo(3.4, 12.8)
        p.cubicTo(6.4, 11.8, 7.4, 7.4, 10.4, 7.4)
        p.cubicTo(13.4, 7.4, 14, 9, 16.6, 8.6)
        p.moveTo(3.6, 15)
        p.cubicTo(7.2, 14.6, 9, 11.4, 11.8, 11.4)
        p.cubicTo(13.8, 11.4, 14.8, 12, 16.6, 11.8)
    elif name == "order":
        line(3.5, 3.5, 3.5, 16.5, 16.5, 16.5)
        line(6, 14, 16, 11.5)
        line(6, 12.5, 15.6, 7)
        line(6, 11, 13.4, 4.2)
    elif name == "frf":
        line(3, 6.5, 7.6, 6.5)
        p.cubicTo(9.6, 6.5, 9.8, 3.7, 11, 3.7)
        p.cubicTo(12.5, 3.7, 12.6, 9.1, 17, 9.1)
        line(3, 12.2, 8.4, 12.2)
        p.cubicTo(11, 12.2, 10.8, 16.5, 17, 16.5)
    else:
        raise KeyError(name)

    # Normalize geometry before painting: applying the transform on the
    # painter itself would make small motifs use thicker strokes.
    bounds = p.boundingRect().united(fill.boundingRect())
    span = 15.5 if p.isEmpty() else 14.0
    scale = span / max(bounds.width(), bounds.height())
    transform = QTransform().translate(10, 10).scale(scale, scale)
    transform.translate(-bounds.center().x(), -bounds.center().y())
    return transform.map(p), transform.map(fill)
