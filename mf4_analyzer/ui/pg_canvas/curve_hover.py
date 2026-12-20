"""Transient point readout. The viewport keeps all input except explicit actions."""
from __future__ import annotations

from html import escape
from math import ceil
from time import monotonic, perf_counter

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QApplication, QToolTip, QWidget

from ...ui_kit.themes.active import PLOT_COLORS
from ..data_color import display_data_color
from . import remarks
from .hover_sampling import commit_sample, pick_sample
from .remark_placement import Placement, place_label
from .remark_scene import scene_geometry


_DWELL = 180
_FRAME = 33
_LAYOUT_BUDGET = .008
_PREVIEW_LIMIT = .016
_DRIFT = 4
_SWITCH = 100
_LEAVE = 160
_CANCEL_EVENTS = (QEvent.Hide, QEvent.FocusOut, QEvent.WindowDeactivate, QEvent.Leave,
                  QEvent.DragEnter, QEvent.Resize, QEvent.Wheel, QEvent.Gesture,
                  QEvent.NativeGesture, QEvent.ContextMenu, QEvent.TouchBegin)
_PRESS = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)


def _towards_readout(start, pos, body):
    """Can pos lie between start and ANY point in body, with 3 px of jitter?"""
    # For each dimension, constrain the fraction t of the way from start
    # to the box: t*near <= offset+3 and t*far >= offset-3. A common t
    # keeps the complete triangular approach to either end of a long label.
    low, high = 0., 1.
    for origin, coord, near, far in (
            (start.x(), pos.x(), body.left(), body.right()),
            (start.y(), pos.y(), body.top(), body.bottom())):
        offset = coord - origin
        for edge, limit in ((near - origin, offset + 3), (origin - far, 3 - offset)):
            if edge > 0:
                high = min(high, limit / edge)
            elif edge < 0:
                low = max(low, limit / edge)
            elif limit < 0:
                return False
        if low > high:
            return False
    return True


class CurveHover(QWidget):
    """One mouse-transparent sibling of the plot, with one coalescing timer.

    Only the delete cross captures mouse input. A preview press is offered
    to the scene so a pan or an existing item can still claim the gesture.
    """

    def __init__(self, canvas, *, fft):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.hide()
        self.fft = fft
        self.focused = True
        self.enabled = True
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.refresh)
        self._grabbed = False
        self._last_click = self._landed = None
        self._preview_press = False
        self._posting = False
        self.sample = None
        self._clear_target()
        canvas._glw.installEventFilter(self)
        canvas.markup_revision_changed.connect(self._markup_changed)

    def _markup_changed(self):
        if self._posting:
            # Our own synchronous revision occurs after the target and
            # timer have been cleared. Any other change vetoes the next hover.
            self._posting = False
        else:
            self.cancel()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.KeyPress, QEvent.WindowDeactivate, QEvent.FocusOut,
                            QEvent.DragEnter, QEvent.Hide):
            self.handle_event(event)
        return False

    @property
    def grabbed(self):
        return self._grabbed

    def set_focused(self, active):
        self.focused = active
        if not active:
            self.cancel()

    def set_enabled(self, enabled):
        self.enabled = enabled
        if not enabled:
            self.cancel()

    def cancel(self, *_):
        self._landed = None
        if self._pos is None:
            return
        self.timer.stop()
        self.hide()
        self._clear_target()

    def hideEvent(self, event):
        # Capture temporarily hides this widget, including the associated
        # label's transient border, without discarding persistent remarks.
        if self._remark is not None and remarks.remark_qt_alive(self._remark["text"]):
            self._remark["text"].set_hot(False)
        super().hideEvent(event)

    def showEvent(self, event):
        if self._remark is not None and remarks.remark_qt_alive(self._remark["text"]):
            self._remark["text"].set_hot(True)
        super().showEvent(event)

    def _clear_target(self):
        self._set_sample(None)
        self._remark = self._press = None
        self._pos = self._anchor = None
        self._leaving = self._miss_at = None
        self._pending = self._hot = False
        self._click_due = self._next_due = None
        self._next_pos = self._next_anchor = None
        self._pressed_part = self._geometry = None
        self._switch_key = None
        self.action_rect = QRect()
        self._body = QRect()
        self._layout = self._placement = self._previous = None

    def _set_sample(self, point):
        # An auxiliary axis can change independently of the main X range.
        # Observe only the displayed curve, never every row in the document.
        old = self.sample.vb if self.sample is not None else None
        new = point.vb if point is not None else None
        if old is not new:
            if old is not None and not sip.isdeleted(old):
                old.sigYRangeChanged.disconnect(self.cancel)
                old.sigResized.disconnect(self.cancel)
            if new is not None:
                new.sigYRangeChanged.connect(self.cancel)
                new.sigResized.connect(self.cancel)
        self.sample = point

    def _allowed(self):
        c = self.parentWidget()
        if not self.focused or not c.isVisible():
            return False
        if self.fft:
            if c.cursor_mode() != "off" or c._remark_enabled:
                return False
        elif (c._cursor.visible or c._cursor.dual or c._annotations.enabled
              or c._subplot_viewport._idle.isActive()):
            return False
        toolbar = c._mouse_mode_controller
        return toolbar is None or toolbar.current_mouse_mode() != "zoom"

    def _over_legend(self, pos):
        if not self.fft:
            return False
        c = self.parentWidget()
        legend = c._plot_amp.legend
        return legend.isVisible() and legend.contains(legend.mapFromScene(c._glw.mapToScene(pos)))

    def handle_event(self, event):
        kind = event.type()
        if kind == QEvent.Leave and self._pending:
            # Leaving the viewport is not a focus change. The scene has
            # already confirmed the click, but no next point is under the mouse.
            self._track_next(None)
            return False
        if kind in _CANCEL_EVENTS or (kind == QEvent.KeyPress and event.key() == Qt.Key_Escape):
            self.cancel()
            if kind in (QEvent.Hide, QEvent.WindowDeactivate, QEvent.FocusOut):
                self._last_click = None
            return False
        if kind == QEvent.ToolTip and self.isVisible():
            if self.action_rect.contains(event.pos()):
                QToolTip.showText(event.globalPos(), "删除此标注", self)
                return True
            if self._preview_part(event.pos()):
                QToolTip.showText(event.globalPos(), escape(self.sample.name) + " · 单击固定", self)
                return True
        if kind not in (*_PRESS, QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        pos = event.pos()
        if self._grabbed and kind == QEvent.MouseMove and not event.buttons() & Qt.LeftButton:
            # A window change can lose the release. Never swallow future cursor moves.
            self._grabbed = False
            self.cancel()
        if self._grabbed and kind not in _PRESS:
            if self._press is not None and (
                (pos - self._press).manhattanLength() >= QApplication.startDragDistance()
                or not self.action_rect.contains(pos)
            ):
                self.cancel()
            if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                self._grabbed = False
                if self._press is not None and self._allowed():
                    self._last_click = (monotonic(), QRect(self.action_rect))
                    self._commit(pos)
                elif self._pos is not None:
                    self.cancel()
            return True
        if kind in _PRESS:
            self._grabbed = self._preview_press = False
            last, self._last_click = self._last_click, None
            if (event.button() == Qt.LeftButton and kind == QEvent.MouseButtonDblClick
                    and last and last[1].contains(pos)
                    and (monotonic() - last[0]) * 1000 <= QApplication.doubleClickInterval()):
                self._grabbed = True
                self.cancel()
                return True
            if (event.button() == Qt.LeftButton and self.isVisible()
                    and self._allowed() and not self._over_legend(pos)):
                if (self._pending and kind == QEvent.MouseButtonPress
                        and not event.modifiers() and self._independent(pos)):
                    # A distinct press ends the double-click wait. Deliver
                    # that press normally, including immediate FFT selection.
                    self._commit(self._press)
                    return False
                if self.action_rect.contains(pos):
                    self.timer.stop()
                    self._press = pos
                    self._grabbed = True
                    return True
                part = self._preview_part(pos)
                if part and not event.modifiers() and not self._on_existing_mark(pos):
                    if kind == QEvent.MouseButtonPress:
                        self.timer.stop()
                        self._preview_press = True
                        self._press, self._pressed_part = pos, part
                        self._pending = False
                        return False
                    if part == "body" and self._pending and self._pressed_part == part:
                        # Double-clicking text confirms the first click once.
                        # A double-click on the curve still opens its settings.
                        self._grabbed = True
                        self._commit(pos)
                        return True
            self.cancel()
            return False
        if self._pending:
            if kind == QEvent.MouseMove and not event.buttons():
                self._track_next(pos)
            return False
        if self._pressed_part:
            left = event.button() if kind == QEvent.MouseButtonRelease else event.buttons()
            if (left != Qt.LeftButton or event.modifiers()
                    or self._pressed_part != self._preview_part(pos)
                    or self._dragged(pos)
                    or not self._allowed() or self._over_legend(pos)):
                self.cancel()
            elif kind == QEvent.MouseButtonRelease:
                # The scene emits sigMouseClicked synchronously on release.
                # If an item or drag owns it, discard our unconfirmed press.
                self.timer.start(0)
            return False
        if kind != QEvent.MouseMove or not self._allowed():
            return False
        if not self.enabled and not self._labels():
            return False
        if event.buttons() or self._over_legend(pos):
            self.cancel()
            return False
        self._move(pos)
        return False

    def _dragged(self, pos):
        # pyqtgraph can rate-limit the only move in a short drag. Enforce
        # its 5 px scene threshold even if release is reported as a click.
        delta = pos - self._press
        return (QPoint.dotProduct(delta, delta) >= 25
                or delta.manhattanLength() >= QApplication.startDragDistance())

    def _independent(self, pos):
        distance = max(6, QApplication.styleHints().mouseDoubleClickDistance())
        d = pos - self._press
        return QPoint.dotProduct(d, d) > distance * distance and not self._preview_part(pos)

    def _track_next(self, pos):
        # Use the same precise timer for the double-click deadline and the
        # next dwell. Merely moving must not query data or commit a click.
        if pos is None or not self._independent(pos) or self._over_legend(pos):
            if self._next_pos is not None:
                self._next_pos = self._next_anchor = self._next_due = None
                self.timer.start(max(0, ceil((self._click_due - monotonic()) * 1000)))
            return
        self._next_pos = pos
        if self._next_anchor is None or (pos - self._next_anchor).manhattanLength() > _DRIFT:
            self._next_anchor = pos
            self._next_due = monotonic() + _DWELL / 1000
            if self.timer.remainingTime() > _DWELL:
                self.timer.start(_DWELL)

    def _on_existing_mark(self, pos):
        if not self._labels():
            return False
        c = self.parentWidget()
        owner = c if self.fft else c._annotations
        return owner._remark_item_at_viewport_pos(pos) is not None

    def _preview_part(self, pos):
        if (self.sample is None or not self.isVisible() or self._leaving
                or self._switch_key is not None):
            return None
        delta = self.sample.pos - QPointF(pos)
        if QPointF.dotProduct(delta, delta) <= 36:
            return "dot"
        return "body" if self._body.contains(pos) else None

    def scene_click(self, event):
        # Keep only this ownership bit across cancellation. Switching tools
        # between press and release must not select an FFT source or set A/B.
        if not self._preview_press or event.button() != Qt.LeftButton:
            return False
        self._preview_press = False
        if (not self._pressed_part or not self._allowed() or event.isAccepted()
                or event.double() or event.modifiers()
                or self.parentWidget()._glw.mapFromScene(event.scenePos()) != self._press):
            self.cancel()
            return True
        event.accept()
        self._pending = True
        interval = QApplication.doubleClickInterval()
        self._click_due = monotonic() + interval / 1000
        self.timer.start(interval)
        return True

    def _move(self, pos):
        if self._landed is not None:
            delta = pos - self._landed
            if QPoint.dotProduct(delta, delta) <= 36:
                return
            self._landed = None
        if self.sample is not None:
            hot = self._preview_part(pos) == "body"
            if hot != self._hot:
                self._hot = hot
                self.update()
        if (self.isVisible() and not self._leaving and self._switch_key is None
                and self._on_way_to_action(pos)):
            self.timer.stop()
            return
        if self._remark is not None:
            self.cancel()
        self._pos = pos
        if self.sample is not None:
            # An excursion outside the readout corridor invalidates the old
            # target immediately, even if the pointer returns before the
            # coalesced query. A new hit must confirm it before another click.
            if not self.timer.isActive() or (
                    self._leaving == "grace" and self.timer.remainingTime() > _FRAME):
                self.timer.start(_FRAME)
            self._leaving = "recheck"
        elif self._anchor is None or (self._anchor - pos).manhattanLength() > _DRIFT:
            self._anchor = pos
            self.timer.start(_DWELL)

    def _on_way_to_action(self, pos):
        if self._body.contains(pos) or self.action_rect.contains(pos):
            return True
        if self.sample is None:
            return False
        # Peak snapping can put the pointer up to 14 px away from the
        # marker. Preserve both routes from the initial pointer and the dot.
        if self._preview_part(pos) == "dot":
            return True
        return (_towards_readout(self._anchor, pos, self._body)
                or _towards_readout(self.sample.pos.toPoint(), pos, self._body))

    def _labels(self):
        c = self.parentWidget()
        return c._remarks if self.fft else c._annotations.remarks

    def _label_at(self, pos):
        c = self.parentWidget()
        view = c._glw
        scene = view.mapToScene(pos)
        bounds = view.viewport().rect()
        if not self.fft:
            bounds = c._subplot_viewport.host_rect() or bounds
        if not bounds.contains(pos):
            return False
        candidates = {}
        for remark in self._labels():
            text = remark["text"]
            if (remarks.remark_qt_alive(text) and text.isVisible()
                    and text.sceneBoundingRect().contains(scene)
                    and remark["vb"].sceneBoundingRect().contains(scene)):
                candidates[text] = remark
        if not candidates:
            return False
        # Ask Qt for stacking and clipping only on a potential label hit.
        # A dragged label can extend into a neighbouring, unrelated plot.
        for text in view.scene().items(scene, Qt.IntersectsItemBoundingRect):
            if text not in candidates:
                continue
            remark = candidates[text]
            rect = view.mapFromScene(text.sceneBoundingRect()).boundingRect()
            plot = view.mapFromScene(remark["vb"].sceneBoundingRect()).boundingRect()
            bounds = bounds.intersected(plot)
            self._remark = remark
            self._set_sample(None)
            self._body = rect.intersected(bounds)
            anchor = remark["vb"].mapViewToScene(
                QPointF(remark["data_x"], remark["data_y"]))
            left = rect.center().x() < view.mapFromScene(anchor).x()
            self.action_rect = remarks.close_rect(rect, bounds, left)
            if self.action_rect.isEmpty():
                self.cancel()
                return True
            text.set_hot(True)
            self._present(self.action_rect)
            return True
        return False

    def refresh(self):
        if self._pos is None or not self._allowed() or self._leaving == "grace":
            self.cancel()
            return
        c = self.parentWidget()
        pos = self._pos
        if QApplication.mouseButtons() or QApplication.activePopupWidget() is not None:
            self.cancel()
            return
        if self._pressed_part:
            if self._pending and self.isVisible():
                if self._next_due is not None:
                    remaining = min(self._click_due, self._next_due) - monotonic()
                    if remaining > 0:
                        self.timer.start(ceil(remaining * 1000))
                        return
                self._commit(self._press, resume=True)
            else:
                self.cancel()
            return
        if self._over_legend(pos):
            self.cancel()
            return
        if self._labels() and self._label_at(pos):
            return
        if not self.enabled:
            self.cancel()
            return
        started = perf_counter()
        point = pick_sample(c, pos, fft=self.fft, radius=7 if self.sample is None else 12)
        if point is None:
            if self.sample is None:
                self.cancel()
            else:
                # Repeated misses while the mouse is moving must not restart
                # the full grace interval and leave stale values on screen.
                now = monotonic()
                if self._miss_at is None:
                    self._miss_at = now
                remaining = _LEAVE - int((now - self._miss_at) * 1000)
                if remaining <= 0:
                    self.cancel()
                    return
                self._switch_key = None
                self._leaving = "grace"
                self.timer.start(remaining)
            return
        self._miss_at = None
        if self.sample is not None and self.sample.key != point.key:
            if self._switch_key != point.key:
                self._switch_key = point.key
                self._switch_at = monotonic()
            delay = _SWITCH - int((monotonic() - self._switch_at) * 1000)
            if delay > 0:
                self.timer.start(delay)
                return
            self._previous = None
        self._switch_key = self._remark = self._leaving = None
        self._anchor = pos
        geometry = (point.vb.sceneBoundingRect(), c._glw.viewportTransform(),
                    self.devicePixelRatioF(), QApplication.font().key())
        if self.sample == point and self._geometry == geometry:
            return
        self._set_sample(point)
        self._geometry = geometry
        self._show_point(point, started=started)

    def _show_point(self, point, *, started):
        c = self.parentWidget()
        view = c._glw
        vb = point.vb
        anchor = vb.mapViewToScene(QPointF(point.x, point.y))
        xy = (anchor.x(), anchor.y())
        bounds = vb.sceneBoundingRect().getCoords()
        if not self.fft:
            host = c._subplot_viewport.host_rect()
            if host is not None:
                box = view.mapToScene(host).boundingRect().intersected(vb.sceneBoundingRect())
                bounds = box.getCoords()
        name = ""
        if point.show_name:
            font = remarks.remark_font(point.name, 11)
            width = min(240, max(0, int(bounds[2] - bounds[0]) - 54))
            name = QFontMetrics(font).elidedText(point.name, Qt.ElideMiddle, width)
        layout = remarks.remark_layout(
            remarks.RemarkPoint(vb, point.x, point.y, point.color, point.unit_x, point.unit_y),
            compact=vb.sceneBoundingRect().height() < 100,
            name=name, kind=point.extremum,
        )
        size = (layout.width, layout.height)
        if size[0] > bounds[2] - bounds[0] or size[1] > bounds[3] - bounds[1]:
            self.cancel()
            return
        # A cold font or a busy GUI can consume the budget before avoidance
        # even starts. Keep the sampled value and use the backed placement.
        deadline = started + _LAYOUT_BUDGET
        curves, obstacles = None, ()
        if perf_counter() < deadline:
            _, curves, obstacles = scene_geometry(c, vb, xy, deadline=deadline)
            if perf_counter() >= deadline:
                curves = None
        previous = None
        if self._previous is not None:
            previous = (xy[0] + self._previous[0], xy[1] + self._previous[1])
        # Recheck the translated footprint against current curves and labels.
        # Changed text dimensions can move an edge over the sampled point.
        same_size = self._layout is not None and size == (self._layout.width, self._layout.height)
        placed = place_label(xy, size, bounds, curves, obstacles, previous=previous, keep=same_size)
        if perf_counter() - started >= _PREVIEW_LIMIT:
            self.cancel()
            return
        self._previous = (placed.x - xy[0], placed.y - xy[1])
        pos = view.mapFromScene(QPointF(placed.x, placed.y))
        self._layout = layout
        self._body = QRect(pos.x(), pos.y(), *size)
        # Preserve the actual, pixel-aligned value row, excluding the
        # preview-only channel header. A scrolled viewport is translated.
        origin = view.mapToScene(pos)
        self._placement = Placement(origin.x(), origin.y() + layout.name_height, placed.crowded)

        self._hot = self._body.contains(self._anchor)
        marker = point.pos.toPoint()
        dot = QRect(marker - QPoint(6, 6), marker + QPoint(6, 6))
        self._present(self._body.adjusted(-2, -2, 2, 2).united(dot))

    def _present(self, rect):
        c = self.parentWidget()
        self._origin = rect.topLeft()
        self.setGeometry(rect.translated(c._glw.viewport().mapTo(c, QPoint())))
        if self.isHidden():
            self.show()
            self.raise_()
        self.update()

    def _commit(self, pos, *, resume=False):
        c = self.parentWidget()
        point, target, placement = self.sample, self._remark, self._placement
        follow, due = self._next_pos, self._next_due
        self.cancel()
        if point is not None:
            self._landed = QPoint(pos)
            self._posting = True
            try:
                if not commit_sample(c, point, fft=self.fft, placement=placement):
                    self._landed = None
            finally:
                self._posting = False
            # Focus, data or tools can change synchronously in a revision
            # slot. cancel() clears _landed even with no active readout.
            if (resume and follow is not None and self._landed is not None and self._pos is None
                    and not sip.isdeleted(self) and self.enabled and self._allowed()):
                self._landed = None
                self._pos = self._anchor = follow
                self.timer.start(max(0, ceil((due - monotonic()) * 1000)))
        elif target is not None:
            for i, remark in enumerate(self._labels()):
                if remark is target:
                    if self.fft:
                        c._remove_remark(remark)
                    else:
                        c._annotations._remove_remark_by_index(i)
                    break

    def paintEvent(self, event):
        if remarks._capturing() or (self.sample is None and self._remark is None):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(-self._origin)
        if self.sample is None:
            remarks.paint_close(painter, self.action_rect)
        else:
            point = self.sample
            color = QColor(display_data_color(point.color))
            paper = QColor(PLOT_COLORS["PLOT_BG"])
            rect = self._body
            line = remarks.leader_segment(
                (point.pos.x(), point.pos.y()), (rect.left(), rect.top(), rect.right(), rect.bottom()),
            )
            if line:
                painter.setPen(QPen(color, 1.))
                painter.drawLine(QPointF(*line[:2]), QPointF(*line[2:]))
            painter.setBrush(paper)
            painter.setPen(QPen(color, 1.75))
            painter.drawEllipse(point.pos, 4.2, 4.2)
            self._layout.paint_preview(painter, rect.x(), rect.y(),
                                       crowded=self._placement.crowded, hot=self._hot)
        painter.end()
