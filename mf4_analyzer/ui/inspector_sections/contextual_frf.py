"""Inspector controls for one directional SISO FRF analysis."""
from __future__ import annotations

from collections.abc import Mapping

from PyQt5.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...analysis_presets import get_builtin_preset, list_builtin_presets
from ...signal.analysis_defaults import (
    ANALYSIS_WINDOW_CANDIDATES,
    DEFAULT_COHERENCE_THRESHOLD,
)
from ...ui_kit.control_style import CONTROL_HEIGHTS
from ...ui_kit.icons import Icons
from ...ui_kit.motion import POLICY_LIGHT
from ..widgets.pill_switch import PillSwitch
from ...ui_kit.widgets.segmented_choice import SegmentedChoice
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from ._helpers import (
    CUSTOM_PRESET_SLOTS,
    _LONG_FIELD_MAX_WIDTH,
    _SHORT_FIELD_MAX_WIDTH,
    _configure_form,
    _enforce_label_widths,
    _fit_field,
    _make_analysis_header,
    _make_group_header,
    _no_buttons,
)
from ._effective_facts import (  # noqa: F401  — re-exported below
    format_effective_facts,
    normalize_effective_warnings,
)
from .presets import PresetBar


_FACTS_PLACEHOLDER = "尚无计算结果；点击『计算频响』后在此显示实际参数。"
_FACTS_STALE_PREFIX = "（已过期）参数已改动，以下为上一次计算的结果"
_PRESERVE_CANDIDATE_SELECTION = object()


_SISO_BADGE_TOOLTIP = "单输入单输出：一个输入、一个输出，估计 H1/H2 与相干性"
_SISO_BADGE_MULTI_TOOLTIP = (
    "逐对 SISO：{count} 个输出各自与同一输入单独估计 H1/H2 与相干性，"
    "结果叠加显示；不做多输入辨识，也不对多个响应求平均"
)
_FRF_TOOLTIPS = {
    "input": "系统激励输入 x(t)。输入与输出必须来自同一逻辑来源，并共享真实时间轴。",
    "output": "系统响应输出 y(t)。FRF 表示输出相对输入的传递特性。",
    "swap": "交换系统激励输入 x(t) 与响应输出 y(t)；会改变 H(f) 的传递方向。",
    "swap_multi": "多个输出时不能交换输入/输出；请先只保留一个输出。",
    "outputs": "选择多个响应输出；与输入来自同一逻辑来源，按勾选顺序排列与配色。",
    "window": "窗函数控制频谱泄漏与主瓣宽度；它不改变数据本身的物理频率分辨率。",
    "segment": "段越长，频率分辨率越细；同一时长内可用于平均的完整段数通常越少。",
    "overlap": "提高相邻段重叠会增加分段密度和计算量，不等于增加同等数量的独立信息。",
    "nfft_mode": "自动按段长选择 NFFT；手动 NFFT 不得小于段长。",
    "nfft": "零填充只加密频率采样点，不提高由段长决定的物理频率分辨率。",
    "magnitude": "dB 显示传递比的 20 log10(|H|)；线性显示传递比本身，不使用绝对 dB reference。",
    "frequency": "对数轴只在显示层隐藏 DC；不会删除原始 FRF 结果或导出数据。",
    "phase_unwrapped": "展开只移除 ±360° 跳变；真实系统延迟仍完整保留在相位斜率中。",
    "phase_wrapped": "将相位限制在 ±180°；真实系统延迟仍完整保留，未做任何补偿。",
    "delay": "纯延迟会形成随频率下降的线性相位项。相位展开只处理 360° 跳变，不移除该延迟。",
    "coherence": "低于此值只会触发可信度提示/淡化；不会删除数据或改变 FRF 计算。",
    "fade": "仅淡化低相干点的显示，不删除数据，也不会重新计算频响。",
    "compute": "按当前 pane 的输入、输出、时间范围和参数计算频响；不足两个完整段时会阻断。",
    "view_time": "在时域中复用或新建包含该输入、输出和分析范围的独立 View。",
}

_ESTIMATOR_ITEMS = (
    ("H1（输出噪声）", "h1", "H1 = Pxy / Pxx。适合输出侧测量噪声占主导的常见测量；默认。"),
    ("H2（输入噪声）", "h2", "H2 = Pyy / conj(Pxy)。适合输入侧测量噪声占主导；需明确选择。"),
)

_WINDOW_ITEM_TOOLTIPS = {
    "hanning": "Hanning：通用平衡，适合大多数 FRF 测量。",
    "hamming": "Hamming：较低旁瓣，主瓣略宽。",
    "blackman": "Blackman：更强旁瓣抑制，主瓣更宽。",
    "bartlett": "Bartlett：三角窗，简单的泄漏抑制。",
    "kaiser": "Kaiser（β=14）：强旁瓣抑制，主瓣较宽。",
    "flattop": "Flattop：幅值读数更准确，主瓣最宽。",
}


def _install_combo_tooltips(combo: QComboBox, item_tooltips) -> None:
    """Set popup-item tips and keep the collapsed combo's tip in sync."""
    for index, text in enumerate(item_tooltips):
        combo.setItemData(index, text, Qt.ToolTipRole)

    def sync(index: int) -> None:
        combo.setToolTip(item_tooltips[index] if 0 <= index < len(item_tooltips) else "")

    combo.currentIndexChanged.connect(sync)
    sync(combo.currentIndex())


class _OutputSummary(QLabel):
    """Keep the count readable within the same row as the single-output combo."""

    def __init__(self, parent):
        super().__init__(parent)
        self._names = ()
        self.setTextFormat(Qt.PlainText)

    def set_names(self, names):
        self._names = tuple(" ".join(name.splitlines()) for name in names)
        self._fit_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._fit_text()

    def _fit_text(self):
        if not self._names:
            return
        metrics = self.fontMetrics()
        width = self.contentsRect().width()
        count = f"已选 {len(self._names)}"
        suffix = "  · " + count
        names = "、".join(self._names)
        if metrics.horizontalAdvance(names + suffix) > width:
            suffix = " 等" + suffix
            available = max(0, width - metrics.horizontalAdvance(suffix))
            names = metrics.elidedText(self._names[0], Qt.ElideMiddle, available)
        summary = names + suffix if names else count
        if summary != self.text():
            self.setText(summary)


class FrfContextual(QWidget):
    """Directional input/output mapping plus compute and display controls."""

    frf_requested = pyqtSignal()
    view_in_time_requested = pyqtSignal()
    pair_changed = pyqtSignal(object, object)
    # Ordered output tuple chosen in the multi-select dialog (or pruned by an
    # input change).  The window writes it with ``PaneState.set_output_sources``.
    outputs_changed = pyqtSignal(object)
    compute_params_changed = pyqtSignal(object)
    display_params_changed = pyqtSignal(object)
    preset_committed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("frfContextual")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._applying_preset = False
        self._external_validation = ""
        self._external_validation_retryable = False
        self._validation_context = None
        self._candidate_sources = frozenset()
        self._channel_labels = {}
        # Multi-output intent (plan T7).  ``_outputs`` is authoritative while
        # it holds 2+ outputs; with 0/1 the single combo is the truth.
        self._outputs = ()
        self._channel_meta = {}
        self._removed_outputs_note = ""
        self._pair_status_lines = ()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        mapping_card = QFrame(self)
        mapping_card.setObjectName("frfSignalCard")
        mapping_layout = QVBoxLayout(mapping_card)
        mapping_layout.setContentsMargins(11, 8, 11, 10)
        mapping_layout.setSpacing(5)
        siso = QLabel("SISO", mapping_card)
        siso.setObjectName("frfSisoBadge")
        siso.setToolTip(_SISO_BADGE_TOOLTIP)
        self.lbl_siso = siso
        # Lead with the signal-flow model so FRF's input/output relationship
        # is visible before any field; the redundant outer heading is gone.
        mapping_layout.addWidget(self._make_system_flow(mapping_card))
        # Leave space for both the per-pair count and the current View.
        mapping_layout.addWidget(_make_analysis_header(self, "信号与时间", badge=siso))
        self.combo_input = SearchableComboBox(mapping_card)
        self.combo_output = SearchableComboBox(mapping_card)
        self.combo_input.setToolTip(_FRF_TOOLTIPS["input"])
        self.combo_output.setToolTip(_FRF_TOOLTIPS["output"])
        mapping_layout.addWidget(self._make_signal_row(
            mapping_card, "输入 x", "frfInput", self.combo_input,
        ))
        self._output_row = self._make_signal_row(
            mapping_card, "输出 y", "frfOutput", self.combo_output,
        )
        mapping_layout.addWidget(self._output_row)
        # Multi-output summary replaces the single combo while 2+ outputs
        # are selected: names in selection order plus the count.
        self.lbl_outputs = _OutputSummary(mapping_card)
        self.lbl_outputs.setObjectName("frfOutputsSummary")
        self._outputs_row = self._make_signal_row(
            mapping_card, "输出 y", "frfOutputs", self.lbl_outputs,
        )
        self._outputs_row.hide()
        mapping_layout.addWidget(self._outputs_row)
        pair_actions = QHBoxLayout()
        pair_actions.setContentsMargins(0, 0, 0, 0)
        self.btn_outputs = QPushButton("多个输出…", mapping_card)
        self.btn_outputs.setProperty("role", "frf-swap")
        self.btn_outputs.setToolTip(_FRF_TOOLTIPS["outputs"])
        self.btn_outputs.setMinimumHeight(self.btn_outputs.sizeHint().height())
        self.btn_outputs.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        pair_actions.addWidget(self.btn_outputs)
        pair_actions.addStretch(1)
        self.btn_swap = QPushButton("交换输入/输出", mapping_card)
        # ``tool`` is reserved for icon-only controls: its QSS deliberately
        # removes the height floor.  This text action needs its own role.
        self.btn_swap.setProperty("role", "frf-swap")
        self.btn_swap.setToolTip(_FRF_TOOLTIPS["swap"])
        # A narrow Inspector can put this action under vertical pressure during
        # a mode/reparent layout pass.  Pin its natural height so every settled
        # and captured frame is legible.
        self.btn_swap.setMinimumHeight(self.btn_swap.sizeHint().height())
        self.btn_swap.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        pair_actions.addWidget(self.btn_swap)
        mapping_layout.addLayout(pair_actions)
        self._time_range_slot = QVBoxLayout()
        self._time_range_slot.setContentsMargins(0, 0, 0, 0)
        self._time_range_slot.setSpacing(0)
        mapping_layout.addLayout(self._time_range_slot)
        root.addWidget(mapping_card)

        params_card = QFrame(self)
        params_card.setObjectName("frfParamsCard")
        params_layout = QVBoxLayout(params_card)
        # Match the other Inspector parameter cards' field/button column.
        # The styled card contributes its own one-pixel frame on both sides.
        params_layout.setContentsMargins(10, 8, 10, 10)
        params_layout.setSpacing(7)

        params_layout.addWidget(_make_group_header("辨识参数"))
        self.preset_bar = PresetBar(
            "frf",
            self._collect_preset,
            self._apply_preset,
            parent=params_card,
            builtin_defaults=self._builtin_preset_defaults(),
            default_params=get_builtin_preset("frf", "robust").params_copy(),
            custom_slots=CUSTOM_PRESET_SLOTS,
        )
        self.preset_bar.preset_committed.connect(self.preset_committed)
        params_layout.addWidget(self.preset_bar)
        compute_form = QFormLayout()
        _configure_form(compute_form)

        self.combo_estimator = QComboBox(params_card)
        for text, token, tooltip in _ESTIMATOR_ITEMS:
            self.combo_estimator.addItem(text, token)
        _install_combo_tooltips(
            self.combo_estimator,
            [item[2] for item in _ESTIMATOR_ITEMS],
        )
        self.choice_estimator = SegmentedChoice(params_card)
        self.choice_estimator.bind(self.combo_estimator, labels=("H1", "H2"))
        self.choice_estimator.set_motion_policy(POLICY_LIGHT)
        compute_form.addRow(
            "估计器:", _fit_field(self.choice_estimator, max_width=_SHORT_FIELD_MAX_WIDTH)
        )

        self.combo_window = QComboBox(params_card)
        for text in ANALYSIS_WINDOW_CANDIDATES:
            self.combo_window.addItem(text, text)
        _install_combo_tooltips(
            self.combo_window,
            [_WINDOW_ITEM_TOOLTIPS[text] for text in ANALYSIS_WINDOW_CANDIDATES],
        )
        compute_form.addRow(
            "窗函数:", _fit_field(self.combo_window, max_width=_SHORT_FIELD_MAX_WIDTH)
        )

        self.spin_t_win = _no_buttons(QDoubleSpinBox(params_card))
        self.spin_t_win.setDecimals(3)
        self.spin_t_win.setRange(0.001, 3600.0)
        self.spin_t_win.setValue(2.0)
        self.spin_t_win.setSuffix(" s")
        self.spin_t_win.setToolTip(_FRF_TOOLTIPS["segment"])
        compute_form.addRow(
            "段长:", _fit_field(self.spin_t_win, max_width=_SHORT_FIELD_MAX_WIDTH)
        )
        self.chk_align_then_compute = QCheckBox("对齐后计算", params_card)
        self.chk_align_then_compute.setObjectName("frfAlignThenCompute")
        self.chk_align_then_compute.setToolTip(
            "不同采样率时，勾选后才把较快的一侧滤到较慢的采样率。"
            "只支持同一起点的整数倍；非整数比和分数延时保持不计算。"
        )
        # Hosted on the 32 px base track so this row keeps the compute
        # form's 36 px rhythm (32 px field + 4 px spacing) like its peers.
        align_host = QWidget(params_card)
        align_host.setObjectName("frfAlignThenComputeRow")
        align_host.setAttribute(Qt.WA_StyledBackground, False)
        align_host.setFixedHeight(CONTROL_HEIGHTS["base"])
        align_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        align_row = QHBoxLayout(align_host)
        align_row.setContentsMargins(0, 0, 0, 0)
        align_row.setSpacing(0)
        align_row.addWidget(self.chk_align_then_compute, 0, Qt.AlignVCenter)
        align_row.addStretch(1)
        compute_form.addRow("异采样:", align_host)

        self.spin_overlap = _no_buttons(QSpinBox(params_card))
        self.spin_overlap.setRange(0, 95)
        self.spin_overlap.setValue(50)
        self.spin_overlap.setSuffix(" %")
        self.spin_overlap.setToolTip(_FRF_TOOLTIPS["overlap"])
        compute_form.addRow(
            "重叠率:", _fit_field(self.spin_overlap, max_width=_SHORT_FIELD_MAX_WIDTH)
        )

        self.combo_nfft_mode = QComboBox(params_card)
        self.combo_nfft_mode.addItem("自动", "auto")
        self.combo_nfft_mode.addItem("手动", "manual")
        _install_combo_tooltips(
            self.combo_nfft_mode,
            (
                "自动：按段长选择 NFFT。零填充只加密频率采样，不提升物理分辨率。",
                "手动：NFFT 不得小于段长。零填充只加密频率采样，不提升物理分辨率。",
            ),
        )
        self.choice_nfft_mode = SegmentedChoice(params_card)
        self.choice_nfft_mode.bind(self.combo_nfft_mode)
        self.choice_nfft_mode.set_motion_policy(POLICY_LIGHT)
        compute_form.addRow(
            "NFFT 模式:",
            _fit_field(self.choice_nfft_mode, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.spin_nfft = _no_buttons(QSpinBox(params_card))
        self.spin_nfft.setRange(1, 16_777_216)
        self.spin_nfft.setValue(2048)
        self.spin_nfft.setEnabled(False)
        self.spin_nfft.setToolTip(_FRF_TOOLTIPS["nfft"])
        compute_form.addRow(
            "NFFT:", _fit_field(self.spin_nfft, max_width=_SHORT_FIELD_MAX_WIDTH)
        )

        params_layout.addLayout(compute_form)

        self.lbl_validation = QLabel("", params_card)
        self.lbl_validation.setObjectName("frfValidationMessage")
        self.lbl_validation.setWordWrap(True)
        self.lbl_validation.hide()
        params_layout.addWidget(self.lbl_validation)
        # S5: a multi-output overlay with a missing unit draws raw values on
        # one magnitude axis only after this explicit confirmation.
        self.chk_confirm_units = QCheckBox("单位未核实，按原值绘制", params_card)
        self.chk_confirm_units.setObjectName("frfConfirmUnits")
        self.chk_confirm_units.hide()
        params_layout.addWidget(self.chk_confirm_units)

        self.btn_compute = QPushButton("计算频响", params_card)
        self.btn_compute.setIcon(Icons.mode_frf())
        self.btn_compute.setIconSize(QSize(16, 16))
        self.btn_compute.setProperty("role", "primary")
        self.btn_compute.setToolTip(_FRF_TOOLTIPS["compute"])
        params_layout.addWidget(self.btn_compute)
        self.btn_view_time = QPushButton("在时域查看", params_card)
        self.btn_view_time.setProperty("role", "secondary")
        self.btn_view_time.setToolTip(_FRF_TOOLTIPS["view_time"])
        params_layout.addWidget(self.btn_view_time)
        root.addWidget(params_card)

        display_card = QFrame(self)
        display_card.setObjectName("frfDisplayCard")
        display_layout = QVBoxLayout(display_card)
        display_layout.setContentsMargins(11, 8, 11, 10)
        display_layout.setSpacing(7)
        display_layout.addWidget(_make_group_header("显示与可信度"))
        display_form = QFormLayout()
        _configure_form(display_form)
        self.combo_magnitude_scale = QComboBox(display_card)
        self.combo_magnitude_scale.addItem("dB", "db")
        self.combo_magnitude_scale.addItem("线性", "linear")
        _install_combo_tooltips(
            self.combo_magnitude_scale,
            (
                "dB：显示传递比的 20 log10(|H|)，不是绝对 dB reference。",
                "线性：显示传递比本身，不使用绝对 dB reference。",
            ),
        )
        self.choice_magnitude_scale = SegmentedChoice(display_card)
        self.choice_magnitude_scale.bind(self.combo_magnitude_scale)
        self.choice_magnitude_scale.set_motion_policy(POLICY_LIGHT)
        display_form.addRow(
            "幅值:",
            _fit_field(self.choice_magnitude_scale, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        # Retain the two comboboxes as the stable state/API surface used by
        # presets and project restore, but render the choices as the explicit
        # two-state controls from the approved FRF layout.
        self.combo_frequency_scale = QComboBox(display_card)
        self.combo_frequency_scale.addItem("对数", "log")
        self.combo_frequency_scale.addItem("线性", "linear")
        _install_combo_tooltips(
            self.combo_frequency_scale,
            (
                "对数轴只在显示层隐藏 DC；不会删除原始 FRF 结果或导出数据。",
                "线性轴保留等距频率显示；不会改变原始 FRF 结果或导出数据。",
            ),
        )
        self.choice_frequency_scale = SegmentedChoice(display_card)
        self.choice_frequency_scale.bind(self.combo_frequency_scale)
        self.choice_frequency_scale.set_motion_policy(POLICY_LIGHT)
        self.btn_frequency_log, self.btn_frequency_linear = self.choice_frequency_scale.buttons()
        display_form.addRow(
            "频率轴:", _fit_field(self.choice_frequency_scale, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.btn_frequency_log.setToolTip(_FRF_TOOLTIPS["frequency"])
        self.btn_frequency_linear.setToolTip(
            "线性轴保留等距频率显示；不会改变原始 FRF 结果或导出数据。"
        )
        self.combo_phase_mode = QComboBox(display_card)
        self.combo_phase_mode.addItem("展开", "unwrapped")
        self.combo_phase_mode.addItem("包裹", "wrapped")
        _install_combo_tooltips(
            self.combo_phase_mode,
            (_FRF_TOOLTIPS["phase_unwrapped"], _FRF_TOOLTIPS["phase_wrapped"]),
        )
        self.choice_phase_mode = SegmentedChoice(display_card)
        self.choice_phase_mode.bind(self.combo_phase_mode, labels=("展开", "±180°"))
        self.choice_phase_mode.set_motion_policy(POLICY_LIGHT)
        self.btn_phase_unwrapped, self.btn_phase_wrapped = self.choice_phase_mode.buttons()
        display_form.addRow(
            "相位:", _fit_field(self.choice_phase_mode, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.btn_phase_unwrapped.setToolTip(_FRF_TOOLTIPS["phase_unwrapped"])
        self.btn_phase_wrapped.setToolTip(_FRF_TOOLTIPS["phase_wrapped"])
        self.lbl_delay_retention = QLabel("系统延迟：保留（不补偿）", display_card)
        self.lbl_delay_retention.setObjectName("frfDelayRetention")
        self.lbl_delay_retention.setToolTip(_FRF_TOOLTIPS["delay"])
        self.lbl_delay_retention.setTextInteractionFlags(Qt.NoTextInteraction)
        self.spin_coherence_threshold = _no_buttons(QDoubleSpinBox(display_card))
        self.spin_coherence_threshold.setDecimals(2)
        self.spin_coherence_threshold.setSingleStep(0.05)
        self.spin_coherence_threshold.setRange(0.0, 1.0)
        self.spin_coherence_threshold.setValue(DEFAULT_COHERENCE_THRESHOLD)
        self.spin_coherence_threshold.setToolTip(_FRF_TOOLTIPS["coherence"])
        display_form.addRow(
            "相干阈值:",
            _fit_field(
                self.spin_coherence_threshold, max_width=_SHORT_FIELD_MAX_WIDTH
            ),
        )
        self.chk_fade_low_coherence = QCheckBox(display_card)
        self.chk_fade_low_coherence.setChecked(True)
        self.chk_fade_low_coherence.hide()
        self.btn_fade_low_coherence = PillSwitch(
            display_card,
            object_name="frfFadeToggle",
            accessible_name="低相干区淡化",
        )
        self.btn_fade_low_coherence.setChecked(True)
        self.btn_fade_low_coherence.setToolTip(_FRF_TOOLTIPS["fade"])
        display_form.addRow("低相干区淡化:", self.btn_fade_low_coherence)
        display_layout.addLayout(display_form)
        display_layout.addWidget(self.lbl_delay_retention)
        root.addWidget(display_card)

        # Resident measured facts (spec §5.3/§13). The status bar message is
        # transient, so the numbers a reading depends on — and every warning
        # the numeric core produced — must also live somewhere permanent.
        facts_card = QFrame(self)
        facts_card.setObjectName("frfFactsCard")
        facts_layout = QVBoxLayout(facts_card)
        facts_layout.setContentsMargins(11, 8, 11, 10)
        facts_layout.setSpacing(6)
        facts_layout.addWidget(_make_group_header("有效事实", parent=facts_card))
        self.lbl_facts_placeholder = QLabel(_FACTS_PLACEHOLDER, facts_card)
        self.lbl_facts_placeholder.setObjectName("frfFactsPlaceholder")
        self.lbl_facts_placeholder.setWordWrap(True)
        # 272px 宽的 Inspector 下这段占位文案必换行到两行，但换行高度只走
        # height-for-width，而 QStackedLayout 不传递 hfw——页面的 plain
        # sizeHint 会少算第二行,首开时整页预算差 ~17px,全被压进
        # QFormLayout 的行距里。把两行高度提进 minimumHeight,让 plain
        # hint 从源头算够。按 fontMetrics 取值,不硬编码像素。
        self.lbl_facts_placeholder.setMinimumHeight(
            2 * self.lbl_facts_placeholder.fontMetrics().lineSpacing()
        )
        facts_layout.addWidget(self.lbl_facts_placeholder)
        self.lbl_effective_facts = QLabel("", facts_card)
        self.lbl_effective_facts.setObjectName("frfEffectiveFacts")
        self.lbl_effective_facts.setWordWrap(True)
        self.lbl_effective_facts.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        self.lbl_effective_facts.hide()
        facts_layout.addWidget(self.lbl_effective_facts)
        self.lbl_effective_warnings = QLabel("", facts_card)
        self.lbl_effective_warnings.setObjectName("frfEffectiveWarnings")
        self.lbl_effective_warnings.setWordWrap(True)
        self.lbl_effective_warnings.setProperty("factsRole", "warning")
        self.lbl_effective_warnings.hide()
        facts_layout.addWidget(self.lbl_effective_warnings)
        # Per-pair outcome of the last multi-output request (done / failed
        # with reason); the facts above describe the CURRENT output.
        self.lbl_pair_status = QLabel("", facts_card)
        self.lbl_pair_status.setObjectName("frfPairStatus")
        self.lbl_pair_status.setWordWrap(True)
        self.lbl_pair_status.setTextFormat(Qt.PlainText)
        self.lbl_pair_status.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        self.lbl_pair_status.hide()
        facts_layout.addWidget(self.lbl_pair_status)
        root.addWidget(facts_card)
        root.addStretch(1)

        self._effective_facts_rows = []
        self._effective_warnings = []
        self._effective_facts_stale = False
        self._refresh_effective_facts()

        _enforce_label_widths(self, unify_columns=True)
        self._wire()
        self._refresh_validation()

    @staticmethod
    def _make_signal_row(parent, title, role, combo):
        row = QFrame(parent)
        row.setObjectName("frfSignalRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        dot = QLabel("●", row)
        dot.setObjectName(f"{role}Dot")
        label = QLabel(title, row)
        label.setObjectName("frfSignalRole")
        combo.setMinimumWidth(0)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(dot)
        layout.addWidget(label)
        layout.addWidget(combo, 1)
        return row

    @staticmethod
    def _make_system_flow(parent):
        flow = QFrame(parent)
        flow.setObjectName("frfSystemFlow")
        layout = QHBoxLayout(flow)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        for text, name in (
            ("x(t)", "frfFlowInput"),
            ("→", "frfFlowArrow"),
            ("被辨识系统  H(f)", "frfFlowBlock"),
            ("→", "frfFlowArrow"),
            ("y(t)", "frfFlowOutput"),
        ):
            label = QLabel(text, flow)
            label.setObjectName(name)
            label.setAlignment(Qt.AlignCenter)
            layout.addWidget(label, 1 if name == "frfFlowBlock" else 0)
        return flow

    def _wire(self) -> None:
        self.combo_input.currentIndexChanged.connect(self._on_pair_changed)
        self.combo_output.currentIndexChanged.connect(self._on_pair_changed)
        self.btn_swap.clicked.connect(self.swap_sources)
        self.btn_outputs.clicked.connect(self.open_outputs_dialog)
        self.chk_confirm_units.toggled.connect(self._refresh_validation)
        self.combo_nfft_mode.currentIndexChanged.connect(self._sync_nfft_enabled)
        self.btn_compute.clicked.connect(self.frf_requested)
        # After the request: a confirmation covers one submission only.
        self.btn_compute.clicked.connect(self._reset_unit_confirmation)
        self.btn_view_time.clicked.connect(self.view_in_time_requested)
        self.btn_fade_low_coherence.toggled.connect(
            self.chk_fade_low_coherence.setChecked
        )
        self.chk_fade_low_coherence.toggled.connect(
            self.btn_fade_low_coherence.setChecked
        )
        for combo in (
            self.combo_estimator,
            self.combo_window,
            self.combo_nfft_mode,
            self.combo_magnitude_scale,
            self.combo_frequency_scale,
            self.combo_phase_mode,
        ):
            combo.currentIndexChanged.connect(self._on_param_changed)
        for spin in (
            self.spin_t_win,
            self.spin_overlap,
            self.spin_nfft,
            self.spin_coherence_threshold,
        ):
            spin.valueChanged.connect(self._on_param_changed)
        for check in (self.chk_fade_low_coherence, self.chk_align_then_compute):
            check.toggled.connect(self._on_param_changed)
    def time_range_layout(self):
        return self._time_range_slot

    @staticmethod
    def _coerce_key(value):
        if value is None:
            return None
        try:
            fid, channel = value
        except (TypeError, ValueError):
            return None
        return str(fid), str(channel)

    def set_channel_candidates(
        self,
        candidates,
        *,
        input_source=_PRESERVE_CANDIDATE_SELECTION,
        output_source=_PRESERVE_CANDIDATE_SELECTION,
    ) -> None:
        old_input = (
            self.input_source()
            if input_source is _PRESERVE_CANDIDATE_SELECTION
            else self._coerce_key(input_source)
        )
        old_output = (
            self.output_source()
            if output_source is _PRESERVE_CANDIDATE_SELECTION
            else self._coerce_key(output_source)
        )
        candidate_items = []
        for candidate in candidates or ():
            if isinstance(candidate, Mapping):
                label = candidate.get("label") or candidate.get("display")
                key = candidate.get("key") or candidate.get("source")
            else:
                try:
                    label, key = candidate
                except (TypeError, ValueError):
                    continue
            composite = self._coerce_key(key)
            if composite is None:
                continue
            rendered_label = str(label)
            self._channel_labels[composite] = rendered_label
            candidate_items.append((rendered_label, composite))
        self._candidate_sources = frozenset(
            source for _label, source in candidate_items
        )
        # Preserve an out-of-scope pair visibly as a disabled-compute state.
        # Dropping it from the combobox makes the live controls disagree with
        # the persisted pane during intermediate View projections (for example
        # while a newly-created FRF time View is still being populated).
        items = list(candidate_items)
        item_sources = set(self._candidate_sources)
        for source in (old_input, old_output):
            if source is None or source in item_sources:
                continue
            label = self._channel_labels.get(source, source[1])
            items.append((f"{label}（来源不可用）", source))
            item_sources.add(source)
        rows = [("请选择通道", None), *items]
        old_input_blocked = self.combo_input.blockSignals(True)
        old_output_blocked = self.combo_output.blockSignals(True)
        try:
            # Both controls have the same candidate model, but separate
            # selection ownership.  Their nested batches settle each popup
            # once after clear/add completes.
            with (
                self.combo_input.candidate_batch(),
                self.combo_output.candidate_batch(),
            ):
                self.combo_input.replace_candidate_rows(rows)
                self.combo_output.replace_candidate_rows(rows)
            self._set_combo_source(self.combo_input, old_input)
            self._set_combo_source(self.combo_output, old_output)
        finally:
            self.combo_output.blockSignals(old_output_blocked)
            self.combo_input.blockSignals(old_input_blocked)

        self._refresh_validation()

    def _candidate_scope_message(self) -> str:
        roles = []
        input_source = self.input_source()
        if input_source is not None and input_source not in self._candidate_sources:
            roles.append("输入")
        if any(key not in self._candidate_sources for key in self.output_sources()):
            roles.append("输出")
        if not roles:
            return ""
        return (
            f"当前分析 View 未包含原{'、'.join(roles)}通道（来源不可用），"
            "请重新选择输入和输出。"
        )

    def _set_combo_source(self, combo, key) -> bool:
        composite = self._coerce_key(key)
        target = 0
        if composite is not None:
            for index in range(1, combo.count()):
                if self._coerce_key(combo.itemData(index)) == composite:
                    target = index
                    break
            else:
                combo.setCurrentIndex(0)
                return False
        combo.setCurrentIndex(target)
        return True

    def set_input_source(self, key) -> bool:
        return self._set_combo_source(self.combo_input, key)

    def set_output_source(self, key) -> bool:
        return self._set_combo_source(self.combo_output, key)

    def input_source(self):
        return self._coerce_key(self.combo_input.currentData())

    def output_source(self):
        """The single output; ``None`` while 2+ outputs are selected."""
        if self.is_multi_output():
            return None
        return self._coerce_key(self.combo_output.currentData())

    # -- multi-output (plan T7, spec S5) ---------------------------------

    def is_multi_output(self) -> bool:
        return len(self._outputs) > 1

    def output_sources(self) -> tuple:
        """Ordered outputs: the multi selection, else the single combo."""
        if self.is_multi_output():
            return tuple(self._outputs)
        single = self._coerce_key(self.combo_output.currentData())
        return () if single is None else (single,)

    def set_output_sources(self, keys) -> None:
        """Project a pane's ordered outputs without emitting a change."""
        outputs = []
        for key in keys or ():
            composite = self._coerce_key(key)
            if composite is not None and composite not in outputs:
                outputs.append(composite)
        previous = tuple(self._outputs)
        self._outputs = tuple(outputs) if len(outputs) > 1 else ()
        if tuple(outputs) != previous:
            self._removed_outputs_note = ""
            self.chk_confirm_units.setChecked(False)
        if len(outputs) <= 1:
            blocked = self.combo_output.blockSignals(True)
            try:
                self._set_combo_source(self.combo_output, outputs[0] if outputs else None)
            finally:
                self.combo_output.blockSignals(blocked)
        self._sync_output_mode()
        self._refresh_validation()

    def set_channel_meta(self, meta) -> None:
        """``{(fid, ch): (source_label, unit)}`` for the picker and unit checks."""
        self._channel_meta = {
            self._coerce_key(key): (str(value[0]), str(value[1] or ""))
            for key, value in dict(meta or {}).items()
            if self._coerce_key(key) is not None
        }
        self._sync_output_mode()
        self._refresh_validation()

    def _unit_of(self, key) -> str:
        return self._channel_meta.get(key, ("", ""))[1]

    def _signal_name(self, key) -> str:
        return str(key[1])

    def output_candidates(self):
        """Pickable outputs: same logical source as the input, input excluded."""
        from ..dialogs.heatmap_targets import CandidateRow

        input_source = self.input_source()
        rows = []
        for label, key in self._candidate_rows():
            if input_source is not None and (key == input_source or key[0] != input_source[0]):
                continue
            source_label, unit = self._channel_meta.get(key, (str(key[0]), ""))
            rows.append(CandidateRow(
                key=key, signal=str(key[1]), source=source_label or str(key[0]), unit=unit,
            ))
        return rows

    def _candidate_rows(self):
        out = []
        for index in range(1, self.combo_input.count()):
            key = self._coerce_key(self.combo_input.itemData(index))
            if key is not None and key in self._candidate_sources:
                out.append((self.combo_input.itemText(index), key))
        return out

    def _exec_outputs_dialog(self, dialog) -> bool:
        """Test seam: run the picker modally."""
        return dialog.exec_() == dialog.Accepted

    def open_outputs_dialog(self) -> None:
        from ..dialogs.frf_outputs import FrfOutputsDialog

        input_source = self.input_source()
        if input_source is None:
            self.set_validation_message("请先选择输入，再选择输出")
            return
        unit = self._unit_of(input_source)
        dialog = FrfOutputsDialog(
            self.window(),
            input_text=f"输入 x：{input_source[1]}" + (f" [{unit}]" if unit else "")
            + "\n候选限于输入所在逻辑来源，按勾选顺序排列与配色。",
            candidates=self.output_candidates(),
            selected=self.output_sources(),
            input_unit=unit,
        )
        try:
            if not self._exec_outputs_dialog(dialog):
                return
            chosen = tuple(dialog.selected_keys())
        finally:
            dialog.deleteLater()
        if chosen == self.output_sources():
            return
        self.set_output_sources(chosen)
        self.outputs_changed.emit(chosen)

    def _sync_output_mode(self) -> None:
        multi = self.is_multi_output()
        if multi:
            names = [self._signal_name(key) for key in self._outputs]
            self._outputs_row.setMinimumHeight(self.combo_output.sizeHint().height())
            self.lbl_outputs.set_names(names)
            self.lbl_outputs.setToolTip("\n".join(
                f"{index + 1}. {key[1]}  ({key[0]})" for index, key in enumerate(self._outputs)
            ))
        self._output_row.setVisible(not multi)
        self._outputs_row.setVisible(multi)
        self.btn_swap.setEnabled(not multi)
        self.btn_swap.setToolTip(_FRF_TOOLTIPS["swap_multi" if multi else "swap"])
        count = len(self._outputs) if multi else 0
        self.btn_compute.setText(f"计算频响 · {count} 对" if count else "计算频响")
        # Several outputs are N separate SISO estimates against one input --
        # never a multi-input identification (spec S0 boundary).
        self.lbl_siso.setText(f"逐对 SISO × {count}" if count else "SISO")
        self.lbl_siso.setToolTip(
            _SISO_BADGE_MULTI_TOOLTIP.format(count=count) if count
            else _SISO_BADGE_TOOLTIP
        )

    def unit_issue(self) -> tuple[str, str]:
        """Multi-output unit check: ``("conflict"|"unknown"|"", message)``."""
        from ..dialogs.frf_outputs import frf_output_unit_issue

        if not self.is_multi_output():
            return "", ""
        input_source = self.input_source()
        return frf_output_unit_issue(
            self._unit_of(input_source) if input_source is not None else "",
            [(self._signal_name(key), self._unit_of(key)) for key in self._outputs],
        )

    def consume_unit_confirmation(self):
        """The intent this submission's unit confirmation covers, then reset.

        ``(input_source, outputs)`` when the multi-output picture has a
        missing unit and the user ticked the confirmation, else ``None``.
        Reading consumes it: a confirmation covers one submission only and
        is never kept as a preference.
        """
        if self.unit_issue()[0] != "unknown" or not self.chk_confirm_units.isChecked():
            return None
        snapshot = (self.input_source(), tuple(self.output_sources()))
        self._reset_unit_confirmation()
        return snapshot

    def _reset_unit_confirmation(self) -> None:
        if self.chk_confirm_units.isChecked():
            self.chk_confirm_units.setChecked(False)

    def set_pair_statuses(self, lines) -> None:
        """Per-pair outcome lines of the applied / last multi-output request."""
        self._pair_status_lines = tuple(str(line) for line in lines or ())
        self.lbl_pair_status.setText("\n".join(self._pair_status_lines))
        self.lbl_pair_status.setVisible(bool(self._pair_status_lines))

    def pair_status_text(self) -> str:
        return self.lbl_pair_status.text()

    def pair(self):
        return self.input_source(), self.output_source()

    def swap_sources(self) -> None:
        if self.is_multi_output():
            # S5: only one pair can be swapped.
            self.set_validation_message(_FRF_TOOLTIPS["swap_multi"])
            return
        input_source, output_source = self.pair()
        old_input = self.combo_input.blockSignals(True)
        old_output = self.combo_output.blockSignals(True)
        try:
            self._set_combo_source(self.combo_input, output_source)
            self._set_combo_source(self.combo_output, input_source)
        finally:
            self.combo_input.blockSignals(old_input)
            self.combo_output.blockSignals(old_output)
        self._on_pair_changed()

    def _on_pair_changed(self, *_args) -> None:
        input_source, output_source = self.pair()
        pruned = self._prune_outputs_for_input(input_source)
        self._refresh_validation()
        self.pair_changed.emit(input_source, output_source)
        if pruned is not None:
            self.outputs_changed.emit(pruned)

    def _prune_outputs_for_input(self, input_source):
        """Drop outputs incompatible with a new input and say which (S5).

        Never substitutes a same-named channel from another source.
        Returns the new ordered outputs when something was removed.
        """
        if not self.is_multi_output() or input_source is None:
            return None
        kept = tuple(
            key for key in self._outputs
            if key != input_source and key[0] == input_source[0]
        )
        removed = [key for key in self._outputs if key not in kept]
        if not removed:
            return None
        self.set_output_sources(kept)
        self._removed_outputs_note = (
            f"已移除与新输入不兼容的输出：{'、'.join(key[1] for key in removed)}"
        )
        self._refresh_validation()
        return kept

    def validation_message(self) -> str:
        return self.lbl_validation.text()

    def set_validation_context(self, context) -> None:
        """Discard attempt diagnostics when the projected request changes.

        The window supplies an opaque identity; this widget never reads View
        or session state. Diagnostics are transient, not persisted View data.
        """
        if context != self._validation_context:
            self._validation_context = context
            self.set_validation_message("")

    def set_validation_message(self, message, *, retryable=False) -> None:
        self._external_validation = str(message or "")
        self._external_validation_retryable = bool(retryable)
        self._refresh_validation()

    def _refresh_validation(self, *_args) -> None:
        input_source = self.input_source()
        outputs = self.output_sources()
        candidate_scope_message = self._candidate_scope_message()
        unit_kind, unit_message = self.unit_issue()
        needs_confirmation = unit_kind == "unknown"
        self.chk_confirm_units.setVisible(needs_confirmation)
        if not needs_confirmation and self.chk_confirm_units.isChecked():
            blocked = self.chk_confirm_units.blockSignals(True)
            self.chk_confirm_units.setChecked(False)
            self.chk_confirm_units.blockSignals(blocked)
        if candidate_scope_message:
            blocker = candidate_scope_message
        elif input_source is None or not outputs:
            blocker = "请选择输入和输出"
        elif input_source in outputs:
            blocker = "输入和输出不能相同"
        elif self.is_multi_output() and any(key[0] != input_source[0] for key in outputs):
            blocker = "输入和输出必须来自同一个逻辑来源"
        elif unit_kind == "conflict":
            blocker = unit_message
        elif needs_confirmation and not self.chk_confirm_units.isChecked():
            blocker = f"{unit_message}；勾选「单位未核实，按原值绘制」后才能计算"
        else:
            blocker = ""
        notes = [text for text in (
            self._removed_outputs_note,
            unit_message if needs_confirmation and not blocker else "",
        ) if text]
        if blocker:
            # The removed-output list stays visible even when it is what
            # left the pane without a legal pair.
            message = "\n".join([blocker, *(
                [self._removed_outputs_note] if self._removed_outputs_note else []
            )])
        else:
            message = self._external_validation or "\n".join(notes)
        self.lbl_validation.setText(message)
        self.lbl_validation.setVisible(bool(message))
        # A failed attempt may be retried through the normal range-confirm and
        # preflight path. Current pair/scope problems remain hard blockers.
        self.btn_compute.setEnabled(not blocker and (
            not self._external_validation or self._external_validation_retryable
        ))
        self.btn_view_time.setEnabled(
            input_source is not None
            and bool(outputs)
            and not candidate_scope_message
        )

    # -- resident effective facts ---------------------------------------

    def set_effective_facts(self, facts, warnings=()) -> None:
        """Publish one completed run's measured facts and its warnings.

        ``facts`` is the raw :class:`FrfEffectiveFacts` (or an equivalent
        mapping) so the MainWindow adapter only moves data; every formatting
        decision stays here.  Publishing always clears any stale marking —
        these numbers describe the result now on screen.
        """
        self._effective_facts_rows = format_effective_facts(facts)
        self._effective_warnings = normalize_effective_warnings(warnings)
        self._effective_facts_stale = False
        self._refresh_effective_facts()

    def clear_effective_facts(self) -> None:
        self._effective_facts_rows = []
        self._effective_warnings = []
        self._effective_facts_stale = False
        self._refresh_effective_facts()

    def mark_effective_facts_stale(self) -> None:
        """Age the shown facts without dropping them.

        Compute parameters changed but nothing was recomputed: the previous
        numbers are still the user's only reference, so they stay readable and
        are only labelled and dimmed.  An empty card has nothing to age.
        """
        if not self._effective_facts_rows and not self._effective_warnings:
            return
        if self._effective_facts_stale:
            return
        self._effective_facts_stale = True
        self._refresh_effective_facts()

    def effective_facts_text(self) -> str:
        return self.lbl_effective_facts.text()

    def effective_warnings_text(self) -> str:
        return self.lbl_effective_warnings.text()

    def effective_facts_is_stale(self) -> bool:
        return bool(self._effective_facts_stale)

    def _refresh_effective_facts(self) -> None:
        rows = list(self._effective_facts_rows)
        if rows and self._effective_facts_stale:
            rows.insert(0, _FACTS_STALE_PREFIX)
        has_content = bool(rows or self._effective_warnings)
        self.lbl_effective_facts.setText("\n".join(rows))
        self.lbl_effective_facts.setVisible(bool(rows))
        self.lbl_effective_warnings.setText(
            "\n".join(f"• {line}" for line in self._effective_warnings)
        )
        self.lbl_effective_warnings.setVisible(bool(self._effective_warnings))
        self.lbl_facts_placeholder.setVisible(not has_content)
        state = "stale" if self._effective_facts_stale else "fresh"
        for widget in (
            self.lbl_effective_facts,
            self.lbl_effective_warnings,
            self.lbl_facts_placeholder,
        ):
            if widget.property("factsState") == state:
                continue
            widget.setProperty("factsState", state)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def compute_params(self) -> dict:
        nfft_mode = str(self.combo_nfft_mode.currentData())
        return {
            "estimator": str(self.combo_estimator.currentData()),
            "t_win_s": float(self.spin_t_win.value()),
            "overlap": float(self.spin_overlap.value()) / 100.0,
            "nfft_mode": nfft_mode,
            "nfft": int(self.spin_nfft.value()) if nfft_mode == "manual" else None,
            "window": str(self.combo_window.currentData()),
            "periodic_window": True,
            "detrend": "constant",
            "align_then_compute": bool(self.chk_align_then_compute.isChecked()),
        }

    def frf_params(self):
        from ...signal.frf import FrfParams

        raw = dict(self.compute_params())
        raw.pop("align_then_compute", None)
        return FrfParams(**raw)

    def display_params(self) -> dict:
        return {
            "magnitude_scale": str(self.combo_magnitude_scale.currentData()),
            "frequency_scale": str(self.combo_frequency_scale.currentData()),
            "phase_mode": str(self.combo_phase_mode.currentData()),
            "coherence_threshold": float(self.spin_coherence_threshold.value()),
            "fade_low_coherence": bool(self.chk_fade_low_coherence.isChecked()),
        }

    def current_params(self) -> dict:
        return {**self.compute_params(), **self.display_params()}

    def get_params(self) -> dict:
        return self.current_params()

    @staticmethod
    def _set_combo_data(combo, value) -> bool:
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return True
        return False

    def apply_params(self, params, *, emit_changes=False) -> None:
        values = dict(params or {})
        before_compute = self.compute_params()
        before_display = self.display_params()
        self._applying_preset = True
        try:
            if "estimator" in values:
                self._set_combo_data(self.combo_estimator, str(values["estimator"]).lower())
            if "window" in values:
                self._set_combo_data(self.combo_window, str(values["window"]).lower())
            if "t_win_s" in values:
                self.spin_t_win.setValue(float(values["t_win_s"]))
            if "overlap" in values:
                overlap = float(values["overlap"])
                self.spin_overlap.setValue(round(overlap * 100 if overlap <= 1 else overlap))
            if "nfft_mode" in values:
                token = "manual" if str(values["nfft_mode"]).lower() == "manual" else "auto"
                self._set_combo_data(self.combo_nfft_mode, token)
            if values.get("nfft") is not None:
                self.spin_nfft.setValue(int(values["nfft"]))
            if "magnitude_scale" in values:
                self._set_combo_data(
                    self.combo_magnitude_scale,
                    str(values["magnitude_scale"]).lower(),
                )
            if "frequency_scale" in values:
                self._set_combo_data(
                    self.combo_frequency_scale,
                    str(values["frequency_scale"]).lower(),
                )
            if "phase_mode" in values:
                self._set_combo_data(
                    self.combo_phase_mode, str(values["phase_mode"]).lower()
                )
            if "coherence_threshold" in values:
                self.spin_coherence_threshold.setValue(
                    float(values["coherence_threshold"])
                )
            if "fade_low_coherence" in values:
                self.chk_fade_low_coherence.setChecked(
                    bool(values["fade_low_coherence"])
                )
            if "align_then_compute" in values:
                self.chk_align_then_compute.setChecked(bool(values["align_then_compute"]))
        finally:
            self._applying_preset = False
        self._sync_nfft_enabled()
        # The guard above suppressed the per-widget relay. Refresh the
        # baseline projection after preset load or View restore.
        self.preset_bar.sync_match()
        if self.compute_params() != before_compute:
            # A failed preflight can depend on the segment parameters.  Once
            # they change, enable a fresh compute attempt; the preflight will
            # still present any remaining data error.
            self.set_validation_message("")
        if emit_changes:
            compute = self.compute_params()
            display = self.display_params()
            if compute != before_compute:
                self.compute_params_changed.emit(compute)
            if display != before_display:
                self.display_params_changed.emit(display)

    def reset_to_defaults(self) -> None:
        """Restore construction-time defaults for a blank analysis View."""
        bar = getattr(self, "preset_bar", None)
        defaults = getattr(bar, "_default_params", None) if bar is not None else None
        if isinstance(defaults, dict) and defaults:
            self.apply_params(dict(defaults))

    def _collect_preset(self) -> dict:
        return self.current_params()

    def _apply_preset(self, params) -> None:
        emit = not getattr(self.preset_bar, "is_transaction_open", False)
        self.apply_params(params, emit_changes=emit)

    def apply_builtin_preset(self, key) -> None:
        self.apply_params(
            get_builtin_preset("frf", str(key)).params_copy(),
            emit_changes=True,
        )

    @staticmethod
    def _builtin_preset_defaults() -> dict:
        return {
            preset.slot: {
                "display_name": preset.display_name,
                "params": preset.params_copy(),
                "blurb": preset.blurb,
            }
            for preset in list_builtin_presets("frf")
        }

    def _sync_nfft_enabled(self, *_args) -> None:
        self.spin_nfft.setEnabled(self.combo_nfft_mode.currentData() == "manual")

    def _on_param_changed(self, *_args) -> None:
        if self._applying_preset:
            return
        # Refresh baseline difference dots after the atomic apply.
        self.preset_bar.sync_match(clear_recommendation=True)
        sender = self.sender()
        display_senders = (
            self.combo_magnitude_scale,
            self.combo_frequency_scale,
            self.combo_phase_mode,
            self.spin_coherence_threshold,
            self.chk_fade_low_coherence,
        )
        if sender in display_senders:
            self.display_params_changed.emit(self.display_params())
        else:
            # Compute-parameter edits must not leave a valid pair trapped
            # behind the previous preflight error.
            self.set_validation_message("")
            self.compute_params_changed.emit(self.compute_params())


__all__ = [
    "FrfContextual",
    "format_effective_facts",
    "normalize_effective_warnings",
]
