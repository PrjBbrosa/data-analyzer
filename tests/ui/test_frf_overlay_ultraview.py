"""T8: UltraView captures a multi-output FRF pane as one applied snapshot.

Spec S6.5: the capture digest covers the ordered pairs, visibility, focus
and the drawn status (``已完成 k/N`` / ``上次结果``); a group still in flight
keeps the previous complete preview (no half group is published); the Board
never computes.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QCoreApplication

from mf4_analyzer.ui.chart_stack.ultraview.preview_store import PreviewStore
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.ultraview_state import UltraViewRef
from tests._helpers import multichannel_fixtures as fx

H_IN = ("hammer", "Hammer_Force")
H_2F = ("hammer", "resp_2f")
H_HALF = ("hammer", "resp_half")
H_DELAY = ("hammer", "resp_delay")
GROUP = (H_2F, H_HALF, H_DELAY)


def _worker():
    return SimpleNamespace(
        cancelled=lambda: False,
        progress=SimpleNamespace(emit=lambda *_args: None),
    )


def _flush(turns: int = 6) -> None:
    for _ in range(turns):
        QCoreApplication.processEvents()


@pytest.fixture
def shown(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.files.clear()
    case = fx.frf_broadband_case()
    fx.register_series_file(window, "hammer", [case.input, *case.outputs.values()])
    window.show()
    qtbot.waitExposed(window)
    window.toolbar._set_mode("frf")
    manager = window.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["hammer"]
    window._refresh_analysis_candidates("frf")
    pane = state.panes[0]
    pane.input_source = H_IN
    pane.set_output_sources(list(GROUP))
    window._apply_frf_sources(state, pane_idx=0)
    capture = window._ultraview._capture
    # The Board is "open": automatic plot reasons capture instead of deferring.
    capture._sheet_visible_impl = lambda: True
    page = window._analysis_page("frf")
    ref = UltraViewRef("frf", state.view_id)
    capture.bind_canvas(page, ref)
    return window, state, pane, capture, page, ref


def _queue_group(win):
    captured = []
    win._analysis_jobs.submit_batch = lambda section, jobs, *, replace=False: (
        captured.extend(jobs) or len(jobs)
    )
    win.do_frf()
    return [(ctx, job(_worker())) for job, ctx in captured]


def _deliver(win, ctx, result):
    win._frf_coordinator._on_job_finished("frf", ctx, result)


def _publish(capture, ref, page, qtbot):
    _flush()
    qtbot.wait(30)
    return capture._try_publish_now(ref, page, "test-publish")


def test_a_group_in_flight_never_publishes_a_half_group(shown, qtbot):
    win, state, pane, capture, page, ref = shown
    results = _queue_group(win)
    assert len(results) == 3
    assert win.frf_group_in_flight(state.view_id) is True

    _deliver(win, *results[0])
    _flush()
    # One of three pairs is bound and drawn, but the round is not over:
    # the overview keeps the previous complete presentation.
    assert len(win.frf_bound_pair_keys(pane)) == 1
    assert _publish(capture, ref, page, qtbot) is False
    assert capture.store.get(ref) is None
    capture.request_capture(ref, page, "frf-plot")
    _flush()
    qtbot.wait(60)
    assert capture.store.get(ref) is None

    for ctx, result in results[1:]:
        _deliver(win, ctx, result)
    _flush()
    assert win.frf_group_in_flight(state.view_id) is False
    assert _publish(capture, ref, page, qtbot) is True
    record = capture.store.get(ref)
    assert record is not None and PreviewStore.image_valid(record.image)
    assert record.captured_digest == capture.current_digest_for(ref)
    payload = capture.presentation_payload_for(ref)
    frf = payload["panes"][0]["frf"]
    assert frf["output_sources"] == [list(key) for key in GROUP]
    assert frf["status"][0] == "已完成 3/3"
    assert len(frf["bound_pairs"]) == 3


def test_digest_covers_order_visibility_focus_and_status(shown, qtbot):
    win, state, pane, capture, page, ref = shown
    for ctx, result in _queue_group(win):
        _deliver(win, ctx, result)
    _flush()
    submitted = []
    win._analysis_jobs.submit_batch = lambda *a, **k: submitted.append(a) or 1
    win._analysis_jobs.submit = lambda *a, **k: submitted.append(a) or 1
    canvas = page.pane_canvas(0)
    base = capture.current_digest_for(ref)
    assert base is not None

    canvas._legend.visibility_toggled.emit(H_DELAY, False)
    hidden = capture.current_digest_for(ref)
    assert hidden != base

    canvas._legend.focus_requested.emit(H_HALF)
    focused = capture.current_digest_for(ref)
    assert focused not in (base, hidden)

    canvas._legend.visibility_toggled.emit(H_DELAY, True)
    canvas._legend.focus_requested.emit(H_2F)
    assert capture.current_digest_for(ref) == base

    # Display preferences never compute.
    assert submitted == []

    # A pending intent turns the picture into "上次结果": a different digest.
    win._on_frf_outputs_changed((H_HALF, H_2F, H_DELAY))
    payload = capture.presentation_payload_for(ref)
    assert payload["panes"][0]["frf"]["status"][0].startswith("上次结果")
    assert capture.current_digest_for(ref) != base
    assert submitted == []


def test_partial_success_digest_names_the_failed_pair(shown, qtbot):
    win, state, pane, capture, page, ref = shown
    results = _queue_group(win)
    _deliver(win, *results[0])
    _deliver(win, *results[2])
    ctx, _result = results[1]
    win._frf_coordinator._on_job_failed("frf", ctx, "注入失败")
    _flush()
    assert win.frf_group_in_flight(state.view_id) is False
    frf = capture.presentation_payload_for(ref)["panes"][0]["frf"]
    assert frf["status"][0].startswith("已完成 2/3")
    assert "注入失败" in frf["status"][1]
    assert len(frf["bound_pairs"]) == 2
    assert _publish(capture, ref, page, qtbot) is True


def test_capture_source_never_names_a_compute_entry():
    import inspect

    from mf4_analyzer.ui.main_window import ultraview_capture_coordinator as mod

    source = inspect.getsource(mod)
    for name in ("do_frf", "request_group", "_frf_group_candidates", "submit_batch"):
        assert name not in source
