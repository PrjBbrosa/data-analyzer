"""FRF output multi-select (spec S5, plan T7).

Pure-data picker: it receives candidate rows (already filtered to the input's
logical source, input excluded) and returns the checked outputs in the order
the user checked them.  It never reads or writes a View; Cancel / Esc has no
side effect.  Unit conflicts and unknown units are shown here as a preview;
the Inspector is what blocks or asks for confirmation.
"""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.widgets.search_field import SearchField
from .heatmap_targets import _KEY_ROLE, _make_table, _text_item


def frf_output_unit_issue(input_unit, output_units) -> tuple[str, str]:
    """``(kind, message)`` for a multi-output unit check (Qt-free).

    ``kind`` is ``"conflict"`` when two known output units differ (no
    automatic conversion in the first release), ``"unknown"`` when the input
    or any output has no unit (the message names the channels), else ``""``.
    ``output_units`` is an ordered ``[(label, unit), ...]``.
    """
    known = []
    missing = []
    for label, unit in output_units:
        text = str(unit or "").strip()
        if text:
            if text not in known:
                known.append(text)
        else:
            missing.append(str(label))
    if len(known) > 1:
        return "conflict", (
            f"输出单位不一致（{'、'.join(known)}），不能共用幅值轴；"
            "请分开分析，首版不自动换算"
        )
    input_text = str(input_unit or "").strip()
    if not input_text:
        missing.insert(0, "输入")
    if missing:
        return "unknown", f"单位缺失：{'、'.join(missing)}"
    return "", ""


class FrfOutputsDialog(QDialog):
    """Search, check, clear and review every selected output."""

    def __init__(self, parent, *, input_text, candidates, selected, input_unit=""):
        super().__init__(parent)
        self.setObjectName("frfOutputsDialog")
        self.setWindowTitle("选择频响输出")
        self._candidates = list(candidates)
        known = {row.key for row in self._candidates}
        # Selection order is the plot / color order (spec S6.1).
        self._order = [key for key in selected if key in known]
        self._input_unit = str(input_unit or "")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        self.lbl_header = QLabel(str(input_text), self)
        self.lbl_header.setObjectName("frfOutputsHeader")
        self.lbl_header.setTextFormat(Qt.PlainText)
        self.lbl_header.setWordWrap(True)
        root.addWidget(self.lbl_header)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.search = SearchField("搜索输出信号", self)
        self.search.setObjectName("frfOutputsSearch")
        tools.addWidget(self.search, 1)
        self.btn_select_visible = QPushButton("全选筛选结果", self)
        self.btn_clear = QPushButton("清空", self)
        tools.addWidget(self.btn_select_visible)
        tools.addWidget(self.btn_clear)
        root.addLayout(tools)

        self.table = _make_table(
            self, ["选择", "顺序", "信号", "单位", "来源"], fit_columns=(0, 1, 3),
        )
        self.table.setObjectName("frfOutputsTable")
        root.addWidget(self.table, 1)

        self.lbl_selected = QLabel("", self)
        self.lbl_selected.setObjectName("frfOutputsSelected")
        self.lbl_selected.setWordWrap(True)
        self.lbl_selected.setTextFormat(Qt.PlainText)
        root.addWidget(self.lbl_selected)
        self.lbl_units = QLabel("", self)
        self.lbl_units.setObjectName("frfOutputsUnits")
        self.lbl_units.setWordWrap(True)
        self.lbl_units.setTextFormat(Qt.PlainText)
        root.addWidget(self.lbl_units)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_ok = QPushButton("应用", self)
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
        self.btn_ok.clicked.connect(self.accept)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.toggled_row.connect(self._toggle_row)
        self._refresh()
        self.resize(560, 420)

    def _populate(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._candidates))
        for row_idx, row in enumerate(self._candidates):
            check = QTableWidgetItem("")
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            check.setData(_KEY_ROLE, row.key)
            check.setToolTip(row.tooltip)
            self.table.setItem(row_idx, 0, check)
            self.table.setItem(row_idx, 1, _text_item(""))
            self.table.setItem(row_idx, 2, _text_item(row.signal, row.tooltip))
            self.table.setItem(row_idx, 3, _text_item(row.unit or "—"))
            self.table.setItem(row_idx, 4, _text_item(row.source, row.tooltip))
        self.table.blockSignals(False)
        if self._candidates:
            self.table.setCurrentCell(0, 0)

    def selected_keys(self) -> list:
        """Checked outputs in the order they were checked."""
        return list(self._order)

    def _row_visible(self, row) -> bool:
        needle = self.search.text().strip().casefold()
        if not needle:
            return True
        return needle in f"{row.signal} {row.source} {row.unit}".casefold()

    def _apply_filter(self, _text=None):
        for row_idx, row in enumerate(self._candidates):
            self.table.setRowHidden(row_idx, not self._row_visible(row))
        self._refresh()

    def _set_checked(self, keys, value):
        changed = False
        for key in keys:
            if value and key not in self._order:
                self._order.append(key)
                changed = True
            elif not value and key in self._order:
                self._order.remove(key)
                changed = True
        if changed:
            self._refresh()

    def select_visible(self):
        self._set_checked(
            [row.key for row in self._candidates if self._row_visible(row)], True,
        )

    def clear_selection(self):
        self._set_checked(list(self._order), False)

    def _toggle_row(self, row_idx):
        if not 0 <= row_idx < len(self._candidates):
            return
        key = self._candidates[row_idx].key
        self._set_checked([key], key not in self._order)

    def _on_item_changed(self, item):
        if item.column() != 0:
            return
        self._set_checked([item.data(_KEY_ROLE)], item.checkState() == Qt.Checked)

    def _refresh(self):
        position = {key: index + 1 for index, key in enumerate(self._order)}
        self.table.blockSignals(True)
        for row_idx, row in enumerate(self._candidates):
            self.table.item(row_idx, 0).setCheckState(
                Qt.Checked if row.key in position else Qt.Unchecked
            )
            self.table.item(row_idx, 1).setText(
                str(position[row.key]) if row.key in position else ""
            )
        self.table.blockSignals(False)
        by_key = {row.key: row for row in self._candidates}
        names = [by_key[key].signal for key in self._order]
        hidden = sum(1 for key in self._order if not self._row_visible(by_key[key]))
        text = f"已选 {len(names)}：{'、'.join(names)}" if names else "未选择输出"
        if hidden:
            text += f"（其中 {hidden} 个在筛选结果之外）"
        self.lbl_selected.setText(text)
        _kind, message = (
            frf_output_unit_issue(
                self._input_unit,
                [(by_key[key].signal, by_key[key].unit) for key in self._order],
            ) if len(self._order) > 1 else ("", "")
        )
        self.lbl_units.setText(message)
        self.lbl_units.setVisible(bool(message))
        self.btn_ok.setEnabled(bool(self._order))
        self.btn_ok.setText(f"应用 {len(names)} 个输出" if names else "应用")
