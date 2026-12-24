"""Tell the importer how a table file is laid out.

Shown when a supported table file (Excel / CSV / ASCII) cannot be read
automatically, or when the user asks to read an opened one differently. The
dialog works on a :class:`TableHead` that the reader process already sent; it
never opens the file. Its result is a validated :class:`TableLayout`.
"""
from __future__ import annotations

from functools import partial

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...io.table_layout import (
    ENCODINGS, PREVIEW_COLUMNS, TIME_UNITS, TableHead, TableLayout, TablePreview, is_number,
    suggest_layout,
)
from ...ui_kit.control_style import set_control_role
from ...ui_kit.dialog_button_defaults import set_unique_default_button
from ...ui_kit.dialog_geometry import fit_window
from ...ui_kit.menus import apply_rounded_menu_chrome
from ...ui_kit.themes.active import SURFACE_COLORS
from ..widgets.elided_label import ElidedLabel

_SEPARATOR_LABELS = ((",", "逗号"), (";", "分号"), ("\t", "制表符"), (" ", "空格"))
_DECIMAL_LABELS = ((".", "点 ."), (",", "逗号 ,"))
_NAMES_SHOWN = 6


def column_letters(index) -> str:
    """0 -> A, 26 -> AA: the column names Excel shows."""
    text, index = "", index + 1
    while index:
        index, rest = divmod(index - 1, 26)
        text = chr(65 + rest) + text
    return text


class TableLayoutDialog(QDialog):
    """Preview of the first rows with the role of each row and the time column."""

    def __init__(self, file_name, head: TableHead, *, layout: TableLayout | None = None,
                 reason="", remaining=0, parent=None):
        super().__init__(parent)
        self.setObjectName("tableLayoutDialog")
        self.setWindowTitle("指定表格读取方式")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self._head = head
        self._preview = TablePreview(rows=())
        self._rates = {}  # sheet -> typed rate; a text file has the one key None
        self._problem = ""
        self._loading = False
        self._menu = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        title = ElidedLabel(str(file_name), self)
        title.setObjectName("tableLayoutTitle")
        root.addWidget(title)
        self.lbl_reason = QLabel(str(reason), self)
        self.lbl_reason.setObjectName("tableLayoutReason")
        self.lbl_reason.setTextFormat(Qt.PlainText)
        self.lbl_reason.setWordWrap(True)
        self.lbl_reason.setVisible(bool(reason))
        root.addWidget(self.lbl_reason)

        source = QHBoxLayout()
        source.setSpacing(8)
        self.combo_sheet = self._combo([(name, name) for name in head.sheet_names])
        self.combo_separator = self._combo(_SEPARATOR_LABELS)
        self.combo_encoding = self._combo([(name, name) for name in ENCODINGS])
        self.combo_decimal = self._combo(_DECIMAL_LABELS)
        if head.is_text:
            shown = (("分隔符", self.combo_separator), ("小数点", self.combo_decimal),
                     ("文件编码", self.combo_encoding))
        else:
            shown = (("工作表", self.combo_sheet),) if len(head.sheet_names) > 1 else ()
            if head.unlisted_sheets:
                self.combo_sheet.setToolTip(f"另有 {head.unlisted_sheets} 个工作表未列出")
        for label, combo in shown:
            source.addWidget(self._label(label, combo))
            source.addWidget(combo)
        for combo in (self.combo_sheet, self.combo_separator, self.combo_encoding,
                      self.combo_decimal):
            combo.setVisible(any(combo is item for _, item in shown))
        source.addStretch(1)
        if shown:
            root.addLayout(source)

        self.table = QTableWidget(self)
        self.table.setObjectName("tableLayoutPreview")
        self.table.setAccessibleName("文件开头预览")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.verticalHeader().setSectionsClickable(True)
        root.addWidget(self.table, 1)
        self.lbl_hint = QLabel("右键单元格，可直接指定这一行或这一列的用途", self)
        self.lbl_hint.setObjectName("tableLayoutHint")
        root.addWidget(self.lbl_hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.spin_header = self._row_spin(optional=True)
        self.spin_units = self._row_spin(optional=True)
        self.spin_data = self._row_spin(optional=False)
        for column, (label, spin) in enumerate((("通道名在第几行", self.spin_header),
                                                ("单位在第几行", self.spin_units),
                                                ("数据从第几行开始", self.spin_data))):
            grid.addWidget(self._label(label, spin), 0, column * 2)
            grid.addWidget(spin, 0, column * 2 + 1)
        self.combo_time = self._combo(())
        self.combo_time.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_time.setMinimumContentsLength(14)
        self.combo_time.view().setUniformItemSizes(True)  # up to 16384 Excel columns
        self.combo_unit = self._combo([(unit, unit) for unit in TIME_UNITS])
        self.edit_rate = QLineEdit(self)
        self.edit_rate.setObjectName("tableLayoutRate")
        self.edit_rate.setPlaceholderText("必填")
        self.edit_rate.setMaximumWidth(110)
        self.lbl_unit = self._label("时间单位", self.combo_unit)
        self.lbl_rate = self._label("采样率 (Hz)", self.edit_rate)
        grid.addWidget(self._label("时间列", self.combo_time), 1, 0)
        grid.addWidget(self.combo_time, 1, 1)
        for label, field in ((self.lbl_unit, self.combo_unit), (self.lbl_rate, self.edit_rate)):
            grid.addWidget(label, 1, 2)
            grid.addWidget(field, 1, 3)
        grid.setColumnStretch(6, 1)
        root.addLayout(grid)

        self.lbl_status = QLabel("", self)
        self.lbl_status.setObjectName("tableLayoutStatus")
        self.lbl_status.setTextFormat(Qt.PlainText)
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.check_rest = QCheckBox(f"其余 {remaining} 个打不开的表格也先按此读取", self)
        self.check_rest.setVisible(remaining > 0)
        buttons.addWidget(self.check_rest)
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_ok = QPushButton("读取", self)
        set_control_role(self.btn_ok, "primary", size="base")
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        root.addLayout(buttons)
        set_unique_default_button(self.btn_ok, self)

        self._load_preview(layout)
        self.combo_sheet.currentIndexChanged.connect(self._on_source_changed)
        self.combo_separator.currentIndexChanged.connect(self._on_source_changed)
        self.combo_encoding.currentIndexChanged.connect(self._on_source_changed)
        self.combo_decimal.currentIndexChanged.connect(self._on_source_changed)
        for spin in (self.spin_header, self.spin_units, self.spin_data):
            spin.valueChanged.connect(self._on_rows_changed)
        self.combo_time.currentIndexChanged.connect(self._refresh)
        self.combo_unit.currentIndexChanged.connect(self._refresh)
        self.edit_rate.textChanged.connect(self._refresh)
        self.table.customContextMenuRequested.connect(self._show_role_menu)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self.accept)
        fit_window(self, (760, 640), parent=parent, content_minimum=(560, 420))
        (self.btn_ok if self.btn_ok.isEnabled() or self.edit_rate.isHidden()
         else self.edit_rate).setFocus()

    # -- building ----------------------------------------------------------
    def _combo(self, items):
        combo = QComboBox(self)
        for value, label in items:
            combo.addItem(label, value)
        return combo

    def _label(self, text, buddy):
        label = QLabel(text, self)
        label.setBuddy(buddy)
        buddy.setAccessibleName(text)
        return label

    def _row_spin(self, *, optional):
        spin = QSpinBox(self)
        spin.setRange(0 if optional else 1, 1_048_576)
        spin.setMinimumWidth(84)
        if optional:
            spin.setSpecialValueText("无")
        return spin

    # -- content -----------------------------------------------------------
    def _load_preview(self, layout=None, **options):
        """Show one sheet / one way of splitting, and fill in the row fields."""
        if layout is not None:
            options = ({"separator": layout.separator, "encoding": layout.encoding,
                        "decimal": layout.decimal} if self._head.is_text
                       else {"sheet": layout.sheet})
            if not self._head.is_text and layout.sheet not in self._head.sheet_names:
                options, layout = {}, None
        self._rates[self._preview.sheet] = self.edit_rate.text()
        self._problem = ""
        try:
            self._preview = self._head.preview(**options)
        except ValueError as exc:
            self._problem = str(exc)
            self._preview = TablePreview(rows=(), **options)
        preview = self._preview
        self._loading = True
        try:
            for combo, value in ((self.combo_sheet, preview.sheet),
                                 (self.combo_separator, preview.separator),
                                 (self.combo_encoding, preview.encoding),
                                 (self.combo_decimal, preview.decimal)):
                combo.setCurrentIndex(max(combo.findData(value), 0))
            fields = suggest_layout(preview) if layout is None else {
                name: getattr(layout, name) for name in
                ("data_row", "header_row", "units_row", "time_column", "time_unit",
                 "sampling_rate")}
            for spin, row in ((self.spin_header, fields["header_row"]),
                              (self.spin_units, fields["units_row"]),
                              (self.spin_data, fields["data_row"])):
                spin.setValue(0 if row is None else row + 1)
            self.combo_unit.setCurrentIndex(self.combo_unit.findData(fields["time_unit"]))
            rate = fields["sampling_rate"]
            self.edit_rate.setText(self._rates.get(preview.sheet, "") if rate is None
                                   else f"{rate:.10g}")
            self._fill_table()
            self._fill_time_columns(fields["time_column"])
        finally:
            self._loading = False
        self._refresh()
        # A long banner must not push the rows in question out of view.
        first = min(row for row in (fields["header_row"], fields["units_row"], fields["data_row"])
                    if row is not None)
        item = self.table.item(max(first - 2, 0), 0)
        if item is not None:
            self.table.scrollToItem(item, QAbstractItemView.PositionAtTop)

    def _fill_table(self):
        rows = self._preview.rows
        width = len(rows[0]) if rows else 0
        self.table.clear()
        self.table.setRowCount(len(rows))
        self.table.setColumnCount(width)
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        for column in range(width):
            self.table.setColumnWidth(column, max(64, min(self.table.columnWidth(column), 170)))

    def _column_label(self, column):
        return str(column + 1) if self._head.is_text else column_letters(column)

    def _names(self):
        row = self.spin_header.value() - 1
        rows = self._preview.rows
        return rows[row] if 0 <= row < len(rows) else ()

    def _fill_time_columns(self, selected):
        """Offer every column of the file; only previewed ones can show a name."""
        names, combo = self._names(), self.combo_time
        count = max(self._preview.total_columns, 0 if selected is None else selected + 1)
        # Runs on every row change, so the long tail is only built when it differs.
        if combo.count() != count + 1:
            combo.clear()
            combo.addItem("没有时间列", None)
            for column in range(count):
                combo.addItem(f"{self._column_label(column)} 列", column)
        for column in range(min(count, PREVIEW_COLUMNS)):
            name = names[column] if column < len(names) else ""
            label = self._column_label(column)
            combo.setItemText(column + 1, f"{label} · {name}" if name else f"{label} 列")
        combo.setCurrentIndex(0 if selected is None else selected + 1)

    # -- reactions ---------------------------------------------------------
    def _on_source_changed(self, _index):
        if self._loading:
            return
        if self._head.is_text:
            self._load_preview(separator=self.combo_separator.currentData(),
                               encoding=self.combo_encoding.currentData(),
                               decimal=self.combo_decimal.currentData())
        else:
            self._load_preview(sheet=self.combo_sheet.currentData())

    def _on_rows_changed(self, _value):
        if self._loading:
            return
        self._loading = True
        try:
            self._fill_time_columns(self.combo_time.currentData())
        finally:
            self._loading = False
        self._refresh()

    def _show_role_menu(self, position):
        index = self.table.indexAt(position)
        if index.isValid():
            self._menu = self.role_menu(index.row(), index.column())
            self._menu.popup(self.table.viewport().mapToGlobal(position))

    def role_menu(self, row, column) -> QMenu:
        menu = apply_rounded_menu_chrome(QMenu(self))
        for text, spin in (("这一行是通道名", self.spin_header), ("这一行是单位", self.spin_units),
                           ("数据从这一行开始", self.spin_data)):
            menu.addAction(text).triggered.connect(partial(self._set_row, spin, row + 1))
        menu.addSeparator()
        menu.addAction("这一列是时间").triggered.connect(partial(self._set_time_column, column))
        return menu

    def _set_row(self, spin, value, _checked=False):
        spin.setValue(value)

    def _set_time_column(self, column, _checked=False):
        self.combo_time.setCurrentIndex(self.combo_time.findData(column))

    # -- result ------------------------------------------------------------
    def _fields(self):
        has_time = self.combo_time.currentData() is not None
        rate = None
        if not has_time:
            try:
                rate = float(self.edit_rate.text().strip())
            except ValueError:
                rate = None
        fields = {
            "data_row": self.spin_data.value() - 1,
            "header_row": self.spin_header.value() - 1 if self.spin_header.value() else None,
            "units_row": self.spin_units.value() - 1 if self.spin_units.value() else None,
            "time_column": self.combo_time.currentData(),
            "time_unit": self.combo_unit.currentData(),
            "sampling_rate": rate,
        }
        if self._head.is_text:
            fields.update(separator=self.combo_separator.currentData(),
                          encoding=self.combo_encoding.currentData(),
                          decimal=self.combo_decimal.currentData())
        else:
            fields["sheet"] = self.combo_sheet.currentData()
        return fields

    def layout_choice(self) -> TableLayout | None:
        """The stated layout, or ``None`` while it is incomplete."""
        if self._problem:
            return None
        try:
            return TableLayout(**self._fields())
        except ValueError:
            return None

    def apply_to_rest(self) -> bool:
        return not self.check_rest.isHidden() and self.check_rest.isChecked()

    def _current_problem(self, fields):
        if self._problem:
            return self._problem
        try:
            TableLayout(**fields)
        except ValueError as exc:
            return str(exc)
        rows, data = self._preview.rows, fields["data_row"]
        if data >= len(rows):
            return "" if self._preview.truncated else "数据起始行超出文件范围"
        column = fields["time_column"]
        if column is not None and column < len(rows[data]):
            text = rows[data][column]
            if not is_number(text, self._preview.decimal):
                shown = f"“{text}”不是数值" if text else "是空的"
                return f"时间列在第 {data + 1} 行{shown}，请检查数据起始行或时间列"
        # Only a preview of the whole table proves that there is nothing to read.
        if not self._preview.truncated and not self._channels(fields):
            return (("没有可读的通道" if column is None else "除时间外没有可读的通道")
                    + "，请检查时间列和数据起始行"
                    + ("，或换一种分隔符" if self._head.is_text else "")
                    + ("，或换一个工作表" if len(self._head.sheet_names) > 1 else ""))
        return ""

    def _refresh(self, *_args):
        if self._loading:
            return
        fields = self._fields()
        has_time = fields["time_column"] is not None
        for widget in (self.lbl_unit, self.combo_unit):
            widget.setVisible(has_time)
        for widget in (self.lbl_rate, self.edit_rate):
            widget.setVisible(not has_time)
        self._paint_roles(fields)
        problem = self._current_problem(fields)
        self.lbl_status.setText(problem or self._summary(fields))
        level = "problem" if problem else "ok"
        if self.lbl_status.property("level") != level:
            self.lbl_status.setProperty("level", level)
            self.lbl_status.style().unpolish(self.lbl_status)
            self.lbl_status.style().polish(self.lbl_status)
        self.btn_ok.setEnabled(not problem)

    def _channels(self, fields):
        """Labels of the previewed columns that would be read, without the time."""
        names = self._names()
        rows, units_row = self._preview.rows, fields["units_row"]
        units = rows[units_row] if units_row is not None and units_row < len(rows) else ()
        channels = []
        for column in range(self.table.columnCount()):
            name = names[column] if column < len(names) else ""
            filled = any(row[column] for row in rows[fields["data_row"]:])
            if column == fields["time_column"] or not (name or filled):
                continue
            unit = units[column].strip("[]") if column < len(units) else ""
            channels.append((name or f"Column{column + 1}") + (f" [{unit}]" if unit else ""))
        return channels

    def _summary(self, fields):
        channels, width = self._channels(fields), self.table.columnCount()
        far_time = fields["time_column"] is not None and fields["time_column"] >= width
        total = len(channels) + max(self._preview.total_columns - width - far_time, 0)
        shown = channels[:_NAMES_SHOWN]
        text = f"将读取 {total} 列" if total else "预览范围内没有看到通道"
        if shown:
            text += f"：{'、'.join(shown)}" + (" 等" if total > len(shown) else "")
        unseen = [name for name, hidden in (
            ("数据起始行", fields["data_row"] >= len(self._preview.rows)), ("时间列", far_time)) if hidden]
        if unseen:
            return f"{text}。{'和'.join(unseen)}不在预览范围内，读取时再检查"
        return text if total else f"{text}，读取时再检查"

    def _paint_roles(self, fields):
        roles = {fields["header_row"]: ("通道名", "SURFACE_SELECTED_BG", "SURFACE_ACTIVE_TEXT"),
                 fields["units_row"]: ("单位", "SURFACE_WARNING_BG", "SURFACE_WARNING_STRONG_TEXT")}
        roles.pop(None, None)
        data, time = fields["data_row"], fields["time_column"]
        labels = []
        for row in range(self.table.rowCount()):
            role, background, ink = roles.get(row, ("", None, "SURFACE_DISABLED_TEXT"))
            if not role and row >= data:
                role, ink = ("数据" if row == data else ""), "SURFACE_BODY_TEXT"
            labels.append(f"{row + 1}  {role}" if role else str(row + 1))
            for column in range(self.table.columnCount()):
                item = self.table.item(row, column)
                fill = background or ("SURFACE_HOVER_TINT" if column == time and row >= data else None)
                item.setBackground(QBrush(QColor(SURFACE_COLORS[fill])) if fill else QBrush())
                item.setForeground(QBrush(QColor(SURFACE_COLORS[ink])))
        self.table.setVerticalHeaderLabels(labels)
        self.table.setHorizontalHeaderLabels([
            f"{self._column_label(column)} · 时间" if column == time else self._column_label(column)
            for column in range(self.table.columnCount())])
