"""GUI import tasks keep the event loop live and retire before window teardown."""
from functools import partial
from pathlib import Path
import sys
from threading import Event
from time import monotonic

import pytest
from PyQt5.QtCore import QThread, QTimer
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.io import resident_reader
from mf4_analyzer.io.resident_reader import ResidentReader
from mf4_analyzer.ui.main_window.import_coordinator import ImportCall, ImportCoordinator


from tests._helpers.dbc_choice import stub_dbc_dialog  # noqa: E402

def test_ready_prewarm_is_offered_to_ordinary_calls_and_to_restore(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    offered = []

    class _Prewarm:
        running = False

        def __init__(self):
            self.discarded = 0

        def start(self):
            raise AssertionError("a host that is not shown must not prepare a reader")

        def memory_is_low(self):
            return False

        def discard(self):
            self.discarded += 1

        def close(self):
            return None

    def broker(method, path, *, prewarm=None, **kwargs):
        offered.append(prewarm)
        return 1

    owner = ImportCoordinator(host, broker=broker)
    prewarm = _Prewarm()
    owner._prewarm = prewarm

    def workflow(request):
        yield ImportCall("load_csv", "plain.csv")

    owner.submit(workflow)
    qtbot.waitUntil(lambda: not owner.busy)
    assert offered == [prewarm]
    assert prewarm.discarded == 0

    host._restoring_project = True
    owner.submit(workflow)
    qtbot.waitUntil(lambda: not owner.busy)
    assert offered == [prewarm, prewarm]
    assert prewarm.discarded == 0


def test_slow_broker_keeps_gui_live_and_commits_on_gui_thread(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    release = Event()
    entered = Event()
    seen = []

    def broker(method, path, **kwargs):
        entered.set()
        assert release.wait(2)
        return 42

    owner = ImportCoordinator(host, broker=broker)
    ticks = []
    timer = QTimer(host)
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(monotonic()))
    timer.start()

    def workflow(request):
        value = yield ImportCall('load_csv', 'x.csv')
        seen.append((value, QThread.currentThread() is host.thread()))

    owner.submit(workflow)
    qtbot.waitUntil(entered.is_set)
    qtbot.waitUntil(lambda: len(ticks) >= 5)
    assert seen == []
    release.set()
    qtbot.waitUntil(lambda: not owner.busy)
    assert seen == [(42, True)]
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < .5


@pytest.mark.parametrize('operation', ['cancel', 'invalidate_session', 'shutdown'])
def test_cancel_and_late_completion_are_single_terminal(qtbot, operation):
    host = QWidget()
    qtbot.addWidget(host)
    entered = Event()
    release = Event()
    commits = []
    terminals = []

    def broker(method, path, *, cancel_check, **kwargs):
        entered.set()
        assert release.wait(2)
        assert cancel_check()
        return 'late result'

    owner = ImportCoordinator(host, broker=broker)
    owner.finished.connect(lambda *args: terminals.append(args))

    def workflow(request):
        commits.append((yield ImportCall('load_csv', 'x.csv')))

    owner.submit(workflow)
    qtbot.waitUntil(entered.is_set)
    getattr(owner, operation)()
    release.set()
    qtbot.waitUntil(lambda: not owner.busy)
    assert commits == []
    assert len(terminals) == 1
    assert terminals[0][1] == 'cancelled'


def test_error_is_thrown_into_workflow_then_next_file_runs(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    calls = []
    seen = []

    def broker(method, path, **kwargs):
        calls.append(path)
        if path == 'bad':
            raise RuntimeError('native crash')
        return 'good'

    owner = ImportCoordinator(host, broker=broker)

    def workflow(request):
        try:
            yield ImportCall('load_csv', 'bad')
        except RuntimeError as exc:
            seen.append(str(exc))
        seen.append((yield ImportCall('load_csv', 'good')))

    owner.submit(workflow)
    qtbot.waitUntil(lambda: not owner.busy)
    assert calls == ['bad', 'good']
    assert seen == ['native crash', 'good']


def _csv_result():
    import pandas as pd
    return pd.DataFrame({'Time': [0., .1, .2], 'sig': [1., 2., 3.]}), ['Time', 'sig'], {'sig': 'V'}


def _main_window(qtbot, monkeypatch, broker):
    from mf4_analyzer.ui.main_window import MainWindow
    window = MainWindow()
    qtbot.addWidget(window)
    window._imports.broker = broker
    errors = []
    monkeypatch.setattr(window, '_show_async_import_error', errors.append)
    monkeypatch.setattr(window, 'toast', lambda *a, **k: None)
    return window, errors


def test_ordinary_open_returns_before_commit_and_retains_target(qtbot, monkeypatch, tmp_path):
    entered, release = Event(), Event()

    def broker(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    original = window.view_manager.get(0)
    path = tmp_path / 'slow.csv'
    path.write_text('Time,sig\n0,1\n.1,2\n')
    window._open_data_paths([path])
    assert window.files == {}
    qtbot.waitUntil(entered.is_set)
    window.view_manager.new_view()
    window.view_manager.set_active(1)
    release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert not errors
    assert len(window.files) == 1
    assert original.attached_file_ids == list(window.files)
    assert not window.view_manager.get(1).attached_file_ids


@pytest.mark.parametrize('failure', ['construct', 'navigator'])
def test_multigroup_failure_rolls_back_only_request(qtbot, monkeypatch, failure):
    entered, release = Event(), Event()

    def broker(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        data, channels, units = _csv_result()
        return [dict(data=data.copy(), channels=channels, units=units,
                     source_metadata={}, channel_metadata={}, label_suffix=str(i)) for i in range(2)]

    window, errors = _main_window(qtbot, monkeypatch, broker)
    existing = window._register_file_data('existing.csv', *_csv_result())
    original_fids = list(window.files)
    construct = window._prepare_file_data
    add = window.navigator.add_file
    count = [0]

    def failing(*args, **kwargs):
        count[0] += 1
        if count[0] == 2:
            raise ValueError('injected second group failure')
        return (construct if failure == 'construct' else add)(*args, **kwargs)

    monkeypatch.setattr(window if failure == 'construct' else window.navigator,
                        '_prepare_file_data' if failure == 'construct' else 'add_file', failing)
    window._load_one('multi.mat')
    qtbot.waitUntil(entered.is_set)
    existing.fs = 321.0  # user edit made while the new import was pending
    release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert len(errors) == 1
    assert list(window.files) == original_fids
    assert existing.fs == 321.0
    assert list(window.navigator_order.file_fids()) == original_fids
    assert window.navigator.file_list_count() == 1


def test_deleted_target_discards_result(qtbot, monkeypatch):
    entered, release = Event(), Event()

    def broker(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window._load_one('slow.csv')
    qtbot.waitUntil(entered.is_set)
    # Replace the sole view, as when its tab is removed/reset.
    window.view_manager.views = [window.view_manager._make(0)]
    release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert not window.files
    assert not errors


def test_project_restore_waits_for_sources_and_manual_rate(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.io.loader import DataLoader
    calls = []

    def broker(method, path, *, kwargs, **unused):
        calls.append((method, kwargs))
        return getattr(DataLoader, method)(path, **kwargs)

    source, errors = _main_window(qtbot, monkeypatch, broker)
    path = tmp_path / 'no_time.csv'
    path.write_text('sig\n1\n2\n3\n')
    source._load_one(path, sampling_rate=50.)
    qtbot.waitUntil(lambda: not source._imports.busy)
    project = tmp_path / 'saved.tlproj'
    source.save_project(project)
    restored, errors = _main_window(qtbot, monkeypatch, broker)
    restored.open_project(project)
    assert not restored.files
    qtbot.waitUntil(lambda: not restored._imports.busy)
    assert not errors
    assert len(restored.files) == 1
    assert next(iter(restored.files.values())).fs == 50.
    assert calls[-1] == ('load_csv', {'sampling_rate': 50.})
    assert not restored._restoring_project


def test_window_close_cancels_and_defers_teardown(qtbot, monkeypatch):
    entered, release = Event(), Event()

    def broker(*args, cancel_check, **kwargs):
        entered.set()
        assert release.wait(2)
        assert cancel_check()
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window._load_one('slow.csv')
    qtbot.waitUntil(entered.is_set)
    window.close()
    assert window._imports.closing
    assert window._imports.busy
    release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert not window.files
    assert not errors


def test_broker_cancelled_stops_batch_without_success(qtbot, monkeypatch):
    from mf4_analyzer.io.import_process import ImportProcessError
    calls, notices, terminals = [], [], []

    def broker(method, path, **kwargs):
        calls.append(str(path))
        raise ImportProcessError('cancelled', 'cancelled by broker', stage='读取')

    window, errors = _main_window(qtbot, monkeypatch, broker)
    monkeypatch.setattr(window, 'toast', lambda *args: notices.append(args))
    window._imports.finished.connect(lambda *args: terminals.append(args))
    window._open_data_paths(['cancel.csv', 'never.csv'])
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert calls == ['cancel.csv']
    assert not window.files
    assert not errors
    assert not any(level == 'success' for _, level in notices)
    assert len(terminals) == 1 and terminals[0][1] == 'cancelled'


def test_destroyed_parent_reaps_supervisor_without_touching_widgets(qtbot):
    from PyQt5 import sip
    host = QWidget()
    entered, release = Event(), Event()
    commits = []

    def broker(method, path, *, cancel_check, **kwargs):
        entered.set()
        assert release.wait(2)
        assert cancel_check()
        return 42

    owner = ImportCoordinator(host, broker=broker)
    terminals = []
    owner.finished.connect(lambda *args: terminals.append(args))

    def workflow(request):
        commits.append((yield ImportCall('load_csv', 'x.csv')))

    owner.submit(workflow)
    qtbot.waitUntil(entered.is_set)
    sip.delete(host)
    release.set()
    qtbot.waitUntil(lambda: len(terminals) == 1)
    assert commits == []
    assert terminals[0][1] == 'cancelled'


def test_real_broker_csv_failure_then_success(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.ui.main_window.import_coordinator import run_import
    window, errors = _main_window(qtbot, monkeypatch, run_import)
    path = tmp_path / 'real.csv'
    path.write_text('Time,sig\n0,1\n.1,2\n.2,3\n')
    ticks = []
    timer = QTimer(window)
    timer.setInterval(100)
    timer.timeout.connect(lambda: ticks.append(monotonic()))
    timer.start()
    window._open_data_paths([tmp_path / 'missing.csv', path])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=20000)
    assert len(errors) == 1
    assert len(window.files) == 1
    fd = next(iter(window.files.values()))
    assert fd.data['sig'].tolist() == [1., 2., 3.]
    assert len(ticks) >= 2
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < .5


def test_project_switch_invalidates_old_import(qtbot, monkeypatch, tmp_path):
    entered, release = Event(), Event()

    def broker(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    project = tmp_path / 'empty.tlproj'
    window.save_project(project)
    window._load_one('old-session.csv')
    qtbot.waitUntil(entered.is_set)
    window.open_project(project)
    release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert not window.files
    assert not errors
    assert window._project_path == project
    assert not window._restoring_project


def test_cancelled_restore_drops_previous_save_target(qtbot, monkeypatch, tmp_path):
    path = tmp_path / 'source.csv'
    path.write_text('Time,sig\n0,1\n.1,2\n')
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: _csv_result())
    window._load_one(path)
    qtbot.waitUntil(lambda: not window._imports.busy)
    project = tmp_path / 'previous.tlproj'
    window.save_project(project)
    entered, release = Event(), Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return _csv_result()

    window._imports.broker = slow
    window.open_project(project)
    qtbot.waitUntil(entered.is_set)
    assert window._imports.progress_dialog is not None
    window._imports.cancel()
    release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert window._project_path is None
    assert not window._restoring_project
    assert not window.files
    assert not errors


@pytest.mark.parametrize('paths, expected, counts', [
    (['bad.csv'], 'failed', (0, 1)),
    (['bad.csv', 'good.csv'], 'partial', (1, 1)),
    (['good.csv'], 'success', (1, 0)),
])
def test_file_failures_define_task_terminal_state(qtbot, monkeypatch, paths, expected, counts):
    def broker(method, path, **kwargs):
        if path == 'bad.csv':
            raise ValueError('broken source')
        data, channels, units = _csv_result()
        # A successfully loaded source's warnings do not mean a failed task.
        data.attrs['source_metadata'] = {'warnings': ['source warning']}
        return data, channels, units

    window, errors = _main_window(qtbot, monkeypatch, broker)
    terminals, notices = [], []
    window._imports.finished.connect(lambda *args: terminals.append(args))
    monkeypatch.setattr(window, 'toast', lambda *args: notices.append(args))
    window._open_data_paths(paths)
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert len(terminals) == 1
    _, state, summary = terminals[0]
    assert state == expected
    assert (summary.loaded_files, summary.failed_files) == counts
    assert len(errors) == counts[1]
    if state != 'success':
        assert not any(level == 'success' for _, level in notices)


def test_cancel_button_is_visible_and_clickable_during_slow_import(qtbot, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QPushButton
    entered = Event()

    def broker(*args, cancel_check, **kwargs):
        entered.set()
        deadline = monotonic() + 3
        while not cancel_check() and monotonic() < deadline:
            Event().wait(.01)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window.show()
    window._load_one('slow.csv')
    try:
        qtbot.waitUntil(entered.is_set)
        qtbot.wait(300)
        assert window._imports.progress_dialog is None
        button = window._compute_progress.cancel_button
        assert window._compute_progress._cancel_shown
        assert button.isEnabled()
        button.setFocus()
        started = monotonic()
        qtbot.keyClick(button, Qt.Key_Space)
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=3000)
        assert monotonic() - started < 3
        assert not window.files
        assert not errors
    finally:
        window._imports.cancel()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)


import json
import numpy as np
import pandas as pd


def test_activation_failure_rolls_back_all_groups(qtbot, monkeypatch):
    groups = [dict(data=pd.DataFrame({'Time': np.arange(3 + i) * .1, 'sig': np.arange(3 + i)}),
                   channels=['Time', 'sig'], units={}, source_metadata={}, channel_metadata={},
                   label_suffix=str(i)) for i in range(2)]
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: groups)
    terminals = []
    window._imports.finished.connect(lambda *args: terminals.append(args))
    activate = window._on_file_activated

    def fail(fid):
        raise RuntimeError('review injected activation failure')

    monkeypatch.setattr(window, '_on_file_activated', fail)
    window._load_one('two.mat')
    qtbot.waitUntil(lambda: not window._imports.busy)
    monkeypatch.setattr(window, '_on_file_activated', activate)
    observed = dict(terminal=terminals[0][1], files=list(window.files),
                    navigator=window.navigator.file_list_count(), errors=len(errors))
    print('ACTIVATION ' + json.dumps(observed))
    assert observed['terminal'] == 'failed'
    assert observed['files'] == []
    assert observed['errors'] == 1


def test_cancel_in_wwt_prompt_leaves_no_source_or_layout(qtbot, monkeypatch, tmp_path):
    from tests._helpers import wwt_factory as wwt
    from mf4_analyzer.io.loader import DataLoader

    path = wwt.channel_xy_with_auxiliaries(tmp_path / 'layout.wwt')
    loaded = DataLoader.load_wwt_document(path)
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: loaded)
    initial = [state.view_id for state in window.view_manager.views]
    terminals, recent = [], []
    window._imports.finished.connect(lambda *args: terminals.append(args))
    monkeypatch.setattr(window._recent_files, 'record_file', recent.append)

    def cancel_during_modal(*args):
        window._imports.cancel()
        return True

    monkeypatch.setattr(window._wwt_import, '_ask_layout', cancel_during_modal)
    window._load_one(path)
    qtbot.waitUntil(lambda: not window._imports.busy)
    observed = dict(terminal=terminals[0][1], before=initial,
                    after=[state.view_id for state in window.view_manager.views],
                    files=list(window.files), recent=recent, errors=len(errors))
    print('WWT_CANCEL ' + json.dumps(observed))
    assert observed['terminal'] == 'cancelled'
    assert observed['after'] == observed['before']
    assert observed['recent'] == []
    assert observed['files'] == []
    assert not errors


def test_filedata_full_time_scan_runs_off_gui_thread(qtbot, monkeypatch):
    axis = np.arange(50_000.) * .01
    result = (pd.DataFrame({'Time': axis, 'sig': axis}), ['Time', 'sig'], {})
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: result)
    from mf4_analyzer.io.file_data import FileData
    original = FileData._adopt_time_column_rate
    observed = []

    # The full time-column scan is the segment-mean rate estimate
    # (2026-12-05; it replaced the np.median the old probe hooked).
    def adopt(self, values):
        if np.size(values) == 50_000:
            observed.append(QThread.currentThread() is window.thread())
        return original(self, values)

    monkeypatch.setattr(FileData, '_adopt_time_column_rate', adopt)
    window._load_one('samples.csv')
    qtbot.waitUntil(lambda: not window._imports.busy)
    print('FILEDATA_SCAN ' + json.dumps(dict(gui_thread=observed, samples=len(axis), errors=len(errors))))
    assert observed, 'probe never saw the full scan: re-aim it at the current entry'
    assert not any(observed)


def test_failed_restore_drops_previous_project_save_target(qtbot, monkeypatch, tmp_path):
    path = tmp_path / 'source.csv'
    path.write_text('Time,sig\n0,1\n.1,2\n.2,3\n')
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: _csv_result())
    window._load_one(path)
    qtbot.waitUntil(lambda: not window._imports.busy)
    previous = tmp_path / 'previous.tlproj'
    incoming = tmp_path / 'incoming.tlproj'
    window.save_project(previous)
    incoming.write_bytes(previous.read_bytes())
    old_fids = list(window.files)
    terminals = []
    window._imports.finished.connect(lambda *args: terminals.append(args))

    def fail(*args, **kwargs):
        raise RuntimeError('review injected restore projection failure')

    monkeypatch.setattr(window, '_open_project_restoring', fail)
    window.open_project(incoming)
    qtbot.waitUntil(lambda: not window._imports.busy)
    observed = dict(terminal=terminals[0][1], old_fids=old_fids, files=list(window.files),
                    save_target=str(window._project_path), incoming=str(incoming),
                    restoring=window._restoring_project, errors=len(errors))
    print('RESTORE_FAILURE ' + json.dumps(observed))
    assert observed['terminal'] == 'failed'
    assert observed['files'] != observed['old_fids']
    assert window._project_path is None


@pytest.mark.parametrize('retry', [False, True])
def test_timeout_requires_explicit_extension_choice(qtbot, monkeypatch, retry):
    from mf4_analyzer.io.import_process import ImportProcessError
    from PyQt5.QtWidgets import QMessageBox
    calls, decisions, terminals = [], [], []

    def broker(method, path, *, limits, **kwargs):
        calls.append((str(path), limits.timeout_seconds))
        if len(calls) == 1:
            raise ImportProcessError('timeout', 'timed out', stage='读取')
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window._imports.finished.connect(lambda *args: terminals.append(args))

    def choose(box):
        decisions.append((box.text(), box.informativeText()))
        snap = window._imports.current_progress
        assert snap is not None and snap.kind == 'waiting_user'
        assert snap.indeterminate is False
        assert '等待确认是否延长并重试' in snap.headline
        assert '剩余' not in snap.headline
        assert window._imports.progress_dialog is None
        bar = window._compute_progress
        assert bar.bar.minimum() != bar.bar.maximum()
        assert bar.bar.value() != bar.bar.maximum()
        assert bar._cancel_shown
        text = '延长并重试' if retry else '取消导入'
        next(button for button in box.buttons() if button.text() == text).click()
        return 0

    monkeypatch.setattr(QMessageBox, 'exec_', choose)
    window._load_one('slow.csv')
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert len(decisions) == 1
    assert '1800' in decisions[0][0] and '3600' in decisions[0][1]
    assert calls == ([('slow.csv', 1800.), ('slow.csv', 3600.)] if retry else [('slow.csv', 1800.)])
    assert len(window.files) == int(retry)
    assert not errors
    assert len(terminals) == 1
    assert terminals[0][1] == ('success' if retry else 'cancelled')


def test_broker_completion_is_not_import_success_when_registration_fails(qtbot, monkeypatch):
    def broker(method, path, *, progress_callback=None, **kwargs):
        if progress_callback is not None:
            progress_callback(0.4, '读取通道')
            progress_callback(1.0, '读取完成')
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    updates = []

    def capture(current, total, label=None, token=None, **kwargs):
        updates.append((current, total, label))

    monkeypatch.setattr(window, '_update_compute_progress', capture)

    def fail(_fid):
        raise RuntimeError('register failed')

    monkeypatch.setattr(window, '_on_file_activated', fail)
    window._load_one('register-fail.csv')
    qtbot.waitUntil(lambda: not window._imports.busy)
    log = list(window._imports.progress_log)
    kinds = [item.kind for item in log]
    assert 'stage' in kinds
    assert 'handoff' in kinds
    assert 'waiting_user' in kinds
    assert 'success' not in kinds
    assert kinds[-1] == 'failed'
    stage = next(item for item in log if item.kind == 'stage')
    assert '当前阶段 40%' in stage.headline
    assert stage.indeterminate is False
    assert stage.bar_current == 400 and stage.bar_total == 1000
    handoff = next(item for item in log if item.kind == 'handoff')
    assert handoff.indeterminate is True
    assert handoff.bar_total == 0
    assert '读取完成' in handoff.headline
    assert '导入成功' not in handoff.headline
    assert '100%' not in handoff.headline
    failed = log[-1]
    assert failed.terminal is True
    assert failed.bar_current != failed.bar_total
    assert '导入成功' not in failed.headline
    assert '100%' not in failed.headline
    assert not window.files
    assert errors
    for item in log:
        if item.terminal:
            label = item.status_label
        else:
            phase = '等待处理' if item.kind == 'waiting_user' else item.phase
            label = '导入 1/1' + (f' · {phase}' if phase else '')
        assert (item.bar_current, item.bar_total, label) in updates


def test_success_close_does_not_cancel_the_queued_import(qtbot, monkeypatch, tmp_path):
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: _csv_result())
    first = tmp_path / 'first.csv'
    second = tmp_path / 'second.csv'
    first.write_text('Time,sig\n0,1\n.1,2\n')
    second.write_text('Time,sig\n0,3\n.1,4\n')
    window._load_one(first)
    window._load_one(second)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert not errors
    assert len(window.files) == 2
    successes = [item for item in window._imports.progress_log if item.kind == 'success']
    assert len(successes) == 2
    assert all(item.terminal and item.bar_current == item.bar_total == 1000 for item in successes)


def test_cancel_stays_up_until_reap_and_the_next_import_is_not_cancelled(qtbot, monkeypatch, tmp_path):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QPushButton

    entered = Event()
    release = Event()
    mode = {'slow': True}

    def broker(*args, cancel_check, **kwargs):
        if mode['slow']:
            entered.set()
            while not cancel_check():
                Event().wait(0.01)
            assert release.wait(2)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window.show()
    try:
        window._load_one('slow.csv')
        qtbot.waitUntil(entered.is_set)
        assert window._imports.progress_dialog is None
        button = window._compute_progress.cancel_button
        qtbot.waitUntil(lambda: window._compute_progress._cancel_shown and button.isEnabled())
        qtbot.mouseClick(button, Qt.LeftButton)
        snap = window._imports.current_progress
        assert snap is not None and snap.kind == 'cancelling'
        assert snap.headline == '正在取消…'
        assert not button.isEnabled()
        assert '正在取消' in button.text()
        release.set()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)
        assert not window.files
        assert not errors
        mode['slow'] = False
        path = tmp_path / 'next.csv'
        path.write_text('Time,sig\n0,1\n.1,2\n')
        window._load_one(path)
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
        assert len(window.files) == 1
        assert not errors
    finally:
        release.set()
        window._imports.cancel()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)


def test_can_candidate_after_auto_probe_budget_is_selectable(qtbot, monkeypatch, tmp_path):
    from types import SimpleNamespace
    sets = [[str(tmp_path / f'{i}.dbc')] for i in range(4)]
    for (dbc,) in sets:
        open(dbc, 'w').close()
    probed = []

    def broker(method, path, *, kwargs, **unused):
        if method == 'scan_can_log':
            # The first AUTO_PROBE_LIMIT candidates are probed by the scan child.
            summary = SimpleNamespace(fingerprint=(1, 2), warnings=())
            auto = kwargs['probe_dbc_sets']
            probed.extend(auto)
            return {'summary': summary,
                    'probes': [SimpleNamespace(is_match=True, strength='strong') for _ in auto]}
        if method == 'probe_can_summary':
            probed.append(kwargs['dbc_paths'])
            return SimpleNamespace(is_match=True, strength='strong')
        assert method == 'load_can_log'
        assert kwargs['dbc_paths'] == sets[3]
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    monkeypatch.setattr(window, '_candidate_blf_dbc_paths', lambda path: sets)
    dialog = stub_dbc_dialog(monkeypatch, window, sets[3])
    window._load_one(tmp_path / 'sample.blf')
    qtbot.waitUntil(lambda: not window._imports.busy)
    views = dialog.calls[0]['views']
    assert len(views) == 4
    # Past AUTO_PROBE_LIMIT a candidate is shown unverified, not dropped.
    assert [view.state for view in views].count('unverified') == 1
    assert probed == sets
    assert len(window.files) == 1 and not errors


def test_wwt_blank_replacement_keeps_request_valid_during_view_signals(qtbot, monkeypatch, tmp_path):
    from tests._helpers import wwt_factory as wwt
    from mf4_analyzer.io.loader import DataLoader

    batch = wwt.batch_choice_set(tmp_path, n_display=3, include_no_display=False)

    def broker(method, path, **kwargs):
        return DataLoader.load_wwt_document(path)

    window, errors = _main_window(qtbot, monkeypatch, broker)
    asked, terminals = [], []
    monkeypatch.setattr(window._wwt_import, '_ask_layout', lambda *args: asked.append(1) or True)
    # Model the target watchdog firing during View publication (render slots
    # may process GUI events). Accepted replacement must already own its target.
    window.view_manager.views_changed.connect(window._imports._check_target)
    window._imports.finished.connect(lambda *args: terminals.append(args))
    window._open_data_paths([str(path) for path in batch.ordered_paths])
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert not errors
    assert terminals[0][1] == 'success'
    assert len(asked) == 3
    assert len(window.view_manager.views) == 3


def _drain_lifecycle_deletes():
    import gc
    from PyQt5.QtCore import QCoreApplication, QEvent
    for _ in range(3):
        gc.collect()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QCoreApplication.processEvents()
    gc.collect()


@pytest.mark.parametrize('shutdown', [False, True], ids=['close_only', 'shutdown'])
def test_idle_host_close_gc_releases_application_owned_coordinator(qapp, shutdown):
    import weakref
    from PyQt5 import sip

    _drain_lifecycle_deletes()
    baseline = len(qapp.findChildren(ImportCoordinator))
    hosts, owners = [], []
    try:
        for _ in range(20):
            # Deliberately no qtbot.addWidget/deleteLater: production callers
            # and several UI tests rely on close plus GC for Python-owned hosts.
            host = QWidget()
            owner = ImportCoordinator(host)
            host._imports = owner
            hosts.append(weakref.ref(host))
            owners.append(weakref.ref(owner))
            host.close()
            if shutdown:
                assert owner.shutdown()
            del host, owner
        _drain_lifecycle_deletes()
        assert all(ref() is None for ref in hosts)
        assert all(ref() is None for ref in owners)
        assert len(qapp.findChildren(ImportCoordinator)) == baseline
    finally:
        # Ensure the intentionally RED old implementation cannot leak into
        # other tests. This runs only after the lifecycle assertions above.
        for ref in hosts:
            if ref() is not None and not sip.isdeleted(ref()):
                ref().deleteLater()
        _drain_lifecycle_deletes()


@pytest.mark.parametrize('deletion', ['close_gc', 'delete_qobject'])
def test_active_host_deletion_retains_supervisor_until_cancelled_drain(qapp, qtbot, deletion):
    import weakref
    from PyQt5 import sip

    host = QWidget()
    host_ref = weakref.ref(host)
    entered, release = Event(), Event()
    commits, callbacks, progress, terminals = [], [], [], []

    def broker(method, path, *, cancel_check, progress_callback, **kwargs):
        entered.set()
        assert release.wait(3)
        assert cancel_check()
        progress_callback(1.0, 'late progress')
        return 'late value'

    owner = ImportCoordinator(host, broker=broker)
    host._imports = owner
    owner.finished.connect(lambda *args: terminals.append(args))

    def workflow(request):
        commits.append((yield ImportCall('load_csv', 'x.csv')))

    owner.submit(workflow, on_done=lambda *args: callbacks.append(args),
                 progress_callback=lambda *args: progress.append(args))
    try:
        qtbot.waitUntil(entered.is_set)
        thread_ref = weakref.ref(owner._thread)
        if deletion == 'close_gc':
            host.close()
        else:
            sip.delete(host)
        del host
        _drain_lifecycle_deletes()
        assert host_ref() is None
        assert owner.host is None
        assert owner.closing
        assert owner.parent() is qapp
        assert not sip.isdeleted(owner)
        assert thread_ref() is not None and thread_ref().isRunning()
        release.set()
        qtbot.waitUntil(lambda: sip.isdeleted(owner))
        _drain_lifecycle_deletes()
        assert len(terminals) == 1
        assert terminals[0][1] == 'cancelled'
        assert commits == callbacks == progress == []
        assert thread_ref() is None
    finally:
        if host_ref() is not None and not sip.isdeleted(host_ref()):
            host_ref().deleteLater()
        _drain_lifecycle_deletes()
        release.set()
        qtbot.waitUntil(lambda: sip.isdeleted(owner) or not owner.busy)


_SHARED_AXIS = "MDF shared-axis conversion/alignment/frame"


def _resource_exc(kind, *, requested=None, limit=None, unit="bytes", phase="admission"):
    from mf4_analyzer.io.import_limits import parse_resource_envelope
    from mf4_analyzer.io.import_process import ImportProcessError

    payload = {
        "schema": 1,
        "resource_kind": kind,
        "unit": unit,
        "phase": phase,
        "estimate_basis": "test",
        "label": _SHARED_AXIS,
    }
    if requested is not None:
        payload["requested"] = int(requested)
        payload["limit"] = int(limit)
        payload["components"] = [{
            "name": _SHARED_AXIS, "amount": int(requested), "unit": unit,
        }]
    return ImportProcessError(
        "resource_limit",
        "导入资源超过预算",
        stage="admission",
        detail="worker detail",
        resource=parse_resource_envelope(payload),
        request_id="req-fixed-1",
    )


def _csv_file(path):
    path.write_text("Time,sig\n0,1\n.1,2\n.2,3\n")
    return path


def _patch_message_boxes(monkeypatch, on_resource):
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    shown, critical = [], []

    def drive(self):
        self._captured_text = self._text_label.text()
        self._captured_advice = self._informative_label.text()
        shown.append(self)
        on_resource(self)
        if self.message_result is None:
            self.button("close").click()
        return 0

    monkeypatch.setattr(AppMessageDialog, "exec_", drive)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: critical.append(args))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "exec_", lambda self: 0)
    return shown, critical


def _window_for_broker(qtbot, monkeypatch, broker):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window._imports.broker = broker
    toasts, recent = [], []
    monkeypatch.setattr(window, "toast", lambda *args, **kwargs: toasts.append(args))
    original = window._recent_files.record_file

    def spy(path, *args, **kwargs):
        recent.append(str(path))
        return original(path)

    monkeypatch.setattr(window._recent_files, "record_file", spy)
    return window, toasts, recent


def _action_ids(dialog):
    return [
        button.property("appMessageActionId")
        for button in dialog._buttons.values()
    ]


@pytest.mark.parametrize(
    ("kind", "unit", "requested", "limit", "needle", "forbid"),
    [
        ("memory_estimate", "bytes", 638_976_000, 498_988_944, "约609 MiB", "638,976,000"),
        ("temp_disk", "bytes", 10 * 1024 * 1024, 1024 * 1024, "所在磁盘后重试", None),
        ("channel_count", "count", 120_000, 100_000, "通道数量为 120,000", "MiB"),
        ("not_a_real_kind", "bytes", None, None, "未提供估算", "MiB"),
    ],
)
def test_resource_failure_dialog_uses_structured_copy(
    qtbot, monkeypatch, tmp_path, kind, unit, requested, limit, needle, forbid,
):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.io.import_limits import (
        resource_action_ids, resource_technical_detail, resource_user_text,
    )

    exc = _resource_exc(kind, requested=requested, limit=limit, unit=unit)
    path = _csv_file(tmp_path / "sample.csv")
    calls = []

    def broker(method, file_path, **kwargs):
        calls.append(str(file_path))
        raise exc

    captured = {}

    def on_resource(dialog):
        snap = window._imports.current_progress
        progress = window._imports.progress_dialog
        captured["snap"] = snap
        captured["text"] = dialog._text_label.text()
        captured["actions"] = _action_ids(dialog)
        captured["plain"] = dialog._text_label.textFormat() == Qt.PlainText
        captured["detail_hidden"] = dialog._detailed_label.isHidden()
        dialog.button("toggle_details").click()
        dialog._resource_controller.copy_button.click()
        captured["clipboard"] = QApplication.clipboard().text()
        captured["detail"] = dialog._detailed_label.text()
        captured["detail_open"] = not dialog._detailed_label.isHidden()
        captured["toggle_id"] = dialog.button("toggle_details").property("appMessageActionId")
        assert progress is None
        bar = window._compute_progress
        assert not bar.isHidden()
        assert bar.bar.minimum() != bar.bar.maximum()
        assert snap is not None and snap.kind == "waiting_user" and snap.indeterminate is False
        assert "等待处理导入错误" in snap.headline

    shown, critical = _patch_message_boxes(monkeypatch, on_resource)
    window, toasts, recent = _window_for_broker(qtbot, monkeypatch, broker)
    window._load_one(str(path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(shown) == 1 and not critical
    assert captured["plain"] is True
    assert captured["detail_hidden"] is True and captured["detail_open"] is True
    assert captured["toggle_id"] == "toggle_details"
    assert captured["text"] == resource_user_text(exc)
    assert needle in captured["text"]
    assert "shared-axis" not in captured["text"]
    assert set(captured["actions"]) == set(resource_action_ids(exc))
    assert set(captured["actions"]) == {"close", "toggle_details"}
    if forbid:
        assert forbid not in captured["text"]
    assert captured["detail"] == resource_technical_detail(
        exc, stage=exc.stage, detail=exc.detail, request_id=exc.request_id,
    )
    assert _SHARED_AXIS in captured["detail"]
    assert "req-fixed-1" in captured["clipboard"]
    if requested is not None:
        assert f"{int(requested):,}" in captured["clipboard"]
        assert f"{int(requested):,}" in captured["detail"]
    else:
        assert "未提供估算" in captured["clipboard"]
    assert calls == [str(path)]
    assert not window.files
    assert str(path) not in recent
    assert not any(len(item) > 1 and item[1] == "success" for item in toasts)


@pytest.mark.parametrize(
    ("suffix", "native", "kind", "phase", "offer"),
    [
        (".mf4", False, "memory_estimate", "mdf_shared_axis", True),
        (".mf4", False, "worker_memory", "runtime", True),
        (".mf4", False, "memory_error", "runtime", True),
        (".mf4", True, "memory_estimate", "mdf_shared_axis", False),
        (".mdf", False, "memory_estimate", "mdf_shared_axis", False),
        (".mf4", False, "memory_estimate", "mdf_admission", False),
        (".mf4", False, "temp_disk", "storage", False),
    ],
)
def test_multirate_hint_follows_failed_open(
    qtbot, monkeypatch, tmp_path, suffix, native, kind, phase, offer,
):
    exc = _resource_exc(kind, requested=200, limit=100, phase=phase)

    def broker(*args, **kwargs):
        raise exc

    shown, _ = _patch_message_boxes(monkeypatch, lambda dialog: None)
    window, _, _ = _window_for_broker(qtbot, monkeypatch, broker)
    window.navigator.set_mf4_multirate_enabled(native)
    path = tmp_path / ("sample" + suffix)
    path.touch()
    window._load_one(str(path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(shown) == 1
    assert ("多采样率" in shown[0]._captured_text) is offer
    assert ("multirate_retry" in shown[0]._buttons) is offer
    assert window.navigator.mf4_multirate_enabled() is native


@pytest.mark.parametrize("outcome", ["refused", "replaced", "cancelled", "retired"])
def test_multirate_retry_checks_source_and_never_loops(qtbot, monkeypatch, tmp_path, outcome):
    path = tmp_path / "sample.mf4"
    path.touch()
    calls = []

    def broker(method, file_path, **kwargs):
        calls.append(method)
        raise _resource_exc("worker_memory", requested=200, limit=100, phase="runtime")

    def choose(dialog):
        if len(shown) == 1:
            if outcome == "replaced":
                path.write_bytes(b"new contents")
            elif outcome == "cancelled":
                window._imports.cancel()
            elif outcome == "retired":
                window.view_manager.views = [window.view_manager._make(0)]
            dialog.button("multirate_retry").click()

    shown, critical = _patch_message_boxes(monkeypatch, choose)
    window, _, recent = _window_for_broker(qtbot, monkeypatch, broker)
    window._open_data_paths([str(path)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=10000)
    retried = outcome == "refused"
    assert calls == (["load_mf4", "load_mf4_native"] if retried else ["load_mf4"])
    assert window.navigator.mf4_multirate_enabled() is retried
    assert not window.files and not recent and not critical
    if outcome in {"refused", "replaced"}:
        assert len(shown) == 2 and set(shown[-1]._buttons) == {"close", "toggle_details"}
        if outcome == "replaced":
            assert "源文件已更改" in shown[-1]._captured_text


def test_close_does_not_retry_or_reregister_successful_files(
    qtbot, monkeypatch, tmp_path,
):
    first = _csv_file(tmp_path / "a.csv")
    failed = _csv_file(tmp_path / "bad.csv")
    third = _csv_file(tmp_path / "c.csv")
    exc = _resource_exc("memory_estimate", requested=638_976_000, limit=498_988_944)
    names = []

    def broker(method, file_path, **kwargs):
        names.append(Path(str(file_path)).name)
        if Path(str(file_path)).name == failed.name:
            raise exc
        return _csv_result()

    captured = {}

    def on_close(dialog):
        captured["actions"] = _action_ids(dialog)

    shown, critical = _patch_message_boxes(monkeypatch, on_close)
    window, toasts, recent = _window_for_broker(qtbot, monkeypatch, broker)
    window._open_data_paths([str(first), str(failed), str(third)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(shown) == 1 and not critical
    assert set(captured["actions"]) == {"close", "toggle_details"}
    assert names == ["a.csv", "bad.csv", "c.csv"]
    assert len(window.files) == 2
    loaded = {fd.filename for fd in window.files.values()}
    assert loaded == {"a.csv", "c.csv"}
    assert str(failed) not in recent
    assert not any(len(item) > 1 and item[1] == "success" and "bad.csv" in item[0] for item in toasts)


def test_retry_does_not_start_while_the_worker_is_alive(qtbot, tmp_path):
    path = _csv_file(tmp_path / "busy.csv")
    entered, release = Event(), Event()
    calls = []

    def broker(method, file_path, **kwargs):
        calls.append(str(file_path))
        entered.set()
        assert release.wait(2)
        return _csv_result()

    host = QWidget()
    qtbot.addWidget(host)
    owner = ImportCoordinator(host, broker=broker)

    def workflow(request):
        yield ImportCall("load_csv", str(path))

    owner.submit(workflow)
    qtbot.waitUntil(entered.is_set)
    try:
        assert owner._thread is not None
        assert owner._can_retry_source(owner._active, owner._last_call) is False
        assert calls == [str(path)]
    finally:
        release.set()
    qtbot.waitUntil(lambda: not owner.busy, timeout=15000)


def test_timeout_extension_does_not_offer_resource_recheck(qtbot, monkeypatch, tmp_path):
    from mf4_analyzer.io.import_limits import default_limits
    from mf4_analyzer.io.import_process import ImportProcessError
    from mf4_analyzer.ui_kit import message_dialog
    from PyQt5.QtWidgets import QMessageBox

    path = _csv_file(tmp_path / "slow.csv")
    probes = {"defaults": 0, "resource_dialogs": 0}
    real_default = default_limits

    def counting_default():
        probes["defaults"] += 1
        return real_default()

    def refuse_resource_dialog(*args, **kwargs):
        probes["resource_dialogs"] += 1
        raise AssertionError("timeout dialog must not become a resource recheck")

    monkeypatch.setattr("mf4_analyzer.io.import_limits.default_limits", counting_default)
    monkeypatch.setattr(
        message_dialog, "build_import_resource_dialog", refuse_resource_dialog, raising=False,
    )
    calls = []

    def broker(method, file_path, **kwargs):
        limits = kwargs.get("limits")
        calls.append(None if limits is None else (
            limits.max_memory_bytes, limits.max_output_bytes, limits.timeout_seconds,
        ))
        if len(calls) == 1:
            raise ImportProcessError("timeout", "timed out", stage="读取")
        return _csv_result()

    window, _toasts, _recent = _window_for_broker(qtbot, monkeypatch, broker)

    def choose(box):
        labels = [button.text() for button in box.buttons()]
        ids = [button.property("appMessageActionId") for button in box.buttons()]
        assert "延长并重试" in labels and "取消导入" in labels
        assert "recheck_retry" not in ids
        assert "重新检查并重试" not in labels
        next(button for button in box.buttons() if button.text() == "延长并重试").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec_", choose)
    window._load_one(str(path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert probes["resource_dialogs"] == 0
    assert len(calls) == 2
    assert calls[0][0] == calls[1][0] and calls[0][1] == calls[1][1]
    assert calls[1][2] == calls[0][2] * 2
    assert probes["defaults"] == 1


def test_project_restore_and_batch_dbc_use_the_resource_dialog(
    qtbot, monkeypatch, tmp_path,
):
    from mf4_analyzer.io.import_limits import resource_user_text

    exc = _resource_exc("memory_estimate", requested=638_976_000, limit=498_988_944,
                        phase="mdf_shared_axis")
    source = tmp_path / "restore.mf4"
    source.touch()
    state = {"fail": False}
    calls = []

    def broker(method, file_path, **kwargs):
        calls.append(Path(str(file_path)).name)
        if state["fail"]:
            raise exc
        return _csv_result()

    shown, critical = _patch_message_boxes(monkeypatch, lambda dialog: None)
    window, _toasts, _recent = _window_for_broker(qtbot, monkeypatch, broker)
    window.navigator.set_mf4_multirate_enabled(False)
    window._load_one(str(source))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    project = tmp_path / "restore.tlproj"
    assert window.save_project(project)
    state["fail"] = True
    before = len(calls)
    window.navigator.set_mf4_multirate_enabled(True)
    window.open_project(project)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(shown) == 1 and not critical
    assert shown[0]._captured_text == resource_user_text(exc)
    assert "multirate_retry" not in shown[0]._buttons
    assert "shared-axis" not in shown[0]._captured_text
    assert calls[before:] == ["restore.mf4"]
    assert not window.files

    blf = tmp_path / "batch.blf"
    blf.write_bytes(b"not-a-real-blf")
    calls.clear()
    resolved = []

    def batch_broker(method, file_path, **kwargs):
        calls.append(method)
        raise exc

    window._imports.broker = batch_broker
    window.resolve_blf_dbc_paths_for_batch_async(
        [blf], coordinator=window._imports, on_resolved=resolved.append,
    )
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert calls == ["scan_can_log"]
    assert len(shown) == 2
    assert shown[-1]._captured_text == resource_user_text(exc)
    assert not critical
    # The legacy path-list callback signals completion with None when
    # no source resolved. A failed scan must never return a usable DBC.
    assert resolved == [None]


@pytest.mark.parametrize('outcome', ['success', 'error', 'cancel', 'invalidate_session'])
def test_completed_call_releases_bound_transform_and_large_kwargs(qapp, qtbot, monkeypatch, outcome):
    import weakref
    import numpy as np
    from PyQt5 import sip

    # A synchronous diagnostic handler, like production. pytest's capturing
    # handlers retain traceback frames (and their arrays) until test teardown.
    import io
    import logging
    sink = io.StringIO()
    diagnostic = logging.Logger("import-lifetime-test")
    diagnostic.addHandler(logging.StreamHandler(sink))
    monkeypatch.setattr("mf4_analyzer.ui.main_window.import_coordinator.logger", diagnostic)

    class Host(QWidget):
        def transform(self, path, result):
            return result

    host = Host()
    payload = np.arange(1024.)
    host_ref, payload_ref = weakref.ref(host), weakref.ref(payload)
    entered, release = Event(), Event()
    terminals = []

    def broker(method, path, **kwargs):
        entered.set()
        assert release.wait(3)
        if outcome == 'error':
            raise ValueError('bad data')
        return 1

    def workflow(request, transform=host.transform, frames=payload):
        yield ImportCall('load_can', 'frames', kwargs={'frames': frames}, transform=transform)

    owner = ImportCoordinator(host, broker=broker)
    owner.finished.connect(lambda request_id, status, value: terminals.append(status))
    owner.submit(workflow)
    del workflow, payload
    try:
        qtbot.waitUntil(entered.is_set)
        if outcome in ('cancel', 'invalidate_session'):
            getattr(owner, outcome)()
        release.set()
        qtbot.waitUntil(lambda: not owner.busy)
        _drain_lifecycle_deletes()
        assert payload_ref() is None
        if outcome == "error":
            assert "bad data" in sink.getvalue()
            assert owner.failures[-1]["detail"] == "bad data"
        assert len(terminals) == 1
        # The next request still runs, independently of retired call cleanup.
        def next_workflow(request):
            yield ImportCall('load_csv', 'next')
        owner.submit(next_workflow)
        qtbot.waitUntil(lambda: not owner.busy)
        assert len(terminals) == 2
        owner.shutdown()
        host.close()
        del host
        _drain_lifecycle_deletes()
        assert host_ref() is None
    finally:
        release.set()
        if host_ref() is not None and not sip.isdeleted(host_ref()):
            host_ref().deleteLater()
        _drain_lifecycle_deletes()


def _track_progress_dialogs(monkeypatch):
    from mf4_analyzer.ui_kit.import_progress_dialog import ImportProgressDialog

    constructed = []
    original = ImportProgressDialog.__init__

    def init(self, *args, **kwargs):
        constructed.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ImportProgressDialog, "__init__", init)
    return constructed


def test_ordinary_fast_and_slow_open_never_construct_a_progress_dialog(qtbot, monkeypatch):
    """Ordinary open keeps progress on the status bar past the old 250 ms delay."""
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui_kit.import_progress_dialog import ImportProgressDialog

    constructed = _track_progress_dialogs(monkeypatch)
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **kw: _csv_result())
    window.show()
    window._load_one("fast.csv")
    qtbot.waitUntil(lambda: bool(window.files) and not window._imports.busy)
    assert constructed == []
    assert window._imports.progress_dialog is None
    assert not window._imports._progress_show_timer.isActive()
    assert not window._compute_progress._cancel_shown
    assert not errors

    entered, release = Event(), Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return _csv_result()

    window._imports.broker = slow
    window._load_one("slow.csv")
    try:
        qtbot.waitUntil(entered.is_set)
        qtbot.wait(300)
        window._imports._show_progress_dialog()
        assert constructed == []
        assert window._imports.progress_dialog is None
        assert not window._imports._progress_show_timer.isActive()
        bar = window._compute_progress
        assert not bar.isHidden()
        assert bar._full_label == "导入 1/1 · 读取数据"
        assert bar.label.toolTip().endswith("slow.csv")
        assert bar._cancel_shown
        assert bar.cancel_button.text() == "取消导入"
        assert bar.cancel_button.isEnabled()
        assert bar.cancel_button.accessibleName() == "取消导入"
        assert not any(isinstance(widget, ImportProgressDialog)
                       for widget in QApplication.topLevelWidgets())
    finally:
        release.set()
        window._imports.cancel()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)


def test_ordinary_user_wait_keeps_the_decision_dialog_without_a_progress_window(
    qtbot, monkeypatch,
):
    from mf4_analyzer.io.import_process import ImportProcessError
    from PyQt5.QtWidgets import QMessageBox

    constructed = _track_progress_dialogs(monkeypatch)
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: _csv_result())

    def broker(method, path, *, limits, **kwargs):
        raise ImportProcessError("timeout", "timed out", stage="读取")

    window._imports.broker = broker

    observed = []

    def choose(box):
        bar = window._compute_progress
        observed.append((
            window._imports.progress_dialog, window._imports.current_progress,
            bar._full_label, bar.label.toolTip(), bar.bar.minimum(), bar.bar.maximum(),
            bar.bar.value(), bar._cancel_shown and bar.cancel_button.isEnabled(),
        ))
        next(button for button in box.buttons() if button.text() == "取消导入").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec_", choose)
    window._load_one("slow.csv")
    qtbot.waitUntil(lambda: not window._imports.busy)
    (dialog, snap, label, tooltip, minimum, maximum, value, cancel_enabled), = observed
    assert dialog is None
    assert snap is not None and snap.kind == "waiting_user"
    assert snap.indeterminate is False
    assert "等待确认是否延长并重试" in snap.headline
    assert label == "导入 1/1 · 等待处理"
    assert tooltip.endswith("slow.csv")
    assert minimum != maximum and value != maximum
    assert cancel_enabled
    assert constructed == []
    assert not window.files
    assert not errors


def test_stale_status_cancel_does_not_cancel_the_next_import(qtbot, monkeypatch, tmp_path):
    from PyQt5.QtCore import Qt

    entered, release = Event(), Event()
    next_entered, next_release = Event(), Event()
    mode = {"slow": True}

    def broker(*args, cancel_check, **kwargs):
        if mode["slow"]:
            entered.set()
            while not cancel_check():
                Event().wait(0.01)
            assert release.wait(2)
            return _csv_result()
        next_entered.set()
        assert next_release.wait(2)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window.show()
    try:
        window._load_one("slow.csv")
        qtbot.waitUntil(entered.is_set)
        binding = window._status_import_cancel
        assert binding is not None
        stale = binding[1]
        button = window._compute_progress.cancel_button
        qtbot.mouseClick(button, Qt.LeftButton)
        snap = window._imports.current_progress
        assert snap is not None and snap.kind == "cancelling"
        assert not button.isEnabled()
        assert "正在取消" in button.text()
        release.set()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)
        assert window._status_import_cancel is None
        mode["slow"] = False
        path = tmp_path / "next.csv"
        path.write_text("Time,sig\n0,1\n.1,2\n")
        window._load_one(path)
        qtbot.waitUntil(next_entered.is_set, timeout=15000)
        stale()
        assert window._imports.busy
        assert window._compute_progress.cancel_button.isEnabled()
        assert window._imports.current_progress.kind != "cancelling"
        next_release.set()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
        assert len(window.files) == 1
        assert not errors
    finally:
        release.set()
        next_release.set()
        window._imports.cancel()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)


def test_stale_import_finish_preserves_new_cancel_and_complete_path(qtbot, monkeypatch, tmp_path):
    from PyQt5.QtCore import Qt

    first_entered, first_release = Event(), Event()
    entered, release = Event(), Event()
    first = tmp_path / "a" / "same.csv"
    second = tmp_path / "b" / "same.csv"
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("Time,sig\n0,1\n.1,2\n")

    def broker(method, path, **kwargs):
        if Path(path) == first:
            first_entered.set()
            assert first_release.wait(5)
        else:
            entered.set()
            assert release.wait(5)
        return _csv_result()

    window, errors = _main_window(qtbot, monkeypatch, broker)
    window.show()
    window._load_one(first)
    try:
        qtbot.waitUntil(first_entered.is_set)
        previous = window._import_progress_token
    finally:
        first_release.set()
    qtbot.waitUntil(lambda: not window._imports.busy)
    window._load_one(second)
    try:
        qtbot.waitUntil(entered.is_set)
        progress = window._compute_progress
        binding = window._status_import_cancel
        window._release_import_progress(previous)
        assert window._status_import_cancel is binding
        assert progress.cancel_button.isVisible()
        assert progress.label.toolTip() == str(second)
        qtbot.mouseClick(progress.cancel_button, Qt.LeftButton)
        assert window._imports.current_progress.kind == "cancelling"
        assert progress.label.toolTip() == str(second)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not window._imports.busy)
    assert len(window.files) == 1
    assert not errors


def test_cancel_progress_rejects_a_different_request_id(qtbot):
    from types import SimpleNamespace

    host = QWidget()
    qtbot.addWidget(host)
    owner = ImportCoordinator(host, broker=lambda *a, **k: None)
    queued = SimpleNamespace(request_id="queued", cancel_event=Event())
    current = SimpleNamespace(
        request_id="current", progress_callback=None, cancel_event=Event(),
    )
    owner._queue.append(queued)
    owner._active = current
    owner.open_progress(current, None, title="导入文件", file_count=1, path="a.csv")
    assert not owner._progress_show_timer.isActive()
    assert owner.cancel_progress("queued") is False
    assert not current.cancel_event.is_set()
    assert not queued.cancel_event.is_set()
    assert owner.cancel_progress("current") is True
    assert current.cancel_event.is_set()
    assert queued.cancel_event.is_set()
    owner.dismiss_progress(current)


def test_project_restore_still_opens_its_own_progress_window(qtbot, monkeypatch, tmp_path):
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **k: _csv_result())
    path = tmp_path / "source.csv"
    path.write_text("Time,sig\n0,1\n.1,2\n")
    window._load_one(path)
    qtbot.waitUntil(lambda: not window._imports.busy)
    project = tmp_path / "previous.tlproj"
    window.save_project(project)
    entered, release = Event(), Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return _csv_result()

    window._imports.broker = slow
    window.open_project(project)
    try:
        qtbot.waitUntil(entered.is_set)
        dialog = window._imports.progress_dialog
        assert dialog is not None
        assert window._imports._progress_show_timer.isActive() or dialog.isVisible()
        assert not window._compute_progress._cancel_shown
    finally:
        release.set()
        window._imports.cancel()
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=4000)
        assert not errors


def test_fast_import_finishes_before_progress_dialog_show(qtbot, monkeypatch):
    from mf4_analyzer.ui_kit.import_progress_dialog import ImportProgressDialog

    shown = []
    original_show = ImportProgressDialog.show

    def show(dialog):
        shown.append(dialog)
        return original_show(dialog)

    monkeypatch.setattr(ImportProgressDialog, "show", show)
    window, errors = _main_window(qtbot, monkeypatch, lambda *a, **kw: _csv_result())
    # Control the display deadline independently of CI load.
    window._imports._progress_show_timer.setInterval(60_000)
    window._load_one("fast.csv")
    qtbot.waitUntil(lambda: bool(window.files) and not window._imports.busy)
    assert window._imports.current_progress is None
    assert not window._imports._progress_show_timer.isActive()
    assert not shown
    assert not errors


def _real_idle_reader_window(qtbot, monkeypatch):
    """Offscreen MainWindow with a real idle reader process; launches are recorded."""
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.ui.main_window import MainWindow

    launches = []
    launch = process._launch_worker

    def observe(request, diagnostics):
        proc = launch(request, diagnostics)
        launches.append((request.parent, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", observe)
    window = MainWindow()
    qtbot.addWidget(window)
    errors = []
    monkeypatch.setattr(window, '_show_async_import_error', errors.append)
    monkeypatch.setattr(window, 'toast', lambda *a, **k: None)
    imports = window._imports
    prewarm = imports._prewarm = ResidentReader()
    window.show()
    return window, prewarm, launches, errors


def _assert_reaped(launch):
    root, proc = launch
    assert proc.poll() is not None
    assert not root.exists()


@pytest.fixture
def _close_prewarm():
    owned = []
    yield owned.append
    for prewarm in owned:
        prewarm.close()
        if prewarm._thread is not None:
            prewarm._thread.join(timeout=10)


def test_opening_the_recent_menu_prepares_the_reader(qtbot, monkeypatch):
    """Review plan 2026-12-11 T7: the recent menu warms the reader like the open dialog."""
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    calls = []
    monkeypatch.setattr(window._imports, "prepare_open", lambda: calls.append(1))
    window.toolbar.recent_menu_about_to_show.emit()
    assert calls == [1]


@pytest.mark.parametrize("phase", ["preparing", "ready"])
def test_hiding_the_window_reaps_the_idle_reader(qtbot, monkeypatch, _close_prewarm, phase):
    window, prewarm, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    _close_prewarm(prewarm)
    window._imports.prepare_open()
    qtbot.waitUntil(lambda: len(launches) == 1, timeout=5000)
    if phase == "ready":
        qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=15000)
    started = monotonic()
    window.hide()
    qtbot.waitUntil(lambda: not prewarm.running, timeout=10000)
    # Hidden release is prompt, not the 30 s idle deadline.
    assert monotonic() - started < 10
    _assert_reaped(launches[0])
    assert not window._imports._prewarm_timer.isActive()
    # A queue drain while hidden does not prepare a replacement.
    window._imports._start_next()
    window._imports.prepare_open()
    assert not prewarm.running and len(launches) == 1
    assert not errors


def test_hiding_after_claim_lets_the_claimed_import_finish(qtbot, monkeypatch, _close_prewarm, tmp_path):
    window, prewarm, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    _close_prewarm(prewarm)
    window._imports.prepare_open()
    qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=15000)
    claimed, hidden = Event(), Event()
    claim = prewarm.claim

    def claim_then_wait_for_hide(*args, **kwargs):
        ready = claim(*args, **kwargs)
        claimed.set()
        assert hidden.wait(5)
        return ready

    monkeypatch.setattr(prewarm, "claim", claim_then_wait_for_hide)
    path = tmp_path / "claimed.csv"
    path.write_text("Time,sig\n0,1\n.1,2\n.2,3\n")
    window._load_one(path)
    qtbot.waitUntil(claimed.is_set, timeout=5000)
    window.hide()
    hidden.set()
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert not errors
    assert len(window.files) == 1
    assert len(launches) == 1, "the claimed reader parsed the file"
    qtbot.waitUntil(lambda: not prewarm.running, timeout=10000)
    _assert_reaped(launches[0])


def test_showing_again_prepares_one_new_idle_reader(qtbot, monkeypatch, _close_prewarm):
    window, prewarm, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    _close_prewarm(prewarm)
    window._imports.prepare_open()
    qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=15000)
    window.hide()
    qtbot.waitUntil(lambda: not prewarm.running, timeout=10000)
    window.show()
    qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=15000)
    # The first child was gone before the second one was prepared.
    assert len(launches) == 2
    _assert_reaped(launches[0])
    window._imports.prepare_open()
    assert len(launches) == 2
    assert not errors


@pytest.mark.parametrize("choice", ["success", "changed", "pressure", "second_failure", "timeout", "view_closed"])
def test_interactive_head_hdf_attempt_is_bound_to_one_file_and_snapshot(
    qtbot, monkeypatch, tmp_path, choice,
):
    from mf4_analyzer.io import import_limits as limits, import_process as process

    first = tmp_path / "A.hdf"
    first.write_bytes(b"original")
    second = _csv_file(tmp_path / "B.csv")
    MiB = 1 << 20
    default = limits.ImportLimits(220 * MiB, 110 * MiB)
    estimate = limits.HeadHdfMemoryEstimate(136 * MiB, 198 * MiB, 180 * MiB,
                                           111 * MiB, 196 * MiB, 83 * MiB)
    soft = limits.ImportResourceError(
        "HEAD HDF", estimate.admission_bytes, default.max_memory_bytes,
        phase=estimate.phase, estimate_basis=limits.HEAD_HDF_ESTIMATE_BASIS,
        head_hdf_memory=estimate,
    )
    following = limits.ImportLimits(240 * MiB, 120 * MiB)
    attempts = []
    monkeypatch.setattr(limits, "default_limits", lambda: following if attempts else default)
    assessed = []

    def assess(facts, budget):
        assessed.append(1)
        available = 1024 * MiB if choice != "pressure" or len(assessed) == 1 else 700 * MiB
        return limits.plan_head_hdf_attempt(
            facts, budget, available=available, platform="win32", monitoring_ready=True,
        )

    monkeypatch.setattr(process, "assess_head_hdf_attempt", assess)
    son = tuple(process.source_snapshot(first))

    def broker(method, path, **kwargs):
        once = kwargs.get("head_hdf_attempt")
        attempts.append((method, kwargs.get("limits"), once))
        if method == "load_hdf":
            if once is not None:
                assert kwargs["expected_snapshot"] == son
                if choice == "timeout":
                    raise process.ImportProcessError("timeout", "time")
            if (once is None and len(attempts) == 1) or choice == "second_failure":
                raise process.ImportProcessError("resource_limit", str(soft),
                                                  resource=limits.parse_resource_envelope(soft.to_envelope()),
                                                  source=son)
            df, chs, units = _csv_result()[:3]
            return [{"data": df, "channels": chs, "units": units, "label_suffix": "1x"}]
        return _csv_result()

    def on_dialog(dialog):
        button = dialog._buttons.get("attempt_once")
        if button is None:
            assert choice in ("changed", "pressure", "second_failure")
            return
        assert dialog.default_button() is dialog.button("close")
        assert dialog.escape_button() is dialog.button("close")
        if choice == "changed":
            first.write_bytes(b"replacement")
        if choice == "view_closed":
            window.view_manager.views = [window.view_manager._make(0)]
        button.click()

    shown, critical = _patch_message_boxes(monkeypatch, on_dialog)
    window, _toasts, recent = _window_for_broker(qtbot, monkeypatch, broker)
    if choice == "timeout":
        monkeypatch.setattr(window._imports, "_choose_timeout_retry",
                            lambda request: limits.replace(request.limits, timeout_seconds=3600))
    window._open_data_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=10000)
    assert not critical
    assert attempts[0] == ("load_hdf", default, None)
    if choice == "view_closed":
        assert len(attempts) == 1 and recent == []
        return
    assert attempts[-1] == ("load_csv", following, None)
    assert sum(item[2] is not None for item in attempts) == int(
        choice in ("success", "second_failure", "timeout")
    )
    assert len(shown) == (2 if choice in ("changed", "pressure", "second_failure") else 1)
    if choice == "changed":
        assert "源文件已更改" in shown[1]._captured_text
    if choice == "pressure":
        assert "余量不足" in shown[1]._captured_text
    if choice == "timeout":
        assert attempts[2][1].max_memory_bytes == default.max_memory_bytes
        assert attempts[2][1].timeout_seconds == 3600
    assert recent == ([str(first), str(second)] if choice in ("success", "timeout") else [str(second)])


# ---------------------------------------------------------------------------
# Follow-up plan T7: a CAN decode reader warms while the scan runs
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("outcome", [
    "accepted", "closed", "replacement", "timeout", "ordinary", "monitor_lost",
])
def test_interactive_mf4_memory_attempt_is_single_and_mode_bound(qtbot, monkeypatch, tmp_path, outcome):
    from mf4_analyzer.io import import_limits as limits, import_process as process

    source = tmp_path / "source.mf4"
    source.write_bytes(b"original")
    next_file = _csv_file(tmp_path / "next.csv")
    snapshot = tuple(process.source_snapshot(source))
    mib = 1 << 20
    ordinary = limits.ImportLimits(64 * mib, 32 * mib)
    estimate = dict(version=1, basis="mf4_shared", ledger_bytes=100 * mib, worker_bytes=90 * mib,
                    output_bytes=45 * mib, receive_bytes=100 * mib)
    monkeypatch.setattr(limits, "default_limits", lambda: ordinary)
    monkeypatch.setitem(limits._IMPORT_MEMORY_CALIBRATIONS, (sys.platform, False, "mf4_shared"),
                        limits.ImportMemoryCalibration(20 * mib, 20 * mib, 40 * mib, 512 * mib,
                                                       staged_start=True))
    assessments = []

    def assess(facts, budget, **kwargs):
        assessments.append(budget)
        return limits.plan_import_memory_attempt(
            facts, budget, platform=sys.platform, available=512 * mib,
            monitoring_ready=outcome != "monitor_lost" or len(assessments) == 1, **kwargs,
        )

    monkeypatch.setattr(process, "assess_import_memory_attempt", assess, raising=False)
    calls = []

    def broker(method, path, **kwargs):
        calls.append((method, kwargs.get("limits"), kwargs.get("import_attempt")))
        if method == "estimate_import_memory":
            assert kwargs["kwargs"] == {"read_method": "load_mf4"}
            return estimate
        if method == "load_csv":
            return _csv_result()
        if outcome == "ordinary":
            return _csv_result()[:3]
        if kwargs.get("import_attempt") is None:
            refusal = limits.ImportResourceError("MDF shared-axis", 70 * mib, 64 * mib,
                                                 phase="mdf_shared_axis")
            raise process.ImportProcessError("resource_limit", str(refusal), source=snapshot,
                                             resource=limits.parse_resource_envelope(refusal.to_envelope()))
        assert kwargs["expected_snapshot"] == snapshot
        if outcome == "timeout":
            raise process.ImportProcessError("timeout", "time")
        return kwargs["attempt_transform"](_csv_result()[:3])

    def choose(dialog):
        if dialog._buttons.get("attempt_once") is None:
            return
        assert "电脑可能变慢" in dialog._informative_label.text()
        assert set(dialog._buttons) == {"multirate_retry", "attempt_once", "toggle_details", "close"}
        assert "完整估算" not in dialog._text_label.text()
        assert dialog.default_button() is dialog.button("close")
        if outcome == "replacement":
            source.write_bytes(b"changed after confirmation")
        dialog.button("close" if outcome == "closed" else "attempt_once").click()

    _shown, critical = _patch_message_boxes(monkeypatch, choose)
    window, _toasts, recent = _window_for_broker(qtbot, monkeypatch, broker)
    window._open_data_paths([str(source), str(next_file)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=10000)

    assert [method for method, _limits, _attempt in calls] == [
        "load_mf4", *([] if outcome == "ordinary" else ["estimate_import_memory"]),
        *(["load_mf4"] if outcome in {"accepted", "timeout"} else []), "load_csv",
    ]
    assert calls[-1] == ("load_csv", ordinary, None)
    assert recent == ([str(source), str(next_file)] if outcome in {"ordinary", "accepted"}
                      else [str(next_file)])
    assert len(critical) == int(outcome == "timeout")
    if outcome == "monitor_lost":
        assert len(_shown) == 2 and "无法可靠监测" in _shown[-1]._captured_text


@pytest.mark.parametrize("over_cap", [False, True])
def test_uncalibrated_format_gets_advice_that_matches_its_buttons(
    qtbot, monkeypatch, tmp_path, over_cap,
):
    from mf4_analyzer.io import import_limits as limits, import_process as process

    path = _csv_file(tmp_path / "big.csv")
    monkeypatch.delitem(limits._IMPORT_MEMORY_CALIBRATIONS,
                        (sys.platform, bool(getattr(sys, "frozen", False)), "csv"), raising=False)
    mib = 1 << 20
    refusal = limits.ImportResourceError("table", (3000 if over_cap else 600) * mib, 500 * mib)
    calls, actions = [], []

    def broker(method, file_path, **kwargs):
        calls.append(method)
        raise process.ImportProcessError(
            "resource_limit", str(refusal), source=tuple(process.source_snapshot(path)),
            resource=limits.parse_resource_envelope(refusal.to_envelope()))

    shown, critical = _patch_message_boxes(
        monkeypatch, lambda dialog: actions.append(_action_ids(dialog)))
    window, _toasts, _recent = _window_for_broker(qtbot, monkeypatch, broker)
    window._open_data_paths([str(path)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=10000)

    assert calls == ["load_csv"] and len(shown) == 1 and not critical
    assert set(actions[0]) == {"close", "toggle_details"}
    text = shown[0]._captured_text
    # Same wording as the planner, see tests/test_import_limits.py.
    assert shown[0]._captured_advice == limits.ATTEMPT_UNSUPPORTED_REASON
    assert "仅本次尝试" not in text and "扩额" not in text
    assert ("可关闭不需要的来源或其他占用内存的程序" in text) is not over_cap
    assert ("关闭其他程序不会提高这个上限" in text) is over_cap


class _RecordingReader:
    """Coordinator-side stand-in for ``ResidentReader``; records lifecycle calls."""

    def __init__(self):
        self.events = []
        self.running = self.alive = self.low = False

    def memory_is_low(self):
        return self.low

    def start(self, **options):
        self.events.append(("start", options))

    def release(self):
        self.events.append(("release",))

    def discard(self):
        self.events.append(("discard",))

    def close(self):
        self.events.append(("close",))

    def count(self, name):
        return sum(event[0] == name for event in self.events)


def _can_open_window(qtbot, monkeypatch, tmp_path, *, auto=True):
    """Offscreen MainWindow with a stubbed reader and an in-process broker."""
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    from mf4_analyzer.io import DataLoader
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    dbc_dir = tmp_path if auto else tmp_path / "elsewhere"
    dbc_dir.mkdir(exist_ok=True)
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    calls = []

    def broker(method, path, *, kwargs=None, prewarm=None, cancel_check=None,
               progress_callback=None, **_options):
        calls.append((method, prewarm))
        options = dict(kwargs or {})
        if method == "probe_can_summary":
            path = options.pop("summary")
        return getattr(DataLoader, method)(path, **options)

    window, errors = _main_window(qtbot, monkeypatch, broker)
    imports = window._imports
    reader = imports._prewarm = _RecordingReader()
    window.show()
    qtbot.waitExposed(window)
    return window, errors, blf, dbc, calls, reader


@pytest.mark.parametrize("auto", [True, False])
def test_every_step_of_a_can_open_is_offered_the_one_reader(qtbot, monkeypatch, tmp_path, auto):
    window, errors, blf, dbc, calls, reader = _can_open_window(
        qtbot, monkeypatch, tmp_path, auto=auto)
    stub_dbc_dialog(monkeypatch, window, "first" if auto else [dbc])

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not errors and len(window.files) == 1
    steps = ["scan_can_log", "load_can_log"]
    if not auto:
        steps.insert(1, "probe_can_summary")
    assert calls == [(step, reader) for step in steps]
    # The reader stays for the next file.
    assert reader.count("discard") == 0


def test_hiding_and_closing_release_the_reader_but_cancelling_does_not(
    qtbot, monkeypatch, tmp_path,
):
    window, errors, blf, dbc, calls, reader = _can_open_window(qtbot, monkeypatch, tmp_path)
    imports = window._imports
    # A running import that is cancelled replaces its own process.
    imports.cancel()
    assert reader.count("discard") == 0
    imports.invalidate_session(keep_reader=True)
    assert reader.count("discard") == 0
    imports.invalidate_session()
    assert reader.count("discard") == 1
    window.hide()
    assert reader.count("discard") == 2
    window.show()
    imports.shutdown()
    assert reader.count("close") == 1


def test_closing_waits_for_a_running_reader_thread(qtbot, monkeypatch, tmp_path):
    window, errors, blf, dbc, calls, reader = _can_open_window(qtbot, monkeypatch, tmp_path)
    imports = window._imports
    reader.running = True
    assert imports.shutdown() is False
    assert imports.busy
    reader.running = False
    assert not imports.busy


def test_project_restore_offers_the_reader_to_every_step(qtbot, monkeypatch, tmp_path):
    """2026-12-23 plan T4: restore reads like an ordinary open, CAN steps included."""
    window, errors, blf, dbc, calls, reader = _can_open_window(qtbot, monkeypatch, tmp_path)
    stub_dbc_dialog(monkeypatch, window, "first")
    window._restoring_project = True
    try:
        window._load_one(str(blf))
        qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    finally:
        window._restoring_project = False
    assert calls == [("scan_can_log", reader), ("load_can_log", reader)]
    assert reader.count("discard") == 0


def test_opening_a_project_keeps_the_idle_reader_and_closing_one_releases_it(
    qtbot, monkeypatch, tmp_path,
):
    window, errors, blf, dbc, calls, reader = _can_open_window(qtbot, monkeypatch, tmp_path)
    source = _csv_file(tmp_path / "source.csv")
    window._load_one(str(source))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    project = tmp_path / "one.tlproj"
    window.save_project(project)
    generation = window._imports.generation

    window.open_project(project)
    assert window._imports.generation > generation
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert [method for method, _reader in calls] == ["load_csv", "load_csv"]
    assert reader.count("discard") == 0

    assert window.close_project(already_confirmed=True)
    assert reader.count("discard") >= 1
    assert not errors


def _saved_project(window, qtbot, project, paths):
    """Read ``paths`` in this process, save them as ``project`` and close it."""
    from mf4_analyzer.io import DataLoader

    broker = window._imports.broker

    def local(method, path, *, kwargs=None, **_options):
        return getattr(DataLoader, method)(path, **dict(kwargs or {}))

    window._imports.broker = local
    window._open_data_paths([str(path) for path in paths])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=30000)
    assert len(window.files) == len(paths)
    window.save_project(project)
    window.close_project(already_confirmed=True)
    window._imports.broker = broker


def _restore_setup(qtbot, monkeypatch, own, tmp_path, count):
    """A window with a real, ready reader and a project of ``count`` CSV files."""
    from PyQt5.QtWidgets import QMessageBox

    window, prewarm, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    own(prewarm)
    window._imports._prewarm_timer.stop()
    monkeypatch.setattr(prewarm, "memory_is_low", lambda: False)
    prewarm._claim_wait = 60.0
    notices = []
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda _parent, title, text, *a, **k: notices.append((title, text)))
    paths = []
    for number in range(1, count + 1):
        path = tmp_path / f"file{number}.csv"
        path.write_text(f"Time,sig\n0,{number}\n.1,2\n.2,3\n")
        paths.append(path)
    project = tmp_path / "saved.tlproj"
    _saved_project(window, qtbot, project, paths)
    window._imports.prepare_open()
    qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=30000)
    launches[:] = [item for item in launches if item[1].poll() is None]
    assert len(launches) == 1
    return window, prewarm, launches, errors, notices, paths, project


def _restored(window):
    return {Path(fd.filepath).name: fd.data["sig"].iloc[0] for fd in window.files.values()}


def test_project_restore_reads_every_file_in_the_ready_reader(
    qtbot, monkeypatch, _close_prewarm, tmp_path,
):
    window, prewarm, launches, errors, notices, paths, project = _restore_setup(
        qtbot, monkeypatch, _close_prewarm, tmp_path, 4)
    window.open_project(project)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=60000)

    assert _restored(window) == {f"file{n}.csv": n for n in range(1, 5)}
    assert not errors and not notices
    assert [root.name.startswith("tracelab-import-") for root, _proc in launches] == [True]
    assert launches[0][1].poll() is None and prewarm.accepts("load_csv")


def test_restore_goes_on_with_the_next_file_after_a_bad_and_a_missing_one(
    qtbot, monkeypatch, _close_prewarm, tmp_path,
):
    window, prewarm, launches, errors, notices, paths, project = _restore_setup(
        qtbot, monkeypatch, _close_prewarm, tmp_path, 5)
    paths[1].write_bytes(b"")
    paths[3].unlink()
    window.open_project(project)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=60000)

    assert _restored(window) == {"file1.csv": 1, "file3.csv": 3, "file5.csv": 5}
    assert len(notices) == 1
    title, text = notices[0]
    assert title == "部分文件缺失"
    assert f"来源读取失败：\n{paths[1].resolve()}：" in text and str(paths[3]) in text
    assert str(paths[2]) not in text and str(paths[4]) not in text
    # The process that met the bad file is gone; nothing else was left behind.
    qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=30000)
    _assert_reaped(launches[0])
    assert sum(proc.poll() is None for _root, proc in launches) == 1
    assert not errors


@pytest.mark.parametrize("action", ["cancel", "hide", "close", "switch"])
def test_interrupting_a_restore_never_leaves_a_reader_behind(
    qtbot, monkeypatch, _close_prewarm, tmp_path, action,
):
    window, prewarm, launches, errors, notices, paths, project = _restore_setup(
        qtbot, monkeypatch, _close_prewarm, tmp_path, 3)
    monkeypatch.setattr(window, "_prompt_unsaved_project", lambda *a, **k: "discard")
    imports = window._imports
    held, go = Event(), Event()
    broker = imports.broker

    def hold_second(method, path, **kwargs):
        if Path(path).name == "file2.csv" and not held.is_set():
            held.set()
            assert go.wait(20)
        return broker(method, path, **kwargs)

    monkeypatch.setattr(imports, "broker", hold_second)
    window.open_project(project)
    qtbot.waitUntil(held.is_set, timeout=30000)
    try:
        if action == "cancel":
            imports.cancel()
        elif action == "hide":
            window.hide()
        elif action == "close":
            window.close()
        else:
            window.open_project(project)
    finally:
        go.set()
    qtbot.waitUntil(lambda: not imports.busy, timeout=60000)

    if action == "cancel":
        assert list(_restored(window)) == ["file1.csv"] and window._project_path is None
    elif action == "close":
        qtbot.waitUntil(lambda: not window.isVisible(), timeout=20000)
    else:
        assert _restored(window) == {f"file{n}.csv": n for n in range(1, 4)}
        assert window._project_path == project
    if action in {"hide", "close"}:
        qtbot.waitUntil(lambda: not prewarm.running, timeout=20000)
        for launched in launches:
            _assert_reaped(launched)
    else:
        qtbot.waitUntil(lambda: prewarm.accepts("load_csv"), timeout=30000)
        assert sum(proc.poll() is None for _root, proc in launches) == 1
    assert not errors and not notices


def test_restore_in_a_window_that_is_not_shown_starts_no_reader(
    qtbot, monkeypatch, _close_prewarm, tmp_path,
):
    window, prewarm, launches, errors, notices, paths, project = _restore_setup(
        qtbot, monkeypatch, _close_prewarm, tmp_path, 2)
    window.hide()
    qtbot.waitUntil(lambda: not prewarm.running, timeout=20000)
    launches.clear()
    window.open_project(project)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=60000)

    assert _restored(window) == {"file1.csv": 1, "file2.csv": 2}
    assert len(launches) == 2 and not prewarm.running
    for launched in launches:
        _assert_reaped(launched)
    assert not errors and not notices


def test_restore_refused_for_the_readers_own_memory_reads_once_more(
    qtbot, monkeypatch, _close_prewarm, tmp_path,
):
    """The reader's memory must not turn a file that opened before into a refusal."""
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import worker_memory_envelope

    window, prewarm, launches, errors, notices, paths, project = _restore_setup(
        qtbot, monkeypatch, _close_prewarm, tmp_path, 2)
    attempt, uses = process._run_import, []

    def refuse_in_reader(method, path, *args):
        value = attempt(method, path, *args)
        uses.append((Path(path).name, args[-1].request))
        if Path(path).name == "file1.csv" and args[-1].request:
            raise process._resource_error(
                worker_memory_envelope(requested=2, limit=1, phase="读取"), "超过内存预算",
                stage="读取", request_id="test")
        return value

    monkeypatch.setattr(process, "_run_import", refuse_in_reader)
    window.open_project(project)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=60000)

    assert uses[:2] == [("file1.csv", 1), ("file1.csv", 0)]
    assert _restored(window) == {"file1.csv": 1, "file2.csv": 2}
    assert not errors and not notices


def test_real_can_open_scans_and_decodes_in_the_resident_reader(
    qtbot, monkeypatch, _close_prewarm, tmp_path,
):
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    window, prewarm, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    _close_prewarm(prewarm)
    monkeypatch.setattr(prewarm, "memory_is_low", lambda: False)
    prewarm._claim_wait = 60.0
    write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    stub_dbc_dialog(monkeypatch, window, "first")

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=60000)

    assert not errors
    fd = next(iter(window.files.values()))
    assert "EngineSpeed" in fd.channels
    assert len(launches) == 1 and launches[0][1].poll() is None


def _claim_during_preparation(qtbot, monkeypatch, own, *, stalled=False):
    """Window with the product's own reader; a claim always lands mid-preparation.

    The warm-up child is not launched until a claim has been entered, so no
    test depends on how fast this machine prepares one. ``stalled`` launches a
    child that never becomes ready. Returns the launched request names too.
    """
    from mf4_analyzer.io import import_process as process

    # Keep the shipped wiring but not its ceiling: a loaded machine may need
    # more than 5 s, and that must not turn these into timing tests.
    monkeypatch.setattr(resident_reader, "IDLE_READER_CLAIM_WAIT_SECONDS", 60.0)
    window, _unused, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    imports = window._imports
    imports._prewarm_timer.stop()
    imports._install_reader()
    own(imports._prewarm)
    names, claims, claimed = [], [], Event()
    launch, command, claim = process._launch_worker, process._worker_command, imports._prewarm.claim

    def launch_after_claim(request, diagnostics):
        if Path(request).name == "warmup.json":
            assert claimed.wait(30)
        names.append(Path(request).name)
        return launch(request, diagnostics)

    def worker_command(request):
        if stalled and Path(request).name == "warmup.json":
            return [sys.executable, "-c", "import time; time.sleep(120)"]
        return command(request)

    def observed_claim(*args, **kwargs):
        claims.append(QThread.currentThread())
        claimed.set()
        return claim(*args, **kwargs)

    monkeypatch.setattr(process, "_launch_worker", launch_after_claim)
    monkeypatch.setattr(process, "_worker_command", worker_command)
    monkeypatch.setattr(imports._prewarm, "claim", observed_claim)
    imports.prepare_open()
    assert imports._prewarm.running
    # The queue drain would prepare the next reader; count only this open.
    monkeypatch.setattr(imports, "_start_prewarm", lambda: None)
    return window, launches, errors, names, claims


@pytest.mark.parametrize("method", ["load_mf4", "load_csv"])
def test_open_during_preparation_is_parsed_by_the_preparing_reader(
    qtbot, monkeypatch, _close_prewarm, tmp_path, method,
):
    """2026-12-23 plan T1: a quick drop waits for the reader instead of discarding it."""
    from tests._helpers.mf4_factory import write_single_channel_mf4

    if method == "load_mf4":
        path = write_single_channel_mf4(tmp_path / "quick.mf4")
    else:
        path = tmp_path / "quick.csv"
        path.write_text("Time,sig\n0,1\n.01,2\n.02,3\n.03,4\n")
    window, launches, errors, names, claims = _claim_during_preparation(
        qtbot, monkeypatch, _close_prewarm)
    imports = window._imports
    methods = []
    broker = imports.broker

    def record_method(called, *args, **kwargs):
        methods.append(called)
        return broker(called, *args, **kwargs)

    monkeypatch.setattr(imports, "broker", record_method)

    window._load_one(str(path))
    qtbot.waitUntil(lambda: not imports.busy, timeout=60000)

    assert not errors
    assert methods == [method]
    fd = next(iter(window.files.values()))
    assert fd.data["sig"].tolist() == [1, 2, 3, 4]
    assert names == ["warmup.json"], "the preparing reader was dropped for a cold child"
    assert launches[0][1].poll() is None, "the reader stays for the next file"
    # The wait belongs to the import worker thread, never to the GUI thread.
    assert len(claims) == 1 and claims[0] is not window.thread()


@pytest.mark.parametrize("action", ["cancel", "invalidate_session", "hide", "shutdown"])
def test_waiting_for_a_preparing_reader_ends_at_once_when_it_is_released(
    qtbot, monkeypatch, _close_prewarm, tmp_path, action,
):
    path = tmp_path / "quick.csv"
    path.write_text("Time,sig\n0,1\n.1,2\n.2,3\n")
    window, launches, errors, names, claims = _claim_during_preparation(
        qtbot, monkeypatch, _close_prewarm, stalled=True)
    imports = window._imports
    window._load_one(str(path))
    qtbot.waitUntil(lambda: len(launches) == 1, timeout=10000)
    ticks = []
    timer = QTimer()
    timer.timeout.connect(partial(ticks.append, 1))
    timer.start(10)
    qtbot.waitUntil(lambda: len(ticks) >= 5, timeout=5000)
    assert imports.busy and names == ["warmup.json"], "the open is still waiting"

    if action == "hide":
        window.hide()
    else:
        getattr(imports, action)()
    # Far below the 60 s ceiling set above; a stalled child costs the 2 s grace.
    qtbot.waitUntil(lambda: not imports.busy, timeout=20000)
    qtbot.waitUntil(lambda: not imports._prewarm.running, timeout=20000)

    assert not errors
    if action == "hide":
        # Only the idle child is released; the file the user dropped still opens.
        assert names == ["warmup.json", "request.json"]
        assert len(window.files) == 1
    else:
        assert not window.files
    for launched in launches:
        _assert_reaped(launched)


def test_files_opened_one_after_another_share_one_reader(
    qtbot, monkeypatch, _close_prewarm, tmp_path,
):
    """Every ordinary format goes to the process that read the previous file."""
    window, prewarm, launches, errors = _real_idle_reader_window(qtbot, monkeypatch)
    _close_prewarm(prewarm)
    monkeypatch.setattr(prewarm, "memory_is_low", lambda: False)
    prewarm._claim_wait = 60.0
    for number in range(1, 4):
        path = tmp_path / f"file{number}.csv"
        path.write_text(f"Time,sig\n0,{number}\n.1,2\n.2,3\n")
        window._load_one(str(path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=60000)
    assert not errors
    assert [fd.data["sig"].iloc[0] for fd in window.files.values()] == [1, 2, 3]
    assert len(launches) == 1 and launches[0][1].poll() is None


def test_open_without_a_reader_prepares_one_unless_memory_is_low(qtbot, monkeypatch):
    host = QWidget()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    offered = []
    owner = ImportCoordinator(
        host, broker=lambda *a, prewarm=None, **k: offered.append((prewarm, reader.count("start"))))
    reader = owner._prewarm = _RecordingReader()
    monkeypatch.setattr(owner, "_start_prewarm", lambda: None)

    def workflow(request):
        yield ImportCall("load_csv", "plain.csv")

    for low, starts in ((True, 0), (False, 1)):
        reader.low = low
        owner.submit(workflow)
        qtbot.waitUntil(lambda: not owner.busy)
        assert offered[-1] == (reader, starts)


@pytest.mark.parametrize("automatic", [True, False])
def test_only_an_automatic_budget_may_be_refreshed_for_a_second_read(
    qtbot, monkeypatch, automatic,
):
    from mf4_analyzer.io import import_limits
    from mf4_analyzer.io.import_limits import ImportLimits

    available = [1600 << 20]
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: available[0])
    host = QWidget()
    qtbot.addWidget(host)
    seen = []

    def broker(method, path, *, prewarm=None, limits=None, refresh_limits=None, **_options):
        seen.append(refresh_limits)
        available[0] += 160 << 20
        return refresh_limits() if refresh_limits else limits

    owner = ImportCoordinator(host, broker=broker)
    owner._prewarm = _RecordingReader()
    used = []

    def workflow(request):
        result = yield ImportCall("load_csv", "plain.csv")
        used.append((result, request.limits))

    limits = None if automatic else ImportLimits(max_memory_bytes=300 << 20, max_output_bytes=100 << 20)
    owner.submit(workflow, limits=limits)
    qtbot.waitUntil(lambda: not owner.busy)
    assert (seen[0] is not None) is automatic
    # A refusal of the second read is explained against the budget it had.
    assert used[0][0] == used[0][1]
    if not automatic:
        assert used[0][0] == limits


def test_can_decode_refusal_is_judged_after_the_reader_gave_its_memory_back(
    qtbot, monkeypatch, tmp_path,
):
    from mf4_analyzer.io.import_limits import CanDecodeBudgetRefusal

    window, errors, blf, dbc, calls, main_reader = _can_open_window(qtbot, monkeypatch, tmp_path)
    stub_dbc_dialog(monkeypatch, window, "first")
    main_reader.alive = True
    judge, judged = window._refuse_can_decode_over_budget, []

    def refuse_while_a_reader_lives(request, path, probe):
        judged.append(main_reader.count("release"))
        if len(judged) == 1:
            raise CanDecodeBudgetRefusal("test budget", 2, 1)
        return judge(request, path, probe)

    monkeypatch.setattr(window, "_refuse_can_decode_over_budget", refuse_while_a_reader_lives)
    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert judged == [0, 1]
    assert not errors and len(window.files) == 1
