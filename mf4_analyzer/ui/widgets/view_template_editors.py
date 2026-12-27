"""Popups that edit one template field in the manager. They never touch a View.

An editor turns its input into a new template through the callable it is given
and reports it with ``applied``. Clicking outside keeps the input, so only
取消 and Esc discard it.
"""
from __future__ import annotations

from functools import lru_cache

from PyQt5.QtCore import QEvent, QRect, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QStandardItem, QStandardItemModel
from PyQt5.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QPushButton,
    QRadioButton, QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from ...ui_kit.control_style import CONTROL_HEIGHTS, set_control_role
from ...ui_kit.icons import Icons
from ...ui_kit.themed_icon import themed_icon
from ...ui_kit.themes.active import SURFACE_COLORS
from ...ui_kit.widgets import SearchField
from .. import view_template as model
from .. import view_template_edit as edit
from ..view_state import normalize_time_filter
from .elided_label import ElidedLabel
from .view_template_popups import _difference, _field, _Popup

_KINDS = (("", "不滤波"), ("low", "低通"), ("high", "高通"), ("band", "带通"), ("bandstop", "带阻"))
_ORDERS = (2, 4, 6, 8)


@lru_cache(maxsize=None)
def _chevron(down):
    return themed_icon(Icons.chevron_down if down else Icons.chevron_right)


class FieldButton(QPushButton):
    """A value that opens its editor. The text elides, the chevron stays."""

    def __init__(self, parent=None, *, down=False, elide=Qt.ElideRight, object_name="viewTemplateHtmlField"):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._down = down
        # Border and paddings of the matching rule in view_template.qss.
        self._inset = 26 if object_name == "viewTemplateHtmlField" else 32
        # Numbers cut in the middle read as other numbers. Only names may be.
        self._elide_mode = elide
        self._full_text = self._hint = ""

    def set_value(self, text, *, hint="", tone=""):
        self._full_text, self._hint = text, hint
        if self.property("tone") != tone:
            self.setProperty("tone", tone)
            self.style().unpolish(self)
            self.style().polish(self)
        self._elide()

    def full_text(self):
        return self._full_text

    def sizeHint(self):  # noqa: N802
        return QSize(self.fontMetrics().horizontalAdvance(self._full_text) + self._inset + 4, super().sizeHint().height())

    def _elide(self):
        shown = self.fontMetrics().elidedText(self._full_text, self._elide_mode, max(0, self.width() - self._inset))
        # An ampersand in a channel name is text, not a shortcut.
        self.setText(shown.replace("&", "&&"))
        self.setToolTip(self._hint or (self._full_text if shown != self._full_text else ""))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._elide()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self.isEnabled():
            with QPainter(self) as painter:
                _chevron(self._down).paint(painter, QRect(self.width() - 20, (self.height() - 14) // 2, 14, 14))


class _ChoiceDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):  # noqa: N802
        return QSize(0, max(32, option.fontMetrics.height() + 12))

    def paint(self, painter, option, index):
        _, detail, warn, current = index.data(Qt.UserRole)
        rect = option.rect.adjusted(1, 1, -1, -1)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if current or option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(SURFACE_COLORS["SURFACE_SELECTED_BG" if current else "SURFACE_HOVER_TINT"]))
            painter.drawRoundedRect(rect, 6, 6)
        line = rect.adjusted(9, 0, -9, 0)
        painter.setFont(option.font)
        fm = painter.fontMetrics()
        if detail:
            painter.setPen(QColor(SURFACE_COLORS["SURFACE_WARNING_TEXT" if warn else "SURFACE_CAPTION_TEXT"]))
            painter.drawText(line, Qt.AlignRight | Qt.AlignVCenter, detail)
            line.adjust(0, 0, -fm.horizontalAdvance(detail) - 10, 0)
        painter.setPen(QColor(SURFACE_COLORS["SURFACE_ACTIVE_TEXT" if current else "SURFACE_BODY_TEXT"]))
        painter.drawText(line, Qt.AlignVCenter, fm.elidedText(index.data(), Qt.ElideMiddle, max(0, line.width())))
        painter.restore()


class ChoicePopup(_Popup):
    """Pick one of ``rows``: (value, text, detail, warn). Picking applies at once."""

    below = True
    chosen = pyqtSignal(object)

    def __init__(self, rows, current, parent, *, title, search="", note="", width=250):
        super().__init__(parent)
        self.panel_width = width
        self.setAccessibleName(title)
        self.body.setContentsMargins(6, 6, 6, 6)
        self.body.setSpacing(5)
        self._rows = [(value, text, detail, warn, value == current) for value, text, detail, warn in rows]
        self._composing = False
        self.search = SearchField(search, self)
        self.search.setVisible(bool(search))
        self.search.textChanged.connect(self._fill)
        self.search.installEventFilter(self)
        self.body.addWidget(self.search)
        self.list = QListView(self)
        self.list.setObjectName("viewTemplateRows")
        self.list.setAccessibleName(title)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setEditTriggers(QListView.NoEditTriggers)
        self.list.setItemDelegate(_ChoiceDelegate(self.list))
        self.list.setModel(QStandardItemModel(self.list))
        self.list.clicked.connect(self._choose)
        self.list.installEventFilter(self)
        self.body.addWidget(self.list, 1)
        self.note = QLabel(note, self)
        self.note.setObjectName("viewTemplateNote")
        self.note.setWordWrap(True)
        self.note.setVisible(bool(note))
        self.body.addWidget(self.note)
        self._focus = self.search if search else self.list
        self._fill("")

    def _fill(self, text):
        items = self.list.model()
        items.clear()
        query = text.strip().casefold()
        for value, label, detail, warn, current in self._rows:
            if query in label.casefold():
                item = QStandardItem(label)
                item.setData((value, detail, warn, current), Qt.UserRole)
                item.setToolTip(f"{label}  {detail}".strip())
                items.appendRow(item)
        if not items.rowCount():
            item = QStandardItem("没有匹配的通道")
            item.setData((None, "", False, False), Qt.UserRole)
            item.setEnabled(False)
            items.appendRow(item)
        now = next((i for i in range(items.rowCount()) if items.item(i).data(Qt.UserRole)[3]), 0)
        self.list.setCurrentIndex(items.index(now, 0))

    def _choose(self, index):
        if index.isValid() and index.flags() & Qt.ItemIsEnabled:
            value = index.data(Qt.UserRole)[0]
            self.close()
            self.chosen.emit(value)

    def _height(self, width):
        rows = min(8, self.list.model().rowCount()) * self.list.sizeHintForRow(0) + 2
        note = self.note.heightForWidth(width - 14) + 5 if self.note.text() else 0
        search = self.search.sizeHint().height() + 5 if not self.search.isHidden() else 0
        return rows + note + search + 16

    def popup(self, anchor):
        super().popup(anchor)
        self.list.scrollTo(self.list.currentIndex())

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.InputMethod:
            self._composing = bool(event.preeditString())
        if event.type() == QEvent.KeyPress:
            key = event.key()
            if self._composing:
                return key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape)
            if key == Qt.Key_Escape:
                self.close()
                return True
            if key in (Qt.Key_Up, Qt.Key_Down):
                row = self.list.currentIndex().row() + (1 if key == Qt.Key_Down else -1)
                if 0 <= row < self.list.model().rowCount():
                    self.list.setCurrentIndex(self.list.model().index(row, 0))
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._choose(self.list.currentIndex())
                return True
        return super().eventFilter(obj, event)


class _NumberEdit(QLineEdit):
    """Show a short number, but return the exact one unless it was retyped."""

    def __init__(self, parent=None, *, name):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.setFixedHeight(CONTROL_HEIGHTS["base"])
        self._shown, self._value = "", None

    def set_number(self, value):
        self._value = value
        self._shown = "" if value is None else f"{value:.6g}"
        self.setText(self._shown)

    def number(self):
        text = self.text().strip()
        if self._value is not None and text == self._shown:
            return self._value
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"请输入{self.accessibleName()}") from None


def _labelled(label, field):
    column = QVBoxLayout()
    column.setSpacing(4)
    caption = QLabel(label, field.parentWidget())
    caption.setObjectName("viewTemplateNote")
    caption.setBuddy(field)
    column.addWidget(caption)
    column.addWidget(field)
    return column


class _EditorPopup(_Popup):
    """``transform`` maps the input to a template and raises ValueError on bad input."""

    below = True
    panel_width = 300
    applied = pyqtSignal(object, bool)  # template, left by clicking elsewhere

    def __init__(self, title, transform, parent, *, note=""):
        super().__init__(parent)
        self._transform = transform
        self._settled = False
        self.setAccessibleName(title)
        self.body.addWidget(_field(title, self, role="viewTemplateHeading"))
        self.form = QVBoxLayout()
        self.form.setSpacing(10)
        self.body.addLayout(self.form)
        if note:
            hint = QLabel(note, self)
            hint.setObjectName("viewTemplateNote")
            self.body.addWidget(hint)
        # Always occupies its line, so an error never moves the buttons.
        self.error = ElidedLabel(parent=self)
        self.error.setObjectName("viewTemplateInputError")
        self.error.setFixedHeight(self.error.fontMetrics().height() + 2)
        self.body.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.clicked.connect(self._cancel)
        self.ok_button = QPushButton("确定", self)
        set_control_role(self.ok_button, "primary", size="base")
        self.ok_button.clicked.connect(self._accept)
        for button in (self.cancel_button, self.ok_button):
            button.setFixedHeight(CONTROL_HEIGHTS["base"])
            button.setAutoDefault(False)
            actions.addWidget(button)
        self.body.addLayout(actions)

    def _height(self, width):
        return self.sizeHint().height()

    def _ready(self, focus):
        self._focus = focus
        self._initial = self._state()

    def _dirty(self):
        return self._state() != self._initial

    def _cancel(self, checked=False):
        self._settled = True
        self.close()

    def _accept(self, checked=False):
        self._finish(leaving=False)

    def _finish(self, *, leaving):
        try:
            template = self._transform(self._value())
        except ValueError as exc:
            self.error.setText(str(exc))
            return False
        self._settled = True
        self.close()
        self.applied.emit(template, leaving)
        return True

    def mousePressEvent(self, event):  # noqa: N802
        if self.rect().contains(event.pos()):
            super().mousePressEvent(event)
            return
        dirty = self._dirty()
        # This click only leaves the editor. It must not also press what is
        # underneath, or stay swallowed when there was nothing to apply.
        self.setAttribute(Qt.WA_NoMouseReplay, dirty)
        if dirty:
            event.accept()
            self._finish(leaving=True)
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self._cancel()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.cancel_button.hasFocus():
                self._cancel()
            else:
                self._accept()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):  # noqa: N802
        # Qt closes popups itself when the application loses focus.
        super().closeEvent(event)
        if self._settled:
            return
        self._settled = True
        if not self._dirty():
            return
        try:
            template = self._transform(self._value())
        except ValueError:
            return
        self.applied.emit(template, True)


class FilterPopup(_EditorPopup):
    def __init__(self, template, transform, parent, *, note=""):
        super().__init__("滤波设置", transform, parent, note=note)
        self._base = base = normalize_time_filter(template.filter)
        spec = base["spec"]
        self.kind = QComboBox(self)
        for value, label in _KINDS:
            self.kind.addItem(label, value)
        self.kind.setCurrentIndex(self.kind.findData(spec["kind"] if base["enabled"] else ""))
        self.order = QComboBox(self)
        for value in _ORDERS:
            self.order.addItem(str(value), value)
        self.order.setCurrentIndex(self.order.findData(spec["order"]))
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addLayout(_labelled("类型", self.kind), 1)
        top.addLayout(_labelled("阶数", self.order), 1)
        self.form.addLayout(top)
        self.cutoffs = QStackedWidget(self)
        self.cutoffs.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.numbers = {}
        for fields in ((("cutoff", "截止频率"),), (("cutoff_lo", "下限"), ("cutoff_hi", "上限"))):
            page = QWidget(self.cutoffs)
            line = QHBoxLayout(page)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(10)
            for key, name in fields:
                number = self.numbers[key] = _NumberEdit(page, name=name)
                number.set_number(spec[key])
                line.addLayout(_labelled(f"{name} (Hz)", number), 1)
            self.cutoffs.addWidget(page)
        self.form.addWidget(self.cutoffs)
        shown = QHBoxLayout()
        shown.setSpacing(16)
        self.original = QCheckBox("显示原始", self)
        self.original.setChecked(base["show_original"])
        self.filtered = QCheckBox("显示滤波后", self)
        self.filtered.setChecked(base["show_filtered"])
        shown.addWidget(self.original)
        shown.addWidget(self.filtered)
        shown.addStretch(1)
        self.form.addLayout(shown)
        self.kind.currentIndexChanged.connect(self._sync)
        self._sync()
        self._ready(self.kind)

    def _sync(self, *_):
        kind = self.kind.currentData()
        self.cutoffs.setCurrentIndex(int(kind in ("band", "bandstop")))
        # Unused fields stay in place, so switching the type moves nothing.
        for widget in (self.order, self.cutoffs, self.original, self.filtered):
            widget.setEnabled(bool(kind))
        self.error.setText("")

    def _state(self):
        return (self.kind.currentData(), self.order.currentData(), self.original.isChecked(),
                self.filtered.isChecked(), *(number.text().strip() for number in self.numbers.values()))

    def _value(self):
        base = self._base
        kind = self.kind.currentData()
        if not kind:
            # Keep the parameters for the next time filtering is turned on.
            return {**base, "enabled": False}
        used = ("cutoff_lo", "cutoff_hi") if kind in ("band", "bandstop") else ("cutoff",)
        numbers = {key: self.numbers[key].number() for key in used}
        for key, value in numbers.items():
            # NaN and infinities parse as floats but would be silently reset.
            if not 0 < value < float("inf"):
                raise ValueError(f"{self.numbers[key].accessibleName()}须大于 0")
        return {
            "enabled": True, "show_original": self.original.isChecked(), "show_filtered": self.filtered.isChecked(),
            "spec": {**base["spec"], "kind": kind, "order": self.order.currentData(), **numbers},
        }


class RangePopup(_EditorPopup):
    """One popup covers every axis. A shared axis edits all its channels together."""

    def __init__(self, template, transform, parent, *, channel=None, seeds=None, note=""):
        super().__init__("纵轴范围", transform, parent, note=note)
        units = {row.name: row.unit for row in template.channels}
        self._axes = edit.axes(template)
        self._saved = [edit.axis_range(template, members) for members in self._axes]
        self._values = list(self._saved)
        self._peers = ["、".join(f"{n} ({units[n]})" if units[n] else n for n in members) for members in self._axes]
        self._mixed = [len({units[n] for n in members}) > 1 for members in self._axes]
        self._seeds = [[seeds[n] for n in members if n in seeds] if seeds else [] for members in self._axes]
        self.axis = QComboBox(self)
        self.axis.setAccessibleName("选择纵轴")
        letters = {group: group_name(i) for i, group in enumerate(edit.axis_groups(template))}
        for members in self._axes:
            self.axis.addItem(letters.get(members, members[0]))
        self.form.addWidget(self.axis)
        self.peers = ElidedLabel(parent=self)
        self.peers.setObjectName("viewTemplateNote")
        self.form.addWidget(self.peers)
        modes = QHBoxLayout()
        modes.setSpacing(16)
        self.modes = QButtonGroup(self)
        self.auto = QRadioButton("自动", self)
        self.fixed = QRadioButton("固定", self)
        for i, button in enumerate((self.auto, self.fixed)):
            self.modes.addButton(button, i)
            modes.addWidget(button)
        modes.addStretch(1)
        self.form.addLayout(modes)
        limits = QHBoxLayout()
        limits.setSpacing(10)
        self.low, self.high = _NumberEdit(self, name="下限"), _NumberEdit(self, name="上限")
        limits.addLayout(_labelled("下限", self.low), 1)
        limits.addLayout(_labelled("上限", self.high), 1)
        self.form.addLayout(limits)
        hint = QLabel("自动：每次套用时按新数据重新缩放", self)
        hint.setObjectName("viewTemplateNote")
        self.form.addWidget(hint)
        index = next((i for i, members in enumerate(self._axes) if channel in members), 0)
        self._index = index
        self.axis.setCurrentIndex(index)
        self.axis.currentIndexChanged.connect(self._switch)
        self.modes.buttonClicked.connect(self._mode_changed)
        self._show_axis()
        self._ready(self.low if self.fixed.isChecked() else self.axis)

    def _show_axis(self):
        i = self._index
        text = self._peers[i]
        if len(self._axes[i]) > 1:
            text += " 同步调整" + ("，单位不同" if self._mixed[i] else "")
        self.peers.setText(text)
        limits, auto = self._values[i]
        self.modes.setExclusive(False)
        self.auto.setChecked(auto)
        self.fixed.setChecked(limits is not None)
        self.modes.setExclusive(True)
        for number, value in zip((self.low, self.high), limits or (None, None)):
            number.set_number(value)
            number.setEnabled(limits is not None)
        self.error.setText("")

    def _mode_changed(self, *_):
        fixed = self.fixed.isChecked()
        self.low.setEnabled(fixed)
        self.high.setEnabled(fixed)
        self.error.setText("")
        if fixed and not self.low.text() and not self.high.text():
            seeds = self._seeds[self._index]
            if seeds:
                self.low.set_number(min(lo for lo, _ in seeds))
                self.high.set_number(max(hi for _, hi in seeds))
        if fixed:
            self.low.setFocus(Qt.OtherFocusReason)
            self.low.selectAll()

    def _current(self):
        if self.fixed.isChecked():
            limits = self.low.number(), self.high.number()
            if not float("-inf") < limits[0] < limits[1] < float("inf"):
                raise ValueError("下限须小于上限")
            return limits, False
        return None, self.auto.isChecked()

    def _switch(self, index):
        try:
            self._values[self._index] = self._current()
        except ValueError as exc:
            self.axis.blockSignals(True)
            self.axis.setCurrentIndex(self._index)
            self.axis.blockSignals(False)
            self.error.setText(f"请先改好当前纵轴：{exc}")
            return
        self._index = index
        self._show_axis()

    def _state(self):
        return None

    def _dirty(self):
        # Only edits count. Looking at another axis is not one.
        values = list(self._values)
        try:
            values[self._index] = self._current()
        except ValueError:
            return True
        return values != self._saved

    def _value(self):
        values = list(self._values)
        values[self._index] = self._current()
        return {name: value for members, value, saved in zip(self._axes, values, self._saved)
                if value != saved for name in members}


def group_name(index):
    return f"{chr(ord('A') + index)} 组" if index < 26 else f"{index + 1} 组"


class DifferencePopup(_Popup):
    below = True
    panel_width = 372

    def __init__(self, status, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("和当前 View 的差异")
        missing = tuple(dict.fromkeys(row.name + ("（横坐标）" if row.is_x else "") for row in status.missing))
        if missing:
            _difference(self.body, model.TemplateDifference("缺", "", "", removed=missing), self)
        for diff in status.differences:
            _difference(self.body, diff, self)
        note = QLabel("左边是模板，右边是当前 View。" if status.differences else "当前文件里没有这些通道。", self)
        note.setObjectName("viewTemplateNote")
        self.body.addWidget(note)
        self._focus = self

    def _height(self, width):
        return self.layout().heightForWidth(width) if self.layout().hasHeightForWidth() else self.sizeHint().height()
