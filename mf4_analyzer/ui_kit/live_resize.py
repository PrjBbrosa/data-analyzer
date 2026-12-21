"""One native border-resize transaction per Windows top-level window."""

from __future__ import annotations

import ctypes
from time import monotonic

from PyQt5.QtCore import QEvent, QObject, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QGuiApplication


def tracker_for_window(window) -> LiveResizeTracker | None:
    """Create the window's tracker only for the native Windows plugin."""
    if QGuiApplication.platformName() == "windows":
        return LiveResizeTracker(window)
    return None


def _left_button_down() -> bool:
    # The native sizing loop can consume the release before Qt sees it.
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)


class LiveResizeTracker(QObject):
    """Bracket sizing only. An early exit never implies a geometry rollback."""

    started = pyqtSignal()
    finished = pyqtSignal(bool)

    def __init__(self, window):
        super().__init__(window)
        self.active = False
        self._last_sizing = 0.
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(2000)
        self._watchdog.setTimerType(Qt.PreciseTimer)
        self._watchdog.timeout.connect(self._check_timeout)

    def sizing(self) -> None:
        self._last_sizing = monotonic()
        self._watchdog.start()
        if not self.active:
            self.active = True
            self.parent().installEventFilter(self)
            self.started.emit()

    def finish(self, *, cancelled: bool) -> None:
        if self.active:
            self.active = False
            self._watchdog.stop()
            self.parent().removeEventFilter(self)
            self.finished.emit(cancelled)

    def _check_timeout(self) -> None:
        if (self.active and monotonic() - self._last_sizing >= self._watchdog.interval() / 1000
                and not _left_button_down()):
            self.finish(cancelled=True)

    def eventFilter(self, window, event):
        kind = event.type()
        if (kind in (QEvent.Hide, QEvent.Close)
                or (kind == QEvent.WindowStateChange and window.isMinimized())):
            self.finish(cancelled=True)
        return False
