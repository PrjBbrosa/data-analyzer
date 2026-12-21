"""Realized analysis axis space, including the transaction before first paint."""
import pytest

from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas
from mf4_analyzer.ui_kit.axis_metrics import left_axis_width_for_ticks


@pytest.fixture(params=["spectrum", "map"])
def chart(request, qtbot):
    w = PgLineCanvas() if request.param == "spectrum" else PgHeatmapCanvas(with_slice=True)
    qtbot.addWidget(w)
    w.resize(610, 550)
    w.show()
    qtbot.waitExposed(w)
    w.set_tick_density(20, 15)
    w.reset_split_layout_alignment()
    return w


@pytest.mark.parametrize("side", ["left", "bottom"])
def test_long_axis_text_fits_and_recovers_with_full_value(chart, side, qapp):
    plot = chart._split_top_plot()
    axis = plot.getAxis(side)
    text = "Motor torque · " + "转矩传感器 Channel A " * 7 + "(Nm)"
    axis.setLabel(text=text)
    chart.reset_split_layout_alignment()
    qapp.processEvents()
    span = axis.height() if side == "left" else axis.width()
    assert axis.label.boundingRect().width() <= span + 1
    assert axis.labelText == text
    assert "…" in axis.label.toPlainText()
    assert axis.label.toPlainText().strip().endswith("(Nm)")
    assert text in axis.label.toolTip()
    axis.setLabel(text="Torque (Nm)")
    assert axis.label.toPlainText().strip() == "Torque (Nm)"
    assert not axis.label.toolTip()


def test_fixed_column_releases_old_number_width_before_paint(chart, qapp):
    plot = chart._split_top_plot()
    axis = plot.getAxis("left")
    widths = []
    for limits in ((0, 1), (-12345678, 23456789), (0, 1)):
        plot.vb.setYRange(*limits, padding=0)
        chart.reset_split_layout_alignment()
        widths.append(axis.width())
        assert axis.width() >= left_axis_width_for_ticks(axis) - 0.1
        chart.grab()
        qapp.processEvents()
    assert widths[1] > widths[0]
    assert widths[2] == pytest.approx(widths[0], abs=1)


def test_manual_zoom_can_grow_a_pinned_number_column(chart, qapp):
    vb = chart._split_top_plot().vb
    axis = chart._split_top_plot().getAxis("left")
    vb.setYRange(-12345678, 23456789, padding=0)
    qapp.processEvents()
    assert axis.width() >= left_axis_width_for_ticks(axis) - 0.1
    assert chart._split_bottom_plot().getAxis("left").width() == pytest.approx(axis.width())
    assert vb.viewRange()[1] == pytest.approx([-12345678, 23456789])


def test_long_unit_stays_intact_when_space_can_show_it(chart, qapp):
    axis = chart._split_top_plot().getAxis("left")
    chart.resize(610, 330)
    qapp.processEvents()
    units = "mV / (m/s²)"
    name = "Measured channel " * 15
    axis.setLabel(text=name, units=units)
    chart.reset_split_layout_alignment()
    qapp.processEvents()
    assert axis.labelText == name
    assert axis.labelUnits == units
    assert axis.label.toPlainText().endswith(f"({units})")
    assert axis.label.boundingRect().width() <= axis.height() + 1


def test_axis_name_expands_to_full_text_after_resize(chart, qapp):
    axis = chart._split_top_plot().getAxis("bottom")
    chart.resize(330, 500)
    qapp.processEvents()
    text = "Signal from rig 02 " * 4 + "(Hz)"
    axis.setLabel(text=text)
    qapp.processEvents()
    assert "…" in axis.label.toPlainText()
    chart.resize(1100, 500)
    qapp.processEvents()
    assert axis.label.toPlainText().strip() == text
    assert not axis.label.toolTip()


def test_compact_pane_reserves_only_its_real_ordinate_numbers(chart, qapp):
    chart.resize(280, 500)
    qapp.processEvents()
    chart.reset_split_layout_alignment()
    axes = chart._alignment_left_axes()
    required = max(left_axis_width_for_ticks(axis) for axis in axes)
    assert all(axis.width() == pytest.approx(required, abs=1) for axis in axes)


def test_preview_right_axis_name_uses_real_row_height(qtbot, qapp):
    from tests.ui.test_pg_line_canvas import _overlay_entries

    canvas = PgLineCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(800, 500)
    canvas.show()
    entries = _overlay_entries()[:2]
    name = "转矩测量通道 " * 5 + "Motor_Torque_xds16"
    entries[1]["label"] = name
    canvas.plot_spectra(entries, xlim=(0, 50), amp_label="Amplitude", title="")
    qapp.processEvents()
    axis = canvas._time_overlay_axes[0]
    for height in (90, 170):
        canvas._plot_time.setMaximumHeight(height)
        qapp.processEvents()
        assert axis.label.boundingRect().width() <= axis.height() + 1
        assert axis.label.toolTip() == name
        assert "…" in axis.label.toPlainText()
        assert axis.labelText == name
