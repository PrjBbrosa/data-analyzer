"""Bounded, screen-space picking for the passive time and spectrum readouts."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from math import hypot, isclose, isfinite
from time import perf_counter

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QPointF

from .annotations import _source_tuple
from .cursor_sampling import SampleBudget, SampleBudgetExceeded


@dataclass(frozen=True, slots=True, eq=False)
class _Target:
    key: tuple
    name: str
    unit_x: str
    unit_y: str
    color: str
    vb: object
    source: tuple | None
    panel: str
    plot: object


@dataclass(frozen=True, slots=True)
class HoverSample(_Target):
    x: float
    y: float
    pos: QPointF
    index: int
    extremum: str = ""
    show_name: bool = False


@dataclass(frozen=True, slots=True, eq=False)
class _Curve(_Target):
    xs: np.ndarray
    ys: np.ndarray
    ordered: bool
    mask: np.ndarray | None = None
    cached: object = None

    def at(self, view, index, *, extremum="", show_name=False):
        x, y = float(self.xs[index]), float(self.ys[index])
        pos = view.viewportTransform().map(self.vb.mapViewToScene(QPointF(x, y)))
        return HoverSample(self.key, self.name, self.unit_x, self.unit_y, self.color,
                           self.vb, self.source, self.panel, self.plot, x, y, pos, index,
                           extremum, show_name)


def _visible(vb, scene):
    return (vb is not None and not sip.isdeleted(vb) and vb.isVisible()
            and (scene is None or vb.sceneBoundingRect().contains(scene)))


def _time_rows(canvas, scene):
    lines = canvas._channel_lines
    viewport = canvas._subplot_viewport
    if scene is not None and viewport.rows and not canvas._overlay_mode:
        # Include partially scrolled rows even when the active cursor scope
        # excludes them. Hidden companions are checked live on their own PDI.
        for i, (vb, _) in viewport.wheel_axis_pairs():
            if _visible(vb, scene):
                for key in viewport.rows[i].members:
                    if key in lines:
                        yield key, lines.display_label(key), lines[key]
    else:
        yield from lines.composite_items()


def _time_curves(canvas, scene, *, alignment=False):
    """With no scene point, list enabled rows including scrollable subplots."""
    cursor = canvas._cursor
    lines = canvas._channel_lines
    for ck, name, (handle, line) in _time_rows(canvas, scene):
        vb = handle.view_box
        if not _visible(vb, scene) or "log" in (handle.get_xscale(), handle.get_yscale()):
            continue
        curve = line.plot_data_item
        if sip.isdeleted(curve) or not curve.isVisible():
            continue
        native = cursor._native_query_for(ck)
        if native is not None and native.is_closed():
            continue
        xs, ys, color, unit = canvas.channel_data[ck]
        ordered = canvas._channel_is_monotonic.get(ck)
        # A filter companion draws a computed value even over a synthetic hold.
        # During alignment its eligible X rows still come from its source.
        origin = canvas._companion_source.get(ck, ck) if alignment else ck
        mask = cursor._measured_rows_for(origin, ys)
        if mask is None and (origin in cursor._aligned_curves or origin in canvas._measured_rows):
            continue
        if native is not None and not hasattr(native, "display_x"):
            # Legacy queries retain unmasked channel_data. Their display
            # arrays are the raw records with invalid rows/reset breaks
            # marked NaN, unlike the decimated PlotDataItem.
            xs, ys = native.display_time, native.display_values
            ordered = ordered and len(xs) == len(native.series.time)
        source = _source_tuple(origin)
        if alignment:
            source = canvas.companion_source_key(ck) or source
            if not source or source[0] is None or not xs.size:
                continue
        if source and lines.resolve_unique(name) is None:
            name = f"[{source[0]}] {name}"
        if ck in cursor._computed_curves:
            name = f"计算 · {name}"
        key = (ck, id(curve), id(xs), id(ys), id(mask), id(native), canvas.cursor_data_revision())
        yield _Curve(key, name, canvas._annotations.x_unit(ck), unit or "", color,
                     vb, source, "time", None, xs, ys, ordered, mask,
                     cursor._measured_sample_axes.get(ck))


def _fft_curves(canvas, scene):
    # The bounded distance metric is affine. Never use it on log axes.
    for panel, plot in (("amp", canvas._plot_amp), ("time", canvas._plot_time)):
        if (not _visible(plot.vb, scene) or canvas._plot_axis_is_log(plot, "x")
                or canvas._plot_axis_is_log(plot, "y")):
            continue
        if panel == "amp":
            for item in canvas._amp_curves:
                if sip.isdeleted(item) or not item.isVisible():
                    continue
                data = item._prepared_line_range
                entry = item._spectrum_entry
                key = (panel, id(item), id(data), item._prepared_display_revision)
                yield _Curve(key, entry.get("legend_label") or entry["label"], "Hz",
                             canvas._amp_y_unit(), canvas._curve_color(item), plot.vb,
                             canvas._entry_source(entry), panel, plot, data.x, data.y,
                             data.ordered, data.valid)
        else:
            for item, vb, owner in canvas._time_curve_owners():
                if sip.isdeleted(item) or not item.isVisible() or not _visible(vb, scene):
                    continue
                if item._preview_raw is None:
                    continue
                xs, ys = item._preview_raw
                key = (panel, id(item), id(xs), id(ys))
                yield _Curve(key, item._channel_name, "s", item._preview_unit,
                             canvas._curve_color(item), vb, item._overlay_source, panel,
                             owner, xs, ys, item._preview_sorted)


def _curves(canvas, pos, fft, *, alignment=False):
    scene = canvas._glw.mapToScene(pos)
    if fft:
        yield from _fft_curves(canvas, scene)
    else:
        host = canvas.subplot_cursor_host_rect()
        if host is None or host.contains(pos):
            yield from _time_curves(canvas, scene, alignment=alignment)


def snap_extremum(curve, index, per_px, radius, *, center=None, budget=None):
    """Return an interior peak/valley record or keep the original nearest row.

    The search spans ±14 logical pixels around the hit. Its acceptance
    distance is measured from the pointer on that curve's own axes.
    """
    original = (index, "")
    if not curve.ordered:
        return original
    xs, ys = curve.xs, curve.ys
    dx, dy = per_px
    x = float(xs[index])
    lo = bisect_left(xs, x - 14 * dx)
    hi = bisect_right(xs, x + 14 * dx)
    count = hi - lo
    if not 3 <= count <= 49152:
        return original
    if budget is not None:
        if count > budget.remaining:
            return original
        budget.remaining -= count
    tx, ty = xs[lo:hi], ys[lo:hi]
    if (not np.isfinite(ty).all() or not np.isfinite(tx).all()
            or np.any(tx[1:] <= tx[:-1])
            or (curve.mask is not None and not curve.mask[lo:hi].all())):
        return original
    cx, cy = center if center is not None else (x, float(ys[index]))
    closest = radius + 2.
    result = original
    for value, kind in ((ty.max(), "峰"), (ty.min(), "谷")):
        # A plateau touching the edge is not an established local extremum.
        if value == ty[0] or value == ty[-1]:
            continue
        vertical = abs(float(value) - cy) / dy
        if vertical > closest:
            continue
        rows = np.flatnonzero(ty == value)
        j = int(rows[np.abs(tx[rows] - cx).argmin()])
        distance = hypot((float(tx[j]) - cx) / dx, vertical)
        if distance <= closest:
            result, closest = (lo + j, kind), distance
    return result


def pick_sample(canvas, viewport_pos, *, fft: bool, radius: float,
                alignment=False, allowed_fids=None) -> HoverSample | None:
    """Compare axes in logical pixels. A partial search is never a valid hit."""
    if not isfinite(radius) or radius <= 0:
        return None
    deadline = perf_counter() + .008
    budget = SampleBudget()
    view = canvas._glw
    scene = view.mapToScene(viewport_pos)
    targets = []
    for curve in _curves(canvas, viewport_pos, fft, alignment=alignment):
        if allowed_fids is not None and (not curve.source or curve.source[0] not in allowed_fids):
            continue
        if len(targets) >= 64 or perf_counter() > deadline:
            return None
        center = curve.vb.mapSceneToView(scene)
        transform = curve.vb.childGroup.deviceTransform(view.viewportTransform())
        targets.append((curve, (center.x(), center.y()), (transform.m11(), transform.m22())))

    # Complete the small disk on *all* visible axes first. A hit in that
    # disk beats every point outside it, including on another axis. A miss
    # may widen the search, still sharing the original time and sample caps.
    dense = any(curve.xs.size > 4096 for curve, _, _ in targets)
    radii = (1.5, radius) if dense and radius > 1.5 else (radius,)
    if alignment and dense and radius > 8:
        # On million-point tracks the full 34 px disk may exceed the
        # per-query cap. Prove a close hit first, with the same shared budget.
        radii = (1.5, 8., radius)
    best, best_d2, tied = None, float("inf"), False
    for limit in radii:
        for curve, center, scales in targets:
            if perf_counter() > deadline:
                return None
            try:
                hit = budget.nearest(
                    curve.xs, curve.ys, curve.mask, ordered=curve.ordered,
                    center=center, scales=scales, radius=limit, cached=curve.cached,
                )
            except SampleBudgetExceeded:
                return None
            if hit is None:
                continue
            index, d2 = hit
            if isclose(d2, best_d2, abs_tol=1e-6):
                tied = True
            elif d2 < best_d2:
                best, best_d2, tied = (curve, index, center, scales), d2, False
        if best is not None:
            break
    if tied or best is None or perf_counter() > deadline:
        return None
    curve, nearest, center, scales = best
    index, kind = nearest, ""
    if not alignment:
        per_px = (1. / abs(scales[0]), 1. / abs(scales[1]))
        index, kind = snap_extremum(
            curve, nearest, per_px, radius, center=center, budget=budget,
        )
    if perf_counter() > deadline:
        return None
    show_name = len(targets) > 1 if fft else canvas._overlay_mode
    sample = curve.at(view, index, extremum=kind, show_name=show_name)
    if kind and not _visible(curve.vb, curve.vb.mapViewToScene(QPointF(sample.x, sample.y))):
        sample = curve.at(view, nearest, show_name=show_name)
    if not _visible(curve.vb, curve.vb.mapViewToScene(QPointF(sample.x, sample.y))):
        return None
    if fft and any(other is not curve and other.name == curve.name for other, _, _ in targets):
        if not sample.source:
            return None
        fid, channel, *binding = sample.source
        label = f"[{fid}] {channel}"
        if binding:
            label += f" · {binding[0]}"
        sample = replace(sample, name=label)
    return sample


def commit_sample(canvas, sample: HoverSample, *, fft: bool, placement=None) -> bool:
    """Validate ownership and the frozen row, never search using the button click."""
    for curve in _curves(canvas, sample.pos.toPoint(), fft):
        if (curve.key != sample.key or curve.vb is not sample.vb
                or curve.plot is not sample.plot or curve.source != sample.source):
            continue
        i = sample.index
        if (i >= len(curve.xs) or i >= len(curve.ys)
                or (curve.mask is not None and not curve.mask[i])
                or curve.xs[i] != sample.x or curve.ys[i] != sample.y
                or curve.unit_x != sample.unit_x or curve.unit_y != sample.unit_y
                or curve.at(canvas._glw, i).pos != sample.pos):
            return False
        if fft:
            canvas._append_remark(
                vb=curve.vb, x=sample.x, y=sample.y, color=curve.color,
                unit_x=curve.unit_x, unit_y=curve.unit_y, plot=curve.plot,
                source=curve.source, panel=curve.panel, placement=placement,
            )
        else:
            canvas._annotations.add_resolved_remark(
                curve.vb, curve.key[0], sample.x, sample.y, curve.color, curve.unit_y,
                placement=placement,
            )
        return True
    return False
