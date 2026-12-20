"""Repeated labels must follow the source and the displayed View through reuse."""
import json

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui_kit.motion import POLICY_OFF


def _source(index, offset=0):
    t = np.arange(500, dtype=float) * (0.01, 0.02)[index]
    return pd.DataFrame({"Time": t + index, "Speed": t + 10 * index + offset})


@pytest.mark.parametrize("reverse", [False, True])
def test_split_speed_sources_and_replacement(qapp, qtbot, monkeypatch, reverse):
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1400, 820)
    w.show()
    qtbot.waitExposed(w)
    w.chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    units = ("rpm", "m/s")
    order = (1, 0) if reverse else (0, 1)
    for i in order:
        w._register_file_data(f"speed{i}.csv", _source(i), ["Time", "Speed"],
                              {"Speed": units[i]})
    fids = list(w.files)
    w._on_source_load_finished(fids)
    qapp.processEvents()
    manager = w.view_manager
    manager.new_view(activate=False)
    owners = manager.get(0), manager.get(1)
    for state, fid in zip(owners, fids):
        state.attached_file_ids = [fid]
        state.checked = [(fid, "Speed")]
    w._apply_active_view(0)
    manager.set_split(1)
    qapp.processEvents()
    panes = w.canvas_time, w.chart_stack.secondary_canvas()

    def check(replaced=False):
        for n, (canvas, fid, i) in enumerate(zip(panes, fids, order)):
            expected = _source(i, 2 if replaced and n else 0)
            (key, _, arrays), = canvas.channel_data.composite_items()
            assert json.loads(key) == [fid, w.files[fid].get_prefixed_channel("Speed")]
            np.testing.assert_array_equal(arrays[0], expected.Time)
            np.testing.assert_array_equal(arrays[1], expected.Speed)
            (_, _, stats), = canvas.get_statistics().composite_items()
            assert stats["mean"] == pytest.approx(expected.Speed.mean())
            reading, = canvas._cursor.evaluate_single_cursor(expected.Time[20])
            assert reading.current_value == pytest.approx(expected.Speed[20])
            assert stats["unit"] == units[i]

    check()
    w.chart_stack.set_focused_card(w.chart_stack._secondary_card)
    w.view_tabbar.reorder_requested.emit(1, 0)
    qapp.processEvents()
    assert manager.get(w._focused_view_idx) is owners[1]
    check()
    w._on_mode_changed("fft")
    qapp.processEvents()
    # Same fid and channel label. Only the peer's underlying table changes.
    fd = w.files[fids[1]]
    monkeypatch.setattr(fd, "data", _source(order[1], 2))
    calls = []
    plot = w._plot_time_on_canvas

    def count(canvas, *args, **kwargs):
        calls.append(canvas)
        return plot(canvas, *args, **kwargs)

    monkeypatch.setattr(w, "_plot_time_on_canvas", count)
    w._on_mode_changed("time")
    qapp.processEvents()
    assert calls == [panes[1]]
    check(replaced=True)
    w._project_dirty.mark_saved()


def test_progress_during_assembly_cannot_clear_new_token_or_lose_last_view(
    qapp, qtbot, monkeypatch, tmp_path,
):
    from tests.ui.test_view_switch_reentrancy import _seed_view, _visible_channels, _window

    w = _window(qtbot, qapp)
    t = np.arange(500, dtype=float) / 100
    df = pd.DataFrame({"Time": t, "A": t, "B": 2 * t, "C": -t})
    w._register_file_data(str(tmp_path / "views.csv"), df, list(df), {})
    fid, = w.files
    w._on_source_load_finished([fid])
    for name in ("A", "B", "C"):
        _seed_view(w, qapp, fid, [name], new_view=name != "A")
    update = w._update_compute_progress
    newer = []

    def advance(*args, **kwargs):
        if not newer and kwargs["label"] == "绘图 · 准备":
            assert w._time_render.busy
            w._switch_view(0)
            w._switch_view(1)
            newer.append(w._begin_compute_progress("new", process_events=False))
        return update(*args, **kwargs)

    monkeypatch.setattr(w, "_update_compute_progress", advance)
    w.plot_time(user_initiated=True)
    assert len(newer) == 1
    assert w._active_compute_progress_token is newer[0]
    qapp.processEvents()
    assert w.view_manager.active == 1
    assert _visible_channels(w.canvas_time) == ["B"]
    assert w._active_compute_progress_token is newer[0]
    w._finish_compute_progress(token=newer[0])
    w._project_dirty.mark_saved()
    assert w.close()
    qapp.processEvents()
    assert not w._time_render.busy
    assert w._time_render.pending_view_id is None and not w._time_render.drain_scheduled
