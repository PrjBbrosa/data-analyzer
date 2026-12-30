"""CANoe ASC UI dispatch — same DBC chain as BLF, distinct source_kind."""
from __future__ import annotations

import pytest

pytest.importorskip("can", reason="python-can not installed (win32-gated)")
pytest.importorskip("cantools", reason="cantools not installed")

from tests._helpers.blf_factory import (
    write_sample_asc,
    write_sample_blf,
    write_two_message_dbc,
)
from tests._helpers.asc import write_truncated_asc
from tests._helpers.dbc_choice import stub_dbc_dialog


def _id_first_asc(path):
    path.write_text(
        "base hex timestamps absolute\n"
        "1.000000 CANFD 1 123 Rx 1 0 d 8 8 10 00 00 00 00 00 00 00\n"
        "1.010000 CANFD 1 123 Tx 0 0 d 8 8 20 00 00 00 00 00 00 00\n"
        "1.020000 1 100 Rx d 8 d0 07 00 00 00 00 00 00\n",
        encoding="ascii",
    )
    return path


def test_load_one_routes_canoe_asc_with_dbc(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    asc = write_sample_asc(tmp_path / "log.asc", n=5)

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(asc))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert "EngineSpeed" in fd.channels
    assert fd.source_metadata["source_kind"] == "canoe_asc"
    assert fd.source_metadata["dbc_paths"]


def test_load_one_cancelled_dbc_leaves_canoe_asc_unopened(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    asc = write_sample_asc(tmp_path / "log.asc", n=3)
    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, None)
    mw._load_one(str(asc))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 0


def test_tabular_asc_does_not_enter_can_log_dbc_path(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    table = tmp_path / "table.asc"
    table.write_text("Time\tSpeed\n0.0\t10\n0.1\t11\n", encoding="utf-8")

    mw = MainWindow()
    qtbot.addWidget(mw)
    called = []

    def fail_resolve(*args, **kwargs):
        called.append(True)
        raise AssertionError("tabular .asc must not enter BLF/DBC resolve")

    # The CAN-log chain starts with the scan; a tabular .asc never reaches it.
    monkeypatch.setattr(mw, "_scan_can_log_steps", fail_resolve)
    monkeypatch.setattr(mw, "_import_dbc_choice_steps", fail_resolve)
    mw._load_one(str(table))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert called == []
    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert fd.source_metadata.get("source_kind") == "ascii"


def test_open_data_paths_mixed_blf_and_canoe_asc_batch(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "a.blf", n=3)
    asc = _id_first_asc(tmp_path / "b.asc")

    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(mw, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(mw, "_prompt_blf_dbc", lambda path: [str(dbc)])
    mw._open_data_paths([str(blf), str(asc)])
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 2
    kinds = {fd.source_metadata["source_kind"] for fd in mw.files.values()}
    assert kinds == {"blf", "canoe_asc"}


@pytest.mark.parametrize("writer", [write_sample_asc, _id_first_asc])
def test_project_roundtrip_restores_canoe_asc_dbc_without_picker(
    qtbot, qapp, tmp_path, monkeypatch, writer,
):
    from PyQt5.QtCore import QSettings
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui import project_io as pio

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
    asc = writer(tmp_path / "log.asc")
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(asc))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.save_project(proj)

    doc = pio.load_project_from_json(proj)
    assert doc.files[0].dbc_refs

    settings.clear()
    settings.sync()

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    # No answers: the project's DBC binding must load without the dialog.
    stub_dbc_dialog(monkeypatch, mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    assert len(mw2.files) == 1
    fd = next(iter(mw2.files.values()))
    assert "EngineSpeed" in fd.channels
    assert fd.source_metadata["source_kind"] == "canoe_asc"
    assert fd.source_metadata["dbc_paths"] == [str(dbc.resolve())]


@pytest.mark.parametrize("warning", ["文件尾", "相对时间", "同一 DBC 合并解码"])
def test_asc_warnings_reach_the_notice_and_file_badge(
    qtbot, tmp_path, monkeypatch, warning,
):
    """A log entry or a hidden status bar alone cannot warn the user."""
    from mf4_analyzer.ui.main_window import MainWindow

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    asc = tmp_path / "log.asc"
    if warning == "文件尾":
        write_truncated_asc(asc)
    elif warning == "相对时间":
        write_sample_asc(asc, n=3)
        asc.write_text(asc.read_text().replace("absolute", "relative"), encoding="ascii")
    else:
        _id_first_asc(asc)
        asc.write_text(asc.read_text().replace("CANFD 1 123 Tx", "CANFD 3 123 Tx"),
                       encoding="ascii")

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(asc))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 1
    card = mw._import_notice
    assert card.isVisibleTo(mw)
    shown = card._summary.text() + card._summary.toolTip()
    assert warning in shown or any(warning in group.heading for group in card.notice().groups)
    row = next(iter(mw.navigator._rows.values()))
    assert warning in row.import_badge().toolTip()

    # Batch can add the already decoded FileData without a disk probe.
    from mf4_analyzer.ui.drawers.batch.input_panel import FileListWidget

    files = FileListWidget(files=mw.files)
    qtbot.addWidget(files)
    fid, fd = next(iter(mw.files.items()))
    files.add_loaded_file(fid, str(asc), frozenset(fd.channels))
    assert warning in files.loaded_rows()[0]._item.toolTip()
    assert "can_warnings" not in fd.source_metadata


def test_real_asc_import_rejects_bad_row_but_keeps_other_batch_files(
    qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.io.source_adapters import SourceUnavailableError, canonical_source_path
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator

    # Use the real broker for both surfaces, including transport of the line number.
    monkeypatch.setattr(import_coordinator, "run_import", import_coordinator._default_broker)
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    good = _id_first_asc(tmp_path / "good.asc")
    bad = tmp_path / "bad.asc"
    bad.write_text(good.read_text() + "1.030000 1 123 Rx d 8 01 02\n", encoding="ascii")
    warned = tmp_path / "warned.asc"
    warned.write_text(
        "base hex timestamps relative\n"
        "1.000000 1 123 Rx d 8 10 00 00 00 00 00 00 00\n"
        "1.010000 3 123 Rx d 8 20 00 00 00 00 00 00 00\n"
        "1.020000 3 123 Rx d 8 01 02", encoding="ascii")
    window = MainWindow()
    qtbot.addWidget(window)
    errors = []
    monkeypatch.setattr(window, "_show_async_import_error", errors.append)
    stub_dbc_dialog(monkeypatch, window, [dbc], [dbc])
    window._load_one(str(bad))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert not window.files
    assert len(errors) == 1 and errors[0].code == "data_error"
    assert "第 5 行" in str(errors[0])

    sheet = BatchSheet(window, files={})
    qtbot.addWidget(sheet)
    sheet.show()
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "individual")
    sheet._add_disk_paths_with_blf_context([str(bad), str(good), str(warned)])
    files = sheet._input_panel._file_list
    qtbot.waitUntil(lambda: not sheet._dbc_imports.busy and not files.has_pending_probe(),
                    timeout=15000)
    assert len(errors) == 2 and errors[1].code == "data_error"
    assert "第 5 行" in str(errors[1])
    assert set(files.loaded_disk_paths()) == {canonical_source_path(good), canonical_source_path(warned)}
    assert sheet._last_toast_kind == "warning"
    assert "悬停文件行" in sheet._last_toast_text and "跳过 1 个文件" in sheet._last_toast_text
    assert sheet._own_toast.isVisible()
    assert sheet.rect().contains(sheet._own_toast.geometry())
    tips = {row.path: row._item.toolTip() for row in files.loaded_rows()}
    for risk in ("文件尾", "相对时间", "同一 DBC 合并解码"):
        assert risk in tips[canonical_source_path(warned)]
        assert risk not in tips[canonical_source_path(good)]

    good.write_text(good.read_text() + "// changed\n", encoding="ascii")
    with pytest.raises(SourceUnavailableError, match="CAN 日志已变化"):
        files._source_registry.probe_sources(good, context=sheet._source_context)


def test_interactive_canoe_asc_recovers_scan_budget_before_confirming_attempt(
    qtbot, tmp_path, monkeypatch,
):
    import sys

    from mf4_analyzer.io import import_limits, import_process
    from mf4_analyzer.ui.main_window import MainWindow, import_coordinator
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog
    from tests.test_asc_can_loader import _classic_line, _write_asc

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    path = _write_asc(tmp_path / "large.asc", (_classic_line(i / 1_000) for i in range(100_000)))
    ordinary = import_limits.ImportLimits(max_memory_bytes=2560 * 1024, max_output_bytes=1280 * 1024)
    calibration = import_limits.ImportMemoryCalibration(0, 0, 1 << 20, 2 << 30)
    monkeypatch.setitem(import_limits._IMPORT_MEMORY_CALIBRATIONS,
                        (sys.platform, bool(getattr(sys, "frozen", False)), "canoe_asc"), calibration)
    monkeypatch.setattr(import_limits, "default_limits", lambda: ordinary)
    monkeypatch.setattr(import_process, "_available_memory_bytes", lambda: 3 << 30)
    monkeypatch.setattr(import_process, "_attempt_monitor_ready", lambda: True)
    served = import_coordinator.run_import
    calls, dialogs = [], []

    def broker(method, path, *, kwargs, limits=None, import_attempt=None, expected_snapshot=None,
               attempt_validate=None, attempt_transform=None, **options):
        calls.append((method, kwargs.get("stats_only", False), import_attempt is not None))
        if import_attempt is not None:
            assert tuple(import_process.source_snapshot(path)) == expected_snapshot
            attempt_validate()
            limits = import_attempt.limits
        try:
            with import_limits.budget_context(limits or ordinary):
                value = served(method, path, kwargs=kwargs, **options)
        except import_limits.ImportResourceError as exc:
            raise import_process.ImportProcessError(
                "resource_limit", str(exc), resource=import_limits.parse_resource_envelope(exc.to_envelope()),
            ) from exc
        if import_attempt is not None:
            value = attempt_transform(value)
            attempt_validate()
        return value

    def confirm(dialog):
        dialogs.append(dialog._text_label.text() + dialog._informative_label.text())
        dialog.button("attempt_once").click()
        return 0

    monkeypatch.setattr(import_coordinator, "run_import", broker)
    monkeypatch.setattr(AppMessageDialog, "exec_", confirm)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, [dbc])
    window._open_data_paths([str(path)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert calls == [("scan_can_log", False, False), ("scan_can_log", True, False),
                     ("load_can_log", False, True)]
    assert len(dialogs) == 1 and "内存不足时会停止导入" in dialogs[0]
    assert len(window.files) == 1 and next(iter(window.files.values())).time_array.size == 100_000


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


def test_asc_details_show_counts_without_spurious_alert(qtbot, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QLabel
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    asc = _id_first_asc(tmp_path / "log.asc")
    with asc.open("a", encoding="ascii") as f:
        f.write("1.030000 L28 10 TransmErr\n")
    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(asc))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    row = next(iter(mw.navigator._rows.values()))
    assert row.import_notice().tone == "none"
    row.show_import_details()
    dialog = row.findChild(ImportDiagnosticsDialog)
    qtbot.waitUntil(dialog.isVisible)
    shown = " ".join(label.text() for label in dialog.findChildren(QLabel))
    for label in ("普通 CAN 1", "ID 前置 2", "LIN 1", "读入 3 帧"):
        assert label in shown and label in dialog.plain_text()
    dialog.close()
    project = tmp_path / "counts.tlproj"
    mw.save_project(project)
    assert b"fd_id_first" not in project.read_bytes()


def test_raw_asc_restore_keeps_read_diagnostics(qtbot, tmp_path, monkeypatch):
    import json
    from mf4_analyzer.ui.main_window import MainWindow

    path = _id_first_asc(tmp_path / "raw.asc")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    project = tmp_path / "raw.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, [dbc])
    window._load_one(str(path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert window.save_project(project)
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["files"][0].update(can_decode_mode="raw", dbc_refs=[])
    project.write_text(json.dumps(payload), encoding="utf-8")
    with path.open("a", encoding="ascii") as stream:
        stream.write("1.040000 3 123 Rx d 8 11 22 33 44 55 66 77 88\n1.050000 1 123 Rx d 8 01 02")
    restored = MainWindow()
    qtbot.addWidget(restored)
    stub_dbc_dialog(monkeypatch, restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    meta = next(iter(restored.files.values())).source_metadata
    assert meta["can_decode_mode"] == "raw"
    assert meta["import_diagnostics"]["counts"]["asc_truncated"]
    assert "合并显示原始字节" in " ".join(meta["warnings"])
    assert "文件尾" in next(iter(restored.navigator._rows.values())).import_badge().toolTip()
