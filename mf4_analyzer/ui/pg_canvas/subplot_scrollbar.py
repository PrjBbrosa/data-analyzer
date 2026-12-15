"""Input boundary between the time-domain Y axes and the subplot scroll rail."""

from __future__ import annotations

import time

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QColor, QMouseEvent, QPainter, QWheelEvent
from PyQt5.QtWidgets import QApplication, QScrollBar, QStyle, QStyleOptionSlider, QToolTip

from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS, SURFACE_COLORS


class SubplotScrollBar(QScrollBar):
    """Keep the native slider and its drag geometry, painting a slimmer thumb."""

    WIDTH = 14
    # Devices without scroll phases still send a series of closely spaced
    # events. Keep a brief ownership window when crossing the right edge.
    _WHEEL_GAP = 0.12

    def __init__(self, canvas):
        super().__init__(Qt.Vertical, canvas)
        self.setFixedWidth(self.WIDTH)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("上下浏览分屏波形")
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self._space_down = False
        self._surface = None
        self._plot_pos = None
        self._last_wheel = 0.0
        self._remainder = 0.0
        self.hide()

    def reset_gesture(self):
        self._space_down = False
        self._surface = None
        self._plot_pos = None
        self._remainder = 0.0
        if self.isSliderDown():
            self.setSliderDown(False)
            QToolTip.hideText()

    def _targets(self):
        canvas = self.parentWidget()
        return canvas, canvas._glw, canvas._glw.viewport()

    def showEvent(self, event):
        super().showEvent(event)
        for target in self._targets():
            target.installEventFilter(self)

    def hideEvent(self, event):
        self.reset_gesture()
        # On final teardown the parent's Python wrapper can already be gone.
        # QObject removes the filters itself in that case.
        glw = getattr(self.parentWidget(), "_glw", None)
        if glw is not None and not sip.isdeleted(glw):
            for target in self._targets():
                target.removeEventFilter(self)
        super().hideEvent(event)

    def _slider_rect(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(
            QStyle.CC_ScrollBar, option, QStyle.SC_ScrollBarSlider, self,
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(PLOT_COLORS["PLOT_BG"]))
        active = self.underMouse() or self.isSliderDown()
        width = 8 if active else 5
        thumb = self._slider_rect()
        thumb.setX((self.width() - width) // 2)
        thumb.setWidth(width)
        token = "SURFACE_SCROLL_HANDLE_HOVER" if active else "SURFACE_SCROLL_HANDLE"
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(SURFACE_COLORS[token]))
        painter.drawRoundedRect(thumb, width / 2, width / 2)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def _show_range(self):
        # Thumb drags can cross into the plot. Keep the label by the rail.
        pos = self.mapToGlobal(QPoint(self.width(), self._slider_rect().center().y()))
        QToolTip.showText(pos, self.parentWidget()._subplot_viewport.range_text(), self)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            if self._over_slider(event.pos()):
                self._show_range()
            return True
        return super().event(event)

    def _over_slider(self, point):
        rect = self._slider_rect()
        return rect.top() <= point.y() <= rect.bottom()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        self.reset_gesture()
        if self._over_slider(event.pos()):
            # Native/QSS groove margins must not shrink the 14 px drag area.
            point = QPointF(self._slider_rect().center().x(), event.y())
            super().mousePressEvent(QMouseEvent(
                event.type(), point, event.button(), event.buttons(), event.modifiers(),
            ))
            self._show_range()
        else:
            self._page(-1 if event.y() < self._slider_rect().top() else 1)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            super().mouseMoveEvent(event)
            self._show_range()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.reset_gesture()
        QToolTip.hideText()

    def _page(self, direction):
        row = round(self.parentWidget()._subplot_viewport.row_height)
        self.setValue(self.value() + direction * max(row, self.pageStep() - row))

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Wheel and obj is self.parentWidget()._glw.viewport():
            return self._route_wheel(event, on_rail=False)
        if kind in (QEvent.FocusOut, QEvent.WindowDeactivate):
            self.reset_gesture()
        if kind == QEvent.KeyRelease and event.key() == Qt.Key_Space and self._space_down:
            # Keep the wheel owner until ScrollEnd, including trackpad inertia.
            if not event.isAutoRepeat():
                self._space_down = False
            event.accept()
            return True
        if (kind != QEvent.KeyPress or event.modifiers() != Qt.NoModifier
                or QApplication.focusWidget() not in self._targets()
                or QApplication.activePopupWidget() is not None):
            return False
        if event.key() == Qt.Key_Space:
            if not event.isAutoRepeat():
                self._space_down = True
            event.accept()
            return True
        if event.key() in (Qt.Key_PageUp, Qt.Key_PageDown):
            self._page(1 if event.key() == Qt.Key_PageDown else -1)
            event.accept()
            return True
        return False

    def wheelEvent(self, event):
        self._route_wheel(event, on_rail=True)

    def _axis_wheel(self, event):
        # The fixed X band is painted over other scene rows. Passing this
        # through to the scene would let an invisible ViewBox pan/zoom Y.
        canvas = self.parentWidget()
        if (event.modifiers() & Qt.ControlModifier
                and canvas.subplot_axis_rect().contains(event.pos())):
            scene = canvas._glw.mapToScene(event.pos())
            box = canvas._primary_xaxis_ax.view_box
            canvas._handle_wheel_dispatch(
                delta=event.angleDelta().y() or event.pixelDelta().y(),
                modifiers=event.modifiers(), x_pos=box.mapSceneToView(scene).x(),
                y_pos=0.0, view_box=box, scene_pos=scene, axis=0,
            )

    def _route_wheel(self, event, *, on_rail):
        """Lock trackpad gestures to the action selected at their start."""
        phase = event.phase()
        now = time.monotonic()
        on_axis = not on_rail and event.pos().y() >= self.height()
        surface = "rail" if on_rail else "axis" if on_axis else "plot"
        if surface == "plot" and self._space_down and not (event.modifiers() or event.buttons()):
            surface = "space"
        dy = event.pixelDelta().y()
        angle = event.angleDelta().y()
        # Mouse notches have no phases. Respond to a key change on the next
        # notch, but keep an unphased pixel tail scrolling after Space is up.
        key_change = (
            (self._surface == "plot" and surface == "space")
            or (self._surface == "space" and surface == "plot"
                and (event.modifiers() or (angle and not dy)))
        )
        if (self._surface is None or phase == Qt.ScrollBegin
                or (phase == Qt.NoScrollPhase
                    and (key_change or now - self._last_wheel > self._WHEEL_GAP))):
            self._surface = surface
            self._remainder = 0.0
        if not (on_rail or on_axis):
            self._plot_pos = event.pos()
        self._last_wheel = now
        owner = self._surface
        if phase == Qt.ScrollEnd:
            self._surface = None
        browsing = owner in ("rail", "space")
        if (not (dy or angle) or self.isSliderDown()
                or ((on_rail or browsing) and (event.modifiers() or event.buttons()))):
            event.accept()
            return True
        if browsing:
            step = dy or angle * self.singleStep() / 120.0
            distance = self._remainder - step
            pixels = round(distance)
            self._remainder = distance - pixels
            self.setValue(self.value() + pixels)
        elif on_axis:
            self._axis_wheel(event)
        elif owner == "plot" and on_rail:
            # A trackpad gesture started on the plot. Continue the normal Qt
            # scene route at its last plot position, not at the rail's x=0.
            viewport = self.parentWidget()._glw.viewport()
            pos = self._plot_pos
            forwarded = QWheelEvent(
                QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
                event.pixelDelta(), event.angleDelta(), event.buttons(),
                event.modifiers(), phase, event.inverted(), event.source(),
            )
            QApplication.sendEvent(viewport, forwarded)
        elif owner == "plot":
            return False
        event.accept()
        return True
