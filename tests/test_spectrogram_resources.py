"""Exact FFT-vs-Time admission boundaries and resource release."""
from dataclasses import replace

import numpy as np
import pytest

import mf4_analyzer.spectrogram_resources as resources
from mf4_analyzer.signal.adaptive import resolve_auto_nfft
from mf4_analyzer.signal.spectrogram import (
    SpectrogramAnalyzer, SpectrogramBudgetError, SpectrogramParams,
    estimate_spectrogram, spectrogram_budget_advice,
)


PROBE_SAMPLES = 6_915_638
PROBE_PARAMS = SpectrogramParams(fs=16_000, nfft=8192, overlap=.80)


def test_exact_logged_shape_admission_and_overlap(monkeypatch):
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: 8 * 1024**3)
    broker = resources.SpectrogramResources()
    estimate, hold = broker.admit_compute(PROBE_SAMPLES, PROBE_PARAMS)

    with hold:
        assert (estimate.freq_bins, estimate.frames, estimate.hop) == (4097, 4218, 1638)
        assert estimate.amplitude_bytes == 69_124_584
        assert estimate.max_amplitude_bytes == 128 * 1024**2
    old = estimate_spectrogram(PROBE_SAMPLES, 8192, .8)
    assert not old.fits
    assert '80% 调至 79%' in spectrogram_budget_advice(old, fs=16_000)
    assert estimate_spectrogram(PROBE_SAMPLES, 8192, .79).fits
    assert not estimate_spectrogram(PROBE_SAMPLES, 4096, .8).fits


def test_low_memory_and_unknown_snapshot(monkeypatch, caplog):
    broker = resources.SpectrogramResources()
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: 2 * 1024**3)
    with pytest.raises(SpectrogramBudgetError) as low:
        broker.admit_compute(PROBE_SAMPLES, PROBE_PARAMS)
    assert low.value.estimate.max_amplitude_bytes < 64 * 1024**2
    assert '% 调至 ' in low.value.user_text

    monkeypatch.setattr(resources, "available_memory_bytes", lambda: None)
    with pytest.raises(SpectrogramBudgetError) as unknown:
        broker.admit_compute(PROBE_SAMPLES, PROBE_PARAMS)
    assert unknown.value.estimate.max_amplitude_bytes == 64 * 1024**2
    assert '64 MiB fallback' in caplog.text


def test_reservations_cover_concurrent_display_and_release_on_exception(monkeypatch):
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: 3 * 1024**3)
    broker = resources.SpectrogramResources()
    estimate, hold = broker.admit_compute(PROBE_SAMPLES, PROBE_PARAMS)
    with pytest.raises(RuntimeError, match='cancelled'):
        with hold:
            with pytest.raises(resources.SpectrogramDisplayBudgetError):
                broker.admit_display(estimate.amplitude_bytes, db=True, db_cache_hit=False, z_auto=True)
            raise RuntimeError('cancelled')

    with broker.admit_display(estimate.amplitude_bytes, db=True, db_cache_hit=False, z_auto=True):
        pass
    with broker.admit_compute(PROBE_SAMPLES, PROBE_PARAMS)[1]:
        pass


@pytest.mark.parametrize(('n_samples', 'n_frames'), [(32, 3), (33, 4)])
def test_exact_tail_and_budget_before_starts(monkeypatch, n_samples, n_frames):
    params = SpectrogramParams(fs=64, nfft=16, overlap=.5)
    time = np.arange(n_samples) / 64.0
    estimate = estimate_spectrogram(n_samples, 16, .5)
    assert estimate.frames == n_frames
    starts = SpectrogramAnalyzer._frame_starts

    def cannot_allocate(*_):
        pytest.fail("starts allocated before refusing amplitude budget")

    monkeypatch.setattr(SpectrogramAnalyzer, "_frame_starts", staticmethod(cannot_allocate))
    with pytest.raises(SpectrogramBudgetError):
        SpectrogramAnalyzer.compute(time, time, params, 'test',
                                   max_amplitude_bytes=estimate.amplitude_bytes - 1)
    with pytest.raises(ValueError, match='one-dimensional'):
        SpectrogramAnalyzer.compute(time[:, None], time, params, 'test',
                                   max_amplitude_bytes=0)
    monkeypatch.setattr(SpectrogramAnalyzer, "_frame_starts", staticmethod(starts))
    for cap in (estimate.amplitude_bytes, estimate.amplitude_bytes + 1):
        result = SpectrogramAnalyzer.compute(time, time, params, 'test', max_amplitude_bytes=cap)
        assert result.amplitude.shape == (9, n_frames)
        assert result.times[-1] == pytest.approx(time[-1] - 7.5 / 64)


def test_auto_shorter_selection_is_resolved_again():
    fs, window = 16_000, 1.5
    decision = resolve_auto_nfft(fs, PROBE_SAMPLES, window, .8, purpose='fft_time')
    estimate = estimate_spectrogram(PROBE_SAMPLES, decision.effective_nfft, .8,
                                    max_amplitude_bytes=10 * 1024**2)
    text = spectrogram_budget_advice(estimate, fs=fs, auto_window=window)
    samples = int(text.split('缩至 ')[1].split(' 个样本')[0].replace(',', ''))
    changed = resolve_auto_nfft(fs, samples, window, .8, purpose='fft_time')
    assert estimate_spectrogram(samples, changed.effective_nfft, .8,
                                max_amplitude_bytes=estimate.max_amplitude_bytes).fits
    assert '缺少有效采样率' in spectrogram_budget_advice(estimate, auto_window=window)
    assert '一帧也放不下' in spectrogram_budget_advice(replace(estimate, max_amplitude_bytes=1))


# -- Plan 2026-12-18 multichannel T1: Order / FRF share the in-flight ledger --


def test_admit_peak_shares_the_opening_snapshot_with_spectrogram_holds(monkeypatch):
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: 5 * 1024**3)
    broker = resources.SpectrogramResources()
    allowance = 1024**3  # available // 5
    estimate, spectro = broker.admit_compute(PROBE_SAMPLES, PROBE_PARAMS)
    held = broker.in_flight_bytes()
    assert 0 < held < allowance
    with pytest.raises(resources.AnalysisBudgetError) as refused:
        broker.admit_peak(allowance - held + 1, label="阶次 Acc_X")
    assert refused.value.needed == allowance - held + 1
    assert refused.value.remaining == allowance - held
    assert "阶次 Acc_X" in refused.value.user_text
    order = broker.admit_peak(allowance - held, label="阶次 Acc_X")
    assert broker.in_flight_bytes() == allowance
    order.release()
    spectro.release()
    assert broker.in_flight_bytes() == 0


def test_admit_peak_does_not_recharge_resident_bytes_from_a_fresh_snapshot(monkeypatch):
    available = {"bytes": 5 * 1024**3}
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: available["bytes"])
    broker = resources.SpectrogramResources()
    first = broker.admit_peak(512 * 1024**2, label="频响")
    # The first job's bytes became resident: the OS snapshot fell by them.
    available["bytes"] -= 512 * 1024**2
    # The ledger still charges the in-flight bytes against the *opening*
    # snapshot only, so they are not subtracted twice.
    second = broker.admit_peak(1024**3 - 512 * 1024**2, label="频响")
    first.release()
    second.release()
    assert broker.in_flight_bytes() == 0


def test_admit_peak_unknown_memory_and_unknown_size(monkeypatch, caplog):
    monkeypatch.setattr(resources, "available_memory_bytes", lambda: None)
    broker = resources.SpectrogramResources()
    with pytest.raises(resources.AnalysisBudgetError) as refused:
        broker.admit_peak(resources.UNKNOWN_MEMORY_ANALYSIS_BYTES + 1, label="阶次")
    assert refused.value.fallback
    assert "未能读取系统可用内存" in refused.value.user_text
    with broker.admit_peak(resources.UNKNOWN_MEMORY_ANALYSIS_BYTES, label="阶次"):
        pass
    with pytest.raises(resources.AnalysisBudgetError, match="无法估算"):
        broker.admit_peak(None, label="频响")
    with pytest.raises(ValueError):
        broker.admit_peak(-1, label="频响")
    with pytest.raises(TypeError):
        broker.admit_peak(True, label="频响")
    assert broker.in_flight_bytes() == 0


def test_cross_section_low_budget_refuses_before_compute_and_drains_to_zero(
    qtbot, monkeypatch,
):
    """Deferred jobs in two sections against one injected allowance.

    Only each section's queue head is prepared (holds a reservation); the
    refusal happens in ``prepare`` before the job's allocation runs; after
    the queues drain the in-flight ledger is back to zero.
    """
    import threading

    from mf4_analyzer.ui.analysis_jobs import (
        AnalysisJobService, AnalysisJobSkipped, DeferredAnalysisJob,
    )

    monkeypatch.setattr(resources, "available_memory_bytes", lambda: 500 * 1024**2)
    broker = resources.SpectrogramResources()   # allowance: 100 MiB
    service = AnalysisJobService()
    started, release = threading.Event(), threading.Event()
    computed, prepared, skipped, high_water = [], [], [], []

    def deferred(name, peak):
        def prepare():
            prepared.append(name)
            try:
                hold = broker.admit_peak(peak, label=name)
            except resources.AnalysisBudgetError as refused:
                raise AnalysisJobSkipped(refused.user_text) from refused
            high_water.append(broker.in_flight_bytes())

            def job(_worker):
                computed.append(name)
                if name == "fft-head":
                    started.set()
                    assert release.wait(2)
                return name
            return job, hold.release
        return DeferredAnalysisJob(prepare)

    def on_skipped(_section, ctx, reason):
        skipped.append((ctx, reason))

    service.skipped.connect(on_skipped)
    try:
        service.submit_batch("fft_time", [
            (deferred("fft-head", 60 * 1024**2), "fft-head"),
            (deferred("fft-next", 60 * 1024**2), "fft-next"),
        ])
        qtbot.waitUntil(started.is_set, timeout=1000)
        assert prepared == ["fft-head"]           # queued item not prepared yet
        service.submit_batch("order", [
            (deferred("order-big", 50 * 1024**2), "order-big"),
            (deferred("order-small", 30 * 1024**2), "order-small"),
        ])
        qtbot.waitUntil(lambda: "order-small" in computed, timeout=2000)
        assert "order-big" not in computed       # refused in prepare
        assert skipped and skipped[0][0] == "order-big"
        assert "当前可用额度 40.0 MiB" in skipped[0][1]
        release.set()
        qtbot.waitUntil(
            lambda: not service.is_busy("fft_time") and not service.is_busy("order"),
            timeout=3000,
        )
    finally:
        service.shutdown()
        service.deleteLater()
    assert computed.count("fft-next") == 1
    assert max(high_water) <= 100 * 1024**2
    assert broker.in_flight_bytes() == 0
