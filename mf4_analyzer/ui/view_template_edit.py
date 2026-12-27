"""Direct edits of a template draft in the manager. Pure, without Qt.

Every function returns a new template and switches the edited field on.
``own`` maps a grouped channel to the range it had before joining, so leaving
the group restores it. It lives only as long as the manager window.
"""
from __future__ import annotations

from dataclasses import replace
from math import isfinite

from .time_xaxis import CHANNEL_MODE, TIME_MODE, channel_unit
from .view_state import _encode_channel_key, normalize_time_filter
from .view_template import (
    TemplateLayout, TemplateXAxis, _checked_values, _clusters, _filter_changes, _x_available, has_ranges,
)


def _keep(template, **flags):
    return replace(template, keep=replace(template.keep, **flags))


def x_choices(template, files, fids):
    """(name, unit, available) for every channel this template could use as X."""
    found = {}
    for fid in fids:
        fd = files.get(fid)
        if fd is None:
            continue
        signals = fd.get_signal_channels()
        for name in getattr(fd, "channels", signals):
            if not found.get(name) and _x_available(fd, name, signals):
                found[name] = channel_unit(fd, name)
    known = {row.name: row.unit for row in template.channels}
    if template.x and template.x.mode == CHANNEL_MODE:
        known.setdefault(template.x.name, template.x.unit)
    rows = [(name, unit, name in found) for name, unit in known.items()]
    return tuple(rows + [(name, unit, True) for name, unit in found.items() if name not in known])


def set_x(template, name, unit=""):
    """An empty name means time. Learned names and the title belong to the old channel."""
    mode = CHANNEL_MODE if name else TIME_MODE
    axis = template.x
    if axis is None or (axis.mode, axis.name) != (mode, name):
        axis = TemplateXAxis(mode, name, unit=unit if name else "")
    return replace(_keep(template, x=True), x=axis)


def set_filter(template, payload):
    value = normalize_time_filter(payload)
    spec = value["spec"]
    if value["enabled"]:
        if max(spec[key] for key in ("cutoff", "cutoff_lo", "cutoff_hi")) > 1e6:
            raise ValueError("频率不能超过 1000000 Hz")
        if spec["kind"] in ("band", "bandstop"):
            if not 0 < spec["cutoff_lo"] < spec["cutoff_hi"]:
                raise ValueError("下限须大于 0，且小于上限")
        elif spec["cutoff"] <= 0:
            raise ValueError("截止频率须大于 0")
    return replace(_keep(template, filter=True), filter=value)


def set_plot_mode(template, mode):
    return replace(_keep(template, layout=True), layout=replace(template.layout or TemplateLayout(), plot_mode=mode))


def axis_groups(template):
    """Groups only apply while the template controls the layout."""
    return template.layout.axis_groups if template.keep.layout and template.layout else ()


def axes(template):
    """Channel names per Y axis, in the order of each axis's first channel."""
    owner = {name: group for group in axis_groups(template) for name in group}
    return tuple(dict.fromkeys(owner.get(row.name, (row.name,)) for row in template.channels))


def _range_of(rows):
    """The axis shows one state even if only some members recorded a range."""
    limits = [row.y for row in rows if row.y is not None]
    if limits:
        return (min(lo for lo, _ in limits), max(hi for _, hi in limits)), False
    return None, any(row.y_auto for row in rows)


def axis_range(template, members):
    rows = {row.name: row for row in template.channels}
    return _range_of([rows[name] for name in members])


def range_summary(template):
    states = [axis_range(template, members) for members in axes(template)]
    fixed = sum(limits is not None for limits, _ in states)
    if fixed:
        return f"{fixed} 轴固定"
    if states and all(auto for _, auto in states):
        return "全部自动"
    return "部分自动" if any(auto for _, auto in states) else ""


def _with_ranges(template, values):
    return replace(template, channels=tuple(
        replace(row, y=values[row.name][0], y_auto=values[row.name][1]) if row.name in values else row
        for row in template.channels
    ))


def set_ranges(template, values):
    """``values`` maps channel names to (limits, auto)."""
    for limits, _ in values.values():
        if limits is not None:
            lo, hi = limits
            if not (isfinite(lo) and isfinite(hi) and lo < hi):
                raise ValueError("下限须小于上限")
    updated = _with_ranges(template, values)
    if not has_ranges(updated.channels):
        raise ValueError("请至少为一根轴选择自动或固定范围")
    return _keep(updated, y=True)


def _leave(template, own, name, groups):
    """Take one channel out. The last member left behind becomes independent too."""
    result, released = [], [name]
    for group in groups:
        if name in group:
            group = tuple(member for member in group if member != name)
            if len(group) < 2:
                released.extend(group)
                continue
        result.append(group)
    values = {member: own.pop(member) for member in released if member in own}
    return _with_ranges(template, values), result


def set_axis_group(template, name, target, own):
    """Move a channel to an existing group index, a new group, or None for its own axis.

    ``target`` indexes the current groups; any other index opens a new group.
    """
    own = dict(own)
    template = _keep(template, layout=True)
    template = replace(template, layout=template.layout or TemplateLayout())
    groups = template.layout.axis_groups
    peers = groups[target] if target is not None and target < len(groups) else ()
    if name in peers or (target is None and not any(name in group for group in groups)):
        return template, own
    current = {row.name: row for row in template.channels}[name]
    before_group = own.get(name)
    template, rest = _leave(template, own, name, groups)
    if target is not None:
        if peers:
            # `peers` left unchanged: the channel was not one of its members.
            index = rest.index(peers)
            rest[index] = (*peers, name)
            joined = axis_range(template, peers)
            if joined != (None, False):
                restored = {row.name: row for row in template.channels}[name]
                if joined != (restored.y, restored.y_auto):
                    own[name] = restored.y, restored.y_auto
                    template = _with_ranges(template, {name: joined})
        else:
            rest.append((name,))
            template = _with_ranges(template, {name: (current.y, current.y_auto)})
            if before_group is not None:
                own[name] = before_group
    return replace(template, layout=replace(template.layout, axis_groups=tuple(rest))), own


def remove_channel(template, name, own):
    own = dict(own)
    if template.layout:
        template, groups = _leave(template, own, name, template.layout.axis_groups)
        template = replace(template, layout=replace(template.layout, axis_groups=tuple(groups)))
    template = replace(template, channels=tuple(row for row in template.channels if row.name != name))
    own.pop(name, None)
    if template.keep.y and not has_ranges(template.channels):
        template = _keep(template, y=False)
    return template, own


def canonical(template):
    """Order of groups and their members carries no meaning, so ignore it for edits."""
    if not template.layout:
        return template
    groups = tuple(sorted(tuple(sorted(group)) for group in template.layout.axis_groups))
    return replace(template, layout=replace(template.layout, axis_groups=groups))


def view_ranges(template, state, files):
    """Current View range by primary channel name, as a starting point for fixed limits."""
    primary = {name: row.name for row in template.channels for name in (row.name, *row.also)}
    values = _checked_values(state, files, primary, capture_y=True)
    return {name: bounds for name, (_, bounds) in values.items() if bounds is not None}


def shape_changed(before, after, preview):
    """Whether hand edits made the drawn curves wrong. Layout alone never does."""
    if preview is None or before is after:
        return False
    rows = {row.name: row for row in before.channels}
    now = {row.name: row for row in after.channels}
    names = [curve.name for curve in preview.curves if curve.name in rows and curve.name in now]
    if any((rows[n].y, rows[n].y_auto) != (now[n].y, now[n].y_auto) for n in names):
        return True

    def grouping(template):
        ids = {_encode_channel_key(("", name)): str(i)
               for i, group in enumerate(template.layout.axis_groups if template.layout else ())
               for name in group}
        return _clusters(ids, [("", name) for name in names])

    if grouping(before) != grouping(after):
        return True
    return bool(_filter_changes(normalize_time_filter(before.filter), normalize_time_filter(after.filter))[0])
