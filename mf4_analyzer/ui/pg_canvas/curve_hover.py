"""Transient point readout. The viewport keeps all input except explicit actions."""
from __future__ import annotations

from html import escape
from time import monotonic

from PyQt5.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QApplication, QToolTip, QWidget

from ...ui_kit.icons import Icons
from ...ui_kit.themes.active import PLOT_COLORS, page_accent_colors
from .hover_sampling import commit_sample, pick_sample
from .renderer import _TIME_CAPTURE


_DWELL = 180
_FRAME = 33
_DRIFT = 4
_SWITCH = 100
_LEAVE = 160
_CANCEL_EVENTS = (QEvent.Hide, QEvent.FocusOut, QEvent.WindowDeactivate, QEvent.Leave,
                  QEvent.DragEnter, QEvent.Resize, QEvent.Wheel, QEvent.Gesture,
                  QEvent.NativeGesture, QEvent.ContextMenu, QEvent.TouchBegin)
_PRESS = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)


class CurveHover(QWidget):
    """One mouse-transparent sibling of the plot, with one coalescing timer.

    All hit coordinates are in viewport pixels. The action owns the whole
    mouse sequence, even when the tool changes between press and release.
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
        self._last_click = None
        self._icon = None
        self._clear_target()
        canvas._glw.installEventFilter(self)
        canvas.markup_revision_changed.connect(self.cancel)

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
        if self._pos is None:
            return
        self.timer.stop()
        self.hide()
        self._clear_target()

    def _clear_target(self):
        self.sample = self._remark = self._press = None
        self._pos = self._anchor = None
        self._leaving = False
        self._switch_key = None
        self.action_rect = QRect()
        self._body = QRect()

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
        if kind in _CANCEL_EVENTS or (kind == QEvent.KeyPress and event.key() == Qt.Key_Escape):
            self.cancel()
            if kind in (QEvent.Hide, QEvent.WindowDeactivate, QEvent.FocusOut):
                self._last_click = None
            return False
        if kind == QEvent.ToolTip and self.isVisible():
            if self.action_rect.contains(event.pos()):
                QToolTip.showText(event.globalPos(), "标注此点" if self.sample else "删除此标注", self)
                return True
            if self.sample and self._body.contains(event.pos()):
                QToolTip.showText(event.globalPos(), escape(self.sample.name), self)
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
                    self._commit()
                else:
                    self.cancel()
            return True
        if kind in _PRESS:
            self._grabbed = False
            last, self._last_click = self._last_click, None
            if (event.button() == Qt.LeftButton and kind == QEvent.MouseButtonDblClick
                    and last and last[1].contains(pos)
                    and (monotonic() - last[0]) * 1000 <= QApplication.doubleClickInterval()):
                self._grabbed = True
                self.cancel()
                return True
            if (event.button() == Qt.LeftButton and self.isVisible()
                    and self.action_rect.contains(pos) and self._allowed()
                    and not self._over_legend(pos)):
                self.timer.stop()
                self._press = pos
                self._grabbed = True
                return True
            self.cancel()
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

    def _move(self, pos):
        if self.isVisible() and self._on_way_to_action(pos):
            self.timer.stop()
            self._switch_key = None
            self._leaving = False
            return
        if self._remark is not None:
            self.cancel()
        self._pos = pos
        if self.sample is not None:
            if self._leaving or not self.timer.isActive():
                self._leaving = False
                self.timer.start(_FRAME)
        elif self._anchor is None or (self._anchor - pos).manhattanLength() > _DRIFT:
            self._anchor = pos
            self.timer.start(_DWELL)

    def _on_way_to_action(self, pos):
        if self._body.contains(pos) or self.action_rect.contains(pos):
            return True
        if self.sample is None:
            return False
        start = self.sample.pos.toPoint()
        v = self.action_rect.center() - start
        d = pos - start
        fraction = QPoint.dotProduct(v, d) / max(1, QPoint.dotProduct(v, v))
        return 0 < fraction < 1 and (d - v * fraction).manhattanLength() <= 5 + 12 * fraction

    def _labels(self):
        c = self.parentWidget()
        return c._remarks if self.fft else c._annotations.remarks

    def _label_at(self, pos):
        c = self.parentWidget()
        scene = c._glw.mapToScene(pos)
        for remark in reversed(self._labels()):
            text = remark["text"]
            if text.isVisible() and text.sceneBoundingRect().contains(scene):
                rect = c._glw.mapFromScene(text.sceneBoundingRect()).boundingRect()
                self._remark = remark
                self.sample = None
                self._body = rect
                bounds = c._glw.viewport().rect()
                if not self.fft:
                    bounds = c._subplot_viewport.host_rect() or bounds
                self.action_rect = QRect(min(bounds.right() - 17, rect.right() - 9),
                                         max(bounds.top(), rect.top() - 9), 18, 18)
                self._present(self.action_rect)
                return True
        return False

    def refresh(self):
        if self._pos is None or not self._allowed() or self._leaving:
            self.cancel()
            return
        c = self.parentWidget()
        pos = self._pos
        if QApplication.mouseButtons() or QApplication.activePopupWidget() is not None:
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
        point = pick_sample(c, pos, fft=self.fft, radius=7 if self.sample is None else 12)
        if point is None:
            if self.sample is None:
                self.cancel()
            else:
                self._leaving = True
                self.timer.start(_LEAVE)
            return
        if self.sample is not None and self.sample.key != point.key:
            if self._switch_key != point.key:
                self._switch_key = point.key
                self._switch_at = monotonic()
            delay = _SWITCH - int((monotonic() - self._switch_at) * 1000)
            if delay > 0:
                self.timer.start(delay)
                return
        self._switch_key = self._remark = None
        self.sample = point
        self._show_point(point)

    def _show_point(self, point):
        c = self.parentWidget()
        bounds = c._glw.viewport().rect()
        if not self.fft:
            bounds = c._subplot_viewport.host_rect() or bounds
        metrics = self.fontMetrics()
        self._value = f"{point.x:.7g} {point.unit_x}    {point.y:.7g} {point.unit_y}".strip()
        w = min(bounds.width() - 4, max(136, metrics.horizontalAdvance(self._value) + 46,
                                        min(240, metrics.horizontalAdvance(point.name) + 46)))
        h = 2 * metrics.height() + 12
        if w < 64 or h > bounds.height():
            self.cancel()
            return
        anchor = point.pos.toPoint()
        right = anchor.x() + 10 + w < bounds.right()
        x = anchor.x() + 10 if right else anchor.x() - w - 10
        x = max(bounds.left() + 2, min(x, bounds.right() - w - 1))
        y = anchor.y() - h - 8 if anchor.y() > h + 9 else anchor.y() + 8
        y = min(y, bounds.bottom() - h - 1)
        self._body = QRect(x, y, w, h)
        if self.fft and c._plot_amp.legend.isVisible():
            legend = c._glw.mapFromScene(c._plot_amp.legend.sceneBoundingRect()).boundingRect()
            if self._body.intersects(legend):
                self._body.moveTop(max(legend.bottom() + 2, anchor.y() + 8))
                if self._body.bottom() > bounds.bottom():
                    self.cancel()
                    return
                y = self._body.y()
        self.action_rect = QRect(x + 4 if right else x + w - 30, y + (h - 26) // 2, 26, 26)
        self._text_x = x + (35 if right else 8)
        self._present(self._body.united(QRect(anchor - QPoint(5, 5), anchor + QPoint(5, 5))))

    def _present(self, rect):
        c = self.parentWidget()
        self._origin = rect.topLeft()
        self.setGeometry(rect.translated(c._glw.viewport().mapTo(c, QPoint())))
        if self.isHidden():
            self.show()
            self.raise_()
        self.update()

    def _commit(self):
        c = self.parentWidget()
        point, target = self.sample, self._remark
        self.cancel()
        if point is not None:
            commit_sample(c, point, fft=self.fft)
        elif target is not None:
            for i, remark in enumerate(self._labels()):
                if remark is target:
                    if self.fft:
                        c._remove_remark(remark)
                    else:
                        c._annotations._remove_remark_by_index(i)
                    break

    def paintEvent(self, event):
        if _TIME_CAPTURE.get() or (self.sample is None and self._remark is None):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(-self._origin)
        fill = QColor(PLOT_COLORS["PLOT_LABEL_FILL"])
        ink = QColor(PLOT_COLORS["PLOT_READOUT_TEXT"])
        painter.setBrush(fill)
        if self.sample is None:
            painter.setPen(ink)
            painter.drawEllipse(self.action_rect.adjusted(1, 1, -1, -1))
            painter.drawText(self.action_rect, Qt.AlignCenter, "×")
        else:
            color = QColor(self.sample.color)
            painter.setPen(color)
            painter.drawEllipse(self.sample.pos, 4., 4.)
            painter.drawRoundedRect(self._body.adjusted(1, 1, -1, -1), 5, 5)
            painter.setPen(ink)
            fm = painter.fontMetrics()
            for i, text in enumerate((self.sample.name, self._value)):
                text = fm.elidedText(text, Qt.ElideMiddle, self._body.width() - 43)
                painter.drawText(self._text_x, self._body.y() + 6 + fm.ascent() + i * fm.height(), text)
            icon_color = page_accent_colors("fft" if self.fft else "time").ink
            if not self._icon or self._icon[0] != icon_color:
                self._icon = (icon_color, Icons.annotate(QColor(icon_color)))
            self._icon[1].paint(painter, self.action_rect.adjusted(4, 4, -4, -4))
        painter.end()
