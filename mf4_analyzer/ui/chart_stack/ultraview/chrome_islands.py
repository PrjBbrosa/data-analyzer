"""Floating UltraView island chrome.

Global, Board, Status, Navigation, and Card-context islands. They project
local visual state only: the page owns workspace mutation and overlay
placement.
"""
from __future__ import annotations

from functools import partial

from PyQt5.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QToolButton,
    QWidget,
)

from mf4_analyzer.ui_kit.icons import Icons
from mf4_analyzer.ui_kit.themes.active import ULTRAVIEW_COLORS
from mf4_analyzer.ui_kit.ultraview_style import titanium_color
from mf4_analyzer.ui_kit.themed_icon import themed_glyph
from mf4_analyzer.ui_kit.menus import apply_rounded_menu_chrome

from .chrome_common import (
    uv_muted,
    uv_presentation_icon,
    _ElidedLabel,
    _InlineNameEditor,
    _icon_button,
    _repolish,
    _set_flag,
    _ultraview_icon_color,
)
from .floating_layout import (
    BOARD_ISLAND_MAX_WIDTH,
    DEFAULT_NAVIGATION_ISLAND_SIZE,
    NAVIGATION_PERCENT_WIDTH,
    GLOBAL_ISLAND_WIDTH,
    ISLAND_BUTTON_SIZE,
    ISLAND_HEIGHT,
    BUTTON_GAP,
    PANEL_MARGINS,
    PANEL_PADDING,
    STATUS_ISLAND_WIDTH,
)


class BoardIsland(QFrame):
    """Current Board identity plus compact menu/new actions.

    The Page supplies the selected board text and owns the actual menu.  This
    keeps confirmation, Board limits, reordering, and workspace mutation out
    of a presentation widget.
    """

    board_menu_requested = pyqtSignal()
    create_requested = pyqtSignal()
    rename_requested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewBoardIsland")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(ISLAND_HEIGHT)
        self.setMaximumWidth(BOARD_ISLAND_MAX_WIDTH)
        self.setProperty("surface", "island")
        self._board_id = ""
        self._rename_editor: _InlineNameEditor | None = None
        layout = QHBoxLayout(self)
        # Align the name with the visible + glyph, inset 9 px in its 32 px button.
        layout.setContentsMargins(PANEL_PADDING + 9, PANEL_PADDING, PANEL_PADDING, PANEL_PADDING)
        layout.setSpacing(BUTTON_GAP)
        self._name = _ElidedLabel("", self)
        self._name.setObjectName("ultraViewBoardIslandName")
        self._name.setMinimumWidth(48)
        self._name.installEventFilter(self)
        layout.addWidget(self._name, 1)
        self._menu = _icon_button(
            self,
            object_name="ultraViewBoardMenuButton",
            icon=themed_glyph(Icons.ultraview_chevron_down, uv_muted),
            tooltip="切换或管理 Board",
            accessible_name="切换或管理当前 Board",
        )
        self._menu.clicked.connect(self.board_menu_requested)
        layout.addWidget(self._menu, 0)
        self._add = _icon_button(
            self,
            object_name="ultraViewBoardAddButton",
            icon=themed_glyph(Icons.ultraview_add, uv_muted),
            tooltip="新建 Board",
            accessible_name="新建 Board",
        )
        self._add.clicked.connect(self.create_requested)
        layout.addWidget(self._add, 0)

    def board_id(self) -> str:
        return self._board_id

    def board_name_label(self) -> QLabel:
        return self._name

    def menu_button(self) -> QToolButton:
        return self._menu

    def add_button(self) -> QToolButton:
        return self._add

    def set_current_board(self, board_id: str, name: str) -> None:
        new_id = str(board_id or "")
        if self._rename_editor is not None and new_id != self._board_id:
            self._close_inline_rename()
        self._board_id = new_id
        self.setProperty("boardId", self._board_id)
        if self._rename_editor is None:
            self._name.set_full_text(str(name or ""))
        self.setAccessibleName(f"当前 Board：{name or ''}")
        self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = self._name.fontMetrics()
        minimum = self._name.minimumWidth()
        name_width = min(max(minimum, metrics.horizontalAdvance(self._name.full_text() or "Board") + 8), 148)
        return QSize(
            min(BOARD_ISLAND_MAX_WIDTH, self.minimumSizeHint().width() + name_width - minimum),
            ISLAND_HEIGHT,
        )

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        margins = self.layout().contentsMargins()
        width = margins.left() + margins.right() + 2 * (BUTTON_GAP + ISLAND_BUTTON_SIZE)
        return QSize(width + self._name.minimumWidth(), ISLAND_HEIGHT)

    def set_create_enabled(self, enabled: bool, reason: str = "") -> None:
        self._add.setEnabled(bool(enabled))
        self._add.setToolTip(str(reason or "新建 Board"))

    def set_menu_open(self, opened: bool) -> None:
        """Project overlay-open chrome without making the chevron checkable."""
        active = bool(opened)
        _set_flag(self._menu, "panelOpen", active)
        self._menu.setIcon(themed_glyph(Icons.ultraview_chevron_down, partial(_ultraview_icon_color, active=active)))

    def begin_inline_rename(self) -> None:
        """Overlay a line edit on the name; commit emits ``rename_requested``."""
        if self._rename_editor is not None:
            self._rename_editor.setFocus(Qt.OtherFocusReason)
            self._rename_editor.selectAll()
            return
        editor = _InlineNameEditor(self)
        editor.setObjectName("ultraViewBoardIslandRename")
        editor.setFont(self._name.font())
        editor.setText(self._name.full_text())
        editor.setGeometry(self._name.geometry())
        editor.committed.connect(self._on_inline_rename_committed)
        editor.cancelled.connect(self._on_inline_rename_cancelled)
        self._rename_editor = editor
        editor.show()
        editor.raise_()
        editor.setFocus(Qt.OtherFocusReason)
        editor.selectAll()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._name and event.type() == QEvent.MouseButtonDblClick:
            if event.button() == Qt.LeftButton:
                self.begin_inline_rename()
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._rename_editor is not None:
            self._rename_editor.setGeometry(self._name.geometry())

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_F2:
            self.begin_inline_rename()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_inline_rename_committed(self, text: str) -> None:
        self._close_inline_rename()
        cleaned = str(text or "").strip()
        if cleaned:
            self.rename_requested.emit(cleaned)

    def _on_inline_rename_cancelled(self) -> None:
        self._close_inline_rename()

    def _close_inline_rename(self) -> None:
        editor = self._rename_editor
        self._rename_editor = None
        if editor is None:
            return
        editor.discard()
        editor.hide()
        editor.deleteLater()

def _on_accent():
    return QColor(ULTRAVIEW_COLORS["ULTRAVIEW_BOARD_POPOVER_CREATE_TEXT"])


def _warning_ink():
    return QColor(titanium_color("warning"))


class GlobalIsland(QFrame):
    """Right-top Board-wide display, export and presentation controls."""

    display_requested = pyqtSignal()
    export_requested = pyqtSignal()
    presentation_toggled = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewGlobalIsland")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(ISLAND_HEIGHT)
        self.setProperty("surface", "island")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*PANEL_MARGINS)
        layout.setSpacing(BUTTON_GAP)
        self._display = _icon_button(
            self,
            object_name="ultraViewGlobalDisplayButton",
            icon=themed_glyph(Icons.ultraview_display, uv_muted),
            tooltip="显示标题和来源",
            accessible_name="显示标题和来源",
        )
        self._display.setCheckable(True)
        self._display.clicked.connect(self.display_requested)
        layout.addWidget(self._display, 0)
        self._export = _icon_button(
            self,
            object_name="ultraViewGlobalExportButton",
            icon=themed_glyph(Icons.ultraview_export, uv_muted),
            tooltip="复制或导出 Board",
            accessible_name="复制或导出 Board",
        )
        self._export.setCheckable(True)
        self._export.clicked.connect(self.export_requested)
        layout.addWidget(self._export, 0)
        self._presentation = _icon_button(
            self,
            object_name="ultraViewGlobalPresentationButton",
            icon=themed_glyph(Icons.ultraview_presentation, uv_muted),
            tooltip="进入演示",
            accessible_name="进入演示",
        )
        self._presentation.setCheckable(True)
        self._presentation.setText("演示")
        self._presentation.setProperty("presentationPrimary", "true")
        self._sync_presentation(False)
        self._presentation.toggled.connect(self._on_presentation_toggled)
        layout.addWidget(self._presentation, 0)

    def display_button(self) -> QToolButton:
        return self._display

    def export_button(self) -> QToolButton:
        return self._export

    def presentation_button(self) -> QToolButton:
        return self._presentation

    def set_presentation_checked(self, checked: bool) -> None:
        blocked = self._presentation.blockSignals(True)
        self._presentation.setChecked(bool(checked))
        self._presentation.blockSignals(blocked)
        self._sync_presentation(bool(checked))

    def set_edit_visible(self, visible: bool) -> None:
        self._display.setVisible(bool(visible))
        self._export.setVisible(bool(visible))
        self._sync_presentation(self._presentation.isChecked())
        self.updateGeometry()

    def refresh_theme(self):
        active = next((name for name, button in (("display", self._display),
                                                ("export", self._export)) if button.isChecked()), None)
        self.set_active_panel(active)
        self._sync_presentation(self._presentation.isChecked())

    def set_active_panel(self, panel_id: str | None) -> None:
        key = str(panel_id or "")
        for name, button in (("display", self._display), ("export", self._export)):
            is_open = name == key
            blocked = button.blockSignals(True)
            button.setChecked(is_open)
            button.blockSignals(blocked)
            _set_flag(button, "panelOpen", is_open)
            _set_flag(button, "modeActive", False)
            _set_flag(button, "active", False)
        self._display.setIcon(themed_glyph(
            Icons.ultraview_display, uv_presentation_icon if key == "display" else uv_muted,
        ))
        self._export.setIcon(themed_glyph(
            Icons.ultraview_export, uv_presentation_icon if key == "export" else uv_muted,
        ))

    def sizeHint(self) -> QSize:  # noqa: N802
        visible = [
            button
            for button in (self._display, self._export, self._presentation)
            if not button.isHidden()
        ]
        count = max(1, len(visible))
        return QSize(
            min(GLOBAL_ISLAND_WIDTH, 2 * PANEL_PADDING + sum(b.width() for b in visible) + (count - 1) * BUTTON_GAP),
            ISLAND_HEIGHT,
        )

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def _on_presentation_toggled(self, checked: bool) -> None:
        self._sync_presentation(bool(checked))
        self.presentation_toggled.emit(bool(checked))

    def _sync_presentation(self, checked: bool) -> None:
        _set_flag(self._presentation, "active", checked)
        _set_flag(self, "presentation", checked)
        role = "presentationExit" if checked else "icon"
        if self._presentation.property("role") != role:
            self._presentation.setProperty("role", role)
            _repolish(self._presentation)
        compact = checked or self._display.isHidden()
        _set_flag(self._presentation, "presentationPrimary", not compact)
        self._presentation.setToolButtonStyle(Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextBesideIcon)
        width = ISLAND_BUTTON_SIZE
        if not compact:
            # Qt draws the icon beside the text from the leading edge.
            # Allow 4 px between them and balance the styled button's insets.
            button = self._presentation
            button.ensurePolished()
            width = button.iconSize().width() + button.fontMetrics().horizontalAdvance(button.text()) + 15
        self._presentation.setFixedWidth(width)
        self._presentation.setIcon(themed_glyph(
            Icons.ultraview_presentation, uv_presentation_icon if checked else _on_accent,
        ))
        if not checked:
            self._presentation.setDown(False)
        self._presentation.setToolTip("退出演示" if checked else "进入演示")
        self._presentation.setAccessibleName("退出演示" if checked else "进入演示")

class NavigationIsland(QFrame):
    """Right-bottom navigation actions; zoom state remains page-owned."""

    minimap_toggled = pyqtSignal(bool)
    zoom_out_requested = pyqtSignal()
    zoom_in_requested = pyqtSignal()
    zoom_fit_requested = pyqtSignal()
    zoom_reset_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewNavigationIsland")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(ISLAND_HEIGHT)
        self.setProperty("surface", "island")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*PANEL_MARGINS)
        layout.setSpacing(BUTTON_GAP)
        self._zoom_out = _icon_button(
            self,
            object_name="ultraViewNavZoomOutButton",
            icon=themed_glyph(Icons.ultraview_zoom_out, uv_muted),
            tooltip="缩小画布",
            accessible_name="缩小画布",
        )
        self._zoom_out.clicked.connect(self.zoom_out_requested)
        layout.addWidget(self._zoom_out, 0)
        self._reset = _icon_button(
            self,
            object_name="ultraViewNavResetButton",
            icon=QIcon(),
            tooltip="恢复 100% 缩放",
            accessible_name="恢复 100% 缩放",
        )
        self._reset.clicked.connect(self.zoom_reset_requested)
        self._reset.setFixedWidth(NAVIGATION_PERCENT_WIDTH)
        reset_layout = QHBoxLayout(self._reset)
        reset_layout.setContentsMargins(0, 0, 0, 0)
        self._zoom_label = QLabel("100%", self._reset)
        self._zoom_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._zoom_label.setObjectName("ultraViewNavZoomLabel")
        self._zoom_label.setAlignment(Qt.AlignCenter)
        self._zoom_label.setAccessibleName("当前画布缩放：100%")
        zoom_font = QFont(self._zoom_label.font())
        zoom_font.setStyleHint(QFont.Monospace)
        zoom_font.setFixedPitch(True)
        self._zoom_label.setFont(zoom_font)
        reset_layout.addWidget(self._zoom_label)
        layout.addWidget(self._reset, 0)
        self._zoom_in = _icon_button(
            self,
            object_name="ultraViewNavZoomInButton",
            icon=themed_glyph(Icons.ultraview_zoom_in, uv_muted),
            tooltip="放大画布",
            accessible_name="放大画布",
        )
        self._zoom_in.clicked.connect(self.zoom_in_requested)
        layout.addWidget(self._zoom_in, 0)
        self._fit = _icon_button(
            self,
            object_name="ultraViewNavFitButton",
            icon=themed_glyph(Icons.ultraview_fit, uv_muted),
            tooltip="适应内容：只缩放画布，不改卡片；最高 300%",
            accessible_name="适应内容：只缩放画布，不改卡片；最高 300%",
        )
        self._fit.clicked.connect(self.zoom_fit_requested)
        layout.addWidget(self._fit, 0)
        self._minimap = _icon_button(
            self,
            object_name="ultraViewNavMinimapButton",
            icon=themed_glyph(Icons.ultraview_overview, uv_muted),
            tooltip="显示小地图",
            accessible_name="显示小地图",
        )
        self._minimap.setCheckable(True)
        self._minimap.clicked.connect(self.minimap_toggled)
        layout.addWidget(self._minimap, 0)

    def set_minimap_state(self, *, enabled: bool, checked: bool) -> None:
        if self._minimap.isEnabled() == enabled and self._minimap.isChecked() == checked and (
            self._minimap.property("active") == ("true" if checked else "false")
        ):
            return
        self._minimap.setEnabled(enabled)
        self._minimap.setChecked(checked)
        _set_flag(self._minimap, "active", checked)
        text = "隐藏小地图" if checked else "显示小地图"
        if not enabled:
            text = "自由摆放时可使用小地图"
        self._minimap.setToolTip(text)
        self._minimap.setAccessibleName(text)
        self._minimap.setIcon(themed_glyph(
            Icons.ultraview_overview, partial(_ultraview_icon_color, active=checked),
        ))

    def refresh_theme(self):
        ink = uv_muted()
        self._zoom_out.setIcon(Icons.ultraview_zoom_out(ink))
        self._zoom_in.setIcon(Icons.ultraview_zoom_in(ink))
        self._fit.setIcon(Icons.ultraview_fit(ink))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(*DEFAULT_NAVIGATION_ISLAND_SIZE)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def zoom_label(self) -> QLabel:
        return self._zoom_label

    def button(self, action: str) -> QToolButton | None:
        return {
            "minimap": self._minimap,
            "zoom_out": self._zoom_out,
            "zoom_in": self._zoom_in,
            "fit": self._fit,
            "reset": self._reset,
        }.get(str(action))

    def set_zoom_percent(self, percent: int) -> None:
        value = int(percent)
        self._zoom_label.setText(f"{value}%")
        self._zoom_label.setAccessibleName(f"当前画布缩放：{value}%")
        self._reset.setAccessibleName(f"当前画布缩放 {value}%，单击恢复 100%")

class StatusIsland(QFrame):
    """Compact read-only / help status without a permanent full-width bar."""

    quickref_requested = pyqtSignal()
    filter_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewStatusIsland")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(ISLAND_HEIGHT)
        self.setProperty("surface", "island")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*PANEL_MARGINS)
        layout.setSpacing(4)
        self._quickref = _icon_button(
            self,
            object_name="ultraViewStatusHelpButton",
            icon=themed_glyph(Icons.ultraview_help, uv_muted),
            tooltip="操作速查",
            accessible_name="打开 UltraView 操作速查",
        )
        self._quickref.clicked.connect(self.quickref_requested)
        layout.addWidget(self._quickref, 0)
        self._warning_button = _icon_button(
            self, object_name="ultraViewStatusFilterButton",
            icon=themed_glyph(Icons.ultraview_filter, _warning_ink),
            tooltip="查看横轴警告", accessible_name="打开横轴筛选",
        )
        self._warning_button.clicked.connect(self.filter_requested)
        self._warning_button.hide()
        layout.addWidget(self._warning_button, 0)
        self._message = _ElidedLabel("", self)
        self._message.installEventFilter(self)
        self._message.setObjectName("ultraViewStatusMessage")
        self._message.setMinimumWidth(96)
        layout.addWidget(self._message, 1)
        self._hint = "空白处框选 · 右键拖动画布"
        self._warning = ""
        self.set_status(self._hint)

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = self._message.fontMetrics()
        text_width = max(96, metrics.horizontalAdvance(self._message.full_text()) + 12)
        if self._warning:
            text_width += ISLAND_BUTTON_SIZE + 4
        return QSize(
            min(STATUS_ISLAND_WIDTH, 2 * PANEL_PADDING + ISLAND_BUTTON_SIZE + 4 + text_width),
            ISLAND_HEIGHT,
        )

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(140, ISLAND_HEIGHT)

    def help_button(self) -> QToolButton:
        return self._quickref

    def message_label(self) -> QLabel:
        return self._message

    def set_hint(self, text: str) -> None:
        self._hint = text
        if not self._warning:
            self.set_status(text)

    def set_warning(self, text: str) -> None:
        self._warning = text
        self._warning_button.setVisible(bool(text))
        self._message.setCursor(Qt.PointingHandCursor if text else Qt.ArrowCursor)
        self.set_status(text or self._hint, level="warning" if text else "info")

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if (watched is self._message and self._warning
                and event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton):
            self.filter_requested.emit()
            return True
        return super().eventFilter(watched, event)

    def set_status(self, text: str, *, level: str = "info") -> None:
        value = str(text or "")
        if self._message.full_text() == value and level == self.property("statusLevel"):
            return
        self._message.set_full_text(value)
        self.setToolTip(value)
        self.setAccessibleName(value)
        self.setProperty("statusLevel", str(level or "info"))
        _repolish(self)
        _repolish(self._message)

class CardContextIsland(QFrame):
    """One selected-card action strip; it holds a ref, never a card QWidget."""

    open_source_requested = pyqtSignal(str, str)
    sync_requested = pyqtSignal(str, str)
    focus_requested = pyqtSignal(str, str)
    copy_image_requested = pyqtSignal(str, str)
    move_to_unplaced_requested = pyqtSignal(str, str)
    more_requested = pyqtSignal(str, str)
    rebind_requested = pyqtSignal(str, str)
    remove_requested = pyqtSignal(str, str)
    fit_requested = pyqtSignal(str, str)

    _FIT_TOOLTIP = "按原图比例：只收紧当前卡，不移动邻卡"
    _FIT_DISABLED_TOOLTIP = "模板布局的尺寸由模板决定，切到自由网格后可用"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ultraViewCardContextIsland")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(ISLAND_HEIGHT)
        self.setProperty("surface", "island")
        self.setProperty("orphaned", "false")
        self._section = ""
        self._view_id = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*PANEL_MARGINS)
        layout.setSpacing(BUTTON_GAP)
        self._buttons: dict[str, QToolButton] = {}
        self._orphaned = False
        self._stale = False
        self._fit_enabled = False
        for action, object_name, icon, tooltip in (
            ("open", "ultraViewContextOpenButton", themed_glyph(Icons.ultraview_open_source, uv_muted), "打开原 View"),
            ("sync", "ultraViewContextSyncButton", themed_glyph(Icons.ultraview_sync, uv_muted), "更新"),
            ("focus", "ultraViewContextFocusButton", themed_glyph(Icons.ultraview_focus, uv_muted), "放大查看"),
            ("fit", "ultraViewContextFitButton", themed_glyph(Icons.ultraview_fit_to_image, uv_muted), self._FIT_TOOLTIP),
            ("more", "ultraViewContextMoreButton", themed_glyph(Icons.ultraview_more, uv_muted), "更多卡片操作"),
        ):
            button = _icon_button(
                self,
                object_name=object_name,
                icon=icon,
                tooltip=tooltip,
                accessible_name=tooltip,
            )
            button.setProperty("contextAction", action)
            button.clicked.connect(self._on_action_clicked)
            if action == "sync":
                button.hide()
            self._buttons[action] = button
            layout.addWidget(button, 0)
        self.set_fit_enabled(False)
        self.hide()

    def ref(self) -> tuple[str, str] | None:
        if not self._section or not self._view_id:
            return None
        return self._section, self._view_id

    def button(self, action: str) -> QToolButton | None:
        return self._buttons.get(str(action))

    def show_for(
        self,
        section: str,
        view_id: str,
        *,
        orphaned: bool = False,
        stale: bool = False,
    ) -> None:
        self._section = str(section or "")
        self._view_id = str(view_id or "")
        self.setProperty("section", self._section)
        self.setProperty("viewId", self._view_id)
        self.set_orphaned(orphaned)
        self.set_stale(bool(stale) and not bool(orphaned))
        if self.ref() is None:
            self.hide()
            return
        self.setAccessibleName(f"当前卡片操作：{self._section} {self._view_id}")
        self.show()
        self.raise_()

    def clear_ref(self) -> None:
        self._section = ""
        self._view_id = ""
        self.setProperty("section", "")
        self.setProperty("viewId", "")
        self.hide()

    def set_orphaned(self, orphaned: bool) -> None:
        is_orphaned = bool(orphaned)
        self._orphaned = is_orphaned
        _set_flag(self, "orphaned", is_orphaned)
        if is_orphaned:
            self._buttons["sync"].hide()

    def set_stale(self, stale: bool) -> None:
        self._stale = bool(stale)
        self._buttons["sync"].setVisible(self._stale and not self._orphaned)

    def set_fit_enabled(self, enabled: bool) -> None:
        self._fit_enabled = bool(enabled)
        button = self._buttons.get("fit")
        if button is None:
            return
        button.setEnabled(self._fit_enabled)
        tip = self._FIT_TOOLTIP if self._fit_enabled else self._FIT_DISABLED_TOOLTIP
        button.setToolTip(tip)
        button.setAccessibleName(tip)

    def make_overflow_menu(self, parent: QWidget | None = None) -> QMenu:
        menu = QMenu(parent or self)
        menu.setObjectName("ultraViewCardContextMoreMenu")
        # Every open of the "more" overflow re-creates this menu (callers may
        # also append extra actions/submenus before exec_-ing it); without
        # this it stays parented under the long-lived card-context widget
        # forever, leaking one QMenu (and its children) per open.
        menu.setAttribute(Qt.WA_DeleteOnClose)
        apply_rounded_menu_chrome(menu)
        for action, label in (
            ("copy", "复制本卡图像"),
            ("unplaced", "移到未放置"),
            ("rebind", "重新绑定"),
            ("remove", "从总览移除"),
        ):
            if action == "rebind" and not self._orphaned:
                continue
            item = menu.addAction(label)
            item.setProperty("overflowAction", action)
            item.triggered.connect(self._on_overflow_triggered)
        return menu

    def _on_overflow_triggered(self, _checked: bool = False) -> None:
        sender = self.sender()
        ref = self.ref()
        if sender is None or ref is None:
            return
        action = str(sender.property("overflowAction") or "")
        section, view_id = ref
        emitters = {
            "copy": self.copy_image_requested,
            "unplaced": self.move_to_unplaced_requested,
            "rebind": self.rebind_requested,
            "remove": self.remove_requested,
        }
        signal = emitters.get(action)
        if signal is not None:
            signal.emit(section, view_id)

    def _on_action_clicked(self) -> None:
        sender = self.sender()
        if not isinstance(sender, QToolButton):
            return
        ref = self.ref()
        if ref is None:
            return
        action = str(sender.property("contextAction") or "")
        section, view_id = ref
        emitters = {
            "open": self.open_source_requested,
            "sync": self.sync_requested,
            "focus": self.focus_requested,
            "fit": self.fit_requested,
            "more": self.more_requested,
        }
        signal = emitters.get(action)
        if signal is not None:
            signal.emit(section, view_id)
