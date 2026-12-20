"""Window-local preferences for live frequency-domain cursors."""

from PyQt5.QtCore import Qt, QSignalBlocker, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout,
)

from ...ui_kit.dialog_geometry import fit_popover
from ..cursor_display_model import FftCursorDisplayOptions, FrfCursorDisplayOptions
from ..widgets.pill_switch import PillSwitch, PillSwitchLabel
from .cursor_display import CursorPopoverFrame


class _FrequencyCursorPopover(CursorPopoverFrame):
    options_changed = pyqtSignal(object)
    visibility_changed = pyqtSignal(object)

    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel(self.title, self)
        title.setObjectName("cursorDisplayPopoverTitle")
        header.addWidget(title, 1)
        close = QToolButton(self)
        close.setText("×")
        close.setProperty("role", "quiet")
        close.setAccessibleName("关闭游标设置")
        close.setFixedSize(22, 22)
        close.clicked.connect(self.hide)
        header.addWidget(close)
        layout.addLayout(header)

        ring = PillSwitch(self, accessible_name=self._mark_label)
        ring.setFocusPolicy(Qt.StrongFocus)
        ring.toggled.connect(self._on_toggle)
        self._checks = {self._mark_key: ring}
        row = QHBoxLayout()
        row.addWidget(PillSwitchLabel(
            self._mark_label, ring, self, object_name="cursorDisplayRingLabel",
        ))
        row.addStretch()
        row.addWidget(ring)
        layout.addLayout(row)
        self._dual = None
        self._add_options()
        self.set_options(self._options_type())

    def _dual_section(self):
        self._dual = QFrame(self)
        layout = QVBoxLayout(self._dual)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.layout().addWidget(self._dual)
        divider = QFrame(self)
        divider.setObjectName("cursorDisplayDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        group = QLabel("双游标", self)
        group.setObjectName("cursorDisplayPopoverGroup")
        layout.addWidget(group)

    def _note(self, text):
        note = QLabel(text, self)
        note.setObjectName("cursorDisplayPopoverNote")
        self._dual.layout().addWidget(note)

    def _add_row(self, heading, controls):
        row = QHBoxLayout()
        row.setSpacing(5)
        label = QLabel(heading, self)
        label.setObjectName("cursorDisplayOptionTitle")
        label.setMinimumWidth(52)
        row.addWidget(label)
        for name, text in controls:
            check = QCheckBox(text, self)
            # Cocoa subtracts native checkbox margins. These styled controls
            # paint to the full widget edge, so those margins would overlap.
            check.setAttribute(Qt.WA_LayoutUsesWidgetRect)
            check.setObjectName("cursorDisplayOption")
            check.setAccessibleName(f"{heading} {text}")
            check.setFocusPolicy(Qt.StrongFocus)
            check.toggled.connect(self._on_toggle)
            self._checks[name] = check
            row.addWidget(check)
        row.addStretch()
        host = self if self._dual is None else self._dual
        host.layout().addLayout(row)

    def checkbox(self, name):
        return self._checks[name]

    def options(self):
        return self._options

    def set_options(self, options):
        self._options = options
        for name, check in self._checks.items():
            with QSignalBlocker(check):
                check.setChecked(getattr(options, name))
        self._update_enabled(options)

    def _on_toggle(self):
        self.set_options(self._options_type(**{
            name: check.isChecked() for name, check in self._checks.items()
        }))
        self.options_changed.emit(self._options)

    def show_for(self, button):
        self.ensurePolished()
        self.layout().activate()
        size = self.sizeHint().expandedTo(self.minimumSizeHint())
        fit_popover(self, button, preferred=(max(size.width(), self.minimumWidth()), size.height()))
        self.show()
        self._checks[self._mark_key].setFocus()
        self.visibility_changed.emit(self.frameGeometry())

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(None)

    def mousePressEvent(self, event):
        if not self.rect().contains(event.pos()):
            self.setAttribute(Qt.WA_NoMouseReplay)
            self.hide()
            event.accept()
            return
        super().mousePressEvent(event)


class FrfCursorPopover(_FrequencyCursorPopover):
    title = "频响游标设置"
    _metrics = ("magnitude", "phase", "coherence")
    _mark_key = "show_rings"
    _mark_label = "吸附点圆圈"
    _options_type = FrfCursorDisplayOptions

    def _add_options(self):
        self._add_row("读数显示", (
            ("show_magnitude", "幅值"), ("show_phase", "相位"),
            ("show_coherence", "相干性"),
        ))
        self._dual_section()
        self._add_row("差值", (
            ("show_delta_frequency", "Δf"), ("show_delta_magnitude", "Δ幅值"),
            ("show_delta_phase", "Δ相位"), ("show_delta_coherence", "Δ相干性"),
        ))
        self._add_row("幅值极值", (
            ("show_max_point", "最大点"), ("show_min_point", "最小点"),
        ))
        self._note("极值仅标记当前输出在 A、B 之间的频点。")

    def _update_enabled(self, options):
        enabled = [m for m in self._metrics if getattr(options, "show_" + m)]
        for metric in self._metrics:
            check = self._checks["show_" + metric]
            check.setEnabled(enabled != [metric])
            check.setToolTip("" if check.isEnabled() else "至少保留一项读数")
            self._checks["show_delta_" + metric].setEnabled(check.isChecked())


class FftCursorPopover(_FrequencyCursorPopover):
    title = "频谱游标设置"
    _mark_key = "show_dots"
    _mark_label = "显示游标圆点"
    _options_type = FftCursorDisplayOptions

    def _add_options(self):
        self._add_curve_hover_switch()
        self._add_row("频率读数", (
            ("show_frequency", "Hz"), ("show_bin", "频点序号"),
        ))
        self._dual_section()
        self._add_row("差值", (
            ("show_delta_frequency", "Δf"), ("show_delta_amplitude", "Δ幅值"),
        ))
        self._add_row("区间标记", (("show_max_point", "最大幅值"),))
        self._note("序号按首条频谱从 0 计。差值为 B − A。\n最大幅值取所有曲线在 A、B 间的频点，含两端。")

    def set_cursor_mode(self, mode):
        self._dual.setVisible(mode == "dual")

    def _update_enabled(self, options):
        self._checks["show_frequency"].setEnabled(options.show_bin)
        self._checks["show_bin"].setEnabled(options.show_frequency)
