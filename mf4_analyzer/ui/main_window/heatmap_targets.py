"""Qt-free target planning for multichannel heatmap Views.

Plan ``2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md`` T2
(spec S2/S3).  One user selection of N signals becomes N single-pane
analysis Views; a "recompute existing" selection names Views by their stable
``view_id`` and computes each from its own saved intent.

Everything here is pure data: no widget is built, no View is written and no
sample array is read.  The caller (``HeatmapMultichannelController``) gathers
cheap metadata (:class:`HeatmapSourceInfo`), asks for a plan, shows it, and
only after re-planning at submit time publishes ``plan.states`` through
``ViewManager.append_states_atomic``.

Identity is always the composite ``(fid, channel)`` key.  A display name is
derived from it (with the source short name appended on collision) and is
never used as a key.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Sequence

from ...io.native_signal_store import NativeContractError, SourceClosedError
from ...io.signal_access import has_independent_time
from ..analysis_view_state import (
    AnalysisViewState,
    PaneState,
    _coerce_preset_baseline,
    normalize_analysis_attachments,
)

HEATMAP_SECTIONS = frozenset({"fft_time", "order"})

FS_KNOWN = "known"
FS_DEFERRED = "deferred"   # native clock: resolved per target at compute time
FS_UNKNOWN = "unknown"

# Display-only keys that a new target resets to "whole picture" (spec S3
# 图形: 默认全图).  Colour map, dB reference mode and the Z policy stay.
TARGET_AUTO_AXES = ("x_auto", "y_auto", "freq_auto")

ChannelKey = tuple[str, str]


def heatmap_source_revision(fd, channel):
    """Session-local source identity from metadata only, including RPM inputs."""
    if fd is None:
        return None
    logical = (getattr(fd, "logical_channels", None) or {}).get(channel)
    if logical is not None:
        revision = logical.get("revision")
    elif getattr(fd, "is_native", False):
        revision = getattr(fd.native_store, "revision", None)
    else:
        revision = getattr(fd, "time_axis_revision", None)
    return id(fd), getattr(fd, "source_instance_token", None), revision


def _independent_clock(fd, channel):
    """Borrow timestamp metadata without materializing the signal or its Y data."""
    logical = (getattr(fd, "logical_channels", None) or {}).get(channel)
    if logical is not None:
        return logical["time"], logical["segments"], logical["sampling"]
    store = getattr(fd, "native_store", None)
    if store is None:
        return None, (), None
    try:
        axis = store.axis(store.channel(channel).axis_id)
    except (NativeContractError, SourceClosedError):
        # A stale source has no preview. The compute adapter will refuse it.
        return None, (), None
    return axis.values, axis.segments, axis.sampling


def independent_sampling_hz(fd, channel):
    _, _, sampling = _independent_clock(fd, channel)
    return sampling.fs_hz if sampling is not None and sampling.status == "known" else None


def _segment_extent(clock, segment):
    if segment.has_nonfinite_time or segment.stop <= segment.start:
        return None
    return float(clock[segment.start]), float(clock[segment.stop - 1])


def independent_extent(fd, channel):
    """Only a single monotonic clock has an unambiguous preview span."""
    clock, segments, _sampling = _independent_clock(fd, channel)
    return _segment_extent(clock, segments[0]) if len(segments) == 1 else None


def continuous_clock(fd, channel, span=None):
    """Recorded stamps of the only stretch ``span`` reaches, or ``None``.

    Stamps are borrowed whole, not cropped to ``span``. Several stretches have
    no single time order, so the caller keeps its own refusal for them.
    """
    if not has_independent_time(fd, channel):
        return getattr(fd, "time_array", None)
    clock, segments, _sampling = _independent_clock(fd, channel)
    if span is not None:
        extents = ((segment, _segment_extent(clock, segment)) for segment in segments)
        segments = [segment for segment, extent in extents
                    if extent is not None and extent[0] <= span[1] and extent[1] >= span[0]]
    if len(segments) != 1:
        return None
    return clock[segments[0].start:segments[0].stop]


def independent_range_error(fd, channel, span):
    """Check the original clock, before a TimeSpan read can clip either end."""
    if span is None:
        return ""
    clock, segments, _sampling = _independent_clock(fd, channel)
    reason = "无法核实该信号的时间范围"
    for segment in segments:
        extent = _segment_extent(clock, segment)
        if extent is None:
            continue
        reason = range_blocker(span, extent)
        if not reason:
            return ""
    if len(segments) > 1:
        reason = "区间超出单个连续时间段的覆盖"
    return f"{channel} · {reason}"


def _key(value) -> ChannelKey:
    fid, channel = value
    return (str(fid), str(channel))


def _freeze(value):
    """Hashable, order-stable projection used only for fingerprints."""
    if isinstance(value, Mapping):
        return tuple(sorted((str(k), _freeze(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, float) and math.isnan(value):
        return "nan"
    try:
        hash(value)
    except TypeError:
        return repr(value)
    return value


def format_range(time_range) -> str:
    if time_range is None:
        return "全段"
    lo, hi = time_range
    return f"{float(lo):g}–{float(hi):g} s"


@dataclass(frozen=True)
class HeatmapSourceInfo:
    """Metadata of one selectable signal.  Never carries sample arrays."""

    fid: str
    channel: str
    source_label: str
    unit: str = ""
    fs: float | None = None
    fs_status: str = FS_KNOWN
    # Physical span of the signal's clock; ``None`` = verify at compute time.
    extent: tuple[float, float] | None = None
    # Opaque identity of the loaded source instance (re-load detection).
    token: object = None

    @property
    def key(self) -> ChannelKey:
        return (str(self.fid), str(self.channel))

    @property
    def full_label(self) -> str:
        return f"{self.source_label} / {self.channel}"


@dataclass(frozen=True)
class HeatmapTemplate:
    """Frozen copy of the focused View/pane the user starts from."""

    section: str
    view_id: str
    view_name: str
    pane_index: int
    params: Mapping
    preset_baseline: dict | None = None
    # Confirmed range applied to every new target (``None`` = each signal's
    # own full span).  Never a template sample index.
    time_range: tuple[float, float] | None = None
    # Order only.
    rpm_mode: str | None = None
    rpm_source: ChannelKey | None = None
    rpm_label: str = ""
    rpm_available: bool = True
    # Opaque pane/request identity for the submit-time re-check.
    revision: object = None


@dataclass(frozen=True)
class NewTargetRow:
    key: ChannelKey
    source_label: str
    channel: str
    unit: str
    target_name: str
    time_range: tuple[float, float] | None
    rpm_text: str = ""
    blockers: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.blockers

    @property
    def full_label(self) -> str:
        return f"{self.source_label} / {self.channel}"


@dataclass(frozen=True)
class NewTargetPlan:
    section: str
    template_view_id: str
    template_pane_index: int
    rows: tuple[NewTargetRow, ...]
    states: tuple[AnalysisViewState, ...]
    view_count: int
    max_views: int
    capacity_error: str = ""
    fingerprint: tuple = ()
    reuse_blank: bool = False

    @property
    def targets(self) -> tuple[str, ...]:
        return tuple(state.view_id for state in self.states)

    @property
    def created(self) -> tuple[str, ...]:
        return self.targets[int(self.reuse_blank):]

    @property
    def new_count(self) -> int:
        return len(self.rows) - int(self.reuse_blank)

    @property
    def after_count(self) -> int:
        return self.view_count + self.new_count

    @property
    def blocked_rows(self) -> tuple[NewTargetRow, ...]:
        return tuple(row for row in self.rows if not row.ok)

    @property
    def can_submit(self) -> bool:
        return bool(self.rows) and not self.capacity_error and not self.blocked_rows

    def summary(self) -> str:
        prefix = "首项使用当前空页 · " if self.reuse_blank else "将"
        return (
            f"{prefix}新建 {self.new_count} 个 View，当前 {self.view_count} / "
            f"{self.max_views}，完成后 {self.after_count} / {self.max_views}"
        )


def capacity_error(view_count: int, max_views: int, requested: int) -> str:
    """Whole-batch capacity rule (spec S3): never a partial create."""
    remaining = max(0, int(max_views) - int(view_count))
    if requested <= remaining:
        return ""
    excess = requested - remaining
    if remaining == 0:
        return f"已达 {max_views} 个 View 上限，请先关闭 View"
    return f"仅剩 {remaining} 个位置，请减少 {excess} 个通道或先关闭 View"


def unique_target_names(
    rows: Sequence[tuple[ChannelKey, str]], existing: Iterable[str] = (),
) -> list[str]:
    """Display names for ordered ``(key, source_label)`` rows.

    The first use of a channel name keeps it bare; a collision appends the
    source short name, then a sequence number.  Names are presentation only.
    """
    used = {str(name) for name in existing}
    out = []
    for (fid, channel), source_label in rows:
        candidates = [str(channel)]
        if source_label:
            candidates.append(f"{channel} · {source_label}")
        name = next((item for item in candidates if item not in used), None)
        if name is None:
            base = candidates[-1]
            n = 2
            while f"{base} ({n})" in used:
                n += 1
            name = f"{base} ({n})"
        used.add(name)
        out.append(name)
    return out


def rpm_text(template: HeatmapTemplate) -> str:
    if template.section != "order":
        return ""
    params = template.params or {}
    if template.rpm_mode == "manual":
        try:
            return f"手动 {float(params.get('manual_rpm')):g} rpm"
        except (TypeError, ValueError):
            return "手动 RPM（无效）"
    if template.rpm_source is None:
        return "未指定转速通道"
    factor = params.get("rpm_factor", 1.0)
    try:
        factor_text = f"{float(factor):g}"
    except (TypeError, ValueError):
        factor_text = str(factor)
    return f"{template.rpm_label or template.rpm_source[1]} × {factor_text}"


def rpm_blockers(template: HeatmapTemplate) -> tuple[str, ...]:
    if template.section != "order":
        return ()
    params = template.params or {}
    if template.rpm_mode == "manual":
        try:
            value = float(params.get("manual_rpm"))
        except (TypeError, ValueError):
            return ("手动 RPM 无效",)
        if not math.isfinite(value) or value <= 0:
            return ("手动 RPM 必须为正数",)
        return ()
    if template.rpm_source is None:
        return ("未指定转速通道",)
    if not template.rpm_available:
        return ("转速来源已移除",)
    return ()


def range_blocker(time_range, extent) -> str:
    """Per-signal physical-range check; ``""`` when acceptable or unknown."""
    if time_range is None or extent is None:
        return ""
    lo, hi = float(time_range[0]), float(time_range[1])
    a, b = float(extent[0]), float(extent[1])
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return "区间无效"
    if a > lo or b < hi:
        return f"区间超出该信号覆盖（允许 {a:g}–{b:g} s）"
    return ""


def _target_params(
    template: HeatmapTemplate,
    info: HeatmapSourceInfo | None,
    auto_reference_for: Callable[[ChannelKey], float] | None = None,
) -> dict:
    params = copy.deepcopy(dict(template.params or {}))
    for name in TARGET_AUTO_AXES:
        if name in params:
            params[name] = True
    if info is not None and info.fs_status == FS_KNOWN and info.fs is not None:
        params["fs"] = float(info.fs)
    if template.section == "order":
        params["rpm_mode"] = "manual" if template.rpm_mode == "manual" else "channel"
    if (
        info is not None and auto_reference_for is not None
        and params.get("db_reference_mode") == "auto"
    ):
        # Auto follows the channel's own unit (spec S3); a copied value would
        # show the template's reference in the new View's Inspector.
        params["db_reference"] = float(auto_reference_for(info.key))
    return params


def plan_new_heatmap_views(
    template: HeatmapTemplate,
    selected_keys: Sequence[ChannelKey],
    sources: Mapping[ChannelKey, HeatmapSourceInfo],
    *,
    view_count: int,
    max_views: int,
    existing_names: Iterable[str] = (),
    blank_state: AnalysisViewState | None = None,
    tab_color_for: Callable[[int], str] = lambda _idx: "",
    auto_reference_for: Callable[[ChannelKey], float] | None = None,
) -> NewTargetPlan:
    """Rows + fully built independent states for N new single-pane Views."""
    section = str(template.section)
    if section not in HEATMAP_SECTIONS:
        raise ValueError(f"not a heatmap section: {section!r}")
    ordered: list[ChannelKey] = []
    seen: set[ChannelKey] = set()
    for raw in selected_keys or ():
        key = _key(raw)
        if key not in seen:
            seen.add(key)
            ordered.append(key)

    reuse = blank_state is not None and len(ordered) >= 2
    infos = [sources.get(key) for key in ordered]
    names = unique_target_names(
        [(key, info.source_label if info is not None else key[0])
         for key, info in zip(ordered, infos)],
        existing_names,
    )
    rpm_label = rpm_text(template)
    rpm_errors = rpm_blockers(template)
    rows = []
    states = []
    for index, (key, info, name) in enumerate(zip(ordered, infos, names)):
        blockers = list(rpm_errors)
        notes = []
        if info is None:
            blockers.insert(0, "来源已移除")
        else:
            if info.fs_status == FS_UNKNOWN:
                blockers.append("采样率未知，不能计算")
            elif info.fs_status == FS_DEFERRED:
                notes.append("采样率计算前检查")
            if template.time_range is not None:
                if info.extent is None:
                    notes.append("区间计算前检查")
                else:
                    issue = range_blocker(template.time_range, info.extent)
                    if issue:
                        blockers.append(issue)
        rows.append(NewTargetRow(
            key=key,
            source_label=info.source_label if info is not None else key[0],
            channel=key[1],
            unit=info.unit if info is not None else "",
            target_name=name,
            time_range=template.time_range,
            rpm_text=rpm_label,
            blockers=tuple(blockers),
            notes=tuple(notes),
        ))
        rpm_source = (
            template.rpm_source
            if section == "order" and template.rpm_mode != "manual"
            else None
        )
        attached = normalize_analysis_attachments(
            [key[0]] + ([rpm_source[0]] if rpm_source is not None else [])
        )
        baseline = _coerce_preset_baseline(copy.deepcopy(template.preset_baseline))
        state = AnalysisViewState(
            name=name,
            tab_color=(
                blank_state.tab_color if reuse and index == 0
                else tab_color_for(int(view_count) + index - int(reuse))
            ),
            panes=[PaneState(
                sources=[key],
                rpm_source=rpm_source,
                time_range=(
                    tuple(template.time_range)
                    if template.time_range is not None else None
                ),
            )],
            params=_target_params(template, info, auto_reference_for),
            attached_file_ids=attached,
            preset_baseline=baseline,
        )
        if reuse and index == 0:
            state.view_id = blank_state.view_id
            state.attached_file_ids = normalize_analysis_attachments(
                [*blank_state.attached_file_ids, *attached]
            )
        errors = state.validate(allow_overlay=False)
        if errors:  # programming error: the planner built an invalid View
            raise ValueError("; ".join(errors))
        states.append(state)

    fingerprint = (
        section,
        str(template.view_id),
        int(template.pane_index),
        _freeze(template.params),
        _freeze(template.preset_baseline),
        _freeze(template.time_range),
        template.rpm_mode,
        template.rpm_source,
        bool(template.rpm_available),
        _freeze(template.revision),
        (id(blank_state), blank_state.tab_color, tuple(blank_state.attached_file_ids))
        if reuse else None,
        tuple(ordered), tuple(names),
        tuple(
            None if info is None else (
                info.unit, info.fs_status, info.fs, _freeze(info.extent), _freeze(info.token),
            )
            for info in infos
        ),
        int(view_count),
        int(max_views),
    )
    return NewTargetPlan(
        section=section,
        template_view_id=str(template.view_id),
        template_pane_index=int(template.pane_index),
        rows=tuple(rows),
        states=tuple(states),
        view_count=int(view_count),
        max_views=int(max_views),
        capacity_error=capacity_error(view_count, max_views, len(rows) - int(reuse)),
        fingerprint=fingerprint,
        reuse_blank=reuse,
    )


# ---------------------------------------------------------------------------
# Recompute existing Views by stable id
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExistingTargetRow:
    view_id: str
    view_name: str
    signal_text: str
    range_text: str
    rpm_text: str
    params_text: str
    reason: str = ""
    fingerprint: tuple = ()

    @property
    def selectable(self) -> bool:
        return not self.reason


def _params_text(section: str, params: Mapping) -> str:
    params = params or {}
    if section == "fft_time":
        nfft = params.get("nfft")
        nfft_text = "自动" if nfft is None or params.get("nfft_mode") == "auto" else str(nfft)
        overlap = params.get("overlap")
        overlap_text = "" if overlap is None else f" · 重叠 {float(overlap) * 100:g}%"
        return f"NFFT {nfft_text} · {params.get('window', '')}{overlap_text}"
    nfft = params.get("nfft")
    nfft_text = "自动" if nfft is None or params.get("nfft_mode") == "auto" else str(nfft)
    return (
        f"最大 {params.get('max_order', '')} 阶 · 分辨率 {params.get('order_res', '')}"
        f" · NFFT {nfft_text}"
    )


def plan_existing_heatmap_views(
    section: str,
    states: Sequence[AnalysisViewState],
    sources: Mapping[ChannelKey, HeatmapSourceInfo],
    *,
    loaded_fids: Iterable[str],
    draft_view_ids: Iterable[str] = (),
) -> tuple[ExistingTargetRow, ...]:
    """One row per View of ``section`` with its saved intent or why it is not selectable."""
    section = str(section)
    loaded = {str(fid) for fid in loaded_fids}
    drafts = {str(vid) for vid in draft_view_ids}
    rows = []
    for state in states:
        params = dict(getattr(state, "params", None) or {})
        panes = list(getattr(state, "panes", None) or ())
        pane = panes[0] if panes else None
        sources_list = list(getattr(pane, "sources", None) or ()) if pane else []
        key = _key(sources_list[0]) if sources_list else None
        info = sources.get(key) if key is not None else None
        signal_text = info.full_label if info is not None else (
            f"{key[0]} / {key[1]}" if key is not None else "—"
        )
        time_range = getattr(pane, "time_range", None) if pane else None
        rpm_mode = params.get("rpm_mode", "channel")
        scope = loaded.intersection(state.attached_file_ids)
        rpm_source = None
        if section == "order" and rpm_mode != "manual" and pane and pane.rpm_source:
            rpm_source = _key(pane.rpm_source)
        rpm_info = sources.get(rpm_source) if rpm_source and rpm_source[0] in scope else None
        template = HeatmapTemplate(
            section, state.view_id, state.name, 0, params,
            rpm_mode=rpm_mode, rpm_source=rpm_source,
            rpm_label=rpm_info.full_label if rpm_info else "",
            rpm_available=rpm_info is not None,
        )
        rpm_errors = rpm_blockers(template)
        reason = ""
        if len(panes) != 1:
            reason = "双窗格 View，请用主按钮计算"
        elif key is None:
            reason = "尚未选择信号"
        elif len(sources_list) != 1:
            reason = "当前 View 需要单个信号"
        elif key[0] not in scope or info is None:
            reason = "来源已移除"
        elif info.fs_status == FS_UNKNOWN:
            reason = "采样率未知，不能计算"
        elif rpm_errors:
            reason = rpm_errors[0]
        elif str(state.view_id) in drafts:
            reason = "有未确认的区间草稿，请先在该 View 中确认或取消"
        elif info is not None:
            reason = range_blocker(time_range, info.extent)
        rows.append(ExistingTargetRow(
            view_id=str(state.view_id),
            view_name=str(state.name),
            signal_text=signal_text,
            range_text=format_range(time_range),
            rpm_text=rpm_text(template),
            params_text=_params_text(section, params),
            reason=reason,
            fingerprint=(
                id(state), id(pane), key, _freeze(info), rpm_source, _freeze(rpm_info),
                _freeze(time_range), _freeze(params), tuple(state.attached_file_ids),
            ),
        ))
    return tuple(rows)


__all__ = [
    "HEATMAP_SECTIONS", "FS_KNOWN", "FS_DEFERRED", "FS_UNKNOWN",
    "HeatmapSourceInfo", "HeatmapTemplate", "NewTargetRow", "NewTargetPlan",
    "heatmap_source_revision", "independent_sampling_hz", "independent_extent", "independent_range_error",
    "continuous_clock",
    "ExistingTargetRow", "capacity_error", "format_range", "range_blocker",
    "unique_target_names", "plan_new_heatmap_views", "plan_existing_heatmap_views",
]
