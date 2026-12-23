"""Strip, 开始/结束 and the chart or compute range agree on every page."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import QEvent

from mf4_analyzer.ui.main_window import MainWindow
from tests.ui.test_time_overview_strip import mouse, press_and_drag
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


def test_strip_stays_put_when_the_fields_open_and_close(time_page, qapp):
    """The fields hide under 全时段; the strip must not move with them."""
    win = time_page
    win.toolbar._set_mode("time")
    top, panel, strip = parts(win)
    place = panel.mapTo(top, panel.rect().topLeft())
    assert not top.spin_start.isVisible() and strip.isVisible()
    win.canvas_time.set_xlim(40, 60)
    qapp.processEvents()
    assert panel.span.text() == "40.0 – 60.0 s"
    top.choice_range.buttons()[1].click()
    qapp.processEvents()
    assert top.spin_start.isVisible()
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


def test_strip_leaves_when_nothing_is_plotted(time_page, qapp):
    win = time_page
    _top, panel, _strip = parts(win)
    win.navigator.set_checked_channels([])
    win._ch_changed()
    qapp.processEvents()
    assert panel.isHidden()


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
    pending = []
    real = win._mark_analysis_pane_pending
    monkeypatch.setattr(win, "_mark_analysis_pane_pending",
                        lambda *a: (pending.append(a[0]), real(*a)))
    mark = lo + .25 * (hi - lo), lo + .5 * (hi - lo)
    mouse(strip, QEvent.MouseButtonPress, x_of(strip, mark[0]))
    for share in (.3, .4, .5):
        mouse(strip, QEvent.MouseMove, x_of(strip, lo + share * (hi - lo)))
        qapp.processEvents()
        assert pane.time_range is None
        assert not top.range_enabled()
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
    _top, _panel, strip = parts(win)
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
    _top, _panel, strip = parts(win)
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


def test_closing_the_file_removes_the_strip(qtbot, qapp, monkeypatch):
    win, _state, _pane, _compute = ready(qtbot, qapp, monkeypatch, "fft")
    _top, panel, _strip = parts(win)
    monkeypatch.setattr(win, "_confirm_last_source_removal", lambda *a, **kw: "keep")
    win._close_files(list(win.files))
    qapp.processEvents()
    assert panel.isHidden()


@pytest.mark.parametrize("section", ("fft", "fft_time", "order"))
def test_each_pane_keeps_its_own_range(qtbot, qapp, monkeypatch, section):
    win, state, first, compute = ready(qtbot, qapp, monkeypatch, section)
    _top, _panel, strip = parts(win)
    press_and_drag(strip, 60, 120)
    qapp.processEvents()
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
    press_and_drag(strip, 150, 200)
    qapp.processEvents()
    assert first.time_range == kept
    assert second.time_range == strip.window_range() != kept
    page.set_focused_index(0)
    qapp.processEvents()
    assert strip.window_range() == kept
    assert compute == []
