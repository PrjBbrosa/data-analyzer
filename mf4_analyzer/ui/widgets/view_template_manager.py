"""Draft-first manager for saved time View templates."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path

from PyQt5.QtCore import QEvent, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import view_template as model
from ..view_state import ViewState
from ..view_template import ViewTemplate
from .view_template_dialogs import FIELDS
from .elided_label import ElidedLabel
from ...ui_kit.control_style import CONTROL_HEIGHTS
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.dialog_geometry import (
    SCREEN_MARGIN,
    IntRect,
    apply_plan,
    fit_window,
    install_geometry_relayout,
    nudge_into_work_area,
    plan_for_widget,
)
from ...ui_kit.menu_button import attach_menu
from ...ui_kit.menus import apply_rounded_menu_chrome
from ...ui_kit.widgets import SearchField
from ..view_template_transfer import (
    MAX_TRANSFER_BYTES,
    TRANSFER_SUFFIX,
    ImportMergeResult,
    merge_import,
    parse_transfer,
    serialize_transfer,
)
from ...ui_kit.themes.active import DIALOG_COLORS


def _display_updated(value: str) -> str:
    if not value:
        return "待保存"
    try:
        stamp = datetime.fromisoformat(str(value))
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone()
        return stamp.strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, OSError):
        return str(value)


class _ConfigRow(QFrame):
    """A 64px sidebar configuration card matching the approved HTML list."""

    clicked = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(
        self,
        config: ViewTemplate,
        *,
        active: bool,
        parent=None,
    ):
        super().__init__(parent)
        self.config_id = config.id
        self.setObjectName("viewTemplateHtmlConfigRow")
        self.setProperty("active", bool(active))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(config.name)
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)
        copy = QWidget(self)
        copy.setObjectName("viewTemplateHtmlConfigCopy")
        copy.setFocusPolicy(Qt.NoFocus)
        copy_layout = QVBoxLayout(copy)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy_layout.setSpacing(4)
        self.name_label = ElidedLabel(config.name, copy, tooltip=config.name)
        self.name_label.setObjectName("viewTemplateHtmlConfigName")
        self.name_label.setWordWrap(False)
        self.meta_label = QLabel(f"更新于 {_display_updated(config.updated_at)}", copy)
        self.meta_label.setObjectName("viewTemplateHtmlConfigMeta")
        copy_layout.addWidget(self.name_label)
        copy_layout.addWidget(self.meta_label)
        layout.addWidget(copy, 1)
        self.count_label = QLabel(f"{len(config.channels)} CH", self)
        self.count_label.setObjectName("viewTemplateHtmlConfigCount")
        layout.addWidget(self.count_label, 0, Qt.AlignVCenter)

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit(self.config_id)
            event.accept()
            return
        if key == Qt.Key_Space:
            self.clicked.emit(self.config_id)
            event.accept()
            return
        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            if not event.isAutoRepeat():
                self.delete_requested.emit(self.config_id)
            event.accept()
            return
        if key in (Qt.Key_Up, Qt.Key_Down):
            self._move_neighbor_focus(-1 if key == Qt.Key_Up else 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def _move_neighbor_focus(self, delta: int) -> None:
        host = self.parentWidget()
        if host is None:
            return
        layout = host.layout()
        if layout is None:
            return
        rows = []
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if isinstance(widget, _ConfigRow):
                rows.append(widget)
        try:
            current = rows.index(self)
        except ValueError:
            return
        target = current + delta
        if 0 <= target < len(rows):
            rows[target].setFocus(Qt.TabFocusReason)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.config_id)
        super().mouseReleaseEvent(event)


class ViewTemplateManagerDialog(QDialog):
    """Mirror the approved HTML operations; persist only on Save changes."""

    save_requested = pyqtSignal(object, object)

    CONTROL_HEIGHT = CONTROL_HEIGHTS["base"]
    ICON_SIZE = 36
    # Client preference on a normal work area. Not a hard floor: compact
    # screens cap through dialog_geometry so the frame stays on-screen.
    PREFERRED_SIZE = (1180, 680)
    CONTENT_MINIMUM = (640, 280)
    _INLINE_RENAME_SIZE = (400, 220)
    _INLINE_IMPORT_SIZE = (460, 420)
    _INLINE_DISCARD_SIZE = (400, 180)

    def __init__(
        self,
        templates: Iterable[ViewTemplate],
        default_id=None,
        state=None,
        files=None,
        parent=None,
        *,
        selected_id: str | None = None,
        load_warning: str = "",
        id_factory: Callable[[], str] | None = None,
        open_file: Callable[[], str] | None = None,
        save_file: Callable[[str], str] | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("viewTemplateManagerHtml")
        self.setWindowTitle("管理 View 模板")
        self.setModal(True)
        self.setMinimumSize(0, 0)

        self._baseline = list(templates)
        self._drafts = list(self._baseline)
        self._baseline_default = self.default_id = default_id
        self._has_view = state is not None
        self._state = state or ViewState("", "")
        self._files = dict(files or {})
        self._target_count = len(model.physical_groups(self._state.attached_file_ids, self._files))
        self._id_factory = id_factory or self._fallback_id
        self._open_file = open_file or self._open_import_file
        self._save_file = save_file or self._save_export_file
        self._active_id = self._initial_active_id(selected_id)
        self._chosen_channels: set[str] = set()
        self._undo_callback: Callable[[], None] | None = None
        self._closing = False
        self._geometry_fitted = False
        self._config_rows: dict[str, _ConfigRow] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header(load_warning))
        root.addWidget(self._build_workspace(), 1)
        self._build_toast()
        self._rebuild_all()
        install_geometry_relayout(self, self._apply_screen_geometry)
        self._apply_screen_geometry()

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and obj in (
                self.config_search,
                self.channel_search,
            ):
                event.accept()
                return True
            if self._handle_channel_table_key(obj, event):
                return True
        return super().eventFilter(obj, event)

    @staticmethod
    def _fallback_id() -> str:
        import uuid

        return uuid.uuid4().hex

    def _initial_active_id(self, selected_id: str | None) -> str | None:
        valid = {config.id for config in self._drafts}
        if selected_id in valid:
            return str(selected_id)
        return self._drafts[0].id if self._drafts else None

    def _build_header(self, load_warning: str) -> QWidget:
        frame = QFrame(self)
        frame.setObjectName("viewTemplateHtmlHeader")
        frame.setFixedHeight(88)
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(18)
        copy = QWidget(frame)
        copy_layout = QVBoxLayout(copy)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy_layout.setSpacing(5)
        title = QLabel("View 模板", copy)
        title.setObjectName("viewTemplateHtmlTitle")
        subtitle = QLabel(copy)
        subtitle.setObjectName("viewTemplateHtmlSubtitle")
        subtitle.setTextFormat(Qt.PlainText)
        subtitle.setText(load_warning or "调整模板后点“保存更改”。已套用的图保持不变。")
        if load_warning:
            subtitle.setProperty("warning", True)
            subtitle.setWordWrap(True)
            subtitle.setToolTip(load_warning)
        copy_layout.addWidget(title)
        copy_layout.addWidget(subtitle)
        layout.addWidget(copy, 1)
        self.config_summary = QLabel(frame)
        self.config_summary.setObjectName("viewTemplateHtmlSummaryToken")
        self.config_summary.setFixedHeight(28)
        self.config_summary.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        layout.addWidget(self.config_summary, 0, Qt.AlignVCenter)
        self.view_summary = QLabel(frame)
        self.view_summary.setObjectName("viewTemplateHtmlSummaryToken")
        self.view_summary.setFixedHeight(28)
        self.view_summary.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        layout.addWidget(self.view_summary, 0, Qt.AlignVCenter)
        return frame

    def _build_workspace(self) -> QWidget:
        workspace = QWidget(self)
        workspace.setObjectName("viewTemplateHtmlWorkspace")
        layout = QHBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = self._build_sidebar()
        layout.addWidget(self.sidebar, 0)
        layout.addWidget(self._build_detail(), 1)
        return workspace

    def _build_sidebar(self) -> QWidget:
        panel = QFrame(self)
        panel.setObjectName("viewTemplateHtmlSidebar")
        panel.setFixedWidth(310)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        tools = QFrame(panel)
        tools.setObjectName("viewTemplateHtmlSideTools")
        tools_layout = QVBoxLayout(tools)
        tools_layout.setContentsMargins(16, 16, 16, 12)
        tools_layout.setSpacing(11)
        title_row = QHBoxLayout()
        title_row.setSpacing(7)
        side_title = QLabel("已保存模板", tools)
        side_title.setObjectName("viewTemplateHtmlSideTitle")
        title_row.addWidget(side_title)
        self.config_count = QLabel(tools)
        self.config_count.setObjectName("viewTemplateHtmlCountPill")
        title_row.addWidget(self.config_count)
        title_row.addStretch(1)
        self.btn_import = QPushButton("导入", tools)
        self._control(self.btn_import)
        self.btn_import.clicked.connect(self._import_from_file)
        title_row.addWidget(self.btn_import)
        self.btn_new = QPushButton("＋ 新建", tools)
        self._control(self.btn_new)
        self.btn_new.setToolTip("从当前 View 新建" if self._state.checked else "先勾选通道")
        self.btn_new.setEnabled(bool(self._state.checked))
        self.btn_new.clicked.connect(self._create_from_checked)
        title_row.addWidget(self.btn_new)
        tools_layout.addLayout(title_row)
        self.config_search = SearchField("搜索模板…", tools)
        self.config_search.setObjectName("viewTemplateHtmlConfigSearch")
        self.config_search.textChanged.connect(self._rebuild_config_rows)
        self.config_search.escape_requested.connect(self.reject)
        self.config_search.installEventFilter(self)
        tools_layout.addWidget(self.config_search)
        layout.addWidget(tools)

        self.config_scroll = QScrollArea(panel)
        self.config_scroll.setObjectName("viewTemplateHtmlConfigScroll")
        self.config_scroll.setWidgetResizable(True)
        self.config_scroll.setFrameShape(QFrame.NoFrame)
        self.config_list = QWidget(self.config_scroll)
        self.config_list.setObjectName("viewTemplateHtmlConfigList")
        self.config_list_layout = QVBoxLayout(self.config_list)
        self.config_list_layout.setContentsMargins(8, 8, 8, 8)
        self.config_list_layout.setSpacing(4)
        self.config_list_layout.addStretch(1)
        self.config_scroll.setWidget(self.config_list)
        layout.addWidget(self.config_scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("viewTemplateHtmlSideFooter")
        footer.setFixedHeight(60)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(16, 11, 16, 11)
        footer_layout.setSpacing(8)
        self.auto = QCheckBox("打开新文件时，自动用它建一个 View", footer)
        self.auto.setToolTip("自动套用只可指定一个模板，优先于新文件加入当前 View")
        self.auto.clicked.connect(self._set_auto)
        footer_layout.addWidget(self.auto)
        layout.addWidget(footer)
        return panel

    def _build_detail(self) -> QWidget:
        panel = QFrame(self)
        panel.setObjectName("viewTemplateHtmlDetail")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        body = QWidget(panel)
        body.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        head = QFrame(body)
        head.setObjectName("viewTemplateHtmlDetailHead")
        head.setMinimumHeight(80)
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(20, 15, 20, 15)
        head_layout.setSpacing(12)
        copy = QWidget(head)
        copy_layout = QVBoxLayout(copy)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy_layout.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.detail_title = ElidedLabel(parent=copy)
        self.detail_title.setObjectName("viewTemplateHtmlDetailTitle")
        title_row.addWidget(self.detail_title, 1)
        self.dirty_dot = QLabel(copy)
        self.dirty_dot.setObjectName("viewTemplateHtmlDirtyDot")
        self.dirty_dot.setFixedSize(7, 7)
        title_row.addWidget(self.dirty_dot)
        copy_layout.addLayout(title_row)
        self.detail_meta = ElidedLabel(parent=copy)
        self.detail_meta.setObjectName("viewTemplateHtmlDetailMeta")
        copy_layout.addWidget(self.detail_meta)
        head_layout.addWidget(copy, 1)
        self.btn_export = QToolButton(head)
        self.btn_export.setObjectName("viewTemplateHtmlExport")
        self.btn_export.setText("导出")
        self._control(self.btn_export)
        attach_menu(self.btn_export, self._build_export_menu(), caret=True)
        head_layout.addWidget(self.btn_export)
        self.btn_rename = QPushButton("重命名", head)
        self._control(self.btn_rename)
        self.btn_rename.clicked.connect(self._open_rename_dialog)
        head_layout.addWidget(self.btn_rename)
        self.btn_copy = QPushButton("复制", head)
        self._control(self.btn_copy)
        self.btn_copy.clicked.connect(self._copy_active)
        head_layout.addWidget(self.btn_copy)
        self.btn_delete_config = QPushButton("删除模板", head)
        self.btn_delete_config.setObjectName("viewTemplateHtmlDeleteConfig")
        self.btn_delete_config.setProperty("role", "danger")
        self._control(self.btn_delete_config)
        self.btn_delete_config.clicked.connect(self._delete_active_config)
        head_layout.addWidget(self.btn_delete_config)
        body_layout.addWidget(head)

        preview = QFrame(body)
        preview.setObjectName("viewTemplateHtmlPreview")
        preview.setFixedHeight(58)
        preview_layout = QHBoxLayout(preview)
        preview_layout.setContentsMargins(20, 10, 20, 10)
        preview_layout.setSpacing(9)
        label = QLabel("当前 View", preview)
        label.setObjectName("viewTemplateHtmlPreviewLabel")
        preview_layout.addWidget(label)
        self.match_chip = QLabel(preview)
        self.match_chip.setObjectName("viewTemplateHtmlMatchChip")
        self.match_chip.setFixedHeight(28)
        preview_layout.addWidget(self.match_chip)
        self.missing_chip = QLabel(preview)
        self.missing_chip.setObjectName("viewTemplateHtmlMissingChip")
        self.missing_chip.setFixedHeight(28)
        preview_layout.addWidget(self.missing_chip)
        preview_layout.addStretch(1)
        self.btn_update = QPushButton("用当前 View 更新", preview)
        self.btn_update.setProperty("role", "quiet")
        self._control(self.btn_update)
        self.btn_update.clicked.connect(self._update_from_view)
        preview_layout.addWidget(self.btn_update)
        body_layout.addWidget(preview)
        settings = QGridLayout()
        settings.setContentsMargins(20, 10, 20, 10)
        settings.setVerticalSpacing(10)
        settings.setHorizontalSpacing(16)
        self.checks = {}
        for i, (key, title) in enumerate(FIELDS):
            box = QCheckBox(title, body)
            box.clicked.connect(partial(self._set_keep, key))
            self.checks[key] = box
            settings.addWidget(box, i // 2, i % 2)
        self.x_alias = QToolButton(body)
        self.x_alias.setText("横坐标别名")
        self._control(self.x_alias)
        settings.addWidget(self.x_alias, 2, 0)
        body_layout.addLayout(settings)

        tools = QFrame(body)
        tools.setObjectName("viewTemplateHtmlChannelTools")
        tools.setFixedHeight(61)
        tools_layout = QHBoxLayout(tools)
        tools_layout.setContentsMargins(20, 12, 20, 12)
        tools_layout.setSpacing(8)
        self.channel_search = SearchField("搜索通道…", tools)
        self.channel_search.setObjectName("viewTemplateHtmlChannelSearch")
        self.channel_search.setMaximumWidth(280)
        self.channel_search.textChanged.connect(self._rebuild_channel_rows)
        self.channel_search.escape_requested.connect(self.reject)
        self.channel_search.installEventFilter(self)
        tools_layout.addWidget(self.channel_search)
        self.btn_remove_channels = QPushButton("移除所选", tools)
        self.btn_remove_channels.setObjectName("viewTemplateHtmlRemoveChannels")
        self.btn_remove_channels.setProperty("role", "danger")
        self._control(self.btn_remove_channels)
        self.btn_remove_channels.clicked.connect(self._remove_selected_channels)
        tools_layout.addWidget(self.btn_remove_channels)
        tools_layout.addStretch(1)
        self.btn_add_current = QPushButton("＋ 添加当前勾选", tools)
        self._control(self.btn_add_current)
        self.btn_add_current.clicked.connect(self._add_current_checked)
        tools_layout.addWidget(self.btn_add_current)
        body_layout.addWidget(tools)

        channel_area = QFrame(body)
        channel_area.setObjectName("viewTemplateHtmlChannelArea")
        channel_area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        channel_area.setMinimumHeight(158)
        channel_layout = QVBoxLayout(channel_area)
        channel_layout.setContentsMargins(0, 0, 0, 0)
        channel_layout.setSpacing(0)
        channel_head = QFrame(channel_area)
        channel_head.setObjectName("viewTemplateHtmlChannelHead")
        channel_head.setFixedHeight(38)
        channel_head_layout = QHBoxLayout(channel_head)
        channel_head_layout.setContentsMargins(0, 0, 0, 0)
        channel_head_layout.setSpacing(0)
        check_host = QWidget(channel_head)
        check_host.setObjectName("viewTemplateHtmlCheckHost")
        check_host.setAttribute(Qt.WA_StyledBackground, True)
        check_host.setAutoFillBackground(False)
        check_host.setFixedWidth(42)
        channel_head_layout.addWidget(check_host, 0, Qt.AlignVCenter)
        header_name = QLabel("通道名称", channel_head)
        header_name.setObjectName("viewTemplateHtmlColumnHead")
        header_name.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        header_name.setContentsMargins(8, 0, 0, 0)
        self.channel_name_header = header_name
        channel_head_layout.addWidget(header_name, 1, Qt.AlignVCenter)
        for text, width in (("单位", 68), ("当前 View", 94), ("也认的名称", 136), ("", 48)):
            header = QLabel(text, channel_head)
            header.setObjectName("viewTemplateHtmlColumnHead")
            header.setFixedWidth(width)
            header.setAlignment(Qt.AlignCenter if text else Qt.AlignRight | Qt.AlignVCenter)
            channel_head_layout.addWidget(header)
        channel_layout.addWidget(channel_head)
        self.channel_table = QTableWidget(0, 6, channel_area)
        self.channel_table.setObjectName("viewTemplateHtmlChannelTable")
        self.channel_table.setFrameShape(QFrame.NoFrame)
        self.channel_table.setShowGrid(False)
        self.channel_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.channel_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.channel_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.channel_table.setFocusPolicy(Qt.StrongFocus)
        self.channel_table.setTabKeyNavigation(False)
        self.channel_table.installEventFilter(self)
        self.channel_table.horizontalHeader().setVisible(False)
        self.channel_table.verticalHeader().setVisible(False)
        self.channel_table.verticalHeader().setDefaultSectionSize(49)
        header = self.channel_table.horizontalHeader()
        for column, width in ((0, 42), (2, 68), (3, 94), (4, 136), (5, 48)):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, width)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.channel_table.setMinimumHeight(120)
        self.channel_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.channel_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.channel_table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        channel_layout.addWidget(self.channel_table, 1)
        self.empty_channels = QLabel("此模板中没有符合条件的通道。", channel_area)
        self.empty_channels.setObjectName("viewTemplateHtmlEmpty")
        self.empty_channels.setAlignment(Qt.AlignCenter)
        channel_layout.addWidget(self.empty_channels)
        body_layout.addWidget(channel_area, 1)

        self.body_scroll = QScrollArea(panel)
        self.body_scroll.setObjectName("viewTemplateHtmlBodyScroll")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.body_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.body_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.body_scroll.setWidget(body)
        layout.addWidget(self.body_scroll, 1)

        footer = QFrame(panel)
        footer.setObjectName("viewTemplateHtmlDetailFooter")
        footer.setFixedHeight(64)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 12, 20, 12)
        footer_layout.setSpacing(8)
        self.save_state = QLabel(footer)
        self.save_state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.save_state.setObjectName("viewTemplateHtmlSaveState")
        footer_layout.addWidget(self.save_state, 1)
        self.btn_close = QPushButton("关闭", footer)
        self._control(self.btn_close)
        self.btn_close.clicked.connect(self.reject)
        footer_layout.addWidget(self.btn_close)
        self.btn_save = QPushButton("保存更改", footer)
        self.btn_save.setObjectName("viewTemplateHtmlSave")
        self.btn_save.setProperty("role", "primary")
        self._control(self.btn_save)
        self.btn_save.clicked.connect(self._emit_save)
        footer_layout.addWidget(self.btn_save)
        layout.addWidget(footer)
        return panel

    def _build_toast(self) -> None:
        self.toast = QFrame(self)
        self.toast.setObjectName("viewTemplateHtmlToast")
        toast_layout = QHBoxLayout(self.toast)
        toast_layout.setContentsMargins(14, 6, 9, 6)
        toast_layout.setSpacing(14)
        self.toast_text = QLabel(self.toast)
        self.toast_text.setTextFormat(Qt.PlainText)
        self.toast_text.setMaximumWidth(450)
        self.toast_text.setWordWrap(True)
        toast_layout.addWidget(self.toast_text)
        self.toast_action = QPushButton("撤销", self.toast)
        self.toast_action.setObjectName("viewTemplateHtmlToastAction")
        self.toast_action.setFixedHeight(30)
        self.toast_action.clicked.connect(self._run_undo)
        toast_layout.addWidget(self.toast_action)
        self.toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.toast.hide)

    def _build_export_menu(self) -> QMenu:
        menu = apply_rounded_menu_chrome(QMenu(self))
        current = menu.addAction("导出当前模板")
        current.triggered.connect(self._export_current_config)
        all_configs = menu.addAction("导出全部模板")
        all_configs.triggered.connect(self._export_all_configs)
        return menu

    def _export_current_config(self) -> None:
        self._export_to_file(current_only=True)

    def _export_all_configs(self) -> None:
        self._export_to_file(current_only=False)

    def _control(self, control) -> None:
        control.setFixedHeight(self.CONTROL_HEIGHT)
        control.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def _apply_screen_geometry(self) -> None:
        parent = self.parentWidget()
        if self._geometry_fitted:
            nudge_into_work_area(self, parent=parent)
            return
        plan = plan_for_widget(
            self,
            self.PREFERRED_SIZE,
            parent=parent,
            content_minimum=self.CONTENT_MINIMUM,
            margin=SCREEN_MARGIN,
        )
        apply_plan(self, plan)
        self._geometry_fitted = True

    def _fit_inline_dialog(self, dialog: QDialog, preferred: tuple[int, int]) -> None:
        dialog.setMinimumSize(0, 0)
        fitted = {"done": False}

        def apply() -> None:
            if fitted["done"]:
                nudge_into_work_area(dialog, parent=self)
                return
            fit_window(
                dialog,
                preferred,
                parent=self,
                content_minimum=(0, 0),
                margin=SCREEN_MARGIN,
            )
            fitted["done"] = True

        install_geometry_relayout(dialog, apply)
        apply()

    def _inline_scroll_body(self, dialog: QDialog):
        """Body in a scroll area; caller adds the action row to ``root``."""
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        body = QWidget(dialog)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)
        scroll = QScrollArea(dialog)
        scroll.setObjectName("viewTemplateHtmlInlineBodyScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        return root, body_layout

    @property
    def drafts(self) -> tuple[ViewTemplate, ...]:
        return tuple(self._drafts)

    @property
    def active_config_id(self) -> str | None:
        return self._active_id

    def config_row_widget(self, config_id: str) -> _ConfigRow | None:
        return self._config_rows.get(str(config_id))

    def is_dirty(self) -> bool:
        return self._drafts != self._baseline or self.default_id != self._baseline_default

    def mark_saved(self):
        self._baseline = list(self._drafts)
        self._baseline_default = self.default_id
        self._flash("模板已保存", None)
        self._sync_chrome()

    def export_payload(self, *, current_only: bool) -> bytes:
        configs = [self._active_config()] if current_only else list(self._drafts)
        return serialize_transfer(config for config in configs if config is not None)

    def import_payload(self, payload: bytes | str, *, conflict_mode: str = "keep") -> ImportMergeResult:
        parsed = parse_transfer(payload)
        result = merge_import(
            self._drafts,
            parsed.templates,
            conflict_mode=conflict_mode,
            id_factory=self._id_factory,
        )
        self._drafts = list(result.drafts)
        if self._drafts:
            self._active_id = self._drafts[0].id
        self._chosen_channels.clear()
        self._flash(
            f"已导入 {result.imported_count} 个模板"
            + (f"，替换 {result.replaced_count} 个" if result.replaced_count else "")
            + (f"，跳过 {result.skipped_count} 个" if result.skipped_count else "")
            + "，保存后生效",
            None,
        )
        self._rebuild_all()
        return result

    def _active_config(self) -> ViewTemplate | None:
        return next((item for item in self._drafts if item.id == self._active_id), None)

    def _visible_configs(self) -> list[ViewTemplate]:
        query = self.config_search.text().strip().casefold()
        if not query:
            return list(self._drafts)
        return [
            config
            for config in self._drafts
            if query in config.name.casefold()
            or any(query in row.name.casefold() for row in config.channels)
        ]

    def _visible_channels(self, config: ViewTemplate) -> list[str]:
        query = self.channel_search.text().strip().casefold()
        return [
            row.name for row in config.channels
            if not query or any(query in name.casefold() for name in (row.name, *row.also))
        ]

    def _rebuild_all(self) -> None:
        self._rebuild_config_rows()
        self._rebuild_detail()
        self._sync_chrome()
        set_unique_default_button(self.btn_save, self)

    def _clear_config_list(self) -> None:
        while self.config_list_layout.count():
            item = self.config_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # ``deleteLater`` alone keeps an old card painted until the
                # next deferred-delete sweep, so a list rebuild can
                # briefly stack its text under the replacement card.
                widget.hide()
                widget.deleteLater()

    def _rebuild_config_rows(self) -> None:
        self._clear_config_list()
        self._config_rows = {}
        visible = self._visible_configs()
        for config in visible:
            row = _ConfigRow(
                config,
                active=config.id == self._active_id,
                parent=self.config_list,
            )
            row.clicked.connect(self._on_config_row_clicked)
            if config.id == self.default_id:
                row.meta_label.setText("自动套用 · " + row.meta_label.text())
            row.delete_requested.connect(self._delete_config)
            self._config_rows[config.id] = row
            self.config_list_layout.addWidget(row)
        if not visible:
            empty = QLabel("没有符合条件的模板。", self.config_list)
            empty.setObjectName("viewTemplateHtmlEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self.config_list_layout.addWidget(empty)
        self.config_list_layout.addStretch(1)

    def _rebuild_detail(self) -> None:
        config = self._active_config()
        enabled = config is not None
        for control in (
            self.btn_export,
            self.btn_rename,
            self.btn_copy,
            self.btn_delete_config,
            self.channel_search,
            self.btn_remove_channels,
            self.btn_add_current,
            self.auto,
        ):
            control.setEnabled(enabled)
        self.btn_add_current.setEnabled(enabled and bool(self._state.checked))
        self.btn_update.setEnabled(enabled and bool(self._state.checked))
        self.auto.setChecked(enabled and config.id == self.default_id)
        self.x_alias.hide()
        values = model.describe(config) if config else {}
        for key, label in FIELDS:
            value = values.get(key, "")
            box = self.checks[key]
            box.setEnabled(enabled)
            box.setChecked(enabled and getattr(config.keep, key))
            text = f"{label}   {value or ('从当前 View 录入' if enabled else '未记录')}"
            box.setText(box.fontMetrics().elidedText(text, Qt.ElideRight, 232).replace("&", "&&"))
            box.setToolTip(text)
        if config is None:
            self.detail_title.setText("—")
            self.detail_meta.setText("没有可编辑的模板")
            self.match_chip.hide()
            self.missing_chip.hide()
            self.channel_table.setRowCount(0)
            self.empty_channels.show()
            return
        if config.x and config.x.also:
            self._alias_menu(self.x_alias, None, config.x.also)
            self.x_alias.show()
        projection = model.project_template(config, self._state.attached_file_ids, self._files)
        status = model.compare(self._state, projection)
        self._matched = {name for _, name in projection.matched}
        missing = len(status.missing)
        self.detail_title.setText(config.name)
        self.detail_title.setToolTip(config.name)
        self.detail_meta.setText(
            f"{len(config.channels)} 个通道 · 更新于 {_display_updated(config.updated_at)}"
        )
        self.match_chip.setText(f"{len(status.differences)} 处不同" if status.differences else "无差异")
        differs = bool(status.differences)
        if self.match_chip.property("differs") != differs:
            self.match_chip.setProperty("differs", differs)
            self.match_chip.style().unpolish(self.match_chip)
            self.match_chip.style().polish(self.match_chip)
        self.match_chip.show()
        self.missing_chip.setText(f"●  {missing} 个缺失")
        self.missing_chip.setVisible(bool(missing))
        self._rebuild_channel_rows()

    def _set_auto(self, checked):
        self.default_id = self._active_id if checked else None
        self._rebuild_config_rows()
        self._sync_chrome()

    def _set_keep(self, key, checked):
        template = self._active_config()
        if checked:
            try:
                source = self._state if self._has_view else None
                updated = model.enable_field(template, key, source, self._files)
            except ValueError as exc:
                self.checks[key].setChecked(False)
                self.set_error(str(exc))
                return
        else:
            updated = replace(template, keep=replace(template.keep, **{key: checked}))
        self._replace_active(updated)
        self._rebuild_all()

    def _update_from_view(self):
        try:
            updated = model.update_from_view(self._active_config(), self._state, self._files)
        except ValueError as exc:
            self.set_error(str(exc))
            return
        self._replace_active(updated)
        self._rebuild_all()

    def _alias_menu(self, button, channel, aliases):
        menu = QMenu(button)
        for alias in aliases:
            action = menu.addAction(f"去掉 {alias}".replace("&", "&&"))
            action.triggered.connect(partial(self._remove_alias, channel, alias))
        old = button.menu()
        attach_menu(button, menu, caret=True)
        if old is not None:
            old.deleteLater()
        button.setToolTip("、".join(aliases))

    def _remove_alias(self, channel, alias, checked=False):
        template = self._active_config()

        def without(row):
            return replace(row, also=tuple(name for name in row.also if name != alias))

        if channel is None:
            template = replace(template, x=without(template.x))
        else:
            template = replace(template, channels=tuple(
                without(row) if row.name == channel else row for row in template.channels
            ))
        self._replace_active(template)
        self._rebuild_all()

    def _check_cell(
        self, checked: bool, callback, accessible_name: str, channel: str
    ) -> QWidget:
        cell = QWidget(self.channel_table)
        cell.setObjectName("viewTemplateHtmlCheckCell")
        cell.setAttribute(Qt.WA_StyledBackground, True)
        cell.setAutoFillBackground(False)
        cell.setFocusPolicy(Qt.NoFocus)
        cell.setProperty("chosen", bool(checked))
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        check = QCheckBox(cell)
        check.setObjectName("viewTemplateHtmlCheck")
        check.setAttribute(Qt.WA_StyledBackground, True)
        check.setAutoFillBackground(False)
        check.setAccessibleName(accessible_name)
        check.setFixedSize(20, 20)
        check.setFocusPolicy(Qt.StrongFocus)
        check.setProperty("channelName", channel)
        check.setChecked(checked)
        check.toggled.connect(callback)
        check.installEventFilter(self)
        layout.addWidget(check, 0, Qt.AlignCenter)
        return cell

    def _rebuild_channel_rows(self) -> None:
        config = self._active_config()
        if config is None:
            self.channel_table.setRowCount(0)
            return
        focused = self.focusWidget()
        restore_focus = focused is not None and (
            focused is self.channel_table or self.channel_table.isAncestorOf(focused)
        )
        current_item = self.channel_table.item(self.channel_table.currentRow(), 1)
        restore_name = current_item.text() if current_item is not None else None
        visible = self._visible_channels(config)
        rows = {row.name: row for row in config.channels}
        self._chosen_channels.intersection_update(rows)
        self.channel_table.clearContents()
        self.channel_table.setRowCount(len(visible))
        for row, channel in enumerate(visible):
            self.channel_table.setCellWidget(
                row,
                0,
                self._check_cell(
                    channel in self._chosen_channels,
                    partial(self._set_channel_chosen, channel),
                    f"选择 {channel}",
                    channel,
                ),
            )
            name = QTableWidgetItem(channel)
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            name.setToolTip(channel)
            name.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            self.channel_table.setItem(row, 1, name)
            record = rows[channel]
            hint = record.unit
            unit = QTableWidgetItem(hint or "—")
            unit.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            unit.setTextAlignment(Qt.AlignCenter)
            self.channel_table.setItem(row, 2, unit)
            if self._target_count == 0:
                status, color = "无可用 View", DIALOG_COLORS["DIALOG_CHANNEL_CONFIG_NO_VIEW_TEXT"]
            elif any(name in self._matched for name in (channel, *record.also)):
                status, color = "●  已匹配", DIALOG_COLORS["DIALOG_CHANNEL_CONFIG_MATCHED_TEXT"]
            else:
                status, color = "●  缺失", DIALOG_COLORS["DIALOG_CHANNEL_CONFIG_MISSING_TEXT"]
            match = QTableWidgetItem(status)
            match.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            match.setForeground(QColor(color))
            match.setTextAlignment(Qt.AlignCenter)
            self.channel_table.setItem(row, 3, match)
            if record.also:
                aliases = QToolButton(self.channel_table)
                aliases.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                label = aliases.fontMetrics().elidedText("、".join(record.also), Qt.ElideRight, 90)
                self._alias_menu(aliases, channel, record.also)
                aliases.setText(label.replace("&", "&&"))
                self.channel_table.setCellWidget(row, 4, aliases)
            remove_cell = QWidget(self.channel_table)
            remove_cell.setObjectName("viewTemplateHtmlRemoveCell")
            remove_cell.setFocusPolicy(Qt.NoFocus)
            remove_cell.setProperty("chosen", channel in self._chosen_channels)
            remove_layout = QHBoxLayout(remove_cell)
            remove_layout.setContentsMargins(6, 6, 6, 6)
            remove_layout.setAlignment(Qt.AlignCenter)
            remove = QPushButton("×", remove_cell)
            remove.setObjectName("viewTemplateHtmlRemoveOne")
            remove.setAccessibleName(f"从模板移除 {channel}")
            remove.setProperty("channelName", channel)
            remove.setFixedSize(self.ICON_SIZE, self.ICON_SIZE)
            remove.setAutoDefault(False)
            remove.setDefault(False)
            remove.clicked.connect(partial(self._remove_channels, (channel,)))
            remove.installEventFilter(self)
            remove_layout.addWidget(remove)
            self.channel_table.setCellWidget(row, 5, remove_cell)
        self.refresh_theme()
        self.empty_channels.setVisible(not visible)
        self.channel_table.setVisible(bool(visible))
        if restore_name in visible:
            blocked = self.channel_table.blockSignals(True)
            self.channel_table.setCurrentCell(visible.index(restore_name), 1)
            self.channel_table.blockSignals(blocked)
            if restore_focus:
                self.channel_table.setFocus(Qt.OtherFocusReason)
        set_unique_default_button(self.btn_save, self)

    def refresh_theme(self):
        chosen = QColor(DIALOG_COLORS["DIALOG_CHANNEL_CONFIG_CHOSEN_ROW_BG"])
        for row in range(self.channel_table.rowCount()):
            cell = self.channel_table.cellWidget(row, 5)
            if cell is not None and cell.property("chosen"):
                for column in range(1, 4):
                    self.channel_table.item(row, column).setBackground(chosen)

    def _channel_name_for_widget(self, obj) -> str | None:
        widget = obj
        table = getattr(self, "channel_table", None)
        if table is None:
            return None
        while widget is not None and widget is not table:
            name = widget.property("channelName")
            if name:
                return str(name)
            widget = widget.parentWidget()
        item = table.item(table.currentRow(), 1)
        return item.text() if item is not None else None

    def _handle_channel_table_key(self, obj, event) -> bool:
        table = getattr(self, "channel_table", None)
        if table is None or obj is None:
            return False
        if obj is not table and not table.isAncestorOf(obj):
            return False
        key = event.key()
        channel = self._channel_name_for_widget(obj)
        if key in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            return True
        if key == Qt.Key_Space and obj is table:
            if not channel:
                return False
            self._set_channel_chosen(channel, channel not in self._chosen_channels)
            event.accept()
            return True
        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            # Removing a row can move focus to the next channel while held.
            if event.isAutoRepeat():
                event.accept()
                return True
            if not channel:
                return False
            self._remove_channels((channel,))
            event.accept()
            return True
        return False

    def _sync_chrome(self) -> None:
        dirty = self.is_dirty()
        self.dirty_dot.setVisible(dirty)
        self.btn_save.setEnabled(dirty)
        self.config_count.setText(str(len(self._drafts)))
        self.config_summary.setText(f"{len(self._drafts)} 个模板")
        self.view_summary.setText(
            f"当前 View · {self._target_count} 个文件"
            if self._target_count
            else "当前 View · 无已加入文件"
        )
        self.btn_remove_channels.setEnabled(bool(self._chosen_channels))
        self.btn_remove_channels.setText(
            f"移除所选 {len(self._chosen_channels)}"
            if self._chosen_channels
            else "移除所选"
        )
        config = self._active_config()
        if config is None:
            self.save_state.setText("没有模板")
        else:
            state = "修改尚未保存" if dirty else "已保存"
            self.save_state.setText(f"{len(config.channels)} 个通道 · {state}")

    def _on_config_row_clicked(self, config_id: str) -> None:
        if config_id != self._active_id:
            self._active_id = config_id
            self._chosen_channels.clear()
            self.channel_search.clear()
            self._rebuild_all()

    def _set_channel_chosen(self, channel: str, checked: bool) -> None:
        if checked:
            self._chosen_channels.add(channel)
        else:
            self._chosen_channels.discard(channel)
        self._rebuild_channel_rows()
        self._sync_chrome()

    def _remove_selected_channels(self) -> None:
        self._remove_channels(tuple(self._chosen_channels))

    def _remove_channels(self, channel_names: Iterable[str]) -> None:
        config = self._active_config()
        wanted = set(channel_names)
        if config is None or not wanted:
            return
        remaining = tuple(row for row in config.channels if row.name not in wanted)
        removed = len(config.channels) - len(remaining)
        if not removed:
            return
        layout = config.layout
        if layout:
            groups = tuple(tuple(n for n in group if n not in wanted) for group in layout.axis_groups)
            layout = replace(layout, axis_groups=tuple(g for g in groups if g))
        keep = config.keep
        if keep.y and not any(row.y for row in remaining):
            keep = replace(keep, y=False)
        updated = replace(config, channels=remaining, layout=layout, keep=keep)
        self._replace_active(updated)
        self._chosen_channels.clear()

        def undo() -> None:
            if self._active_config() != updated:
                self.set_error("模板已变化，无法撤销")
                return
            self._replace_active(config)
            self._flash("已撤销通道移除", None)
            self._rebuild_all()

        self._flash(f"已从“{config.name}”移除 {removed} 个通道", undo)
        self._rebuild_all()

    def _add_current_checked(self) -> None:
        config = self._active_config()
        existing = {name for row in config.channels for name in (row.name, *row.also)}
        try:
            captured = model.capture_template(
                self._state, self._files, model.CHANNELS_ONLY, name=config.name, template_id=config.id,
            )
        except ValueError as exc:
            self.set_error(str(exc))
            return
        additions = tuple(row for row in captured.channels if row.name not in existing)
        self._replace_active(replace(config, channels=config.channels + additions))
        self._flash(f"已添加 {len(additions)} 个新通道", None)
        self._rebuild_all()

    def _create_from_checked(self) -> None:
        base, sequence = "未命名模板", 2
        name = base
        taken = {config.name.casefold() for config in self._drafts}
        while name.casefold() in taken:
            name = f"{base} {sequence}"
            sequence += 1
        try:
            new = model.capture_template(
                self._state, self._files,
                model.KeepFlags(x=model.can_capture_x(self._state, self._files)),
                name=name, template_id=self._id_factory(),
            )
        except ValueError as exc:
            self.set_error(str(exc))
            return
        self._drafts.insert(0, new)
        self._active_id = new.id
        self._chosen_channels.clear()
        self.config_search.clear()
        self.channel_search.clear()
        self._rebuild_all()
        self._open_rename_dialog()

    def _rename_active_to(self, name: str) -> bool:
        config = self._active_config()
        name = str(name).strip()
        if config is None or not name:
            return False
        conflict = next(
            (
                item
                for item in self._drafts
                if item.id != config.id and item.name.casefold() == name.casefold()
            ),
            None,
        )
        if conflict is not None:
            self._flash(f"模板“{conflict.name}”已存在", None)
            return False
        self._replace_active(replace(config, name=name))
        self._rebuild_all()
        return True

    def _open_rename_dialog(self) -> None:
        config = self._active_config()
        if config is None:
            return
        dialog, edit = self._build_rename_dialog(config.name)
        edit.selectAll()
        if dialog.exec_() == QDialog.Accepted:
            self._rename_active_to(edit.text())

    def _build_rename_dialog(self, name: str) -> tuple[QDialog, QLineEdit]:
        dialog = QDialog(self)
        dialog.setObjectName("viewTemplateHtmlRenameDialog")
        dialog.setWindowTitle("重命名模板")
        dialog.setModal(True)
        root, body_layout = self._inline_scroll_body(dialog)
        title = QLabel("重命名模板", dialog)
        title.setObjectName("viewTemplateHtmlPopoverTitle")
        copy = QLabel("名称用于模板列表显示，不会修改通道名称。", dialog)
        copy.setObjectName("viewTemplateHtmlPopoverCopy")
        copy.setWordWrap(True)
        body_layout.addWidget(title)
        body_layout.addWidget(copy)
        edit = QLineEdit(name, dialog)
        edit.setFixedHeight(self.CONTROL_HEIGHT)
        edit.setMinimumWidth(0)
        body_layout.addWidget(edit)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("取消", dialog)
        confirm = QPushButton("保存名称", dialog)
        confirm.setProperty("role", "primary")
        self._control(cancel)
        self._control(confirm)
        actions.addWidget(cancel)
        actions.addWidget(confirm)
        root.addLayout(actions)
        cancel.clicked.connect(dialog.reject)
        confirm.clicked.connect(dialog.accept)
        set_unique_default_button(confirm, dialog)
        edit.returnPressed.connect(dialog.accept)
        self._fit_inline_dialog(dialog, self._INLINE_RENAME_SIZE)
        return dialog, edit

    def _copy_active(self) -> None:
        config = self._active_config()
        if config is None:
            return
        stem, sequence = f"{config.name} 副本", 2
        name = stem
        taken = {item.name.casefold() for item in self._drafts}
        while name.casefold() in taken:
            name = f"{stem} {sequence}"
            sequence += 1
        copy = replace(config, id=self._id_factory(), name=name, created_at="", updated_at="")
        self._drafts.insert(0, copy)
        self._active_id = copy.id
        self._chosen_channels.clear()
        self._flash("已复制模板，保存后生效", None)
        self._rebuild_all()

    def _delete_active_config(self) -> None:
        self._delete_config(self._active_id)

    def _delete_config(self, config_id: str | None) -> None:
        config = next(
            (item for item in self._drafts if item.id == config_id), None
        )
        if config is None:
            return
        if self.default_id == config_id:
            self.default_id = None
        previous_active = self._active_id
        self._drafts = [item for item in self._drafts if item.id != config.id]
        remaining_ids = {item.id for item in self._drafts}
        if previous_active == config.id or previous_active not in remaining_ids:
            self._active_id = self._initial_active_id(None)
            self._chosen_channels.clear()
        self._flash(f"已将“{config.name}”标记为删除，保存后生效", None)
        self._rebuild_all()

    def _replace_active(self, replacement: ViewTemplate) -> None:
        self._drafts = [
            replacement if item.id == replacement.id else item
            for item in self._drafts
        ]

    def _emit_save(self) -> None:
        if not self.is_dirty():
            return
        empty = next((item for item in self._drafts if not item.channels), None)
        if empty is not None:
            self._active_id = empty.id
            self._flash(f"“{empty.name}”没有通道。请补充通道或删除该模板", None)
            self._rebuild_all()
            return
        self.save_requested.emit(tuple(self._drafts), self.default_id)

    def _import_from_file(self) -> None:
        path = self._open_file()
        if not path:
            return
        try:
            with Path(path).open("rb") as stream:
                payload = stream.read(MAX_TRANSFER_BYTES + 1)
            parsed = parse_transfer(payload)
        except (OSError, ValueError) as exc:
            self._flash(f"无法导入，{exc}", None)
            return
        mode = self._show_import_preview(path, parsed)
        if mode is None:
            return
        try:
            self.import_payload(payload, conflict_mode=mode)
        except ValueError as exc:
            self._flash(f"无法导入，{exc}", None)

    def _show_import_preview(self, path: str, parsed) -> str | None:
        dialog, combo = self._build_import_preview_dialog(path, parsed)
        return str(combo.currentData()) if dialog.exec_() == QDialog.Accepted else None

    def _build_import_preview_dialog(self, path: str, parsed) -> tuple[QDialog, QComboBox]:
        """Build the approved import-review popover without committing a draft."""
        dialog = QDialog(self)
        dialog.setObjectName("viewTemplateHtmlImportDialog")
        dialog.setWindowTitle("确认导入 View 模板")
        dialog.setModal(True)
        root, body_layout = self._inline_scroll_body(dialog)
        title = QLabel("确认导入 View 模板", dialog)
        title.setObjectName("viewTemplateHtmlPopoverTitle")
        copy = QLabel("导入后请在管理窗口点“保存更改”。", dialog)
        copy.setObjectName("viewTemplateHtmlPopoverCopy")
        copy.setWordWrap(True)
        body_layout.addWidget(title)
        body_layout.addWidget(copy)
        conflict_count = sum(
            1
            for item in parsed.templates
            if any(existing.name.casefold() == item.name.casefold() for existing in self._drafts)
        )
        conflict_copy = (
            f"{conflict_count} 个同名模板"
            if conflict_count
            else "无同名冲突"
        )
        file_meta = QLabel(
            f"JSON  ·  {Path(path).name}\nTraceLab v1 · {conflict_copy}", dialog
        )
        file_meta.setTextFormat(Qt.PlainText)
        file_meta.setObjectName("viewTemplateHtmlImportFile")
        file_meta.setWordWrap(True)
        body_layout.addWidget(file_meta)
        stats = QWidget(dialog)
        stats.setObjectName("viewTemplateHtmlImportStats")
        stats_layout = QHBoxLayout(stats)
        stats_layout.setContentsMargins(0, 0, 0, 0)
        stats_layout.setSpacing(8)
        for value, label_text in (
            (str(len(parsed.templates)), "个模板"),
            (str(sum(len(item.channels) for item in parsed.templates)), "个通道名称"),
        ):
            stat = QFrame(stats)
            stat.setObjectName("viewTemplateHtmlImportStat")
            stat_layout = QVBoxLayout(stat)
            stat_layout.setContentsMargins(11, 9, 11, 9)
            stat_layout.setSpacing(4)
            value_label = QLabel(value, stat)
            value_label.setObjectName("viewTemplateHtmlImportStatValue")
            label = QLabel(label_text, stat)
            label.setObjectName("viewTemplateHtmlImportStatLabel")
            stat_layout.addWidget(value_label)
            stat_layout.addWidget(label)
            stats_layout.addWidget(stat, 1)
        body_layout.addWidget(stats)
        label = QLabel("遇到同名模板", dialog)
        label.setObjectName("viewTemplateHtmlImportLabel")
        body_layout.addWidget(label)
        combo = QComboBox(dialog)
        combo.setFixedHeight(self.CONTROL_HEIGHT)
        combo.setMinimumWidth(0)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        combo.addItem("保留两份，并给导入项追加“（导入）”", "keep")
        combo.addItem("用导入内容替换现有模板", "replace")
        combo.addItem("跳过同名模板", "skip")
        body_layout.addWidget(combo)
        note = QLabel(
            "导入模板不会开启自动套用。保存后按当前 View 的文件重新匹配通道。",
            dialog,
        )
        note.setObjectName("viewTemplateHtmlPopoverCopy")
        note.setWordWrap(True)
        body_layout.addWidget(note)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("取消", dialog)
        confirm = QPushButton("导入模板", dialog)
        confirm.setProperty("role", "primary")
        self._control(cancel)
        self._control(confirm)
        actions.addWidget(cancel)
        actions.addWidget(confirm)
        root.addLayout(actions)
        cancel.clicked.connect(dialog.reject)
        confirm.clicked.connect(dialog.accept)
        set_unique_default_button(confirm, dialog)
        self._fit_inline_dialog(dialog, self._INLINE_IMPORT_SIZE)
        return dialog, combo

    def _export_to_file(self, *, current_only: bool) -> None:
        try:
            payload = self.export_payload(current_only=current_only)
        except ValueError as exc:
            self._flash(f"无法导出，{exc}", None)
            return
        active = self._active_config()
        stem = active.name if current_only and active else f"TraceLab-{len(self._drafts)}-view-templates"
        stem = stem.replace("/", "_").replace(chr(92), "_")
        path = self._save_file(f"{stem}{TRANSFER_SUFFIX}")
        if not path:
            return
        try:
            Path(path).write_bytes(payload)
        except OSError as exc:
            self._flash(f"无法导出，{exc}", None)
            return
        suffix = "，包含当前未保存修改" if self.is_dirty() else ""
        self._flash(f"已导出 {1 if current_only else len(self._drafts)} 个模板{suffix}", None)

    def _open_import_file(self) -> str:
        path, _selected = QFileDialog.getOpenFileName(
            self, "导入 View 模板", "", "TraceLab 模板 (*.tracelab-template.json *.tracelab-config.json *.json)"
        )
        return path

    def _save_export_file(self, filename: str) -> str:
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "导出 View 模板",
            filename,
            "TraceLab 模板 (*.tracelab-template.json);;JSON (*.json)",
        )
        return path

    def _flash(self, text: str, undo: Callable[[], None] | None) -> None:
        self._undo_callback = undo
        self.toast_text.setText(text)
        self.toast_action.setVisible(undo is not None)
        self.toast.adjustSize()
        self.toast.show()
        self._position_toast()
        self._toast_timer.start(7000)

    def set_error(self, text: str) -> None:
        """Compatibility seam for the host's failed-save notification path."""
        # A persistence error must not silently discard the most recent
        # in-dialog channel-removal undo action.
        self._flash(str(text), self._undo_callback)

    def _run_undo(self) -> None:
        callback = self._undo_callback
        self._undo_callback = None
        self.toast.hide()
        if callback is not None:
            callback()

    def _position_toast(self) -> None:
        self.toast.adjustSize()
        self.toast.move(
            max(12, (self.width() - self.toast.width()) // 2),
            max(12, self.height() - self.toast.height() - 24),
        )

    def _confirm_discard_changes(self) -> bool:
        dialog = self._build_discard_dialog()
        return dialog.exec_() == QDialog.Accepted

    def _build_discard_dialog(self) -> QDialog:
        dialog = QDialog(self)
        dialog.setObjectName("viewTemplateHtmlDiscardDialog")
        dialog.setWindowTitle("放弃未保存修改？")
        dialog.setModal(True)
        root, body_layout = self._inline_scroll_body(dialog)
        title = QLabel("放弃未保存修改？", dialog)
        title.setObjectName("viewTemplateHtmlPopoverTitle")
        copy = QLabel("新建、删除、导入和通道编辑都不会写入本机模板。", dialog)
        copy.setObjectName("viewTemplateHtmlPopoverCopy")
        copy.setWordWrap(True)
        body_layout.addWidget(title)
        body_layout.addWidget(copy)
        actions = QHBoxLayout()
        actions.addStretch(1)
        keep = QPushButton("继续编辑", dialog)
        discard = QPushButton("放弃修改", dialog)
        discard.setProperty("role", "danger")
        self._control(keep)
        self._control(discard)
        actions.addWidget(keep)
        actions.addWidget(discard)
        root.addLayout(actions)
        keep.clicked.connect(dialog.reject)
        discard.clicked.connect(dialog.accept)
        set_unique_default_button(keep, dialog)
        self._fit_inline_dialog(dialog, self._INLINE_DISCARD_SIZE)
        return dialog

    def reject(self) -> None:
        if self.is_dirty() and not self._confirm_discard_changes():
            return
        self._closing = True
        super().reject()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toast") and self.toast.isVisible():
            self._position_toast()

    def closeEvent(self, event):  # noqa: N802
        if self._closing or not self.is_dirty() or self._confirm_discard_changes():
            event.accept()
        else:
            event.ignore()
