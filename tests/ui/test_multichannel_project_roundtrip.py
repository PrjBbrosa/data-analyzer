"""T8: a project with the new multi-target Views round-trips with zero compute.

Plan T8 first bullet / spec S9 / A9: three new time-frequency Views, order
Views with a channel RPM and a manual RPM, and a multi-output FRF pane with a
hidden pair, a user focus, a pinned readout and a side-by-side peer are
saved, reordered and reopened through the real ``open_project``.  Opening,
switching sections and draining deferred events start nothing: no
``submit_batch`` / ``submit``, no FRF single-pair or group entry, no
calculator call.  Only the explicit actions ("批量重算 View…" / 计算频响)
produce results again -- equal to the first session's.  A missing source
drops only its own references.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QMessageBox

from mf4_analyzer.ui import project_io as pio
from mf4_analyzer.ui.analysis_run_ledger import COMPUTED
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers.import_tasks import wait_for_imports

FS = 1024.0
DURATION = 12.0
SEED = 20261219


def _write_sources(tmp_path):
    time = np.arange(int(FS * DURATION)) / FS
    rng = np.random.default_rng(SEED)
    force = rng.standard_normal(time.size)
    delayed = np.zeros_like(force)
    delayed[4:] = force[:-4]
    drive = tmp_path / "drive.csv"
    pd.DataFrame({
        "time": time,
        "Acc_X": np.sin(2 * np.pi * 60.0 * time),
        "Acc_Y": 0.5 * np.sin(2 * np.pi * 100.0 * time),
        "Acc_Z": np.sin(2 * np.pi * 128.0 * time),
        "Hammer_Force": force,
        "resp_2f": 2.0 * force,
        "resp_half": 0.5 * force,
        "resp_delay": delayed,
    }).to_csv(drive, index=False)
    speed_time = np.arange(int(100 * DURATION) + 1) / 100.0
    speed = tmp_path / "speed.csv"
    pd.DataFrame({"time": speed_time, "n_rpm": np.full(speed_time.shape, 1200.0)}).to_csv(
        speed, index=False,
    )
    return drive, speed


def _fid_of(window, name):
    return next(fid for fid, fd in window.files.items() if fd.filename == name)


def _wait_section(qtbot, window, section, timeout=60000):
    qtbot.waitUntil(lambda: not window._analysis_jobs.is_busy(section), timeout=timeout)
    qtbot.wait(20)


def _bound(window, section, state, pane_idx=0):
    binding = state.panes[pane_idx].result_binding
    if binding is None:
        return None
    return window.analysis_caches[section].get(binding.keys[0])


def _build_session(window, qtbot, tmp_path):
    drive, speed = _write_sources(tmp_path)
    window.resize(1500, 1000)
    window.show()
    qtbot.waitExposed(window)
    window._load_one(str(drive))
    wait_for_imports(window)
    window._load_one(str(speed))
    wait_for_imports(window)
    d = _fid_of(window, "drive.csv")
    s = _fid_of(window, "speed.csv")
    controller = window._heatmap_multi

    # -- three new time-frequency Views --------------------------------------
    window.toolbar._set_mode("fft_time")
    window._attach_files_to_active_context([d])
    ctx = window._analysis_ctx("fft_time")
    window._echo_combo_signal(ctx.combo_sig, (d, "Acc_X"))
    ctx.apply_params({"nfft": 256})
    window._capture_active_analysis_view("fft_time")
    plan = controller.plan_new("fft_time", [(d, "Acc_X"), (d, "Acc_Y"), (d, "Acc_Z")], None)
    assert plan.can_submit, [row.blockers for row in plan.rows]
    created_tf = controller.submit_new("fft_time", plan)
    assert created_tf.accepted, created_tf.message
    _wait_section(qtbot, window, "fft_time")
    assert controller.run("fft_time").counts()[COMPUTED] == 3

    # -- order: channel RPM from another source, then manual RPM ------------
    window.toolbar._set_mode("order")
    manager = window.analysis_managers["order"]
    state = manager.get(manager.active)
    window._attach_files_to_active_context([d, s])
    octx = window.inspector.order_ctx
    octx.apply_params({
        "samples_per_rev": 64, "nfft": 512, "max_order": 10.0,
        "order_res": 0.05, "time_res": 0.5, "rpm_factor": 1.0,
        "rpm_mode": "channel",
    })
    state.panes[0].rpm_source = (s, "n_rpm")
    window._refresh_analysis_candidates("order")
    octx.set_rpm_candidates(window._candidate_rows_for_fids([d, s]), selected=(s, "n_rpm"))
    window._sync_active_analysis_params("order")
    channel_rpm = controller.submit_new(
        "order", controller.plan_new("order", [(d, "Acc_X")], None),
    )
    assert channel_rpm.accepted, channel_rpm.message
    _wait_section(qtbot, window, "order")
    # The new target was activated; the template is the original View again.
    qtbot.wait(20)
    window._on_analysis_switch("order", manager.views.index(state))
    qtbot.wait(20)
    assert manager.get(manager.active) is state
    octx.apply_params({"rpm_mode": "manual", "manual_rpm": 1200.0})
    window._sync_active_analysis_params("order")
    manual_rpm = controller.submit_new(
        "order", controller.plan_new("order", [(d, "Acc_Y")], None),
    )
    assert manual_rpm.accepted, manual_rpm.message
    _wait_section(qtbot, window, "order")

    # -- FRF: one input, three outputs; hidden pair, focus, pin, peer -------
    window.toolbar._set_mode("frf")
    fmanager = window.analysis_managers["frf"]
    fstate = fmanager.get(fmanager.active)
    window._attach_files_to_active_context([d])
    fctx = window.inspector.frf_ctx
    fctx.set_input_source((d, "Hammer_Force"))
    window._on_frf_outputs_changed(((d, "resp_2f"), (d, "resp_half"), (d, "resp_delay")))
    window._apply_frf_sources(fstate, pane_idx=0)
    if fctx.unit_issue()[0] == "unknown":
        fctx.chk_confirm_units.setChecked(True)
    assert window.do_frf() is True
    _wait_section(qtbot, window, "frf")
    canvas = window.chart_stack.page_frf.pane_canvas(0)
    assert canvas.pair_outputs() == ((d, "resp_2f"), (d, "resp_half"), (d, "resp_delay"))
    canvas._legend.visibility_toggled.emit((d, "resp_delay"), False)
    canvas._legend.focus_requested.emit((d, "resp_half"))
    stack = window.chart_stack
    stack.set_cursor_mode_for_canvas(canvas, "single")
    canvas.set_cursor_frequency(40.0)
    qtbot.wait(50)
    qtbot.mouseClick(stack._pill._pin_btn, Qt.LeftButton)
    qtbot.wait(20)
    pins = stack.pinned_cursors_for_canvas(canvas)
    assert len(pins.records) == 1

    peer = fmanager.new_view(activate=False)
    peer_state = fmanager.get(len(fmanager.views) - 1)
    peer_state.attached_file_ids = [d]
    peer_state.panes[0].input_source = (d, "Hammer_Force")
    peer_state.panes[0].output_source = (d, "resp_2f")
    assert window.open_comparison("frf", fstate.view_id, peer_state.view_id)
    qtbot.wait(100)

    # -- reorder the time-frequency tabs ------------------------------------
    tf = window.analysis_managers["fft_time"]
    tf.reorder(len(tf.views) - 1, 0)
    return d, s, created_tf, channel_rpm, manual_rpm


class _ComputeSpy:
    """Every way a restored window could start an analysis."""

    def __init__(self, window, monkeypatch):
        self.calls = []
        jobs = window._analysis_jobs
        coordinator = window._frf_coordinator
        for owner, name in (
            (jobs, "submit_batch"), (jobs, "submit"),
            (coordinator, "request"), (coordinator, "request_group"),
            (window, "_recompute_restored_analysis_view"),
        ):
            self._wrap(monkeypatch, owner, name)
        import mf4_analyzer.ui.main_window._frf_mixin as frf_mixin
        from mf4_analyzer.signal.order_cot import COTOrderAnalyzer
        from mf4_analyzer.signal.spectrogram import SpectrogramAnalyzer

        # The calculators themselves (they only ever run inside a job).
        self._wrap(monkeypatch, frf_mixin, "compute_frf")
        self._wrap(monkeypatch, COTOrderAnalyzer, "compute", static=True)
        self._wrap(monkeypatch, SpectrogramAnalyzer, "compute", static=True)

    def _wrap(self, monkeypatch, owner, name, *, static=False):
        original = getattr(owner, name)
        calls = self.calls

        def spy(*args, **kwargs):
            calls.append(name)
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, staticmethod(spy) if static else spy)


def _open(window, qtbot, path):
    window.resize(1500, 1000)
    window.show()
    window.open_project(path)
    wait_for_imports(window)
    qtbot.wait(150)
    for mode in ("time", "fft_time", "order", "frf", "fft_time", "frf"):
        window.toolbar._set_mode(mode)
        qtbot.wait(40)


def test_multichannel_project_reopens_with_zero_compute_and_recomputes_on_request(
    qtbot, tmp_path, monkeypatch,
):
    first = MainWindow()
    qtbot.addWidget(first)
    d, s, created_tf, channel_rpm, manual_rpm = _build_session(first, qtbot, tmp_path)
    reference = {
        view_id: np.array(_bound(first, "fft_time", first._analysis_state_by_id("fft_time", view_id)).amplitude)
        for view_id in created_tf.created
    }
    frf_state = first.analysis_managers["frf"].get(0)
    frf_reference = [
        first.analysis_caches["frf"].get(key) for key in first.frf_bound_pair_keys(frf_state.panes[0])
    ]
    tf_order = [view.view_id for view in first.analysis_managers["fft_time"].views]
    path = tmp_path / "multi.tlproj"
    monkeypatch.setattr(first, "_confirm_multi_output_project_save", lambda *_a: "save")
    assert first._save_project_from_ui(path) is True
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == (
        pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION
    )
    assert first._project_dirty.is_dirty is False

    restored = MainWindow()
    qtbot.addWidget(restored)
    # Shift the fid counter so the project's ids must be remapped.
    restored._fc += 7
    spy = _ComputeSpy(restored, monkeypatch)
    _open(restored, qtbot, path)
    assert spy.calls == []
    assert not restored._analysis_restore_pending
    assert restored._project_dirty.is_dirty is False
    rd = _fid_of(restored, "drive.csv")
    rs = _fid_of(restored, "speed.csv")
    assert rd != d or rs != s

    # Time-frequency: four Views in the reordered order, one signal each.
    tf = restored.analysis_managers["fft_time"]
    assert [view.view_id for view in tf.views] == tf_order
    for view_id in created_tf.created:
        state = restored._analysis_state_by_id("fft_time", view_id)
        assert len(state.panes) == 1 and state.panes[0].sources[0][0] == rd
        assert state.panes[0].result_binding is None
    # Order: channel RPM remapped onto the speed source; manual needs none.
    by_id = {view.view_id: view for view in restored.analysis_managers["order"].views}
    assert by_id[channel_rpm.created[0]].panes[0].rpm_source == (rs, "n_rpm")
    manual = by_id[manual_rpm.created[0]]
    assert manual.panes[0].rpm_source is None
    assert manual.params.get("rpm_mode") == "manual"
    # FRF: ordered outputs, hidden pair, focus, pin and peer all restored.
    fmanager = restored.analysis_managers["frf"]
    fstate = fmanager.get(0)
    pane = fstate.panes[0]
    assert pane.input_source == (rd, "Hammer_Force")
    assert pane.output_sources == ((rd, "resp_2f"), (rd, "resp_half"), (rd, "resp_delay"))
    assert pane.frf_hidden_outputs == ((rd, "resp_delay"),)
    assert pane.frf_focus_output == (rd, "resp_half")
    assert len(pane.pinned_cursors.records) == 1
    assert len(fmanager.views) == 2
    assert restored._comparison().relations_payload("frf")
    assert not restored.chart_stack.page_frf.pane_canvas(0).has_result()

    # Only the explicit buttons compute -- and reproduce the first session.
    spy.calls.clear()
    tf_result = restored._heatmap_multi.compute_targets("fft_time", list(created_tf.created))
    assert tf_result.accepted, tf_result.message
    _wait_section(qtbot, restored, "fft_time")
    for view_id, expected in reference.items():
        result = _bound(restored, "fft_time", restored._analysis_state_by_id("fft_time", view_id))
        np.testing.assert_array_equal(np.asarray(result.amplitude), expected)
    restored.toolbar._set_mode("frf")
    fmanager.active = 0
    qtbot.wait(40)
    ctx = restored.inspector.frf_ctx
    if ctx.unit_issue()[0] == "unknown":
        ctx.chk_confirm_units.setChecked(True)
    assert restored.do_frf() is True
    _wait_section(qtbot, restored, "frf")
    keys = restored.frf_bound_pair_keys(pane)
    assert [(k.output_channel) for k in keys] == ["resp_2f", "resp_half", "resp_delay"]
    for key, expected in zip(keys, frf_reference):
        got = restored.analysis_caches["frf"].get(key)
        np.testing.assert_array_equal(got.transfer, expected.transfer)
        np.testing.assert_array_equal(got.coherence, expected.coherence)
    canvas = restored.chart_stack.page_frf.pane_canvas(0)
    assert canvas.hidden_outputs() == ((rd, "resp_delay"),)
    assert canvas.focus_output() == (rd, "resp_half")
    # Computing is not an edit.
    assert restored._project_dirty.is_dirty is False

    # A second open of the same project in the same window: again nothing.
    spy.calls.clear()
    _open(restored, qtbot, path)
    assert spy.calls == []
    assert restored._project_dirty.is_dirty is False
    assert not restored.chart_stack.page_frf.pane_canvas(0).has_result()


def test_missing_rpm_source_drops_only_its_own_references(qtbot, tmp_path, monkeypatch):
    first = MainWindow()
    qtbot.addWidget(first)
    _d, _s, created_tf, channel_rpm, manual_rpm = _build_session(first, qtbot, tmp_path)
    path = tmp_path / "multi.tlproj"
    assert first.save_project(path) is True
    (tmp_path / "speed.csv").unlink()

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    restored = MainWindow()
    qtbot.addWidget(restored)
    spy = _ComputeSpy(restored, monkeypatch)
    _open(restored, qtbot, path)
    assert spy.calls == []
    health = restored._project_restore_health
    assert health.degraded is True
    by_id = {view.view_id: view for view in restored.analysis_managers["order"].views}
    assert by_id[channel_rpm.created[0]].panes[0].rpm_source is None
    assert by_id[channel_rpm.created[0]].panes[0].sources
    assert by_id[manual_rpm.created[0]].panes[0].sources
    for view_id in created_tf.created:
        assert restored._analysis_state_by_id("fft_time", view_id).panes[0].sources
    pane = restored.analysis_managers["frf"].get(0).panes[0]
    assert len(pane.output_sources) == 3
