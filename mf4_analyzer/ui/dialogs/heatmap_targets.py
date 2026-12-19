"""Read-only target planning for existing Views and per-run status."""
from __future__ import annotations

from dataclasses import dataclass

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ..widgets.elided_label import ElidedLabel

_KEY_ROLE = Qt.UserRole + 1


@dataclass(frozen=True)
class CandidateRow:
    """One pickable ``(fid, channel)``; display strings only."""

    key: tuple
    signal: str
    source: str
    unit: str = ""
    fs_text: str = ""

    @property
    def tooltip(self) -> str:
        return f"{self.source} / {self.signal}  ({self.key[0]}, {self.key[1]})"


class _CheckTable(QTableWidget):
    """Space toggles the current row's check box from anywhere in the row."""

    toggled_row = pyqtSignal(int)

    def keyPressEvent(self, event):  # noqa: N802 - Qt override
        if event.key() in (Qt.Key_Space, Qt.Key_Select) and self.currentRow() >= 0:
            self.toggled_row.emit(self.currentRow())
            event.accept()
            return
        super().keyPressEvent(event)


def _make_table(parent, headers, *, fit_columns=(0,)) -> _CheckTable:
    """Table whose columns always fit the viewport (no horizontal scroll).

    ``fit_columns`` hold short values (check box, unit, Fs) and size to their
    content; every other column shares the remaining width and elides long
    names in place, the full text staying in the cell tooltip.  Sizing all
    columns to content (the T4 draft) pushed the target column out of view
    at common dialog widths.
    """
    table = _CheckTable(0, len(headers), parent)
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.ElideMiddle)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    header = table.horizontalHeader()
    for column in range(len(headers)):
        header.setSectionResizeMode(
            column,
            QHeaderView.ResizeToContents if column in fit_columns else QHeaderView.Stretch,
        )
    return table


def _text_item(text, tooltip=None) -> QTableWidgetItem:
    item = QTableWidgetItem(str(text))
    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    item.setToolTip(str(tooltip if tooltip is not None else text))
    return item


@dataclass(frozen=True)
class SelectionRow:
    source: str
    signal: str
    source_tooltip: str
    target: str = "—"
    unit: str = "—"
    fs: str = "—"
    nfft: str = "—"
    reference: str = "—"


class HeatmapSelectionDialog(QDialog):
    """A read-only snapshot of the tree selection, without a second picker."""

    def __init__(self, parent, rows, notes):
        super().__init__(parent)
        self.setWindowTitle("勾选通道详情")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        for note in notes:
            root.addWidget(ElidedLabel(note, self))
        self.table = _make_table(
            self, ["来源", "通道", "目标 View", "单位", "采样率", "NFFT", "dB 参考"],
            fit_columns=(),
        )
        self.table.setObjectName("heatmapDialogTable")
        self.table.setAccessibleName("勾选通道与计算参数")
        self.table.setRowCount(len(rows))
        for idx, row in enumerate(rows):
            self.table.setItem(idx, 0, _text_item(row.source, row.source_tooltip))
            for col, value in enumerate(
                (row.signal, row.target, row.unit, row.fs, row.nfft, row.reference), 1,
            ):
                self.table.setItem(idx, col, _text_item(value))
        root.addWidget(self.table, 1)
        close = QPushButton("关闭", self)
        close.clicked.connect(self.accept)
        root.addWidget(close, 0, Qt.AlignRight)
        self.resize(900, 380)


class HeatmapExistingTargetsDialog(QDialog):
    """「批量重算 View…」: pick saved single-pane heatmap Views by stable id."""

    def __init__(self, parent, *, section_label, rows, submitter):
        super().__init__(parent)
        self.setObjectName("heatmapExistingTargetsDialog")
        self.setWindowTitle(f"批量重算 View · {section_label}")
        self._rows = list(rows)
        self._submitter = submitter
        self._checked = {row.view_id for row in self._rows if row.selectable}
        self.result_value = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        hint = QLabel(
            "按各 View 自己保存的信号、区间、转速和参数计算；不新增页面，不改名。", self,
        )
        hint.setObjectName("heatmapDialogHeader")
        hint.setWordWrap(True)
        root.addWidget(hint)
        tools = QHBoxLayout()
        self.btn_select_all = QPushButton("全选", self)
        self.btn_clear = QPushButton("清空", self)
        tools.addWidget(self.btn_select_all)
        tools.addWidget(self.btn_clear)
        tools.addStretch(1)
        root.addLayout(tools)
        self.table = _make_table(
            self, ["选择", "View", "信号", "区间", "转速", "参数", "状态"],
        )
        self.table.setObjectName("heatmapDialogTable")
        root.addWidget(self.table, 1)
        self.lbl_summary = QLabel("", self)
        self.lbl_summary.setObjectName("heatmapDialogSummary")
        root.addWidget(self.lbl_summary)
        self.lbl_error = QLabel("", self)
        self.lbl_error.setObjectName("heatmapDialogError")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setTextFormat(Qt.PlainText)
        root.addWidget(self.lbl_error)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_ok = QPushButton("计算所选", self)
        self.btn_ok.setProperty("role", "primary")
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        root.addLayout(buttons)
        set_unique_default_button(self.btn_ok, self)

        self._populate()
        self.btn_select_all.clicked.connect(self.select_all)
        self.btn_clear.clicked.connect(self.clear_selection)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self._submit)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.toggled_row.connect(self._toggle_row)
        self._refresh()
        self.resize(760, 420)

    def _populate(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for row_idx, row in enumerate(self._rows):
            check = QTableWidgetItem("")
            flags = Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
            if row.selectable:
                flags |= Qt.ItemIsEnabled
            check.setFlags(flags)
            check.setCheckState(Qt.Checked if row.view_id in self._checked else Qt.Unchecked)
            check.setData(_KEY_ROLE, row.view_id)
            self.table.setItem(row_idx, 0, check)
            self.table.setItem(row_idx, 1, _text_item(row.view_name))
            self.table.setItem(row_idx, 2, _text_item(row.signal_text))
            self.table.setItem(row_idx, 3, _text_item(row.range_text))
            self.table.setItem(row_idx, 4, _text_item(row.rpm_text))
            self.table.setItem(row_idx, 5, _text_item(row.params_text))
            self.table.setItem(row_idx, 6, _text_item(row.reason or "可计算"))
        self.table.blockSignals(False)
        if self._rows:
            self.table.setCurrentCell(0, 0)

    def selected_view_ids(self) -> list:
        return [row.view_id for row in self._rows if row.view_id in self._checked]

    def _set_checked(self, ids, value):
        selectable = {row.view_id for row in self._rows if row.selectable}
        for view_id in ids:
            if view_id not in selectable:
                continue
            if value:
                self._checked.add(view_id)
            else:
                self._checked.discard(view_id)
        self.table.blockSignals(True)
        for row_idx, row in enumerate(self._rows):
            self.table.item(row_idx, 0).setCheckState(
                Qt.Checked if row.view_id in self._checked else Qt.Unchecked
            )
        self.table.blockSignals(False)
        self._refresh()

    def select_all(self):
        self._set_checked([row.view_id for row in self._rows], True)

    def clear_selection(self):
        self._set_checked(list(self._checked), False)

    def _toggle_row(self, row_idx):
        if 0 <= row_idx < len(self._rows):
            view_id = self._rows[row_idx].view_id
            self._set_checked([view_id], view_id not in self._checked)

    def _on_item_changed(self, item):
        if item.column() == 0:
            self._set_checked([item.data(_KEY_ROLE)], item.checkState() == Qt.Checked)

    def _refresh(self):
        count = len(self._checked)
        blocked = sum(1 for row in self._rows if not row.selectable)
        text = f"已选 {count} 个 View"
        if blocked:
            text += f"，{blocked} 个不可选（见状态列）"
        self.lbl_summary.setText(text)
        self.btn_ok.setEnabled(bool(count))
        self.btn_ok.setText(f"计算所选 {count} 项" if count else "计算所选")

    def _submit(self):
        if not self.btn_ok.isEnabled():
            return
        self.btn_ok.setEnabled(False)
        result = self._submitter(self.selected_view_ids())
        if result.accepted:
            self.result_value = result
            self.accept()
            return
        self.lbl_error.setText(result.message)
        self._refresh()


class HeatmapRunStatusDialog(QDialog):
    """Non-modal per-target status of one run, with 「取消本轮」."""

    cancel_requested = pyqtSignal()

    def __init__(self, parent, *, title):
        super().__init__(parent)
        self.setObjectName("heatmapRunStatusDialog")
        self.setWindowTitle(title)
        self.setModal(False)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        self.lbl_summary = QLabel("", self)
        self.lbl_summary.setObjectName("heatmapRunSummary")
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)
        self.table = _make_table(self, ["View", "状态", "原因"], fit_columns=(1,))
        self.table.setObjectName("heatmapRunTable")
        root.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel_run = QPushButton("取消本轮", self)
        self.btn_close = QPushButton("关闭", self)
        buttons.addWidget(self.btn_cancel_run)
        buttons.addWidget(self.btn_close)
        root.addLayout(buttons)
        set_unique_default_button(self.btn_close, self)
        self.btn_cancel_run.clicked.connect(self.cancel_requested)
        self.btn_close.clicked.connect(self.close)
        self.resize(560, 320)

    def show_rows(self, summary, rows, *, running):
        """``rows``: ``(view_name, status, reason)`` tuples in target order."""
        self.lbl_summary.setText(summary)
        self.table.setRowCount(len(rows))
        for row_idx, (name, status, reason) in enumerate(rows):
            self.table.setItem(row_idx, 0, _text_item(name))
            self.table.setItem(row_idx, 1, _text_item(status))
            self.table.setItem(row_idx, 2, _text_item(reason or ""))
        self.btn_cancel_run.setEnabled(bool(running))


__all__ = [
    "CandidateRow",
    "SelectionRow",
    "HeatmapSelectionDialog",
    "HeatmapExistingTargetsDialog",
    "HeatmapRunStatusDialog",
]
