"""Draft-first manager for saved time View templates."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path

from PyQt5.QtCore import QEvent, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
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
    apply_plan,
    fit_window,
    install_geometry_relayout,
    nudge_into_work_area,
    plan_for_widget,
)
from ...ui_kit.menu_button import attach_menu, make_menu_button
from ..data_color import display_data_color
from .pill_switch import PillSwitch, PillSwitchLabel
from .view_template_thumb import TemplateThumb, preview_colors
from ...ui_kit.widgets import SearchField
from ..view_template_transfer import (
    MAX_TRANSFER_BYTES,
    TRANSFER_SUFFIX,
    ImportMergeResult,
    merge_import,
    parse_transfer,
    serialize_transfer,
)
from ...ui_kit.themes.active import SURFACE_COLORS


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
    """Keyboard-accessible template row."""

    clicked = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(
        self,
        config: ViewTemplate,
        *,
        active: bool,
        preview=None,
        parent=None,
    ):
        super().__init__(parent)
        self.config_id = config.id
        self.setObjectName("viewTemplateHtmlConfigRow")
        self.setProperty("active", bool(active))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(config.name)
        self.setMinimumHeight(52)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 5, 6, 5)
        thumb = TemplateThumb(self)
        thumb.setFixedSize(62, 38)
        thumb.set_preview(config, preview)
        layout.addWidget(thumb)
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
        self.meta_label = QLabel(f"{len(config.channels)} 个通道", copy)
        self.meta_label.setObjectName("viewTemplateHtmlConfigMeta")
        copy_layout.addWidget(self.name_label)
        copy_layout.addWidget(self.meta_label)
        layout.addWidget(copy, 1)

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
            self.setFocus(Qt.MouseFocusReason)
            self.clicked.emit(self.config_id)
        super().mouseReleaseEvent(event)


class ViewTemplateManagerDialog(QDialog):
    """Persist the working templates and their local previews only on Save."""

    save_requested = pyqtSignal(object, object, object)

    CONTROL_HEIGHT = CONTROL_HEIGHTS["base"]
    # Client preference on a normal work area. Not a hard floor: compact
    # screens cap through dialog_geometry so the frame stays on-screen.
    PREFERRED_SIZE = (760, 540)
    CONTENT_MINIMUM = (640, 280)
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
        previews=None,
        capture_preview=None,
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
        self._baseline_previews = dict(previews or {})
        self._previews = dict(self._baseline_previews)
        self._capture_preview = capture_preview
        self._undo_callback: Callable[[], None] | None = None
        self._closing = False
        self._geometry_fitted = False
        self._config_rows: dict[str, _ConfigRow] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.load_warning = ElidedLabel(load_warning, self, tooltip=load_warning)
        self.load_warning.setObjectName("viewTemplateHtmlError")
        self.load_warning.setVisible(bool(load_warning))
        root.addWidget(self.load_warning)
        self._build_workspace(root)
        self._rebuild_all()
        install_geometry_relayout(self, self._apply_screen_geometry)
        self._apply_screen_geometry()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self.config_search.isHidden() and self._active_id:
            self._config_rows[self._active_id].setFocus(Qt.OtherFocusReason)

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Resize and obj is self.body_scroll.viewport():
            self._fit_preview()
        if event.type() == QEvent.KeyPress:
            if obj is self.name_edit and event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._commit_name()
                return True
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

    def _build_workspace(self, root):
        area = QHBoxLayout()
        area.setSpacing(0)
        root.addLayout(area, 1)
        self.sidebar = QFrame(self)
        self.sidebar.setObjectName("viewTemplateHtmlSidebar")
        self.sidebar.setFixedWidth(224)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(7, 9, 7, 9)
        self.config_search = SearchField("搜索模板…", self.sidebar)
        self.config_search.setObjectName("viewTemplateHtmlConfigSearch")
        self.config_search.textChanged.connect(self._rebuild_config_rows)
        side.addWidget(self.config_search)
        self.config_scroll = QScrollArea(self.sidebar)
        self.config_scroll.setObjectName("viewTemplateHtmlConfigScroll")
        self.config_scroll.setWidgetResizable(True)
        self.config_scroll.setFrameShape(QFrame.NoFrame)
        self.config_list = QWidget()
        self.config_list.setObjectName("viewTemplateHtmlConfigList")
        self.config_list_layout = QVBoxLayout(self.config_list)
        self.config_list_layout.setContentsMargins(0, 0, 0, 0)
        self.config_list_layout.setSpacing(4)
        self.config_scroll.setWidget(self.config_list)
        side.addWidget(self.config_scroll, 1)
        area.addWidget(self.sidebar)
        self.body_scroll = QScrollArea(self)
        self.body_scroll.setFrameShape(QFrame.NoFrame)
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        area.addWidget(self.body_scroll, 1)
        self.no_templates = QLabel("在左下角新建，或导入模板文件", self)
        self.no_templates.setAlignment(Qt.AlignCenter)
        self.no_templates.setObjectName("viewTemplateHtmlEmpty")
        area.addWidget(self.no_templates, 1)
        self._build_detail()
        self.body_scroll.viewport().installEventFilter(self)
        for search in (self.config_search, self.channel_search):
            search.setFixedHeight(self.CONTROL_HEIGHT)
            search.escape_requested.connect(self.reject)
            search.textEdited.connect(self._dismiss_error)
            search.installEventFilter(self)
        bar = QFrame(self)
        bar.setObjectName("viewTemplateHtmlFooter")
        root.addWidget(bar)
        footer = QHBoxLayout(bar)
        footer.setSpacing(8)
        footer.setContentsMargins(14, 10, 14, 10)
        self.btn_new = QPushButton("新建", self)
        self.btn_new.setToolTip("从当前 View 新建" if self._state.checked else "先勾选通道")
        self.btn_new.clicked.connect(self._create_from_checked)
        self.btn_import = QPushButton("导入…", self)
        self.btn_import.clicked.connect(self._import_from_file)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("保存", self)
        self.btn_save.setProperty("role", "primary")
        self.btn_save.clicked.connect(self._emit_save)
        for button in (self.btn_new, self.btn_import, self.btn_cancel, self.btn_save):
            self._control(button)
            if button is self.btn_cancel:
                self._build_toast()
                footer.addWidget(self.toast, 1)
            footer.addWidget(button)

    def _build_detail(self):
        body = QWidget()
        body.setObjectName("viewTemplateHtmlDetail")
        self.body_scroll.setWidget(body)
        detail = QVBoxLayout(body)
        detail.setContentsMargins(14, 10, 14, 10)
        detail.setSpacing(7)
        title = QHBoxLayout()
        self.name_edit = QLineEdit(body)
        self.name_edit.setObjectName("viewTemplateHtmlName")
        self.name_edit.setPlaceholderText("模板名称")
        self.name_edit.setMaxLength(2147483647)
        self.name_edit.setFixedHeight(self.CONTROL_HEIGHT)
        self.name_edit.installEventFilter(self)
        self.name_edit.textChanged.connect(self._sync_chrome)
        self.name_edit.editingFinished.connect(self._commit_name)
        self.name_edit.textEdited.connect(self._dismiss_error)
        title.addWidget(self.name_edit, 1)
        menu = QMenu(self)
        for label, callback in (("复制", self._copy_active), ("导出这个模板", self._export_current_config),
                                ("导出全部", self._export_all_configs), ("删除", self._delete_active_config)):
            menu.addAction(label).triggered.connect(callback)
        self.btn_more = make_menu_button(body, "⋯", menu, caret=False, object_name="viewTemplateHtmlMore")
        self.btn_more.setAccessibleName("更多模板操作")
        self._control(self.btn_more)
        title.addWidget(self.btn_more)
        detail.addLayout(title)
        self.name_error = ElidedLabel(parent=body)
        self.name_error.setObjectName("viewTemplateHtmlError")
        detail.addWidget(self.name_error)

        self.preview_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self.preview_layout.setSpacing(12)
        detail.addLayout(self.preview_layout)
        self.thumb = TemplateThumb(body)
        self.thumb.setFixedSize(300, 168)
        self.preview_layout.addWidget(self.thumb, 0, Qt.AlignCenter)
        options = QGridLayout()
        options.setHorizontalSpacing(6)
        options.setVerticalSpacing(6)
        options.setColumnStretch(2, 1)
        self.checks, self.values = {}, {}
        for i, (key, label) in enumerate(FIELDS):
            switch = PillSwitch(body, accessible_name=label)
            switch.clicked.connect(partial(self._set_keep, key))
            self.checks[key] = switch
            options.addWidget(switch, i, 0)
            options.addWidget(PillSwitchLabel(label, switch, body), i, 1)
            self.values[key] = ElidedLabel(parent=body)
            options.addWidget(self.values[key], i, 2)
        self.x_alias = QToolButton(body)
        options.addWidget(self.x_alias, len(FIELDS), 0, 1, 3)
        self.preview_layout.addLayout(options, 1)
        status = QHBoxLayout()
        self.match_chip = ElidedLabel(parent=body)
        status.addWidget(self.match_chip, 1)
        self.btn_update = QPushButton("用当前 View 更新", body)
        self.btn_update.setProperty("role", "quiet")
        self._control(self.btn_update)
        self.btn_update.clicked.connect(self._update_from_view)
        status.addWidget(self.btn_update)
        detail.addLayout(status)
        self.channel_search = SearchField("搜索通道…", body)
        self.channel_search.setObjectName("viewTemplateHtmlChannelSearch")
        self.channel_search.textChanged.connect(self._rebuild_channel_rows)
        detail.addWidget(self.channel_search)
        table = self.channel_table = QTableWidget(0, 5, body)
        table.setObjectName("viewTemplateHtmlChannelTable")
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setShowGrid(False)
        table.setMinimumHeight(76)
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(36)
        table.horizontalHeader().hide()
        table.horizontalHeader().setMinimumSectionSize(28)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in enumerate((62, 112, 98, 34), 1):
            table.setColumnWidth(col, width)
        table.installEventFilter(self)
        detail.addWidget(table, 1)
        self.empty_channels = QLabel("没有通道", body)
        self.empty_channels.setAlignment(Qt.AlignCenter)
        detail.addWidget(self.empty_channels, 1)
        self.btn_add_current = QPushButton("加入当前勾选的通道", body)
        self.btn_add_current.clicked.connect(self._add_current_checked)
        self._control(self.btn_add_current)
        detail.addWidget(self.btn_add_current, 0, Qt.AlignLeft)
        self.auto = QCheckBox("打开新文件时，自动用它建一个 View", body)
        self.auto.clicked.connect(self._set_auto)
        detail.addWidget(self.auto)

    def _fit_preview(self):
        width = self.body_scroll.viewport().width()
        self.thumb.setFixedSize(*((300, 168) if width >= 520 else (240, 134)))
        self.preview_layout.setDirection(QBoxLayout.LeftToRight if width >= 460 else QBoxLayout.TopToBottom)

    def _build_toast(self) -> None:
        self.toast = QFrame(self)
        self.toast.setObjectName("viewTemplateHtmlToast")
        toast_layout = QHBoxLayout(self.toast)
        policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        policy.setRetainSizeWhenHidden(True)
        self.toast.setSizePolicy(policy)
        self.toast.setFixedHeight(self.CONTROL_HEIGHT)
        toast_layout.setContentsMargins(10, 0, 6, 0)
        toast_layout.setSpacing(14)
        self.toast_text = ElidedLabel(parent=self.toast)
        toast_layout.addWidget(self.toast_text, 1)
        self.toast_action = QPushButton("撤销", self.toast)
        self.toast_action.setObjectName("viewTemplateHtmlToastAction")
        self.toast_action.setFixedHeight(30)
        self.toast_action.clicked.connect(self._run_undo)
        toast_layout.addWidget(self.toast_action)
        self.toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.toast.hide)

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
        active = self._active_config()
        return (self._drafts != self._baseline or self.default_id != self._baseline_default
                or bool(self._preview_changes()) or bool(active and self.name_edit.text() != active.name))

    def _preview_changes(self):
        return {t.id: self._previews.get(t.id) for t in self._drafts
                if self._previews.get(t.id) != self._baseline_previews.get(t.id)}

    def mark_saved(self):
        self._baseline = list(self._drafts)
        self._baseline_default = self.default_id
        self._baseline_previews = dict(self._previews)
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
        old = {t.id: t for t in self._drafts}
        for template in result.drafts:
            if old.get(template.id) is not template:
                self._previews.pop(template.id, None)
        self._drafts = list(result.drafts)
        if self._drafts:
            self._active_id = self._drafts[0].id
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
        self._dismiss_error()
        self.config_search.setVisible(len(self._drafts) > 5)
        if self.config_search.isHidden():
            self.config_search.clear()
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
        focused = self.focusWidget()
        # Hiding the focused row lets Qt pass Delete to the channel table.
        focus_id = focused.config_id if isinstance(focused, _ConfigRow) else None
        self._clear_config_list()
        self._config_rows = {}
        visible = self._visible_configs()
        for config in visible:
            row = _ConfigRow(
                config,
                active=config.id == self._active_id,
                preview=self._previews.get(config.id),
                parent=self.config_list,
            )
            row.clicked.connect(self._on_config_row_clicked)
            if config.id == self.default_id:
                row.meta_label.setText("自动 · " + row.meta_label.text())
            row.delete_requested.connect(self._delete_config)
            self._config_rows[config.id] = row
            self.config_list_layout.addWidget(row)
        if not visible:
            empty = QLabel("没有匹配的模板" if self._drafts else "还没有模板", self.config_list)
            empty.setObjectName("viewTemplateHtmlEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self.config_list_layout.addWidget(empty)
        self.config_list_layout.addStretch(1)
        if focus_id in self._config_rows:
            self._focus_config_row(focus_id)

    def _focus_config_row(self, config_id: str | None) -> None:
        target = self._config_rows.get(config_id)
        if target is not None:
            # Layout insertion alone defers show until after the detail rebuild.
            target.show()
        elif not self.config_search.isHidden():
            target = self.config_search
        else:
            target = self.btn_new if self.btn_new.isEnabled() else self.btn_import
        target.setFocus(Qt.OtherFocusReason)

    def _rebuild_detail(self):
        config = self._active_config()
        enabled = config is not None
        self.body_scroll.setVisible(enabled)
        self.no_templates.setVisible(not enabled)
        self.btn_add_current.setEnabled(enabled and bool(self._state.checked))
        self.btn_update.setEnabled(enabled and bool(self._state.checked))
        self.auto.setChecked(enabled and config.id == self.default_id)
        if not self.name_error.full_text():
            self.name_edit.setText(config.name if config else "")
            self.name_edit.setCursorPosition(0)
        self.name_edit.setToolTip(f"{config.name}\n更新于 {_display_updated(config.updated_at)}" if config else "")
        self.x_alias.hide()
        self.channel_search.setVisible(enabled and len(config.channels) > 12)
        if self.channel_search.isHidden():
            self.channel_search.clear()
        self.thumb.set_preview(config, self._previews.get(self._active_id))
        values = model.describe(config) if config else {}
        for key, label in FIELDS:
            value = values.get(key, "")
            hint = value or ("从当前 View 录入" if enabled else "未记录")
            self.checks[key].setChecked(enabled and getattr(config.keep, key))
            self.checks[key].setToolTip(f"{label}   {hint}")
            brief = value.split(" · ")[0]
            if key == "x" and config and config.x:
                brief = config.x.name or "时间"
            self.values[key].setText(brief or "未记录")
            self.values[key].setToolTip(hint)
        if not config:
            self.channel_table.setRowCount(0)
            self.empty_channels.show()
            self.channel_table.hide()
            return
        if config.x and config.x.also:
            self._alias_menu(self.x_alias, None, config.x.also)
            self.x_alias.show()
        projection = model.project_template(config, self._state.attached_file_ids, self._files)
        status = model.compare(self._state, projection)
        self._matched = {name for _, name in projection.matched}
        if not self._target_count:
            text = "无可用 View"
        elif status.missing:
            text = f"缺 {len(status.missing)} 个"
        elif status.differences:
            text = f"有 {len(status.differences)} 处不同"
        else:
            text = "和当前 View 一致"
        self.match_chip.setText(text)
        self._rebuild_channel_rows()

    def _set_auto(self, checked):
        self._dismiss_error()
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
        if self._capture_preview:
            self._previews[updated.id] = self._capture_preview(updated)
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
        text = "也认 " + "、".join(aliases)
        button.setToolTip(text)
        button.setText(f"也认 {len(aliases)} 个")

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

    def _rebuild_channel_rows(self):
        config = self._active_config()
        table = self.channel_table
        if config is None:
            table.setRowCount(0)
            return
        focused = self.focusWidget()
        restore = focused is table or (focused is not None and table.isAncestorOf(focused))
        previous = table.currentRow()
        current = table.item(previous, 0)
        current_name = current.text() if current else None
        visible = self._visible_channels(config)
        rows = {row.name: row for row in config.channels}
        table.clearContents()
        table.setRowCount(len(visible))
        table.setColumnHidden(1, not any(row.unit for row in config.channels))
        table.setColumnHidden(2, not any(row.also for row in config.channels))
        table.setColumnHidden(3, not self._target_count)
        for index, channel in enumerate(visible):
            record = rows[channel]
            matched = any(name in self._matched for name in (channel, *record.also))
            status = "当前文件没有" if self._target_count and not matched else ""
            for column, text in ((0, channel), (1, record.unit), (3, status)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                table.setItem(index, column, item)
            if record.also:
                aliases = QToolButton(table)
                self._alias_menu(aliases, channel, record.also)
                table.setCellWidget(index, 2, aliases)
            remove = QPushButton("×", table)
            remove.setObjectName("viewTemplateHtmlRemoveOne")
            remove.setAccessibleName(f"从模板移除 {channel}")
            remove.setToolTip(remove.accessibleName())
            remove.setProperty("channelName", channel)
            remove.setAutoDefault(False)
            remove.clicked.connect(partial(self._remove_channels, (channel,)))
            remove.installEventFilter(self)
            table.setCellWidget(index, 4, remove)
        self.refresh_theme()
        self.empty_channels.setVisible(not visible)
        table.setVisible(bool(visible))
        if restore and visible:
            row = visible.index(current_name) if current_name in visible else max(0, min(previous, len(visible)-1))
            table.setCurrentCell(row, 0)
            table.setFocus(Qt.OtherFocusReason)
        set_unique_default_button(self.btn_save, self)

    def refresh_theme(self):
        config = self._active_config()
        if not config:
            return
        colors = preview_colors((row.name for row in config.channels), preview=self._previews.get(config.id))
        for i in range(self.channel_table.rowCount()):
            item = self.channel_table.item(i, 0)
            swatch = QPixmap(14, 3)
            swatch.fill(QColor(display_data_color(colors[item.text()])))
            item.setIcon(QIcon(swatch))
            status = self.channel_table.item(i, 3)
            key = "SURFACE_WARNING_TEXT" if status.text() else "SURFACE_CAPTION_TEXT"
            status.setForeground(QColor(SURFACE_COLORS[key]))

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
        item = table.item(table.currentRow(), 0)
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

    def _name_problem(self, name):
        if not name:
            return "请输入模板名称"
        if any(t.id != self._active_id and t.name.casefold() == name.casefold() for t in self._drafts):
            return "已有同名模板，请换个名称"
        return ""

    def _sync_chrome(self):
        active = self._active_config()
        error = self._name_problem(self.name_edit.text().strip()) if active else ""
        self.name_error.setText(error)
        self.name_error.setVisible(bool(error))
        if self.name_edit.property("invalid") != bool(error):
            self.name_edit.setProperty("invalid", bool(error))
            self.name_edit.style().unpolish(self.name_edit)
            self.name_edit.style().polish(self.name_edit)
        self.btn_save.setEnabled(self.is_dirty() and not error)
        self.btn_import.setEnabled(not error)
        self.btn_new.setEnabled(bool(self._state.checked) and not error)
        self.btn_more.setEnabled(not error and bool(active))
        self.sidebar.setEnabled(not error)

    def _commit_name(self):
        config = self._active_config()
        if config and self.name_edit.text() != config.name:
            self._rename_active_to(self.name_edit.text())

    def _rename_active_to(self, name):
        config = self._active_config()
        name = name.strip()
        if not config or self._name_problem(name):
            return False
        self._replace_active(replace(config, name=name))
        self.name_edit.setText(name)
        self.name_edit.setToolTip(f"{name}\n更新于 {_display_updated(config.updated_at)}")
        self._rebuild_config_rows()
        self._sync_chrome()
        return True

    def _on_config_row_clicked(self, config_id):
        if config_id != self._active_id and not self.name_error.full_text():
            self._active_id = config_id
            self.channel_search.clear()
            self._rebuild_all()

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
        if self._capture_preview:
            self._previews[new.id] = self._capture_preview(new)
        self._drafts.insert(0, new)
        self._active_id = new.id
        self.config_search.clear()
        self.channel_search.clear()
        self._rebuild_all()
        self.name_edit.setFocus()
        self.name_edit.selectAll()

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
        self._previews[copy.id] = self._previews.get(config.id)
        self._drafts.insert(0, copy)
        self._active_id = copy.id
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
        index = self._drafts.index(config)
        was_default = self.default_id == config_id
        if was_default:
            self.default_id = None
        self._drafts.pop(index)
        preview = self._previews.pop(config.id, None)
        visible = list(self._config_rows)
        restore_focus = config_id in visible and self.focusWidget() is self._config_rows[config_id]
        neighbour = None
        if config_id in visible and len(visible) > 1:
            position = visible.index(config_id)
            visible.pop(position)
            neighbour = visible[min(position, len(visible) - 1)]
        if self._active_id == config_id:
            self._active_id = self._initial_active_id(neighbour)

        def undo():
            if any(t.id == config.id or t.name.casefold() == config.name.casefold() for t in self._drafts):
                self.set_error("模板已变化，无法撤销")
                return
            self._drafts.insert(index, config)
            self._previews[config.id] = preview
            if was_default and self.default_id is None:
                self.default_id = config.id
            self._active_id = config.id
            self._rebuild_all()

        self._flash(f"已移除“{config.name}”，保存后生效", undo)
        self._rebuild_all()
        if restore_focus:
            self._focus_config_row(neighbour or self._active_id)

    def _replace_active(self, replacement: ViewTemplate) -> None:
        self._drafts = [
            replacement if item.id == replacement.id else item
            for item in self._drafts
        ]

    def _emit_save(self) -> None:
        self._commit_name()
        if self.name_error.full_text() or not self.is_dirty():
            return
        empty = next((item for item in self._drafts if not item.channels), None)
        if empty is not None:
            self._active_id = empty.id
            self._rebuild_all()
            self.set_error(f"没有通道，请添加通道或删除“{empty.name}”")
            return
        self.save_requested.emit(tuple(self._drafts), self.default_id, self._preview_changes())

    def _import_from_file(self) -> None:
        path = self._open_file()
        if not path:
            return
        try:
            with Path(path).open("rb") as stream:
                payload = stream.read(MAX_TRANSFER_BYTES + 1)
            parsed = parse_transfer(payload)
        except (OSError, ValueError) as exc:
            self.set_error(f"无法导入，{exc}")
            return
        mode = self._show_import_preview(path, parsed)
        if mode is None:
            return
        try:
            self.import_payload(payload, conflict_mode=mode)
        except ValueError as exc:
            self.set_error(f"无法导入，{exc}")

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
        copy = QLabel("导入后请在管理窗口点“保存”。", dialog)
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
            self.set_error(f"无法导出，{exc}")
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
            self.set_error(f"无法导出，{exc}")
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

    def _dismiss_error(self) -> None:
        if not self._toast_timer.isActive():
            self.toast.hide()

    def _flash(self, text: str, undo: Callable[[], None] | None, *, error=False) -> None:
        self._undo_callback = undo
        self.toast_action.setVisible(undo is not None)
        self.toast.show()
        self.toast.layout().activate()
        self.toast_text.setText(text)
        if error:
            self._toast_timer.stop()
        else:
            self._toast_timer.start(7000)

    def set_error(self, text: str) -> None:
        """Compatibility seam for the host's failed-save notification path."""
        # A persistence error must not silently discard the most recent
        # in-dialog channel-removal undo action.
        self._flash(str(text), self._undo_callback, error=True)

    def _run_undo(self) -> None:
        callback = self._undo_callback
        self._undo_callback = None
        self.toast.hide()
        if callback is not None:
            callback()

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

    def closeEvent(self, event):  # noqa: N802
        if self._closing or not self.is_dirty() or self._confirm_discard_changes():
            event.accept()
        else:
            event.ignore()
