"""BatchSheet reuses MainWindow BLF/DBC dialogs for disk/drop intake."""
from __future__ import annotations

from pathlib import Path

import pytest

from mf4_analyzer.io.source_adapters import (
    AdapterAvailability, SourceDescriptor, batch_can_source, canonical_source_path,
)
from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
from mf4_analyzer.ui.main_window._project_io_mixin import ProjectIOMixin


from tests._helpers.dbc_choice import stub_dbc_dialog  # noqa: E402

def _ready_if_dbc(path, context=None):
    if batch_can_source(path, context) is not None:
        return AdapterAvailability("ready", "")
    return AdapterAvailability(
        "limited",
        "CAN 日志（BLF/CANoe ASC）需要 DBC 解码上下文，raw CAN frame 不作为批处理信号来源",
        missing_context=("dbc_paths",),
    )


def _probe_ok(path, *, context=None):
    selection = batch_can_source(path, context)
    return (SourceDescriptor(
        source_id="blf-1",
        source_path=str(path),
        group_id="root",
        display_name=Path(path).name,
        channel_names=("MotorTorque",),
        units={"MotorTorque": "Nm"},
        fs=None,
        metadata={
            "adapter_key": "blf",
            "dbc_paths": list(selection.binding.paths) if selection else [],
        },
    ),)


def test_batch_disk_blf_resolves_dbc_via_parent_facade(qtbot, tmp_path, monkeypatch):
    blf = tmp_path / "capture.blf"
    blf.write_bytes(b"BLF")
    dbc = str(tmp_path / "bus.dbc")
    calls = []

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet._blf_dbc_resolver = lambda paths: calls.append(list(paths)) or [dbc]

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "availability_for",
        _ready_if_dbc,
    )
    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "probe_sources",
        _probe_ok,
    )

    sheet._add_disk_paths_with_blf_context([str(blf)])
    # The registry probe runs on the global QThreadPool; wait on the loaded
    # state instead of a fixed tick so a busy pool cannot flake the test.
    disk_paths = (canonical_source_path(blf),)
    qtbot.waitUntil(
        lambda: sheet._input_panel._file_list.loaded_disk_paths() == disk_paths,
        timeout=5000,
    )

    assert calls == [[str(blf)]]
    assert sheet._source_context.get("dbc_paths") == [dbc]
    assert sheet._make_runner()._source_context.get("dbc_paths") == [dbc]


def test_batch_blf_cancel_skips_blf_but_keeps_other_files(qtbot, tmp_path, monkeypatch):
    blf = tmp_path / "capture.blf"
    blf.write_bytes(b"BLF")
    other = tmp_path / "trace.csv"
    other.write_text("t,y\n0,1\n", encoding="utf-8")
    calls = []

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet._blf_dbc_resolver = lambda paths: calls.append(list(paths)) or None

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "availability_for",
        lambda path, context=None: AdapterAvailability("ready", ""),
    )
    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "probe_sources",
        lambda path, *, context=None: (SourceDescriptor(
            source_id=f"src-{Path(path).name}",
            source_path=str(path),
            group_id="root",
            display_name=Path(path).name,
            channel_names=("y",),
            units={},
            fs=1.0,
            metadata={},
        ),),
    )

    sheet._add_disk_paths_with_blf_context([str(blf), str(other)])
    other_disk_path = canonical_source_path(other)
    qtbot.waitUntil(
        lambda: other_disk_path in sheet._input_panel._file_list.loaded_disk_paths(),
        timeout=5000,
    )

    assert calls == [[str(blf)]]
    assert "dbc_paths" not in sheet._source_context
    assert canonical_source_path(blf) not in sheet._input_panel._file_list.loaded_disk_paths()
    assert "已取消 CAN 日志的 DBC 选择" in sheet._last_toast_text


def test_batch_blf_reuses_existing_context_without_new_dialog(qtbot, tmp_path, monkeypatch):
    blf = tmp_path / "capture.blf"
    blf.write_bytes(b"BLF")
    dbc = "/tmp/already.dbc"
    calls = []

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet._blf_dbc_resolver = lambda paths: calls.append(list(paths)) or []
    sheet._set_source_context({"dbc_paths": [dbc]})

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "availability_for",
        _ready_if_dbc,
    )
    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "probe_sources",
        _probe_ok,
    )

    sheet._add_disk_paths_with_blf_context([str(blf)])
    disk_paths = (canonical_source_path(blf),)
    qtbot.waitUntil(
        lambda: sheet._input_panel._file_list.loaded_disk_paths() == disk_paths,
        timeout=5000,
    )

    assert calls == []
    assert sheet._source_context["dbc_paths"] == [dbc]


def test_batch_disk_canoe_asc_resolves_dbc_via_parent_facade(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("can", reason="python-can not installed (win32-gated)")
    from tests._helpers.blf_factory import write_sample_asc

    asc = write_sample_asc(tmp_path / "capture.asc", n=2)
    dbc = str(tmp_path / "bus.dbc")
    calls = []

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet._blf_dbc_resolver = lambda paths: calls.append(list(paths)) or [dbc]

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "availability_for",
        _ready_if_dbc,
    )
    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "probe_sources",
        _probe_ok,
    )

    sheet._add_disk_paths_with_blf_context([str(asc)])
    disk_paths = (canonical_source_path(asc),)
    qtbot.waitUntil(
        lambda: sheet._input_panel._file_list.loaded_disk_paths() == disk_paths,
        timeout=5000,
    )

    assert calls == [[str(asc)]]
    assert sheet._source_context.get("dbc_paths") == [dbc]


def test_batch_mixed_blf_and_canoe_asc_resolves_dbc_once(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("can", reason="python-can not installed (win32-gated)")
    from tests._helpers.blf_factory import write_sample_asc, write_sample_blf

    blf = write_sample_blf(tmp_path / "a.blf", n=2)
    asc = write_sample_asc(tmp_path / "b.asc", n=2)
    dbc = str(tmp_path / "bus.dbc")
    calls = []

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet._blf_dbc_resolver = lambda paths: calls.append(list(paths)) or [dbc]

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "availability_for",
        _ready_if_dbc,
    )

    def probe_ok(path, *, context=None):
        return (SourceDescriptor(
            source_id=f"blf-{Path(path).name}",
            source_path=str(path),
            group_id="root",
            display_name=Path(path).name,
            channel_names=("MotorTorque",),
            units={"MotorTorque": "Nm"},
            fs=None,
            metadata={
                "adapter_key": "blf",
                "dbc_paths": list((context or {}).get("dbc_paths", ())),
            },
        ),)

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "probe_sources",
        probe_ok,
    )

    sheet._add_disk_paths_with_blf_context([str(blf), str(asc)])
    disk_paths = {canonical_source_path(blf), canonical_source_path(asc)}
    qtbot.waitUntil(
        lambda: set(sheet._input_panel._file_list.loaded_disk_paths()) == disk_paths,
        timeout=5000,
    )

    assert len(calls) == 1
    assert set(calls[0]) == {str(blf), str(asc)}
    assert sheet._source_context.get("dbc_paths") == [dbc]


def test_batch_canoe_asc_cancel_keeps_tabular_asc(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("can", reason="python-can not installed (win32-gated)")
    from tests._helpers.blf_factory import write_sample_asc

    canoe = write_sample_asc(tmp_path / "capture.asc", n=2)
    table = tmp_path / "table.asc"
    table.write_text("Time,sig\n0,1\n0.1,2\n", encoding="utf-8")
    calls = []

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet._blf_dbc_resolver = lambda paths: calls.append(list(paths)) or None

    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "availability_for",
        lambda path, context=None: AdapterAvailability("ready", ""),
    )
    monkeypatch.setattr(
        sheet._input_panel._file_list._source_registry,
        "probe_sources",
        lambda path, *, context=None: (SourceDescriptor(
            source_id=f"src-{Path(path).name}",
            source_path=str(path),
            group_id="root",
            display_name=Path(path).name,
            channel_names=("sig",),
            units={"sig": ""},
            fs=None,
            metadata={"adapter_key": "ascii"},
        ),),
    )

    sheet._add_disk_paths_with_blf_context([str(canoe), str(table)])
    table_disk_path = canonical_source_path(table)
    qtbot.waitUntil(
        lambda: table_disk_path in sheet._input_panel._file_list.loaded_disk_paths(),
        timeout=5000,
    )

    assert calls == [[str(canoe)]]
    assert canonical_source_path(canoe) not in sheet._input_panel._file_list.loaded_disk_paths()
    assert "已取消 CAN 日志的 DBC 选择" in sheet._last_toast_text


def _conflicting_dbc_pair(tmp_path):
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    from tests._helpers.blf_factory import write_two_message_dbc

    dbc_dir = tmp_path / "dbcs"
    dbc_dir.mkdir()
    bus = write_two_message_dbc(dbc_dir / "bus.dbc")
    rival = dbc_dir / "rival.dbc"
    rival.write_text('VERSION ""\n\nBU_: ECU\n\nBO_ 291 Rival: 8 ECU\n'
                     ' SG_ R : 0|8@1+ (10,0) [0|0] "mm" ECU\n', encoding="ascii")
    return str(bus), str(rival)


@pytest.mark.parametrize("extension", ["blf", "asc"])
def test_real_can_batch_preserves_conflict_skip_in_preview_and_export(
    qtbot, tmp_path, monkeypatch, extension,
):
    from dataclasses import replace

    import numpy as np
    import pandas as pd

    from mf4_analyzer.batch import AnalysisPreset, BatchOutput
    from mf4_analyzer.batch_manifest import load_batch_manifest
    from mf4_analyzer.blf_dbc_choice import DbcChoice
    from mf4_analyzer.io import source_adapters
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import write_sample_asc, write_sample_blf

    pair = _conflicting_dbc_pair(tmp_path)
    writer = write_sample_blf if extension == "blf" else write_sample_asc
    path = writer(tmp_path / f"capture.{extension}", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    sheet = BatchSheet(window, files={})
    qtbot.addWidget(sheet)
    dialog = stub_dbc_dialog(monkeypatch, window, list(pair),
                             DbcChoice("open", pair, skip_conflicts=True))
    errors = []
    monkeypatch.setattr(window, "_show_async_import_error", errors.append)
    intake_calls, adapter_calls = [], []
    intake_broker, adapter_broker = sheet._dbc_imports.broker, source_adapters.run_import

    def trace_intake(method, path, **kwargs):
        intake_calls.append(method)
        return intake_broker(method, path, **kwargs)

    def trace_adapter(method, path, **kwargs):
        adapter_calls.append(method)
        return adapter_broker(method, path, **kwargs)

    sheet._dbc_imports.broker = trace_intake
    monkeypatch.setattr(source_adapters, "run_import", trace_adapter)

    sheet._add_disk_paths_with_blf_context([str(path)])
    files = sheet._input_panel._file_list
    qtbot.waitUntil(
        lambda: not sheet._dbc_imports.busy and not files.has_pending_probe(),
        timeout=15000,
    )

    assert not errors
    assert dialog.view(1, "rival.dbc").skip_count == 1
    assert files.loaded_disk_paths() == (canonical_source_path(path),), files.row_state(str(path))
    (row,) = files.loaded_rows()
    assert row.channels == {"Speed"}
    preset = replace(
        AnalysisPreset.free_config(
            name="Conflict skip", method="time", target_signals=("Speed",),
            outputs=BatchOutput(export_data=True, export_image=False),
        ),
        source_ids=(row.source_id,), source_paths=(row.path,),
    )
    runner = sheet._make_runner()
    preview = runner.plan_render_tasks(preset)
    assert [(task.source_key, task.channel) for task in preview] == [(row.source_id, "Speed")]
    batch = runner.run(preset, tmp_path / "out")
    (item,) = batch.items
    assert item.status == "done", item.message
    (entry,) = load_batch_manifest(batch.manifest_path)["entries"]
    assert entry["channel_unit"] == "km/h"
    assert entry["source"]["can_bindings"]["target"]["excluded_keys"] == [0x123]
    trace = pd.read_csv(item.data_path)
    assert trace.columns.tolist() == ["time_s", "series", "value"]
    assert trace["series"].unique().tolist() == ["original"]
    finite = trace["value"].notna()
    assert trace.loc[finite, "value"].tolist() == [20, 21, 22, 23, 24]
    assert trace.loc[finite, "time_s"].iloc[0] == pytest.approx(0.05)
    np.testing.assert_allclose(np.diff(trace.loc[finite, "time_s"]), 0.1, atol=1e-7)
    assert intake_calls == ["scan_can_log", "probe_can_summary", "probe_can_summary"]
    assert adapter_calls == ["load_can_log"]


@pytest.mark.parametrize("action", ["individual", "batch", "cancel_first"])
def test_batch_can_choices_stay_with_each_log(qtbot, tmp_path, monkeypatch, action):
    from mf4_analyzer.blf_dbc_choice import DbcChoice
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import write_sample_asc, write_sample_blf

    pair = _conflicting_dbc_pair(tmp_path)
    blf = write_sample_blf(tmp_path / "capture.blf", n=5)
    asc = write_sample_asc(tmp_path / "capture.asc", n=5)
    table = tmp_path / "table.csv"
    table.write_text("Time,Other\n0,1\n0.1,2\n", encoding="ascii")
    window = MainWindow()
    qtbot.addWidget(window)
    sheet = BatchSheet(window, files={})
    qtbot.addWidget(sheet)
    picks = []
    batch_action = "individual" if action == "cancel_first" else action
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: batch_action)
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: picks.append(path) or list(pair))
    skip = DbcChoice("open", pair, skip_conflicts=True)
    answers = {
        "individual": (list(pair), skip, [pair[0]]),
        "batch": (skip, [pair[0]]),
        "cancel_first": (None, [pair[0]]),
    }
    dialogs = stub_dbc_dialog(monkeypatch, window, *answers[action])

    sheet._add_disk_paths_with_blf_context([str(blf), str(table), str(asc)])
    files = sheet._input_panel._file_list
    qtbot.waitUntil(lambda: not sheet._dbc_imports.busy and not files.has_pending_probe(), timeout=15000)

    by_path = {row.path: row for row in files.loaded_rows()}
    asc_key, table_key, blf_key = map(canonical_source_path, (asc, table, blf))
    assert by_path[table_key].channels == {"Other"}
    assert by_path[asc_key].channels == {"EngineSpeed", "Throttle", "Speed"}
    bindings = sheet._source_context["can_sources"]
    assert bindings[asc_key].binding.excluded_keys == ()
    assert bindings[asc_key].binding.paths == (pair[0],)
    assert (blf_key in by_path) == (action != "cancel_first")
    if action != "cancel_first":
        assert by_path[blf_key].channels == {"Speed"}
        assert bindings[blf_key].binding.excluded_keys == (0x123,)
    assert not dialogs.answers
    if action == "batch":
        assert picks == [blf]
        assert dialogs.view(1, "rival.dbc").skip_count == 1
    else:
        assert not picks


@pytest.mark.parametrize("confirm", [True, False])
def test_batch_shared_members_require_confirmation_for_partial_coverage(
    qtbot, tmp_path, monkeypatch, confirm,
):
    from mf4_analyzer.blf_dbc_candidates import dbc_candidate_identity
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import write_raw_blf, write_sample_blf, write_two_message_dbc

    dbc = str(write_two_message_dbc(tmp_path / "bus.dbc"))
    complete = write_sample_blf(tmp_path / "complete.blf", n=5)
    partial = write_raw_blf(tmp_path / "partial.blf", frames=[
        (0x100 if index < 4 else 0x500, bytes(8), 1 + index * .1)
        for index in range(5)
    ])
    window = MainWindow()
    qtbot.addWidget(window)
    sheet = BatchSheet(window, files={})
    qtbot.addWidget(sheet)
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda _paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda _path: [dbc])
    dialogs = stub_dbc_dialog(monkeypatch, window, "first" if confirm else None)

    sheet._add_disk_paths_with_blf_context([str(complete), str(partial)])
    qtbot.waitUntil(lambda: not sheet._dbc_imports.busy, timeout=15000)
    assert len(dialogs.calls) == 1
    call = dialogs.calls[0]
    assert call["path"] == partial
    assert call["selected"] == dbc_candidate_identity((dbc,))
    (card,) = call["views"]
    assert card.state == "weak" and card.coverage == pytest.approx(.8)
    assert set(sheet._source_context["can_sources"]) == {
        canonical_source_path(path) for path in ([complete, partial] if confirm else [complete])
    }


def test_readded_can_row_ignores_the_previous_dbc_probe(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    path = tmp_path / "capture.blf"
    path.write_bytes(b"fixture")
    key = canonical_source_path(path)
    file_list = sheet._input_panel._file_list
    pending = []
    file_list._pool = SimpleNamespace(start=pending.append)
    monkeypatch.setattr(file_list._source_registry, "availability_for", _ready_if_dbc)

    supplied = []

    def probe(path, *, context):
        binding = batch_can_source(path, context).binding
        supplied.append(Path(binding.paths[0]).stem)
        return frozenset({supplied[-1]})

    monkeypatch.setattr(file_list._source_registry, "probe_sources", probe)
    for name in ("old", "new"):
        file_list.set_source_context({"dbc_paths": [str(tmp_path / f"{name}.dbc")]})
        file_list.add_disk_path(str(path))
        file_list._start_probe(key)
        if name == "old":
            file_list.remove_path(key)

    old, new = pending
    new.run()
    old.run()
    assert supplied == ["new", "old"]
    (row,) = file_list.loaded_rows()
    assert row.channels == {"new"}


@pytest.mark.parametrize('entry', ['disk', 'files', 'sources'])
def test_real_parent_dbc_intake_resumes_after_supervisor(qtbot, tmp_path, monkeypatch, entry):
    from threading import Event
    from types import SimpleNamespace
    from PyQt5.QtCore import QThread, QTimer
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    sheet = BatchSheet(window, files={})
    qtbot.addWidget(sheet)
    path = tmp_path / 'slow.blf'
    path.write_bytes(b'BLF')
    dbc = str(tmp_path / 'bus.dbc')
    entered, release = Event(), Event()
    calls, ticks = [], []

    def broker(method, path, **kwargs):
        assert QThread.currentThread() is not window.thread()
        calls.append(method)
        if method == 'scan_can_log':
            entered.set()
            assert release.wait(3)
            return []
        assert method == 'probe_can_summary'
        return SimpleNamespace(is_match=True, strength='strong')

    sheet._dbc_imports.broker = broker
    open(dbc, 'w').close()
    monkeypatch.setattr(window, '_candidate_blf_dbc_paths', lambda _path: [[dbc]])
    stub_dbc_dialog(monkeypatch, window, 'first')
    monkeypatch.setattr(sheet._input_panel._file_list._source_registry, 'availability_for', _ready_if_dbc)
    monkeypatch.setattr(sheet._input_panel._file_list._source_registry, 'probe_sources', _probe_ok)
    timer = QTimer(sheet)
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    try:
        if entry == 'disk':
            sheet._add_disk_paths_with_blf_context([str(path)])
        elif entry == 'files':
            sheet.apply_files((), (str(path),))
        else:
            sheet.apply_sources((), (str(path),))
        qtbot.waitUntil(entered.is_set)
        qtbot.waitUntil(lambda: len(ticks) >= 3)
        # Batch keeps its own window. The coordinator shows it after the
        # existing 250 ms delay, so the GUI must stay live until it appears.
        qtbot.waitUntil(
            lambda: (
                sheet._dbc_imports.progress_dialog is not None
                and sheet._dbc_imports.progress_dialog.isVisible()
            ),
            timeout=1000,
        )
        assert sheet._input_panel._file_list.loaded_disk_paths() == ()
        release.set()
        qtbot.waitUntil(lambda: not sheet._dbc_imports.busy)
        disk_paths = (canonical_source_path(path),)
        qtbot.waitUntil(lambda: sheet._input_panel._file_list.loaded_disk_paths() == disk_paths)
        assert calls == ['scan_can_log', 'probe_can_summary']
        assert sheet._source_context['can_sources'][disk_paths[0]].binding.paths == (dbc,)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not sheet._dbc_imports.busy)


@pytest.mark.parametrize('operation', ['cancel', 'close', 'reject'])
def test_batch_dbc_cancel_or_close_does_not_publish(qtbot, tmp_path, monkeypatch, operation):
    from threading import Event
    from PyQt5.QtWidgets import QPushButton
    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    sheet = BatchSheet(window, files={})
    qtbot.addWidget(sheet)
    sheet.show()
    path = tmp_path / 'slow.blf'
    path.write_bytes(b'BLF')
    entered, release = Event(), Event()
    terminals = []

    def broker(method, path, *, cancel_check, **kwargs):
        entered.set()
        assert release.wait(3)
        assert cancel_check()
        return []

    sheet._dbc_imports.broker = broker
    sheet._dbc_imports.finished.connect(lambda *args: terminals.append(args))
    try:
        sheet._add_disk_paths_with_blf_context([str(path)])
        qtbot.waitUntil(entered.is_set)
        if operation == 'cancel':
            dialog = sheet._dbc_imports.progress_dialog
            qtbot.waitUntil(
                lambda: dialog is not None and dialog.isVisible(),
                timeout=1000,
            )
            button = dialog.findChild(QPushButton)
            assert button.isVisible()
            qtbot.mouseClick(button, Qt.LeftButton)
        else:
            getattr(sheet, operation)()
        release.set()
        qtbot.waitUntil(lambda: not sheet._dbc_imports.busy)
        assert len(terminals) == 1
        assert terminals[0][1] == 'cancelled'
        assert sheet._input_panel._file_list.loaded_disk_paths() == ()
        assert 'dbc_paths' not in sheet._source_context
    finally:
        release.set()
        qtbot.waitUntil(lambda: not sheet._dbc_imports.busy)


@pytest.mark.parametrize('prior_action', ['none', 'cancel', 'close', 'reject'])
def test_main_close_waits_for_sheet_dbc_drain_after_dirty_guard(qtbot, tmp_path, monkeypatch, prior_action):
    from threading import Event
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_batch()
    sheet = window._batch_sheet
    qtbot.addWidget(sheet)
    owner = sheet._dbc_imports
    entered, release = Event(), Event()
    prompts, terminals = [], []
    path = tmp_path / 'closing.blf'
    path.write_bytes(b'BLF')

    def broker(method, path, *, cancel_check, **kwargs):
        entered.set()
        assert release.wait(5)
        assert cancel_check()
        return []

    def discard():
        prompts.append('dirty_guard')
        assert not window._imports.closing
        return 'discard'

    owner.broker = broker
    owner.finished.connect(lambda *args: terminals.append(args))
    window._project_dirty.mark_user_mutation()
    monkeypatch.setattr(window, '_prompt_unsaved_project', discard)
    sheet._add_disk_paths_with_blf_context([str(path)])
    try:
        qtbot.waitUntil(entered.is_set)
        if prior_action == 'cancel':
            owner.cancel()
        elif prior_action != 'none':
            getattr(sheet, prior_action)()
        assert window.close() is False
        assert prompts == ['dirty_guard']
        assert window.isVisible()
        assert owner.busy
        assert not window._project_dirty.close_teardown_started
        release.set()
        qtbot.waitUntil(lambda: not window.isVisible())
        assert prompts == ['dirty_guard']
        assert not owner.busy
        assert len(terminals) == 1 and terminals[0][1] == 'cancelled'
        assert window._project_dirty.close_teardown_started
        assert not sheet._input_panel._file_list.loaded_disk_paths()
    finally:
        owner.cancel()
        release.set()
        qtbot.waitUntil(lambda: not owner.busy)


@pytest.mark.parametrize('operation', ['close', 'reject'])
def test_sheet_only_close_waits_for_dbc_then_can_reopen(qtbot, tmp_path, operation):
    from threading import Event
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_batch()
    sheet = window._batch_sheet
    qtbot.addWidget(sheet)
    entered, release = Event(), Event()
    path = tmp_path / 'closing.blf'
    path.write_bytes(b'BLF')

    def broker(*args, cancel_check, **kwargs):
        entered.set()
        assert release.wait(5)
        assert cancel_check()
        return []

    sheet._dbc_imports.broker = broker
    sheet._add_disk_paths_with_blf_context([str(path)])
    try:
        qtbot.waitUntil(entered.is_set)
        getattr(sheet, operation)()
        assert sheet.isVisible()
        assert sheet._dbc_imports.busy
        release.set()
        qtbot.waitUntil(lambda: not sheet.isVisible())
        assert not sheet._dbc_imports.busy
        assert window.isVisible()
        window.open_batch()
        reopened = window._batch_sheet
        qtbot.addWidget(reopened)
        assert reopened.isVisible()
        assert not reopened._dbc_imports.closing
    finally:
        sheet._dbc_imports.cancel()
        release.set()
        qtbot.waitUntil(lambda: not sheet._dbc_imports.busy)


def test_dirty_guard_cancel_does_not_cancel_sheet_dbc(qtbot, tmp_path, monkeypatch):
    from threading import Event
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_batch()
    sheet = window._batch_sheet
    qtbot.addWidget(sheet)
    entered, release = Event(), Event()
    path = tmp_path / 'closing.blf'
    path.write_bytes(b'BLF')

    def broker(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return []

    sheet._dbc_imports.broker = broker
    window._project_dirty.mark_user_mutation()
    monkeypatch.setattr(window, '_prompt_unsaved_project', lambda: 'cancel')
    sheet._add_disk_paths_with_blf_context([str(path)])
    try:
        qtbot.waitUntil(entered.is_set)
        assert window.close() is False
        assert not sheet._dbc_imports._active.cancel_event.is_set()
        assert not window._imports.closing
        assert not window._project_dirty.close_teardown_started
        assert window.isVisible()
    finally:
        sheet._dbc_imports.cancel()
        release.set()
        qtbot.waitUntil(lambda: not sheet._dbc_imports.busy)
        monkeypatch.setattr(window, '_prompt_unsaved_project', lambda: 'discard')
