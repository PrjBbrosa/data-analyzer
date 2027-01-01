"""Exercise real channel editor controls, including staging and stale jobs."""
import threading

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QMessageBox

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.ui.dialogs.channel_editor import ChannelEditorDialog


@pytest.fixture
def editor(qtbot, tmp_path):
    frame = pd.DataFrame({
        "time": [0., .5], "x": [3., 0.], "y": [4., 0.],
        "z": [12., 5.], "w": [1., 2.],
    })
    files = {
        key: FileData(tmp_path / f"{key}.csv", frame.copy(), list(frame.columns),
                      {name: "m/s²" for name in ("x", "y", "z", "w")})
        for key in ("one", "two")
    }
    dlg = ChannelEditorDialog(None, files, "one")
    qtbot.addWidget(dlg)
    dlg.combo_a.setCurrentText("x")
    dlg.combo_b.setCurrentText("y")
    return dlg


def _add(dlg, var="C", source="z"):
    dlg.btn_add_channel.click()
    combo = dlg.variables.combos[var]
    assert combo.currentText() == ""
    combo.setCurrentText(source)
    return combo


@pytest.fixture
def clock_editor(qtbot, tmp_path):
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    path = write_signal_groups_mf4(tmp_path / "clocks.mf4", [
        [("x", [1., 2., 3.], [0., .5, 1.])],
        [("y", [2., 6.], [0., 1.])],
        [("scaled_x", [3., 5.], [.25, .75])],
    ])
    fd = DataLoader.load_mf4_native(str(path))
    dlg = ChannelEditorDialog(None, {"f": fd}, "f")
    qtbot.addWidget(dlg)
    dlg.combo_a.setCurrentText("x")
    dlg.combo_b.setCurrentText("y")
    dlg.combo_op2.setCurrentIndex(dlg.CUSTOM_OP_INDEX)
    try:
        yield dlg
    finally:
        dlg.close()
        fd.close_source()


def test_removed_grid_row_cannot_recover_by_rebinding_same_name(clock_editor):
    dlg = clock_editor
    _add(dlg, source="scaled_x")
    dlg.edit_expr.setText("A+B+C")
    settings = dlg._multi_settings
    settings.grid.setCurrentIndex(settings.grid.findData("C"))
    for alias in ("B", "C"):
        combo = settings.methods[alias]
        combo.setCurrentIndex(combo.findData("zoh"))

    dlg.variables.remove_buttons["C"].click()
    assert dlg._alignment_controls.isHidden()
    _add(dlg, source="scaled_x")
    assert settings.grid.currentData() is None
    assert settings.methods["C"].currentData() == "linear"
    assert settings.methods["B"].currentData() == "zoh"
    dlg.btn_expr_check.click()
    assert "重新选择计算栅格" in dlg.btn_expr_check.toolTip()
    dlg.edit_expr.setText("A+B")
    assert dlg.combo_grid.currentData() is None
    assert dlg.combo_alignment.currentData() == ("linear", "zoh")
    dlg.combo_grid.setCurrentIndex(dlg.combo_grid.findData("b"))
    dlg.edit_expr.setText("A+B+C")
    assert settings.grid.currentData() == "B"
    assert settings.methods["B"].currentData() == "zoh"


@pytest.mark.parametrize("alias", ["A", "C"])
def test_recreated_grid_source_requires_new_clock_and_method(clock_editor, monkeypatch, alias):
    dlg = clock_editor
    if alias == "C":
        combo = _add(dlg, source="scaled_x")
        dlg.edit_expr.setText("A+B+C")
        grid = dlg._multi_settings.grid
        b = dlg._multi_settings.methods["B"]
        b.setCurrentIndex(b.findData("zoh"))
    else:
        combo = dlg.combo_a
        combo.setCurrentText("scaled_x")
        grid = dlg.combo_grid
        dlg.combo_alignment.setCurrentIndex(3)
    grid.setCurrentIndex(grid.findData("C" if alias == "C" else "a"))
    dlg.btn_export_none.click()
    for item in dlg._iter_export_items():
        if item.text() == "scaled_x":
            item.setCheckState(Qt.Checked)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    dlg.btn_delete.click()
    assert combo.currentText() == ""
    dlg.combo_src.setCurrentText("x")
    dlg.combo_op.setCurrentIndex(2)
    dlg.btn_create_single.click()
    assert "scaled_x" in dlg.new_channels
    combo.setCurrentText("scaled_x")
    assert grid.currentData() is None
    if alias == "A":
        assert dlg.combo_alignment.currentData() is None
        _add(dlg, source="x")
        dlg.edit_expr.setText("A+B+C")
    assert dlg._multi_settings.grid.currentData() is None
    assert dlg._multi_settings.methods[alias].currentData() is None
    assert dlg._multi_settings.methods["B"].currentData() == "zoh"


def test_three_axis_single_recipe_and_reuse(editor):
    _add(editor)
    editor.combo_op2.setCurrentText("平方和开方")
    assert editor.edit_expr.isReadOnly()
    assert editor.edit_expr.text().replace(" ", "") == "sqrt(A^2+B^2+C^2)"
    editor.edit_name2.setText("合加速度")
    editor.btn_expr_check.click()
    assert not editor.new_channels and not editor._edit_log.entries
    editor.btn_create_dual.click()
    values, unit = editor.new_channels["合加速度"]
    np.testing.assert_array_equal(values, [13., 5.])
    assert unit == "m/s²"
    assert len(editor._edit_log.entries) == 1
    assert editor._edit_log.entries[0].inputs() == ("x", "y", "z")
    for combo in (editor.combo_src, *editor.variables.combos.values()):
        assert combo.findText("合加速度") >= 0
    editor.variables.combos["C"].setCurrentText("合加速度")
    editor.combo_op2.setCurrentIndex(editor.CUSTOM_OP_INDEX)
    editor.edit_expr.setText("c*2")
    editor.edit_name2.setText("twice")
    editor.btn_create_dual.click()
    np.testing.assert_array_equal(editor.new_channels["twice"][0], [26., 10.])


def test_two_input_shortcut_division_and_custom_are_distinct(editor):
    editor.combo_op2.setCurrentIndex(3)
    assert not editor.btn_add_channel.isEnabled()
    editor.edit_name2.setText("div")
    editor.btn_create_dual.click()
    np.testing.assert_allclose(editor.new_channels["div"][0], [.75, 0.])
    editor.combo_op2.setCurrentIndex(editor.CUSTOM_OP_INDEX)
    editor.edit_expr.setText("A/B")
    editor.edit_name2.setText("ratio")
    editor.btn_create_dual.click()
    np.testing.assert_allclose(editor.new_channels["ratio"][0], [.75, np.nan])
    assert [entry.kind for entry in editor._edit_log.entries] == ["dual", "expression"]


def test_stable_variables_and_custom_draft(editor):
    _add(editor)
    fourth = _add(editor, "D", "w")
    editor.combo_op2.setCurrentText("逐点平均")
    editor.combo_op2.setCurrentIndex(editor.CUSTOM_OP_INDEX)
    assert editor.edit_expr.text().replace(" ", "") == "(A+B+C+D)/4"
    editor.edit_expr.setText("c+D")
    editor.variables.remove_buttons["C"].click()
    assert fourth.currentText() == "w"
    editor.btn_expr_check.click()
    assert "缺少变量 C" in editor.btn_expr_check.toolTip()
    assert not editor.btn_create_dual.isEnabled()
    editor.combo_op2.setCurrentText("逐点平均")
    assert editor.edit_expr.text().replace(" ", "") == "(A+B+D)/3"
    editor.combo_op2.setCurrentIndex(editor.CUSTOM_OP_INDEX)
    assert editor.edit_expr.text() == "c+D"
    _add(editor)
    editor.edit_expr.setText("D")
    editor.edit_name2.setText("d")
    editor.btn_create_dual.click()
    assert editor._edit_log.entries[-1].inputs() == ("w",)
    editor.edit_expr.setText("A+B")
    editor.btn_create_dual.click()
    assert editor._edit_log.entries[-1].kind == "expression"
    editor.combo_file.setCurrentIndex(1)
    assert list(editor.variables.combos) == ["A", "B"]
    assert not editor._edit_log.entries and not editor.new_channels


def test_removed_source_clears_just_its_bindings(editor, monkeypatch):
    combo = _add(editor)
    _add(editor, "D", "w")
    editor.btn_export_none.click()
    for item in editor._iter_export_items():
        if item.text() == "z":
            item.setCheckState(Qt.Checked)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    editor.btn_delete.click()
    assert combo.currentText() == ""
    assert editor.variables.combos["D"].currentText() == "w"
    assert editor.combo_b.currentText() == "y"
    editor.btn_expr_check.click()
    assert "C" in editor.btn_expr_check.toolTip() and not editor.btn_create_dual.isEnabled()


def test_large_variable_list_scrolls_without_using_e_or_t(editor, qtbot):
    editor.resize(1000, 680)
    editor.show()
    qtbot.waitExposed(editor)
    for k in "CDFGHIJKLMNOPQRSUVWXYZ":
        _add(editor, k, "x")
    assert len(editor.variables.combos) == 24
    assert not editor.btn_add_channel.isEnabled()
    last = editor.variables.combos["Z"]
    viewport = editor.variables.viewport()
    qtbot.waitUntil(lambda: last.visibleRegion().boundingRect().height() == last.height())
    assert viewport.rect().contains(last.mapTo(viewport, last.rect().bottomRight()))
    assert editor.variables.verticalScrollBar().maximum() > 0
    editor.combo_op2.setCurrentText("逐点平均")
    editor.btn_expr_check.click()
    assert "同一通道" in editor.btn_expr_check.toolTip()


def test_pending_multi_publish_freezes_output_and_rejects_late_reply(editor, qtbot, monkeypatch):
    from mf4_analyzer.ui.dialogs import _expression_check as jobs
    started, release = threading.Event(), threading.Event()
    evaluate = jobs.check_channel_expression

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(4)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(jobs.ExpressionCheckRunner, "INLINE_SAMPLES", 0)
    monkeypatch.setattr(jobs, "check_channel_expression", blocked)
    combo = _add(editor)
    editor.edit_name2.setText("result")
    editor.edit_unit2.setText("u")
    editor.btn_create_dual.click()
    try:
        qtbot.waitUntil(started.is_set, timeout=2500)
        assert not editor.btn_ok.isEnabled()
        assert not editor.btn_create_dual.isEnabled()
        assert not editor.edit_name2.isEnabled() and not editor.edit_unit2.isEnabled()
        combo.setCurrentText("w")
        assert editor.btn_ok.isEnabled()
    finally:
        release.set()
    qtbot.waitUntil(lambda: editor._expr_check_runner._job is None)
    assert not editor.new_channels
    editor.btn_create_dual.click()
    qtbot.waitUntil(lambda: "result" in editor.new_channels)
    np.testing.assert_array_equal(editor.new_channels["result"][0], [8., 2.])
    assert editor.new_channels["result"][1] == "u"


def test_three_clock_settings_and_one_common_grid(qtbot, tmp_path, monkeypatch):
    import csv

    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    path = write_signal_groups_mf4(tmp_path / "three.mf4", [
        [("speed", [0., 5., 10.], [0., .5, 1.])],
        [("state", np.array([2, 6], dtype=np.int16), [0., 1.])],
        [("trq", [10., 20.], [.25, .75])],
    ])
    fd = DataLoader.load_mf4_native(str(path))
    dlg = ChannelEditorDialog(None, {"f": fd}, "f")
    qtbot.addWidget(dlg)
    try:
        dlg.combo_a.setCurrentText("speed")
        dlg.combo_b.setCurrentText("state")
        _add(dlg, "C", "trq")
        dlg._alignment_controls.click()
        settings = dlg._multi_settings
        assert settings.isVisible() and not settings.ok.isEnabled()
        state = settings.methods["B"]
        state.setCurrentIndex(state.findData("zoh"))
        settings.grid.setCurrentIndex(settings.grid.findData("C"))
        settings.reject()
        assert settings.grid.currentData() == "fastest" and not state.currentData()
        dlg._alignment_controls.click()
        state.setCurrentIndex(state.findData("zoh"))
        settings.grid.setCurrentIndex(settings.grid.findData("fixed"))
        settings.step.setText("0")
        assert not settings.ok.isEnabled()
        settings.step.setText("0.25")
        assert settings.step_label.isVisible()
        settings.ok.click()
        dlg.edit_name2.setText("sum")
        dlg.edit_unit2.setText("Nm")
        dlg.btn_create_dual.click()
        assert "sum" in dlg.new_channels, dlg._expr_check_message
        np.testing.assert_array_equal(dlg.new_channels["sum"][0], [14.5, 22., 29.5])
        np.testing.assert_array_equal(dlg._native_staged["sum"]["time"], [.25, .5, .75])
        assert dlg._native_staged["sum"]["unit"] == "Nm"
        target = tmp_path / "aligned.csv"

        def pick_long(box):
            next(b for b in box.buttons() if b.text() == "长表").click()
            return 0

        monkeypatch.setattr(QMessageBox, "exec_", pick_long)
        monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
        monkeypatch.setattr("mf4_analyzer.ui.dialogs.channel_editor.QFileDialog.getSaveFileName",
                            lambda *args: (str(target), ""))
        dlg._export_native_channels(["sum"])
        rows = list(csv.DictReader(target.read_text(encoding="utf-8-sig").splitlines()))
        assert {r["channel"] for r in rows} == {"sum"}
        assert [float(r["time"]) for r in rows] == [.25, .5, .75]
        assert [float(r["value"]) for r in rows] == [14.5, 22., 29.5]
        assert "sum" not in fd.get_signal_channels()
        settings.grid.setCurrentIndex(settings.grid.findData("C"))
        dlg.combo_op2.setCurrentIndex(dlg.CUSTOM_OP_INDEX)
        dlg.edit_expr.setText("A+B")
        assert dlg.combo_grid.currentData() is None
        assert not dlg._alignment_dialog.ok.isEnabled()
        assert dlg.combo_alignment.currentData() == ("linear", "zoh")
        dlg.combo_grid.setCurrentIndex(dlg.combo_grid.findData("a"))
        dlg.edit_expr.setText("A+B+C")
        assert settings.grid.currentData() == "A"
        assert settings.methods["B"].currentData() == "zoh"
        dlg.edit_expr.setText("a")
        assert dlg._alignment_controls.isHidden()
    finally:
        fd.close_source()


def test_name_reuse_in_same_edit_binds_new_generation(editor, monkeypatch):
    from mf4_analyzer.io.channel_edit_log import replay

    combo = _add(editor)
    editor.btn_export_none.click()
    for item in editor._iter_export_items():
        if item.text() == "z":
            item.setCheckState(Qt.Checked)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    editor.btn_delete.click()
    editor.combo_op2.setCurrentIndex(editor.CUSTOM_OP_INDEX)
    editor.edit_expr.setText("A + 2")
    editor.edit_name2.setText("z")
    editor.btn_create_dual.click()
    assert "z" in editor.new_channels
    combo.setCurrentText("z")
    editor.edit_expr.setText("C+B")
    editor.edit_name2.setText("next")
    editor.btn_create_dual.click()
    np.testing.assert_array_equal(editor.new_channels["next"][0], [9., 2.])
    assert all(item.applied for item in replay(editor.fd, editor._edit_log.entries))
    np.testing.assert_array_equal(editor.fd.data["next"], [9., 2.])


def test_custom_output_unit_override_clear_and_repeated_binding(editor):
    _add(editor, "C", "x")
    editor.edit_unit2.setText("自定义")
    editor.combo_op2.setCurrentText("极差")
    editor.btn_expr_check.click()
    assert "同一通道" in editor.btn_expr_check.toolTip()
    editor.edit_name2.setText("delta")
    editor.btn_create_dual.click()
    assert editor.new_channels["delta"][1] == "自定义"
    assert editor.edit_unit2.text() == "m/s²"
    editor.edit_unit2.clear()
    editor.combo_op2.setCurrentText("逐点平均")
    editor.edit_name2.setText("mean")
    editor.btn_create_dual.click()
    assert editor.new_channels["mean"][1] == ""
    np.testing.assert_allclose(editor.new_channels["mean"][0], [10/3, 0.])


def test_legacy_quick_preview_uses_channel_math_for_zero_divisor(editor):
    editor.combo_op2.setCurrentIndex(3)
    editor.btn_expr_check.click()
    assert editor.edit_expr.property("checkState") == "ok"
    assert not editor._edit_log.entries
    editor.combo_op2.setCurrentIndex(editor.CUSTOM_OP_INDEX)
    assert editor.edit_expr.text() == "A/B"
    editor.btn_expr_check.click()
    assert "NaN" in editor.btn_expr_check.toolTip()
