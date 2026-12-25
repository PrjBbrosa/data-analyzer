"""Top-centered feedback shared by the embedded and detached Board."""
from __future__ import annotations

import time

from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from ...widgets.toast import Toast


def show_on_board(page, message: str, level: str, *, undo=None) -> bool:
    """A hidden or unavailable page leaves delivery to the original host."""
    if not isinstance(page, QWidget) or sip.isdeleted(page) or not page.isVisible():
        return False
    show = getattr(page, "show_board_feedback", None)
    if not callable(show):
        return False
    show(message, level, undo=undo)
    return True


class BoardToast(Toast):
    """One replaceable acknowledgement, with at most one live undo button."""

    _HOLD_MS = dict.fromkeys(Toast._HOLD_MS, 4000)
    _ACTION_HOLD_MS = 4000

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("ultraViewBoardToast")
        self.layout().setContentsMargins(14, 7, 8, 7)
        self._icon.hide()
        self._anim.setDuration(0)
        self._hide_timer.setTimerType(Qt.PreciseTimer)
        self._deadline = 0.0

    def present(self, message: str, level: str, *, undo=None) -> None:
        actions = (("撤销", undo),) if undo is not None else ()
        self._deadline = time.monotonic() + self._ACTION_HOLD_MS / 1000
        super().show_message(message, level, actions)
        for button in self._action_buttons:
            button.setFocusPolicy(Qt.StrongFocus)
            button.setAutoDefault(False)
            button.setAccessibleName("撤销刚才的操作")
            button.setToolTip("撤销刚才的操作")

    def _reposition(self):
        super()._reposition()
        self.move((self.parentWidget().width() - self.width()) // 2, 14)

    def _run_action(self, callback, _checked=False):
        # A replaced button may still be awaiting deleteLater. The event
        # loop may also deliver a delayed click before the expiry timer.
        if self.sender() not in self._action_buttons:
            return
        valid = self.isVisible() and time.monotonic() < self._deadline
        self.dismiss()
        if valid:
            callback()

    def _fade_out(self):
        self.dismiss()

    def dismiss(self) -> None:
        self._deadline = 0.0
        self._hide_timer.stop()
        self._anim.stop()
        for button in self._action_buttons:
            button.setEnabled(False)
        self._set_actions(())
        self.hide()
