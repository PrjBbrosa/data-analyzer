"""One-event BLF batch import: DBC scope and two-stage (scan, decode) read guarantees."""
from dataclasses import replace
import os
from pathlib import Path

import pytest
from PyQt5.QtWidgets import QMessageBox, QPushButton

pytest.importorskip("can", reason="python-can not installed (win32-gated)")
pytest.importorskip("cantools", reason="cantools not installed")

from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.io import DataLoader
from tests._helpers.blf_factory import write_raw_blf, write_sample_blf, write_two_message_dbc


def _prepare_batch(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    first = write_sample_blf(tmp_path / "first.blf", n=5)
    second = write_sample_blf(tmp_path / "second.blf", n=5, t_start=3.0)
    return dbc, first, second


def _capture_message_box_button_layout(qapp, captured):
    """Measure a dialog's styled button geometry without showing it.

    The Windows Qt ``offscreen`` plugin can access-violate when a
    ``QMessageBox`` is shown and its event loop is pumped.  Polishing and
    sizing still exercise the real QSS and button-box layout without entering
    that native presentation path.
    """

    def capture(box):
        box.ensurePolished()
        box.adjustSize()
        qapp.processEvents()
        captured.update({
            button.text(): (
                button.fontMetrics().horizontalAdvance(button.text()),
                button.width(),
            )
            for button in box.buttons()
            if isinstance(button, QPushButton)
        })
        return 0

    return capture


def test_batch_dbc_is_confirmed_once_and_each_blf_is_read_once(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc, first, second = _prepare_batch(tmp_path)
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])

    original_scan = DataLoader.scan_can_log
    original_load = DataLoader.load_can_log
    scans, loads = [], []

    def count_scans(path, **kwargs):
        scans.append(str(path))
        return original_scan(path, **kwargs)

    def count_loads(path, **kwargs):
        loads.append(str(path))
        return original_load(path, **kwargs)

    monkeypatch.setattr(DataLoader, "scan_can_log", staticmethod(count_scans))
    monkeypatch.setattr(DataLoader, "load_can_log", staticmethod(count_loads))
    monkeypatch.setattr(
        DataLoader,
        "load_blf",
        staticmethod(lambda *args, **kwargs: pytest.fail("batch must use the two-stage open")),
    )

    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert len(window.files) == 2
    # Two-stage open (spec 2026-12-10 D2): one scan for the shared-DBC probe,
    # one decode read; probing never rereads the file.
    assert scans == [str(first), str(second)]
    assert loads == [str(first), str(second)]
    assert all("EngineSpeed" in fd.channels for fd in window.files.values())


@pytest.mark.parametrize("answer", ["choose", "skip", "cancel"])
def test_shared_dbc_changed_between_logs(qtbot, tmp_path, monkeypatch, answer):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc, first, second = _prepare_batch(tmp_path)
    third = write_sample_blf(tmp_path / "third.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    picks, warnings, reads = [], [], []
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda p: picks.append(p) or [str(dbc)])

    def warn(path, paths, remaining, *, code, **kwargs):
        warnings.append((path, code))
        return answer

    load = DataLoader.load_can_log

    def load_and_change(path, **kwargs):
        reads.append(Path(path))
        result = load(path, **kwargs)
        if Path(path) == first:
            stat = dbc.stat()
            dbc.write_text(dbc.read_text().replace("(0.01,0.0)", "(0.02,0.0)"))
            os.utime(dbc, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return result

    monkeypatch.setattr(window, "_ask_blf_batch_mismatch_action", warn)
    monkeypatch.setattr(DataLoader, "load_can_log", staticmethod(load_and_change))
    window._open_paths([str(first), str(second), str(third)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    expected = [first, second, third] if answer == "choose" else [first]
    assert warnings == [(p, "dbc_changed") for p in (
        [second, third] if answer == "skip" else [second]
    )]
    assert picks == ([first, second] if answer == "choose" else [first])
    assert reads == expected
    assert {Path(fd.filepath): float(fd.data["Speed"].iloc[0])
            for fd in window.files.values()} == {
        p: 20.0 if p == first else 40.0 for p in expected
    }


def test_shared_dbc_ignores_log_specific_exclusions(qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc, first, second = _prepare_batch(tmp_path)
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda p: [str(dbc)])
    warnings = []
    def confirm_partial(*args, code, **kw):
        warnings.append(code)
        return "open" if code == "dbc_partial" else "cancel"

    monkeypatch.setattr(window, "_ask_blf_batch_mismatch_action", confirm_partial)
    scan = window._scan_can_log_steps

    def different_exclusions(path, *args, **kwargs):
        summary, probes = yield from scan(path, *args, **kwargs)
        keys = (9,) if Path(path) == first else (10,)
        return summary, {
            key: replace(probe, dbc_binding=replace(probe.dbc_binding, excluded_keys=keys))
            for key, probe in probes.items()
        }

    monkeypatch.setattr(window, "_scan_can_log_steps", different_exclusions)
    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert warnings == ["dbc_partial", "dbc_partial"]
    assert len(window.files) == 2


def test_cancel_shared_dbc_picker_leaves_both_logs_unopened(qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui import main_window

    _, first, second = _prepare_batch(tmp_path)
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    requests = []

    def cancel_picker(parent, title, start, extension_filter):
        requests.append((title, start))
        return [], ""

    monkeypatch.setattr(main_window.QFileDialog, "getOpenFileNames", staticmethod(cancel_picker))
    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy)
    assert requests == [("为 first.blf 选择 DBC 文件", str(tmp_path))]
    assert window.files == {}


def test_later_drop_starts_a_fresh_batch_dbc_decision(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc, first, second = _prepare_batch(tmp_path)
    window = MainWindow()
    qtbot.addWidget(window)
    confirmations = []
    picks = []
    monkeypatch.setattr(
        window,
        "_ask_blf_batch_dbc_action",
        lambda paths: confirmations.append(tuple(paths)) or "batch",
    )
    monkeypatch.setattr(
        window,
        "_prompt_blf_dbc",
        lambda path: picks.append(path) or [str(dbc)],
    )

    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert len(confirmations) == 2
    assert len(picks) == 2
    assert len(window.files) == 4


def test_batch_dbc_mismatch_can_skip_without_decoding_wrong_file(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc, matching, _unused = _prepare_batch(tmp_path)
    unmatched = write_raw_blf(tmp_path / "unmatched.blf")
    window = MainWindow()
    qtbot.addWidget(window)
    mismatches = []
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])
    monkeypatch.setattr(
        window,
        "_ask_blf_batch_mismatch_action",
        lambda *args, **kwargs: mismatches.append(args[0]) or "skip",
    )

    window._open_paths([str(matching), str(unmatched)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert len(window.files) == 1
    assert mismatches == [unmatched]


def test_batch_dbc_dialog_actions_fit_without_text_elision(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    load_stylesheet(qapp)
    window = MainWindow()
    qtbot.addWidget(window)
    captured = {}

    monkeypatch.setattr(
        QMessageBox, "exec_", _capture_message_box_button_layout(qapp, captured),
    )

    assert window._ask_blf_batch_dbc_action(["a.blf", "b.blf"]) == "cancel"
    assert set(captured) == {"统一选择 DBC", "逐个选择", "取消"}
    assert all(
        text_width + 28 <= button_width
        for text_width, button_width in captured.values()
    )


def test_batch_dbc_mismatch_actions_fit_without_text_elision(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    load_stylesheet(qapp)
    window = MainWindow()
    qtbot.addWidget(window)
    captured = {}

    monkeypatch.setattr(
        QMessageBox, "exec_", _capture_message_box_button_layout(qapp, captured),
    )

    assert window._ask_blf_batch_mismatch_action(
        Path("unmatched.blf"), ["bus.dbc"], 2,
    ) == "cancel"
    assert set(captured) == {"重选当前及后续 DBC", "跳过此文件", "停止剩余导入"}
    assert all(
        text_width + 28 <= button_width
        for text_width, button_width in captured.values()
    )


def test_last_batch_mismatch_mentions_only_current_file(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    captured = {}

    def capture(box):
        box.ensurePolished()
        box.adjustSize()
        qapp.processEvents()
        captured["informative"] = box.informativeText()
        captured["buttons"] = {
            button.text() for button in box.buttons()
            if isinstance(button, QPushButton)
        }
        return 0

    monkeypatch.setattr(QMessageBox, "exec_", capture)

    assert window._ask_blf_batch_mismatch_action(
        Path("last.blf"), ["bus.dbc"], 0,
    ) == "cancel"
    assert "后续" not in captured["informative"]
    assert "0 个" not in captured["informative"]
    assert "重选当前 DBC" in captured["buttons"]


def test_mixed_import_registers_in_original_order_with_one_shared_dbc_choice(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    # Real probes include the coverage and sampling facts required to use
    # a shared DBC without prompting about an incomplete match.
    dbc, first, second = _prepare_batch(tmp_path)
    paths = [tmp_path / "a.csv", first, tmp_path / "c.csv", second]
    for path in (paths[0], paths[2]):
        path.touch()
    window = MainWindow()
    qtbot.addWidget(window)
    loaded = []
    prompts = []
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda _paths: "batch")
    monkeypatch.setattr(
        window,
        "_prompt_blf_dbc",
        lambda path: prompts.append(path) or [str(dbc)],
    )

    def record_steps(request, path, **kwargs):
        loaded.append(str(path))
        yield from ()
        return []

    monkeypatch.setattr(window, "_import_one_steps", record_steps)

    window._open_data_paths([str(path) for path in paths])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert loaded == [str(path) for path in paths]
    assert prompts == [paths[1]]


def test_import_transaction_deduplicates_normalized_paths_with_feedback(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    original = tmp_path / "source.csv"
    original.touch()
    # ``realpath`` must collapse a lexical alias without requiring Windows
    # symlink-creation privilege (often unavailable in CI and user sessions).
    alias = tmp_path / "normalization-probe" / ".." / original.name
    window = MainWindow()
    qtbot.addWidget(window)
    loaded = []
    notices = []
    def record_steps(request, path, **kwargs):
        loaded.append(str(path))
        yield from ()
        return []

    monkeypatch.setattr(window, "_import_one_steps", record_steps)
    monkeypatch.setattr(
        window,
        "toast",
        lambda message, level="info": notices.append((message, level)),
    )

    window._open_data_paths([str(original), str(alias), str(original.resolve())])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert loaded == [str(original)]
    assert any("跳过 2 个重复文件" in message for message, _level in notices)


@pytest.fixture(autouse=True)
def _local_import_broker(monkeypatch):
    """Exercise GUI continuations with existing loader fakes; broker has its own gates."""
    from mf4_analyzer.io import DataLoader
    from mf4_analyzer.ui.main_window import import_coordinator

    def run(method, path, *, kwargs=None, cancel_check=None, progress_callback=None, limits=None):
        options = dict(kwargs or {})
        if method == "probe_can_summary":
            path = options.pop("summary")
        if progress_callback:
            progress_callback(-1.0, "读取表格" if method == "load_csv" else "读取数据")
        return getattr(DataLoader, method)(path, **options)

    monkeypatch.setattr(import_coordinator, "run_import", run)
