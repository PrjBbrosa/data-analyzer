"""Bounded, screen-space picking for the passive time and spectrum readouts."""

from dataclasses import dataclass, replace
from math import isclose, isfinite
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


@dataclass(frozen=True, slots=True, eq=False)
class HoverSample(_Target):
    x: float
    y: float
    pos: QPointF
    index: int


@dataclass(frozen=True, slots=True, eq=False)
class _Curve(_Target):
    xs: np.ndarray
    ys: np.ndarray
    ordered: bool
    mask: np.ndarray | None = None
    cached: object = None

    def at(self, view, index):
        x, y = float(self.xs[index]), float(self.ys[index])
        pos = view.viewportTransform().map(self.vb.mapViewToScene(QPointF(x, y)))
        return HoverSample(self.key, self.name, self.unit_x, self.unit_y, self.color,
                           self.vb, self.source, self.panel, self.plot, x, y, pos, index)


def _visible(vb, scene):
    return (vb is not None and not sip.isdeleted(vb) and vb.isVisible()
            and vb.sceneBoundingRect().contains(scene))


def _time_rows(canvas, scene):
    lines = canvas._channel_lines
    viewport = canvas._subplot_viewport
    if viewport.rows and not canvas._overlay_mode:
        # Include partially scrolled rows even when the active cursor scope
        # excludes them. Hidden companions are checked live on their own PDI.
        for i, (vb, _) in viewport.wheel_axis_pairs():
            if _visible(vb, scene):
                for key in viewport.rows[i].members:
                    if key in lines:
                        yield key, lines.display_label(key), lines[key]
    else:
        yield from lines.composite_items()


def _time_curves(canvas, scene):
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
        mask = cursor._measured_rows_for(ck, ys)
        if mask is None and (ck in cursor._aligned_curves or ck in canvas._measured_rows):
            continue
        if native is not None and not hasattr(native, "display_x"):
            # Legacy queries retain unmasked channel_data. Their display
            # arrays are the raw records with invalid rows/reset breaks
            # marked NaN, unlike the decimated PlotDataItem.
            xs, ys = native.display_time, native.display_values
            ordered = ordered and len(xs) == len(native.series.time)
        source = _source_tuple(ck)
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


def _curves(canvas, pos, fft):
    scene = canvas._glw.mapToScene(pos)
    if fft:
        yield from _fft_curves(canvas, scene)
    else:
        host = canvas.subplot_cursor_host_rect()
        if host is None or host.contains(pos):
            yield from _time_curves(canvas, scene)


def pick_sample(canvas, viewport_pos, *, fft: bool, radius: float) -> HoverSample | None:
    """Compare axes in logical pixels. A partial search is never a valid hit."""
    if not isfinite(radius) or radius <= 0:
        return None
    deadline = perf_counter() + .008
    budget = SampleBudget()
    view = canvas._glw
    scene = view.mapToScene(viewport_pos)
    targets = []
    for n, curve in enumerate(_curves(canvas, viewport_pos, fft)):
        if n >= 64 or perf_counter() > deadline:
            return None
        center = curve.vb.mapSceneToView(scene)
        transform = curve.vb.childGroup.deviceTransform(view.viewportTransform())
        targets.append((curve, (center.x(), center.y()), (transform.m11(), transform.m22())))

    # Complete the small disk on *all* visible axes first. A hit in that
    # disk beats every point outside it, including on another axis. A miss
    # may widen the search, still sharing the original time and sample caps.
    dense = any(curve.xs.size > 4096 for curve, _, _ in targets)
    radii = (1.5, radius) if dense and radius > 1.5 else (radius,)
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
                best, best_d2, tied = (curve, index), d2, False
        if best is not None:
            break
    if tied or best is None or perf_counter() > deadline:
        return None
    curve, index = best
    sample = curve.at(view, index)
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


def commit_sample(canvas, sample: HoverSample, *, fft: bool) -> bool:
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
                source=curve.source, panel=curve.panel,
            )
        else:
            canvas._annotations.add_resolved_remark(
                curve.vb, curve.key[0], sample.x, sample.y, curve.color, curve.unit_y,
            )
        return True
    return False
