"""Measure the embedded time controls in the narrow production Inspector."""
import pytest
from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QLabel

from mf4_analyzer.ui.inspector import Inspector
from mf4_analyzer.ui_kit import load_stylesheet


@pytest.fixture
def panel(qapp, qtbot):
    old_sheet = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        inspector = Inspector()
        qtbot.addWidget(inspector)
        inspector.resize(288, 780)
        inspector.show()
        qtbot.waitExposed(inspector)
        inspector.top.set_range_limits(0, 95.54797681)
        inspector.top.set_range_values(0.011594889, 38.8819634)
        yield inspector
    finally:
        qapp.setStyleSheet(old_sheet)


@pytest.mark.parametrize("mode", ["fft", "fft_time", "order", "frf"])
def test_target_header_stays_on_one_line_for_long_view_names(panel, qapp, mode):
    panel.set_mode(mode)
    ctx = getattr(panel, mode + "_ctx")
    title, base = panel._analysis_target_titles[mode]
    for name, pane in (("View 1", 0), ("电机端振动试验_" * 30 + "Z", 1)):
        panel.set_analysis_target(mode, name, pane)
        qapp.processEvents()
        panel.grab()
        assert title.text() == base
        assert title.toolTip() == f"{name} · 窗格 {pane + 1}"
        assert ctx.target_view.full_text() == name
        assert ctx.target_pane.text().endswith(f"窗格 {pane + 1}")
        assert ctx.target_pane.width() >= ctx.target_pane.sizeHint().width()
        assert title.geometry().right() < ctx.target_view.geometry().left()
        assert ctx.target_view.geometry().right() < ctx.target_pane.geometry().left()
        assert abs(title.geometry().center().y() - ctx.target_pane.geometry().center().y()) <= 1
        assert panel._scroll.horizontalScrollBar().maximum() == 0
        if pane == 0:
            assert ctx.target_view.text() == name
        else:
            assert "…" in ctx.target_view.text()
            assert ctx.target_view.toolTip() == name


def _check_rows(top):
    group = top.range_group()
    for control in (top.choice_range, top.spin_start, top.spin_end):
        host = control.parentWidget()
        assert control.isVisible()
        assert control.height() >= control.sizeHint().height()
        assert host.rect().contains(control.geometry())
        assert group.rect().contains(QRect(host.mapTo(group, QPoint()), host.size()))


def test_frf_multiple_outputs_keep_count_and_time_rows_in_place(panel, qapp):
    ctx = panel.frf_ctx
    panel.set_mode("frf")
    panel.top.set_range_enabled(True)
    panel.set_analysis_target("frf", "View 24", 0)
    names = [
        "input", "X", "Y", "Rte_MotPlan_ActMotorTorqEst_gdf32",
        *(f"Motor_Housing_Acceleration_{i}" for i in range(9)),
    ]
    keys = [("file", n) for n in names]
    ctx.set_channel_candidates(list(zip(names, keys)), input_source=keys[0])
    ctx.set_channel_meta({key: ("file", "Nm") for key in keys})
    positions = []
    for outputs in (keys[1:2], keys[1:3], keys[3:5], keys[3:], keys[1:2]):
        ctx.set_output_sources(outputs)
        qapp.processEvents()
        panel.grab()
        assert ctx.lbl_siso.width() >= ctx.lbl_siso.sizeHint().width()
        assert ctx.lbl_siso.geometry().right() < ctx.target_view.geometry().left()
        assert ctx.target_view.text() == "View 24"
        assert ctx.target_pane.width() >= ctx.target_pane.sizeHint().width()
        if len(outputs) > 1:
            summary = ctx.lbl_outputs
            assert f"已选 {len(outputs)}" in summary.text()
            width = summary.fontMetrics().horizontalAdvance(summary.text())
            assert width <= summary.contentsRect().width()
            indices = [summary.toolTip().index(key[1]) for key in outputs]
            assert indices == sorted(indices)
        for button in (ctx.btn_outputs, ctx.btn_swap):
            assert button.height() >= button.sizeHint().height()
        _check_rows(panel.top)
        positions.append(panel.top.choice_range.mapTo(ctx, QPoint()).y())
    assert max(positions) - min(positions) <= 1


def test_range_labels_survive_long_limits_and_section_changes(panel, qapp):
    top = panel.top
    top.set_range_limits(-123.123456789012, 95.54797681)
    bounds = (-0.011594889123456, 38.88196341234567)
    top.set_range_values(*bounds)
    for mode in ("time", "fft", "fft_time", "order", "frf", "time"):
        panel.set_mode(mode)
        top.set_range_enabled(True)
        qapp.processEvents()
        panel.grab()
        _check_rows(top)
        row = top._range_row_host
        start = top.range_labels()[1]
        end = row.findChild(QLabel)
        for label in (start, end):
            assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
        group = top.range_group()
        row_left = row.mapTo(group, QPoint()).x()
        assert start.mapTo(group, QPoint(start.width(), 0)).x() <= row_left
        assert top.spin_start.geometry().right() < end.x()
        assert end.geometry().right() < top.spin_end.x()
        assert abs(top.spin_start.width() - top.spin_end.width()) <= 1
        assert top.choice_range.mapTo(group, QPoint()).x() == row_left
        assert panel._scroll.horizontalScrollBar().maximum() == 0
        assert top.range_values() == bounds
        assert top.query_range_edit().status == "unchanged"
        for spin, value in zip((top.spin_start, top.spin_end), bounds):
            assert repr(value) in spin.toolTip()


def test_preselected_long_outputs_fit_on_first_show(panel, qapp):
    ctx = panel.frf_ctx
    names = ["转向器电机转矩传感器" * 6, "Rte_Y"]
    ctx.set_output_sources([("file", name) for name in names])
    panel.set_mode("frf")
    panel.top.set_range_enabled(True)
    panel.grab()
    summary = ctx.lbl_outputs
    assert "已选 2" in summary.text()
    assert summary.fontMetrics().horizontalAdvance(summary.text()) <= summary.contentsRect().width()
    _check_rows(panel.top)
    before = summary.text(), panel.top.range_group().geometry()
    qapp.processEvents()
    panel.grab()
    assert before == (summary.text(), panel.top.range_group().geometry())


def test_fft_visible_seconds_render_like_time_without_editing_values(panel, qapp):
    """The echo stays out of sight in 全时段, yet its text and limits hold."""
    top = panel.top
    bounds = (-0.000000000123, 1234567890.123456)
    panel.set_mode("time")
    top.set_range_limits(-1, 2e9)
    top.set_range_values(*bounds)
    spins = top.spin_start, top.spin_end
    expected = [s.lineEdit().text() for s in spins]
    panel.set_mode("fft")
    top.set_range_limits(0, 20)
    top.set_range_values(0, 20)
    top.set_range_intent_status("full")
    qapp.processEvents()
    before = [s.grab().toImage() for s in spins]
    top.show_fft_preview_span(bounds)
    qapp.processEvents()
    assert not any(s.isVisible() for s in spins)
    for s, value, text, image in zip(spins, bounds, expected, before):
        assert s.grab().toImage() != image
        assert s.lineEdit().text() == text and repr(value) in s.toolTip()
        assert s.isReadOnly()
        assert (s.minimum(), s.maximum()) == (0, 20)
    panel.set_mode("time")
    assert [s.cleanText() for s in spins] == ["0.0", "20.0"]


def test_static_range_keeps_magnitude_and_original_editor_text(panel, qapp):
    top = panel.top
    panel.set_mode("frf")
    top.set_range_enabled(True)
    bounds = (-0.000000000123, 1234567890.123456)
    top.set_range_limits(-1, 2e9)
    top.set_range_values(*bounds)
    panel.setFocus()
    qapp.processEvents()
    for spin, value in zip((top.spin_start, top.spin_end), bounds):
        edit = spin.lineEdit()
        original = edit.text()
        assert original == spin.textFromValue(value) + spin.suffix()
        preview = edit._compact_text()
        assert "e" in preview
        assert float(preview.removeprefix("≈")) == pytest.approx(value, rel=0.25, abs=0)
        assert edit.fontMetrics().horizontalAdvance(preview + spin.suffix()) <= edit.width()
        edit.selectAll()
        panel.grab()
        assert edit.selectedText() == original
        edit.copy()
        assert qapp.clipboard().text() == original
        edit.deselect()
    spin = top.spin_start
    spin.setFocus()
    qapp.processEvents()
    spin.selectAll()
    QTest.keyClicks(spin.lineEdit(), "0.125")
    assert top.flush_pending_range_edit() == (0.125, bounds[1])
    edit = spin.lineEdit()
    edit.setText("-")
    panel.grab()
    assert top.query_range_edit().status == "invalid_edit"
    assert edit.text().startswith("-")
