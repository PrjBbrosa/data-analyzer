"""Read the drawn curves without touching the camera, renderer or quality caches."""
from __future__ import annotations

import numpy as np
from PyQt5.QtGui import QColor

from ...signal.envelope import _is_monotonic_array
from ..data_color import FilePaletteColor, stored_curve_color
from ..time_xaxis import CHANNEL_MODE, TIME_MODE, CustomXAxisSpec
from ..view_template import preview_keys
from ..view_template_preview import MAX_CURVES, PreviewCurve, TemplatePreview, point_limit, sample_curve
from ._shared import _view_state_channel_key
from .renderer import _display_arrays


def _drawn_x(canvas, state, template):
    x = template.x
    context = canvas._cursor.x_axis_context
    axis = CustomXAxisSpec.from_axis_opts(state.axis_opts.get("x_axis"))
    if not template.keep.x or not x or not context or context.mode != axis.mode or x.mode != axis.mode:
        return None
    if axis.mode == TIME_MODE:
        # Time-bound WinWert curves carry an identity even on an ordinary time axis.
        return TIME_MODE, ""
    if (context.identity == (axis.source_fid, axis.channel)
            and axis.channel in (x.name, *x.also)):
        return CHANNEL_MODE, x.name
    return None


def _visible(canvas, state, template, files):
    visible = {}
    for key, (axis, line) in canvas._channel_view_state_lines.items():
        query = canvas._native_queries.get(key)
        if line.plot_data_item.isVisible() and (query is None or not query.is_closed()):
            visible[key] = (axis, line.plot_data_item)

    # A filter edit may still be pending. Use the companion identity bound at
    # plot time, never a suffix reconstructed from the new filter parameters.
    filtered = {source: key for key, source in canvas._companion_source.items() if key in visible}
    selected = {}
    for name, candidates in preview_keys(state, template, files).items():
        choices = []
        for fid, prefixed in candidates:
            source = _view_state_channel_key(fid, prefixed)
            key = source if source in visible else filtered.get(source)
            if key is not None:
                choices.append(key)
        if choices:
            selected[name] = choices
    return visible, selected


def _arrays(canvas, key):
    query = canvas._native_queries.get(key)
    return _display_arrays(query) if query is not None else canvas.channel_data[key][:2]


def _is_monotonic(canvas, key):
    # Opening or closing any file clears these flags while the drawn curves
    # stay on screen, so a missing flag means "not known", not "no curve".
    known = canvas._channel_is_monotonic.get(key)
    return _is_monotonic_array(canvas.channel_data[key][0]) if known is None else known


def _bounds(x, y):
    if x.ndim != 1 or y.shape != x.shape or not x.size:
        return None
    valid = np.isfinite(x) & np.isfinite(y)
    if not valid.all():
        if not valid.any():
            return None
        x, y = x[valid], y[valid]
    return (float(x.min()), float(x.max())), (float(y.min()), float(y.max()))


def _union(a, b):
    return b if a is None else (min(a[0], b[0]), max(a[1], b[1]))


def _color_record(color):
    if isinstance(color, FilePaletteColor):
        return str(color), color.graphite_color or "", color.light_color or ""
    # Qt also accepts color names and shorthand for manually supplied colors.
    ink = QColor(color)
    return (ink.name() if ink.isValid() else ""), "", ""


def _capture(canvas, state, template, files, *, minimum, both):
    identity = _drawn_x(canvas, state, template)
    if identity is None or minimum >= MAX_CURVES:
        return None, None, {}
    visible, selected = _visible(canvas, state, template, files)
    if len(selected) <= minimum:
        return None, None, {}
    colors, arrays, y_ranges = {}, {}, {}
    x_range = None
    for name, choices in selected.items():
        for key in choices:
            axis, item = visible[key]
            if len(arrays) < MAX_CURVES:
                x, y = _arrays(canvas, key)
                bounds = _bounds(x, y)
                if bounds is None:
                    continue
                x_range = _union(x_range, bounds[0])
                y_ranges[axis] = _union(y_ranges.get(axis), bounds[1])
                arrays[key] = name, x, y
            colors[name] = stored_curve_color(item) or canvas.channel_data[key][2]
            break
    if len(arrays) <= minimum:
        return None, None, colors

    # Even unselected peers affect the relative height on a shared axis.
    for key, (axis, _) in visible.items():
        if axis in y_ranges and key not in arrays:
            bounds = _bounds(*_arrays(canvas, key))
            if bounds is not None:
                y_ranges[axis] = _union(y_ranges[axis], bounds[1])

    limit = point_limit(len(arrays))
    recorded = {row.name for row in template.channels if template.keep.y and row.y is not None}
    normal, ranged = [], []
    for key, (name, x, y) in arrays.items():
        axis = visible[key][0]
        monotonic = _is_monotonic(canvas, key)
        auto = y_ranges[axis]
        limits = axis.get_ylim() if name in recorded else auto
        color = _color_record(colors[name])
        points = sample_curve(x, y, x_range, limits, monotonic, limit)
        if points:
            ranged.append(PreviewCurve(name, points, color))
        if both:
            if limits != auto:
                points = sample_curve(x, y, x_range, auto, monotonic, limit)
            if points:
                normal.append(PreviewCurve(name, points, color))
    fixed = TemplatePreview(identity, tuple(ranged)) if len(ranged) > minimum else None
    if not both or normal == ranged:
        return fixed, fixed, colors
    return TemplatePreview(identity, tuple(normal)) if normal else None, fixed, colors


def capture_preview(canvas, state, template, files, *, minimum=0):
    """Read samples only if more than `minimum` channels could be drawn."""
    _, preview, colors = _capture(canvas, state, template, files, minimum=minimum, both=False)
    return preview, colors


def capture_save_previews(canvas, state, template, files):
    """Prepare both Y choices in one canvas pass, before the save dialog opens."""
    return _capture(canvas, state, template, files, minimum=0, both=True)
