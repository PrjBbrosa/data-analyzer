"""Window-local preferences for the live frequency response cursor."""

from PyQt5.QtCore import Qt, QSignalBlocker, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout,
)

from ...ui_kit.dialog_geometry import fit_popover
from ..cursor_display_model import FrfCursorDisplayOptions
from ..widgets.pill_switch import PillSwitch, PillSwitchLabel
from .cursor_display import CursorPopoverFrame


class FrfCursorPopover(CursorPopoverFrame):
    options_changed = pyqtSignal(object)
    visibility_changed = pyqtSignal(object)
    _metrics = ("magnitude", "phase", "coherence")

    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel("频响游标设置", self)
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

        ring = PillSwitch(self, accessible_name="吸附点圆圈")
        ring.setFocusPolicy(Qt.StrongFocus)
        ring.toggled.connect(self._on_toggle)
        self._checks = {"show_rings": ring}
        row = QHBoxLayout()
        row.addWidget(PillSwitchLabel(
            "吸附点圆圈", ring, self, object_name="cursorDisplayRingLabel",
        ))
        row.addStretch()
        row.addWidget(ring)
        layout.addLayout(row)
        self._add_row("读数显示", (
            ("show_magnitude", "幅值"), ("show_phase", "相位"),
            ("show_coherence", "相干性"),
        ))
        divider = QFrame(self)
        divider.setObjectName("cursorDisplayDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        group = QLabel("双游标", self)
        group.setObjectName("cursorDisplayPopoverGroup")
        layout.addWidget(group)
        self._add_row("差值", (
            ("show_delta_frequency", "Δf"), ("show_delta_magnitude", "Δ幅值"),
            ("show_delta_phase", "Δ相位"), ("show_delta_coherence", "Δ相干性"),
        ))
        self._add_row("幅值极值", (
            ("show_max_point", "最大点"), ("show_min_point", "最小点"),
        ))
        note = QLabel("极值仅标记当前输出在 A、B 之间的频点。", self)
        note.setObjectName("cursorDisplayPopoverNote")
        layout.addWidget(note)
        self.set_options(FrfCursorDisplayOptions())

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
        self.layout().addLayout(row)

    def checkbox(self, name):
        return self._checks[name]

    def options(self):
        return self._options

    def set_options(self, options):
        self._options = options
        for name, check in self._checks.items():
            with QSignalBlocker(check):
                check.setChecked(getattr(options, name))
        enabled = [m for m in self._metrics if getattr(options, "show_" + m)]
        for metric in self._metrics:
            check = self._checks["show_" + metric]
            check.setEnabled(enabled != [metric])
            check.setToolTip("" if check.isEnabled() else "至少保留一项读数")
            self._checks["show_delta_" + metric].setEnabled(check.isChecked())

    def _on_toggle(self):
        self.set_options(FrfCursorDisplayOptions(**{
            name: check.isChecked() for name, check in self._checks.items()
        }))
        self.options_changed.emit(self._options)

    def show_for(self, button):
        self.ensurePolished()
        self.layout().activate()
        size = self.sizeHint().expandedTo(self.minimumSizeHint())
        fit_popover(self, button, preferred=(max(size.width(), self.minimumWidth()), size.height()))
        self.show()
        self._checks["show_rings"].setFocus()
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
