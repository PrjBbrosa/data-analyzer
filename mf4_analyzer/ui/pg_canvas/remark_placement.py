"""Bounded label placement in logical scene pixels. No Qt or data access."""
from __future__ import annotations

from math import ceil, floor
from typing import NamedTuple

import numpy as np


class Placement(NamedTuple):
    x: float
    y: float
    crowded: bool


_STEP = 4
_RADIUS = 76


def _occupancy(curves, origin, shape):
    """Rasterize vertical spans by accumulating just their starts and ends."""
    ox, oy = origin
    rows, cols = shape
    counts = np.zeros((rows + 1, cols), dtype=np.int32)
    if isinstance(curves, tuple) and len(curves) == 3 and np.isscalar(curves[0]):
        curves = (curves,)
    # Group curves sharing the same pixel columns to keep NumPy work batched.
    groups = {}
    for left, low, high in curves:
        start = max(0, ceil(ox - left))
        stop = min(low.shape[-1], ceil(ox + cols * _STEP - left))
        if start >= stop:
            continue
        group = groups.setdefault((left + start, stop - start), ([], []))
        group[0].append(low[..., start:stop])
        group[1].append(high[..., start:stop])
    for (left, size), (lower, upper) in groups.items():
        a = np.asarray(lower[0] if len(lower) == 1 else lower).reshape(-1, size)
        b = np.asarray(upper[0] if len(upper) == 1 else upper).reshape(-1, size)
        x = ((np.arange(size) + left - ox) / _STEP).astype(np.int32)
        good = np.isfinite(a) & np.isfinite(b) & (a <= b)
        lo = np.where(good, (a - oy - 1.5) / _STEP, 0).clip(0, rows).astype(np.int32)
        hi = np.where(good, (b - oy + 1.5 + _STEP) / _STEP, 0).clip(0, rows).astype(np.int32)
        for edge, sign in ((lo, 1), (hi, -1)):
            cells = (edge * cols + x).ravel()
            counts += sign * np.bincount(cells, minlength=counts.size).reshape(counts.shape)
    return np.cumsum(counts[:-1], axis=0, dtype=np.int32) > 0


def _positions(low, high, point, extent):
    lo = max(low + 2, point - extent - _RADIUS)
    hi = min(high - extent - 2, point + _RADIUS)
    if hi < lo:
        return np.empty(0)
    return np.arange(lo, hi + .01, _STEP)


def place_label(point, size, bounds, curves, obstacles=(), *, previous=None, keep=False):
    """Find a top-left corner in a local 4 px lattice.

    All positions are absolute. Bounds and obstacles are (left, top, right,
    bottom). Each curve is (first_x, top, bottom), one value per logical
    column, with NaNs for gaps. A stack of curves may share a single first_x.
    None denotes unavailable geometry, while an empty list denotes clear space.
    """
    px, py = point
    w, h = size
    left, top, right, bottom = bounds
    side = px + 12
    if side + w > right and px - 12 - w >= left:
        side = px - 12 - w
    fallback = Placement(
        max(left, min(side, right - w)),
        max(top, min(py - h / 2, bottom - h)), True,
    )
    if curves is None or w > right - left or h > bottom - top:
        return fallback
    xx = _positions(left, right, px, w)
    yy = _positions(top, bottom, py, h)
    if not len(xx) or not len(yy):
        return fallback
    ox = floor((xx[0] - 2) / _STEP) * _STEP
    oy = floor((yy[0] - 1) / _STEP) * _STEP
    cols = ceil((xx[-1] + w + 2 - ox) / _STEP)
    rows = ceil((yy[-1] + h + 1 - oy) / _STEP)
    ink = _occupancy(curves, (ox, oy), (rows, cols)).astype(np.uint8)
    for l, t, r, b in obstacles:
        x0, y0 = max(0, floor((l-ox-2)/_STEP)), max(0, floor((t-oy-1)/_STEP))
        x1, y1 = min(cols, ceil((r-ox+2)/_STEP)), min(rows, ceil((b-oy+1)/_STEP))
        if x1 > x0 and y1 > y0:
            # Keep text distinct even when all cells already contain a trace.
            ink[y0:y1, x0:x1] = 24
    if previous is not None and keep:
        x, y = previous
        if (left <= x <= right-w and top <= y <= bottom-h
                and x >= ox and y >= oy and x+w <= ox+cols*_STEP and y+h <= oy+rows*_STEP
                and not ink[floor((y-oy)/_STEP):ceil((y+h-oy)/_STEP),
                            floor((x-ox)/_STEP):ceil((x+w-ox)/_STEP)].any()):
            return Placement(x, y, False)

    prefix = np.zeros((rows + 1, cols + 1), dtype=np.int32)
    prefix[1:, 1:] = ink.cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
    x0 = ((xx - ox) / _STEP).astype(np.int32)
    x1 = np.ceil((xx + w - ox) / _STEP).astype(np.int32)
    y0 = ((yy - oy) / _STEP).astype(np.int32)
    y1 = np.ceil((yy + h - oy) / _STEP).astype(np.int32)
    strips = prefix[y1] - prefix[y0]
    overlap = strips[:, x1] - strips[:, x0]
    dx = np.clip(px, xx, xx+w) - px
    dy = np.clip(py, yy, yy+h) - py
    distance = np.hypot(dx, dy[:, None])
    cost = distance + .35 * np.minimum(abs(dx), abs(dy[:, None])) + 1.5 * (dy[:, None] > 0)
    if previous is not None:
        cost += .25 * np.hypot(xx - previous[0], (yy - previous[1])[:, None])
    cost += 40 * overlap
    cost[(distance < 9) | (distance > _RADIUS)] = np.inf
    flat = cost.ravel()
    count = min(32, flat.size)
    candidates = np.argpartition(flat, count - 1)[:count]
    candidates = candidates[np.isfinite(flat[candidates])]
    if not candidates.size:
        return fallback
    i, j = np.divmod(candidates, xx.size)
    lengths = distance[i, j, None]
    # Sample only the visible portion of the leader, excluding the dot.
    if ink.any() and lengths.max() >= 20:
        steps = np.arange(9, _RADIUS, _STEP)
        weight = steps / lengths
        x = ((px - ox + dx[j, None] * weight) / _STEP).astype(np.int32).clip(0, cols-1)
        y = ((py - oy + dy[i, None] * weight) / _STEP).astype(np.int32).clip(0, rows-1)
        crossings = (ink[y, x] != 0) & (steps < lengths - 6) & (lengths >= 20)
        cost[i, j] += 9 * crossings.sum(axis=1)
    k = cost[i, j].argmin()
    a, b = i[k], j[k]
    return Placement(float(xx[b]), float(yy[a]), bool(overlap[a, b]))
