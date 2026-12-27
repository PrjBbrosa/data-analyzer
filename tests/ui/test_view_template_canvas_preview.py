"""The template thumbnail is a read-only projection of the rendered time canvas."""
from unittest.mock import patch

import numpy as np
import pytest

from mf4_analyzer._palette import FILE_PALETTES
from mf4_analyzer.ui.data_color import file_palette_colors, remember_stored_color
from mf4_analyzer.ui.pg_canvas.template_preview import capture_preview, capture_save_previews
from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG
from mf4_analyzer.ui.time_curve_bindings import native_plot_rows
from mf4_analyzer.ui.time_xaxis import CHANNEL_MODE, EXACT_SOURCE, CursorXAxisContext, CustomXAxisSpec
from mf4_analyzer.ui.view_state import ViewState
from mf4_analyzer.ui.view_template import KeepFlags, TemplateChannel, TemplateXAxis, ViewTemplate
from mf4_analyzer.ui.view_template_preview import decode, encode


class Source:
    def get_prefixed_channel(self, name):
        return f"[run] {name}"


@pytest.fixture
def canvas(qtbot):
    widget = TimeDomainCanvasPG()
    qtbot.addWidget(widget)
    widget.resize(800, 600)
    widget.show()
    return widget


def _row(name, samples, *, fid="a", color="#1769e0", visible=True, x=None, **meta):
    if x is None:
        x = np.arange(len(samples), dtype=float)
    return (Source().get_prefixed_channel(name), visible, x, np.asarray(samples, float),
            color, "Nm", fid, meta)


def _template(*names):
    return ViewTemplate("tpl", "试验", tuple(TemplateChannel(n) for n in names), x=TemplateXAxis())


def _points(preview):
    return {c.name: np.frombuffer(c.points, np.uint8).reshape((-1, 2)) for c in preview.curves}


@pytest.mark.parametrize("mode", ["subplot", "overlay"])
def test_composite_first_visible_source_and_whole_recording_are_read_only(canvas, mode):
    files = {"a": Source(), "b": Source()}
    state = ViewState("A", "red", list(files), [("b", "T"), ("a", "T"), ("a", "Z")])
    template = _template("Z", "T")
    values = np.arange(2000.)
    canvas.plot_channels([
        _row("T", values), _row("T", -values, fid="b"), _row("Z", values, visible=False),
    ], mode=mode, x_axis_context=CursorXAxisContext(identity=("bound-time",)))
    canvas.restore_visible_xlim((200., 500.))
    handle, line = tuple(canvas._channel_view_state_lines.values())[1]
    remember_stored_color(line.plot_data_item, "#138328")

    def snapshot():
        return (handle.get_xlim(), handle.get_ylim(), tuple(canvas._line_ink_state.composite_items()),
                tuple(canvas._last_range_key.items()), tuple(canvas._curve_path_cache),
                canvas._quality.timer.isActive(), canvas._quality.discrete_timer.isActive())

    before = snapshot()
    with patch.object(canvas, "_refresh_visible_data") as refresh:
        preview, colors = capture_preview(canvas, state, template, files)
        refresh.assert_not_called()
    assert before == snapshot()
    assert colors == {"T": "#138328"}
    assert preview.x == ("time", "")
    assert [c.name for c in preview.curves] == ["T"]
    np.testing.assert_array_equal(_points(preview)["T"][[0, -1]], [[0, 254], [254, 0]])
    line.plot_data_item.hide()
    fallback, colors = capture_preview(canvas, state, template, files)
    assert colors == {"T": "#1769e0"}
    np.testing.assert_array_equal(_points(fallback)["T"][[0, -1]], [[0, 0], [254, 254]])


def test_save_previews_remember_palette_slots_and_distinguish_user_overrides(canvas):
    files = {"a": Source()}
    state = ViewState("A", "red", list(files), [("a", "T"), ("a", "Z")])
    color = file_palette_colors(FILE_PALETTES[0])[2]
    canvas.plot_channels([_row("T", [0, 1, 0], color=color), _row("Z", [1, 0, 1])],
                         x_axis_context=CursorXAxisContext())
    _, line = tuple(canvas._channel_view_state_lines.values())[1]
    remember_stored_color(line.plot_data_item, str(color))
    normal, ranged, _ = capture_save_previews(canvas, state, _template("T", "Z"), files)
    for preview in (normal, ranged):
        default, custom = decode(encode(preview)).curves
        assert default.color == (color, color.graphite_color, color.light_color)
        assert custom.color == (str(color), "", "")


def test_shared_axis_scaling_and_live_range_do_not_reuse_the_camera_x(canvas):
    files = {"a": Source()}
    state = ViewState("A", "red", list(files), [("a", "T"), ("a", "Z")])
    template = ViewTemplate("tpl", "共轴", (
        TemplateChannel("Z", y=(0., 20.)), TemplateChannel("T", y=(0., 20.)),
    ), keep=KeepFlags(y=True), x=TemplateXAxis())
    canvas.plot_channels([
        _row("T", [0, 4, 0], axis_group="g"),
        _row("Z", [0, 1, 0], x=np.arange(1., 4.), axis_group="g"),
    ], mode="overlay", x_axis_context=CursorXAxisContext())
    handle, = canvas.axes_list
    handle.set_ylim(0., 8.)
    normal, ranged, _ = capture_save_previews(canvas, state, template, files)
    assert [c.name for c in normal.curves] == ["Z", "T"]
    assert _points(normal)["Z"][:, 1].max() == pytest.approx(64, abs=1)
    assert _points(normal)["T"][:, 1].max() == 254
    assert _points(normal)["T"][:, 0].max() == pytest.approx(169, abs=1)
    assert _points(normal)["Z"][:, 0].min() == pytest.approx(85, abs=1)
    assert _points(ranged)["T"][:, 1].max() == pytest.approx(127, abs=1)
    assert _points(ranged)["Z"][:, 1].max() == pytest.approx(32, abs=1)
    assert capture_preview(canvas, state, template, files)[0] == ranged
    normal, ranged, _ = capture_save_previews(canvas, state, _template("Z"), files)
    assert normal is ranged
    assert _points(normal)["Z"][:, 1].max() == pytest.approx(64, abs=1)


def test_only_visible_filtered_curve_even_after_unplotted_parameter_edit(canvas):
    files = {"a": Source()}
    state = ViewState("A", "red", list(files), [("a", "T")])
    state.time_filter.update(enabled=True, show_original=False)
    state.time_filter["spec"]["cutoff"] = 42
    canvas.plot_channels([
        _row("T", [0, 2, 4], visible=False),
        _row("T (LP 10Hz)", [4, 2, 0], color="#da583e", companion_of="[run] T"),
    ], x_axis_context=CursorXAxisContext())
    preview, colors = capture_preview(canvas, state, _template("T"), files)
    assert colors == {"T": "#da583e"}
    assert _points(preview)["T"][0, 1] == 254
    canvas.set_original_lines_visible(True)
    preview, colors = capture_preview(canvas, state, _template("T"), files)
    assert colors == {"T": "#1769e0"}
    assert _points(preview)["T"][0, 1] == 0


def test_aliases_keep_primary_names_but_require_exact_drawn_x_identity(canvas):
    files = {"a": Source()}
    state = ViewState("A", "red", list(files), [("a", "Trq")])
    axis = CustomXAxisSpec(CHANNEL_MODE, EXACT_SOURCE, "RPM", "a", "新标题")
    state.axis_opts["x_axis"] = axis.to_axis_opts()
    template = ViewTemplate("tpl", "试验", (TemplateChannel("Torque", also=("Trq",)),),
                            x=TemplateXAxis(CHANNEL_MODE, "Speed", ("RPM",)))
    angles = np.linspace(0, 2 * np.pi, 600)
    canvas.plot_channels([_row("Trq", np.sin(angles), x=np.cos(angles))],
                         x_axis_context=CursorXAxisContext(CHANNEL_MODE, ("a", "RPM"), "旧标题"))
    preview, colors = capture_preview(canvas, state, template, files)
    assert preview.x == (CHANNEL_MODE, "Speed")
    assert colors == {"Torque": "#1769e0"}
    points = _points(preview)["Torque"]
    assert np.ptp(points, axis=0).min() >= 250
    with patch("mf4_analyzer.ui.pg_canvas.template_preview.sample_curve") as sample:
        assert capture_preview(canvas, state, template, files, minimum=1)[0] is None
        sample.assert_not_called()
    for ctx in (None, CursorXAxisContext(), CursorXAxisContext("mixed"), CursorXAxisContext("physical"),
                CursorXAxisContext(CHANNEL_MODE, (None, "RPM")),
                CursorXAxisContext(CHANNEL_MODE, ("a", "Other"))):
        canvas.set_cursor_x_axis_context(ctx)
        assert capture_preview(canvas, state, template, files)[0] is None


def test_native_preview_respects_display_breaks_and_source_closure(canvas):
    from tests.ui.test_pg_timedomain_canvas import _sp_native_fd

    fd = _sp_native_fd({"T": (np.arange(5.), [0, 1, 100, 3, 4], np.array([0, 0, 1, 0, 0], bool))})
    state = ViewState("A", "red", ["a"], [("a", "T")])
    try:
        canvas.plot_channels(native_plot_rows(fd, ["T"], fid="a"), x_axis_context=CursorXAxisContext())
        preview, _ = capture_preview(canvas, state, _template("T"), {"a": fd})
        points = _points(preview)["T"]
        assert np.any(np.all(points == 255, axis=1))
        assert points[-1, 1] == 254
    finally:
        fd.close_source()
    assert capture_preview(canvas, state, _template("T"), {"a": fd})[0] is None


@pytest.mark.parametrize("loop", [False, True])
def test_preview_survives_cleared_order_flags(canvas, loop):
    """Opening or closing a file drops these flags while the curves stay drawn."""
    files, state = {"a": Source()}, ViewState("A", "red", ["a"], [("a", "T")])
    # Long enough that treating a time curve as a loop would lose the spike.
    x = np.arange(200_001, dtype=float)
    values = np.zeros_like(x)
    values[70_001] = 1.
    if loop:
        angles = np.linspace(0, 2 * np.pi, 600)
        x, values = np.cos(angles), np.sin(angles)
    canvas.plot_channels([_row("T", values, x=x)], x_axis_context=CursorXAxisContext())
    expected = capture_preview(canvas, state, _template("T"), files)
    canvas.invalidate_monotonicity_cache()
    assert capture_preview(canvas, state, _template("T"), files) == expected
    assert np.ptp(_points(expected[0])["T"][:, 1]) == 254
    assert not len(canvas._channel_is_monotonic)


def test_first_twelve_drawable_names_in_template_order(canvas):
    names = [f"T{i}" for i in range(14)]
    files = {"a": Source(), "b": Source()}
    keys = [("b", "T0"), *(("a", name) for name in reversed(names))]
    state = ViewState("A", "red", list(files), keys)
    rows = [_row("T0", [np.nan] * 3, fid="b", color="#da583e")]
    rows.extend(_row(name, [1, 3, 8], axis_group="g") for name in names)
    canvas.plot_channels(rows, mode="overlay", x_axis_context=CursorXAxisContext())
    preview, colors = capture_preview(canvas, state, _template(*names), files)
    assert [curve.name for curve in preview.curves] == names[:12]
    assert colors["T0"] == "#1769e0"
    assert set(colors) == set(names)
