"""Transient point readout. The viewport keeps all input except explicit actions."""
from __future__ import annotations

from html import escape
from math import ceil, hypot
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
_APPROACH_SLOP = 8
_PATH_STALL = 100
_FADE = 200
_PICK_RADIUS = 7
_DOT_RADIUS = 6
_TRIGGER_RADIUS = 2
_CANCEL_EVENTS = (QEvent.Hide, QEvent.FocusOut, QEvent.WindowDeactivate,
                  QEvent.DragEnter, QEvent.Resize, QEvent.Wheel, QEvent.Gesture,
                  QEvent.NativeGesture, QEvent.ContextMenu, QEvent.TouchBegin)
_PRESS = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)


def _distance_to_body(pos, body):
    return hypot(max(body.left() - pos.x(), 0, pos.x() - body.right()),
                 max(body.top() - pos.y(), 0, pos.y() - body.bottom()))


def _towards_readout(start, pos, body):
    """Keep a slightly bent approach to any point of the destination."""
    # For each dimension, constrain the fraction t of the way from start
    # to the box, allowing input jitter on either side. A common t
    # keeps the complete triangular approach to either end of a long label.
    low, high = 0., 1.
    for origin, coord, near, far in (
            (start.x(), pos.x(), body.left(), body.right()),
            (start.y(), pos.y(), body.top(), body.bottom())):
        offset = coord - origin
        for edge, limit in ((near - origin, offset + _APPROACH_SLOP),
                            (origin - far, _APPROACH_SLOP - offset)):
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

    Offer the initial preview press to the scene so a pan or an existing
    item can still claim the gesture. Capture deletion and text double-clicks.
    """

    def __init__(self, canvas, *, fft):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.fft = fft
        self.focused = True
        self.enabled = True
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.refresh)
        self._grabbed = False
        self._last_click = self._landed = None
        self._fft_return = None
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
        self._fft_return = None
        self._dismiss()

    def _dismiss(self):
        # A hover miss alone does not invalidate a recent FFT click.
        self._landed = None
        if self._pos is None:
            return
        self.timer.stop()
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
        self.hide()
        self._set_sample(None)
        self._remark = self._press = None
        self._pos = self._anchor = None
        self._leaving = self._miss_at = None
        self._path_best = self._query_due = self._fade_due = None
        self._dimmed = False
        self._pending = self._hot = False
        self._pressed_part = self._geometry = None
        self._switch_key = None
        self.action_rect = QRect()
        self._body = QRect()
        self._layout = self._pending_layout = self._placement = self._previous = None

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

    def _delete_hit(self, pos):
        # The overlapping corner still belongs to the movable label.
        return self.action_rect.contains(pos) and not self._body.contains(pos)

    def _settle_click(self):
        """Validate the released click before a move or wheel changes the plot."""
        if self._allowed():
            self._commit(self._press)
        else:
            self.cancel()

    def settle_wheel(self, event):
        # A phase-only wheel event moves nothing. A real one must not move
        # the view before the click it follows has been written.
        if self._pending and not (event.angleDelta().isNull() and event.pixelDelta().isNull()):
            self._settle_click()

    def leave_plot(self):
        # Neither the fixed X axis nor a viewport leave revokes a released click.
        if not self._pending:
            self.cancel()

    def handle_event(self, event):
        kind = event.type()
        if kind == QEvent.Leave:
            self.leave_plot()
            return False
        if self._pending:
            # A contact or gesture boundary alone does not transform the view.
            if kind == QEvent.TouchBegin or (
                kind == QEvent.NativeGesture
                and event.gestureType() in (Qt.BeginNativeGesture, Qt.EndNativeGesture)
            ):
                return False
            if kind == QEvent.Wheel:
                self.settle_wheel(event)
                return False
        if kind in _CANCEL_EVENTS or (kind == QEvent.KeyPress and event.key() == Qt.Key_Escape):
            self.cancel()
            if kind in (QEvent.Hide, QEvent.WindowDeactivate, QEvent.FocusOut):
                self._last_click = None
            return False
        if kind == QEvent.ToolTip and self.isVisible():
            if self._delete_hit(event.pos()):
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
                self._dragged(pos) or event.modifiers()
                or not self._delete_hit(pos)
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
            returning, self._fft_return = self._fft_return, None
            if (event.button() == Qt.LeftButton and kind == QEvent.MouseButtonDblClick
                    and last and last[1].contains(pos)
                    and (monotonic() - last[0]) * 1000 <= QApplication.doubleClickInterval()):
                self._grabbed = True
                self.cancel()
                return True
            if (self._pending and self._pressed_part == "body"
                    and kind == QEvent.MouseButtonDblClick
                    and event.button() == Qt.LeftButton
                    and not event.modifiers() and self._allowed()):
                # Qt already matched the two presses. The second can be
                # just outside the text, especially after its header hides.
                self._grabbed = True
                self._commit(self._press)
                return True
            if (event.button() == Qt.LeftButton
                    and self._allowed() and not self._over_legend(pos)):
                if (self._pending and kind == QEvent.MouseButtonPress
                        and not event.modifiers() and self._independent(pos)):
                    # A distinct press ends the double-click wait. Deliver
                    # that press normally, including immediate FFT selection.
                    self._commit(self._press)
                if (self.isVisible() and self._delete_hit(pos) and not event.modifiers()
                        and kind == QEvent.MouseButtonPress):
                    self.timer.stop()
                    self._press = pos
                    self._grabbed = True
                    return True
                part = self._preview_part(pos)
                if (kind == QEvent.MouseButtonPress and not event.modifiers()
                        and (self._on_existing_mark(pos)
                             or (returning and not part and pos == returning[0]
                                 and monotonic() <= returning[1]))):
                    # Let the scene drag the label, but claim a plain click
                    # even when no transient preview is showing (FFT selection).
                    self.cancel()
                    self._preview_press = True
                    return False
                if part and not event.modifiers() and kind == QEvent.MouseButtonPress:
                    self.timer.stop()
                    self._preview_press = True
                    self._press, self._pressed_part = pos, part
                    self._pending = False
                    return False
            self.cancel()
            return False
        if self._pending:
            if kind != QEvent.MouseMove or event.buttons() or not self._independent(pos):
                return False
            # A snapped FFT sample or hidden header can leave the original
            # trigger outside the persistent mark.
            # A quick return to that exact pixel must not switch the source.
            expires = monotonic() + self.timer.remainingTime() / 1000 if self.fft else None
            self._settle_click()
            # Revision listeners can synchronously retire this canvas or
            # change tools. cancel() invalidates _landed in either case.
            if self._landed is None or sip.isdeleted(self) or self._pos is not None:
                return False
            if expires is not None:
                self._fft_return = (self._landed, expires)
            # Count this move towards the next dwell, even on systems where
            # the double-click distance is smaller than the close-button guard.
            self._pos = pos
        if self._pressed_part:
            left = event.button() if kind == QEvent.MouseButtonRelease else event.buttons()
            # Press chose the sample. A short click may cross the text edge.
            if (left != Qt.LeftButton or event.modifiers()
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
        # Qt compares each axis and forgets the first press once exceeded.
        limit = QApplication.styleHints().mouseDoubleClickDistance()
        d = pos - self._press
        return max(abs(d.x()), abs(d.y())) > limit

    def _on_existing_mark(self, pos):
        if not self._labels():
            return False
        # Annotation mode also accepts leaders and a large tolerance around
        # label origins. Only the visible label and filled dot own this click.
        view = self.parentWidget()._glw
        scene = view.mapToScene(pos)
        items = set(view.scene().items(scene))
        for mark in self._labels():
            if not mark["vb"].sceneBoundingRect().contains(scene):
                continue
            if mark["text"] in items:
                return True
            dot = mark["dot"]
            if dot in items:
                center = mark["vb"].mapViewToScene(QPointF(mark["data_x"], mark["data_y"]))
                delta = view.viewportTransform().map(center) - QPointF(pos)
                if QPointF.dotProduct(delta, delta) <= (dot.opts["size"] / 2) ** 2:
                    return True
        return False

    def _preview_part(self, pos):
        if (self.sample is None or not self.isVisible() or self._leaving
                or self._switch_key is not None):
            return None
        return self._hit_part(pos)

    def _hit_part(self, pos):
        if self._body.contains(pos):
            return "body"
        # The last successful pick owns its pointer position even when
        # peak snapping put the real sample well outside the marker radius.
        delta = self.sample.pos - QPointF(pos)
        drift = pos - self._anchor
        if (QPointF.dotProduct(delta, delta) <= _DOT_RADIUS ** 2
                or QPoint.dotProduct(drift, drift) <= _TRIGGER_RADIUS ** 2):
            return "dot"
        return None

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
        # Give visual confirmation on release. Double-click, focus and source
        # guards still own the actual edit, including project/capture state.
        point = self.sample
        self._pending_layout = self._layout
        if point.show_name or point.extremum:
            self._pending_layout = remarks.remark_layout(
                remarks.RemarkPoint(point.vb, point.x, point.y, point.color,
                                    point.unit_x, point.unit_y),
                compact=point.vb.sceneBoundingRect().height() < 100,
            )
        self.update()
        self.timer.start(QApplication.doubleClickInterval())
        return True

    def _move(self, pos):
        if self._landed is not None:
            delta = pos - self._landed
            if QPoint.dotProduct(delta, delta) > 36:
                self._landed = None
            elif self._pos is None:
                return
        if self._remark is not None:
            if (self._body.contains(pos) or self.action_rect.contains(pos)
                    or _towards_readout(self.action_rect.center(), pos, self._body)):
                self._leaving = None
                self.timer.stop()
                return
            if (self._body.adjusted(-12, -12, 12, 12).contains(pos)
                    or self.action_rect.adjusted(-12, -12, 12, 12).contains(pos)):
                # Let a small overshoot return. Repeated moves must not
                # prolong the timeout or enlarge the actual delete button.
                if self._leaving != "close":
                    self._leaving = "close"
                    self.timer.start(_LEAVE)
                return
            self.cancel()
        self._pos = pos
        if self.sample is not None:
            self._track_sample(pos)
        elif self._anchor is None or (self._anchor - pos).manhattanLength() > _DRIFT:
            self._anchor = pos
            self.timer.start(_DWELL)

    def _ready(self, hot):
        self.timer.stop()
        self._leaving = self._miss_at = self._switch_key = None
        self._path_best = self._query_due = self._fade_due = None
        if self._dimmed or hot != self._hot:
            self._dimmed = False
            self._hot = hot
            self.update()

    def _defer_pick(self, state, delay):
        # A single timer wakes at the earlier of the visual and data deadlines.
        # Progress may defer the pick but never defer an already scheduled fade.
        now = monotonic()
        self._leaving = state
        self._query_due = now + delay / 1000
        if not self._dimmed:
            if self._fade_due is None:
                self._fade_due = now + _FADE / 1000
            delay = min(delay, max(0, ceil((self._fade_due - now) * 1000)))
        self.timer.start(delay)

    def _track_sample(self, pos):
        # Only an uninterrupted approach can re-enter without a new pick.
        if self._leaving in (None, "path"):
            part = self._hit_part(pos)
            if part:
                self._ready(part == "body")
                return
            if self._hot:
                self._hot = False
                self.update()
            dot = self.sample.pos.toPoint()
            if (_towards_readout(self._anchor, pos, self._body)
                    or _towards_readout(dot, pos, self._body)):
                distance = _distance_to_body(pos, self._body)
                if self._leaving != "path":
                    self._path_best = min(distance, _distance_to_body(self._anchor, self._body),
                                          _distance_to_body(dot, self._body))
                elif distance > self._path_best - 1:
                    return
                else:
                    self._path_best = distance
                self._defer_pick("path", _PATH_STALL)
                return
        # Coalesce moves without extending the deadline on every input.
        if self._leaving != "recheck":
            delay = _FRAME
            if self._leaving == "grace":
                delay = min(delay, max(0, self.timer.remainingTime()))
            self._defer_pick("recheck", delay)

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
            self._ready(False)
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
        if self._pos is None or not self._allowed() or self._leaving in ("grace", "close"):
            self.cancel()
            return
        c = self.parentWidget()
        pos = self._pos
        if QApplication.mouseButtons() or QApplication.activePopupWidget() is not None:
            self.cancel()
            return
        if self._pressed_part:
            if self._pending and self.isVisible():
                self._commit(self._press)
            else:
                self.cancel()
            return
        if self._over_legend(pos):
            self.cancel()
            return
        if self._fade_due is not None and monotonic() >= self._fade_due:
            self._dimmed = True
            self._fade_due = None
            self.update()
            remaining = self._query_due - monotonic()
            if remaining > 0:
                self.timer.start(ceil(remaining * 1000))
                return
        if self._landed is not None and self._on_existing_mark(pos):
            self._clear_target()
            return
        if self._labels() and self._label_at(pos):
            return
        if not self.enabled:
            self.cancel()
            return
        started = perf_counter()
        radius = _PICK_RADIUS if self.sample is None else 12
        point = pick_sample(c, pos, fft=self.fft, radius=radius)
        if point is None:
            if self.sample is None:
                self._dismiss()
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
                self._query_due = self._fade_due = None
                if not self._dimmed:
                    self._dimmed = True
                    self.update()
                self.timer.start(remaining)
            return
        self._miss_at = None
        if any(mark["vb"] is point.vb and mark.get("source") == point.source
               and mark["data_x"] == point.x and mark["data_y"] == point.y
               for mark in self._labels()):
            self._dismiss()
            return
        if self.sample is not None and self.sample.key != point.key:
            if self._switch_key != point.key:
                self._switch_key = point.key
                self._switch_at = monotonic()
            delay = _SWITCH - int((monotonic() - self._switch_at) * 1000)
            if delay > 0:
                self._defer_pick("switch", delay)
                return
            self._previous = None
        self._ready(self._body.contains(pos))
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
        margin = QPoint(_DOT_RADIUS, _DOT_RADIUS)
        dot = QRect(marker - margin, marker + margin)
        self._present(self._body.adjusted(-2, -2, 2, 2).united(dot))

    def _present(self, rect):
        c = self.parentWidget()
        self._origin = rect.topLeft()
        self.setGeometry(rect.translated(c._glw.viewport().mapTo(c, QPoint())))
        if self.isHidden():
            self.show()
            self.raise_()
        self.update()

    def _commit(self, pos):
        c = self.parentWidget()
        point, target, placement = self.sample, self._remark, self._placement
        self.cancel()
        if point is not None:
            self._landed = QPoint(pos)
            self._posting = True
            try:
                if not commit_sample(c, point, fft=self.fft, placement=placement):
                    self._landed = None
            finally:
                self._posting = False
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
            if self._pending:
                layout = self._pending_layout
                rect = QRect(rect.left(), rect.top() + self._layout.name_height,
                             layout.width, layout.height)
            line = remarks.leader_segment(
                (point.pos.x(), point.pos.y()), (rect.left(), rect.top(), rect.right(), rect.bottom()),
            )
            if line:
                painter.setPen(remarks.remark_leader_pen(color) if self._pending else QPen(color, 1.))
                painter.drawLine(QPointF(*line[:2]), QPointF(*line[2:]))
            if self._pending:
                painter.setBrush(color)
                painter.setPen(QPen(paper, 1.5 / self.devicePixelRatioF()))
                painter.drawEllipse(point.pos, 4.5, 4.5)
                layout.paint(painter, rect.x(), rect.y(), crowded=self._placement.crowded)
            else:
                painter.setBrush(paper)
                if self._dimmed:
                    color.setAlpha(105)
                painter.setPen(QPen(color, 1.75))
                painter.drawEllipse(point.pos, 4.2, 4.2)
                self._layout.paint_preview(painter, rect.x(), rect.y(),
                                           crowded=self._placement.crowded, hot=self._hot,
                                           dimmed=self._dimmed)
        painter.end()
