from threading import Event
import os
from pathlib import Path
from time import monotonic

import pytest
from PyQt5.QtCore import QThread, QTimer
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.main_window.import_coordinator import ImportCall, ImportCoordinator


@pytest.mark.parametrize("cancel", (False, True))
def test_local_step_runs_off_gui_and_uses_request_cancellation(qtbot, cancel):
    host = QWidget()
    qtbot.addWidget(host)
    entered = Event()
    release = Event()
    observations = []
    committed = []
    terminals = []

    def broker(*args, **kwargs):
        pytest.fail("local path discovery must not invoke the parser broker")

    owner = ImportCoordinator(host, broker=broker)
    owner.finished.connect(lambda *args: terminals.append(args))

    def local(cancel_check):
        observations.append(QThread.currentThread() is host.thread())
        entered.set()
        assert release.wait(2)
        observations.append(cancel_check())
        return "discovered"

    def workflow(_request):
        value = yield ImportCall("discover_dbc_sets", "log.blf", local=local)
        committed.append((value, QThread.currentThread() is host.thread()))

    owner.submit(workflow)
    qtbot.waitUntil(entered.is_set)
    assert committed == []
    if cancel:
        owner.invalidate_session()
    release.set()
    qtbot.waitUntil(lambda: not owner.busy)
    assert observations == [False, cancel]
    assert committed == ([] if cancel else [("discovered", True)])
    assert len(terminals) == 1
    assert terminals[0][1] == ("cancelled" if cancel else "success")


def test_can_request_reuses_120_paths_through_actual_choice_and_manage_cards(
    qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer import blf_dbc_candidates
    from mf4_analyzer.blf_dbc_library import DbcSetRecord
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.widgets.dbc_choice_dialog import DbcChoiceDialog

    log = tmp_path / "runs" / "vehicle" / "case" / "logs" / "sample.blf"
    log.parent.mkdir(parents=True)
    library_dir = tmp_path / "library"
    library_dir.mkdir()
    window = MainWindow()
    qtbot.addWidget(window)
    records = [
        DbcSetRecord(str(group), str(group), tuple(
            str(library_dir / f"group-{group}-{member}.dbc") for member in range(6)
        ))
        for group in range(20)
    ]
    for record in records:
        for path in record.files:
            Path(path).touch()
    window._dbc_library.records = records
    real_path = blf_dbc_candidates._real_path
    isfile = os.path.isfile
    paths_seen, presence_checks, published = [], [], []

    def checked_real_path(path):
        paths_seen.append((path, QThread.currentThread() is window.thread()))
        return real_path(path)

    def checked_isfile(path):
        if os.fspath(path).lower().endswith(".dbc"):
            presence_checks.append(os.fspath(path))
        return isfile(path)

    monkeypatch.setattr(blf_dbc_candidates, "_real_path", checked_real_path)
    monkeypatch.setattr(os.path, "isfile", checked_isfile)

    def inspect_dialog():
        dialog = window.findChild(DbcChoiceDialog)
        published.append(len(dialog._cards))
        dialog._show_manage()
        dialog._show_choose()
        published.append(len(dialog._cards))
        dialog.reject()

    def workflow(_request):
        discovery = yield from window._discover_dbc_steps(log)
        auto = window._auto_probe_dbc_sets(log, discovery=discovery)
        items = window._dbc_candidates(log, discovery=discovery)
        published.extend((len(auto), len(items)))
        QTimer.singleShot(0, inspect_dialog)
        window._choose_dbc_for_log(log, None, items)

    window._imports.submit(workflow)
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert published == [3, 20, 20, 20]
    assert len(paths_seen) == len(set(paths_seen)) == len(presence_checks) == 120
    assert not any(in_gui for _path, in_gui in paths_seen)


def test_slow_dbc_member_can_be_cancelled_and_rediscovered(qtbot, tmp_path, monkeypatch):
    from mf4_analyzer import blf_dbc_candidates
    from mf4_analyzer.blf_dbc_library import DbcSetRecord
    from mf4_analyzer.ui.main_window import MainWindow

    folder = tmp_path / "runs" / "vehicle" / "case" / "logs"
    folder.mkdir(parents=True)
    a = tmp_path / "first.dbc"
    b = tmp_path / "second.dbc"
    a.touch()
    b.touch()
    window = MainWindow()
    qtbot.addWidget(window)
    owner = window._imports
    window._dbc_library.records = [DbcSetRecord("1", "DBC", (str(a), str(b)))]
    entered, release = Event(), Event()
    resolved = []
    committed = []
    ticks = []
    real_path = blf_dbc_candidates._real_path

    def slow_first_path(path):
        resolved.append(path)
        if len(resolved) == 1:
            entered.set()
            assert release.wait(2)
        return real_path(path)

    def record_tick():
        ticks.append(monotonic())

    def workflow(_request):
        snapshot = yield from window._discover_dbc_steps(folder / "log.blf")
        committed.append([item.missing for item in snapshot.candidates])

    monkeypatch.setattr(blf_dbc_candidates, "_real_path", slow_first_path)
    timer = QTimer(window)
    timer.setInterval(5)
    timer.timeout.connect(record_tick)
    timer.start()
    owner.submit(workflow)
    qtbot.waitUntil(entered.is_set)
    qtbot.waitUntil(lambda: len(ticks) >= 4)
    owner.invalidate_session()
    release.set()
    qtbot.waitUntil(lambda: not owner.busy)
    assert resolved == [str(a)]
    assert committed == []

    a.unlink()
    owner.submit(workflow)
    qtbot.waitUntil(lambda: not owner.busy)
    timer.stop()
    assert resolved == [str(a), str(a), str(b)]
    assert committed == [[(str(a),)]]
