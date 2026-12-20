"""Time-domain cursor reads on ordinary and shared-grid channels."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import isfinite

import numpy as np


@dataclass(frozen=True, slots=True)
class CursorSampleRead:
    t: float | None
    value: float | None
    index: int | None
    measured: bool
    mode: str


NO_SAMPLE = CursorSampleRead(None, None, None, False, "none")


@dataclass(frozen=True, slots=True, eq=False)
class CursorSampleAxis:
    times: np.ndarray
    rows: np.ndarray | None

    def source_index(self, index):
        return index if self.rows is None else int(self.rows[index])


@dataclass(frozen=True, slots=True, eq=False)
class CursorSampleAxes:
    times: np.ndarray
    values: np.ndarray
    mask: np.ndarray | None
    finite: CursorSampleAxis
    measured: CursorSampleAxis

    def matches(self, times, values, mask):
        return self.times is times and self.values is values and self.mask is mask


def prepare_sample_axes(times, values, measured_mask):
    """Prepare finite and measured axes, retaining indices on the source grid."""
    times = np.asarray(times)
    values = np.asarray(values)
    mask = None if measured_mask is None else np.asarray(measured_mask, dtype=bool)
    if times.ndim != 1 or times.shape != values.shape or (
        mask is not None and mask.shape != times.shape
    ):
        empty = CursorSampleAxis(np.empty(0, dtype=float), None)
        return CursorSampleAxes(times, values, mask, empty, empty)

    valid = np.isfinite(times) & np.isfinite(values)
    if valid.all():
        axis, rows = times, None
    else:
        rows = np.flatnonzero(valid)
        axis = times[rows]
    if np.any(axis[1:] < axis[:-1]):
        order = np.argsort(axis, kind="stable")
        axis = axis[order]
        rows = order if rows is None else rows[order]
    finite = CursorSampleAxis(axis, rows)
    measured = finite
    if mask is not None:
        selected = mask if rows is None else mask[rows]
        measured_rows = np.flatnonzero(selected) if rows is None else rows[selected]
        measured = CursorSampleAxis(axis[selected], measured_rows)
    return CursorSampleAxes(times, values, mask, finite, measured)


def _point(axis, values, position, mode):
    index = axis.source_index(position)
    return CursorSampleRead(
        float(axis.times[position]), float(values[index]), index, mode == "sample", mode,
    )


def _nearest(axis, values, x):
    stamps = axis.times
    if not len(stamps):
        return NO_SAMPLE
    right = int(stamps.searchsorted(x))
    if right >= len(stamps):
        return _point(axis, values, len(stamps) - 1, "sample")
    if right and (stamps[right] != x and x - stamps[right - 1] <= stamps[right] - x):
        right -= 1
    return _point(axis, values, right, "sample")


def _line_value(axis, values, right, x, bridge_gaps):
    """Linear value between positions right-1 and right; None across a break."""
    left = right - 1
    if not bridge_gaps and axis.rows is not None and axis.rows[right] - axis.rows[left] != 1:
        return None
    left_t, right_t = float(axis.times[left]), float(axis.times[right])
    left_y = float(values[axis.source_index(left)])
    right_y = float(values[axis.source_index(right)])
    return left_y + (x - left_t) / (right_t - left_t) * (right_y - left_y)


def read_at_x(
    times, values, measured_mask, x, *, policy, axes=None, computed=False, aligned=None,
    bridge_gaps=True,
):
    """Read at x. Pass prepared axes to reuse validation, filtering and sorting.

    ``bridge_gaps=False`` keeps ``interpolated`` on the drawn line: across a
    non-finite row the canvas breaks the curve, so the read falls back to the
    nearest measured sample instead of joining the two sides.
    """
    if policy not in ("nearest_measured", "exact_measured", "interpolated"):
        raise ValueError(f"Unknown cursor sampling policy: {policy}")
    if not isfinite(x):
        return NO_SAMPLE
    if axes is None:
        axes = prepare_sample_axes(times, values, measured_mask)
    measured = axes.measured
    if computed and policy == "exact_measured":
        return NO_SAMPLE
    if policy == "exact_measured":
        axis = measured
    else:
        axis = axes.finite if computed or aligned or policy == "interpolated" else measured
    stamps = axis.times
    count = len(stamps)
    if not count:
        return NO_SAMPLE

    right = int(stamps.searchsorted(x))
    exact = right < count and stamps[right] == x
    if computed:
        if policy == "interpolated" and not exact and 0 < right < count:
            value = _line_value(axis, axes.values, right, x, bridge_gaps)
            if value is not None:
                return CursorSampleRead(float(x), value, None, False, "computed")
        index = right if exact or right == 0 else right - 1
        if not exact and 0 < right < count and stamps[right] - x < x - stamps[index]:
            index = right
        return _point(axis, axes.values, index, "computed")
    if policy == "exact_measured":
        return _point(axis, axes.values, right, "sample") if exact else NO_SAMPLE

    if x < stamps[0] or x > stamps[-1]:
        return _point(axis, axes.values, 0 if right == 0 else count - 1, "endpoint_hold")

    if aligned == "held" and not (exact and (axes.mask is None or axes.mask[axis.source_index(right)])):
        index = right if exact else right - 1
        mode = "endpoint_hold" if not len(measured.times) or x < measured.times[0] else "zero_order_hold"
        return _point(axis, axes.values, index, mode)

    if policy == "nearest_measured" and not aligned:
        left = right - 1
        index = right if exact or stamps[right] - x < x - stamps[left] else left
        return _point(axis, axes.values, index, "sample")

    measured_stamps = measured.times
    held = len(measured_stamps) and (x < measured_stamps[0] or x > measured_stamps[-1])
    mode = "endpoint_hold" if held else "interpolated"
    if exact:
        if axes.mask is None or axes.mask[axis.source_index(right)]:
            mode = "sample"
        elif right + 1 < count and stamps[right + 1] == x:
            match = int(measured_stamps.searchsorted(x))
            if match < len(measured_stamps) and measured_stamps[match] == x:
                return _point(measured, axes.values, match, "sample")
        return _point(axis, axes.values, right, mode)

    value = _line_value(axis, axes.values, right, x, bridge_gaps)
    if value is None:
        return _nearest(measured, axes.values, x)
    return CursorSampleRead(float(x), value, None, False, mode)


class SampleBudgetExceeded(Exception):
    """The nearest visible sample cannot be established within the query cap."""


@dataclass(slots=True)
class SampleBudget:
    """One shared cap across all curves in one screen hit, including misses."""

    remaining: int = 196608

    def nearest(self, xs, ys, mask, *, ordered, center, scales, radius, cached=None):
        """Find a real row only, without a cold sort, full conversion or interpolation.

        Reuse the cursor's measured index when available. Otherwise bisect
        monotone X directly (NumPy may copy an entire strided or float32 axis
        for a search with float64 keys). A folded axis without an index is
        eligible only when the entire branch set fits a small local window.
        """
        if (xs.ndim != 1 or xs.shape != ys.shape or not xs.size
                or xs.dtype.kind not in "iuf" or ys.dtype.kind not in "biuf"
                or (mask is not None and (not isinstance(mask, np.ndarray) or mask.shape != xs.shape))):
            return None
        x, y = center
        sx, sy = scales
        if not sx or not sy or not all(map(isfinite, (x, y, sx, sy))):
            return None
        axis, rows = xs, None
        if cached is not None and cached.matches(xs, ys, mask):
            axis, rows = cached.measured.times, cached.measured.rows
            ordered = True
        if ordered:
            width = radius / abs(sx)
            lo, hi = bisect_left(axis, x - width), bisect_right(axis, x + width)
        elif xs.size <= 4096:
            lo, hi = 0, xs.size
        else:
            raise SampleBudgetExceeded
        count = hi - lo
        if count <= 0:
            return None
        if count > min(self.remaining, 49152):
            raise SampleBudgetExceeded
        self.remaining -= count
        tx = axis[lo:hi]
        if ordered and count > 512 and np.any(tx[512:] == tx[:-512]):
            raise SampleBudgetExceeded
        selected = slice(lo, hi) if rows is None else rows[lo:hi]
        ty = ys[selected]
        with np.errstate(invalid="ignore", over="ignore"):
            # Two local temporary arrays only. The originals can be
            # strided, integer, read-only, or backed by a recording.
            d2 = np.subtract(tx, x, dtype=float)
            d2 *= sx
            np.square(d2, out=d2)
            dy = np.subtract(ty, y, dtype=float)
            dy *= sy
            np.square(dy, out=dy)
            d2 += dy
        d2[~np.isfinite(d2)] = np.inf
        if mask is not None:
            d2[~np.asarray(mask[selected], dtype=bool)] = np.inf
        j = int(d2.argmin())
        if d2[j] > radius * radius:
            return None
        # Two records with identical coordinates cannot be identified from
        # persisted X/Y alone. Do not silently choose the first branch.
        if np.count_nonzero((tx == tx[j]) & (ty == ty[j])) != 1:
            raise SampleBudgetExceeded
        return (lo + j if rows is None else int(rows[lo + j])), float(d2[j])
