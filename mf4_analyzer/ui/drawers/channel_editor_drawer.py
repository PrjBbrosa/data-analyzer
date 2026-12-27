"""Screen-fitted modal host for the channel editor."""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QDialog, QVBoxLayout

from ...ui_kit.dialog_geometry import (
    SCREEN_MARGIN,
    clamp_frame_rect,
    fit_window,
    frame_insets_of,
    resolve_available_rect,
)
from ..dialogs import ChannelEditorDialog
from ..widgets.toast import Toast


class ChannelEditorDrawer(QDialog):
    """Keep edits local until the user confirms the active file."""

    # (fid, new_channels, removed_channels). The fid is whichever file the
    # user had selected in the dialog's top file combo at accept time — NOT
    # necessarily the originally-active file, since the dialog lets the user
    # switch files before applying.
    # Fourth argument is the ordered recipe list for this dialog session.
    applied = pyqtSignal(str, dict, set, object)
    export_requested = pyqtSignal(str, list, bool, bool, str)
    staged_export_requested = pyqtSignal(str, list, bool, bool, str, object)

    PANEL_WIDTH = ChannelEditorDialog.PANEL_WIDTH
    # Toast clearance inside the drawer — no MainWindow status/tab chrome here.
    _TOAST_BOTTOM_MARGIN = 16

    def __init__(self, parent, files, active_fid):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setObjectName("DrawerSurface")
        self._inner = ChannelEditorDialog(self, files, active_fid)
        self._set_editor_title(self._inner.windowTitle())
        self._inner.windowTitleChanged.connect(self._set_editor_title)
        self.setModal(True)
        self._inner.setWindowFlags(Qt.Widget)
        # Bookkeeping for headless assertions (BatchSheet toast pattern).
        self._last_toast_text: str = ""
        self._last_toast_kind: str = ""
        self._own_toast: Toast | None = None
        self._forwarding = False
        self.is_closing = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._inner)
        self._inner.accepted.connect(self._on_applied)
        self._inner.rejected.connect(self.reject)
        self._inner.export_requested.connect(self.export_requested)
        self._inner.staged_export_requested.connect(self.staged_export_requested)
        fit_window(
            self,
            (self.PANEL_WIDTH, ChannelEditorDialog.PANEL_HEIGHT),
            parent=parent,
            content_minimum=(240, 240),
            clamp_width_to_parent=False,
        )

    def _set_editor_title(self, title):
        self.setWindowTitle(title.replace("通道编辑 - ", "通道编辑 — "))

    def showEvent(self, event):
        parent = self.parent()
        if parent is not None:
            pr = parent.geometry()
            available = resolve_available_rect(widget=self, parent=parent)
            insets = frame_insets_of(self)
            x = pr.center().x() - (self.width() + insets.horizontal) // 2
            y = pr.center().y() - (self.height() + insets.vertical) // 2
            frame = clamp_frame_rect(
                (x, y, self.width() + insets.horizontal, self.height() + insets.vertical),
                available,
                SCREEN_MARGIN,
            )
            self.resize(frame.width - insets.horizontal, frame.height - insets.vertical)
            self.move(frame.x, frame.y)
        super().showEvent(event)

    def toast(self, text: str, kind: str = "info") -> None:
        """Show a toast on the surface the user is looking at.

        ``MainWindow._toast`` is a child of the main window, so forwarding
        there while this modal drawer is up painted the message *underneath*
        it (export keeps the drawer open on purpose). While visible the drawer
        owns its toast; after close — or while apply is closing us — fall
        back to the parent. ``_forwarding`` lets that fallback happen once.
        """
        self._last_toast_text = text
        self._last_toast_kind = kind
        if self._forwarding:
            return
        if self.isVisible() and not self.is_closing:
            try:
                if self._own_toast is None:
                    self._own_toast = Toast(
                        self, bottom_margin=self._TOAST_BOTTOM_MARGIN,
                    )
                self._own_toast.show_message(text, level=kind)
                return
            except Exception:  # noqa: BLE001
                # Toast is purely informational — fall through to the parent
                # rather than letting a paint bug break the action.
                pass
        parent = self.parent()
        if parent is not None and hasattr(parent, "toast"):
            self._forwarding = True
            try:
                parent.toast(text, kind)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._forwarding = False

    def _on_applied(self):
        # Drop toast-host eligibility before emit: apply feedback must land
        # on the main window, because ``accept()`` immediately closes us.
        self.is_closing = True
        self.applied.emit(
            self._inner.current_fid,
            self._inner.new_channels,
            self._inner.removed_channels,
            list(self._inner._edit_log.entries),
        )
        self.accept()
