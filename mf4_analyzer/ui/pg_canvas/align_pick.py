"""Viewport input and transient marks for time alignment. No View state here."""

from dataclasses import dataclass
from math import hypot

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from ...signal.envelope import build_envelope
from ...ui_kit.themes.active import PLOT_COLORS, page_accent_colors
from ..data_color import display_data_color
from ..widgets.step_marks import BADGE, paint_badge
from .hover_sampling import _time_curves, pick_sample


@dataclass(frozen=True)
class AlignPoint:
    source: tuple[str, str]
    x: float
    y: float
    interval: float | None
    pos: QPointF
    key: str
    color: str


@dataclass
class _Ghost:
    xs: np.ndarray
    ys: np.ndarray
    ordered: bool
    bounds: tuple | None = None
    path: object = None


class AlignPick(QWidget):
    """Mouse-transparent sibling of the plot, excluded from chart captures."""

    picked = pyqtSignal(object)
    hovered = pyqtSignal(object)

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.active = False
        self._ghosts = {}
        self._intervals = {}
        self._press = None
        self._dragging = False
        self._first = self._preview = self._allowed = self._mark = None
        self._prompt = self._text = ""
        self.hide()
        canvas.chart_rebuilt.connect(self.sync_geometry)
        canvas.xrange_moving.connect(self._moved)
        canvas.visible_range_changed.connect(self._moved)
        canvas.subplot_anchor_changed.connect(self._moved)

    def visible_fids(self):
        return tuple(dict.fromkeys(
            curve.source[0] for curve in _time_curves(self.parentWidget(), None, alignment=True)
        ))

    def _interval(self, key):
        canvas = self.parentWidget()
        xs, ys, _, _ = canvas.channel_data[key]
        source = canvas._companion_source.get(key, key)
        mask = canvas._cursor._measured_rows_for(source, ys)
        token = (id(xs), id(mask))
        if token not in self._intervals:
            values = xs if mask is None else xs[mask]
            steps = np.diff(np.asarray(values, dtype=float))
            steps = steps[np.isfinite(steps) & (steps > 0)]
            self._intervals[token] = float(np.median(steps)) if steps.size else None
        return self._intervals[token]

    def intervals(self):
        """Step of each file's first drawn curve. A lone sample supplies no step."""
        result = {}
        for curve in _time_curves(self.parentWidget(), None, alignment=True):
            if curve.source[0] not in result:
                result[curve.source[0]] = self._interval(curve.key[0])
        return result

    def colors(self):
        """Color of each file's first drawn curve, as the panel's dots show it."""
        result = {}
        for curve in _time_curves(self.parentWidget(), None, alignment=True):
            result.setdefault(curve.source[0], curve.color)
        return result

    def begin(self, prompt, allowed_fids=None, first=None, *, mark=None):
        """Wait for a point. ``mark`` keeps the instant that was just aligned."""
        canvas = self.parentWidget()
        canvas._curve_hover.cancel()
        canvas._cursor.cancel_pending_hover()
        self.active = True
        self._prompt = prompt
        self._allowed = None if allowed_fids is None else frozenset(allowed_fids)
        self._first, self._preview, self._mark = first, None, mark
        self.sync_geometry()
        self.show()
        self.raise_()

    def before_replot(self):
        # A plot rebuild retires all ViewBoxes. Only numeric marks, composite
        # curve identities and the initial source arrays survive that boundary.
        self._stop_drag()
        self._intervals.clear()
        self._preview = None

    def end(self):
        self.active = False
        self.before_replot()
        self._first = self._allowed = self._mark = None
        self._prompt = self._text = ""
        self._ghosts.clear()
        self.hide()

    def sync_geometry(self):
        if not self.active:
            return
        c = self.parentWidget()
        vp = c._glw.viewport()
        self.setGeometry(vp.rect().translated(vp.mapTo(c, QPoint())))
        self.update()

    def set_preview(self, sample, text=""):
        self._preview, self._text = sample, text
        self.update()

    def remember_ghost(self, fids):
        for curve in _time_curves(self.parentWidget(), None, alignment=True):
            key = curve.key[0]
            if curve.source[0] in fids and key not in self._ghosts:
                self._ghosts[key] = _Ghost(curve.xs, curve.ys, curve.ordered)

    def _pick(self, pos):
        sample = pick_sample(self.parentWidget(), pos, fft=False, radius=34,
                             alignment=True, allowed_fids=self._allowed)
        if sample is None:
            return None
        key = sample.key[0]
        return AlignPoint(sample.source, sample.x, sample.y, self._interval(key),
                          sample.pos, key, sample.color)

    def _moved(self, *_args):
        if self.active:
            self._preview = None
            self.update()

    def _body(self, pos):
        canvas = self.parentWidget()
        host = canvas.subplot_cursor_host_rect()
        if host is None or host.contains(pos):
            return canvas._axis_handle_at_scene_pos(canvas._glw.mapToScene(pos))

    def zoom(self, event):
        handle = self._body(event.pos())
        if handle is None:
            return False
        c = self.parentWidget()
        scene = c._glw.mapToScene(event.pos())
        vb = handle.view_box
        c._handle_wheel_dispatch(
            delta=event.angleDelta().y() or event.pixelDelta().y(),
            modifiers=Qt.ControlModifier, x_pos=vb.mapSceneToView(scene).x(),
            y_pos=0., view_box=vb, scene_pos=scene, axis=0,
        )
        event.accept()
        return True

    def _stop_drag(self):
        self._press = None
        if self._dragging:
            self._dragging = False
            self.parentWidget().end_x_drag()

    def handle_event(self, event):
        kind = event.type()
        if kind in (QEvent.Hide, QEvent.WindowDeactivate, QEvent.UngrabMouse):
            self._stop_drag()
        if kind == QEvent.Leave:
            self.hovered.emit(None)
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                        QEvent.MouseMove, QEvent.MouseButtonDblClick):
            return False
        if kind == QEvent.MouseButtonDblClick:
            self._stop_drag()
            return True
        c = self.parentWidget()
        if kind == QEvent.MouseButtonPress:
            self._stop_drag()
            if event.button() == Qt.LeftButton:
                handle = self._body(event.pos())
                if handle is not None:
                    tr = handle.view_box.childGroup.deviceTransform(c._glw.viewportTransform())
                    if tr.m11():
                        self._press = event.pos(), handle.get_xlim(), tr.m11()
            return True
        if self._press is None:
            if kind == QEvent.MouseMove and not event.buttons():
                self.hovered.emit(self._pick(event.pos()))
            return True
        pos, (lo, hi), scale = self._press
        delta = event.pos() - pos
        if self._dragging or hypot(delta.x(), delta.y()) > 4:
            if not self._dragging:
                self._dragging = True
                self.hovered.emit(None)
                c.begin_x_drag()
            dx = delta.x() / scale
            c.drag_x_to(lo - dx, hi - dx)
        if kind == QEvent.MouseButtonRelease:
            sample = None if self._dragging else self._pick(pos)
            self._stop_drag()
            if sample is not None:
                self.picked.emit(sample)
        return True

    def _point(self, sample):
        if sample is None:
            return None
        c = self.parentWidget()
        pair = c._channel_lines.get(sample.key)
        if pair is None:
            return None
        vb = pair[0].view_box
        if sip.isdeleted(vb) or not pair[1].plot_data_item.isVisible():
            return None
        scene = vb.mapViewToScene(QPointF(sample.x, sample.y))
        return c._glw.viewportTransform().map(scene)

    def _paint_ghosts(self, painter, canvas):
        for key, ghost in self._ghosts.items():
            pair = canvas._channel_lines.get(key)
            if not pair or not pair[1].plot_data_item.isVisible():
                continue
            vb = pair[0].view_box
            rect = canvas._glw.viewportTransform().mapRect(vb.sceneBoundingRect())
            if not rect.intersects(QRectF(self.rect())):
                continue
            xlim = tuple(vb.viewRange()[0])
            width = max(1, round(rect.width()))
            if (ghost.path is None or (not canvas._refresh_pending
                                      and ghost.bounds != (xlim, width))):
                x, y = build_envelope(ghost.xs, ghost.ys, xlim=xlim, pixel_width=width,
                                      is_monotonic=ghost.ordered)
                ghost.path = canvas._build_painter_path(x, y)
                ghost.bounds = xlim, width
            painter.save()
            painter.setClipRect(rect, Qt.IntersectClip)
            color = QColor(display_data_color(canvas.channel_data[key][2]))
            color.setAlphaF(.22)
            painter.setPen(QPen(color, 1.))
            painter.drawPath(vb.childGroup.deviceTransform(canvas._glw.viewportTransform()).map(ghost.path))
            painter.restore()

    def _label(self, painter, text, accent, fill, ink, pos=None, *, avoid=(), badge=None):
        if not text:
            return
        fm = painter.fontMetrics()
        lead = BADGE + 13 if badge else 10
        pad = 13 if badge else 10
        text = fm.elidedText(text, Qt.ElideMiddle, max(0, self.width() - 16 - lead - pad))
        w, h = fm.horizontalAdvance(text) + lead + pad, 28 if badge else fm.height() + 8
        x = (self.width() - w) / 2 if pos is None else pos.x() + 10
        y = 12 if pos is None else max(46, pos.y() - h - 8)
        box = QRectF(max(4, min(x, self.width() - w - 4)), min(y, self.height() - h - 4), w, h)
        # A peak near the top of the first subplot can sit directly under
        # the centred prompt. Leave both picked sample rings visible.
        for point in sorted((point for point in avoid if point is not None), key=QPointF.y):
            if box.adjusted(-7, -7, 7, 7).contains(point):
                box.moveTop(point.y() + 9)
        r = h / 2 if pos is None else 5
        painter.setBrush(fill)
        painter.setPen(accent)
        painter.drawRoundedRect(box, r, r)
        if badge:
            circle = QRectF(box.left() + 5, box.center().y() - BADGE / 2, BADGE, BADGE)
            paint_badge(painter, circle, badge, edge=ink, ink=accent, fill=ink)
        painter.setPen(ink)
        painter.drawText(box.adjusted(lead, 0, -pad, 0), Qt.AlignCenter, text)

    def paintEvent(self, event):
        if not self.active:
            return
        c = self.parentWidget()
        painter = QPainter(self)
        # Clip the cross-row guide to the data region, including on a
        # non-scrolling page whose tick labels live inside the viewport.
        bounds = QRectF(c.subplot_cursor_host_rect() or self.rect())
        if c.axes_list:
            frames = c.axes_list[0].view_box.sceneBoundingRect().united(
                c.axes_list[-1].view_box.sceneBoundingRect()
            )
            bounds = bounds.intersected(c._glw.viewportTransform().mapRect(frames))
        painter.setClipRect(bounds)
        self._paint_ghosts(painter, c)
        painter.setRenderHint(QPainter.Antialiasing)
        accent = QColor(page_accent_colors("time").ink)
        paper = QColor(PLOT_COLORS["PLOT_BG"])
        first, second = self._point(self._first), self._point(self._preview)
        if self._mark is not None and c.axes_list:
            scene = c.axes_list[0].view_box.mapViewToScene(QPointF(self._mark, 0.))
            x = c._glw.viewportTransform().map(scene).x()
            painter.setPen(QPen(accent, 1., Qt.DashLine))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        if first is not None:
            painter.setPen(QPen(accent, 1.))
            painter.drawLine(QPointF(first.x(), 0), QPointF(first.x(), self.height()))
            if second is not None:
                painter.setPen(QPen(accent, 1., Qt.DashLine))
                corner = QPointF(second.x(), first.y())
                painter.drawLine(first, corner)
                painter.drawLine(corner, second)
        for sample, pos in ((self._first, first), (self._preview, second)):
            if pos is not None:
                painter.setBrush(paper)
                painter.setPen(QPen(QColor(display_data_color(sample.color)), 2.2))
                painter.drawEllipse(pos, 5., 5.)
        painter.setClipping(False)
        if second is not None:
            self._label(painter, self._text, accent, paper, QColor(PLOT_COLORS["PLOT_READOUT_TEXT"]), second)
        self._label(painter, self._prompt, accent, accent, paper, avoid=(first, second),
                    badge="1" if self._first is None else "2")
