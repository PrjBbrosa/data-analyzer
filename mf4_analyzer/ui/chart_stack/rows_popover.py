"""Transient row-count picker for the focused time pane."""
from PyQt5.QtCore import QEvent, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen

from ...ui_kit.dialog_geometry import fit_popover
from ...ui_kit.page_accent import page_ink
from ...ui_kit.themes.active import SURFACE_COLORS
from .cursor_display import CursorPopoverFrame


class RowsPopover(CursorPopoverFrame):
    previewed = pyqtSignal(object)
    chosen = pyqtSignal(object)
    cancelled = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumWidth(168)
        self.setAccessibleName("每屏张数")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self._count = self._auto = self._maximum = 0
        self._choice = self._before = "auto"
        self._pressed = None
        self._confirmed = False
        self._keyboard = False
        self._live_preview = True

    def show_for(self, anchor, choice, info, *, live_preview=True):
        self._live_preview = live_preview
        self._count, self._auto, self._maximum = info
        self._before = self._choice = choice
        self._pressed = None
        self._keyboard = self._confirmed = False
        preferred = (168, 75 + 15 * self._maximum)
        fit_popover(self, anchor, preferred=preferred)
        self.show()
        fit_popover(self, anchor, preferred=preferred)
        self.raise_()
        self.setFocus()

    def option_rect(self, choice):
        if choice == "auto":
            return QRect(6, 6, self.width() - 12, 30)
        return QRect(14, 43 + (choice - 1) * 15, self.width() - 28, 15)

    def _hit(self, pos):
        if self.option_rect("auto").contains(pos):
            return "auto"
        for i in range(1, self._maximum + 1):
            if self.option_rect(i).contains(pos):
                return i
        return None

    def _move(self, choice, *, keyboard=False):
        self._keyboard = keyboard
        if choice != self._choice:
            self._choice = choice
            if self._live_preview:
                self.previewed.emit(choice)
        self.update()

    def _choose(self):
        choice = self._choice
        self._confirmed = True
        self.hide()
        self.chosen.emit(choice)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Down):
            current = 0 if self._choice == "auto" else min(self._choice, self._maximum)
            step = 1 if key == Qt.Key_Down else -1
            self._move(max(0, min(self._maximum, current + step)) or "auto", keyboard=True)
        elif key in (Qt.Key_Enter, Qt.Key_Return):
            self._choose()
        elif key == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        option = self._hit(event.pos())
        self.setCursor(Qt.PointingHandCursor if option is not None else Qt.ArrowCursor)
        if option is not None:
            self._move(option)

    def mousePressEvent(self, event):
        if not self.rect().contains(event.pos()):
            self.setAttribute(Qt.WA_NoMouseReplay)
            self.hide()
        elif event.button() == Qt.LeftButton:
            self._pressed = self._hit(event.pos())

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        if (event.button() == Qt.LeftButton and pressed is not None
                and pressed == self._hit(event.pos())):
            self._choice = pressed
            self._choose()

    def leaveEvent(self, event):
        if self.isVisible():
            self._move(self._before)
        super().leaveEvent(event)

    def hideEvent(self, event):
        if not self._confirmed:
            self.cancelled.emit()
        super().hideEvent(event)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Hide, QEvent.ParentChange):
            self.hide()
        return super().eventFilter(obj, event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        accent = QColor(page_ink("time"))
        quiet = QColor(SURFACE_COLORS["SURFACE_CAPTION_TEXT"])
        ink = QColor(SURFACE_COLORS["SURFACE_BODY_TEXT"])
        auto = self._choice == "auto"
        shown = self._auto if auto else min(self._choice, self._maximum)
        rect = self.option_rect("auto")
        if auto:
            fill = QColor(accent)
            fill.setAlpha(32)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, 5, 5)
        font = self.font()
        font.setPixelSize(12)

        def text(box, label, color, bold=False, side=Qt.AlignLeft):
            font.setBold(bold)
            p.setFont(font)
            p.setPen(color)
            p.drawText(box, Qt.AlignVCenter | side, label)

        line = rect.adjusted(8, 0, -8, 0)
        text(line, "自动", accent if auto else ink, auto)
        text(line, f"{self._auto} 张", quiet, side=Qt.AlignRight)
        bar = QColor(accent)
        if auto:
            bar.setAlpha(102)
        p.setPen(Qt.NoPen)
        for i in range(1, self._maximum + 1):
            p.setBrush(bar if i <= shown else QColor(SURFACE_COLORS["SURFACE_GROUP_BORDER"]))
            p.drawRoundedRect(self.option_rect(i).adjusted(0, 2, 0, -2), 2, 2)
        if self._keyboard:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(accent, 1))
            p.drawRoundedRect(self.option_rect(self._choice).adjusted(-2, 0, 2, 0), 3, 3)
        footer = QRect(14, self.height() - 28, self.width() - 28, 20)
        text(footer, f"每屏 {shown} 张", ink, True)
        text(footer, f"共 {self._count} 张", quiet, side=Qt.AlignRight)
        p.end()
