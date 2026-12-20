"""Geometry and stable identity at the time subplot viewport boundary."""

from math import ceil
import numpy as np
import pytest

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas._shared import _view_state_channel_key as key


def row(name, source="file", visible=True, **meta):
    t = np.linspace(0, 2, 301)
    return name, visible, t, np.sin(t * 20), "#1267da", "Nm", source, meta


@pytest.fixture
def canvas(qtbot, qapp):
    chart = TimeDomainCanvasPG()
    qtbot.addWidget(chart)
    chart.resize(858, 694)
    chart.show()
    qapp.processEvents()
    chart._subplot_viewport.enabled = True
    return chart


def test_sparse_identity_groups_companions_and_placeholder(canvas):
    rows = [row("2"), row("8", axis_group="a"), row("19", axis_group="a"),
            row("ignored", visible=False), row("45", visible=False),
            row("45-filter", companion_of="45"), row("2", "fileB"),
            row("missing", "fileC", placeholder=True)]
    canvas.plot_channels(rows, mode="subplot")
    view = canvas._subplot_viewport
    assert [r.keys for r in view.rows] == [
        (key("file", "2"),), (key("file", "8"), key("file", "19")),
        (key("file", "45-filter"),), (key("fileB", "2"),), (),
    ]
    assert view.rows[-1].identity != view.rows[-2].identity
    assert canvas.subplot_cursor_keys() is None
    canvas.plot_channels([row("only", "record", axis_group="window-0-axis-7")],
                         mode="subplot")
    assert view.rows[0].keys == (key("record", "only"),)
    canvas.plot_channels([], mode="subplot")
    assert not view.rows


def test_retained_visibility_and_rebuild_use_identical_row_table(canvas):
    rows = [row(str(i)) for i in (2, 8, 19, 45)]
    canvas.plot_channels(rows, mode="subplot")
    subset = [rows[0], rows[2]]
    assert canvas.try_apply_selection_delta(subset, mode="subplot")["applied"]
    view = canvas._subplot_viewport
    retained = view.rows
    assert [r.keys for r in retained] == [(key("file", "2"),), (key("file", "19"),)]
    canvas.plot_channels(subset, mode="subplot")
    assert view.rows == retained
    canvas.plot_channels(subset, mode="overlay")
    assert not view.rows


def test_anchor_tracks_survivors_across_merge_split_and_deletion(canvas):
    from mf4_analyzer.ui.pg_canvas.subplot_viewport import RowAnchor

    rows = [row(str(i)) for i in (2, 8, 19, 45)]
    view = canvas._subplot_viewport
    canvas.plot_channels(rows, mode="subplot")
    anchor = RowAnchor(view.rows, 1, .25)
    canvas.plot_channels([rows[3], row("8", axis_group=1),
                          row("19", axis_group=1), rows[0]], mode="subplot")
    assert anchor.resolve(view.rows) == (1, .25)
    merged = RowAnchor(view.rows, 1, .5)
    canvas.plot_channels([rows[2], rows[0], rows[1]], mode="subplot")
    assert merged.resolve(view.rows) == (2, .5)
    canvas.plot_channels([rows[3], rows[0], rows[2]], mode="subplot")
    assert anchor.resolve(view.rows) == (2, 0)
    canvas.plot_channels([rows[0]], mode="subplot")
    assert anchor.resolve(view.rows) == (0, 0)
    canvas.clear()
    assert anchor.resolve(view.rows) == (0, 0)


@pytest.mark.parametrize("setting, enabled", [(None, True), ("0", False), ("1", True)])
def test_automatic_scroll_and_process_override(monkeypatch, qtbot, setting, enabled):
    monkeypatch.delenv("TRACELAB_TIME_SCROLL", raising=False)
    if setting is not None:
        monkeypatch.setenv("TRACELAB_TIME_SCROLL", setting)
    chart = TimeDomainCanvasPG()
    qtbot.addWidget(chart)
    chart.resize(850, 530)
    chart.show()
    chart.plot_channels([row(str(i)) for i in range(14)], mode="subplot")
    assert chart._subplot_viewport.bar.isVisible() is enabled
    assert (chart.subplot_cursor_keys() is not None) is enabled


def test_scroll_only_translates_view_and_releases_axis_height(canvas, qapp):
    from PyQt5.QtCore import QPointF

    rows = [row(str(i)) for i in range(52)]
    canvas.plot_channels(rows[:5], mode="subplot")
    view = canvas._subplot_viewport
    assert not view.bar.isVisible()
    original_width = canvas.axes_list[0].view_box.width()
    canvas.plot_channels(rows, mode="subplot")

    def check():
        assert view.bar.isVisible()
        axes = [h.view_box for h in canvas.axes_list]
        assert 0 < original_width - axes[0].width() <= 14.01
        heights = [vb.height() for vb in axes]
        assert min(heights) > 75 and max(heights) - min(heights) <= 1
        xs = [vb.mapViewToScene(QPointF(1, 0)).x() for vb in axes]
        assert max(xs) - min(xs) <= 1
        assert len(canvas.subplot_cursor_keys()) == 5
        assert view.bar.maximum() > 0
        assert view.bar.geometry().left() >= axes[0].sceneBoundingRect().right()

    check()
    qapp.processEvents()
    check()
    before = [(h.view_box, h.get_xlim(), h.get_ylim()) for h in canvas.axes_list]
    strip = canvas.subplot_axis_rect()
    assert strip.height() > 20
    assert canvas.subplot_cursor_host_rect().bottom() < strip.top()
    for pos in [view.bar.maximum() // 2, view.bar.maximum(), 0]:
        view.bar.setValue(pos)
        qapp.processEvents()
        assert canvas.subplot_axis_rect() == strip
        assert before == [(h.view_box, h.get_xlim(), h.get_ylim()) for h in canvas.axes_list]
        assert canvas._glw.sceneRect().top() == pos
        if pos == view.bar.maximum():
            assert canvas.subplot_cursor_keys()[-1] == key("file", "51")
    for n in (5, 1, 0):
        canvas.plot_channels(rows[:n], mode="subplot")
        assert not view.bar.isVisible()
        assert canvas.subplot_axis_rect() is None
        assert canvas.subplot_cursor_keys() is None
        if n:
            assert canvas.axes_list[-1].plot_item.getAxis("bottom").height() > 20


def test_scroll_preserves_anchor_on_delta_full_reorder_and_resize(canvas, qapp):
    rows = [row(str(i)) for i in range(22)]
    canvas.plot_channels(rows, mode="subplot")
    v = canvas._subplot_viewport
    v.bar.setValue(round(v.row_height * 9.25))
    assert canvas.subplot_cursor_keys()[0] == key("file", "9")
    assert canvas.try_apply_selection_delta(rows[1:], mode="subplot")["applied"]
    assert canvas.subplot_cursor_keys()[0] == key("file", "9")
    canvas.plot_channels(rows[5:]+rows[:5], mode="subplot")
    assert canvas.subplot_cursor_keys()[0] == key("file", "9")
    canvas.resize(780, 524)
    qapp.processEvents()
    assert canvas.subplot_cursor_keys()[0] == key("file", "9")
    canvas.clear()
    assert v.bar.value() == 0
    assert not v.bar.isVisible()


def test_painted_fixed_band_tracks_native_title_and_never_repaints_hidden_row(canvas):
    canvas.plot_channels([row(str(i)) for i in range(52)], mode="subplot",
                         xlabel="Travel (mm)")
    view = canvas._subplot_viewport
    y = canvas.subplot_axis_rect().top()
    baseline = None
    for position in (0, view.bar.maximum() // 2, view.bar.maximum()):
        view.bar.setValue(position)
        image = canvas.grab().toImage()
        dpr = image.devicePixelRatio()
        # Ignore the wave/axis seam. The actual tick and title pixels are
        # identical even if the last physical row is thousands of px away.
        strip = image.copy(0, round((y+2)*dpr), image.width(), round(38*dpr))
        if baseline is None:
            baseline = strip
        else:
            assert strip == baseline
        for lo, hi in [(2, 18), (20, 38)]:
            assert any(strip.pixelColor(x, y).lightness() < 210
                       for y in range(round(lo*dpr), round(hi*dpr))
                       for x in range(strip.width()))
        if position in (0, view.bar.maximum()):
            borders = [sum(image.pixelColor(x, y0).lightness() < 245
                           for x in range(round(90*dpr), round(790*dpr)))
                       for y0 in range(round((y-5)*dpr), round((y+2)*dpr))]
            assert 1 <= sum(n > 620*dpr for n in borders) <= ceil(dpr)


@pytest.mark.parametrize("shared", [False, True], ids=["plain", "shared"])
def test_badge_elision_notifies_scene_with_old_bounds(canvas, monkeypatch, shared):
    rows = [row("[source] signal amplitude", axis_group=1), row("reference")]
    if shared:
        rows.insert(1, row("another long signal", axis_group=1))
    canvas.plot_channels(rows, mode="subplot")
    badge = canvas._inside_label_items[0]
    box = canvas.axes_list[0].view_box
    assert badge.scene() is box.scene()
    old_bounds = badge.boundingRect()
    box.resize(110, box.height())
    assert old_bounds.width() > box.width()

    prepared = []
    prepare = badge.prepareGeometryChange

    def record_bounds():
        prepared.append(badge.boundingRect())
        prepare()

    monkeypatch.setattr(badge, "prepareGeometryChange", record_bounds)
    setter = "setHtml" if shared else "setPlainText"
    write = getattr(badge.textItem, setter)

    def checked_write(text):
        # Fail before the child can invalidate its parent's scene index.
        assert prepared == [old_bounds]
        write(text)

    monkeypatch.setattr(badge.textItem, setter, checked_write)
    canvas._fit_subplot_badges()
    assert badge.boundingRect().width() < old_bounds.width()
    assert "signal amplitude" in badge.toolTip()


def test_hidden_first_show_title_resize_and_long_group_legends(qapp, qtbot):
    chart = TimeDomainCanvasPG()
    qtbot.addWidget(chart)
    chart._subplot_viewport.enabled = True
    data = [row("signal" * 20 + str(i), axis_group=7) for i in range(8)]
    data.extend(row(str(i)) for i in range(14))
    chart.plot_channels(data, mode="subplot")
    chart.resize(584, 522)
    chart.show()
    chart.axes_list[1].set_title("Reference")
    qapp.processEvents()
    view = chart._subplot_viewport
    assert view.bar.isVisible()
    assert view.bar.value() == 0
    for i, handle in enumerate(chart.axes_list):
        rect = handle.view_box.sceneBoundingRect()
        assert view._spans[i] == pytest.approx((rect.top(), rect.bottom()), abs=1)
        assert rect.height() == pytest.approx(chart.axes_list[0].view_box.height(), abs=1)
    badge = chart._inside_label_items[0]
    assert chart.axes_list[0].view_box.sceneBoundingRect().contains(badge.sceneBoundingRect())
    assert 'signal' * 20 + '7' in badge.toolTip()


@pytest.mark.parametrize("minimum", [108, 124, 144])
@pytest.mark.parametrize("height", [440, 694, 1040])
def test_scroll_capacity_uses_available_height(canvas, qapp, height, minimum):
    canvas.resize(858, height)
    canvas.plot_channels([row("probe")], mode="subplot")
    canvas._subplot_viewport.set_minimum_row_height(minimum)
    band = ceil(canvas.axes_list[-1].plot_item.getAxis("bottom").height()) + 3
    expected = (height - band) // minimum
    for count in (expected, expected + 1):
        canvas.plot_channels([row(str(i)) for i in range(count)], mode="subplot")
        qapp.processEvents()
        view = canvas._subplot_viewport
        assert view.bar.isVisible() == (count > expected)
        if count > expected:
            assert len(canvas.subplot_cursor_keys()) == expected


def test_duplicate_device_range_signals_only_settle_once(canvas, qapp, monkeypatch):
    canvas.plot_channels([row(str(i)) for i in range(14)], mode="subplot")
    view = canvas._subplot_viewport
    view.bar.setValue(250)
    settles = []
    settle = canvas._settle_layout

    def record():
        settles.append(canvas._glw.viewport().size())
        settle()

    monkeypatch.setattr(canvas, "_settle_layout", record)
    canvas.resize(780, 560)
    qapp.processEvents()
    assert len(settles) == 1
    assert canvas._glw.sceneRect().top() == view.bar.value() > 0


@pytest.mark.parametrize("minimum", [108, 124, 144])
@pytest.mark.parametrize("large_font_title", [False, True])
def test_scroll_threshold_is_stable(canvas, qapp, minimum, large_font_title, monkeypatch):
    from PyQt5.QtGui import QFont, QFontMetricsF
    from mf4_analyzer.ui.pg_canvas.fonts import _pg_chart_font
    from mf4_analyzer.ui.pg_canvas import subplot_viewport

    canvas.plot_channels([row(str(i)) for i in range(7)], mode="subplot")
    view = canvas._subplot_viewport
    band = ceil(canvas.axes_list[-1].plot_item.getAxis("bottom").height()) + 3
    font = QFont(_pg_chart_font())
    title = 0
    if large_font_title:
        font.setPixelSize(36)
        monkeypatch.setattr(subplot_viewport, "_pg_chart_font", lambda: font)
        canvas.axes_list[0].set_title("Reference")
        title = canvas.axes_list[0].plot_item.titleLabel.height()
        assert title > 0
    view.set_minimum_row_height(minimum)
    threshold = band + 7 * max(minimum, ceil(4 * QFontMetricsF(font).height() + 12)) + ceil(title)
    for offset in (-1, 0, 1, -1):
        h = threshold + offset
        canvas.resize(858, h)
        qapp.processEvents()
        assert view.bar.isVisible() == (offset < 0)
        assert canvas._glw.ci.geometry().width() == 858 - (14 if offset < 0 else 0)


def test_drop_into_fixed_axis_uses_real_viewport(qapp, qtbot, loaded_csv):
    from tests.ui.test_time_channel_drop import _channel_mime, _drop_on
    from tests.ui.test_view_switch_integration import _fid, _make_loaded_window, _set_checked

    window = _make_loaded_window(qtbot, qapp, loaded_csv)
    _set_checked(window, "torque")
    window.plot_time()
    chart = window.canvas_time
    chart._subplot_viewport.enabled = True
    chart.plot_channels([row(str(i)) for i in range(18)], mode="subplot")
    bar = chart._subplot_viewport.bar
    assert bar.maximum() > 0
    bar.setValue(bar.maximum() // 2)
    rect = window.chart_stack.xaxis_drop_rect(chart)
    assert rect == chart.subplot_axis_rect()
    mime = _channel_mime(_fid(window), "speed")
    _, drop = _drop_on(qapp, chart._glw.viewport(), mime, rect.center())
    assert drop.isAccepted()
    assert window._custom_xaxis_spec.channel == "speed"


def test_locate_uses_real_sources_and_visible_group_members(canvas, qapp):
    from PyQt5.QtGui import QImage

    def signal(fid, channel, **meta):
        ref = dict(kind="channel", fid=fid, channel=channel)
        return row(f"[same] {channel}", fid, appearance_ref=ref, **meta)

    data = [signal("a", "torque"), signal("a", "angle", axis_group=7),
            signal("b", "torque", axis_group=7), signal("b", "hidden", visible=False)]
    canvas.plot_channels(data, mode="subplot")
    qapp.processEvents()
    view = canvas._subplot_viewport
    screen = canvas.grab().toImage()
    base = canvas.grab_pixmap().toImage().convertToFormat(QImage.Format_RGB32)
    assert not canvas.locate_waveform("b", "hidden")
    assert not canvas.locate_waveform("b", "angle")
    assert canvas.locate_waveform("a", "torque")
    first = view._outline.geometry()
    assert canvas.grab().toImage().copy(first) != screen.copy(first)
    # The graphics widget and its outer canvas use different QImage formats.
    assert canvas.grab_pixmap().toImage().convertToFormat(QImage.Format_RGB32) == base
    assert canvas.locate_waveform("b", "torque")
    second = view._outline.geometry()
    assert first.bottom() < second.top()
    assert canvas.locate_waveform("a", "angle")
    assert view._outline.geometry() == second
    canvas.clear()
    assert not view._outline.isVisible()


def test_locate_when_only_filtered_companion_is_visible(canvas):
    canvas.plot_channels([
        row("speed", visible=False, appearance_ref=dict(kind="channel", fid="file", channel="speed")),
        row("filtered", companion_of="speed",
            appearance_ref=dict(kind="companion", fid="file", channel="speed")),
    ], mode="subplot")
    assert canvas.locate_waveform("file", "speed")
    assert not canvas.locate_waveform("file", "filtered")


def test_locate_partial_row_centers_and_manual_scroll_clears_outline(canvas):
    rows = [row(str(i), appearance_ref=dict(kind="channel", fid="file", channel=str(i)))
            for i in range(18)]
    canvas.plot_channels(rows, mode="subplot")
    view = canvas._subplot_viewport
    view.bar.setValue(round(view.row_height * 6.6))
    assert canvas.locate_waveform("file", "6")
    assert abs(view._outline.geometry().center().y() - view.bar.height() / 2) <= 2
    view.bar.setValue(view.bar.value() + 10)
    assert not view._outline.isVisible()
