"""``ChartOptionsDialog`` constructor accepts pyqtgraph ``AxisHandle``s."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PyQt5.QtWidgets import QFrame, QGroupBox, QLabel, QPushButton


def _pg_handle_with_curve(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(640, 360)
    t = np.linspace(1.0, 3.0, 80)
    canvas.plot_channels([
        ("curve", True, t, 1.0 + np.sin(t), "#1769e0", "rpm")
    ], mode="subplot")
    handle = canvas.axes_list[0]
    handle.set_title("原始标题")
    handle.set_xlabel("时间")
    handle.set_ylabel("幅值")
    handle.set_xlim(1.0, 3.0)
    handle.set_ylim(1.0, 10.0)
    QCoreApplication.processEvents()
    return canvas, handle


# ---------------------------------------------------------------------------
# Constructor accepts an existing AxisHandle
# ---------------------------------------------------------------------------


def test_dialog_accepts_axis_handle_constructor(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)

    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)
    assert dlg.handle is handle
    assert dlg.edit_title.text() == "原始标题"
    assert dlg.spin_x_min.value() == pytest.approx(1.0)
    assert dlg.spin_x_max.value() == pytest.approx(3.0)


def test_dialog_rejects_raw_pyqtgraph_plot_item(qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog
    import pyqtgraph as pg

    with pytest.raises(TypeError, match="unsupported axis object: PlotItem"):
        ChartOptionsDialog(None, pg.PlotItem())


# ---------------------------------------------------------------------------
# Apply / Reset / Log-scale toggle
# ---------------------------------------------------------------------------


def test_dialog_apply_changes_round_trips_via_handle(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)

    dlg.edit_title.setText("新标题")
    dlg.chk_x_auto.setChecked(False)
    dlg.spin_x_min.setValue(0.5)
    dlg.spin_x_max.setValue(5.0)
    dlg.chk_y_auto.setChecked(False)
    dlg.spin_y_min.setValue(0.1)
    dlg.spin_y_max.setValue(20.0)
    dlg.edit_x_label.setText("时间轴")
    dlg.edit_y_label.setText("输出")

    dlg.apply_changes()

    assert "新标题" in handle.get_title()
    assert handle.get_xlim() == pytest.approx((0.5, 5.0))
    assert handle.get_ylim() == pytest.approx((0.1, 20.0))
    assert "时间轴" in handle.get_xlabel()
    assert "输出" in handle.get_ylabel()


def test_dialog_reset_restores_opening_values(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)

    dlg.edit_title.setText("临时标题")
    dlg.spin_x_min.setValue(-99.0)
    dlg.reset_fields()

    assert dlg.edit_title.text() == "原始标题"
    assert dlg.spin_x_min.value() == pytest.approx(1.0)


def test_dialog_log_scale_toggle_applies_via_handle(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)

    dlg.combo_y_scale.setCurrentText("对数")
    dlg.apply_changes()

    assert handle.get_yscale() == "log"
    assert handle.get_xscale() == "linear"


def test_dialog_log_scale_with_non_positive_range_does_not_mutate(
    qtbot, qapp, monkeypatch,
):
    """Invalid log limits fail the whole commit. Earlier success stays applied."""
    from mf4_analyzer.ui import dialogs as dlg_mod
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)
    scale_before = handle.get_yscale()
    ylim_before = handle.get_ylim()
    auto_before = handle.is_autorange("y")

    dlg.combo_y_scale.setCurrentText("对数")
    dlg.chk_y_auto.setChecked(False)
    dlg.spin_y_min.setValue(-1.0)
    dlg.spin_y_max.setValue(10.0)

    warning_calls: list[tuple] = []
    monkeypatch.setattr(
        dlg_mod.QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warning_calls.append(args)),
    )

    dlg.apply_changes()

    assert "y" in dlg._invalid_axes
    assert dlg.was_applied() is False
    assert len(warning_calls) == 1
    assert any("Y 最小值" in str(args) for args in warning_calls)
    assert handle.get_yscale() == scale_before
    assert handle.get_ylim() == pytest.approx(ylim_before)
    assert handle.is_autorange("y") is auto_before


def test_grid_apply_skipped_when_checkbox_unchanged(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)

    calls = []
    handle.grid = lambda enabled: calls.append(enabled)

    dlg.apply_changes()

    assert calls == []


def test_grid_apply_runs_when_checkbox_changed(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)

    calls = []
    handle.grid = lambda enabled: calls.append(enabled)

    dlg.chk_grid.setChecked(not dlg._initial["grid"])
    dlg.apply_changes()

    assert calls == [not dlg._initial["grid"]]


def test_dialog_disables_cmap_combo_without_heatmap(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)

    assert hasattr(dlg, "combo_cmap")
    assert not dlg.combo_cmap.isEnabled()
    assert hasattr(dlg, "spin_color_min")
    assert hasattr(dlg, "spin_color_max")
    assert hasattr(dlg, "chk_color_auto")


# ---------------------------------------------------------------------------
# Layout-snapshot: visible widget tree byte-identical pre/post refactor
# ---------------------------------------------------------------------------


def _snapshot_widget_text(dlg) -> dict:
    """Capture every user-visible string the dialog renders."""
    labels = sorted(w.text() for w in dlg.findChildren(QLabel))
    buttons = sorted(w.text() for w in dlg.findChildren(QPushButton))
    groupboxes = sorted(w.title() for w in dlg.findChildren(QGroupBox))
    frames = sorted(
        w.objectName() for w in dlg.findChildren(QFrame) if w.objectName()
    )
    return {
        "labels": labels,
        "buttons": buttons,
        "groupboxes": groupboxes,
        "frames": frames,
        "window_title": dlg.windowTitle(),
        "object_name": dlg.objectName(),
    }


EXPECTED_SNAPSHOT = {
    "labels": sorted([
        "图表选项",
        "目标：主轴：原始标题",
        "基础信息",
        "X 轴",
        "Y 轴",
        "曲线",
        "色图与色阶",
        "标题",
        "最小值", "最大值", "标签", "刻度",
        "最小值", "最大值", "标签", "刻度",
        "对象", "颜色",
        "色图", "最小值", "最大值",
    ]),
    "buttons": sorted([
        "还原", "取消", "应用", "确定", "选择",
    ]),
    "groupboxes": [],
    "frames": sorted([
        "chartOptionsTitle", "chartOptionsSubtitle",
        "chartOptionsGroup", "chartOptionsGroup", "chartOptionsGroup",
        "chartOptionsGroup", "chartOptionsGroup",
        "chartOptionsScroll", "chartOptionsScroll",
        "chartOptionsGroupTitle", "chartOptionsGroupTitle",
        "chartOptionsGroupTitle", "chartOptionsGroupTitle",
        "chartOptionsGroupTitle",
        "qt_tabwidget_stackedwidget",
    ]),
    "window_title": "图表选项",
    "object_name": "ChartOptionsDialog",
}


def test_dialog_layout_snapshot_is_byte_identical_for_handle(qtbot, qapp):
    """Pin labels/buttons/object names so Task 5 cannot alter the UI."""
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)
    snap = _snapshot_widget_text(dlg)

    assert snap == EXPECTED_SNAPSHOT


def test_dialog_layout_snapshot_matches_for_fresh_handle(qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    _canvas, handle = _pg_handle_with_curve(qapp)
    qtbot.addWidget(_canvas)
    dlg = ChartOptionsDialog(None, handle)
    qtbot.addWidget(dlg)
    snap = _snapshot_widget_text(dlg)

    assert snap == EXPECTED_SNAPSHOT


@pytest.fixture
def overlay_y_canvas(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(1000, 690)
    canvas.show()
    t = np.arange(252) / 10
    canvas.plot_channels([
        ("a", True, t, np.sin(t), "#1769e0", "", "s"),
        ("filtered", True, t, np.sin(t) / 10, "#1769e0", "", "s", {"companion_of": "a"}),
        ("b", True, t, np.linspace(1, 100, len(t)), "#ef4444", "", "s"),
    ], mode="overlay")
    canvas.set_tick_density(20, 17)
    qapp.processEvents()
    return canvas


def _assert_overlay_y_ticks(handle):
    ticks = handle.y_axis_item()._tickLevels[0]
    assert [v for v, _ in ticks] == pytest.approx(np.linspace(*handle.get_ylim(), 18))


def test_overlay_y_apply_updates_ticks_before_close_and_after_reset(overlay_y_canvas, qtbot, qapp):
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    canvas = overlay_y_canvas
    left, right = canvas.axes_list
    before = left.get_ylim(), right.get_ylim()
    dialog = ChartOptionsDialog(canvas, right)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.chk_y_auto.setChecked(False)
    dialog.spin_y_min.setValue(-2)
    dialog.spin_y_max.setValue(2)
    qtbot.mouseClick(dialog.btn_apply, Qt.LeftButton)
    assert dialog.isVisible()
    assert right.get_ylim() == pytest.approx((-2, 2))
    _assert_overlay_y_ticks(right)
    assert left.get_ylim() == before[0]
    canvas.set_companion_lines_visible(False)
    qapp.processEvents()
    assert right.get_ylim() == pytest.approx((-2, 2))
    qtbot.mouseClick(dialog.btn_reset, Qt.LeftButton)
    assert right.get_ylim() == pytest.approx(before[1])
    _assert_overlay_y_ticks(right)
    dialog.reject()


def test_overlay_y_auto_and_log_use_final_view_coordinates(overlay_y_canvas, qtbot, qapp):
    from mf4_analyzer.ui.dialogs import ChartOptionsDialog

    canvas = overlay_y_canvas
    right = canvas.axes_list[1]
    dialog = ChartOptionsDialog(canvas, right)
    qtbot.addWidget(dialog)
    dialog.chk_y_auto.setChecked(False)
    dialog.combo_y_scale.setCurrentText("对数")
    dialog.spin_y_min.setValue(1)
    dialog.spin_y_max.setValue(1000)
    dialog.apply_changes()
    assert right.get_ylim() == pytest.approx((0, 3))
    _assert_overlay_y_ticks(right)
    ticks = right.y_axis_item()._tickLevels[0]
    assert (float(ticks[0][1]), float(ticks[-1][1])) == (1, 1000)
    canvas.fit_y_to_visible_x()
    assert right.get_ylim()[0] <= 0 and 2 <= right.get_ylim()[1] < 4
    _assert_overlay_y_ticks(right)
    dialog.combo_y_scale.setCurrentText("线性")
    dialog.chk_y_auto.setChecked(True)
    dialog.apply_changes()
    qapp.processEvents()
    canvas.grab()
    assert right.get_ylim()[1] >= 100
    _assert_overlay_y_ticks(right)
    # Qt recalculates automatic bounds again when a new X envelope arrives.
    initial = right.get_ylim()
    canvas.set_xlim(1, 3)
    qtbot.waitUntil(lambda: right.get_ylim() != initial)
    assert right.is_autorange("y")
    _assert_overlay_y_ticks(right)


def test_overlay_y_invalid_span_keeps_view(overlay_y_canvas):
    handle = overlay_y_canvas.axes_list[0]
    before = handle.get_ylim()
    for lo, hi in [(1., np.nextafter(1., 2.)), (0., 1e-320), (-1e308, 1e308)]:
        assert not handle.set_engineering_ylim(lo, hi)
        assert handle.get_ylim() == before
