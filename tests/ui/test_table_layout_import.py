"""Opening a table the reader cannot place: dialog, replacement and project."""
import json

import numpy as np
import openpyxl
import pytest

from mf4_analyzer.io.loader import DataLoader
from mf4_analyzer.io.table_layout import TableHead, TableLayout
from mf4_analyzer.ui import project_io as pio
from mf4_analyzer.ui.dialogs.table_layout import TableLayoutDialog, column_letters
from mf4_analyzer.ui.main_window import MainWindow

LAYOUT = TableLayout(sheet="Sheet", header_row=1, units_row=2, data_row=3, sampling_rate=100.0)


#: Reads a rising Torque as the time: wrong, yet it opens such a file at 1 Hz.
TORQUE_AS_TIME = TableLayout(sheet="Sheet", header_row=1, units_row=2, data_row=3, time_column=0)


def write_book(path, header=("Torque", "Angle"), offset=0.0, step=1.0):
    book = openpyxl.Workbook()
    for row in [["EPS report"], header, ["Nm", "deg"],
                *([offset + i * step, i * 2.0] for i in range(40))]:
        book.active.append(list(row))
    book.save(path)
    return path


@pytest.fixture
def win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    return window


def settle(qtbot, window):
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=30000)


def answer(monkeypatch, window, *answers):
    """Stub the dialog seam; returns what each question was asked with."""
    asked, replies = [], list(answers)

    def ask(path, head, *, layout, reason, remaining):
        assert window._imports.is_valid(window._imports._active)
        asked.append((path.name, layout, reason, remaining))
        return replies.pop(0)

    monkeypatch.setattr(window, "_ask_table_layout", ask)
    return asked


def test_failed_table_is_read_by_the_stated_layout(qtbot, tmp_path, monkeypatch, win):
    asked = answer(monkeypatch, win, (LAYOUT, False))
    win.load_file(write_book(tmp_path / "a.xlsx"))
    settle(qtbot, win)
    (fd,) = win.files.values()
    assert asked == [("a.xlsx", None, asked[0][2], 0)] and "采样率" in asked[0][2]
    assert (fd.channel_units["Torque"], fd.fs) == ("Nm", 100.0)
    np.testing.assert_allclose(fd.data["Torque"], np.arange(40.0))
    np.testing.assert_allclose(fd.time_array, np.arange(40) / 100)


def test_the_real_dialog_result_is_what_gets_read(qtbot, tmp_path, monkeypatch, win):
    def fill_in(dialog):
        dialog.edit_rate.setText("100")
        dialog.btn_ok.click()
        return dialog.result()

    monkeypatch.setattr(TableLayoutDialog, "exec_", fill_in)
    win.load_file(write_book(tmp_path / "a.xlsx"))
    settle(qtbot, win)
    (fd,) = win.files.values()
    assert fd.source_metadata["table_layout"] == LAYOUT.to_payload() and fd.fs == 100.0


def test_cancel_opens_nothing_and_shows_no_error(qtbot, tmp_path, monkeypatch, win):
    monkeypatch.setattr(win, "_show_async_import_error",
                        lambda exc: pytest.fail(f"error box after a cancel: {exc}"))
    asked = answer(monkeypatch, win, None)
    win.load_file(write_book(tmp_path / "a.xlsx"))
    settle(qtbot, win)
    assert len(asked) == 1 and not win.files


def test_a_layout_that_does_not_read_asks_again_with_the_reason(qtbot, tmp_path, monkeypatch, win):
    wrong = TableLayout(sheet="Sheet", data_row=900, sampling_rate=100.0)
    asked = answer(monkeypatch, win, (wrong, False), (LAYOUT, False))
    win.load_file(write_book(tmp_path / "a.xlsx"))
    settle(qtbot, win)
    assert asked[1][1] == wrong and "超出文件范围" in asked[1][2]
    assert len(win.files) == 1


def test_unreadable_file_keeps_its_own_error(qtbot, tmp_path, monkeypatch, win):
    errors = []
    monkeypatch.setattr(win, "_show_async_import_error", errors.append)
    asked = answer(monkeypatch, win)
    path = tmp_path / "a.xlsx"
    path.write_bytes(b"not a workbook")
    win.load_file(path)
    settle(qtbot, win)
    assert not asked and len(errors) == 1


def test_batch_reuses_the_layout_and_asks_only_when_it_does_not_fit(qtbot, tmp_path, monkeypatch, win):
    paths = [write_book(tmp_path / "a.xlsx"), write_book(tmp_path / "b.xlsx", offset=5.0)]
    good = tmp_path / "good.csv"
    good.write_text("Time,Speed\n0,1\n0.1,2\n0.2,3\n")
    other = tmp_path / "c.csv"
    other.write_text("x\ny\n1;2\n")
    asked = answer(monkeypatch, win, (LAYOUT, True), None)
    win._start_import_paths([str(paths[0]), str(good), str(paths[1]), str(other)])
    settle(qtbot, win)
    assert [(name, remaining) for name, _, _, remaining in asked] == [("a.xlsx", 3), ("c.csv", 0)]
    files = {fd.filename: fd for fd in win.files.values()}
    assert set(files) == {"a.xlsx", "good.csv", "b.xlsx"}
    assert files["b.xlsx"].data["Torque"].iloc[0] == 5.0
    assert "table_layout" not in files["good.csv"].source_metadata


def import_books(qtbot, win, tmp_path, steps):
    """Open one workbook per name; step 0 makes Torque unusable as the time."""
    win._start_import_paths([str(write_book(tmp_path / f"{name}.xlsx", step=step))
                             for name, step in steps.items()])
    settle(qtbot, win)
    return {fd.filename: fd for fd in win.files.values()}


def test_a_failed_choice_is_not_used_for_the_next_file(qtbot, tmp_path, monkeypatch, win):
    asked = answer(monkeypatch, win, (TORQUE_AS_TIME, True), None, (LAYOUT, False))
    files = import_books(qtbot, win, tmp_path, {"a": 0, "b": 1})
    assert [(name, layout) for name, layout, _, _ in asked] == [
        ("a.xlsx", None), ("a.xlsx", TORQUE_AS_TIME), ("b.xlsx", None)]
    assert set(files) == {"b.xlsx"} and files["b.xlsx"].fs == 100.0


def test_a_correction_without_the_tick_shares_nothing(qtbot, tmp_path, monkeypatch, win):
    asked = answer(monkeypatch, win, (TORQUE_AS_TIME, True), (LAYOUT, False), None)
    files = import_books(qtbot, win, tmp_path, {"a": 0, "b": 1})
    assert [name for name, *_ in asked] == ["a.xlsx", "a.xlsx", "b.xlsx"]
    assert set(files) == {"a.xlsx"} and files["a.xlsx"].fs == 100.0


def test_an_accepted_layout_outlives_the_failure_of_a_later_file(qtbot, tmp_path, monkeypatch, win):
    asked = answer(monkeypatch, win, (LAYOUT, True),
                   (TableLayout(data_row=1, time_column=0), True), None)
    odd = tmp_path / "odd.csv"
    odd.write_text("x\ny\n1;2\n")
    paths = [write_book(tmp_path / "a.xlsx"), odd, write_book(tmp_path / "c.xlsx", offset=5.0)]
    win._start_import_paths([str(path) for path in paths])
    settle(qtbot, win)
    assert [name for name, *_ in asked] == ["a.xlsx", "odd.csv", "odd.csv"]
    files = {fd.filename: fd for fd in win.files.values()}
    assert set(files) == {"a.xlsx", "c.xlsx"} and files["c.xlsx"].fs == 100.0
    assert files["c.xlsx"].source_metadata["table_layout"] == LAYOUT.to_payload()


def test_card_menu_reads_an_opened_table_again_and_replaces_it(qtbot, tmp_path, monkeypatch, win):
    path = tmp_path / "a.csv"
    path.write_text("Time,Speed\n0,1\n0.1,2\n0.2,3\n")
    win.load_file(path)
    settle(qtbot, win)
    (old,) = win.files
    menu = win.navigator._rows[old].context_menu()
    (action,) = menu.actions()
    layout = TableLayout(header_row=0, data_row=2, time_column=0)
    asked = answer(monkeypatch, win, (layout, False))
    action.trigger()
    settle(qtbot, win)
    (new,) = win.files
    assert asked == [("a.csv", None, "", 0)] and new != old
    assert list(win.files[new].data["Speed"]) == [2, 3]
    # A second change starts from the layout in use; cancelling keeps the file.
    asked = answer(monkeypatch, win, None)
    win._change_table_layout((new,))
    settle(qtbot, win)
    assert asked[0][1] == layout and list(win.files) == [new]


def test_project_restores_the_stated_layout_without_asking(qtbot, tmp_path, monkeypatch, win):
    answer(monkeypatch, win, (LAYOUT, False))
    win.load_file(write_book(tmp_path / "a.xlsx"))
    settle(qtbot, win)
    project = tmp_path / "p.tlproj"
    assert win.save_project(project)
    raw = json.loads(project.read_text(encoding="utf-8"))
    assert raw["schema_version"] == pio.TABLE_LAYOUT_SCHEMA_VERSION == 10

    restored = MainWindow()
    qtbot.addWidget(restored)
    answer(monkeypatch, restored)
    restored.open_project(project)
    settle(qtbot, restored)
    (fd,) = restored.files.values()
    assert (list(fd.data["Torque"]), fd.fs) == (list(np.arange(40.0)), 100.0)
    assert fd.source_metadata["table_layout"] == LAYOUT.to_payload()


@pytest.mark.parametrize("shortened", [False, True])
def test_a_shortened_saved_name_selects_no_other_channel(qtbot, tmp_path, monkeypatch, win, shortened):
    # 8.7.0 development builds cut names to 80 characters and numbered the rest.
    long = "Steering column torque sensor, redundant channel, after offset correction, filtered at "
    answer(monkeypatch, win, (LAYOUT, False))
    win.load_file(write_book(tmp_path / "a.xlsx", header=(long + "X", long + "Y")))
    settle(qtbot, win)
    (fid,) = win.files
    win.navigator.set_checked_channels([(fid, long + "Y")])
    win.plot_time()
    project = tmp_path / "p.tlproj"
    assert win.save_project(project)
    if shortened:
        text = project.read_text(encoding="utf-8").replace(long + "Y", long[:80].strip() + "_2")
        project.write_text(text, encoding="utf-8")

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    settle(qtbot, restored)
    ((new, fd),) = restored.files.items()
    assert {long + "X", long + "Y"} <= set(fd.data.columns)
    checked = [tuple(item[:2]) for item in restored.navigator.get_checked_channels()]
    assert checked == ([] if shortened else [(new, long + "Y")])


def test_first_save_in_the_new_format_is_confirmed(qtbot, tmp_path, monkeypatch, win):
    answer(monkeypatch, win, (LAYOUT, False))
    win.load_file(write_book(tmp_path / "a.xlsx"))
    settle(qtbot, win)
    asked = []
    monkeypatch.setattr(win, "_confirm_multi_output_project_save",
                        lambda path, existing: asked.append(existing) or "save")
    project = tmp_path / "p.tlproj"
    assert win._save_project_from_ui(project) and win._save_project_from_ui(project)
    assert asked == [None]


# -- dialog -------------------------------------------------------------------

def dialog_for(qtbot, path, **options):
    dialog = TableLayoutDialog(path.name, TableHead(DataLoader.preview_table(path)), **options)
    qtbot.addWidget(dialog)
    return dialog


def test_dialog_prefills_rows_and_only_the_rate_is_missing(qtbot, tmp_path):
    dialog = dialog_for(qtbot, write_book(tmp_path / "a.xlsx"), reason="x")
    assert [s.value() for s in (dialog.spin_header, dialog.spin_units, dialog.spin_data)] == [2, 3, 4]
    assert dialog.edit_rate.text() == "" and not dialog.btn_ok.isEnabled()
    assert "采样率" in dialog.lbl_status.text() and dialog.layout_choice() is None
    for text in ("0", "-5", "nan", "abc"):
        dialog.edit_rate.setText(text)
        assert not dialog.btn_ok.isEnabled()
    dialog.edit_rate.setText("100")
    assert dialog.btn_ok.isEnabled() and dialog.layout_choice() == LAYOUT
    assert "Torque [Nm]" in dialog.lbl_status.text()
    assert not dialog.apply_to_rest()


def test_dialog_role_menu_sets_rows_and_time(qtbot, tmp_path):
    dialog = dialog_for(qtbot, write_book(tmp_path / "a.xlsx"), remaining=2)
    names, units, data, _separator, time = dialog.role_menu(4, 1).actions()
    data.trigger()
    time.trigger()
    choice = dialog.layout_choice()
    assert (choice.data_row, choice.time_column, choice.sampling_rate) == (4, 1, None)
    assert dialog.table.horizontalHeaderItem(1).text() == "B · 时间"
    names.trigger()  # names on the first data row
    assert not dialog.btn_ok.isEnabled()
    dialog.check_rest.setChecked(True)
    assert dialog.apply_to_rest()


def test_dialog_rejects_a_time_column_that_starts_with_text(qtbot, tmp_path):
    dialog = dialog_for(qtbot, write_book(tmp_path / "a.xlsx"),
                        layout=TableLayout(sheet="Sheet", data_row=2, time_column=0))
    assert not dialog.btn_ok.isEnabled() and "不是数值" in dialog.lbl_status.text()


def test_dialog_text_options_split_again(qtbot, tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("t;A\n0,0;1,5\n0,1;2,5\n")
    dialog = dialog_for(qtbot, path)
    assert dialog.layout_choice() == TableLayout(
        header_row=0, data_row=1, time_column=0, separator=";", decimal=",")
    dialog.combo_separator.setCurrentIndex(dialog.combo_separator.findData("\t"))
    assert dialog.table.columnCount() == 1
    dialog.combo_encoding.setCurrentIndex(dialog.combo_encoding.findData("utf-16"))
    assert not dialog.btn_ok.isEnabled() and "编码" in dialog.lbl_status.text()


def test_dialog_restores_a_layout_with_every_field(qtbot, tmp_path):
    dialog = dialog_for(qtbot, write_book(tmp_path / "a.xlsx"), layout=LAYOUT)
    assert dialog.layout_choice() == LAYOUT


def two_sheets(path, header=("Torque", "Angle")):
    book = openpyxl.Workbook()
    pages = [book.active, book.create_sheet("Other")]
    for page in pages:
        for row in [header, *([i, i * 2.0] for i in range(10))]:
            page.append(list(row))
    book.save(path)
    return path


def pick(combo, value):
    index = combo.findData(value)
    assert index >= 0
    combo.setCurrentIndex(index)


def test_each_worksheet_has_its_own_rate(qtbot, tmp_path):
    dialog = dialog_for(qtbot, two_sheets(tmp_path / "a.xlsx"))
    dialog.edit_rate.setText("777")
    pick(dialog.combo_sheet, "Other")
    assert dialog.edit_rate.text() == "" and not dialog.btn_ok.isEnabled()
    dialog.edit_rate.setText("50")
    assert (dialog.layout_choice().sheet, dialog.layout_choice().sampling_rate) == ("Other", 50.0)
    pick(dialog.combo_sheet, "Sheet")
    assert (dialog.layout_choice().sheet, dialog.layout_choice().sampling_rate) == ("Sheet", 777.0)
    pick(dialog.combo_sheet, "Other")
    assert dialog.layout_choice().sampling_rate == 50.0


def test_a_saved_rate_belongs_to_its_worksheet(qtbot, tmp_path):
    saved = TableLayout(sheet="Other", header_row=0, data_row=1, sampling_rate=50.0)
    dialog = dialog_for(qtbot, two_sheets(tmp_path / "a.xlsx"), layout=saved)
    pick(dialog.combo_sheet, "Sheet")
    assert dialog.edit_rate.text() == "" and not dialog.btn_ok.isEnabled()
    pick(dialog.combo_sheet, "Other")
    assert dialog.layout_choice() == saved


def test_splitting_a_text_file_differently_keeps_the_rate(qtbot, tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("A;B\n0,5;1,5\n0,7;2,5\n")
    dialog = dialog_for(qtbot, path)
    dialog.edit_rate.setText("250")
    pick(dialog.combo_separator, "\t")
    pick(dialog.combo_decimal, ".")
    pick(dialog.combo_encoding, "utf-16")  # cannot be decoded
    pick(dialog.combo_encoding, "latin1")
    pick(dialog.combo_separator, ";")
    assert dialog.layout_choice().sampling_rate == 250.0


def wide_table(path, columns=65, rows=4):
    lines = [[f"C{i}" for i in range(columns - 1)] + ["stamp"],
             *([i + r for i in range(columns - 1)] + [r * .1] for r in range(rows))]
    if path.suffix == ".xlsx":
        book = openpyxl.Workbook()
        for line in lines:
            book.active.append(line)
        book.save(path)
    else:
        path.write_text("\n".join(",".join(map(str, line)) for line in lines) + "\n")
    return path


@pytest.mark.parametrize("name, label", [("a.csv", "65 列"), ("a.xlsx", "BM 列")])
def test_a_time_column_beyond_the_preview_can_be_chosen(qtbot, tmp_path, name, label):
    path = wide_table(tmp_path / name)
    dialog = dialog_for(qtbot, path)
    assert dialog.table.columnCount() == 64 and dialog.combo_time.count() == 66
    assert "将读取 65 列" not in dialog.lbl_status.text()  # no rate yet
    dialog.edit_rate.setText("10")
    assert "将读取 65 列" in dialog.lbl_status.text() and "预览" not in dialog.lbl_status.text()
    pick(dialog.combo_time, 64)
    assert dialog.combo_time.currentText() == label
    assert "将读取 64 列" in dialog.lbl_status.text()
    assert "时间列不在预览范围内" in dialog.lbl_status.text() and dialog.btn_ok.isEnabled()
    # Changing a row keeps the choice; the preview's own columns get new names.
    dialog.spin_header.setValue(0)
    assert dialog.combo_time.currentData() == 64 and "C0" not in dialog.combo_time.itemText(1)
    dialog.spin_header.setValue(1)
    assert "C0" in dialog.combo_time.itemText(1)
    choice = dialog.layout_choice()
    assert (choice.time_column, choice.sampling_rate) == (64, None)
    data, _, _ = DataLoader.load_table(path, layout=choice.to_payload())
    np.testing.assert_allclose(data["stamp"], np.arange(4) * .1)

    again = dialog_for(qtbot, path, layout=choice)
    assert again.layout_choice() == choice and again.combo_time.currentText() == label
    again.role_menu(1, 3).actions()[-1].trigger()
    assert again.combo_time.currentData() == 3 and "预览" not in again.lbl_status.text()


def test_row_changes_do_not_rebuild_a_full_width_column_list(qtbot, tmp_path):
    head = TableHead({"sheets": [{"name": "S", "rows": [["a"] * 64, ["1"] * 64],
                                  "total_columns": 16384, "truncated": True}]})
    dialog = TableLayoutDialog("wide.xlsx", head)
    qtbot.addWidget(dialog)
    assert dialog.combo_time.count() == 16385 and dialog.combo_time.itemText(16384) == "XFD 列"
    added = []
    dialog.combo_time.model().rowsInserted.connect(lambda *_: added.append(1))
    dialog.spin_header.setValue(0)
    dialog.spin_header.setValue(1)
    assert not added and dialog.combo_time.itemText(1) == "A · a"


def test_a_table_with_only_time_cannot_be_read(qtbot, tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("Time\n0\n1\n")
    dialog = dialog_for(qtbot, path)
    assert dialog.combo_time.currentData() == 0 and not dialog.btn_ok.isEnabled()
    assert "除时间外没有可读的通道" in dialog.lbl_status.text()
    assert dialog.lbl_status.property("level") == "problem"
    # The same column read as a signal is fine.
    pick(dialog.combo_time, None)
    dialog.edit_rate.setText("10")
    assert dialog.btn_ok.isEnabled()


@pytest.mark.parametrize("rows, layout", [
    # More rows than the preview: a channel may start later.
    ([["Time", ""]] + [[i, ""] for i in range(80)] + [[80, 1]], {"data_row": 1, "time_column": 0}),
    # The first sample itself lies beyond the preview.
    ([["note", ""]] * 70 + [[i, i] for i in range(5)], {"data_row": 70, "time_column": 0}),
    # More columns than the preview, the shown ones empty.
    ([["Time"] + [""] * 69 + ["A"], *([i] + [""] * 69 + [i] for i in range(3))],
     {"data_row": 1, "time_column": 0}),
])
def test_what_the_preview_does_not_cover_is_never_refused(qtbot, tmp_path, rows, layout):
    path = tmp_path / "a.csv"
    path.write_text("\n".join(",".join(map(str, row)) for row in rows) + "\n")
    dialog = dialog_for(qtbot, path, layout=TableLayout(**layout))
    assert dialog.btn_ok.isEnabled(), dialog.lbl_status.text()
    assert "没有可读的通道" not in dialog.lbl_status.text()


def test_column_letters():
    assert [column_letters(i) for i in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]
