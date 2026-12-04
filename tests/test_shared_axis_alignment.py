"""Owner tests for the v2 value-preserving shared-axis alignment kernel.

Spec: docs/analyzer/specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md §4.
"""
from __future__ import annotations

import subprocess
import sys
import time
from bisect import bisect_right

import numpy as np
import pytest

from mf4_analyzer.io.shared_axis_alignment import (
    REFERENCE_COVERAGE_MIN,
    RECORDING_GAP_STEPS,
    SNAP_TOLERANCE_STEPS,
    _deviation,
    _extreme_flags,
    select_reference,
    snap_to_axis,
)


def _measured(result, raw_values):
    if result.kind == "identity":
        return np.asarray(raw_values, dtype=np.float64)
    return result.values[result.slots]


def _tolerance(axis, slot):
    gaps = np.diff(axis)
    left = gaps[slot - 1] if slot > 0 else 0.0
    right = gaps[slot] if slot < axis.size - 1 else 0.0
    return min(max(left, right), SNAP_TOLERANCE_STEPS * np.median(gaps))


# --- C1-C4 (spec §1) -------------------------------------------------------

def _c1():
    t_a = np.arange(0, 10.0001, 0.01)
    t_b = np.arange(0, 0.5, 0.001)
    y_b = np.zeros_like(t_b)
    y_b[123] = 50.0
    return [(t_a, np.sin(t_a)), (t_b, y_b)], 1, 50.0


def _c2():
    t_r = np.arange(0, 10.0001, 0.01)
    t_c = t_r[:-1] + 0.005
    y_c = np.zeros_like(t_c)
    y_c[300] = 20.0
    return [(t_r, np.cos(t_r)), (t_c, y_c)], 1, 20.0


def _c3():
    t_f = np.arange(0, 10.0001, 0.001) + 0.0003
    t_s = np.arange(0, 10.0001, 0.01)
    y_s = np.zeros_like(t_s)
    y_s[400] = 30.0
    return [(t_f, np.sin(t_f)), (t_s, y_s)], 1, 30.0


def _c4():
    t_d = np.insert(np.arange(0, 1.0, 0.001), 501, 0.5)
    y_d = np.zeros_like(t_d)
    y_d[500] = 40.0
    return [(t_d, y_d)], 0, 40.0


@pytest.mark.parametrize("build", [_c1, _c2, _c3, _c4], ids=["C1", "C2", "C3", "C4"])
def test_spike_survives_as_measured_point(build):
    series, channel, peak = build()
    ref = select_reference(series)
    t, v = series[channel]
    result = snap_to_axis(ref.axis, t, v)
    assert peak in _measured(result, v)
    assert result.counts["extremes_kept"] is True


def test_c1_picks_the_covering_clock_not_the_fast_short_one():
    series, _channel, _peak = _c1()
    ref = select_reference(series)
    assert ref.index == 0
    assert ref.reason["eligible_count"] == 1
    fast = snap_to_axis(ref.axis, *series[1])
    assert fast.counts["collision_dropped"] > 0
    assert fast.counts["max_shift_s"] <= 0.01 + 1e-12


def test_c2_keeps_every_value_with_half_period_shift():
    series, _channel, _peak = _c2()
    ref = select_reference(series)
    result = snap_to_axis(ref.axis, *series[1])
    assert result.counts["collision_dropped"] == 0
    assert result.counts["snapped_count"] == series[1][0].size
    assert result.counts["max_shift_s"] == pytest.approx(0.005, abs=1e-9)


def test_c4_duplicate_keeps_the_earlier_peak():
    series, _channel, _peak = _c4()
    ref = select_reference(series)
    assert ref.axis.size == series[0][0].size - 1
    result = snap_to_axis(ref.axis, *series[0])
    assert result.counts["duplicate_time_count"] == 1
    assert 40.0 in result.values[result.slots]


# --- I2 counter-example (spec §4.5) ----------------------------------------

def _i2_counter_example():
    # 10 (the max) at t=0.6 has neighbours 9/9 -> deviation 1. The 9 at t=0.9
    # has neighbours 10/-20 -> deviation 14. Both want slot 1; slot 2 is out
    # of tolerance for t=0.9, so the deviation rule alone drops the max.
    axis = np.array([0.0, 1.0, 2.0, 3.0])
    t = np.array([0.0, 0.6, 0.9, 2.0, 3.0])
    v = np.array([9.0, 10.0, 9.0, -20.0, 0.0])
    return axis, t, v


def test_i2_counter_example_loses_the_max_without_the_guard():
    axis, t, v = _i2_counter_example()
    bare = snap_to_axis(axis, t, v, extreme_guard=False)
    assert 10.0 not in bare.values[bare.slots]
    assert bare.counts["extremes_kept"] is False


def test_i2_guard_keeps_the_max():
    axis, t, v = _i2_counter_example()
    guarded = snap_to_axis(axis, t, v)
    assert 10.0 in guarded.values[guarded.slots]
    assert -20.0 in guarded.values[guarded.slots]
    assert guarded.counts["extreme_guard_count"] == 1
    assert guarded.counts["extremes_kept"] is True
    assert guarded.counts["collision_dropped"] == 1


def test_max_and_min_in_one_slot_shift_back_instead_of_dropping():
    axis = np.array([0.0, 1.0, 2.0, 3.0])
    # Slot 0 is empty-able: the first sample sits at slot 1 already.
    t = np.array([0.55, 0.6, 0.9, 2.0, 3.0])
    v = np.array([0.0, 10.0, -10.0, 1.0, 2.0])
    result = snap_to_axis(axis, t, v)
    measured = result.values[result.slots]
    assert 10.0 in measured and -10.0 in measured
    assert np.all(np.diff(result.sample_index) > 0)


# --- properties I1-I7 -------------------------------------------------------

def _random_clocks(rng):
    clocks = []
    n_clocks = int(rng.integers(3, 7))
    for k in range(n_clocks):
        dt = float(rng.choice([0.001, 0.002, 0.005, 0.01, 0.0019, 0.1]))
        start = float(rng.uniform(0.0, 0.05)) if k else 0.0
        if rng.random() < 0.3:
            start += float(rng.uniform(0.0, 2.0))  # partial coverage
        stop = float(rng.uniform(4.0, 6.0))
        t = np.arange(start, stop, dt)
        if rng.random() < 0.5:
            jitter = rng.uniform(-0.3, 0.3, t.size) * dt
            t = np.sort(t + jitter)
        if rng.random() < 0.5 and t.size > 10:
            dup = rng.choice(t.size - 1, size=max(1, t.size // 200), replace=False)
            t = np.sort(np.concatenate([t, t[dup]]))
        v = rng.standard_normal(t.size) * float(rng.uniform(0.1, 10.0))
        v[rng.integers(0, t.size)] = 25.0 * (1 + k)  # a lone spike
        if rng.random() < 0.4:
            v[rng.choice(t.size, size=3, replace=False)] = np.nan
        clocks.append((t, v))
    return clocks


@pytest.mark.parametrize("seed", range(12))
def test_alignment_invariants_on_random_clocks(seed):
    rng = np.random.default_rng(1000 + seed)
    clocks = _random_clocks(rng)
    ref = select_reference(clocks)
    axis = ref.axis
    # I5: the axis is real timestamps of one channel, strictly increasing.
    assert np.all(np.diff(axis) > 0)
    assert np.all(np.isin(axis, clocks[ref.index][0]))
    for t, v in clocks:
        if not (t[-1] >= axis[0] and t[0] <= axis[-1]):
            continue
        result = snap_to_axis(axis, t, v)
        again = snap_to_axis(axis, t, v)
        # I6: deterministic.
        assert result.values.tobytes() == again.values.tobytes()
        if result.kind == "identity":
            assert result.values.tobytes() == np.asarray(v, float).tobytes()
            continue
        slots = result.slots
        idx = result.sample_index
        # I1: measured values are the raw float64 values, bit for bit.
        assert result.values[slots].tobytes() == v[idx].tobytes()
        # I3: order preserved on both sides.
        assert np.all(np.diff(slots) > 0)
        assert np.all(np.diff(idx) > 0)
        # I4: every shift is within the local tolerance of its nearest slot.
        nearest = np.abs(axis[None, :] - t[idx][:, None]).argmin(axis=1) \
            if idx.size < 3000 else None
        if nearest is not None:
            for slot, raw, near in zip(slots, idx, nearest):
                assert abs(axis[slot] - t[raw]) <= _tolerance(axis, near) + 1e-15
        # I2: finite extremes of in-range samples survive as measured points.
        # "In range" per spec §4.3 step 7: within one end gap of the axis.
        in_range = (t >= axis[0] - (axis[1] - axis[0])) & (
            t <= axis[-1] + (axis[-1] - axis[-2])
        )
        finite = np.isfinite(v) & in_range
        if np.any(finite):
            measured = result.values[slots]
            assert np.nanmax(v[finite]) in measured
            assert np.nanmin(v[finite]) in measured
        # offset bookkeeping matches the raw times.
        np.testing.assert_allclose(
            result.offset_s, (t[idx] - axis[slots]).astype(np.float32),
        )
        # interpolated points never exceed their two real neighbours.
        finite_measured = np.isfinite(result.values[slots])
        if np.all(finite_measured) and slots.size > 1:
            lo = np.minimum(result.values[slots][:-1], result.values[slots][1:])
            hi = np.maximum(result.values[slots][:-1], result.values[slots][1:])
            for a, b, low, high in zip(slots[:-1], slots[1:], lo, hi):
                inner = result.values[a + 1:b]
                assert np.all(inner >= low - 1e-12) and np.all(inner <= high + 1e-12)


def test_i7_subset_clock_has_zero_offset_and_matches_v1():
    axis = np.arange(0, 1.0001, 0.001)
    t = axis[::10]
    v = np.sin(t * 13.0)
    result = snap_to_axis(axis, t, v)
    assert result.kind == "snap"
    assert np.all(result.offset_s == 0)
    assert result.counts["moved_count"] == 0
    np.testing.assert_array_equal(result.values, np.interp(axis, t, v))


def test_nan_loses_a_collision_to_a_finite_value():
    axis = np.array([0.0, 1.0, 2.0])
    t = np.array([0.0, 0.6, 0.9, 2.0])
    v = np.array([1.0, np.nan, 3.0, 4.0])
    result = snap_to_axis(axis, t, v)
    assert result.values[1] == 3.0


def test_outside_samples_beyond_one_gap_are_counted_not_placed():
    axis = np.array([1.0, 2.0, 3.0])
    t = np.array([-5.0, 0.2, 1.0, 2.0, 3.0, 3.5, 9.0])
    v = np.arange(7, dtype=float)
    result = snap_to_axis(axis, t, v)
    assert result.counts["outside_reference_count"] == 2
    assert -5.0 not in t[result.sample_index]
    assert result.slots[0] == 0


def test_endpoint_hold_is_counted():
    axis = np.arange(0, 1.0001, 0.25)
    result = snap_to_axis(axis, np.array([0.5, 0.75, 1.0]), np.array([7.0, 8.0, 9.0]))
    assert result.counts["endpoint_fill_count"] == 2
    assert result.values[0] == 7.0


def test_no_samples_can_land_on_the_reference():
    axis = np.arange(200, 10001) / 1000
    result = snap_to_axis(axis, np.array([0.0, 10.1]), np.array([1.0, 2.0]))

    assert result.kind == "no-sample"
    assert result.values.size == result.slots.size == result.offset_s.size == 0
    assert result.counts["snapped_count"] == 0
    assert result.counts["outside_reference_count"] == 2


def test_samples_inside_reference_gap_keep_their_recorded_time():
    fast = np.r_[np.arange(0, 4001), np.arange(6000, 10001)] / 1000
    slow = np.arange(0, 1001) / 100
    reference = select_reference([(fast, fast), (slow, slow)], coverage_min=0.75)
    assert reference.index == 0

    result = snap_to_axis(reference, slow, slow)

    gap_samples = slow[(slow > 4) & (slow < 6)]
    measured_time = reference.axis[result.slots]
    measured_values = result.values[result.slots]
    np.testing.assert_array_equal(measured_values[(measured_time > 4) & (measured_time < 6)],
                                  gap_samples)
    np.testing.assert_array_equal(measured_time[(measured_values > 4) & (measured_values < 6)],
                                  gap_samples)
    cap = SNAP_TOLERANCE_STEPS * reference.reason["median_dt"]
    assert result.counts["max_shift_s"] <= cap
    assert np.max(np.abs(measured_values - measured_time)) <= cap


def test_irregular_clock_caps_shift_without_creating_a_recording_gap():
    axis = np.array([0, 1, 2, 3, 8, 9, 10, 11], dtype=float)
    raw = np.array([3.1, 3.5, 4.5, 5.4, 5.5, 8.0])
    result = snap_to_axis(axis, raw, raw)

    assert result.counts["outside_reference_count"] == 2
    assert result.counts["max_shift_s"] <= 2.25
    assert 5.4 not in result.values[result.slots]
    assert 5.5 not in result.values[result.slots]


def test_reference_coverage_discounts_a_large_recording_gap():
    fast = np.r_[np.arange(0, 4001), np.arange(6000, 10001)] / 1000
    slow = np.arange(0, 1001) / 100

    reference = select_reference([(fast, fast), (slow, slow)])

    assert reference.index == 1
    assert reference.reason["eligible_count"] == 1


def _sequential_oracle(slots, t, g, dev, extreme, axis, starts, guard_on=True):
    """Plain sample-by-sample reading of spec §4.3 steps 3-5 (test oracle).

    Kept deliberately naive: the product kernel evaluates the same rule
    vectorised and must agree with this walk slot for slot.
    """
    n = axis.size
    m = slots.size
    # Plain lists: scalar access on Python lists is several times cheaper
    # than on ndarrays, and this loop is the only per-sample code.
    axis = axis.tolist()
    t = t.tolist()
    g = g.tolist()
    s_list = slots.tolist()
    moved = dropped = guard = 0
    starts = starts.tolist()
    k = 0
    n_starts = len(starts)
    while k < n_starts:
        i = starts[k]
        # The sample before a segment start lies in an untouched run, so it
        # sits on its nearest slot.
        j = i - 1
        last = s_list[j]
        last_owner = j
        prev_owner = j - 1
        while prev_owner >= 0 and s_list[prev_owner] < 0:
            prev_owner -= 1
        while i < m:
            si = s_list[i]
            if si > last:
                break
            cand = last + 1
            ti = t[i]
            if cand < n and abs(axis[cand] - ti) <= g[i]:
                s_list[i] = cand
                moved += 1
                prev_owner = last_owner
                last = cand
                last_owner = i
                i += 1
                continue
            jo = last_owner
            prev_slot = s_list[prev_owner] if prev_owner >= 0 else -1
            # Without the occupant, the newcomer's earliest reachable slot.
            q = si if si > prev_slot else prev_slot + 1
            new_ext = guard_on and extreme[i]
            if abs(axis[q] - ti) > g[i]:
                # It cannot stand anywhere after the previous sample. A
                # channel extreme takes its nearest slot instead and evicts
                # the earlier, non-extreme samples sitting on it or later.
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
                        if extreme[k2]:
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
                        i += 1
                        continue
                s_list[i] = -1
                dropped += 1
                i += 1
                continue
            keep_new = dev[i] > dev[jo]
            old_ext = guard_on and extreme[jo]
            if keep_new and old_ext and not new_ext:
                keep_new = False
                guard += 1
            elif not keep_new and new_ext and not old_ext:
                keep_new = True
                guard += 1
            elif new_ext and old_ext:
                # Max and min want one slot: keep both if the occupant can step
                # back to an earlier free slot and the newcomer still fits after it.
                tj = t[jo]
                gj = g[jo]
                a = prev_slot + 1
                while a < last and abs(axis[a] - tj) > gj:
                    a += 1
                evict_prev = False
                if (
                    a >= last
                    and prev_owner >= 0
                    and not extreme[prev_owner]
                    and abs(axis[prev_slot] - tj) <= gj
                ):
                    # No free slot in between: take the previous, ordinary
                    # sample's slot instead.
                    a = prev_slot
                    evict_prev = True
                b = si if si > a else a + 1
                if (
                    a < last
                    and b <= last
                    and abs(axis[b] - ti) <= g[i]
                ):
                    if evict_prev:
                        s_list[prev_owner] = -1
                        dropped += 1
                    s_list[jo] = a
                    s_list[i] = b
                    moved += 1
                    guard += 1
                    prev_owner = jo
                    last = b
                    last_owner = i
                    i += 1
                    continue
            dropped += 1
            if keep_new:
                s_list[jo] = -1
                s_list[i] = q
                last = q
                last_owner = i
            else:
                s_list[i] = -1
            i += 1
        # The walk stopped at a sample whose nearest slot is past ``last``;
        # such a sample is never a segment start, and everything up to the
        # next start keeps its nearest slot.
        k = bisect_right(starts, i, k)
    slots[:] = np.asarray(s_list, dtype=slots.dtype)
    return moved, dropped, guard


def _oracle_snap(axis, t, v):
    n = axis.size
    pos = np.searchsorted(axis, t)
    left = np.clip(pos - 1, 0, n - 1)
    right = np.clip(pos, 0, n - 1)
    near = np.where(np.abs(t - axis[left]) <= np.abs(axis[right] - t), left, right)
    gaps = np.diff(axis)
    tol = np.maximum(
        np.where(near > 0, gaps[np.clip(near - 1, 0, n - 2)], 0.0),
        np.where(near < n - 1, gaps[np.clip(near, 0, n - 2)], 0.0),
    )
    median = np.median(gaps)
    tol = np.minimum(tol, SNAP_TOLERANCE_STEPS * median)
    for i, gap in enumerate(gaps):
        if gap > RECORDING_GAP_STEPS * median:
            for j, raw in enumerate(t):
                if axis[i] < raw < axis[i + 1]:
                    tol[j] = 0.0
                else:
                    tol[j] = min(tol[j], abs(raw - axis[i]), abs(raw - axis[i + 1]))
    keep = np.flatnonzero(np.abs(axis[near] - t) <= tol)
    slots = near[keep].astype(np.int64)
    dev = _deviation(v)[keep]
    ext = _extreme_flags(v[keep])
    starts = np.arange(1, keep.size)
    _sequential_oracle(slots, t[keep], tol[keep], dev.tolist(), ext.tolist(),
                       axis, starts)
    placed = slots >= 0
    return slots[placed], keep[placed]


@pytest.mark.parametrize("seed", range(40))
def test_vectorised_placement_matches_the_sequential_oracle(seed):
    rng = np.random.default_rng(5000 + seed)
    clocks = _random_clocks(rng)
    axis = select_reference(clocks).axis
    for t, v in clocks:
        if not (t[-1] >= axis[0] and t[0] <= axis[-1]):
            continue
        result = snap_to_axis(axis, t, v)
        if result.kind == "identity":
            continue
        slots, index = _oracle_snap(axis, t, v)
        np.testing.assert_array_equal(result.slots, slots)
        np.testing.assert_array_equal(result.sample_index, index)


# --- reference choice (spec §4.2) ------------------------------------------

def test_reference_prefers_smallest_step_among_covering_clocks():
    t_slow = np.arange(0, 10.0001, 0.1)
    t_fast = np.arange(0, 10.0001, 0.01)
    choice = select_reference([(t_slow, t_slow), (t_fast, t_fast)])
    assert choice.index == 1
    assert choice.reason["eligible_count"] == 2


def test_reference_tie_prefers_more_points_then_earlier():
    a = np.arange(0, 1.0001, 0.01)
    b = np.arange(0, 1.0101, 0.01)
    assert select_reference([(a, a), (b, b)]).index == 1
    assert select_reference([(a, a), (a.copy(), a)]).index == 0


def test_reference_falls_back_to_best_coverage():
    a = np.arange(0, 1.0, 0.001)
    b = np.arange(5, 7.0, 0.01)
    c = np.arange(9, 10.0, 0.1)
    choice = select_reference([(a, a), (b, b), (c, c)])
    assert choice.reason["eligible_count"] == 0
    assert choice.index == 1


def test_coverage_threshold_is_the_calibrated_value():
    assert REFERENCE_COVERAGE_MIN == 0.95
    long = np.arange(0, 100.0001, 0.1)
    almost = np.arange(4.0, 100.0001, 0.01)  # 96 % coverage, 10x faster
    assert select_reference([(long, long), (almost, almost)]).index == 1
    short = np.arange(6.0, 100.0001, 0.01)  # 94 %
    assert select_reference([(long, long), (short, short)]).index == 0


def test_duplicate_bursts_do_not_make_a_clock_look_fast():
    base = np.arange(0, 1.0001, 0.01)
    bursty = np.repeat(np.arange(0, 1.0001, 0.02), 3)
    assert select_reference([(base, base), (bursty, bursty)]).index == 0


def test_identity_is_a_bitwise_copy():
    t = np.arange(0, 1.0, 0.003)
    v = np.random.default_rng(3).standard_normal(t.size)
    result = snap_to_axis(t.copy(), t, v)
    assert result.kind == "identity"
    assert result.values.tobytes() == v.tobytes()
    assert result.slots is None


# --- performance and boundary ----------------------------------------------

@pytest.mark.slow
def test_worst_case_dense_collisions_stay_fast():
    rng = np.random.default_rng(0)
    t = np.arange(200_000) * 1e-4
    v = rng.standard_normal(t.size)
    axis = np.arange(20_001) * 1e-3
    started = time.perf_counter()
    result = snap_to_axis(axis, t, v)
    elapsed = time.perf_counter() - started
    assert result.counts["collision_dropped"] > 170_000
    assert result.counts["extremes_kept"] is True
    assert elapsed < 0.5, elapsed


def test_kernel_import_stays_light():
    code = (
        "import sys; import mf4_analyzer.io.shared_axis_alignment;"
        "bad = [m for m in ('pandas', 'asammdf', 'PyQt5') if m in sys.modules];"
        "print(','.join(bad))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == ""
