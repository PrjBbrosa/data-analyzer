"""Shared UltraView chrome presentation helpers.

Palette, polish/flag helpers, and the inline name widgets used by more than
one chrome family. Rail geometry, board-popover math, layout thumbs, and
canvas DPR/dot pitch stay with their owners.
"""
from __future__ import annotations

from PyQt5.QtCore import QEvent, QRectF, QSize, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen
from PyQt5.QtWidgets import (
    QLabel,
    QLineEdit,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from mf4_analyzer.ui_kit.ultraview_style import titanium_color
from ....ui_kit.themes.active import ULTRAVIEW_COLORS
from ....ui_kit.theme_paint import theme_qcolor


def uv_canvas():
    return QColor(titanium_color("canvas"))

def uv_canvas_deep():
    return QColor(titanium_color("canvas_deep"))

def uv_dot():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_CANVAS_DOT"])

def uv_grid():
    return theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_CANVAS_GRID"], 26)

def uv_glow_teal():
    return theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_CANVAS_GLOW_BRAND"], 28)

def uv_glow_selected():
    return theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_CANVAS_GLOW_SELECTED"], 22)

def uv_glow_mist():
    return theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_CANVAS_GLOW_MIST"], 18)

def uv_paper():
    return QColor(titanium_color("surface_solid"))

def uv_brand():
    return QColor(titanium_color("brand"))

def uv_brand_deep():
    return QColor(titanium_color("brand_deep"))

def uv_selected():
    return QColor(titanium_color("selected"))

def uv_selected_ink():
    return QColor(titanium_color("selected_ink"))

def uv_selected_wash():
    return QColor(titanium_color("selected_wash"))

def uv_danger():
    return QColor(titanium_color("danger"))

def uv_wash():
    return QColor(titanium_color("surface_tint"))

def uv_line():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_CHROME_LINE"])

def uv_line_strong():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_CHROME_LINE_STRONG"])

def uv_frost():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_CHROME_FROST"])

def uv_ink():
    return QColor(titanium_color("ink"))

def uv_muted():
    return QColor(titanium_color("muted"))

def uv_presentation_icon():
    return uv_selected()

# Compatibility seam for the card module.  Keep only this import alias while
# widgets moves to the role palette; all paint decisions above use ``UV_*``.
def ultraview_muted():
    return uv_muted()


def _ultraview_icon_color(*, active: bool) -> QColor:
    """Rest icons stay muted; current-tool / open-panel icons pick up selected blue."""
    return QColor(uv_selected() if active else uv_muted())

def _repolish(widget: QWidget) -> None:
    """Refresh QSS after a dynamic-property state change."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _set_flag(widget: QWidget, name: str, enabled: bool) -> None:
    """Use string properties so QSS attribute selectors are stable in PyQt5."""
    value = "true" if enabled else "false"
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    _repolish(widget)


def _icon_button(
    parent: QWidget,
    *,
    object_name: str,
    icon: QIcon,
    tooltip: str,
    accessible_name: str,
    size: int = 32,
    icon_size: int = 18,
) -> QToolButton:
    """Create one consistent, keyboard-accessible icon-only control."""
    button = QToolButton(parent)
    button.setObjectName(object_name)
    button.setIcon(icon)
    button.setIconSize(QSize(icon_size, icon_size))
    button.setToolButtonStyle(Qt.ToolButtonIconOnly)
    button.setAutoRaise(True)
    button.setAutoFillBackground(False)
    button.setAttribute(Qt.WA_StyledBackground, True)
    button.setFixedSize(size, size)
    button.setFocusPolicy(Qt.TabFocus)
    button.setToolTip(tooltip)
    button.setAccessibleName(accessible_name)
    button.setProperty("role", "icon")
    button.setProperty("chrome", "ultraview")
    button.setProperty("active", "false")
    button.setProperty("modeActive", "false")
    button.setProperty("panelOpen", "false")
    button.setProperty("primaryFill", "false")
    return button

class ButtonFocusRing(QWidget):
    """Paint above both custom-painted controls and QSS without resizing them."""

    def __init__(self, button: QWidget):
        super().__init__(button)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        button.installEventFilter(self)

    def eventFilter(self, button, event) -> bool:  # noqa: N802
        if event.type() == QEvent.FocusOut:
            self.hide()
        elif event.type() == QEvent.Resize and self.isVisible():
            self.setGeometry(button.rect())
        return False

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(uv_selected(), 2))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        painter.end()


class DisplayToggle(QToolButton):
    """Keep the native checkable action and paint a trailing on/off switch."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCheckable(True)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        x, y = self.width() - 36, (self.height() - 16) // 2
        painter.setBrush(uv_selected() if self.isChecked() else uv_muted())
        painter.drawRoundedRect(x, y, 28, 16, 8, 8)
        painter.setBrush(uv_paper())
        painter.drawEllipse(x + (14 if self.isChecked() else 2), y + 2, 12, 12)
        painter.end()


class _ElidedLabel(QLabel):
    """A label which retains full text for accessible name and tooltip use."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.set_full_text(text)

    def full_text(self) -> str:
        return self._full_text

    def set_full_text(self, text: str) -> None:
        self._full_text = str(text or "")
        self._apply_text()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_text()

    def _apply_text(self) -> None:
        metrics = self.fontMetrics()
        available = max(0, self.width())
        self.setText(metrics.elidedText(self._full_text, Qt.ElideRight, available))
        self.setToolTip(self._full_text)
        self.setAccessibleName(self._full_text)


class _InlineNameEditor(QLineEdit):
    """Transient in-place name field. Enter/blur commit; Esc cancel."""

    committed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrame(False)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._settled = False
        self._armed = False
        self.returnPressed.connect(self._emit_committed)
        QTimer.singleShot(0, self._arm)

    def _arm(self) -> None:
        self._armed = True

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self._emit_cancelled()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        if self._armed:
            self._emit_committed()

    def _emit_committed(self) -> None:
        if self._settled:
            return
        self._settled = True
        self.committed.emit(self.text())

    def _emit_cancelled(self) -> None:
        if self._settled:
            return
        self._settled = True
        self.cancelled.emit()

    def discard(self) -> None:
        """Suppress commit/cancel while the host tears the editor down."""
        self._settled = True
