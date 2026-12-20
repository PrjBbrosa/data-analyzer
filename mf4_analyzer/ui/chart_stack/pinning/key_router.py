"""Application-filter routing for P and live cursor arrows.

``PinKeyRouter`` is the unique app-level filter. It never binds a canvas,
never writes a collection, and never constructs an owner. The coordinator
binds only after a confirmed hit.
"""
from __future__ import annotations

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PyQt5.QtGui import QCursor, QKeyEvent
from PyQt5.QtWidgets import QApplication, QWidget

from ....ui_kit.application_events import install_application_event_filter, remove_application_event_filter
from ...pg_canvas.frf_canvas import PgFrfCanvas
from ...pg_canvas.heatmap_canvas import PgHeatmapCanvas
from ...pg_canvas.line_canvas import PgLineCanvas
from ...pg_canvas.pinned_cursor_overlay import PinnedAxisLabel
from ...pg_canvases import TimeDomainCanvasPG
from ...pinned_cursor_facts import _finite
from ..cursor_pill import CursorPill
from ..ultraview.author_widgets import is_text_input_widget


_KEY_EVENTS = frozenset({QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.KeyRelease})
_HORIZONTAL = {Qt.Key_Left: -1, Qt.Key_Right: 1}
_VERTICAL = {Qt.Key_Up: 1, Qt.Key_Down: -1}
_ARROW_KEYS = _HORIZONTAL.keys() | _VERTICAL.keys()


def _widget_alive(widget):
    if widget is None:
        return False
    try:
        return not sip.isdeleted(widget)
    except RuntimeError:
        return False


def _canvas_viewport(canvas):
    glw = getattr(canvas, "_glw", None)
    if glw is None:
        return None
    try:
        viewport = glw.viewport()
    except RuntimeError:
        return None
    return viewport if isinstance(viewport, QWidget) else None


class PinKeyRouter(QObject):
    """One application filter for P and live time-domain and FFT cursor arrows.

    Each ShortcutOverride/KeyPress computes a fresh read-only hit. The two
    events never share a cached result, so window and target are re-validated
    on KeyPress. Within one eventFilter call the hit is used once (accept or
    pin), never computed a second time for the same QEvent.
    """

    def __init__(self, parent, ports):
        super().__init__(parent)
        self._ports = ports
        self._filter_installed = False
        self.last_mouse_global = QPoint()
        self._hit_generation = 0

    @property
    def application_filter_installed(self) -> bool:
        return bool(self._filter_installed)

    def invalidate_tokens(self) -> None:
        self._hit_generation += 1

    def install_application_filter(self) -> None:
        if self._filter_installed:
            return
        app = QApplication.instance()
        if app is None:
            return
        install_application_event_filter(app, self, _KEY_EVENTS)
        self._filter_installed = True

    def remove_application_filter(self) -> None:
        if not self._filter_installed:
            return
        app = QApplication.instance()
        if app is not None:
            try:
                remove_application_event_filter(app, self)
            except RuntimeError:
                pass
        self._filter_installed = False

    def sync_application_filter(self) -> None:
        host = self._ports.host_widget()
        if _widget_alive(host) and host.isVisible():
            self.install_application_filter()
            return
        self.remove_application_filter()

    def eventFilter(self, watched, event):  # noqa: N802
        etype = event.type()
        if etype not in _KEY_EVENTS or not isinstance(event, QKeyEvent):
            return False
        key = event.key()
        if key == Qt.Key_Alt:
            # Option (macOS) / Alt with a still pointer sends no mouse event,
            # so the router moves the free line. Never consumed: Alt+1…9,
            # Alt+Up/Down and UltraView Option+arrows keep working.
            if etype == QEvent.KeyPress and not event.isAutoRepeat():
                self._route_snap_suspend()
            return False
        arrow = key in _ARROW_KEYS and self._unmodified(event)
        if arrow and (
            self._is_under_type(QApplication.focusWidget(), PinnedAxisLabel)
            or (isinstance(watched, QWidget) and self._is_under_type(watched, PinnedAxisLabel))
        ):
            # Focused Pin labels already own arrows for their millisecond nudge.
            return False
        if not arrow and (etype == QEvent.KeyRelease or not self._is_unmodified_p(event)
                          or event.isAutoRepeat()):
            return False
        # Fresh hit per Qt event. Do not cache by id(event): CPython reuses ids.
        hit = self._compute_hit()
        if hit is None:
            return False
        if arrow:
            return self._route_cursor_arrow(hit, event, etype, key)
        if etype == QEvent.KeyPress:
            self._ports.on_confirmed_hit(hit)
        event.accept()
        return True

    def _route_cursor_arrow(self, hit, event, etype, key):
        canvas, domain, local = hit
        if domain == "frequency" and key in _HORIZONTAL and isinstance(canvas, PgLineCanvas):
            if not canvas.fft_cursor_can_step():
                return False
            if etype == QEvent.KeyPress:
                canvas.step_fft_cursor(_HORIZONTAL[key])
            event.accept()
            return True
        if (domain != "time" or not isinstance(canvas, TimeDomainCanvasPG)
                or not canvas.keyboard_cursor_enabled()):
            return False
        if etype == QEvent.KeyPress:
            if key in _HORIZONTAL:
                canvas.step_single_cursor(_HORIZONTAL[key], viewport_pos=local)
            else:
                canvas.change_cursor_step(_VERTICAL[key], viewport_pos=local)
        elif etype == QEvent.KeyRelease:
            if not event.isAutoRepeat():
                canvas.finish_keyboard_cursor_step()
        event.accept()
        return True

    def _route_snap_suspend(self):
        hit = self._compute_hit()
        if hit is None:
            return
        canvas, domain, local = hit
        if domain == "time" and isinstance(canvas, TimeDomainCanvasPG):
            canvas.suspend_cursor_snap(local)

    def hit_owner(self):
        """Read-only hit. Does not bind a canvas or mint an owner."""
        return self._compute_hit()

    def pin_eligible(self) -> bool:
        return self.hit_owner() is not None

    def _compute_hit(self):
        app = QApplication.instance()
        if app is None:
            return None
        if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
            return None
        focus = app.focusWidget()
        if focus is not None and (
            bool(focus.testAttribute(Qt.WA_InputMethodEnabled))
            or is_text_input_widget(focus)
        ):
            return None
        host = self._ports.host_widget()
        widget = self.widget_under_mouse()
        if widget is None:
            return None
        ultraview = self._ports.ultraview_widget()
        if ultraview is not None and self._is_under(widget, ultraview):
            return None
        if self._is_under_type(widget, CursorPill):
            return None
        canvas = self.canvas_from_widget(widget)
        if canvas is None or isinstance(canvas, PgHeatmapCanvas):
            return None
        if not _widget_alive(canvas) or not canvas.isVisible():
            return None
        if _widget_alive(host) and not canvas.isVisibleTo(host):
            return None
        window = canvas.window()
        active = app.activeWindow()
        if window is None or active is None or window is not active:
            return None
        belongs = bool(self._ports.canvas_belongs(canvas))
        if not belongs:
            return None
        if not self._ports.source_on_screen(canvas):
            return None
        mode = self._ports.cursor_mode(canvas)
        if mode not in {"single", "dual"}:
            return None
        if self._ports.gesture_busy(canvas):
            return None
        domain = self._ports.domain_for(canvas)
        if domain is None:
            return None
        viewport = _canvas_viewport(canvas)
        if viewport is None or not viewport.isVisible():
            return None
        global_pos = self.mouse_global()
        local = viewport.mapFromGlobal(global_pos)
        if not viewport.rect().contains(local):
            return None
        if not self.in_data_viewport(canvas, domain, local):
            return None
        return canvas, domain, local

    def in_data_viewport(self, canvas, domain, viewport_pos) -> bool:
        if domain in {"time", "channel"}:
            return _finite(canvas._cursor_data_x_from_viewport_pos(viewport_pos)) is not None
        if domain == "frequency":
            host_rect = getattr(canvas, "frequency_cursor_host_rect", None)
            rect = host_rect() if callable(host_rect) else None
            if rect is None or not QRect(rect).isValid():
                return False
            viewport = _canvas_viewport(canvas)
            if viewport is None:
                return False
            if isinstance(rect, QRect):
                # Descendant ← ancestor. Never canvas.mapTo(viewport, …).
                top_left = viewport.mapFrom(canvas, rect.topLeft())
                bottom_right = viewport.mapFrom(canvas, rect.bottomRight())
                local_rect = QRect(top_left, bottom_right)
                if not local_rect.contains(viewport_pos):
                    return False
            return _finite(self.physical_x(canvas, domain, viewport_pos)) is not None
        if domain == "frf":
            return _finite(self.physical_x(canvas, domain, viewport_pos)) is not None
        return False

    def keyboard_pin_x(self, canvas, domain):
        if domain == "time" and isinstance(canvas, TimeDomainCanvasPG):
            return canvas.keyboard_cursor_x()
        if domain == "frequency" and isinstance(canvas, PgLineCanvas):
            return canvas.current_single_cursor_x()
        return None

    def physical_x(self, canvas, domain, viewport_pos, *, live_pin=False):
        if domain in {"time", "channel"}:
            if live_pin:
                held = self.keyboard_pin_x(canvas, domain)
                if held is not None:
                    return held
            return _finite(canvas.data_x_from_viewport_pos(viewport_pos, native_only=not live_pin))
        glw = getattr(canvas, "_glw", None)
        if glw is None:
            return None
        try:
            scene_pos = glw.mapToScene(viewport_pos)
        except (RuntimeError, TypeError):
            return None
        if domain == "frequency":
            plot = getattr(canvas, "_plot_amp", None)
            vb = getattr(plot, "vb", None)
            if vb is None:
                return None
            try:
                if not vb.sceneBoundingRect().contains(scene_pos):
                    return None
                return _finite(canvas.frequency_from_view(vb.mapSceneToView(scene_pos).x()))
            except (RuntimeError, TypeError, ValueError):
                return None
        plots = getattr(canvas, "plots", None) or ()
        for plot in plots:
            vb = getattr(plot, "vb", None)
            if vb is None:
                continue
            try:
                if not vb.sceneBoundingRect().contains(scene_pos):
                    continue
                view_x = float(vb.mapSceneToView(scene_pos).x())
            except (RuntimeError, TypeError, ValueError):
                continue
            converter = getattr(canvas, "_view_x_to_hz", None)
            if callable(converter):
                return _finite(converter(view_x))
            return _finite(view_x)
        return None

    def widget_under_mouse(self):
        app = QApplication.instance()
        pos = self.mouse_global()
        widget = app.widgetAt(pos) if app is not None else None
        if _widget_alive(widget):
            return widget
        fallback = getattr(self._ports, "fallback_widget_at", None)
        if callable(fallback):
            child = fallback(pos)
            if _widget_alive(child):
                return child
        return None

    def mouse_global(self) -> QPoint:
        pos = QCursor.pos()
        app = QApplication.instance()
        if app is not None and app.widgetAt(pos) is not None:
            return pos
        stored = self.last_mouse_global
        if stored is not None and not QPoint(stored).isNull():
            return QPoint(stored)
        return pos

    @staticmethod
    def _is_unmodified_p(event: QKeyEvent) -> bool:
        return event.key() == Qt.Key_P and PinKeyRouter._unmodified(event)

    @staticmethod
    def _unmodified(event):
        mods = event.modifiers()
        blocked = Qt.ControlModifier | Qt.MetaModifier | Qt.AltModifier | Qt.ShiftModifier
        return not bool(mods & blocked)

    @staticmethod
    def _is_under(widget, ancestor) -> bool:
        current = widget
        while current is not None:
            if current is ancestor:
                return True
            current = current.parentWidget()
        return False

    @staticmethod
    def _is_under_type(widget, cls) -> bool:
        current = widget
        while current is not None:
            if isinstance(current, cls):
                return True
            current = current.parentWidget()
        return False

    @staticmethod
    def canvas_from_widget(widget):
        current = widget
        while current is not None:
            if isinstance(current, PgHeatmapCanvas):
                return None
            if isinstance(current, (TimeDomainCanvasPG, PgLineCanvas, PgFrfCanvas)):
                return current
            current = current.parentWidget()
        return None
