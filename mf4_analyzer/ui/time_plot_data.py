"""Build time-domain rows from the selected source data without a window."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from weakref import ref

import numpy as np

from ..io.channel_frame import frame_for_column_reads
from ..io.signal_access import has_independent_time, shifted_clock, source_range
from ..signal import filters as _filters
from ._color_utils import PLACEHOLDER_CURVE_COLOR
from .pg_canvas import _perf_probe as _pp
from .time_curve_bindings import BindingXAxis, normalize_wwt_unit
from .time_xaxis import (
    CHANNEL_MODE, TIME_MODE, CursorXAxisContext, CustomXAxisSpec, TimePlotIssue,
    apply_unit_cohort, resolve_custom_xaxis,
)


class ShiftedClockCache:
    """One recent translation per source clock, shared by plotted channels."""

    def __init__(self):
        self._clocks = {}

    def discard(self, fid):
        self._clocks.pop(fid, None)

    def retain(self, shifts):
        for fid, clocks in tuple(self._clocks.items()):
            if not shifts.get(fid):
                self.discard(fid)
                continue
            for key, (owner, delta, _) in tuple(clocks.items()):
                if owner() is None or delta != shifts[fid]:
                    del clocks[key]

    def shift(self, fid, time, delta):
        if not delta:
            return time
        # Native reads create new views of a shared clock. Verify the backing
        # owner as well as the pointer, without keeping retired axes alive.
        owner = time
        while isinstance(owner.base, np.ndarray):
            owner = owner.base
        key = (time.ctypes.data, time.shape, time.strides, time.dtype)
        clocks = self._clocks.setdefault(fid, {})
        cached = clocks.get(key)
        if cached is not None and cached[0]() is owner and cached[1] == delta:
            return cached[2]
        shifted = shifted_clock(time, delta)
        if shifted is not None:
            clocks[key] = (ref(owner), delta, shifted)
        return shifted


@dataclass
class TimePlotSlot:
    """One attempted ``(fid, channel)`` in workspace order.

    Success slots carry the drawable row(s) for that target (original plus an
    optional filtered companion). Recoverable failures carry a placeholder
    issue so subplot layout can keep the row instead of collapsing it.
    """

    key: tuple[str, str]
    kind: str
    issue: TimePlotIssue | None = None
    rows: list = field(default_factory=list)

    def placeholder_row(self):
        fid, channel = self.key
        issue = self.issue
        source = str((issue.source_label if issue is not None else "") or fid)
        target = str((issue.target_channel if issue is not None else "") or channel)
        detail = str((issue.detail if issue is not None else "") or "无法绘制")
        return (
            f"{source} / {target}",
            True,
            np.array([], dtype=float),
            np.array([], dtype=float),
            PLACEHOLDER_CURVE_COLOR,
            "",
            str(fid),
            {
                "placeholder": True,
                "placeholder_reason": detail,
                "placeholder_code": issue.code if issue is not None else "",
                "target_channel": target,
            },
        )


@dataclass(frozen=True)
class JitteredFilterNote:
    """A filtered curve whose receive-jittered stamps were filtered at the mean rate."""

    source_label: str
    channel: str
    effective_fs: float
    dt_p1_ms: float
    dt_p99_ms: float

    @classmethod
    def from_provenance(cls, source_label, channel, provenance):
        return cls(
            str(source_label),
            str(channel),
            float(provenance.get("effective_fs") or 0.0),
            float(provenance.get("dt_p1_ms") or 0.0),
            float(provenance.get("dt_p99_ms") or 0.0),
        )

    def short_text(self):
        return (
            f"时间戳抖动 {self.dt_p1_ms:.2g}–{self.dt_p99_ms:.2g} ms，"
            f"已按平均采样率 {self.effective_fs:.2f} Hz 逐样本滤波"
        )

    def text(self):
        return f"{self.source_label} / {self.channel}：{self.short_text()}"


@dataclass
class TimePlotBuildResult:
    """One authoritative TimeDomain payload plus its render accounting."""

    rows: list = field(default_factory=list)
    issues: list[TimePlotIssue] = field(default_factory=list)
    attempted_channel_keys: set[tuple[str, str]] = field(default_factory=set)
    successful_channel_keys: set[tuple[str, str]] = field(default_factory=set)
    slots: list = field(default_factory=list)
    # Non-blocking facts about filtered curves that did render, e.g. a
    # receive-jittered clock filtered at its mean rate. Not plot failures.
    filter_notes: list[JitteredFilterNote] = field(default_factory=list)
    # ``None`` = time mode / no drawable custom-X cohort resolved.
    # ``""`` = a drawable custom-X cohort whose known unit is empty.
    x_unit: str | None = None
    # The progress pump may have changed X since the plot began. Legacy
    # callers constructing rows directly can omit this decision.
    applied_x: CustomXAxisSpec | None = None
    # One fact per successful bound row. These always precede the ordinary
    # channel slots, which use the applied axis even when bindings are present.
    binding_axes: list[BindingXAxis] = field(default_factory=list)

    def binding_x_context(self, label: str) -> CursorXAxisContext | None:
        """Summarize only the X references that contributed visible data."""
        if not self.binding_axes or (self.applied_x and self.applied_x.mode == CHANNEL_MODE):
            return None
        axes = []
        physical_rows = set()
        has_time = False
        for i, row in enumerate(self.rows):
            if not row[1] or not _has_finite_pair(row[2], row[3]):
                continue
            if i >= len(self.binding_axes):
                has_time = True
                continue
            axis = self.binding_axes[i]
            axes.append(axis)
            if axis.is_time:
                has_time = True
            else:
                physical_rows.add((row[6], row[0]))
        if not axes:
            return None
        if not physical_rows:
            mode, unit = TIME_MODE, "s"
        elif has_time:
            mode, unit = "mixed", ""
        else:
            mode, unit = "physical", _shared_binding_unit(axes, label)
        identity = tuple(
            (axis.ref.kind, axis.ref.fid, axis.ref.channel, axis.ref.record_index, axis.is_time)
            for axis in axes
        )
        return CursorXAxisContext(
            mode=mode, identity=identity, label=label, unit=unit,
            physical_rows=tuple(sorted(physical_rows)),
        )

    def __bool__(self):
        return bool(self.rows)

    def render_rows(self, mode):
        """Rows the canvas should consume for ``mode``.

        Overlay keeps success-only rows. Subplot walks ``slots`` so placeholders
        stay in workspace order; tests that only populate ``rows`` still work.
        """
        if mode == "subplot" and self.slots:
            out = self.rows[:len(self.binding_axes)]
            for slot in self.slots:
                if slot.kind == "success":
                    out.extend(slot.rows)
                else:
                    out.append(slot.placeholder_row())
            return out
        return list(self.rows)


def _has_finite_pair(x, y):
    """Ignore empty rows and gaps without a full-size validity allocation."""
    if not len(x):
        return False
    if np.isfinite(x[0]) and np.isfinite(y[0]):
        return True
    for start in range(1, len(x), 4096):
        block = slice(start, start + 4096)
        if (np.isfinite(x[block]) & np.isfinite(y[block])).any():
            return True
    return False


def _shared_binding_unit(axes, label):
    """The WinWert title may veto a unit, never supply a missing one."""
    unit = axes[0].unit
    expected = normalize_wwt_unit(unit)
    if not expected or any(normalize_wwt_unit(axis.unit) != expected for axis in axes[1:]):
        return ""
    suffix = re.search(r"\[([^\]]+)\]\s*$", label)
    if suffix and normalize_wwt_unit(suffix.group(1)) != expected:
        return ""
    return unit


def filter_suffix(spec):
    """Short trace-name tag for a filtered overlay, e.g. ``LP 50Hz`` /
    ``BP 100–2000Hz``. The trailing ``Hz)`` is the marker the stats path
    uses to exclude filtered overlays from the stats strip."""
    tag = {"low": "LP", "high": "HP", "band": "BP", "bandstop": "BS"}[spec.kind]
    if spec.kind in ("band", "bandstop"):
        return f"{tag} {spec.cutoff_lo:g}–{spec.cutoff_hi:g}Hz"
    return f"{tag} {spec.cutoff:g}Hz"

def estimate_fs(t):
    from ..sampling_estimate import estimated_fs

    t = np.asarray(t, dtype=float)
    if t.size < 2:
        return 0.0
    fs = estimated_fs(t)
    if fs is not None:
        return float(fs)
    dt = np.median(np.diff(t))
    return float(1.0 / dt) if dt > 0 else 0.0

def build_time_plot_data(
    checked, files, *, get_file_data=None, applied_x=CustomXAxisSpec(), time_range=None,
    axis_groups=None, bindings=(), hidden_binding_ids=None, companion_colors=None,
    filter_spec=None, show_original=True, show_filtered=True,
    format_filter_suffix=filter_suffix, progress_callback=None,
    time_shifts=None, clock_cache=None,
):
    """Use navigator sources for checked Y and the session registry for X and bindings.

    The optional navigator lookup runs only for unclaimed Y channels. The range is in
    display seconds, even when the display uses a channel for X. Convert it once
    per source before masking and filtering. All source arrays are borrowed.
    """
    time_shifts = time_shifts or {}
    if clock_cache is not None:
        clock_cache.retain(time_shifts)
    elif time_shifts:
        clock_cache = ShiftedClockCache()
    if get_file_data is None:
        get_file_data = files.get
    range_enabled = time_range is not None
    range_lo, range_hi = time_range if range_enabled else (None, None)
    source_ranges = {
        fid: source_range(time_range, delta) for fid, delta in time_shifts.items()
    } if range_enabled else {}
    axis_groups = axis_groups or {}
    filt_enabled = filter_spec is not None
    result = TimePlotBuildResult(applied_x=applied_x)
    binding_claimed: set[tuple[str, str]] = set()
    if bindings:
        from .time_curve_bindings import bound_time_plot_rows
        checked_keys = {(fid, ch) for fid, ch, _color in checked}
        checked_colors = {
            (fid, ch): color for fid, ch, color in checked
        }
        bind_result = bound_time_plot_rows(
            bindings,
            files,
            range_lo=range_lo,
            range_hi=range_hi,
            source_ranges=source_ranges,
            checked_channel_keys=checked_keys,
            channel_colors=checked_colors,
            hidden_binding_ids=hidden_binding_ids,
        )
        bind_rows, bind_issues, binding_claimed = bind_result
        result.rows.extend(bind_rows)
        result.binding_axes = bind_result.binding_axes
        for issue in bind_issues:
            result.issues.append(TimePlotIssue(
                code=issue.code,
                source_fid=str(issue.binding_id or ""),
                source_label=str(issue.binding_id or ""),
                target_channel=str(issue.binding_id or ""),
                x_channel="",
                detail=issue.detail,
            ))
        for key in bind_result.successful_channel_keys:
            result.successful_channel_keys.add(key)
        for key in binding_claimed:
            if key in checked_keys:
                result.attempted_channel_keys.add(key)
    channel_work = {}
    for fid, ch, _color in checked:
        if (fid, ch) in binding_claimed:
            continue
        result.attempted_channel_keys.add((fid, ch))
        fd = get_file_data(fid)
        if fd is None:
            continue
        if has_independent_time(fd, ch):
            from .time_xaxis import channel_sample_count
            source_samples = max(1, channel_sample_count(fd, ch))
        elif ch not in fd.data.columns:
            continue
        else:
            # Range masking and filtering both scale with source samples. A
            # filtered trace has a second full-array pass, hence two units.
            source_samples = max(1, len(fd.data))
        channel_work[(fid, ch)] = source_samples * (2 if filt_enabled else 1)
    total_work = max(1, sum(channel_work.values()))
    completed_work = 0

    def report_progress():
        if callable(progress_callback):
            progress_callback(completed_work, total_work)

    # Unit compatibility is a source fact. Build one representative per
    # source so a file with many selected Y channels cannot outvote other
    # files when choosing the largest normalized-unit cohort.
    incompatible_units = {}
    if applied_x.mode == CHANNEL_MODE:
        representatives = []
        seen_fids = set()
        for fid, ch, _color in checked:
            if fid in seen_fids:
                continue
            seen_fids.add(fid)
            representatives.append(resolve_custom_xaxis(
                target_fid=fid,
                target_channel=ch,
                files=files,
                spec=applied_x,
            ))
        # Unit voting happens only after each source proves that its X is
        # drawable in the active acquisition-time window. A numerically
        # dominant unit outside the selected range must not suppress the
        # only cohort that can actually render.
        eligible_representatives = []
        for resolved in representatives:
            if not resolved.ready or resolved.x_values is None:
                continue
            source = files.get(resolved.source_fid)
            if source is None:
                continue
            candidate_x = resolved.x_values
            if range_enabled:
                time_axis = (
                    resolved.sample_time
                    if resolved.sample_time is not None
                    else source.time_array
                )
                lo, hi = source_ranges.get(resolved.source_fid, time_range)
                mask = (time_axis >= lo) & (time_axis <= hi)
                candidate_x = candidate_x[mask]
            if len(candidate_x) == 0:
                continue
            if not np.isfinite(
                np.asarray(candidate_x, dtype=float)
            ).any():
                continue
            eligible_representatives.append(resolved)

        cohorted = apply_unit_cohort(eligible_representatives)
        for resolved in cohorted:
            if resolved.issue_code == 'x_unit_incompatible':
                incompatible_units[resolved.source_fid] = resolved
        result.x_unit = next((
            resolved.unit for resolved in cohorted
            if resolved.ready
        ), None)

    def append_placeholder(issue):
        result.issues.append(issue)
        result.slots.append(TimePlotSlot(
            key=(str(issue.source_fid), str(issue.target_channel)),
            kind="placeholder",
            issue=issue,
        ))

    report_progress()
    for fid, ch, color in checked:
        if (fid, ch) in binding_claimed:
            continue
        fd = get_file_data(fid)
        source_label = str(
            getattr(fd, 'short_name', '') or fid
        ) if fd is not None else str(fid)
        requested_range = source_ranges.get(fid, time_range)
        delta = float(time_shifts.get(fid, 0.)) if applied_x.mode != CHANNEL_MODE else 0.
        native_curve = None
        if has_independent_time(fd, ch):
            from .time_curve_bindings import load_native_checked_curve

            native_curve = load_native_checked_curve(fd, ch)
            if native_curve is None:
                append_placeholder(TimePlotIssue(
                    code='missing_target_channel',
                    source_fid=str(fid),
                    source_label=source_label,
                    target_channel=str(ch),
                    x_channel=str(applied_x.channel or ''),
                    detail='目标通道已不存在',
                ))
                continue
            source_work = max(1, len(native_curve.values))
            time_axis = native_curve.time
            sig = native_curve.values
        elif fd is None or ch not in fd.data.columns:
            append_placeholder(TimePlotIssue(
                code='missing_target_channel',
                source_fid=str(fid),
                source_label=source_label,
                target_channel=str(ch),
                x_channel=str(applied_x.channel or ''),
                detail='目标通道已不存在',
            ))
            continue
        else:
            source_work = max(1, len(fd.data))
            time_axis = fd.time_array
            sig = frame_for_column_reads(fd.data)[ch].to_numpy(copy=False)
        if applied_x.mode == CHANNEL_MODE:
            resolved = resolve_custom_xaxis(
                target_fid=fid,
                target_channel=ch,
                files=files,
                spec=applied_x,
            )
            if not resolved.ready:
                if resolved.issue is not None:
                    append_placeholder(resolved.issue)
                else:
                    append_placeholder(TimePlotIssue(
                        code='missing_x_channel',
                        source_fid=str(fid),
                        source_label=source_label,
                        target_channel=str(ch),
                        x_channel=str(applied_x.channel or ''),
                        detail='无法解析横坐标',
                    ))
                completed_work += source_work * (2 if filt_enabled else 1)
                report_progress()
                continue
            x_axis = resolved.x_values
        elif delta:
            x_axis = clock_cache.shift(fid, time_axis, delta)
            if x_axis is None:
                append_placeholder(TimePlotIssue(
                    code="time_shift_precision",
                    source_fid=str(fid),
                    source_label=source_label,
                    target_channel=str(ch),
                    x_channel="",
                    detail="平移量超出时间轴精度",
                ))
                completed_work += source_work * (2 if filt_enabled else 1)
                report_progress()
                continue
        else:
            x_axis = time_axis
        full_x = x_axis
        unit = fd.channel_units.get(ch, '')
        name = fd.get_prefixed_channel(ch)
        # Filter admission reads this acquisition clock, never display X.
        acquisition_time = time_axis
        acquisition_values = sig
        # Range controls are always in acquisition time, even when the
        # visible X axis is a channel.
        if range_enabled:
            lo, hi = requested_range
            m = (time_axis >= lo) & (time_axis <= hi)
            x_axis, sig = x_axis[m], sig[m]
        if len(sig) == 0:
            append_placeholder(TimePlotIssue(
                code='empty_after_time_range',
                source_fid=str(fid),
                source_label=source_label,
                target_channel=str(ch),
                x_channel=str(applied_x.channel or ''),
                detail='所选时间范围内没有数据',
            ))
            completed_work += source_work * (2 if filt_enabled else 1)
            report_progress()
            continue

        filtered = None
        gspec = None
        filter_issue = None
        if filt_enabled:
            from ..analysis_signal_prepare import native_channel_clock, prepare_time_filter_input
            from ..io.import_limits import (
                active_import_budget,
                analysis_request_byte_limit,
            )

            validity = None
            segments = ()
            revision = ""
            clock_issue = ""
            if native_curve is not None:
                series = native_curve.query.series
                # Grade the selected clock while retaining full-source indices
                # for the filter's invalidity mask and display binding.
                clock = native_channel_clock(fd, ch, requested_range)
                fs, clock_issue = clock.fs, clock.reason
                validity = getattr(series, "validity", None)
                segments = getattr(series, "segments", ()) or ()
                revision = str(getattr(series, "revision", "") or "")
            else:
                estimated = float(fd.fs) or estimate_fs(acquisition_time)
                fs = float(estimated) if estimated else None
            budget = active_import_budget()
            prepared = prepare_time_filter_input(
                acquisition_values,
                acquisition_time,
                fs=fs,
                invalid=validity,
                segments=segments,
                requested_range=requested_range,
                source_id=str(fid),
                source_revision=revision,
                byte_limit=analysis_request_byte_limit(budget),
                resource_budget=budget,
            )
            admitted = (
                prepared.status == "ready"
                and prepared.values is not None
                and int(prepared.values.shape[0]) == int(np.asarray(sig).shape[0])
            )
            if not admitted:
                gspec = None
                filtered = None
                filter_issue = clock_issue or prepared.reason or (
                    "滤波读取区间与当前显示记录不一致，未画出滤波曲线。"
                    "请缩小到有效段或选择有效段。"
                )
            else:
                # Cutoff and Nyquist use the rate the clock grade
                # admitted (the mean rate for receive-jittered
                # stamps), not the file's median-based Fs (plan
                # 2026-12-05-mf4-time-filter-clock-admission §3.3).
                filter_fs = float(prepared.source_fs)
                try:
                    gspec, _msg = _filters.nyquist_guard(filter_spec, filter_fs)
                except ValueError:
                    # band/bandstop with lo >= hi → draw original only.
                    gspec = None
                if gspec is not None:
                    with _pp.filter_apply():
                        filtered = _filters.apply(
                            prepared.values, gspec, filter_fs,
                        )
                    if np.asarray(filtered).shape != np.asarray(sig).shape:
                        filtered = None
                        gspec = None
                        filter_issue = (
                            "滤波输出长度与选区不一致，未保留滤波曲线。"
                        )
                    elif prepared.provenance.get("clock") == "jittered":
                        result.filter_notes.append(
                            JitteredFilterNote.from_provenance(
                                source_label, ch, prepared.provenance,
                            )
                        )

        if applied_x.mode == CHANNEL_MODE:
            finite_x = np.isfinite(np.asarray(x_axis, dtype=float))
            if not finite_x.any():
                append_placeholder(TimePlotIssue(
                    code='non_finite_x',
                    source_fid=str(fid),
                    source_label=source_label,
                    target_channel=str(ch),
                    x_channel=str(applied_x.channel or ''),
                    detail='所选时间范围内横坐标没有有限数值',
                ))
                completed_work += source_work * (2 if filt_enabled else 1)
                report_progress()
                continue
            incompatible = incompatible_units.get(str(fid))
            if incompatible is not None:
                append_placeholder(TimePlotIssue(
                    code='x_unit_incompatible',
                    source_fid=str(fid),
                    source_label=source_label,
                    target_channel=str(ch),
                    x_channel=str(applied_x.channel or ''),
                    detail=incompatible.detail,
                ))
                completed_work += source_work * (
                    2 if filt_enabled else 1
                )
                report_progress()
                continue
            # Preserve the original zero-copy buffers when every X point
            # is finite. Besides avoiding an unnecessary allocation, this
            # keeps selection-delta signatures stable across identical
            # replots. Fancy-index only when there is actually work to do.
            # Native curves keep non-finite X in the record sequence;
            # the display binding turns those records into gaps. Legacy
            # tables keep the historical finite mask.
            if not finite_x.all() and native_curve is None:
                x_axis = x_axis[finite_x]
                sig = sig[finite_x]
                if filtered is not None:
                    filtered = filtered[finite_x]

        gid = axis_groups.get((fid, ch))
        appearance_meta = {"appearance_ref": {
            "kind": "channel",
            "fid": str(fid),
            "channel": str(ch),
        }}
        if delta:
            appearance_meta["time_shift"] = delta
        edit_log = getattr(fd, "channel_edits", None)
        recipe = edit_log.active_derive(ch) if edit_log is not None else None
        logical = (getattr(fd, "logical_channels", None) or {}).get(ch)
        computed = (
            logical["computed_values"] if logical is not None
            else recipe is not None and recipe.fn != "time_shift"
        )
        if computed:
            appearance_meta["sample_kind"] = "computed"
        if native_curve is None and not computed:
            # Shared axis: which plotted rows are real samples
            # (spec 2026-12-04 §6). Sliced exactly like the row itself.
            from .measured_points import measured_row_mask, plotted_sample_origin

            selected_rows = m if range_enabled else None
            if applied_x.mode == CHANNEL_MODE:
                measured = measured_row_mask(
                    fd, ch, row_mask=selected_rows,
                    finite_mask=None if finite_x.all() else finite_x,
                )
                if measured is not None and measured.shape[0] == len(sig):
                    appearance_meta["measured_rows"] = measured
            else:
                origin = plotted_sample_origin(fd, ch, row_mask=selected_rows)
                if origin is not None and origin.axis_length == len(sig):
                    appearance_meta["sample_origin"] = origin
                    if callable(getattr(fd.data, "sample_origin_for", None)):
                        appearance_meta["sample_kind"] = "held"
                    elif fd.source_metadata.get("source_kind") == "tdms":
                        appearance_meta["sample_kind"] = "aligned"
        plotted_x = x_axis
        plotted_y = sig
        binding = None
        if native_curve is not None:
            from .time_curve_bindings import (
                DisplayBindingError,
                build_native_display_binding,
                shifted_native_query,
            )

            record_indices = np.arange(
                len(native_curve.values), dtype=np.int64,
            )
            if range_enabled:
                record_indices = record_indices[m]
            query = native_curve.query
            if delta:
                query = shifted_native_query(fd, query, full_x, delta)
            try:
                binding = build_native_display_binding(
                    source_fid=str(fid),
                    channel=str(ch),
                    query=query,
                    display_x=x_axis,
                    display_y=sig,
                    record_indices=record_indices,
                )
            except DisplayBindingError as exc:
                append_placeholder(TimePlotIssue(
                    code='unaligned',
                    source_fid=str(fid),
                    source_label=source_label,
                    target_channel=str(ch),
                    x_channel=str(applied_x.channel or ''),
                    detail=str(exc),
                ))
                completed_work += source_work * (2 if filt_enabled else 1)
                report_progress()
                continue
            plotted_x = binding.display_x
            plotted_y = binding.display_y
            # Quality and record identities survive the clock translation.
            origin = fd.sample_origin_for(ch)
            if origin is None or origin.kind == "all":
                appearance_meta["native_query"] = binding
            else:
                from .measured_points import measured_row_mask, plotted_sample_origin
                selected_rows = m if range_enabled else None
                if applied_x.mode == CHANNEL_MODE:
                    measured = measured_row_mask(fd, ch, row_mask=selected_rows)
                    if measured.shape[0] == len(plotted_y):
                        appearance_meta["measured_rows"] = measured
                else:
                    projected = plotted_sample_origin(fd, ch, row_mask=selected_rows)
                    if projected.axis_length == len(plotted_y):
                        appearance_meta["sample_origin"] = projected
            appearance_meta["display_binding"] = binding
            appearance_meta["point_marker"] = binding.point_marker
            from .sample_point_policy import sample_points_supported

            # Spec 2026-12-04 §2: time axis only; Custom-X keeps its curve.
            appearance_meta["sample_points"] = (
                applied_x.mode != CHANNEL_MODE
                and logical is None
                and recipe is None
                and sample_points_supported(fd)
            )
        if gid is not None:
            appearance_meta["axis_group"] = gid
        primary_row = (
            name, show_original, plotted_x, plotted_y, color, unit, fid,
            appearance_meta,
        )
        slot_rows = [primary_row]
        result.rows.append(primary_row)
        result.successful_channel_keys.add((fid, ch))

        completed_work += source_work
        report_progress()

        if filtered is not None and gspec is not None:
            fname = f"{name} ({format_filter_suffix(gspec)})"
            # 8th field ``meta``: marks this as a display companion of the
            # source channel ``name`` so the canvas overlays it (dashed) on
            # the SAME axis/row instead of allocating a fresh subplot row.
            # Original 7-tuple rows are unchanged → backward compatible.
            meta = {
                "companion_of": name,
                "sample_kind": "computed",
                "dash": True,
                "appearance_ref": {
                    "kind": "companion",
                    "fid": str(fid),
                    "channel": str(ch),
                },
            }
            if delta:
                meta["time_shift"] = delta
            companion_color = color
            if companion_colors:
                companion_color = companion_colors.get(
                    (str(fid), str(ch)), color,
                )
            companion_x = x_axis
            companion_y = filtered
            if binding is not None:
                aligned = binding.align_companion_y(filtered)
                if aligned is not None:
                    companion_x = plotted_x
                    companion_y = aligned
            companion_row = (
                fname, show_filtered, companion_x, companion_y, companion_color,
                unit, fid, meta,
            )
            slot_rows.append(companion_row)
            result.rows.append(companion_row)
            completed_work += source_work
            report_progress()
        elif filt_enabled:
            completed_work += source_work
            report_progress()
            if filter_issue:
                result.issues.append(TimePlotIssue(
                    code="filter_quality",
                    source_fid=str(fid),
                    source_label=source_label,
                    target_channel=str(ch),
                    x_channel=str(applied_x.channel or ""),
                    detail=str(filter_issue),
                ))
        result.slots.append(TimePlotSlot(
            key=(str(fid), str(ch)),
            kind="success",
            rows=slot_rows,
        ))
    completed_work = total_work
    report_progress()
    return result
