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
from tests.test_asc_can_loader import _write_early_unsupported_asc


from tests._helpers.dbc_choice import stub_dbc_dialog  # noqa: E402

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
    asc = write_sample_asc(tmp_path / "b.asc", n=3)

    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(mw, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(mw, "_prompt_blf_dbc", lambda path: [str(dbc)])
    mw._open_data_paths([str(blf), str(asc)])
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 2
    kinds = {fd.source_metadata["source_kind"] for fd in mw.files.values()}
    assert kinds == {"blf", "canoe_asc"}


def test_project_roundtrip_restores_canoe_asc_dbc_without_picker(qtbot,
    qapp, tmp_path, monkeypatch,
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
    asc = write_sample_asc(tmp_path / "log.asc", n=5)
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


def test_ui_fallback_reason_is_visible_when_opening_canoe_asc(qtbot,
    qapp, tmp_path, monkeypatch,
):
    """P1-2: the ASC fallback reason must reach a real, user-visible UI
    element — not just ``logger.warning`` (the previous version of this
    test only asserted on ``caplog``, which a user never sees) and not
    ``statusBar.showMessage`` (review P1-5: that surface is logic-only and
    paints nothing). It lands on the import notice card beside the file
    rail (2026-12-12 notice plan), which also keeps it behind the badge.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    asc = _write_early_unsupported_asc(tmp_path / "fallback.asc")

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(asc))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 1
    card = mw._import_notice
    assert card.isVisibleTo(mw)
    shown = card._summary.text() + card._summary.toolTip()
    assert "兼容解析重试" in shown or any(
        "兼容解析重试" in group.heading for group in card.notice().groups)
    row = next(iter(mw.navigator._rows.values()))
    assert "兼容解析重试" in row.import_badge().toolTip()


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
