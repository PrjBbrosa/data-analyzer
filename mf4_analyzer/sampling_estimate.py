"""Estimate one sampling rate from acquisition time stamps.

Measured files stamp each record when it was logged, not when the source
sampled it. CAN/XCP/CCP receive times jitter by whole periods around a
periodic source task; the spread is recording error, not a variable rate
(user decision 2026-12-05, spec
docs/analyzer/specs/2026-12-05-sampling-rate-estimate-spec.md §0). The right
model is "records are evenly spaced, stamps are noisy": the rate is the mean
over the recording, ``(n - 1) / span``, with recording gaps left out of the
span. The median interval is not the period on such clocks (2.W04: median
1.948 ms, mean period 2.000 ms, a +2.66% Fs bias).

Pure NumPy. Imported by ``io.file_data`` and the analysis layers, so it must
not pull pandas, Qt or optional readers into ``sys.modules``.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# A step longer than this many median intervals is a recording gap. Same
# definition as the shared-axis v2 alignment (§4.2) and the time filter.
GAP_FACTOR = 8.0
# Relative tolerance for "every interval equals the period". Same value as
# ``signal.spectrogram.DEFAULT_TIME_JITTER_TOLERANCE``; kept here so this
# module stays import-light (a test pins the two equal).
UNIFORM_TOLERANCE = 1e-3
_BLOCK = 65536


@dataclass(frozen=True)
class SamplingEstimate:
    """One time column's rate and the facts behind it.

    ``kind`` is ``uniform`` (every interval within ``UNIFORM_TOLERANCE`` of
    the period), ``jittered`` (stamps spread, no gap), ``gapped`` (at least
    one recording gap; ``fs`` is the mean inside the segments) or
    ``unknown`` (fewer than two stamps, non-finite or non-increasing
    stamps; ``fs`` is ``None``). ``drift_periods`` is diagnostic only and
    never decides anything.
    """

    kind: str
    fs: float | None
    median_fs: float | None = None
    gap_count: int = 0
    max_gap_s: float = 0.0
    drift_periods: float = 0.0
    dt_p1_ms: float = 0.0
    dt_p99_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "fs": None if self.fs is None else float(self.fs),
            "median_fs": None if self.median_fs is None else float(self.median_fs),
            "gap_count": int(self.gap_count),
            "max_gap_s": float(self.max_gap_s),
            "drift_periods": float(self.drift_periods),
            "dt_p1_ms": float(self.dt_p1_ms),
            "dt_p99_ms": float(self.dt_p99_ms),
        }


UNKNOWN = SamplingEstimate("unknown", None)


def _segment_drift(time_f, start, stop) -> float:
    """Largest distance, in this segment's mean periods, from its endpoint line."""
    count = stop - start
    if count < 3:
        return 0.0
    t0 = float(time_f[start])
    mean_dt = (float(time_f[stop - 1]) - t0) / (count - 1)
    if mean_dt <= 0:
        return 0.0
    worst = 0.0
    for lo in range(start, stop, _BLOCK):
        hi = min(lo + _BLOCK, stop)
        line = t0 + np.arange(lo - start, hi - start, dtype=np.float64) * mean_dt
        worst = max(worst, float(np.max(np.abs(time_f[lo:hi] - line))))
    return worst / mean_dt


def estimate_sampling(time, *, include_drift=True) -> SamplingEstimate:
    """Mean sampling rate of ``time``, ignoring recording gaps.

    The stamps are split at intervals longer than ``GAP_FACTOR`` times the
    median interval. ``fs = sum(n_seg - 1) / sum(span_seg)``: the mean
    interval inside the segments. Single-record segments contribute
    nothing. Nothing is refused for drift: see the module docstring.
    Callers that only need clock and gap facts can skip the drift probe.
    """
    time_f = np.asarray(time, dtype=np.float64)
    if time_f.ndim != 1 or time_f.shape[0] < 2 or not np.all(np.isfinite(time_f)):
        return UNKNOWN
    dt = np.diff(time_f)
    if np.any(dt <= 0):
        return UNKNOWN
    p1, median, p99 = (float(v) for v in np.percentile(dt, [1.0, 50.0, 99.0]))
    gap_mask = dt > GAP_FACTOR * median
    gap_idx = np.flatnonzero(gap_mask)
    # Segment boundaries in record indices: [0, g0+1), [g0+1, g1+1), ...
    bounds = [0, *(int(i) + 1 for i in gap_idx), int(time_f.shape[0])]
    intervals = 0
    span = 0.0
    drift = 0.0
    for start, stop in zip(bounds[:-1], bounds[1:]):
        if stop - start < 2:
            continue
        intervals += stop - start - 1
        span += float(time_f[stop - 1] - time_f[start])
        if include_drift:
            drift = max(drift, _segment_drift(time_f, start, stop))
    if intervals == 0 or span <= 0:
        return UNKNOWN
    fs = intervals / span
    facts = dict(
        median_fs=1.0 / median,
        gap_count=int(gap_idx.size),
        max_gap_s=float(np.max(dt[gap_mask])) if gap_idx.size else 0.0,
        drift_periods=drift,
        dt_p1_ms=p1 * 1e3,
        dt_p99_ms=p99 * 1e3,
    )
    if gap_idx.size:
        return SamplingEstimate("gapped", fs, **facts)
    period = 1.0 / fs
    if float(np.max(np.abs(dt - period))) <= UNIFORM_TOLERANCE * period:
        return SamplingEstimate("uniform", fs, **facts)
    return SamplingEstimate("jittered", fs, **facts)


def estimated_fs(time, fallback=None):
    """``estimate_sampling(time).fs``, or ``fallback`` when the clock is unusable."""
    fs = estimate_sampling(time).fs
    return fallback if fs is None else fs
