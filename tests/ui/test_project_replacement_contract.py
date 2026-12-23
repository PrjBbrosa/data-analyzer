"""Project replacement across the leave guard, importer, projection and save."""
import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from PyQt5 import sip
from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QSignalSpy
from PyQt5.QtWidgets import QFileDialog, QMessageBox

from mf4_analyzer.ui import project_io as pio
from mf4_analyzer.ui.analysis_view_state import AnalysisViewState
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.view_state import ViewState
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_project_session import _local_import_broker as _local_import_broker
from tests.ui.test_project_session import _session_binding


def _incoming(tmp_path):
    files = []
    for fid in ("left", "right"):
        path = tmp_path / f"{fid}.csv"
        path.write_text("time,sig\n0,1\n.1,2\n.2,3\n")
        files.append(pio.ProjectFileRef(fid, str(path), path.name, 10., "file"))
    ids = [ref.fid for ref in files]
    keys = [(fid, "sig") for fid in ids]
    time = ViewState("Both", "#336699", attached_file_ids=ids, checked=keys)
    other = ViewState("Right", "#336699", attached_file_ids=ids[1:], checked=keys[1:])
    fft = AnalysisViewState("Spectrum", "#336699", attached_file_ids=ids)
    fft.panes[0].sources = keys
    return pio.ProjectDocument(
        "left", "time", files=files, views=[time.to_dict(), other.to_dict()],
        view_manager={"active": 0, "split_pairs": {"0": 1}},
        analysis_views={"fft": {"active": 0, "views": [fft.to_dict()]}},
    )


@pytest.fixture
def projects(qtbot, tmp_path):
    win = MainWindow()
    qtbot.addWidget(win)
    old = tmp_path / "old.csv"
    old.write_text("time,old\n0,1\n.1,2\n.2,3\n")
    win._load_one(str(old))
    wait_for_imports(win)
    a, b, c = (tmp_path / f"{name}.tlproj" for name in "ABC")
    assert win.save_project(a)
    win.view_manager.rename(0, "A unsaved")
    assert win._project_session_is_dirty()
    pio.save_project_to_json(_incoming(tmp_path), b)
    return win, a, b, c


def _assert_idle(win):
    assert not win._imports.busy
    assert win._imports.current_progress is None
    assert win._active_compute_progress_token is None
    assert not win._restoring_project and not win._opening_project
    assert win._project_dirty.restore_depth == 0


def _hold_right_csv(win):
    entered, release = Event(), Event()
    broker = win._imports.broker

    def blocked(method, path, *, prewarm=None, refresh_limits=None, **kwargs):
        if Path(path).name == "right.csv":
            entered.set()
            assert release.wait(10)
        return broker(method, path, **kwargs)

    win._imports.broker = blocked
    return entered, release


@pytest.mark.parametrize("reply,repeat", [
    ("cancel", False), ("discard", False), ("save", False), ("cancel", True),
])
def test_close_during_restore_cancellation_rechecks_retained_sources(
    projects, qtbot, monkeypatch, reply, repeat,
):
    win, a, b, c = projects
    disk = a.read_bytes(), b.read_bytes()
    imports = win._imports
    monkeypatch.setattr("mf4_analyzer.io.resident_reader.ResidentReader",
                        lambda **kwargs: Mock(running=False))
    imports._install_idle_readers()
    readers = imports._idle_readers()
    win.show()
    qtbot.waitExposed(win)
    prompt = Mock(side_effect=["discard", reply])
    save_as = Mock(return_value=(str(c), ""))
    monkeypatch.setattr(win, "_prompt_unsaved_project", prompt)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_as)
    finished = QSignalSpy(imports.finished)
    if repeat:
        # A second close can arrive after finished, before the queued drained.
        imports.finished.connect(win.close)
    entered, release = _hold_right_csv(win)
    win._open_paths([str(b)])
    try:
        qtbot.waitUntil(entered.is_set)
        assert [fd.filename for fd in win.files.values()] == ["left.csv"]
        old = imports._active
        expected_terminals = [(old.request_id, "cancelled")]
        if not repeat:
            queued = win._load_one(str(a.with_name("old.csv")))
            expected_terminals.append((queued, "cancelled"))
        imports.cancel()
        assert not win.close()
        assert imports.closing and imports.busy
        assert prompt.call_count == 1  # leave A only; B is still restoring
    finally:
        release.set()
    qtbot.waitUntil(lambda: not win.isVisible() or prompt.call_count > 1)
    if repeat:
        imports.finished.disconnect(win.close)
    assert prompt.call_count == 2
    assert [(rid, status) for rid, status, _ in finished] == expected_terminals
    _assert_idle(win)
    expected = ["left.csv"]
    if reply == "cancel":
        assert win.isVisible() and win._project_dirty.is_dirty
        assert win._project_path is None and win._project_dirty.path is None
        assert not imports.closing and imports._target_timer.isActive()
        assert old.generation < imports.generation and not imports.is_valid(old)
        for reader, new in zip(readers, imports._idle_readers(), strict=True):
            assert reader.close.called and reader is not new
        win._load_one(str(a.with_name("old.csv")))
        wait_for_imports(win)
        assert len(finished) == len(expected_terminals) + 1 and finished[-1][1] == "success"
        expected.append("old.csv")
        assert win.save_project_via_dialog()
    else:
        assert not win.isVisible() and win._project_dirty.close_teardown_started
    if reply == "discard":
        save_as.assert_not_called()
        assert not c.exists()
    else:
        save_as.assert_called_once()
        saved = pio.load_project_from_json(c)
        assert [Path(ref.path_abs).name for ref in saved.files] == expected
    assert prompt.call_count == 2
    assert disk == (a.read_bytes(), b.read_bytes())


@pytest.mark.parametrize("reset", [None, "clear", "adopt_restored_session"])
def test_close_during_import_only_reuses_discard_for_same_revision(
    projects, qtbot, monkeypatch, reset,
):
    win, a, b, _ = projects
    disk = a.read_bytes(), b.read_bytes()
    win.show()
    qtbot.waitExposed(win)
    prompt = Mock(return_value="discard")
    monkeypatch.setattr(win, "_prompt_unsaved_project", prompt)
    dirty = win._project_dirty
    entered, release = _hold_right_csv(win)
    win._load_one(str(b.with_name("right.csv")))
    try:
        qtbot.waitUntil(entered.is_set)
        revision = dirty.revision
        assert not win.close()
        assert not win.close()
        prompt.assert_called_once_with()
        if reset:
            # A new session can reach exactly the same revision as the old one.
            getattr(dirty, reset)()
            for _ in range(revision):
                dirty.mark_user_mutation()
            assert dirty.is_dirty and dirty.revision == revision
    finally:
        release.set()
    qtbot.waitUntil(lambda: not win.isVisible())
    assert prompt.call_count == (2 if reset else 1)
    assert disk == (a.read_bytes(), b.read_bytes())


def test_destroyed_restore_host_cannot_reopen_imports(projects, qtbot):
    _, a, b, _ = projects
    disk = a.read_bytes(), b.read_bytes()
    win = MainWindow()  # destroyed directly below, never closed by qtbot
    imports = win._imports
    entered, release = _hold_right_csv(win)
    closing = []

    def try_reopen():
        imports.reopen()
        closing.append(imports.closing)

    imports.drained.connect(try_reopen)
    finished = QSignalSpy(imports.finished)
    win.open_project(b)
    try:
        qtbot.waitUntil(entered.is_set)
        imports.cancel()
        sip.delete(win)
        assert imports.closing and imports.host is None
    finally:
        release.set()
    qtbot.waitUntil(lambda: sip.isdeleted(imports))
    assert [row[1] for row in finished] == ["cancelled"]
    assert closing == [True]
    assert disk == (a.read_bytes(), b.read_bytes())


@pytest.mark.parametrize("reason", ["cancel", "invalid", "future", "write_error"])
def test_rejected_replacement_preserves_dirty_session(projects, monkeypatch, reason):
    win, a, b, _ = projects
    if reason == "invalid":
        b.write_text("{")
    if reason == "future":
        b.write_text(json.dumps({"schema_version": 9999}))
    decision = {"cancel": "cancel", "write_error": "save"}.get(reason, "discard")
    prompt = Mock(return_value=decision)
    monkeypatch.setattr(win, "_prompt_unsaved_project", prompt)
    if reason == "write_error":
        monkeypatch.setattr(win, "_write_project_document", Mock(side_effect=PermissionError))
    warning = Mock()
    monkeypatch.setattr(QMessageBox, "warning", warning)
    before = _session_binding(win), win._canonical_session_digest(), win._imports.generation
    disk = a.read_bytes(), b.read_bytes()
    win._open_paths([str(b)])
    wait_for_imports(win)
    prompt.assert_called_once_with()
    if reason == "cancel":
        warning.assert_not_called()
    else:
        warning.assert_called_once()
        expected = {"invalid": "格式无效", "future": "升级", "write_error": "另存"}
        assert expected[reason] in warning.call_args.args[2]
    assert before == (_session_binding(win), win._canonical_session_digest(), win._imports.generation)
    assert win._project_session_is_dirty()
    assert disk == (a.read_bytes(), b.read_bytes())
    _assert_idle(win)


@pytest.mark.parametrize("stop_after", [0, 1])
@pytest.mark.parametrize("status", ["cancelled", "failed"])
def test_interruption_revokes_target_before_event_pump(
    projects, qtbot, monkeypatch, status, stop_after,
):
    win, a, b, c = projects
    disk = a.read_bytes(), b.read_bytes()
    end = Mock(wraps=win._end_analysis_session)
    monkeypatch.setattr(win, "_end_analysis_session", end)
    progress = win._begin_compute_progress
    boundaries = []

    def begin(*args, **kwargs):
        dirty = win._project_dirty
        boundaries.append((end.called, win._project_path, dirty.path, dirty.saved_digest,
                           win._restoring_project, win._opening_project, dirty.restore_depth))
        return progress(*args, **kwargs)

    monkeypatch.setattr(win, "_begin_compute_progress", begin)
    error = Mock()
    monkeypatch.setattr(win, "_show_async_import_error", error)
    restored = Mock()
    terminals = []

    def record(rid, state, value):
        terminals.append((rid, state))

    win._imports.finished.connect(record)
    entered, release = Event(), Event()
    broker = win._imports.broker

    def blocked(method, path, **kwargs):
        if Path(path).stem == ("right" if stop_after else "left"):
            entered.set()
            assert release.wait(10)
        return broker(method, path, **kwargs)

    if status == "cancelled":
        win._imports.broker = blocked
    else:
        # Raise outside the per-source catch. Read errors there are recoverable.
        restore = win._restore_project_file_refs

        def fail(doc, *args):
            doc.files = doc.files[:stop_after]
            yield from restore(doc, *args)
            raise RuntimeError("restore interrupted")

        monkeypatch.setattr(win, "_restore_project_file_refs", fail)
    request_id = win.open_project(b, on_restored=restored)
    if status == "cancelled":
        try:
            qtbot.waitUntil(entered.is_set)
            assert len(win.files) == stop_after
            win._imports.cancel()
        finally:
            release.set()
    wait_for_imports(win)
    assert boundaries[0] == (True, None, None, None, True, False, 1)
    assert terminals == [(request_id, status)]
    restored.assert_not_called()
    assert error.call_count == int(status == "failed")
    _assert_idle(win)
    assert win._project_path is None and win._project_dirty.path is None
    retained = ["left.csv"] if stop_after else []
    assert [fd.filename for fd in win.files.values()] == retained
    assert win._project_dirty.saved_digest is None
    assert win._project_session_is_dirty() == bool(stop_after)
    if stop_after:
        prompt = Mock(return_value="cancel")
        monkeypatch.setattr(win, "_prompt_unsaved_project", prompt)
        assert not win.close_project()
        prompt.assert_called_once_with()
        assert win.files and win._project_dirty.is_dirty
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(c), ""))
    assert win.save_project_via_dialog()
    assert win._project_path == c and c.is_file()
    assert not win._project_dirty.is_dirty
    saved = pio.load_project_from_json(c)
    assert [Path(ref.path_abs).name for ref in saved.files] == retained
    assert disk == (a.read_bytes(), b.read_bytes())


def test_projection_exception_after_path_assignment_leaves_unbound_dirty_session(
    projects, monkeypatch,
):
    win, a, b, _ = projects
    disk = a.read_bytes(), b.read_bytes()
    checkpoints = []

    def fail(path):
        checkpoints.append((win._project_path, win._opening_project, win._project_dirty.restore_depth))
        raise RuntimeError("failed during session adoption")

    monkeypatch.setattr(win._recent_files, "record_project", fail)
    error = Mock()
    monkeypatch.setattr(win, "_show_async_import_error", error)
    restored = Mock()
    win.open_project(b, on_restored=restored)
    wait_for_imports(win)
    assert checkpoints == [(b, True, 1)]
    error.assert_called_once()
    restored.assert_not_called()
    _assert_idle(win)
    assert win._project_path is None and win._project_dirty.path is None
    assert win._project_dirty.saved_digest is None
    assert len(win.files) == 2 and win._project_session_is_dirty()
    assert disk == (a.read_bytes(), b.read_bytes())


def test_missing_reference_counts_match_saved_copy(projects, monkeypatch):
    win, a, b, c = projects
    doc = pio.load_project_from_json(b)
    missing = doc.files[1]
    Path(missing.path_abs).unlink()
    warning = Mock()
    monkeypatch.setattr(QMessageBox, "warning", warning)
    disk = a.read_bytes(), b.read_bytes()
    win._open_paths([str(b)])
    wait_for_imports(win)
    warning.assert_called_once()
    assert missing.path_abs in warning.call_args.args[2]
    health = win._project_restore_health
    assert health.degraded and health.missing_old_fids == ["right"]
    assert not win._project_dirty.is_dirty
    assert health.missing_paths == [missing.path_abs]
    mapping = {"left": next(iter(win.files))}
    assert pio.collect_dropped_time_refs(doc.views, mapping) == health.dropped_time_refs == [
        (v["view_id"], "right", "sig") for v in doc.views
    ]
    fft = doc.analysis_views["fft"]["views"][0]
    assert pio.collect_dropped_analysis_refs(doc.analysis_views, mapping) == health.dropped_analysis_refs == [
        ("fft", fft["view_id"], 0, "signal"),
    ]
    confirm = Mock(side_effect=[False, True])
    monkeypatch.setattr(win, "_confirm_degraded_project_save", confirm)
    assert not win.save_project_via_dialog()
    assert health.degraded and win._project_path == b
    assert disk == (a.read_bytes(), b.read_bytes()) and not c.exists()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(c), ""))
    assert win.save_project_as_via_dialog()
    assert confirm.call_count == 2 and not health.degraded
    assert win._project_path == c and win._project_dirty.path == str(c)
    saved = pio.load_project_from_json(c)
    assert [ref.path_abs for ref in saved.files] == [doc.files[0].path_abs]
    assert [v["checked"] for v in saved.views] == [
        v["checked"] for v in pio.remap_view_fids(doc.views, mapping)
    ] == [[[mapping["left"], "sig"]], []]
    remapped = pio.remap_analysis_view_fids(doc.analysis_views, mapping)
    sources = saved.analysis_views["fft"]["views"][0]["panes"][0]["sources"]
    assert sources == remapped["fft"]["views"][0]["panes"][0]["sources"] == [[mapping["left"], "sig"]]
    assert disk == (a.read_bytes(), b.read_bytes())
    _assert_idle(win)


@pytest.mark.parametrize("render_error", [False, True])
def test_projection_order_and_save_target_at_final_render(projects, monkeypatch, render_error):
    win, a, b, _ = projects
    disk = a.read_bytes(), b.read_bytes()
    events = []
    baseline = []

    def trace(owner, name):
        original = getattr(owner, name)

        def record(*args, **kwargs):
            if win._project_dirty.restore_depth and not win._restoring_project:
                events.append((name, win._opening_project, win._project_dirty.restore_depth))
                if name == "_apply_active_view":
                    baseline.append((win._project_path, win._project_dirty.path,
                                     win._project_dirty.saved_digest,
                                     pio.canonical_project_digest(win._assemble_project_document(b))))
                    if render_error:
                        raise RuntimeError("final render")
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, record)

    trace(win, "_migrate_legacy_channel_bindings_on_restore")
    trace(pio, "remap_analysis_view_fids")
    trace(win, "_install_analysis_comparisons")
    trace(win._ultraview, "restore_project_state")
    trace(win.toolbar, "_set_mode")
    trace(win, "_apply_active_view")
    toast = Mock()
    monkeypatch.setattr(win, "toast", toast)
    restored = Mock()
    win.open_project(b, on_restored=restored)
    wait_for_imports(win)
    assert events == [
        ("_migrate_legacy_channel_bindings_on_restore", False, 1),
        ("remap_analysis_view_fids", True, 1),
        ("_install_analysis_comparisons", True, 1),
        ("restore_project_state", True, 1),
        ("_set_mode", True, 1),
        ("_apply_active_view", True, 1),
    ]
    restored.assert_called_once_with()
    assert win._project_path == b and win._project_dirty.path == str(b)
    digest = win._project_dirty.saved_digest
    assert digest and baseline == [(b, str(b), digest, digest)]
    assert not win._project_dirty.is_dirty
    assert Path(win._recent_files.entries("project")[0].path) == b.resolve()
    assert win.view_manager._split_pairs == {0: 1}
    keys = [(fid, "sig") for fid in win.files]
    assert len(keys) == 2 and win.view_manager.get(0).checked == keys
    assert win.analysis_managers["fft"].get(0).panes[0].sources == keys
    assert not win._analysis_restore_pending and not win.analysis_caches["fft"]._store
    if render_error:
        toast.assert_any_call("恢复渲染失败，请手动点计算", "warning")
        assert "渲染恢复失败" in win.statusBar.currentMessage()
    else:
        assert "分析结果未保存" in win.statusBar.currentMessage()
    assert disk == (a.read_bytes(), b.read_bytes())
    _assert_idle(win)


def test_last_source_close_and_late_restore_after_reopen(projects, monkeypatch, qtbot):
    win, a, b, _ = projects
    disk = a.read_bytes(), b.read_bytes()
    extra = b.with_name("left.csv")
    win._load_one(str(extra))
    wait_for_imports(win)
    first, last = win.files
    monkeypatch.setattr(win, "_confirm_global_file_close", lambda *args, **kwargs: True)
    last_choice = Mock(side_effect=["cancel", "discard_close"])
    monkeypatch.setattr(win, "_confirm_last_source_removal", last_choice)
    win._close(first)
    last_choice.assert_not_called()
    assert list(win.files) == [last] and win._project_path == a
    win._close(last)
    assert list(win.files) == [last] and win._project_dirty.is_dirty

    old = ("fft", win.analysis_managers["fft"].get(0).view_id)
    win._analysis_restore_pending.add(old)
    win._analysis_restore_queue = [old]
    win._close(last)
    assert last_choice.call_count == 2 and not win.files
    assert win._project_path is None and win._project_dirty.path is None
    assert not win._analysis_restore_pending and not win._analysis_restore_queue

    win.open_project(b)
    wait_for_imports(win)
    expected = _session_binding(win)
    recompute = Mock()
    monkeypatch.setattr(win, "_recompute_restored_fft_view", recompute)
    delivered = []

    def late():
        win._recompute_restored_analysis_view(*old)
        delivered.append(old)

    QTimer.singleShot(0, late)
    qtbot.waitUntil(lambda: bool(delivered))
    recompute.assert_not_called()
    assert win._project_path == b and _session_binding(win) == expected
    assert not win._project_dirty.is_dirty
    assert disk == (a.read_bytes(), b.read_bytes())
    _assert_idle(win)
