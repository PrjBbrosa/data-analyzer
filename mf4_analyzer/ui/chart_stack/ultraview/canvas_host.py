"""Canvas content host with non-layout-participating sibling overlays.

``set_canvas_widget`` fills the complete host. Registered overlays are
direct children of this host and never enter a layout, so opening a library
or a popover cannot reflow or resize the board viewport. The page remains
responsible for deciding which panel is active and where it should sit.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence

from PyQt5.QtCore import QEvent, QPointF, QPropertyAnimation, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QPainter, QPixmap
from PyQt5.QtWidgets import QFrame, QGraphicsOpacityEffect, QWidget

from mf4_analyzer.ui_kit.motion import MotionPolicy, resolve_policy

from .canvas_dots import DOT_PITCH_PX as _DOT_PITCH_PX, DotTileKey, build_dot_tile, dot_tile_key
from .chrome_common import _set_flag


_DPR_CHANGE_EVENT_TYPES = frozenset(
    value
    for value in (
        getattr(QEvent, "ScreenChangeInternal", None),
        getattr(QEvent, "DevicePixelRatioChange", None),
    )
    if value is not None
)

class CanvasHost(QFrame):
    """A canvas content host with non-layout-participating sibling overlays.

    ``set_canvas_widget`` fills the complete host.  Registered overlays are
    direct children of this host and never enter a layout, so opening a library
    or a popover cannot reflow or resize the board viewport.  The page remains
    responsible for deciding which panel is active and where it should sit.
    """

    overlay_opened = pyqtSignal(str)
    overlay_closed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewCanvasHost")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setProperty("surface", "canvas")
        self._canvas: QWidget | None = None
        self._overlays: dict[str, QWidget] = {}
        self._overlay_triggers: dict[str, QWidget | None] = {}
        self._overlay_close_on_canvas: dict[str, bool] = {}
        self._active_overlay: str | None = None
        self._fade = QPropertyAnimation(self)
        self._fade.setPropertyName(b"opacity")
        self._fade.setDuration(220)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.finished.connect(self._finish_fade)
        self._fade_enabled = False
        self._reduced_motion: bool | None = None
        self._dot_tile: QPixmap | None = None
        self._dot_tile_key: DotTileKey | None = None
        self._dot_tiles: OrderedDict[DotTileKey, QPixmap] = OrderedDict()
        self._dot_origin = (0.0, 0.0)
        self._dot_zoom = 1.0

    def canvas_widget(self) -> QWidget | None:
        return self._canvas

    def set_canvas_widget(self, widget: QWidget) -> None:
        """Install the one board content widget below every overlay."""
        if widget is self._canvas:
            return
        if self._canvas is not None:
            self._canvas.removeEventFilter(self)
            self._canvas.hide()
        widget.setParent(self)
        widget.installEventFilter(self)
        widget.show()
        self._canvas = widget
        widget.setGeometry(self.contentsRect())
        widget.lower()

    def _canvas_dpr(self) -> float:
        return max(1.0, float(self.devicePixelRatioF()))

    def _invalidate_canvas_background(self) -> None:
        self._dot_tiles.clear()
        self._dot_tile_key = None
        self._dot_tile = None
        self.update()

    def event(self, event) -> bool:  # noqa: N802
        if event.type() in _DPR_CHANGE_EVENT_TYPES:
            self._invalidate_canvas_background()
        return super().event(event)

    def register_overlay(
        self,
        overlay_id: str,
        widget: QWidget,
        *,
        trigger: QWidget | None = None,
        close_on_canvas_click: bool = True,
    ) -> None:
        """Register a stable overlay widget without taking ownership of state."""
        key = str(overlay_id)
        if not key:
            raise ValueError("overlay_id must not be empty")
        existing = self._overlays.get(key)
        if existing is not None and existing is not widget:
            raise ValueError(f"overlay already registered: {key}")
        widget.setParent(self)
        widget.setProperty("floatingOverlay", "true")
        widget.setProperty("overlayId", key)
        widget.hide()
        self._overlays[key] = widget
        self._overlay_triggers[key] = trigger
        self._overlay_close_on_canvas[key] = bool(close_on_canvas_click)

    def overlay_closes_on_canvas(self, overlay_id: str) -> bool:
        return bool(self._overlay_close_on_canvas.get(str(overlay_id), True))

    def set_overlay_close_on_canvas(self, overlay_id: str, close: bool) -> None:
        key = str(overlay_id)
        if key not in self._overlays:
            raise KeyError(key)
        self._overlay_close_on_canvas[key] = bool(close)

    def overlay(self, overlay_id: str) -> QWidget | None:
        return self._overlays.get(str(overlay_id))

    def overlay_trigger(self, overlay_id: str) -> QWidget | None:
        return self._overlay_triggers.get(str(overlay_id))

    def active_overlay(self) -> str | None:
        return self._active_overlay

    def set_motion_policy(self, policy: MotionPolicy | None) -> None:
        self._fade_enabled = resolve_policy(policy).interpolates()
        if not self._fade_enabled:
            self._finish_fade()

    def _fade_in(self, widget: QWidget) -> None:
        if not self._fade_enabled or widget.graphicsEffect() is not None:
            return
        if self._reduced_motion is None:
            from ...startup_splash import detect_system_reduced_motion
            self._reduced_motion = detect_system_reduced_motion()
        if self._reduced_motion:
            return
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        self._fade.setTargetObject(effect)
        self._fade.start()

    def _finish_fade(self) -> None:
        effect = self._fade.targetObject()
        if effect is not None:
            self._fade.stop()
            self._fade.setTargetObject(None)
            effect.parent().setGraphicsEffect(None)

    def open_overlay(
        self,
        overlay_id: str,
        rect: QRect | None = None,
        *,
        focus: bool = False,
    ) -> bool:
        """Show one registered overlay, closing any currently active sibling."""
        key = str(overlay_id)
        widget = self._overlays.get(key)
        if widget is None:
            return False
        if self._active_overlay is not None and self._active_overlay != key:
            self.close_active_overlay(restore_focus=False)
        if rect is not None:
            self.set_overlay_geometry(key, rect)
        elif widget.width() <= 0 or widget.height() <= 0:
            hint = widget.sizeHint()
            self.set_overlay_geometry(key, QRect(12, 12, hint.width(), hint.height()))
        if self._active_overlay != key:
            self._fade_in(widget)
        self._active_overlay = key
        widget.show()
        _set_flag(widget, "active", True)
        self.reassert_stacking()
        if focus:
            self._focus_first_control(widget)
        self.overlay_opened.emit(key)
        return True

    def close_overlay(self, overlay_id: str, *, restore_focus: bool = True) -> bool:
        key = str(overlay_id)
        widget = self._overlays.get(key)
        if widget is None or self._active_overlay != key:
            return False
        self._finish_fade()
        widget.hide()
        _set_flag(widget, "active", False)
        self._active_overlay = None
        self.overlay_closed.emit(key)
        if restore_focus:
            trigger = self._overlay_triggers.get(key)
            if trigger is not None and trigger.isVisible() and trigger.isEnabled():
                trigger.setFocus(Qt.OtherFocusReason)
        return True

    def close_active_overlay(self, *, restore_focus: bool = True) -> bool:
        key = self._active_overlay
        return self.close_overlay(key, restore_focus=restore_focus) if key is not None else False

    def set_overlay_geometry(self, overlay_id: str, rect: QRect) -> QRect:
        """Clamp an externally calculated overlay rectangle into this host."""
        widget = self._overlays.get(str(overlay_id))
        if widget is None:
            raise KeyError(str(overlay_id))
        bounds = self.contentsRect()
        width = max(0, min(int(rect.width()), bounds.width()))
        height = max(0, min(int(rect.height()), bounds.height()))
        max_x = bounds.x() + max(0, bounds.width() - width)
        max_y = bounds.y() + max(0, bounds.height() - height)
        x = min(max(int(rect.x()), bounds.x()), max_x)
        y = min(max(int(rect.y()), bounds.y()), max_y)
        clamped = QRect(x, y, width, height)
        widget.setGeometry(clamped)
        return clamped

    def reassert_stacking(self, extra: Sequence[QWidget] = ()) -> None:
        """Restore the host z-order. The active overlay always finishes on top.

        Board canvas stays at the bottom. Persistent chrome (rail, islands,
        selection toolbar) sits above it. The one transient overlay is last
        so cards, ghost paint, and selection chrome cannot cover a flyout.
        """
        if self._canvas is not None:
            self._canvas.lower()
        for widget in extra:
            if widget is not None and widget.isVisible():
                widget.raise_()
        key = self._active_overlay
        if key is None:
            return
        overlay = self._overlays.get(key)
        if overlay is not None and overlay.isVisible():
            overlay.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._canvas is not None:
            self._canvas.setGeometry(self.contentsRect())
        for key, overlay in self._overlays.items():
            if overlay.isVisible():
                self.set_overlay_geometry(key, overlay.geometry())
        self.reassert_stacking()

    def refresh_theme(self):
        self._invalidate_canvas_background()

    def set_dot_camera(self, zoom: float, origin: tuple[float, float]) -> None:
        """Follow the Board origin in host logical pixels without moving children."""
        if self._dot_zoom == zoom and self._dot_origin == origin:
            return
        self._dot_zoom = zoom
        self._dot_origin = origin
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        dpr = self._canvas_dpr()
        key = dot_tile_key(self._dot_zoom, dpr)
        if self._dot_tile_key != key:
            tile = self._dot_tiles.pop(key, None)
            if tile is None:
                tile = QPixmap.fromImage(build_dot_tile(key))
                if len(self._dot_tiles) >= 8:
                    self._dot_tiles.popitem(last=False)
            self._dot_tiles[key] = tile
            self._dot_tile, self._dot_tile_key = tile, key
        x, y = self._dot_origin
        # Keep the brush phase small even on signed, very wide Boards.
        pitch = key[-1]
        painter = QPainter(self)
        try:
            painter.setBrushOrigin(QPointF(
                (round(x * dpr) % pitch) / dpr,
                (round(y * dpr) % pitch) / dpr,
            ))
            painter.fillRect(event.rect(), QBrush(self._dot_tile))
        finally:
            painter.end()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape and self.close_active_overlay():
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.close_from_canvas_click()
        super().mousePressEvent(event)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if (
            watched is self._canvas
            and event.type() == QEvent.MouseButtonPress
            and event.button() == Qt.LeftButton
        ):
            self.close_from_canvas_click()
        return super().eventFilter(watched, event)

    def close_from_canvas_click(self) -> None:
        key = self._active_overlay
        if key is not None and self._overlay_close_on_canvas.get(key, True):
            # Mouse close leaves focus on the canvas, not the trigger. Esc
            # still uses restore_focus=True so keyboard users return to the
            # button that opened the panel.
            self.close_active_overlay(restore_focus=False)

    _close_from_canvas_click = close_from_canvas_click

    @staticmethod
    def _focus_first_control(widget: QWidget) -> None:
        for child in widget.findChildren(QWidget):
            if child.focusPolicy() != Qt.NoFocus and child.isVisible() and child.isEnabled():
                child.setFocus(Qt.OtherFocusReason)
                return
        if widget.focusPolicy() != Qt.NoFocus:
            widget.setFocus(Qt.OtherFocusReason)
