"""Selection-local rate for analysis. Acquisition sampling facts remain immutable."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
from threading import Lock
import weakref

import numpy as np

from .sampling_estimate import bounded_segment_mean, estimate_sampling
from .signal.numeric_precision import integers_exact_in_float64
from .signal.spectrogram import DEFAULT_TIME_JITTER_TOLERANCE
from .signal.validation import check_sample_validation_cancelled, sample_blocks, sample_spacing_stats


@dataclass(frozen=True)
class NativeAnalysisClock:
    fs: float | None
    method: str
    reason: str
    index_start: int
    index_stop: int
    cache_policy: str
    first: float | None = None
    last: float | None = None
    quality: str = "finite"

    @property
    def count(self):
        return self.index_stop - self.index_start


def _blocked(reason, start=0, stop=0, quality="time"):
    return NativeAnalysisClock(None, "rejected", reason, start, stop, "", quality=quality)


# Keep scalar facts only. The weak reference also disambiguates address reuse
# after closing a file or replacing an axis while an older job is finishing.
_CLOCK_LIMIT = 128
_clocks = OrderedDict()
_clock_lock = Lock()


def _selected_clock(t, sampling, segments, source_id, axis_id, revision, start, stop, cancel_check):
    check_sample_validation_cancelled(cancel_check)
    if t.ndim != 1:
        return _blocked("分析时间轴必须是一维数组")
    if len(segments) > 1 or start is None or stop is None:
        return _blocked("native 复位或分段时间轴不能按序号合成一根分析轴", quality="gap")
    if t.size < 2:
        issue = "单点通道" if getattr(sampling, "basis", "") == "single_point" else "所选区间样本不足"
        return _blocked(f"{issue}，至少需要 2 个有效样本", start, stop, "short")
    if getattr(sampling, "axis_kind", None) != "time":
        return _blocked("非时间轴，无法确定采样率", start, stop)
    known = sampling.status == "known" and sampling.fs_hz is not None
    if known and (not math.isfinite(sampling.fs_hz) or sampling.fs_hz <= 0):
        return _blocked("采样率必须为有限正数", start, stop)
    if not known and sampling.basis not in ("not_strictly_uniform", "nonfinite"):
        return _blocked("采样率未知，不能把序号间隔当成采样率", start, stop, "fs")
    root = t
    while isinstance(root.base, np.ndarray):
        root = root.base
    reusable = not root.flags.writeable and bool(revision)
    if reusable:
        key = (source_id, axis_id, revision, start, stop, sampling, t.ctypes.data, t.strides)
        with _clock_lock:
            entry = _clocks.get(key)
            if entry is not None and entry[0]() is root:
                _clocks.move_to_end(key)
                return entry[1]
    policy = f"native-mean-1:{source_id}:{axis_id}:{revision}:{start}:{stop}"
    rate = float(sampling.fs_hz) if known else 1.0
    jitter, minimum, maximum = sample_spacing_stats(t, rate, cancel_token=cancel_check)
    if not (math.isfinite(minimum) and math.isfinite(maximum)) or minimum <= 0:
        result = _blocked("时间戳重复、回退或含非有限值，请缩小范围", start, stop)
    elif known and jitter <= DEFAULT_TIME_JITTER_TOLERANCE:
        result = NativeAnalysisClock(rate, "same_axis_passthrough", "", start, stop, policy,
                                     float(t[0]), float(t[-1]))
    else:
        if t.size > 524288:
            fs, gaps = bounded_segment_mean(t, minimum, maximum, cancel_token=cancel_check)
        else:
            estimate = estimate_sampling(t, include_drift=False)
            fs, gaps = estimate.fs, estimate.gap_count
        if gaps:
            result = _blocked("含记录断档，请缩小时间范围", start, stop, "gap")
        elif fs is None or not math.isfinite(fs) or fs <= 0:
            result = _blocked("无法估算采样率", start, stop)
        else:
            result = NativeAnalysisClock(fs, "record_mean_rebuild", "", start, stop, policy,
                                         float(t[0]), float(t[-1]))
    if reusable:
        with _clock_lock:
            _clocks[key] = (weakref.ref(root), result)
            if len(_clocks) > _CLOCK_LIMIT:
                _clocks.popitem(last=False)
    return result


def native_analysis_clock(series, *, cancel_check=None):
    """Only inspect the selected timestamps. Validate signal values per channel."""
    return _selected_clock(
        np.asarray(series.time), series.sampling, series.segments, series.source_id,
        series.axis_id, series.revision, series.index_start, series.index_stop, cancel_check,
    )


def describe_native_axis(time, sampling, segments, *, source_id, axis_id, revision,
                         time_range=None, cancel_check=None):
    """Use the exact same inclusive selection as read_signal, without reading values."""
    from .io.signal_access import SignalAccessError, _overlapping, _select

    try:
        if isinstance(time_range, list):  # JSON presets store the two endpoints as a list.
            time_range = tuple(time_range)
        part = _select(time, segments, segments, time_range, contiguous_only=True)
    except SignalAccessError as issue:
        return _blocked(str(issue), quality="gap")
    return _selected_clock(
        time[part], sampling, _overlapping(segments, part.start, part.stop),
        source_id, axis_id, revision, part.start, part.stop, cancel_check,
    )


def native_channel_clock(fd, channel, time_range=None):
    """Resolve a physical or derived channel's clock for a lightweight preview."""
    from .io.native_signal_store import NativeContractError, SourceClosedError

    record = (getattr(fd, "logical_channels", None) or {}).get(channel)
    if record is not None:
        return describe_native_axis(
            record["time"], record["sampling"], record["segments"], source_id=record["source_id"],
            axis_id=record["axis_id"], revision=record["revision"], time_range=time_range,
        )
    store = getattr(fd, "native_store", None)
    if store is None:
        return _blocked("通道没有独立时间轴")
    try:
        axis = store.axis(store.channel(channel).axis_id)
    except (NativeContractError, SourceClosedError) as issue:
        return _blocked(str(issue))
    return describe_native_axis(
        axis.values, axis.sampling, axis.segments, source_id=store.source_id,
        axis_id=axis.axis_id, revision=store.revision, time_range=time_range,
    )


def native_sample_error(series, cancel_check=None):
    """Validate the channel's selected samples without allocating an analysis grid."""
    values, invalid = series.values, series.validity
    if values.ndim != 1 or values.shape != series.time.shape:
        return "分析值和时间长度不一致，不能按较短的一侧截断"
    if values.dtype.kind not in "biuf":
        return "native 分析只接受实数值数组"
    if invalid is not None:
        if invalid.shape != values.shape:
            return "失效掩码形状必须与样本一致"
        if any(np.any(block) for block in sample_blocks(invalid, cancel_check)):
            return "样本含失效位，默认不跨失效计算"
    for block in sample_blocks(values, cancel_check):
        if not np.all(np.isfinite(block)):
            return "样本含非有限值，默认拒绝计算"
        if not integers_exact_in_float64(block):
            return "整数样本不能精确表示为 float64；未启动计算，请缩小范围或选择可精确表示的通道"
    return ""


def rebuild_native_time_axis(time, fs, cancel_check=None):
    """Build a single float64 grid, only after the caller admits its memory cost."""
    check_sample_validation_cancelled(cancel_check)
    axis = np.arange(len(time), dtype=np.float64)
    axis /= fs
    axis += float(time[0])
    axis[-1] = float(time[-1])
    jitter, minimum, _ = sample_spacing_stats(axis, fs, cancel_token=cancel_check)
    if not math.isfinite(jitter) or minimum <= 0 or jitter > DEFAULT_TIME_JITTER_TOLERANCE:
        raise ValueError("分析时间轴精度不足，无法按平均采样率重建")
    return axis
