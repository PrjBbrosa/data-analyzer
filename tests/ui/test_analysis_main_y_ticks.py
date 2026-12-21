"""Linear analysis main rows share a pixel-spacing policy, not a numeric scale."""

import math

import pyqtgraph as pg
import pytest
from PyQt5.QtGui import QFont, QFontMetricsF

from mf4_analyzer.ui.pg_canvas.analysis_axes import (
    _apply_axis_tick_density,
    _apply_neutral_axis_frame,
    _make_analysis_plot,
    _tick_counts_to_density,
)


@pytest.fixture
def widget(qtbot):
    widget = pg.GraphicsLayoutWidget()
    qtbot.addWidget(widget)
    return widget


def _left(widget, *, row=0, col=0, frf=False):
    plot = _make_analysis_plot(widget, row, col, pg.ViewBox(), frf_bottom_axis=frf)
    _apply_neutral_axis_frame(plot)
    axis = plot.getAxis('left')
    _apply_axis_tick_density(axis, _tick_counts_to_density(20, 15)[1])
    return axis


def test_main_grid_spacing_when_switching_from_spectrum_to_spectrogram(widget):
    axis = _left(widget)
    axis.resize(axis.width(), 390.2)
    pitches = []
    for lo, hi in ((-0.129986, 2.72999), (0, 500)):
        # Width measurement sees the bounding rect (including label slack).
        # The draw pass sees the device span (including the frame).
        levels = axis.tickValues(lo, hi, axis.height() + 2)
        assert levels == axis.tickValues(lo, hi, axis.boundingRect().height())
        (spacing, ticks), = levels
        assert 0 in ticks
        texts = axis.tickStrings(ticks, 1, spacing)
        if hi == 500:
            assert ticks[-1] == hi
            assert texts[-1] == '500'
        assert [float(t) for t in texts] == pytest.approx(ticks, abs=spacing * .01)
        pitches.append(axis.height() * spacing / (hi - lo))
    assert abs(pitches[0] - pitches[1]) <= 5


@pytest.mark.parametrize('lo,hi', [
    (0, .3), (-1.2, 1.2), (-80, 0), (-1.2e-8, 2.8e-8),
    (1.23456e5, 1.23457e5), (-12000, 26000),
])
def test_automatic_ticks_are_truthful_complete_and_in_view(widget, lo, hi):
    axis = _left(widget)
    for height in (140, 390, 720):
        axis.resize(axis.width(), height)
        (spacing, ticks), = axis.tickValues(lo, hi, height)
        texts = axis.tickStrings(ticks, 1, spacing)
        assert len(set(texts)) == len(ticks) >= 2
        assert [float(t) for t in texts] == pytest.approx(ticks, abs=.01 * spacing)
        assert lo <= ticks[0] < ticks[-1] <= hi
        assert max(ticks[0] - lo, hi - ticks[-1]) < spacing * 1.001
        assert all(math.isclose(b - a, spacing) for a, b in zip(ticks, ticks[1:]))
        if lo <= 0 <= hi:
            assert 0 in ticks
        if hi == .3:
            assert ticks[-1] == hi


def test_larger_fonts_back_off_whole_grid_and_density_still_responds(widget):
    axis = _left(widget)
    axis.resize(axis.width(), 360)
    steps = []
    for count in (3, 8, 15, 20):
        _apply_axis_tick_density(axis, _tick_counts_to_density(20, count)[1])
        steps.append(axis.tickValues(0, 100, 360)[0][0])
    assert steps == sorted(steps, reverse=True)
    assert len(set(steps)) >= 3
    font = QFont(axis.style['tickFont'])
    font.setPixelSize(35)
    axis.setStyle(tickFont=font)
    (spacing, ticks), = axis.tickValues(0, 100, 360)
    assert ticks[0] == 0 and ticks[-1] == 100
    assert spacing * 360 / 100 >= 1.5 * .8 * QFontMetricsF(font).height() + 2


def test_explicit_spacing_log_and_other_rows_stay_native(widget):
    for axis in (_left(widget, row=1), _left(widget, col=1, frf=True)):
        assert axis.tickValues(0, 30, 390) == pg.AxisItem.tickValues(axis, 0, 30, 390)
    axis = _left(widget)
    axis.setLogMode(True)
    assert axis.tickValues(-2, 2, 390) == pg.AxisItem.tickValues(axis, -2, 2, 390)
    axis.setLogMode(False)
    axis.setTickSpacing(levels=[(3, 1)])
    assert axis.tickValues(0, 12, 390) == [(3, [1, 4, 7, 10])]


@pytest.mark.parametrize('lo,hi', [(0, 1.2), (0, 480), (-.13, 2.73)])
def test_sparse_setting_covers_both_sides_of_the_range(widget, lo, hi):
    axis = _left(widget)
    axis.resize(axis.width(), 390)
    counts = []
    for y in (3, 6, 12, 18):
        _apply_axis_tick_density(axis, _tick_counts_to_density(20, y)[1])
        (step, ticks), = axis.tickValues(lo, hi, 390)
        counts.append(len(ticks))
        assert ticks[-1] - ticks[0] >= (hi - lo) / 2
    assert min(counts) >= 3 and len(set(counts)) >= 3
    assert counts == sorted(counts)


@pytest.mark.parametrize('lo,hi', [(-8, 8), (0, 120), (-35, 30)])
def test_short_row_still_keeps_native_endpoints_and_zero(widget, lo, hi):
    axis = _left(widget)
    axis.resize(axis.width(), 140)
    (_, native), = pg.AxisItem.tickValues(axis, lo, hi, 140)
    (step, ticks), = axis.tickValues(lo, hi, 140)
    assert set(native).intersection([lo, 0, hi]).issubset(ticks)
    assert step * 140 / (hi - lo) >= 1.5 * .8 * QFontMetricsF(axis.style['tickFont']).height() + 2


@pytest.mark.parametrize('lo,hi', [
    (-1.e-322, 1.e-322), (-1.e-323, 1.e-323), (0, 1.7e308),
    (34.99999999999999, 35.00000000000001),
])
def test_float_limits_do_not_repeat_labels_or_lose_zero(widget, lo, hi):
    axis = _left(widget)
    axis.resize(axis.width(), 390)
    (step, ticks), = axis.tickValues(lo, hi, 390)
    assert 0 < step < math.inf
    assert all(lo <= value <= hi for value in ticks)
    assert len(set(axis.tickStrings(ticks, 1, step))) == len(ticks)
    if lo <= 0 <= hi:
        assert 0 in ticks


def test_offset_at_precision_limit_keeps_a_truthful_readout(widget):
    axis = _left(widget)
    lo, hi = 12345678, 12345678.01
    (step, ticks), = axis.tickValues(lo, hi, 390)
    assert ticks
    assert [float(text) for text in axis.tickStrings(ticks, 1, step)] == pytest.approx(
        ticks, abs=step * .01,
    )


@pytest.mark.parametrize("height,lo,hi,pixel_size", [
    (220, 195.6, 245, 14),
    (140, 120, 262.2, None),
    (390, 81.3, 116, None),
    (100, -57, -44, None),
    (140, -151.4, -132, None),
])
def test_more_density_never_reduces_grid_in_short_offset_range(
        widget, height, lo, hi, pixel_size):
    axis = _left(widget)
    if pixel_size:
        font = QFont(axis.style['tickFont'])
        font.setPixelSize(pixel_size)
        axis.setStyle(tickFont=font)
    axis.resize(axis.width(), height)
    counts = []
    for density in range(3, 21):
        _apply_axis_tick_density(axis, _tick_counts_to_density(20, density)[1])
        (_, ticks), = axis.tickValues(lo, hi, height)
        counts.append(len(ticks))
    assert counts == sorted(counts)
