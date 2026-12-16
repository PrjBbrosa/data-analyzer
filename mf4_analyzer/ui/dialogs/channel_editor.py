"""Channel editor dialog: create/rename/remove derived channels."""
import re
import sys

import numpy as np
from PyQt5 import sip

from PyQt5.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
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
from PyQt5.QtCore import QEvent, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPalette

from ...io.channel_edit_log import (
    REASON_TEXT,
    ChannelEditLog,
    evaluate_native_channel,
    prepare_native_cross_clock,
    read_derive_input,
)
from ...signal.channel_recipe import (
    CrossClockIntent,
    RecipeError,
    evaluate_derive,
    make_dual,
    make_expression,
    make_single,
)
from ...signal.expression import ExpressionError
from ...signal.expression import normalize as normalize_expression
from ...signal.expression import referenced_names as expression_names
from ...ui_kit.control_style import CONTROL_COLORS
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.widgets import SearchField
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from ..expression_help import (
    ExpressionHelpPopup,
    SingleParamHelpPopup,
    help_tooltip_text,
    param_help_tooltip_text,
)
from ..widgets.compact_spinbox import CompactDoubleSpinBox
from ..widgets.expression_check_tip import ExpressionCheckTip
from ._expression_check import ExpressionCheckRunner
from ...ui_kit.themes.active import DIALOG_COLORS, SURFACE_COLORS

# Hover text for the ? badge — same reference the pinnable help card renders,
# so the two can never drift apart (see ui/expression_help.py).
EXPR_TOOLTIP = help_tooltip_text()
PARAM_TOOLTIP = param_help_tooltip_text()
EXPR_HELP_HINT = "点 ? 打开可拖动的帮助卡片"
_SINGLE_FNS = ("derivative", "integral", "scale", "offset", "moving_avg", "abs", "time_shift")
_SINGLE_PREFIXES = ("d_dt_", "int_", "scaled_", "offset_", "mavg_", "abs_", "shifted_")
_DUAL_FNS = ("add", "sub", "mul", "div", "max", "min")


def _recipe_error_text(exc):
    if exc.code == "expression_error" and str(exc) not in {"", exc.code}:
        return str(exc)
    return REASON_TEXT.get(exc.code, str(exc))


class ChannelEditorDialog(QDialog):
    # Sizing for the narrow "方案 A" single-column layout. The panel target is
    # ~336px overall. ``INPUT_WIDTH`` is now a MINIMUM (floor) for input
    # controls, not a cap: inputs fill the row's available width so long
    # channel names stay visible and no blank gutter is left on the right (see
    # ``_narrow``). Tokens mirror style.qss (input radius 7 / button radius 8 /
    # primary #1769e0).
    # fid, channels, include_time, use_range, format ("excel" | "wwt")
    export_requested = pyqtSignal(str, list, bool, bool, str)
    staged_export_requested = pyqtSignal(str, list, bool, bool, str, object)
    INPUT_WIDTH = 178
    PANEL_WIDTH = 336
    # Last entry of the 双通道运算 op combo — free-form expression over A/B/t.
    CUSTOM_OP_INDEX = 6

    def __init__(self, parent, files, active_fid):
        super().__init__(parent)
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
        self._expr_create_pending = False
        self._expr_check_tip = None
        self._expr_check_runner = ExpressionCheckRunner(self)
        self._expr_check_runner.completed.connect(self._expression_check_finished)
        self.setMinimumWidth(self.PANEL_WIDTH)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- top file selector (stays put, does not scroll) ---
        file_bar = QWidget(self)
        file_bar.setObjectName("channelEditorFileBar")
        fb = QHBoxLayout(file_bar)
        fb.setContentsMargins(12, 10, 12, 8)
        fb.setSpacing(8)
        self._file_bar_layout = fb
        lbl_file = QLabel("文件")
        lbl_file.setMinimumWidth(34)
        fb.addWidget(lbl_file)
        self.combo_file = QComboBox()
        # Fill the file row: a Fixed-width label on the left, the combo
        # expanding to the right edge (no trailing stretch gutter).
        self.combo_file.setMinimumWidth(self.INPUT_WIDTH)
        self.combo_file.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for fid, fd in self._files.items():
            self.combo_file.addItem(self._file_label(fd), fid)
        if self.current_fid is not None:
            idx = self.combo_file.findData(self.current_fid)
            if idx >= 0:
                self.combo_file.setCurrentIndex(idx)
        self.combo_file.currentIndexChanged.connect(self._on_file_changed)
        fb.addWidget(self.combo_file, 1)
        root.addWidget(file_bar)

        # --- scrollable body (operations + delete) ---
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("channelEditorScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("channelEditorBody")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(12, 6, 12, 10)
        bl.setSpacing(14)

        # 单通道运算
        g = QGroupBox("单通道运算")
        gl = QGridLayout(g)
        gl.setVerticalSpacing(8)
        gl.setHorizontalSpacing(8)
        gl.addWidget(QLabel("源"), 0, 0)
        self.combo_src = SearchableComboBox()
        self._narrow(self.combo_src)
        self.combo_src.currentTextChanged.connect(self.combo_src.setToolTip)
        gl.addWidget(self.combo_src, 0, 1)
        gl.addWidget(QLabel("运算"), 1, 0)
        self.combo_op = QComboBox()
        self.combo_op.addItems([
            "d/dt", "∫dt", "× 系数", "数值偏移（Y）", "滑动平均", "|x| 绝对值", "时间平移（X）",
        ])
        self.combo_op.currentIndexChanged.connect(self._sync_single_param_row)
        self._narrow(self.combo_op)
        gl.addWidget(self.combo_op, 1, 1)
        self.lbl_param = QLabel("参数")
        gl.addWidget(self.lbl_param, 2, 0)
        # Spin + ? share ONE grid cell (same pattern as the 表达式 row) so the
        # other rows keep filling column 1 to the same right edge.
        self._param_row = QWidget()
        prl = QHBoxLayout(self._param_row)
        prl.setContentsMargins(0, 0, 0, 0)
        prl.setSpacing(6)
        self.spin_p = CompactDoubleSpinBox()
        self.spin_p.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.spin_p.setRange(-1e12, 1e12)
        self.spin_p.setValue(1)
        self.spin_p.setMinimumWidth(self.INPUT_WIDTH - 24)
        self.spin_p.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        prl.addWidget(self.spin_p, 1)
        self.btn_param_help = QToolButton()
        self.btn_param_help.setObjectName("channelExprHelp")
        self.btn_param_help.setText("?")
        self.btn_param_help.setCheckable(True)
        self.btn_param_help.setFixedSize(18, 18)
        self.btn_param_help.setFocusPolicy(Qt.NoFocus)
        self.btn_param_help.setCursor(Qt.PointingHandCursor)
        self.btn_param_help.setToolTip(f"{PARAM_TOOLTIP}\n\n{EXPR_HELP_HINT}")
        self.btn_param_help.toggled.connect(self._toggle_param_help)
        self._param_help_popup = None
        prl.addWidget(self.btn_param_help, 0, Qt.AlignVCenter)
        gl.addWidget(self._param_row, 2, 1)
        # Both forms create a derived channel; the group title already says
        # single vs dual sources — keep the action verb identical.
        btn = QPushButton("✚ 创建通道")
        btn.setObjectName("channelCreateBtn")
        btn.setProperty("role", "secondary")
        btn.setToolTip("用上方源与运算生成一条派生通道")
        btn.clicked.connect(self._create_single)
        self.btn_create_single = btn
        gl.addWidget(btn, 3, 1, Qt.AlignLeft)
        # Stretch the INPUT column (col 1) so controls fill to the right edge;
        # no ghost spacer column. The create button keeps Qt.AlignLeft so it
        # stays compact and left-anchored inside the now-stretched column.
        gl.setColumnStretch(1, 1)
        bl.addWidget(g)
        self._sync_single_param_row()

        # 双通道运算
        g2 = QGroupBox("双通道运算 (A ⊕ B)")
        gl2 = QGridLayout(g2)
        gl2.setVerticalSpacing(8)
        gl2.setHorizontalSpacing(8)
        gl2.addWidget(QLabel("通道A"), 0, 0)
        self.combo_a = SearchableComboBox()
        self._narrow(self.combo_a)
        self.combo_a.currentTextChanged.connect(self.combo_a.setToolTip)
        gl2.addWidget(self.combo_a, 0, 1)
        gl2.addWidget(QLabel("运算"), 1, 0)
        self.combo_op2 = QComboBox()
        self.combo_op2.addItems(
            ["A + B", "A - B", "A × B", "A ÷ B", "max(A,B)", "min(A,B)", "自定义表达式…"]
        )
        self.combo_op2.currentIndexChanged.connect(self._sync_expr_row)
        self._narrow(self.combo_op2)
        gl2.addWidget(self.combo_op2, 1, 1)
        gl2.addWidget(QLabel("通道B"), 2, 0)
        self.combo_b = SearchableComboBox()
        self._narrow(self.combo_b)
        self.combo_b.currentTextChanged.connect(self.combo_b.setToolTip)
        gl2.addWidget(self.combo_b, 2, 1)
        # 自定义表达式行 — only shown for the 自定义 op; A / B / t bind to the
        # two combos above and the file's time base.
        self.lbl_expr = QLabel("表达式")
        gl2.addWidget(self.lbl_expr, 3, 0)
        # The input and its ? badge share ONE grid cell (a nested HBox) so the
        # other rows keep filling column 1 to the same right edge — adding a
        # third grid column would indent every combo above by the badge width.
        self._expr_row = QWidget()
        erl = QHBoxLayout(self._expr_row)
        erl.setContentsMargins(0, 0, 0, 0)
        erl.setSpacing(6)
        self.edit_expr = QLineEdit()
        self.edit_expr.setObjectName("channelExprEdit")
        self.edit_expr.setPlaceholderText("例: sqrt(A^2 + B^2) * 0.5")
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
        # Hover shows the reference; clicking pins it as a draggable card so
        # the user can keep reading while typing the formula.
        self.btn_expr_help = QToolButton()
        self.btn_expr_help.setObjectName("channelExprHelp")
        self.btn_expr_help.setText("?")
        self.btn_expr_help.setCheckable(True)
        self.btn_expr_help.setFixedSize(18, 18)
        self.btn_expr_help.setFocusPolicy(Qt.NoFocus)
        self.btn_expr_help.setCursor(Qt.PointingHandCursor)
        self.btn_expr_help.setToolTip(f"{EXPR_TOOLTIP}\n\n{EXPR_HELP_HINT}")
        self.btn_expr_help.toggled.connect(self._toggle_expr_help)
        self._expr_help_popup = None
        # AlignVCenter: without it the 18px glyph rides the row's top edge and
        # reads as misaligned against the taller input next to it.
        erl.addWidget(self.btn_expr_help, 0, Qt.AlignVCenter)
        gl2.addWidget(self._expr_row, 3, 1)
        self.lbl_expr_hint = QLabel(
            "A=通道A · B=通道B · t=时间 · ^ 为幂 · 点 ? 看全部"
        )
        self.lbl_expr_hint.setObjectName("channelExprHint")
        self.lbl_expr_hint.setWordWrap(True)
        self.lbl_expr_hint.setToolTip(EXPR_TOOLTIP)
        gl2.addWidget(self.lbl_expr_hint, 4, 0, 1, 2)
        self._alignment_controls = QWidget()
        alignment = QGridLayout(self._alignment_controls)
        alignment.setContentsMargins(0, 0, 0, 0)
        self.combo_grid = QComboBox()
        self.combo_grid.setAccessibleName("计算栅格")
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
        alignment.setColumnStretch(1, 1)
        gl2.addWidget(self._alignment_controls, 5, 0, 1, 2)
        self._alignment_inputs = ()
        self.combo_grid.currentIndexChanged.connect(self._sync_fixed_step)
        self.combo_alignment.currentIndexChanged.connect(self._invalidate_expression_check)
        self.edit_grid_step.textChanged.connect(self._invalidate_expression_check)
        self.combo_a.currentTextChanged.connect(self._sync_cross_clock_options)
        self.combo_b.currentTextChanged.connect(self._sync_cross_clock_options)
        self.edit_expr.textChanged.connect(self._sync_cross_clock_options)
        gl2.addWidget(QLabel("名称"), 6, 0)
        self.edit_name2 = QLineEdit()
        self.edit_name2.setPlaceholderText("留空自动生成")
        self._narrow(self.edit_name2)
        gl2.addWidget(self.edit_name2, 6, 1)
        btn2 = QPushButton("✚ 创建通道")
        btn2.setObjectName("channelCreateBtn")
        btn2.setProperty("role", "secondary")
        btn2.setToolTip("用通道 A / B 与运算生成一条派生通道")
        btn2.clicked.connect(self._create_dual)
        self.btn_create_dual = btn2
        gl2.addWidget(btn2, 7, 1, Qt.AlignLeft)
        self._sync_expr_row()
        # Stretch the INPUT column (col 1) so controls fill to the right edge;
        # no ghost spacer column. The create button keeps Qt.AlignLeft.
        gl2.setColumnStretch(1, 1)
        bl.addWidget(g2)

        # 导出 / 删除：同一勾选列表；底部左导出、右删除
        # Toolbar mirrors the left channel pane: search + 全选/全不/已选, plus
        # 反选 which export pickers commonly need when lists are long.
        gx = QGroupBox("导出 / 删除")
        gxl = QVBoxLayout(gx)
        gxl.setSpacing(6)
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
        self.btn_export_selected_only = QPushButton("已选")
        for btn, handler in (
            (self.btn_export_all, self._export_check_all),
            (self.btn_export_none, self._export_check_none),
            (self.btn_export_invert, self._export_check_invert),
        ):
            btn.setMaximumWidth(48)
            btn.setProperty("role", "quiet")
            btn.clicked.connect(handler)
            export_tools.addWidget(btn)
        self.btn_export_selected_only.setMaximumWidth(48)
        self.btn_export_selected_only.setProperty("role", "quiet")
        self.btn_export_selected_only.setCheckable(True)
        self.btn_export_selected_only.toggled.connect(self._apply_export_filters)
        export_tools.addWidget(self.btn_export_selected_only)
        export_tools.addStretch(1)
        gxl.addLayout(export_tools)
        self.list_export = QListWidget()
        self.list_export.setObjectName("channelExportList")
        self.list_export.setMinimumHeight(108)
        self.list_export.setMaximumHeight(140)
        self.refresh_theme()
        gxl.addWidget(self.list_export)
        # 兼容旧引用（对齐测试等）：删除与导出共用勾选列表
        self.list_rm = self.list_export
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(8)
        lbl_fmt = QLabel("格式")
        lbl_fmt.setMinimumWidth(34)
        fmt_row.addWidget(lbl_fmt)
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
        fmt_row.addWidget(self.combo_export_format, 1)
        gxl.addLayout(fmt_row)
        self.chk_export_time = QCheckBox("包含时间列")
        self.chk_export_time.setChecked(True)
        self.chk_export_range = QCheckBox("仅导出选定时间范围")
        gxl.addWidget(self.chk_export_time)
        gxl.addWidget(self.chk_export_range)
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        self.btn_export = QPushButton("导出 Excel")
        self.btn_export.setObjectName("channelCreateBtn")
        self.btn_export.setProperty("role", "secondary")
        self.btn_export.clicked.connect(self._on_export_clicked)
        self.list_export.itemChanged.connect(self._sync_export_format_ui)
        action_row.addWidget(self.btn_export, 0, Qt.AlignLeft)
        action_row.addStretch(1)
        self.btn_delete = QPushButton("🗑 删除选中通道")
        self.btn_delete.setObjectName("channelDeleteBtn")
        self.btn_delete.setProperty("role", "danger")
        self.btn_delete.clicked.connect(self._remove)
        action_row.addWidget(self.btn_delete, 0, Qt.AlignRight)
        gxl.addLayout(action_row)
        self._sync_export_format_ui()
        bl.addWidget(gx)
        bl.addStretch(1)

        self._scroll.setWidget(body)
        root.addWidget(self._scroll, 1)

        # --- footer (stays put): count + 取消/确定 ---
        footer = QWidget(self)
        footer.setObjectName("channelEditorFooter")
        ft = QHBoxLayout(footer)
        ft.setContentsMargins(12, 8, 12, 10)
        ft.setSpacing(10)
        self.lbl = QLabel("新增: 0")
        self.lbl.setObjectName("channelEditorCount")
        ft.addWidget(self.lbl)
        ft.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        ft.addWidget(self.btn_cancel)
        self.btn_ok = QPushButton("确定")
        self.btn_ok.setProperty("role", "primary")
        self.btn_ok.clicked.connect(self.accept)
        ft.addWidget(self.btn_ok)
        root.addWidget(footer)

        self.edit_expr.installEventFilter(self)
        self.btn_expr_check.installEventFilter(self)
        self.export_search.installEventFilter(self)
        set_unique_default_button(self.btn_ok, self)

        self._populate_channels()
        QTimer.singleShot(0, self._sync_file_bar_right_edge)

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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._sync_file_bar_right_edge)

    def _sync_file_bar_right_edge(self):
        if not hasattr(self, "_file_bar_layout"):
            return
        if not hasattr(self, "combo_src") or self.combo_src.width() <= 0:
            return
        target = self.combo_src.mapTo(self, self.combo_src.rect().topLeft()).x()
        target += self.combo_src.width()
        current = self.combo_file.mapTo(self, self.combo_file.rect().topLeft()).x()
        current += self.combo_file.width()
        delta = current - target
        if abs(delta) <= 1:
            return
        left, top, right, bottom = self._file_bar_layout.getContentsMargins()
        self._file_bar_layout.setContentsMargins(
            left,
            top,
            max(0, right + delta),
            bottom,
        )
        self._file_bar_layout.activate()
        if self.layout() is not None:
            self.layout().activate()

    def _file_label(self, fd):
        """File display name: filepath.stem, falling back to filename."""
        fp = getattr(fd, "filepath", None)
        if fp is not None:
            return fp.stem
        name = getattr(fd, "filename", "") or getattr(fd, "short_name", "")
        return name.rsplit(".", 1)[0] if "." in name else name

    def _narrow(self, widget):
        """Let an input control FILL its row's available width.

        Previously this capped controls at ``INPUT_WIDTH`` (178px), which
        left a wide blank gutter on the right and truncated long channel
        names. The semantics are now "fill, with a sane floor": horizontal
        ``Expanding`` so the control grows into the row's slack, plus a
        ``setMinimumWidth`` floor so the control does not collapse when the
        panel is dragged narrow. Vertical policy stays ``Fixed``."""
        widget.setMinimumWidth(self.INPUT_WIDTH)
        widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def _on_file_changed(self, _index):
        fid = self.combo_file.currentData()
        if fid is None or fid == self.current_fid:
            return
        # Switching files discards the in-flight edit (one file at a time).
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
        self.lbl.setText("新增: 0")
        self._alignment_inputs = ()
        self.combo_grid.setCurrentIndex(0)
        self.edit_grid_step.clear()
        self._sync_cross_clock_options()
        self._invalidate_expression_check()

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
            mandatory = self._exports_independent_time(self._checked_export_channels())
            if mandatory:
                self.chk_export_time.setChecked(True)
            self.chk_export_time.setEnabled(not mandatory)
            self.chk_export_time.setText("包含时间列（必需）" if mandatory else "包含时间列")
            self.chk_export_range.setToolTip("")

    def _on_export_clicked(self):
        if self.current_fid is None:
            return
        channels = self._checked_export_channels()
        if not channels:
            QMessageBox.information(self, "导出", "请先勾选要导出的通道。")
            return
        if self._exports_independent_time(channels):
            staged = {name: self._native_staged.get(name, self.new_channels[name])
                      for name in channels if name in self.new_channels}
            self.staged_export_requested.emit(
                self.current_fid, channels, self.chk_export_time.isChecked(),
                self.chk_export_range.isChecked(), self._export_format(), staged,
            )
            return
        if self._is_native_file():
            self._export_native_channels(channels)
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
            0: ("参数", "导数不使用参数", False, None),
            1: ("参数", "积分不使用参数", False, None),
            2: ("系数", "整体乘以该系数（换单位等）", True, 1.0),
            3: ("Y 偏移", "给每个样值加上该偏移（零点对齐）", True, 0.0),
            4: (
                "窗长",
                "滑动平均窗口的样点数（≥ 3，取整）。"
                "窗口越大越平滑、越钝；小于 3 时按 3 处理。",
                True,
                50.0,
            ),
            5: ("参数", "绝对值不使用参数", False, None),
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
        if enabled and default is not None:
            # Seed a sensible default when entering a param-using op so the
            # leftover 「1.0」 from construction is not mistaken for a window.
            self.spin_p.setValue(float(default))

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
        self._param_help_popup.show_beside(self.spin_p)

    def _unit_of(self, name):
        if name in self.new_channels:
            return self.new_channels[name][1]
        return self.fd.channel_units.get(name, "")

    def _warn_if_source_unavailable(self, name):
        """Reject a source the staged delete has already removed.

        The file itself is unchanged until the dialog is confirmed, so a
        column check alone still sees a channel marked for deletion.
        """
        if name in self.removed_channels:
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
        if self._is_native_file():
            return name in set(self.fd.get_signal_channels())
        return name in self.fd.data.columns or name in self.fd.logical_channels

    def _drop_combo_names(self, names):
        drop = {str(name) for name in names}
        for combo in (self.combo_src, self.combo_a, self.combo_b):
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
        name = self._unique_name(f"{_SINGLE_PREFIXES[op]}{src}")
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
        """Show the 表达式 row only for the 自定义 operation."""
        custom = self.combo_op2.currentIndex() == self.CUSTOM_OP_INDEX
        for w in (self.lbl_expr, self._expr_row, self.edit_expr,
                  self.btn_expr_check, self.btn_expr_help, self.lbl_expr_hint):
            w.setVisible(custom)
        self._sync_cross_clock_options()
        if not custom:
            # Leaving 自定义 takes the help card with it.
            self.btn_expr_help.setChecked(False)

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
        self._expr_help_popup.show_beside(self.edit_expr)

    def hideEvent(self, event):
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
        return self._native_staged.get(name) or self.fd.logical_channels.get(name)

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
        if channel.support_status == "enum":
            return "zoh", "raw"
        kind = getattr(getattr(channel.physical, "dtype", None), "kind", None)
        if kind == "b":
            return "zoh", "physical"
        return ("linear" if kind == "f" else None), "physical"

    def _sync_cross_clock_options(self, *_):
        inputs = ()
        if self._is_native_file():
            a, b = self.combo_a.currentText(), self.combo_b.currentText()
            if (
                a != b
                and self.combo_a.findText(a) >= 0 and self.combo_b.findText(b) >= 0
                and self._staged_axis(a) != self._staged_axis(b)
            ):
                inputs = (a, b)
        if inputs != self._alignment_inputs:
            self._alignment_inputs = inputs
            defaults = tuple(self._method_default(name)[0] for name in inputs)
            index = next(
                (i for i in range(1, self.combo_alignment.count())
                 if self.combo_alignment.itemData(i) == defaults), 0,
            )
            self.combo_alignment.setCurrentIndex(index)
        show = bool(inputs)
        if show and self.combo_op2.currentIndex() == self.CUSTOM_OP_INDEX:
            try:
                used = {name.lower() for name in expression_names(self.edit_expr.text())}
            except ExpressionError:
                used = set()
            show = {"a", "b"} <= used
        self._alignment_controls.setVisible(show)
        self._sync_fixed_step()

    def _sync_fixed_step(self, *_):
        fixed = self.combo_grid.currentData() == "fixed"
        self.lbl_grid_step.setVisible(fixed)
        self.edit_grid_step.setVisible(fixed)
        self._invalidate_expression_check()

    def _native_binary_options(self, a, b):
        axes = self._staged_axis(a), self._staged_axis(b)
        options = dict(representation="physical", source_revision=self.fd.native_store.revision)
        if None in axes or axes[0] == axes[1]:
            return dict(options, axis=axes[0] or axes[1], method="direct")
        methods = self.combo_alignment.currentData()
        if not methods:
            raise RecipeError("cross_clock_method")
        grid = self.combo_grid.currentData()
        step = None
        if grid == "fixed":
            try:
                step = float(self.edit_grid_step.text())
            except ValueError as exc:
                raise RecipeError("cross_clock_step") from exc
            if not np.isfinite(step) or step <= 0:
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
        self.lbl.setText(f"新增: {len(self.new_channels)} ({name})")
        self.combo_src.addItem(name)
        self.combo_a.addItem(name)
        self.combo_b.addItem(name)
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
        self._expr_create_pending = False
        self._hide_expression_tip()
        self._set_expression_check_state("")
        self.btn_create_dual.setEnabled(True)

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
            self.edit_expr.text(), self.combo_a.currentText(), self.combo_b.currentText(),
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
        self._invalidate_expression_check()
        self.btn_expr_help.setChecked(False)
        token = self._expr_check_token
        self._expr_check_context = self._expression_context()
        self._expr_create_pending = create
        self._set_expression_check_state("busy", "正在检查表达式", "使用当前文件全量数据")
        self.btn_create_dual.setEnabled(False)
        expr = self.edit_expr.text().strip()
        try:
            used = {name.lower() for name in expression_names(expr)}
            if self.fd is None:
                raise ExpressionError("请先选择源文件")
            a = self.combo_a.currentText() if "a" in used else None
            b = self.combo_b.currentText() if "b" in used else None
            for key, name in (("A", a), ("B", b)):
                if key.lower() in used and (
                    name in self.removed_channels or not self._column_exists(name)
                ):
                    raise ExpressionError(f"通道{key} 不存在")
            # Workers only see owned snapshots, never a live dataframe or
            # staged array that can disappear on a file change.
            if self._is_native_file():
                options = self._native_binary_options(a, b)
                if options.get("cross_clock") is not None:
                    entry = make_expression("预览", "", expr, a, b, **options)
                    aligned, _revisions = prepare_native_cross_clock(self.fd, entry, self._native_staged)
                    self._expr_check_runner.submit(
                        token, expr, aligned.time, {"A": aligned.a, "B": aligned.b},
                    )
                    return
                from ...io.signal_access import read_logical_channel, read_signal
                name = a or b or self.combo_a.currentText() or self.combo_b.currentText()
                series = (read_logical_channel(self._native_staged[name])
                          if name in self._native_staged else read_signal(self.fd, name))
                if len(series.segments) > 1:
                    raise ExpressionError("已知缺口不能跨接。请选择段后再计算")
                t = np.array(series.time, copy=True)
            elif any(self._independent_record(name) is not None for name in (a, b)):
                inputs = [read_derive_input(self.fd, name, staged=self._native_staged,
                                           table_staged=self.new_channels)
                          for name in (a, b) if name is not None]
                first = inputs[0]
                if any(not np.array_equal(first.time, item.time) for item in inputs[1:]):
                    raise RecipeError("independent_clock")
                if len(first.segments) > 1:
                    raise RecipeError("known_gap")
                t = np.array(first.time, copy=True)
            else:
                t = np.array(self.fd.time_array, copy=True)
            channels = {}
            for key, name in (("A", a), ("B", b)):
                if name is None:
                    continue
                try:
                    raw = self._channel_signal(name)
                    channels[key] = np.array(raw, copy=True)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ExpressionError(f"通道{key} 必须是数值信号") from exc
        except RecipeError as exc:
            self._expression_check_finished(token, None, ExpressionError(_recipe_error_text(exc)))
            return
        except (ExpressionError, MemoryError) as exc:
            self._expression_check_finished(token, None, exc)
            return
        self._expr_check_runner.submit(token, expr, t, channels)

    def _expression_check_finished(self, token, result, error):
        if token != self._expr_check_token:
            return
        if self._expr_check_context != self._expression_context():
            self._invalidate_expression_check()
            return
        create, self._expr_create_pending = self._expr_create_pending, False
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
            body = f"当前文件全量试算，{n:,} / {n:,} 点有效。"
            if np.all(result.values == result.values[0]):
                body += "结果为常量通道。"
            used = {name.lower() for name in expression_names(self.edit_expr.text())}
            if {"a", "b"} <= used and self.combo_a.currentText() == self.combo_b.currentText():
                body += "A、B 绑定同一通道。"
        else:
            title, state = "检查发现无效点" if result.can_create else "检查未通过", "error"
            body = (f"{result.invalid_count:,} / {n:,} 点为 NaN/Inf，"
                    f"首个在第 {result.first_invalid_index + 1:,} 点，t = {result.first_invalid_time:.9g} s。")
            body += "仍可创建，曲线在无效点处断开。" if result.can_create else "结果全部无效，无法创建。"
        if result.input_invalid_counts:
            body += "输入无效点：" + "、".join(f"{key}={count:,}" for key, count in result.input_invalid_counts.items()) + "。"
        self._expr_check_message = (title, body, state)
        self._set_expression_check_state(state, title, body)
        self.btn_create_dual.setEnabled(result.can_create)
        self._show_expression_tip()
        if create and result.can_create:
            expr = self.edit_expr.text().strip()
            used = {item.lower() for item in expression_names(expr)}
            name = self._unique_name(
                self.edit_name2.text().strip() or self._auto_expr_name(expr)
            )
            try:
                left = self.combo_a.currentText() if "a" in used else None
                right = self.combo_b.currentText() if "b" in used else None
                if self._is_native_file():
                    entry = make_expression(
                        name, "", expr, left, right,
                        **self._native_binary_options(left, right),
                    )
                else:
                    entry = make_expression(name, "", expr, left, right)
                values = self._evaluate_entry(entry)
            except RecipeError as exc:
                self._expr_check_message = ("检查未通过", _recipe_error_text(exc), "error")
                title, body, state = self._expr_check_message
                self._set_expression_check_state(state, title, body)
                self.btn_create_dual.setEnabled(False)
                self._show_expression_tip()
                return
            self._edit_log.record_derive(entry)
            self._register_new(name, values, "")
            self.edit_name2.clear()

    @staticmethod
    def _auto_expr_name(expr):
        """``sqrt(A^2+B^2)`` → ``expr_sqrt_A_2_B_2`` (safe as a column name)."""
        cleaned = re.sub(r"[^0-9A-Za-z_]+", "_", normalize_expression(expr)).strip("_")
        return f"expr_{cleaned[:28]}" if cleaned else "expr"

    def _create_dual(self):
        ch_a = self.combo_a.currentText()
        ch_b = self.combo_b.currentText()
        op = self.combo_op2.currentIndex()
        if op == self.CUSTOM_OP_INDEX:
            self._create_expression(ch_a, ch_b)
            return
        if self._warn_if_source_unavailable(ch_a) or self._warn_if_source_unavailable(ch_b):
            return
        if op < 0 or op >= len(_DUAL_FNS):
            QMessageBox.warning(self, "无法创建", "不支持的运算类型")
            return
        name = self.edit_name2.text().strip() or f"{_DUAL_FNS[op]}_{ch_a}_{ch_b}"
        name = self._unique_name(name)
        unit_a = self._unit_of(ch_a)
        unit_b = self._unit_of(ch_b)
        if unit_a == unit_b:
            unit = unit_a
        elif op == 3:
            unit = f"{unit_a}/{unit_b}"
        else:
            unit = ""
        try:
            if self._is_native_file():
                entry = make_dual(
                    name, unit, _DUAL_FNS[op], ch_a, ch_b,
                    **self._native_binary_options(ch_a, ch_b),
                )
            else:
                entry = make_dual(name, unit, _DUAL_FNS[op], ch_a, ch_b)
            values = self._evaluate_entry(entry)
        except RecipeError as exc:
            QMessageBox.critical(self, "错误", _recipe_error_text(exc))
            return
        self._edit_log.record_derive(entry)
        self._register_new(name, values, unit)
        self.edit_name2.clear()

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
        self.lbl.setText(f"新增: {len(self.new_channels)}")
        self._drop_combo_names(sel)
        self._apply_export_filters()
        self._sync_export_format_ui()
        self._sync_cross_clock_options()
