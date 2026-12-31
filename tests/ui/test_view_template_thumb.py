"""Read the rendered thumbnail, including fallback lines and theme changes."""
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest
from PyQt5.QtCore import QRect, QRectF, Qt
from PyQt5.QtGui import QImage, QPainter

from mf4_analyzer._palette import FILE_PALETTES
from mf4_analyzer.ui import view_template_preview as sampling
from mf4_analyzer.ui.data_color import display_data_color, file_palette_colors
from mf4_analyzer.ui.view_template import TemplateChannel, TemplateLayout, TemplateXAxis, ViewTemplate
from mf4_analyzer.ui.view_template_preview import PreviewCurve, TemplatePreview
from mf4_analyzer.ui.widgets.view_template_thumb import (
    TemplateLegend, TemplateThumb, _curve, _pen, paint_preview, preview_colors,
)
from mf4_analyzer.ui_kit import theme_runtime
from mf4_analyzer.ui_kit.themes.active import theme_id


def _data(n=1, points=bytes([0, 0, 127, 254, 254, 0])):
    channels = tuple(TemplateChannel(str(i)) for i in range(n))
    template = ViewTemplate("a", "A", channels, x=TemplateXAxis(), layout=TemplateLayout())
    preview = TemplatePreview(("time", ""), tuple(PreviewCurve(c.name, points) for c in channels))
    return template, preview


def _paint(template, preview, width=92, height=54, dpr=1, **kwargs):
    image = QImage(width * dpr, height * dpr, QImage.Format_RGBA8888)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        paint_preview(painter, QRect(0, 0, width, height), template, preview, **kwargs)
    return np.frombuffer(image.constBits().asstring(image.sizeInBytes()), dtype=np.uint8).reshape(
        height * dpr, width * dpr, 4,
    )


def _ink(pixels):
    # Saturated signal pixels only, excluding the neutral border/grid/caption.
    return np.ptp(pixels[:, :, :3], axis=2) > 55


def _runs(mask):
    return np.count_nonzero(np.diff(np.r_[False, mask].astype(int)) == 1)


def test_diagonal_stroke_width_is_uniform_at_each_joint(qapp):
    # Each interior column of a 45-degree stroke should have the same ink
    # coverage, whether or not it crosses one of the intermediate vertices.
    image = QImage(288, 288, QImage.Format_RGBA8888)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    points = bytes(v for i in range(0, 255, 8) for v in (i, i))
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(_pen(Qt.blue, 1.7, False))
        _curve(painter, points, QRectF(8, 8, 127, 127), False)
    pixels = np.frombuffer(image.constBits().asstring(image.sizeInBytes()), dtype=np.uint8)
    coverage = pixels.reshape(288, 288, 4)[:, 24:256, 3].sum(axis=0) / 255
    assert np.ptp(coverage) < .15


@pytest.mark.parametrize("dpr", [1, 2, 3])
def test_curve_gaps_and_fallback_have_distinct_pixels(qapp, dpr):
    template, preview = _data()
    real = _paint(template, preview, dpr=dpr)
    assert real[0, 0, 3] == 0 and real[-3*dpr, -3*dpr, 3] > 0
    ink = _ink(real)
    assert ink[4*dpr:10*dpr, 42*dpr:50*dpr].any()
    assert ink[44*dpr:, :11*dpr].any() and ink[44*dpr:, 81*dpr:].any()
    placeholder = _paint(template, None, dpr=dpr)
    assert _ink(placeholder).any(axis=1).sum() <= 4 * dpr
    assert _ink(placeholder).any(axis=0).sum() > 36 * dpr
    mismatch = replace(preview, x=("channel", "speed"))
    off = replace(template, keep=replace(template.keep, x=False))
    assert np.array_equal(placeholder, _paint(template, mismatch, dpr=dpr))
    assert np.array_equal(placeholder, _paint(off, preview, dpr=dpr))

    gap = bytes([0, 127, 60, 127, 255, 255, 194, 127, 254, 127])
    assert _runs(_ink(_paint(*_data(points=gap), dpr=dpr)).any(axis=0)) == 2


def test_missing_channel_uses_dashed_pen_and_partial_preview_keeps_other_curve(qapp):
    template, preview = _data(2)
    preview = replace(preview, curves=preview.curves[:1])
    solid = _ink(_paint(template, preview))
    dashed = _ink(_paint(template, preview, missing={"0", "1"}))
    assert solid[:27].any(axis=1).sum() > 10
    assert not solid[27:].any()
    assert _runs(dashed[:27].any(axis=0)) > 2
    assert not dashed[27:].any()
    overlay = replace(template, layout=TemplateLayout("overlay"))
    alone = replace(overlay, channels=template.channels[:1])
    np.testing.assert_array_equal(_paint(overlay, preview), _paint(alone, preview))


@pytest.mark.parametrize("mode", ["overlay", "subplot"])
@pytest.mark.parametrize("width,height,limit", [(92, 54, 6), (300, 168, 12)])
def test_placeholder_lines_are_centered_equal_and_capped(qapp, mode, width, height, limit):
    template, _ = _data(30)
    template = replace(template, layout=TemplateLayout(mode))
    color = file_palette_colors(FILE_PALETTES[0])[0]
    ink = _ink(_paint(template, None, width, height, colors={c.name: color for c in template.channels}))
    assert _runs(ink.any(axis=1)) == limit
    for row in ink[ink.any(axis=1)]:
        indices = np.flatnonzero(row)
        assert abs(indices.mean() - (width - 1) / 2) <= 1
        assert abs(len(indices) - width * .6) <= 4


def test_thumbnail_explains_usage_and_reports_missing_curves(qtbot):
    template, preview = _data(4)
    saved, current = TemplateThumb(), TemplateThumb(current=True)
    for thumb in (saved, current):
        qtbot.addWidget(thumb)
        thumb.set_preview(replace(template, keep=replace(template.keep, x=False)))
        assert thumb.toolTip() == "横坐标随当前 View"
        thumb.set_preview(template)
    assert saved.toolTip() == "套用一次后显示真实曲线"
    assert current.toolTip() == "当前图还没画完"
    saved.set_preview(template, replace(preview, curves=preview.curves[:1]))
    assert saved.toolTip() == "时间 · 另有 3 个通道没有曲线"


def test_comparison_legend_uses_primary_name_with_canvas_alias_in_tooltip(qtbot):
    from mf4_analyzer.ui.widgets.view_template_thumb import comparison_colors

    template, _ = _data()
    current = replace(template, channels=(TemplateChannel("Trq"),))
    template = replace(template, channels=(TemplateChannel("Torque", also=("Trq",)),))
    color = file_palette_colors(FILE_PALETTES[0])[2]
    legend = TemplateLegend()
    qtbot.addWidget(legend)
    for draft in (current, None):
        names, colors, actual = comparison_colors(template, draft, {"Trq": color}, None)
        assert list(names) == ["Torque"]
        assert colors["Torque"] == colors["Trq"] == color
        legend.set_channels(names, colors, actual_names=actual)
        assert list(legend._colors) == ["Torque"]
        assert "图上是 Trq" in legend.toolTip()


def test_long_legend_limits_wrapping_and_keeps_every_name_in_tooltip(qtbot):
    legend = TemplateLegend()
    qtbot.addWidget(legend)
    names = [f"Left_Intermediate_Torque_Filtered_{i:02}" for i in range(30)]
    legend.set_channels(names)
    painter = Mock()
    assert legend._layout(190, painter) <= 3 * max(18, legend.fontMetrics().height() + 3)
    assert "等 30 个" in painter.drawText.call_args_list[-1].args[2]
    assert all(name in legend.toolTip() for name in names)


def test_subplots_follow_layout_and_share_axis_rows(qapp):
    template, preview = _data(7, bytes([0, 127, 254, 127]))

    def painted_rows(layout, *size):
        # Compare two renders with identical grid and caption. Antialiasing
        # can push a visible muted line below the saturated-ink cutoff.
        normal = _paint(layout, preview, *size)
        recolored = _paint(layout, preview, *size, colors={c.name: "red" for c in layout.channels})
        return _runs((normal != recolored).any(axis=(1, 2)))

    assert painted_rows(template) == 4
    assert painted_rows(template, 300, 168) == 7
    same_axis = replace(template, layout=TemplateLayout("subplot", (("0", "3"),)))
    assert painted_rows(same_axis, 300, 168) == 6
    overlay = replace(template, layout=TemplateLayout("overlay"))
    assert painted_rows(overlay, 300, 168) == 1


def test_color_assignment_reserves_current_curve_colors_first(qapp):
    palette = file_palette_colors(FILE_PALETTES[0])
    colors = preview_colors(["removed", "present", "added"], {"present": palette[0]})
    assert colors == {"removed": palette[1], "present": palette[0], "added": palette[2]}


def test_stored_preview_colors_match_save_dialog_until_overridden_by_canvas(qapp):
    palette = file_palette_colors(FILE_PALETTES[0])
    template, preview = _data(2)
    default, custom = palette[2], str(palette[3])
    preview = replace(preview, curves=(
        replace(preview.curves[0], color=(str(default), default.graphite_color, default.light_color)),
        replace(preview.curves[1], color=(custom, "", "")),
    ))
    initial = theme_id()
    try:
        for theme in ("graphite", "precision_light"):
            theme_runtime._activate(theme)
            live = {"0": default, "1": custom}
            colors = preview_colors(["0", "1"], preview=preview)
            assert [display_data_color(c) for c in colors.values()] == [
                display_data_color(c) for c in live.values()]
            np.testing.assert_array_equal(_paint(template, preview), _paint(template, preview, colors=live))
            changed = preview_colors(["0", "1", "2"], {"1": palette[0], "2": default}, preview)
            assert changed["1"] == palette[0] and changed["2"] == default
            assert changed["0"] not in (default, palette[0])
    finally:
        theme_runtime._activate(initial)


def test_live_widget_theme_switch_uses_saved_points(qtbot, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("painting must not resample")

    monkeypatch.setattr(sampling, "sample_curve", unexpected)
    widget = TemplateThumb()
    qtbot.addWidget(widget)
    widget.setFixedSize(300, 168)
    widget.set_preview(*_data())
    assert widget.focusPolicy() == Qt.NoFocus
    initial = theme_id()
    before = widget.grab().toImage()
    try:
        theme_runtime._activate("graphite" if initial == "precision_light" else "precision_light")
        assert widget.grab().toImage() != before
    finally:
        theme_runtime._activate(initial)
    assert widget.grab().toImage() == before


def test_legend_wraps_and_shows_unabridged_names(qtbot):
    legend = TemplateLegend()
    qtbot.addWidget(legend)
    names = ["MotorSpeed", "SteeringAngle", "RackForce", "YawRate", "Pitch", "Very_Long_Name_" * 12]
    legend.set_channels(names, missing={"RackForce"})
    assert legend.hasHeightForWidth()
    # At the three-row cap, both widths can saturate with a large UI font.
    wide = sum(legend.fontMetrics().horizontalAdvance(name) + 40 for name in names[:-1])
    assert legend.heightForWidth(80) > legend.heightForWidth(wide)
    assert names[-1] in legend.toolTip()
    assert legend.focusPolicy() == Qt.NoFocus
    painter = Mock()
    legend._layout(396, painter)
    drawn = [call.args[2] for call in painter.drawText.call_args_list]
    assert drawn[:-1] == names[:-1]
    assert drawn[-1] != names[-1]
