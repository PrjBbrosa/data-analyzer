"""GUI-free batch signal preprocessing with explicit effective facts.

The stage order is part of the public batch recipe contract::

    time range -> finite cleanup -> scale/offset -> remove mean
    -> anti-aliased sampling -> user filter

RPM and X-channel values, when supplied, follow only the alignment stages
(range, finite cleanup, and sampling).  Target-signal gain, de-meaning, and
the user filter must never be applied to either aligned companion.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
from typing import Any, Mapping

import numpy as np

from .signal.filters import FilterSpec, apply as apply_filter, nyquist_guard
from .signal.validation import require_finite_samples


_SAMPLE_MODES = frozenset({"original", "target_fs", "decimate"})
_ANTI_ALIAS_ORDER = 8
_ANTI_ALIAS_NYQUIST_FRACTION = 0.9


@dataclass(frozen=True)
class BatchPreprocessResult:
    """One aligned, fully preprocessed batch target.

    ``pre_filter_signal`` is the signal immediately before the final user
    filter.  TimeDomain export uses it to retain the existing
    original/filtered two-series presentation without applying the filter to
    RPM or X.  ``rpm`` and ``x_values`` are already aligned to ``time``
    whenever sampling changed the target axis.
    """

    signal: np.ndarray
    time: np.ndarray
    effective_fs: float | None
    rpm: np.ndarray | None
    x_values: np.ndarray | None
    pre_filter_signal: np.ndarray
    requested: dict[str, Any]
    effective: dict[str, Any]
    warnings: tuple[str, ...]


def _as_vector(name: str, values) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise ValueError(f"{name} must be a 1-D array")
    return array


def _finite_number(value: Any) -> bool:
    if isinstance(value, (bool, np.bool_)):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _positive_number(value: Any) -> bool:
    return _finite_number(value) and float(value) > 0.0


def time_request_needs_rate(params: Mapping[str, Any] | None) -> bool:
    """True when the request resamples or filters and therefore needs Fs.

    An original time export can keep the supplied clock without a rate.
    Spectrum, decimation, a new target rate, and the user filter cannot.
    """

    params = params or {}
    time_preprocess = params.get("time_preprocess") or {}
    if not isinstance(time_preprocess, Mapping):
        return True
    mode = str(time_preprocess.get("sample_mode", "original") or "original").strip().lower()
    if mode != "original":
        return True
    filter_raw = params.get("filter") or {}
    if not isinstance(filter_raw, Mapping):
        return True
    return bool(filter_raw.get("enabled", False))


def _time_range_mask(time: np.ndarray, time_range) -> np.ndarray:
    if time_range is None:
        return np.ones(len(time), dtype=bool)
    valid_shape = (
        isinstance(time_range, (tuple, list, np.ndarray))
        and not isinstance(time_range, (str, bytes))
        and len(time_range) == 2
    )
    if not valid_shape:
        raise ValueError("time_range requires [start, end]")
    lo, hi = time_range
    if not (_finite_number(lo) and _finite_number(hi) and float(lo) < float(hi)):
        raise ValueError("time_range requires finite start < end")
    return (time >= float(lo)) & (time <= float(hi))


def _sampling_request(time_preprocess: Mapping[str, Any], fs: float):
    mode = str(time_preprocess.get("sample_mode", "original") or "original")
    mode = mode.strip().lower()
    if mode not in _SAMPLE_MODES:
        raise ValueError(
            "sample_mode must be one of original, target_fs, or decimate"
        )

    if mode == "original":
        return mode, fs, 1

    if mode == "target_fs":
        target_fs = time_preprocess.get("target_fs")
        if not _positive_number(target_fs):
            raise ValueError("target_fs must be finite and > 0")
        target_fs = float(target_fs)
        if target_fs > fs * (1.0 + 1e-12):
            raise ValueError(
                "upsampling is disabled; target_fs must not exceed source fs"
            )
        return mode, target_fs, 1

    factor = time_preprocess.get("decimation_factor", 1)
    if (
        isinstance(factor, (bool, np.bool_))
        or not isinstance(factor, (int, np.integer))
        or int(factor) < 1
    ):
        raise ValueError("decimation_factor must be a positive integer")
    factor = int(factor)
    return mode, fs / factor, factor


def _uniform_grid(start: float, stop: float, fs: float) -> np.ndarray:
    span = float(stop) - float(start)
    count = int(np.floor(span * float(fs) + 1e-9)) + 1
    if count < 2:
        raise ValueError("sampling leaves fewer than 2 output samples")
    return float(start) + np.arange(count, dtype=float) / float(fs)


def _regularize_for_antialias(
    time: np.ndarray,
    signal: np.ndarray,
    rpm: np.ndarray | None,
    x_values: np.ndarray | None,
    fs: float,
):
    """Put aligned values on the declared source-Fs grid before filtering.

    Finite cleanup can remove individual rows and measurement timestamps can
    contain small jitter.  The FFT-domain anti-alias filter requires a uniform
    grid, so interpolate those gaps on the declared source time base first.
    This is not user-visible upsampling: the final grid is still no faster than
    the source Fs and is immediately reduced to the requested output rate.
    """

    expected_dt = 1.0 / float(fs)
    dt = np.diff(time)
    tolerance = max(1e-12, abs(expected_dt) * 1e-6)
    if len(dt) and np.all(np.abs(dt - expected_dt) <= tolerance):
        return time, signal, rpm, x_values, False

    regular_time = _uniform_grid(time[0], time[-1], fs)
    regular_signal = np.interp(regular_time, time, signal)
    regular_rpm = (
        None if rpm is None else np.interp(regular_time, time, rpm)
    )
    regular_x_values = (
        None
        if x_values is None
        else np.interp(regular_time, time, x_values)
    )
    return regular_time, regular_signal, regular_rpm, regular_x_values, True


def _anti_aliased_downsample(
    signal: np.ndarray,
    time: np.ndarray,
    fs: float,
    target_fs: float,
    rpm: np.ndarray | None,
    x_values: np.ndarray | None,
):
    source_time, source_signal, source_rpm, source_x_values, regularized = (
        _regularize_for_antialias(time, signal, rpm, x_values, fs)
    )
    new_time = _uniform_grid(time[0], time[-1], target_fs)
    cutoff = (
        0.5 * float(target_fs) * _ANTI_ALIAS_NYQUIST_FRACTION
    )
    anti_alias_spec, message = nyquist_guard(
        FilterSpec("low", order=_ANTI_ALIAS_ORDER, cutoff=cutoff),
        fs,
    )
    filtered_signal = apply_filter(source_signal, anti_alias_spec, fs)
    sampled_signal = np.interp(new_time, source_time, filtered_signal)

    sampled_rpm = None
    if source_rpm is not None:
        # This filter is intrinsic to RPM's own sampling conversion.  It is
        # deliberately separate from the target signal's final user filter.
        filtered_rpm = apply_filter(source_rpm, anti_alias_spec, fs)
        sampled_rpm = np.interp(new_time, source_time, filtered_rpm)

    sampled_x_values = None
    if source_x_values is not None:
        filtered_x_values = apply_filter(
            source_x_values, anti_alias_spec, fs,
        )
        sampled_x_values = np.interp(
            new_time, source_time, filtered_x_values,
        )

    facts = {
        "enabled": True,
        "method": "fft_butterworth",
        "spec": anti_alias_spec.to_dict(),
        "regularized_input": bool(regularized),
    }
    warnings = [message] if message else []
    return (
        sampled_signal,
        new_time,
        sampled_rpm,
        sampled_x_values,
        facts,
        warnings,
    )


def preprocess_batch_signal(
    signal,
    time,
    fs: float,
    params: Mapping[str, Any] | None,
    *,
    rpm=None,
    x_values=None,
    nonfinite_policy="drop",
) -> BatchPreprocessResult:
    """Apply the canonical batch preprocessing pipeline.

    Upsampling is intentionally rejected.  ``target_fs`` and ``decimate``
    both use the repository's zero-phase FFT-domain low-pass filter before
    interpolation onto a new uniform grid; neither path is a simple slice.
    ``drop`` retains the standalone legacy helper contract. Product runners
    explicitly use ``reject`` for calculations and ``preserve`` for original
    time exports; gaps must never silently disappear before spectral checks.
    """

    if nonfinite_policy not in {"drop", "reject", "preserve"}:
        raise ValueError("unknown nonfinite_policy")

    if params is None:
        params = {}
    if not isinstance(params, Mapping):
        raise TypeError("params must be a mapping")

    signal_arr = _as_vector("signal", signal)
    if time is None:
        time_arr = np.arange(len(signal_arr), dtype=float) / fs
    else:
        time_arr = _as_vector("time", time)
    if len(signal_arr) != len(time_arr):
        raise ValueError(
            f"signal and time length mismatch: {len(signal_arr)} vs {len(time_arr)}"
        )

    rpm_arr = None
    if rpm is not None:
        rpm_arr = _as_vector("rpm", rpm)
        if len(rpm_arr) != len(signal_arr):
            raise ValueError(
                "signal, time, and rpm must have the same length before "
                "preprocessing"
            )

    x_values_arr = None
    if x_values is not None:
        x_values_arr = _as_vector("x_values", x_values)
        if len(x_values_arr) != len(signal_arr):
            raise ValueError(
                "x_values must have the same length as signal and time before "
                "preprocessing"
            )

    time_preprocess_raw = params.get("time_preprocess") or {}
    if not isinstance(time_preprocess_raw, Mapping):
        raise TypeError("time_preprocess must be a mapping")
    time_preprocess = dict(time_preprocess_raw)
    filter_raw = params.get("filter") or {}
    if not isinstance(filter_raw, Mapping):
        raise TypeError("filter must be a mapping")
    requested_filter = deepcopy(dict(filter_raw))
    rate_required = time_request_needs_rate({
        "time_preprocess": time_preprocess,
        "filter": filter_raw,
    })
    if not _positive_number(fs):
        if rate_required or time is None:
            raise ValueError("fs must be finite and > 0")
        fs = None
    else:
        fs = float(fs)

    requested = {
        "time_range": deepcopy(params.get("time_range")),
        "time_preprocess": deepcopy(time_preprocess),
        "filter": requested_filter,
    }
    warnings: list[str] = []
    input_samples = len(signal_arr)

    # 1. Time range.
    if nonfinite_policy != "drop":
        require_finite_samples(time_arr, "time")
    range_mask = _time_range_mask(time_arr, params.get("time_range"))
    signal_arr = signal_arr[range_mask]
    time_arr = time_arr[range_mask]
    if rpm_arr is not None:
        rpm_arr = rpm_arr[range_mask]
    if x_values_arr is not None:
        x_values_arr = x_values_arr[range_mask]
    after_time_range_samples = len(signal_arr)

    if nonfinite_policy != "drop":
        if rpm_arr is not None:
            require_finite_samples(rpm_arr, "rpm")
        if x_values_arr is not None:
            require_finite_samples(x_values_arr, "X")
        transforms_gaps = (
            bool(time_preprocess.get("remove_mean", False))
            or str(time_preprocess.get("sample_mode", "original")) != "original"
            or bool(filter_raw.get("enabled", False))
        )
        if nonfinite_policy == "reject" or transforms_gaps:
            require_finite_samples(signal_arr)

    # 2. Finite cleanup.  Include both aligned companions in the same mask so
    # no downstream consumer receives arrays for different physical rows.
    finite_mask = np.isfinite(time_arr) & np.isfinite(signal_arr)
    if rpm_arr is not None:
        finite_mask &= np.isfinite(rpm_arr)
    if x_values_arr is not None:
        finite_mask &= np.isfinite(x_values_arr)
    finite_samples_dropped = int(len(signal_arr) - np.count_nonzero(finite_mask))
    if nonfinite_policy == "preserve":
        if finite_samples_dropped:
            warnings.append(f"保留 {finite_samples_dropped} 个信号缺口，未补值或删除采样点")
        finite_mask = np.ones(len(signal_arr), dtype=bool)
        finite_samples_dropped = 0
    signal_arr = signal_arr[finite_mask]
    time_arr = time_arr[finite_mask]
    if rpm_arr is not None:
        rpm_arr = rpm_arr[finite_mask]
    if x_values_arr is not None:
        x_values_arr = x_values_arr[finite_mask]
    if len(signal_arr) < 1 or (
        len(signal_arr) < 2 and (nonfinite_policy != "preserve" or rate_required)
    ):
        raise ValueError("fewer than 2 finite aligned samples remain")
    if finite_samples_dropped:
        warnings.append(
            f"removed {finite_samples_dropped} non-finite aligned sample(s)"
        )

    # 3. Scale/offset.
    scale = time_preprocess.get("scale", 1.0)
    offset = time_preprocess.get("offset", 0.0)
    if not _finite_number(scale):
        raise ValueError("time_preprocess.scale must be finite")
    if not _finite_number(offset):
        raise ValueError("time_preprocess.offset must be finite")
    scale = float(scale)
    offset = float(offset)
    signal_arr = signal_arr * scale + offset

    # 4. Remove mean, after gain and offset by contract.
    remove_mean = bool(time_preprocess.get("remove_mean", False))
    if remove_mean:
        signal_arr = signal_arr - float(np.mean(signal_arr))

    # 5. Sampling, including independent RPM and X anti-alias paths.
    if fs is None:
        mode, target_fs, decimation_factor = "original", None, 1
        anti_alias = {
            "enabled": False,
            "method": None,
            "spec": None,
            "regularized_input": False,
        }
    else:
        mode, target_fs, decimation_factor = _sampling_request(time_preprocess, fs)
    downsampling = fs is not None and target_fs < fs * (1.0 - 1e-12)
    filter_enabled = bool(filter_raw.get("enabled", False))
    clock = None
    if filter_enabled:
        from .analysis_signal_prepare import classify_filter_clock

        clock = classify_filter_clock(time_arr, fs)
        if not clock.admitted:
            raise ValueError(clock.reason)
    sampling_gaps = {}
    if downsampling and not filter_enabled:
        from .sampling_estimate import estimate_sampling

        estimate = estimate_sampling(time_arr)
        if estimate.gap_count:
            sampling_gaps = {"gap_count": estimate.gap_count, "max_gap_s": estimate.max_gap_s}
            warnings.append(f"降采样跨越 {estimate.gap_count} 处记录断档，断档内为插值点")
    if downsampling:
        if np.any(np.diff(time_arr) <= 0.0):
            raise ValueError(
                "sampling requires a strictly increasing aligned time axis"
            )
        (
            signal_arr,
            time_arr,
            rpm_arr,
            x_values_arr,
            anti_alias,
            sampling_warnings,
        ) = _anti_aliased_downsample(
            signal_arr,
            time_arr,
            fs,
            target_fs,
            rpm_arr,
            x_values_arr,
        )
        warnings.extend(sampling_warnings)
    else:
        target_fs = fs
        anti_alias = {
            "enabled": False,
            "method": None,
            "spec": None,
            "regularized_input": False,
        }

    pre_filter_signal = np.asarray(signal_arr, dtype=float).copy()

    # 6. Final user filter.  It is guarded against the *effective* Nyquist.
    filter_state = deepcopy(dict(filter_raw))
    if clock is not None:
        filter_fs = float(target_fs if downsampling else clock.fs)
        requested_spec = FilterSpec.from_dict(filter_state.get("spec") or {})
        effective_spec, message = nyquist_guard(requested_spec, filter_fs)
        filter_state["spec"] = effective_spec.to_dict()
        filter_state["clock"] = clock.provenance()
        if downsampling:
            filter_state["effective_fs"] = filter_fs
        signal_arr = apply_filter(signal_arr, effective_spec, filter_fs)
        if message:
            warnings.append(message)
        if clock.kind == "jittered":
            timing_note = (f"降采样后按 {filter_fs:.2f} Hz 滤波" if downsampling else
                           f"已按平均采样率 {filter_fs:.2f} Hz 逐样本滤波")
            warnings.append(
                f"时间戳抖动 {clock.dt_p1_ms:.2g}–{clock.dt_p99_ms:.2g} ms，{timing_note}"
            )
    else:
        filter_state["enabled"] = False

    sampling_facts = {
        "mode": mode,
        "source_fs": fs,
        "requested_target_fs": (
            float(time_preprocess.get("target_fs"))
            if mode == "target_fs" and _positive_number(
                time_preprocess.get("target_fs")
            )
            else None
        ),
        "decimation_factor": decimation_factor,
        "effective_fs": None if target_fs is None else float(target_fs),
        "anti_alias": anti_alias,
        **sampling_gaps,
    }
    effective = {
        "input_samples": input_samples,
        "after_time_range_samples": after_time_range_samples,
        "finite_samples_dropped": finite_samples_dropped,
        "nonfinite_policy": nonfinite_policy,
        "output_samples": len(signal_arr),
        "scale": scale,
        "offset": offset,
        "remove_mean": remove_mean,
        "sampling": sampling_facts,
        "filter": filter_state,
        "effective_fs": None if target_fs is None else float(target_fs),
    }
    if x_values_arr is not None:
        effective["x_channel_aligned"] = True
    from .analysis_signal_prepare import batch_stage_facts
    effective["prepare"] = batch_stage_facts(
        pair_alignment=params.get("pair_alignment"),
    )

    return BatchPreprocessResult(
        signal=np.asarray(signal_arr, dtype=float),
        time=np.asarray(time_arr, dtype=float),
        effective_fs=None if target_fs is None else float(target_fs),
        rpm=(None if rpm_arr is None else np.asarray(rpm_arr, dtype=float)),
        x_values=(
            None
            if x_values_arr is None
            else np.asarray(x_values_arr, dtype=float)
        ),
        pre_filter_signal=pre_filter_signal,
        requested=requested,
        effective=effective,
        warnings=tuple(warnings),
    )


__all__ = [
    "BatchPreprocessResult",
    "preprocess_batch_signal",
    "time_request_needs_rate",
]
