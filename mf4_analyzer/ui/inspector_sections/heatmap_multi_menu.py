"""Keyboard-reachable multichannel menu beside the primary compute (spec S2).

FFT-vs-Time and Order share this row: the primary button keeps its
single-View behavior and slot; the menu button right under it offers the
two batch entries.
The menu only *asks* the host to open a picker -- it never edits the shared
signal combo, the navigator checks or any View.
"""
from __future__ import annotations

from functools import partial

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QMenu, QWidget

from ...ui_kit.menu_button import make_menu_button
from ...ui_kit.menus import apply_rounded_menu_chrome

MULTI_NEW = "new"
MULTI_EXISTING = "existing"

NEW_ACTION_TEXT = "多通道计算到新 View…"
EXISTING_ACTION_TEXT = "计算已有 View…"


def build_multichannel_row(owner, signal, *, object_prefix):
    """Return ``(row, menu_button, menu)`` placed directly under the primary.

    The primary button keeps its own full-width slot (the Inspector contract
    that every section's primary button shares one width); this compact row
    right-aligns the menu button beneath it.  ``signal`` is ``owner``'s
    ``pyqtSignal(str)`` emitting :data:`MULTI_NEW` or :data:`MULTI_EXISTING`.
    """
    row = QWidget(owner)
    row.setObjectName(f"{object_prefix}MultiRow")
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lay.addStretch(1)
    menu = apply_rounded_menu_chrome(QMenu(row))
    act_new = menu.addAction(NEW_ACTION_TEXT)
    act_new.setObjectName(f"{object_prefix}MultiNewAction")
    act_new.triggered.connect(partial(signal.emit, MULTI_NEW))
    act_existing = menu.addAction(EXISTING_ACTION_TEXT)
    act_existing.setObjectName(f"{object_prefix}MultiExistingAction")
    act_existing.triggered.connect(partial(signal.emit, MULTI_EXISTING))
    button = make_menu_button(
        row, "多通道计算", menu, caret=True,
        object_name=f"{object_prefix}MultiMenuButton",
    )
    button.setFocusPolicy(Qt.StrongFocus)
    button.setAccessibleName("多通道计算")
    button.setToolTip("多通道计算到新 View，或按各自设置计算已有 View")
    lay.addWidget(button, 0)
    return row, button, menu


__all__ = [
    "EXISTING_ACTION_TEXT",
    "MULTI_EXISTING",
    "MULTI_NEW",
    "NEW_ACTION_TEXT",
    "build_multichannel_row",
]
