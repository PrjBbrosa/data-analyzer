"""Calculation rasters for native MF4 clocks, bounded by valid runs."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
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


def _valid_runs(series, *, max_runs=None, valid_cadence=False):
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
        # Every record at an ambiguous repeated timestamp is excluded.
        duplicate = steps == 0
        present = valid[lo:hi].copy()
        present[:-1] &= ~duplicate
        present[1:] &= ~duplicate
        if valid_cadence:
            # Only adjacent records within a surviving run establish its rate.
            intervals = steps[present[:-1] & present[1:] & ~cut]
            if intervals.size:
                cadence.append(intervals)
        elif positive.size:
            # Preserve the original two-input recipe's clock selection.
            cadence.append(positive[positive <= 8.0 * step])
        starts = np.flatnonzero(present & np.r_[True, cut | ~present[:-1]])
        stops = np.flatnonzero(present & np.r_[cut | ~present[1:], True]) + 1
        if max_runs is not None and len(ranges) + len(starts) > max_runs:
            raise RecipeError("byte_limit")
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


@dataclass(frozen=True)
class MultiAlignedInputs:
    time: np.ndarray
    channels: dict[str, np.ndarray]
    segments: tuple[SegmentFact, ...]
    sampling: SamplingFacts
    grid_var: str | None


def _multi_runs(inputs, byte_limit):
    """Extract one stream at a time, charging retained views before slicing."""
    # Masks, differences, median scratch, cadence and start/stop indexes overlap
    # only for the current input. Non-float64 master conversions survive as views.
    largest = max(s.time.size for s in inputs.values())
    scratch = preflight_prepare(sample_count=largest, copies=8, byte_limit=byte_limit)
    if not scratch["admitted"]:
        raise RecipeError("byte_limit")
    axes, cache, runs, cadences = {}, {}, {}, {}
    retained = 0
    for var in sorted(inputs):
        series = inputs[var]
        if series.time.ndim != 1 or series.values.shape != series.time.shape:
            raise RecipeError("length_mismatch")
        if series.time.dtype.kind not in "iuf" or series.values.dtype.kind not in "biuf":
            raise RecipeError("non_numeric")
        axis = axes.setdefault(series.axis_id, series.time)
        if axis is not series.time and not np.array_equal(axis, series.time, equal_nan=True):
            raise RecipeError("identity_unresolved")
        if id(series) not in cache:
            if not integers_exact_in_float64(series.values):
                raise RecipeError("integer_precision")
            if series.time.dtype != np.float64:
                retained += series.time.size * 8
            # Two ndarray view headers, tuple and list slot per valid interval.
            # Reserve separate cadence headers while processing a segmented input.
            run_bytes = 384
            free = byte_limit - retained - scratch["estimated_bytes"] - 128 * len(series.segments)
            if free < 0:
                raise RecipeError("byte_limit")
            intervals, cadence = _valid_runs(
                series, max_runs=free // run_bytes, valid_cadence=True,
            )
            if not intervals:
                raise RecipeError("cross_clock_empty")
            retained += len(intervals) * run_bytes
            cache[id(series)] = intervals, cadence
        runs[var], cadences[var] = cache[id(series)]
    return runs, cadences, retained


def _multi_intersections(runs):
    """Sweep closed ranges in time order, advancing all tied endpoints."""
    streams = {var: iter(items) for var, items in runs.items()}
    current = {var: next(stream) for var, stream in streams.items()}
    while True:
        lo = max(float(t[0]) for t, _ in current.values())
        hi = min(float(t[-1]) for t, _ in current.values())
        if lo <= hi:
            yield current, lo, hi
        for var, (t, _) in current.items():
            if t[-1] == hi:
                following = next(streams[var], None)
                if following is None:
                    return
                current[var] = following


def _multi_fixed_bounds(lo, hi, origin, step):
    # Subtracting a nonzero origin can lose many ULPs in the quotient.
    # Test the neighboring raster point in seconds, where the error arose.
    start, stop = _fixed_bounds(lo, hi, origin, step)
    if start > 0 and origin + (start - 1) * step >= lo - min(math.ulp(lo), step / 4):
        start -= 1
    if origin + stop * step <= hi + min(math.ulp(hi), step / 4):
        stop += 1
    return start, stop


def _fixed_ticks(origin, step):
    """Use exact decimal ticks when the raster fits float64 integer precision."""
    base, delta = Decimal(str(origin)), Decimal(str(step))
    places = max(0, -base.as_tuple().exponent, -delta.as_tuple().exponent)
    scale = 10 ** places
    return int(base * scale), int(delta * scale), scale


def _multi_grid_ranges(runs, target, step):
    """Count and materialize in independent passes, never storing N-way tuples."""
    origin = None
    for current, lo, hi in _multi_intersections(runs):
        if target is None:
            if origin is None:
                origin = lo
                if not math.isfinite(origin + step) or origin + step <= origin:
                    raise RecipeError("cross_clock_step")
            start, stop = _multi_fixed_bounds(lo, hi, origin, step)
        else:
            clock = current[target][0]
            start = int(np.searchsorted(clock, lo, side="left"))
            stop = int(np.searchsorted(clock, hi, side="right"))
        if stop > start:
            yield current, lo, hi, origin, start, stop


def align_multi_clock(inputs, alignment, byte_limit, *, workspace_copies=4):
    """Align resolved aliases once on their common raster.

    The caller supplies validated recipe settings and a byte allowance net of
    staged data, retained jobs and input snapshots. workspace_copies estimates
    the expression's simultaneously live temporary float64 vectors.
    """
    if not inputs:
        raise RecipeError("cross_clock_empty")
    methods = alignment["methods"]
    grid_spec = alignment["grid"]
    kind = grid_spec["kind"]
    if set(methods) != set(inputs) or any(m not in ("linear", "zoh") for m in methods.values()):
        raise RecipeError("cross_clock_method")
    runs, cadences, retained = _multi_runs(inputs, byte_limit)
    step = None
    if kind == "fixed":
        target = None
        step = grid_spec["step_s"]
        if not math.isfinite(step) or step <= 0 or not math.isfinite(1.0 / step):
            raise RecipeError("cross_clock_step")
        sampling = SamplingFacts("known", 1.0 / step, "time", "s", "explicit_fixed_step")
    else:
        if kind == "fastest":
            target = min(cadences, key=cadences.get)
            if not math.isfinite(cadences[target]):
                raise RecipeError("cross_clock_cadence")
        elif kind == "input" and grid_spec.get("var") in inputs:
            target = grid_spec["var"]
        else:
            raise RecipeError("unrecognized")
        sampling = inputs[target].sampling

    total = count = 0
    for _, _, _, _, start, stop in _multi_grid_ranges(runs, target, step):
        total += stop - start
        count += 1
    if not total:
        raise RecipeError("cross_clock_empty")

    # Segment records and the converted inputs retained by their run views.
    # Linear interpolation can additionally copy a whole non-contiguous or
    # integer source vector and precompute slopes, even for a sparse target.
    interpolation = max(series.time.size for series in inputs.values()) * 3 * 8
    available = byte_limit - retained - count * 256 - interpolation
    # All aliases plus time, grid scratch, lookup indices, masks and output.
    if not preflight_prepare(sample_count=total, copies=len(inputs) + 5 + workspace_copies,
                             byte_limit=available)["admitted"]:
        raise RecipeError("byte_limit")

    time = np.empty(total)
    channels = {var: np.empty(total) for var in runs}
    segments = []
    pos = 0
    ticks = None
    for current, lo, hi, origin, start, stop in _multi_grid_ranges(runs, target, step):
        end = pos + stop - start
        grid = time[pos:end]
        if target is None:
            if ticks is None:
                ticks = _fixed_ticks(origin, step)
            base, delta, scale = ticks
            # Round once to seconds. In particular .7 + .1 must hit the
            # transition at .8 without allowing a later ZOH sample through.
            grid[:] = np.arange(start, stop, dtype=np.float64)
            span = delta * (stop - 1)
            if max(abs(base), delta, span, abs(base + span), scale) <= 2**53:
                grid *= delta
                grid += base
                grid /= scale
            else:
                grid *= step
                grid += origin
            np.clip(grid, lo, hi, out=grid)
        else:
            grid[:] = current[target][0][start:stop]
        if np.any(grid[1:] <= grid[:-1]) or (pos and grid[0] <= time[pos - 1]):
            raise RecipeError("cross_clock_step")
        for var, run in current.items():
            channels[var][pos:end] = _take_values(run, grid, methods[var])
        segments.append(SegmentFact(len(segments), pos, end, True, False, False))
        pos = end

    for buf in (time, *channels.values()):
        buf.setflags(write=False)
    return MultiAlignedInputs(time, channels, tuple(segments), sampling, target)
