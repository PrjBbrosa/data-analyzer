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
    # stub the chained DBC dialog: pick our DBC
    monkeypatch.setattr(
        mw, "_ask_open_blf_dbc_dialog",
        lambda *args, **kwargs: True,
        raising=False,
    )
    monkeypatch.setattr(mw, "_prompt_blf_dbc", lambda path: [str(dbc)])
    mw._load_one(str(blf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert "EngineSpeed" in fd.channels
    assert "Speed" in fd.channels


def test_load_one_cancelled_dbc_selection_leaves_blf_unopened(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    blf = write_raw_blf(tmp_path / "raw.blf")

    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(
        mw, "_ask_open_blf_dbc_dialog",
        lambda *args, **kwargs: True,
        raising=False,
    )
    monkeypatch.setattr(mw, "_prompt_blf_dbc", lambda path: [])
    mw._load_one(str(blf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 0


def test_dbc_picker_title_says_cancel_does_not_open_file(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    import mf4_analyzer.ui.main_window as main_window_package

    captured = {}

    class FakeFileDialog:
        @staticmethod
        def getOpenFileNames(_parent, title, _start, _filter):
            captured["title"] = title
            return [], ""

    monkeypatch.setattr(main_window_package, "QFileDialog", FakeFileDialog)
    window = MainWindow()
    qtbot.addWidget(window)

    assert window._prompt_blf_dbc(tmp_path / "sample.blf") == []
    assert "取消则不打开" in captured["title"]
    assert "原始字节" not in captured["title"]


def test_load_one_reuses_matching_session_dbc_after_confirmation(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    blf1 = write_sample_blf(tmp_path / "log1.blf", n=5)
    blf2 = write_sample_blf(tmp_path / "log2.blf", n=5, t_start=3.0)

    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(
        mw, "_ask_open_blf_dbc_dialog",
        lambda *args, **kwargs: True,
        raising=False,
    )
    monkeypatch.setattr(mw, "_prompt_blf_dbc", lambda path: [str(dbc)])
    mw._load_one(str(blf1))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1

    monkeypatch.setattr(
        mw,
        "_ask_blf_dbc_candidate_action",
        lambda path, candidate: "use",
        raising=False,
    )

    def fail_if_picker_opens(path):
        raise AssertionError("matching remembered DBC should be confirmed, not re-picked")

    monkeypatch.setattr(mw, "_prompt_blf_dbc", fail_if_picker_opens)
    mw._load_one(str(blf2))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 2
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
    monkeypatch.setattr(
        mw,
        "_ask_open_blf_dbc_dialog",
        lambda *args, **kwargs: True,
        raising=False,
    )
    monkeypatch.setattr(mw, "_prompt_blf_dbc", lambda path: [str(dbc)])
    mw._load_one(str(blf1))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    monkeypatch.setattr(
        mw2,
        "_ask_blf_dbc_candidate_action",
        lambda path, candidate: "use",
        raising=False,
    )
    monkeypatch.setattr(
        mw2,
        "_ask_open_blf_dbc_dialog",
        lambda *args, **kwargs: False,
        raising=False,
    )

    def fail_if_picker_opens(path):
        raise AssertionError("persisted matching DBC should be confirmed, not re-picked")

    monkeypatch.setattr(mw2, "_prompt_blf_dbc", fail_if_picker_opens)
    mw2._load_one(str(blf2))
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    assert len(mw2.files) == 1
    fd = next(iter(mw2.files.values()))
    assert "EngineSpeed" in fd.channels


def test_validated_dbc_survives_a_large_log_with_a_rare_matched_id(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """P0-1 downstream: a project-restored DBC binding must not be dropped.

    ``_validated_blf_dbc_paths`` returned ``None`` for this shape, which
    silently discarded the DBC binding on project restore and made batch
    intake raise "CAN 日志与所选 DBC 不匹配".
    """
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_engine_only_dbc(tmp_path / "engine.dbc")
    frames = make_can_frames([
        (1, 0x777, b"\x00"),
        (1, 0x123, engine_payload()),
        (29_998, 0x777, b"\x00"),
    ])

    window = MainWindow()
    qtbot.addWidget(window)
    # The sync chain reads the file through probe_blf_dbc; serve it the scan
    # summary of the in-memory frames instead of writing a 30k-frame BLF.
    monkeypatch.setattr(
        DataLoader, "probe_blf_dbc",
        staticmethod(lambda _fp, paths, **kwargs: DataLoader.probe_can_summary(
            _summary(frames), paths, **kwargs)),
    )
    validated = window._validated_blf_dbc_paths(tmp_path / "sample.blf", [str(dbc)])

    assert validated == [str(dbc)]


def test_format_blf_dbc_candidate_uses_sample_copy_not_fake_exact_frames(
    qtbot, qapp, tmp_path,
):
    """§4.1: a full scan must not be labelled a sample, and the two
    different "match" numbers must not share one word."""
    import re
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    probe = DataLoader.probe_blf_dbc(str(blf), [str(dbc)])
    window = MainWindow()
    qtbot.addWidget(window)
    text = window._format_blf_dbc_candidate({
        "paths": [str(dbc)],
        "probe": probe,
    })

    assert re.search(r"帧\s+\d+/\d+", text) is None
    # 10 frames is far below the decode cap: this really was a full decode.
    assert probe.sampling_strategy == "complete"
    assert "完整解码" in text
    assert "抽样解码" not in text
    # matched_frame_count counts ID hits, not decode successes.
    assert "ID 命中" in text
    assert "完整匹配" not in text


def test_format_blf_dbc_candidate_says_sampled_when_the_scan_was_sampled(
    qtbot, qapp, tmp_path,
):
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = make_sampled_can_frames()
    probe = _frame_probe(frames, [str(dbc)])
    window = MainWindow()
    qtbot.addWidget(window)
    text = window._format_blf_dbc_candidate({
        "paths": [str(dbc)],
        "probe": probe,
    })

    assert probe.sampling_strategy != "complete"
    assert "抽样解码" in text
    assert "完整解码" not in text


def test_incomplete_candidate_is_selectable_and_says_probe_did_not_finish(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """§4.1: a cancelled probe must not be presented (or filtered) as a
    mismatch — the user still has to be able to pick that DBC."""
    from mf4_analyzer.blf_dbc_candidates import candidate_status
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.main_window import _project_io_mixin as project_io_mixin

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = make_can_frames([(20_000, 0x123, engine_payload())])
    probe = _frame_probe(
        frames, [str(dbc)], cancel_check=lambda: True,
    )
    assert probe.sampling_complete is False

    window = MainWindow()
    qtbot.addWidget(window)
    window._candidate_blf_dbc_paths = lambda _path: [[str(dbc)]]
    monkeypatch.setattr(
        project_io_mixin.DataLoader,
        "probe_blf_dbc",
        staticmethod(lambda *_args, **_kwargs: probe),
    )

    candidates = window._probe_blf_dbc_candidates(tmp_path / "sample.blf")

    assert len(candidates) == 1, "incomplete must survive the selectable filter"
    assert candidate_status(candidates[0]) == "incomplete"
    text = window._format_blf_dbc_candidate(candidates[0])
    assert "未完成" in text
    assert "不匹配" not in text
    assert "已取消" in text


def test_candidate_probe_hands_the_loader_a_live_cancel_check(
    qtbot, qapp, tmp_path, monkeypatch,
):
    """§4.1: closing the window mid-probe must actually stop the probe."""
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.main_window import _project_io_mixin as project_io_mixin

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    seen = {}

    def probe_frames(_frames, paths, *, cancel_check=None, **_kwargs):
        seen["cancel_check"] = cancel_check
        seen["before"] = cancel_check()
        window.close()
        seen["after"] = cancel_check()
        return None

    monkeypatch.setattr(
        project_io_mixin.DataLoader,
        "probe_blf_dbc",
        staticmethod(probe_frames),
    )
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window._candidate_blf_dbc_paths = lambda _path: [[str(dbc)]]
    window._probe_blf_dbc_candidates(tmp_path / "sample.blf")

    assert callable(seen["cancel_check"])
    assert seen["before"] is False
    assert seen["after"] is True


def test_top3_probes_all_candidates_and_selects_better_second(
    qapp, tmp_path, monkeypatch,
):
    import re
    from mf4_analyzer.blf_dbc_candidates import candidate_status
    from mf4_analyzer.io.blf_format import BlfDbcProbe
    from mf4_analyzer.ui.main_window import _project_io_mixin as project_io_mixin

    subject = object.__new__(project_io_mixin.ProjectIOMixin)
    dbcs = []
    for name in ("first.dbc", "better.dbc", "third.dbc"):
        path = tmp_path / name
        path.touch()
        dbcs.append(str(path))
    subject._candidate_blf_dbc_paths = lambda _path: [[path] for path in dbcs]
    monkeypatch.setattr(
        project_io_mixin,
        "load_dbc_frame_ids",
        lambda paths: {1, 2, 3},
        raising=False,
    )
    probes = []

    def stub_probe(dbc_path, *, matched_frames, decoded, signals, matched_ids):
        """Real BlfDbcProbe: a new probe field cannot silently default here."""
        return BlfDbcProbe(
            dbc_paths=(dbc_path,),
            total_frame_count=1000,
            total_frame_id_count=3,
            matched_frame_count=matched_frames,
            matched_frame_id_count=matched_ids,
            decode_sample_count=100,
            sampled_matched_frame_count=decoded,
            decoded_sample_count=decoded,
            signal_names=signals,
            sampling_strategy="stratified_front_mid_tail",
            sampling_complete=True,
        )

    def probe_frames(_frames, paths, **_kwargs):
        probes.append(tuple(paths))
        if paths[0] == dbcs[0]:
            return stub_probe(
                paths[0], matched_frames=800, decoded=85,
                signals=("a", "b"), matched_ids=3,
            )
        if paths[0] == dbcs[1]:
            return stub_probe(
                paths[0], matched_frames=950, decoded=99,
                signals=("a", "b", "c"), matched_ids=3,
            )
        return stub_probe(
            paths[0], matched_frames=200, decoded=20,
            signals=("a",), matched_ids=1,
        )

    monkeypatch.setattr(
        project_io_mixin.DataLoader,
        "probe_blf_dbc",
        staticmethod(probe_frames),
    )
    candidates = subject._probe_blf_dbc_candidates(tmp_path / "sample.blf")

    assert len(probes) == 3
    assert candidate_status(candidates[0]) == "strong"
    assert candidates[0]["paths"][0] == dbcs[1]
    text = subject._format_blf_dbc_candidate(candidates[0])
    # A stratified probe must say so, name the ID-hit line for what it is,
    # and never print a bare "帧 n/m" that reads as an exact decode count.
    assert "抽样解码 99/100 (99%)" in text
    assert "ID 命中 950/1000" in text
    assert "完整解码" not in text
    assert re.search(r"帧\s+\d+/\d+", text) is None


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
    offered = []
    monkeypatch.setattr(window, "_ask_blf_dbc_candidate_action",
                        lambda path, candidate: offered.append(candidate) or "use")
    monkeypatch.setattr(window, "_prompt_blf_dbc",
                        lambda path: pytest.fail("an auto-matched DBC must not open the picker"))

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert [method for method, _kwargs in calls] == ["scan_can_log", "load_can_log"]
    assert calls[0][1]["probe_dbc_sets"] == [[str(dbc.resolve())]]
    assert calls[1][1]["dbc_paths"] == [str(dbc.resolve())]
    assert offered and offered[0]["probe"].is_match
    assert offered[0]["probe"].strength == "strong"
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
    monkeypatch.setattr(window, "_ask_blf_dbc_candidate_action",
                        lambda path, candidate: "choose")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(chosen)])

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


# ---------------------------------------------------------------------------
# Follow-up plan T5: refuse a decode that cannot fit before it runs
# ---------------------------------------------------------------------------

def _capture_resource_dialogs(monkeypatch):
    """Record every import resource dialog's body and details, then close it."""
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui_kit.message_dialog import AppMessageDialog

    shown = []

    def drive(self):
        body = self._text_label.text()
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


def _tiny_default_limits(monkeypatch):
    """Tiny default limits for the GUI pre-check; the in-process reader keeps a real budget.

    The local broker runs the loaders in this process, where an unset
    budget would also fall back to ``default_limits``; a real child reads
    under the limits it is handed.
    """
    from mf4_analyzer.io import import_limits
    from mf4_analyzer.ui.main_window import import_coordinator

    tiny = import_limits.ImportLimits(max_memory_bytes=256, max_output_bytes=128)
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
    monkeypatch.setattr(window, "_ask_blf_dbc_candidate_action", lambda path, candidate: "use")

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
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    first = write_sample_blf(tmp_path / "a.blf", n=5)
    second = write_sample_blf(tmp_path / "b.blf", n=5, t_start=3.0)
    _tiny_default_limits(monkeypatch)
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
    for dialog in shown:
        _assert_plain_can_budget_text(dialog["body"])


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
    monkeypatch.setattr(window, "_ask_blf_dbc_candidate_action", lambda path, candidate: "use")

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not window.files
    assert len(shown) == 1
    body = shown[0]["body"]
    _assert_plain_can_budget_text(body)
    assert "至少需要约 2,004 MiB" in body and "最多约 1,606 MiB" in body
    assert "7.9 GB" in body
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
            raise ImportProcessError(exc.code, str(exc), stage="parse") from exc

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
    offered = []
    monkeypatch.setattr(window, "_ask_blf_dbc_candidate_action",
                        lambda path, candidate: offered.append(candidate) or "use")
    monkeypatch.setattr(window, "_ask_multiple_blf_dbc_candidates",
                        lambda path, candidates: offered.extend(candidates) or candidates[0]["paths"])
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action",
                        lambda *args: pytest.fail("automatic candidates never ask"))

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    # The broken file was a real candidate: probed in the scan, then dropped.
    assert any("broken.dbc" in " ".join(paths) for paths in calls[0][1]["probe_dbc_sets"])
    assert offered and all("broken.dbc" not in " ".join(c["paths"]) for c in offered)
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
    picks = [[str(broken)], [str(good)]]
    asked = []
    monkeypatch.setattr(window, "_ask_open_blf_dbc_dialog", lambda *args, **kwargs: True)
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: picks.pop(0))
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action",
                        lambda path, chosen, failure: asked.append((chosen, failure)) or "retry")

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    (chosen, failure), = asked
    assert chosen == [str(broken)]
    assert failure["code"] == "dbc_input_error" and "broken.dbc" in failure["dbc_input_error"]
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
    asked = []
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action",
                        lambda path, chosen, failure: asked.append((chosen, failure)) or "retry")
    monkeypatch.setattr(window, "_ask_open_blf_dbc_dialog",
                        lambda *args, **kwargs: pytest.fail("the reason was already shown"))
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(good)])

    window._load_one(str(blf), blf_dbc_paths=[str(broken)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    (chosen, failure), = asked
    assert chosen == [str(broken)] and "bound.dbc" in failure["dbc_input_error"]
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
    monkeypatch.setattr(window, "_ask_open_blf_dbc_dialog", lambda *args, **kwargs: True)
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: [str(broken)])
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action", lambda *args: "cancel")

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
    picks = [[str(good), str(rival)], [str(good)]]
    asked = []
    monkeypatch.setattr(window, "_ask_open_blf_dbc_dialog", lambda *args, **kwargs: True)
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: picks.pop(0))
    monkeypatch.setattr(window, "_ask_blf_dbc_error_action",
                        lambda path, chosen, failure: asked.append(failure) or "retry")
    monkeypatch.setattr(window, "_ask_blf_dbc_mismatch_action",
                        lambda *args, **kwargs: pytest.fail("a conflict is not a mismatch"))

    window._load_one(str(blf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    (failure,) = asked
    assert failure["code"] == "dbc_conflict"
    assert "rival.dbc" in failure["dbc_input_error"] and "0x123" in failure["dbc_input_error"]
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
    details = []
    monkeypatch.setattr(window, "_ask_blf_batch_dbc_action", lambda paths: "batch")
    monkeypatch.setattr(window, "_prompt_blf_dbc", lambda path: picks.pop(0))
    monkeypatch.setattr(window, "_ask_blf_batch_mismatch_action",
                        lambda path, dbc, remaining, detail="": details.append(detail) or "choose")

    window._open_paths([str(first), str(second)])
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert not critical
    assert len(details) == 1 and "broken.dbc" in details[0]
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
