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
