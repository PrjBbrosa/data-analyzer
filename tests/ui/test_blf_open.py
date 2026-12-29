"""BLF (.blf) UI dispatch — ``_load_one`` must route .blf to ``load_blf`` and
honor DBC selection/reuse. A2L is never touched."""
import pytest

can = pytest.importorskip("can", reason="python-can not installed (win32-gated)")
cantools = pytest.importorskip("cantools", reason="cantools not installed")

from tests._helpers.blf_factory import (  # noqa: E402
    engine_payload,
    make_can_frames,
    make_sampled_can_frames,
    write_engine_only_dbc,
    write_raw_blf,
    write_sample_blf,
    write_two_message_dbc,
)
from tests._helpers.dbc_choice import stub_dbc_dialog  # noqa: E402


def _summary(frames):
    """Scan summary of an in-memory frame list (what scan_can_log returns)."""
    from mf4_analyzer.io.can_columns import CanFrameColumns, summarize_columns

    return summarize_columns(CanFrameColumns.from_frames(frames), fingerprint=(1, 2))


def _frame_probe(frames, dbc_paths, **kwargs):
    from mf4_analyzer.io import blf_format

    return blf_format._probe_blf_dbc_frames(frames, dbc_paths, **kwargs)


def test_load_one_routes_blf_with_dbc(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)

    mw = MainWindow()
    qtbot.addWidget(mw)
    # No DBC nearby: the dialog offers no card and the user picks one.
    dialog = stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(blf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 1
    assert dialog.calls[0]["views"] == []
    fd = next(iter(mw.files.values()))
    assert "EngineSpeed" in fd.channels
    assert "Speed" in fd.channels


def test_load_one_cancelled_dbc_selection_leaves_blf_unopened(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    blf = write_raw_blf(tmp_path / "raw.blf")

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, None)
    mw._load_one(str(blf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 0


@pytest.mark.parametrize("remembered", ["recent", "deleted", "none"])
def test_dbc_picker_starts_in_the_most_recent_available_directory(
    qtbot, qapp, tmp_path, monkeypatch, remembered,
):
    from mf4_analyzer.ui.main_window import MainWindow
    import mf4_analyzer.ui.main_window as main_window_package

    captured = {}

    class FakeFileDialog:
        @staticmethod
        def getOpenFileNames(_parent, title, start, _filter):
            captured.update(title=title, start=start)
            return [], ""

    monkeypatch.setattr(main_window_package, "QFileDialog", FakeFileDialog)
    window = MainWindow()
    qtbot.addWidget(window)

    recent = tmp_path / "dbc"
    if remembered == "recent":
        recent.mkdir()
    if remembered != "none":
        window._dbc_library.remember([recent / "a.dbc"])
    assert window._prompt_blf_dbc(tmp_path / "sample.blf") == []
    assert captured == {"title": "为 sample.blf 选择 DBC 文件",
                        "start": str(recent if remembered == "recent" else tmp_path)}


def test_load_one_reuses_matching_session_dbc_after_confirmation(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    blf1 = write_sample_blf(tmp_path / "log1.blf", n=5)
    blf2 = write_sample_blf(tmp_path / "log2.blf", n=5, t_start=3.0)

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(blf1))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1

    # The remembered set comes back as a recommended card, not the picker.
    dialog = stub_dbc_dialog(monkeypatch, mw, "first")
    mw._load_one(str(blf2))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 2
    card = dialog.view(0, "bus.dbc")
    assert card.state == "strong" and card.tag == "推荐" and card.record_id
    assert all("EngineSpeed" in fd.channels for fd in mw.files.values())


def test_load_one_reuses_persisted_recent_dbc_after_restart(qtbot, qapp, tmp_path, monkeypatch):
    from PyQt5.QtCore import QSettings
    from mf4_analyzer.ui.main_window import MainWindow

    settings = QSettings(str(tmp_path / "recent-dbc.ini"), QSettings.IniFormat)
    settings.clear()
    monkeypatch.setattr(
        MainWindow,
        "_blf_dbc_settings",
        lambda self: settings,
        raising=False,
    )

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    blf1 = write_sample_blf(tmp_path / "log1.blf", n=5)
    blf2 = write_sample_blf(tmp_path / "log2.blf", n=5, t_start=3.0)

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(blf1))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    dialog = stub_dbc_dialog(monkeypatch, mw2, "first")
    mw2._load_one(str(blf2))
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    assert len(mw2.files) == 1
    assert dialog.view(0, "bus.dbc").tag == "推荐"
    fd = next(iter(mw2.files.values()))
    assert "EngineSpeed" in fd.channels


def test_a_supplied_dbc_with_a_rarely_seen_id_opens_without_asking(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """P0-1 downstream, on the async chain (review plan T5 moved it here).

    A project-restored set whose only id is rare in a large log must not be
    dropped: the discovery sample proves the match, so no dialog opens.
    """
    import pandas as pd
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_engine_only_dbc(tmp_path / "engine.dbc")
    blf = tmp_path / "sample.blf"
    blf.write_bytes(b"BLF")
    summary = _summary(make_can_frames([
        (1, 0x777, b"\x00"),
        (1, 0x123, engine_payload()),
        (29_998, 0x777, b"\x00"),
    ]))
    loads = []

    def scan(_fp, probe_dbc_sets=None, **_kwargs):
        probes = [DataLoader.probe_can_summary(summary, paths) for paths in probe_dbc_sets or ()]
        return {"summary": summary, "probes": probes} if probe_dbc_sets else summary

    def load(_fp, dbc_paths=None, **_kwargs):
        loads.append(list(dbc_paths))
        return pd.DataFrame({"Time": [0.0, 1.0], "EngineSpeed": [800.0, 900.0]}), \
            ["EngineSpeed"], {"EngineSpeed": "rpm"}

    monkeypatch.setattr(DataLoader, "scan_can_log", staticmethod(scan))
    monkeypatch.setattr(DataLoader, "load_can_log", staticmethod(load))
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window)  # must not ask

    window._load_one(str(blf), blf_dbc_paths=[str(dbc)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert loads == [[str(dbc.resolve())]] or loads == [[str(dbc)]]
    assert len(window.files) == 1


def _record_broker_calls(monkeypatch):
    """Wrap the in-process broker below and record every ImportCall it serves."""
    from mf4_analyzer.ui.main_window import import_coordinator

    served = import_coordinator.run_import
    calls = []

    def record(method, path, *, kwargs=None, **options):
        calls.append((method, dict(kwargs or {})))
        return served(method, path, kwargs=kwargs, **options)

    monkeypatch.setattr(import_coordinator, "run_import", record)
    return calls


def test_auto_matched_open_is_one_scan_with_probes_then_one_load(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """Follow-up T4 (a): the nearby DBC is probed inside the scan child.

    An auto-matched open is exactly two broker calls; no separate probe child.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    calls = _record_broker_calls(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    dialog = stub_dbc_dialog(monkeypatch, window, "first")

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert [method for method, _kwargs in calls] == ["scan_can_log", "load_can_log"]
    assert calls[0][1]["probe_dbc_sets"] == [[str(dbc.resolve())]]
    assert calls[1][1]["dbc_paths"] == [str(dbc.resolve())]
    assert dialog.calls[0]["views"][0].state == "strong"
    assert dialog.calls[0]["views"][0].tag == "推荐"
    fd = next(iter(window.files.values()))
    assert "EngineSpeed" in fd.channels


def test_chosen_dbc_after_auto_probe_is_still_validated_by_a_probe_call(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """User-chosen DBCs keep their own ``probe_can_summary`` validation."""
    from mf4_analyzer.ui.main_window import MainWindow

    nearby = write_engine_only_dbc(tmp_path / "engine.dbc")
    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    chosen = write_two_message_dbc(elsewhere / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    calls = _record_broker_calls(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, [chosen])

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert [method for method, _kwargs in calls] == [
        "scan_can_log", "probe_can_summary", "load_can_log"]
    assert calls[0][1]["probe_dbc_sets"] == [[str(nearby.resolve())]]
    assert calls[1][1]["dbc_paths"] == [str(chosen)]
    assert len(window.files) == 1


def test_shared_dbc_batch_probes_each_log_inside_its_scan(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """Multi-file shared DBC: scan-with-probe then load per file, no probe child."""
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    first = write_sample_blf(tmp_path / "a.blf", n=5)
    second = write_sample_blf(tmp_path / "b.blf", n=5, t_start=3.0)
    calls = _record_broker_calls(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])

    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert [method for method, _kwargs in calls] == [
        "scan_can_log", "load_can_log", "scan_can_log", "load_can_log"]
    assert calls[0][1]["probe_dbc_sets"] == [[str(dbc)]]
    assert calls[2][1]["probe_dbc_sets"] == [[str(dbc)]]
    assert len(window.files) == 2


@pytest.mark.parametrize("answer", ["open", "skip"])
def test_shared_dbc_batch_asks_before_opening_partial_source(qtbot, tmp_path, monkeypatch, answer):
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    full = write_sample_blf(tmp_path / "full.blf")
    partial = write_raw_blf(tmp_path / "partial.blf", frames=[
        (0x100, bytes(8), 1.0), (0x123, bytes(8), 1.1), (0x321, bytes(8), 1.2),
    ])
    calls = _record_broker_calls(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])
    prompts = []

    def confirm(box):
        assert len(window.files) == 1
        prompts.append((box.text(), box.informativeText()))
        label = "仍然打开" if answer == "open" else "跳过"
        next(button for button in box.buttons() if button.text() == label).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec_", confirm)
    window._open_paths([str(full), str(partial)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    saved = [method for method, _kwargs in calls]
    expected = ["scan_can_log", "load_can_log", "scan_can_log"]
    if answer == "open":
        expected.append("load_can_log")
    assert saved == expected
    assert len(window.files) == (2 if answer == "open" else 1)
    assert len(prompts) == 1
    message, details = prompts[0]
    assert partial.name in message and "帧 2/3" in details


# ---------------------------------------------------------------------------
# Follow-up plan T5: refuse a decode that cannot fit before it runs
# ---------------------------------------------------------------------------

def _capture_resource_dialogs(monkeypatch):
    """Record every import resource dialog's body and details, then close it."""
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    shown = []

    def drive(self):
        body = self._text_label.text() + self._informative_label.text()
        self.button("toggle_details").click()
        shown.append({"body": body, "detail": self._detailed_label.text(),
                      "actions": [button.property("appMessageActionId")
                                  for button in self._buttons.values()]})
        self.button("close").click()
        return 0

    monkeypatch.setattr(AppMessageDialog, "exec_", drive)
    monkeypatch.setattr(QMessageBox, "critical",
                        lambda *args, **kwargs: pytest.fail(f"unexpected critical box: {args}"))
    return shown


def test_blf_budget_is_per_decode_and_keeps_timeout_on_retry(qtbot, tmp_path, monkeypatch):
    from dataclasses import replace
    from mf4_analyzer.io import import_limits
    from mf4_analyzer.io.import_process import ImportProcessError
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    logs = [str(write_sample_blf(tmp_path / name, n=5)) for name in ("a.blf", "b.blf")]
    base = import_limits.ImportLimits(timeout_seconds=60)
    monkeypatch.setattr(import_limits, "default_limits", lambda: base)
    available = 5_744_119_808
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: available)
    served = import_coordinator.run_import
    calls = []

    def broker(method, path, *, limits, **kwargs):
        nonlocal available
        calls.append((method, limits.max_memory_bytes, limits.timeout_seconds))
        if method == "load_can_log":
            if len(calls) == 2:
                raise ImportProcessError("timeout", "slow")
            available = 4 << 30
        result = served(method, path, limits=limits, **kwargs)
        if method == "scan_can_log":
            result["probes"] = [replace(p, estimated_decoded_bytes=750 << 20,
                                        estimated_decode_memory_bytes=1500 << 20)
                                for p in result["probes"]]
        return result

    monkeypatch.setattr(import_coordinator, "run_import", broker)
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window._imports, "_choose_timeout_retry",
                        lambda request: replace(request.limits, timeout_seconds=120))
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])
    window._open_paths(logs)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(window.files) == 2
    assert calls == [
        ("scan_can_log", 512 << 20, 60), ("load_can_log", 2 << 30, 60),
        ("load_can_log", 2 << 30, 120), ("scan_can_log", 512 << 20, 120),
        ("load_can_log", 1536 << 20, 120),
    ]


@pytest.mark.parametrize("name, automatic, estimated", [
    ("a.blf", True, True), ("a.blf", False, True), ("a.asc", True, True),
    ("a.blf", True, False),
])
def test_blf_budget_only_expands_for_auto_with_complete_estimate(
    tmp_path, monkeypatch, name, automatic, estimated,
):
    from types import SimpleNamespace
    from mf4_analyzer.io import import_limits as policy
    from mf4_analyzer.ui.main_window import MainWindow

    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: 5_744_119_808)
    base = policy.default_limits()
    request = SimpleNamespace(limits=base, automatic_limits=automatic)
    probe = SimpleNamespace(estimated_decoded_bytes=922_300_800 if estimated else None,
                            estimated_decode_memory_bytes=1548 << 20)
    check = MainWindow._refuse_can_decode_over_budget
    if not estimated:
        assert check(None, request, tmp_path / name, probe) is None
    elif automatic and name.endswith(".blf"):
        assert check(None, request, tmp_path / name, probe).max_memory_bytes == 2 << 30
    else:
        with pytest.raises(policy.CanDecodeBudgetRefusal):
            check(None, request, tmp_path / name, probe)
    assert request.limits is base


def _tiny_default_limits(monkeypatch):
    """Tiny default limits for the GUI pre-check; the in-process reader keeps a real budget.

    The local broker runs the loaders in this process, where an unset
    budget would also fall back to ``default_limits``; a real child reads
    under the limits it is handed.
    """
    from mf4_analyzer.io import import_limits
    from mf4_analyzer.ui.main_window import import_coordinator

    tiny = import_limits.ImportLimits(max_memory_bytes=256, max_output_bytes=128)
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: 1024)
    monkeypatch.setattr(import_limits, "default_limits", lambda: tiny)
    served = import_coordinator.run_import
    reader = import_limits.ImportLimits(max_memory_bytes=1 << 30, max_output_bytes=1 << 29)

    def run(method, path, **kwargs):
        with import_limits.budget_context(reader):
            return served(method, path, **kwargs)

    monkeypatch.setattr(import_coordinator, "run_import", run)
    return tiny


def _assert_plain_can_budget_text(body):
    assert "约" in body and "MiB" in body and "空闲内存" in body
    assert "DBC" in body
    # No ledger label or other English wording reaches the body.
    for english in ("CAN decode", "CAN decoded", "estimate", "output", "budget"):
        assert english not in body


def test_can_decode_over_the_budget_is_refused_before_the_decode_child(
    qtbot, qapp, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    _tiny_default_limits(monkeypatch)
    calls = _record_broker_calls(monkeypatch)
    shown = _capture_resource_dialogs(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, "first")

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert [method for method, _kwargs in calls] == ["scan_can_log"]
    assert not window.files
    assert len(shown) == 1
    _assert_plain_can_budget_text(shown[0]["body"])
    assert "单次导入最多约 0 MiB" not in shown[0]["body"]
    assert "recheck_retry" not in shown[0]["actions"]
    # The exact figures stay in the details.
    assert "上限：256 bytes" in shown[0]["detail"] and "CAN decode estimate" in shown[0]["detail"]


def test_shared_dbc_batch_refuses_each_over_budget_log_before_decoding(
    qtbot, qapp, tmp_path, monkeypatch,
):
    import sys
    from mf4_analyzer.io import import_limits, import_process
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    first = write_sample_blf(tmp_path / "a.blf", n=5)
    second = write_sample_blf(tmp_path / "b.blf", n=5, t_start=3.0)
    _tiny_default_limits(monkeypatch)
    monkeypatch.setitem(import_limits._IMPORT_MEMORY_CALIBRATIONS, (sys.platform, False, "blf"),
                        import_limits.ImportMemoryCalibration(1 << 20, 1 << 20, 1 << 20, 2 << 30,
                                                              staged_start=True))
    monkeypatch.setattr(import_process, "_available_memory_bytes", lambda: 1024)
    monkeypatch.setattr(import_process, "_attempt_monitor_ready", lambda: True)
    calls = _record_broker_calls(monkeypatch)
    shown = _capture_resource_dialogs(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])

    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert [method for method, _kwargs in calls] == ["scan_can_log", "scan_can_log"]
    assert not window.files
    assert len(shown) == 2
    for dialog, path in zip(shown, (first, second)):
        assert path.name in dialog["body"] and "DBC" in dialog["body"]
        assert "启动还差" in dialog["body"]
        assert set(dialog["actions"]) == {"close", "toggle_details"}


@pytest.mark.parametrize("known", [True, False])
def test_blf_budget_refusal_does_not_redispatch_decode(qtbot, tmp_path, monkeypatch, known):
    from dataclasses import replace
    from mf4_analyzer.io import import_limits as policy
    from mf4_analyzer.io.import_process import ImportProcessError
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator

    write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    available = 4 << 30
    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: available)
    served = import_coordinator.run_import
    attempts = []
    floors = []

    def broker(method, path, *, limits, **kwargs):
        nonlocal available
        if method == "load_can_log":
            floors.append(limits.needed_bytes)
            attempts.append(limits.max_memory_bytes)
            if len(attempts) == 1:
                available = 8 << 30
                refused = policy.ImportResourceError("CAN decoded signals", 2004 << 20, attempts[0])
                envelope = (refused.to_envelope() if known
                            else dict(resource_kind="memory_estimate", unit="bytes"))
                raise ImportProcessError("resource_limit", str(refused), stage="parse",
                                         resource=policy.parse_resource_envelope(envelope))
        result = served(method, path, limits=limits, **kwargs)
        if method == "scan_can_log":
            result["probes"] = [replace(p, estimated_decoded_bytes=600 << 20,
                                        estimated_decode_memory_bytes=1200 << 20)
                                for p in result["probes"]]
        return result

    monkeypatch.setattr(import_coordinator, "run_import", broker)
    shown = _capture_resource_dialogs(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, "first")
    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert attempts == [1536 << 20]
    assert floors == [1200 << 20]
    assert not window.files
    assert len(shown) == 1 and set(shown[0]["actions"]) == {"close", "toggle_details"}


def test_decode_child_budget_refusal_reads_like_the_pre_check(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """A decode the pre-check let through can still meet the child's ledger."""
    from mf4_analyzer.io import DataLoader
    from mf4_analyzer.io.import_limits import ImportResourceError, parse_resource_envelope
    from mf4_analyzer.io.import_process import ImportProcessError
    from mf4_analyzer.ui.main_window import MainWindow

    write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    refused = ImportResourceError("CAN decoded signals", 2_101_253_601, 1_683_915_776,
                                  phase="parse", estimate_basis="cumulative_admission")

    def refuse(*_args, **_kwargs):
        raise ImportProcessError("resource_limit", str(refused), stage="parse",
                                 resource=parse_resource_envelope(refused.to_envelope()))

    monkeypatch.setattr(DataLoader, "load_can_log", staticmethod(refuse))
    shown = _capture_resource_dialogs(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, "first")

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not window.files
    assert len(shown) == 1
    body = shown[0]["body"]
    _assert_plain_can_budget_text(body)
    assert "至少需要约 2,004 MiB" in body and "最多约 1,606 MiB" in body
    assert "7.9 GiB" in body
    assert "2,101,253,601" in shown[0]["detail"] and "1,683,915,776" in shown[0]["detail"]
    assert "CAN decoded signals" in shown[0]["detail"]


# ---------------------------------------------------------------------------
# Multi-DBC plan T2: an unusable DBC is confined to its candidate / choice
# ---------------------------------------------------------------------------

def _broken_dbc(path):
    path.write_text('VERSION ""\nBO_ zz garbage\n', encoding="ascii")
    return path


def _child_style_dbc_errors(monkeypatch):
    """Make the in-process broker report DBC errors as a real child does: by code."""
    from mf4_analyzer.io.dbc_set import DbcInputError
    from mf4_analyzer.io.import_process import ImportProcessError
    from mf4_analyzer.ui.main_window import import_coordinator

    served = import_coordinator.run_import

    def run(method, path, **options):
        try:
            return served(method, path, **options)
        except DbcInputError as exc:
            raise ImportProcessError(exc.code, str(exc), stage="parse",
                                     path=getattr(exc, "path", None)) from exc

    monkeypatch.setattr(import_coordinator, "run_import", run)


def _no_generic_error_boxes(monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    shown = []
    monkeypatch.setattr(QMessageBox, "critical",
                        staticmethod(lambda *args, **kwargs: shown.append(args)))
    return shown


def test_unreadable_nearby_candidate_is_skipped_without_an_error(
    qtbot, qapp, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    _broken_dbc(tmp_path / "broken.dbc")
    write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    _child_style_dbc_errors(monkeypatch)
    calls = _record_broker_calls(monkeypatch)
    critical = _no_generic_error_boxes(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    dialog = stub_dbc_dialog(monkeypatch, window, "first")
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action",
                        lambda *args: pytest.fail("automatic candidates never ask"))

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    # The broken file was a real candidate: probed in the scan, then shown
    # as a card that cannot open, with the reason (review plan T3).
    assert any("broken.dbc" in " ".join(paths) for paths in calls[0][1]["probe_dbc_sets"])
    broken = dialog.view(0, "broken.dbc")
    assert broken.state == "unreadable" and not broken.usable
    assert dialog.calls[0]["views"][-1] is broken
    assert calls[-1][0] == "load_can_log"
    assert "broken.dbc" not in " ".join(calls[-1][1]["dbc_paths"])
    fd = next(iter(window.files.values()))
    assert "EngineSpeed" in fd.channels


@pytest.mark.parametrize("child_errors", [False, True])
def test_chosen_unreadable_dbc_names_the_file_and_a_new_choice_opens(
    qtbot, qapp, tmp_path, monkeypatch, child_errors,
):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    broken = _broken_dbc(elsewhere / "broken.dbc")
    good = write_two_message_dbc(elsewhere / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    if child_errors:
        _child_style_dbc_errors(monkeypatch)
    calls = _record_broker_calls(monkeypatch)
    critical = _no_generic_error_boxes(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    dialog = stub_dbc_dialog(monkeypatch, window, [broken], [good])

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    # The second showing names the file and why, on its card.
    card = dialog.view(1, "broken.dbc")
    assert card.state == "unreadable" and "broken.dbc" in card.failure_text
    assert card.failure_path == str(broken)
    assert [method for method, _kwargs in calls] == [
        "scan_can_log", "probe_can_summary", "probe_can_summary", "load_can_log"]
    assert len(window.files) == 1


def test_a_supplied_dbc_set_that_became_unreadable_says_why_before_the_picker(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """Project restore / history hand a set in: its failure is explained, then a new choice."""
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    broken = _broken_dbc(elsewhere / "bound.dbc")
    good = write_two_message_dbc(elsewhere / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    _child_style_dbc_errors(monkeypatch)
    critical = _no_generic_error_boxes(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    dialog = stub_dbc_dialog(monkeypatch, window, [good])

    window._load_one(str(blf), blf_dbc_paths=[str(broken)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    card = dialog.view(0, "bound.dbc")
    assert card.tag == "工程" and card.state == "unreadable"
    assert "bound.dbc" in card.failure_text
    fd = next(iter(window.files.values()))
    assert fd.source_metadata["dbc_paths"] == [str(good)]


def test_cancel_after_an_unreadable_dbc_registers_nothing(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    broken = _broken_dbc(elsewhere / "broken.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    _child_style_dbc_errors(monkeypatch)
    calls = _record_broker_calls(monkeypatch)
    critical = _no_generic_error_boxes(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, [broken], None)

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical and not window.files
    assert "load_can_log" not in [method for method, _kwargs in calls]


def test_ambiguous_dbc_choice_reports_a_conflict_not_a_mismatch(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    good = write_two_message_dbc(elsewhere / "bus.dbc")
    rival = elsewhere / "rival.dbc"
    rival.write_text('VERSION ""\n\nBU_: ECU\n\nBO_ 291 Rival: 8 ECU\n'
                     ' SG_ R : 0|8@1+ (10,0) [0|0] "mm" ECU\n', encoding="ascii")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    _child_style_dbc_errors(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    dialog = stub_dbc_dialog(monkeypatch, window, [good, rival], [good])

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    card = dialog.view(1, "rival.dbc")
    assert card.state == "conflict" and card.status_text == "有冲突"
    assert "rival.dbc" in card.failure_text and "0x123" in card.failure_text
    assert len(window.files) == 1


def test_shared_dbc_reselect_after_an_unreadable_file_scans_each_log_once(
    qtbot, qapp, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    broken = _broken_dbc(elsewhere / "broken.dbc")
    good = write_two_message_dbc(elsewhere / "bus.dbc")
    first = write_sample_blf(tmp_path / "a.blf", n=5)
    second = write_sample_blf(tmp_path / "b.blf", n=5, t_start=3.0)
    _child_style_dbc_errors(monkeypatch)
    calls = _record_broker_calls(monkeypatch)
    critical = _no_generic_error_boxes(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    picks = [[str(broken)], [str(good)]]
    details, codes = [], []
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: picks.pop(0))
    monkeypatch.setattr(window, "_ask_blf_batch_mismatch_action",
                        lambda path, dbc, remaining, detail="", code="":
                        details.append(detail) or codes.append(code) or "choose")

    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    assert len(details) == 1 and "broken.dbc" in details[0]
    assert codes == ["dbc_input_error"]
    assert [method for method, _kwargs in calls] == [
        "scan_can_log", "probe_can_summary", "load_can_log", "scan_can_log", "load_can_log"]
    assert calls[3][1]["probe_dbc_sets"] == [[str(good)]]
    assert len(window.files) == 2


def test_batch_sheet_intake_reselects_after_an_unreadable_dbc(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    broken = _broken_dbc(elsewhere / "broken.dbc")
    good = write_two_message_dbc(elsewhere / "bus.dbc")
    logs = [write_sample_blf(tmp_path / "a.blf", n=5), write_sample_blf(tmp_path / "b.blf", n=5)]
    _child_style_dbc_errors(monkeypatch)
    critical = _no_generic_error_boxes(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    picks = [[str(broken)], [str(good)]]
    asked = []
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: picks.pop(0))
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action",
                        lambda path, chosen, failure: asked.append(failure) or "retry")
    resolved = []

    window.resolve_blf_dbc_paths_for_batch_async(
        logs, coordinator=window._imports, on_resolved=resolved.append)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    assert len(asked) == 1 and "broken.dbc" in asked[0]["dbc_input_error"]
    assert resolved == [[str(good)]]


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


@pytest.mark.parametrize("free,expected", [
    (2200, "close"), (4286, "attempt"), (4430, "attempt"), (4506, "ordinary"),
])
def test_blf_offers_only_available_actions(qtbot, tmp_path, monkeypatch, free, expected):
    from dataclasses import replace
    import sys
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.io import import_limits as policy, import_process
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    mib = 1 << 20
    available = free * mib
    write_two_message_dbc(tmp_path / "bus.dbc")
    path = write_sample_blf(tmp_path / "log.blf", n=8)
    calibration = policy.ImportMemoryCalibration(128 * mib, 128 * mib, 2048 * mib, 2560 * mib,
                                                 staged_start=True)
    monkeypatch.setitem(policy._IMPORT_MEMORY_CALIBRATIONS, (sys.platform, False, "blf"), calibration)
    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: available)
    monkeypatch.setattr(import_process, "_available_memory_bytes", lambda: available)
    monkeypatch.setattr(import_process, "_attempt_monitor_ready", lambda: True)
    served = import_coordinator.run_import
    methods, dialogs = [], []
    assessed = []
    assess = import_process.assess_import_memory_attempt

    def assess_once(facts, limits, **kwargs):
        assessed.append(limits.max_memory_bytes)
        return assess(facts, limits, **kwargs)

    monkeypatch.setattr(import_process, "assess_import_memory_attempt", assess_once)
    estimate = dict(ledger_bytes=1_678_642_999, worker_bytes=2_211_960_719,
                    output_bytes=883_079_490, receive_bytes=1_101_300_482, prepare_bytes=209_832_384)

    def broker(method, path, *, import_attempt=None, expected_snapshot=None,
               attempt_validate=None, attempt_transform=None, **options):
        methods.append(method)
        if method == "scan_can_log":
            result = served(method, path, **options)
            result["probes"] = [
                replace(probe, estimated_decoded_bytes=874_292_600,
                        estimated_decode_memory_bytes=1_538_756_295, memory_estimate=estimate)
                for probe in result["probes"]
            ]
            return result
        if import_attempt is None:
            assert expected == "ordinary" and options["limits"].needed_bytes == 1_748_585_200
            return served(method, path, **options)
        assert expected == "attempt" and type(import_attempt.limits) is policy.ImportLimits
        assert import_attempt.start_required_bytes == 2304 * mib
        assert expected_snapshot == tuple(import_process.source_snapshot(path))
        attempt_validate()
        return attempt_transform(served(method, path, **options))

    def choose(dialog):
        assert "recheck_retry" not in dialog._buttons
        assert "copy_diagnostics" not in dialog._buttons
        dialog.button("toggle_details").click()
        dialog._resource_controller.copy_button.click()
        button = dialog._buttons.get("attempt_once")
        dialogs.append((dialog._text_label.text() + dialog._informative_label.text(),
                        QApplication.clipboard().text(), button is not None))
        if button is not None and expected == "attempt":
            button.click()
        else:
            dialog.button("close").click()
        return 0

    monkeypatch.setattr(import_coordinator, "run_import", broker)
    monkeypatch.setattr(AppMessageDialog, "exec_", choose)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, "first")
    window._open_data_paths([str(path)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert len(dialogs) == int(expected != "ordinary")
    assert len(assessed) == len(dialogs) + int(expected == "attempt")
    if expected == "attempt":
        assert assessed[-1] == assessed[-2] == 3 * free * mib // 8
    for body, detail, offered in dialogs:
        assert offered is (free >= 2304)
        assert "request_id=" in detail and f"{free * mib:,}" in detail
        assert f"{2304 * mib:,}" in detail and "4,627,879,823" in detail
        if offered:
            assert ("当前可用内存低于完整估算" in body) == (free * mib < 4_627_879_823)
            assert f"{3 * free * mib // 8:,} bytes" in detail
            assert "本次未导入" not in body
    assert methods == (["scan_can_log"] if expected == "close" else ["scan_can_log", "load_can_log"])
    assert len(window.files) == int(expected != "close")


def test_decode_that_would_outgrow_the_budget_is_offered_the_attempt_up_front(
    qtbot, tmp_path, monkeypatch,
):
    """The child is stopped on its resident size, not only on its ledger.

    The ledger of this log is a few KB, but no decode child fits into the
    100 MiB budget. Admitting it would read the log only to stop halfway,
    and that stop offers no one-time attempt; the pre-check does.
    """
    import sys

    from mf4_analyzer.io import import_limits, import_process
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    write_two_message_dbc(tmp_path / "bus.dbc")
    path = write_sample_blf(tmp_path / "log.blf", n=8)
    mib = 1 << 20
    monkeypatch.setitem(
        import_limits._IMPORT_MEMORY_CALIBRATIONS,
        (sys.platform, bool(getattr(sys, "frozen", False)), "blf"),
        import_limits.ImportMemoryCalibration(mib, mib, mib, 2 << 30, staged_start=True))
    for module in (import_limits, import_process):
        monkeypatch.setattr(module, "_available_memory_bytes", lambda: 400 * mib)
    monkeypatch.setattr(import_process, "_attempt_monitor_ready", lambda: True)
    served = import_coordinator.run_import
    calls, dialogs = [], []

    def broker(method, path, *, import_attempt=None, expected_snapshot=None,
               attempt_validate=None, attempt_transform=None, **options):
        calls.append((method, import_attempt))
        result = served(method, path, **options)
        return result if attempt_transform is None else attempt_transform(result)

    def choose(dialog):
        dialogs.append(dialog)
        dialog.button("attempt_once").click()
        return 0

    monkeypatch.setattr(import_coordinator, "run_import", broker)
    monkeypatch.setattr(AppMessageDialog, "exec_", choose)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, "first")
    window._open_data_paths([str(path)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert len(dialogs) == 1
    assert [method for method, _attempt in calls] == ["scan_can_log", "load_can_log"]
    assert calls[1][1].limits.max_memory_bytes >= 128 * mib
    assert len(window.files) == 1


@pytest.mark.parametrize("decision", ["open", "replace_dbc", "close", "double_click", "shared_dbc"])
def test_interactive_blf_attempt_requires_consent_and_validates_selected_dbc(
    qtbot, tmp_path, monkeypatch, decision,
):
    import os
    import sys

    from PyQt5.QtWidgets import QMessageBox

    from mf4_analyzer.io import import_limits, import_process
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    path = write_sample_blf(tmp_path / "log.blf", n=8)
    _tiny_default_limits(monkeypatch)
    calibration = import_limits.ImportMemoryCalibration(1 << 20, 1 << 20, 1 << 20, 2 << 30,
                                                        staged_start=True)
    monkeypatch.setitem(import_limits._IMPORT_MEMORY_CALIBRATIONS,
                        (sys.platform, bool(getattr(sys, "frozen", False)), "blf"), calibration)
    monkeypatch.setattr(import_process, "_available_memory_bytes", lambda: 3 << 30)
    monkeypatch.setattr(import_process, "_attempt_monitor_ready", lambda: True)
    served = import_coordinator.run_import
    calls = []

    def broker(method, path, *, import_attempt=None, expected_snapshot=None,
               attempt_validate=None, attempt_transform=None, **options):
        calls.append((method, import_attempt))
        if import_attempt is None:
            return served(method, path, **options)
        assert tuple(import_process.source_snapshot(path)) == expected_snapshot
        attempt_validate()
        result = attempt_transform(served(method, path, **options))
        attempt_validate()
        return result

    dialog_bodies, errors = [], []

    def confirm(dialog):
        dialog_bodies.append(dialog._text_label.text() + dialog._informative_label.text())
        if decision == "replace_dbc":
            before = dbc.stat()
            original = dbc.read_bytes()
            changed = original.replace(b"rpm", b"rpx")
            assert changed != original and len(changed) == len(original)
            dbc.write_bytes(changed)
            os.utime(dbc, ns=(before.st_atime_ns, before.st_mtime_ns))
        close = decision == "close" or (decision == "shared_dbc" and len(dialog_bodies) == 2)
        button = dialog.button("close" if close else "attempt_once")
        button.click()
        if decision == "double_click":
            button.click()
        return 0

    monkeypatch.setattr(import_coordinator, "run_import", broker)
    monkeypatch.setattr(AppMessageDialog, "exec_", confirm)
    monkeypatch.setattr(QMessageBox, "critical", lambda _window, title, text: errors.append((title, text)))
    window = MainWindow()
    qtbot.addWidget(window)
    if decision == "shared_dbc":
        second = write_sample_blf(tmp_path / "next.blf", n=8, t_start=3.0)
        monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
        monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(dbc)])
        window._open_paths([str(path), str(second)])
    else:
        stub_dbc_dialog(monkeypatch, window, "first")
        window._open_data_paths([str(path)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    if decision == "shared_dbc":
        assert len(dialog_bodies) == 2 and second.name in dialog_bodies[-1]
        assert [method for method, _ in calls] == ["scan_can_log", "load_can_log", "scan_can_log"]
        assert not errors and len(window.files) == 1 and calls[-1][1] is None
        return
    assert len(dialog_bodies) == 1 and "内存不足时会停止导入" in dialog_bodies[0]
    if decision == "close":
        assert calls == [("scan_can_log", None)]
        assert not window.files and not errors
        return
    assert [method for method, _ in calls] == ["scan_can_log", "load_can_log"]
    assert calls[0][1] is None and calls[1][1].format_key == "blf"
    if decision == "replace_dbc":
        assert not window.files and len(errors) == 1 and "DBC" in errors[0][0]
    else:
        assert not errors and len(window.files) == 1
        assert "EngineSpeed" in next(iter(window.files.values())).channels
