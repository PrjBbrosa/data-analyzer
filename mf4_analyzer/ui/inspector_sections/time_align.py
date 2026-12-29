"""Time alignment controls. Only explicit edits publish a change."""
from functools import partial
from math import ceil, isfinite, log10
from sys import float_info

from PyQt5.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QValidator
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)

from ...ui_kit.icons import Icons
from ...ui_kit.page_accent import page_ink, set_page_accent
from ...ui_kit.themes.active import CONTROL_COLORS, SURFACE_COLORS
from ..time_alignment import shift_text
from ..widgets.compact_spinbox import CompactDoubleSpinBox, no_buttons
from ..widgets.elided_label import ElidedLabel
from ..widgets.step_marks import CurveDot, StepBadge

NEXT_POINT = "再点另一份里的同一处"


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
    _MIN_WIDTH = 82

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
        self.setFrame(False)
        self.setFixedWidth(self._MIN_WIDTH)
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

    def fitting_width(self):
        """Room for the stored value; long offsets keep every digit visible."""
        text = self.textFromValue(self._current) + self.suffix()
        return max(self._MIN_WIDTH, min(124, self.fontMetrics().horizontalAdvance(text) + 14))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.parentWidget().update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.parentWidget().update()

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


def _button(parent, text, role, *, accent=None):
    button = QPushButton(text, parent)
    button.setProperty("role", role)
    button.setCursor(Qt.PointingHandCursor)
    set_page_accent(button, "time", accent or role)
    return button


def _tool(parent, text, name):
    button = QToolButton(parent)
    button.setText(text)
    button.setAccessibleName(name)
    button.setToolTip(name)
    button.setAutoRaise(True)
    button.setCursor(Qt.PointingHandCursor)
    button.setFixedSize(22, 22)
    return button


class _Arrow(QToolButton):
    """Painted, because fonts disagree on the size of ◂ and ▸."""

    def __init__(self, parent, direction, name):
        super().__init__(parent)
        self._direction = direction
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setAutoRaise(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(22, 22)

    def paintEvent(self, event):
        super().paintEvent(event)
        key = "SURFACE_BODY_TEXT" if self.underMouse() else "SURFACE_CAPTION_TEXT"
        color = QColor(SURFACE_COLORS[key] if self.isEnabled()
                       else CONTROL_COLORS["CONTROL_TEXT_MUTED"])
        center, d = QRectF(self.rect()).center(), self._direction
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(color, 1., Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(color)
        painter.drawPolygon(center + QPointF(2.4 * d, 0), center + QPointF(-1.8 * d, -3.6),
                            center + QPointF(-1.8 * d, 3.6))


class _NumberField(QFrame):
    """◂ value ▸ as one control. The frame answers for the editor's focus."""

    def __init__(self, parent, fid_label):
        super().__init__(parent)
        self.setObjectName("timeAlignNumber")
        self.setFixedHeight(28)
        line = QHBoxLayout(self)
        line.setContentsMargins(2, 1, 2, 1)
        line.setSpacing(0)
        self.left = _Arrow(self, -1, f"{fid_label} 左移一个采样点，按住 Shift 移十个")
        self.editor = _ShiftEditor(self)
        self.editor.setAccessibleName(f"{fid_label} 平移量，秒")
        self.right = _Arrow(self, 1, f"{fid_label} 右移一个采样点，按住 Shift 移十个")
        for widget in (self.left, self.editor, self.right):
            line.addWidget(widget)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        edge = page_ink("time") if self.editor.hasFocus() else CONTROL_COLORS["CONTROL_LINE"]
        painter.setPen(QPen(QColor(edge), 1.))
        painter.setBrush(QColor(CONTROL_COLORS["CONTROL_SURFACE_TOP"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 6.5, 6.5)


class _Step(QWidget):
    """One picking step: badge, instruction or file name, picked time."""

    def __init__(self, number, parent):
        super().__init__(parent)
        self.setObjectName("timeAlignStep")
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(7)
        self.badge = StepBadge(number, self)
        self.text = ElidedLabel(parent=self)
        self.time = QLabel(self)
        for label in (self.text, self.time):
            label.setObjectName("timeAlignStepText")
        line.addWidget(self.badge)
        line.addWidget(self.text, 1)
        line.addWidget(self.time)

    def project(self, state, text, seconds=None):
        self.badge.set_state(state)
        self.text.setText(text)
        self.time.setText("" if seconds is None else f"{seconds:.3f} s")
        self.time.setVisible(seconds is not None)
        if self.property("state") != state:
            self.setProperty("state", state)
            for label in (self.text, self.time):
                label.style().unpolish(label)
                label.style().polish(label)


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
        self.start_button = _button(self, "两点对齐", "quiet")
        self.start_button.setIcon(Icons.align_two_points())
        self.start_button.setIconSize(QSize(15, 15))
        set_page_accent(self.start_button, "time", "quiet")
        self.start_button.clicked.connect(self.start_requested)
        header.addWidget(self.start_button)
        self._caption = QLabel("平移整份文件", self)
        self._caption.setObjectName("timeAlignCaption")
        header.addWidget(self._caption)
        root.addLayout(header)
        self._steps = QFrame(self)
        self._steps.setObjectName("timeAlignSteps")
        steps = QVBoxLayout(self._steps)
        steps.setContentsMargins(9, 8, 9, 8)
        steps.setSpacing(5)
        self.steps = _Step(1, self._steps), _Step(2, self._steps)
        for step in self.steps:
            steps.addWidget(step)
        root.addWidget(self._steps)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(4)
        root.addLayout(self._rows)
        self.reason = QLabel(self)
        self.reason.setObjectName("timeAlignCaption")
        self.reason.setTextFormat(Qt.PlainText)
        self.reason.setWordWrap(True)
        root.addWidget(self.reason)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 3, 0, 0)
        actions.setSpacing(7)
        self.cancel_button = _button(self, "取消", "quiet")
        self.finish_button = _button(self, "完成", "primary", accent="solid")
        self.cancel_button.clicked.connect(self.cancel_requested)
        self.finish_button.clicked.connect(self.finish_requested)
        actions.addWidget(self.cancel_button, 1)
        actions.addWidget(self.finish_button, 1)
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
        self.dots = {}
        self._stops = []
        for row in rows:
            fid, label = row["fid"], row["label"]
            host = QWidget(self)
            host.setObjectName("timeAlignRow")
            line = QHBoxLayout(host)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(7)
            self.dots[fid] = dot = CurveDot(host)
            line.addWidget(dot)
            name = ElidedLabel(label, host, tooltip=row.get("title", ""))
            name.setObjectName("timeAlignName")
            line.addWidget(name, 1)
            host.setFixedHeight(28)
            if active and not row["reference"]:
                field = _NumberField(host, label)
                line.addWidget(field)
                editor, left, right = field.editor, field.left, field.right
                editor.submitted.connect(partial(self.shift_requested.emit, fid))
                editor.nudged.connect(partial(self._nudge, fid))
                self.editors[fid] = editor
                self.nudge_buttons[fid] = left, right
                left.clicked.connect(partial(self._nudge, fid, -1))
                right.clicked.connect(partial(self._nudge, fid, 1))
                self._stops += (left, editor, right)
            else:
                value = QLabel("基准，不动", host)
                value.setObjectName("timeAlignCaption")
                self._labels[fid] = value
                line.addWidget(value)
                if not active:
                    clear = _tool(host, "✕", f"{label} 恢复原来的时间")
                    clear.clicked.connect(partial(self._clear, fid))
                    self.clear_buttons[fid] = clear
                    clear.setObjectName("timeAlignClear")
                    line.addWidget(clear)
                    self._stops.append(clear)
            self._rows.addWidget(host)

    def project(self, rows, *, active=False, reason="", first=None, second=None,
                readonly=False, prompt=NEXT_POINT, edited=False):
        """``first``/``second`` are ``(name, seconds)`` of the picked points;
        ``edited`` says whether finishing would keep anything new."""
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
            one, two = self.steps
            one.project(*(("ok", *first) if first else ("now", "在曲线上点一个特征")))
            two.project(*(("ok", *second) if second else
                          ("now", prompt) if first else ("idle", NEXT_POINT)))
        self.finish_button.setEnabled(bool(active and edited))
        for row in visible:
            fid, interval = row["fid"], row["interval"]
            self.dots[fid].set_color(row.get("color"))
            if fid in self.editors:
                self.editors[fid].project(row["shift"], _digits(interval))
                for button in self.nudge_buttons[fid]:
                    button.setEnabled(bool(interval))
            elif fid in self.clear_buttons:
                self.clear_buttons[fid].setEnabled(not readonly)
                self._labels[fid].setText(shift_text(row["shift"], _digits(interval)))
        if self.editors:
            width = max(editor.fitting_width() for editor in self.editors.values())
            for editor in self.editors.values():
                editor.setFixedWidth(width)
        if changed or reason_changed:
            self.layout_changed.emit()
