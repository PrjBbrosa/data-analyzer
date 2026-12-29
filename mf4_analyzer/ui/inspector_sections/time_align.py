"""Time alignment controls. Only explicit edits publish a change."""
from functools import partial
from math import ceil, isfinite, log10
from sys import float_info

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QValidator
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)

from ...ui_kit.page_accent import set_page_accent
from ..time_alignment import shift_text
from ..widgets.compact_spinbox import CompactDoubleSpinBox, no_buttons
from ..widgets.elided_label import ElidedLabel


def _digits(interval):
    return min(6, max(3, ceil(-log10(interval)))) if interval and interval > 0 else 3


def _seconds(text):
    try:
        value = float(text.strip().removesuffix(" s").replace("−", "-"))
    except ValueError:
        return None
    return value if isfinite(value) else None


class _ShiftEditor(CompactDoubleSpinBox):
    """The displayed precision never feeds back into the stored offset."""

    submitted = pyqtSignal(float)
    nudged = pyqtSignal(int)

    def __init__(self, parent):
        self._digits = 3
        self._pending = None
        self._current = 0.
        super().__init__(parent)
        no_buttons(self)
        self.setKeyboardTracking(False)
        self.setDecimals(17)
        self.setRange(-float_info.max, float_info.max)
        self.setAlignment(Qt.AlignRight)
        self.setSuffix(" s")
        self.setFixedWidth(104)
        self.lineEdit().textEdited.connect(self._edited)
        self.editingFinished.connect(self._submit)

    def textFromValue(self, value):
        return f"{value:.{self._digits}f}"

    def valueFromText(self, text):
        value = _seconds(text)
        return self._current if value is None else value

    def validate(self, text, pos):
        state = QValidator.Intermediate if _seconds(text) is None else QValidator.Acceptable
        return state, text, pos

    def stepBy(self, steps):
        self.nudged.emit(steps)

    def _edited(self, text):
        self._pending = text

    def _submit(self):
        if self._pending is None:
            return
        value = _seconds(self._pending)
        self._pending = None
        if value is not None and value != self._current:
            self.submitted.emit(value)
        self._show_current()

    def _show_current(self):
        with QSignalBlocker(self):
            self.setValue(self._current)
            self.lineEdit().setText(self.textFromValue(self._current) + self.suffix())

    def project(self, shift, digits):
        if self._current == shift and self._digits == digits:
            return
        self._current, self._digits = shift, digits
        if self._pending is None:
            self._show_current()


def _button(parent, text, role):
    button = QPushButton(text, parent)
    button.setProperty("role", role)
    set_page_accent(button, "time", role)
    return button


def _tool(parent, text, name):
    button = QToolButton(parent)
    button.setText(text)
    button.setAccessibleName(name)
    button.setToolTip(name)
    button.setProperty("role", "quiet")
    button.setFixedSize(24, 24)
    return button


class TimeAlignPanel(QWidget):
    start_requested = pyqtSignal()
    finish_requested = pyqtSignal()
    cancel_requested = pyqtSignal()
    shift_requested = pyqtSignal(str, float)
    nudge_requested = pyqtSignal(str, int)
    clear_requested = pyqtSignal(str)
    layout_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("timeAlignPanel")
        self._shape = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)
        divider = QFrame(self)
        divider.setObjectName("timeAlignDivider")
        divider.setFixedHeight(1)
        root.addWidget(divider)
        header = QHBoxLayout()
        title = QLabel("对齐", self)
        title.setObjectName("timeAlignHeading")
        header.addWidget(title)
        header.addStretch()
        self.start_button = _button(self, "两点对齐", "secondary")
        self.start_button.clicked.connect(self.start_requested)
        header.addWidget(self.start_button)
        self._caption = QLabel("平移整份文件", self)
        self._caption.setObjectName("timeAlignCaption")
        header.addWidget(self._caption)
        root.addLayout(header)
        self._steps = QFrame(self)
        self._steps.setObjectName("timeAlignSteps")
        steps = QVBoxLayout(self._steps)
        steps.setContentsMargins(8, 5, 8, 5)
        steps.setSpacing(4)
        self._first = ElidedLabel(parent=self._steps)
        self._second = ElidedLabel(parent=self._steps)
        steps.addWidget(self._first)
        steps.addWidget(self._second)
        root.addWidget(self._steps)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(3)
        root.addLayout(self._rows)
        self.reason = QLabel(self)
        self.reason.setObjectName("timeAlignCaption")
        self.reason.setTextFormat(Qt.PlainText)
        self.reason.setWordWrap(True)
        root.addWidget(self.reason)
        actions = QHBoxLayout()
        self.cancel_button = _button(self, "取消", "quiet")
        self.finish_button = _button(self, "完成", "primary")
        self.cancel_button.clicked.connect(self.cancel_requested)
        self.finish_button.clicked.connect(self.finish_requested)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.finish_button)
        root.addLayout(actions)
        self.project([], reason="当前 View 里只有一份文件")

    def tab_stops(self):
        return (self.start_button, *self._stops, self.cancel_button, self.finish_button)

    def _nudge(self, fid, steps):
        if QApplication.keyboardModifiers() & Qt.ShiftModifier:
            steps *= 10
        self.nudge_requested.emit(fid, steps)

    def _clear(self, fid):
        self.clear_requested.emit(fid)

    def _build_rows(self, rows, active):
        while self._rows.count():
            item = self._rows.takeAt(0).widget()
            # Hiding a focused spin box triggers editingFinished. A projection
            # can retire the original View, so discard unsubmitted text here.
            for editor in item.findChildren(_ShiftEditor):
                editor.blockSignals(True)
            item.hide()
            item.deleteLater()
        self.editors = {}
        self.nudge_buttons = {}
        self.clear_buttons = {}
        self._labels = {}
        self._stops = []
        for row in rows:
            fid, label = row["fid"], row["label"]
            host = QWidget(self)
            host.setObjectName("timeAlignRow")
            line = QHBoxLayout(host)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(3)
            line.addWidget(ElidedLabel(label, host), 1)
            if active and not row["reference"]:
                editor = _ShiftEditor(host)
                editor.setAccessibleName(f"{label} 平移量，秒")
                editor.submitted.connect(partial(self.shift_requested.emit, fid))
                editor.nudged.connect(partial(self._nudge, fid))
                self.editors[fid] = editor
                left = _tool(host, "◂", f"{label} 左移一个采样点，按住 Shift 移十个")
                right = _tool(host, "▸", f"{label} 右移一个采样点，按住 Shift 移十个")
                self.nudge_buttons[fid] = left, right
                left.clicked.connect(partial(self._nudge, fid, -1))
                right.clicked.connect(partial(self._nudge, fid, 1))
                for widget in (left, editor, right):
                    line.addWidget(widget)
                    self._stops.append(widget)
            else:
                value = QLabel("基准，不动", host)
                value.setObjectName("timeAlignCaption")
                self._labels[fid] = value
                line.addWidget(value)
                if not active:
                    clear = _tool(host, "×", f"{label} 恢复原来的时间")
                    clear.clicked.connect(partial(self._clear, fid))
                    self.clear_buttons[fid] = clear
                    line.addWidget(clear)
                    self._stops.append(clear)
            self._rows.addWidget(host)

    def project(self, rows, *, active=False, reason="", first=None, second=None, readonly=False):
        visible = [row for row in rows if active or row["shift"]]
        shape = (active, tuple((r["fid"], r["label"], r["reference"]) for r in visible))
        changed = self._shape != shape
        reason_changed = reason != self.reason.text()
        if changed:
            self._shape = shape
            self._build_rows(visible, active)
            self.start_button.setVisible(not active)
            self.start_button.setText("重新对齐" if visible else "两点对齐")
            self._caption.setVisible(active)
            self._steps.setVisible(active)
            self.cancel_button.setVisible(active)
            self.finish_button.setVisible(active)
        if changed or reason_changed:
            self.reason.setText(reason)
            self.reason.setVisible(bool(reason))
        self.start_button.setEnabled(not reason and not readonly)
        if active:
            self._first.setText("✓   %s   %.3f s" % first if first else "①   在曲线上点一个特征")
            self._second.setText("✓   %s   %.3f s" % second if second else "②   再点另一份里的同一处")
        for row in visible:
            fid, interval = row["fid"], row["interval"]
            if fid in self.editors:
                self.editors[fid].project(row["shift"], _digits(interval))
                for button in self.nudge_buttons[fid]:
                    button.setEnabled(bool(interval))
            elif fid in self.clear_buttons:
                self.clear_buttons[fid].setEnabled(not readonly)
                self._labels[fid].setText(shift_text(row["shift"], _digits(interval)))
        if changed or reason_changed:
            self.layout_changed.emit()
