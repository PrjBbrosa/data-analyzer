"""Shared input checks; never repair or shorten measurement arrays."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


SAMPLE_VALIDATION_BLOCK = 65_536


def check_sample_validation_cancelled(cancel_token):
    if cancel_token is not None and cancel_token():
        raise RuntimeError('spectrogram computation cancelled')


@dataclass(frozen=True)
class SelectedSamples:
    """Disjoint samples in source order, without a full-length mask."""

    values: np.ndarray
    time: np.ndarray
    lo: float
    hi: float
    size: int
    first_index: int
    stop_index: int
    ndim = 1

    def __len__(self):
        return self.size

    @property
    def first(self):
        return self.values[self.first_index]

    def blocks(self, cancel_token=None):
        for start in range(self.first_index, self.stop_index, SAMPLE_VALIDATION_BLOCK):
            check_sample_validation_cancelled(cancel_token)
            stop = min(start + SAMPLE_VALIDATION_BLOCK, self.stop_index)
            axis = self.time[start:stop]
            yield self.values[start:stop][(axis >= self.lo) & (axis <= self.hi)]

    def __array__(self, dtype=None, copy=None):
        if copy is False:
            raise ValueError("a disjoint selection requires a copy")
        out = np.empty(self.size, dtype=self.values.dtype if dtype is None else dtype)
        start = 0
        for block in self.blocks():
            stop = start + block.size
            out[start:stop] = block
            start = stop
        return out


def sample_blocks(values, cancel_token=None):
    if isinstance(values, SelectedSamples):
        yield from values.blocks(cancel_token)
        return
    for start in range(0, values.size, SAMPLE_VALIDATION_BLOCK):
        check_sample_validation_cancelled(cancel_token)
        yield values[start:start + SAMPLE_VALIDATION_BLOCK]


def count_nonfinite_samples(values, *, cancel_token=None):
    invalid_count = 0
    for values_block in sample_blocks(values, cancel_token):
        block = np.asarray(values_block, dtype=float)
        invalid_count += block.size - np.count_nonzero(np.isfinite(block))
    return invalid_count


def sample_spacing_stats(values, fs, *, cancel_token=None):
    """Compute interval extrema and relative deviation without a full diff."""
    nominal = 1.0 / float(fs)
    minimum, maximum, deviation = np.inf, -np.inf, 0.0
    previous = None
    for values_block in sample_blocks(values, cancel_token):
        block = np.asarray(values_block, dtype=float)
        if not block.size:
            continue
        if previous is not None:
            cross_step = block[0] - previous
            minimum = np.minimum(minimum, cross_step)
            maximum = np.maximum(maximum, cross_step)
            deviation = np.maximum(deviation, np.abs(cross_step - nominal))
        previous = block[-1]
        intervals = np.diff(block)
        if not intervals.size:
            continue
        minimum = np.minimum(minimum, intervals.min())
        maximum = np.maximum(maximum, intervals.max())
        intervals -= nominal
        np.abs(intervals, out=intervals)
        deviation = np.maximum(deviation, intervals.max())
    return float(deviation / nominal), float(minimum), float(maximum)


def require_finite_samples(values, label="signal", *, bounded=False, cancel_token=None):
    """Reject gaps in the selected computation input, leaving data untouched.

    Callers retain their own dtype, shape, empty and short-input contracts.
    The caller must slice the requested time range before this check.
    """
    if bounded:
        invalid_count = count_nonfinite_samples(values, cancel_token=cancel_token)
    else:
        array = np.asarray(values)
        invalid_count = int(array.size - np.count_nonzero(np.isfinite(array)))
    if invalid_count:
        raise ValueError(
            f"所选区间的 {label} 含 {invalid_count} 个缺失或非有限值"
            "（non-finite samples）；请选择有效区间或修复源数据"
        )
