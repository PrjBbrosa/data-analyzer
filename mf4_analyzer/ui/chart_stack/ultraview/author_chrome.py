"""Author flyouts and selection toolbar. Chrome.py re-exports public names."""
from __future__ import annotations

from collections.abc import Sequence

from PyQt5 import sip
from PyQt5.QtCore import (
    QEvent, QPoint, QPointF, QRect, QRectF, QSettings, QSignalBlocker, QSize, Qt, pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRegion,
)
from PyQt5.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mf4_analyzer.ui_kit.dialog_geometry import SCREEN_MARGIN
from mf4_analyzer.ui_kit.icons import Icons
from mf4_analyzer.ui_kit.themed_icon import themed_glyph
from mf4_analyzer.ui_kit.popup_shell import apply_popup_shell

from .author_render import shape_path
from .floating_layout import BUTTON_RADIUS, GRID_CELL_HEIGHT, MENU_ROW_HEIGHT, PANEL_RADIUS
from .author_style import (
    active_author_theme,
    STICKY_PALETTE_TOKENS,
    SwatchAppearance,
    font_candidates,
    normalize_ink_palette,
    pen_color,
    resolve_swatch,
)
from .author_selection import (
    FORBIDDEN_TOOLBAR_WORDS,
    SelectionCapabilities,
    ToolbarControl,
)
from .author_tools import (
    CLOSED_SHAPE_TYPES,
    CONNECTOR_TYPES,
    DEFAULT_DRAW_PRESETS,
    DEFAULT_DRAW_SUBTOOL,
    DRAW_ERASER,
    DRAW_INK_SUBTOOLS,
    DRAW_LASSO,
    DRAW_SUBTOOLS,
    DrawPreset,
    POINTER_MODE_LASER,
    POINTER_MODE_MOUSE,
    STROKE_WIDTH_MIN,
    STROKE_WIDTH_MAX,
    is_draw_ink_subtool,
    normalize_draw_subtool,
    normalize_pointer_mode,
)
from ....ui_kit.themes.active import QSS_ALPHA_COLORS, ULTRAVIEW_COLORS
from ....ui_kit.theme_paint import theme_qcolor, set_themed_style

_FLYOUT_RADIUS = PANEL_RADIUS
_TOOLBAR_RADIUS = PANEL_RADIUS
def _surface():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SURFACE"])

def _line():
    return theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_LINE"], 40)

def _selection_blue() -> str:
    return ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SELECTION"]

def _selection_blue_qcolor():
    return QColor(_selection_blue())

def _ink():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_INK"])

_STICKY_FLYOUT_MIN_WIDTH = 288
_SHAPE_FLYOUT_MIN_WIDTH = 168
_SHAPE_FLYOUT_MAX_WIDTH = 176
_DRAW_FLYOUT_MIN_WIDTH = 288
_DEFAULT_FLYOUT_MIN_WIDTH = 160
_STICKY_SWATCH = 28
_TOOLBAR_HEIGHT = 48
_CONTROL_SIZE = 36
_FONT_CELL_WIDTH = 112
_SIZE_CELL_WIDTH = 60
_SHAPE_CELL = GRID_CELL_HEIGHT
_DRAW_COLOR = 28
_CATALOG_ROW_HEIGHT = MENU_ROW_HEIGHT
_DRAW_COLORS = {
    "ink": "墨色", "gray": "灰色", "blue": "蓝色", "teal": "青色",
    "green": "绿色", "yellow": "黄色", "red": "红色", "purple": "紫色",
}
_PICKER_GAP = 6
_QWIDGETSIZE_MAX = 16777215
_FONT_PICKER_MIN_WIDTH = 112
_FONT_PICKER_MAX_WIDTH = 120
_SIZE_PICKER_MIN_WIDTH = 72
_SIZE_PICKER_MAX_WIDTH = 96
_PICKER_WIDTHS = {
    "font": (112, 120),
    "font_size": (72, 96),
    "line_width": (120, 144),
    "dash": (120, 144),
    "route": (120, 144),
    "head": (120, 144),
    "align": (120, 144),
    "list": (136, 168),
    "tool": (136, 168),
    "corner": (120, 144),
    "shape": (_SHAPE_FLYOUT_MIN_WIDTH, _SHAPE_FLYOUT_MAX_WIDTH),
    "label": (120, 168),
    "card_size": (156, 184),
}
_PALETTE_BODY_MARGINS = (16, 16, 16, 16)
_LABEL_BODY_MARGINS = (10, 8, 10, 8)
_DEFAULT_BODY_MARGINS = (12, 12, 12, 12)
def paint_swatch_appearance(
    painter: QPainter, box: QRectF, appearance: SwatchAppearance, *, radius: float = 6.0
) -> None:
    """Draw one resolved swatch. Toolbar and picker share this path."""
    painter.setRenderHint(QPainter.Antialiasing, True)
    if appearance.transparent or appearance.hatch:
        painter.setBrush(QColor(*appearance.rgb))
        painter.setPen(QPen(QColor(*appearance.border), 1.2))
        painter.drawRoundedRect(box, radius, radius)
        hatch = QPen(QColor(*appearance.foreground), 1.6)
        hatch.setCapStyle(Qt.RoundCap)
        painter.setPen(hatch)
        inset = box.adjusted(2.0, 2.0, -2.0, -2.0)
        painter.drawLine(inset.topLeft(), inset.bottomRight())
        return
    painter.setPen(QPen(QColor(*appearance.border), 1.0))
    painter.setBrush(QColor(*appearance.rgb))
    painter.drawRoundedRect(box, radius, radius)


def _draw_tool_style():
    return (
        "QToolButton {"
        f"min-width: {GRID_CELL_HEIGHT}px; min-height: {GRID_CELL_HEIGHT}px; "
        "padding: 0; margin: 0; font-size: 11px;"
        f"color: {ULTRAVIEW_COLORS['ULTRAVIEW_AUTHOR_INK']};"
        f"background-color: transparent; border: 0; border-radius: {BUTTON_RADIUS}px; }}"
        f"QToolButton:hover {{ background-color: {ULTRAVIEW_COLORS['ULTRAVIEW_AUTHOR_TOOL_HOVER_BG']}; }}"
        f"QToolButton:checked {{ background-color: {ULTRAVIEW_COLORS['ULTRAVIEW_AUTHOR_TOOL_CHECKED_BG']}; }}"
    )


class ToolFlyoutSurface(QFrame):
    """Rounded author flyout. Hosted as a CanvasHost overlay in the page.

    ``popup()`` remains the compatibility seam for isolated tests. Page
    measures ``content_size()`` and places the widget through the host.
    """

    min_width = 0

    def __init__(self, parent: QWidget | None = None, *, windowed: bool = False) -> None:
        if windowed:
            super().__init__(
                parent,
                Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint,
            )
            apply_popup_shell(self)
        else:
            super().__init__(parent)
        self.setObjectName("ultraViewToolFlyoutSurface")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        if self.min_width > 0:
            self.setMinimumWidth(int(self.min_width))
        self._inner = QFrame(self)
        self._inner.setObjectName("ultraViewToolFlyoutInner")
        self._inner.setAttribute(Qt.WA_StyledBackground, True)
        self._inner.setAttribute(Qt.WA_TranslucentBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._inner)
        inner_root = QVBoxLayout(self._inner)
        inner_root.setContentsMargins(0, 0, 0, 0)
        inner_root.setSpacing(0)
        self._scroll = QScrollArea(self._inner)
        self._scroll.setObjectName("ultraViewToolFlyoutScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum)
        self._scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: 0; }"
            "QScrollArea > QWidget { background: transparent; }"
        )
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.viewport().setAttribute(Qt.WA_TranslucentBackground, True)
        self._content = QWidget(self._scroll)
        self._content.setObjectName("ultraViewToolFlyoutContent")
        self._content.setAttribute(Qt.WA_TranslucentBackground, True)
        self._content.setAutoFillBackground(False)
        self._body = QVBoxLayout(self._content)
        self._body.setContentsMargins(*_DEFAULT_BODY_MARGINS)
        self._body.setSpacing(8)
        self._scroll.setWidget(self._content)
        inner_root.addWidget(self._scroll)

    def inner_layout(self) -> QVBoxLayout:
        return self._body

    def content_widget(self) -> QWidget:
        return self._content

    def set_body_margins(self, left: int, top: int, right: int, bottom: int) -> None:
        self._body.setContentsMargins(int(left), int(top), int(right), int(bottom))

    def content_size(self) -> QSize:
        """Natural size of the inner content after polish, ignoring scroll defaults."""
        self.ensurePolished()
        self._inner.ensurePolished()
        self._content.ensurePolished()
        layout = self._content.layout()
        if layout is not None:
            layout.activate()
        hint = self._content.sizeHint()
        width = max(int(hint.width()), int(self.min_width or 0), 1)
        height = max(int(hint.height()), 1)
        return QSize(width, height)

    def sync_vertical_scroll_for_height(self, available_height: int) -> None:
        """Keep every hosted/resized flyout's full content reachable."""
        needed = self.content_size().height() > max(1, int(available_height))
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if needed else Qt.ScrollBarAlwaysOff
        )

    def vertical_scroll_enabled(self) -> bool:
        return self._scroll.verticalScrollBarPolicy() != Qt.ScrollBarAlwaysOff

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.content_size()

    def popup(self, pos: QPoint) -> None:
        self.setMaximumHeight(16777215)
        natural = self.content_size()
        parent = self.parentWidget()
        width = natural.width()
        height = natural.height()
        if parent is not None:
            avail = parent.rect()
            width = min(width, max(1, avail.width()))
            max_h = max(1, avail.height() - 2 * SCREEN_MARGIN)
            use_scroll = height > max_h
            if use_scroll:
                height = max_h
                self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            else:
                self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            local = parent.mapFromGlobal(pos)
            if not avail.adjusted(-80, -80, 80, 80).contains(local):
                local = QPoint(pos)
            left = min(max(avail.left(), local.x()), max(avail.left(), avail.right() - width))
            top = min(max(avail.top(), local.y()), max(avail.top(), avail.bottom() - height))
            self.setGeometry(left, top, width, height)
        else:
            screen = self.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 720)
            width = min(width, max(1, avail.width() - 2 * SCREEN_MARGIN))
            max_h = max(1, avail.height() - 2 * SCREEN_MARGIN)
            if height > max_h:
                height = max_h
                self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            else:
                self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            left = min(
                max(avail.left() + SCREEN_MARGIN, pos.x()),
                avail.right() - width - SCREEN_MARGIN,
            )
            top = min(
                max(avail.top() + SCREEN_MARGIN, pos.y()),
                avail.bottom() - height - SCREEN_MARGIN,
            )
            self.setGeometry(left, top, width, height)
        self.show()
        self.raise_()

    def close(self) -> None:
        parent = self.parentWidget()
        key = self.property("overlayId")
        closer = getattr(parent, "close_overlay", None)
        active = getattr(parent, "active_overlay", None)
        if callable(closer) and callable(active) and key and active() == str(key):
            closer(str(key), restore_focus=False)
            return
        super().close()
        self.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_round_clip()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_round_clip()

    def _apply_round_clip(self) -> None:
        if self.width() <= 0 or self.height() <= 0:
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), _FLYOUT_RADIUS, _FLYOUT_RADIUS)
        region = QRegion(path.toFillPolygon().toPolygon())
        self.setMask(region)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect().adjusted(0, 0, -1, -1)), _FLYOUT_RADIUS, _FLYOUT_RADIUS)
        painter.fillPath(path, _surface())
        painter.setPen(_line())
        painter.drawPath(path)


class PointerPopover(ToolFlyoutSurface):
    """Mouse / Laser pointer mode rows. Does not create author objects."""

    min_width = 232
    mode_selected = pyqtSignal(str)

    _ROWS: tuple[tuple[str, str, str], ...] = (
        (POINTER_MODE_MOUSE, "鼠标", "选择、移动、缩放"),
        (POINTER_MODE_LASER, "激光笔", "选择、移动、缩放；仅换成发光圆点光标"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, windowed=False)
        self.setObjectName("ultraViewPointerPopover")
        self._mode = POINTER_MODE_MOUSE
        self._rows: dict[str, QToolButton] = {}
        body = self.inner_layout()
        body.setContentsMargins(8, 8, 8, 8)
        body.setSpacing(4)
        for mode, title, hint in self._ROWS:
            row = QToolButton(self._content)
            row.setObjectName("ultraViewPointerModeRow")
            row.setProperty("pointerMode", mode)
            row.setProperty("selected", "false")
            row.setCheckable(True)
            row.setAutoRaise(True)
            row.setFocusPolicy(Qt.TabFocus)
            row.setCursor(Qt.PointingHandCursor)
            row.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            row.setFixedHeight(MENU_ROW_HEIGHT)
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            glyph = themed_glyph(
                Icons.ultraview_author_laser
                if mode == POINTER_MODE_LASER
                else Icons.ultraview_author_select,
                _selection_blue_qcolor,
            )
            row.setIcon(glyph)
            row.setIconSize(QSize(18, 18))
            inner = QHBoxLayout(row)
            inner.setContentsMargins(36, 2, 8, 2)
            inner.setSpacing(8)
            copy = QVBoxLayout()
            copy.setContentsMargins(0, 0, 0, 0)
            copy.setSpacing(0)
            title_label = QLabel(title, row)
            title_label.setObjectName("ultraViewPointerModeTitle")
            title_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            hint_label = QLabel(hint, row)
            hint_label.setObjectName("ultraViewPointerModeHint")
            hint_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            copy.addWidget(title_label)
            copy.addWidget(hint_label)
            inner.addLayout(copy, 1)
            mark = QLabel("✓", row)
            mark.setObjectName("ultraViewPointerModeCheck")
            mark.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            mark.setFixedWidth(14)
            mark.setAlignment(Qt.AlignCenter)
            inner.addWidget(mark, 0)
            row.clicked.connect(self._on_row_clicked)
            body.addWidget(row)
            self._rows[mode] = row
        self.set_mode(POINTER_MODE_MOUSE, emit=False)

    def current_mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str, *, emit: bool = False) -> None:
        checked = normalize_pointer_mode(mode)
        self._mode = checked
        for key, row in self._rows.items():
            selected = key == checked
            row.setChecked(selected)
            row.setProperty("selected", "true" if selected else "false")
            mark = row.findChild(QLabel, "ultraViewPointerModeCheck")
            if mark is not None:
                mark.setText("✓" if selected else "")
                mark.setStyleSheet(
                    f"color: {_selection_blue()}; font-weight: 800;" if selected else "color: transparent;"
                )
            row.style().unpolish(row)
            row.style().polish(row)
        if emit:
            self.mode_selected.emit(checked)

    def row_button(self, mode: str) -> QToolButton | None:
        return self._rows.get(str(mode))

    def _on_row_clicked(self) -> None:
        button = self.sender()
        if not isinstance(button, QToolButton):
            return
        mode = str(button.property("pointerMode") or POINTER_MODE_MOUSE)
        self.set_mode(mode, emit=True)


class StickyPopover(ToolFlyoutSurface):
    """8×2 Sticky palette flyout. Emits palette/stack intents only."""

    min_width = _STICKY_FLYOUT_MIN_WIDTH
    palette_selected = pyqtSignal(str)
    stack_requested = pyqtSignal(str)
    pin_requested = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewStickyPopover")
        self._selected_palette = STICKY_PALETTE_TOKENS[0]
        self._palette_buttons: dict[str, QToolButton] = {}
        self._pinned = False
        self._build_palette()

    def palette_tokens(self) -> tuple[str, ...]:
        return STICKY_PALETTE_TOKENS

    def palette_buttons(self) -> tuple[QToolButton, ...]:
        return tuple(self._palette_buttons[token] for token in STICKY_PALETTE_TOKENS)

    def selected_palette(self) -> str:
        return self._selected_palette

    def choose_palette(self, token: str, *, emit: bool = True) -> None:
        checked = str(token)
        if checked not in self._palette_buttons:
            raise ValueError(f"unknown Sticky palette: {checked}")
        self._selected_palette = checked
        for candidate, button in self._palette_buttons.items():
            button.setChecked(candidate == checked)
        if emit:
            self.palette_selected.emit(checked)

    def request_stack(self) -> None:
        self.stack_requested.emit(self._selected_palette)

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = bool(pinned)
        self._stack.setChecked(self._pinned)

    def _build_palette(self) -> None:
        host = QWidget(self._content)
        host.setObjectName("ultraViewStickyPaletteGrid")
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        for index, token in enumerate(STICKY_PALETTE_TOKENS):
            button = _SwatchChip(token, resolve_swatch("sticky", token, active_author_theme()), host)
            button.setObjectName(f"ultraViewStickyPalette{token.title()}Button")
            button.setProperty("stickyPalette", token)
            button.setToolTip(f"便签颜色：{token}")
            button.setAccessibleName(button.toolTip())
            button.clicked.connect(self._on_palette_clicked)
            self._palette_buttons[token] = button
            grid.addWidget(button, index % 2, index // 2)
        self._palette_buttons[self._selected_palette].setChecked(True)
        self.inner_layout().addWidget(host)
        self._stack = QToolButton(self._content)
        self._stack.setObjectName("ultraViewStickyStackButton")
        self._stack.setText("连续放置")
        self._stack.setIcon(themed_glyph(Icons.ultraview_stack, lambda: ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_INK"]))
        self._stack.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._stack.setCheckable(True)
        self._stack.setFixedHeight(MENU_ROW_HEIGHT)
        self._stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._stack.setToolTip("连续放置便签")
        self._stack.setAccessibleName("连续放置便签")
        self._stack.clicked.connect(self._on_stack_clicked)
        self.inner_layout().addWidget(self._stack)
        self._pin = self._stack

    def _on_palette_clicked(self) -> None:
        sender = self.sender()
        if isinstance(sender, QToolButton):
            self.choose_palette(str(sender.property("stickyPalette") or ""))
            self.close()

    def _on_stack_clicked(self) -> None:
        self._pinned = self._stack.isChecked()
        if self._pinned:
            self.stack_requested.emit(self._selected_palette)
        else:
            self.pin_requested.emit(False)
        self.close()

    def _on_pin_clicked(self) -> None:
        self._on_stack_clicked()


_SHAPE_CELL_LABELS = {
    "rectangle": ("矩形", "Rectangle"),
    "rounded_rectangle": ("圆角矩形", "Rounded Rectangle"),
    "oval": ("椭圆", "Oval"),
    "rhombus": ("菱形", "Diamond"),
    "triangle": ("三角形", "Triangle"),
}
_SHAPE_CATALOG = (
    ("rectangle", "矩形", "R", "shape"),
    ("rounded_rectangle", "圆角矩形", "", "shape"),
    ("oval", "椭圆", "O", "shape"),
    ("rhombus", "菱形", "", "shape"),
    ("triangle", "三角", "", "shape"),
    ("line", "直线", "L", "connector"),
    ("arrow", "箭头", "", "connector"),
    ("elbow_line", "折线", "", "connector"),
    ("elbow_arrow", "折线箭头", "", "connector"),
)


class _ShapeCellButton(QToolButton):
    """Square path preview. Tooltip is the Chinese name plus the English type."""

    def __init__(self, shape: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._shape = str(shape)
        zh, en = _SHAPE_CELL_LABELS.get(self._shape, (self._shape, self._shape))
        self.setObjectName(f"ultraViewShapeCell{self._shape.title().replace('_', '')}Button")
        self.setProperty("shapeType", self._shape)
        self.setCheckable(True)
        self.setFixedSize(_SHAPE_CELL, _SHAPE_CELL)
        self.setProperty("catalogKind", self._shape)
        self.setProperty("catalogFamily", "shape")
        self.setToolTip(f"{zh} · {en}")
        self.setAccessibleName(zh)
        set_themed_style(self, "QToolButton {"
            "background-color: {{ULTRAVIEW_AUTHOR_TOOL_BG}};"
            "min-width: 0; min-height: 0; padding: 0; margin: 0;"
            "border-width: 1px; border-style: solid; border-color: {{ULTRAVIEW_AUTHOR_TOOL_EDGE_TINT}};"
            f"border-radius: {BUTTON_RADIUS}px; }}"
            "QToolButton:checked { border-color: {{ULTRAVIEW_AUTHOR_SELECTION}}; }")

    def shape_type(self) -> str:
        return self._shape

    def catalog_kind(self) -> str:
        return self._shape

    def catalog_family(self) -> str:
        return "shape"

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        inset = QRectF(self.rect()).adjusted(8.0, 8.0, -8.0, -8.0)
        path = shape_path(self._shape, inset, corner_radius=8 if self._shape == "rounded_rectangle" else 0)
        if path.isEmpty():
            return
        painter.setPen(QPen(QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_INK"]), 1.4))
        painter.setBrush(theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SELECTION_WASH"], 28))
        painter.drawPath(path)


class _CatalogRow(QToolButton):
    """One paint system for icon, left title, and right shortcut."""

    def __init__(
        self,
        kind: str,
        family: str,
        title: str,
        shortcut: str,
        parent: QWidget | None = None,
        *, tile: bool = False,
    ) -> None:
        super().__init__(parent)
        self._kind = str(kind)
        self._family = str(family)
        self._title = str(title)
        self._tile = tile
        self._shortcut = str(shortcut or "")
        self.setObjectName(f"ultraViewShapeCatalog{kind.title().replace('_', '')}Row")
        self.setProperty("catalogKind", self._kind)
        self.setProperty("catalogFamily", self._family)
        self.setCheckable(True)
        height = GRID_CELL_HEIGHT if tile else _CATALOG_ROW_HEIGHT
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.setText("")
        self.setIcon(QIcon())
        self.setAttribute(Qt.WA_Hover, True)
        self.setAutoRaise(True)
        self.setAutoFillBackground(False)
        if self._shortcut:
            self.setToolTip(f"{self._title} ({self._shortcut})")
            self.setAccessibleName(f"{self._title} {self._shortcut}")
        else:
            self.setToolTip(self._title)
            self.setAccessibleName(self._title)
        self.setStyleSheet(
            "QToolButton {"
            f"background-color: transparent; border: 0; border-radius: {BUTTON_RADIUS}px;"
            f"min-height: {height}px; max-height: {height}px;"
            "padding: 0; margin: 0; }"
        )

    def setShortcutLabel(self, shortcut: str) -> None:  # noqa: N802
        self._shortcut = str(shortcut or "")
        if self._shortcut:
            self.setToolTip(f"{self._title} ({self._shortcut})")
            self.setAccessibleName(f"{self._title} {self._shortcut}")
        else:
            self.setToolTip(self._title)
            self.setAccessibleName(self._title)
        self.update()

    def catalog_kind(self) -> str:
        return self._kind

    def catalog_family(self) -> str:
        return self._family

    def catalog_title(self) -> str:
        return self._title

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(self.rect())
        fill = QPainterPath()
        fill.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), BUTTON_RADIUS, BUTTON_RADIUS)
        if self.isChecked():
            painter.fillPath(fill, QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_TOOL_CHECKED_BG"]))
        elif self.underMouse():
            painter.fillPath(fill, QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_TOOL_HOVER_BG"]))
        tile = self._tile
        icon_box = (QRectF(rect.center().x() - 10, 6, 20, 20) if tile else
                    QRectF(12.0, (rect.height() - 20.0) / 2.0, 20.0, 20.0))
        painter.setPen(QPen(_ink(), 1.6))
        painter.setBrush(theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SELECTION_WASH"], 28) if self._family == "shape" else Qt.NoBrush)
        if self._family == "shape":
            path = shape_path(
                self._kind,
                icon_box.adjusted(1.0, 1.0, -1.0, -1.0),
                corner_radius=6 if self._kind == "rounded_rectangle" else 0,
            )
            if not path.isEmpty():
                painter.drawPath(path)
        else:
            inset = icon_box.adjusted(1.0, 6.0, -1.0, -6.0)
            path = QPainterPath()
            if self._kind in {"elbow_line", "elbow_arrow"}:
                path.moveTo(inset.left(), inset.bottom())
                path.lineTo(inset.center().x(), inset.bottom())
                path.lineTo(inset.center().x(), inset.top())
                path.lineTo(inset.right(), inset.top())
            else:
                path.moveTo(inset.left(), inset.center().y())
                path.lineTo(inset.right(), inset.center().y())
            painter.drawPath(path)
            if self._kind in {"arrow", "elbow_arrow"}:
                tip = path.currentPosition()
                painter.setPen(Qt.NoPen)
                painter.setBrush(_ink())
                painter.drawPolygon(QPolygonF([
                    tip,
                    QPointF(tip.x() - 6.0, tip.y() - 3.5),
                    QPointF(tip.x() - 6.0, tip.y() + 3.5),
                ]))
        title_color = QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SELECTION"]) if self.isChecked() else _ink()
        if tile:
            painter.setPen(title_color)
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            painter.drawText(rect.adjusted(1, 26, -1, -2), Qt.AlignCenter, self._title)
            return
        title_left = 46.0
        shortcut_inset = 12.0
        shortcut_reserve = 28.0 if self._shortcut else shortcut_inset
        title_rect = QRectF(
            title_left,
            0.0,
            max(8.0, rect.width() - title_left - shortcut_reserve),
            rect.height(),
        )
        painter.setPen(title_color)
        painter.drawText(title_rect, int(Qt.AlignVCenter | Qt.AlignLeft), self._title)
        if self._shortcut:
            painter.setPen(QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_MUTED_INK"]))
            painter.drawText(
                rect.toRect().adjusted(0, 0, -int(shortcut_inset), 0),
                int(Qt.AlignVCenter | Qt.AlignRight),
                self._shortcut,
            )


class ShapePopover(ToolFlyoutSurface):
    """Shapes and connectors in one labeled catalog. Dispatch stays typed."""

    min_width = _SHAPE_FLYOUT_MIN_WIDTH
    shape_selected = pyqtSignal(str)
    connector_selected = pyqtSignal(str)
    pin_requested = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewShapePopover")
        self._selected = CLOSED_SHAPE_TYPES[0]
        self._family = "shape"
        self._cells: dict[str, QToolButton] = {}
        self._pinned = False
        self._build_cells()

    def shape_types(self) -> tuple[str, ...]:
        return CLOSED_SHAPE_TYPES

    def connector_types(self) -> tuple[str, ...]:
        return CONNECTOR_TYPES

    def cell_buttons(self) -> tuple[QToolButton, ...]:
        return tuple(self._cells[kind] for kind, *_rest in _SHAPE_CATALOG)

    def selected_shape(self) -> str:
        return self._selected

    def choose_shape(self, shape: str) -> None:
        checked = str(shape)
        if checked not in CLOSED_SHAPE_TYPES:
            raise ValueError(f"unknown author shape: {checked}")
        self._selected = checked
        self._family = "shape"
        self._sync_checked()
        self.shape_selected.emit(checked)

    def choose_connector(self, kind: str) -> None:
        checked = str(kind)
        if checked not in CONNECTOR_TYPES:
            raise ValueError(f"unknown connector type: {checked}")
        self._selected = checked
        self._family = "connector"
        self._sync_checked()
        self.connector_selected.emit(checked)

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = bool(pinned)

    def _sync_checked(self) -> None:
        for kind, button in self._cells.items():
            button.setChecked(kind == self._selected)

    def _build_cells(self) -> None:
        host = QWidget(self._content)
        host.setObjectName("ultraViewShapeCatalog")
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        for group, label, columns in (("shape", "形状", 3), ("connector", "连接线", 4)):
            layout.addWidget(QLabel(label, host))
            row = QGridLayout()
            row.setSpacing(4)
            layout.addLayout(row)
            cells = [entry for entry in _SHAPE_CATALOG if entry[-1] == group]
            for index, (kind, title, shortcut, family) in enumerate(cells):
                button = _CatalogRow(kind, family, title, shortcut, host, tile=True)
                button.setMinimumWidth(GRID_CELL_HEIGHT + 4)
                button.clicked.connect(self._on_cell_clicked)
                self._cells[kind] = button
                row.addWidget(button, *divmod(index, columns))
        self._sync_checked()
        self.inner_layout().addWidget(host)
        self._pin = QToolButton(self._content)
        self._pin.hide()

    def _on_cell_clicked(self) -> None:
        sender = self.sender()
        if not isinstance(sender, QToolButton):
            return
        family = str(sender.property("catalogFamily") or "")
        kind = str(sender.property("catalogKind") or "")
        if family == "connector":
            self.choose_connector(kind)
        else:
            self.choose_shape(kind)
        self.close()

    def _on_pin_clicked(self) -> None:
        self._pinned = not self._pinned
        self.pin_requested.emit(self._pinned)


_CONNECTOR_CELL_LABELS = {
    "line": ("直线", "Straight Line"),
    "arrow": ("箭头", "Arrow"),
    "elbow_line": ("折线", "Elbow Line"),
    "elbow_arrow": ("折线箭头", "Elbow Arrow"),
}


class _ConnectorCellButton(QToolButton):
    """Square path preview for Straight / Arrow / Elbow Arrow."""

    def __init__(self, kind: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = str(kind)
        zh, en = _CONNECTOR_CELL_LABELS.get(self._kind, (self._kind, self._kind))
        self.setObjectName(f"ultraViewConnectorCell{self._kind.title().replace('_', '')}Button")
        self.setProperty("connectorType", self._kind)
        self.setCheckable(True)
        self.setFixedSize(_SHAPE_CELL, _SHAPE_CELL)
        self.setProperty("catalogKind", self._kind)
        self.setProperty("catalogFamily", "connector")
        self.setToolTip(f"{zh} · {en}")
        self.setAccessibleName(zh)
        set_themed_style(self, "QToolButton {"
            "background-color: {{ULTRAVIEW_AUTHOR_TOOL_BG}};"
            "min-width: 0; min-height: 0; padding: 0; margin: 0;"
            "border-width: 1px; border-style: solid; border-color: {{ULTRAVIEW_AUTHOR_TOOL_EDGE_TINT}};"
            f"border-radius: {BUTTON_RADIUS}px; }}"
            "QToolButton:checked { border-color: {{ULTRAVIEW_AUTHOR_SELECTION}}; }")

    def connector_type(self) -> str:
        return self._kind

    def catalog_kind(self) -> str:
        return self._kind

    def catalog_family(self) -> str:
        return "connector"

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        inset = QRectF(self.rect()).adjusted(8.0, 18.0, -8.0, -18.0)
        path = QPainterPath()
        if self._kind in {"elbow_line", "elbow_arrow"}:
            path.moveTo(inset.left(), inset.center().y())
            path.lineTo(inset.center().x(), inset.center().y())
            path.lineTo(inset.center().x(), inset.top())
            path.lineTo(inset.right(), inset.top())
        else:
            path.moveTo(inset.left(), inset.center().y())
            path.lineTo(inset.right(), inset.center().y())
        painter.setPen(QPen(QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_INK"]), 1.4))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        if self._kind in {"arrow", "elbow_arrow"}:
            tip = path.currentPosition()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_INK"]))
            painter.drawPolygon(QPolygonF([
                tip,
                QPointF(tip.x() - 6.0, tip.y() - 3.5),
                QPointF(tip.x() - 6.0, tip.y() + 3.5),
            ]))


class ConnectorPopover(ToolFlyoutSurface):
    """3-cell connector flyout. Closed shapes stay out of this surface."""

    min_width = _DEFAULT_FLYOUT_MIN_WIDTH
    connector_selected = pyqtSignal(str)
    pin_requested = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewConnectorPopover")
        self._selected = CONNECTOR_TYPES[1]
        self._cells: dict[str, _ConnectorCellButton] = {}
        self._pinned = False
        self._build_cells()

    def connector_types(self) -> tuple[str, ...]:
        return CONNECTOR_TYPES

    def cell_buttons(self) -> tuple[QToolButton, ...]:
        return tuple(self._cells[kind] for kind in CONNECTOR_TYPES)

    def selected_connector(self) -> str:
        return self._selected

    def choose_connector(self, kind: str) -> None:
        checked = str(kind)
        if checked not in self._cells:
            raise ValueError(f"unknown connector type: {checked}")
        self._selected = checked
        for candidate, button in self._cells.items():
            button.setChecked(candidate == checked)
        self.connector_selected.emit(checked)

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = bool(pinned)
        self._pin.setChecked(self._pinned)

    def _build_cells(self) -> None:
        host = QWidget(self._content)
        host.setObjectName("ultraViewConnectorCellGrid")
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for index, kind in enumerate(CONNECTOR_TYPES):
            button = _ConnectorCellButton(kind, host)
            button.clicked.connect(self._on_cell_clicked)
            self._cells[kind] = button
            grid.addWidget(button, 0, index)
        self._cells[self._selected].setChecked(True)
        self.inner_layout().addWidget(host)
        self._pin = QToolButton(self._content)
        self._pin.setObjectName("ultraViewConnectorPinButton")
        self._pin.hide()

    def _on_cell_clicked(self) -> None:
        sender = self.sender()
        if isinstance(sender, QToolButton):
            self.choose_connector(str(sender.property("connectorType") or ""))
            self.close()

    def _on_pin_clicked(self) -> None:
        self._pinned = self._pin.isChecked()
        self.pin_requested.emit(self._pinned)


_DRAW_ROW_LABELS = {
    "pen": ("钢笔", "Pen"),
    "highlighter": ("荧光笔", "Highlighter"),
    DRAW_ERASER: ("橡皮擦", "Eraser"),
    DRAW_LASSO: ("套索", "Lasso"),
}
_ERASER_TOOLTIP = "橡皮擦 · 整笔擦除"
_LASSO_TOOLTIP = "套索 · 按对象中心选择"


def _draw_subtool_icon(tool: str) -> QIcon:
    factories = {
        "pen": Icons.ultraview_draw_pen,
        "highlighter": Icons.ultraview_draw_highlighter,
        DRAW_ERASER: Icons.ultraview_draw_eraser,
        DRAW_LASSO: Icons.ultraview_draw_lasso,
    }
    factory = factories.get(str(tool))
    if factory is None:
        return QIcon()
    return themed_glyph(factory, _ink)


class WidthSlider(QSlider):
    """Integer width editor. sliderMoved previews, valueChanged commits once."""

    cancelled = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Horizontal, parent)
        self.setRange(STROKE_WIDTH_MIN, STROKE_WIDTH_MAX)
        self.setPageStep(1)
        self.setTracking(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("粗细")
        self.setToolTip("拖动预览粗细，松开应用，Esc 取消")
        set_themed_style(self, """
            QSlider:horizontal {
                min-height: 20px; padding: 0 2px; border: 2px solid transparent;
                border-radius: 6px; background: transparent;
            }
            QSlider:horizontal:focus { border-color: {{ULTRAVIEW_AUTHOR_SELECTION}}; }
            QSlider::groove:horizontal {
                height: 3px; background: {{ULTRAVIEW_CHROME_LINE_STRONG}}; border-radius: 1px;
            }
            QSlider::sub-page:horizontal { background: {{ULTRAVIEW_AUTHOR_SELECTION}}; }
            QSlider::handle:horizontal {
                width: 14px; margin: -5px 0 -6px 0; border-radius: 7px;
                background: {{ULTRAVIEW_AUTHOR_SELECTION}};
            }
        """)

    def cancel_drag(self) -> bool:
        if not self.isSliderDown():
            return False
        # QAbstractSlider applies any pending position on setSliderDown(False).
        # Reset it first so cancellation cannot emit a committed value.
        self.setSliderPosition(self.value())
        self.setSliderDown(False)
        self.cancelled.emit()
        return True

    def event(self, event) -> bool:
        if event.type() == QEvent.ShortcutOverride and self.isSliderDown() and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape and self.cancel_drag():
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        # Native pressedControl can stay set after Esc until physical release.
        if self.isSliderDown():
            super().mouseMoveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.cancel_drag()
        super().hideEvent(event)


class _DrawPreview(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedHeight(44)
        self._tool = DEFAULT_DRAW_SUBTOOL
        self._style = DEFAULT_DRAW_PRESETS[self._tool][0]

    def set_style(self, tool: str, style: DrawPreset) -> None:
        self._tool = tool
        self._style = style
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        color = QColor(*pen_color(self._style.palette, tool=self._tool, theme=active_author_theme()))
        width = self._style.width_px_100
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # Fit the entire sample, including the round caps on very wide pens.
        scale = min(1.0, self.height() / (width + 24))
        painter.translate(0, self.height() / 2)
        painter.scale(scale, scale)
        left = 5 + width / 2
        span = self.width() / scale - 2 * left
        path = QPainterPath(QPointF(left, 0))
        for index in range(4):
            x = left + span * index / 4
            y = 12 if index % 2 else -12
            path.cubicTo(x + span / 12, y, x + span / 6, y, x + span / 4, 0)
        painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)


class _DrawColorButton(QToolButton):
    def __init__(self, token: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setStyleSheet(
            "QToolButton { background: transparent; border: 0; padding: 0; margin: 0;"
            f" min-height: {_DRAW_COLOR}px; min-width: {_DRAW_COLOR}px; }}"
        )
        self.setFixedSize(_DRAW_COLOR, _DRAW_COLOR)
        self.set_ink(DEFAULT_DRAW_SUBTOOL, token)

    def set_ink(self, tool: str, token: str) -> None:
        self._tool = tool
        self._token = token
        self.setObjectName(f"ultraViewDrawColor{token.title()}Button")
        self.setProperty("drawColor", token)
        name = _DRAW_COLORS.get(token, token)
        self.setToolTip(f"画笔颜色 · {name}")
        self.setAccessibleName(f"画笔颜色 · {name}")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect())
        if self.isChecked() or self.hasFocus() or self.underMouse():
            painter.setPen(QPen(_selection_blue_qcolor() if self.isChecked() or self.hasFocus() else _line(), 2))
            painter.drawEllipse(box.adjusted(3, 3, -3, -3))
        rgb = pen_color(self._token, tool=self._tool, theme=active_author_theme())[:3]
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(*rgb))
        painter.drawEllipse(box.adjusted(5, 5, -5, -5))


class _DrawSessionButton(QToolButton):
    def __init__(self, tool: str, parent: QWidget) -> None:
        super().__init__(parent)
        zh, en = _DRAW_ROW_LABELS[tool]
        self.setObjectName(f"ultraViewDraw{tool.title()}Button")
        self.setProperty("drawTool", tool)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAutoFillBackground(False)
        set_themed_style(self, _draw_tool_style)
        self.setFixedHeight(GRID_CELL_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setIcon(_draw_subtool_icon(tool))
        self.setIconSize(QSize(20, 20))
        self.setText(zh)
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setAccessibleName("橡皮擦 整笔擦除" if tool == DRAW_ERASER else zh)
        self.setToolTip({
            DRAW_ERASER: _ERASER_TOOLTIP,
            DRAW_LASSO: _LASSO_TOOLTIP,
        }.get(tool, f"{zh} · {en}"))


class DrawPopover(ToolFlyoutSurface):
    """One current width and color per ink tool. Legacy presets remain read-only."""

    min_width = _DRAW_FLYOUT_MIN_WIDTH
    tool_selected = pyqtSignal(str, int)
    layoutChanged = pyqtSignal()
    SETTINGS_GROUP = "UltraViewDrawCurrent"
    LEGACY_GROUP = "UltraViewDrawPresets"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewDrawPopover")
        settings = QSettings()
        self._styles = {tool: self._load_style(settings, tool) for tool in DRAW_INK_SUBTOOLS}
        self._active_tool = DEFAULT_DRAW_SUBTOOL
        self._tool_buttons: dict[str, QToolButton] = {}
        self._color_buttons: dict[str, _DrawColorButton] = {}
        self._build_rows()
        self._sync_checked()

    @classmethod
    def _load_style(cls, settings: QSettings, tool: str) -> DrawPreset:
        for prefix in (f"{cls.SETTINGS_GROUP}/{tool}", f"{cls.LEGACY_GROUP}/{tool}/0"):
            palette = settings.value(f"{prefix}/palette")
            width = settings.value(f"{prefix}/width_px_100")
            if not isinstance(palette, str) or normalize_ink_palette(palette) != palette:
                continue
            if type(width) not in (str, int):
                continue
            try:
                width = int(width)
            except ValueError:
                continue
            if STROKE_WIDTH_MIN <= width <= STROKE_WIDTH_MAX:
                return DrawPreset(palette, width)
        return DEFAULT_DRAW_PRESETS[tool][0]

    def subtools(self) -> tuple[str, ...]:
        return DRAW_SUBTOOLS

    def presets(self, tool: str) -> tuple[DrawPreset, ...]:
        return (self._styles[tool],) if tool in self._styles else ()

    def session_button(self, tool: str) -> QToolButton | None:
        return self._tool_buttons.get(tool)

    def active_tool(self) -> tuple[str, int]:
        return self._active_tool, 0

    def choose_tool(self, tool: str, preset_index: int = 0) -> None:
        if preset_index != 0:
            raise ValueError("drawing tools have only one current style")
        self._width_slider.cancel_drag()
        self._active_tool = normalize_draw_subtool(tool)
        self._sync_checked()
        self.tool_selected.emit(self._active_tool, 0)

    def _build_rows(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(4)
        for tool in DRAW_SUBTOOLS:
            button = _DrawSessionButton(tool, self._content)
            button.clicked.connect(self._on_tool_clicked)
            self._tool_buttons[tool] = button
            row.addWidget(button, 1)
        self.inner_layout().addLayout(row)

        self._editor = QWidget(self._content)
        editor = QVBoxLayout(self._editor)
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setSpacing(6)
        self._preview = _DrawPreview(self._editor)
        editor.addWidget(self._preview)
        widths = QHBoxLayout()
        widths.addWidget(QLabel("粗细", self._editor))
        self._width_slider = WidthSlider(self._editor)
        self._width_slider.setObjectName("ultraViewDrawWidthSlider")
        self._width_slider.sliderMoved.connect(self._show_width)
        self._width_slider.valueChanged.connect(self._on_width_changed)
        widths.addWidget(self._width_slider, 1)
        self._width_label = QLabel(self._editor)
        self._width_label.setMinimumWidth(self._width_label.fontMetrics().horizontalAdvance("64 px"))
        self._width_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        widths.addWidget(self._width_label)
        editor.addLayout(widths)

        colors = QWidget(self._editor)
        colors.setObjectName("ultraViewDrawColorRow")
        color_row = QHBoxLayout(colors)
        color_row.setContentsMargins(0, 0, 0, 0)
        color_row.setSpacing(1)
        for token in _DRAW_COLORS:
            button = _DrawColorButton(token, colors)
            button.clicked.connect(self._on_color_clicked)
            self._color_buttons[token] = button
            color_row.addWidget(button)
        self._extra = _DrawColorButton("extra", colors)
        self._extra.clicked.connect(self._on_color_clicked)
        self._extra.hide()
        color_row.addWidget(self._extra)
        editor.addWidget(colors)
        self.inner_layout().addWidget(self._editor)

    def _sync_checked(self) -> None:
        tool = self._active_tool
        for name, button in self._tool_buttons.items():
            button.setChecked(name == tool)
        ink = is_draw_ink_subtool(tool)
        resize = self._editor.isHidden() == ink
        self._editor.setVisible(ink)
        if ink:
            style = self._styles[tool]
            with QSignalBlocker(self._width_slider):
                self._width_slider.setValue(style.width_px_100)
            self._show_width(style.width_px_100)
            extra = style.palette not in _DRAW_COLORS
            resize |= self._extra.isHidden() == extra
            if extra:
                self._extra.set_ink(tool, style.palette)
            self._extra.setVisible(extra)
            for token, button in self._color_buttons.items():
                button.set_ink(tool, token)
                button.setChecked(token == style.palette)
            self._extra.setChecked(extra)
        if resize:
            self.layoutChanged.emit()

    def _show_width(self, width: int) -> None:
        self._width_label.setText(f"{width} px")
        tool = self._active_tool
        if tool in self._styles:
            self._preview.set_style(tool, DrawPreset(self._styles[tool].palette, width))

    def _on_tool_clicked(self) -> None:
        self.choose_tool(self.sender().property("drawTool"))

    def _on_width_changed(self, width: int) -> None:
        self._set_style(DrawPreset(self._styles[self._active_tool].palette, width))

    def _on_color_clicked(self) -> None:
        token = self.sender().property("drawColor")
        self._set_style(DrawPreset(token, self._styles[self._active_tool].width_px_100))

    def _set_style(self, style: DrawPreset) -> None:
        tool = self._active_tool
        if self._styles[tool] != style:
            self._styles[tool] = style
            settings = QSettings()
            prefix = f"{self.SETTINGS_GROUP}/{tool}"
            settings.setValue(f"{prefix}/palette", style.palette)
            settings.setValue(f"{prefix}/width_px_100", style.width_px_100)
            self.tool_selected.emit(tool, 0)
        self._sync_checked()


class _PreviewChoiceButton(QToolButton):
    """One picker row with an explicit presentation role and accessible text."""

    def __init__(
        self,
        value: object,
        label: str,
        presentation: str,
        parent: QWidget | None = None,
        *,
        swatch_role: str = "",
    ) -> None:
        super().__init__(parent)
        self._value = value
        self._label = str(label)
        self._presentation = str(presentation or "label")
        self._swatch_role = str(swatch_role or "")
        self.setProperty("choiceValue", value)
        self.setProperty("presentationRole", self._presentation)
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(MENU_ROW_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip(self._label)
        self.setAccessibleName(self._label)
        self.setText("")
        self.setIcon(QIcon())
        self.setStyleSheet(
            f"QToolButton {{ background-color: transparent; border: 0; border-radius: {BUTTON_RADIUS}px; }}"
        )

    def presentation_role(self) -> str:
        return self._presentation

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(self.rect())
        fill = QPainterPath()
        fill.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), BUTTON_RADIUS, BUTTON_RADIUS)
        if self.isChecked():
            painter.fillPath(fill, QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_TOOL_CHECKED_BG"]))
        elif self.underMouse():
            painter.fillPath(fill, QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_TOOL_HOVER_BG"]))
        text_color = QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SELECTION"]) if self.isChecked() else _ink()
        preview = QRectF(10.0, 7.0, 28.0, 20.0)
        # Font-size rows are numbers only — a baseline preview made them look
        # like line-width and squeezed larger digits off the narrow column.
        text_left = 12.0
        if self._presentation not in ("font", "font_size", "card_size"):
            self._paint_preview(painter, preview)
            text_left = 44.0
        painter.setPen(text_color)
        font = self.font()
        if self._presentation == "font":
            families = font_candidates(self._value)
            font = QFont(families[0] if families else "sans-serif", 12)
        elif self._presentation == "font_size":
            font = QFont(font)
            font.setPixelSize(13)
        painter.setFont(font)
        text_box = QRectF(text_left, 0.0, max(8.0, rect.width() - text_left - 22.0), rect.height())
        metrics = QFontMetrics(font)
        elided = metrics.elidedText(self._label, Qt.ElideRight, int(text_box.width()))
        painter.drawText(text_box, int(Qt.AlignVCenter | Qt.AlignLeft), elided)
        if self.isChecked():
            painter.setPen(QPen(QColor(_selection_blue()), 1.6))
            painter.drawText(
                QRectF(rect.right() - 20.0, 0.0, 16.0, rect.height()),
                int(Qt.AlignCenter),
                "✓",
            )

    def _paint_preview(self, painter: QPainter, box: QRectF) -> None:
        painter.save()
        painter.setPen(QPen(_ink(), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        value = self._value
        role = self._presentation
        if role == "line_width":
            try:
                width = max(1.0, float(value or 2))
            except (TypeError, ValueError):
                width = 2.0
            painter.setPen(QPen(_ink(), width, Qt.SolidLine, Qt.RoundCap))
            mid = box.center().y()
            painter.drawLine(QPointF(box.left(), mid), QPointF(box.right(), mid))
        elif role == "dash":
            pen = QPen(_ink(), 2.0, Qt.DashLine if value == "dashed" else Qt.SolidLine, Qt.RoundCap)
            if value == "dotted":
                pen.setStyle(Qt.DotLine)
            painter.setPen(pen)
            mid = box.center().y()
            painter.drawLine(QPointF(box.left(), mid), QPointF(box.right(), mid))
        elif role == "route":
            path = QPainterPath()
            if value == "elbow":
                path.moveTo(box.left(), box.bottom() - 4)
                path.lineTo(box.center().x(), box.bottom() - 4)
                path.lineTo(box.center().x(), box.top() + 4)
                path.lineTo(box.right(), box.top() + 4)
            else:
                path.moveTo(box.left(), box.center().y())
                path.lineTo(box.right(), box.center().y())
            painter.drawPath(path)
        elif role == "head":
            mid = box.center().y()
            painter.drawLine(QPointF(box.left(), mid), QPointF(box.right() - 6, mid))
            if value == "arrow":
                head = QPainterPath()
                head.moveTo(box.right(), mid)
                head.lineTo(box.right() - 8, mid - 4)
                head.lineTo(box.right() - 8, mid + 4)
                head.closeSubpath()
                painter.setBrush(_ink())
                painter.drawPath(head)
        elif role == "align":
            y0 = box.top() + 4
            widths = {"left": (0.0, 0.7), "center": (0.15, 0.7), "right": (0.3, 0.7)}
            left_frac, span = widths.get(str(value), (0.0, 1.0))
            for index in range(3):
                y = y0 + index * 5
                x0 = box.left() + box.width() * left_frac
                painter.drawLine(QPointF(x0, y), QPointF(x0 + box.width() * span, y))
        elif role == "list":
            y = box.center().y()
            if value == "number":
                painter.drawText(box, int(Qt.AlignVCenter | Qt.AlignLeft), "1.")
            elif value == "bullet":
                painter.setBrush(_ink())
                painter.drawEllipse(QPointF(box.left() + 6, y), 2.2, 2.2)
            else:
                painter.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        elif role == "tool":
            painter.drawLine(box.bottomLeft() + QPointF(4, -4), box.topRight() + QPointF(-4, 4))
        elif role == "corner":
            try:
                radius = max(0.0, float(value or 0) / 3.0)
            except (TypeError, ValueError):
                radius = 0.0
            painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), radius, radius)
        elif role == "swatch" and self._swatch_role:
            appearance = resolve_swatch(self._swatch_role, value, active_author_theme())
            paint_swatch_appearance(painter, box, appearance, radius=4.0)
        painter.restore()


class _SwatchChip(QToolButton):
    """Palette cell that always uses the shared swatch resolver."""

    def __init__(
        self, token: object, appearance: SwatchAppearance, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._role = appearance.role
        self._token = token
        self.setFixedSize(_STICKY_SWATCH, _STICKY_SWATCH)
        self.setFocusPolicy(Qt.TabFocus)
        self.setProperty("choiceValue", token)
        self.setProperty("presentationRole", "swatch")
        self.setCheckable(True)
        self.setToolTip(appearance.tooltip)
        self.setAccessibleName(appearance.tooltip)
        self.setAutoFillBackground(False)
        self.setStyleSheet(
            "QToolButton { background-color: transparent; border: 0; border-radius: 4px; min-height: 28px; min-width: 28px; padding: 0; }"
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        box = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        appearance = resolve_swatch(self._role, self._token, active_author_theme())
        paint_swatch_appearance(painter, box, appearance, radius=4.0)
        if self.isChecked() or self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(_selection_blue()), 2.0))
            painter.drawRoundedRect(box, 4.0, 4.0)


class FormatChoiceFlyout(ToolFlyoutSurface):
    """Anchored picker reused by the selection toolbar. Height follows content."""

    min_width = 0
    choice_selected = pyqtSignal(object)
    width_preview = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, windowed=False)
        self.setObjectName("ultraViewFormatChoiceFlyout")
        self._columns = 1
        self._presentation = "label"

    def presentation_role(self) -> str:
        return self._presentation

    def present_width(self, current: int | None, maximum: int) -> None:
        """Show the actual saved width, with no write on opening or dismissal."""
        self._begin_present()
        self._presentation = "line_width"
        self._columns = 1
        self.min_width = 244
        self.setMinimumWidth(self.min_width)
        self.set_body_margins(*_LABEL_BODY_MARGINS)
        host = QWidget(self._content)
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        slider = WidthSlider(host)
        slider.setObjectName("ultraViewFormatWidthSlider")
        slider.setMaximum(maximum)
        mixed = type(current) is not int
        slider.setProperty("mixed", mixed)
        if not mixed:
            slider.setValue(current)
        label = QLabel("混合" if mixed else f"{current} px", host)
        label.setObjectName("ultraViewFormatWidthValue")
        label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance(f"{maximum} px"))
        row.addWidget(slider, 1)
        row.addWidget(label)
        self.inner_layout().addWidget(host)
        slider.sliderMoved.connect(self._preview_width)
        slider.sliderReleased.connect(self._end_width_preview)
        slider.valueChanged.connect(self._commit_width)

    def cancel_width_drag(self) -> bool:
        slider = self._content.findChild(WidthSlider)
        return slider is not None and slider.cancel_drag()

    def _preview_width(self, value: int) -> None:
        self._content.findChild(QLabel, "ultraViewFormatWidthValue").setText(f"{value} px")
        self.width_preview.emit(value)

    def _end_width_preview(self) -> None:
        slider = self.sender()
        if slider.property("mixed") and slider.sliderPosition() == slider.value():
            self._content.findChild(QLabel, "ultraViewFormatWidthValue").setText("混合")
        self.width_preview.emit(None)

    def _commit_width(self, value: int) -> None:
        self.choice_selected.emit(value)
        self.close()

    def present_labels(
        self,
        choices: Sequence[tuple[object, str]],
        *,
        current=None,
        presentation: str = "label",
        swatch_role: str = "",
    ) -> None:
        self._begin_present()
        self.set_body_margins(*_LABEL_BODY_MARGINS)
        self._body.setSpacing(2)
        host = QWidget(self._content)
        host.setObjectName("ultraViewFormatChoiceList")
        column = QVBoxLayout(host)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self._columns = 1
        self._presentation = str(presentation or "label")
        for value, label in choices:
            button = _PreviewChoiceButton(
                value,
                str(label),
                self._presentation,
                host,
                swatch_role=swatch_role,
            )
            button.setChecked(value == current)
            button.clicked.connect(self._on_clicked)
            column.addWidget(button)
        self._apply_presentation_width(self._presentation)
        self.inner_layout().addWidget(host)

    def present_palette(
        self,
        tokens: Sequence[object],
        *,
        current=None,
        color_rgb: dict[object, tuple[int, int, int]] | None = None,
        swatch_role: str = "fill",
    ) -> None:
        del color_rgb
        self._begin_present()
        self.set_body_margins(*_PALETTE_BODY_MARGINS)
        self._body.setSpacing(10)
        host = QWidget(self._content)
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self._columns = 4
        self._presentation = "swatch"
        self.min_width = 0
        self.setMinimumWidth(0)
        self.setMaximumWidth(_QWIDGETSIZE_MAX)
        for index, token in enumerate(tokens):
            appearance = resolve_swatch(swatch_role, token, active_author_theme())
            button = _SwatchChip(token, appearance, host)
            button.setChecked(token == current)
            button.clicked.connect(self._on_clicked)
            grid.addWidget(button, index // 4, index % 4)
        self.inner_layout().addWidget(host)

    def _apply_presentation_width(self, presentation: str) -> None:
        lo, hi = _PICKER_WIDTHS.get(str(presentation), (120, 168))
        self.min_width = lo
        self.setMinimumWidth(lo)
        self.setMaximumWidth(hi)

    def present_shapes(self, shapes: Sequence[str], *, current: str | None = None) -> None:
        self._begin_present()
        host = QWidget(self._content)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._columns = 1
        self._presentation = "shape"
        self.min_width = _SHAPE_FLYOUT_MIN_WIDTH
        self.setMinimumWidth(_SHAPE_FLYOUT_MIN_WIDTH)
        self.setMaximumWidth(_SHAPE_FLYOUT_MAX_WIDTH)
        catalog = {kind: (title, shortcut, family) for kind, title, shortcut, family in _SHAPE_CATALOG}
        for shape in shapes:
            title, shortcut, family = catalog.get(str(shape), (str(shape), "", "shape"))
            button = _CatalogRow(str(shape), family, title, shortcut, host)
            button.setProperty("choiceValue", shape)
            button.setChecked(shape == current)
            button.clicked.connect(self._on_clicked)
            layout.addWidget(button)
        self.inner_layout().addWidget(host)

    def column_count(self) -> int:
        return int(self._columns)

    def content_size(self) -> QSize:  # noqa: N802
        """Natural size from the new host layout, not the live scroll viewport."""
        self.ensurePolished()
        self._inner.ensurePolished()
        self._content.ensurePolished()
        layout = self.inner_layout()
        margins = layout.contentsMargins() if layout is not None else None
        extra_w = (margins.left() + margins.right()) if margins is not None else 0
        extra_h = (margins.top() + margins.bottom()) if margins is not None else 0
        width = extra_w
        height = extra_h
        if layout is not None:
            layout.invalidate()
            layout.activate()
            spacing = int(layout.spacing())
            counted = 0
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget() if item is not None else None
                if widget is None:
                    continue
                widget.ensurePolished()
                inner = widget.layout()
                if inner is not None:
                    inner.invalidate()
                    inner.activate()
                    hint = inner.sizeHint()
                else:
                    hint = widget.sizeHint()
                if counted:
                    height += spacing
                width = max(width, int(hint.width()) + extra_w)
                height += max(int(hint.height()), 0)
                counted += 1
        width = max(width, int(self.min_width or 0), 1)
        height = max(height, 1)
        max_w = int(self.maximumWidth())
        max_h = int(self.maximumHeight())
        if 0 < max_w < _QWIDGETSIZE_MAX:
            width = min(width, max_w)
        if 0 < max_h < _QWIDGETSIZE_MAX:
            height = min(height, max_h)
        return QSize(width, height)

    def _begin_present(self) -> None:
        self._replace_content_root()
        self.min_width = 0
        self.setMinimumWidth(0)
        self.setMaximumWidth(_QWIDGETSIZE_MAX)
        self.setMinimumHeight(0)
        self.setMaximumHeight(_QWIDGETSIZE_MAX)
        self._scroll.setMinimumSize(0, 0)
        self._scroll.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def _replace_content_root(self) -> None:
        old = self._scroll.takeWidget()
        if old is not None:
            old.hide()
            old.setParent(None)
            # Synchronous destroy: deleteLater leaves translucent pixels from the
            # previous width/dash rows ghosted under the next palette body.
            if not sip.isdeleted(old):
                sip.delete(old)
        self._content = QWidget()
        self._content.setObjectName("ultraViewToolFlyoutContent")
        self._content.setAttribute(Qt.WA_TranslucentBackground, True)
        self._content.setAutoFillBackground(False)
        self._body = QVBoxLayout(self._content)
        self._body.setContentsMargins(*_DEFAULT_BODY_MARGINS)
        self._body.setSpacing(8)
        self._scroll.setWidget(self._content)
        self._apply_round_clip()
        self.update()

    def _clear_body(self) -> None:
        self._begin_present()

    def _on_clicked(self) -> None:
        sender = self.sender()
        if isinstance(sender, QToolButton):
            self.choice_selected.emit(sender.property("choiceValue"))
            self.close()


_ICON_FOR_KEY = {
    "sync": Icons.ultraview_sync,
    "open": Icons.ultraview_open_source,
    "focus": Icons.ultraview_focus,
    "fit": Icons.ultraview_fit_to_image,
    "card_size": Icons.ultraview_fit,
    "lock": Icons.ultraview_lock,
    "duplicate": Icons.ultraview_copy,
    "align": Icons.ultraview_align_left,
    "align_left": Icons.ultraview_align_left,
    "align_center": Icons.ultraview_align_center,
    "align_right": Icons.ultraview_align_right,
    "align_top": Icons.ultraview_align_top,
    "align_middle": Icons.ultraview_align_middle,
    "align_bottom": Icons.ultraview_align_bottom,
    "list_style": Icons.ultraview_list_style,
    "link": Icons.ultraview_link,
    "text": Icons.ultraview_author_text,
    "label": Icons.ultraview_label,
    "route": Icons.ultraview_route,
    "start_head": Icons.ultraview_start_head,
    "end_head": Icons.ultraview_end_head,
    "tool": Icons.ultraview_draw_pen,
    "corner": Icons.ultraview_corner,
    "distribute_h": Icons.ultraview_distribute_h,
    "distribute_v": Icons.ultraview_distribute_v,
}


class _FormatButton(QToolButton):
    """Icon / swatch / line / short-value control. Visible text is the exception."""

    def __init__(self, control: ToolbarControl, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._control = control
        self.setObjectName(f"ultraViewSelection{control.key.title().replace('_', '')}Button")
        self.setProperty("role", "selectionToolbarCell")
        self.setProperty("chrome", "ultraview")
        if control.key == "font_role":
            self.setFixedSize(_FONT_CELL_WIDTH, _CONTROL_SIZE)
        elif control.key == "font_size":
            self.setFixedSize(_SIZE_CELL_WIDTH, _CONTROL_SIZE)
        else:
            self.setFixedSize(_CONTROL_SIZE, _CONTROL_SIZE)
        self.setAutoRaise(True)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.apply_control(control)

    def control(self) -> ToolbarControl:
        return self._control

    def apply_control(self, control: ToolbarControl) -> None:
        self._control = control
        self.setProperty("formatKey", control.key)
        self.setProperty("iconRole", control.icon_role)
        self.setProperty("mixed", "true" if control.mixed else "false")
        self.setCheckable(control.checkable)
        self.setChecked(control.checked)
        self.setEnabled(control.enabled)
        tip = control.tooltip or control.label
        if control.mixed:
            tip = f"{tip} · 混合"
        elif control.key == "width" and control.value is not None:
            tip = f"{tip} · {control.value} px"
        if control.icon_role == "swatch" and control.swatch_role:
            appearance = resolve_swatch(control.swatch_role, control.value, active_author_theme())
            if appearance.transparent and not control.mixed:
                tip = "透明"
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        if control.icon_role in {"value", "glyph"} and control.visible_text and not control.mixed:
            self.setText(control.visible_text)
            self.setToolButtonStyle(Qt.ToolButtonTextOnly)
            self.setIcon(QIcon())
        else:
            self.setText("")
            self.setToolButtonStyle(Qt.ToolButtonIconOnly)
            factory = _ICON_FOR_KEY.get(control.key)
            if factory and control.icon_role == "icon":
                if control.key == "lock" and not control.checked:
                    factory = Icons.ultraview_unlock
                self.setIcon(themed_glyph(factory, _ink))
                self.setIconSize(QSize(18, 18))
            else:
                self.setIcon(QIcon())
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        role = self._control.icon_role
        if role not in {"swatch", "line", "dash", "shape"} and not self._control.mixed:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        box = QRectF(self.rect()).adjusted(8.0, 8.0, -8.0, -8.0)
        if self._control.mixed:
            painter.setPen(_ink())
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignCenter, "混合")
            return
        value = self._control.value
        if role == "swatch":
            swatch_role = str(self._control.swatch_role or "")
            if not swatch_role:
                swatch_role = "fill" if value is None else "ink"
            appearance = resolve_swatch(swatch_role, value, active_author_theme())
            paint_swatch_appearance(painter, box, appearance, radius=6.0)
            return
        if role in {"line", "dash"}:
            color = QColor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_INK"])
            pen = QPen(color, 2.0 if role == "dash" else max(1.5, float(value or 2)))
            if role == "dash" and value == "dashed":
                pen.setStyle(Qt.DashLine)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            mid = box.center().y()
            painter.drawLine(QPointF(box.left(), mid), QPointF(box.right(), mid))
            return
        if role == "shape":
            kind = str(value or "rectangle")
            path = shape_path(
                kind if kind in CLOSED_SHAPE_TYPES else "rectangle",
                box,
                corner_radius=6 if kind == "rounded_rectangle" else 0,
            )
            if path.isEmpty() and kind in {"square", "wide"}:
                path = QPainterPath()
                path.addRoundedRect(box, 4.0 if kind == "square" else 8.0, 4.0)
            painter.setPen(QPen(_ink(), 1.4))
            painter.setBrush(theme_qcolor(ULTRAVIEW_COLORS["ULTRAVIEW_AUTHOR_SELECTION_WASH"], 28))
            if not path.isEmpty():
                painter.drawPath(path)


def _controls_schema(kind: str, controls: Sequence[ToolbarControl]) -> tuple:
    return (
        str(kind),
        tuple(
            (
                control.key,
                str(control.group or ""),
                bool(control.wide),
                str(control.icon_role),
                str(control.swatch_role or ""),
            )
            for control in controls
        ),
    )


class SelectionToolbar(QFrame):
    """48 px icon-first selection chrome. Page owns when it is shown."""

    format_requested = pyqtSignal(str, object)
    more_requested = pyqtSignal()
    schema_will_rebuild = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewSelectionToolbar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedHeight(_TOOLBAR_HEIGHT)
        self._kind = ""
        self._compact = False
        self._available_width = _QWIDGETSIZE_MAX
        self._overflow: tuple[str, ...] = ()
        self._caps: SelectionCapabilities | None = None
        self._schema: tuple | None = None
        self._buttons_by_key: dict[str, QToolButton] = {}
        self._dividers: list[QFrame] = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setSpacing(0)
        self._spine_bar = QFrame(self)
        self._spine_bar.setObjectName("ultraViewSignalSpine")
        self._spine_bar.hide()
        self._spine_label = QLabel("")
        self._spine_label.setObjectName("ultraViewSignalSpineLabel")
        self._spine_label.hide()
        self._body = QWidget(self)
        self._body_layout = QHBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(2)
        layout.addWidget(self._body, 1)
        self._more = QToolButton(self)
        self._more.setObjectName("ultraViewSelectionToolbarMore")
        self._more.setProperty("role", "selectionToolbarCell")
        self._more.setProperty("chrome", "ultraview")
        self._more.setIcon(themed_glyph(Icons.ultraview_more, _ink))
        self._more.setIconSize(QSize(18, 18))
        self._more.setToolTip("更多")
        self._more.setAccessibleName("更多")
        self._more.setFixedSize(_CONTROL_SIZE, _CONTROL_SIZE)
        self._more.setAutoRaise(True)
        self._more.setAutoFillBackground(False)
        self._more.setAttribute(Qt.WA_StyledBackground, True)
        self._more.clicked.connect(self.more_requested.emit)
        layout.addWidget(self._more)
        self._last_group = ""
        self.set_kind("sticky")

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect().adjusted(0, 0, -1, -1)), _TOOLBAR_RADIUS, _TOOLBAR_RADIUS)
        painter.fillPath(path, _surface())
        painter.setPen(_line())
        painter.drawPath(path)

    def kind(self) -> str:
        return self._kind

    def set_available_width(self, width: int) -> None:
        self._available_width = max(0, int(width))

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        # Fit a prefix, including its group separators. Never leave a trailing
        # divider, or make a hidden control unreachable from More.
        margins = self.layout().contentsMargins()
        remaining = self._available_width - margins.left() - margins.right() - self._more.width()
        gap = self._body_layout.spacing()
        pending = None
        overflow = []
        count = 0
        for index in range(self._body_layout.count()):
            widget = self._body_layout.itemAt(index).widget()
            if not isinstance(widget, QToolButton):
                pending = widget
                widget.hide()
                continue
            cost = widget.width() + (gap if count else 0)
            if pending is not None and count:
                cost += pending.sizeHint().width() + gap
            if overflow or cost > remaining:
                widget.hide()
                overflow.append(str(widget.property("formatKey")))
            else:
                if pending is not None and count:
                    pending.show()
                widget.show()
                remaining -= cost
                count += 1
            pending = None
        self._overflow = tuple(overflow)

    def set_kind(self, kind: str) -> None:
        checked = str(kind or "sticky")
        self.schema_will_rebuild.emit()
        self._kind = checked
        self._clear_body()
        placeholders = {
            "card": (
                ToolbarControl("sync", "更新"),
                ToolbarControl("open", "打开源 View"),
                ToolbarControl("focus", "放大查看"),
                ToolbarControl("fit", "按原图比例"),
                ToolbarControl("card_size", "大小"),
                ToolbarControl("lock", "锁定", checkable=True),
            ),
            "card_author": (ToolbarControl("lock", "锁定", checkable=True),),
            "sticky": (
                ToolbarControl(
                    "palette",
                    "色板",
                    "色板",
                    icon_role="swatch",
                    value="yellow",
                    group="style",
                    swatch_role="sticky",
                ),
                ToolbarControl("font_size", "字号", "字号", icon_role="value", visible_text="14", group="type"),
                ToolbarControl("lock", "锁定", "锁定", checkable=True, icon_role="icon", group="object"),
            ),
            "text": (
                ToolbarControl("font_role", "字体", "字体", icon_role="value", visible_text="Sans", group="font"),
                ToolbarControl("font_size", "字号", "字号", icon_role="value", visible_text="14", group="font"),
                ToolbarControl("bold", "B", "加粗", checkable=True, icon_role="glyph", visible_text="B", group="format"),
                ToolbarControl("italic", "I", "斜体", checkable=True, icon_role="glyph", visible_text="I", group="format"),
                ToolbarControl("underline", "U", "下划线", checkable=True, icon_role="glyph", visible_text="U", group="format"),
                ToolbarControl("link", "链接", "编辑链接", group="format"),
                ToolbarControl("lock", "锁定", "锁定", checkable=True, icon_role="icon", wide=True, group="object"),
            ),
            "shape": (
                ToolbarControl("shape", "形状", "形状", icon_role="shape", value="rectangle", group="style"),
                ToolbarControl(
                    "fill",
                    "填充色",
                    "填充色",
                    icon_role="swatch",
                    value="blue",
                    group="style",
                    swatch_role="fill",
                ),
                ToolbarControl(
                    "stroke",
                    "描边色",
                    "描边色",
                    icon_role="swatch",
                    value="ink",
                    group="style",
                    swatch_role="stroke",
                ),
                ToolbarControl("width", "线宽", "线宽", icon_role="line", value=2, group="style"),
                ToolbarControl("dash", "线型", "线型", icon_role="dash", value="solid", group="style"),
                ToolbarControl("lock", "锁定", "锁定", checkable=True, icon_role="icon", wide=True, group="object"),
            ),
            "connector": (
                ToolbarControl("route", "路径", "路径", icon_role="icon", value="straight", group="ends"),
                ToolbarControl(
                    "color",
                    "颜色",
                    "颜色",
                    icon_role="swatch",
                    value="ink",
                    group="stroke",
                    swatch_role="stroke",
                ),
                ToolbarControl("width", "线宽", "线宽", icon_role="line", value=2, group="stroke"),
                ToolbarControl("lock", "锁定", "锁定", checkable=True, icon_role="icon", wide=True, group="object"),
            ),
            "stroke": (
                ToolbarControl("tool", "笔种", "笔种", icon_role="icon", value="pen", group="tool"),
                ToolbarControl(
                    "color",
                    "颜色",
                    "颜色",
                    icon_role="swatch",
                    value="ink",
                    group="ink",
                    swatch_role="ink",
                ),
                ToolbarControl("width", "线宽", "线宽", icon_role="line", value=4, group="ink"),
                ToolbarControl("lock", "锁定", "锁定", checkable=True, icon_role="icon", wide=True, group="object"),
            ),
            "mixed": (
                ToolbarControl("lock", "锁定", "锁定", checkable=True, icon_role="icon", group="object"),
            ),
        }
        controls = placeholders.get(checked, ())
        for control in controls:
            self._add_control(control)
        self._schema = _controls_schema(checked, controls)
        self.set_compact(self._compact)

    def apply_capabilities(self, caps: SelectionCapabilities) -> None:
        """Update controls in place unless the control schema changed."""
        if self._caps is not None and self._caps.selection != caps.selection:
            self.schema_will_rebuild.emit()
        self._caps = caps
        kind = str(caps.kind or "mixed")
        self._kind = kind
        if kind in {"empty", ""}:
            schema = _controls_schema(kind, ())
            if schema != self._schema:
                self.schema_will_rebuild.emit()
                self._clear_body()
                self._schema = schema
            self.set_compact(self._compact)
            return
        schema = _controls_schema(kind, caps.controls)
        if schema == self._schema and self._buttons_by_key:
            self._update_controls(caps.controls)
            self.set_compact(self._compact)
            return
        self.schema_will_rebuild.emit()
        self._clear_body()
        for control in caps.controls:
            self._add_control(control)
        self._schema = schema
        self.set_compact(self._compact)

    def button(self, key: str) -> QToolButton | None:
        widget = self._buttons_by_key.get(str(key))
        if widget is None or widget is self._more or widget.isHidden():
            return None
        return widget

    def more_button(self) -> QToolButton:
        return self._more

    def capabilities(self) -> SelectionCapabilities | None:
        return self._caps

    def overflow_keys(self) -> tuple[str, ...]:
        return self._overflow

    def prepare_layout(self) -> None:
        """Activate outer and body layouts so sizeHint matches the schema."""
        layout = self.layout()
        if layout is not None:
            layout.activate()
        self._body_layout.activate()

    def _clear_body(self) -> None:
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._last_group = ""
        self._buttons_by_key = {}
        self._overflow = ()
        self._dividers = []
        self._schema = None

    def group_dividers(self) -> tuple[QFrame, ...]:
        return tuple(self._dividers)

    def set_shape_type(self, shape: str) -> None:
        """Hide corner control for shapes that do not have semantic corners."""
        allow_corner = str(shape) in {"rectangle", "rounded_rectangle"}
        for index in range(self._body_layout.count()):
            widget = self._body_layout.itemAt(index).widget()
            if not isinstance(widget, QToolButton):
                continue
            key = str(widget.property("formatKey") or "")
            if key == "corner":
                widget.setVisible(allow_corner)
            else:
                widget.show()
        self.set_compact(self._compact)

    def set_mixed_keys(self, keys: tuple[str, ...]) -> None:
        for key in keys:
            button = self.button(key)
            if button is not None:
                button.setProperty("mixed", "true")
                button.setText("")

    def visible_button_texts(self) -> tuple[str, ...]:
        texts = []
        for index in range(self._body_layout.count()):
            widget = self._body_layout.itemAt(index).widget()
            if isinstance(widget, QToolButton) and widget.isVisible():
                texts.append(widget.text().strip())
        if self._more.isVisible():
            texts.append(self._more.text().strip())
        return tuple(text for text in texts if text)

    def forbidden_visible_words(self) -> tuple[str, ...]:
        found = []
        for text in self.visible_button_texts():
            if text in FORBIDDEN_TOOLBAR_WORDS:
                found.append(text)
        return tuple(found)

    def _add_group_divider(self) -> None:
        wrap = QWidget(self._body)
        wrap.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        inner = QHBoxLayout(wrap)
        inner.setContentsMargins(4, 0, 4, 0)
        inner.setSpacing(0)
        divider = QFrame(wrap)
        divider.setObjectName("ultraViewSelectionToolbarDivider")
        divider.setProperty("role", "selectionToolbarDivider")
        divider.setFixedSize(1, 24)
        inner.addWidget(divider, 0, Qt.AlignVCenter)
        self._body_layout.addWidget(wrap)
        self._dividers.append(divider)

    def _add_control(self, control: ToolbarControl) -> None:
        group = str(control.group or "")
        if group and self._last_group and group != self._last_group:
            self._add_group_divider()
        if group:
            self._last_group = group
        button = _FormatButton(control, self._body)
        button.clicked.connect(self._emit_format)
        self._body_layout.addWidget(button)
        button.show()
        self._buttons_by_key[control.key] = button

    def _update_controls(self, controls: Sequence[ToolbarControl]) -> None:
        for control in controls:
            button = self._buttons_by_key.get(control.key)
            if isinstance(button, _FormatButton):
                button.apply_control(control)

    def _add_body_button(
        self,
        key: str,
        label: str,
        *,
        wide: bool = False,
        tooltip: str | None = None,
        checkable: bool = False,
    ) -> None:
        self._add_control(
            ToolbarControl(
                key,
                label,
                tooltip or label,
                checkable=checkable,
                wide=wide,
                icon_role="glyph" if key in {"bold", "italic", "underline"} else "icon",
                visible_text=label if key in {"bold", "italic", "underline", "font_role", "font_size"} else "",
            )
        )

    def _emit_format(self) -> None:
        sender = self.sender()
        if isinstance(sender, QToolButton):
            key = str(sender.property("formatKey") or "")
            value: object = sender.isChecked() if sender.isCheckable() else True
            self.format_requested.emit(key, value)
