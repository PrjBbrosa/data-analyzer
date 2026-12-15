"""UI-neutral, non-mutating time preparation for analysis inputs.

This retains the existing index-based reconstruction policy, not interpolation.
Callers crop using original timestamps first and keep signal values unchanged.
Empty/single-point vectors pass through; malformed/non-finite time is rejected.
The returned float64 grid preserves length and the selection's physical origin.
With materialize=False, the original axis accompanies the planned rate/facts so
cache lookup and FFT-only callers need not allocate a grid they never consume.
"""
from __future__ import annotations

import numpy as np

from .io.file_data import build_time_axis_provenance, time_axis_spacing_stats
from .sampling_estimate import estimate_sampling
from .signal.spectrogram import DEFAULT_TIME_JITTER_TOLERANCE
from .signal.validation import SAMPLE_VALIDATION_BLOCK, SelectedSamples, count_nonfinite_samples


def select_spectrogram_samples(time, signal, time_range):
    """Describe an inclusive selection without copying its signal or clock."""
    if time_range is None or time is None:
        return time, signal
    if len(signal) != len(time):
        raise ValueError('signal and time must have the same length')
    lo, hi = time_range
    count, first, stop = 0, None, 0
    for start in range(0, len(time), SAMPLE_VALIDATION_BLOCK):
        axis = time[start:start + SAMPLE_VALIDATION_BLOCK]
        hits = (axis >= lo) & (axis <= hi)
        hit_count = int(np.count_nonzero(hits))
        if hit_count:
            if first is None:
                first = start + int(np.argmax(hits))
            stop = start + axis.size - int(np.argmax(hits[::-1]))
            count += hit_count
    if first is None:
        return time[:0], signal[:0]
    if stop - first == count:
        return time[first:stop], signal[first:stop]
    return (
        SelectedSamples(time, time, lo, hi, count, first, stop),
        SelectedSamples(signal, time, lo, hi, count, first, stop),
    )


def analysis_time_axis_needs_rebuild(time, fs, *, cancel_token=None):
    """Validate the original clock and check its spacing without building a grid."""
    axis = time if isinstance(time, SelectedSamples) else np.asarray(time)
    if axis.ndim != 1 or count_nonfinite_samples(axis, cancel_token=cancel_token):
        raise ValueError('分析时间轴必须是一维有限数值')
    if not np.isfinite(fs) or fs <= 0:
        raise ValueError('分析采样率必须为正有限数值')
    stats = time_axis_spacing_stats(axis, fs, cancel_token=cancel_token)
    return stats is not None and (stats[1] <= 0 or stats[0] > DEFAULT_TIME_JITTER_TOLERANCE)


def prepare_analysis_time_axis(
    time, fs, *, target_fs=None, time_source='column', materialize=True, default_fs=None,
):
    """Rebuild a non-uniform analysis axis as ``origin + arange(n) / fs``.

    ``fs`` is the rate the caller analyses at: the inspector's Fs field,
    seeded with the file's segment-mean estimate. It is used as is; the
    axis is never re-estimated here, so an edited Fs field takes effect
    (spec 2026-12-05 sampling-rate estimate D3). ``default_fs`` is the
    file's own estimate and only labels the provenance: ``segment_mean``
    when ``fs`` equals it (or it is unknown), ``specified_fs`` otherwise.
    ``target_fs`` forces a rebuild at that rate (``reason='manual'``).
    """
    axis = np.asarray(time, dtype=float)
    fs = float(fs)
    nonuniform = analysis_time_axis_needs_rebuild(axis, fs)
    if target_fs is not None:
        target_fs = float(target_fs)
        if not np.isfinite(target_fs) or target_fs <= 0:
            raise ValueError('分析采样率必须为正有限数值')
    if target_fs is None and not nonuniform:
        return axis, fs, None
    if target_fs is None:
        reason = 'auto_nonuniform'
        if _same_rate(fs, default_fs):
            # An untouched Fs field shows the file estimate rounded to its
            # display precision; analyse at the exact estimate.
            target_fs = fs if default_fs is None else float(default_fs)
            method = 'segment_mean'
        else:
            target_fs = fs
            method = 'specified_fs'
    else:
        reason = 'manual'
        method = 'specified_fs'
    provenance = analysis_rebuild_provenance(
        axis, fs, target_fs, reason=reason, time_source=time_source, method=method,
    )
    origin = float(axis[0]) if axis.size else 0.0
    rebuilt = origin + np.arange(axis.size, dtype=float) / target_fs if materialize else axis
    return rebuilt, target_fs, provenance


def analysis_rebuild_provenance(axis, fs, target_fs, *, reason, time_source, method=None,
                                estimate=None):
    """Describe reconstruction against the original timestamps of this selection."""
    if estimate is None:
        estimate = estimate_sampling(axis, include_drift=False)
    facts = build_time_axis_provenance(
        axis, fs, target_fs, reason=reason, original_time_source=time_source, method=method,
    ).to_dict()
    facts["scope"] = "analysis"
    facts["gap_count"] = estimate.gap_count if estimate.fs is not None else None
    return facts


# Inspector Fs fields keep two decimals (QDoubleSpinBox default), so a field
# seeded with 499.976 Hz reads back 499.98 Hz.
_FIELD_RESOLUTION_HZ = 0.01


def _same_rate(fs, default_fs):
    if default_fs is None:
        return True
    try:
        default = float(default_fs)
    except (TypeError, ValueError):
        return True
    if not np.isfinite(default) or default <= 0:
        return True
    return abs(float(fs) - default) <= _FIELD_RESOLUTION_HZ / 2 + 1e-9 * default
