"""Channel editor input rows and per-input clock choices."""
from functools import partial
import math

from PyQt5.QtCore import Qt, QSignalBlocker, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ...signal.expression import CHANNEL_VARIABLES, ExpressionError
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from ..widgets.elided_label import ElidedLabel


class ChannelVariables(QScrollArea):
    """The letter, not the position in the layout, identifies a binding."""

    changed = pyqtSignal()
    rows_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        panel = QWidget()
        self._layout = QVBoxLayout(panel)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(5)
        self.setWidget(panel)
        self._short = False
        self.combos = {}
        self._metadata = {}
        self.remove_buttons = {}
        for key in "AB":
            self._insert(key)
        self.set_compact(False)

    def keys(self):
        return tuple(sorted(self.combos))

    def _insert(self, key):
        row = QWidget(self.widget())
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(5)
        label = QLabel(key)
        label.setFixedWidth(15)
        label.setObjectName("channelEditorField")
        box.addWidget(label)
        combo = SearchableComboBox()
        combo.setAccessibleName(f"通道 {key}")
        combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        label.setBuddy(combo)
        self.combos[key] = combo
        box.addWidget(combo, 1)
        meta = self._metadata[key] = ElidedLabel()
        meta.setObjectName("channelEditorCount")
        meta.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        meta.setFixedWidth(105)
        meta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        box.addWidget(meta)
        if key not in "AB":
            lookup = self.combos["A"]
            combo.addItems([lookup.itemText(i) for i in range(lookup.count())])
            combo.setCurrentIndex(-1)
            remove = self.remove_buttons[key] = QToolButton()
            remove.setText("×")
            remove.setFixedWidth(24)
            remove.setObjectName("channelRemoveVariable")
            remove.setAccessibleName(f"移除变量 {key}")
            remove.setToolTip(f"移除变量 {key}，保留源通道")
            remove.setCursor(Qt.PointingHandCursor)
            remove.clicked.connect(partial(self.remove, key))
            box.addWidget(remove)
        combo.currentTextChanged.connect(self.changed)
        self._layout.insertWidget(self.keys().index(key), row)

    def add(self):
        key = next((k for k in CHANNEL_VARIABLES if k not in self.combos), None)
        if key is None:
            return
        self._insert(key)
        self.set_compact(self._short)
        self.rows_changed.emit()
        combo = self.combos[key]
        combo.parentWidget().show()
        self._layout.activate()
        combo.setFocus(Qt.OtherFocusReason)
        if key == self.keys()[-1]:
            bar = self.verticalScrollBar()
            bar.setValue(bar.maximum())
        else:
            self.ensureWidgetVisible(combo.parentWidget(), 0, 0)

    def remove(self, key, *, notify=True):
        if key not in self.remove_buttons:
            return
        row = self.combos.pop(key).parentWidget()
        self._metadata.pop(key)
        self.remove_buttons.pop(key)
        self._layout.removeWidget(row)
        row.hide()
        row.deleteLater()
        self.set_compact(self._short)
        if notify:
            self.rows_changed.emit()

    def reset(self):
        for key in tuple(self.remove_buttons):
            self.remove(key, notify=False)
        self.verticalScrollBar().setValue(0)

    def set_compact(self, short):
        bar = self.verticalScrollBar()
        at_end = bar.value() > 0 and bar.value() == bar.maximum()
        self._short = short
        for key in "AB":
            self.combos[key].parentWidget().layout().setContentsMargins(
                0, 0, 29 if self.remove_buttons else 0, 0
            )
        height = max(combo.sizeHint().height() for combo in self.combos.values())
        count = min(3 if short else 4, len(self.combos))
        self.setFixedHeight(count * height + (count - 1) * self._layout.spacing())
        self.widget().setMinimumHeight(
            len(self.combos) * (height + self._layout.spacing()) - self._layout.spacing()
        )

        if at_end:
            bar.setValue(bar.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._show_metadata()

    def _show_metadata(self):
        for meta in self._metadata.values():
            meta.setVisible(self.viewport().width() >= 280)

    def describe(self, key, text, tooltip):
        self._metadata[key].setText(text)
        self._metadata[key].setVisible(self.viewport().width() >= 280)
        self.combos[key].setToolTip(tooltip)


class MultiClockSettings(QDialog):
    """One row per referenced variable, with transactional cancel."""

    changed = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("计算栅格与对齐方法")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        grid_row = QHBoxLayout()
        grid_row.addWidget(QLabel("计算栅格"))
        self.grid = QComboBox()
        self.grid.setAccessibleName("计算栅格")
        self.grid.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        grid_row.addWidget(self.grid, 1)
        layout.addLayout(grid_row)
        step_row = QHBoxLayout()
        self.step_label = QLabel("步长 (s)")
        step_row.addWidget(self.step_label)
        self.step = QLineEdit()
        self.step_label.setBuddy(self.step)
        self.step.setAccessibleName("固定步长（秒）")
        self.step.setPlaceholderText("固定步长（秒），例 0.002")
        step_row.addWidget(self.step, 1)
        layout.addLayout(step_row)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self._scroll)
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
        self._inputs = {}
        self.methods = {}
        self._restore = None
        self.grid.currentIndexChanged.connect(self._sync)
        self.step.textChanged.connect(self._sync)

    def context(self):
        return (self.grid.currentData(), self.step.text(),
                tuple((k, method.currentData()) for k, method in self.methods.items()))

    def selections(self):
        target, step, methods = self.context()
        return target, step, {
            key: (self._inputs[key][0], method) for key, method in methods
        }

    def discard_unbound(self, bindings):
        """A missing row ends its binding even if the next selection has the same name."""
        for key, (name, *facts) in self._inputs.items():
            if name is not None and bindings.get(key) != name:
                self._inputs[key] = (None, *facts)
                if self.grid.currentData() == key:
                    self.grid.setCurrentIndex(-1)

    def configure(self, inputs, *, inherited=None):
        """Map variables to (name, sampling label, default method, representation)."""
        if inputs == self._inputs:
            return
        target, step, old_methods = inherited or self.selections()
        self._inputs = dict(inputs)
        self.methods = {}
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        with QSignalBlocker(self.grid), QSignalBlocker(self.step):
            self.grid.clear()
            self.grid.setPlaceholderText("请重新选择计算栅格")
            self.grid.addItem("最快输入", "fastest")
            for key, (name, facts, default, representation) in inputs.items():
                self.grid.addItem(f"{key} · {name}", key)
                line = QHBoxLayout()
                row = QVBoxLayout()
                row.setSpacing(1)
                row.addWidget(ElidedLabel(f"{key}  {name}"))
                shown = "原始码" if representation == "raw" else "物理值"
                meta = ElidedLabel(f"{facts} · {shown}")
                meta.setObjectName("channelEditorCount")
                row.addWidget(meta)
                line.addLayout(row, 1)
                combo = self.methods[key] = QComboBox()
                combo.setAccessibleName(f"{key} {name} 取值方法")
                combo.addItem("请选择", None)
                if representation != "raw":
                    combo.addItem("线性插值", "linear")
                combo.addItem("保持上一值", "zoh")
                old_name, method = old_methods.get(key, (None, None))
                chosen = method if old_name == name and method else default
                combo.setCurrentIndex(max(0, combo.findData(chosen)))
                combo.currentIndexChanged.connect(self._sync)
                line.addWidget(combo)
                layout.addLayout(line)
            self.grid.addItem("固定步长", "fixed")
            if not old_methods or not inputs:
                target, step = "fastest", ""
            elif target in old_methods and (
                target not in inputs or old_methods[target][0] != inputs[target][0]
            ):
                target = None
            self.step.setText(step)
            self.grid.setCurrentIndex(self.grid.findData(target))
        self._scroll.setWidget(panel)
        self._scroll.setFixedHeight(min(315, layout.sizeHint().height()))
        self._sync()

    def _step(self):
        try:
            step = float(self.step.text())
        except ValueError:
            return None
        return step if math.isfinite(step) and step > 0 else None

    def alignment(self):
        target = self.grid.currentData()
        if not target:
            raise ExpressionError("请重新选择计算栅格")
        if target == "fixed":
            step = self._step()
            if step is None:
                raise ExpressionError("固定步长须为有限正数（秒）")
            grid = {"kind": "fixed", "step_s": step}
        elif target == "fastest":
            grid = {"kind": "fastest"}
        else:
            grid = {"kind": "input", "var": target}
        methods = {k: combo.currentData() for k, combo in self.methods.items()}
        missing = [k for k, method in methods.items() if not method]
        if missing:
            raise ExpressionError("请设置 " + "、".join(missing) + " 的取值方法")
        return {"mode": "cross_clock", "grid": grid, "methods": methods}

    def summary(self):
        try:
            grid = self.alignment()["grid"]
        except ExpressionError as exc:
            return str(exc)
        name = "最快输入"
        if grid["kind"] == "input":
            name = f"{grid['var']} 的时钟"
        elif grid["kind"] == "fixed":
            name = f"{grid['step_s']:g} s"
        return f"{name} · {len(self.methods)} 路对齐"

    def _sync(self):
        fixed = self.grid.currentData() == "fixed"
        self.step_label.setVisible(fixed)
        self.step.setVisible(fixed)
        try:
            self.alignment()
        except ExpressionError:
            self.ok.setEnabled(False)
        else:
            self.ok.setEnabled(True)
        self.changed.emit()

    def edit(self):
        self._restore = self.context()
        set_unique_default_button(self.ok, self)
        self.adjustSize()
        self.show()

    def done(self, result):
        restore, self._restore = self._restore, None
        if result != QDialog.Accepted and restore:
            target, step, methods = restore
            self.grid.setCurrentIndex(self.grid.findData(target))
            self.step.setText(step)
            for key, value in methods:
                combo = self.methods[key]
                combo.setCurrentIndex(max(0, combo.findData(value)))
        super().done(result)
