"""Presentation-only viewport for a time-domain stack of existing axes."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import ceil
import os
import sys
from typing import NamedTuple

from PyQt5.QtCore import QElapsedTimer, QEvent, QPointF, QRect, QRectF, QSignalBlocker, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetricsF, QMouseEvent, QPainter, QPen
from PyQt5.QtWidgets import QStyleOptionGraphicsItem, QWidget

from . import _binding  # noqa: F401

from pyqtgraph import Point

from mf4_analyzer.ui_kit import native_window
from mf4_analyzer.ui_kit.themes.active import CONTROL_COLORS

from ._backref import _CanvasBackref
from .fonts import _pg_chart_font
from .remarks import RemarkLabel
from .subplot_scrollbar import SubplotScrollBar
from .viewbox import _WheelDeltaGraphicsLayoutWidget

_PRESS_EVENTS = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)
POINTER_EVENTS = (*_PRESS_EVENTS, QEvent.MouseMove, QEvent.MouseButtonRelease,
                  QEvent.ContextMenu)


def _opens_chart_options(event):
    return event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton


def rows_per_screen(available, count, floor, choice, *, title=0):
    """Count complete rows. Title space is added after applying each floor."""
    if count < 1:
        return 0
    if choice != "auto":
        return max(1, min(count, choice, int(available / (floor + title))))
    compact = max(floor, 108) + title
    if available >= count * compact:
        return count
    comfortable = max(floor, 124) + title
    return max(1, min(int(available / comfortable + .5), int(available / compact)))


@dataclass(frozen=True)
class SubplotRow:
    identity: tuple
    members: tuple[str, ...]
    keys: tuple[str, ...]  # Cursor-eligible curves, excluding hidden companions.


@dataclass(frozen=True)
class RowAnchor:
    rows: tuple[SubplotRow, ...]
    index: int
    fraction: float

    def resolve(self, rows):
        """Match the previous top row, then surviving members or neighbours."""
        if not rows or not self.rows:
            return 0, 0.0
        by_id = {row.identity: i for i, row in enumerate(rows)}
        by_key = {key: i for i, row in enumerate(rows) for key in row.members}
        for old in (*range(self.index, len(self.rows)), *range(self.index - 1, -1, -1)):
            row = self.rows[old]
            index = by_id.get(row.identity)
            if index is None:
                index = next((by_key[k] for k in row.members if k in by_key), None)
            if index is not None:
                return index, self.fraction if old == self.index else 0.0
        return 0, 0.0


class _ResizeOrigin(NamedTuple):
    capacity: int
    scroll: int
    maximum: int


class _RowsPreview(NamedTuple):
    choice: str | int
    anchor: RowAnchor | None
    scroll: int
    original_height: float


class TimeGraphicsLayout(_WheelDeltaGraphicsLayoutWidget):
    """Paint the actual last row's X axis at the viewport edge, at 1:1 scale."""

    def coalesce_resize_paint(self):
        """Let the explicit resize repaint cover this turn's scene invalidations."""
        if self.viewportUpdateMode() != self.MinimalViewportUpdate:
            return
        # GraphicsView updates its matrix twice while resizing. The queued
        # scene update otherwise paints the same curves again, sometimes
        # after Windows has already changed the client size a second time.
        self.setViewportUpdateMode(self.NoViewportUpdate)
        self.viewport().update()
        QTimer.singleShot(0, self._restore_viewport_updates)

    def _restore_viewport_updates(self):
        if self.viewportUpdateMode() == self.NoViewportUpdate:
            self.setViewportUpdateMode(self.MinimalViewportUpdate)

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        self._owner_canvas._subplot_viewport.paint_axis(painter, rect)


class _WaveformOutline(QWidget):
    """Short-lived navigation feedback outside the captured graphics scene."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._ring = None
        self.hide()

    def flash(self, rect, ring=None):
        self._ring = ring
        self.setGeometry(rect)
        self.show()
        self.raise_()
        self._timer.start(450 if ring is not None else 900)
        self.update()

    def dismiss(self):
        self._timer.stop()
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._ring is None:
            painter.setPen(QPen(QColor(CONTROL_COLORS["CONTROL_ACCENT"]), 2))
            painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
        else:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(self._ring, 2))
            painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))
        painter.end()


class SubplotViewport(_CanvasBackref):
    _owned_names = frozenset({
        "enabled", "rows", "bar", "rows_choice", "_preview", "row_height", "_spans", "_offset_anchor",
        "_scope", "_active", "_frame", "_idle", "_last_sent", "_band",
        "_last_projection", "_outline", "_band_press", "_resize_origin",
    })

    def __init__(self, canvas):
        super().__init__(canvas)
        # Allow a process-local fallback for comparing legacy layouts.
        self.enabled = os.getenv("TRACELAB_TIME_SCROLL", "1") != "0"
        self.rows = ()
        self._spans = ()
        self._offset_anchor = None
        self._resize_origin = None
        self._scope = None
        self._last_sent = None
        self._active = ()
        self._band = 0
        # Who owns the pressed mouse: None for the plot, True for the fixed X
        # axis, False for the empty corner beside it.
        self._band_press = None
        self.row_height = 0.0
        self.rows_choice = "auto"
        self._preview = None
        self.bar = SubplotScrollBar(canvas)
        canvas.markup_revision_changed.connect(self.bar.update)
        self._outline = _WaveformOutline(canvas)
        self.bar.setRange(0, 0)
        self.bar.valueChanged.connect(self._scroll)
        self._frame = QTimer(canvas)
        self._frame.setSingleShot(True)
        self._frame.setTimerType(Qt.PreciseTimer)
        self._last_projection = QElapsedTimer()
        self._frame.timeout.connect(self._notify)
        self._idle = QTimer(canvas)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self._on_scroll_idle)
        self._glw.sigDeviceRangeChanged.connect(self._on_resize)

    def clear(self):
        self._resize_origin = None
        self._preview = None
        self._outline.dismiss()
        self._idle.stop()
        self._frame.stop()
        self._last_projection.invalidate()
        self._last_sent = None
        self._offset_anchor = None
        self.rows = ()
        self.bar.reset_gesture()
        self._release()

    def _release(self):
        if not self._band:
            return
        self._band = 0
        self.bar.reset_gesture()
        self.bar.hide()
        self.bar.setRange(0, 0)
        self._spans = ()
        self._scope = None
        self._active = ()
        self.row_height = 0.0
        bounds = QRectF(self._glw.viewport().rect())
        self._glw.ci.setGeometry(bounds)
        self._glw.setSceneRect(bounds)

    def anchor(self):
        if self._preview is not None:
            return self._preview.anchor
        if not self._spans:
            return None
        pos = self.bar.value()
        for i, (top, bottom) in enumerate(self._spans):
            if bottom > pos:
                return RowAnchor(self.rows, i, max(0, pos - top) / (bottom - top))
        return None

    def _anchor_position(self, anchor):
        if not anchor:
            return 0
        index, fraction = anchor.resolve(self.rows)
        top, bottom = self._spans[index]
        return round(top + fraction * (bottom - top)) if fraction or index else 0

    def restore_anchor(self, anchor):
        """Project an incoming View without replaying the outgoing gesture."""
        self._resize_origin = None
        self._outline.dismiss()
        self._idle.stop()
        if not self._spans:
            return None
        self.bar.reset_gesture()
        with QSignalBlocker(self.bar):
            self.bar.setValue(self._anchor_position(anchor))
        self._move_scene()
        self._finish_scroll()
        return self.anchor()

    def bind(self, anchor=None):
        """Use the actual axes, including empty rows and shared-axis curves."""
        self._resize_origin = None
        self._outline.dismiss()
        self.bar.reset_gesture()
        if not self.enabled:
            return
        self._offset_anchor = anchor or self.anchor()
        self._preview = None
        members = {}
        for key, _, (handle, line) in self._channel_lines.composite_items():
            members.setdefault(handle, []).append((key, line.plot_data_item.isVisible()))
        rows = []
        for handle in self.axes_list:
            curves = members.get(handle, ())
            keys = tuple(key for key, _ in curves)
            identity = (getattr(handle, "axis_group", None), keys,
                        getattr(handle, "placeholder_key", None))
            rows.append(SubplotRow(identity, keys, tuple(k for k, visible in curves if visible)))
        self.rows = tuple(rows)

    def remark_rows(self):
        """Group only the currently projected artists by their actual axes."""
        groups = {}
        if self._band and self._annotations.remarks:
            rows = {handle.view_box: i for i, handle in enumerate(self.axes_list)}
            for mark in self._annotations.remarks:
                row = rows.get(mark["vb"])
                if row is not None:
                    groups.setdefault(row, []).append(mark)
        return groups

    def reveal(self, handle, remark=None):
        """Keep a fully visible row still. Center clipped rows within scroll limits."""
        box = handle.view_box.sceneBoundingRect()
        if self._band:
            self.bar.reset_gesture()
            top, height = self.bar.value(), self.bar.pageStep()
            if box.top() < top - 1 or box.bottom() > top + height + 1:
                self.bar.setValue(round(box.center().y() - height / 2))
        bounds = self.host_rect() or self._glw.viewport().rect()
        if remark is not None:
            point = QPointF(remark["data_x"], remark["data_y"])
            scene = handle.view_box.mapViewToScene(point)
            pos = self._glw.mapFromScene(scene)
            if box.contains(scene) and bounds.contains(pos):
                self._outline.flash(QRect(pos.x() - 10, pos.y() - 10, 21, 21),
                                    remark["dot"].opts["brush"].color())
                return
        rect = self._glw.mapFromScene(box).boundingRect()
        self._outline.flash(rect.intersected(bounds))

    def has_navigation_chrome(self):
        return bool(self._band) or self._outline.isVisible()

    @property
    def previewing(self):
        return self._preview is not None

    def preview_rows(self, choice):
        if not self.rows or not self.enabled:
            return
        if self.rows_choice == choice:
            self.end_preview()
            return
        if self._preview is not None and self._preview.choice == choice:
            return
        self._idle.stop()
        if self._preview is None:
            self._begin_subplot_preview()
            self._preview = _RowsPreview(choice, self.anchor(), self.bar.value(), self.row_height)
        else:
            self._preview = self._preview._replace(choice=choice)
        self._layout_rows()
        self._annotations.fit_preview_labels(visible_only=True)

    def end_preview(self):
        if self._preview is not None:
            # Keep idle placement suspended right through rollback, including
            # when an outside press is still held and would suppress a settle.
            self._preview = self._preview._replace(choice=self.rows_choice)
            try:
                self._layout_rows()
                self._annotations.fit_preview_labels(visible_only=False)
            finally:
                self._preview = None
                self.schedule_idle_quality()

    def set_rows_choice(self, choice):
        if self.rows_choice == choice:
            self.end_preview()
            return
        preview = self._preview
        already_shown = preview is not None and preview.choice == choice
        old_height = self.row_height
        if preview is not None:
            old_height = preview.original_height
            if not already_shown:
                self._offset_anchor = preview.anchor
            self._preview = None
        self.rows_choice = choice
        if self.enabled and self.rows:
            self._idle.stop()
            if not already_shown:
                self._layout_rows()
            if self.row_height != old_height:
                self._settle_subplot_rows()
            elif preview is not None:
                self.schedule_idle_quality()
            self._annotations.settle_labels()
            self.subplot_anchor_changed.emit(self.anchor())
            if self.isVisible():
                self.subplot_position_settled.emit()

    def _on_resize(self):
        # GraphicsView.resizeEvent calls updateMatrix twice. The second pass
        # resets the scene rect but leaves the expanded central widget intact.
        # Restore only its translation, without settling all axes twice.
        if self._band and self._offset_anchor is None:
            size = self._glw.viewport().size()
            if (self.bar.height() + self._band == size.height()
                    and self.bar.x() + self.bar.WIDTH == size.width()
                    and self._glw.ci.geometry().height() == size.height() + self.bar.maximum()):
                self._move_scene()
                return
        self._layout_rows()

    def _layout_rows(self):
        if self.rows:
            self.layout()
            if not self._band:
                self._fit_subplot_badges()

    def _row_budget(self):
        height = self._glw.viewport().height()
        axis = self.axes_list[-1].plot_item.getAxis("bottom")
        band = min(height - 1, ceil(axis.height()) + 3)
        line = QFontMetricsF(_pg_chart_font()).height()
        titles = sum(h.plot_item.titleLabel.height() for h in self.axes_list
                     if h.plot_item.titleLabel.isVisible())
        return height - band, ceil(4 * line + 12), titles / len(self.rows)

    def rows_info(self):
        """Total, automatic and maximum selectable rows for this pane."""
        count = len(self.rows)
        if not count or count != len(self.axes_list):
            return 0, 0, 0
        available, floor, title = self._row_budget()
        return (count, rows_per_screen(available, count, floor, "auto", title=title),
                rows_per_screen(available, count, floor, 12, title=title))

    def layout(self):
        self._outline.dismiss()
        if not self.enabled or not self.rows:
            return
        view = self._glw
        width, height = view.viewport().width(), view.viewport().height()
        count = len(self.rows)
        if count != len(self.axes_list) or width <= 0 or height <= 0:
            return
        anchor = self._offset_anchor or self.anchor()
        self._offset_anchor = None
        available, floor, title = self._row_budget()
        choice = self.rows_choice if self._preview is None else self._preview.choice
        if (sys.platform == "win32" and self._preview is None
                and native_window.in_live_resize(view)):
            # Keep the same rows while the border crosses auto-fit thresholds.
            # The existing resize settle applies the final preference. Always
            # respect the minimum readable height, even during a large shrink.
            if self._resize_origin is None:
                shown = round(self.bar.pageStep() / self.row_height) if self._band else count
                self._resize_origin = _ResizeOrigin(shown, self.bar.value(), self.bar.maximum())
            choice = self._resize_origin.capacity
        else:
            self._resize_origin = None
        capacity = rows_per_screen(available, count, floor, choice, title=title)
        if count <= capacity or width <= self.bar.WIDTH:
            self._release()
            self._notify_later()
            return

        self._band = height - available
        self.row_height = available / capacity
        extra = round(count * self.row_height - available)
        plot_width = width - self.bar.WIDTH
        view.ci.setGeometry(QRectF(0, 0, plot_width, height + extra))
        self._settle_layout()
        self._spans = tuple(
            (rect.top(), rect.bottom())
            for rect in (h.view_box.sceneBoundingRect() for h in self.axes_list)
        )
        with QSignalBlocker(self.bar):
            self.bar.setGeometry(plot_width, 0, self.bar.WIDTH, available)
            self.bar.setPageStep(available)
            self.bar.setSingleStep(round(self.row_height / 3))
            self.bar.setRange(0, extra)
            # A RowAnchor cannot represent pixels in the gap between plots.
            rollback = self._preview is not None and choice == self.rows_choice
            origin = self._resize_origin
            if origin and origin.capacity == capacity and origin.maximum:
                # Reproject the original thumb position. Feeding each rounded
                # offset back into the next resize accumulates pixel drift.
                self.bar.setValue(round(origin.scroll * extra / origin.maximum))
            else:
                self.bar.setValue(self._preview.scroll if rollback else self._anchor_position(anchor))
        self._fit_subplot_badges()
        self.bar.show()
        self.bar.raise_()
        self._move_scene()
        self._finish_scroll()

    def prepare_label(self, item):
        """Keep the viewport translation on a TextItem's very first paint."""
        if not self.enabled:
            return
        scene = item.scene()
        # pyqtgraph 0.13/0.14 binds lazily in TextItem.paint, then replaces
        # the painter's *viewport* transform with the scene transform. Bind
        # once here so a newly revealed badge/remark keeps its fill in place.
        if scene is not None and getattr(item, "_lastScene", scene) is None:
            scene.sigPrepareForPaint.connect(item.updateTransform)
            item._lastScene = scene
            item.updateTransform()

    def _move_scene(self):
        # The native QGraphicsView mapping moves curves, scene-level badges,
        # markers and hit tests together without a range or layout mutation.
        view = self._glw
        view.setSceneRect(0, self.bar.value(), view.viewport().width(), view.viewport().height())
        focus = view.scene().focusItem()
        if isinstance(focus, RemarkLabel) and not focus.visible_in_plot(self.host_rect()):
            focus.clearFocus()
        view.viewport().update()

    def _scroll(self, value):
        self._resize_origin = None
        if self._band:
            self._outline.dismiss()
            self._cursor.cancel_pending_hover()
            self._move_scene()
            self._select_rows(moving=True)
            if self._preview is None:
                self._idle.start(85)
                self.subplot_anchor_changed.emit(self.anchor())

    def _finish_scroll(self):
        if self._band:
            self._select_rows(moving=False)

    def _on_scroll_idle(self):
        self._finish_scroll()
        # The settled half-row rule can change the membership once more.
        # Publish this projection before capture observers see the final frame.
        self._frame.stop()
        self._notify()
        # A small movement changes the captured pixels even if no row crossed
        # the cursor threshold. Layout/restore calls _finish_scroll directly.
        if self._band and self.isVisible():
            self.subplot_position_settled.emit()

    def _select_rows(self, *, moving):
        start = self.bar.value()
        length = self.bar.pageStep()
        active = []
        for index, (top, bottom) in enumerate(self._spans):
            if top >= start + length:
                break
            if bottom <= start:
                continue
            visible = min(bottom, start + length) - max(top, start)
            threshold = .5
            if moving:
                threshold = .45 if index in self._active else .55
            if visible >= threshold * min(length, bottom - top):
                active.append(index)
        self._active = tuple(active)
        self._scope = tuple(key for i in active for key in self.rows[i].keys)
        self._notify_later()

    def _notify_later(self):
        if self._scope != self._last_sent and not self._frame.isActive():
            # Rate-limit starts, not completions. Long labels can take an
            # entire frame to project. Don't charge another 16 ms after that.
            elapsed = self._last_projection.elapsed() if self._last_projection.isValid() else 16
            self._frame.start(max(0, 16 - elapsed))

    def _notify(self):
        if self._scope != self._last_sent:
            self._last_sent = self._scope
            self._last_projection.start()
            self.subplot_scope_changed.emit()

    def cursor_keys(self):
        return self._scope

    def range_text(self):
        if not self._active:
            return f"共 {len(self.rows)} 行"
        return f"第 {self._active[0] + 1}–{self._active[-1] + 1} 行，共 {len(self.rows)} 行"

    def wheel_axis_pairs(self):
        """Include clipped rows, even below the cursor readout threshold."""
        handles = self.axes_list
        start, end = 0, len(handles)
        if self._spans:
            top = self.bar.value()
            start = max(0, bisect_right(self._spans, (top, float("inf"))) - 1)
            end = bisect_right(self._spans, (top + self.bar.pageStep(),))
        for index in range(start, end):
            handle = handles[index]
            yield index, (handle.view_box, handle.y_axis_item())

    def host_rect(self):
        if self._band:
            return QRect(0, 0, self.bar.x(), self.bar.pageStep())
        return None

    def axis_rect(self):
        if self._band:
            axis = self.axes_list[-1].plot_item.getAxis("bottom")
            rect = axis.mapRectToScene(axis.rect()).toAlignedRect()
            rect.moveTop(self.bar.pageStep())
            return rect
        return None

    def band_event(self, event):
        """Route ``POINTER_EVENTS`` around the rows hidden under the fixed band.

        Returns ``event`` itself when it belongs to the plot, None when nothing
        may react, or a copy placed below the last row for the shared X axis.
        Ownership is decided by the first button down and kept until the last
        one is up, so a drag may cross the band's edge in either direction.
        """
        kind = event.type()
        inside = bool(self._band) and event.pos().y() >= self.bar.pageStep()
        if kind == QEvent.ContextMenu:
            # pyqtgraph opens its menu from the right click, not from here.
            return None if inside else event
        if kind in _PRESS_EVENTS and not int(event.buttons()) & ~int(event.button()):
            # Deciding on every first button also recovers from a release that
            # went to a dialog.
            axis = self.axis_rect() if inside else None
            self._band_press = (
                axis.left() <= event.pos().x() <= axis.right() if inside else None
            )
        elif kind == QEvent.MouseMove and not event.buttons():
            self._band_press = None
            return None if inside else event
        owner = self._band_press
        if not event.buttons():
            self._band_press = None
        if owner is None:
            # A second button must not join a plot drag from over the band.
            return None if inside and kind in _PRESS_EVENTS else event
        if not owner and not _opens_chart_options(event):
            return None
        # Qt hit-tests with the global position, so that has to move as well.
        below = self._below_rows()
        return QMouseEvent(
            kind, event.localPos() + below, event.windowPos() + below,
            event.screenPos() + below, event.button(), event.buttons(),
            event.modifiers(), event.source(),
        )

    def _below_rows(self):
        """Offset from a band pixel to empty scene space under the last row."""
        return QPointF(0, self.bar.maximum() - self.bar.value() + self._band)

    def send_to_axis(self, event):
        """Deliver a ``band_event`` copy to the native X axis and nothing else.

        pyqtgraph hands drags and clicks to ``dragItem`` without a hit test.
        Set it per event, so a lost release cannot redirect later gestures.
        """
        if _opens_chart_options(event):
            return  # The canvas has shown the dialog, which may eat the release.
        scene = self._glw.scene()
        scene.dragItem = (
            self.axes_list[-1].plot_item.getAxis("bottom") if self.axes_list else None
        )
        try:
            self._glw.viewportEvent(event)
            if event.type() in _PRESS_EVENTS and scene.clickEvents:
                # The context menu opens at the recorded press.
                scene.clickEvents[-1]._screenPos = Point(event.screenPos() - self._below_rows())
        finally:
            scene.dragItem = None

    def paint_axis(self, painter, exposed):
        # At the very bottom the native axis is already in place. Painting
        # over it would erase the last ViewBox's one-pixel bottom frame.
        if not self._band or self.bar.value() == self.bar.maximum():
            return
        dest = QRectF(0, self.bar.value() + self.bar.pageStep(),
                      self._glw.viewport().width(), self._band)
        if not exposed.intersects(dest):
            return
        # Paint only the native AxisItem and its label. Rendering a slice
        # of the whole scene here also repaints the last row's frame and Y
        # labels (their bounding rects include grid and tick overhang).
        axis = self.axes_list[-1].plot_item.getAxis("bottom")
        painter.save()
        try:
            painter.setClipRect(dest, Qt.IntersectClip)
            painter.fillRect(dest, self._glw.backgroundBrush())
            painter.translate(0, self.bar.value() - self.bar.maximum())
            for item in (axis, axis.label):
                if item.isVisible():
                    painter.save()
                    try:
                        painter.setWorldTransform(item.sceneTransform(), True)
                        item.paint(painter, QStyleOptionGraphicsItem(), self._glw.viewport())
                    finally:
                        painter.restore()
        finally:
            painter.restore()
