"""Strip, 开始/结束 and the chart or compute range agree on every page."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import QEvent, Qt

from mf4_analyzer.ui.main_window import MainWindow
from tests.ui.test_time_overview_strip import mouse, press_and_drag, press_escape, wheel
from tests.ui.test_time_range_analysis_segment import (
    ANALYSIS_SECTIONS,
    _enter_section,
    _forbid_confirm,
    _ready_analysis_section,
    _spy_analysis_compute,
)


def add_file(win, name, *, seconds=120.0, n=12001, columns=("torque", "angle"), start=0.0):
    time = start + np.linspace(0.0, seconds, n)
    frame = pd.DataFrame({c: np.sin(time * (i + 1)) for i, c in enumerate(columns)})
    before = set(win.files)
    fd = win._register_file_data(f"{name}.csv", frame, list(columns), {}, fs=(n - 1) / seconds)
    fd.time_array = time
    return next(fid for fid in win.files if fid not in before)


@pytest.fixture
def time_page(qtbot, qapp):
    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1300, 820)
    win.show()
    fid = add_file(win, "a")
    win._on_source_load_finished([fid])
    state = win.view_manager.get(0)
    state.attached_file_ids = [fid]
    state.checked = [(fid, "torque"), (fid, "angle")]
    win._apply_active_view(0)
    qapp.processEvents()
    win.fid = fid
    return win


def parts(win):
    top = win.inspector.top
    return top, top.overview, top.overview.strip


def x_of(strip, t):
    return strip._x(t)


def agree(win):
    top, _panel, strip = parts(win)
    chart = win.chart_stack.focused_canvas().get_visible_xlim()
    assert top.range_values() == pytest.approx(chart, abs=1e-9)
    assert strip.window_range() == pytest.approx(chart, abs=1e-9)
    return chart


def test_strip_stays_put_when_the_range_mode_changes(time_page, qapp):
    """The fields show the same seconds under both choices."""
    win = time_page
    win.toolbar._set_mode("time")
    top, panel, strip = parts(win)
    place = panel.mapTo(top, panel.rect().topLeft())
    assert top.spin_start.isVisible() and strip.isVisible()
    win.canvas_time.set_xlim(40, 60)
    qapp.processEvents()
    assert top.spin_start.isReadOnly()
    assert (top.spin_start.value(), top.spin_end.value()) == (40, 60)
    assert panel.span.text() == "20 / 120 s"
    top.choice_range.buttons()[1].click()
    qapp.processEvents()
    assert top.spin_start.isVisible() and not top.spin_start.isReadOnly()
    assert panel.mapTo(top, panel.rect().topLeft()) == place
    assert panel.span.text() == "20 / 120 s"


# ---- time page -------------------------------------------------------------

def test_time_page_shows_the_whole_recording(time_page):
    _top, panel, strip = parts(time_page)
    assert not panel.isHidden()
    assert strip.extent() == (0.0, 120.0)
    assert strip.is_active()
    assert agree(time_page) == pytest.approx((0, 120))


def test_chart_moves_with_every_step_of_a_strip_drag(time_page, qapp):
    win = time_page
    _top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(40, 60)
    qapp.processEvents()
    assert agree(win) == pytest.approx((40, 60))
    seen = []
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, 50))
    for t in (55, 60, 70):
        mouse(strip, QEvent.MouseMove, x_of(strip, t))
        qapp.processEvents()
        seen.append(agree(win)[0])
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 70))
    qapp.processEvents()
    assert seen == pytest.approx([45, 50, 60], abs=.1)
    assert agree(win) == pytest.approx((60, 80), abs=.1)
    assert win.canvas_time._interaction_depth == 0


def test_strip_and_fields_follow_a_chart_pan_before_it_settles(time_page, qapp):
    win = time_page
    settled = []
    win.canvas_time.xrange_changed.connect(lambda *a: settled.append(a))
    win.canvas_time._begin_view_interaction()
    win.canvas_time._primary_xaxis_ax.set_xlim(10, 30)
    qapp.processEvents()
    assert settled == []
    assert agree(win) == pytest.approx((10, 30))
    win.canvas_time._end_view_interaction()


def test_sweeping_the_full_strip_zooms_the_chart_on_release(time_page, qapp):
    win = time_page
    top, _panel, strip = parts(win)
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, 30))
    mouse(strip, QEvent.MouseMove, x_of(strip, 50))
    qapp.processEvents()
    assert win.canvas_time.get_visible_xlim() == pytest.approx((0, 120))
    assert top.spin_start.text().startswith("30")
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 50))
    qapp.processEvents()
    assert agree(win) == pytest.approx((30, 50), abs=.1)
    assert not top.range_enabled()


def test_typed_range_moves_the_chart_only_when_specified(time_page, qapp):
    win = time_page
    top, _panel, _strip = parts(win)
    top.choice_range.buttons()[1].click()
    qapp.processEvents()
    top.spin_start.lineEdit().selectAll()
    for spin, text in ((top.spin_start, "68.123456789 s"), (top.spin_end, "74 s")):
        spin.lineEdit().setText(text)
        spin.lineEdit().textEdited.emit(text)
    top.flush_pending_range_edit()
    qapp.processEvents()
    assert agree(win) == (68.123456789, 74.0)
    assert top.range_values() == (68.123456789, 74.0)


def test_after_a_cropped_plot_the_rest_can_still_be_picked(time_page, qapp):
    win = time_page
    top, panel, strip = parts(win)
    win.canvas_time.set_xlim(40, 60)
    top.choice_range.buttons()[1].click()
    win.plot_time()
    qapp.processEvents()
    assert strip.extent() == (0.0, 120.0)
    assert strip.plotted_range() == pytest.approx((40, 60), abs=.02)
    press_and_drag(strip, x_of(strip, 50), x_of(strip, 90))
    qapp.processEvents()
    assert agree(win) == pytest.approx((80, 100), abs=.1)
    assert "未绘图" in panel.span.text()
    win.plot_time()
    qapp.processEvents()
    assert agree(win) == pytest.approx((80, 100), abs=.1)
    assert win.canvas_time.get_data_x_union() == pytest.approx((80, 100), abs=.2)
    assert "未绘图" not in panel.span.text()


def test_double_click_shows_all_of_the_plotted_data(time_page, qapp):
    win = time_page
    _top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(40, 60)
    qapp.processEvents()
    mouse(strip, QEvent.MouseButtonDblClick, x_of(strip, 50))
    qapp.processEvents()
    assert agree(win) == pytest.approx((0, 120))


def test_other_curve_is_display_only(time_page, qapp):
    win = time_page
    _top, panel, strip = parts(win)
    before = win.navigator.get_checked_channels()
    panel.curve_chosen.emit((win.fid, "angle"))
    assert "angle" in panel.name.text()
    first = strip._y.copy()
    panel.curve_chosen.emit((win.fid, "torque"))
    assert not np.array_equal(first, strip._y)
    assert win.navigator.get_checked_channels() == before


def test_strip_keeps_its_place_when_nothing_is_plotted(time_page, qapp):
    win = time_page
    top, panel, strip = parts(win)
    place = panel.geometry(), top.spin_start.mapTo(top, top.spin_start.rect().topLeft())
    win.navigator.set_checked_channels([])
    win._ch_changed()
    qapp.processEvents()
    assert panel.isVisible() and strip.extent() is None
    assert "勾选通道" in strip._placeholder
    assert (panel.geometry(), top.spin_start.mapTo(top, top.spin_start.rect().topLeft())) == place
    assert panel.span.text() == "" and not panel.name.isEnabled()
    press_and_drag(strip, 60, 120)  # nothing to take hold of
    assert not strip.grab().isNull()
    win.navigator.set_checked_channels([(win.fid, "torque")])
    win._ch_changed()
    qapp.processEvents()
    assert strip.extent() == (0.0, 120.0)
    assert panel.geometry() == place[0]


def test_strip_follows_the_focused_half_of_a_split(time_page, qapp):
    win = time_page
    _top, _panel, strip = parts(win)
    fid = add_file(win, "b", seconds=30.0, columns=("speed",))
    win._on_source_load_finished([fid])
    win.view_manager.new_view(activate=False)
    peer = win.view_manager.get(1)
    peer.attached_file_ids, peer.checked = [fid], [(fid, "speed")]
    win._switch_view(1)
    qapp.processEvents()
    assert strip.extent() == (0.0, 30.0)
    win._switch_view(0)
    qapp.processEvents()
    assert strip.extent() == (0.0, 120.0)
    win.view_manager.set_split(1)
    qapp.processEvents()
    assert win.chart_stack.split_active()
    stack = win.chart_stack
    for card in (stack._time_card, stack._secondary_card, stack._time_card):
        stack.set_focused_card(card)
        qapp.processEvents()
        lo, hi = card.canvas.get_data_x_union()
        assert strip.extent() == pytest.approx((lo, hi))
        other = stack._secondary_card if card is stack._time_card else stack._time_card
        still = other.canvas.get_visible_xlim()
        card.canvas.set_xlim(lo, lo + (hi - lo) / 4)
        qapp.processEvents()
        press_and_drag(strip, 5, 30)
        qapp.processEvents()
        agree(win)
        assert other.canvas.get_visible_xlim() == still


def test_same_name_in_two_files_stays_two_curves(time_page, qapp):
    win = time_page
    _top, panel, strip = parts(win)
    fid = add_file(win, "c", start=200.0, seconds=60.0, columns=("torque",))
    win._on_source_load_finished([fid])
    win.navigator.set_checked_channels([(win.fid, "torque"), (fid, "torque")])
    win.plot_time()
    qapp.processEvents()
    keys = [key for key, _label, _tip in panel._choices]
    assert keys == [(win.fid, "torque"), (fid, "torque")]
    assert len({label for _key, label, _tip in panel._choices}) == 2
    assert strip.extent() == (0.0, 260.0)


def test_restoring_a_view_keeps_its_own_specified_range(time_page, qapp):
    """The chart is not the source of the fields while a View is applied."""
    win = time_page
    top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(40, 60)
    top.choice_range.buttons()[1].click()
    qapp.processEvents()
    win.view_manager.new_view(activate=False)
    other = win.view_manager.get(1)
    other.attached_file_ids, other.checked = [win.fid], [(win.fid, "angle")]
    other.xlim = (10.0, 20.0)
    for _ in range(2):
        win._switch_view(1)
        qapp.processEvents()
        assert agree(win) == pytest.approx((10, 20))
        win._switch_view(0)
        qapp.processEvents()
        assert agree(win) == pytest.approx((40, 60))
        assert top.range_enabled()


def test_leaving_a_view_drops_its_pending_follow(time_page, qapp):
    """A move not yet shown in the fields must not land in the next View."""
    win = time_page
    top, _panel, strip = parts(win)
    win.view_manager.new_view(activate=False)
    other = win.view_manager.get(1)
    other.attached_file_ids, other.checked = [win.fid], [(win.fid, "angle")]
    other.xlim = (20.0, 60.0)
    other.axis_opts = {"range_filter": {"enabled": True, "start": 10.0, "end": 90.0}}
    win.canvas_time.set_xlim(40, 50)  # follow is pending, no event loop turn yet
    win._switch_view(1)
    qapp.processEvents()
    assert win.canvas_time.get_visible_xlim() == pytest.approx((20, 60))
    assert top.range_enabled()
    assert top.range_values() == strip.window_range() == (10.0, 90.0)


# ---- Esc on the time page --------------------------------------------------

def state_of(win):
    """What a drag may change, and what it must leave alone."""
    canvas = win.chart_stack.focused_canvas()
    return (canvas.get_visible_xlim(), win.inspector.top.range_values(),
            [axis.get_ylim() for axis in canvas.axes_list])


@pytest.mark.parametrize("numbers", [None, (10.0, 90.0)], ids=["same", "wider-than-chart"])
@pytest.mark.parametrize("path", ["move", "jump", "right-edge", "left-edge"])
@pytest.mark.parametrize("shown", [True, False], ids=["chart-followed", "still-queued"])
def test_escape_takes_the_chart_and_the_numbers_back(
        time_page, qapp, qtbot, numbers, path, shown):
    win = time_page
    top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(30, 50)
    qapp.processEvents()
    if numbers:
        # A View may hold a 指定范围 wider than its chart.
        top.set_range_enabled(True, silent=True)
        top.set_range_values(*numbers)
    before, dirty = state_of(win), win._project_dirty.is_dirty
    assert before[0] == (30.0, 50.0)
    assert before[1] == strip.window_range() == (numbers or (30.0, 50.0))
    lo, hi = strip.window_range()
    start, *steps = {
        "move": (40, 50, 60), "jump": (hi + 10, hi + 11),
        "right-edge": (hi, hi + 20), "left-edge": (lo, lo - 5),
    }[path]
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, start))
    for t in steps:
        mouse(strip, QEvent.MouseMove, x_of(strip, t))
        if shown:
            qapp.processEvents()
    if shown:
        assert state_of(win)[0] != before[0]
        qtbot.wait(130)  # long enough for a coarse frame
    press_escape(strip)
    assert state_of(win) == before
    mouse(strip, QEvent.MouseMove, x_of(strip, 20))
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 20))
    qtbot.wait(300)  # past the quiet window of the chart
    assert state_of(win) == before
    assert win.canvas_time._interaction_depth == 0
    assert win._project_dirty.is_dirty == dirty


def test_escape_puts_the_box_back_and_the_next_drag_commits(time_page, qapp):
    win = time_page
    _top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(30, 50)
    qapp.processEvents()
    press_and_drag(strip, x_of(strip, 40), x_of(strip, 60), release=False)
    qapp.processEvents()
    press_escape(strip)
    assert strip.window_range() == (30.0, 50.0)
    press_and_drag(strip, x_of(strip, 40), x_of(strip, 70))
    qapp.processEvents()
    assert agree(win) == pytest.approx((60, 80), abs=.1)


def test_other_endings_of_a_drag_do_not_go_back(time_page, qapp, qtbot):
    win = time_page
    _top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(30, 50)
    qapp.processEvents()
    press_and_drag(strip, x_of(strip, 40), x_of(strip, 60), release=False)
    qapp.processEvents()
    strip.cancel()
    qtbot.wait(300)
    assert agree(win) == pytest.approx((50, 70), abs=.1)


def test_a_drag_left_by_a_view_switch_writes_nothing_into_the_next(time_page, qapp, qtbot):
    win = time_page
    top, _panel, strip = parts(win)
    win.view_manager.new_view(activate=False)
    other = win.view_manager.get(1)
    other.attached_file_ids, other.checked = [win.fid], [(win.fid, "angle")]
    other.xlim = (20.0, 60.0)
    other.axis_opts = {"range_filter": {"enabled": True, "start": 10.0, "end": 90.0}}
    win.canvas_time.set_xlim(30, 50)
    qapp.processEvents()
    press_and_drag(strip, x_of(strip, 40), x_of(strip, 60), release=False)
    win._switch_view(1)
    press_escape(strip)
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 60))
    qtbot.wait(300)
    assert win.canvas_time.get_visible_xlim() == pytest.approx((20, 60))
    assert top.range_values() == (10.0, 90.0)


def test_undo_is_refused_once_the_chart_shows_another_view(time_page, qapp, monkeypatch):
    win = time_page
    _top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(30, 50)
    qapp.processEvents()
    press_and_drag(strip, x_of(strip, 40), x_of(strip, 60), release=False)
    qapp.processEvents()
    monkeypatch.setattr(win._time_overview, "_focused_view_id", lambda canvas: "another")
    press_escape(strip)
    assert win.canvas_time.get_visible_xlim() == pytest.approx((50, 70), abs=.1)
    assert win.canvas_time._interaction_depth == 0


def test_escape_after_a_wheel_step_keeps_the_step(time_page, qapp):
    win = time_page
    _top, _panel, strip = parts(win)
    win.canvas_time.set_xlim(30, 50)
    qapp.processEvents()
    wheel(strip, x_of(strip, 40), 120, Qt.ControlModifier)
    press_escape(strip)
    strip._finish_nudge()
    qapp.processEvents()
    lo, hi = agree(win)
    assert hi - lo == pytest.approx(16, abs=.1)


# ---- analysis pages --------------------------------------------------------

def ready(qtbot, qapp, monkeypatch, section):
    win, state, pane, fid = _ready_analysis_section(qtbot, section)
    win.resize(1300, 820)
    win.show()
    qapp.processEvents()
    _forbid_confirm(win, monkeypatch)
    return win, state, pane, _spy_analysis_compute(win, monkeypatch)


@pytest.mark.parametrize("section", ANALYSIS_SECTIONS)
def test_analysis_drag_selects_a_range_once_and_computes_nothing(qtbot, qapp, monkeypatch, section):
    win, _state, pane, compute = ready(qtbot, qapp, monkeypatch, section)
    top, panel, strip = parts(win)
    assert not panel.isHidden()
    assert not strip.is_active()
    lo, hi = strip.extent()
    assert strip.window_range() == pytest.approx((lo, hi))
    if section == "fft":  # its preview is on show: 全时段 would only look at it
        top.choice_range.buttons()[1].click()
    chosen = pane.time_range
    pending = []
    real = win._mark_analysis_pane_pending
    monkeypatch.setattr(win, "_mark_analysis_pane_pending",
                        lambda *a: (pending.append(a[0]), real(*a)))
    mark = lo + .25 * (hi - lo), lo + .5 * (hi - lo)
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, mark[0]))
    for share in (.3, .4, .5):
        mouse(strip, QEvent.MouseMove, x_of(strip, lo + share * (hi - lo)))
        qapp.processEvents()
        assert pane.time_range == chosen
        assert top.range_enabled() == (section == "fft")
    assert strip.window_range() == pytest.approx(mark, rel=.02)
    shown = top.spin_start.lineEdit().text()
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, mark[1]))
    qapp.processEvents()
    assert pane.time_range == pytest.approx(mark, rel=.02)
    assert top.range_enabled()
    assert top.range_values() == pane.time_range == strip.window_range()
    assert top.spin_start.lineEdit().text() == shown
    assert strip.is_active()
    assert pending == [section]
    assert compute == []

    # now move the selected box
    press_and_drag(strip, x_of(strip, sum(mark) / 2), x_of(strip, sum(mark) / 2) + 10)
    qapp.processEvents()
    assert pane.time_range[0] > mark[0]
    assert top.range_values() == pane.time_range == strip.window_range()
    assert compute == []


@pytest.mark.parametrize("section", ANALYSIS_SECTIONS)
def test_analysis_click_changes_nothing_and_double_click_clears(qtbot, qapp, monkeypatch, section):
    win, _state, pane, compute = ready(qtbot, qapp, monkeypatch, section)
    top, _panel, strip = parts(win)
    lo, hi = strip.extent()
    press_and_drag(strip, 60, 62)
    qapp.processEvents()
    assert pane.time_range is None and not top.range_enabled()
    if section == "fft":
        top.choice_range.buttons()[1].click()
    press_and_drag(strip, 60, 120)
    assert pane.time_range is not None
    mouse(strip, QEvent.MouseButtonDblClick, 90)
    qapp.processEvents()
    assert pane.time_range is None and not top.range_enabled()
    assert strip.window_range() == pytest.approx((lo, hi))
    assert compute == []


@pytest.mark.parametrize("section", ANALYSIS_SECTIONS)
def test_leaving_the_page_mid_drag_selects_nothing(qtbot, qapp, monkeypatch, section):
    win, _state, pane, _compute = ready(qtbot, qapp, monkeypatch, section)
    top, _panel, strip = parts(win)
    press_and_drag(strip, 60, 120, release=False)
    win.toolbar._set_mode("time")
    mouse(strip, QEvent.MouseButtonRelease, 120)
    qapp.processEvents()
    assert pane.time_range is None
    win.toolbar._set_mode(section)
    qapp.processEvents()
    assert not top.range_enabled()
    assert strip.window_range() == pytest.approx(strip.extent())
    assert top.spin_start.preview_value is None or section == "fft"


@pytest.mark.parametrize("section", ANALYSIS_SECTIONS)
def test_typed_analysis_range_moves_the_box(qtbot, qapp, monkeypatch, section):
    win, _state, pane, _compute = ready(qtbot, qapp, monkeypatch, section)
    top, _panel, strip = parts(win)
    lo, hi = strip.extent()
    top.set_range_enabled(True)
    text = f"{lo + (hi - lo) / 4:.3f} s"
    top.spin_start.lineEdit().setText(text)
    top.spin_start.lineEdit().textEdited.emit(text)
    top.flush_pending_range_edit()
    assert strip.window_range() == pane.time_range
    assert strip.window_range()[0] == pytest.approx(lo + (hi - lo) / 4, abs=1e-3)


def test_fft_preview_follows_and_keeps_the_spectrum(qtbot, qapp, monkeypatch):
    win, state, pane, _compute = ready(qtbot, qapp, monkeypatch, "fft")
    top, _panel, strip = parts(win)
    top.choice_range.buttons()[1].click()
    refreshed = []
    real = win._refresh_fft_time_preview
    monkeypatch.setattr(win, "_refresh_fft_time_preview",
                        lambda clear_spectrum=True: (refreshed.append(clear_spectrum), real(clear_spectrum)))
    press_and_drag(strip, 60, 120)
    qapp.processEvents()
    press_and_drag(strip, 90, 150)
    qapp.processEvents()
    assert refreshed and True not in refreshed
    canvas = win._canvas_for_view_pane("fft", state, 0)
    assert canvas.get_time_preview_xlim() == pytest.approx(pane.time_range, abs=.1)
    canvas.time_preview_range_changed.emit(5.5, 6.5)
    assert pane.time_range == strip.window_range() == (5.5, 6.5)


def test_fft_view_only_preview_shows_as_an_inactive_box(qtbot, qapp, monkeypatch):
    win, state, pane, _compute = ready(qtbot, qapp, monkeypatch, "fft")
    top, _panel, strip = parts(win)
    win._refresh_fft_time_preview(clear_spectrum=False)
    canvas = win._canvas_for_view_pane("fft", state, 0)
    canvas._plot_time.vb.setXRange(2, 4, padding=0)
    qapp.processEvents()
    assert strip.window_range() == pytest.approx(top.displayed_range())
    assert strip.window_range() == pytest.approx((2, 4))
    assert not strip.is_active()
    assert pane.time_range is None
    # giving up a sweep brings the preview numbers back
    press_and_drag(strip, 60, 120, release=False)
    strip.cancel()
    assert strip.window_range() == pytest.approx((2, 4))
    assert top.spin_start.lineEdit().text().startswith("2")


def test_roles_offered_on_order_and_frf(qtbot, qapp, monkeypatch):
    win, _state, _pane, _compute = ready(qtbot, qapp, monkeypatch, "order")
    _top, panel, _strip = parts(win)
    assert [label for _k, label, _t in panel._choices] == ["sig", "rpm（转速）"]
    win, _state, pane, _compute = ready(qtbot, qapp, monkeypatch, "frf")
    _top, panel, _strip = parts(win)
    assert panel._choices[0][1].endswith("（输入）")
    assert panel._choices[1][1].endswith("（输出）")


def test_uncommitted_heatmap_selection_carries_the_dragged_range(qtbot, qapp, monkeypatch):
    win, state, pane, _compute = ready(qtbot, qapp, monkeypatch, "fft_time")
    top, panel, strip = parts(win)
    fid = add_file(win, "long", seconds=50.0, columns=("other",))
    _enter_section(win, "fft_time", [pane.sources[0][0], fid])
    win.navigator.set_checked_channels([(fid, "other")])
    win._ch_changed()
    qapp.processEvents()
    draft = win._heatmap_multi.selection.get("fft_time", state, 0)
    assert draft is not None and draft.keys == ((fid, "other"),)
    assert [key for key, _l, _t in panel._choices] == [(fid, "other")]
    assert strip.extent() == (0.0, 50.0)
    press_and_drag(strip, x_of(strip, 20), x_of(strip, 40))
    qapp.processEvents()
    assert draft.enabled and draft.span == strip.window_range() == top.range_values()
    assert draft.span == pytest.approx((20, 40), abs=.2)
    assert pane.time_range is None


def test_range_box_belongs_to_its_own_view(qtbot, qapp, monkeypatch):
    win, _state, pane, _compute = ready(qtbot, qapp, monkeypatch, "fft")
    top, _panel, strip = parts(win)
    top.choice_range.buttons()[1].click()
    press_and_drag(strip, 60, 120)
    kept = pane.time_range
    manager = win.analysis_managers["fft"]
    manager.new_view()
    qapp.processEvents()
    assert pane.time_range == kept
    manager.set_active(0)
    qapp.processEvents()
    assert strip.window_range() == kept
    assert strip.is_active()


def test_closing_the_file_empties_the_strip(qtbot, qapp, monkeypatch):
    win, _state, _pane, _compute = ready(qtbot, qapp, monkeypatch, "fft")
    _top, panel, strip = parts(win)
    monkeypatch.setattr(win, "_confirm_last_source_removal", lambda *a, **kw: "keep")
    win._close_files(list(win.files))
    qapp.processEvents()
    assert panel.isVisible() and strip.extent() is None


@pytest.mark.parametrize("section", ("fft", "fft_time", "order"))
def test_each_pane_keeps_its_own_range(qtbot, qapp, monkeypatch, section):
    win, state, first, compute = ready(qtbot, qapp, monkeypatch, section)
    top, _panel, strip = parts(win)

    def select(start, stop):
        if section == "fft":
            top.choice_range.buttons()[1].click()
        press_and_drag(strip, start, stop)
        qapp.processEvents()

    select(60, 120)
    kept = first.time_range
    win._on_analysis_split(section, True)
    page = win._analysis_page(section)
    qapp.processEvents()
    assert len(state.panes) == 2
    second = state.panes[1]
    second.sources, second.rpm_source = list(first.sources), first.rpm_source
    second.time_range = None
    page.set_focused_index(1)
    qapp.processEvents()
    assert not strip.is_active()
    select(150, 200)
    assert first.time_range == kept
    assert second.time_range == strip.window_range() != kept
    page.set_focused_index(0)
    qapp.processEvents()
    assert strip.window_range() == kept
    assert compute == []


# ---- 全时段 on an analysis page: the strip only looks around ------------------

def computed(qtbot, qapp, section):
    win, fid = long_recording(qtbot, qapp, section)
    recompute(win, qtbot, section)
    state = win.analysis_managers[section].get(0)
    return win, fid, state.panes[0], win._canvas_for_view_pane(section, state, 0)


def recompute(win, qtbot, section):
    ctx = win._analysis_ctx(section)
    (ctx.btn_ot if section == "order" else ctx.btn_compute if section == "fft_time"
     else ctx.btn_fft).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    qtbot.wait(20)


def seconds_on(canvas, section):
    return canvas.visible_preview_seconds() if section == "fft" else canvas.get_visible_xlim()


@pytest.mark.parametrize("section", ("fft", "fft_time", "order"))
def test_full_range_drag_moves_the_chart_and_selects_nothing(
        qtbot, qapp, monkeypatch, section):
    win, _fid, pane, canvas = computed(qtbot, qapp, section)
    top, _panel, strip = parts(win)
    compute = _spy_analysis_compute(win, monkeypatch)
    binding, y = pane.result_binding, None if section == "fft" else canvas.capture_xy_viewport()[1]
    spectrum = canvas.capture_xy_viewport() if section == "fft" else None

    # Drawing a box on the full strip zooms once, on release.
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, 30))
    mouse(strip, QEvent.MouseMove, x_of(strip, 50))
    qapp.processEvents()
    assert seconds_on(canvas, section)[1] > 100
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 50))
    qapp.processEvents()
    assert seconds_on(canvas, section) == pytest.approx((30, 50), abs=.6)

    # Then the box can be taken hold of and the chart moves with every step.
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, 40))
    for t in (50, 60, 70):
        mouse(strip, QEvent.MouseMove, x_of(strip, t))
        qapp.processEvents()
        assert seconds_on(canvas, section) == pytest.approx((t - 10, t + 10), abs=.6)
        assert strip.window_range() == pytest.approx(seconds_on(canvas, section))
        assert top.displayed_range() == pytest.approx(seconds_on(canvas, section))
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 70))
    qapp.processEvents()

    assert pane.time_range is None and not top.range_enabled() and not strip.is_active()
    assert top.range_values() == pytest.approx(strip.extent())
    assert pane.result_binding is binding and not binding.stale
    assert compute == []
    if section == "fft":
        assert canvas.capture_xy_viewport() == spectrum and not canvas.is_spectrum_stale()
    else:
        assert canvas.capture_xy_viewport()[1] == y and not canvas.is_result_stale()
        assert pane.xlim == pytest.approx(canvas.get_visible_xlim())

    mouse(strip, QEvent.MouseButtonDblClick, x_of(strip, 70))
    qapp.processEvents()
    lo, hi = seconds_on(canvas, section)
    assert lo < 3 and hi > 117
    assert top.displayed_range()[0] < 1 and not top.range_enabled()


@pytest.mark.parametrize("section", ("fft", "fft_time", "order"))
def test_escape_returns_an_analysis_chart_without_a_trace(qtbot, qapp, section):
    win, _fid, pane, canvas = computed(qtbot, qapp, section)
    _top, _panel, strip = parts(win)
    canvas.begin_x_drag()
    canvas.drag_x_to(30, 50)
    canvas.end_x_drag()
    qapp.processEvents()
    before, origin = seconds_on(canvas, section), dict(pane.viewport_origin)
    seen = []
    canvas.viewport_action_committed.connect(lambda *a: seen.append(a))
    press_and_drag(strip, x_of(strip, 40), x_of(strip, 70), release=False)
    qapp.processEvents()
    assert seconds_on(canvas, section)[0] == pytest.approx(60, abs=.6)
    press_escape(strip)
    qapp.processEvents()
    assert seconds_on(canvas, section) == pytest.approx(before)
    assert strip.window_range() == pytest.approx(before)
    assert seen == [] and pane.viewport_origin == origin


@pytest.mark.parametrize("section", ("fft_time", "order"))
def test_the_box_follows_a_map_that_is_zoomed_by_hand(qtbot, qapp, section):
    win, _fid, pane, canvas = computed(qtbot, qapp, section)
    top, _panel, strip = parts(win)
    assert strip.window_range() == pytest.approx(strip.extent())  # a whole map is 全时段
    canvas._plot.vb.setXRange(40, 60, padding=0)
    qapp.processEvents()
    assert strip.window_range() == pytest.approx((40, 60)) == top.displayed_range()
    assert not strip.is_active()
    # Another page and back, and another View and back.
    win.toolbar._set_mode("time")
    win.toolbar._set_mode(section)
    qapp.processEvents()
    assert strip.window_range() == pytest.approx(canvas.get_visible_xlim())
    canvas.reset_view_to_data_extents()
    qapp.processEvents()
    assert strip.window_range() == pytest.approx(strip.extent())
    # 指定范围 is about data again; the map's zoom no longer moves the box.
    top.choice_range.buttons()[1].click()
    chosen = pane.time_range
    canvas._plot.vb.setXRange(40, 60, padding=0)
    qapp.processEvents()
    assert strip.window_range() == top.range_values() == pane.time_range == chosen


@pytest.mark.parametrize("section", ("fft_time", "order"))
def test_a_map_says_when_its_range_was_changed(qtbot, qapp, section):
    win, _fid, pane, canvas = computed(qtbot, qapp, section)
    top, panel, strip = parts(win)
    assert not canvas.is_result_stale()
    top.choice_range.buttons()[1].click()
    press_and_drag(strip, x_of(strip, 30), x_of(strip, 60))
    qapp.processEvents()
    assert pane.time_range == pytest.approx((30, 60), abs=.6)
    assert canvas.is_result_stale() and canvas._stale_banner.item.isVisible()
    win.toolbar._set_mode("time")
    win.toolbar._set_mode(section)
    qapp.processEvents()
    assert canvas.is_result_stale()
    recompute(win, qtbot, section)
    assert not canvas.is_result_stale()

    # 全时段 again: only a part of it has been computed.
    top.choice_range.buttons()[0].click()
    qapp.processEvents()
    assert canvas.is_result_stale()
    lo, hi = strip.plotted_range()
    assert 29 < lo < 33 and 57 < hi < 61
    press_and_drag(strip, x_of(strip, 80), x_of(strip, 100))
    qapp.processEvents()
    assert pane.time_range is None
    assert "未计算" in panel.span.text()
    recompute(win, qtbot, section)
    assert strip.plotted_range() is None and not canvas.is_result_stale()


@pytest.mark.parametrize("section", ("fft_time", "order"))
def test_ticked_but_not_computed_channels_select_data(qtbot, qapp, section):
    """The map on show belongs to other channels, so it is not what moves."""
    win, fid, pane, canvas = computed(qtbot, qapp, section)
    top, _panel, strip = parts(win)
    win.navigator.set_checked_channels([(fid, "other")])
    win._ch_changed()
    qapp.processEvents()
    shown = canvas.get_visible_xlim()
    press_and_drag(strip, x_of(strip, 30), x_of(strip, 60))
    qapp.processEvents()
    assert canvas.get_visible_xlim() == shown
    assert top.range_enabled()
    assert win._heatmap_multi.selection.active(section).span == pytest.approx((30, 60), abs=.6)


# ---- 自动(N) follows the range ----------------------------------------------

def long_recording(qtbot, qapp, section):
    """1000 Hz, 120000 samples, a constant 1090 rpm."""
    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1300, 820)
    win.show()
    n = 120000
    time = np.arange(n) / 1000.0
    frame = pd.DataFrame({
        "sig": np.sin(time * 50), "other": np.cos(time * 50), "rpm": np.full(n, 1090.0)})
    fd = win._register_file_data("long.csv", frame, list(frame.columns), {}, fs=1000.0)
    fd.time_array = time
    fid = next(iter(win.files))
    win._on_source_load_finished([fid])
    _enter_section(win, section, [fid])
    win._refresh_analysis_candidates(section)
    ctx = win._analysis_ctx(section)
    if section == "fft":
        win.navigator.set_checked_channels([(fid, "sig")])
        win._ch_changed()
    else:
        win._echo_combo_signal(ctx.combo_sig, (fid, "sig"))
        if section == "order":
            win._echo_combo_signal(ctx.combo_rpm, (fid, "rpm"))
        win._commit_live_analysis_sources(section)
    qapp.processEvents()
    return win, fid


class Summary:
    """The collapsed summary on screen, and how often it was written."""

    def __init__(self, win, section, monkeypatch):
        ctx = win._analysis_ctx(section)
        self.fresh = {"fft": "_fft_summary_text", "fft_time": "_tf_summary_text",
                      "order": "_order_summary_text"}[section]
        self.ctx, self.writes = ctx, 0
        self.row = ctx._fft_section if section == "fft" else ctx._preview_section
        real = self.row.set_summary
        monkeypatch.setattr(self.row, "set_summary", lambda *a, **k: (self._count(), real(*a, **k)))

    def _count(self):
        self.writes += 1

    def check(self, expected, writes=1):
        assert self.row.summary_text() == getattr(self.ctx, self.fresh)()
        assert f"自动({expected})" in self.row.summary_text()
        assert self.writes == writes
        self.writes = 0


def type_range(top, lo, hi):
    for spin, text in ((top.spin_start, f"{lo} s"), (top.spin_end, f"{hi} s")):
        spin.lineEdit().setText(text)
        spin.lineEdit().textEdited.emit(text)


@pytest.mark.parametrize("section, whole, long, short", [
    ("fft", 120000, 30001, 501), ("order", 4096, 4096, 512), ("fft_time", 4096, 4096, 256),
])
def test_auto_summary_follows_every_way_to_commit_a_range(
        qtbot, qapp, monkeypatch, section, whole, long, short):
    win, _fid = long_recording(qtbot, qapp, section)
    top, _panel, strip = parts(win)
    pane = win.analysis_managers[section].get(0).panes[0]
    params = dict(win.analysis_managers[section].get(0).params)
    compute = _spy_analysis_compute(win, monkeypatch)
    summary = Summary(win, section, monkeypatch)
    summary.check(whole, writes=0)
    if section == "fft":
        top.choice_range.buttons()[1].click()
        summary.writes = 0

    mouse(strip, QEvent.MouseButtonPress, x_of(strip, 30))
    for t in (40, 50, 60):
        mouse(strip, QEvent.MouseMove, x_of(strip, t))
        qapp.processEvents()
    assert summary.writes == 0
    mouse(strip, QEvent.MouseButtonRelease, x_of(strip, 60))
    # 时频 already refreshed on both halves of this commit.
    first = 2 if section == "fft_time" else 1
    assert pane.time_range == (30.0, 60.0)
    summary.check(long, writes=first)

    type_range(top, 31, 61)
    top.flush_pending_range_edit()
    summary.check(long)
    type_range(top, 30, 30.5)
    top.flush_pending_range_edit()
    assert pane.time_range == (30.0, 30.5)
    summary.check(short)
    press_escape(strip)
    summary.check(short, writes=0)
    top.choice_range.buttons()[0].click()
    assert pane.time_range is None
    summary.check(whole)
    if section == "fft":
        top.choice_range.buttons()[1].click()
        summary.check(whole)
    else:
        type_range(top, 30, 30.5)
        top.flush_pending_range_edit()  # a draft: 全时段 is still what counts
        assert pane.time_range is None
        summary.check(whole, writes=1 if section == "fft_time" else 0)
        top.choice_range.buttons()[1].click()
        assert pane.time_range == (30.0, 30.5)
        summary.check(short)
    mouse(strip, QEvent.MouseButtonDblClick, x_of(strip, 30))
    assert pane.time_range is None
    summary.check(whole)
    assert compute == []
    assert win.analysis_managers[section].get(0).params == params


@pytest.mark.parametrize("section, short", [("fft", 501), ("order", 512)])
def test_auto_summary_follows_text_committed_by_a_capture(
        qtbot, qapp, monkeypatch, section, short):
    """Saving commits unfinished text without projecting the range."""
    win, _fid = long_recording(qtbot, qapp, section)
    top, _panel, _strip = parts(win)
    top.choice_range.buttons()[1].click()
    summary = Summary(win, section, monkeypatch)
    type_range(top, 30, 30.5)
    win._capture_active_analysis_view(section)
    summary.check(short)


def test_auto_summary_follows_the_fft_preview_pan(qtbot, qapp, monkeypatch):
    win, _fid = long_recording(qtbot, qapp, "fft")
    top, _panel, _strip = parts(win)
    top.choice_range.buttons()[1].click()
    summary = Summary(win, "fft", monkeypatch)
    canvas = win._canvas_for_view_pane("fft", win.analysis_managers["fft"].get(0), 0)
    canvas.time_preview_range_changed.emit(10.0, 10.5)
    summary.check(501)


@pytest.mark.parametrize("section, expected", [("fft", 501), ("order", 512)])
def test_auto_summary_is_what_the_next_job_uses(qtbot, qapp, section, expected):
    win, _fid = long_recording(qtbot, qapp, section)
    top, _panel, _strip = parts(win)
    ctx = win._analysis_ctx(section)
    top.choice_range.buttons()[1].click()
    # Compute commits text that is still being typed; nothing else shows it.
    type_range(top, 30, 30.5)
    (ctx.btn_ot if section == "order" else ctx.btn_fft).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    pane = win.analysis_managers[section].get(0).panes[0]
    assert pane.time_range == (30.0, 30.5)
    key, = pane.result_binding.keys
    result = win.analysis_caches[section].get(key)
    if section == "order":
        assert result.params.nfft == expected
    else:
        assert result[0][1] == pytest.approx(1000 / expected)
    row = ctx._fft_section if section == "fft" else ctx._preview_section
    assert f"自动({expected})" in row.summary_text()


@pytest.mark.parametrize("section, whole, short", [
    ("fft", 120000, 501), ("order", 4096, 512), ("fft_time", 4096, 256)])
def test_auto_summary_belongs_to_the_pane_in_focus(
        qtbot, qapp, monkeypatch, section, whole, short):
    win, _fid = long_recording(qtbot, qapp, section)
    top, _panel, _strip = parts(win)
    manager = win.analysis_managers[section]
    first = manager.get(0).panes[0]
    top.choice_range.buttons()[1].click()
    type_range(top, 30, 30.5)
    top.flush_pending_range_edit()
    win._on_analysis_split(section, True)
    second = manager.get(0).panes[1]
    second.sources, second.rpm_source = list(first.sources), first.rpm_source
    second.time_range = None
    page = win._analysis_page(section)
    summary = Summary(win, section, monkeypatch)
    page.set_focused_index(1)
    summary.check(whole, writes=summary.writes)
    page.set_focused_index(0)
    summary.check(short, writes=summary.writes)
    # Another View, and back.
    manager.new_view()
    qapp.processEvents()
    summary.writes = 0
    manager.set_active(0)
    # As often as before the summary followed the range: 频谱 also shows a rate.
    summary.check(short, writes=1 if section == "order" else 2)


@pytest.mark.parametrize("section, whole", [("order", 4096), ("fft_time", 4096)])
def test_dropping_a_draft_brings_back_the_panes_own_summary(
        qtbot, qapp, monkeypatch, section, whole):
    win, fid = long_recording(qtbot, qapp, section)
    top, _panel, _strip = parts(win)
    pane = win.analysis_managers[section].get(0).panes[0]
    win.navigator.set_checked_channels([(fid, "other")])
    win._ch_changed()
    top.choice_range.buttons()[1].click()
    type_range(top, 30, 30.5)
    top.flush_pending_range_edit()
    draft = win._heatmap_multi.selection.active(section)
    assert draft.span == (30.0, 30.5) and pane.time_range is None
    row = win._analysis_ctx(section)._preview_section
    assert "自动" not in row.summary_text()
    win.navigator.set_checked_channels([(fid, "sig")])
    win._ch_changed()
    assert win._heatmap_multi.selection.active(section) is None
    assert f"自动({whole})" in row.summary_text()


@pytest.mark.parametrize("section, whole, short", [("fft", 120000, 501), ("order", 4096, 512)])
def test_auto_summary_counts_the_compared_view_in_focus(qtbot, qapp, section, whole, short):
    win, fid = long_recording(qtbot, qapp, section)
    top, _panel, _strip = parts(win)
    manager = win.analysis_managers[section]
    manager.new_view()
    host, peer = manager.get(0), manager.get(1)
    peer.attached_file_ids = [fid]
    peer.panes[0].sources, peer.panes[0].rpm_source = [(fid, "sig")], (fid, "rpm")
    manager.set_active(0)
    assert win.open_comparison(section, host.view_id, peer.view_id)
    assert win.focus_comparison(section, peer.view_id, 0)
    top.choice_range.buttons()[1].click()
    type_range(top, 30, 30.5)
    top.flush_pending_range_edit()
    ctx = win._analysis_ctx(section)
    row = ctx._fft_section if section == "fft" else ctx._preview_section
    assert peer.panes[0].time_range == (30.0, 30.5) and host.panes[0].time_range is None
    assert f"自动({short})" in row.summary_text()
    win.focus_comparison(section, host.view_id, 0)
    assert f"自动({whole})" in row.summary_text()


def test_alignment_strip_and_negative_time_stay_local_to_time_page(time_page, qapp):
    w = time_page
    b = add_file(w, "b")
    state = w.view_manager.get(0)
    state.attached_file_ids.append(b)
    state.checked = [(w.fid, "torque"), (b, "torque")]
    state.time_alignment = {"reference": w.fid, "shifts": {b: -20.0}}
    w._apply_active_view(0)
    top, _, strip = parts(w)
    overview = w._time_overview
    key = (b, "torque")
    for _ in range(3):
        qapp.processEvents()
        overview.refresh()
        assert strip.extent() == (-20, 120)
        assert overview._curve(key, strip.extent(), read_slow=True)[0][0] == -20
        assert top.spin_start.minimum() <= -20
        w.toolbar._set_mode("fft")
        qapp.processEvents()
        assert overview._extent_of(key) == (0, 120)
        assert overview._curve(key, (0, 120), read_slow=True)[0][0] == 0
        w.toolbar._set_mode("time")
    qapp.processEvents()
    w.canvas_time.set_xlim(0, 20)
    qapp.processEvents()
    press_and_drag(strip, x_of(strip, 10), x_of(strip, -5))
    qapp.processEvents()
    assert top.range_values()[0] < 0
