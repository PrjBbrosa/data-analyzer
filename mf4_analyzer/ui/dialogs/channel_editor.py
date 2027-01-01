"""Channel editor dialog: create/rename/remove derived channels."""
import re
import sys

import numpy as np
from PyQt5 import sip

from PyQt5.QtWidgets import (
    QAbstractSpinBox,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from PyQt5.QtCore import QEvent, QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPalette

from ...io.channel_edit_log import (
    REASON_TEXT,
    ChannelEditLog,
    build_multi_entry,
    evaluate_native_channel,
    multi_result_record,
    prepare_multi_inputs,
    prepare_native_cross_clock,
    prepare_direct_inputs,
)
from ...signal.channel_recipe import (
    CrossClockIntent,
    RecipeError,
    evaluate_derive,
    expand_multi_expression,
    make_dual,
    make_expression,
    make_single,
)
from ...signal.expression import CHANNEL_VARIABLES, ExpressionError, channel_variables
from ...signal.expression import normalize as normalize_expression
from ...ui_kit.control_style import CONTROL_COLORS
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.themed_icon import themed_qta
from ...ui_kit.themes.active import DIALOG_COLORS, SURFACE_COLORS, page_accent_colors
from ...ui_kit.widgets import SearchField
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from ..expression_help import (
    ExpressionHelpPopup,
    SingleParamHelpPopup,
    help_tooltip_text,
    param_help_tooltip_text,
)
from ..widgets.compact_spinbox import CompactDoubleSpinBox
from ..widgets.elided_label import ElidedLabel
from ..widgets.expression_check_tip import ExpressionCheckTip
from ._channel_variables import ChannelVariables, MultiClockSettings
from ._expression_check import ExpressionCheckRunner

# Hover text for the help buttons — same reference the pinnable help card renders,
# so the two can never drift apart (see ui/expression_help.py).
EXPR_TOOLTIP = help_tooltip_text()
PARAM_TOOLTIP = param_help_tooltip_text()
EXPR_HELP_HINT = "点击打开可拖动的帮助卡片"
_SINGLE_FNS = ("derivative", "integral", "scale", "offset", "moving_avg", "abs", "time_shift")
_SINGLE_PREFIXES = ("d_dt_", "int_", "scaled_", "offset_", "mavg_", "abs_", "shifted_")
_DUAL_FNS = ("add", "sub", "mul", "div", "max", "min")


def _recipe_error_text(exc):
    if exc.code in {"expression_error", "multi_input"} and str(exc) not in {"", exc.code}:
        return str(exc)
    return REASON_TEXT.get(exc.code, str(exc))


class _CardIcon(QWidget):
    def __init__(self, glyph, accent):
        super().__init__()
        self.setFixedSize(32, 32)
        self._accent = accent
        self._icon = themed_qta(glyph, lambda: page_accent_colors(accent).ink)

    def paintEvent(self, event):
        colors = page_accent_colors(self._accent)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors.graphite_fill or CONTROL_COLORS["CONTROL_ACCENT_WASH"]))
            painter.drawRoundedRect(self.rect(), 6, 6)
            self._icon.paint(painter, self.rect().adjusted(5, 5, -5, -5))
        finally:
            painter.end()


class _EditorSettings(QDialog):
    """Keep the editor's controls and roll back unconfirmed changes on dismissal."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(340)
        self._restore = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 18)
        layout.setSpacing(18)
        self.fields = QGridLayout()
        self.fields.setSpacing(12)
        self.fields.setColumnStretch(1, 1)
        layout.addLayout(self.fields)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.ok = QPushButton("确定")
        self.ok.setProperty("role", "primary")
        self.ok.clicked.connect(self.accept)
        actions.addWidget(self.ok)
        layout.addLayout(actions)

    def edit(self, restore):
        self._restore = restore
        set_unique_default_button(self.ok, self)
        self.adjustSize()
        self.show()

    def done(self, result):
        restore, self._restore = self._restore, None
        if result != QDialog.Accepted and restore is not None:
            restore()
        super().done(result)


class ChannelEditorDialog(QDialog):
    # fid, channels, include_time, use_range, format ("excel" | "wwt")
    export_requested = pyqtSignal(str, list, bool, bool, str)
    staged_export_requested = pyqtSignal(str, list, bool, bool, str, object)
    INPUT_WIDTH = 178
    PANEL_WIDTH = 1000
    PANEL_HEIGHT = 680
    # Keep the established operation indices for existing callers.
    CUSTOM_OP_INDEX = 6

    def __init__(self, parent, files, active_fid):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setObjectName("ChannelEditorDialog")
        # ``files`` is a dict[fid -> fd] of all loaded files; one file is
        # edited at a time. Switching the top file combo resets the in-flight
        # edit (new/removed) and repopulates every channel combo.
        self._files = dict(files)
        self.current_fid = active_fid if active_fid in self._files else (
            next(iter(self._files)) if self._files else None
        )
        self.fd = self._files.get(self.current_fid)
        self.new_channels = {}
        self._native_staged = {}
        self.removed_channels = set()
        self._edit_log = ChannelEditLog()
        self._expr_check_token = 0
        self._expr_check_context = None
        self._expr_check_message = None
        self._pending_output = None
        self._checked_grid = ""
        self._unit_manual = False
        self._custom_draft = None
        self._expr_check_tip = None
        self._expr_check_runner = ExpressionCheckRunner(self)
        self._expr_check_runner.completed.connect(self._expression_check_finished)
        self._short = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- top file selector (stays put, does not scroll) ---
        file_bar = QWidget(self)
        file_bar.setObjectName("channelEditorFileBar")
        fb = QHBoxLayout(file_bar)
        fb.setContentsMargins(24, 12, 24, 12)
        fb.setSpacing(8)
        lbl_file = QLabel("文件")
        lbl_file.setMinimumWidth(34)
        fb.addWidget(lbl_file)
        self.combo_file = QComboBox()
        self._expand_input(self.combo_file)
        self.combo_file.setMaximumWidth(440)
        for fid, fd in self._files.items():
            self.combo_file.addItem(self._file_label(fd), fid)
        if self.current_fid is not None:
            idx = self.combo_file.findData(self.current_fid)
            if idx >= 0:
                self.combo_file.setCurrentIndex(idx)
        self.combo_file.currentIndexChanged.connect(self._on_file_changed)
        fb.addWidget(self.combo_file, 1)
        fb.addStretch()
        self.file_count = QLabel()
        self.file_count.setObjectName("channelEditorCount")
        fb.addWidget(self.file_count)
        root.addWidget(file_bar)

        # --- scrollable body (operations + delete) ---
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("channelEditorScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("channelEditorBody")
        self._cards = QBoxLayout(QBoxLayout.LeftToRight, body)
        self._cards.setContentsMargins(18, 18, 18, 18)
        self._cards.setSpacing(18)

        # 单通道运算
        self.btn_param_help = self._help_button("参数说明", PARAM_TOOLTIP)
        self.btn_param_help.toggled.connect(self._toggle_param_help)
        self._param_help_popup = None
        gl = self._card("单通道运算", "mdi6.pulse", "fft", self.btn_param_help, stretch=11)
        self.combo_src = SearchableComboBox()
        self._expand_input(self.combo_src)
        self.combo_src.currentTextChanged.connect(self.combo_src.setToolTip)
        self._field(gl, "源通道", self.combo_src)
        self.combo_op = QComboBox()
        self.combo_op.addItems([
            "d/dt", "∫dt", "× 系数", "数值偏移（Y）", "滑动平均", "|x| 绝对值", "时间平移（X）",
        ])
        self.combo_op.currentIndexChanged.connect(self._sync_single_param_row)
        self._expand_input(self.combo_op)
        self._field(gl, "运算", self.combo_op)
        self.spin_p = CompactDoubleSpinBox()
        self.spin_p.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.spin_p.setRange(-1e12, 1e12)
        self.spin_p.setValue(1)
        self._expand_input(self.spin_p)
        self.lbl_param = self._field(gl, "参数", self.spin_p)
        self._param_hint = QLabel()
        self._param_hint.setObjectName("channelEditorCount")
        self._param_hint.setWordWrap(True)
        gl.addWidget(self._param_hint)
        gl.addStretch()
        preview = QFrame()
        preview.setObjectName("channelNamePreview")
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(14, 11, 14, 11)
        caption = QLabel("生成名称")
        caption.setObjectName("channelEditorCount")
        preview_layout.addWidget(caption)
        self.generated_name = ElidedLabel()
        preview_layout.addWidget(self.generated_name)
        gl.addWidget(preview)
        self.combo_src.currentTextChanged.connect(self._sync_name_preview)
        # Both forms create a derived channel; the group title already says
        # single vs dual sources — keep the action verb identical.
        btn = QPushButton("✚ 创建通道")
        btn.setObjectName("channelCreateBtn")
        btn.setProperty("role", "secondary")
        btn.setToolTip("用上方源与运算生成一条派生通道")
        btn.clicked.connect(self._create_single)
        self.btn_create_single = btn
        gl.addWidget(btn)
        self._sync_single_param_row()

        # 多通道运算
        self.btn_expr_help = self._help_button("表达式说明", EXPR_TOOLTIP)
        self.btn_expr_help.toggled.connect(self._toggle_expr_help)
        self._expr_help_popup = None
        gl2 = self._card("多通道运算", "mdi6.waveform", "frf", self.btn_expr_help, stretch=12)
        self.combo_op2 = QComboBox()
        self.combo_op2.addItems([
            "A + B", "A - B", "A × B", "A ÷ B", "max(A,B)", "min(A,B)",
            "自定义表达式…", "逐点平均", "极差", "平方和开方",
        ])
        self.combo_op2.currentIndexChanged.connect(self._sync_expr_row)
        self._expand_input(self.combo_op2)
        self._field(gl2, "运算", self.combo_op2)
        self.variables = ChannelVariables()
        self.combo_a = self.variables.combos["A"]
        self.combo_b = self.variables.combos["B"]
        gl2.addWidget(self.variables)
        add_row = QHBoxLayout()
        self.btn_add_channel = QToolButton()
        self.btn_add_channel.setText("＋ 添加通道")
        self.btn_add_channel.setObjectName("channelExprHelp")
        self.btn_add_channel.setCursor(Qt.PointingHandCursor)
        self.btn_add_channel.clicked.connect(self.variables.add)
        add_row.addWidget(self.btn_add_channel)
        self.variable_count = ElidedLabel()
        self.variable_count.setObjectName("channelEditorCount")
        self.variable_count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        add_row.addWidget(self.variable_count, 1)
        gl2.addLayout(add_row)
        self._expr_row = QWidget()
        erl = QHBoxLayout(self._expr_row)
        erl.setContentsMargins(0, 0, 0, 0)
        erl.setSpacing(6)
        self.edit_expr = QLineEdit()
        self.edit_expr.setObjectName("channelExprEdit")
        self.edit_expr.setPlaceholderText("例: sqrt(A^2 + B^2 + C^2)")
        self.edit_expr.setToolTip(EXPR_TOOLTIP)
        self.edit_expr.setMinimumWidth(100)
        self.edit_expr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        erl.addWidget(self.edit_expr, 1)
        self.btn_expr_check = QToolButton()
        self.btn_expr_check.setObjectName("channelExprCheck")
        self.btn_expr_check.setText("✓")
        self.btn_expr_check.setFixedSize(28, 28)
        self.btn_expr_check.setToolTip("检查表达式")
        self.btn_expr_check.setAccessibleName("检查表达式")
        self.btn_expr_check.setCursor(Qt.PointingHandCursor)
        self.btn_expr_check.clicked.connect(self._check_expression)
        erl.addWidget(self.btn_expr_check, 0, Qt.AlignVCenter)
        self.lbl_expr = QLabel("表达式")
        self.lbl_expr.setObjectName("channelEditorField")
        self.lbl_expr.setBuddy(self.edit_expr)
        erl.insertWidget(0, self.lbl_expr)
        gl2.addWidget(self._expr_row)
        self.lbl_expr_hint = QLabel("A–Z 跳过 E、T，t 为时间，^ 为幂")
        self.lbl_expr_hint.setObjectName("channelExprHint")
        self.lbl_expr_hint.setWordWrap(True)
        self.lbl_expr_hint.setToolTip(EXPR_TOOLTIP)
        gl2.addWidget(self.lbl_expr_hint)
        self._alignment_dialog = _EditorSettings(self, "计算栅格与对齐方法")
        alignment = self._alignment_dialog.fields
        self.combo_grid = QComboBox()
        self.combo_grid.setAccessibleName("计算栅格")
        self.combo_grid.setPlaceholderText("请重新选择计算栅格")
        for label, choice in (
            ("最快输入", "fastest"), ("A 的时钟", "a"),
            ("B 的时钟", "b"), ("固定步长", "fixed"),
        ):
            self.combo_grid.addItem(label, choice)
        self.combo_alignment = QComboBox()
        self.combo_alignment.setAccessibleName("对齐方法")
        self.combo_alignment.addItem("请选择 A、B 的取值方法", None)
        for label, methods in (
            ("A、B 线性插值", ("linear", "linear")),
            ("A、B 保持上一值", ("zoh", "zoh")),
            ("A 线性 / B 保持", ("linear", "zoh")),
            ("A 保持 / B 线性", ("zoh", "linear")),
        ):
            self.combo_alignment.addItem(label, methods)
        self.lbl_grid_step = QLabel("步长 (s)")
        self.edit_grid_step = QLineEdit()
        self.edit_grid_step.setAccessibleName("固定步长（秒）")
        self.edit_grid_step.setPlaceholderText("例 0.002")
        alignment.addWidget(QLabel("计算栅格"), 0, 0)
        alignment.addWidget(self.combo_grid, 0, 1)
        alignment.addWidget(QLabel("对齐方法"), 1, 0)
        alignment.addWidget(self.combo_alignment, 1, 1)
        alignment.addWidget(self.lbl_grid_step, 2, 0)
        alignment.addWidget(self.edit_grid_step, 2, 1)
        self._alignment_controls = self._settings_button("计算栅格与对齐方法")
        self._alignment_controls.clicked.connect(self._edit_alignment)
        self._alignment_inputs = {}
        self._multi_settings = MultiClockSettings(self)
        self._multi_settings.changed.connect(self._sync_fixed_step)
        self.combo_grid.currentIndexChanged.connect(self._sync_fixed_step)
        self.combo_alignment.currentIndexChanged.connect(self._sync_fixed_step)
        self.edit_grid_step.textChanged.connect(self._sync_fixed_step)
        self.variables.changed.connect(self._sync_cross_clock_options)
        self.variables.rows_changed.connect(self._sync_expr_row)
        self.edit_expr.textChanged.connect(self._expression_edited)
        output = QHBoxLayout()
        self.edit_name2 = QLineEdit()
        self.edit_name2.setPlaceholderText("留空自动生成")
        self.edit_name2.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.edit_unit2 = QLineEdit()
        self.edit_unit2.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.edit_unit2.setPlaceholderText("选填")
        self.edit_unit2.textChanged.connect(self._mark_unit_manual)
        self._field(output, "名称", self.edit_name2)
        self._field(output, "单位", self.edit_unit2)
        output.setStretch(0, 2)
        output.setStretch(1, 1)
        gl2.addLayout(output)
        gl2.addStretch()
        gl2.addWidget(self._alignment_controls)
        btn2 = QPushButton("✚ 创建通道")
        btn2.setObjectName("channelCreateBtn")
        btn2.setProperty("role", "secondary")
        btn2.setToolTip("用所选通道生成一条派生通道")
        btn2.clicked.connect(self._create_dual)
        self.btn_create_dual = btn2
        gl2.addWidget(btn2)

        # 导出 / 删除
        self.selection_count = QLabel()
        self.selection_count.setObjectName("channelEditorCount")
        gxl = self._card("导出 / 删除", "mdi6.format-list-bulleted", "time", self.selection_count, stretch=11)
        gxl.setSpacing(10)
        self.export_search = SearchField("搜索通道…")
        self.export_search.setObjectName("channelExportSearch")
        self.export_search.textChanged.connect(self._apply_export_filters)
        self.export_search.escape_requested.connect(self.reject)
        gxl.addWidget(self.export_search)
        export_tools = QHBoxLayout()
        export_tools.setContentsMargins(0, 0, 0, 0)
        export_tools.setSpacing(4)
        self.btn_export_all = QPushButton("全选")
        self.btn_export_none = QPushButton("全不")
        self.btn_export_invert = QPushButton("反选")
        self.btn_export_selected_only = QPushButton("仅看已选")
        for btn, handler in (
            (self.btn_export_all, self._export_check_all),
            (self.btn_export_none, self._export_check_none),
            (self.btn_export_invert, self._export_check_invert),
        ):
            btn.setMaximumWidth(48)
            btn.setProperty("role", "quiet")
            btn.clicked.connect(handler)
            export_tools.addWidget(btn)
            export_tools.addStretch()
        self.btn_export_selected_only.setProperty("role", "quiet")
        self.btn_export_selected_only.setCheckable(True)
        self.btn_export_selected_only.toggled.connect(self._apply_export_filters)
        export_tools.addWidget(self.btn_export_selected_only)
        gxl.addLayout(export_tools)
        self.list_export = QListWidget()
        self.list_export.setObjectName("channelExportList")
        self.list_export.setMinimumHeight(108)
        self.list_export.setTextElideMode(Qt.ElideMiddle)
        self.list_export.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.refresh_theme()
        gxl.addWidget(self.list_export, 1)
        # 兼容旧引用（对齐测试等）：删除与导出共用勾选列表
        self.list_rm = self.list_export
        self._export_dialog = _EditorSettings(self, "导出设置")
        export_fields = self._export_dialog.fields
        export_fields.addWidget(QLabel("格式"), 0, 0)
        self.combo_export_format = QComboBox()
        self.combo_export_format.setObjectName("channelExportFormat")
        self.combo_export_format.addItem("Excel (.xlsx)", "excel")
        self.combo_export_format.addItem("WinWert 无损 (.wwt)", "wwt")
        self.combo_export_format.addItem("WinWert 紧凑 (.wwt)", "wwt_compact")
        # Per-item tips: QComboBox shows the current item's tip on hover.
        self.combo_export_format.setItemData(
            0,
            "表格导出：体积通常更大，便于二次处理。",
            Qt.ToolTipRole,
        )
        self.combo_export_format.setItemData(
            1,
            "每个样点 8 字节双精度，体积最大，无量化误差。",
            Qt.ToolTipRole,
        )
        self.combo_export_format.setItemData(
            2,
            "按通道量程写入 int16（约 1/4 体积）。最大误差约为量程的 1/65534"
            "（例：±450° ≈ 0.007°）。WinWert / TraceLab 均可打开。",
            Qt.ToolTipRole,
        )
        self.combo_export_format.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed
        )
        self.combo_export_format.currentIndexChanged.connect(
            self._sync_export_format_ui
        )
        export_fields.addWidget(self.combo_export_format, 0, 1)
        self.chk_export_time = QCheckBox("包含时间列")
        self.chk_export_time.setChecked(True)
        self.chk_export_range = QCheckBox("仅导出选定时间范围")
        export_fields.addWidget(self.chk_export_time, 1, 0, 1, 2)
        export_fields.addWidget(self.chk_export_range, 2, 0, 1, 2)
        self.btn_export_settings = self._settings_button("导出设置")
        self.btn_export_settings.clicked.connect(self._edit_export_settings)
        self.chk_export_range.toggled.connect(self._sync_export_summary)
        gxl.addWidget(self.btn_export_settings)
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        self.btn_export = QPushButton("导出 Excel")
        self.btn_export.setObjectName("channelCreateBtn")
        self.btn_export.setProperty("role", "secondary")
        self.btn_export.setIcon(themed_qta("mdi6.tray-arrow-down", lambda: CONTROL_COLORS["CONTROL_ACCENT_INK"]))
        self.btn_export.clicked.connect(self._on_export_clicked)
        self.list_export.itemChanged.connect(self._export_item_changed)
        action_row.addWidget(self.btn_export, 3)
        action_row.addStretch(1)
        self.btn_delete = QPushButton("删除选中通道")
        self.btn_delete.setIcon(themed_qta(
            "mdi6.trash-can-outline", lambda: DIALOG_COLORS["DIALOG_CHANNEL_EDITOR_BUTTON_DANGER_TEXT"],
        ))
        self.btn_delete.setObjectName("channelDeleteBtn")
        self.btn_delete.setProperty("role", "danger")
        self.btn_delete.clicked.connect(self._remove)
        action_row.addWidget(self.btn_delete, 0, Qt.AlignRight)
        gxl.addLayout(action_row)
        self._sync_export_format_ui()

        self._scroll.setWidget(body)
        root.addWidget(self._scroll, 1)

        # --- footer (stays put): count + 取消/确定 ---
        footer = QWidget(self)
        footer.setObjectName("channelEditorFooter")
        ft = QHBoxLayout(footer)
        ft.setContentsMargins(24, 12, 24, 12)
        ft.setSpacing(10)
        self.lbl = ElidedLabel()
        self.lbl.setObjectName("channelEditorCount")
        ft.addWidget(self.lbl, 1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setMinimumWidth(86)
        self.btn_cancel.clicked.connect(self.reject)
        ft.addWidget(self.btn_cancel)
        self.btn_ok = QPushButton("确定")
        self.btn_ok.setProperty("role", "primary")
        self.btn_ok.setMinimumWidth(86)
        self.btn_ok.clicked.connect(self.accept)
        ft.addWidget(self.btn_ok)
        root.addWidget(footer)

        self.edit_expr.installEventFilter(self)
        self.btn_expr_check.installEventFilter(self)
        self.export_search.installEventFilter(self)
        set_unique_default_button(self.btn_ok, self)

        self._populate_channels()
        self.resize(self.PANEL_WIDTH, self.PANEL_HEIGHT)

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.btn_expr_check and event.type() == QEvent.ToolTip:
            tip = self._expr_check_tip
            if tip is not None and not sip.isdeleted(tip) and tip.isVisible():
                return True  # the click tip already displays this explanation
        if event.type() == QEvent.KeyPress and event.key() in (
            Qt.Key_Return,
            Qt.Key_Enter,
        ):
            if obj is self.edit_expr:
                self._create_dual()
                event.accept()
                return True
            if obj is self.export_search:
                event.accept()
                return True
        return super().eventFilter(obj, event)

    def _card(self, title, icon, accent, accessory, *, stretch=10):
        card = QFrame()
        card.setObjectName("channelEditorCard")
        card.setAccessibleName(title)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(_CardIcon(icon, accent))
        heading = QLabel(title)
        heading.setObjectName("channelEditorHeading")
        header.addWidget(heading, 1)
        header.addWidget(accessory)
        layout.addLayout(header)
        self._cards.addWidget(card, stretch)
        return layout

    @staticmethod
    def _field(layout, text, control):
        row = QVBoxLayout()
        row.setSpacing(5)
        label = QLabel(text)
        label.setObjectName("channelEditorField")
        label.setBuddy(control)
        row.addWidget(label)
        row.addWidget(control)
        layout.addLayout(row)
        return label

    @staticmethod
    def _help_button(text, tooltip):
        button = QToolButton()
        button.setObjectName("channelExprHelp")
        button.setText(text)
        button.setCheckable(True)
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(f"{tooltip}\n\n{EXPR_HELP_HINT}")
        return button

    @staticmethod
    def _settings_button(title):
        button = QPushButton()
        button.setObjectName("channelSettings")
        button.setAccessibleName(title)
        button.setToolTip(title)
        arrow = QLabel(button)
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        arrow.setPixmap(themed_qta("mdi6.chevron-down", lambda: SURFACE_COLORS["SURFACE_CAPTION_TEXT"]).pixmap(16, 16))
        trail = QHBoxLayout(button)
        trail.setContentsMargins(0, 4, 2, 0)
        trail.addWidget(arrow, 0, Qt.AlignRight | Qt.AlignVCenter)
        button.setIcon(themed_qta("mdi6.tune-variant", lambda: SURFACE_COLORS["SURFACE_CAPTION_TEXT"]))
        button.setCursor(Qt.PointingHandCursor)
        button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        return button

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep the file and confirmation bars fixed. Only the card area scrolls.
        stacked = self.width() < 900
        self._cards.setDirection(QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)
        compact = self.height() < 675 or self.width() < 1120
        self._short = self.height() < 610
        self.variables.set_compact(self._short)
        self.lbl_expr_hint.setVisible(not self._short and self.combo_op2.currentIndex() == self.CUSTOM_OP_INDEX)
        gap = 12 if compact else 18
        vertical = 8 if self._short else gap
        self._cards.setContentsMargins(gap, vertical, gap, vertical)
        self._cards.setSpacing(gap)
        for i in range(self._cards.count()):
            card = self._cards.itemAt(i).widget().layout()
            pad = 14 if compact else 22
            inset = 10 if self._short else pad
            card.setContentsMargins(pad, inset, pad, inset)
            spacing = 10 if i == 2 else 14
            if compact:
                spacing = 7 if self._short else 8
            card.setSpacing(spacing)

    def _edit_alignment(self):
        if self._multi_settings.methods:
            self._multi_settings.edit()
            return
        grid = self.combo_grid.currentIndex()
        method = self.combo_alignment.currentIndex()
        step = self.edit_grid_step.text()

        def restore():
            self.combo_grid.setCurrentIndex(grid)
            self.combo_alignment.setCurrentIndex(method)
            self.edit_grid_step.setText(step)

        self._alignment_dialog.edit(restore)

    def _edit_export_settings(self):
        fmt = self.combo_export_format.currentIndex()
        time = self.chk_export_time.isChecked()
        selected = self.chk_export_range.isChecked()

        def restore():
            self.combo_export_format.setCurrentIndex(fmt)
            self.chk_export_time.setChecked(time)
            self.chk_export_range.setChecked(selected)

        self._export_dialog.edit(restore)

    def _file_label(self, fd):
        """File display name: filepath.stem, falling back to filename."""
        fp = getattr(fd, "filepath", None)
        if fp is not None:
            return fp.stem
        name = getattr(fd, "filename", "") or getattr(fd, "short_name", "")
        return name.rsplit(".", 1)[0] if "." in name else name

    def _expand_input(self, widget):
        widget.setMinimumWidth(self.INPUT_WIDTH)
        widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def _on_file_changed(self, _index):
        fid = self.combo_file.currentData()
        if fid is None or fid == self.current_fid:
            return
        # Switching files discards the in-flight edit (one file at a time).
        for dialog in (self._alignment_dialog, self._multi_settings):
            if dialog.isVisible():
                dialog.reject()
        self.current_fid = fid
        self.fd = self._files.get(fid)
        self.new_channels = {}
        self._native_staged = {}
        self.removed_channels = set()
        self._edit_log = ChannelEditLog()
        self._populate_channels()

    def _populate_channels(self):
        """Refill source/A/B combos + delete list from the current fd, and
        reset the title and 新增 count. Called at construction and on every
        file switch."""
        self.variables.reset()
        self._multi_settings.configure({})
        self._unit_manual = False
        self._custom_draft = None
        self.edit_name2.clear()
        with QSignalBlocker(self.combo_op2):
            self.combo_op2.setCurrentIndex(0)
        chs = self.fd.get_signal_channels() if self.fd is not None else []
        title = self._file_label(self.fd) if self.fd is not None else ""
        self.setWindowTitle(f"通道编辑 - {title}" if title else "通道编辑")
        for combo in (self.combo_src, self.combo_a, self.combo_b):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(chs)
            combo.blockSignals(False)
            # Signals were blocked during refill, so the currentTextChanged →
            # setToolTip wiring did not fire; seed the hover tooltip for the
            # current selection so the full (possibly elided) channel name is
            # visible on hover even when the box width crops it.
            combo.setToolTip(combo.currentText())
        self.export_search.blockSignals(True)
        self.export_search.clear()
        self.export_search.blockSignals(False)
        self.btn_export_selected_only.blockSignals(True)
        self.btn_export_selected_only.setChecked(False)
        self.btn_export_selected_only.blockSignals(False)
        self.list_export.clear()
        for ch in chs:
            self._append_export_item(ch, checked=True)
        self._sync_export_format_ui()
        self._sync_edit_summary()
        self._alignment_inputs = {}
        self.combo_grid.setCurrentIndex(0)
        self.edit_grid_step.clear()
        self._sync_expr_row()

    def refresh_theme(self):
        self._paint_export_list_on_white(self.list_export)

    @staticmethod
    def _paint_export_list_on_white(list_widget):
        """Keep selected labels readable on the white export list.

        Cocoa uses ``QPalette.HighlightedText`` (white) for the current row.
        QSS ``::item:selected`` does not always override that, so a selected
        channel would vanish against ``#ffffff``.
        """
        ink = QColor(SURFACE_COLORS["SURFACE_BODY_TEXT"])
        wash = QColor(CONTROL_COLORS["CONTROL_ACCENT_WASH"])
        white = QColor(DIALOG_COLORS["DIALOG_CHANNEL_EDITOR_LIST_BG"])
        for widget in (list_widget, list_widget.viewport()):
            if widget is None:
                continue
            palette = widget.palette()
            palette.setColor(QPalette.Text, ink)
            palette.setColor(QPalette.WindowText, ink)
            palette.setColor(QPalette.Base, white)
            palette.setColor(QPalette.Window, white)
            palette.setColor(QPalette.HighlightedText, ink)
            palette.setColor(QPalette.Highlight, wash)
            widget.setPalette(palette)

    def _append_export_item(self, name, *, checked=True):
        it = QListWidgetItem(str(name))
        it.setToolTip(str(name))
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.list_export.addItem(it)

    def _iter_export_items(self, *, visible_only=False):
        for i in range(self.list_export.count()):
            item = self.list_export.item(i)
            if visible_only and item.isHidden():
                continue
            yield item

    def _apply_export_filters(self, *_):
        query = self.export_search.text().strip().lower()
        selected_only = self.btn_export_selected_only.isChecked()
        for item in self._iter_export_items():
            matches_text = (not query) or (query in item.text().lower())
            matches_selected = (
                (not selected_only) or item.checkState() == Qt.Checked
            )
            item.setHidden(not (matches_text and matches_selected))

    def _export_item_changed(self, item):
        if self.btn_export_selected_only.isChecked():
            item.setHidden(item.checkState() != Qt.Checked)
        self._sync_export_format_ui()

    def _export_check_all(self):
        with QSignalBlocker(self.list_export):
            for item in self._iter_export_items(visible_only=True):
                item.setCheckState(Qt.Checked)
        self._apply_export_filters()
        self._sync_export_format_ui()

    def _export_check_none(self):
        with QSignalBlocker(self.list_export):
            for item in self._iter_export_items(visible_only=True):
                item.setCheckState(Qt.Unchecked)
        self._apply_export_filters()
        self._sync_export_format_ui()

    def _export_check_invert(self):
        with QSignalBlocker(self.list_export):
            for item in self._iter_export_items(visible_only=True):
                item.setCheckState(
                    Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked
                )
        self._apply_export_filters()
        self._sync_export_format_ui()

    def _export_format(self) -> str:
        data = self.combo_export_format.currentData()
        return str(data or "excel")

    def _checked_export_channels(self):
        return [item.text() for item in self._iter_export_items() if item.checkState() == Qt.Checked]

    def _exports_independent_time(self, channels):
        native = self._is_native_file()
        return any(
            record is not None and (not native or record["axis_id"].startswith("shift:"))
            for record in (self._independent_record(name) for name in channels)
        )

    def _sync_export_format_ui(self, *_args):
        checked = self._checked_export_channels()
        total = self.list_export.count()
        self.file_count.setText(f"{total} 个通道")
        self.selection_count.setText(f"已选 {len(checked)} / {total}")
        self._sync_export_summary()
        fmt = self._export_format()
        tip = self.combo_export_format.currentData(Qt.ToolTipRole)
        self.combo_export_format.setToolTip(str(tip or ""))
        if fmt in ("wwt", "wwt_compact"):
            self.btn_export.setText("导出 WWT")
            # WWT always carries a Zeit record; keep the checkbox checked but
            # disabled so the Excel wording does not imply an optional column.
            self.chk_export_time.setChecked(True)
            self.chk_export_time.setEnabled(False)
            self.chk_export_time.setText("写入 Zeit 时基（必需）")
            self.chk_export_range.setToolTip(
                "可勾选：只导出选定时间范围（采样率与点数按原始数据保留）。"
            )
        else:
            self.btn_export.setText("导出 Excel")
            mandatory = self._exports_independent_time(checked)
            if mandatory:
                self.chk_export_time.setChecked(True)
            self.chk_export_time.setEnabled(not mandatory)
            self.chk_export_time.setText("包含时间列（必需）" if mandatory else "包含时间列")
            self.chk_export_range.setToolTip("")

    def _sync_export_summary(self):
        fmt = self.combo_export_format.currentText().split(" (")[0].replace("WinWert", "WWT")
        span = "选定范围" if self.chk_export_range.isChecked() else "全部时间"
        self.btn_export_settings.setText(f"{fmt} · {span}")

    def _on_export_clicked(self):
        if self.current_fid is None:
            return
        channels = self._checked_export_channels()
        if not channels:
            QMessageBox.information(self, "导出", "请先勾选要导出的通道。")
            return
        independent = self._exports_independent_time(channels)
        if self._is_native_file() and not independent:
            self._export_native_channels(channels)
            return
        staged = {name: self._native_staged.get(name, self.new_channels[name])
                  for name in channels if name in self.new_channels}
        if independent or staged:
            self.staged_export_requested.emit(
                self.current_fid, channels, self.chk_export_time.isChecked(),
                self.chk_export_range.isChecked(), self._export_format(), staged,
            )
            return
        self.export_requested.emit(
            self.current_fid, channels,
            self.chk_export_time.isChecked(),
            self.chk_export_range.isChecked(),
            self._export_format(),
        )

    def _sync_single_param_row(self, *_):
        """Retarget the single-op parameter row to the selected operation.

        ``参数`` alone is opaque: for 滑动平均 it means window length in
        samples (≥3, integer); for scale/offset it is the coefficient/bias;
        derivative / integral / abs ignore it.
        """
        op = self.combo_op.currentIndex()
        # (label, tooltip, enabled, default_or_None)
        specs = {
            0: ("参数", "计算信号随时间的变化率，无需设置参数。", False, None),
            1: ("参数", "对信号按时间积分，无需设置参数。", False, None),
            2: ("系数", "整体乘以该系数（换单位等）", True, 1.0),
            3: ("Y 偏移", "给每个样值加上该偏移（零点对齐）", True, 0.0),
            4: (
                "窗长",
                "滑动平均窗口的样点数（≥ 3，取整）。"
                "窗口越大越平滑、越钝；小于 3 时按 3 处理。",
                True,
                50.0,
            ),
            5: ("参数", "取每个样值的绝对值，无需设置参数。", False, None),
            6: ("偏移 (ms)", "正值向右移，负值向左移。1 ms = 0.001 s。", True, 0.0),
        }
        label, tip, enabled, default = specs.get(
            op, ("参数", "", False, None)
        )
        self.lbl_param.setText(label)
        self.lbl_param.setToolTip(tip)
        self.spin_p.setToolTip(tip)
        self.spin_p.setDecimals(6 if op == 6 else 2)
        self.spin_p.setEnabled(enabled)
        self.spin_p.setVisible(enabled)
        self.lbl_param.setVisible(enabled)
        self._param_hint.setText(tip)
        self._sync_name_preview()
        if enabled and default is not None:
            # Seed a sensible default when entering a param-using op so the
            # leftover 「1.0」 from construction is not mistaken for a window.
            self.spin_p.setValue(float(default))

    def _single_name(self):
        src = self.combo_src.currentText()
        return self._unique_name(f"{_SINGLE_PREFIXES[self.combo_op.currentIndex()]}{src}")

    def _sync_name_preview(self):
        src = self.combo_src.currentText()
        # A partially typed filter isn't a source. Don't resolve a native
        # output name on every keystroke while the user is searching.
        valid = self.fd is not None and src and self.combo_src.findText(src) >= 0
        self.generated_name.setText(self._single_name() if valid else "—")

    def _sync_edit_summary(self, name=""):
        added, removed = len(self.new_channels), len(self.removed_channels)
        self.lbl.setText(f"新增 {added}    删除 {removed}" + (f"    {name}" if name else ""))
        self._sync_name_preview()

    def _toggle_param_help(self, checked):
        """Open / close the pinnable, draggable single-op parameter help card."""
        if not checked:
            if self._param_help_popup is not None:
                self._param_help_popup.hide()
            return
        # Only one help card at a time — closing expression help if open.
        if self.btn_expr_help.isChecked():
            self.btn_expr_help.setChecked(False)
        if self._param_help_popup is None:
            self._param_help_popup = SingleParamHelpPopup(self)
            self._param_help_popup.closed.connect(
                lambda: self.btn_param_help.setChecked(False)
            )
        self._param_help_popup.show_beside(self.btn_param_help)

    def _unit_of(self, name):
        if name in self.new_channels:
            return self.new_channels[name][1]
        return self.fd.channel_units.get(name, "")

    def _warn_if_source_unavailable(self, name):
        """Reject a source the staged delete has already removed.

        The file itself is unchanged until the dialog is confirmed, so a
        column check alone still sees a channel marked for deletion.
        """
        if name in self.removed_channels and name not in self.new_channels:
            QMessageBox.warning(
                self,
                "无法创建",
                f"通道 {name} 已标记删除，请先创建派生通道，再删除源通道",
            )
            return True
        if not self._column_exists(name):
            QMessageBox.warning(self, "无法创建", "源通道不存在或参数越界")
            return True
        return False

    def _is_native_file(self) -> bool:
        return bool(self.fd is not None and getattr(self.fd, "is_native", False))

    def _stored_name(self, name) -> bool:
        """True only for a name that already belongs to the file, not a staged derive."""
        if self._is_native_file():
            return name in set(self.fd.get_signal_channels())
        return name in self.fd.data.columns or name in self.fd.channels or name in self.fd.logical_channels

    def _column_exists(self, name) -> bool:
        if name in self.new_channels:
            return True
        if name in self.removed_channels:
            return False
        if self._is_native_file():
            return name in set(self.fd.get_signal_channels())
        return name in self.fd.data.columns or name in self.fd.logical_channels

    def _drop_combo_names(self, names):
        drop = {str(name) for name in names}
        for combo in (self.combo_src, *self.variables.combos.values()):
            selected = combo.currentText()
            kept = [
                combo.itemText(index)
                for index in range(combo.count())
                if combo.itemText(index) not in drop
            ]
            if len(kept) == combo.count():
                continue
            combo.blockSignals(True)
            combo.clear()
            if kept:
                combo.addItems(kept)
            combo.setCurrentIndex(combo.findText(selected) if selected not in drop else -1)
            combo.blockSignals(False)
            combo.setToolTip(combo.currentText())

    def _create_single(self):
        src = self.combo_src.currentText()
        if self._warn_if_source_unavailable(src):
            return
        op = self.combo_op.currentIndex()
        if op < 0 or op >= len(_SINGLE_FNS):
            QMessageBox.warning(self, "无法创建", "不支持的运算类型")
            return
        p = self.spin_p.value()
        fn = _SINGLE_FNS[op]
        param = None
        if fn in {"scale", "offset"}:
            param = float(p)
        elif fn == "time_shift":
            param = p / 1000.0
        elif fn == "moving_avg":
            param = max(int(p), 3)
        name = self._single_name()
        try:
            options = {}
            if self._is_native_file():
                options = dict(axis="inherit", representation="physical",
                               source_revision=self.fd.native_store.revision)
            entry = make_single(name, self._unit_of(src), fn, src, param, **options)
            values = self._evaluate_entry(entry)
        except RecipeError as exc:
            QMessageBox.critical(self, "错误", _recipe_error_text(exc))
            return
        self._edit_log.record_derive(entry)
        self._register_new(name, values, entry.unit)

    def _sync_expr_row(self, *_):
        keys = self.variables.keys()
        op = self.combo_op2.currentIndex()
        custom = op == self.CUSTOM_OP_INDEX
        binary = op in (1, 2, 3)
        full = len(keys) == len(CHANNEL_VARIABLES)
        self.btn_add_channel.setEnabled(not binary and not full)
        self.btn_add_channel.setToolTip(
            "多路减、乘、除请使用自定义表达式" if binary else
            "已达 24 路上限" if full else "添加下一路输入通道"
        )
        self.variable_count.setText("仅限两路，可改用自定义" if binary else f"{len(keys)} / 24 路")
        with QSignalBlocker(self.combo_op2):
            for index in (1, 2, 3):
                self.combo_op2.model().item(index).setEnabled(len(keys) == 2)
            for index, dual, multi in ((0, "A + B", "求和"), (4, "max(A,B)", "最大值"),
                                       (5, "min(A,B)", "最小值")):
                self.combo_op2.setItemText(index, dual if len(keys) == 2 else multi)
        self.edit_expr.setReadOnly(not custom)
        self.lbl_expr_hint.setVisible(custom and not self._short)
        with QSignalBlocker(self.edit_expr):
            if custom:
                if self._custom_draft is not None:
                    self.edit_expr.setText(self._custom_draft)
            else:
                self.btn_expr_help.setChecked(False)
                if binary:
                    formula = ("A-B", "A*B", "A/B")[op - 1]
                else:
                    fn = (_DUAL_FNS + (None, "avg", "range", "norm"))[op]
                    formula = expand_multi_expression(fn, keys)
                self.edit_expr.setText(formula)
                self.edit_expr.setCursorPosition(0)
        previous = self.combo_op2
        for key in keys:
            combo = self.variables.combos[key]
            self.setTabOrder(previous, combo)
            previous = combo
            if key in self.variables.remove_buttons:
                previous = self.variables.remove_buttons[key]
                self.setTabOrder(combo, previous)
        self.setTabOrder(previous, self.btn_add_channel)
        self.setTabOrder(self.btn_add_channel, self.edit_expr)
        self._sync_cross_clock_options()

    def _expression_edited(self, text):
        if self.combo_op2.currentIndex() == self.CUSTOM_OP_INDEX:
            self._custom_draft = text
        self._sync_cross_clock_options()

    def _mark_unit_manual(self):
        self._unit_manual = True

    def _sync_unit(self):
        if self._unit_manual:
            return
        op = self.combo_op2.currentIndex()
        unit = ""
        if self.fd is not None and op != self.CUSTOM_OP_INDEX:
            units = [self._unit_of(c.currentText()) for c in self.variables.combos.values()]
            if len(set(units)) == 1:
                unit = units[0]
            elif op == 3:
                unit = "/".join(units)
        with QSignalBlocker(self.edit_unit2):
            self.edit_unit2.setText(unit)

    def _reset_output(self):
        self.edit_name2.clear()
        self._unit_manual = False
        self._sync_unit()

    def _toggle_expr_help(self, checked):
        """Open / close the pinnable, draggable expression help card."""
        self._hide_expression_tip()
        if not checked:
            if self._expr_help_popup is not None:
                self._expr_help_popup.hide()
            return
        # Only one help card at a time — closing parameter help if open.
        if self.btn_param_help.isChecked():
            self.btn_param_help.setChecked(False)
        if self._expr_help_popup is None:
            # Parented to the editor so the drawer's application modality does
            # not block it (Qt exempts a modal window's own child windows).
            self._expr_help_popup = ExpressionHelpPopup(self)
            self._expr_help_popup.closed.connect(
                lambda: self.btn_expr_help.setChecked(False)
            )
        self._expr_help_popup.show_beside(self.btn_expr_help)

    def hideEvent(self, event):
        for settings in (self._alignment_dialog, self._multi_settings, self._export_dialog):
            if not sip.isdeleted(settings) and settings.isVisible():
                settings.reject()
        self._invalidate_expression_check()
        # The cards are separate top-level windows; they must not outlive the
        # editor they document. hideEvent also fires while the editor is being
        # torn down, when a child popup's C++ side may already be gone —
        # hence the RuntimeError guard.
        for attr in ("_expr_help_popup", "_param_help_popup"):
            popup = getattr(self, attr, None)
            if popup is not None:
                try:
                    popup.hide()
                except RuntimeError:
                    setattr(self, attr, None)
        super().hideEvent(event)

    def _channel_signal(self, name):
        """Signal for a channel name, including ones staged in this session."""
        if self._is_native_file() or self._independent_record(name) is not None:
            from ...io.signal_access import read_logical_channel, read_signal
            from ...signal.numeric_precision import integers_exact_in_float64
            series = (read_logical_channel(self._native_staged[name])
                      if name in self._native_staged else read_signal(self.fd, name))
            if not integers_exact_in_float64(series.values):
                raise ExpressionError("整数样本不能精确表示为 float64，未启动试算")
            values = np.array(series.values, dtype=float, copy=True)
            if series.validity is not None:
                values[series.validity] = np.nan
            return values
        if name in self.new_channels:
            return np.asarray(self.new_channels[name][0], dtype=float)
        return self.fd.data[name].values.astype(float)

    def reject(self):
        self._invalidate_expression_check()
        self.new_channels.clear()
        self._native_staged.clear()
        self.removed_channels.clear()
        self._edit_log = ChannelEditLog()
        super().reject()

    def _unique_name(self, name):
        while self._column_exists(name):
            name += "_1"
        return name

    def _evaluate_native(self, entry):
        record = evaluate_native_channel(self.fd, entry, staged=self._native_staged,
                                         table_staged=self.new_channels)
        self._native_staged[entry.name] = record
        return record["values"]

    def _independent_record(self, name):
        if self.fd is None:
            return None
        if name in self.new_channels:
            return self._native_staged.get(name)
        return self.fd.logical_channels.get(name)

    def _evaluate_entry(self, entry):
        if (self._is_native_file() or entry.fn == "time_shift" or
                any(self._independent_record(name) is not None for name in entry.inputs())):
            return self._evaluate_native(entry)
        return evaluate_derive(entry, self.fd.time_array, self._channel_signal)

    def _staged_axis(self, name):
        if not self._is_native_file() or not name:
            return None
        record = self._native_staged.get(name) or self.fd.logical_channels.get(name)
        if record is not None:
            return record["axis_id"]
        return self.fd.native_store.channel(name).axis_id

    def _method_default(self, name):
        record = self._native_staged.get(name) or self.fd.logical_channels.get(name)
        if record is not None:
            return None, record["representation"]
        channel = self.fd.native_store.channel(name)
        if channel.support_status == "enum" or channel.conversion == "enum":
            return "zoh", "raw"
        kind = getattr(getattr(channel.physical, "dtype", None), "kind", None)
        if kind == "b":
            return "zoh", "physical"
        return ("linear" if kind == "f" else None), "physical"

    def _input_facts(self, name):
        record = self._independent_record(name)
        if record is not None or self._is_native_file():
            facts = (record["sampling"] if record is not None
                     else self.fd.native_store.axis(self._staged_axis(name)).sampling)
            hz, estimated = facts.fs_hz, facts.status == "estimated"
        else:
            source = getattr(self.fd, "_time_source", "")
            hz = getattr(self.fd, "fs", None) if source not in ("", "generated") else None
            estimated = getattr(self.fd, "sampling_estimate", None) is not None
        rate = "未知"
        if hz and np.isfinite(hz) and hz > 0:
            rate = ("约 " if estimated else "") + f"{hz:.5g} Hz"
        return " · ".join(filter(None, (self._unit_of(name), rate)))

    def _sync_cross_clock_options(self, *_):
        self._sync_unit()
        try:
            keys = channel_variables(self.edit_expr.text())
        except ExpressionError:
            keys = None
        bindings = {}
        details = {}
        selected = {}
        for key, combo in self.variables.combos.items():
            name = combo.currentText()
            if self.fd is None or not name or combo.findText(name) < 0:
                self.variables.describe(key, "", "请从列表中选择通道")
                continue
            facts = self._input_facts(name)
            selected[key] = name
            self.variables.describe(key, facts, f"{name}\n{self._file_label(self.fd)} · {facts}")
            if keys and key in keys:
                bindings[key] = name
                if self._is_native_file():
                    details[key] = (name, facts, *self._method_default(name))
        complete = keys is not None and len(keys) == len(bindings)
        if not complete:
            # Discard a detached binding now. A later row/channel generation
            # may have the same letter and name as the one just deleted.
            active = selected if keys is None else bindings
            self._multi_settings.discard_unbound(active)
            for key, (name, _) in self._alignment_inputs.items():
                if active.get(key) != name:
                    self._alignment_inputs[key] = (None, None)
                    if self.combo_grid.currentData() == key.lower():
                        self.combo_grid.setCurrentIndex(-1)
            self._alignment_controls.hide()
            self._invalidate_expression_check()
            return
        cross = len({self._staged_axis(name) for name in bindings.values()}) > 1
        multi = cross and any(k not in "AB" for k in keys)
        inputs = bindings if cross and not multi else {}
        # A formula may temporarily stop referencing C. Preserve the settings
        # for unchanged bindings when switching to/from the legacy A/B form.
        inherited = None
        if inputs != {k: name for k, (name, _) in self._alignment_inputs.items()}:
            target, step, carried = self._multi_settings.selections()
            if self._alignment_inputs:
                target = self.combo_grid.currentData()
                target = target.upper() if target in ("a", "b") else target
                step = self.edit_grid_step.text()
                # The legacy combo cannot display a partial method pair.
                # Keep the untouched method for a later switch to multi.
                methods = self.combo_alignment.currentData()
                carried = self._alignment_inputs.copy()
                if methods:
                    for key, method in zip("AB", methods):
                        carried[key] = (carried[key][0], method)
                inherited = (target, step, carried)
            self._alignment_inputs = {}
            for key, name in inputs.items():
                old, method = carried.get(key, (None, None))
                chosen = method if old == name and method else details[key][2]
                self._alignment_inputs[key] = (name, chosen)
            defaults = tuple(method for _, method in self._alignment_inputs.values())
            if not inputs or not carried:
                target, step = "fastest", ""
            elif target in carried:
                target = target.lower() if bindings.get(target) == carried[target][0] else None
            for i in range(1, self.combo_alignment.count()):
                pair = self.combo_alignment.itemData(i)
                enabled = all(details[k][3] != "raw" or method == "zoh"
                              for k, method in zip("AB", pair) if k in details)
                self.combo_alignment.model().item(i).setEnabled(enabled)
            index = next(
                (i for i in range(1, self.combo_alignment.count())
                 if self.combo_alignment.itemData(i) == defaults), 0,
            )
            self.combo_alignment.setCurrentIndex(index)
            self.combo_grid.setCurrentIndex(self.combo_grid.findData(target))
            self.edit_grid_step.setText(step)
        self._multi_settings.configure({k: details[k] for k in keys} if multi else {},
                                       inherited=inherited)
        self._alignment_controls.setVisible(cross)
        self._sync_fixed_step()

    def _sync_fixed_step(self, *_):
        if self._multi_settings.methods:
            summary = self._multi_settings.summary()
        else:
            fixed = self.combo_grid.currentData() == "fixed"
            grid = self.combo_grid.currentText() or "请重新选择计算栅格"
            if fixed and self.edit_grid_step.text().strip():
                grid = f"{grid} {self.edit_grid_step.text().strip()} s"
            method = self.combo_alignment.currentText() if self.combo_alignment.currentData() else "请选择对齐方法"
            summary = f"{grid} · {method.removeprefix('A、B ')}"
            self._alignment_dialog.ok.setEnabled(
                bool(self.combo_grid.currentData() and self.combo_alignment.currentData())
                and (not fixed or self._grid_step() is not None)
            )
            self.lbl_grid_step.setVisible(fixed)
            self.edit_grid_step.setVisible(fixed)
        self._alignment_controls.setText(summary)
        self._alignment_controls.setToolTip(f"计算栅格与对齐方法\n{summary}")
        self._invalidate_expression_check()

    def _grid_step(self):
        try:
            step = float(self.edit_grid_step.text())
        except ValueError:
            return None
        return step if np.isfinite(step) and step > 0 else None

    def _native_binary_options(self, a, b):
        axes = self._staged_axis(a), self._staged_axis(b)
        options = dict(representation="physical", source_revision=self.fd.native_store.revision)
        if None in axes or axes[0] == axes[1]:
            return dict(options, axis=axes[0] or axes[1], method="direct")
        methods = self.combo_alignment.currentData()
        if not methods:
            raise RecipeError("cross_clock_method")
        grid = self.combo_grid.currentData()
        if not grid:
            raise RecipeError("expression_error", "请重新选择计算栅格")
        step = None
        if grid == "fixed":
            step = self._grid_step()
            if step is None:
                raise RecipeError("cross_clock_step")
        reps = tuple(self._method_default(name)[1] for name in (a, b))
        return dict(options, cross_clock=CrossClockIntent(grid, methods, axes, step, reps))

    def _export_native_channels(self, channels):
        """Original-sample export. A shared-time sheet is not offered here."""
        from ...batch_output import NativeExportError, export_native_samples

        fmt = self._export_format()
        if fmt in ("wwt", "wwt_compact"):
            QMessageBox.information(
                self,
                "无法导出 WWT",
                "这条来源的通道各自保留时钟，不能写成一条 Zeit 表。"
                "请改用原始长表或同轴分组。",
            )
            return
        box = QMessageBox(self)
        box.setWindowTitle("原始采样导出")
        box.setText("选择原始采样的表格形状。不同时钟不会被补成一张测量横表。")
        long_button = box.addButton("长表", QMessageBox.AcceptRole)
        group_button = box.addButton("同轴分组", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is long_button:
            layout = "long"
        elif clicked is group_button:
            layout = "coaxial"
        else:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "导出原始采样", "", "CSV (*.csv);;Excel (*.xlsx)",
        )
        if not path:
            return
        try:
            result = export_native_samples(
                self.fd, path, layout=layout, channels=channels, staged=self._native_staged,
            )
        except NativeExportError as exc:
            QMessageBox.warning(self, "无法导出", str(exc))
            return
        QMessageBox.information(
            self, "导出完成",
            ("已写出所选逻辑通道：" if result.kind == "logical_samples" else "已写出原始采样：")
            + "、".join(item.name for item in result.paths),
        )

    def _register_new(self, name, values, unit):
        self.new_channels[name] = (values, unit)
        self._sync_edit_summary(name)
        for combo in (self.combo_src, *self.variables.combos.values()):
            with QSignalBlocker(combo):
                empty = not combo.currentText()
                combo.addItem(name)
                if empty:
                    combo.setCurrentIndex(-1)
        self._append_export_item(name, checked=True)
        self._apply_export_filters()
        self._sync_export_format_ui()

    def _create_expression(self, ch_a, ch_b):
        # A previous green check is presentation, not authority to register an
        # old array: FileData has no general data-content revision counter.
        self._start_expression_check(create=True)

    def _clear_expression_tip(self):
        self._expr_check_tip = None

    def _hide_expression_tip(self):
        if self._expr_check_tip is not None:
            if sip.isdeleted(self._expr_check_tip):
                self._expr_check_tip = None
            else:
                self._expr_check_tip.hide()

    def _show_expression_tip(self):
        if self._expr_check_message is None:
            return
        if self._expr_check_tip is None or sip.isdeleted(self._expr_check_tip):
            self._expr_check_tip = ExpressionCheckTip(self, self.btn_expr_check, self._expr_row)
            self._expr_check_tip.destroyed.connect(self._clear_expression_tip)
        self._expr_check_tip.show_message(*self._expr_check_message)

    def _set_expression_check_state(self, state, title="检查表达式", body=""):
        for widget in (self.edit_expr, self.btn_expr_check):
            widget.setProperty("checkState", state)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        self.btn_expr_check.setText({"busy": "…", "error": "!"}.get(state, "✓"))
        self.btn_expr_check.setEnabled(state != "busy")
        tip = f"{title}\n{body}" if body else title
        self.btn_expr_check.setToolTip(tip)
        self.btn_expr_check.setAccessibleName(title)
        self.edit_expr.setAccessibleDescription(tip)

    def _invalidate_expression_check(self, *_):
        self._expr_check_token += 1
        self._expr_check_runner.invalidate()
        self._expr_check_context = None
        self._expr_check_message = None
        self._set_pending_output(None)
        self._checked_grid = ""
        self._hide_expression_tip()
        self._set_expression_check_state("")
        self.btn_create_dual.setEnabled(True)

    def _set_pending_output(self, output):
        self._pending_output = output
        for control in (self.btn_ok, self.edit_name2, self.edit_unit2, self.btn_create_single):
            control.setEnabled(output is None)

    def _expression_context(self):
        fd = self.fd
        if fd is None:
            data_id = None
            revision = None
        elif self._is_native_file():
            data_id = id(fd.native_store)
            revision = fd.native_store.revision
        else:
            data_id = id(fd.data)
            revision = fd.time_axis_revision
        return (
            self.current_fid, id(fd) if fd is not None else None, data_id, revision,
            self.combo_op2.currentIndex(), self.edit_expr.text(),
            tuple((k, c.currentText(), id(self.new_channels.get(c.currentText())),
                   id(self._independent_record(c.currentText())))
                  for k, c in self.variables.combos.items()),
            self._multi_settings.context(),
            self.combo_grid.currentData(), self.combo_alignment.currentData(), self.edit_grid_step.text(),
        )

    def _check_expression(self):
        if self._expr_check_message is not None and self._expr_check_context == self._expression_context():
            if self._expr_check_tip is not None and not sip.isdeleted(self._expr_check_tip) and self._expr_check_tip.isVisible():
                self._hide_expression_tip()
            else:
                self._show_expression_tip()
            return
        self._start_expression_check(create=False)

    def _start_expression_check(self, *, create):
        if self._pending_output is not None:
            return
        self._invalidate_expression_check()
        self.btn_expr_help.setChecked(False)
        token = self._expr_check_token
        self._expr_check_context = self._expression_context()
        self._set_expression_check_state("busy", "正在检查表达式", "使用当前文件全量数据")
        self.btn_create_dual.setEnabled(False)
        expr = self.edit_expr.text().strip()
        try:
            if self.fd is None:
                raise ExpressionError("请先选择源文件")
            bindings = {}
            for key in channel_variables(expr):
                combo = self.variables.combos.get(key)
                if combo is None:
                    raise ExpressionError(f"缺少变量 {key}，请添加并选择通道或修改表达式")
                name = combo.currentText()
                if (not name or combo.findText(name) < 0
                        or not self._column_exists(name)):
                    raise ExpressionError(f"通道{key} 不存在，请从列表中选择")
                bindings[key] = name
            if self._is_native_file() and not bindings:
                raise ExpressionError("请引用至少一个输入通道以确定计算时间轴")
            op = self.combo_op2.currentIndex()
            shortcut = len(self.variables.combos) == 2 and 0 <= op < len(_DUAL_FNS)
            default_name = (f"{_DUAL_FNS[op]}_{bindings['A']}_{bindings['B']}"
                            if shortcut else self._auto_expr_name(expr))
            name = self._unique_name(self.edit_name2.text().strip() or default_name)
            unit = self.edit_unit2.text().strip()
            if any(k not in "AB" for k in bindings):
                alignment = (self._multi_settings.alignment()
                             if self._multi_settings.methods else {"mode": "direct"})
                entry = build_multi_entry(
                    self.fd, name, unit, expr, bindings, alignment,
                    staged=self._native_staged, table_staged=self.new_channels,
                )
                prepared = prepare_multi_inputs(
                    self.fd, entry, self._native_staged, table_staged=self.new_channels,
                    reserved_bytes=self._expr_check_runner.reserved_bytes,
                )
                if create:
                    self._set_pending_output((entry, prepared))
                self._checked_grid = (f"{prepared.grid_var} 的时钟" if prepared.grid_var
                                      else "固定步长" if alignment["mode"] == "cross_clock" else "同一时间轴")
                self._expr_check_runner.submit(
                    token, expr, prepared.time, prepared.channels, multi=True,
                    reserved_bytes=prepared.reserved_bytes,
                )
                return
            a, b = bindings.get("A"), bindings.get("B")
            options = self._native_binary_options(a, b) if self._is_native_file() else {}
            entry = (make_dual(name, unit, _DUAL_FNS[op], a, b, **options) if shortcut
                     else make_expression(name, unit, expr, a, b, **options))
            if create:
                self._set_pending_output((entry, None))
            dual = make_dual("预览", unit, entry.fn, "A", "B") if shortcut else None
            preserve_gaps = False
            self._checked_grid = "同一时间轴"
            if entry.cross_clock is not None:
                aligned, _revisions = prepare_native_cross_clock(self.fd, entry, self._native_staged)
                self._checked_grid = self.combo_grid.currentText()
                t = aligned.time
                channels = {"A": aligned.a, "B": aligned.b}
            else:
                t, channels, preserve_gaps = self._direct_expression_snapshot(entry, bindings)
        except RecipeError as exc:
            self._expression_check_finished(token, None, ExpressionError(_recipe_error_text(exc)))
            return
        except (ExpressionError, MemoryError) as exc:
            self._expression_check_finished(token, None, exc)
            return
        self._expr_check_runner.submit(token, expr, t, channels, dual=dual, preserve_gaps=preserve_gaps)

    def _direct_expression_snapshot(self, entry, bindings):
        if self._is_native_file() or any(
            self._independent_record(name) is not None for name in bindings.values()
        ):
            inputs, invalid = prepare_direct_inputs(
                self.fd, entry, self._native_staged, table_staged=self.new_channels,
            )
            first = next(iter(inputs.values()))
            if len(first.segments) > 1:
                raise RecipeError("known_gap")
            channels = {}
            for key, name in bindings.items():
                values = np.array(inputs[name].values, dtype=float, copy=True)
                values[invalid] = np.nan
                channels[key] = values
            return np.array(first.time, copy=True), channels, True
        t = np.array(self.fd.time_array, copy=True)
        channels = {}
        for key, name in bindings.items():
            try:
                channels[key] = np.array(self._channel_signal(name), copy=True)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ExpressionError(f"通道{key} 必须是数值信号") from exc
        return t, channels, False

    def _expression_check_finished(self, token, result, error):
        if token != self._expr_check_token:
            return
        if self._expr_check_context != self._expression_context():
            self._invalidate_expression_check()
            return
        pending = self._pending_output
        self._set_pending_output(None)
        if isinstance(error, RecipeError):
            error = ExpressionError(_recipe_error_text(error))
        if error is not None:
            if isinstance(error, ExpressionError):
                self._expr_check_message = ("检查未通过", str(error), "error")
                self.btn_create_dual.setEnabled(False)
            else:
                self._expr_check_message = ("检查未完成", "内存不足，请缩小数据规模后重试。" if isinstance(error, MemoryError)
                                            else "内部错误，请查看诊断日志后重试。", "")
                self.btn_create_dual.setEnabled(True)
            title, body, state = self._expr_check_message
            self._set_expression_check_state(state, title, body)
            self._show_expression_tip()
            if not isinstance(error, (ExpressionError, MemoryError)):
                sys.excepthook(type(error), error, error.__traceback__)
            if not isinstance(error, ExpressionError):
                self._expr_check_message = None  # the next click must retry
            return
        n = result.values.size
        if result.ok:
            title, state = "检查通过", "ok"
            keys = channel_variables(self.edit_expr.text())
            body = f"{'、'.join(keys) or '时间轴'} · {self._checked_grid} · {n:,} 点有效。"
            if np.all(result.values == result.values[0]):
                body += "结果为常量通道。"
        else:
            title, state = "检查发现无效点" if result.can_create else "检查未通过", "error"
            body = (f"{result.invalid_count:,} / {n:,} 点为 NaN/Inf，"
                    f"首个在第 {result.first_invalid_index + 1:,} 点，t = {result.first_invalid_time:.9g} s。")
            body += "仍可创建，曲线在无效点处断开。" if result.can_create else "结果全部无效，无法创建。"
        names = [self.variables.combos[k].currentText() for k in channel_variables(self.edit_expr.text())]
        if len(names) != len(set(names)):
            body += "多个变量绑定同一通道。"
        if len({self._unit_of(name) for name in names}) > 1:
            body += "输入单位不一致，请核对结果单位。"
        if result.input_invalid_counts:
            body += "输入无效点：" + "、".join(f"{key}={count:,}" for key, count in result.input_invalid_counts.items()) + "。"
        self._expr_check_message = (title, body, state)
        self._set_expression_check_state(state, title, body)
        self.btn_create_dual.setEnabled(result.can_create)
        self._show_expression_tip()
        if pending and result.can_create:
            entry, prepared = pending
            name = entry.name
            try:
                if prepared is None:
                    values = self._evaluate_entry(entry)
                else:
                    values = result.values
                    if prepared.independent:
                        self._native_staged[name] = multi_result_record(entry, prepared, values)
            except RecipeError as exc:
                self._expr_check_message = ("检查未通过", _recipe_error_text(exc), "error")
                title, body, state = self._expr_check_message
                self._set_expression_check_state(state, title, body)
                self.btn_create_dual.setEnabled(False)
                self._show_expression_tip()
                return
            self._edit_log.record_derive(entry)
            self._register_new(name, values, entry.unit)
            self._reset_output()

    @staticmethod
    def _auto_expr_name(expr):
        """``sqrt(A^2+B^2)`` → ``expr_sqrt_A_2_B_2`` (safe as a column name)."""
        cleaned = re.sub(r"[^0-9A-Za-z_]+", "_", normalize_expression(expr)).strip("_")
        return f"expr_{cleaned[:28]}" if cleaned else "expr"

    def _create_dual(self):
        ch_a = self.combo_a.currentText()
        ch_b = self.combo_b.currentText()
        op = self.combo_op2.currentIndex()
        if not self.btn_create_dual.isEnabled():
            return
        if op < 0 or op >= self.combo_op2.count():
            QMessageBox.warning(self, "无法创建", "不支持的运算类型")
            return
        if len(self.variables.combos) == 2 and op < len(_DUAL_FNS):
            if self._warn_if_source_unavailable(ch_a) or self._warn_if_source_unavailable(ch_b):
                return
        self._create_expression(ch_a, ch_b)

    def _remove(self):
        sel = [
            item.text()
            for item in self._iter_export_items()
            if item.checkState() == Qt.Checked
        ]
        if not sel:
            QMessageBox.information(self, "删除", "请先勾选要删除的通道。")
            return
        if QMessageBox.question(
            self, "确认", f"删除 {len(sel)} 通道?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        on_file = [name for name in sel if self._stored_name(name)]
        self._edit_log.record_remove(sel)
        self.removed_channels.update(on_file)
        for name in sel:
            self.new_channels.pop(name, None)
            self._native_staged.pop(name, None)
        remove = set(sel)
        for row in range(self.list_export.count() - 1, -1, -1):
            if self.list_export.item(row).text() in remove:
                self.list_export.takeItem(row)
        self._drop_combo_names(sel)
        self._sync_edit_summary()
        self._apply_export_filters()
        self._sync_export_format_ui()
        self._sync_cross_clock_options()
