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


@pytest.mark.parametrize("height, auto, maximum", [
    (289, [2, 2, 2, 2], 2), (440, [3, 3, 3, 3], 4),
    (560, [4, 4, 4, 4], 6), (694, [4, 6, 5, 5], 7),
    (900, [4, 6, 7, 7], 10), (1040, [4, 6, 8, 8], 11),
])
def test_scroll_capacity_uses_available_height(height, auto, maximum):
    from mf4_analyzer.ui.pg_canvas.subplot_viewport import rows_per_screen

    available = height - 45
    assert [rows_per_screen(available, n, 85, "auto") for n in (4, 6, 8, 16)] == auto
    assert rows_per_screen(available, 16, 85, 12) == maximum
    assert rows_per_screen(available, 1, 85, 9) == 1
    assert rows_per_screen(available, 0, 85, "auto") == 0


def test_rows_round_half_up_hard_limit_and_empty():
    from mf4_analyzer.ui.pg_canvas.subplot_viewport import rows_per_screen

    assert [rows_per_screen(h, 10, 85, "auto") for h in (557, 558, 559)] == [4, 5, 5]
    assert [rows_per_screen(h, 8, 85, 8) for h in (679, 680, 681)] == [7, 8, 8]
    assert rows_per_screen(0, 1, 85, "auto") == 1
    assert rows_per_screen(1600, 20, 85, "auto") == 13


def test_preview_can_hide_rail_and_recover_both_position_and_choice(canvas, qapp):
    from PyQt5.QtTest import QSignalSpy

    canvas.plot_channels([row(str(i)) for i in range(6)], mode="subplot")
    view = canvas._subplot_viewport
    assert not view.bar.isVisible()
    view.set_rows_choice(2)
    view.bar.setValue(660)
    old = view.bar.value()
    changed = QSignalSpy(canvas.subplot_anchor_changed)
    settled = QSignalSpy(canvas.subplot_position_settled)
    view.preview_rows("auto")
    assert not view.bar.isVisible()
    view.preview_rows(1)
    assert len(canvas.subplot_cursor_keys()) == 1
    view.end_preview()
    qapp.processEvents()
    assert view.bar.isVisible() and view.bar.value() == old
    assert view.rows_choice == 2
    assert len(changed) == len(settled) == 0
    view.set_rows_choice(6)
    canvas.resize(858, 360)
    qapp.processEvents()
    assert view.bar.isVisible() and view.rows_choice == 6
    canvas.resize(858, 694)
    qapp.processEvents()
    assert not view.bar.isVisible() and view.rows_choice == 6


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


@pytest.mark.parametrize("choice, minimum", [("auto", 108), (7, 0)])
@pytest.mark.parametrize("large_font_title", [False, True])
def test_scroll_threshold_is_stable(canvas, qapp, choice, minimum, large_font_title, monkeypatch):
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
    view.set_rows_choice(choice)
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


def test_rows_cancel_preserves_exact_scroll_gap_across_multiple_previews(canvas):
    canvas.plot_channels([row(str(i)) for i in range(16)], mode="subplot")
    view = canvas._subplot_viewport
    gap = int(view._spans[1][1]) + 1
    assert gap < view._spans[2][0]
    view.bar.setValue(gap)
    view.preview_rows(2)
    view.preview_rows(1)
    view.end_preview()
    assert view.bar.value() == gap
    assert canvas._glw.sceneRect().top() == gap


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize("cached", [False, True])
def test_rows_commit_rechecks_ink_once_at_final_height(canvas, monkeypatch, preview, cached):
    from PyQt5.QtTest import QSignalSpy

    # Identical X and manual Y before/after. Only row height changes the
    # measured ink. Keep each curve well below the individual raster gate.
    t = np.linspace(0, 1, 301)
    y = np.sin(80 * np.pi * t) / canvas.devicePixelRatioF()
    rows = [("signal", True, t, y, "#1267da", "Nm", str(i)) for i in range(8)]
    canvas.plot_channels(rows, mode="subplot")
    for handle in canvas.axes_list:
        handle.set_ylim(-1, 1)
    if cached:
        canvas._flush_pending_refresh()
    quality = canvas._quality
    quality.try_enable_idle_quality()
    assert quality.aa_on
    assert quality._frame_native_ink_total() < 200_000
    view = canvas._subplot_viewport
    changed = QSignalSpy(canvas.visible_range_changed)
    decisions = []
    settle = quality.settle_after_discrete_render

    def record(self):
        decisions.append(quality._frame_native_ink_total())
        settle()

    monkeypatch.setattr(type(quality), "settle_after_discrete_render", record)
    if preview:
        view.preview_rows(1)
        view.end_preview()
        view.preview_rows(1)
        assert not decisions
    view.set_rows_choice(1)
    assert not quality.aa_on
    assert len(decisions) == 1 and decisions[0] > 300_000
    view.bar.setValue(100)
    assert len(decisions) == 1
    view.set_rows_choice("auto")
    assert len(decisions) == 2 and decisions[1] < 200_000
    quality.try_enable_idle_quality()
    assert quality.aa_on
    assert not changed


def test_rows_commit_measures_ink_after_auto_y_padding(canvas, qapp):
    canvas.plot_channels([row(str(i)) for i in range(8)], mode="subplot")
    qapp.processEvents()
    canvas._flush_pending_refresh()
    canvas._subplot_viewport.set_rows_choice(2)
    qapp.processEvents()
    for ck, _, (axis, line) in canvas._channel_lines.composite_items():
        measured = canvas._quality._line_ink_now(axis, line.plot_data_item)
        assert canvas._line_ink_state[ck][0] == pytest.approx(measured, rel=.005)


def test_rows_preview_does_not_commit_queued_zoom_at_temporary_height(canvas, qtbot):
    from PyQt5.QtTest import QSignalSpy

    canvas.plot_channels([row(str(i)) for i in range(8)], mode="subplot")
    view = canvas._subplot_viewport
    changed = QSignalSpy(canvas.visible_range_changed)
    canvas.axes_list[0].set_xlim(.2, 1.6)
    assert canvas._refresh_pending
    view.preview_rows(1)
    qtbot.waitUntil(lambda: not canvas._refresh_pending)
    assert len(changed) == 1
    view.end_preview()
    qtbot.waitUntil(lambda: not canvas.section_quality_pending())
    assert len(changed) == 1
    for ck, _, (axis, line) in canvas._channel_lines.composite_items():
        measured = canvas._quality._line_ink_now(axis, line.plot_data_item)
        assert canvas._line_ink_state[ck][0] == pytest.approx(measured, rel=.005)


def test_rows_preview_then_commit_another_option_at_original_height(canvas):
    canvas.plot_channels([row(str(i)) for i in range(8)], mode="subplot")
    view = canvas._subplot_viewport
    _, automatic, _ = view.rows_info()
    view.preview_rows(1)
    view.set_rows_choice(automatic)
    assert canvas.section_quality_pending()


def test_rows_dense_preview_skips_idle_placement_until_confirm(canvas, monkeypatch):
    from mf4_analyzer.ui.pg_canvas import annotations

    canvas.plot_channels([row(str(i)) for i in range(16)], mode="subplot")
    view = canvas._subplot_viewport
    canvas.restore_remarks([
        {"source": ["file", str(i)], "x": x, "y": np.sin(x * 20)}
        for i in range(16) for x in np.linspace(.2, 1.8, 6)
    ])
    marks = canvas._annotations.remarks
    assert len(marks) == 96
    placements = []
    monkeypatch.setattr(annotations, "settle_remarks", lambda _, marks: placements.append(len(marks)))
    monkeypatch.setattr(type(canvas._quality), "_idle_quality_locally_busy", lambda self: False)
    view.preview_rows(view.rows_info()[2])
    assert marks[0]["text"].compact
    assert not marks[-1]["text"].compact
    view.end_preview()
    assert all(not m["text"].compact for m in marks)
    view.preview_rows(2)
    canvas._annotations.settle_labels()
    view.preview_rows(1)
    canvas._annotations.settle_labels()
    assert not placements
    view.set_rows_choice(1)
    assert placements == [96]


def test_split_placement_only_measures_marks_in_its_own_row(canvas, monkeypatch):
    from mf4_analyzer.ui.pg_canvas.remark_scene import scene_geometry
    from mf4_analyzer.ui.pg_canvas.remarks import RemarkArtist

    canvas.plot_channels([row(str(i)) for i in range(4)], mode="subplot")
    canvas.restore_remarks([
        {"source": ["file", str(i)], "x": x, "y": np.sin(x * 20)}
        for i in range(4) for x in (.2, .8)
    ])
    first, adjacent, *others = canvas._annotations.remarks
    for mark in others:
        monkeypatch.setattr(mark["text"], "sceneBoundingRect",
                            lambda: pytest.fail("measured another subplot's text"))
    _, _, obstacles = scene_geometry(canvas, first["vb"], RemarkArtist.anchor(first), exclude=first)
    assert adjacent["text"].sceneBoundingRect().getCoords() in obstacles


def _first_row_mark(canvas, qapp):
    canvas.plot_channels([row(str(i)) for i in range(16)], mode="subplot")
    canvas.restore_remarks([{"source": ["file", "0"], "x": .24, "y": np.sin(4.8)}])
    qapp.processEvents()
    return canvas._annotations.remarks[0]


def test_zoomed_out_of_row_mark_cannot_offer_delete_in_another_row(canvas, qapp):
    from PyQt5.QtCore import QPointF

    mark = _first_row_mark(canvas, qapp)
    text, vb = mark["text"], mark["vb"]
    text.setPos(vb.mapSceneToView(vb.sceneBoundingRect().center() + QPointF(0, 130)))
    qapp.processEvents()
    center = text.sceneBoundingRect().center()
    assert canvas.axes_list[1].view_box.sceneBoundingRect().contains(center)
    assert text not in canvas._glw.scene().items(center)
    assert not canvas._curve_hover._label_at(canvas._glw.mapFromScene(center))
    assert not canvas._curve_hover.isVisible()


def test_rail_highlights_row_if_zoom_clips_mark_into_next_plot(canvas, qapp, qtbot):
    from PyQt5.QtCore import Qt

    mark = _first_row_mark(canvas, qapp)
    view = canvas._subplot_viewport
    mark["vb"].setYRange(-.5, .5, padding=0)
    qapp.processEvents()
    point, _ = view.bar.remark_points()[0]
    qtbot.mouseClick(view.bar, Qt.LeftButton, pos=point)
    assert view._outline.isVisible()
    assert view._outline._ring is None
    assert mark["vb"].sceneBoundingRect().contains(
        canvas._glw.mapToScene(view._outline.geometry().center()))


@pytest.mark.parametrize("keyboard", [True, False])
def test_scrolled_out_label_loses_delete_focus(canvas, qapp, qtbot, keyboard):
    from PyQt5.QtCore import Qt

    label = _first_row_mark(canvas, qapp)["text"]
    canvas.activateWindow()
    view = canvas._glw
    view.setFocus()
    qapp.processEvents()
    if keyboard:
        label.setFocus(Qt.TabFocusReason)
    else:
        pos = view.mapFromScene(label.sceneBoundingRect().center())
        qtbot.mouseClick(view.viewport(), Qt.LeftButton, pos=pos)
    assert label.hasFocus()
    canvas.set_cursor_visible(True)
    bar = canvas._subplot_viewport.bar
    bar.setValue(bar.maximum())
    qtbot.keyClick(view, Qt.Key_Delete)
    assert canvas.remark_count() == 1
    assert not label.hasFocus()


def test_live_resize_repaints_new_size_then_resumes_scene_updates(
        canvas, qapp, monkeypatch):
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas import canvas as host
    from mf4_analyzer.ui_kit import native_window
    import pyqtgraph as pg

    canvas.plot_channels([row(str(i)) for i in range(7)], mode="subplot")
    view = canvas._glw
    series = canvas._channel_lines["0"][1].plot_data_item
    curve = series.curve
    platform = SimpleNamespace(platform="darwin")
    monkeypatch.setattr(host, "sys", platform)
    monkeypatch.setattr(native_window, "in_live_resize", lambda widget: True)
    canvas.resize(858, 700)
    assert view.viewportUpdateMode() == view.MinimalViewportUpdate
    platform.platform = "win32"
    for _ in range(3):
        qapp.processEvents()

    paints = []
    paint = type(curve).paint

    def record(self, *args):
        if self is curve:
            paints.append((canvas.height(), self.opts["pen"].color().name()))
        return paint(self, *args)

    monkeypatch.setattr(type(curve), "paint", record)
    canvas.resize(858, 720)
    assert view.viewportUpdateMode() == view.NoViewportUpdate
    series.setPen(pg.mkPen("#fc4421", width=1.5))
    for _ in range(4):
        qapp.processEvents()
    assert view.viewportUpdateMode() == view.MinimalViewportUpdate
    assert paints and paints[-1] == (720, "#fc4421")

    # New data and style changes without a further resize must reach the view.
    series.setData(np.linspace(0., 2., 5), np.linspace(-1., 1., 5))
    series.setPen(pg.mkPen("#0099cc", width=1.5))
    for _ in range(4):
        qapp.processEvents()
    assert paints[-1] == (720, "#0099cc")
    canvas._on_resize_settled()
    assert canvas._resize_settle_timer.isActive()
    monkeypatch.setattr(native_window, "in_live_resize", lambda widget: False)
    canvas._on_resize_settled()
    assert not canvas._resize_settle_timer.isActive()
    assert canvas._quality.timer.interval() == 150
    canvas.resize(858, 740)
    assert view.viewportUpdateMode() == view.MinimalViewportUpdate


def test_live_resize_does_not_override_another_viewport_policy(canvas, qapp):
    view = canvas._glw
    view.setViewportUpdateMode(view.FullViewportUpdate)
    view.coalesce_resize_paint()
    qapp.processEvents()
    assert view.viewportUpdateMode() == view.FullViewportUpdate


@pytest.mark.parametrize("choice", ["auto", 5])
def test_windows_height_drag_keeps_rows_and_scroll_until_settle(
        canvas, qapp, monkeypatch, choice):
    from types import SimpleNamespace
    from mf4_analyzer.ui.pg_canvas import canvas as host
    from mf4_analyzer.ui.pg_canvas import subplot_viewport
    from mf4_analyzer.ui_kit import native_window

    canvas.plot_channels([row(str(i)) for i in range(7)], mode="subplot")
    view = canvas._subplot_viewport
    view.set_rows_choice(choice)
    canvas.resize(858, 680)
    qapp.processEvents()
    view.bar.setValue(176)
    before = view.bar.value(), view.bar.maximum()
    assert before[0] == 176
    live = True
    monkeypatch.setattr(host, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(subplot_viewport, "sys", host.sys)
    monkeypatch.setattr(native_window, "in_live_resize", lambda widget: live)
    for h in (655, 620, 580, 548, 514, 490, 510, 545, 567, 620, 680):
        canvas.resize(858, h)
        qapp.processEvents()
        assert view.bar.pageStep() / view.row_height == pytest.approx(5)
        assert view.bar.value() == round(before[0] * view.bar.maximum() / before[1])
        assert canvas._glw.sceneRect().top() == view.bar.value()
    assert view.bar.value() == before[0]

    canvas.resize(858, 560)
    qapp.processEvents()
    canvas._on_resize_settled()
    assert view.bar.pageStep() / view.row_height == pytest.approx(5)
    live = False
    canvas._on_resize_settled()
    expected = 4 if choice == "auto" else 5
    assert view.bar.pageStep() / view.row_height == pytest.approx(expected)
    assert view.rows_choice == choice
