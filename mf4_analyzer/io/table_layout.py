"""Where the names, units, samples and time are in a table file.

The automatic readers decide this from evidence in the file. When they cannot,
or decide wrongly, the user states it once in a dialog and the same
:class:`TableLayout` is used for reading, for the project file and for the
next read of that file. Nothing here guesses a sample rate or repairs values:
a layout only says which physical row and column means what.

Rows and columns are zero-based physical positions in the file or worksheet.
This module is GUI-free and loads pandas only inside the functions that need it.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re
from pathlib import Path

EXCEL_SUFFIXES = frozenset({".xlsx", ".xls"})
TEXT_SUFFIXES = frozenset({".csv", ".fdc", ".asc"})
TABLE_SUFFIXES = EXCEL_SUFFIXES | TEXT_SUFFIXES

PREVIEW_ROWS = 60
PREVIEW_COLUMNS = 64
PREVIEW_SHEETS = 50
_PREVIEW_BYTES = 262_144
_CELL_CHARS = 80

TIME_UNITS = ("s", "ms", "us", "ns")
SEPARATORS = (",", ";", "\t", " ")
ENCODINGS = ("utf-8", "utf-8-sig", "utf-16", "gb18030", "latin1")
DECIMALS = (".", ",")

_LOOSE_TIME_NAMES = ("time", "zeit", "timestamp", "时间", "時間", "t")


@dataclass(frozen=True)
class TableLayout:
    data_row: int
    header_row: int | None = None
    units_row: int | None = None
    time_column: int | None = None
    time_unit: str = "s"
    sampling_rate: float | None = None
    sheet: str | None = None
    separator: str = ","
    encoding: str = "utf-8"
    decimal: str = "."

    def __post_init__(self):
        problem = self.problem()
        if problem:
            raise ValueError(problem)

    def problem(self) -> str:
        """Why this layout cannot be used, or an empty string."""
        for value in (self.data_row, self.header_row, self.units_row, self.time_column):
            if value is not None and (type(value) is not int or value < 0):
                return "行号和列号必须是有效的位置"
        if self.data_row is None:
            return "请指定数据从哪一行开始"
        if self.header_row is not None and self.header_row >= self.data_row:
            return "通道名所在行必须在数据之前"
        if self.units_row is not None and self.units_row >= self.data_row:
            return "单位所在行必须在数据之前"
        if self.units_row is not None and self.units_row == self.header_row:
            return "通道名和单位不能是同一行"
        if self.time_unit not in TIME_UNITS:
            return "时间单位不受支持"
        if self.time_column is None:
            rate = self.sampling_rate
            if (isinstance(rate, bool) or not isinstance(rate, (int, float))
                    or not math.isfinite(rate) or rate <= 0):
                return "没有时间列时，请填写采样率"
        if self.separator not in SEPARATORS or self.decimal not in DECIMALS:
            return "分隔符或小数点不受支持"
        if self.separator == self.decimal:
            return "分隔符和小数点不能相同"
        if self.encoding not in ENCODINGS:
            return "文件编码不受支持"
        return ""

    def to_payload(self) -> dict:
        payload = {"data_row": self.data_row, "header_row": self.header_row,
                   "units_row": self.units_row, "time_column": self.time_column,
                   "time_unit": self.time_unit, "sampling_rate": self.sampling_rate}
        if self.sheet is not None:
            payload["sheet"] = self.sheet
        else:
            payload.update(separator=self.separator, encoding=self.encoding,
                           decimal=self.decimal)
        return payload

    @classmethod
    def from_payload(cls, payload) -> "TableLayout":
        """Rebuild a saved layout. An altered or incomplete one is an error."""
        if not isinstance(payload, dict):
            raise ValueError("表格读取设置无效")
        known = {name: payload[name] for name in cls.__dataclass_fields__ if name in payload}
        try:
            return cls(**known)
        except TypeError as exc:
            raise ValueError("表格读取设置无效") from exc


@dataclass(frozen=True)
class TablePreview:
    """The first rows of one sheet, or of a text file split one way, as text."""

    rows: tuple[tuple[str, ...], ...]
    sheet: str | None = None
    separator: str = ","
    encoding: str = "utf-8"
    decimal: str = "."
    total_columns: int = 0
    truncated: bool = False


class TableHead:
    """The start of a table file, read once in the reader process.

    Changing the sheet, separator or encoding in the dialog only looks at what
    is already here; the file itself is never opened in the GUI process.
    """

    def __init__(self, payload):
        self.sheet_names = tuple(sheet["name"] for sheet in payload.get("sheets", ()))
        self.unlisted_sheets = int(payload.get("unlisted_sheets", 0))
        self._sheets = {sheet["name"]: sheet for sheet in payload.get("sheets", ())}
        self._raw = payload.get("raw", "").encode("latin1")
        self._more = bool(payload.get("more"))

    @property
    def is_text(self) -> bool:
        return not self._sheets

    def preview(self, *, sheet=None, separator=None, encoding=None, decimal=None) -> TablePreview:
        if self.is_text:
            return self._text_preview(separator, encoding, decimal)
        if sheet is not None and sheet not in self._sheets:
            raise ValueError(f"找不到工作表“{sheet}”")
        if sheet is None:
            # A cover page often comes first: start at the first sheet with samples.
            sheet = next((name for name in self.sheet_names
                          if _first_sample_row(self._sheets[name]["rows"], ".") is not None),
                         self.sheet_names[0])
        found = self._sheets[sheet]
        return TablePreview(rows=tuple(tuple(row) for row in found["rows"]), sheet=sheet,
                            total_columns=found["total_columns"], truncated=found["truncated"])

    def _text_preview(self, separator, encoding, decimal):
        encoding = encoding or _detect_encoding(self._raw, self._more)
        # Physical lines, as file iteration sees them: ``str.splitlines`` also
        # splits on form feeds and would shift every row number after one.
        lines = re.split(r"\r\n|\r|\n", _decode(self._raw, encoding, self._more))
        if self._more or not lines[-1]:
            lines.pop()
        more = self._more or len(lines) > PREVIEW_ROWS
        lines = lines[:PREVIEW_ROWS]
        separator = separator or _detect_separator(lines)
        rows = [split_line(line, separator) for line in lines]
        decimal = decimal or _detect_decimal(rows, separator)
        cells, total, truncated = _preview_cells(rows, more)
        return TablePreview(rows=cells, separator=separator, encoding=encoding, decimal=decimal,
                            total_columns=total, truncated=truncated)


def is_table_path(path) -> bool:
    return Path(path).suffix.lower() in TABLE_SUFFIXES


def _cell_text(value) -> str:
    """The whole cell as text; numbers with the 15 digits Excel shows."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return (f"{value:.15g}" if isinstance(value, float) else str(value)).strip()


def is_number(text, decimal=".") -> bool:
    text = text.strip()
    if decimal == ",":
        text = text.replace(",", ".")
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def _numeric_share(row, decimal):
    filled = [cell for cell in row if cell]
    if not filled:
        return 0.0
    return sum(is_number(cell, decimal) for cell in filled) / len(filled)


def split_name_unit(text) -> tuple[str, str]:
    """``时间(s)`` / ``Torque [Nm]`` -> name and unit; no bracket -> no unit."""
    text = text.strip()
    for opening, closing in (("[", "]"), ("(", ")"), ("（", "）")):
        if text.endswith(closing) and opening in text:
            name, unit = text[:-1].rsplit(opening, 1)
            if name.strip() and 0 < len(unit.strip()) <= 12:
                return name.strip(), unit.strip()
    return text, ""


def _time_unit(text) -> str | None:
    unit = text.strip().strip("[]()（）").casefold()
    unit = {"sec": "s", "second": "s", "seconds": "s", "秒": "s", "毫秒": "ms",
            "µs": "us", "μs": "us", "微秒": "us"}.get(unit, unit)
    return unit if unit in TIME_UNITS else None


def _first_sample_row(rows, decimal) -> int | None:
    """Samples start where a numeric row is followed by another one.

    One lone numeric line in a banner (a date, a serial number) does not qualify.
    """
    for index, row in enumerate(rows):
        if _numeric_share(row, decimal) < .6:
            continue
        below = rows[index + 1] if index + 1 < len(rows) else None
        if below is None or (_numeric_share(below, decimal) >= .6
                             and abs(sum(map(bool, below)) - sum(map(bool, row))) <= 1):
            return index
    return None


def suggest_layout(preview: TablePreview) -> dict:
    """Starting values for the dialog; the user confirms or changes them.

    Returns plain fields, not a :class:`TableLayout`: without a time column
    the sample rate is unknown and stays ``None`` instead of being invented.
    """
    rows, decimal = preview.rows, preview.decimal
    data_row = _first_sample_row(rows, decimal)
    if data_row is None:
        data_row = min(1, max(len(rows) - 1, 0))
    data = rows[data_row] if rows else ()
    width = sum(bool(cell) for cell in data)

    # The nearest rows above that name about as many columns as there are samples.
    labels = [index for index in range(data_row - 1, -1, -1)
              if sum(bool(cell) for cell in rows[index]) >= max(1, math.ceil(width * .6))
              and _numeric_share(rows[index], decimal) < .5][:2]
    header_row = units_row = None
    if len(labels) == 2 and labels[0] == labels[1] + 1 and _looks_like_units(rows[labels[0]]):
        units_row, header_row = labels
    elif labels:
        header_row = labels[0]

    time_column, unit = None, "s"
    if header_row is not None:
        for column, cell in enumerate(rows[header_row]):
            name, bracket = split_name_unit(cell)
            if name.casefold().rstrip("_ ") not in _LOOSE_TIME_NAMES:
                continue
            time_column = column
            below = rows[units_row][column] if units_row is not None else ""
            unit = _time_unit(below) or _time_unit(bracket) or "s"
            break
    return {"data_row": data_row, "header_row": header_row, "units_row": units_row,
            "time_column": time_column, "time_unit": unit, "sampling_rate": None}


def _looks_like_units(row) -> bool:
    filled = [cell for cell in row if cell]
    short = sum(len(cell.strip("[]()（）")) <= 6 for cell in filled)
    return bool(filled) and short / len(filled) >= .8


# -- preview ---------------------------------------------------------------

def read_head(path) -> dict:
    """The bounded start of ``path`` as plain data for :class:`TableHead`."""
    path = Path(path)
    if path.suffix.lower() not in EXCEL_SUFFIXES:
        with path.open("rb") as stream:
            raw = stream.read(_PREVIEW_BYTES + 1)
        if not raw.strip():
            raise ValueError("文件是空的")
        # latin1 maps every byte to one character, so nothing is decoded yet.
        return {"raw": raw[:_PREVIEW_BYTES].decode("latin1"), "more": len(raw) > _PREVIEW_BYTES}

    import pandas as pd

    sheets = []
    with pd.ExcelFile(path, engine=_engine(path)) as book:
        names = [str(name) for name in book.sheet_names]
        if not names:
            raise ValueError("工作簿里没有工作表")
        for name in names[:PREVIEW_SHEETS]:
            frame = pd.read_excel(book, sheet_name=name, header=None,
                                  nrows=PREVIEW_ROWS + 1, dtype=object)
            rows = [tuple(row) for row in frame.itertuples(index=False, name=None)]
            more = len(rows) > PREVIEW_ROWS or _goes_on(book, name)
            cells, total, truncated = _preview_cells(rows[:PREVIEW_ROWS], more)
            sheets.append({"name": name, "rows": [list(row) for row in cells],
                           "total_columns": total, "truncated": truncated})
    return {"sheets": sheets, "unlisted_sheets": len(names) - len(sheets)}


def _goes_on(book, name) -> bool:
    """Whether the sheet has rows after the ones read for the preview.

    pandas drops trailing blank rows, so few rows back can also mean a gap.
    """
    if book.engine == "xlrd":
        return book.book.sheet_by_name(name).nrows > PREVIEW_ROWS + 1
    return next(book.book[name].iter_rows(min_row=PREVIEW_ROWS + 2), None) is not None


def _preview_cells(rows, more_rows):
    total = max((len(row) for row in rows), default=0)
    width = min(total, PREVIEW_COLUMNS)
    cells = tuple(tuple(_cell_text(row[i])[:_CELL_CHARS] if i < len(row) else ""
                        for i in range(width)) for row in rows)
    return cells, total, bool(more_rows or total > width)


def _decode(raw, encoding, more) -> str:
    import codecs

    try:
        return codecs.getincrementaldecoder(encoding)().decode(raw, final=not more)
    except UnicodeError as exc:
        raise ValueError(f"无法按 {encoding} 编码读取文件") from exc


def _detect_encoding(raw, more) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    for encoding in ("utf-8", "gb18030"):
        try:
            _decode(raw, encoding, more)
            return encoding
        except ValueError:
            continue
    return "latin1"


def split_line(line, separator) -> list[str]:
    import csv

    if separator == " ":
        return line.split()
    try:
        return next(csv.reader([line], delimiter=separator), [])
    except csv.Error:
        return line.split(separator)


def _detect_separator(lines) -> str:
    """The separator that gives most lines the same number of columns."""
    from collections import Counter

    best = (0, 0, ",")
    for separator in SEPARATORS:
        widths = Counter(n for n in (len(split_line(line, separator)) for line in lines) if n > 1)
        if not widths:
            continue
        columns, count = max(widths.items(), key=lambda item: (item[1], item[0]))
        if (count, columns) > best[:2]:
            best = (count, columns, separator)
    return best[2]


def _detect_decimal(rows, separator) -> str:
    if separator == ",":
        return "."
    cells = [cell.strip() for row in rows for cell in row]
    comma = sum("," in cell and is_number(cell, ",") for cell in cells)
    dot = sum("." in cell and is_number(cell) for cell in cells)
    return "," if comma > dot else "."


def _engine(path) -> str:
    return "openpyxl" if path.suffix.lower() == ".xlsx" else "xlrd"


def _unique_names(labels, positions) -> list[str]:
    names, seen = [], set()
    for position, label in zip(positions, labels):
        base = label or f"Column{position}"
        name, suffix = base, 2
        while name in seen:
            name, suffix = f"{base}_{suffix}", suffix + 1
        seen.add(name)
        names.append(name)
    return names


def apply_layout(frame, layout: TableLayout, *, names=(), unit_cells=()):
    """Name the sample rows; returns ``(frame, units, source_rows, time_name)``.

    ``frame`` holds only the rows from ``layout.data_row`` on. ``names`` and
    ``unit_cells`` are the texts of the two label rows, by physical column.
    """
    width = frame.shape[1]
    if not len(frame):
        raise ValueError("数据起始行之后没有数据")
    if layout.time_column is not None and layout.time_column >= width:
        raise ValueError("时间列超出文件范围")

    def padded(cells):
        cells = [_cell_text(cell) for cell in cells][:width]
        return cells + [""] * (width - len(cells))

    names, unit_cells = padded(names), padded(unit_cells)
    # A column without a name and without one sample is padding, not a channel.
    kept = [i for i in range(width) if names[i] or i == layout.time_column
            or frame.iloc[:, i].notna().any()]
    frame = frame.iloc[:, kept].reset_index(drop=True).infer_objects()
    columns = _unique_names([names[i] for i in kept], [i + 1 for i in kept])
    frame.columns = columns
    units = {name: unit_cells[i].strip("[]") for name, i in zip(columns, kept)
             if unit_cells[i].strip("[]")}
    time_name = None
    if layout.time_column is not None:
        time_name = columns[kept.index(layout.time_column)]
        units[time_name] = layout.time_unit
    source_rows = range(layout.data_row + 1, layout.data_row + 1 + len(frame))
    return frame, units, source_rows, time_name


def evident_excel_layout(frame) -> TableLayout | None:
    """The layout of a worksheet that pandas read with row 0 as its header.

    Same evidence the CSV reader asks for: a cell that is exactly a known time
    name, a wholly textual label row, and numeric time right below it. Anything
    weaker is left to the user.
    """
    from .ascii_format import _TIME_NAMES

    head = [tuple(_cell_text(cell) for cell in row)
            for row in frame.head(PREVIEW_ROWS).itertuples(index=False, name=None)]
    rows = [tuple(_cell_text(name) for name in frame.columns), *head]
    for header, row in enumerate(rows):
        column = next((i for i, cell in enumerate(row) if cell.casefold() in _TIME_NAMES), None)
        if column is None or any(is_number(cell) for cell in row if cell):
            continue
        units, data, unit = None, header + 1, "s"
        if (data < len(rows) and _time_unit(rows[data][column])
                and not any(is_number(cell) for cell in rows[data] if cell)):
            unit = _time_unit(rows[data][column])
            units, data = data, data + 1
        if data < len(rows) and is_number(rows[data][column]):
            return TableLayout(data_row=data, header_row=header, units_row=units,
                               time_column=column, time_unit=unit)
        return None
    return None


def with_sampling_rate(layout: TableLayout, rate) -> TableLayout:
    """A project keeps the rate the user last set for a file without time."""
    if layout.time_column is not None or rate is None:
        return layout
    return replace(layout, sampling_rate=float(rate))
