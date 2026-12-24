"""Reading a table by its real rows: automatic evidence and user-stated layouts."""
import datetime

import numpy as np
import openpyxl
import pytest

from mf4_analyzer.io.loader import DataLoader
from mf4_analyzer.io.table_layout import (
    TableHead, TableLayout, split_name_unit, suggest_layout,
)

SAMPLES = [[i * .01, i * 1.5, i * 2.0] for i in range(50)]
BANNER = [["EPS test report"], ["Operator", "X"], ["Date", datetime.datetime(2026, 1, 1)], []]


def workbook(path, rows, *, sheet="Data", first_sheet=None):
    book = openpyxl.Workbook()
    page = book.active
    if first_sheet is not None:
        page.title = first_sheet
        page.append(["cover page"])
        page = book.create_sheet(sheet)
    else:
        page.title = sheet
    for row in rows:
        page.append(row)
    book.save(path)
    return path


def suggested(path, **options):
    preview = TableHead(DataLoader.preview_table(path)).preview(**options)
    return preview, suggest_layout(preview)


def load(path, **layout):
    return DataLoader.load_table(path, layout=TableLayout(**layout).to_payload())


def check_samples(data, names=("Time", "Torque", "Angle")):
    assert list(data.columns) == list(names)
    np.testing.assert_allclose(data.to_numpy(dtype=float), SAMPLES, rtol=0, atol=1e-12)


# -- Excel reads itself when the evidence is as strong as for CSV -------------

@pytest.mark.parametrize("prefix", [[], BANNER])
@pytest.mark.parametrize("unit_row", [[], [["s", "Nm", "deg"]]])
def test_excel_finds_a_time_header_below_a_banner_and_a_unit_row(tmp_path, prefix, unit_row):
    path = workbook(tmp_path / "a.xlsx", prefix + [["Time", "Torque", "Angle"]] + unit_row + SAMPLES)
    data, _channels, units = DataLoader.load_excel(path)
    check_samples(data)
    assert units.get("Torque") == ("Nm" if unit_row else None)


def test_excel_unit_row_in_milliseconds_is_converted(tmp_path):
    path = workbook(tmp_path / "a.xlsx", [["Time", "Torque"], ["ms", "Nm"]]
                    + [[i * 10, i] for i in range(20)])
    data, _channels, units = DataLoader.load_excel(path)
    np.testing.assert_allclose(data["Time"], np.arange(20) * .01)
    assert units["Time"] == "s"


@pytest.mark.parametrize("rows", [
    [["report"], ["Torque", "Angle"]] + [row[1:] for row in SAMPLES],
    [["Time", "Torque"], ["furlong", "Nm"], [0.0, 1.0], [.1, 2.0]],
])
def test_excel_without_evidence_still_refuses(tmp_path, rows):
    with pytest.raises(ValueError):
        DataLoader.load_excel(workbook(tmp_path / "a.xlsx", rows))


def test_excel_gap_reports_the_physical_row(tmp_path):
    rows = BANNER + [["Time", "Torque"], [0.0, 1.0], [.1, None], [.2, 3.0]]
    data, _, _ = DataLoader.load_excel(workbook(tmp_path / "a.xlsx", rows))
    issues = data.attrs["source_metadata"]["import_diagnostics"]["issues"]
    assert [issue["source_rows"] for issue in issues] == [[7]]


# -- suggestion ---------------------------------------------------------------

def test_suggestion_opens_a_localized_table_with_one_confirmation(tmp_path):
    path = workbook(tmp_path / "a.xlsx", BANNER + [["时间(ms)", "扭矩", "角度"]]
                    + [[a * 1000, b, c] for a, b, c in SAMPLES])
    with pytest.raises(ValueError):
        DataLoader.load_excel(path)
    preview, fields = suggested(path)
    assert (fields["header_row"], fields["units_row"], fields["data_row"]) == (4, None, 5)
    assert (fields["time_column"], fields["time_unit"]) == (0, "ms")
    data, _, _ = load(path, sheet=preview.sheet, **fields)
    check_samples(data, ("时间(ms)", "扭矩", "角度"))


def test_suggestion_never_invents_a_sample_rate(tmp_path):
    path = workbook(tmp_path / "a.xlsx", [["report"], ["Torque", "Angle"], ["Nm", "deg"]]
                    + [row[1:] for row in SAMPLES])
    preview, fields = suggested(path)
    assert (fields["header_row"], fields["units_row"], fields["data_row"]) == (1, 2, 3)
    assert fields["time_column"] is None and fields["sampling_rate"] is None
    with pytest.raises(ValueError, match="采样率"):
        TableLayout(sheet=preview.sheet, **fields)


@pytest.mark.parametrize("text, expected", [
    ("时间(s)", ("时间", "s")), ("Torque [Nm]", ("Torque", "Nm")),
    ("扭矩（Nm）", ("扭矩", "Nm")), ("Speed", ("Speed", "")), ("(s)", ("(s)", "")),
])
def test_split_name_unit(text, expected):
    assert split_name_unit(text) == expected


# -- the layout decides, not the column names ---------------------------------

def test_another_sheet_and_a_later_time_column(tmp_path):
    rows = [["Torque", "stamp"], *([b, a] for a, b, _ in SAMPLES)]
    path = workbook(tmp_path / "a.xlsx", rows, sheet="Run 2", first_sheet="Cover")
    assert TableHead(DataLoader.preview_table(path)).sheet_names == ("Cover", "Run 2")
    preview, _ = suggested(path)
    assert preview.sheet == "Run 2"  # the cover page has no samples
    data, _, _ = load(path, sheet="Run 2", header_row=0, data_row=1, time_column=1)
    np.testing.assert_allclose(data["stamp"], [row[0] for row in SAMPLES])
    assert data.attrs["source_metadata"]["time_column"] == "stamp"


def test_a_column_called_time_is_a_signal_when_the_user_says_so(tmp_path):
    from mf4_analyzer.io.file_data import FileData

    path = workbook(tmp_path / "a.xlsx", [["Time", "Torque"], *([5.0, b] for _, b, _ in SAMPLES)])
    data, channels, units = load(path, header_row=0, data_row=1, sampling_rate=200.0)
    assert list(data["Time"]) == [5.0] * 50
    fd = FileData(path, data, channels, units, 0, source_metadata=data.attrs["source_metadata"])
    assert fd.fs == 200.0
    np.testing.assert_allclose(fd.time_array, np.arange(50) / 200)


def test_unnamed_and_repeated_columns_get_distinct_names_and_padding_is_dropped(tmp_path):
    path = workbook(tmp_path / "a.xlsx", [["t", "A", None, None, "A"],
                                          *([a, b, None, c, c] for a, b, c in SAMPLES)])
    data, _, _ = load(path, header_row=0, data_row=1, time_column=0)
    assert list(data.columns) == ["t", "A", "Column4", "A_2"]


def test_trailing_blank_excel_rows_are_not_samples(tmp_path):
    path = workbook(tmp_path / "a.xlsx", [["t", "A"], [0, 1], [.1, 2], [None, None], ["", ""]])
    data, _, _ = load(path, header_row=0, data_row=1, time_column=0)
    assert len(data) == 2


# -- text ---------------------------------------------------------------------

def test_text_banner_with_quotes_gb18030_semicolon_and_decimal_comma(tmp_path):
    path = tmp_path / "a.csv"
    body = "\n".join(";".join(str(v).replace(".", ",") for v in row) for row in SAMPLES)
    path.write_bytes(('管径 5" 报告\n备注;x\f;y;z;w\n\n时间;扭矩;角度\ns;Nm;deg\n' + body + "\n\n").encode("gb18030"))
    preview, fields = suggested(path)
    assert (preview.encoding, preview.separator, preview.decimal) == ("gb18030", ";", ",")
    assert (fields["header_row"], fields["units_row"], fields["data_row"]) == (3, 4, 5)
    data, _, units = load(path, encoding="gb18030", separator=";", decimal=",", **fields)
    check_samples(data, ("时间", "扭矩", "角度"))
    assert units == {"时间": "s", "扭矩": "Nm", "角度": "deg"}


def test_text_columns_aligned_with_spaces(tmp_path):
    path = tmp_path / "a.asc"
    path.write_text("run 7\n" + "\n".join("  ".join(f"{v:10.4f}" for v in row) for row in SAMPLES))
    preview, fields = suggested(path)
    assert (preview.separator, fields["header_row"], fields["data_row"]) == (" ", None, 1)
    fields["time_column"] = 0
    data, _, _ = load(path, separator=" ", **fields)
    check_samples(data, ("Column1", "Column2", "Column3"))
    assert data.attrs["source_metadata"]["source_kind"] == "ascii"


def test_text_row_with_another_width_is_refused(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("t,A\n0,1\n1,2,3\n")
    with pytest.raises(ValueError, match="第 2 行有 3 列"):
        load(path, header_row=0, data_row=1, time_column=0)


# -- long names, far columns and what the preview covers ----------------------

LONG = "Steering column torque sensor, redundant channel, after offset correction, filtered at "


def write_table(path, rows):
    if path.suffix == ".xlsx":
        return workbook(path, rows)
    path.write_text("\n".join("\t".join(str(cell) for cell in row) for row in rows) + "\n")
    return path


@pytest.mark.parametrize("suffix", [".xlsx", ".csv", ".asc"])
def test_long_names_and_units_are_imported_whole(tmp_path, suffix):
    assert len(LONG) > 80
    names = ["t", LONG + "X", LONG + "Y", LONG + "Y"]
    unit = "Nm " + "x" * 90
    path = write_table(tmp_path / f"a{suffix}", [names, ["s", unit, "deg", "deg"]]
                       + [[a, b, c, c + 1] for a, b, c in SAMPLES])
    data, _, units = load(path, separator="\t", header_row=0, units_row=1, data_row=2,
                          time_column=0)
    # A repeated name is still told apart by a number, and only a repeated one.
    assert list(data.columns) == ["t", LONG + "X", LONG + "Y", LONG + "Y_2"]
    assert units[LONG + "X"] == unit
    np.testing.assert_allclose(data[LONG + "Y"], [row[2] for row in SAMPLES])
    preview = TableHead(DataLoader.preview_table(path)).preview()
    assert max(len(cell) for row in preview.rows for cell in row) == 80


def test_long_names_survive_the_automatic_second_excel_attempt(tmp_path):
    path = workbook(tmp_path / "a.xlsx", BANNER + [["Time", LONG + "X", LONG + "Y"]] + SAMPLES)
    data, _, _ = DataLoader.load_excel(path)
    check_samples(data, ("Time", LONG + "X", LONG + "Y"))


def test_numeric_names_keep_every_digit(tmp_path):
    path = workbook(tmp_path / "a.xlsx", [[0.5, 12345678901.5, 12345678902.5], *SAMPLES])
    data, _, _ = load(path, header_row=0, data_row=1, time_column=0)
    assert list(data.columns) == ["0.5", "12345678901.5", "12345678902.5"]


@pytest.mark.parametrize("suffix", [".xlsx", ".csv"])
def test_time_in_the_65th_column_is_read_point_by_point(tmp_path, suffix):
    rows = [[f"C{i}" for i in range(64)] + ["stamp"],
            *([r * 100 + i for i in range(64)] + [r * .25 + r % 2 * .01] for r in range(30))]
    path = write_table(tmp_path / f"a{suffix}", rows)
    preview = TableHead(DataLoader.preview_table(path)).preview()
    assert (preview.total_columns, len(preview.rows[0]), preview.truncated) == (65, 64, True)
    data, _, _ = load(path, separator="\t", header_row=0, data_row=1, time_column=64)
    assert data.attrs["source_metadata"]["time_column"] == "stamp"
    np.testing.assert_array_equal(data["stamp"], [row[64] for row in rows[1:]])
    np.testing.assert_array_equal(data["C63"], [row[63] for row in rows[1:]])


@pytest.mark.parametrize("suffix", [".xlsx", ".csv"])
@pytest.mark.parametrize("gap, truncated", [(1, True), (20, True), (0, False)])
def test_preview_knows_when_rows_follow_blank_ones(tmp_path, suffix, gap, truncated):
    # Readers drop trailing blank rows, so 60 rows back is no proof of the end.
    rows = [["note"]] * 60 + ([[""]] * gap + [["t", "A"], [0, 1], [1, 2]] if gap else [])
    path = write_table(tmp_path / f"a{suffix}", rows)
    assert TableHead(DataLoader.preview_table(path)).preview().truncated is truncated


# -- the stated layout is validated and saved ---------------------------------

@pytest.mark.parametrize("change", [
    {"data_row": -1}, {"data_row": True}, {"header_row": 3}, {"units_row": 0},
    {"time_unit": "h"}, {"time_column": None}, {"time_column": None, "sampling_rate": float("nan")},
    {"separator": ",", "decimal": ","}, {"encoding": "rot13"},
])
def test_invalid_layouts_are_rejected(change):
    fields = {"data_row": 2, "header_row": 0, "units_row": 1, "time_column": 0, **change}
    with pytest.raises(ValueError):
        TableLayout.from_payload(fields)


def test_layout_round_trips_and_reaches_the_source_metadata(tmp_path):
    path = workbook(tmp_path / "a.xlsx", [["t", "A"], [0, 1], [.1, 2]])
    layout = TableLayout(data_row=1, header_row=0, time_column=0, sheet="Data")
    data, _, _ = DataLoader.load_table(path, layout=layout.to_payload())
    assert TableLayout.from_payload(data.attrs["source_metadata"]["table_layout"]) == layout


@pytest.mark.parametrize("fields", [
    {"data_row": 9, "time_column": 0}, {"data_row": 1, "time_column": 7},
    {"data_row": 1, "time_column": 0, "sheet": "gone"},
])
def test_a_layout_that_no_longer_fits_the_file_is_a_data_error(tmp_path, fields):
    path = workbook(tmp_path / "a.xlsx", [["t", "A"], [0, 1], [.1, 2]])
    with pytest.raises(ValueError):
        load(path, **fields)
