"""Contract for ``mf4_analyzer.sampling_estimate`` (spec 2026-12-05 D1)."""
from __future__ import annotations

import subprocess
import sys

import numpy as np
import pytest

from mf4_analyzer import sampling_estimate as se


def _burst_clock(n=6001):
    """Receive stamps at 1/1/4 ms around a 2 ms source: median 1 ms, mean 2 ms."""
    pattern = np.array([0.001, 0.001, 0.004])
    dt = np.resize(pattern, n - 1)
    return np.concatenate([[0.0], np.cumsum(dt)])


def test_strictly_uniform_clock_is_uniform_at_its_rate():
    time = np.arange(10_000) / 500.0
    est = se.estimate_sampling(time)
    assert est.kind == "uniform"
    assert est.fs == pytest.approx(500.0, rel=1e-12)
    assert est.gap_count == 0
    assert est.drift_periods == pytest.approx(0.0, abs=1e-6)


def test_burst_clock_reads_the_mean_rate_not_the_median():
    est = se.estimate_sampling(_burst_clock())
    assert est.kind == "jittered"
    assert est.fs == pytest.approx(500.0, rel=1e-9)
    assert est.median_fs == pytest.approx(1000.0, rel=1e-9)
    assert est.dt_p1_ms == pytest.approx(1.0)
    assert est.dt_p99_ms == pytest.approx(4.0)


def test_large_drift_is_only_a_diagnostic():
    """Spec §0: stamp spread is error. A clock far off its endpoint line stays jittered."""
    rng = np.random.default_rng(7)
    dt = np.concatenate([np.full(3000, 0.002), np.full(3000, 0.004)])
    dt = dt * (1.0 + 0.05 * rng.standard_normal(dt.size))
    time = np.concatenate([[0.0], np.cumsum(dt)])
    est = se.estimate_sampling(time)
    assert est.drift_periods > 100
    assert est.kind == "jittered"
    assert est.fs == pytest.approx((time.size - 1) / (time[-1] - time[0]))


def test_gap_is_left_out_of_the_span():
    left = np.arange(1000) / 500.0
    right = left[-1] + 5.0 + np.arange(1000) / 500.0
    est = se.estimate_sampling(np.concatenate([left, right]))
    assert est.kind == "gapped"
    assert est.gap_count == 1
    assert est.max_gap_s == pytest.approx(5.0)
    assert est.fs == pytest.approx(500.0, rel=1e-9)


def test_gap_threshold_is_eight_median_intervals():
    base = np.arange(200) / 100.0
    under = np.concatenate([base, base[-1] + 0.079 + np.arange(200) / 100.0])
    over = np.concatenate([base, base[-1] + 0.081 + np.arange(200) / 100.0])
    assert se.estimate_sampling(under).gap_count == 0
    assert se.estimate_sampling(over).gap_count == 1


@pytest.mark.parametrize("size", (65_536, 65_537, 131_103))
def test_bounded_rate_matches_sample_percentile_and_segment_mean(size):
    rng = np.random.default_rng(119)
    intervals = rng.uniform(.001, .002, size=size - 1)
    intervals[65_534:65_537] = .06
    time = np.concatenate(([25.0], 25.0 + np.cumsum(intervals)))
    actual_intervals = np.diff(time)
    expected = se.estimate_sampling(time)
    actual = se.bounded_segment_mean(time, actual_intervals.min(), actual_intervals.max())
    assert actual == (expected.fs, expected.gap_count)

@pytest.mark.parametrize(
    "time",
    [
        np.array([]),
        np.array([1.0]),
        np.array([0.0, 0.1, 0.1, 0.2]),
        np.array([0.0, 0.2, 0.1]),
        np.array([0.0, np.nan, 0.2]),
        np.zeros((2, 3)),
    ],
)
def test_unusable_clocks_are_unknown(time):
    est = se.estimate_sampling(time)
    assert est.kind == "unknown"
    assert est.fs is None
    assert se.estimated_fs(time, fallback=12.5) == 12.5


def test_uniform_tolerance_matches_the_spectrogram_constant():
    from mf4_analyzer.signal.spectrogram import DEFAULT_TIME_JITTER_TOLERANCE

    assert se.UNIFORM_TOLERANCE == DEFAULT_TIME_JITTER_TOLERANCE


def test_module_imports_only_numpy():
    code = (
        "import sys; import mf4_analyzer.sampling_estimate; "
        "bad = [m for m in ('pandas', 'PyQt5', 'asammdf', 'scipy') if m in sys.modules]; "
        "print(','.join(bad))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""
