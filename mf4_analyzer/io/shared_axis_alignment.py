"""Value-preserving shared-axis alignment for the default MF4 import (v2).

Pure NumPy: no pandas, asammdf or Qt. ``loader.py`` reads channels, calls
:func:`select_reference` once and :func:`snap_to_axis` per channel, then
assembles the DataFrame and diagnostics.

Contract: ``docs/analyzer/specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md``
§4. In short: the reference axis starts with the real timestamps of the finest
sufficiently covering clock; other clocks may supply timestamps inside its
recording gaps. Each eligible raw sample is placed, in order, on its
nearest axis slot with its value unchanged; collisions move to the next free
slot within the local tolerance, and only when that fails is one of the two
samples dropped (larger deviation wins, the channel's finite max/min never
loses). Slots between placed samples are linearly interpolated from placed
values, so interpolated points never exceed their real neighbours.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# Calibrated values, not knobs: see spec §4.2–4.3 and the follow-up probe.
REFERENCE_COVERAGE_MIN = 0.95
SNAP_TOLERANCE_STEPS = 2.25
RECORDING_GAP_STEPS = 8.0

SAMPLE_ORIGIN_POLICY = "shared-rate-snap-v2"


@dataclass(frozen=True)
class ReferenceChoice:
    index: int
    axis: np.ndarray
    reason: dict
    gap_edges: np.ndarray


@dataclass(frozen=True)
class SnapResult:
    values: np.ndarray
    kind: str  # "identity" | "snap" | "no-sample"
    slots: np.ndarray | None = None  # int32, strictly increasing
    offset_s: np.ndarray | None = None  # float32, raw time - axis time
    sample_index: np.ndarray | None = None  # raw sample index per slot (diagnostic)
    counts: dict = field(default_factory=dict)


@dataclass(frozen=True)
class _Clock:
    time: np.ndarray
    unique: np.ndarray
    median: float
    gap_indices: np.ndarray
    gap_duration: float

    @classmethod
    def from_time(cls, time):
        unique = _sorted_unique(time)
        steps = np.diff(unique)
        median = float(np.median(steps)) if steps.size else float("inf")
        gaps = np.flatnonzero(steps > RECORDING_GAP_STEPS * median)
        return cls(time, unique, median, gaps, float(steps[gaps].sum()))


def _sorted_unique(time):
    """Distinct values of a non-decreasing array in O(n) (no sort)."""
    if time.size < 2:
        return time
    keep = np.empty(time.size, dtype=bool)
    keep[0] = True
    np.not_equal(time[1:], time[:-1], out=keep[1:])
    return time if keep.all() else time[keep]


def select_reference(series, *, coverage_min=REFERENCE_COVERAGE_MIN, reserve_gap_rows=None):
    """Pick the reference clock (spec §4.2).

    ``series`` is a sequence of ``(time, values)`` with non-decreasing finite
    time. Candidates need at least two distinct timestamps. Among channels
    whose span, excluding recording gaps, covers ``coverage_min`` of the
    union span, the smallest median step wins. Ties go to more points, then
    to the earlier entry. With no eligible channel the best-covering one is
    used. Only actual timestamps from other clocks can fill its gaps.
    An optional admission callback receives the candidate row count before
    the augmented axis and its sorting buffers are allocated.

    The median step is taken over distinct timestamps: v2 keeps duplicate
    timestamps, and a burst of duplicates must not make a clock look fast.
    Channels that share a clock (equal timestamp arrays) are measured once.
    """
    times = [np.asarray(time, dtype=np.float64) for time, _values in series]
    clock_of = []
    clocks = []
    for time in times:
        found = -1
        for c, clock in enumerate(clocks):
            ref_time = clock.time
            if ref_time is time or (
                time.size > 0 and ref_time.shape == time.shape
                and ref_time[0] == time[0]
                and ref_time[-1] == time[-1]
                and np.array_equal(ref_time, time)
            ):
                found = c
                break
        if found < 0:
            clocks.append(_Clock.from_time(time))
            found = len(clocks) - 1
        clock_of.append(found)
    uniques = [clocks[c].unique for c in clock_of]
    candidates = [i for i, u in enumerate(uniques) if u.size >= 2]
    if not candidates:
        raise ValueError("no reference candidate with two distinct timestamps")
    lo = min(float(uniques[i][0]) for i in candidates)
    hi = max(float(uniques[i][-1]) for i in candidates)
    span = hi - lo
    coverage = {}
    for i in candidates:
        u = uniques[i]
        gap_duration = clocks[clock_of[i]].gap_duration
        coverage[i] = max(0.0, float(u[-1] - u[0] - gap_duration)) / span
    eligible = [i for i in candidates if coverage[i] >= coverage_min]
    pool = eligible or [max(candidates, key=lambda i: (coverage[i], -i))]
    medians = {i: clocks[clock_of[i]].median for i in pool}
    best = min(pool, key=lambda i: (medians[i], -int(times[i].size), i))
    reason = {
        "median_dt": medians[best],
        "coverage": coverage[best],
        "eligible_count": len(eligible),
    }
    axis = uniques[best]
    gap_indices = clocks[clock_of[best]].gap_indices
    gap_edges = axis[gap_indices[:, None] + np.array([0, 1])]
    if gap_indices.size:
        additions = []
        for c, clock in enumerate(clocks):
            unique = clock.unique
            if c == clock_of[best] or unique.size < 2:
                continue
            starts = np.searchsorted(unique, gap_edges[:, 0], side="right")
            stops = np.searchsorted(unique, gap_edges[:, 1], side="left")
            additions.extend(unique[a:b] for a, b in zip(starts, stops) if a < b)
        if additions:
            if reserve_gap_rows is not None:
                reserve_gap_rows(sum(part.size for part in additions))
            axis = np.unique(np.concatenate([axis, *additions]))
    reason["recording_gap_count"] = int(gap_indices.size)
    reason["inserted_timestamp_count"] = int(axis.size - uniques[best].size)
    if axis is times[best]:
        axis = axis.copy()
    return ReferenceChoice(index=int(best), axis=axis, reason=reason, gap_edges=gap_edges)


def _deviation(values):
    """|v - mean(prev, next)| over the raw sequence; non-finite samples rank last.

    First/last samples use themselves as the missing neighbour; a
    non-finite neighbour is replaced by the sample itself.
    """
    v = values
    n = v.size
    if n == 0:
        return np.empty(0, dtype=np.float64)
    if n == 1:
        return np.zeros(1) if np.isfinite(v[0]) else np.full(1, -np.inf)
    if not np.all(np.isfinite(v)):
        return _deviation_nonfinite(v)
    # One output column, no per-step temporaries.
    dev = np.empty(n, dtype=np.float64)
    np.add(v[:-2], v[2:], out=dev[1:-1])
    dev[0] = v[0] + v[1]
    dev[-1] = v[-2] + v[-1]
    dev *= 0.5
    np.subtract(v, dev, out=dev)
    np.abs(dev, out=dev)
    return dev


def _deviation_nonfinite(v):
    prev = np.empty_like(v)
    nxt = np.empty_like(v)
    prev[0] = v[0]
    prev[1:] = v[:-1]
    nxt[-1] = v[-1]
    nxt[:-1] = v[1:]
    finite = np.isfinite(v)
    prev = np.where(np.isfinite(prev), prev, v)
    nxt = np.where(np.isfinite(nxt), nxt, v)
    with np.errstate(invalid="ignore", over="ignore"):
        dev = np.abs(v - 0.5 * (prev + nxt))
    dev = np.where(np.isnan(dev), np.inf, dev)
    return np.where(finite, dev, -np.inf)


def _identity_result(values):
    counts = _blank_counts()
    counts["snapped_count"] = int(values.size)
    return SnapResult(values=values, kind="identity", counts=counts)


def _blank_counts():
    return {
        "snapped_count": 0,
        "moved_count": 0,
        "collision_dropped": 0,
        "duplicate_collision_dropped": 0,
        "duplicate_time_count": 0,
        "outside_reference_count": 0,
        "endpoint_fill_count": 0,
        "max_shift_s": 0.0,
        "p99_shift_s": 0.0,
        "extreme_guard_count": 0,
        "extremes_kept": True,
    }


def _place(near, t, g, axis, lazy_rank, guard_on):
    """Order-preserving placement (spec §4.3 steps 3-5) for in-range samples.

    Returns ``(slots, dropped, guard)``; ``slots[i] == -1`` marks a dropped
    sample. ``lazy_rank()`` returns ``(deviation, extreme)`` per sample and
    is only called when a contest exists. As long as no sample hits a tolerance failure, the sequential
    rule ``slot_i = max(near_i, slot_{i-1} + 1)`` has the closed form
    ``i + cummax(near - i)``, which is evaluated vectorised. Python walks
    only from a failure (a real contest) until its placement agrees with the
    vectorised one again; after that point both recurrences are identical.
    """
    n = axis.size
    m = near.size
    idx = np.arange(m, dtype=np.int64)
    prov = near - idx
    np.maximum.accumulate(prov, out=prov)
    prov += idx
    del idx
    dist = axis[np.minimum(prov, n - 1)] - t
    np.abs(dist, out=dist)
    bad = dist > g
    del dist
    bad |= prov >= n
    failures = np.flatnonzero(bad)
    del bad
    if failures.size == 0:
        return prov, 0, 0

    dev, extreme = lazy_rank()
    # Zero-copy memoryviews: scalar access is close to Python-list speed
    # without materialising one Python object per sample (a list copy of a
    # 470k-sample channel costs ~190 MB transient; spec §9 memory bound).
    result = prov.copy()
    s_list = memoryview(result)
    prov_l = memoryview(prov)
    near_l = memoryview(np.ascontiguousarray(near, dtype=np.int64))
    t_l = memoryview(np.ascontiguousarray(t, dtype=np.float64))
    g_l = memoryview(np.ascontiguousarray(g, dtype=np.float64))
    ax = memoryview(np.ascontiguousarray(axis, dtype=np.float64))
    dev_l = memoryview(np.ascontiguousarray(dev, dtype=np.float64))
    ext_l = memoryview(np.ascontiguousarray(extreme, dtype=np.bool_))
    dropped = guard = 0
    done = -1  # last index already settled by a walk
    for f in failures.tolist():
        if f <= done:
            continue
        # Everything before ``f`` agrees with ``prov`` and is placed.
        last_owner = f - 1
        last = s_list[last_owner]
        prev_owner = last_owner - 1
        while prev_owner >= 0 and s_list[prev_owner] < 0:
            prev_owner -= 1
        i = f
        while i < m:
            si = near_l[i]
            ti = t_l[i]
            gi = g_l[i]
            if si > last:
                s_list[i] = si
                prev_owner = last_owner
                last = si
                last_owner = i
            else:
                cand = last + 1
                if cand < n and abs(ax[cand] - ti) <= gi:
                    s_list[i] = cand
                    prev_owner = last_owner
                    last = cand
                    last_owner = i
                else:
                    jo = last_owner
                    prev_slot = s_list[prev_owner] if prev_owner >= 0 else -1
                    # Without the occupant, the newcomer's earliest reachable slot.
                    q = si if si > prev_slot else prev_slot + 1
                    new_ext = guard_on and ext_l[i]
                    if abs(ax[q] - ti) > gi:
                        # It cannot stand anywhere after the previous sample.
                        # A channel extreme takes its nearest slot instead and
                        # evicts the earlier, non-extreme samples on it or later.
                        placed_ext = False
                        if new_ext:
                            k2 = i - 1
                            evict = []
                            while k2 >= 0:
                                sk = s_list[k2]
                                if sk < 0:
                                    k2 -= 1
                                    continue
                                if sk < si:
                                    break
                                if ext_l[k2]:
                                    evict = None
                                    break
                                evict.append(k2)
                                k2 -= 1
                            if evict is not None:
                                for e in evict:
                                    s_list[e] = -1
                                dropped += len(evict)
                                guard += 1
                                s_list[i] = si
                                prev_owner = k2
                                last = si
                                last_owner = i
                                placed_ext = True
                        if not placed_ext:
                            s_list[i] = -1
                            dropped += 1
                            i += 1
                            continue
                    else:
                        keep_new = dev_l[i] > dev_l[jo]
                        old_ext = guard_on and ext_l[jo]
                        both = False
                        if keep_new and old_ext and not new_ext:
                            keep_new = False
                            guard += 1
                        elif not keep_new and new_ext and not old_ext:
                            keep_new = True
                            guard += 1
                        elif new_ext and old_ext:
                            both = _shift_back_pair(
                                s_list, ax, t_l, g_l, ext_l, jo, i, prev_owner,
                                prev_slot, last, si, ti, gi,
                            )
                        if both:
                            if both == 2:
                                dropped += 1
                            guard += 1
                            prev_owner = jo
                            last = s_list[i]
                            last_owner = i
                        else:
                            dropped += 1
                            if keep_new:
                                s_list[jo] = -1
                                s_list[i] = q
                                last = q
                                last_owner = i
                            else:
                                s_list[i] = -1
                                i += 1
                                continue
            # ``i`` is placed. Once it agrees with the vectorised placement,
            # every later sample does too, up to the next failure.
            if s_list[i] == prov_l[i]:
                break
            i += 1
        done = i
    s_list.release()
    return result, dropped, guard


def _shift_back_pair(s_list, ax, t_l, g_l, ext_l, jo, i, prev_owner, prev_slot,
                     last, si, ti, gi):
    """Max and min want one slot: keep both if the occupant can step back.

    The occupant moves to the earliest free slot it can reach (or, failing
    that, takes the previous ordinary sample's slot) and the newcomer must
    still fit after it. Returns 0 (no change), 1 (both kept) or 2 (both
    kept, previous sample evicted).
    """
    tj = t_l[jo]
    gj = g_l[jo]
    a = prev_slot + 1
    while a < last and abs(ax[a] - tj) > gj:
        a += 1
    evict_prev = False
    if (
        a >= last
        and prev_owner >= 0
        and not ext_l[prev_owner]
        and abs(ax[prev_slot] - tj) <= gj
    ):
        a = prev_slot
        evict_prev = True
    b = si if si > a else a + 1
    if a < last and b <= last and abs(ax[b] - ti) <= gi:
        if evict_prev:
            s_list[prev_owner] = -1
        s_list[jo] = a
        s_list[i] = b
        return 2 if evict_prev else 1
    return 0


def _place_with_raw_neighbours(near, t, g, axis, values, keep_idx, guard_on):
    def lazy_rank():
        # Deviation uses neighbours in the raw sequence (spec §4.3 step 5);
        # extremes are those of the in-range samples.
        dev = _deviation(values)
        if keep_idx is None:
            return dev, _extreme_flags(values)
        return dev[keep_idx], _extreme_flags(values[keep_idx])

    return _place(near, t, g, axis, lazy_rank, guard_on)


def _extreme_flags(values):
    extreme = np.zeros(values.size, dtype=bool)
    finite = np.isfinite(values)
    if np.any(finite):
        fin_idx = np.flatnonzero(finite)
        extreme[fin_idx[int(np.argmax(values[fin_idx]))]] = True
        extreme[fin_idx[int(np.argmin(values[fin_idx]))]] = True
    return extreme


def snap_to_axis(axis, time, values, *, extreme_guard=True):
    """Place one channel on ``axis`` without changing any kept value (spec §4.3–§4.4).

    ``extreme_guard=False`` leaves only the deviation rule; it exists so the
    probe and the I2 counter-example test can show what the guard prevents.
    Product code never turns it off.
    When no sample falls within tolerance, the result has empty arrays and
    kind "no-sample"; the caller can skip the channel.
    A ReferenceChoice carries the nominal step and original gap bounds even
    after observed timestamps have been inserted.
    """
    reference = axis if isinstance(axis, ReferenceChoice) else None
    if reference is not None:
        axis = reference.axis
    axis = np.asarray(axis, dtype=np.float64)
    time = np.asarray(time, dtype=np.float64)
    values = np.asarray(values, dtype=np.float64)
    n = axis.size
    if n == 0:
        raise ValueError("empty reference axis")
    if n > np.iinfo(np.int32).max:
        raise ValueError("reference axis too long for int32 slots")
    if time.shape == axis.shape and np.array_equal(time, axis):
        return _identity_result(values)

    counts = _blank_counts()
    m = time.size
    if m > 1:
        counts["duplicate_time_count"] = int(np.count_nonzero(time[1:] == time[:-1]))

    # Channel-sized temporaries are released as soon as they are consumed:
    # the peak should stay a handful of columns, not one per step.
    nearest = np.searchsorted(axis, time, side="left")
    np.clip(nearest, 1, max(n - 1, 1), out=nearest)
    if n >= 2:
        # Ties go to the earlier slot.
        left_dist = time - axis[nearest - 1]
        right_dist = axis[nearest] - time
        np.abs(left_dist, out=left_dist)
        np.abs(right_dist, out=right_dist)
        nearest -= left_dist <= right_dist
        del left_dist, right_dist
        gaps = np.diff(axis)
        tol = np.zeros(m, dtype=np.float64)
        has_left = nearest > 0
        tol[has_left] = gaps[nearest[has_left] - 1]
        del has_left
        has_right = nearest < n - 1
        np.maximum(tol, np.where(has_right, gaps[np.minimum(nearest, n - 2)], 0.0), out=tol)
        del has_right
        if reference is None:
            median = float(np.median(gaps))
            gap_indices = np.flatnonzero(gaps > RECORDING_GAP_STEPS * median)
            gap_edges = axis[gap_indices[:, None] + np.array([0, 1])]
        else:
            median = reference.reason["median_dt"]
            gap_edges = reference.gap_edges
        del gaps
        np.minimum(tol, SNAP_TOLERANCE_STEPS * median, out=tol)
        if gap_edges.size:
            # In a recording gap, only the sample's exact timestamp can
            # receive it. Outside, cap movement at the closest gap edge.
            edges = gap_edges.ravel()
            region = np.searchsorted(edges, time, side="right")
            left_edge = edges[np.maximum(region - 1, 0)]
            right_edge = edges[np.minimum(region, edges.size - 1)]
            boundary = np.minimum(np.abs(time - left_edge), np.abs(right_edge - time))
            np.minimum(tol, boundary, out=tol)
            tol[region % 2 == 1] = 0.0
    else:
        nearest[:] = 0
        tol = np.zeros(m, dtype=np.float64)
    dist = axis[nearest] - time
    np.abs(dist, out=dist)
    inside = dist <= tol
    del dist
    counts["outside_reference_count"] = int(m - np.count_nonzero(inside))
    if counts["outside_reference_count"] == m:
        return SnapResult(
            values=np.empty(0, dtype=np.float64),
            kind="no-sample",
            slots=np.empty(0, dtype=np.int32),
            offset_s=np.empty(0, dtype=np.float32),
            sample_index=np.empty(0, dtype=np.intp),
            counts=counts,
        )

    all_inside = counts["outside_reference_count"] == 0
    keep_idx = None if all_inside else np.flatnonzero(inside)
    del inside
    t_in = time if all_inside else time[keep_idx]
    v_in = values if all_inside else values[keep_idx]
    near_in = nearest.astype(np.int64, copy=False)
    g_in = tol
    if not all_inside:
        near_in = near_in[keep_idx]
        g_in = tol[keep_idx]
    del nearest, tol
    finite = np.isfinite(v_in)

    if near_in.size > 1 and np.any(near_in[1:] <= near_in[:-1]):
        slots, dropped, guard = _place_with_raw_neighbours(
            near_in, t_in, g_in, axis, values, keep_idx, extreme_guard,
        )
        del g_in
        placed = slots >= 0
        counts["moved_count"] = int(np.count_nonzero(placed & (slots != near_in)))
        counts["collision_dropped"] = int(dropped)
        counts["extreme_guard_count"] = int(guard)
    else:
        del g_in
        slots = near_in
        placed = np.ones(slots.size, dtype=bool)
    del near_in
    if counts["collision_dropped"] and counts["duplicate_time_count"]:
        dup_mask = np.zeros(t_in.size, dtype=bool)
        if t_in.size > 1:
            same = t_in[1:] == t_in[:-1]
            dup_mask[1:] |= same
            dup_mask[:-1] |= same
        counts["duplicate_collision_dropped"] = int(
            np.count_nonzero(dup_mask & ~placed)
        )
    final_slots = slots[placed]
    placed_values = v_in[placed]
    placed_time = t_in[placed]
    out = np.interp(axis, axis[final_slots], placed_values)
    out[final_slots] = placed_values
    offsets = placed_time - axis[final_slots]
    shift = np.abs(offsets)
    counts["snapped_count"] = int(final_slots.size)
    if np.any(finite):
        fin_in = v_in[finite]
        kept_fin = placed_values[np.isfinite(placed_values)]
        counts["extremes_kept"] = bool(
            kept_fin.size
            and np.max(kept_fin) == np.max(fin_in)
            and np.min(kept_fin) == np.min(fin_in)
        )
    counts["endpoint_fill_count"] = int(final_slots[0] + (n - 1 - final_slots[-1]))
    counts["max_shift_s"] = float(shift.max()) if shift.size else 0.0
    counts["p99_shift_s"] = float(np.percentile(shift, 99)) if shift.size else 0.0
    return SnapResult(
        values=out,
        kind="snap",
        slots=final_slots.astype(np.int32),
        offset_s=offsets.astype(np.float32),
        sample_index=np.flatnonzero(placed) if keep_idx is None else keep_idx[placed],
        counts=counts,
    )
