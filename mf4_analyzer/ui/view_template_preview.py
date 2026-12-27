"""Sample and encode the local preview of a time View template without Qt."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import re
import zlib

import numpy as np

from ..signal.envelope import build_envelope


MAX_CURVES = 12
_MAX_BYTES = 24 * 1024
_BREAK = b"\xff\xff"
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class PreviewCurve:
    name: str
    points: bytes
    color: tuple[str, str, str] = ("", "", "")


@dataclass(frozen=True)
class TemplatePreview:
    x: tuple[str, str]
    curves: tuple[PreviewCurve, ...]
    # The template was edited by hand since these curves were drawn.
    stale: bool = False


def point_limit(count):
    return min(2000, 6000 // count)


def usable_curves(template, preview):
    axis = template.x
    if not (preview and template.keep.x and axis and preview.x == (axis.mode, axis.name)):
        return frozenset()
    names = {c.name for c in template.channels}
    return frozenset(c.name for c in preview.curves if c.name in names and c.points)


def _unit(values, bounds):
    lo, hi = map(float, bounds)
    if lo == hi:
        return np.full(len(values), .5)
    result = np.subtract(values, lo, dtype=float)
    result /= hi - lo
    return np.clip(result, 0., 1., out=result)


def _even(points, count):
    if len(points) <= count:
        return points
    return points[np.linspace(0, len(points) - 1, count, dtype=np.intp)]


def _rdp(grid, tolerance):
    """Simplify one grid stroke. Stop when the fallback is inevitable."""
    keep = np.zeros(len(grid), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(grid) - 1)]
    count = 2
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        dx, dy = grid[end] - grid[start]
        u, v = (grid[start + 1:end] - grid[start]).T
        length_sq = dx * dx + dy * dy
        if length_sq:
            projection = (u * dx + v * dy) / length_sq
            np.clip(projection, 0, 1, out=projection)
            u -= projection * dx
            v -= projection * dy
        distances = u * u + v * v
        i = distances.argmax()
        if distances[i] > tolerance * tolerance:
            # Alternating plateaus can tie at thousands of points. Splitting
            # off one point each time would make this path quadratic.
            if len(distances) > 128 and (i < 8 or i > len(distances) - 9):
                ties = np.flatnonzero(distances == distances[i])
                i = ties[len(ties) // 2]
            count += 1
            if count > 2000:
                return grid
            index = start + 1 + i
            keep[index] = True
            stack.extend(((start, index), (index, end)))
    return grid[keep]


def _exceeds_budget(stroke, tolerance):
    # A segment fitting three samples must cover their triangle in a strip
    # of width 2 * tolerance. If even the shortest altitude is larger, the
    # middle sample must be kept. Count only disjoint triples, stopping the
    # probe after 3000. False negatives simply take the normal RDP path.
    a, b, c = stroke[:9000].reshape(-1, 3, 2).transpose(1, 0, 2)
    u, v = b - a, c - a
    area2 = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
    longest = np.maximum.reduce([np.hypot(*edge.T) for edge in (u, v, c - b)])
    return np.count_nonzero(area2 > 2 * tolerance * longest) > 2000


def _loop(points):
    for size, tolerances in ((160, (.35, 1.)), (96, (1.5,))):
        grid = np.rint(points * size)
        different = (grid[1:] != grid[:-1]).any(axis=1)
        keep = np.r_[True, different]
        keep[-1] = True
        # Grid cells only identify redundant samples. Snapping retained
        # vertices to the grid introduces sharp turns in smooth loops.
        stroke = points[keep]
        if len(stroke) > 20_000 and _exceeds_budget(stroke, tolerances[-1] / size):
            continue
        for tolerance in tolerances:
            reduced = _rdp(stroke, tolerance / size)
            if len(reduced) <= 2000:
                return reduced
    return _even(stroke, 2000)


def _stroke(x, y, x_range, y_range, monotonic, share):
    if not monotonic and len(x) > 60_000 * share:
        indices = np.linspace(0, len(x) - 1, max(2, int(60_000 * share)), dtype=np.intp)
        x, y = x[indices], y[indices]
    x, y = _unit(x, x_range), _unit(y, y_range)
    if not monotonic:
        return _loop(np.column_stack((x, y)))
    ex, ey = build_envelope(x, y, xlim=(0., 1.), pixel_width=max(1, round(120 * share)),
                            is_monotonic=True)
    # Constant buckets keep their first sample only. Draw the complete span.
    points = np.column_stack((ex, ey))
    if ex[0] != x[0]:
        points = np.vstack(((x[0], y[0]), points))
    if ex[-1] != x[-1]:
        points = np.vstack((points, (x[-1], y[-1])))
    return _rdp(points, .35 / 160)


def sample_curve(x, y, x_range, y_range, monotonic, limit=2000):
    """Map aligned real vectors to byte pairs, with 0 at the bottom.

    Split before either reducer: even a single invalid sample between two
    selected points must never become a connecting stroke.
    """
    x, y = np.asarray(x), np.asarray(y)
    if x.ndim != 1 or x.shape != y.shape or any(v.dtype.kind not in "biuf" for v in (x, y)):
        raise ValueError("Expected aligned one-dimensional numeric samples")
    limit = min(2000, limit)
    if not len(x) or limit < 1 or not np.isfinite((x_range, y_range)).all():
        return b""
    valid = np.isfinite(x) & np.isfinite(y)
    if valid.all():
        strokes = [(0, len(x))]
    else:
        runs = np.flatnonzero(np.diff(np.r_[False, valid, False])).reshape(-1, 2)
        if not len(runs):
            return b""
        # Always reserve both a point and its separator before distributing
        # spare vertices. Drop whole strokes if even that will not fit.
        strokes = _even(runs, (limit + 1) // 2).tolist()
    total = sum(end - start for start, end in strokes)
    pieces = [
        _stroke(x[a:b], y[a:b], x_range, y_range, monotonic, (b - a) / total)
        for a, b in strokes
    ]
    # Allocate the remaining budget according to the reduced shape. A short
    # burst after a long constant run may still contain the whole peak.
    spare = limit + 1 - 2 * len(pieces)
    needed = sum(len(p) - 1 for p in pieces)
    if needed > spare:
        pieces = [_even(p, 1 + (len(p) - 1) * spare // needed) for p in pieces]
    return _BREAK.join(np.rint(p * 254).astype(np.uint8).tobytes() for p in pieces)


def encode(preview):
    curves = [[c.name, base64.b64encode(zlib.compress(c.points)).decode("ascii"), c.color]
              for c in preview.curves]
    # Older versions ignore the extra key and keep showing the old curves.
    stale = {"stale": True} if preview.stale else {}
    raw = json.dumps({"v": 2, "x": preview.x, "curves": curves, **stale},
                     ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode()) > _MAX_BYTES:
        raise ValueError("模板小图超过 24 KB")
    return raw


def _name(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        return False
    # JSON escape sequences may decode to isolated UTF-16 surrogates.
    value.encode()
    return True


def decode(raw):
    """Discard a damaged local preview, without involving the template store."""
    if not isinstance(raw, str) or len(raw) > _MAX_BYTES:
        return None
    try:
        if len(raw.encode()) > _MAX_BYTES:
            return None
        obj = json.loads(raw)
        if not isinstance(obj, dict) or type(obj["v"]) is not int or obj["v"] != 2:
            return None
        x, rows = obj["x"], obj["curves"]
        if not isinstance(x, list) or len(x) != 2:
            return None
        if x != ["time", ""] and not (x[0] == "channel" and _name(x[1])):
            return None
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CURVES:
            return None
        limit = 2 * point_limit(len(rows))
        curves = []
        names = set()
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                return None
            name, data, color = row
            if not _name(name) or name in names or not isinstance(data, str):
                return None
            if (not isinstance(color, list) or len(color) != 3
                    or any(not isinstance(c, str) or c and not _COLOR.fullmatch(c) for c in color)):
                return None
            names.add(name)
            stream = zlib.decompressobj()
            points = stream.decompress(base64.b64decode(data, validate=True), limit + 1)
            if (not stream.eof or stream.unused_data or not points
                    or len(points) > limit or len(points) % 2):
                return None
            if 255 in points:
                if points.startswith(_BREAK) or points.endswith(_BREAK) or _BREAK * 2 in points:
                    return None
                if any((a == 255) != (b == 255) for a, b in zip(points[::2], points[1::2])):
                    return None
            curves.append(PreviewCurve(name, points, tuple(color)))
        return TemplatePreview(tuple(x), tuple(curves), obj.get("stale") is True)
    except (ValueError, KeyError, RecursionError, zlib.error):
        return None
