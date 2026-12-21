"""Cross-page layout checks on the actual ChartStack and painted major ticks."""
import numpy as np
import pyqtgraph as pg
import pytest

from mf4_analyzer.ui.chart_stack import ChartStack
from mf4_analyzer.ui.inspector_sections.persistent_top import DEFAULT_CHART_TICK_DENSITY
from mf4_analyzer.ui_kit import load_stylesheet
from tests.ui.test_pg_heatmap_canvas import _spec_result


def _populate(section, canvas):
    if section == "fft":
        freq = np.linspace(0, 500, 501)
        time = np.linspace(0, 2, 1001)
        canvas.plot_spectra(
            [dict(label="speed", fid="a", channel="speed", color="#2563eb",
                  freq=freq, amp=1.3 + 1.3 * np.sin(freq * 0.1),
                  time=time, signal=np.sin(24 * time))],
            xlim=(0, 500), amp_label="Amplitude (Nm)", title="FFT",
        )
    elif section == "fft_time":
        canvas.plot_result(_spec_result(), amplitude_mode="amplitude_db", z_auto=True)
    else:
        canvas.plot_or_update_heatmap(
            matrix=np.arange(64, dtype=float).reshape(8, 8),
            x_extent=(0, 6000), y_extent=(0, 30),
            x_label="Speed (rpm)", y_label="Order", cbar_label="Amplitude (Nm)",
        )
    canvas.set_tick_density(*DEFAULT_CHART_TICK_DENSITY)


@pytest.fixture
def chart_stack(qapp, qtbot):
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1000, 720)
    stack.show()
    return stack


def _rect(plot):
    return plot.vb.mapRectToScene(plot.vb.rect())


def _plot_pair(canvas):
    return canvas._split_top_plot(), canvas._split_bottom_plot()


def _populate_page(stack, section, app):
    stack.set_mode(section)
    stack.ensure_analysis_page_ready(section)
    app.processEvents()
    canvas = stack.page_for_mode[section].pane_canvas(0)
    _populate(section, canvas)
    app.processEvents()
    stack.grab()
    app.processEvents()
    return canvas


def _painted_grid(stack, plot, monkeypatch):
    # Capture the final lines and text after the boundary and fit filters.
    # Calling generateDrawSpecs on a synthetic painter bypasses the real paint.
    drawn = {}
    original = pg.AxisItem.drawPicture

    def record(axis, painter, frame, ticks, labels):
        drawn[axis] = ticks, labels
        return original(axis, painter, frame, ticks, labels)

    x, y = plot.getAxis("bottom"), plot.getAxis("left")
    with monkeypatch.context() as patch:
        patch.setattr(pg.AxisItem, "drawPicture", record)
        x.picture = y.picture = None
        stack.grab()

    def pitch(axis, coordinate):
        ticks, labels = drawn[axis]
        lines = [coordinate(axis.mapToScene(start)) for _, start, _ in ticks]
        boxes = [axis.mapRectToScene(rect) for rect, _, _ in labels]
        centers = [coordinate(box.center()) for box in boxes]
        assert len(lines) >= 2
        assert all(min(abs(c - p) for c in centers) < 1 for p in lines)
        assert not any(a.intersects(b) for a, b in zip(boxes, boxes[1:]))
        return abs(np.median(np.diff(lines)))

    x_pitch = pitch(x, lambda pt: pt.x())
    y_pitch = pitch(y, lambda pt: pt.y())
    x_label = x.label.mapRectToScene(x.label.boundingRect())
    numbers = [x.mapRectToScene(rect) for rect, _, _ in drawn[x][1]]
    assert x.label.isVisible() and x.label.toPlainText().strip()
    assert x_label.center().x() == pytest.approx(_rect(plot).center().x(), abs=1)
    assert _rect(plot).bottom() <= min(box.top() for box in numbers)
    assert max(box.bottom() for box in numbers) < x_label.top()
    texts = [float(text) for _, _, text in drawn[y][1]]
    return x_pitch, y_pitch, texts, numbers[0].center().y(), x_label.center().y()


def test_grid_pitch_preserves_actual_labels_and_range(chart_stack, qapp, monkeypatch):
    measurements = {}
    reference = {}
    for section, x_step in (("fft", 25), ("fft_time", 0.1)):
        canvas = _populate_page(chart_stack, section, qapp)
        main = canvas._split_top_plot()
        before = np.array(main.vb.viewRange())
        measurements[section] = _painted_grid(chart_stack, main, monkeypatch)
        np.testing.assert_allclose(main.vb.viewRange(), before)
        # The baseline uses 25 Hz and 0.1 s. Project those onto the current
        # platform's actual plot widths, including the colorbar reserve.
        reference[section] = _rect(main).width() * x_step / np.ptp(before[0])
    fft_x, fft_y, amplitude, *_ = measurements["fft"]
    time_x, time_y, frequency, *_ = measurements["fft_time"]
    assert 0 in amplitude
    assert frequency[0] == 0 and frequency[-1] == 500
    assert abs(fft_y - time_y) <= 5
    assert abs(fft_x - time_x) <= abs(reference["fft"] - reference["fft_time"]) + 0.5


@pytest.mark.parametrize("size", [(1000, 720), (610, 550)])
def test_chart_area_and_readout_rows_survive_page_switches(
    chart_stack, qapp, monkeypatch, size,
):
    stack = chart_stack
    stack.resize(*size)
    baselines = {}
    anchors = []
    for section in ("fft", "fft_time", "order"):
        canvas = _populate_page(stack, section, qapp)
        plots = _plot_pair(canvas)
        *_, tick_y, unit_y = _painted_grid(stack, plots[0], monkeypatch)
        main, lower = map(_rect, plots)
        assert main.left() == pytest.approx(lower.left(), abs=1)
        if section != "fft":
            bar = _rect(canvas._cbar)
            assert bar.left() > main.right()
            assert bar.top() == pytest.approx(main.top(), abs=1)
            assert bar.bottom() == pytest.approx(main.bottom(), abs=1)
        # Include the graphics view offset so differing toolbar heights count.
        viewport = canvas._glw.viewport()
        offset = viewport.mapTo(stack, viewport.rect().topLeft())
        anchors.append([
            offset.x() + main.left(), offset.y() + main.top(),
            offset.y() + main.bottom(), offset.y() + tick_y, offset.y() + unit_y,
            offset.y() + canvas._split_divider.y(), offset.y() + lower.top(),
            offset.y() + lower.bottom(),
        ])
        baselines[section] = [
            (_rect(plot).getRect(), np.array(plot.vb.viewRange())) for plot in plots
        ]

    for section in ("fft_time", "fft", "order"):
        stack.set_mode(section)
        canvas = stack.page_for_mode[section].pane_canvas(0)
        for settled in (False, True):
            if settled:
                qapp.processEvents()
            stack.grab()  # First frame on return, then the settled frame.
            for plot, (rect, limits) in zip(_plot_pair(canvas), baselines[section]):
                assert _rect(plot).getRect() == pytest.approx(rect, abs=1)
                np.testing.assert_allclose(plot.vb.viewRange(), limits)
    assert np.ptp(anchors, axis=0).max() <= 1, anchors


def test_empty_spectrum_first_frame_uses_final_left_edge(chart_stack, qapp):
    """A cold FFT reveal must not display the initial AxisItem width first."""
    chart_stack.set_mode("fft")
    chart_stack.ensure_analysis_page_ready("fft")
    canvas = chart_stack.page_fft.pane_canvas(0)

    def left_edges():
        chart_stack.grab()
        return [_rect(plot).left() for plot in _plot_pair(canvas)]

    first = left_edges()
    qapp.processEvents()
    final = left_edges()
    assert max(first + final) - min(first + final) <= 1, (first, final)
