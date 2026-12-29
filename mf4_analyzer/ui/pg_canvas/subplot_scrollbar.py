"""Input boundary between the time-domain Y axes and the subplot scroll rail."""

from __future__ import annotations

from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QColor, QMouseEvent, QPainter
from PyQt5.QtWidgets import QApplication, QScrollBar, QStyle, QStyleOptionSlider, QToolTip

from mf4_analyzer.ui.plot_helpers import resolve_cursor_source_label
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS, SURFACE_COLORS

from .time_wheel import TimeWheelGesture


class SubplotScrollBar(QScrollBar):
    """Keep the native slider and its drag geometry, painting a slimmer thumb."""

    WIDTH = 14

    def __init__(self, canvas):
        super().__init__(Qt.Vertical, canvas)
        self.setFixedWidth(self.WIDTH)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("上下浏览分屏波形")
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self._wheel = TimeWheelGesture()
        self._pressed_mark = None
        self.hide()
        # Non-overflowing rows and overlays still have per-channel axes.
        for target in self._targets():
            target.installEventFilter(self)

    def reset_gesture(self):
        self._pressed_mark = None
        self._wheel.reset()
        if self.isSliderDown():
            self.setSliderDown(False)
            QToolTip.hideText()

    def _targets(self):
        canvas = self.parentWidget()
        return canvas, canvas._glw, canvas._glw.viewport()

    def hideEvent(self, event):
        self.reset_gesture()
        super().hideEvent(event)

    def _slider_rect(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(
            QStyle.CC_ScrollBar, option, QStyle.SC_ScrollBarSlider, self,
        )

    def remark_points(self):
        """Place live marks in X order within each row's share of the rail."""
        view = self.parentWidget()._subplot_viewport
        if not view.rows or not self.isVisible():
            return []
        height = self.height() / len(view.rows)
        points = {}
        for index, row in view.remark_rows().items():
            row.sort(key=lambda mark: mark["data_x"])
            # The free space above and below the group costs one more gap.
            groups = [row] if height / (len(row) + 1) < 6 else [[mark] for mark in row]
            for i, marks in enumerate(groups, 1):
                y = round(height * (index + i / (len(groups) + 1)))
                y = max(3, min(y, self.height() - 3))
                points.setdefault(y, []).extend(marks)
        return [(QPoint(3, y), marks) for y, marks in points.items()]

    def _marks_at(self, pos):
        best, nearest = float("inf"), ()
        if pos.x() <= 6:
            for center, marks in self.remark_points():
                delta = pos - center
                distance = delta.x() ** 2 + delta.y() ** 2
                if distance <= 9 and distance < best:
                    best, nearest = distance, marks
        return nearest

    def _mark_tip(self, marks):
        resolver = self.parentWidget()._cursor._source_label_resolver
        sources = dict.fromkeys(mark["source"][0] for mark in marks if mark.get("source"))
        numbers = {key: i for i, key in enumerate(sources, 1)}
        tips = []
        for mark in marks:
            source = mark.get("source")
            label, name = resolve_cursor_source_label(source[1] if source else "", source, resolver)
            if source and len(numbers) > 1:
                source_name = f"来源 {numbers[source[0]]}"
                name = " · ".join(filter(None, (source_name, label, name)))
            elif label:
                name = f"{label} · {name}"
            value = mark["text"].textItem.toPlainText().replace("\n", "  ")
            tips.append(f"{name}  {value}")
        return "\n".join(tips)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(PLOT_COLORS["PLOT_BG"]))
        active = self.underMouse() or self.isSliderDown()
        width = 8 if active else 5
        thumb = self._slider_rect()
        points = self.remark_points()
        thumb.setX((self.width() - width) // 2 + (3 if points else 0))
        thumb.setWidth(width)
        token = "SURFACE_SCROLL_HANDLE_HOVER" if active else "SURFACE_SCROLL_HANDLE"
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(SURFACE_COLORS[token]))
        painter.drawRoundedRect(thumb, width / 2, width / 2)
        for center, marks in points:
            painter.setBrush(marks[0]["dot"].opts["brush"])
            painter.drawEllipse(center, 3, 3)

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
            marks = self._marks_at(event.pos())
            if marks and not self.isSliderDown():
                QToolTip.showText(event.globalPos(), self._mark_tip(marks), self)
            elif self._over_slider(event.pos()):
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
        marks = self._marks_at(event.pos())
        if marks:
            self._pressed_mark = marks[0]
        if self._over_slider(event.pos()):
            # Native/QSS groove margins must not shrink the 14 px drag area.
            point = QPointF(self._slider_rect().center().x(), event.y())
            super().mousePressEvent(QMouseEvent(
                event.type(), point, event.button(), event.buttons(), event.modifiers(),
            ))
            if not marks:
                self._show_range()
        elif not marks:
            self._page(-1 if event.y() < self._slider_rect().top() else 1)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._pressed_mark = None
            super().mouseMoveEvent(event)
            self._show_range()

    def mouseReleaseEvent(self, event):
        mark = self._pressed_mark
        super().mouseReleaseEvent(event)
        self.reset_gesture()
        QToolTip.hideText()
        if (event.button() == Qt.LeftButton and mark is not None
                and any(it is mark for it in self._marks_at(event.pos()))):
            canvas = self.parentWidget()
            for handle in canvas.axes_list:
                if handle.view_box is mark["vb"]:
                    canvas._subplot_viewport.reveal(handle, mark)
                    break

    def _page(self, direction):
        row = round(self.parentWidget()._subplot_viewport.row_height)
        self.setValue(self.value() + direction * max(row, self.pageStep() - row))

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Wheel and obj is self.parentWidget()._glw.viewport():
            return self._route_wheel(event, on_rail=False)
        if kind in (QEvent.FocusOut, QEvent.WindowDeactivate, QEvent.Hide):
            self.reset_gesture()
        if (kind != QEvent.KeyPress or not self.isVisible()
                or event.modifiers() != Qt.NoModifier
                or QApplication.focusWidget() not in self._targets()
                or QApplication.activePopupWidget() is not None):
            return False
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
        canvas = self.parentWidget()
        # Both rail and viewport wheel events can move rows before the
        # canvas event filter sees them.
        canvas._curve_hover.settle_wheel(event)
        visible = self.isVisible()
        fixed = visible and not on_rail and event.pos().y() >= self.height()
        if self.isSliderDown() or event.buttons():
            event.accept()
            return True
        # While picking, plain wheel over a plot zooms X, even in a stack.
        if (not on_rail and not fixed and canvas.align_pick.active
                and event.modifiers() == Qt.NoModifier and canvas.align_pick.zoom(event)):
            return True
        if self._wheel.route(
            canvas, event,
            canvas._subplot_viewport.wheel_axis_pairs(),
            bar=self if visible else None, on_rail=on_rail, fixed=fixed,
        ):
            return True
        if not (event.angleDelta().y() or event.pixelDelta().y()):
            event.accept()
            return True
        if fixed:
            self._axis_wheel(event)
        elif not on_rail and event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return False  # Preserve native scene routing for X/Y zoom.
        event.accept()
        return True
