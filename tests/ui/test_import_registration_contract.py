"""Publication and target ownership across asynchronous import boundaries."""
from pathlib import Path
from threading import Event

import pytest
from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QSignalSpy

from tests.ui.test_import_coordinator import _csv_file, _csv_result, _main_window


def _groups():
    groups = []
    for name, end in (("left", 2.0), ("right", 8.0)):
        data, _, _ = _csv_result()
        data.columns = ["Time", name]
        data["Time"] = [0.0, end / 2, end]
        groups.append(dict(data=data, channels=["Time", name], units={name: "V"},
                           label_suffix=name, source_metadata={}, channel_metadata={}))
    return groups


def _publication(window):
    top = window.inspector.top
    dirty = window._project_dirty
    return {
        "files": [(fid, id(fd)) for fid, fd in window.files.items()],
        "order": window.navigator_order.file_fids(),
        "channels": window.navigator_order.channel_order_by_fid(),
        "rows": window.navigator.ordered_file_fids(),
        "active": (window._active, window.navigator._active_fid),
        "attached": list(window.view_manager.get(0).attached_file_ids),
        "limits": (top.spin_start.minimum(), top.spin_end.maximum()),
        "range": top.range_values(),
        "dirty": (dirty.is_dirty, dirty.revision, dirty.save_point),
    }


@pytest.mark.parametrize("stage", ["register_file", "_present_registered_file", "_on_file_activated"])
def test_second_source_error_restores_previous_publication(
    qapp, qtbot, monkeypatch, tmp_path, stage,
):
    def broker(method, path, **kwargs):
        return _groups() if method == "load_mat" else _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    terminals = QSignalSpy(window._imports.finished)
    first = window._start_import_paths([_csv_file(tmp_path / name) for name in ("a.csv", "b.csv")])
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert len(window.files) == 2 and not errors
    previous = window.files
    a, b = previous
    assert window._active == b
    if stage != "_on_file_activated":
        window._project_dirty.mark_saved()
    top = window.inspector.top
    top.set_range_values(0.05, 0.15)
    before = _publication(window)
    cache = window.analysis_caches["fft"]
    saved = cache.make_key(b, "sig", {})
    result = object()
    cache.put(saved, result)
    provisional = []
    failure = RuntimeError(f"injected after {stage}")
    owner = window.navigator_order if stage == "register_file" else window
    original = getattr(owner, stage)

    def fail_after_second(fid, *args):
        original(fid, *args)
        new = [key for key in window.files if key not in (a, b)]
        if len(new) == 2 and fid == new[-1]:
            if stage != "register_file":
                assert top.spin_end.maximum() == 8.0
            if stage == "_on_file_activated":
                assert window._active == fid
            for key in new:
                entry = cache.make_key(key, window.files[key].get_signal_channels()[0], {})
                cache.put(entry, object())
                provisional.append(entry)
            raise failure

    monkeypatch.setattr(owner, stage, fail_after_second)
    second = window._start_import_paths([tmp_path / "split.mat"])
    qtbot.waitUntil(lambda: not window._imports.busy)
    qapp.processEvents()
    assert errors == [failure]
    assert [(r[0], r[1]) for r in terminals] == [(first, "success"), (second, "failed")]
    assert window.files is previous
    assert _publication(window) == before
    assert cache.get(saved) is result
    assert len(provisional) == 2 and all(cache.get(key) is None for key in provisional)


def test_persistent_cache_error_rolls_back_all_mat_groups(
    qtbot, monkeypatch, tmp_path, caplog,
):
    import json
    import numpy as np
    from scipy.io import savemat
    from mf4_analyzer.io import DataLoader

    def broker(method, path, *, kwargs=None, **_):
        return getattr(DataLoader, method)(path, **(kwargs or {}))

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window._start_import_paths([_csv_file(tmp_path / "a.csv")])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(window.files) == 1 and not errors
    window._project_dirty.mark_saved()
    before = _publication(window)
    mat = tmp_path / "split.mat"
    savemat(mat, {"time": np.arange(100) * .01, "torque": np.arange(100.),
                  "zeit": np.arange(200) * .02, "rack": np.arange(200.)})
    invalidate = window._invalidate_all_analysis_caches_for_fid
    failure = RuntimeError("cannot present second group")
    failed = []

    def persistent_error(fid):
        if fid in failed:
            raise RuntimeError("second group cleanup failed")
        if len(window.files) == 3 and fid == next(reversed(window.files)):
            failed.append(fid)
            raise failure
        return invalidate(fid)

    monkeypatch.setattr(window, "_invalidate_all_analysis_caches_for_fid", persistent_error)
    terminals = QSignalSpy(window._imports.finished)
    request = window._start_import_paths([mat])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert [(r[0], r[1]) for r in terminals] == [(request, "failed")]
    assert _publication(window) == before
    assert errors == [failure]
    assert "second group cleanup failed" in caplog.text
    project = tmp_path / "after.tlproj"
    assert window.save_project(project)
    assert [Path(f["path_abs"]).name for f in json.loads(project.read_text())["files"]] == ["a.csv"]


def test_reserved_sources_complete_before_activation_and_compatibility_marks_dirty(
    qtbot, monkeypatch, tmp_path,
):
    window, errors = _main_window(qtbot, monkeypatch, None)
    prepared, _ = window._prepare_import_result(tmp_path / "split.mat", _groups(), method="load_mat")
    nav = window.navigator
    activations = QSignalSpy(nav.file_activated)
    changes = QSignalSpy(nav.channel_list.channels_changed)
    activate = window._on_file_activated
    seen = []

    def record(fid):
        seen.append((fid, list(window.files), nav.ordered_file_fids(),
                     nav.signalsBlocked(), nav.channel_list.signalsBlocked()))
        activate(fid)

    monkeypatch.setattr(window, "_on_file_activated", record)
    reserved = ["f17", "f23"]
    dirty = window._project_dirty
    revision = dirty.revision
    assert window._commit_prepared_files(
        prepared, reserved_fids=reserved, mark_dirty=False,
    ) == reserved
    assert seen == [(reserved[-1], reserved, reserved, True, True)]
    assert window.navigator_order.channel_order_by_fid() == {"f17": ["left"], "f23": ["right"]}
    assert window._active == "f23" and nav.file_list_count() == 1
    assert dirty.revision == revision
    fd = window._register_file_data(tmp_path / "single.csv", *_csv_result())
    assert window.files[window._active] is fd
    assert len(window.files) == 3 and len(seen) == 2
    assert dirty.revision == revision + 1 and dirty.is_dirty
    assert not activations and not changes and not errors
    assert not nav.signalsBlocked() and not nav.channel_list.signalsBlocked()


@pytest.mark.parametrize("retire", ["delete", "invalidate_and_reuse_id"])
def test_late_callbacks_leave_reordered_next_request_intact(
    qapp, qtbot, monkeypatch, tmp_path, retire,
):
    first = _csv_file(tmp_path / "first.csv")
    second = tmp_path / "next.mat"
    entered, release = Event(), Event()
    next_entered, next_release = Event(), Event()

    def broker(method, path, **kwargs):
        if Path(path) == first:
            entered.set()
            assert release.wait(5)
            return _csv_result()
        next_entered.set()
        assert next_release.wait(5)
        return _groups()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    manager = window.view_manager
    original = manager.get(0)
    owner = window._imports
    terminals = QSignalSpy(owner.finished)
    first_id = window._start_import_paths([first])
    try:
        qtbot.waitUntil(entered.is_set)
        old = owner._active
        late_progress = old.progress_callback
        if retire == "delete":
            manager.new_view()
            manager.delete_view(0)
        else:
            owner.invalidate_session()
            manager.reset_to_defaults_preserving_ids([original.view_id])
            assert manager.get(0).view_id == original.view_id
        target = manager.get(0)
        assert target is not original
        second_id = window._start_import_paths([second])
        release.set()
        qtbot.waitUntil(next_entered.is_set)
        manager.new_view()
        manager.reorder(0, 1)
        assert manager.get(1) is target and manager.active == 0
        delivered = []

        def deliver_late():
            late_progress(1.0, "old")
            owner._finish(old, "success", None)
            delivered.append(owner.cancel_progress(first_id))

        QTimer.singleShot(0, deliver_late)
        qtbot.waitUntil(lambda: bool(delivered))
        assert delivered == [False] and not window.files
        assert owner._active.request_id == second_id and owner.progress_owned(owner._active)
        assert owner.current_progress.phase != "old"
        assert window._import_progress_token is not None
    finally:
        release.set()
        next_release.set()
        qtbot.waitUntil(lambda: not owner.busy)
    qapp.processEvents()
    assert not errors
    assert [(r[0], r[1]) for r in terminals] == [(first_id, "cancelled"), (second_id, "success")]
    assert len(window.files) == 2 and target.attached_file_ids == list(window.files)
    assert not original.attached_file_ids and not manager.get(0).attached_file_ids
    assert owner.current_progress is None and window._import_progress_token is None


def test_wwt_choice_precedes_registration_and_view_attachment(
    qtbot, monkeypatch, tmp_path,
):
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers import wwt_factory

    path = wwt_factory.channel_xy_with_auxiliaries(tmp_path / "layout.wwt")
    loaded = DataLoader.load_wwt_document(path)
    window, errors = _main_window(qtbot, monkeypatch, lambda *args, **kwargs: loaded)
    manager = window.view_manager
    old = manager.get(0)
    events = []
    insert = manager.insert_states

    def choose(*args):
        assert not window.files and not window.navigator.ordered_file_fids()
        assert manager.get(0) is old and not old.attached_file_ids
        events.append("prompt")
        return True

    def publish(states, **kwargs):
        assert list(window.files) == window.navigator.ordered_file_fids()
        assert len(window.files) == len(loaded.groups)
        for state in states:
            assert state.attached_file_ids and set(state.attached_file_ids) <= window.files.keys()
        events.append("views")
        return insert(states, **kwargs)

    monkeypatch.setattr(window._wwt_import, "_ask_layout", choose)
    monkeypatch.setattr(manager, "insert_states", publish)
    window._start_import_paths([path], notify=False)
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert not errors and events == ["prompt", "views"]
    assert manager.get(0) is not old and not old.attached_file_ids
    assert window._project_dirty.is_dirty


def test_closing_last_source_retires_active_and_queued_imports_despite_ultraview_id(
    qapp, qtbot, monkeypatch, tmp_path,
):
    from mf4_analyzer.ui.ultraview_state import UltraViewRef

    existing, pending, queued, fresh = [
        _csv_file(tmp_path / name) for name in ("old.csv", "pending.csv", "queued.csv", "fresh.csv")
    ]
    entered, release = Event(), Event()
    reads = []

    def broker(method, path, **kwargs):
        reads.append(Path(path))
        if Path(path) == pending:
            entered.set()
            assert release.wait(5)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    owner = window._imports
    window._start_import_paths([existing])
    qtbot.waitUntil(lambda: not owner.busy)
    original = window.view_manager.get(0)
    assert original.attached_file_ids == list(window.files) and window.files
    window._ultraview._apply_add_ref(UltraViewRef("time", original.view_id))
    monkeypatch.setattr(window, "_confirm_last_source_removal", lambda *args, **kwargs: "keep")
    terminals = QSignalSpy(owner.finished)
    active_id = window._start_import_paths([pending])
    try:
        qtbot.waitUntil(entered.is_set)
        queued_id = window._start_import_paths([queued])
        window._close(next(iter(window.files)))
        qapp.processEvents()
        replacement = window.view_manager.get(0)
        assert replacement is not original and replacement.view_id == original.view_id
        assert not window.files and not replacement.attached_file_ids
        fresh_id = window._start_import_paths([fresh])
    finally:
        release.set()
        qtbot.waitUntil(lambda: not owner.busy)
    qapp.processEvents()
    assert not errors
    assert [(r[0], r[1]) for r in terminals] == [
        (active_id, "cancelled"), (queued_id, "cancelled"), (fresh_id, "success"),
    ]
    assert reads == [existing, pending, fresh]
    assert [Path(fd.filepath) for fd in window.files.values()] == [fresh]
    assert window.navigator.ordered_file_fids() == replacement.attached_file_ids == list(window.files)


def _transfer_window(qtbot, monkeypatch, *, block=None):
    from mf4_analyzer.io import DataLoader

    entered, release = Event(), Event()
    notices = []

    def broker(method, path, *, kwargs=None, **_):
        if block is not None and Path(path) == block:
            entered.set()
            assert release.wait(10)
        options = dict(kwargs or {})
        if method == "probe_can_summary":
            path = options.pop("summary")
        return getattr(DataLoader, method)(path, **options)

    window, errors = _main_window(qtbot, monkeypatch, broker)
    monkeypatch.setattr(window, "toast", lambda message, *a, **k: notices.append(message))
    return window, errors, notices, entered, release


def _assert_transferred(terminals, ids, errors, notices):
    assert not errors
    assert [(row[0], row[1]) for row in terminals] == [(key, "success") for key in ids]
    assert not any("取消" in message for message in notices)


@pytest.mark.parametrize("batch", [False, True])
def test_transfer_partial_close_during_import(qtbot, monkeypatch, tmp_path, batch):
    first, second, third, sibling = [
        _csv_file(tmp_path / name) for name in ("1.csv", "2.csv", "3.csv", "c.csv")
    ]
    window, errors, notices, entered, release = _transfer_window(qtbot, monkeypatch, block=second)
    manager, owner = window.view_manager, window._imports
    if not batch:
        window._start_import_paths([first])
        qtbot.waitUntil(lambda: not owner.busy)
    manager.new_view()
    window._start_import_paths([sibling])
    qtbot.waitUntil(lambda: not owner.busy)
    manager.set_active(0)
    original = manager.get(0)
    terminals = QSignalSpy(owner.finished)
    notices.clear()
    manager.views_changed.connect(owner._check_target)
    request_id = window._start_import_paths([first, second, third] if batch else [second])
    try:
        qtbot.waitUntil(entered.is_set)
        window._close(original.attached_file_ids[0], force=True)
        assert manager.get(0) is not original
    finally:
        release.set()
        qtbot.waitUntil(lambda: not owner.busy)
    _assert_transferred(terminals, [request_id], errors, notices)
    remaining = [second, third] if batch else [second]
    assert [Path(fd.filepath) for fd in window.files.values()] == [sibling, *remaining]
    assert manager.get(0).attached_file_ids == list(window.files)[1:]
    assert manager.get(1).attached_file_ids == list(window.files)[:1]
    assert any("已加载" in message for message in notices)


@pytest.mark.parametrize("publication", ["accept", "watchdog", "reject", "exception", "existing"])
def test_transfer_heatmap_blank_during_import(qtbot, monkeypatch, tmp_path, publication):
    from mf4_analyzer.ui.main_window import heatmap_multichannel

    a, b, c = [_csv_file(tmp_path / name) for name in ("a.csv", "b.csv", "c.csv")]
    window, errors, notices, entered, release = _transfer_window(qtbot, monkeypatch, block=b)
    owner = window._imports
    window._start_import_paths([a, c])
    qtbot.waitUntil(lambda: not owner.busy)
    section = "fft_time"
    window.chart_stack.set_mode(section)
    manager, controller = window.analysis_managers[section], window._heatmap_multi
    original = manager.get(0)
    plan = controller.plan_new(section, [(fid, "sig") for fid in window.files], None, reuse_blank=True)
    assert plan.reuse_blank
    terminals = QSignalSpy(owner.finished)
    notices.clear()
    requests = [window._start_import_paths([b])]
    try:
        qtbot.waitUntil(entered.is_set)
        if publication == "watchdog":
            manager.views_changed.connect(owner._check_target)
        if publication == "existing":
            # Rejecting an already live candidate must not redirect its own queue.
            other = manager.get(manager.new_view())
            requests.append(window._start_import_paths([_csv_file(tmp_path / "other.csv")]))
            manager.set_active(0)
            assert controller.publish(section, [other], reuse_blank=True) is None
        elif publication in ("exception", "reject"):
            def reject_validation(state):
                # The original View still owns its imports throughout validation.
                owner._check_target()
                if publication == "exception":
                    raise ValueError("invalid heatmap")
                return ["invalid"]

            monkeypatch.setattr(heatmap_multichannel, "_heatmap_state_errors", reject_validation)
            if publication == "exception":
                with pytest.raises(ValueError, match="invalid heatmap"):
                    controller.publish(section, plan.states, reuse_blank=True)
            else:
                assert controller.publish(section, plan.states, reuse_blank=True) is None
        else:
            assert controller.publish(section, plan.states, reuse_blank=True)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not owner.busy)
    _assert_transferred(terminals, requests, errors, notices)
    target = plan.states[0] if publication in ("accept", "watchdog") else original
    assert manager.get(0) is target
    by_name = {Path(fd.filepath).name: fid for fid, fd in window.files.items()}
    assert by_name["b.csv"] in target.attached_file_ids
    assert all(by_name["b.csv"] not in view.attached_file_ids for view in manager.views[1:])
    if publication == "existing":
        assert other.attached_file_ids == [by_name["other.csv"]]
    assert any("已加入" in message and target.name in message for message in notices)


def test_transfer_dbc_replacement_and_queued_csv(qtbot, monkeypatch, tmp_path):
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc
    from tests._helpers.dbc_choice import stub_dbc_dialog

    folder = tmp_path / "dbc"
    folder.mkdir()
    initial = write_two_message_dbc(folder / "bus.dbc")
    replacement = write_two_message_dbc(folder / "other.dbc")
    log = write_sample_blf(tmp_path / "a.blf", n=5)
    window, errors, notices, _, _ = _transfer_window(qtbot, monkeypatch)
    stub_dbc_dialog(monkeypatch, window, [initial], [replacement])
    window._start_import_paths([log])
    qtbot.waitUntil(lambda: not window._imports.busy)
    (old,) = window.files
    notices.clear()
    terminals = QSignalSpy(window._imports.finished)
    change = window._change_can_log_dbc([old])
    queued = window._start_import_paths([_csv_file(tmp_path / "next.csv")])
    qtbot.waitUntil(lambda: not window._imports.busy)
    _assert_transferred(terminals, [change, queued], errors, notices)
    assert old not in window.files
    decoded, following = window.files.values()
    assert decoded.source_metadata["dbc_paths"] == [str(replacement.resolve())]
    assert Path(following.filepath).name == "next.csv"
    assert window.view_manager.get(0).attached_file_ids == list(window.files)
    assert any("解码" in message for message in notices)
    assert any("next.csv" in message for message in notices)


def test_transfer_wwt_blank_and_queued_csv(qtbot, monkeypatch, tmp_path):
    from tests._helpers import wwt_factory

    path = wwt_factory.channel_xy_with_auxiliaries(tmp_path / "layout.wwt")
    window, errors, notices, _, _ = _transfer_window(qtbot, monkeypatch)
    manager, owner = window.view_manager, window._imports
    original = manager.get(0)
    monkeypatch.setattr(window._wwt_import, "_ask_layout", lambda *args: True)
    handoff = owner.note_handoff

    def check_during_handoff(request, phase):
        handoff(request, phase)
        owner._check_target()

    monkeypatch.setattr(owner, "note_handoff", check_during_handoff)
    manager.views_changed.connect(owner._check_target)
    terminals = QSignalSpy(owner.finished)
    layout = window._start_import_paths([path])
    queued = window._start_import_paths([_csv_file(tmp_path / "next.csv")])
    qtbot.waitUntil(lambda: not owner.busy)
    _assert_transferred(terminals, [layout, queued], errors, notices)
    assert manager.get(0) is not original
    following = list(window.files)[-1]
    assert Path(window.files[following].filepath).name == "next.csv"
    assert following in manager.get(0).attached_file_ids
    assert all(following not in view.attached_file_ids for view in manager.views[1:])
    assert any("next.csv" in message for message in notices)
