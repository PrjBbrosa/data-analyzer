"""One interactive resize of a top-level window: idle, dragging, settling.

Sources differ (Windows sizing loop, divider handles, other window borders),
subscribers see one begin and one end. It covers resizing only.
"""

from __future__ import annotations

from PyQt5.QtCore import QEvent, QObject, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import QApplication

from .native_window import in_native_resize

IDLE, DRAGGING, SETTLING = "idle", "dragging", "settling"
_QUIET_MS = 150


def resize_session_for(widget) -> ResizeSession | None:
    """The session of the window that currently holds ``widget``."""
    return widget.window().findChild(
        ResizeSession, options=Qt.FindDirectChildrenOnly)


def _left_button_down() -> bool:
    return bool(QApplication.mouseButtons() & Qt.LeftButton)


class ResizeSession(QObject):
    """``finished(cancelled)`` is the one moment to settle deferred work."""

    started = pyqtSignal()
    finished = pyqtSignal(bool)

    def __init__(self, window, tracker=None):
        super().__init__(window)
        self.state = IDLE
        self._source = None
        self._tracker = tracker
        self._size = window.size()
        # Dragging: poll for a release nobody reported. Idle: a second window
        # step inside this interval means the border is being dragged.
        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.setInterval(_QUIET_MS)
        self._quiet.timeout.connect(self._on_quiet)
        window.installEventFilter(self)
        if tracker is not None:
            tracker.started.connect(self._on_tracker_started)
            tracker.finished.connect(self._on_tracker_finished)

    @property
    def dragging(self) -> bool:
        return self.state == DRAGGING

    def begin(self, source) -> None:
        if self.state != IDLE:
            return
        self.state, self._source = DRAGGING, source
        if source is not self._tracker:  # The tracker has its own watchdog.
            self._quiet.start()
        self.started.emit()

    def end(self, source, *, cancelled: bool) -> None:
        """Close the session ``source`` opened; a stale source is ignored."""
        if not self.dragging or source is not self._source:
            return
        self.state, self._source = SETTLING, None
        self._quiet.stop()
        try:
            self.finished.emit(cancelled)
        finally:
            self.state = IDLE

    def cancel(self) -> None:
        self.end(self._source, cancelled=True)

    def _on_tracker_started(self) -> None:
        self.begin(self._tracker)

    def _on_tracker_finished(self, cancelled) -> None:
        self.end(self._tracker, cancelled=cancelled)

    def _on_quiet(self) -> None:
        if not self.dragging:
            return
        border = self._source is self
        held = in_native_resize(self.parent()) if border else _left_button_down()
        if held:
            self._quiet.start()
        else:
            self.end(self._source, cancelled=not border)

    def sync_window(self) -> None:
        """Note a new window size once, whoever sees it first.

        Qt lays a window out before event filters get its Resize, so a child
        that follows the drag has to ask from its own resizeEvent.
        """
        size = self.parent().size()
        if size == self._size:
            return
        self._size = size
        if self._tracker is not None:
            if self._tracker.active:
                self.begin(self._tracker)
        elif not self.dragging or self._source is self:
            if self._quiet.isActive() or in_native_resize(self.parent()):
                self.begin(self)
            self._quiet.start()

    def eventFilter(self, window, event):
        kind = event.type()
        if kind == QEvent.Resize:
            self.sync_window()
        elif (kind in (QEvent.Hide, QEvent.Close)
              or (kind == QEvent.WindowStateChange and window.isMinimized())):
            self.cancel()
        elif (kind == QEvent.WindowDeactivate
              and self._source not in (self, self._tracker)):
            self.cancel()  # Another window may take the divider's release.
        return False
