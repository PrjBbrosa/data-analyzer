from tests._helpers.import_tasks import wait_for_imports
import pytest
from PyQt5.QtCore import QObject, pyqtSignal

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec
from mf4_analyzer.ui.view_tabbar import ViewTabBar


class _PageTransitionFence(QObject):
    """Minimal natural-paint seam for a real View deletion path."""

    presentation_paint_acknowledged = pyqtSignal(object)
    presentation_content_invalidated = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.requested = []

    def request_presentation_paint_ack(self, token) -> bool:
        self.requested.append(token)
        return True

    def acknowledge(self, token) -> None:
        self.presentation_paint_acknowledged.emit(token)


def _assert_subplot_materially_fills_viewport(canvas, expected_rows):
    assert len(canvas.axes_list) == expected_rows
    viewport = canvas._glw.viewport().rect()
    rects = [handle.view_box.sceneBoundingRect() for handle in canvas.axes_list]
    assert all(
        rect.width() >= max(1.0, viewport.width() * 0.25)
        for rect in rects
    )
    assert all(
        rect.height() >= max(1.0, viewport.height() * 0.10 / expected_rows)
        for rect in rects
    )
    combined_height = max(rect.bottom() for rect in rects) - min(
        rect.top() for rect in rects
    )
    assert combined_height >= max(1.0, viewport.height() * 0.25)


def _make_loaded_window(qtbot, qapp, loaded_csv):
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1400, 820)
    w.show()
    qtbot.waitExposed(w)
    w.load_file(loaded_csv)
    wait_for_imports(w)
    qapp.processEvents()
    return w


def _fid(w):
    return next(iter(w.files))


def _set_checked(w, *channels):
    fid = _fid(w)
    w.navigator.set_checked_channels([(fid, ch) for ch in channels])


def _checked_pairs(w):
    return [(fid, ch) for fid, ch, _color in w.navigator.get_checked_channels()]


def _set_channel_xaxis(w, fid, channel, label):
    top = w.inspector.top
    top.set_xaxis_mode("channel")
    w._on_xaxis_mode_changed("channel")
    combo = top._combo_xaxis_ch
    idx = next(
        i for i in range(combo.count())
        if combo.itemData(i) == ("per_source_name", None, channel)
    )
    combo.setCurrentIndex(idx)
    top.edit_xlabel.setText(label)
    top.edit_xlabel.textEdited.emit(label)
    w._apply_xaxis()


def _set_range(w, enabled, start, end):
    top = w.inspector.top
    top.chk_range.setChecked(enabled)
    top.set_range_values(start, end)


def _set_ticks(w, x, y):
    top = w.inspector.top
    top.spin_xt.setValue(x)
    top.spin_yt.setValue(y)


def _narrow_xlim(w, start_fraction, end_fraction):
    xlim = w.canvas_time.get_visible_xlim()
    assert xlim is not None
    lo, hi = xlim
    span = hi - lo
    target = (lo + span * start_fraction, lo + span * end_fraction)
    w.canvas_time.restore_visible_xlim(target)
    return target


def _set_distinct_ylims(w, shrink_fraction):
    current = w.canvas_time.get_visible_ylims()
    assert current
    out = {}
    for key, (lo, hi) in current.items():
        span = hi - lo
        if span <= 0:
            span = 1.0
        out[key] = (lo + span * shrink_fraction, hi - span * shrink_fraction)
    w.canvas_time.restore_visible_ylims(out)
    return out


def _assert_pair(actual, expected):
    assert actual == pytest.approx(expected)


def _assert_ylims(w, expected):
    actual = w.canvas_time.get_visible_ylims()
    assert set(actual) == set(expected)
    for key, pair in expected.items():
        assert actual[key] == pytest.approx(pair)


def test_subplot_empty_view_round_trip_rebuilds_full_canvas_geometry(
    qtbot, qapp, loaded_csv,
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    w.chart_stack.set_plot_mode("subplot")
    _set_checked(w, "speed", "torque")
    w.plot_time()
    qapp.processEvents()
    _assert_subplot_materially_fills_viewport(w.canvas_time, 2)
    old_view_boxes = [handle.view_box for handle in w.canvas_time.axes_list]
    outer_size = w.size()
    saved_xlim = _narrow_xlim(w, 0.20, 0.65)
    w._capture_current_view()

    w._on_view_new()
    qapp.processEvents()

    assert w.size() == outer_size
    assert w.canvas_time.axes_list == []
    assert w.canvas_time._selection_bound_keys == set()
    assert w.canvas_time._subplot_retained_order == []

    w._switch_view(0)
    qapp.processEvents()

    assert w.size() == outer_size
    assert w.canvas_time._last_full_rebuild_reason == "no-render-model"
    assert all(
        all(handle.view_box is not old for old in old_view_boxes)
        for handle in w.canvas_time.axes_list
    )
    assert w.canvas_time.get_visible_xlim() == pytest.approx(saved_xlim)
    _assert_subplot_materially_fills_viewport(w.canvas_time, 2)


@pytest.mark.parametrize("second", ["speed", "torque"])
def test_tab_history_starts_at_restored_view_even_with_shared_channels(
    qtbot, qapp, loaded_csv, second,
):
    from PyQt5.QtCore import Qt

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    toolbar = w.chart_stack._time_toolbar
    canvas = w.canvas_time
    ranges = []
    for i, channel in enumerate(("speed", second)):
        if i:
            w._on_view_new()
            w._attach_files_to_focused_view([_fid(w)])
        w.chart_stack.set_plot_mode("subplot")
        _set_checked(w, channel)
        w.plot_time()
        qapp.processEvents()
        ranges.append(_narrow_xlim(w, 0.1 + 0.4 * i, 0.4 + 0.4 * i))
        canvas._primary_xaxis_ax.view_box.sigRangeChangedManually.emit([True, False])
        toolbar._flush_pending_history()
        assert toolbar._history_can_back()
        w._capture_current_view()

    tabs = w.view_tabbar.tabBar()
    for index in (0, 1):
        qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(index).center())
        assert w.view_manager.active == index
        _assert_pair(canvas.get_visible_xlim(), ranges[index])
        assert not toolbar._history_can_back()
        assert not toolbar._history_can_forward()
        toolbar.home()
        assert canvas.get_visible_xlim() != pytest.approx(ranges[index])
        toolbar.back()
        _assert_pair(canvas.get_visible_xlim(), ranges[index])
        assert not toolbar._history_can_back()
        assert toolbar._history_can_forward()


def test_main_window_mounts_view_tabbar(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)

    assert w.view_manager is not None
    assert isinstance(w.view_tabbar, ViewTabBar)
    assert w.view_tabbar is w.chart_stack._view_tabbar
    assert w.chart_stack._time_card.view_tabbar is None
    rail = w.chart_stack.findChild(type(w.chart_stack._time_bottom_dock), "timeViewRail")
    assert w.view_tabbar.parentWidget() is rail
    assert rail.parentWidget() is w.chart_stack._time_bottom_dock

    layout = w.chart_stack._time_bottom_dock.layout()
    assert layout.indexOf(rail) >= 0
    assert layout.indexOf(w.chart_stack._time_hint_bar) == -1
    assert w.chart_stack._time_hint_bar.parentWidget() is w.statusBar


def test_switch_view_preserves_per_view_channels(qtbot, qapp, loaded_csv):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)

    _set_checked(w, "speed")
    w.plot_time()
    qapp.processEvents()

    w._on_view_new()
    qapp.processEvents()
    w._attach_files_to_focused_view([fid])

    _set_checked(w, "torque")
    w.plot_time()
    qapp.processEvents()

    w._switch_view(0)
    qapp.processEvents()
    assert _checked_pairs(w) == [(fid, "speed")]

    w._switch_view(1)
    qapp.processEvents()
    assert _checked_pairs(w) == [(fid, "torque")]


def test_switch_view_does_not_deepcopy_file_metadata_per_channel(qtbot, qapp, loaded_csv):
    """Both the departing preview and the incoming plot read shared-axis columns."""
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    frame = w.files[_fid(w)].data
    _set_checked(w, "speed", "torque")
    w.chart_stack.set_plot_mode("subplot")
    w.plot_time()
    w._on_view_duplicate(0)
    _set_checked(w, "speed")
    w.plot_time()
    qapp.processEvents()

    class MetadataProbe:
        copies = 0

        def __deepcopy__(self, memo):
            self.copies += 1
            return self

    probe = MetadataProbe()
    frame.attrs["metadata_probe"] = probe
    for target, expected_rows in ((0, 2), (1, 1)):
        w._switch_view(target)
        qapp.processEvents()
        assert len(w.canvas_time.axes_list) == expected_rows
    assert frame.attrs["metadata_probe"] is probe
    assert probe.copies == 0


def test_switch_view_restores_screen_snapshot_state(qtbot, qapp, loaded_csv):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)

    _set_checked(w, "speed")
    w.plot_time()
    w.chart_stack.set_plot_mode("overlay")
    w.chart_stack.set_cursor_mode("single")
    w._overlay_primary = (fid, "speed")
    w.inspector.top.set_xaxis_mode("time")
    w.inspector.top.edit_xlabel.setText("Elapsed")
    w._custom_xaxis_fid = None
    w._custom_xaxis_ch = None
    w._custom_xaxis_spec = CustomXAxisSpec(label="Elapsed")
    w._custom_xlabel = "Elapsed"
    _set_ticks(w, 8, 5)
    view1_xlim = _narrow_xlim(w, 0.20, 0.62)
    _set_range(w, True, 0.10, 0.90)
    view1_ylims = _set_distinct_ylims(w, 0.12)
    w._capture_current_view()

    w._on_view_new()
    qapp.processEvents()
    w._attach_files_to_focused_view([fid])

    _set_checked(w, "torque")
    w.chart_stack.set_plot_mode("subplot")
    w.chart_stack.set_cursor_mode("dual")
    _set_channel_xaxis(w, fid, "speed", "Speed Axis")
    _set_range(w, True, 0.20, 0.80)
    _set_ticks(w, 13, 7)
    w.plot_time()
    view2_xlim = _narrow_xlim(w, 0.10, 0.55)
    view2_ylims = _set_distinct_ylims(w, 0.18)

    w._switch_view(0)
    qapp.processEvents()

    assert _checked_pairs(w) == [(fid, "speed")]
    assert w.chart_stack.plot_mode() == "overlay"
    assert w.chart_stack.cursor_mode() == "single"
    assert w._overlay_primary == (fid, "speed")
    assert w.inspector.top.range_enabled() is True
    assert w.inspector.top.range_values() == pytest.approx((0.10, 0.90))
    assert w.inspector.top.xaxis_mode() == "time"
    assert w._custom_xaxis_fid is None
    assert w._custom_xaxis_ch is None
    assert w._custom_xlabel == "Elapsed"
    assert w.inspector.top.xaxis_label() == "Elapsed"
    assert w.inspector.top.tick_density() == (8, 5)
    _assert_pair(w.canvas_time.get_visible_xlim(), view1_xlim)
    _assert_ylims(w, view1_ylims)

    w._switch_view(1)
    qapp.processEvents()

    assert _checked_pairs(w) == [(fid, "torque")]
    assert w.chart_stack.plot_mode() == "subplot"
    assert w.chart_stack.cursor_mode() == "dual"
    assert w._overlay_primary is None
    assert w.inspector.top.range_enabled() is True
    assert w.inspector.top.range_values() == pytest.approx((0.20, 0.80))
    assert w.inspector.top.xaxis_mode() == "channel"
    assert w._custom_xaxis_fid is None
    assert w._custom_xaxis_ch is None
    assert w._custom_xaxis_spec == CustomXAxisSpec(
        mode="channel",
        resolver="per_source_name",
        source_fid=None,
        channel="speed",
        label="Speed Axis",
    )
    assert w._custom_xlabel == "Speed Axis"
    assert w.inspector.top._combo_xaxis_ch.currentData() == (
        "per_source_name", None, "speed"
    )
    assert w.inspector.top.xaxis_label() == "Speed Axis"
    assert w.inspector.top.tick_density() == (13, 7)
    _assert_pair(w.canvas_time.get_visible_xlim(), view2_xlim)
    _assert_ylims(w, view2_ylims)


def test_range_capture_preserves_applied_xaxis_when_combo_has_unapplied_draft(
    qtbot, qapp, loaded_csv,
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)
    _set_checked(w, "torque")
    _set_channel_xaxis(w, fid, "speed", "Speed Axis")
    state = w.view_manager.get(0)
    w._capture_current_view()
    applied = dict(state.axis_opts["x_axis"])

    combo = w.inspector.top._combo_xaxis_ch
    draft_idx = next(
        i for i in range(combo.count())
        if combo.itemData(i) == ("per_source_name", None, "torque")
    )
    combo.setCurrentIndex(draft_idx)
    assert w.inspector.top.xaxis_label() == "torque"

    w._capture_range_change_into_view(state, w.canvas_time)

    assert state.axis_opts["x_axis"] == applied
    assert state.axis_opts["x_axis"]["channel"] == "speed"
    assert w._custom_xaxis_spec.channel == "speed"


def test_restore_unknown_xaxis_resolver_degrades_to_time(
    qtbot, qapp, loaded_csv,
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)

    w._restore_view_axis_opts({
        "x_axis": {
            "mode": "channel",
            "resolver": "future_resolver",
            "fid": fid,
            "channel": "speed",
            "label": "Saved label",
        }
    })

    assert w._custom_xaxis_spec == CustomXAxisSpec(label="Saved label")
    assert w.inspector.top.xaxis_mode() == "time"
    assert not w.inspector.top._combo_xaxis_ch.isEnabled()


def test_restore_channel_xaxis_auto_label_clears_on_first_time_switch(
    qtbot, qapp, loaded_csv,
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)

    w._restore_view_axis_opts({
        "x_axis": {
            "mode": "channel",
            "resolver": "per_source_name",
            "fid": None,
            "channel": "speed",
            "label": "speed",
        }
    })
    top = w.inspector.top
    assert top.xaxis_mode() == "channel"
    assert top._xlabel_auto_from_channel is True

    top.set_xaxis_mode("time")
    assert top.xaxis_label() == ""


def test_bridge_can_capture_canvas_ranges_without_replacing_controls(
    qtbot, qapp, loaded_csv
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)
    _set_checked(w, "speed")
    w.plot_time()
    qapp.processEvents()

    state = w.view_manager.get(0)
    state.checked = [(fid, "speed")]
    target = _narrow_xlim(w, 0.25, 0.50)
    ylims = _set_distinct_ylims(w, 0.15)

    w._view_bridge.capture_canvas_ranges_into(state, w.canvas_time)

    assert state.checked == [(fid, "speed")]
    assert state.xlim == pytest.approx(target)
    assert set(state.ylims) == set(ylims)


def test_duplicate_current_view_captures_latest_state(qtbot, qapp, loaded_csv):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)

    _set_checked(w, "speed")
    w.plot_time()
    qapp.processEvents()

    assert w.view_manager.get(0).checked == []
    w._on_view_duplicate(0)
    qapp.processEvents()

    assert len(w.view_manager.views) == 2
    assert w.view_manager.active == 1
    assert w.view_manager.get(1).checked == [(fid, "speed")]
    assert _checked_pairs(w) == [(fid, "speed")]


def test_duplicate_inactive_before_active_captures_current_view(qtbot, qapp, loaded_csv):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)

    _set_checked(w, "torque")
    w.plot_time()
    w._capture_current_view()

    w._on_view_new()
    qapp.processEvents()
    w._attach_files_to_focused_view([fid])
    _set_checked(w, "speed")
    w.plot_time()
    qapp.processEvents()

    w._on_view_duplicate(0)
    qapp.processEvents()

    assert len(w.view_manager.views) == 3
    assert w.view_manager.active == 1
    assert w.view_manager.get(1).checked == [(fid, "torque")]
    assert w.view_manager.get(2).checked == [(fid, "speed")]
    assert _checked_pairs(w) == [(fid, "torque")]


def test_delete_inactive_before_active_captures_current_view(
    qtbot, qapp, loaded_csv, monkeypatch
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)
    monkeypatch.setattr(w, "_confirm_view_delete", lambda *_a: True)

    _set_checked(w, "torque")
    w.plot_time()
    w._capture_current_view()

    w._on_view_new()
    qapp.processEvents()
    w._attach_files_to_focused_view([fid])
    _set_checked(w, "speed")
    w.plot_time()
    qapp.processEvents()

    w._on_view_delete(0)
    qapp.processEvents()

    assert len(w.view_manager.views) == 1
    assert w.view_manager.active == 0
    assert w.view_manager.get(0).checked == [(fid, "speed")]
    assert _checked_pairs(w) == [(fid, "speed")]


def test_deleting_page_transition_target_immediately_releases_image_and_fence(
    qtbot, qapp, loaded_csv,
):
    """The actual View deletion route must not leave an old chart cover alive."""
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    w._on_view_new()
    qapp.processEvents()
    source = w.view_manager.get(0)
    target = w.view_manager.get(1)
    token = w.chart_stack.begin_page_transition(
        source_section="time",
        source_view_id=source.view_id,
        target_section="time",
        target_view_id=target.view_id,
        pane_signature=("time", "single"),
    )
    assert token is not None
    fence = _PageTransitionFence()
    assert w.chart_stack.request_page_transition_target(token, (fence,))
    assert w.chart_stack._page_transition_ready_slots
    assert w.chart_stack.page_transition().image_bytes() > 0

    w._on_overflow_view_delete(1)

    assert w.chart_stack.page_transition().image_bytes() == 0
    assert w.chart_stack._page_transition_target is None
    assert w.chart_stack._page_transition_ready_slots == []
    fence.acknowledge(token)
    assert not w.chart_stack.page_transition().is_active()


def test_overflow_view_delete_skips_confirm_and_tab_delete_still_prompts(
    qtbot, qapp, loaded_csv, monkeypatch
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    prompts = []
    monkeypatch.setattr(
        w, "_confirm_view_delete", lambda name: prompts.append(name) or True
    )
    w._on_view_new()
    qapp.processEvents()
    w._on_overflow_view_delete(0)
    qapp.processEvents()
    assert prompts == []
    assert len(w.view_manager.views) == 1

    w._on_view_new()
    qapp.processEvents()
    tab_name = w.view_manager.get(0).name
    w._on_view_delete(0)
    qapp.processEvents()
    assert prompts == [tab_name]
    assert len(w.view_manager.views) == 1


def test_delete_view_cancel_keeps_view(qtbot, qapp, loaded_csv, monkeypatch):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    prompts = []
    monkeypatch.setattr(
        w, "_confirm_view_delete", lambda name: prompts.append(name) or False
    )

    w._on_view_new()
    qapp.processEvents()
    assert len(w.view_manager.views) == 2
    target_name = w.view_manager.get(0).name

    w._on_view_delete(0)
    qapp.processEvents()

    # Cancelling the confirm keeps every view intact.
    assert prompts == [target_name]
    assert len(w.view_manager.views) == 2


def test_delete_view_confirm_copy_defaults_to_cancel(qtbot, qapp, loaded_csv):
    from PyQt5.QtWidgets import QMessageBox

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    w._on_view_new()
    qapp.processEvents()

    boxes = []
    orig_exec = QMessageBox.exec_
    try:
        QMessageBox.exec_ = lambda box: boxes.append(box) or 0
        assert w._confirm_view_delete("视图 1") is False
    finally:
        QMessageBox.exec_ = orig_exec

    assert len(boxes) == 1
    box = boxes[0]
    # windowTitle() is intentionally not asserted: macOS renders QMessageBox as
    # a native alert and reads the title back as "" (same quirk the batch-cancel
    # test hits). Body text + buttons are reliable across platforms.
    assert "视图 1" in box.text()
    assert box.defaultButton().text() == "取消"
    labels = {b.text() for b in box.buttons()}
    assert {"删除", "取消"} <= labels


def _register_dense_source(w, qapp, n_ch=2, n_points=1_000_000, fs=20_000.0):
    """Register a synthetic EPS source through the product load path.

    Mirrors ``docs/analyzer/verify/2026-08-15-view-switch-quality-probes/
    probes/probe_mainwindow_view_switch.py`` so this test sits on the same
    geometry the real-machine baseline was measured on.
    """
    import numpy as np
    import pandas as pd

    t = np.arange(n_points, dtype=np.float64) / fs
    names = ["方向盘扭矩", "电机转速", "电机扭矩", "Rack Force"][:n_ch]
    cols = {"Time": t}
    for i, name in enumerate(names):
        cols[name] = 100.0 * np.sin(2.0 * np.pi * (0.5 + 0.1 * i) * t)
    w._register_file_data(
        "probe.mf4", pd.DataFrame(cols), ["Time", *names],
        {n: "Nm" for n in names},
    )
    fid = next(iter(w.files))
    w._on_source_load_finished([fid])
    qapp.processEvents()
    return fid, names


def _visible_line_state(canvas):
    """Per visible line: drawn envelope points + the recorded ink reading."""
    out = {}
    for ck, _name, (_axis, line) in canvas._channel_lines.composite_items():
        pdi = getattr(line, "plot_data_item", None)
        if pdi is None or not pdi.isVisible():
            continue
        xd, _ = pdi.getData()
        out[ck] = {
            "points": 0 if xd is None else int(len(xd)),
            "ink": canvas._line_ink_state.get(ck),
        }
    return out


def test_overlay_round_trip_keeps_ink_and_buckets(qtbot, qapp):
    """Product path for spec §1.2 defect A (view-switch quality settlement).

    An overlay View that is affordable on first visit must stay affordable
    after switching away and back. Before the restore transaction the round
    trip measured ink against the placeholder Y that
    ``plot_channels(defer_first_frame=True)`` leaves behind, which refused AA
    with ``high-ink``, cut the envelope bucket count, and admitted lines to
    the raster path — none of it self-healing.
    """
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1400, 820)
    w.show()
    qtbot.waitExposed(w)
    fid, names = _register_dense_source(w, qapp)
    canvas = w.canvas_time

    # View 1: one channel, windowed to the middle 20% of the recording.
    w.chart_stack.set_plot_mode("overlay")
    w.navigator.set_checked_channels([(fid, names[0])])
    w.plot_time()
    qapp.processEvents()
    xl = canvas.get_visible_xlim()
    span = xl[1] - xl[0]
    canvas.restore_visible_xlim((xl[0] + span * 0.4, xl[0] + span * 0.6))
    # Let the 40 ms settle debounce land so the baseline is measured on the
    # same settled layout the restore transaction settles on (axis label width
    # feeds the bucket count).
    qtbot.wait(150)
    w._capture_current_view()
    first = _visible_line_state(canvas)
    first_status = canvas.quality_status()
    assert first
    assert first_status.get("block_reason") != "high-ink", (
        "premise: this overlay is affordable on first visit"
    )
    assert not canvas._ink_raster_admitted, (
        "premise: no line is raster-admitted on first visit"
    )
    for ck, rec in first.items():
        assert rec["ink"] is not None and rec["ink"][1] is False, (
            f"premise: {ck} is under the ink budget on first visit"
        )

    # View 2: a different channel set, so switching back is a full rebuild.
    w._on_view_new()
    qapp.processEvents()
    w._attach_files_to_focused_view([fid])
    w.chart_stack.set_plot_mode("overlay")
    w.navigator.set_checked_channels([(fid, names[1])])
    w.plot_time()
    qapp.processEvents()
    xl = canvas.get_visible_xlim()
    span = xl[1] - xl[0]
    canvas.restore_visible_xlim((xl[0], xl[0] + span * 0.1))
    qapp.processEvents()
    w._capture_current_view()

    for round_idx in range(2):
        w._switch_view(0)
        qapp.processEvents()
        status = canvas.quality_status()
        assert status.get("block_reason") != "high-ink", (
            f"round {round_idx}: switching back reported "
            f"{status.get('block_reason')!r} for a shape that was affordable "
            f"on first visit"
        )
        back = _visible_line_state(canvas)
        assert set(back) == set(first)
        for ck, rec in back.items():
            ref = first[ck]
            assert rec["ink"] is not None
            # Ink is the number all four consequences hang off; against the
            # placeholder Y this read ~460 000 instead of ~8 400.
            assert rec["ink"][0] == pytest.approx(ref["ink"][0], rel=0.05), (
                f"round {round_idx}, {ck}: ink {rec['ink'][0]} is not within "
                f"5% of the first-visit reading {ref['ink'][0]}"
            )
            assert rec["ink"][1] is False, (
                f"round {round_idx}, {ck}: the restored View was judged over "
                f"the ink budget"
            )
            # The ink cap can only ever REDUCE the bucket count, so a cut
            # shows up as a large drop. Exact equality is asserted at canvas
            # level (TestViewRestoreSettlement); here a settled MainWindow
            # layout can legitimately differ by a couple of percent because a
            # debounced post-rebuild refresh lands on a transient axis width —
            # behaviour that predates this transaction and is unrelated to it.
            assert rec["points"] == pytest.approx(ref["points"], rel=0.05), (
                f"round {round_idx}, {ck}: the restored View drew "
                f"{rec['points']} envelope points vs {ref['points']} on first "
                f"visit — the ink budget cut buckets"
            )
        assert not canvas._ink_raster_admitted, (
            f"round {round_idx}: a line was admitted to the raster path"
        )
        w._switch_view(1)
        qapp.processEvents()


def test_close_others_keeps_current_view_id_after_one_confirm(
    qtbot, qapp, loaded_csv, monkeypatch
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    monkeypatch.setattr(w, "_confirm_close_other_views", lambda *_a: True)
    w._on_view_new()
    qapp.processEvents()
    w._on_view_new()
    qapp.processEvents()
    keep = w.view_manager.get(w.view_manager.active)
    keep_id = keep.view_id
    views_events = []
    w.view_manager.views_changed.connect(lambda: views_events.append(1))

    w._on_view_close_others(keep_id)
    qapp.processEvents()

    assert len(w.view_manager.views) == 1
    assert w.view_manager.views[0] is keep
    assert w.view_manager.views[0].view_id == keep_id
    assert views_events == [1]


def test_close_others_cancel_is_zero_mutation(
    qtbot, qapp, loaded_csv, monkeypatch
):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    w._on_view_new()
    qapp.processEvents()
    ids = [view.view_id for view in w.view_manager.views]
    monkeypatch.setattr(w, "_confirm_close_other_views", lambda *_a: False)
    w._on_view_close_others(ids[0])
    qapp.processEvents()
    assert [view.view_id for view in w.view_manager.views] == ids


def test_close_all_resets_to_a_blank_view(
    qtbot, qapp, loaded_csv, monkeypatch
):
    from mf4_analyzer.ui.view_state import is_reusable_blank_view

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    monkeypatch.setattr(w, "_confirm_close_all_views", lambda *_a: True)
    w._on_view_new()
    qapp.processEvents()
    old_ids = [view.view_id for view in w.view_manager.views]
    views_events = []
    w.view_manager.views_changed.connect(lambda: views_events.append(1))

    w._on_view_close_all()
    qapp.processEvents()

    assert len(w.view_manager.views) == 1
    assert w.view_manager.views[0].view_id not in old_ids
    assert is_reusable_blank_view(w.view_manager.views[0])
    assert views_events == [1]


def test_bulk_close_dialog_copy_matches_spec(qtbot, qapp, loaded_csv):
    from PyQt5.QtWidgets import QMessageBox

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    boxes = []
    orig_exec = QMessageBox.exec_
    try:
        QMessageBox.exec_ = lambda box: boxes.append(box) or 0
        assert w._confirm_close_other_views(3, 2, "Road load") is False
        assert w._confirm_close_all_views(4) is False
    finally:
        QMessageBox.exec_ = orig_exec

    others, close_all = boxes
    assert others.text() == "将只保留当前的 View 2「Road load」。"
    assert "其他 View 保存的范围、split 和附件关系会一并移除。" in others.informativeText()
    assert close_all.text() == (
        "完成后保留一个已重置的空白 View，工作区不会变成无 View 状态。"
    )
    assert "全部 View 保存的范围、split 和附件关系会一并移除。" in close_all.informativeText()
    assert {b.text() for b in others.buttons()} >= {"关闭其他", "取消"}
    assert {b.text() for b in close_all.buttons()} >= {"关闭全部", "取消"}
