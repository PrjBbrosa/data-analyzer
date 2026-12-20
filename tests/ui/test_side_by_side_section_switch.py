"""The visible page and the remembered destination both govern presentation."""
from itertools import permutations, product

import pytest

from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_OFF
from tests.ui.test_view_switch_integration import _make_loaded_window, _set_checked


@pytest.fixture
def win(qtbot, qapp, loaded_csv):
    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    w.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    _set_checked(w, "speed")
    w.plot_time()
    w._capture_current_view()
    yield w
    w._project_dirty.mark_saved()


def split_time(w, qapp):
    w._on_view_new()
    w._attach_files_to_focused_view(list(w.files))
    _set_checked(w, "torque")
    w.plot_time()
    w.view_manager.set_split(0)
    qapp.processEvents()
    assert w.chart_stack.split_active()


def test_return_to_split_time_never_starts_single_page_watchdog(win, qapp, monkeypatch):
    split_time(win, qapp)
    stack = win.chart_stack
    win._on_mode_changed("fft")
    qapp.processEvents()
    stack.set_page_transition_motion_policy(POLICY_LIGHT)
    controller = stack.page_transition()
    captures = []
    original = controller.capture_local_endpoint

    def capture(*a, **kw):
        captures.append(1)
        return original(*a, **kw)

    monkeypatch.setattr(controller, "capture_local_endpoint", capture)
    win._on_mode_changed("time")
    assert stack.split_active()
    assert not captures and controller.image_bytes() == 0
    qapp.processEvents()
    assert stack.stack.updatesEnabled()
    assert not controller.is_pending()


def test_layout_admission_matrix(win, qapp, monkeypatch):
    """Actually mount both ends of every edge, including remembered peers."""
    sections = ("time", "fft", "fft_time", "order", "frf")
    stack = win.chart_stack
    stack.set_page_transition_motion_policy(POLICY_LIGHT)
    comp = win._comparison()
    managers = {"time": win.view_manager, **win.analysis_managers}
    for mgr in managers.values():
        mgr.new_view(activate=False)
    starts = []
    stack.page_transition().transition_started.connect(starts.append)
    captures = []
    controller = stack.page_transition()
    original = controller.capture_local_endpoint

    def capture(*args, **kwargs):
        captures.append(stack.current_mode())
        return original(*args, **kwargs)

    monkeypatch.setattr(controller, "capture_local_endpoint", capture)

    def mounted(mode):
        if mode == "time":
            return stack.split_active()
        return any(card.canvas.isVisible() for card in win._analysis_page(mode).peer_cards())

    for src, dst in permutations(sections, 2):
        for left, right in product((False, True), repeat=2):
            label = src, dst, left, right
            win.toolbar._set_mode(src)
            qapp.processEvents()
            if src == "time":
                win.view_manager.set_split(1 if left else None)
            elif left:
                mgr = managers[src]
                assert win.open_comparison(src, mgr.get(0).view_id, mgr.get(1).view_id)
            else:
                win.close_comparison(src)
            if dst == "time":
                win.view_manager.set_split(1 if right else None)
            else:
                mgr = managers[dst]
                host_id = mgr.get(0).view_id
                win._suspend_comparison_display(dst)
                if right:
                    assert comp.begin(dst, host_id, mgr.get(1).view_id)
                    comp.suspend(dst)
                else:
                    comp.drop_host(dst, host_id)
            qapp.processEvents()
            assert mounted(src) == left, label
            win.toolbar._set_mode(dst)
            qapp.processEvents()
            assert mounted(dst) == right, label
            assert stack.current_mode() == win.inspector.current_mode() == dst, label
            assert not starts and not captures, label
            assert not controller.image_bytes() and not stack.section_display.pending, label
            assert stack.stack.updatesEnabled(), label


@pytest.mark.parametrize("section", ["fft", "fft_time", "order", "frf"])
def test_mounted_comparison_is_direct_in_both_directions(win, section, qapp):
    stack = win.chart_stack
    win._on_mode_changed(section)
    qapp.processEvents()
    mgr = win.analysis_managers[section]
    mgr.new_view(activate=False)
    assert win.open_comparison(section, mgr.get(0).view_id, mgr.get(1).view_id)
    page = win._analysis_page(section)
    assert page.pane_count() == 1 and page.peer_cards()
    stack.set_page_transition_motion_policy(POLICY_LIGHT)
    starts = []
    stack.page_transition().transition_started.connect(starts.append)
    for mode in ("time", section):
        win._on_mode_changed(mode)
        assert stack.page_transition().image_bytes() == 0
        qapp.processEvents()
        assert stack.stack.updatesEnabled()
    assert page.peer_cards()[0].canvas.isVisible()
    page.tabbar.switch_requested.emit(1)
    qapp.processEvents()
    assert mgr.active == 1 and not starts


@pytest.mark.parametrize("secondary", [False, True])
def test_split_time_reuses_both_and_only_rebuilds_changed_side(
    win, qapp, qtbot, monkeypatch, secondary,
):
    split_time(win, qapp)
    stack = win.chart_stack
    stack.set_focused_card(stack._secondary_card if secondary else stack._time_card)
    qapp.processEvents()
    canvases = win.canvas_time, stack.secondary_canvas()
    calls = []
    original = win._plot_time_on_canvas

    def plot(canvas, *args, **kwargs):
        calls.append(canvas)
        return original(canvas, *args, **kwargs)

    monkeypatch.setattr(win, "_plot_time_on_canvas", plot)
    win._on_mode_changed("fft")
    qapp.processEvents()
    win._on_mode_changed("time")
    qapp.processEvents()
    assert calls == []
    assert stack.focused_canvas() is canvases[int(secondary)]
    assert all(c.has_plotted_result() for c in canvases)
    win._on_mode_changed("fft")
    qapp.processEvents()
    win.view_manager.get(0).plot_mode = "overlay"
    # A correct plot call and a nonempty grab can both hide a frozen pane.
    # Observe real paints on the rebuilt side, including the next pan.
    peer = canvases[1]
    painted = []
    view_class = type(peer._glw)
    paint = view_class.paintEvent

    def observe(view, event):
        result = paint(view, event)
        if view is peer._glw:
            painted.append(peer.get_visible_xlim())
        return result

    monkeypatch.setattr(view_class, "paintEvent", observe)
    win._on_mode_changed("time")
    qapp.processEvents()
    assert calls == [canvases[1]]
    assert stack.plot_mode_for_canvas(canvases[1]) == "overlay"
    assert stack.focused_canvas() is canvases[int(secondary)]
    assert win.navigator.get_checked_channels()[0][1] == ("speed" if secondary else "torque")
    assert all(c._glw.viewport().updatesEnabled() for c in canvases)
    qtbot.waitUntil(lambda: peer.get_visible_xlim() in painted)
    lo, hi = peer.get_visible_xlim()
    painted.clear()
    peer.axes_list[0].plot_item.vb.translateBy(x=(hi - lo) * 0.08)
    assert peer.get_visible_xlim() != (lo, hi)
    qtbot.waitUntil(lambda: peer.get_visible_xlim() in painted)


def test_redirect_and_failure_release_only_owned_updates(win, qapp, monkeypatch):
    split_time(win, qapp)
    stack = win.chart_stack
    win._on_mode_changed("fft")
    win._on_mode_changed("time")
    win._on_mode_changed("order")
    qapp.processEvents()
    assert stack.current_mode() == "order"
    assert stack.stack.updatesEnabled()
    assert not stack.section_display.pending

    def fail(*args):
        raise ValueError("layout failure")

    monkeypatch.setattr(win, "_project_view_controls", fail)
    with pytest.raises(ValueError, match="layout failure"):
        win._on_mode_changed("time")
    assert stack.stack.updatesEnabled()
    assert not stack.section_display.pending
    stack.stack.setUpdatesEnabled(False)
    try:
        win._on_mode_changed("fft")
        qapp.processEvents()
        assert not stack.stack.updatesEnabled()
    finally:
        stack.stack.setUpdatesEnabled(True)


def test_quality_waits_for_natural_paint_then_yields_between_busy_panes(
    win, qapp, qtbot, monkeypatch,
):
    split_time(win, qapp)
    stack = win.chart_stack
    display = stack.section_display
    first, second = stack._transition_target_canvases("time")
    released = []
    busy = [True]
    for canvas in (first, second):
        def observe(token, owner=canvas, release=canvas.release_discrete_quality):
            released.append(owner)
            release(token)
        monkeypatch.setattr(canvas, "release_discrete_quality", observe)
    monkeypatch.setattr(first, "section_quality_pending", lambda: busy[0])
    generation = display.reset()
    display.begin([first, second])
    display.commit(generation)
    assert stack.stack.updatesEnabled() and not released
    qtbot.waitUntil(lambda: bool(released))
    assert released == [first]
    busy[0] = False
    qtbot.waitUntil(lambda: len(released) == 2)
    display.reset()
    assert released == [first, second]


def test_old_request_cannot_unfreeze_next_page(win, qapp):
    split_time(win, qapp)
    stack = win.chart_stack
    display = stack.section_display
    old = display.reset()
    display.begin(stack._transition_target_canvases("time"))
    latest = display.reset()
    display.begin(stack._transition_target_canvases("time"))
    display.commit(old)
    assert not stack.stack.updatesEnabled()
    display.commit(latest)
    assert stack.stack.updatesEnabled()
    win.hide()
    assert not display.pending and not display._held and not display._waiting


@pytest.mark.parametrize("mode", ["fft", "fft_time", "order", "frf"])
def test_return_projects_only_the_final_peer(win, qapp, mode, monkeypatch):
    win._on_mode_changed(mode)
    qapp.processEvents()
    mgr = win.analysis_managers[mode]
    mgr.new_view(activate=False)
    host, peer = mgr.get(0), mgr.get(1)
    assert win.open_comparison(mode, host.view_id, peer.view_id)
    assert win.focus_comparison(mode, peer.view_id)
    win._on_mode_changed("time")
    qapp.processEvents()
    calls = []
    project = win._project_analysis_attachments

    def capture(section, view):
        calls.append(view.view_id)
        return project(section, view)

    monkeypatch.setattr(win, "_project_analysis_attachments", capture)
    win._on_mode_changed(mode)
    qapp.processEvents()
    assert calls == [peer.view_id]
    assert win._analysis_state_for_dispatch(mode) is peer


def test_teardown_never_shows_an_inactive_hint_as_a_window(win, qapp):
    win._on_mode_changed("fft")
    qapp.processEvents()
    mgr = win.analysis_managers["fft"]
    mgr.new_view(activate=False)
    assert win.open_comparison("fft", mgr.get(0).view_id, mgr.get(1).view_id)
    old_bar = win._status_hint_bar
    win._on_mode_changed("time")
    qapp.processEvents()
    current = win._status_hint_bar
    win._teardown_comparison_display()
    qapp.processEvents()
    assert not old_bar.isVisible()
    assert old_bar.window() is win
    assert current.isVisible()
    win._on_mode_changed("fft")
    qapp.processEvents()
    assert win._status_hint_bar is old_bar and old_bar.isVisible()
    assert not current.isVisible()
