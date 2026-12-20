"""T6: one FRF pane computing an ordered group of directed pairs.

Plan ``2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md`` T6,
spec S7/S8 and acceptance A5 / A6 (data side) / A8:

* every pair equals what one single compute of that pair produces;
* the request registers the whole group once and advances the pane
  generation once;
* queued items hold no sample arrays, cache hits copy nothing and start no
  worker;
* a pair's failure is reported for that pair only -- the successful pairs of
  the round are shown; only zero successes keep the previous group (stale).
"""
from __future__ import annotations

from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from PyQt5.QtCore import Qt

import mf4_analyzer.spectrogram_resources as resources
from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")
H_DELAY = ("hammer", "resp_delay")
SHORT = ("short", "one_segment")
GROUP = (H_2F, H_HALF, H_DELAY)


def _worker():
    return SimpleNamespace(
        cancelled=lambda: False,
        progress=SimpleNamespace(emit=lambda *_args: None),
    )


@pytest.fixture
def frf_win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    case = fx.frf_broadband_case()
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values()])
    # Same unit as the other outputs: this pair must fail for its length,
    # not be refused by the multi-output unit gate (T8) before submit.
    short = replace(fx.frf_noncompliant_outputs(case)["one_segment"], unit="g")
    fx.register_series_file(window, "short", [short])
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer", "short"]
    window._refresh_analysis_candidates("frf")
    return window, state


def _single_reference(win, state, output):
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.output_source = output
    candidate = win._build_frf_candidate(state, 0)
    return candidate["job"](_worker())


def _select_group(win, state, outputs):
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources(list(outputs))
    win._apply_frf_sources(state, pane_idx=0)
    return pane


def _wait_idle(win, qtbot):
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("frf"), timeout=10000)


def _status(win, state):
    return {
        pair[1]: (outcome, reason)
        for pair, outcome, reason, _key in win.frf_group_status(state.view_id, 0)
    }


def _assert_same_result(actual, expected):
    np.testing.assert_array_equal(actual.frequencies, expected.frequencies)
    np.testing.assert_array_equal(actual.transfer, expected.transfer)
    np.testing.assert_array_equal(actual.coherence, expected.coherence)
    assert actual.effective == expected.effective


def test_group_pairs_equal_single_computes_in_selection_order(frf_win, qtbot):
    """A5: N directed pairs, value by value equal to N single computes."""
    win, state = frf_win
    references = {output: _single_reference(win, state, output) for output in GROUP}
    pane = _select_group(win, state, GROUP)

    assert win.do_frf() is True
    _wait_idle(win, qtbot)

    keys = win.frf_bound_pair_keys(pane)
    assert [(k.output_fid, k.output_channel) for k in keys] == list(GROUP)
    assert all((k.input_fid, k.input_channel) == H_IN for k in keys)
    for key, output in zip(keys, GROUP):
        _assert_same_result(win.analysis_caches["frf"].get(key), references[output])
    assert pane.result_binding is not None and not pane.result_binding.stale
    assert pane.result_binding.request.output_sources == GROUP
    # Pins hold the whole group, not whichever pair finished last.
    assert set(win._analysis_pins[("frf", str(state.view_id), 0)]) == set(keys)
    assert all(outcome == "computed" for outcome, _r in _status(win, state).values())
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    assert canvas.has_result()
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def test_group_registers_once_and_bumps_the_pane_generation_once(frf_win):
    win, state = frf_win
    _select_group(win, state, GROUP)
    submitted = []
    win._analysis_jobs.submit_batch = lambda section, jobs, *, replace=False: (
        submitted.append((section, list(jobs), replace)) or 7
    )
    before = dict(win._frf_coordinator._pane_generations)

    assert win.do_frf() is True

    after = win._frf_coordinator._pane_generations
    changed = {token: gen for token, gen in after.items() if before.get(token) != gen}
    assert len(changed) == 1 and set(changed.values()) == {before.get(*changed, 0) + 1}
    assert len(submitted) == 1  # one batch for the whole group
    assert [ctx["frf_pair"][1] for _job, ctx in submitted[0][1]] == list(GROUP)


def test_queued_items_hold_no_sample_arrays(frf_win):
    """A8: the four float64 copies exist only once an item reaches the head."""
    win, state = frf_win
    _select_group(win, state, GROUP)
    candidates = win._frf_group_candidates(state, 0)
    for candidate in candidates:
        job = candidate["job"]
        assert isinstance(job, DeferredAnalysisJob)
        frozen = job.prepare
        held = list(getattr(frozen, "args", ())) + list(getattr(frozen, "keywords", {}).values())
        assert held, "queue-head preparation must be an explicit partial"
        assert not any(isinstance(value, np.ndarray) for value in held)
        # Pair intents are frozen values, never the live pane.
        assert all(value is not state.panes[0] for value in held)
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def test_all_cache_hits_start_no_worker_and_copy_nothing(frf_win, qtbot, monkeypatch):
    win, state = frf_win
    pane = _select_group(win, state, GROUP)
    assert win.do_frf() is True
    _wait_idle(win, qtbot)
    first_keys = win.frf_bound_pair_keys(pane)

    def must_not_materialize(*_args, **kwargs):
        if kwargs.get("materialize", True):
            pytest.fail("a cache hit materialized pair samples")
        return original(*_args, **kwargs)

    original = win._frf_prepare_pair_samples
    monkeypatch.setattr(win, "_frf_prepare_pair_samples", must_not_materialize)
    monkeypatch.setattr(
        win._analysis_jobs, "submit_batch",
        lambda *a, **k: pytest.fail("an all-hit group submitted a worker job"),
    )
    assert win.do_frf() is False
    assert win.frf_bound_pair_keys(pane) == first_keys
    assert not pane.result_binding.stale
    assert all(outcome == "hit" for outcome, _r in _status(win, state).values())


def test_preflight_failure_settles_only_that_pair(frf_win, qtbot):
    """A6 (data side): the failing pair is listed; the others are shown."""
    win, state = frf_win
    pane = _select_group(win, state, (H_2F, SHORT, H_HALF))
    revision_before = pane.request_revision

    win.do_frf()
    _wait_idle(win, qtbot)

    status = _status(win, state)
    assert status[H_2F][0] == "computed" and status[H_HALF][0] == "computed"
    assert status[SHORT][0] == "failed" and status[SHORT][1]
    keys = win.frf_bound_pair_keys(pane)
    assert [(k.output_fid, k.output_channel) for k in keys] == [H_2F, H_HALF]
    assert not pane.result_binding.stale
    # One revision step for the request, none for the failed pair.
    assert pane.request_revision == revision_before + 1
    assert win.chart_stack.page_frf.pane_canvas(0).has_result()
    # The round summary names the failed pair and its reason.  (The
    # single-select Inspector cannot show a group yet -- T7 -- so the
    # summary is read from the status line here.)
    summary = win.statusBar.currentMessage()
    assert "频响完成 2/3" in summary and "one_segment" in summary


def test_queue_head_failure_keeps_the_other_pairs(frf_win, qtbot, monkeypatch):
    win, state = frf_win
    pane = _select_group(win, state, GROUP)
    admit = resources.spectrogram_resources.admit_peak

    def refuse_half(nbytes, *, label=""):
        if "resp_half" in label:
            raise resources.AnalysisBudgetError(f"{label}超出当前可用额度")
        return admit(nbytes, label=label)

    monkeypatch.setattr(resources.spectrogram_resources, "admit_peak", refuse_half)
    win.do_frf()
    _wait_idle(win, qtbot)

    status = _status(win, state)
    assert status[H_HALF][0] == "failed" and status[H_HALF][1]
    assert status[H_2F][0] == status[H_DELAY][0] == "computed"
    keys = win.frf_bound_pair_keys(pane)
    assert [(k.output_fid, k.output_channel) for k in keys] == [H_2F, H_DELAY]
    assert not pane.result_binding.stale
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def _refuse_all(nbytes, *, label=""):
    raise resources.AnalysisBudgetError(f"{label}超出当前可用额度")


def test_zero_successes_keep_the_previous_group_marked_stale(frf_win, qtbot, monkeypatch):
    win, state = frf_win
    pane = _select_group(win, state, GROUP)
    assert win.do_frf() is True
    _wait_idle(win, qtbot)
    old_keys = win.frf_bound_pair_keys(pane)

    monkeypatch.setattr(resources.spectrogram_resources, "admit_peak", _refuse_all)
    win.do_frf(force=True)
    _wait_idle(win, qtbot)

    assert all(outcome == "failed" for outcome, _r in _status(win, state).values())
    assert win.frf_bound_pair_keys(pane) == old_keys
    assert pane.result_binding.stale
    assert win.chart_stack.page_frf.pane_canvas(0).state() == "error"


def test_late_pairs_merge_in_selection_order_not_completion_order(frf_win):
    win, state = frf_win
    pane = _select_group(win, state, GROUP)
    captured = []
    win._analysis_jobs.submit_batch = lambda section, jobs, *, replace=False: (
        captured.extend(jobs) or 3
    )
    win.do_frf()
    coordinator = win._frf_coordinator
    results = [(ctx, job(_worker())) for job, ctx in captured]
    # Deliver in reverse: the binding is always the selection-ordered prefix
    # of successes so far, never "the last one".
    group = coordinator.group_for(state.view_id, 0)
    delivered = set()
    for ctx, result in reversed(results):
        coordinator._on_job_finished("frf", ctx, result)
        delivered.add(ctx["frf_pair"])
        expected = [c["analysis_key"] for c, _r in results if c["frf_pair"] in delivered]
        # Always the selection-ordered successes so far, never "the last one".
        assert list(win.frf_bound_pair_keys(pane)) == expected
        assert win._analysis_pins[("frf", str(state.view_id), 0)] == set(expected)
    assert group.run.is_complete


def test_source_changed_while_queued_is_skipped_not_recomputed(frf_win):
    """The queued pair re-materializes its frozen intent; a different span
    or Fs at the queue head is a retryable skip, never a silent substitute."""
    from dataclasses import replace

    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped

    win, state = frf_win
    _select_group(win, state, GROUP)
    candidates = win._frf_group_candidates(state, 0)
    case = fx.frf_broadband_case()
    keep = case.input.time.size // 2
    fx.register_series_file(win, "hammer", [
        replace(series, time=series.time[:keep].copy(), values=series.values[:keep].copy())
        for series in (case.input, *case.outputs.values())
    ])
    with pytest.raises(AnalysisJobSkipped, match="排队期间已变化"):
        candidates[0]["job"].prepare()
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def test_adding_an_output_computes_only_the_new_pair(frf_win, qtbot):
    win, state = frf_win
    pane = _select_group(win, state, (H_2F, H_HALF))
    assert win.do_frf() is True
    _wait_idle(win, qtbot)

    pane.set_output_sources([H_2F, H_HALF, H_DELAY])
    submitted = []
    real_submit = win._analysis_jobs.submit_batch

    def spy(section, jobs, *, replace=False):
        submitted.extend(ctx["frf_pair"][1] for _job, ctx in jobs)
        return real_submit(section, jobs, replace=replace)

    win._analysis_jobs.submit_batch = spy
    assert win.do_frf() is True
    _wait_idle(win, qtbot)
    assert submitted == [H_DELAY]
    status = _status(win, state)
    assert status[H_2F][0] == status[H_HALF][0] == "hit"
    assert status[H_DELAY][0] == "computed"
    keys = win.frf_bound_pair_keys(pane)
    assert [(k.output_fid, k.output_channel) for k in keys] == [H_2F, H_HALF, H_DELAY]

    # A compute-parameter change misses every pair and revalidates each.
    win.inspector.frf_ctx.spin_t_win.setValue(0.5)
    submitted.clear()
    assert win.do_frf() is True
    _wait_idle(win, qtbot)
    assert submitted == list((H_2F, H_HALF, H_DELAY))
    assert all(k.compute_params_blob != old.compute_params_blob
               for k, old in zip(win.frf_bound_pair_keys(pane), keys))


@pytest.fixture
def pause_frf(monkeypatch):
    """Hold one real worker while Qt handles cancellation on the GUI thread."""
    from mf4_analyzer.ui.main_window import _frf_mixin

    compute = _frf_mixin.compute_frf
    release = Event()

    def pause(call_number):
        calls = 0
        started = Event()

        def controlled(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == call_number:
                started.set()
                assert release.wait(5)
            return compute(*args, **kwargs)

        monkeypatch.setattr(_frf_mixin, "compute_frf", controlled)
        return started, release

    yield pause
    release.set()


@pytest.mark.parametrize("outputs, pause_at", [(GROUP[:1], 1), (GROUP, 1), (GROUP, 2)])
def test_repeat_click_keeps_inflight_request_and_latest_display(
    frf_win, qtbot, pause_frf, outputs, pause_at,
):
    win, state = frf_win
    pane = _select_group(win, state, outputs)
    started, release = pause_frf(pause_at)
    ctx = win.inspector.frf_ctx
    jobs = win._analysis_jobs
    coordinator = win._frf_coordinator
    with patch.object(jobs, "submit_batch", wraps=jobs.submit_batch) as submit, \
            patch.object(jobs, "cancel_batch", wraps=jobs.cancel_batch) as cancel, \
            patch.object(win, "_frf_prepare_pair_samples", wraps=win._frf_prepare_pair_samples) as read:
        try:
            ctx.btn_compute.click()
            qtbot.waitUntil(started.is_set)
            group = coordinator.group_for(state.view_id, 0)
            revision = pane.request_revision
            reads = read.call_count
            ctx.btn_compute.click()
            scale = ctx.combo_magnitude_scale
            scale.setCurrentIndex(1 - scale.currentIndex())
            ctx.btn_compute.click()
            assert submit.call_count == 1 and not submit.call_args.kwargs["replace"]
            assert cancel.call_count == 0 and read.call_count == reads
            assert coordinator.group_for(state.view_id, 0) is group
            assert pane.request_revision == revision
            assert jobs.progress_token("frf") is group
            assert group.run.settled_count == pause_at - 1
        finally:
            release.set()
            _wait_idle(win, qtbot)
    assert pane.result_binding.request.revision == revision
    assert len(pane.result_binding.keys) == len(outputs)
    assert not pane.result_binding.stale
    assert win.chart_stack.page_frf.pane_canvas(0).matches_display(ctx.display_params())
    ctx.btn_compute.click()
    assert pane.request_revision == revision + 1
    assert coordinator.group_for(state.view_id, 0) is not group


def test_queued_repeat_is_local_to_its_pane(frf_win, qtbot, pause_frf):
    win, state = frf_win
    win._on_analysis_split("frf", True)
    first = _select_group(win, state, GROUP)
    started, release = pause_frf(1)
    try:
        assert win.do_frf()
        qtbot.waitUntil(started.is_set)
        owner = win._analysis_jobs.progress_token("frf")
        win.chart_stack.page_frf.set_focused_index(1)
        second = state.panes[1]
        second.input_source = H_IN
        second.set_output_sources(list(GROUP))
        win._apply_frf_sources(state, pane_idx=1)
        assert win.do_frf()
        queued = win._frf_coordinator.group_for(state.view_id, 1)
        assert not win.do_frf()
        assert win._analysis_jobs.progress_token("frf") is owner
        assert win._frf_coordinator.group_for(state.view_id, 1) is queued
        assert win._analysis_jobs.outstanding("frf") == 2 * len(GROUP)
    finally:
        release.set()
        _wait_idle(win, qtbot)
    assert first.result_binding.keys == second.result_binding.keys


@pytest.mark.parametrize("change", ["force", "edit_back", "new_data", "order", "cancel", "partial_failure"])
def test_changed_or_retired_request_is_not_merged(frf_win, qtbot, pause_frf, change):
    win, state = frf_win
    outputs = (H_2F, SHORT) if change == "partial_failure" else GROUP
    pane = _select_group(win, state, outputs)
    started, release = pause_frf(1)
    coordinator = win._frf_coordinator
    try:
        assert win.do_frf()
        qtbot.waitUntil(started.is_set)
        previous = coordinator.group_for(state.view_id, 0)
        if change == "edit_back":
            field = win.inspector.frf_ctx.spin_t_win
            initial = field.value()
            field.setValue(initial / 2)
            field.setValue(initial)
        elif change == "new_data":
            case = fx.frf_broadband_case()
            fx.register_series_file(win, "hammer", [case.input, *case.outputs.values()])
        elif change == "order":
            outputs = GROUP[::-1]
            _select_group(win, state, outputs)
        elif change == "cancel":
            assert coordinator.cancel_group(state.view_id, 0) == len(GROUP)
        elif change == "partial_failure":
            assert _status(win, state)[SHORT][0] == "failed"
        assert win.do_frf(force=change == "force")
        current = coordinator.group_for(state.view_id, 0)
        assert current.generation > previous.generation
        assert not previous.current
    finally:
        release.set()
        _wait_idle(win, qtbot)
    assert not pane.result_binding.stale
    assert pane.result_binding.request.revision == pane.request_revision
    assert pane.result_binding.keys == current.successful_keys()
    assert pane.result_binding.request.output_sources == outputs


def test_progress_cancel_keeps_successes_and_retries_only_unfinished(frf_win, qtbot, qapp, pause_frf):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    win, state = frf_win
    win.resize(1280, 800)
    win.show()
    qtbot.waitExposed(win)
    state.name = "多输出频响 01 · 前桥刚度试验"
    pane = _select_group(win, state, GROUP)
    started, release = pause_frf(2)
    win.inspector.frf_ctx.btn_compute.click()
    qtbot.waitUntil(started.is_set)
    previous = win.frf_bound_pair_keys(pane)
    assert [key.output_channel for key in previous] == [H_2F[1]]
    progress = win._compute_progress
    assert win._analysis_jobs.outstanding("frf") == 2
    button = progress.cancel_button
    assert button.isVisible() and button.isEnabled()
    assert progress.label.text() == "频响 已处理 1/3 · 窗格 1"
    assert progress.bar.value() == 1 and progress.bar.maximum() == 3
    qtbot.mouseClick(progress.label, Qt.LeftButton)
    popup = progress._preview.popup
    assert popup.isVisible() and popup.name.toPlainText() == state.name
    assert popup.name.height() <= popup.name.fontMetrics().height() + 4
    assert popup.copy_button.isHidden()
    qtbot.keyClick(popup.name, Qt.Key_Escape)
    assert not popup.isVisible() and win._analysis_jobs.outstanding("frf") == 2
    assert progress.rect().contains(button.geometry())
    assert progress.bar.geometry().right() < button.geometry().left()
    qtbot.mouseClick(button, Qt.LeftButton)
    assert win._analysis_jobs.outstanding("frf") == 0
    assert win._analysis_jobs.progress_token("frf") is None
    release.set()
    _wait_idle(win, qtbot)
    assert _status(win, state) == {
        H_2F: ("computed", ""), H_HALF: ("cancelled", "已取消"), H_DELAY: ("cancelled", "已取消"),
    }
    assert win.frf_bound_pair_keys(pane) == previous
    summary, detail = win.chart_stack.page_frf.pane_canvas(0).overlay_status()
    assert "已完成 1/3" in summary and "2 对已取消" in summary
    assert "resp_half" in detail and "resp_delay" in detail
    assert not pane.result_binding.stale
    assert resources.spectrogram_resources.in_flight_bytes() == 0
    win.inspector.frf_ctx.btn_compute.click()
    assert win._analysis_jobs.outstanding("frf") == 2
    _wait_idle(win, qtbot)
    assert [phase for phase, _ in _status(win, state).values()] == ["hit", "computed", "computed"]


def test_progress_cancel_before_first_success_is_not_a_failure(frf_win, qtbot, monkeypatch):
    win, state = frf_win
    pane = _select_group(win, state, GROUP)
    assert win.do_frf()
    _wait_idle(win, qtbot)
    previous = win.frf_bound_pair_keys(pane)
    notices = []
    monkeypatch.setattr(win, "toast", lambda text, level: notices.append((text, level)))
    assert win.do_frf(force=True)
    win._compute_progress.cancel_button.click()
    _wait_idle(win, qtbot)
    assert all(phase == "cancelled" for phase, _ in _status(win, state).values())
    assert pane.result_binding.stale and win.frf_bound_pair_keys(pane) == previous
    assert win.chart_stack.page_frf.pane_canvas(0).state() == "cancelled"
    assert not any(level == "error" for _, level in notices)
    assert "已取消" in win.statusBar.currentMessage()


def test_import_cancel_cannot_cancel_frf_and_releases_slot(frf_win, qtbot, pause_frf):
    win, state = frf_win
    _select_group(win, state, GROUP)
    started, release = pause_frf(1)
    assert win.do_frf()
    qtbot.waitUntil(started.is_set)
    token = object()
    win._import_progress_token = token
    win._begin_compute_progress("正在导入", token=token, process_events=False)
    calls = []
    win._arm_status_import_cancel(
        SimpleNamespace(cancel_progress=calls.append), SimpleNamespace(request_id=17),
    )
    progress = win._compute_progress
    progress.show_cancel_action("取消导入", enabled=True)
    progress.cancel_button.click()
    assert calls == [17] and win._analysis_jobs.outstanding("frf") == len(GROUP)
    win._release_import_progress(token)
    qtbot.waitUntil(lambda: not progress.cancel_button.isHidden())
    progress.cancel_button.click()
    release.set()
    _wait_idle(win, qtbot)
    assert calls == [17] and all(s == "cancelled" for s, _ in _status(win, state).values())


@pytest.mark.parametrize("invalidate_during_press", [False, True])
def test_progress_cancel_targets_displayed_group_when_focus_moves(
    frf_win, qtbot, invalidate_during_press,
):
    win, state = frf_win
    win._on_analysis_split("frf", True)
    _select_group(win, state, GROUP)
    assert win.do_frf()
    page = win.chart_stack.page_frf
    page.set_focused_index(1)
    second = state.panes[1]
    second.input_source = H_IN
    second.set_output_sources(list(GROUP))
    win._apply_frf_sources(state, pane_idx=1)
    assert win.do_frf()
    progress = win._compute_progress
    assert "窗格 1" in progress.label.toolTip()
    qtbot.mousePress(progress.cancel_button, Qt.LeftButton)
    if invalidate_during_press:
        win._frf_coordinator.invalidate_pane(state.view_id, 0)
    qtbot.mouseRelease(progress.cancel_button, Qt.LeftButton)
    assert "窗格 2" in progress.label.toolTip()
    assert win._analysis_jobs.outstanding("frf") == len(GROUP)
    _wait_idle(win, qtbot)
    expected = "stale" if invalidate_during_press else "cancelled"
    assert all(s == expected for s, _ in _status(win, state).values())
    assert len(win.frf_bound_pair_keys(second)) == len(GROUP)
    assert progress.cancel_button.isHidden()
