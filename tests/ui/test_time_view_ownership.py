"""Time panes own View objects across manager mutations and section changes."""
import pytest

from mf4_analyzer.ui.project_io import load_project_from_json
from mf4_analyzer.ui.view_state import ViewState
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_overlay_primary_view_state import _left_axis_channel_name
from tests.ui.test_session_reset_on_last_close import _csv
from tests.ui.test_view_switch_integration import _checked_pairs, _make_loaded_window


SECTIONS = ("fft", "fft_time", "order", "frf")


@pytest.fixture
def window(qapp, qtbot, tmp_path):
    w = _make_loaded_window(qtbot, qapp, _csv(tmp_path / "four.csv"))
    fid = next(iter(w.files))
    m = w.view_manager
    for i, ch in enumerate(("sig", "rpm", "in", "out")):
        if i:
            m.new_view(activate=False)
        state = m.get(i)
        state.attached_file_ids = [fid]
        state.checked = [(fid, ch)]
        state.xlim = (0.1 * (i + 1), 0.5 + 0.1 * i)
        state.axis_opts = {"tick_density": {"x": 8 + i, "y": 5 + i}}
    w._apply_active_view(0)
    qapp.processEvents()
    assert _checked_pairs(w) == [(fid, "sig")]
    return w


def _check(w, channel):
    fid = next(iter(w.files))
    w.navigator.set_checked_channels([(fid, channel)])
    w.channel_list.channels_changed.emit()
    return [(fid, channel)]


def _snapshot(manager):
    return {
        v.view_id: (tuple(v.checked), tuple(v.attached_file_ids), v.xlim)
        for v in manager.views
    }


def _split(w, partner=1):
    w.view_manager.set_split(partner)
    w.chart_stack.set_focused_card(w.chart_stack._secondary_card)
    assert w._focused_view_idx == partner


@pytest.mark.parametrize("action", ["check", "switch", "save", "move_inactive"])
def test_reorder_preserves_view_contents(window, action, tmp_path):
    w = window
    m = w.view_manager
    before = _snapshot(m)
    original = m.get(0)
    if action == "move_inactive":
        w.view_tabbar.reorder_requested.emit(2, 0)
    else:
        w.view_tabbar.reorder_requested.emit(0, 2)
    assert m.active != 0 and m.get(m.active) is original
    if action == "save":
        path = tmp_path / "reordered.tlproj"
        assert w.save_project(path)
        for row in load_project_from_json(path).views:
            checked, attached, limits = before[row["view_id"]]
            assert row["checked"] == [list(pair) for pair in checked]
            assert row["attached_file_ids"] == list(attached)
            assert row["xlim"] == pytest.approx(limits)
    elif action == "check":
        expected = _check(w, "out")
        assert original.checked == expected
        before[original.view_id] = (tuple(expected), *before[original.view_id][1:])
    else:
        w._switch_view(3)
    assert _snapshot(m) == before


def test_reorder_split_keeps_secondary_focus_and_camera(window):
    w = window
    _split(w)
    m = w.view_manager
    peer = m.get(1)
    before = _snapshot(m)
    w.view_tabbar.reorder_requested.emit(1, 3)
    assert m.get(w._focused_view_idx) is peer
    assert w.chart_stack.focused_canvas() is w.chart_stack.secondary_canvas()
    assert _checked_pairs(w) == peer.checked
    assert _snapshot(m) == before


@pytest.mark.parametrize("action", ["delete_other", "delete_peer", "close_others", "keep_third"])
def test_split_deletion_preserves_survivors(window, action, monkeypatch):
    w = window
    m = w.view_manager
    _split(w, 2 if action == "delete_other" else 1)
    before = _snapshot(m)
    if action in ("close_others", "keep_third"):
        monkeypatch.setattr(w, "_confirm_close_other_views", lambda *args: True)
        if action == "keep_third":
            w.chart_stack.set_focused_card(w.chart_stack._time_card)
        w._on_view_close_others(m.get(2 if action == "keep_third" else 0).view_id)
    else:
        w._on_overflow_view_delete(1)
    assert _snapshot(m) == {v.view_id: before[v.view_id] for v in m.views}
    if action != "delete_other":
        assert not w.chart_stack.split_active()
        assert w._focused_view_idx == 0
        assert _checked_pairs(w) == m.get(0).checked
        expected = _check(w, "out")
        assert m.get(0).checked == expected


@pytest.mark.parametrize("action", ["close_views", "close_files", "preserve_ids"])
def test_split_reset_does_not_reuse_old_camera(window, action, monkeypatch):
    w = window
    m = w.view_manager
    m.set_split(1)
    old = m.get(0)
    assert w.canvas_time.get_visible_xlim() is not None
    if action == "close_views":
        monkeypatch.setattr(w, "_confirm_close_all_views", lambda count: True)
        w._on_view_close_all()
    else:
        if action == "preserve_ids":
            monkeypatch.setattr(w, "_ultraview_time_view_ids_to_preserve", lambda: [old.view_id])
        w.close_all(force=True)
    assert len(m.views) == 1
    fresh = m.get(0)
    assert fresh is not old
    assert (fresh.view_id == old.view_id) == (action == "preserve_ids")
    assert not fresh.checked and not fresh.attached_file_ids
    assert fresh.xlim is None and not fresh.ylims


def test_partial_close_transfers_focus_to_fresh_slot(window, tmp_path):
    w = window
    old = w.view_manager.get(1)
    _split(w)
    fid = next(iter(w.files))
    w._load_one(_csv(tmp_path / "remaining.csv"))
    wait_for_imports(w)
    old.attached_file_ids = [fid]
    w._project_view_controls(1)
    w._close(fid, force=True)
    new = w.view_manager.get(1)
    assert new is not old and new.view_id == old.view_id
    w._attach_files_to_focused_view(list(w.files))
    expected = _check(w, "out")
    assert new.checked == expected


@pytest.mark.parametrize("focus", [0, 1])
@pytest.mark.parametrize("remove", ["unrelated", "checked", "group"])
def test_close_preserves_each_unaffected_time_picture(
    qapp, qtbot, tmp_path, monkeypatch, focus, remove,
):
    import numpy as np
    import pandas as pd

    for i, rate in enumerate((100, 200, 400)):
        path = tmp_path / f"source{i}.csv"
        t = np.arange(1000) / rate
        pd.DataFrame({"time": t, "speed": np.sin(10 * np.pi * t)}).to_csv(path, index=False)
        if i == 0:
            w = _make_loaded_window(qtbot, qapp, str(path))
        else:
            w._load_one(str(path))
            wait_for_imports(w)
    a, b, c = w.files
    m = w.view_manager
    m.new_view(activate=False)
    for idx, fid in enumerate((a, b)):
        view = m.get(idx)
        view.attached_file_ids = [fid, c]
        view.checked = [(fid, "speed")]
    w._apply_active_view(0)
    m.set_split(1)
    if focus:
        w.chart_stack.set_focused_card(w.chart_stack._secondary_card)
    qapp.processEvents()
    left, right = w.canvas_time, w.chart_stack.secondary_canvas()
    assert left.get_visible_xlim() == pytest.approx((0., 9.99))
    assert right.get_visible_xlim() == pytest.approx((0., 4.995))
    left.set_xlim(0.2, 0.6)
    qapp.processEvents()
    revisions = [can.cursor_data_revision() for can in (left, right)]
    closed = {"unrelated": [c], "checked": [b], "group": [b, c]}[remove]
    monkeypatch.setattr(w, "_confirm_global_file_close", lambda *a, **k: True)
    w.navigator.file_group_close_requested.emit(closed)
    qapp.processEvents()
    assert set(w.files) == {a, b, c} - set(closed)
    assert w._focused_view_idx == focus
    assert _checked_pairs(w) == m.get(focus).checked
    assert left.has_plotted_result() and left.cursor_data_revision() == revisions[0]
    assert left.get_visible_xlim() == pytest.approx((0.2, 0.6))
    if b in closed:
        assert not right.has_plotted_result()
        assert not m.get(1).checked
    else:
        assert right.has_plotted_result() and right.cursor_data_revision() == revisions[1]
        assert right.get_visible_xlim() == pytest.approx((0., 4.995))


@pytest.mark.parametrize("action", ["wwt_reuse", "open_project"])
def test_replacement_immediately_accepts_checks(window, action, tmp_path):
    w = window
    m = w.view_manager
    if action == "wwt_reuse":
        m.reset_to_single_default()
        old = m.get(0)
        state = ViewState("Imported", old.tab_color, attached_file_ids=list(w.files))
        m.insert_states([state], reuse_blank=True)
    else:
        old = m.get(0)
        path = tmp_path / "restore.tlproj"
        assert w.save_project(path)
        w.open_project(path)
        wait_for_imports(w)
    assert m.get(0) is not old
    expected = _check(w, "rpm")
    assert m.get(0).checked == expected


@pytest.mark.parametrize("section", SECTIONS)
@pytest.mark.parametrize("secondary", [False, True])
def test_analysis_density_changes_only_last_time_owner(window, qapp, section, secondary):
    w = window
    m = w.view_manager
    if secondary:
        _split(w)
    target = m.get(int(secondary))
    canvas = w.chart_stack.focused_canvas()
    primary_density = w.canvas_time._tick_density_controller.density
    w._on_mode_changed(section)
    qapp.processEvents()
    expected = [v.to_dict() for v in m.views]
    expected[int(secondary)]["axis_opts"]["tick_density"] = {"x": 17, "y": 4}
    w.inspector.tick_density_changed.emit(17, 4)
    assert [v.to_dict() for v in m.views] == expected
    assert canvas._tick_density_controller.density == (17, 4)
    if secondary:
        assert w.canvas_time._tick_density_controller.density == primary_density
    w._on_mode_changed("time")
    qapp.processEvents()
    assert w.chart_stack.focused_canvas() is canvas
    assert canvas._tick_density_controller.density == (17, 4)
    assert _checked_pairs(w) == target.checked


@pytest.mark.parametrize("section", SECTIONS)
def test_analysis_left_axis_keeps_time_camera(window, qapp, section):
    w = window
    fid = next(iter(w.files))
    state = w.view_manager.get(0)
    state.checked = [(fid, "sig"), (fid, "rpm")]
    state.plot_mode = "overlay"
    w._apply_active_view(0)
    limits = w.canvas_time.get_visible_xlim()
    w._on_mode_changed(section)
    qapp.processEvents()
    before = state.to_dict()
    before["overlay_primary"] = [fid, "rpm"]
    w.navigator.primary_channel_requested.emit(fid, "rpm")
    assert state.to_dict() == before
    assert w.canvas_time.get_visible_xlim() == pytest.approx(limits)
    w._on_mode_changed("time")
    qapp.processEvents()
    assert _left_axis_channel_name(w.canvas_time).endswith("rpm")
    assert w.canvas_time.get_visible_xlim() == pytest.approx(limits)


def test_analysis_visibility_rejected_without_dirtying_project(window):
    w = window
    w._on_mode_changed("order")
    state = w.view_manager.get(0)
    before = state.to_dict()
    revision = w._project_dirty.revision
    w._on_time_channel_visibility_changed(*state.checked[0], False)
    assert state.to_dict() == before
    assert w._project_dirty.revision == revision


@pytest.mark.parametrize("hidden", [False, True])
def test_close_one_of_two_plotted_sources_keeps_zoom(window, qapp, tmp_path, hidden):
    w = window
    w._load_one(_csv(tmp_path / "second.csv"))
    wait_for_imports(w)
    a, b = w.files
    state = w.view_manager.get(0)
    state.attached_file_ids = [a, b]
    state.checked = [(a, "sig"), (b, "sig")]
    w._apply_active_view(0)
    w.canvas_time.set_xlim(0.2, 0.5)
    qapp.processEvents()
    if hidden:
        w._on_mode_changed("fft")
        qapp.processEvents()
    w._close(b, force=True)
    if hidden:
        w._on_mode_changed("time")
    qapp.processEvents()
    assert state.checked == _checked_pairs(w) == [(a, "sig")]
    assert w.canvas_time.has_plotted_result()
    assert w.canvas_time.get_visible_xlim() == pytest.approx((0.2, 0.5))
