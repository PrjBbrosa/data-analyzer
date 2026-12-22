import pytest
from PyQt5.QtCore import Qt

from tests.ui.test_view_switch_integration import (
    _assert_pair,
    _checked_pairs,
    _fid,
    _make_loaded_window,
    _narrow_xlim,
    _set_channel_xaxis,
    _set_checked,
    _set_distinct_ylims,
    _set_range,
    _set_ticks,
)


def _line_names(canvas):
    return list(getattr(canvas, "_channel_lines", {}) or {})


def _has_channel(canvas, channel):
    return any(channel in name for name in _line_names(canvas))


def _shows_channel(canvas, channel):
    """True when the channel's curve is actually drawn on the canvas.

    ``_has_channel`` only asks whether a curve object is BOUND. Since the
    selection-delta fast path (5a565fc) an eye toggle keeps the bound curve
    and merely flips ``PlotDataItem.setVisible``, so membership alone no
    longer answers "is it on screen".
    """
    for _ck, name, (_handle, line) in canvas._channel_lines.composite_items():
        if channel not in name:
            continue
        pdi = getattr(line, "plot_data_item", None)
        if pdi is not None and pdi.isVisible():
            return True
    return False


def _assert_canvas_ylims(canvas, expected):
    actual = canvas.get_visible_ylims()
    assert set(actual) == set(expected)
    for key, pair in expected.items():
        assert actual[key] == pytest.approx(pair)


def _make_speed_vs_torque_views(qtbot, qapp, loaded_csv):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)

    _set_checked(w, "speed")
    w.chart_stack.set_plot_mode("overlay")
    w.chart_stack.set_cursor_mode("single")
    w.inspector.top.set_xaxis_mode("time")
    w.inspector.top.edit_xlabel.setText("Elapsed")
    w._custom_xaxis_fid = None
    w._custom_xaxis_ch = None
    w._custom_xlabel = "Elapsed"
    _set_ticks(w, 8, 5)
    w.plot_time()
    view1_xlim = _narrow_xlim(w, 0.20, 0.62)
    _set_range(w, True, 0.10, 0.90)
    view1_ylims = _set_distinct_ylims(w, 0.10)
    w._capture_current_view()

    w._on_view_new()
    qapp.processEvents()
    # A fresh View starts with an empty file scope (see
    # test_view_channel_scope.test_normal_load_auto_attaches_only_current_view),
    # so the file must be attached before any of its channels can be checked.
    w._attach_files_to_focused_view([fid])

    _set_checked(w, "torque")
    w.chart_stack.set_plot_mode("subplot")
    w.chart_stack.set_cursor_mode("dual")
    _set_channel_xaxis(w, fid, "speed", "Speed Axis")
    _set_ticks(w, 13, 7)
    w.plot_time()
    view2_xlim = _narrow_xlim(w, 0.10, 0.55)
    _set_range(w, True, 0.20, 0.80)
    view2_ylims = _set_distinct_ylims(w, 0.18)
    w._capture_current_view()

    w._switch_view(0)
    qapp.processEvents()

    return w, fid, view1_xlim, view1_ylims, view2_xlim, view2_ylims


def test_directional_merge_only_host_splits(
    qtbot, qapp, loaded_csv
):
    w, _fid_value, view1_xlim, view1_ylims, view2_xlim, view2_ylims = (
        _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    )

    assert w.view_manager.active == 0
    w.view_manager.set_split(1)
    qapp.processEvents()

    assert w.chart_stack.split_active() is True
    assert w.view_manager.split_with == 1
    assert _has_channel(w.canvas_time, "speed")
    assert _has_channel(w.chart_stack.secondary_canvas(), "torque")

    w._switch_view(1)
    qapp.processEvents()

    assert w.chart_stack.split_active() is False
    assert w.view_manager.active == 1
    assert w.view_manager.split_with is None
    assert _has_channel(w.canvas_time, "torque")
    assert not _has_channel(w.canvas_time, "speed")
    _assert_pair(w.canvas_time.get_visible_xlim(), view2_xlim)
    _assert_canvas_ylims(w.canvas_time, view2_ylims)

    w._switch_view(0)
    qapp.processEvents()

    assert w.chart_stack.split_active() is True
    assert w.view_manager.active == 0
    assert w.view_manager.split_with == 1
    assert _has_channel(w.canvas_time, "speed")
    assert _has_channel(w.chart_stack.secondary_canvas(), "torque")
    _assert_pair(w.canvas_time.get_visible_xlim(), view1_xlim)
    _assert_canvas_ylims(w.canvas_time, view1_ylims)
    _assert_pair(w.chart_stack.secondary_canvas().get_visible_xlim(), view2_xlim)
    _assert_canvas_ylims(w.chart_stack.secondary_canvas(), view2_ylims)


def test_tab_leaving_split_settles_and_paints_at_full_width(
    qtbot, qapp, loaded_csv, monkeypatch,
):
    w, *_ = _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    canvas = w.canvas_time
    viewport = canvas._glw.viewport()
    full_width = viewport.width()
    w.view_manager.set_split(1)
    qapp.processEvents()
    assert viewport.width() < full_width
    settled = []
    painted = []
    settle = canvas.settle_view_restore
    graphics = type(canvas._glw)
    paint = graphics.paintEvent

    def record_settle():
        settle()
        settled.append(viewport.width())

    def record_paint(view, event):
        # The outgoing preview can paint before the new View settles.
        if view is canvas._glw and settled:
            painted.append(viewport.width())
        return paint(view, event)

    monkeypatch.setattr(canvas, "settle_view_restore", record_settle)
    monkeypatch.setattr(graphics, "paintEvent", record_paint)
    tabs = w.view_tabbar.tabBar()
    qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(1).center())
    qtbot.waitUntil(lambda: bool(painted) and viewport.width() == full_width)
    assert w.view_manager.active == 1
    assert _shows_channel(canvas, "torque")
    assert settled == [full_width]
    assert set(painted) == {full_width}


def test_tab_reentering_split_settles_both_panes_at_final_width(
    qtbot, qapp, loaded_csv, monkeypatch,
):
    w, *_ = _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    w.view_manager.set_split(1)
    qapp.processEvents()
    tabs = w.view_tabbar.tabBar()
    qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(1).center())
    qapp.processEvents()
    primary, secondary = w.canvas_time, w.chart_stack.secondary_canvas()
    settled = []
    settle = type(primary).settle_view_restore

    def record(canvas, **kwargs):
        settle(canvas, **kwargs)
        settled.append((canvas, canvas._glw.viewport().width(), kwargs.get("defer_aa", False)))

    monkeypatch.setattr(type(primary), "settle_view_restore", record)
    qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(0).center())
    qapp.processEvents()
    assert w.chart_stack.split_active()
    assert settled == [(primary, primary._glw.viewport().width(), True),
                       (secondary, secondary._glw.viewport().width(), False)]
    for canvas in (primary, secondary):
        assert not canvas._resize_settle_timer.isActive()
    # Later external resizes still need the ordinary quiet window.
    w.resize(w.width() + 120, w.height())
    qapp.processEvents()
    assert primary._resize_settle_timer.isActive()


def test_split_render_does_not_pollute_active_view_ui(qtbot, qapp, loaded_csv):
    w, fid, view1_xlim, view1_ylims, _view2_xlim, _view2_ylims = (
        _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    )

    w.view_manager.set_split(1)
    qapp.processEvents()

    assert w.chart_stack.split_active() is True
    assert w.view_manager.active == 0
    assert _checked_pairs(w) == [(fid, "speed")]
    assert w.chart_stack.plot_mode() == "overlay"
    assert w.chart_stack.cursor_mode() == "single"
    assert w.inspector.top.range_enabled() is True
    assert w.inspector.top.range_values() == pytest.approx((0.10, 0.90))
    assert w.inspector.top.xaxis_mode() == "time"
    assert w._custom_xaxis_fid is None
    assert w._custom_xaxis_ch is None
    assert w._custom_xlabel == "Elapsed"
    assert w.inspector.top.xaxis_label() == "Elapsed"
    assert w.inspector.top.tick_density() == (8, 5)
    assert _has_channel(w.canvas_time, "speed")
    assert not _has_channel(w.canvas_time, "torque")
    _assert_pair(w.canvas_time.get_visible_xlim(), view1_xlim)
    _assert_canvas_ylims(w.canvas_time, view1_ylims)


def test_split_secondary_projection_finally_restores_focused_primary(
    qtbot, qapp, loaded_csv, monkeypatch,
):
    """The secondary's control projection is temporary; focused primary wins."""
    w, fid, *_rest = _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    history = []
    original = w.navigator.set_checked_channels

    def _record(checked):
        history.append([(file_id, channel) for file_id, channel in checked])
        return original(checked)

    monkeypatch.setattr(w.navigator, "set_checked_channels", _record)
    w.view_manager.set_split(1)
    qapp.processEvents()

    assert history
    assert history[-1] == [(fid, "speed")]


def test_split_render_preserves_active_cursor_pill(qtbot, qapp, loaded_csv):
    w, _fid_value, _v1_xlim, _v1_ylims, _v2_xlim, _v2_ylims = (
        _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    )
    w.view_manager.get(1).cursor_mode = "off"
    w.chart_stack.set_cursor_mode("single")
    w.chart_stack._pill.set_primary("A=1.0s")
    w.chart_stack._pill.setVisible(True)

    w.view_manager.set_split(1)
    qapp.processEvents()

    assert w.chart_stack.cursor_mode() == "single"
    assert w.chart_stack.cursor_pill_visible() is True
    assert w.chart_stack.cursor_pill_text() == "A=1.0s"


def test_secondary_pane_keeps_its_own_plot_mode_across_switches(
    qtbot, qapp, loaded_csv
):
    w, *_ = _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    cs = w.chart_stack

    # View 0 = speed/overlay, View 1 = torque/subplot.
    w.view_manager.get(0).plot_mode = "overlay"
    w.view_manager.get(1).plot_mode = "subplot"

    assert w.view_manager.active == 0
    w.view_manager.set_split(1)
    qapp.processEvents()

    # primary = View 0 (overlay), secondary = View 1 (subplot).
    assert cs.plot_mode_for_canvas(cs.canvas_time) == "overlay"
    assert cs.plot_mode_for_canvas(cs.secondary_canvas()) == "subplot"

    # Switch to View 1 (source): source opens as single pane with its layout.
    w._switch_view(1)
    qapp.processEvents()
    assert cs.split_active() is False
    assert cs.plot_mode_for_canvas(cs.canvas_time) == "subplot"

    # Switch back to View 0 (host): split returns and each pane keeps its layout.
    w._switch_view(0)
    qapp.processEvents()
    assert cs.split_active() is True
    assert cs.plot_mode_for_canvas(cs.canvas_time) == "overlay"
    assert cs.plot_mode_for_canvas(cs.secondary_canvas()) == "subplot"


def test_split_none_exits(qtbot, qapp, loaded_csv):
    w, _fid_value, _v1_xlim, _v1_ylims, _v2_xlim, _v2_ylims = (
        _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    )

    w.view_manager.set_split(1)
    qapp.processEvents()
    assert w.chart_stack.split_active() is True

    w.view_manager.set_split(None)
    qapp.processEvents()

    assert w.chart_stack.split_active() is False


def test_new_view_does_not_carry_cursor_pill_from_previous_view(
    qtbot, qapp, loaded_csv
):
    """Creating a new view must not inherit the previous view's pill content."""
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    _set_checked(w, "speed")
    w.plot_time()

    w.chart_stack.set_cursor_mode("single")
    w.chart_stack._pill.set_primary("A=5.0s")
    w.chart_stack._pill.setVisible(True)
    qapp.processEvents()

    w._on_view_new()
    qapp.processEvents()

    assert w.chart_stack.cursor_pill_text() == ""
    assert w.chart_stack.cursor_pill_visible() is False


def test_switch_to_cursor_off_view_clears_pill(qtbot, qapp, loaded_csv):
    """Switching to an existing cursor-off view must clear the pill."""
    w, _fid_value, *_ = _make_speed_vs_torque_views(qtbot, qapp, loaded_csv)
    w.chart_stack.set_cursor_mode("single")
    w.chart_stack._pill.set_primary("A=3.0s")
    w.chart_stack._pill.setVisible(True)
    qapp.processEvents()

    w.view_manager.get(1).cursor_mode = "off"

    w._switch_view(1)
    qapp.processEvents()

    assert w.chart_stack.cursor_pill_text() == ""
    assert w.chart_stack.cursor_pill_visible() is False
