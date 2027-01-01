from tests._helpers.import_tasks import wait_for_imports
# tests/ui/test_channel_editor_export.py
import csv
import openpyxl
import pytest
from PyQt5.QtWidgets import QFileDialog


def _csv(path, n=20):
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["time", "rpm", "spd"])
        for i in range(n):
            w.writerow([i / 100.0, float(i), float(2 * i)])


def _export_staged_sum(qtbot, tmp_path, monkeypatch, fmt, selected, *,
                       replace=False, include_time=True, span=None):
    """Exercise the real drawer wiring and export before accepting any edits."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.main_window import MainWindow

    source = tmp_path / "source.csv"
    out = tmp_path / ("export.xlsx" if fmt == "excel" else "export.wwt")
    n = 2 if fmt == "excel" else 128  # WWT requires at least 100 samples.
    with source.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time", "X", "Y", "P", "Z"])
        for i in range(n):
            x = 1 + i % 2
            writer.writerow([i / 100., x, 2 * x, 9 * x, 100 * x])

    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(source))
    wait_for_imports(window)
    fd = next(iter(window.files.values()))
    name = "Z" if replace else "total"
    if span is not None:
        monkeypatch.setattr(window.inspector.top, "range_values", lambda: span)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)

    def drive_editor(drawer):
        drawer.show()
        dialog = drawer._inner

        def check_only(names):
            for item in dialog._iter_export_items():
                item.setCheckState(Qt.Checked if item.text() in names else Qt.Unchecked)

        if replace:
            check_only({"Z"})
            dialog.btn_delete.click()
        dialog.combo_a.setCurrentText("X")
        dialog.combo_b.setCurrentText("Y")
        dialog.btn_add_channel.click()
        dialog.variables.combos["C"].setCurrentText("P")
        dialog.edit_name2.setText(name)
        dialog.edit_unit2.setText("Nm")
        dialog.btn_create_dual.click()
        assert dialog.new_channels[name][0][:2].tolist() == [12., 24.]
        check_only(selected)
        dialog.combo_export_format.setCurrentIndex(dialog.combo_export_format.findData(fmt))
        dialog.chk_export_time.setChecked(include_time)
        dialog.chk_export_range.setChecked(span is not None)
        dialog.btn_export.click()
        assert drawer.isVisible()
        dialog.btn_cancel.click()
        return drawer.result()

    monkeypatch.setattr(ChannelEditorDrawer, "exec_", drive_editor)
    window.channel_list.btn_edit.click()
    assert "total" not in fd.data.columns
    assert fd.data["Z"].values[:2].tolist() == [100., 200.]
    assert not fd.channel_edits.entries
    assert out.exists()
    return out


@pytest.mark.parametrize("selected, expected", [
    (["X", "P", "total"], [(0., 1., 9., 12.), (.01, 2., 18., 24.)]),
    (["total"], [(0., 12.), (.01, 24.)]),
    (["Z"], [(0., 12.), (.01, 24.)]),
])
def test_editor_staged_table_export_excel(qtbot, tmp_path, monkeypatch, selected, expected):
    out = _export_staged_sum(qtbot, tmp_path, monkeypatch, "excel", selected,
                             replace=selected == ["Z"])
    wb = openpyxl.load_workbook(out, read_only=True)
    try:
        header, *rows = wb.active.values
        assert header == ("Time", *selected)
        assert rows == expected
    finally:
        wb.close()


def test_editor_staged_table_export_excel_filters_without_time_column(qtbot, tmp_path, monkeypatch):
    out = _export_staged_sum(qtbot, tmp_path, monkeypatch, "excel", ["Y", "total"],
                             include_time=False, span=(.005, .01))
    wb = openpyxl.load_workbook(out, read_only=True)
    try:
        assert list(wb.active.values) == [("Y", "total"), (4., 24.)]
    finally:
        wb.close()


@pytest.mark.parametrize("fmt", ["wwt", "wwt_compact"])
def test_editor_staged_table_export_wwt(qtbot, tmp_path, monkeypatch, fmt):
    import numpy as np
    from mf4_analyzer.io.loader import DataLoader

    out = _export_staged_sum(qtbot, tmp_path, monkeypatch, fmt, ["X", "total"])
    group, = DataLoader.load_wwt(str(out))
    assert group["channels"] == ["Time", "X", "total"]
    assert group["units"]["total"] == "Nm"
    assert (group["channel_metadata"]["total"]["tag"] == "int1") == (fmt == "wwt_compact")
    np.testing.assert_allclose(group["data"]["Time"], np.arange(128) / 100.)
    tolerance = 12 / 65534 + 1.e-12 if fmt == "wwt_compact" else 0.
    np.testing.assert_allclose(group["data"]["total"], [12., 24.] * 64, rtol=0, atol=tolerance)


def test_do_export_excel_writes_selected(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    a = tmp_path / "a.csv"; _csv(a)
    out = tmp_path / "out.xlsx"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(out), ""))
    mw._do_export_excel(fid, ["rpm"], include_time=True, use_range=False)
    assert out.exists()
    wb = openpyxl.load_workbook(out)
    headers = [c.value for c in wb.active[1]]
    assert headers == ["Time", "rpm"]


def test_do_export_excel_filters_missing_channels_preserving_valid_request_order(
    qtbot, qapp, tmp_path, monkeypatch
):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    out = tmp_path / "filtered.xlsx"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(out), ""))

    mw._do_export_excel(
        fid, ["spd", "missing", "rpm"], include_time=True, use_range=False
    )

    wb = openpyxl.load_workbook(out)
    headers = [c.value for c in wb.active[1]]
    assert headers == ["Time", "spd", "rpm"]
    assert "missing" not in headers


@pytest.mark.parametrize(
    ("fid_kind", "channels"),
    [
        ("loaded", []),
        ("loaded", ["missing-channel"]),
        ("missing", ["rpm"]),
    ],
)
def test_do_export_excel_export_no_data_toasts_warning_without_save_dialog(
    qtbot, qapp, tmp_path, monkeypatch, fid_kind, channels
):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    loaded_fid = next(iter(mw.files))
    fid = loaded_fid if fid_kind == "loaded" else "missing-fid"

    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))

    def fail_save_dialog(*args, **kwargs):
        raise AssertionError("save dialog must not open when export has no data")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", fail_save_dialog)

    mw._do_export_excel(fid, channels, include_time=True, use_range=False)

    assert toasts == [("没有可导出的数据或未勾选通道", "warning")]


def test_do_export_wwt_writes_roundtrippable_file(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.io.loader import DataLoader

    a = tmp_path / "a.csv"; _csv(a, n=128)
    out = tmp_path / "out.wwt"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(out), ""))
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append(msg))
    mw._do_export_channels(fid, ["rpm", "spd"], True, False, "wwt")
    assert out.exists()
    groups = DataLoader.load_wwt(str(out))
    assert len(groups) == 1
    assert "rpm" in groups[0]["channels"]
    assert "spd" in groups[0]["channels"]
    # clean-room 路径不重采样：点数与源一致
    assert len(groups[0]["data"]) == 128
    assert any("可打开" in t or "WinWert" in t for t in toasts)


def test_do_export_wwt_keeps_native_sample_values(qtbot, qapp, tmp_path, monkeypatch):
    """导出走 float64 原值，不做量化——回读必须逐点精确。"""
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.io.loader import DataLoader

    a = tmp_path / "a.csv"; _csv(a, n=512)
    out = tmp_path / "exact.wwt"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(out), ""))
    mw._do_export_wwt(fid, ["rpm"], use_range=False)
    src = mw.files[fid].data["rpm"].to_numpy()
    got = DataLoader.load_wwt(str(out))[0]["data"]["rpm"].to_numpy()
    np.testing.assert_allclose(got, src, rtol=0, atol=0)


def test_do_export_wwt_refuses_too_short_source(qtbot, qapp, tmp_path, monkeypatch):
    """短于 100 点的源不能导出：补点等于凭空造数据，且 TraceLab 也读不回来。"""
    from mf4_analyzer.ui.main_window import MainWindow
    from PyQt5.QtWidgets import QMessageBox

    a = tmp_path / "a.csv"; _csv(a, n=50)
    out = tmp_path / "short.wwt"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(out), ""))
    warned = []
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda *a_, **k: warned.append(a_[2]))
    mw._do_export_wwt(fid, ["rpm"], use_range=False)
    assert not out.exists()
    assert warned and "100" in warned[0]


def test_do_export_wwt_export_no_data_toasts_warning_without_save_dialog(
    qtbot, qapp, tmp_path, monkeypatch
):
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"; _csv(a)
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))

    def fail_save_dialog(*args, **kwargs):
        raise AssertionError("save dialog must not open when export has no data")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", fail_save_dialog)
    mw._do_export_channels(fid, [], True, False, "wwt")
    assert toasts == [("没有可导出的数据或未勾选通道", "warning")]


def _make_files(tmp_path):
    import pandas as pd
    import numpy as np
    from mf4_analyzer.io.file_data import FileData
    df = pd.DataFrame({"time": np.arange(20) / 100.0,
                       "rpm": np.arange(20.0), "spd": np.arange(20.0) * 2})
    fd = FileData(str(tmp_path / "demo.mf4"), df, list(df.columns), {}, 0)
    return {"f0": fd}


def test_editor_export_toolbar_search_select_and_invert(qapp, tmp_path):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog

    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    assert dlg.export_search.placeholderText() == "搜索通道…"
    assert dlg.btn_export_all.text() == "全选"
    assert dlg.btn_export_none.text() == "全不"
    assert dlg.btn_export_invert.text() == "反选"
    assert dlg.btn_export_selected_only.isCheckable()

    dlg.export_search.setText("rpm")
    visible = [
        dlg.list_export.item(i).text()
        for i in range(dlg.list_export.count())
        if not dlg.list_export.item(i).isHidden()
    ]
    assert visible == ["rpm"]

    dlg.export_search.clear()
    dlg.btn_export_none.click()
    assert all(
        dlg.list_export.item(i).checkState() == Qt.Unchecked
        for i in range(dlg.list_export.count())
    )
    dlg.btn_export_all.click()
    assert all(
        dlg.list_export.item(i).checkState() == Qt.Checked
        for i in range(dlg.list_export.count())
    )
    dlg.btn_export_invert.click()
    assert all(
        dlg.list_export.item(i).checkState() == Qt.Unchecked
        for i in range(dlg.list_export.count())
    )

    dlg.list_export.item(0).setCheckState(Qt.Checked)
    dlg.btn_export_selected_only.setChecked(True)
    visible = [
        dlg.list_export.item(i).text()
        for i in range(dlg.list_export.count())
        if not dlg.list_export.item(i).isHidden()
    ]
    assert visible == [dlg.list_export.item(0).text()]


def test_export_list_selected_row_keeps_readable_label(qapp, qtbot, tmp_path):
    from PyQt5.QtGui import QColor, QPalette
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    old_style = qapp.style().objectName()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
        qtbot.addWidget(dlg)
        dlg.show()
        qtbot.waitExposed(dlg)

        export = dlg.list_export
        assert export.count() >= 2
        target = export.item(1)
        export.setCurrentItem(target)
        target.setSelected(True)
        qapp.processEvents()

        highlight = export.palette().color(QPalette.HighlightedText)
        assert highlight.lightness() < 160, (
            f"selected export-row text palette is too light: {highlight.name()}"
        )
        view_highlight = export.viewport().palette().color(QPalette.HighlightedText)
        assert view_highlight.lightness() < 160

        row = export.visualItemRect(target)
        image = export.viewport().grab().toImage()
        ink = QColor("#111827")
        dark_pixels = []
        for y in range(row.top() + 2, row.bottom() - 2):
            for x in range(row.left() + 28, row.right() - 8):
                color = image.pixelColor(x, y)
                if color.lightness() < 160:
                    dark_pixels.append(color)
        assert dark_pixels, (
            "selected export-row label vanished against the white list"
        )
        assert any(
            abs(color.lightness() - ink.lightness()) < 80
            for color in dark_pixels
        )
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setStyle(old_style)


def test_editor_has_merged_export_delete_section(qapp, tmp_path):
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    from PyQt5.QtWidgets import QFrame
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    boxes = [b.accessibleName() for b in dlg.findChildren(QFrame, 'channelEditorCard')]
    assert "导出 / 删除" in boxes
    assert "删除" not in boxes  # no separate delete group
    assert boxes.index("导出 / 删除") > boxes.index("多通道运算")
    # checkable list, defaults checked; shared action buttons
    assert dlg.list_export.count() == 2  # rpm, spd (time excluded)
    assert dlg.list_rm is dlg.list_export
    assert dlg.btn_export.text() == "导出 Excel"
    assert "删除" in dlg.btn_delete.text()
    assert dlg.btn_delete.property("role") == "danger"


def test_editor_export_settings_apply_cancel_and_preview(qtbot, tmp_path):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer

    host = ChannelEditorDrawer(None, _make_files(tmp_path), "f0")
    qtbot.addWidget(host)
    host.show()
    dlg = host._inner
    preview = dlg.generated_name.full_text()
    dlg.btn_create_single.click()
    assert preview in dlg.new_channels
    assert dlg.generated_name.full_text() == preview + "_1"
    assert dlg.selection_count.text() == "已选 3 / 3"
    dlg.btn_export_selected_only.click()
    dlg.list_export.item(0).setCheckState(Qt.Unchecked)
    assert dlg.list_export.item(0).isHidden()
    assert dlg.selection_count.text() == "已选 2 / 3"

    dlg.btn_export_settings.click()
    settings = dlg._export_dialog
    assert settings.isVisible() and dlg.combo_export_format.isVisible()
    dlg.chk_export_time.setChecked(False)
    dlg.chk_export_range.setChecked(True)
    settings.ok.click()
    assert "选定范围" in dlg.btn_export_settings.text()
    dlg.btn_export_settings.click()
    dlg.combo_export_format.setCurrentIndex(1)
    assert not dlg.chk_export_time.isEnabled()
    dlg.chk_export_range.setChecked(False)
    qtbot.keyClick(settings, Qt.Key_Escape)
    assert not settings.isVisible() and host.isVisible()
    assert dlg._export_format() == "excel"
    assert not dlg.chk_export_time.isChecked()
    assert dlg.chk_export_range.isChecked()
    assert "选定范围" in dlg.btn_export_settings.text()


def test_editor_delete_uses_checked_export_items(qapp, tmp_path, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    for i in range(dlg.list_export.count()):
        it = dlg.list_export.item(i)
        it.setCheckState(Qt.Checked if it.text() == "rpm" else Qt.Unchecked)
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *a, **k: QMessageBox.Yes,
    )
    dlg.btn_delete.click()
    remaining = [
        dlg.list_export.item(i).text()
        for i in range(dlg.list_export.count())
    ]
    assert remaining == ["spd"]
    assert "rpm" in dlg.removed_channels


def test_editor_delete_no_selection_does_not_remove(qapp, tmp_path, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    for i in range(dlg.list_export.count()):
        dlg.list_export.item(i).setCheckState(Qt.Unchecked)
    info = {}
    monkeypatch.setattr(
        QMessageBox, "information",
        lambda *a, **k: info.setdefault("hit", True),
    )
    asked = {"n": 0}
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *a, **k: asked.__setitem__("n", asked["n"] + 1) or QMessageBox.Yes,
    )
    dlg.btn_delete.click()
    assert info.get("hit") is True
    assert asked["n"] == 0
    assert dlg.list_export.count() == 2
    assert not dlg.removed_channels


def test_editor_export_button_emits_signal(qapp, tmp_path):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    # uncheck spd, keep rpm
    for i in range(dlg.list_export.count()):
        it = dlg.list_export.item(i)
        it.setCheckState(Qt.Checked if it.text() == "rpm" else Qt.Unchecked)
    captured = {}
    dlg.export_requested.connect(
        lambda fid, chs, t, r, fmt: captured.update(
            fid=fid, chs=chs, t=t, r=r, fmt=fmt
        )
    )
    dlg.chk_export_time.setChecked(True)
    dlg.chk_export_range.setChecked(False)
    dlg.btn_export.click()
    assert captured["fid"] == "f0"
    assert captured["chs"] == ["rpm"]
    assert captured["t"] is True and captured["r"] is False
    assert captured["fmt"] == "excel"


def test_editor_export_wwt_format_emits_and_locks_time(qapp, tmp_path):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    idx = dlg.combo_export_format.findData("wwt")
    assert idx >= 0
    dlg.combo_export_format.setCurrentIndex(idx)
    assert dlg.btn_export.text() == "导出 WWT"
    assert dlg.chk_export_time.isChecked()
    assert not dlg.chk_export_time.isEnabled()
    tip = dlg.combo_export_format.toolTip()
    assert "双精度" in tip or "无量化" in tip
    captured = {}
    dlg.export_requested.connect(
        lambda fid, chs, t, r, fmt: captured.update(fmt=fmt, chs=chs)
    )
    dlg.btn_export.click()
    assert captured["fmt"] == "wwt"
    assert captured["chs"] == ["rpm", "spd"]


def test_editor_export_wwt_compact_format_emits_with_tip(qapp, tmp_path):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    idx = dlg.combo_export_format.findData("wwt_compact")
    assert idx >= 0
    item_tip = dlg.combo_export_format.itemData(idx, Qt.ToolTipRole)
    assert item_tip and "int16" in str(item_tip) and "1/65534" in str(item_tip)
    dlg.combo_export_format.setCurrentIndex(idx)
    assert dlg.btn_export.text() == "导出 WWT"
    assert "int16" in dlg.combo_export_format.toolTip()
    captured = {}
    dlg.export_requested.connect(
        lambda fid, chs, t, r, fmt: captured.update(fmt=fmt)
    )
    dlg.btn_export.click()
    assert captured["fmt"] == "wwt_compact"


def test_do_export_wwt_compact_writes_int16(qtbot, qapp, tmp_path, monkeypatch):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.io.loader import DataLoader

    a = tmp_path / "a.csv"; _csv(a, n=256)
    out = tmp_path / "compact.wwt"
    mw = MainWindow(); mw._load_one(str(a)); wait_for_imports(mw)
    qtbot.addWidget(mw)
    fid = next(iter(mw.files))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a_, **k: (str(out), ""))
    mw._do_export_channels(fid, ["rpm"], True, False, "wwt_compact")
    assert out.exists()
    groups = DataLoader.load_wwt(str(out))
    assert groups[0]["channel_metadata"]["rpm"]["tag"] == "int1"
    src = mw.files[fid].data["rpm"].to_numpy()
    got = groups[0]["data"]["rpm"].to_numpy()
    span = float(np.nanmax(src) - np.nanmin(src)) or 1.0
    assert float(np.max(np.abs(got - src))) <= span / 65534.0 + 1e-12


def test_drawer_reemits_export_requested(qapp, tmp_path):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    drawer = ChannelEditorDrawer(None, _make_files(tmp_path), "f0")
    got = {}
    drawer.export_requested.connect(
        lambda fid, chs, t, r, fmt: got.update(fid=fid, chs=chs, fmt=fmt))
    drawer._inner.btn_export.click()
    assert got["fid"] == "f0"
    assert got["chs"] == ["rpm", "spd"]   # both default-checked
    assert got["fmt"] == "excel"
    # Export must not accept/close the drawer (intentional keep-open UX).
    assert drawer.result() == 0


def test_channel_editor_toast_paints_on_drawer_not_behind_it(qtbot, tmp_path):
    """A visible drawer must own its toast (D10 / BatchSheet pattern).

    MainWindow._toast is a child of the main window, so forwarding there
    while this modal drawer is up painted the message *underneath* it.
    Offscreen proves host ownership (grabWindow-style stacking intent);
    widget.grab() alone would not.
    """
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from PyQt5.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    forwarded = []
    host.toast = lambda text, kind="info": forwarded.append((text, kind))

    drawer = ChannelEditorDrawer(host, _make_files(tmp_path), "f0")
    qtbot.addWidget(drawer)
    drawer.show()
    qtbot.waitExposed(drawer)

    drawer.toast("没有可导出的数据或未勾选通道", kind="warning")

    assert not forwarded, "a visible drawer must not hand its toast to the host"
    toast = drawer._own_toast
    assert toast is not None
    assert toast.parentWidget() is drawer
    assert toast.isVisibleTo(drawer)
    assert toast._msg.text() == "没有可导出的数据或未勾选通道"
    assert drawer._last_toast_kind == "warning"
    assert drawer.rect().contains(toast.geometry())


def test_channel_editor_toast_falls_back_to_host_once_closed(qtbot, tmp_path):
    """Anything raised after the drawer closes still needs a visible surface."""
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from PyQt5.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    forwarded = []
    host.toast = lambda text, kind="info": forwarded.append((text, kind))

    drawer = ChannelEditorDrawer(host, _make_files(tmp_path), "f0")
    qtbot.addWidget(drawer)

    drawer.toast("已导出方案", kind="success")

    assert forwarded == [("已导出方案", "success")]


def test_main_window_routes_toast_and_status_to_open_channel_editor(
    qapp, qtbot, tmp_path, monkeypatch
):
    """Export handlers keep the drawer open; feedback must paint on it."""
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"
    _csv(a)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(a))
    wait_for_imports(mw)
    fid = next(iter(mw.files))

    drawer = ChannelEditorDrawer(mw, mw.files, fid)
    qtbot.addWidget(drawer)
    drawer.show()
    qtbot.waitExposed(drawer)
    mw._channel_editor_drawer = drawer

    host_toasts = []
    monkeypatch.setattr(
        mw._toast, "show_message",
        lambda msg, level="info", **_options: host_toasts.append((msg, level)),
    )

    mw.toast("没有可导出的数据或未勾选通道", "warning")
    assert not host_toasts
    assert drawer._own_toast is not None
    assert drawer._own_toast.parentWidget() is drawer
    assert drawer._own_toast._msg.text() == "没有可导出的数据或未勾选通道"

    mw._status_message("导出完成: out.xlsx (20 行 × 2 列)")
    assert drawer._own_toast._msg.text() == "导出完成: out.xlsx (20 行 × 2 列)"
    assert drawer._last_toast_kind == "info"


def test_channel_editor_apply_feedback_lands_on_main_window_after_close(
    qapp, qtbot, tmp_path, monkeypatch,
):
    """Apply closes the drawer; 「编辑: +N -M」 must survive on the main window.

    Routing toast/status onto the still-visible drawer used to paint the
    acknowledgement on a widget that ``accept()`` immediately destroys.
    """
    import numpy as np
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"
    _csv(a)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(a))
    wait_for_imports(mw)
    fid = next(iter(mw.files))

    drawer = ChannelEditorDrawer(mw, mw.files, fid)
    qtbot.addWidget(drawer)
    drawer.show()
    qtbot.waitExposed(drawer)
    mw._channel_editor_drawer = drawer
    drawer.applied.connect(mw._apply_channel_edits)

    host_toasts = []
    monkeypatch.setattr(
        mw._toast, "show_message",
        lambda msg, level="info", **_options: host_toasts.append((msg, level)),
    )
    status_calls = []
    orig_status = mw.statusBar.showMessage

    def _capture_status(message, timeout=0):
        status_calls.append(message)
        return orig_status(message, timeout)

    monkeypatch.setattr(mw.statusBar, "showMessage", _capture_status)

    n = len(mw.files[fid].data)
    drawer._inner.new_channels = {
        "derived": (np.arange(n, dtype=float), "u"),
    }
    drawer._on_applied()
    qapp.processEvents()

    assert not drawer.isVisible()
    assert any("编辑: +1 -0" in (msg or "") for msg in status_calls), status_calls
    assert ("通道已更新: 新增 1 · 删除 0", "success") in host_toasts


def test_channel_editor_toast_own_failure_falls_back_once_without_recursion(
    qapp, qtbot, tmp_path, monkeypatch,
):
    """Own-toast paint failure must fall back to MainWindow once, not loop.

    drawer.toast → parent.toast → drawer.toast used to recurse until
    RecursionError was swallowed by ``except Exception`` and the message
    vanished.
    """
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.main_window import MainWindow

    a = tmp_path / "a.csv"
    _csv(a)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(a))
    wait_for_imports(mw)
    fid = next(iter(mw.files))

    drawer = ChannelEditorDrawer(mw, mw.files, fid)
    qtbot.addWidget(drawer)
    drawer.show()
    qtbot.waitExposed(drawer)
    mw._channel_editor_drawer = drawer

    host_toasts = []
    monkeypatch.setattr(
        mw._toast, "show_message",
        lambda msg, level="info", **_options: host_toasts.append((msg, level)),
    )

    class _BoomToast:
        def show_message(self, text, level="info"):
            raise RuntimeError("forced own-toast failure")

    drawer._own_toast = _BoomToast()
    drawer.toast("forced-fail message", "warning")

    assert host_toasts == [("forced-fail message", "warning")]
    assert drawer._last_toast_text == "forced-fail message"
    assert drawer._last_toast_kind == "warning"

    host_toasts.clear()
    mw.toast("from-main-after-own-fail", "info")
    assert host_toasts == [("from-main-after-own-fail", "info")]


def test_editor_export_no_selection_does_not_emit(qapp, tmp_path, monkeypatch):
    # Clicking 导出 with nothing checked must show an info prompt and NOT emit
    # (exercises the cold QMessageBox branch — guards against a NameError).
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    dlg = ChannelEditorDialog(None, _make_files(tmp_path), "f0")
    for i in range(dlg.list_export.count()):
        dlg.list_export.item(i).setCheckState(Qt.Unchecked)
    info = {}
    monkeypatch.setattr(QMessageBox, "information",
                        lambda *a, **k: info.setdefault("hit", True))
    fired = {"n": 0}
    dlg.export_requested.connect(lambda *a: fired.__setitem__("n", fired["n"] + 1))
    dlg.btn_export.click()
    assert fired["n"] == 0
    assert info.get("hit") is True
