"""User-visible import diagnostics stay available after the transient toast."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, Qt

from mf4_analyzer.ui.main_window._project_io_mixin import ProjectIOMixin
from tests._helpers.import_notice import capture_notices, notice_text


def _metadata(*, record=5, state="partial"):
    return {
        "source_kind": "wwt",
        "source_filename": "sample.wwt",
        "skipped_channels": [{"name": "Signal", "reason": "missing-time"}],
        "import_diagnostics": {
            "schema": 1, "state": state, "source_kind": "wwt",
            "counts": {"imported_channels": 1, "skipped_channels": 1},
            "issues": [{
                "code": "missing_time", "message": "Signal 缺少时间轴，已跳过",
                "severity": state, "action": "skipped", "record_index": record,
                "channel": "Signal",
            }],
        },
    }


def test_structured_notice_dedupes_groups_and_legacy_skips():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    meta = _metadata()
    notice = summarize_import_notice([meta, meta])
    assert notice.tone == "warn" and notice.title == "部分导入"
    assert [group.heading for group in notice.groups] == ["Signal 缺少时间轴，已跳过"]


def test_restore_suppresses_the_notice_without_removing_metadata():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    calls = []
    host = SimpleNamespace(
        toast=lambda text, level: calls.append((text, level)),
        _restoring_project=True,
    )
    meta = _metadata()
    ProjectIOMixin._show_import_notice(host, ["f1"], summarize_import_notice([meta]))
    assert calls == []
    assert meta["import_diagnostics"]["state"] == "partial"


def test_structured_notice_preserves_uncovered_legacy_facts():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    meta = _metadata()
    meta["skipped_channels"].append({"name": "Label", "reason": "non-numeric"})
    meta["warnings"] = ["另外一项原始警告"]
    notice = summarize_import_notice([meta])
    text = notice_text(notice)
    assert sum("缺少时间轴" in group.heading for group in notice.groups) == 1
    assert ("legacy:skipped_channels", ("Label",)) in [
        (group.code, group.examples) for group in notice.groups]
    assert any(group.heading == "另外一项原始警告" for group in notice.groups)
    assert "non-numeric" not in text


def test_file_card_details_survive_toast_and_follow_row_lifetime(qapp, qtbot):
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.ui.file_navigator import _FileRow
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    frame = pd.DataFrame({"Time": [0., 1.], "Signal": [1., 2.]})
    fd = FileData("/tmp/sample.wwt", frame, list(frame), {}, source_metadata=_metadata())
    row = _FileRow("f1", fd)
    qtbot.addWidget(row)
    row.resize(288, row.sizeHint().height())
    row.show()
    qtbot.mouseClick(row._btn_import_details, Qt.LeftButton)
    dialog = row.findChild(ImportDiagnosticsDialog)
    assert dialog is not None and dialog.isVisible()
    text = dialog.plain_text()
    assert "部分导入" in text and "缺少时间轴" in text
    assert "f1" in text and "记录" in text
    qtbot.mouseClick(row._btn_import_details, Qt.LeftButton)
    assert len(row.findChildren(ImportDiagnosticsDialog)) == 1
    row.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert sip.isdeleted(dialog)


def test_details_distinguish_unknown_and_physical_record_identity(qapp, qtbot):
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    dialog = ImportDiagnosticsDialog([
        ("f1", "同名来源", _metadata(record=5)),
        ("f2", "同名来源", _metadata(record=6)),
        ("f3", "旧来源", {}),
    ])
    qtbot.addWidget(dialog)
    text = dialog.plain_text()
    assert "f1" in text and "f2" in text and "f3" in text
    assert "记录 6" in text and "记录 7" in text
    assert "未记录" in text
    assert text.count("Signal 缺少时间轴，已跳过") == 2


def test_details_show_source_rows_and_legacy_skips(qapp, qtbot):
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    metadata = _metadata()
    payload = metadata["import_diagnostics"]
    payload["counts"].update(count_scope="file", sample_count=128)
    payload["issues"][0]["source_rows"] = [4, 9]
    dialog = ImportDiagnosticsDialog([
        ("f1", "table.csv", metadata),
        ("f2", "old.mat", {"skipped_vars": ["notes"]}),
    ])
    qtbot.addWidget(dialog)
    text = dialog.plain_text()
    assert "原始行 4, 9" in text
    assert "采样点数：128" in text and "计数范围：整个文件" in text
    assert "变量未导入：notes" in text


def test_csv_gui_consumes_attrs_and_does_not_announce_partial_success(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.io.loader import DataLoader

    frame = pd.DataFrame({"Time": np.arange(4.) * .01, "Signal": [1., np.nan, 2., 3.]})
    metadata = _metadata()
    metadata["source_kind"] = "csv"
    frame.attrs["source_metadata"] = metadata
    monkeypatch.setattr(DataLoader, "load_csv", lambda _path: (frame, list(frame), {}))
    mw = MainWindow()
    qtbot.addWidget(mw)
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info": calls.append((text, level)))
    notices = capture_notices(monkeypatch, mw)
    mw._load_one("/tmp/sample.csv")
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert fd.source_metadata["import_diagnostics"]["state"] == "partial"
    assert [notice.title for notice in notices] == ["部分导入"]
    # One notice replaces the old run of warning toasts; no success either.
    assert calls == []
    assert mw.statusBar.currentMessage().startswith("部分导入：")
    row = next(iter(mw.navigator._rows.values()))
    assert row.import_badge().property("importState") == "warn"


@pytest.mark.parametrize("accept", [False, True])
@pytest.mark.parametrize("empty_reference", ["x", "y"])
def test_real_wwt_empty_axis_keeps_good_curves_and_warns_once(
    qapp, qtbot, tmp_path, monkeypatch, accept, empty_reference,
):
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt

    n = wwt.CHANNEL_N
    path = wwt.write_wwt_file(tmp_path / "empty.wwt", (
        wwt.WwtRecordSpec("Zeit", "Time", "s", n=n, dt=.001),
        wwt.WwtRecordSpec("Real", "Good", "N", values=np.arange(n)),
        wwt.WwtRecordSpec("Zeit", "Empty", "s", n=0, dt=.001),
        wwt.WwtRecordSpec("Zeit", "Time", "s", n=n, dt=.001),
        wwt.WwtRecordSpec("Real", "Other", "N", values=np.arange(n)),
    ), (
        wwt.WwtWindowSpec(
            wwt.RECT_WIN_A, wwt.WwtCurveSpec(0, "Time", 0., .127),
            (wwt.WwtCurveSpec(1, "Good", 0., 127., x_record_index=0,
                              visible=True, selected=True),
             wwt.WwtCurveSpec(4 if empty_reference == "x" else 2, "Bad", 0., 127.,
                              x_record_index=2 if empty_reference == "x" else 0,
                              visible=True, selected=True)),
        ),
    ))
    mw = MainWindow()
    qtbot.addWidget(mw)
    calls, errors = [], []
    monkeypatch.setattr(mw, "toast", lambda text, level="info": calls.append((text, level)))
    notices = capture_notices(monkeypatch, mw)
    monkeypatch.setattr(mw._wwt_import, "_ask_layout", lambda *args, **kwargs: accept)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args))
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    assert not errors
    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert "Good" in fd.channels and len(fd.data) == n
    assert not [text for text, level in calls if "空时间轴" in text]
    assert len(notices) == 1
    assert [(g.code, g.total) for g in notices[0].groups] == [("empty_time_record", 1)]
    assert fd.source_metadata["import_diagnostics"]["state"] == "warning"
    if accept:
        assert any(channel == "Good" for view in mw.view_manager.views for _, channel in view.checked)


def test_saved_explicit_sampling_rate_reaches_untimed_csv_loader(qapp, qtbot, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    path = tmp_path / "untimed.csv"
    path.write_text("Signal\n1\n2\n3\n")
    mw = MainWindow()
    qtbot.addWidget(mw)
    frame = pd.DataFrame({"Signal": [1., 2., 3.]})
    fd = mw._register_file_data(str(path), frame, ["Signal"], {}, fs=500.)
    fd.rebuild_time_axis(500., reason="manual")
    project = tmp_path / "manual.tlproj"
    assert mw.save_project(project)
    mw.open_project(project)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1
    loaded = next(iter(mw.files.values()))
    assert loaded._time_source == "manual"
    np.testing.assert_allclose(loaded.time_array, [0., .002, .004])


def test_multi_file_partial_import_has_no_unconditional_success(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    paths = []
    for name, values in (("good", "1\n2\n3"), ("partial", "1\nbroken\n3")):
        path = tmp_path / f"{name}.csv"
        rows = values.splitlines()
        path.write_text("Time,Signal\n" + "\n".join(f"{i * .01},{v}" for i, v in enumerate(rows)))
        paths.append(str(path))
    mw = MainWindow()
    qtbot.addWidget(mw)
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info": calls.append((text, level)))
    mw._open_data_paths(paths)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 2
    assert not any("已加载 2 个文件" in text and level == "success" for text, level in calls)
    assert any("1 个文件" in text and level == "warning" for text, level in calls)


def test_project_reopen_recomputes_diagnostics_and_keeps_details(qapp, qtbot, tmp_path, monkeypatch):
    import json
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    path = tmp_path / "data.csv"
    path.write_text("Time,Signal\n0,1\n.01,2\n.02,3\n.03,4\n")
    project = tmp_path / "data.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.save_project(project)
    assert "import_diagnostics" not in json.dumps(json.loads(project.read_text()))
    path.write_text("Time,Signal\n0,1\n.01,broken\n.02,3\n.03,4\n")
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info": calls.append((text, level)))
    mw.open_project(project)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert fd.source_metadata["import_diagnostics"]["state"] == "partial"
    row = next(iter(mw.navigator._rows.values()))
    # Restore pops no card, but the badge still shows what the reload found.
    assert row.import_badge().property("importState") == "warn"
    assert not mw._import_notice.isVisibleTo(mw)
    row._show_import_details()
    dialog = row.findChild(ImportDiagnosticsDialog)
    assert "部分导入" in dialog.plain_text()
    assert not any("缺口" in text and level == "warning" for text, level in calls)


def test_resource_dialog_copies_exact_bytes_and_keeps_shared_axis_out_of_the_body(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from PyQt5.QtWidgets import QApplication, QMessageBox
    from mf4_analyzer.io.import_limits import resource_technical_detail, resource_user_text
    from mf4_analyzer.io.import_process import ImportProcessError
    from mf4_analyzer.io.import_limits import parse_resource_envelope
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    label = "MDF shared-axis conversion/alignment/frame"
    requested = 638_976_000
    exc = ImportProcessError(
        "resource_limit",
        "导入资源超过预算",
        stage="admission",
        detail="worker detail",
        resource=parse_resource_envelope({
            "schema": 1,
            "resource_kind": "memory_estimate",
            "unit": "bytes",
            "requested": requested,
            "limit": 498_988_944,
            "phase": "admission",
            "estimate_basis": "test",
            "label": label,
            "components": [{"name": label, "amount": requested, "unit": "bytes"}],
        }),
        request_id="req-copy-1",
    )
    path = tmp_path / "copy.csv"
    path.write_text("Time,sig\n0,1\n.1,2\n")
    copied = {}

    def drive(self):
        copied["body"] = self._text_label.text()
        copied["detail_hidden"] = self._detailed_label.isHidden()
        self.button("toggle_details").click()
        self._resource_controller.copy_button.click()
        copied["clip"] = QApplication.clipboard().text()
        copied["detail"] = self._detailed_label.text()
        self.button("close").click()
        return 0

    monkeypatch.setattr(AppMessageDialog, "exec_", drive)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: None)
    mw = MainWindow()
    qtbot.addWidget(mw)

    def broker(method, file_path, **kwargs):
        raise exc

    mw._imports.broker = broker
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert copied["body"] == resource_user_text(exc)
    assert label not in copied["body"]
    assert "638,976,000" not in copied["body"]
    assert copied["detail_hidden"] is True
    assert copied["detail"] == resource_technical_detail(
        exc, stage=exc.stage, detail=exc.detail, request_id=exc.request_id,
    )
    assert "638,976,000" in copied["clip"] and "498,988,944" in copied["clip"]
    assert label in copied["clip"]
    assert not mw.files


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


# --- file-card badge and grouped details (import-feedback-notice plan, Task 2)

def _row_for(qtbot, *metadatas, label_suffix=""):
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.ui.file_navigator import _FileRow

    frame = pd.DataFrame({"Time": [0., 1.], "Signal": [1., 2.]})
    fds = [FileData("/tmp/card.mf4", frame, list(frame), {}, source_metadata=m)
           for m in metadatas]
    row = _FileRow("f0", fds[0])
    qtbot.addWidget(row)
    for index, fd in enumerate(fds[1:], 1):
        row.add_fid(f"f{index}", fd)
    row.resize(288, row.sizeHint().height())
    row.show()
    return row


def _structured(*issues, path="/tmp/card.mf4"):
    from mf4_analyzer.io.import_diagnostics import set_import_diagnostics

    metadata = {"source_path": path}
    set_import_diagnostics(metadata, list(issues))
    return metadata


def _skip(i, code="single_sample"):
    from mf4_analyzer.io.import_diagnostics import make_import_issue

    return make_import_issue(code, f"通道 G.C{i} 仅有单点，已跳过", severity="partial",
                             action="skipped", group="G", channel=f"C{i}",
                             group_index=0, channel_index=i)


def _unit_converted():
    from mf4_analyzer.io.import_diagnostics import make_import_issue

    return make_import_issue("time_unit_converted", "换算", channel="t",
                             action="unit_converted", original_unit="ms")


@pytest.mark.parametrize("metadata, state, tip", [
    (lambda: _structured(_skip(0)), "warn", "导入提示：单点通道 · 1 个"),
    (lambda: _structured(_unit_converted()), "info", "导入说明：时间单位已换算 · 1 列"),
    (lambda: _structured(), "none", "导入详情"),
    (lambda: {}, "none", "导入诊断未记录"),
])
def test_import_badge_reflects_card_state(qapp, qtbot, metadata, state, tip):
    row = _row_for(qtbot, metadata())
    badge = row.import_badge()
    assert badge.property("importState") == state
    assert tip in badge.toolTip()
    assert tip.split("\n")[0] in badge.accessibleName()


def test_import_badge_counts_split_sources_once_and_follows_membership(qapp, qtbot):
    shared = _structured(_skip(0), _skip(1))
    row = _row_for(qtbot, shared, dict(shared))
    assert row.import_notice().groups[0].total == 2
    clean = _structured(path="/tmp/other.mf4")
    row = _row_for(qtbot, clean)
    assert row.import_badge().property("importState") == "none"
    from mf4_analyzer.io.file_data import FileData
    frame = pd.DataFrame({"Time": [0.], "S": [1.]})
    row.add_fid("f9", FileData("/tmp/other.mf4", frame, list(frame), {},
                               source_metadata=_structured(_skip(3), path="/tmp/other.mf4")))
    assert row.import_badge().property("importState") == "warn"
    row.remove_fid("f9")
    assert row.import_badge().property("importState") == "none"


def test_badge_flash_is_temporary(qapp, qtbot):
    row = _row_for(qtbot, _structured(_skip(0)))
    row.flash_import_badge()
    assert row.import_badge().property("flash") is True
    qtbot.waitUntil(lambda: row.import_badge().property("flash") is False, timeout=2000)


def test_grouped_details_show_counted_kinds_and_copy_the_plain_record(qapp, qtbot):
    from mf4_analyzer.io.import_diagnostics import NOTICE_EXAMPLE_LIMIT
    from mf4_analyzer.ui.widgets.import_diagnostics import (
        ImportDiagnosticsDialog, _ExampleDisclosure, import_details_text,
    )

    metadata = _structured(*(_skip(i) for i in range(12)), _skip(0, "no_time_overlap"))
    sources = [("f1", "card.mf4", metadata)]
    dialog = ImportDiagnosticsDialog(sources)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.group_headings() == ["单点通道 · 12 个", "与时间轴无重叠的通道 · 1 个"]
    disclosure = dialog.findChildren(_ExampleDisclosure)[0]
    assert not disclosure.body.isVisible()
    disclosure.toggle.click()
    assert disclosure.body.isVisible()
    lines = disclosure.body.text().splitlines()
    assert lines[:NOTICE_EXAMPLE_LIMIT] == [f"G.C{i}" for i in range(NOTICE_EXAMPLE_LIMIT)]
    assert "共 12 项" in lines[-1]
    assert dialog.plain_text() == import_details_text(sources)
    dialog._copy.click()
    from PyQt5.QtWidgets import QApplication
    assert QApplication.clipboard().text() == import_details_text(sources)


def test_details_say_unknown_is_not_verified_clean(qapp, qtbot):
    from PyQt5.QtWidgets import QLabel
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    dialog = ImportDiagnosticsDialog([("f1", "old.csv", {})])
    qtbot.addWidget(dialog)
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("不代表已确认无异常" in text for text in texts)
    assert dialog.group_headings() == []


def test_closing_details_returns_focus_to_the_badge(qapp, qtbot):
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog

    row = _row_for(qtbot, _structured(_skip(0)))
    row.activateWindow()
    qtbot.mouseClick(row.import_badge(), Qt.LeftButton)
    dialog = row.findChild(ImportDiagnosticsDialog)
    dialog.reject()
    assert row.import_badge().hasFocus() or row.focusWidget() is row.import_badge()


# --- import flow wiring (import-feedback-notice plan, Task 4)

def _csv_with_metadata(monkeypatch, metadata):
    from mf4_analyzer.io.loader import DataLoader

    frame = pd.DataFrame({"Time": np.arange(4.) * .01, "Signal": [1., 2., 3., 4.]})
    frame.attrs["source_metadata"] = metadata
    monkeypatch.setattr(DataLoader, "load_csv", lambda _path: (frame, list(frame), {}))


def test_single_file_warning_shows_one_card_beside_its_badge(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    path = tmp_path / "partial.csv"
    path.write_text("Time,Signal\n0,1\n.01,broken\n.02,3\n.03,4\n")
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1280, 800)
    mw.show()
    qtbot.waitExposed(mw)
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info", **kw: calls.append((text, level)))
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    card = mw._import_notice
    assert card.isVisible() and card.notice().title == "部分导入"
    assert calls == []
    row = next(iter(mw.navigator._rows.values()))
    assert card.badge() is row.import_badge()
    nav = mw.navigator
    from PyQt5.QtCore import QPoint, QRect
    rail = QRect(nav.mapTo(mw, QPoint(0, 0)), nav.size())
    assert mw.rect().contains(card.geometry())
    assert not card.geometry().intersects(rail)
    # 「查看详情」 opens the card's own dialog and dismisses the notice.
    from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog
    qtbot.mouseClick(card._btn_details, Qt.LeftButton)
    assert not card.isVisible()
    assert row.findChild(ImportDiagnosticsDialog) is not None


def test_info_only_import_tints_badge_and_keeps_the_success_toast(qapp, qtbot, monkeypatch):
    from mf4_analyzer.io.import_diagnostics import make_import_issue, set_import_diagnostics
    from mf4_analyzer.ui.main_window import MainWindow

    metadata = {"source_kind": "csv", "source_filename": "ms.csv"}
    set_import_diagnostics(metadata, [make_import_issue(
        "time_unit_converted", "时间列 Time 已从 ms 转换为秒", action="unit_converted",
        channel="Time", original_unit="ms", output_unit="s", scale=.001)])
    _csv_with_metadata(monkeypatch, metadata)
    mw = MainWindow()
    qtbot.addWidget(mw)
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info", **kw: calls.append((text, level)))
    notices = capture_notices(monkeypatch, mw)
    mw._load_one("/tmp/ms.csv")
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert notices == []
    assert [level for _text, level in calls] == ["success"]
    assert mw.statusBar.currentMessage() == "导入说明：时间单位已换算 · 1 列"
    row = next(iter(mw.navigator._rows.values()))
    assert row.import_badge().property("importState") == "info"


def test_multi_file_open_summarises_and_flashes_badges_without_a_card(
        qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    paths = []
    for name, values in (("good", "1\n2\n3"), ("partial", "1\nbroken\n3"),
                         ("partial2", "broken\n2\n3")):
        path = tmp_path / f"{name}.csv"
        rows = values.splitlines()
        path.write_text("Time,Signal\n" + "\n".join(f"{i * .01},{v}" for i, v in enumerate(rows)))
        paths.append(str(path))
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._import_notice.set_reduced_motion(False)
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info", **kw: calls.append((text, level)))
    notices = capture_notices(monkeypatch, mw)
    flashed = []
    original = mw.navigator.flash_import_badges
    monkeypatch.setattr(mw.navigator, "flash_import_badges",
                        lambda fids: flashed.append(list(fids)) or original(fids))
    mw._open_data_paths(paths)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 3
    assert notices == []
    assert calls == [("已打开 3 个文件，2 个文件有导入提示；可在文件卡片查看详情", "warning")]
    assert len(flashed) == 1 and len(flashed[0]) == 2
    flashed_names = {mw.files[fid].filename for fid in flashed[0]}
    assert flashed_names == {"partial.csv", "partial2.csv"}


def test_multi_file_flash_respects_reduced_motion(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._import_notice.set_reduced_motion(True)
    monkeypatch.setattr(mw.navigator, "flash_import_badges",
                        lambda fids: pytest.fail("flashed under reduced motion"))
    assert mw._flash_import_badges(["f1"]) == 0


def test_modal_channel_editor_gets_a_plain_toast_instead_of_the_card(qapp, qtbot, monkeypatch):
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice
    from mf4_analyzer.ui.main_window import MainWindow

    mw = MainWindow()
    qtbot.addWidget(mw)
    calls = []
    monkeypatch.setattr(mw, "toast", lambda text, level="info", **kw: calls.append((text, level)))
    notices = capture_notices(monkeypatch, mw)
    monkeypatch.setattr(mw, "_channel_editor_toast_host", lambda: object())
    notice = summarize_import_notice([_metadata()])
    mw._show_import_notice(["f1"], notice)
    assert notices == []
    assert calls == [(notice.status_line, "warning")]
