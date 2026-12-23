"""Plan 2026-12-18 multichannel T1: Order and FRF reserve before allocating.

Both builders now hand the job service a ``DeferredAnalysisJob`` whose
``prepare`` reserves the conservative working set in the ledger shared with
FFT-vs-Time.  A refusal surfaces as a per-item skip with the needed/available
figures, the analyzer is never entered, and the ledger returns to zero.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

import mf4_analyzer.spectrogram_resources as resources
from mf4_analyzer.signal.order_cot import COTOrderAnalyzer
from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped, DeferredAnalysisJob
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx
from tests._helpers.analysis_views import edit_params
from tests.ui.test_multichannel_single_compute_gui_baseline import (
    _register_frf_source, _register_order_sources,
)


def _worker():
    return SimpleNamespace(
        cancelled=lambda: False,
        progress=SimpleNamespace(emit=lambda *_args: None),
    )


@pytest.fixture
def win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    return window


def _low_memory(monkeypatch, available_bytes):
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: available_bytes)


def _order_built(win):
    case = fx.constant_speed_order_case()
    owner = _register_order_sources(win, case)
    edit_params(win, "order", {"fs": fx.ORDER_SIGNAL_FS})
    built = win._build_order_job(0, owner["vib_60hz"], "vib_60hz", ("speed", "n_motor"),
                                 warn=False)
    assert built is not None
    return built


def test_order_job_is_deferred_and_refused_before_cot_allocates(win, monkeypatch):
    job, _ctx = _order_built(win)
    assert isinstance(job, DeferredAnalysisJob)

    def must_not_run(*_args, **_kwargs):
        pytest.fail("COT compute entered despite the budget refusal")

    monkeypatch.setattr(COTOrderAnalyzer, "compute", staticmethod(must_not_run))
    _low_memory(monkeypatch, 5 * 1024**2)  # 1 MiB allowance
    with pytest.raises(AnalysisJobSkipped) as refused:
        job.prepare()
    assert "阶次 vib_60hz" in str(refused.value)
    assert "当前可用额度 1.0 MiB" in str(refused.value)
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def test_order_job_reserves_while_running_and_releases_after(win, monkeypatch):
    job, _ctx = _order_built(win)
    seen = []
    real_compute = COTOrderAnalyzer.compute

    def observing(*args, **kwargs):
        seen.append(resources.spectrogram_resources.in_flight_bytes())
        return real_compute(*args, **kwargs)

    monkeypatch.setattr(COTOrderAnalyzer, "compute", staticmethod(observing))
    result = job(_worker())
    assert seen and seen[0] > 0
    assert resources.spectrogram_resources.in_flight_bytes() == 0
    peak = result.orders[int(np.argmax(result.amplitude.mean(axis=0)))]
    assert peak == pytest.approx(3.0, abs=1e-9)


def test_order_budget_refusal_reaches_the_order_pane_as_a_warning(win, monkeypatch, qtbot):
    built = _order_built(win)
    _low_memory(monkeypatch, 5 * 1024**2)
    toasts = []
    monkeypatch.setattr(win, "toast", lambda msg, level="info": toasts.append((msg, level)))
    win._order_outcome = None
    win._start_order_batch([built])
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"), timeout=2000)
    assert any("当前可用额度" in msg and level == "warning" for msg, level in toasts), toasts
    assert "当前可用额度" in win.statusBar.currentMessage()
    assert win._analysis_jobs.progress_token("order") is None
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def _frf_candidate(win, output="resp_2f"):
    state = _register_frf_source(win, fx.frf_broadband_case())
    pane = state.panes[0]
    pane.input_source = ("hammer", "Hammer_Force")
    pane.output_source = ("hammer", output)
    return state, win._build_frf_candidate(state, 0)


def test_frf_job_is_deferred_and_refused_before_compute(win, monkeypatch):
    _state, candidate = _frf_candidate(win)
    job = candidate["job"]
    assert isinstance(job, DeferredAnalysisJob)

    def must_not_run(*_args, **_kwargs):
        pytest.fail("compute_frf entered despite the budget refusal")

    monkeypatch.setattr("mf4_analyzer.ui.main_window._frf_mixin.compute_frf", must_not_run)
    _low_memory(monkeypatch, 1024)  # 204 B allowance
    with pytest.raises(AnalysisJobSkipped, match="频响 resp_2f/Hammer_Force"):
        job.prepare()
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def test_frf_budget_refusal_is_reported_as_this_pairs_failure(win, monkeypatch, qtbot):
    _state, candidate = _frf_candidate(win)
    _low_memory(monkeypatch, 1024)
    failures = []

    def record(context, issue):
        failures.append((context["output_source"], str(issue)))

    win._frf_coordinator.failed.connect(record)
    assert win._frf_coordinator.request(candidate) is True
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("frf"), timeout=2000)
    assert len(failures) == 1
    assert failures[0][0] == ("hammer", "resp_2f")
    assert "当前可用额度" in failures[0][1]
    assert resources.spectrogram_resources.in_flight_bytes() == 0


def test_frf_job_result_is_unchanged_by_admission(win):
    case = fx.frf_broadband_case()
    _state, candidate = _frf_candidate(win, "resp_half")
    result = candidate["job"](_worker())
    np.testing.assert_allclose(np.abs(result.transfer), fx.FRF_GAINS["resp_half"], rtol=1e-12)
    assert result.frequencies.size == int(case.fs * fx.FRF_T_WIN_S) // 2 + 1
    assert resources.spectrogram_resources.in_flight_bytes() == 0
