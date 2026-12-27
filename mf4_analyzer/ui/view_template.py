"""Portable time View intent and its projection onto attached logical sources."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field, replace
from json import dumps
from math import isclose
from uuid import NAMESPACE_URL, uuid5

from .time_xaxis import (
    CHANNEL_MODE, EXACT_SOURCE, LABEL_ORIGIN_AUTO, LABEL_ORIGIN_USER,
    PER_SOURCE_NAME, TIME_MODE, CustomXAxisSpec, channel_unit,
)
from .view_state import (
    ChannelKey, ViewState, _coerce_pair, _encode_channel_key,
    inherit_chart_appearance_for_group_change, normalize_time_filter, prune_chart_appearance,
)


@dataclass(frozen=True)
class KeepFlags:
    x: bool = True
    filter: bool = True
    layout: bool = True
    y: bool = False


CHANNELS_ONLY = KeepFlags(False, False, False, False)


@dataclass(frozen=True)
class TemplateChannel:
    name: str
    unit: str = ""
    also: tuple[str, ...] = ()
    y: tuple[float, float] | None = None
    # Refit to new data on apply. Without it, a missing ``y`` means the range
    # was never recorded, and applying leaves the View's own range alone.
    y_auto: bool = False


@dataclass(frozen=True)
class TemplateXAxis:
    mode: str = TIME_MODE
    name: str = ""
    also: tuple[str, ...] = ()
    unit: str = ""
    label: str | None = None


@dataclass(frozen=True)
class TemplateLayout:
    plot_mode: str = "subplot"
    axis_groups: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class ViewTemplate:
    id: str
    name: str
    channels: tuple[TemplateChannel, ...]
    keep: KeepFlags = KeepFlags()
    x: TemplateXAxis | None = None
    filter: dict | None = None
    layout: TemplateLayout | None = None
    created_at: str = ""
    updated_at: str = ""
    # Unknown local fields keyed by their JSON locations. Never exported.
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MissingChannel:
    group: str
    name: str
    unit: str = ""
    is_x: bool = False


@dataclass(frozen=True)
class TemplateDifference:
    label: str
    expected: str
    actual: str
    summary: str = ""
    removed: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    field: str = ""
    changes: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class TemplateStatus:
    missing: tuple[MissingChannel, ...] = ()
    differences: tuple[TemplateDifference, ...] = ()


@dataclass(frozen=True)
class TemplateProjection:
    template: ViewTemplate
    matched: tuple[ChannelKey, ...]
    missing: tuple[MissingChannel, ...]
    x: CustomXAxisSpec | None
    groups: dict[str, str]
    # Only the canvas key prefix and numeric ranges, never the source data.
    ranges: dict[ChannelKey, tuple[str, tuple[float, float] | None]]
    source_labels: dict[str, str]
    auto: frozenset[ChannelKey] = frozenset()


def physical_key(fid, fd) -> str:
    path = getattr(fd, "filepath", None)
    if getattr(fd, "label_suffix", "") and path is not None:
        return str(path)
    return str(fid)


def physical_groups(fids, files) -> dict[str, tuple[str, ...]]:
    groups = defaultdict(list)
    for fid in dict.fromkeys(fids):
        if fid in files:
            groups[physical_key(fid, files[fid])].append(fid)
    return {key: tuple(members) for key, members in groups.items()}


def add_alias(template: ViewTemplate, missing: MissingChannel, name: str) -> ViewTemplate:
    if not name.strip():
        raise ValueError("请先选择替代通道")
    if missing.is_x:
        x = template.x
        if not x or missing.name != x.name or name in (x.name, *x.also):
            raise ValueError("横坐标已变更或已有该名称")
        return replace(template, x=replace(x, also=(*x.also, name)))
    if any(name in (row.name, *row.also) for row in template.channels):
        raise ValueError("这个名称已属于模板中的通道")
    rows = tuple(
        replace(row, also=(*row.also, name)) if row.name == missing.name else row
        for row in template.channels
    )
    if rows == template.channels:
        raise ValueError("模板通道已变更")
    return replace(template, channels=rows)


def _x_available(fd, name, signals):
    # Actual sources expose column/native availability. Metadata-only callers
    # may supply only a signal catalog, without an underlying table or store.
    if not getattr(fd, "is_native", False) and not hasattr(fd, "data"):
        return name in signals
    from ..io.signal_access import channel_in_source
    return channel_in_source(fd, name)


def _resolve_x(x, targets, files, available, missing):
    if x is None:
        return None
    if x.mode == TIME_MODE:
        return CustomXAxisSpec(label=x.label or "")

    def coverage(name):
        hits = {fid for fids in targets.values() for fid in fids
                if _x_available(files[fid], name, available[fid])}
        return (sum(fids <= hits for fids in targets.values()), len(hits)), name, hits

    _, selected, hits = max(map(coverage, (x.name, *x.also)), key=lambda item: item[0])
    for group, fids in targets.items():
        if not fids <= hits:
            missing.append(MissingChannel(group, x.name, x.unit, True))
    if not hits:
        return None
    return CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=PER_SOURCE_NAME, channel=selected,
        label=x.label or selected,
        label_origin=LABEL_ORIGIN_USER if x.label else LABEL_ORIGIN_AUTO,
    )


def project_template(template: ViewTemplate, fids, files) -> TemplateProjection:
    groups = physical_groups(fids, files)
    available = {
        fid: dict.fromkeys(files[fid].get_signal_channels())
        for members in groups.values() for fid in members
    }
    matched = {}
    missing_by_group = {}
    targets = {}
    for group, members in groups.items():
        missing_by_group[group] = []
        selected = {}
        for row in template.channels:
            for name in (row.name, *row.also):
                if any(name in available[fid] for fid in members):
                    selected[name] = row
                    break
            else:
                missing_by_group[group].append(MissingChannel(group, row.name, row.unit))
        if selected:
            targets[group] = set()
            for fid in members:
                for name in available[fid]:
                    if name in selected:
                        matched[fid, name] = selected[name]
                        targets[group].add(fid)
    missing = [m for group in targets or groups for m in missing_by_group[group]]
    x = _resolve_x(template.x if template.keep.x else None, targets, files, available, missing)
    axis_groups = {}
    if template.keep.layout and template.layout:
        # Axis appearance follows the group ID. Reusing a list index would
        # transfer log scale/grid to unrelated channels after regrouping.
        ids = {}
        for members in template.layout.axis_groups:
            gid = "view-template-" + uuid5(NAMESPACE_URL, dumps(sorted(members))).hex
            ids.update(dict.fromkeys(members, gid))
        axis_groups = {
            _encode_channel_key(key): ids[row.name] for key, row in matched.items()
            if row.name in ids
        }
    ranges = {}
    auto = frozenset()
    if template.keep.y:
        for key, row in matched.items():
            fid, name = key
            ranges[key] = (files[fid].get_prefixed_channel(name), row.y)
        auto = frozenset(key for key, row in matched.items() if row.y_auto)
    labels = {
        fid: f"{getattr(files[fid], 'filename', fid)}{getattr(files[fid], 'label_suffix', '')}"
        for fid in available
    }
    return TemplateProjection(template, tuple(matched), tuple(missing), x, axis_groups, ranges, labels, auto)


def _row_names(template):
    return {name: row.name for row in template.channels for name in (row.name, *row.also)}


def view_projection(template: ViewTemplate, state: ViewState, files) -> TemplateProjection:
    """Project onto the files this View uses, not every file attached to it.

    A file with no checked template channel is left out once the checked
    curves already cover everything it could add. It stays in when it is the
    only source of an unchecked channel.
    """
    projection = project_template(template, state.attached_file_ids, files)
    rows = _row_names(template)
    checked = set(state.checked)
    covered = {rows[key[1]] for key in projection.matched if key in checked}
    if not covered:
        return projection
    used = []
    for members in physical_groups(state.attached_file_ids, files).values():
        matched = [key for key in projection.matched if key[0] in members]
        if checked.intersection(matched) or any(rows[name] not in covered for _, name in matched):
            used.extend(members)
    if len(used) == len(projection.source_labels):
        return projection
    # Checked extras may still come from a left-out file. Keep its label.
    return replace(project_template(template, used, files), source_labels=projection.source_labels)


def selected_projection(state: ViewState, projection: TemplateProjection) -> TemplateProjection:
    """Drop unchecked copies of a channel that is already checked elsewhere.

    Templates record names, not which files are checked. Comparing and
    restoring share this, so restoring never changes more than was reported.
    """
    rows = _row_names(projection.template)
    checked = set(state.checked)
    covered = {rows[key[1]] for key in projection.matched if key in checked}
    ignored = {key for key in projection.matched if key not in checked and rows[key[1]] in covered}
    if not ignored:
        return projection
    encoded = {_encode_channel_key(key) for key in ignored}
    return replace(
        projection,
        matched=tuple(key for key in projection.matched if key not in ignored),
        groups={key: gid for key, gid in projection.groups.items() if key not in encoded},
        ranges={key: value for key, value in projection.ranges.items() if key not in ignored},
        auto=projection.auto - ignored,
    )


def alias_candidates(template, missing, files, fids):
    members = physical_groups(fids, files).get(missing.group, ())
    taken = {name for row in template.channels for name in (row.name, *row.also)}
    if missing.is_x and template.x:
        taken.update((template.x.name, *template.x.also))
        matched = project_template(template, members, files).matched
        members = tuple(dict.fromkeys(fid for fid, _ in matched))
    options = {}
    for fid in members:
        fd = files[fid]
        signals = fd.get_signal_channels()
        candidates = getattr(fd, "channels", signals) if missing.is_x else signals
        for name in candidates:
            if missing.is_x and not _x_available(fd, name, signals):
                continue
            if name not in taken and not options.get(name):
                options[name] = channel_unit(fd, name)
    return tuple(sorted(options.items(), key=lambda item: bool(missing.unit and item[1] != missing.unit)))


def _axis(state):
    return CustomXAxisSpec.from_axis_opts(state.axis_opts.get("x_axis"))


def _same_source(left, right, keys):
    if (left.mode, left.channel) != (right.mode, right.channel):
        return False
    if left.resolver == right.resolver:
        return left.source_fid == right.source_fid
    if {left.resolver, right.resolver} != {EXACT_SOURCE, PER_SOURCE_NAME}:
        return False
    fixed = left if left.resolver == EXACT_SOURCE else right
    return bool(keys) and all(fid == fixed.source_fid for fid, _ in keys)


def x_source_changed(before: ViewState, after: ViewState) -> bool:
    return not _same_source(_axis(before), _axis(after), [*before.checked, *after.checked])


def can_capture_x(state, files) -> bool:
    return (_axis(state).resolver != EXACT_SOURCE
            or len(physical_groups(state.attached_file_ids, files)) == 1)


def preview_keys(state: ViewState, template: ViewTemplate, files) -> dict[str, list[ChannelKey]]:
    """Template order outside, checked-source preference inside each primary name."""
    primary = {name: row.name for row in template.channels for name in (row.name, *row.also)}
    keys = {row.name: [] for row in template.channels}
    for fid, name in state.checked:
        if fid in files and name in primary:
            keys[primary[name]].append((fid, files[fid].get_prefixed_channel(name)))
    return keys


def _y_keys(fid, prefixed, settings):
    yield _encode_channel_key((fid, prefixed))
    if settings["enabled"] and settings["show_filtered"]:
        from ..signal.filters import FilterSpec
        from .time_plot_data import filter_suffix
        suffix = filter_suffix(FilterSpec.from_dict(settings["spec"]))
        yield _encode_channel_key((fid, f"{prefixed} ({suffix})"))


def _ranges(projection, groups, settings):
    for _, encoded, bounds in _named_ranges(projection, groups, settings):
        yield encoded, bounds


def _named_ranges(projection, groups, settings):
    # One handle per group: the canvas restores the finite union, then
    # records that same range for each member and its filtered companion.
    shared = {}
    for key, (_, limits) in projection.ranges.items():
        gid = groups.get(_encode_channel_key(key))
        if gid is not None and limits is not None:
            lo, hi = shared.get(gid, limits)
            shared[gid] = min(lo, limits[0]), max(hi, limits[1])
    for key, (prefix, limits) in projection.ranges.items():
        gid = groups.get(_encode_channel_key(key))
        bounds = shared.get(gid, limits)
        if bounds is None:
            continue
        for encoded in _y_keys(key[0], prefix, settings):
            yield key, encoded, bounds


def _refit(projection, groups, settings, keys=None):
    """Canvas keys whose saved range must go, so the canvas fits the new data.

    One fixed member decides a shared axis. Otherwise one automatic member
    refits the whole axis, including members that never recorded a range.
    """
    fixed, auto = set(), set()
    for key, (_, limits) in projection.ranges.items():
        axis = groups.get(_encode_channel_key(key), key)
        if limits is not None:
            fixed.add(axis)
        elif key in projection.auto:
            auto.add(axis)
    for key, (prefix, _) in projection.ranges.items():
        if (keys is None or key in keys) and groups.get(_encode_channel_key(key), key) in auto - fixed:
            yield from _y_keys(key[0], prefix, settings)


def apply_replacement(state: ViewState, projection: TemplateProjection, keys) -> ViewState:
    """Add one resolved Y row without replaying other template settings."""
    result = deepcopy(state)
    result.checked.extend(key for key in keys if key not in result.checked)
    previous = state.axis_opts.get("channel_axis_groups", {})
    groups = dict(previous)
    added = {_encode_channel_key(key) for key in keys}
    wanted = projection.groups.get(_encode_channel_key(keys[0]))
    if wanted:
        peers = {_encode_channel_key(key) for key in state.checked} - added
        peers = {key for key in peers if projection.groups.get(key) == wanted}
        current = {previous.get(key) for key in peers}
        # Reuse the live group even if its ID differs. Never re-merge
        # siblings the user has explicitly split or assigned elsewhere.
        if len(current) <= 1 and (None not in current or len(peers) == 1):
            gid = next(iter(current), None) or wanted
            for key in added | peers:
                groups.setdefault(key, gid)
            if groups != previous:
                result.axis_opts["channel_axis_groups"] = groups
                result.chart_appearance = inherit_chart_appearance_for_group_change(
                    state.chart_appearance, previous, groups,
                )
    if projection.ranges and any(projection.ranges[key][1] is not None for key in keys):
        # Only a shared axis needs its other members' bounds for the union.
        affected = {groups[key] for key in added if key in groups}
        ranges = {
            key: projection.ranges[key] for key in result.checked
            if key in projection.ranges
            and (key in keys or groups.get(_encode_channel_key(key)) in affected)
        }
        result.ylims.update(_ranges(replace(projection, ranges=ranges), groups, result.time_filter))
    # A new axis fits its data. A live shared axis keeps the current zoom.
    alone = {key for key in keys if _encode_channel_key(key) not in groups}
    for encoded in _refit(projection, groups, result.time_filter, alone):
        result.ylims.pop(encoded, None)
    return result


def apply_projection(state: ViewState, projection: TemplateProjection, *, refit=True) -> ViewState:
    """Build an independent candidate. No widget readback or source mutation.

    Restoring passes ``refit=False``: automatic axes are never reported as
    different, so restoring must not move them either.
    """
    result = deepcopy(state)
    template = projection.template
    if not projection.matched:
        return result
    keys = set(projection.matched)
    result.checked = list(projection.matched)
    result.hidden_channels = [key for key in state.hidden_channels if key in keys]
    result.colors = {key: color for key, color in state.colors.items() if key in keys}
    if result.overlay_primary not in keys:
        result.overlay_primary = None
    result.template_link = {"id": template.id, "name": template.name}
    if projection.x is not None:
        result.axis_opts["x_axis"] = projection.x.to_axis_opts()
        if x_source_changed(state, result):
            result.xlim = None
    if template.keep.filter:
        result.time_filter = normalize_time_filter(template.filter)
    groups = state.axis_opts.get("channel_axis_groups", {})
    if template.keep.layout and template.layout:
        result.plot_mode = template.layout.plot_mode
        result.chart_appearance = inherit_chart_appearance_for_group_change(
            state.chart_appearance, groups, projection.groups,
        )
        groups = projection.groups
        if groups:
            result.axis_opts["channel_axis_groups"] = dict(groups)
        else:
            result.axis_opts.pop("channel_axis_groups", None)
    result.chart_appearance = prune_chart_appearance(
        result.chart_appearance, kept_channels=keys, live_group_ids=groups.values(),
    )
    result.ylims.update(_ranges(projection, groups, result.time_filter))
    if refit:
        for encoded in _refit(projection, groups, result.time_filter):
            result.ylims.pop(encoded, None)
    return result


_FILTER_LABELS = {"low": "低通", "high": "高通", "band": "带通", "bandstop": "带阻"}


def _frequency(value):
    # Preserve the digits that distinguish nearby cutoff settings.
    return str(value).removesuffix(".0")


def _filter_label(value):
    if not value["enabled"]:
        return "不滤波"
    spec = value["spec"]
    kind = spec["kind"]
    title = _FILTER_LABELS[kind]
    if kind in ("band", "bandstop"):
        freq = f'{_frequency(spec["cutoff_lo"])}–{_frequency(spec["cutoff_hi"])}'
    else:
        freq = _frequency(spec["cutoff"])
    shown = [name for name, key in (("原始", "show_original"), ("滤波后", "show_filtered"))
             if value[key]]
    return f'{title} {freq} Hz · {spec["order"]} 阶 · {"+".join(shown) or "均隐藏"}'


def _filter_changes(expected, current):
    if expected["enabled"] != current["enabled"]:
        if current["enabled"]:
            return (("滤波", "关闭", "启用"),), f"已启用{_filter_label(current)}"
        return (("滤波", "启用", "关闭"),), "已关闭滤波"
    if not expected["enabled"]:
        return (), ""
    old, new = expected["spec"], current["spec"]
    changes = []
    if old["kind"] != new["kind"]:
        changes.append(("类型", _FILTER_LABELS[old["kind"]], _FILTER_LABELS[new["kind"]]))
    if old["order"] != new["order"]:
        changes.append(("阶数", str(old["order"]), str(new["order"])))
    old_band = old["kind"] in ("band", "bandstop")
    new_band = new["kind"] in ("band", "bandstop")
    active = (("cutoff_lo", "下限"), ("cutoff_hi", "上限")) if new_band else (("cutoff", "截止频率"),)
    for key, label in active:
        if old_band != new_band or old[key] != new[key]:
            before = "" if old_band != new_band else f"{_frequency(old[key])} Hz"
            changes.append((label, before, f"{_frequency(new[key])} Hz"))
    parts = [f"{name} {a} → {b}" if a else f"{name} {b}" for name, a, b in changes]
    for key, label in (("show_original", "原始曲线"), ("show_filtered", "滤波后曲线")):
        if expected[key] != current[key]:
            shown = "显示" if current[key] else "隐藏"
            changes.append((label, "显示" if expected[key] else "隐藏", shown))
            parts.append(shown + label)
    return tuple(changes), "，".join(parts)


def _layout_label(mode, groups):
    text = "叠加" if mode == "overlay" else "分屏"
    if groups:
        text += " · 共轴 " + " / ".join("、".join(group) for group in groups)
    return text


def _x_label(name, label):
    text = name or "时间"
    return f"{text}（{label}）" if label and label != text else text


def describe(template: ViewTemplate) -> dict[str, str]:
    x, layout = template.x, template.layout
    count = sum(row.y is not None for row in template.channels)
    auto = "自动" if any(row.y_auto for row in template.channels) else ""
    return {
        "x": _x_label(x.name, x.label) if x else "",
        "filter": _filter_label(normalize_time_filter(template.filter)) if template.filter else "",
        "layout": _layout_label(layout.plot_mode, layout.axis_groups) if layout else "",
        "y": f"{count} 个通道" if count else auto,
    }


def settings_summary(template: ViewTemplate) -> str:
    values = describe(template)
    parts = []
    if template.keep.x and template.x:
        parts.append(template.x.name or "时间")
    if template.keep.filter:
        parts.append(values["filter"].split(" · ")[0])
    if template.keep.layout:
        parts.append(values["layout"].split(" · ")[0])
    if template.keep.y:
        parts.append("纵轴范围")
    if not parts:
        parts.append("只管通道")
    return " · ".join(parts)


def summary(template: ViewTemplate) -> str:
    return f"{len(template.channels)} 个通道 · {settings_summary(template)}"


def _clusters(groups, keys):
    by_id = defaultdict(list)
    for key in keys:
        gid = groups.get(_encode_channel_key(key))
        if gid:
            by_id[gid].append(key)
    return sorted(tuple(sorted(vals)) for vals in by_id.values() if len(vals) > 1)


def compare(state: ViewState, projection: TemplateProjection) -> TemplateStatus:
    actual_keys = set(state.checked)
    projection = selected_projection(state, projection)
    wanted_keys = set(projection.matched)
    keys = wanted_keys | actual_keys
    sources = defaultdict(set)
    for fid, name in keys:
        sources[name].add(fid)

    def channel_label(keys):
        return "、".join(
            f"{projection.source_labels.get(fid, fid)} / {name}" if len(sources[name]) > 1
            else name for fid, name in keys
        ) or "无"

    def changed_names(ordered, other):
        return tuple(
            f"{name}（{projection.source_labels.get(fid, fid)}）" if len(sources[name]) > 1 else name
            for fid, name in ordered if (fid, name) not in other
        )

    template = projection.template
    diffs = []
    if actual_keys != wanted_keys:
        changes = []
        if wanted_keys - actual_keys:
            changes.append("少了 " + channel_label(k for k in projection.matched if k not in actual_keys))
        if actual_keys - wanted_keys:
            changes.append("多了 " + channel_label(k for k in state.checked if k not in wanted_keys))
        diffs.append(TemplateDifference(
            "通道", channel_label(projection.matched), channel_label(state.checked),
            "，".join(changes), changed_names(projection.matched, actual_keys),
            changed_names(state.checked, wanted_keys), field="channels",
        ))
    if projection.x is not None:
        wanted, actual = projection.x, _axis(state)
        if (not _same_source(wanted, actual, keys)
                or (wanted.label or wanted.channel) != (actual.label or actual.channel)):
            title = _x_label(actual.channel, actual.label)
            if actual.resolver == EXACT_SOURCE:
                title += "（固定来源）"
            expected_title = _x_label(wanted.channel, wanted.label)
            diffs.append(TemplateDifference(
                "横坐标", expected_title, title, f"{expected_title} → {title}", field="x",
            ))
    if template.keep.filter:
        expected = normalize_time_filter(template.filter)
        current = normalize_time_filter(state.time_filter)
        changes, description = _filter_changes(expected, current)
        if changes:
            diffs.append(TemplateDifference(
                "滤波", _filter_label(expected), _filter_label(current), description,
                field="filter", changes=changes,
            ))
    groups = state.axis_opts.get("channel_axis_groups", {})
    if template.keep.layout and template.layout:
        intended = _clusters(projection.groups, projection.matched)
        current = _clusters(groups, state.checked)
        if template.layout.plot_mode != state.plot_mode or intended != current:
            changes = []
            if template.layout.plot_mode != state.plot_mode:
                changes.append(f"{_layout_label(template.layout.plot_mode, ())} → {_layout_label(state.plot_mode, ())}")
            live = {key: group for group in current for key in group}
            retained = set()
            for group in sorted(set(intended) - set(current)):
                absent = [key for key in group if key not in actual_keys]
                if absent:
                    changes.append(channel_label(absent) + " 未加入共轴组")
                present = tuple(key for key in group if key in actual_keys)
                if len(present) > 1:
                    retained.add(present)
                    if not set(present).issubset(live.get(present[0], ())):
                        changes.append(channel_label(present) + " 不再共轴")
            for group in sorted(set(current) - set(intended) - retained):
                changes.append(channel_label(group) + " 现在共轴")
            diffs.append(TemplateDifference(
                "排布",
                _layout_label(template.layout.plot_mode, [[channel_label(g)] for g in intended]),
                _layout_label(state.plot_mode, [[channel_label(g)] for g in current]),
                "，".join(changes), field="layout",
            ))
    # Compare the same expected union as apply_projection, even when the
    # current layout differs. A regroup alone must not invent a Y edit.
    expected_groups = projection.groups if template.keep.layout else groups
    changed_axes = defaultdict(list)
    seen_sources = set()
    for source, key, bounds in _named_ranges(projection, expected_groups, state.time_filter):
        if source in seen_sources:
            continue  # The original and filtered companion share a range.
        actual = state.ylims.get(key)
        if actual is not None and not all(
            isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) for a, b in zip(bounds, actual)
        ):
            seen_sources.add(source)
            axis = groups.get(_encode_channel_key(source), source)
            changed_axes[axis, tuple(bounds), tuple(actual)].append(source)
    if changed_axes:
        changes = tuple(
            ("、".join(changed_names(members, ())), f"{lo:.4g} ~ {hi:.4g}", f"{a:.4g} ~ {b:.4g}")
            for (_, (lo, hi), (a, b)), members in changed_axes.items()
        )
        summary = "，".join(f"{name}  {old} → {new}" for name, old, new in changes[:3])
        if len(changes) > 3:
            summary += f" 等 {len(changes)} 个"
        name, old, new = changes[0]
        diffs.append(TemplateDifference(
            "纵轴范围", f"{name}  {old}", new, summary, field="y", changes=changes,
        ))
    return TemplateStatus(projection.missing, tuple(diffs))


def _capture_axis(state, files, previous):
    if not can_capture_x(state, files):
        raise ValueError("横坐标固定取自一个文件，多个文件时无法保存该横坐标")
    axis = _axis(state)
    label = axis.label if axis.label_origin == LABEL_ORIGIN_USER and axis.label else None
    if axis.mode == TIME_MODE:
        return TemplateXAxis(label=label)
    if previous and axis.channel in (previous.name, *previous.also):
        return replace(previous, label=label)
    fids = [axis.source_fid] if axis.source_fid else state.attached_file_ids
    unit = next((channel_unit(files[fid], axis.channel) for fid in fids
                 if fid in files and channel_unit(files[fid], axis.channel)), "")
    return TemplateXAxis(CHANNEL_MODE, axis.channel, unit=unit, label=label)


def _capture_layout(state, primary, previous, missing, kept):
    rows = []
    owners = set()
    for cluster in _clusters(state.axis_opts.get("channel_axis_groups", {}), state.checked):
        names = tuple(dict.fromkeys(primary.get(name, name) for _, name in cluster))
        if names in rows:
            continue
        if owners.intersection(names):
            raise ValueError("同名通道属于不同共轴组，无法保存为同一个模板")
        owners.update(names)
        rows.append(names)
    # A missing channel cannot be moved to a different group in this View.
    # Reconnect it to an unambiguous surviving group (or its sole sibling).
    for group in previous.axis_groups if previous else ():
        absent = tuple(name for name in group if name in missing)
        if not absent:
            continue
        present = {name for name in group if name in kept and name not in missing}
        matches = [i for i, names in enumerate(rows) if present.intersection(names)]
        if len(matches) == 1:
            idx = matches[0]
            rows[idx] = (*rows[idx], *absent)
        elif len(present) <= 1:
            rows.append(tuple(name for name in group if name in kept))
        elif len(absent) >= 2:
            rows.append(absent)
    return TemplateLayout(state.plot_mode, tuple(rows))


def _checked_values(state, files, primary, *, capture_y):
    checked = {}
    # Prefer the first attached physical source when several provide a range.
    by_fid = defaultdict(list)
    for fid, name in state.checked:
        by_fid[fid].append(name)
    for fid in state.attached_file_ids:
        if fid not in files:
            continue
        fd = files[fid]
        for name in by_fid[fid]:
            key = primary.get(name, name)
            unit, bounds = checked.get(key, ("", None))
            if capture_y and bounds is None:
                for encoded in _y_keys(fid, fd.get_prefixed_channel(name), state.time_filter):
                    bounds = _coerce_pair(state.ylims.get(encoded))
                    if bounds is not None:
                        break
            checked[key] = unit or channel_unit(fd, name), bounds
    return checked


def has_ranges(channels) -> bool:
    return any(row.y is not None or row.y_auto for row in channels)


def _share_fixed(channels, groups):
    """An automatic channel that joined a fixed axis takes that axis's range."""
    rows = {row.name: row for row in channels}
    for group in groups:
        limits = [rows[name].y for name in group if rows[name].y is not None]
        if limits:
            y = min(lo for lo, _ in limits), max(hi for _, hi in limits)
            for name in group:
                if rows[name].y_auto:
                    rows[name] = replace(rows[name], y=y, y_auto=False)
    return list(rows.values())


def enable_field(template: ViewTemplate, key: str, state: ViewState, files) -> ViewTemplate:
    """Enable one recorded value, or seed just that value from the current View."""
    if key not in ("x", "filter", "layout", "y"):
        raise ValueError("未知的模板设置")
    result = replace(template, keep=replace(template.keep, **{key: True}))
    if key == "y":
        if has_ranges(template.channels):
            return result
    elif getattr(template, key) is not None:
        return result
    if state is None:
        raise ValueError("请先选择一个时域 View")
    if key == "x":
        return replace(result, x=_capture_axis(state, files, None))
    if key == "filter":
        return replace(result, filter=normalize_time_filter(state.time_filter))

    primary = {name: row.name for row in template.channels for name in (row.name, *row.also)}
    selected = [pair for pair in state.checked if pair[1] in primary]
    scoped = replace(state, checked=selected)
    if key == "layout":
        layout = _capture_layout(scoped, primary, None, set(), set())
        return replace(result, layout=layout)
    values = _checked_values(scoped, files, primary, capture_y=True)
    channels = tuple(
        replace(row, y=values[row.name][1]) if row.name in values else row
        for row in template.channels
    )
    if not any(row.y is not None for row in channels):
        raise ValueError("当前 View 没有与模板通道匹配的纵轴范围")
    return replace(result, channels=channels)


def _capture(state, files, template):
    keep = template.keep
    primary = {name: row.name for row in template.channels for name in (row.name, *row.also)}
    checked = _checked_values(state, files, primary, capture_y=keep.y)
    projection = view_projection(template, state, files)
    matched = {primary[name] for _, name in projection.matched}
    missing = {row.name for row in template.channels if row.name not in matched and row.name not in checked}
    channels = []
    for row in template.channels:
        if row.name in checked:
            unit, bounds = checked.pop(row.name)
            # The View always holds numbers and cannot tell an automatic range.
            y = (bounds or row.y) if keep.y and not row.y_auto else row.y
            channels.append(replace(row, unit=unit or row.unit, y=y))
        elif row.name in missing:
            channels.append(row)
    channels.extend(TemplateChannel(name, unit, y=y) for name, (unit, y) in checked.items())
    if not channels:
        raise ValueError("请至少勾选一个普通通道")
    if keep.y and not has_ranges(channels):
        raise ValueError("当前没有可保存的纵轴范围")
    x = template.x
    unavailable_x = x and x.mode == CHANNEL_MODE and projection.x is None
    if keep.x and not unavailable_x:
        x = _capture_axis(state, files, x)
    layout = template.layout
    names = {row.name for row in channels}
    if keep.layout:
        layout = _capture_layout(state, primary, layout, missing, names)
        if keep.y:
            channels = _share_fixed(channels, layout.axis_groups)
    elif layout:
        groups = tuple(tuple(n for n in group if n in names) for group in layout.axis_groups)
        layout = replace(layout, axis_groups=tuple(g for g in groups if g))
    return replace(
        template, channels=tuple(channels), x=x, layout=layout,
        filter=normalize_time_filter(state.time_filter) if keep.filter else template.filter,
    )


def capture_template(state, files, keep, *, name, template_id, replacing=None) -> ViewTemplate:
    """Record the View. Replacing a template keeps the names it has learned."""
    draft = ViewTemplate(template_id, name.strip(), (), keep)
    if replacing is not None:
        rows = []
        for row in replacing.channels:
            used = [fid for fid, name in state.checked if name in (row.name, *row.also)]
            # Two of its names checked in one file are two separate curves.
            if used and len(set(used)) == len(used):
                rows.append(replace(row, y=None, y_auto=False))
        x = replacing.x
        same_x = keep.x and x and x.mode == CHANNEL_MODE and _axis(state).channel in (x.name, *x.also)
        draft = replace(draft, channels=tuple(rows), x=x if same_x else None)
    return _capture(state, files, draft)


def update_from_view(template, state, files) -> ViewTemplate:
    return _capture(state, files, template)
