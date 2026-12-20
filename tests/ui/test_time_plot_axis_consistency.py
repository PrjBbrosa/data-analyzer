"""Progress callbacks must not publish a curve under another axis or View."""
import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import QTimer

from mf4_analyzer.ui.main_window import MainWindow, view_activation
from mf4_analyzer.ui.main_window.file_scope_follow import FollowPrefs
from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec


@pytest.fixture
def window(qapp, qtbot, monkeypatch, tmp_path):
    w = MainWindow()
    qtbot.addWidget(w)
    monkeypatch.setattr(w, "_prompt_unsaved_project", lambda: "discard")
    w.show()
    i = np.arange(200, dtype=float)
    df = pd.DataFrame({"Time": i * .01, "Angle": i + 100, "Torque": i * .5})
    w._register_file_data(str(tmp_path / "axis.csv"), df, list(df), {"Angle": "deg"})
    fid, = w.files
    w._on_source_load_finished([fid])
    w.navigator.set_checked_channels([(fid, "Torque")])
    w.plot_time()
    qapp.processEvents()
    w._capture_current_view()
    yield w
    w._project_dirty.mark_saved()


def _select_angle(w):
    top = w.inspector.top
    top.set_xaxis_mode("channel")
    w._on_xaxis_mode_changed("channel")
    top.set_xaxis_channel_data(("per_source_name", None, "Angle"))


@pytest.mark.parametrize("apply", ["internal", "button", "double_apply"])
def test_progress_axis_change_is_consistent_on_first_delivery(window, qapp, monkeypatch, apply):
    w = window
    canvas = w.canvas_time
    state = w.view_manager.get(0)
    state.xlim = (.3, .8)
    if apply != "internal":
        _select_angle(w)
    seen = []
    original = canvas.try_apply_selection_delta

    def deliver(rows, **kw):
        seen.append((rows[0][2][:3].tolist(), canvas._cursor._x_axis_context,
                     kw["render_context_key"]))
        return original(rows, **kw)

    def change():
        seen.append(w._time_render.busy)
        if apply != "internal":
            w.inspector.top.btn_apply_xaxis.click()
            if apply == "double_apply":
                w.inspector.top.btn_apply_xaxis.click()
        else:
            w._custom_xaxis_spec = CustomXAxisSpec(
                mode="channel", resolver="per_source_name", channel="Angle", label="Angle",
            )

    monkeypatch.setattr(canvas, "try_apply_selection_delta", deliver)
    QTimer.singleShot(0, change)
    w.inspector.plot_time_requested.emit()
    qapp.processEvents()
    busy, (xs, cursor, key) = seen
    assert busy is True and xs == [100, 101, 102]
    assert (cursor.mode, cursor.identity, cursor.unit) == ("channel", (None, "Angle"), "deg")
    assert key[0] == ("channel", "per_source_name", None, "Angle")
    assert key == canvas._selection_context_key == w._last_time_render_context_by_canvas[id(canvas)]
    assert canvas.axes_list[0].get_xlabel() == "Angle (deg)"
    if apply != "internal":
        assert state.axis_opts["x_axis"] == w._custom_xaxis_spec.to_axis_opts()
        assert state.xlim is None
    w.plot_time()
    assert canvas._last_selection_delta["applied"]


def _queue_new_view(w, monkeypatch, inherit):
    monkeypatch.setattr(view_activation, "defer_new_view_activation_after_pointer_release",
                        lambda: True)
    w.navigator.set_follow_prefs(FollowPrefs(inherit_on_new_view=inherit))
    _select_angle(w)
    w.inspector.top.btn_apply_xaxis.click()
    w._on_view_new()
    assert w.view_manager.active == 0
    return w.view_manager.get(1)


@pytest.mark.parametrize("inherit", [False, True])
def test_new_view_during_plot_waits_for_old_canvas_then_activates_by_owner(
    window, qapp, monkeypatch, inherit,
):
    w = window
    m = w.view_manager
    old = m.get(0)
    target = _queue_new_view(w, monkeypatch, inherit)
    switches = []
    m.active_changed.connect(switches.append)
    w.inspector.plot_time_requested.emit()
    assert switches == []
    assert m.get(m.active) is old
    assert w.canvas_time._cursor._x_axis_context.mode == "channel"
    m.reorder(1, 0)
    qapp.processEvents()
    assert switches == [0]
    assert m.get(m.active) is target
    assert target.attached_file_ids == (list(w.files) if inherit else [])
    assert not w.navigator.get_checked_channels()
    assert not list(w.canvas_time._channel_lines.composite_items())
    assert old.axis_opts["x_axis"]["channel"] == "Angle"


@pytest.mark.parametrize("action", ["replace", "close", "newer_switch", "idle_switch"])
def test_new_view_callback_cannot_reactivate_retired_or_cancelled_target(
    window, qapp, monkeypatch, action,
):
    w = window
    m = w.view_manager
    target = _queue_new_view(w, monkeypatch, True)
    if action == "replace":
        m.reset_view_to_default(1, preserve_view_id=True)
    elif action == "close":
        assert w.close()
    elif action == "idle_switch":
        w._switch_view(0)
    else:
        QTimer.singleShot(0, lambda: w._switch_view(0))
        w.plot_time(user_initiated=True)
    qapp.processEvents()
    assert m.active == 0
    if action in ("newer_switch", "idle_switch"):
        assert target.attached_file_ids == list(w.files)
    else:
        assert not target.attached_file_ids
        assert not m.get(1).attached_file_ids


@pytest.mark.parametrize("action", ["replace", "delete", "close", "reset_session"])
def test_superseded_inheritance_drops_retired_targets(window, qapp, monkeypatch, action):
    w = window
    m = w.view_manager
    skipped = _queue_new_view(w, monkeypatch, True)
    w._on_view_new()
    latest = m.get(2)
    if action == "replace":
        m.reset_view_to_default(1, preserve_view_id=True)
    elif action == "delete":
        m.delete_view(1)
    elif action == "close":
        assert w.close()
    else:
        w._invalidate_session_owned_deferred_work()
    qapp.processEvents()
    assert not skipped.attached_file_ids
    if action in ("close", "reset_session"):
        assert m.active == 0
        assert not latest.attached_file_ids
    else:
        assert m.get(m.active) is latest
        assert latest.attached_file_ids == list(w.files)
        if action == "replace":
            assert not m.get(1).attached_file_ids


def test_pending_views_only_inherit_sources_still_open(
    window, qapp, monkeypatch, loaded_csv,
):
    from tests._helpers.import_tasks import wait_for_imports

    w = window
    w._load_one(loaded_csv)
    wait_for_imports(w)
    keep, closing = w.files
    assert w.view_manager.get(0).attached_file_ids == [keep, closing]
    skipped = _queue_new_view(w, monkeypatch, True)
    w._on_view_new()
    w._close(closing, force=True)
    qapp.processEvents()
    assert skipped.attached_file_ids == [keep]
    assert w.view_manager.get(2).attached_file_ids == [keep]
    assert w.navigator.get_attached_file_ids() == [keep]


def test_explicit_switch_to_replacement_wins_without_inheriting_retired_files(
    window, qapp, monkeypatch,
):
    w = window
    m = w.view_manager
    retired = _queue_new_view(w, monkeypatch, True)
    m.reset_view_to_default(1, preserve_view_id=True)
    replacement = m.get(1)
    assert replacement is not retired and replacement.view_id == retired.view_id
    w._switch_view(1)
    qapp.processEvents()
    assert m.get(m.active) is replacement
    assert not retired.attached_file_ids
    assert not replacement.attached_file_ids
    assert not w.navigator.get_attached_file_ids()
