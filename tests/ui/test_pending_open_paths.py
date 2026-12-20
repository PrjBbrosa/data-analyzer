"""Ordinary opens coalesce only while the same destination still owns the read."""
from pathlib import Path
from threading import Event

import pytest
from PyQt5.QtTest import QSignalSpy

from tests.ui.test_import_coordinator import _csv_file, _csv_result, _main_window, _window_for_broker


def test_duplicate_during_real_csv_read_keeps_one_registration(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.ui.main_window.import_coordinator import run_import

    path = _csv_file(tmp_path / "sample.csv")
    entered, release = Event(), Event()
    reads = []

    def broker(method, fp, **kwargs):
        reads.append(method)
        entered.set()
        assert release.wait(5)
        return run_import(method, fp, **kwargs)

    win, notices, recent = _window_for_broker(qtbot, monkeypatch, broker)
    owner = win._imports
    terminals = QSignalSpy(owner.finished)
    win._open_paths([str(path)])
    try:
        qtbot.waitUntil(entered.is_set)
        active = owner._active
        token = win._import_progress_token
        cancel = win._status_import_cancel
        win._open_paths([str(path)])
        alias = tmp_path / "unused" / ".." / path.name
        assert win._load_one(alias) == active.request_id
        assert not owner._queue
        assert win._import_progress_token is token
        assert win._status_import_cancel is cancel
    finally:
        release.set()
        qtbot.waitUntil(lambda: not owner.busy, timeout=20000)
    assert reads == ["load_csv"]
    assert recent == [str(path)]
    assert len(win.files) == 1
    assert win.view_manager.get(0).attached_file_ids == list(win.files)
    assert next(iter(win.files.values())).data["sig"].tolist() == [1., 2., 3.]
    assert [(r[0], r[1]) for r in terminals] == [(active.request_id, "success")]
    assert any("重复文件" in msg for msg, *_ in notices)


def test_queued_overlap_releases_completed_files_individually(qtbot, monkeypatch, tmp_path):
    a, b, c = [_csv_file(tmp_path / f"{name}.csv") for name in "abc"]
    entered, release = Event(), Event()
    reads = []

    def broker(method, fp, **kwargs):
        reads.append(Path(fp))
        if Path(fp) == b:
            entered.set()
            assert release.wait(5)
        return _csv_result()

    win, errors = _main_window(qtbot, monkeypatch, broker)
    terminals = QSignalSpy(win._imports.finished)
    win._open_paths([a, b])
    win._open_paths([b, c])
    win._open_paths([c])
    try:
        qtbot.waitUntil(entered.is_set)
        win._open_paths([a, b, c])
    finally:
        release.set()
        qtbot.waitUntil(lambda: not win._imports.busy)
    assert reads == [a, b, c, a]
    assert [row[2].loaded_files for row in terminals] == [2, 1, 1]
    assert not errors


def test_heavy_confirm_excludes_pending_and_rechecks_on_return(qtbot, monkeypatch, tmp_path):
    a, b, c = [_csv_file(tmp_path / f"{name}.csv") for name in "abc"]
    win, errors = _main_window(qtbot, monkeypatch, lambda *_a, **_kw: _csv_result())
    win._load_one(a)
    confirmations = []

    def confirm(paths, weights):
        confirmations.append(list(paths))
        win._load_one(b)
        win.view_manager.new_view()
        win.view_manager.set_active(1)
        return True

    monkeypatch.setattr(win, "_should_confirm_heavy_load", lambda weights: True)
    monkeypatch.setattr(win, "_confirm_heavy_load", confirm)
    win._open_paths([a])
    win._open_paths([a, b, c])
    qtbot.waitUntil(lambda: not win._imports.busy)
    assert confirmations == [[b, c]]
    assert [Path(fd.filepath) for fd in win.files.values()] == [a, b, c]
    assert win.view_manager.get(0).attached_file_ids == list(win.files)
    assert not win.view_manager.get(1).attached_file_ids
    assert not errors


@pytest.mark.parametrize("invalidate", ["cancel", "invalidate_session", "same_id"])
def test_reopen_before_stale_completion_cannot_clear_new_request(
    qtbot, monkeypatch, tmp_path, invalidate,
):
    path = _csv_file(tmp_path / "sample.csv")
    entered, release = Event(), Event()

    def broker(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return _csv_result()

    win, errors = _main_window(qtbot, monkeypatch, broker)
    owner = win._imports
    terminals = QSignalSpy(owner.finished)
    old = win._load_one(path)
    try:
        qtbot.waitUntil(entered.is_set)
        if invalidate == "same_id":
            manager = win.view_manager
            old_target = owner.capture_target()
            new = manager._make(0)
            new.view_id = manager.get(0).view_id
            manager.views = [new]
            win._apply_active_view(0)
            assert owner.capture_target() == old_target
        else:
            getattr(owner, invalidate)()
        fresh = win._load_one(path)
        assert fresh != old
        assert win._load_one(path) == fresh
    finally:
        release.set()
        qtbot.waitUntil(lambda: not owner.busy)
    assert [(r[0], r[1]) for r in terminals] == [(old, "cancelled"), (fresh, "success")]
    assert len(win.files) == 1
    assert not errors


def test_open_intent_distinguishes_versions_views_and_policies(qtbot, monkeypatch, tmp_path):
    path = _csv_file(tmp_path / "test.csv")
    mf4 = tmp_path / "test.mf4"
    mf4.touch()
    win, _errors = _main_window(qtbot, monkeypatch, None)
    owner = win._imports
    try:
        first = win._load_one(path)
        assert win._load_one(path) == first
        custom = win._load_one(path, sampling_rate=25.)
        assert custom != first
        assert win._load_one(path, sampling_rate=25.) == custom
        path.write_text("Time,sig\n0,1\n")
        changed = win._load_one(path)
        assert changed not in (first, custom)
        win.view_manager.new_view()
        win.view_manager.set_active(1)
        assert win._load_one(path) != changed
        monkeypatch.setattr(win.navigator, "mf4_multirate_enabled", lambda: False)
        legacy = win._load_one(mf4)
        monkeypatch.setattr(win.navigator, "mf4_multirate_enabled", lambda: True)
        native = win._load_one(mf4)
        assert native != legacy
        assert win.request_explicit_native_import(mf4) != native
        missing = tmp_path / "missing.csv"
        assert win._load_one(missing) != win._load_one(missing)
    finally:
        owner.cancel()
        qtbot.waitUntil(lambda: not owner.busy)


def test_shared_dbc_decision_only_coalesces_whole_ordered_batches(qtbot, monkeypatch, tmp_path):
    a, b, c = [tmp_path / f"{name}.blf" for name in "abc"]
    for path in (a, b, c):
        path.touch()
    win, errors = _main_window(qtbot, monkeypatch, None)
    batches = []

    def choose(paths):
        batches.append(paths)
        return "cancel"

    monkeypatch.setattr(win, "_ask_blf_batch_dbc_action", choose)
    for paths in ([a, b], [a, b], [b, c], [b, a]):
        win._open_paths(paths)
    qtbot.waitUntil(lambda: not win._imports.busy)
    assert batches == [[a, b], [b, c], [b, a]]
    assert not errors


def test_retry_keeps_claim_until_broker_and_registration_finish(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.io.import_process import ImportProcessError
    from PyQt5.QtWidgets import QMessageBox

    path = _csv_file(tmp_path / "retry.csv")
    reads, during = [], []

    def broker(method, fp, **kwargs):
        reads.append(method)
        if len(reads) == 1:
            raise ImportProcessError("timeout", "timed out", stage="读取")
        if len(reads) == 2:
            raise ValueError("broken source")
        return _csv_result()

    win, errors = _main_window(qtbot, monkeypatch, broker)

    def choose(box):
        during.append(win._load_one(path))
        next(button for button in box.buttons() if button.text() == "延长并重试").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec_", choose)
    first = win._load_one(path)
    qtbot.waitUntil(lambda: not win._imports.busy)
    assert during == [first]
    assert len(errors) == 1 and not win.files
    assert win._load_one(path) != first
    qtbot.waitUntil(lambda: not win._imports.busy)
    assert len(reads) == 3 and len(win.files) == 1


def test_duplicate_mat_registers_all_groups_once(qtbot, monkeypatch, tmp_path):
    from tests.ui.test_import_registration_contract import _groups

    path = tmp_path / "two.mat"
    path.touch()
    win, errors = _main_window(qtbot, monkeypatch, lambda *_a, **_kw: _groups())
    first = win._load_one(path)
    assert win._load_one(path) == first
    qtbot.waitUntil(lambda: not win._imports.busy)
    assert not errors
    assert len(win.files) == 2
    assert win.view_manager.get(0).attached_file_ids == list(win.files)


def test_confirmation_cannot_submit_into_a_new_session(qtbot, monkeypatch, tmp_path):
    path = _csv_file(tmp_path / "stale.csv")
    win, _errors = _main_window(qtbot, monkeypatch, None)

    def confirm(paths, weights):
        win._imports.invalidate_session()
        return True

    monkeypatch.setattr(win, "_should_confirm_heavy_load", lambda weights: True)
    monkeypatch.setattr(win, "_confirm_heavy_load", confirm)
    win._open_paths([path])
    assert not win._imports.busy
