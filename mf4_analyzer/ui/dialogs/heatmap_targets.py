"""Multichannel heatmap pickers and run status (spec S2/S3/S7, plan T4).

Pure-data widgets: they receive candidate rows / plans and call the host's
``planner`` / ``submitter`` callables.  They never read or write a View,
the navigator, the shared signal combo or ``pane.sources``; closing, Esc
or Cancel therefore has no side effect at all.
"""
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
from ...ui_kit.widgets.search_field import SearchField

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


class HeatmapNewTargetsDialog(QDialog):
    """「多通道计算到新 View…」picker with a live plan preview.

    ``planner(keys) -> plan`` is called on every selection change;
    ``submitter(plan) -> result`` on confirm (``result.accepted`` closes,
    otherwise ``result.message`` is shown and ``result.plan`` adopted).
    """

    def __init__(self, parent, *, section_label, header_lines, candidates,
                 selected, planner, submitter):
        super().__init__(parent)
        self.setObjectName("heatmapNewTargetsDialog")
        self.setWindowTitle(f"多通道计算到新 View · {section_label}")
        self._candidates = list(candidates)
        self._planner = planner
        self._submitter = submitter
        self._checked = {row.key for row in self._candidates if row.key in set(selected)}
        self.plan = None
        self.result_value = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        self.lbl_header = QLabel("\n".join(header_lines), self)
        self.lbl_header.setObjectName("heatmapDialogHeader")
        self.lbl_header.setTextFormat(Qt.PlainText)
        self.lbl_header.setWordWrap(True)
        root.addWidget(self.lbl_header)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.search = SearchField("搜索信号或来源", self)
        self.search.setObjectName("heatmapDialogSearch")
        tools.addWidget(self.search, 1)
        self.btn_select_visible = QPushButton("全选筛选结果", self)
        self.btn_clear = QPushButton("清空", self)
        tools.addWidget(self.btn_select_visible)
        tools.addWidget(self.btn_clear)
        root.addLayout(tools)

        self.table = _make_table(
            self, ["选择", "来源", "信号", "单位", "Fs", "目标 View", "状态"],
            fit_columns=(0, 3, 4),
        )
        self.table.setObjectName("heatmapDialogTable")
        root.addWidget(self.table, 1)

        self.lbl_hidden = QLabel("", self)
        self.lbl_hidden.setObjectName("heatmapDialogHiddenSelected")
        root.addWidget(self.lbl_hidden)
        self.lbl_summary = QLabel("", self)
        self.lbl_summary.setObjectName("heatmapDialogSummary")
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)
        self.lbl_error = QLabel("", self)
        self.lbl_error.setObjectName("heatmapDialogError")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setTextFormat(Qt.PlainText)
        root.addWidget(self.lbl_error)
        note = QLabel("原 View 保留。每张图可以独立调整。", self)
        note.setObjectName("heatmapDialogNote")
        root.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_ok = QPushButton("新建并计算", self)
        self.btn_ok.setProperty("role", "primary")
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        root.addLayout(buttons)
        set_unique_default_button(self.btn_ok, self)

        self._populate()
        self.search.textChanged.connect(self._apply_filter)
        self.search.escape_requested.connect(self.reject)
        self.btn_select_visible.clicked.connect(self.select_visible)
        self.btn_clear.clicked.connect(self.clear_selection)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self._submit)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.toggled_row.connect(self._toggle_row)
        self._replan()
        self.resize(760, 460)

    # -- table -------------------------------------------------------------

    def _populate(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._candidates))
        for row_idx, row in enumerate(self._candidates):
            check = QTableWidgetItem("")
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if row.key in self._checked else Qt.Unchecked)
            check.setData(_KEY_ROLE, row.key)
            check.setToolTip(row.tooltip)
            self.table.setItem(row_idx, 0, check)
            self.table.setItem(row_idx, 1, _text_item(row.source, row.tooltip))
            self.table.setItem(row_idx, 2, _text_item(row.signal, row.tooltip))
            self.table.setItem(row_idx, 3, _text_item(row.unit))
            self.table.setItem(row_idx, 4, _text_item(row.fs_text))
            self.table.setItem(row_idx, 5, _text_item(""))
            self.table.setItem(row_idx, 6, _text_item(""))
        self.table.blockSignals(False)
        if self._candidates:
            self.table.setCurrentCell(0, 0)

    def selected_keys(self) -> list:
        """Checked keys in stable candidate (= preview) order."""
        return [row.key for row in self._candidates if row.key in self._checked]

    def _row_visible(self, row) -> bool:
        needle = self.search.text().strip().casefold()
        if not needle:
            return True
        hay = f"{row.signal} {row.source} {row.unit}".casefold()
        return needle in hay

    def _apply_filter(self, _text=None):
        for row_idx, row in enumerate(self._candidates):
            self.table.setRowHidden(row_idx, not self._row_visible(row))
        self._refresh_hidden_label()

    def _refresh_hidden_label(self):
        hidden = sum(
            1 for row in self._candidates
            if row.key in self._checked and not self._row_visible(row)
        )
        self.lbl_hidden.setText(f"另有 {hidden} 个已选项在筛选结果之外" if hidden else "")
        self.lbl_hidden.setVisible(bool(hidden))

    def _set_checked(self, keys, value):
        changed = False
        for key in keys:
            if value and key not in self._checked:
                self._checked.add(key)
                changed = True
            elif not value and key in self._checked:
                self._checked.discard(key)
                changed = True
        if not changed:
            return
        self.table.blockSignals(True)
        for row_idx, row in enumerate(self._candidates):
            item = self.table.item(row_idx, 0)
            item.setCheckState(Qt.Checked if row.key in self._checked else Qt.Unchecked)
        self.table.blockSignals(False)
        self._replan()

    def select_visible(self):
        self._set_checked(
            [row.key for row in self._candidates if self._row_visible(row)], True,
        )

    def clear_selection(self):
        self._set_checked(list(self._checked), False)

    def _toggle_row(self, row_idx):
        if not 0 <= row_idx < len(self._candidates):
            return
        key = self._candidates[row_idx].key
        self._set_checked([key], key not in self._checked)

    def _on_item_changed(self, item):
        if item.column() != 0:
            return
        key = item.data(_KEY_ROLE)
        self._set_checked([key], item.checkState() == Qt.Checked)

    # -- plan --------------------------------------------------------------

    def _replan(self):
        self.lbl_error.setText("")
        self._show_plan(self._planner(self.selected_keys()))

    def _show_plan(self, plan):
        self.plan = plan
        by_key = {row.key: row for row in getattr(plan, "rows", ())}
        self.table.blockSignals(True)
        for row_idx, row in enumerate(self._candidates):
            planned = by_key.get(row.key)
            name_item = self.table.item(row_idx, 5)
            status_item = self.table.item(row_idx, 6)
            if planned is None:
                name_item.setText("")
                status_item.setText("")
                continue
            name_item.setText(planned.target_name)
            name_item.setToolTip(f"{planned.target_name}\n{planned.full_label}")
            status = "；".join(planned.blockers) or "；".join(planned.notes) or "可计算"
            status_item.setText(status)
            status_item.setToolTip(status)
        self.table.blockSignals(False)
        count = len(by_key)
        if plan is None or count == 0:
            self.lbl_summary.setText("未选择任何信号")
        elif plan.capacity_error:
            self.lbl_summary.setText(f"{plan.summary()}\n{plan.capacity_error}")
        elif plan.blocked_rows:
            self.lbl_summary.setText(
                f"{plan.summary()}\n{len(plan.blocked_rows)} 项不可计算，请修正或取消勾选"
            )
        else:
            self.lbl_summary.setText(plan.summary())
        can = bool(plan is not None and count and plan.can_submit)
        self.btn_ok.setEnabled(can)
        self.btn_ok.setText(f"新建并计算 {count} 项" if count else "新建并计算")
        self._refresh_hidden_label()

    def _submit(self):
        if self.plan is None or not self.btn_ok.isEnabled():
            return
        # Guard double clicks: the button stays disabled until a refusal.
        self.btn_ok.setEnabled(False)
        result = self._submitter(self.plan)
        if result.accepted:
            self.result_value = result
            self.accept()
            return
        if result.plan is not None:
            self._show_plan(result.plan)
        else:
            self._show_plan(self.plan)
        self.lbl_error.setText(result.message)


class HeatmapExistingTargetsDialog(QDialog):
    """「计算已有 View…」: pick saved single-pane heatmap Views by stable id."""

    def __init__(self, parent, *, section_label, rows, submitter):
        super().__init__(parent)
        self.setObjectName("heatmapExistingTargetsDialog")
        self.setWindowTitle(f"计算已有 View · {section_label}")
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
    "HeatmapExistingTargetsDialog",
    "HeatmapNewTargetsDialog",
    "HeatmapRunStatusDialog",
]
