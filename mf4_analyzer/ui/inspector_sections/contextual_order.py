"""OrderContextual widget."""
import math

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...analysis_presets import list_builtin_presets
from ...signal.analysis_defaults import ANALYSIS_WINDOW_CANDIDATES
from ...ui_kit.icons import Icons
from ...ui_kit.motion import POLICY_LIGHT
from ...ui_kit.qt_lifecycle import as_weak_callable
from ...ui_kit.widgets.segmented_choice import SegmentedChoice
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from ..widgets.compact_spinbox import CompactDoubleSpinBox
from ._sampling_rate import SamplingRateField
from .._axis_defaults import z_range_for
from .heatmap_multi_menu import HeatmapSelectionMixin
from ._helpers import (
    _HeatmapColorProjection,
    CUSTOM_PRESET_SLOTS,
    _LONG_FIELD_MAX_WIDTH,
    _PRESET_KEY_TO_SLOT,
    _SHORT_FIELD_MAX_WIDTH,
    _configure_form,
    _enforce_label_widths,
    _fit_field,
    _make_axis_settings_group,
    _make_params_card,
    _no_buttons,
    _OptionalFormRow,
    apply_db_reference_partial,
    apply_db_reference_preset,
    db_reference_params,
    make_db_reference_control,
    recommend_preset_for_unit,
)
from ._effective_facts import add_action_message, attach_effective_facts_card
from .axis_card import AxisCardMixin
from .collapsible import _CollapsibleParamSection
from .presets import PresetBar


_RPM_FACTOR_TOOLTIP = (
    "把转速通道换算为电机 rpm：\n"
    "方向盘角速度(°/s) × RPM系数 = 电机 rpm。\n"
    "方向盘角速度信号通常填 4～5；已是电机 rpm 时填 1.0。"
)

_PRESERVE_CANDIDATE_SELECTION = object()


class OrderContextual(HeatmapSelectionMixin, AxisCardMixin, QWidget):
    """Order-analysis contextual: source/params/presets + compute action."""

    _AUTO_NFFT_LABEL = "自动"

    order_time_requested = pyqtSignal()
    signal_changed = pyqtSignal(str, object)  # (mode, (fid, ch) | None)
    compute_params_changed = pyqtSignal(object)
    display_params_changed = pyqtSignal(object)
    preset_committed = pyqtSignal(object)
    optional_rows_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("orderContextual")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._applying_preset = False
        self._color_projection = _HeatmapColorProjection(self)
        self._source_weighting_default = 'None'
        # Auto-NFFT preview data hook: a callable returning the available
        # revolution count for the current order signal (or None when no data
        # is loaded). Set by the main window so the displayed 自动(N) mirrors the
        # data-aware ``resolve_order_nfft`` the COT compute path uses, instead of
        # the data-blind ``samples_per_rev / order_res`` upper bound.
        self._auto_nfft_provider = None
        root = QVBoxLayout(self)
        # 2026-06-13 分析信号/谱参数 split: transparent host for two
        # full-width cards (sig_card + params_card); spacing is the gutter.
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # ---- 信号源 ----
        # 2026-04-26 R3 紧凑化 fix-2: WA_StyledBackground intentionally OFF.
        sig_card = QFrame(self)
        sig_card.setObjectName("orderSignalCard")
        sig_lay = QVBoxLayout(sig_card)
        # 2026-06-13 split: sig_card carries its own 10px inner padding.
        sig_lay.setContentsMargins(10, 8, 10, 10)
        sig_lay.setSpacing(4)
        fl = source_form = QFormLayout()
        _configure_form(fl)
        # Compatibility adapter for the committed source only.
        self.combo_sig = SearchableComboBox(self)
        self.combo_sig.hide()
        self._build_heatmap_summary(sig_lay)
        self.combo_rpm_mode = QComboBox()
        self.combo_rpm_mode.addItem("转速通道", "channel")
        self.combo_rpm_mode.addItem("手动 RPM", "manual")
        self.choice_rpm_mode = SegmentedChoice()
        self.choice_rpm_mode.bind(self.combo_rpm_mode)
        self.choice_rpm_mode.set_motion_policy(POLICY_LIGHT)
        fl.addRow(
            "转速来源:",
            _fit_field(self.choice_rpm_mode, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.combo_rpm = SearchableComboBox()
        fl.addRow("转速:", _fit_field(self.combo_rpm, max_width=_LONG_FIELD_MAX_WIDTH))
        self.spin_manual_rpm = _no_buttons(CompactDoubleSpinBox())
        self.spin_manual_rpm.setRange(1.0, 100000.0)
        self.spin_manual_rpm.setDecimals(1)
        self.spin_manual_rpm.setValue(1000.0)
        self.spin_manual_rpm.setSuffix(" rpm")
        fl.addRow(
            "转速:",
            _fit_field(self.spin_manual_rpm, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.spin_fs = _no_buttons(SamplingRateField())
        self._signal_fs = None
        self.spin_fs.valueChanged.connect(self._on_fs_edited)
        fs_field = _fit_field(self.spin_fs, max_width=_SHORT_FIELD_MAX_WIDTH)
        fl.addRow("Fs:", self._heatmap_fs_field(fs_field))
        self.spin_rf = _no_buttons(CompactDoubleSpinBox())
        self.spin_rf.setRange(0.0001, 10000)
        self.spin_rf.setDecimals(4)
        self.spin_rf.setValue(1)
        self.spin_rf.setToolTip(_RPM_FACTOR_TOOLTIP)
        fl.addRow("RPM系数:", _fit_field(self.spin_rf, max_width=_SHORT_FIELD_MAX_WIDTH))
        sig_lay.addLayout(fl)
        self._time_range_slot = QVBoxLayout()
        self._time_range_slot.setContentsMargins(0, 0, 0, 0)
        self._time_range_slot.setSpacing(0)
        sig_lay.addLayout(self._time_range_slot)
        root.addWidget(sig_card)

        # 2026-06-13 split: lower full-width tinted panel (谱参数 + 预设配置).
        params_card, params_lay = _make_params_card(self, "orderParamsCard")

        g = QGroupBox("谱参数")
        fl = QFormLayout(g)
        _configure_form(fl)
        self.spin_mo = _no_buttons(QSpinBox())
        self.spin_mo.setRange(1, 100)
        self.spin_mo.setValue(20)
        self.spin_mo.setToolTip('分析的最高阶次；越大覆盖越宽、计算量越大。')
        fl.addRow("最大阶次:", _fit_field(self.spin_mo))
        self.spin_order_res = _no_buttons(CompactDoubleSpinBox())
        self.spin_order_res.setRange(0.01, 1.0)
        self.spin_order_res.setValue(0.1)
        self.spin_order_res.setSingleStep(0.05)
        self.spin_order_res.setToolTip(
            '自动 NFFT 时反向驱动点数：越小阶次轴越细，需更多转数；\n'
            '手动 NFFT 时只定输出插值网格，不增加信息。'
        )
        fl.addRow("阶次分辨率:", _fit_field(self.spin_order_res))
        self.spin_time_res = _no_buttons(CompactDoubleSpinBox())
        self.spin_time_res.setRange(0.01, 1.0)
        self.spin_time_res.setValue(0.05)
        self.spin_time_res.setSuffix(" s")
        self.spin_time_res.setToolTip(
            '阶次谱图时间轴步长：越小时间越细、\n计算量越大；分析窗不变，不影响阶次细度。'
        )
        fl.addRow("时间分辨率:", _fit_field(self.spin_time_res))
        # 2026-08-03: order gains the same 窗函数 picker FFT / FFT-vs-Time
        # already expose. COT resolves it through ``get_analysis_window`` just
        # like the other two methods, and the order built-in presets declare a
        # ``window`` — without a visible control the 频率 preset silently kept
        # computing with the hanning fallback while batch used flattop.
        # Option list + tooltip are copied verbatim from FFTContextual so the
        # three panels stay one vocabulary; 窗函数 sits directly above the NFFT
        # row there, and does here too.
        self.combo_win = QComboBox()
        self.combo_win.addItems(list(ANALYSIS_WINDOW_CANDIDATES))
        self.combo_win.setToolTip('抑制频谱泄漏：flattop 幅值最准、\nhanning 最均衡、blackman 旁瓣最低。')
        fl.addRow(
            "窗函数:",
            _fit_field(self.combo_win, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.combo_nfft = QComboBox()
        self.combo_nfft.addItems([
            self._AUTO_NFFT_LABEL, '512', '1024', '2048', '4096', '8192', '16384'
        ])
        self.combo_nfft.setCurrentText(self._AUTO_NFFT_LABEL)
        self.combo_nfft.setToolTip(
            '越大阶次轴采样越密、计算量越高。\n'
            '「自动」由阶次分辨率与可用转数决定；手动固定时，阶次分辨率只定插值网格。'
        )
        fl.addRow("FFT点数:", _fit_field(self.combo_nfft))
        self.combo_weighting = QComboBox()
        self.combo_weighting.addItems(['None', 'A'])
        self.combo_weighting.setCurrentText('None')
        self.combo_weighting.setToolTip(
            'A 计权（IEC 61672）：相对加权频谱，非绝对 dB SPL'
        )
        self.choice_weighting = SegmentedChoice()
        self.choice_weighting.bind(self.combo_weighting)
        self.choice_weighting.set_motion_policy(POLICY_LIGHT)
        fl.addRow(
            "频率加权:",
            _fit_field(self.choice_weighting, max_width=_SHORT_FIELD_MAX_WIDTH),
        )
        self.db_reference_control = make_db_reference_control(self)
        self.spin_db_ref = self.db_reference_control.editor

        # COT is now the only tracking algorithm (Wave 2 of the
        # 2026-04-28 axis-settings + COT migration plan removed the
        # frequency-domain branch). spin_samples_per_rev is therefore
        # always enabled — no companion algorithm picker gates it.
        self.spin_samples_per_rev = _no_buttons(QSpinBox())
        self.spin_samples_per_rev.setRange(64, 2048)
        self.spin_samples_per_rev.setValue(256)
        self.spin_samples_per_rev.setToolTip("COT 每转角度采样数")
        fl.addRow(
            "每转样本数:",
            _fit_field(self.spin_samples_per_rev, max_width=_SHORT_FIELD_MAX_WIDTH),
        )

        # R3 B: pin label widths and cap field widths so long Chinese
        # labels (e.g. "阶次分辨率:") never wrap or get elided when the
        # Inspector pane is narrow. _enforce_label_widths walks every form
        # in this widget after construction.
        g.setTitle("")
        # The section header already shows the title; drop the title band and
        # let the body carry a hairline top divider (see style.qss
        # #paramsSectionBody) so the expanded detail matches the mockup.
        g.setObjectName("paramsSectionBody")
        self._order_section = _CollapsibleParamSection(
            "谱参数",
            page_mode="order",
            parent=self,
        )
        self._order_section.set_body(g)
        params_lay.addWidget(self._order_section)

        # ---- 坐标轴设置 (Wave 3 of the 2026-04-28 plan; refactored to
        # use the module-level _make_axis_settings_group helper in Wave 4
        # so FFTTimeContextual can reuse the same group construction). ----
        # Replaces the old combo_amp_mode + combo_dynamic combos. The Z
        # row carries the dB ↔ Linear unit dropdown; floor/ceiling spins
        # retain the manual dB bounds when automatic color is enabled.
        axis_g = _make_axis_settings_group(
            self,
            x_label="时间 (X):", x_unit='s',
            x_default_min=0.0, x_default_max=0.0,
            y_label="阶次 (Y):", y_unit='',
            y_default_min=0.0, y_default_max=float(self.spin_mo.value()),
            z_default_floor=-50.0, z_default_ceiling=-10.0,
            z_default_auto=True,
            x_default_auto=True,
            y_default_auto=True,
            x_auto_summary="全时段",
            y_auto_summary="0 → 最大阶次",
            z_auto_summary="自动色阶",
            pre_header_rows=(("dB 参考:", self.db_reference_control),),
            amplitude_unit_row_label="幅值单位:",
            amplitude_unit_row_after_z=True,
        )
        # Order-specific clamp: spin_y_max upper bound tracks spin_mo. The
        # helper uses a generic 1e9 ceiling; tighten it here so the user
        # cannot pick a display range exceeding the max calc order.
        self.spin_y_max.setRange(0.0, float(self.spin_mo.value()))
        axis_card = self._build_axis_card(
            axis_g, "orderAxisCard", page_mode="order", unit_combo=self.combo_amp_unit,
        )

        # ---- order-specific wiring (helper already wired chk_*_auto and
        # combo_amp_unit) ----
        self.spin_mo.valueChanged.connect(self._on_max_order_changed)
        # Seed initial enabled state (per the 2026-04-26 init-sync lesson:
        # signal-only wiring leaves the spinbox enabled flags in their
        # constructor default until the user actually toggles a checkbox).
        self._sync_axis_enabled()

        # Signal-type built-in presets (频率 / 均衡 / 时间) plus a separate
        # user-owned 自定义 snapshot slot.
        self.preset_bar = PresetBar(
            'order', self._collect_preset, self._apply_preset, parent=self,
            builtin_defaults=self._builtin_preset_defaults(),
            default_params=self._collect_preset(),
            custom_slots=CUSTOM_PRESET_SLOTS,
            compare_fn=self._compare_preset,
        )
        self.preset_bar.preset_committed.connect(self.preset_committed)
        self._order_section.add_persistent(self.preset_bar)

        self.btn_ot = QPushButton("计算阶次图")
        self.btn_ot.setProperty("role", "primary")
        self.btn_ot.setMinimumHeight(32)
        self._build_heatmap_actions(self.btn_ot, self._order_section)

        self.lbl_progress = QLabel("", self.action_card)
        self.lbl_progress.hide()
        add_action_message(self.action_card.layout(), self.lbl_progress, 0)

        root.addWidget(params_card)
        root.addWidget(axis_card)
        attach_effective_facts_card(
            self,
            root,
            prefix="order",
            placeholder="尚无计算结果；点击『计算阶次图』后在此显示实际参数。",
            summary_refresh=self._refresh_order_summary,
        )
        root.addWidget(self.action_card)
        root.addStretch()

        self.btn_ot.clicked.connect(self.order_time_requested)
        self._connect_preset_param_signals()
        self._refresh_order_summary()

        # R3 B + 2026-04-26 紧凑化 fix-3: pin labels & cap fields so
        # 阶次分辨率 / 时间分辨率 / RPM分辨率 never wrap when the Inspector
        # pane is narrow, AND short numeric spinners no longer balloon when
        # the splitter widens. _SHORT_FIELD_MAX_WIDTH is enough for a 6-digit
        # spinner with the suffix, and frees space for the long Chinese
        # label column. The signal-source combos in the sig_card retain
        # their _LONG_FIELD_MAX_WIDTH cap (set explicitly above) — the cap
        # below applies only to the spec-param form.
        _enforce_label_widths(
            self,
            max_field_width=_SHORT_FIELD_MAX_WIDTH,
            unify_columns=True,
        )
        self._align_axis_rows(fl)
        # Both speed rows take the same place in the form.
        channel_row = _OptionalFormRow(source_form, self.combo_rpm)
        self._channel_rpm_rows = (
            channel_row, _OptionalFormRow(source_form, self.spin_rf),
        )
        self._manual_rpm_row = _OptionalFormRow(
            source_form, self.spin_manual_rpm, index=channel_row.index,
        )
        self.combo_rpm_mode.currentIndexChanged.connect(self._sync_rpm_mode)
        self._sync_rpm_mode()

    def time_range_layout(self):
        return self._time_range_slot

    def is_order_params_expanded(self):
        return self._order_section.is_expanded()

    def _order_summary_text(self):
        nfft_text = self.combo_nfft.currentText()
        if nfft_text == self._AUTO_NFFT_LABEL:
            nfft_text = f"{self._AUTO_NFFT_LABEL}({self._order_nfft_preview()})"
        suffix = " · 已缩短" if getattr(self, "_facts_shortened", False) else ""
        return (
            f"≤{self.spin_mo.value()}阶 · "
            f"{self.spin_order_res.value():g} · "
            f"{nfft_text}"
            f"{suffix}"
        )

    def _refresh_order_summary(self):
        self._set_committed_preview(self._order_summary_text())

    def _on_preset_param_changed(self, *_):
        if not self._applying_preset:
            self._color_projection.note_edit(self.sender())
            # Refresh baseline difference dots; do not reverse-match another slot.
            self.preset_bar.sync_match(clear_recommendation=True)
        self._refresh_order_summary()
        self.refresh_axis_summary()
        if self._applying_preset:
            return
        sender = self.sender()
        if sender in self._display_param_widgets:
            self.display_params_changed.emit(self.display_params())
        else:
            self.compute_params_changed.emit(self.compute_params())

    def _connect_preset_param_signals(self):
        for spin in (
            self.spin_mo,
            self.spin_order_res,
            self.spin_time_res,
            self.spin_samples_per_rev,
        ):
            spin.valueChanged.connect(self._on_preset_param_changed)
        self.combo_win.currentTextChanged.connect(self._on_preset_param_changed)
        self.combo_nfft.currentTextChanged.connect(self._on_preset_param_changed)
        self.combo_weighting.currentTextChanged.connect(self._on_preset_param_changed)
        for control in (
            self.spin_rf, self.combo_rpm_mode, self.spin_manual_rpm,
        ):
            signal = getattr(control, 'valueChanged', None)
            if signal is None:
                signal = control.currentTextChanged
            signal.connect(self._on_preset_param_changed)
        self.combo_rpm.currentIndexChanged.connect(self._on_preset_param_changed)
        self._display_param_widgets = (
            self.combo_amp_unit,
            self.chk_x_auto, self.spin_x_min, self.spin_x_max,
            self.chk_y_auto, self.spin_y_min, self.spin_y_max,
            self.chk_z_auto, self.spin_z_floor, self.spin_z_ceiling,
        )
        self.combo_amp_unit.currentTextChanged.connect(self._on_preset_param_changed)
        for check in (self.chk_x_auto, self.chk_y_auto, self.chk_z_auto):
            check.toggled.connect(self._on_preset_param_changed)
        for spin in (
            self.spin_x_min, self.spin_x_max,
            self.spin_y_min, self.spin_y_max,
            self.spin_z_floor, self.spin_z_ceiling,
        ):
            spin.valueChanged.connect(self._on_preset_param_changed)

    def _apply_window_value(self, value):
        i = self.combo_win.findText(str(value))
        if i >= 0:
            self.combo_win.setCurrentIndex(i)

    def _apply_weighting_value(self, value):
        target = 'A' if str(value).upper() == 'A' else 'None'
        i = self.combo_weighting.findText(target)
        if i >= 0:
            self.combo_weighting.setCurrentIndex(i)

    def set_weighting_default(self, mode):
        if self._applying_preset:
            return
        self._source_weighting_default = (
            'A' if str(mode).upper() == 'A' else 'None'
        )
        self._apply_weighting_value(self._source_weighting_default)

    def source_weighting_default(self):
        return self._source_weighting_default

    # ---- 2026-04-28: axis settings group helpers (Wave 3 introduced; row-
    # builder lifted to module level in Wave 4 — see _make_axis_settings_group).
    def _sync_axis_enabled(self):
        """Toggle each axis row between auto summary and manual bounds."""
        for key in ('x', 'y', 'z'):
            parts = self._axis_row_parts[key]
            auto = parts['checkbox'].isChecked()
            parts['stack'].setCurrentWidget(
                parts['summary_page'] if auto else parts['manual_page']
            )
            parts['summary_page'].setVisible(auto)
            parts['manual_page'].setVisible(not auto)
            parts['summary'].setVisible(auto)
            for w in (parts['spin_min'], parts['arrow'], parts['spin_max']):
                w.setVisible(not auto)
            for s in (parts['spin_min'], parts['spin_max']):
                s.setEnabled(not auto)
        self.refresh_axis_summary()

    def _on_amp_unit_changed(self, text):
        """Switching dB↔Linear forces z_auto on AND resets z_floor/z_ceiling
        to the new unit's defaults so the previous unit's numeric range
        cannot bleed into the new unit. Per the
        2026-05-01-codex-review-fixes-design.md spec §1.4 contract.

        Order matters: chk_z_auto must be set to True FIRST so that
        ``_sync_axis_enabled`` (called at the end) sees the auto-on state
        and disables both spinboxes.
        """
        self._color_projection.clear()
        floor, ceiling = z_range_for(text)
        widgets = (self.chk_z_auto, self.spin_z_floor, self.spin_z_ceiling)
        blocked = [widget.blockSignals(True) for widget in widgets]
        try:
            self.chk_z_auto.setChecked(True)
            self.spin_z_floor.setValue(floor)
            self.spin_z_ceiling.setValue(ceiling)
        finally:
            for widget, previous in zip(widgets, blocked):
                widget.blockSignals(previous)
        # The amplitude combo publishes one complete display update after this
        # slot. Intermediate bounds can cross and are never separate Z edits.
        self._sync_axis_enabled()

    def _on_max_order_changed(self, val):
        """Clamp spin_y_max upper bound to <= spin_mo (max calc order)."""
        self.spin_y_max.setMaximum(float(val))
        if self.spin_y_max.value() > float(val):
            self.spin_y_max.setValue(float(val))

    def set_auto_nfft_provider(self, provider):
        """Register the available-revolutions hook for the auto-NFFT preview.

        ``provider`` is a zero-arg callable returning the revolution count of
        the current order signal (float) or ``None`` when no usable data is
        loaded. Passing ``None`` clears the hook (reverts to the naive preview).
        Refreshes the collapsed summary so the displayed 自动(N) updates at once.
        Bound methods are held weakly so the contextual cannot keep MainWindow
        alive past teardown.
        """
        self._auto_nfft_provider = as_weak_callable(provider)
        self._refresh_order_summary()

    def _order_nfft_preview(self):
        from ...signal import ceil_pow2, resolve_order_nfft

        samples_per_rev = float(self.spin_samples_per_rev.value())
        order_res = float(self.spin_order_res.value())
        revs = None
        if self._auto_nfft_provider is not None:
            try:
                revs = self._auto_nfft_provider()
            except Exception:
                revs = None
        if revs is not None and math.isfinite(revs) and revs > 0.0:
            # Data-aware: mirror _order_mixin._resolve_order_effective_params —
            # n_angle = samples_per_rev * revolutions, then the shared resolver.
            n_angle = max(1, int(round(samples_per_rev * float(revs))))
            return int(
                resolve_order_nfft(
                    samples_per_rev, order_res, n_angle, overlap=0.75
                )
            )
        # No data loaded → naive upper bound (data-blind, legacy fallback).
        nfft = ceil_pow2(samples_per_rev / order_res)
        return int(min(max(nfft, 256), 16384))

    # Signal-type built-in preset params (信号专家 校核定稿 — do NOT alter the
    # numeric values). Order presets DO carry a ``window`` field, aligned
    # one-for-one with the fft / fft_time presets (频率 -> flattop, 均衡 /
    # 时间 -> hanning); it round-trips through combo_win and reaches COT via
    # get_params() -> COTParams.window. Amplitude axis is the legacy
    # ``amplitude_mode`` token ('Amplitude' / 'Amplitude dB') reverse-mapped
    # onto combo_amp_unit.
    _SIGNAL_BUILTIN_PRESETS = {
        preset.key: preset.params_copy()
        for preset in list_builtin_presets('order_time')
    }

    def _builtin_preset_defaults(self):
        return {
            preset.slot: {
                'display_name': preset.display_name,
                'params': preset.params_copy(),
            }
            for preset in list_builtin_presets('order_time')
        }

    def set_recommended_for_unit(self, unit):
        """Highlight the preset slot recommended for ``unit`` (or clear).

        Missing or unrecognized units clear the highlight rather than
        picking a default slot.
        """
        key = recommend_preset_for_unit(unit)
        if key is None:
            self.preset_bar.set_recommended(None)
            return
        self.preset_bar.set_recommended(_PRESET_KEY_TO_SLOT[key], unit=unit)

    def _collect_preset(self):
        return dict(
            rpm_factor=self.spin_rf.value(),
            max_order=self.spin_mo.value(),
            order_res=self.spin_order_res.value(),
            time_res=self.spin_time_res.value(),
            window=self.combo_win.currentText(),
            nfft=self.combo_nfft.currentText(),
            nfft_mode=(
                'auto'
                if self.combo_nfft.currentText() == self._AUTO_NFFT_LABEL
                else 'fixed'
            ),
            amplitude_mode=(
                'Amplitude dB' if self.combo_amp_unit.currentText() == 'dB'
                else 'Amplitude'
            ),
            **db_reference_params(self.db_reference_control),
            samples_per_rev=int(self.spin_samples_per_rev.value()),
            x_auto=bool(self.chk_x_auto.isChecked()),
            x_min=float(self.spin_x_min.value()),
            x_max=float(self.spin_x_max.value()),
            y_auto=bool(self.chk_y_auto.isChecked()),
            y_min=float(self.spin_y_min.value()),
            y_max=float(self.spin_y_max.value()),
            **self._color_projection.params(),
            rpm_mode=self.rpm_mode(),
            manual_rpm=self.manual_rpm(),
        )

    def _apply_preset(self, d):
        before_compute = self.compute_params()
        before_display = self.display_params()
        source_patch = self.preset_bar.applied_source_patch()
        if source_patch is None:
            source_patch = d
        changes_z = any(
            key in source_patch for key in ('z_auto', 'z_floor', 'z_ceiling', 'dynamic')
        )
        if changes_z:
            self._color_projection.prepare_restore(d)
        self._applying_preset = True
        try:
            self._apply_preset_values(d)
            if changes_z:
                self._color_projection.remember_restored(d)
        finally:
            self._applying_preset = False
            self._refresh_order_summary()
        self.preset_bar.sync_match()
        self._color_projection.note_preset(source_patch)
        self._emit_param_deltas(before_compute, before_display)

    def _apply_preset_values(self, d):
        if 'rpm_factor' in d:
            self.spin_rf.setValue(float(d['rpm_factor']))
        if 'rpm_mode' in d:
            self.set_rpm_mode(d['rpm_mode'])
        if 'manual_rpm' in d:
            try:
                self.spin_manual_rpm.setValue(float(d['manual_rpm']))
            except (TypeError, ValueError):
                pass
        if 'max_order' in d:
            self.spin_mo.setValue(int(d['max_order']))
        if 'order_res' in d:
            self.spin_order_res.setValue(float(d['order_res']))
        if 'time_res' in d:
            self.spin_time_res.setValue(float(d['time_res']))
        self._apply_window_value(d.get('window', 'hanning'))
        if 'nfft' in d:
            if (
                d.get('nfft_mode') == 'auto'
                or d['nfft'] is None
                or str(d['nfft']) == self._AUTO_NFFT_LABEL
            ):
                i = self.combo_nfft.findText(self._AUTO_NFFT_LABEL)
            else:
                i = self.combo_nfft.findText(str(d['nfft']))
            if i >= 0:
                self.combo_nfft.setCurrentIndex(i)
        if 'samples_per_rev' in d:
            try:
                self.spin_samples_per_rev.setValue(int(d['samples_per_rev']))
            except (TypeError, ValueError):
                pass
        apply_db_reference_preset(self.db_reference_control, d)
        # Weighting is live consumer state. Inspector presets — builtin and
        # custom — never apply it, including leftover keys in older snapshots.
        # ---- Wave 3 (2026-04-28 plan): legacy + new axis-key compat ----
        # Legacy 'dynamic' key compat — translate to z_floor/ceiling/auto.
        # Preferred path: explicit z_floor/ceiling/auto keys override the
        # legacy translation when both are present.
        if 'dynamic' in d and 'z_floor' not in d:
            raw = str(d['dynamic'])
            if raw == 'Auto':
                self.chk_z_auto.setChecked(True)
            else:
                try:
                    n = float(raw.replace('dB', '').strip())
                    self.chk_z_auto.setChecked(False)
                    self.spin_z_floor.setValue(-abs(n))
                    self.spin_z_ceiling.setValue(0.0)
                except ValueError:
                    pass
        # Legacy 'amplitude_mode' key compat — translate to combo_amp_unit.
        # blockSignals so this does NOT trip _on_amp_unit_changed and force
        # z_auto on (which would clobber the dynamic-derived floor/ceiling
        # we just set).
        if 'amplitude_mode' in d:
            val = str(d['amplitude_mode'])
            target = 'dB' if 'dB' in val else 'Linear'
            i = self.combo_amp_unit.findText(target)
            if i >= 0:
                self.combo_amp_unit.blockSignals(True)
                self.combo_amp_unit.setCurrentIndex(i)
                self.combo_amp_unit.blockSignals(False)
                self.choice_amp_unit.sync_from_bound_combo()
        # Apply new axis keys directly when present (preferred path).
        for key, attr in (
            ('z_auto', 'chk_z_auto'), ('y_auto', 'chk_y_auto'), ('x_auto', 'chk_x_auto'),
        ):
            if key in d:
                getattr(self, attr).setChecked(bool(d[key]))
        for key, attr in (
            ('z_floor', 'spin_z_floor'), ('z_ceiling', 'spin_z_ceiling'),
            ('y_min', 'spin_y_min'), ('y_max', 'spin_y_max'),
            ('x_min', 'spin_x_min'), ('x_max', 'spin_x_max'),
        ):
            if key in d:
                try:
                    getattr(self, attr).setValue(float(d[key]))
                except (TypeError, ValueError):
                    pass
        self._sync_axis_enabled()

    def _on_sig_index_changed(self):
        self.signal_changed.emit('order', self.combo_sig.currentData())

    def set_signal_candidates(
        self, candidates, *, selected=_PRESERVE_CANDIDATE_SELECTION,
    ):
        # Preserve the user's current selection across repopulation —
        # see FFTContextual.set_signal_candidates for the same fix
        # (commit 0132253 missed FFT/Order panels).
        prev = (
            self.combo_sig.currentData()
            if selected is _PRESERVE_CANDIDATE_SELECTION else selected
        )
        old = self.combo_sig.blockSignals(True)
        try:
            self.combo_sig.replace_candidate_rows(candidates)
            keep_idx = -1
            for i in range(self.combo_sig.count()):
                if prev is not None and self.combo_sig.itemData(i) == prev:
                    keep_idx = i
            # No prior selection to preserve -> leave the combo unselected (-1)
            # rather than defaulting to the first signal; see
            # FFTContextual.set_signal_candidates for the phantom-default rationale.
            self.combo_sig.setCurrentIndex(keep_idx)
        finally:
            self.combo_sig.blockSignals(old)
        try:
            self.combo_sig.currentIndexChanged.disconnect(self._on_sig_index_changed)
        except TypeError:
            pass
        self.combo_sig.currentIndexChanged.connect(self._on_sig_index_changed)

    def set_rpm_candidates(
        self, candidates, *, selected=_PRESERVE_CANDIDATE_SELECTION,
    ):
        # Preserve current rpm selection — same regression class as
        # set_signal_candidates above.
        prev = (
            self.combo_rpm.currentData()
            if selected is _PRESERVE_CANDIDATE_SELECTION else selected
        )
        rows = [("请选择转速通道", None), *candidates]
        old = self.combo_rpm.blockSignals(True)
        try:
            self.combo_rpm.replace_candidate_rows(rows)
            keep_idx = 0
            for i in range(1, self.combo_rpm.count()):
                if prev is not None and self.combo_rpm.itemData(i) == prev:
                    keep_idx = i
                    break
            self.combo_rpm.setCurrentIndex(keep_idx)
        finally:
            self.combo_rpm.blockSignals(old)

    def current_signal(self):
        return self.combo_sig.currentData()

    def current_rpm(self):
        if self.rpm_mode() == "manual":
            return None
        return self.combo_rpm.currentData()

    def rpm_mode(self):
        return self.combo_rpm_mode.currentData() or "channel"

    def set_rpm_mode(self, mode):
        target = "manual" if str(mode) == "manual" else "channel"
        idx = self.combo_rpm_mode.findData(target)
        if idx >= 0:
            self.combo_rpm_mode.setCurrentIndex(idx)
        self._sync_rpm_mode()

    def manual_rpm(self):
        return float(self.spin_manual_rpm.value())

    def _sync_rpm_mode(self):
        manual = self.rpm_mode() == "manual"
        self.combo_rpm.setEnabled(not manual)
        self.spin_rf.setEnabled(not manual)
        self.spin_manual_rpm.setEnabled(manual)
        # Remove before adding, so the shared place in the form is free.
        rows = [(row, not manual) for row in self._channel_rpm_rows]
        rows.append((self._manual_rpm_row, manual))
        rows.sort(key=lambda item: item[1])
        if any([row.set_present(present) for row, present in rows]):
            self.optional_rows_changed.emit()

    def fs(self):
        if self.spin_fs.isReadOnly():
            return self.spin_fs.sampling_rate()
        return self.spin_fs.value() if self._signal_fs is None else self._signal_fs

    def _on_fs_edited(self):
        self._signal_fs = None

    def _restore_signal_fs(self, fs):
        # Keep the signal's full precision until the user edits the rounded
        # field. A View switch/save must not change a queued request's Fs.
        if self.spin_fs.minimum() <= fs <= self.spin_fs.maximum():
            with QSignalBlocker(self.spin_fs):
                self.spin_fs.setValue(fs)
            self._signal_fs = fs

    def set_fs(self, fs):
        self._restore_signal_fs(float(fs))
        # Source/Fs change is the data-context hook: repaint the collapsed
        # summary so the data-aware 自动(N) tracks the new selection (mirrors
        # FFTTimeContextual.set_fs).
        self._refresh_order_summary()

    def rpm_factor(self):
        return self.spin_rf.value()

    def compute_params(self):
        nfft_text = self.combo_nfft.currentText()
        if nfft_text == self._AUTO_NFFT_LABEL:
            nfft = None
            nfft_mode = 'auto'
            nfft_effective = None
            nfft_preview = self._order_nfft_preview()
        else:
            nfft = int(nfft_text)
            nfft_mode = 'fixed'
            nfft_effective = nfft
            nfft_preview = nfft
        return dict(
            max_order=self.spin_mo.value(),
            order_res=self.spin_order_res.value(),
            time_res=self.spin_time_res.value(),
            # _order_mixin builds COTParams from compute_params(), so
            # ``window`` has to ride on this dict for the picker to reach the
            # analysis; it is also a registered cache-key field there, so
            # switching windows forces a recompute.
            window=self.combo_win.currentText(),
            nfft=nfft,
            nfft_mode=nfft_mode,
            nfft_preview=nfft_preview,
            nfft_effective=nfft_effective,
            rpm_factor=self.spin_rf.value(),
            rpm_mode=self.rpm_mode(),
            manual_rpm=self.manual_rpm(),
            fs=self.fs(),
            weighting=self.combo_weighting.currentText(),
            samples_per_rev=int(self.spin_samples_per_rev.value()),
        )

    def display_params(self):
        return dict(
            **db_reference_params(self.db_reference_control),
            amplitude_mode=(
                'Amplitude dB' if self.combo_amp_unit.currentText() == 'dB'
                else 'Amplitude'
            ),
            x_auto=bool(self.chk_x_auto.isChecked()),
            x_min=float(self.spin_x_min.value()),
            x_max=float(self.spin_x_max.value()),
            y_auto=bool(self.chk_y_auto.isChecked()),
            y_min=float(self.spin_y_min.value()),
            y_max=float(self.spin_y_max.value()),
            **self._color_projection.params(),
        )

    def current_params(self):
        return {**self.compute_params(), **self.display_params()}

    def get_params(self):
        """Compatibility name for the complete, View-persistent payload."""
        return self.current_params()

    def _emit_param_deltas(self, before_compute, before_display):
        compute = self.compute_params()
        display = self.display_params()
        if compute != before_compute:
            self.compute_params_changed.emit(compute)
        if display != before_display:
            self.display_params_changed.emit(display)

    def project_color_levels(self, auto, lo, hi, *, requested=None, binding=None):
        """Show resolved levels, keeping the owner request for preset comparison."""
        projected = self._color_projection.project(
            auto, lo, hi, requested=requested, binding=binding,
        )
        if projected:
            self.preset_bar.sync_match()
        return projected

    def _compare_preset(self):
        params = self._collect_preset()
        requested = self._color_projection.comparison_request()
        if requested is not None:
            for key in ('z_auto', 'z_floor', 'z_ceiling'):
                if key in requested:
                    params[key] = requested[key]
                else:
                    params.pop(key, None)
            # The legacy alias must not reinstate an effective Z window when
            # the owning request has no explicit Z fields.
            params.pop('dynamic', None)
        return params

    def color_policy_projection(self):
        """Return the exact display projection, or None after a restore."""
        return self._color_projection.projection()

    def consume_color_policy_edit(self):
        """Take the explicit Z edit once, preserving untouched precision."""
        return self._color_projection.consume_edit()

    def apply_params(self, d):
        """Restore inspector widgets without emitting display/compute signals.

        A live colorbar drag echoes ``z_auto`` / ``z_floor`` / ``z_ceiling``
        through this method; emitting ``display_params_changed`` here would
        replot the heatmap and rewrite ColorBarItem.lo_prv mid-drag.
        """
        self._color_projection.prepare_restore(d)
        self._applying_preset = True
        try:
            self._apply_params_unlocked(d)
            self._color_projection.remember_restored(d)
        finally:
            self._applying_preset = False
        self.preset_bar.sync_match()

    def _apply_params_unlocked(self, d):
        if 'fs' in d:
            # Navigation may have left the RPM file's rate in the Inspector.
            # Restore the signal rate before a switch or save captures it again.
            try:
                fs = float(d['fs'])
            except (TypeError, ValueError, OverflowError):
                fs = None
            if fs is not None:
                self._restore_signal_fs(fs)
        if 'max_order' in d:
            try:
                self.spin_mo.setValue(int(d['max_order']))
            except (TypeError, ValueError):
                pass
        if 'order_res' in d:
            try:
                self.spin_order_res.setValue(float(d['order_res']))
            except (TypeError, ValueError):
                pass
        if 'time_res' in d:
            try:
                self.spin_time_res.setValue(float(d['time_res']))
            except (TypeError, ValueError):
                pass
        if 'rpm_mode' in d:
            self.set_rpm_mode(d['rpm_mode'])
        if 'manual_rpm' in d:
            try:
                self.spin_manual_rpm.setValue(float(d['manual_rpm']))
            except (TypeError, ValueError):
                pass
        self._apply_window_value(d.get('window', 'hanning'))
        if 'nfft' in d:
            if (
                d.get('nfft_mode') == 'auto'
                or d['nfft'] is None
                or str(d['nfft']) == self._AUTO_NFFT_LABEL
            ):
                i = self.combo_nfft.findText(self._AUTO_NFFT_LABEL)
            else:
                i = self.combo_nfft.findText(str(d['nfft']))
            if i >= 0:
                self.combo_nfft.setCurrentIndex(i)
        # ---- Wave 3 (2026-04-28 plan): new axis fields (preferred path) ----
        for key, attr in (
            ('x_auto', 'chk_x_auto'),
            ('y_auto', 'chk_y_auto'),
            ('z_auto', 'chk_z_auto'),
        ):
            if key in d:
                getattr(self, attr).setChecked(bool(d[key]))
        for key, attr in (
            ('x_min', 'spin_x_min'), ('x_max', 'spin_x_max'),
            ('y_min', 'spin_y_min'), ('y_max', 'spin_y_max'),
            ('z_floor', 'spin_z_floor'), ('z_ceiling', 'spin_z_ceiling'),
        ):
            if key in d:
                try:
                    getattr(self, attr).setValue(float(d[key]))
                except (TypeError, ValueError):
                    pass

        # amplitude_mode → combo_amp_unit (blockSignals so the unit-toggle
        # handler does not flip z_auto on and stomp explicit z_floor/ceiling
        # values arriving in the same dict).
        if 'amplitude_mode' in d:
            val = str(d['amplitude_mode'])
            target = 'dB' if 'dB' in val else 'Linear'
            i = self.combo_amp_unit.findText(target)
            if i >= 0:
                self.combo_amp_unit.blockSignals(True)
                self.combo_amp_unit.setCurrentIndex(i)
                self.combo_amp_unit.blockSignals(False)
                self.choice_amp_unit.sync_from_bound_combo()

        # Legacy 'dynamic' key compat — translate to z_floor/ceiling/auto.
        # The new explicit z_floor key (already applied above) takes
        # precedence; we only fall through to dynamic when z_floor is
        # absent.
        if 'dynamic' in d and 'z_floor' not in d:
            raw = str(d['dynamic'])
            if raw == 'Auto':
                self.chk_z_auto.setChecked(True)
            else:
                try:
                    n = float(raw.replace('dB', '').strip())
                    self.chk_z_auto.setChecked(False)
                    self.spin_z_floor.setValue(-abs(n))
                    self.spin_z_ceiling.setValue(0.0)
                except ValueError:
                    pass

        # Wave 2 (2026-04-28 plan): the algorithm round-trip was dropped
        # along with combo_algorithm. Legacy presets carrying an
        # 'algorithm' key are silently ignored — Wave 6's preset-IO
        # migration covers the on-disk shape.
        if 'samples_per_rev' in d:
            try:
                self.spin_samples_per_rev.setValue(int(d['samples_per_rev']))
            except (TypeError, ValueError):
                pass
        apply_db_reference_partial(self.db_reference_control, d)
        if 'weighting' in d:
            self._apply_weighting_value(d['weighting'])

        self._sync_axis_enabled()

    def reset_to_defaults(self):
        """Restore construction-time defaults for a blank analysis View."""
        bar = getattr(self, 'preset_bar', None)
        defaults = getattr(bar, '_default_params', None) if bar is not None else None
        if isinstance(defaults, dict) and defaults:
            self.apply_params(dict(defaults))

    def set_progress(self, text):
        self.lbl_progress.setText(text)
        self.lbl_progress.setVisible(bool(text))
