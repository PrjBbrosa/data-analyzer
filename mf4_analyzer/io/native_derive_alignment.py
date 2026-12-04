"""Calculation rasters for two native MF4 clocks, bounded by valid runs."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ..analysis_signal_prepare import preflight_prepare
from ..signal.channel_recipe import RecipeError
from ..signal.numeric_precision import integers_exact_in_float64
from .native_signal_store import SamplingFacts, SegmentFact


@dataclass(frozen=True)
class AlignedDeriveInputs:
    time: np.ndarray
    a: np.ndarray
    b: np.ndarray
    segments: tuple[SegmentFact, ...]
    sampling: SamplingFacts


def _valid_runs(series):
    """Return monotonic, strictly increasing intervals of valid samples."""
    if not integers_exact_in_float64(series.time):
        raise RecipeError("integer_precision")
    # The MF4 Time sync type carries converted timestamps in seconds.
    # Some recorders leave the master channel's display unit blank.
    if series.sampling.axis_kind != "time" or series.sampling.axis_unit not in {"", "s"}:
        raise RecipeError("time_unavailable")
    time = np.asarray(series.time, dtype=np.float64)
    values = np.asarray(series.values)
    if time.ndim != 1 or values.shape != time.shape:
        raise RecipeError("length_mismatch")
    valid = np.isfinite(time) & np.isfinite(values)
    if series.validity is not None:
        if series.validity.shape != time.shape:
            raise RecipeError("length_mismatch")
        valid &= ~series.validity
    ranges = []
    cadence = []
    for segment in series.segments:
        lo, hi = segment.start, segment.stop
        if segment.has_nonfinite_time or hi <= lo:
            continue
        times = time[lo:hi]
        steps = np.diff(times)
        positive = steps[np.isfinite(steps) & (steps > 0)]
        step = float(np.median(positive)) if positive.size else math.inf
        cut = steps > 8.0 * step
        if positive.size:
            cadence.append(positive[positive <= 8.0 * step])
        # Every record at an ambiguous repeated timestamp is excluded.
        duplicate = steps == 0
        present = valid[lo:hi].copy()
        present[:-1] &= ~duplicate
        present[1:] &= ~duplicate
        starts = np.flatnonzero(present & np.r_[True, cut | ~present[:-1]])
        stops = np.flatnonzero(present & np.r_[cut | ~present[1:], True]) + 1
        for a, b in zip(starts, stops):
            run_time = times[a:b]
            if ranges and run_time[0] <= ranges[-1][0][-1]:
                raise RecipeError("cross_clock_reset")
            ranges.append((run_time, values[lo + a:lo + b]))
    median = float(np.median(np.concatenate(cadence))) if cadence else math.inf
    return ranges, median


def _intersections(left, right):
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i], right[j]
        a_end, b_end = a[0][-1], b[0][-1]
        lo, hi = max(a[0][0], b[0][0]), min(a_end, b_end)
        if lo <= hi:
            yield a, b, float(lo), float(hi)
        i += a_end <= b_end
        j += b_end <= a_end


def _take_values(run, grid, method):
    time, values = run
    if method == "zoh":
        return values[np.searchsorted(time, grid, side="right") - 1]
    return np.interp(grid, time, values)


def _fixed_bounds(lo, hi, origin, step):
    start, stop = (lo - origin) / step, (hi - origin) / step
    if not math.isfinite(stop) or stop >= 2**53:
        raise RecipeError("byte_limit")
    return (
        math.ceil(np.nextafter(start, -np.inf)),
        math.floor(np.nextafter(stop, np.inf)) + 1,
    )


def align_cross_clock(a, b, intent, byte_limit):
    """Build one common grid per run intersection. No extrapolation."""
    if not preflight_prepare(
        sample_count=len(a.time) + len(b.time), copies=5, byte_limit=byte_limit,
    )["admitted"]:
        raise RecipeError("byte_limit")
    left, a_dt = _valid_runs(a)
    right, b_dt = _valid_runs(b)
    target = intent.grid
    if target == "fastest":
        target = "a" if a_dt <= b_dt else "b"

    planned = []
    origin = None
    total = 0
    for a_run, b_run, lo, hi in _intersections(left, right):
        if origin is None:
            origin = lo
            if target == "fixed" and (
                not math.isfinite(1.0 / intent.step_s)
                or origin + intent.step_s <= origin
            ):
                raise RecipeError("cross_clock_step")
        if target == "fixed":
            start, stop = _fixed_bounds(lo, hi, origin, intent.step_s)
        else:
            clock = (a_run if target == "a" else b_run)[0]
            start = int(np.searchsorted(clock, lo, side="left"))
            stop = int(np.searchsorted(clock, hi, side="right"))
        if stop > start:
            total += stop - start
            planned.append((a_run, b_run, lo, hi, start, stop))
    if not total:
        raise RecipeError("cross_clock_empty")
    if not preflight_prepare(sample_count=total, copies=12, byte_limit=byte_limit)["admitted"]:
        raise RecipeError("byte_limit")

    time = np.empty(total)
    a_values = np.empty(total)
    b_values = np.empty(total)
    segments = []
    pos = 0
    for a_run, b_run, lo, hi, start, stop in planned:
        if target == "fixed":
            grid = origin + np.arange(start, stop, dtype=np.float64) * intent.step_s
            np.clip(grid, lo, hi, out=grid)
        else:
            grid = (a_run if target == "a" else b_run)[0][start:stop]
        if np.any(grid[1:] <= grid[:-1]):
            raise RecipeError("cross_clock_step")
        end = pos + grid.size
        time[pos:end] = grid
        a_values[pos:end] = _take_values(a_run, grid, intent.methods[0])
        b_values[pos:end] = _take_values(b_run, grid, intent.methods[1])
        segments.append(SegmentFact(len(segments), pos, end, True, False, False))
        pos = end
    if target == "fixed":
        sampling = SamplingFacts("known", 1.0 / intent.step_s, "time", "s", "explicit_fixed_step")
    else:
        sampling = (a if target == "a" else b).sampling
    return AlignedDeriveInputs(time, a_values, b_values, tuple(segments), sampling)
