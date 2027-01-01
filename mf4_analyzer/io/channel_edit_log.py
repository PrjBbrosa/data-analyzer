"""Per-source channel-edit log: record, compress, and replay.

The log stores how a derived channel was computed, never its samples.
Replay runs against whatever arrays the loader just produced.

Sessions currently have no interactive time-axis rebuild. ``d/dt``, ``∫dt``
and any expression that reads ``t`` therefore stay consistent with the values
shown at creation. A future time-axis edit must recompute every recipe that
reads the axis; otherwise the on-screen samples and the next project reopen
will disagree.
"""
from __future__ import annotations

import logging
import hashlib
import json
from dataclasses import dataclass, replace

import numpy as np

from ..signal.channel_recipe import (
    DeriveEntry,
    RecipeError,
    RemoveEntry,
    entry_from_dict,
    evaluate_derive,
)

logger = logging.getLogger(__name__)

REASON_TEXT = {
    "missing_input": "输入通道不存在",
    "name_taken_loader": "输出名已被加载器通道占用",
    "name_taken": "输出名已被占用",
    "length_mismatch": "长度不符",
    "time_unavailable": "时间轴不可用",
    "unverified_time": "时间轴缺少可靠的秒时间，请确认时间单位或指定采样率",
    "time_shift_precision": "平移量超出时间轴精度，无法保留采样点。请减小偏移量",
    "independent_clock": "通道时间轴不同。请选择同一时间轴的通道",
    "non_numeric": "非数值输入",
    "expression_error": "表达式错误",
    "expression_all_invalid": "表达式结果全部无效",
    "upstream_skipped": "依赖的上游配方被跳过",
    "unrecognized": "条目无法识别",
    "cross_clock": "输入时钟不同。请在通道编辑器选择计算栅格及各路的对齐方法",
    "cross_clock_method": "请选择各路的对齐方法。未知信号类型需要显式选择",
    "cross_clock_step": "固定步长必须为可分辨的有限正数（秒）",
    "cross_clock_empty": "所选通道没有共同有效采样点",
    "cross_clock_cadence": "无法比较输入时钟，请指定计算栅格或固定步长",
    "cross_clock_reset": "时间回退后的区段与先前记录重叠，无法确定配对。请使用单一连续记录",
    "known_gap": "已知缺口不能跨接。请选择段后再计算",
    "source_changed": "来源已变化。请按当前物理通道重新确认后再计算",
    "identity_unresolved": "物理通道不在当前来源，不能按显示名替补",
    "unapplied": "配方保持未应用",
    "alignment_unfrozen": "对齐方法尚未冻结，保持未应用",
    "byte_limit": "派生副本超过字节预算，未创建通道",
    "insufficient_memory": "内存不足，请减小数据规模后重试",
    "integer_precision": "整数样本不能精确表示为 float64，未创建通道",
}


class ReplayResult:
    def __init__(self, status, reason, channel, entry):
        self.status = status
        self.reason = reason
        self.channel = channel
        self.entry = entry

    @property
    def applied(self) -> bool:
        return self.status == "applied"


def _reason(code, detail=""):
    if code == "multi_input" and detail:
        return detail
    text = REASON_TEXT.get(code, REASON_TEXT["unrecognized"])
    if detail and code == "expression_error":
        return f"{text}: {detail}"
    return text


def _decode_error(item, exc):
    if isinstance(item, dict) and item.get("kind") == "multi_expression" and str(exc) != exc.code:
        return f"{_reason('unrecognized')}：{exc}"
    return _reason("unrecognized")


def _columns(frame):
    columns = getattr(frame, "columns", ())
    return list(columns)


def _assign(fd, name, values, unit):
    fd.data[name] = np.asarray(values, dtype=float)
    _name_set(fd, "computed_columns").add(name)
    if name not in list(fd.channels):
        fd.channels.append(name)
    units = getattr(fd, "channel_units", None)
    if isinstance(units, dict):
        units[name] = "" if unit is None else str(unit)


def _drop(fd, name):
    catalog = getattr(fd, "logical_channels", None)
    if catalog is not None:
        catalog.pop(name, None)
    if name in _columns(fd.data):
        fd.data = fd.data.drop(columns=[name])
    _name_set(fd, "computed_columns").discard(name)
    channels = getattr(fd, "channels", None)
    if isinstance(channels, list) and name in channels:
        channels.remove(name)
    units = getattr(fd, "channel_units", None)
    if isinstance(units, dict):
        units.pop(name, None)


def _name_set(fd, attribute):
    names = getattr(fd, attribute, None)
    if names is None:
        names = set()
        setattr(fd, attribute, names)
    return names


def _ephemeral(fd):
    return _name_set(fd, "session_ephemeral_channels")


class ChannelEditLog:
    """Ordered derive / remove entries for one logical source."""

    def __init__(self, entries=None):
        self.entries = []
        for entry in entries or ():
            parsed = entry if isinstance(entry, (DeriveEntry, RemoveEntry)) else entry_from_dict(entry)
            self.entries.append(parsed)

    def to_json(self) -> list:
        return [entry.to_dict() for entry in self.entries]

    def active_derive(self, name):
        index = self._derive_index(str(name))
        if index is None:
            return None
        return self.entries[index]

    def record_derive(self, entry):
        if not isinstance(entry, DeriveEntry):
            entry = entry_from_dict(entry)
        if not isinstance(entry, DeriveEntry):
            raise RecipeError("unrecognized")
        self.entries.append(entry)
        return entry

    def record_remove(self, names):
        """Drop an unused derive entry; otherwise append a remove.

        Names are processed sinks-first, so deleting a derived channel and the
        channel it was built from in one step removes both recipes when
        nothing else still reads them.
        """
        targets = []
        seen = set()
        for name in names or ():
            text = str(name)
            if not text.strip() or text in seen:
                continue
            seen.add(text)
            targets.append(text)
        if not targets:
            return None
        remaining = set(targets)
        ordered = []
        while remaining:
            sinks = [
                name for name in targets
                if name in remaining and not self._blocked_by_remaining(name, remaining)
            ]
            if not sinks:
                ordered.extend(name for name in targets if name in remaining)
                break
            for name in sinks:
                remaining.discard(name)
                ordered.append(name)
        dropped = []
        removed = []
        for name in ordered:
            index = self._derive_index(name)
            if index is not None and not self._used_after(name, index):
                del self.entries[index]
                dropped.append(name)
            else:
                removed.append(name)
        if not removed:
            return None
        entry = RemoveEntry(tuple(removed))
        self.entries.append(entry)
        return entry

    def _derive_index(self, name):
        found = None
        for index, entry in enumerate(self.entries):
            if isinstance(entry, DeriveEntry) and entry.name == name:
                found = index
            elif isinstance(entry, RemoveEntry) and name in entry.names:
                found = None
        return found

    def _blocked_by_remaining(self, name, remaining):
        index = self._derive_index(name)
        if index is None:
            return False
        for other in remaining:
            if other == name:
                continue
            other_index = self._derive_index(other)
            if other_index is None or other_index <= index:
                continue
            other_entry = self.entries[other_index]
            if isinstance(other_entry, DeriveEntry) and name in other_entry.inputs():
                return True
        return False

    def _used_after(self, name, index):
        for entry in self.entries[index + 1:]:
            if isinstance(entry, DeriveEntry) and name in entry.inputs():
                return True
        return False


def _peek_derive_name(item):
    if isinstance(item, DeriveEntry):
        return item.name
    if isinstance(item, dict) and item.get("op") == "derive":
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def _lookup(fd, name):
    if name not in _columns(fd.data):
        raise RecipeError("missing_input")
    series = fd.data[name]
    to_numpy = getattr(series, "to_numpy", None)
    try:
        if callable(to_numpy):
            try:
                return to_numpy(dtype=float, copy=True)
            except TypeError:
                return np.asarray(to_numpy(), dtype=float)
        values = getattr(series, "values", series)
        return np.asarray(values, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RecipeError("non_numeric") from exc


def _is_native(fd) -> bool:
    return bool(getattr(fd, "is_native", False) and getattr(fd, "native_store", None) is not None)


def _ensure_catalog(fd):
    return fd.logical_channels, fd.logical_hidden


def _too_wide_integer(values) -> bool:
    from ..signal.numeric_precision import integers_exact_in_float64
    return not integers_exact_in_float64(values)


def read_derive_input(fd, name, representation="physical", segment=None, *,
                      staged=None, table_staged=None):
    from .signal_access import (
        SignalAccessError, read_logical_channel, read_signal, read_table_column,
    )

    try:
        if staged and name in staged:
            return read_logical_channel(staged[name], segment=segment, representation=representation)
        if table_staged and name in table_staged:
            values, unit = table_staged[name]
            return read_table_column(fd, name, values, unit, segment=segment,
                                     representation=representation)
        return read_signal(fd, name, representation=representation, segment=segment)
    except SignalAccessError as exc:
        if "segment" in str(exc):
            raise RecipeError("known_gap", str(exc)) from exc
        raise RecipeError("missing_input", str(exc)) from exc

def _native_series(fd, name, representation, segment, staged, table_staged=None):
    series = read_derive_input(fd, name, representation, segment, staged=staged,
                               table_staged=table_staged)
    if _too_wide_integer(series.values):
        raise RecipeError("integer_precision")
    return series


def _validate_native_intent(store, entry):
    from .native_signal_store import NativeContractError

    if entry.apply_status == "unapplied":
        raise RecipeError("unapplied")
    if entry.source_revision and entry.source_revision != store.revision:
        raise RecipeError("source_changed")
    for token in entry.input_tokens or ():
        try:
            store.channel(token)
        except NativeContractError as exc:
            raise RecipeError("identity_unresolved") from exc


def _shifted_axis(entry, parent):
    from .signal_access import SHIFTED_AXIS_PREFIX

    basis = f"{parent}:{entry.segment}:{float(entry.param).hex()}"
    return SHIFTED_AXIS_PREFIX + hashlib.sha256(basis.encode()).hexdigest()[:24]


def _derived_identity(entry, revisions, axis):
    """Use the same revision inputs during replay and verified path migration."""
    payload = {"recipe": entry.to_dict(), "inputs": revisions}
    if entry.kind == "multi_expression":
        payload["policy"] = "multi-1"
    elif entry.cross_clock is not None:
        payload["policy"] = "native-cross-clock-1"
    elif entry.fn == "time_shift":
        axis = _shifted_axis(entry, axis)
        payload = {"recipe": entry.to_dict(), "input": revisions[0], "axis": axis}
    else:
        payload.update(axis=axis, policy="native-derived-1")
        if entry.segment is not None:
            axis = f"{axis}:segment:{entry.segment}"
    revision = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    if entry.cross_clock is not None:
        axis = f"derived:{revision}"
    return axis, revision


class _MovedEdit(dict):
    """A rebased recipe with its verified original available only during replay."""

    def __init__(self, moved, saved):
        super().__init__(moved.to_dict())
        self.saved = saved


def _relocate_clock(entry, previous, catalog):
    """Remap only exact matches to successfully replayed parents of this generation."""
    def relocated(name, saved_axis):
        if name in previous and previous[name][0] == saved_axis:
            return catalog[name]["axis_id"]
        return saved_axis

    if entry.cross_clock is not None:
        intent = entry.cross_clock
        a, b = intent.input_axes
        axes = (relocated(entry.a, a), relocated(entry.b, b))
        return replace(entry, cross_clock=replace(intent, input_axes=axes))
    if entry.axis and entry.inputs():
        return replace(entry, axis=relocated(entry.inputs()[0], entry.axis))
    return entry


def _saved_identity(entry, record, previous, catalog, store):
    """Reconstruct the former revision without loading the source a second time."""
    names = entry.inputs()
    if entry.kind != "multi_expression" and entry.cross_clock is None:
        names = tuple(dict.fromkeys(names))
    parents = []
    for name in names:
        if name in previous:
            parents.append(previous[name])
        elif name in catalog:
            # A derived parent with no verified original cannot be reconstructed
            # from a physical channel that happened to use the same name.
            return None
        else:
            parents.append((store.channel(name).axis_id, entry.source_revision))
    axis = parents[0][0]
    if entry.kind == "multi_expression" and entry.alignment.mode == "cross_clock":
        # The aligned time and segment digest only exists after evaluation.
        # It is path-independent and can be reused under the verified old path.
        axis = record["axis_id"]
    return _derived_identity(entry, [revision for _, revision in parents], axis)


def rebase_moved_edits(fd, entries, saved_path) -> list:
    """Point saved entries at ``fd`` when only the file's location changed.

    A native revision and its physical tokens include the source path, so a
    project moved together with its MF4 names a source that no longer exists.
    Entries are rewritten only if the content is the one that was saved;
    otherwise they stay as they are and replay reports the changed source.
    """
    from .source_adapters import stable_source_id

    if not _is_native(fd) or not saved_path or not isinstance(entries, (list, tuple)):
        return entries
    store = fd.native_store
    if not any(isinstance(item, dict) and item.get("source_revision") not in (None, "", store.revision)
               for item in entries):
        return entries
    saved_id = stable_source_id("mdf", saved_path, "root")
    saved_revision = store.revision_under(saved_id)
    if not any(isinstance(item, dict) and item.get("source_revision") == saved_revision
               for item in entries):
        return entries
    tokens = {}
    for name in store.public_names():
        channel = store.channel(name)
        key = channel.physical_key
        tokens[replace(key, source_id=saved_id).token] = key.token

    rebased = []
    for item in entries:
        try:
            entry = entry_from_dict(item)
        except RecipeError:
            # The regular replay path reports the original decoding failure.
            rebased.append(item)
            continue
        if isinstance(entry, DeriveEntry) and entry.source_revision == saved_revision:
            moved = replace(entry, source_revision=store.revision)
            if entry.input_tokens:
                moved = replace(moved, input_tokens=tuple(tokens.get(t, t) for t in entry.input_tokens))
            if entry.bindings:
                moved = replace(moved, bindings=tuple(
                    replace(b, token=tokens[b.token]) if b.origin == "native" and b.token in tokens else b
                    for b in entry.bindings
                ))
            item = _MovedEdit(moved, entry)
        rebased.append(item)
    return rebased


def _native_derive_budget(fd, staged):
    from .import_limits import analysis_request_byte_limit

    retained = {id(record[key]): record[key].nbytes
                for record in (*fd.logical_channels.values(), *(staged or {}).values())
                for key in ("time", "values", "validity") if record[key] is not None}
    return analysis_request_byte_limit() - sum(retained.values())


@dataclass(frozen=True)
class PreparedMultiInputs:
    """Owned numerical snapshots; never retain a source or a widget in a job."""
    time: np.ndarray
    channels: dict[str, np.ndarray]
    segments: tuple
    sampling: object
    independent: bool
    axis_id: str
    source_id: str
    revisions: tuple[str, ...]
    grid_var: str | None
    reserved_bytes: int


def _binding_details(fd, var, name, staged, table_staged):
    """Resolve only exact, current-generation inputs within this logical source."""
    from .native_signal_store import NativeContractError

    row = dict(var=var, channel=name)
    record = (staged or {}).get(name)
    if record is None and name not in (table_staged or {}):
        record = fd.logical_channels.get(name)
    if record is not None:
        return dict(row, origin="derived", axis=record.get("binding_axis", record["axis_id"]),
                    representation=record["representation"])
    if _is_native(fd):
        try:
            channel = fd.native_store.channel(name)
        except NativeContractError as exc:
            raise RecipeError("missing_input") from exc
        if name != channel.public_name or name in fd.logical_hidden:
            raise RecipeError("identity_unresolved")
        enum = channel.support_status == "enum" or channel.conversion == "enum"
        return dict(row, origin="native", axis=channel.axis_id, token=channel.physical_key.token,
                    representation="raw" if enum else "physical")
    if name in (table_staged or {}):
        return dict(row, origin="derived")
    if _columns(fd.data).count(name) != 1 or name not in fd.get_signal_channels():
        raise RecipeError("missing_input")
    return dict(row, origin="derived" if name in fd.computed_columns else "column")


def _input_error(var, name, exc):
    return RecipeError("multi_input", f"{var}（{name}）：{_reason(exc.code, str(exc))}")


def build_multi_entry(fd, name, unit, expr, bindings, alignment, *, staged=None, table_staged=None):
    """Freeze exactly the variables referenced by the formula, in alias order."""
    from ..signal.channel_recipe import make_multi_expression
    from ..signal.expression import channel_variables

    rows = []
    for var in channel_variables(expr):
        channel = bindings.get(var)
        if not channel:
            raise RecipeError("multi_input", f"请为 {var} 选择通道")
        try:
            rows.append(_binding_details(fd, var, channel, staged, table_staged))
        except RecipeError as exc:
            raise _input_error(var, channel, exc) from exc
    return make_multi_expression(
        name, unit, expr, rows, alignment,
        source_revision=fd.native_store.revision if _is_native(fd) else None,
    )


def prepare_multi_inputs(fd, entry, staged=None, *, table_staged=None, reserved_bytes=0):
    """Prepare once for the editor or replay. Legacy two-input recipes stay separate."""
    from ..analysis_signal_prepare import preflight_prepare
    from ..signal.expression import uses_cumulative, workspace_copies
    from .native_derive_alignment import align_multi_clock

    if entry.apply_status == "unapplied":
        raise RecipeError("unapplied")
    native = _is_native(fd)
    if entry.source_revision != (fd.native_store.revision if native else None):
        raise RecipeError("source_changed")
    policy = entry.alignment.to_dict()
    cross = policy["mode"] == "cross_clock"
    independent = native or any(b.axis is not None for b in entry.bindings)
    if cross and not native:
        raise RecipeError("independent_clock")
    staged = staged or {}
    table_staged = table_staged or {}
    remaining = _native_derive_budget(fd, staged) - reserved_bytes
    remaining -= sum(np.asarray(pair[0]).nbytes for k, pair in table_staged.items() if k not in staged)
    work = workspace_copies(entry.expr)
    if remaining <= 0:
        raise RecipeError("byte_limit")
    if not native:
        # Table access can itself materialize a lazy column. Check before any read.
        count = len({b.channel for b in entry.bindings if b.axis is None})
        if count:
            axis = np.asarray(fd.time_array)
            if axis.ndim != 1 or not axis.size or axis.dtype.kind not in "iuf":
                raise RecipeError("time_unavailable")
            estimate = preflight_prepare(sample_count=axis.size, copies=2 * count + work + 6,
                                         byte_limit=remaining)
            if not estimate["admitted"]:
                raise RecipeError("byte_limit")
            if not np.isfinite(axis).all():
                raise RecipeError("time_unavailable")
            # read_table_column retains the segment metadata for each column.
            # Charge the records as well as the numeric arrays on a resetting clock.
            resets = int(np.count_nonzero(axis[1:] < axis[:-1]))
            remaining -= resets * count * 384
            if estimate["estimated_bytes"] > remaining:
                raise RecipeError("byte_limit")
    series = {}
    by_name = {}
    for binding in entry.bindings:
        var, name = binding.var, binding.channel
        try:
            actual = _binding_details(fd, var, name, staged, table_staged)
            if actual != binding.to_dict():
                raise RecipeError("identity_unresolved")
            if cross and binding.origin == "native" and binding.representation == "raw":
                if policy["methods"][var] != "zoh":
                    raise RecipeError("multi_input", "枚举码只能保持上一值")
            if name not in by_name:
                by_name[name] = read_derive_input(
                    fd, name, binding.representation or "physical",
                    staged=staged, table_staged=table_staged,
                )
            item = by_name[name]
            if item.public_name != name:
                raise RecipeError("identity_unresolved")
            if item.values.dtype.kind not in "biuf" or item.time.dtype.kind not in "iuf":
                raise RecipeError("non_numeric")
            if item.values.ndim != 1 or item.values.shape != item.time.shape:
                raise RecipeError("length_mismatch")
            if not item.time.size or item.sampling.axis_kind != "time":
                raise RecipeError("time_unavailable")
            if native and item.sampling.axis_unit not in {"", "s"}:
                raise RecipeError("time_unavailable")
            if not native and (
                (fd._time_source == "generated" and item.sampling.basis == "legacy_generated")
                or item.sampling.axis_unit.strip().lower() not in {"", "s", "sec", "second", "seconds"}
            ):
                raise RecipeError("unverified_time")
            if _too_wide_integer(item.values) or _too_wide_integer(item.time):
                raise RecipeError("integer_precision")
            series[var] = item
        except RecipeError as exc:
            raise _input_error(var, name, exc) from exc
    first = next(iter(series.values()))
    if cross:
        aligned = align_multi_clock(series, policy, remaining, workspace_copies=work)
        time, channels = aligned.time, aligned.channels
        sampling, segments, target = aligned.sampling, aligned.segments, aligned.grid_var
        if len(segments) > 1 and uses_cumulative(entry.expr):
            raise RecipeError("known_gap")
        axis_id = ""
    else:
        if not preflight_prepare(sample_count=len(first.time), copies=len(by_name) + work + 6,
                                 byte_limit=remaining)["admitted"]:
            raise RecipeError("byte_limit")
        time = np.array(first.time, dtype=float, copy=True)
        if not np.isfinite(time).all():
            raise RecipeError("time_unavailable")
        channels, copies = {}, {}
        for var, item in series.items():
            if independent and len(item.segments) > 1:
                raise _input_error(var, item.public_name, RecipeError("known_gap"))
            if (native and item.axis_id != first.axis_id) or not np.array_equal(item.time, first.time):
                raise _input_error(var, item.public_name, RecipeError("independent_clock"))
            if item.public_name not in copies:
                values = np.array(item.values, dtype=float, copy=True)
                if item.validity is not None:
                    values[item.validity] = np.nan
                values[~np.isfinite(values)] = np.nan
                copies[item.public_name] = values
            channels[var] = copies[item.public_name]
        sampling, segments, target = first.sampling, first.segments, None
        axis_id = first.axis_id
    time.setflags(write=False)
    for values in channels.values():
        values.setflags(write=False)
    held = sum({id(a): a.nbytes for a in channels.values()}.values()) + time.nbytes * (work + 6)
    held += len(segments) * 384
    return PreparedMultiInputs(time, channels, segments, sampling, independent, axis_id,
                               first.source_id, tuple(s.revision for s in series.values()), target, held)


def _clock_identity(entry, time, segments):
    """A derived clock stays identifiable when the verified source moves."""
    digest = hashlib.sha256(entry.name.encode())
    digest.update(memoryview(np.ascontiguousarray(time)).cast("B"))
    for segment in segments:
        digest.update(f"{segment.start}:{segment.stop};".encode())
    return "derived:" + digest.hexdigest()


def multi_result_record(entry, prepared, values):
    """Attach provenance to the same checked result that the editor stages."""
    if values.shape != prepared.time.shape:
        raise RecipeError("length_mismatch")
    invalid = ~np.isfinite(values)
    if invalid.all():
        raise RecipeError("expression_all_invalid")
    values.setflags(write=False)
    invalid.setflags(write=False)
    axis, revision = _derived_identity(
        entry, prepared.revisions, prepared.axis_id or _clock_identity(entry, prepared.time, prepared.segments),
    )
    return dict(
        time=prepared.time, values=values, validity=invalid if invalid.any() else None,
        segments=prepared.segments, unit=entry.unit, axis_id=axis, sampling=prepared.sampling,
        binding_axis=(entry.bindings[0].axis or axis) if prepared.axis_id else axis,
        representation="physical", revision=revision, physical_key=("derived", entry.name),
        public_name=entry.name, source_id=prepared.source_id, computed_values=True,
    )


def prepare_native_cross_clock(fd, entry, staged=None):
    """Use the same alignment for expression checks, creation, and replay."""
    from ..signal.channel_recipe import CrossClockIntent
    from .native_derive_alignment import align_cross_clock

    _validate_native_intent(fd.native_store, entry)
    intent = CrossClockIntent.from_dict(entry.cross_clock.to_dict())
    if not entry.a or not entry.b or entry.segment is not None or entry.method is not None:
        raise RecipeError("unrecognized")
    if not entry.source_revision:
        raise RecipeError("alignment_unfrozen")
    inputs = tuple(
        _native_series(fd, name, representation, None, staged)
        for name, representation in zip((entry.a, entry.b), intent.representations, strict=True)
    )
    if tuple(series.axis_id for series in inputs) != intent.input_axes:
        raise RecipeError("identity_unresolved")
    aligned = align_cross_clock(*inputs, intent, _native_derive_budget(fd, staged))
    _guard_segmented_expression(entry, aligned.segments)
    return aligned, tuple(series.revision for series in inputs)


def _guard_segmented_expression(entry, segments):
    if len(segments) <= 1 or entry.kind != "expression":
        return
    from ..signal.expression import ExpressionError, uses_cumulative

    try:
        if uses_cumulative(entry.expr):
            raise RecipeError("known_gap")
    except ExpressionError as exc:
        raise RecipeError("expression_error", str(exc)) from exc


def _evaluate_cross_clock(fd, entry, staged):
    aligned, revisions = prepare_native_cross_clock(fd, entry, staged)
    produced = evaluate_derive(
        entry, aligned.time, {entry.a: aligned.a, entry.b: aligned.b}.__getitem__,
    )
    if produced.shape != aligned.time.shape:
        raise RecipeError("length_mismatch")
    invalid = ~np.isfinite(produced)
    if invalid.all():
        raise RecipeError("expression_all_invalid")
    produced[invalid] = np.nan
    aligned.time.setflags(write=False)
    produced.setflags(write=False)
    invalid.setflags(write=False)
    axis, revision = _derived_identity(entry, revisions, None)
    return dict(
        time=aligned.time, values=produced, validity=invalid if invalid.any() else None,
        segments=aligned.segments, unit=entry.unit, axis_id=axis,
        binding_axis=_clock_identity(entry, aligned.time, aligned.segments),
        representation=entry.representation or "physical", sampling=aligned.sampling,
        revision=revision, physical_key=("derived", entry.name), public_name=entry.name,
        source_id=fd.native_store.source_id, computed_values=True,
    )


def _derived_segments(first):
    # Increasing timestamps alone do not encode gaps removed during alignment.
    base = first.index_start or 0
    if not base:
        return first.segments
    return tuple(replace(part, index=i, start=part.start - base, stop=part.stop - base)
                 for i, part in enumerate(first.segments))


def _shift_time(fd, entry, staged, table_staged):
    from .signal_access import shifted_clock

    first = read_derive_input(fd, entry.src, entry.representation or "physical",
                              entry.segment, staged=staged, table_staged=table_staged)
    if first.sampling.axis_kind != "time" or not first.time.size:
        raise RecipeError("time_unavailable")
    if first.values.dtype.kind not in "biuf":
        raise RecipeError("non_numeric")
    if first.time.size * np.dtype(float).itemsize > _native_derive_budget(fd, staged):
        raise RecipeError("byte_limit")
    time = shifted_clock(first.time, entry.param)
    if time is None or not any(not s.has_nonfinite_time for s in first.segments):
        raise RecipeError("time_shift_precision")
    values = first.values.view()
    values.setflags(write=False)
    validity = first.validity
    if validity is not None:
        validity = validity.view()
        validity.setflags(write=False)
    axis_id, revision = _derived_identity(entry, [first.revision], first.axis_id)
    segments = _derived_segments(first)
    # Capture value provenance alongside the sample origin. The source may be
    # deleted or replaced under the same name before this shift is plotted.
    source_record = (staged or {}).get(entry.src)
    table_input = entry.src in (table_staged or {})
    if source_record is None and not table_input:
        source_record = fd.logical_channels.get(entry.src)
    if source_record is not None:
        origin = source_record.get("sample_origin")
        computed = source_record["computed_values"]
    else:
        computed = table_input or entry.src in fd.computed_columns
        origin = None if computed else fd.sample_origin_for(entry.src)
    if entry.segment is not None or (origin is not None and origin.kind == "all"):
        origin = None
    return dict(time=time, values=values, validity=validity, segments=segments,
                unit=entry.unit, sampling=first.sampling, axis_id=axis_id,
                binding_axis=_shifted_axis(entry, (source_record or {}).get("binding_axis", first.axis_id)),
                representation=first.representation, revision=revision,
                physical_key=("derived", entry.name), public_name=entry.name,
                source_id=first.source_id, sample_origin=origin, computed_values=computed)


def _evaluate_multi(fd, entry, staged=None, *, table_staged=None):
    """Release all input snapshots before the replay loop prepares its next entry."""
    try:
        prepared = prepare_multi_inputs(fd, entry, staged, table_staged=table_staged)
        values = evaluate_derive(entry, prepared.time, prepared.channels.__getitem__)
        record = multi_result_record(entry, prepared, values) if prepared.independent else None
        return values, record
    except MemoryError as exc:
        raise RecipeError("insufficient_memory") from exc


def prepare_direct_inputs(fd, entry, staged=None, *, table_staged=None):
    """Legacy independent-axis inputs share one invalid mask, even before reductions."""
    from ..analysis_signal_prepare import DEFAULT_PREPARE_BYTE_LIMIT, preflight_prepare

    store = fd.native_store
    representation = entry.representation or "physical"
    names = list(dict.fromkeys(entry.inputs()))
    if not names:
        raise RecipeError("time_unavailable")
    inputs = {name: _native_series(fd, name, representation, entry.segment, staged, table_staged)
              for name in names}
    first = inputs[names[0]]
    axis_id = first.axis_id
    if entry.kind != "single":
        if entry.method not in {None, "direct"}:
            raise RecipeError("alignment_unfrozen")
        if store is not None and (entry.method != "direct" or any(
            series.axis_id != axis_id for series in inputs.values()
        )):
            raise RecipeError("cross_clock")
    for series in inputs.values():
        if series.values.ndim != 1 or series.values.shape != series.time.shape:
            raise RecipeError("length_mismatch")
        if series is not first and not np.array_equal(series.time, first.time):
            raise RecipeError("cross_clock" if store is not None else "independent_clock")
        if series is not first and _derived_segments(series) != _derived_segments(first):
            raise RecipeError("known_gap")
    _guard_segmented_expression(entry, first.segments)
    # Reuse the native prepare admission policy before recipe copies. Existing
    # applied/staged results consume the same bounded working-set allowance.
    retained = {id(record[key]): record[key].nbytes
                for record in (*fd.logical_channels.values(), *(staged or {}).values())
                for key in ("time", "values", "validity") if record[key] is not None}
    decision = preflight_prepare(sample_count=len(first.time), copies=4 + len(inputs),
                                byte_limit=DEFAULT_PREPARE_BYTE_LIMIT - sum(retained.values()))
    if not decision["admitted"]:
        raise RecipeError("byte_limit")
    invalid = np.zeros(first.time.shape, dtype=bool)
    for series in inputs.values():
        invalid |= ~np.isfinite(series.values)
        if series.validity is not None:
            if series.validity.shape != series.values.shape:
                raise RecipeError("length_mismatch")
            invalid |= series.validity
    return inputs, invalid


def evaluate_native_channel(fd, entry, staged=None, *, table_staged=None):
    """Return one complete, immutable recipe result, for staging or replay."""
    from ..signal.channel_recipe import derive_from_dict

    if not isinstance(entry, DeriveEntry):
        entry = derive_from_dict(entry)
    if entry.kind == "multi_expression":
        _, record = _evaluate_multi(fd, entry, staged, table_staged=table_staged)
        if record is None:
            raise RecipeError("independent_clock")
        return record
    if entry.cross_clock is not None:
        return _evaluate_cross_clock(fd, entry, staged)
    store = fd.native_store
    if store is not None:
        _validate_native_intent(store, entry)
    if entry.fn == "time_shift":
        return _shift_time(fd, entry, staged, table_staged)
    inputs, invalid = prepare_direct_inputs(fd, entry, staged, table_staged=table_staged)
    first_name = next(iter(inputs))
    first = inputs[first_name]
    representation = entry.representation or "physical"
    neighborhood = entry.kind == "single" and entry.fn in {"derivative", "integral", "moving_avg"}
    if neighborhood and (len(first.segments) > 1 or invalid.any()):
        raise RecipeError("known_gap")
    def lookup(name):
        series = inputs[name]
        if invalid.any():
            values = np.array(series.values, dtype=float, copy=True)
            values[invalid] = np.nan
            return values
        return series.values
    produced = evaluate_derive(entry, first.time, lookup)
    if produced.shape != first.time.shape:
        raise RecipeError("length_mismatch")
    invalid |= ~np.isfinite(produced)
    if invalid.any():
        produced[invalid] = np.nan
    produced.setflags(write=False)
    invalid.setflags(write=False)
    axis_id, revision = _derived_identity(entry, [s.revision for s in inputs.values()], first.axis_id)
    # Keep the path-independent binding across direct children of a legacy
    # cross-clock recipe. The runtime axis remains the original catalog key.
    parent = (staged or {}).get(first_name)
    if parent is None and first_name not in (table_staged or {}):
        parent = fd.logical_channels.get(first_name)
    binding_axis = (parent or {}).get("binding_axis", first.axis_id)
    # A segment result has its own extent even when it inherits the source clock.
    if entry.segment is not None:
        binding_axis = f"{binding_axis}:segment:{entry.segment}"
    return dict(time=first.time, values=produced, validity=invalid if invalid.any() else None,
                segments=_derived_segments(first), unit=entry.unit, axis_id=axis_id,
                binding_axis=binding_axis,
                representation=representation, sampling=first.sampling, revision=revision,
                physical_key=("derived", entry.name), public_name=entry.name,
                source_id=first.source_id, computed_values=True)


def evaluate_native_entry(fd, entry, staged=None):
    """Compatibility result; native staging retains evaluate_native_channel's DTO."""
    result = evaluate_native_channel(fd, entry, staged)
    return result["values"], result["time"], result["axis_id"], result["representation"]


def _hide_name(fd, name):
    catalog, hidden = _ensure_catalog(fd)
    catalog.pop(name, None)
    fd.channel_units.pop(name, None)
    store = fd.native_store
    if name in set(store.public_names()):
        hidden.add(name)
    _ephemeral(fd).discard(name)


def _replay_native(fd, items) -> list:
    from ..signal.channel_recipe import DeriveEntry, RemoveEntry

    catalog, _hidden = _ensure_catalog(fd)
    native_names = set(fd.native_store.public_names())
    previous = {}
    created = set()
    skipped_outputs = set()
    results = []
    for item in items:
        try:
            entry = item if isinstance(item, (DeriveEntry, RemoveEntry)) else entry_from_dict(item)
        except RecipeError as exc:
            name = _peek_derive_name(item)
            if name:
                skipped_outputs.add(name)
            reason = _decode_error(item, exc)
            logger.warning("channel edit skipped: %s (%s)", name or "<unknown>", reason)
            results.append(ReplayResult("skipped", reason, name, None))
            continue
        if isinstance(entry, RemoveEntry):
            for name in entry.names:
                _hide_name(fd, name)
                previous.pop(name, None)
                created.discard(name)
            results.append(ReplayResult("applied", None, ", ".join(entry.names), entry))
            continue
        name = entry.name
        upstream = [item_name for item_name in entry.inputs() if item_name in skipped_outputs]
        if upstream:
            skipped_outputs.add(name)
            reason = _reason("upstream_skipped")
            if entry.kind == "multi_expression":
                reason += "（" + "、".join(b.var for b in entry.bindings if b.channel in upstream) + "）"
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        if name in catalog or (
            name in native_names and name not in fd.logical_hidden
        ):
            skipped_outputs.add(name)
            reason = _reason("name_taken")
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        if isinstance(item, _MovedEdit):
            entry = _relocate_clock(entry, previous, catalog)
        try:
            record = evaluate_native_channel(fd, entry)
        except RecipeError as exc:
            skipped_outputs.add(name)
            reason = _reason(exc.code, str(exc))
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        if isinstance(item, _MovedEdit):
            identity = _saved_identity(item.saved, record, previous, catalog, fd.native_store)
            if identity is not None:
                previous[name] = identity
        catalog[name] = record
        fd.channel_units[name] = entry.unit
        created.add(name)
        skipped_outputs.discard(name)
        results.append(ReplayResult("applied", None, name, entry))
    return results


def replay(fd, entries) -> list:
    """Apply ``entries`` to ``fd`` and return one result per entry.

    Programming errors propagate. Data errors become a skipped result and
    do not stop later entries.
    """
    if isinstance(entries, ChannelEditLog):
        items = list(entries.entries)
    elif isinstance(entries, (list, tuple)):
        items = list(entries)
    else:
        logger.warning("channel edit skipped: <unknown> (%s)", _reason("unrecognized"))
        return [ReplayResult("skipped", _reason("unrecognized"), None, None)]

    if _is_native(fd):
        return _replay_native(fd, items)

    original = set(_columns(fd.data))
    created = set()
    released = set()
    skipped_outputs = set()
    results = []
    for item in items:
        try:
            entry = item if isinstance(item, (DeriveEntry, RemoveEntry)) else entry_from_dict(item)
        except RecipeError as exc:
            name = _peek_derive_name(item)
            if name:
                skipped_outputs.add(name)
            reason = _decode_error(item, exc)
            logger.warning("channel edit skipped: %s (%s)", name or "<unknown>", reason)
            results.append(ReplayResult("skipped", reason, name, None))
            continue
        if isinstance(entry, RemoveEntry):
            for name in entry.names:
                _drop(fd, name)
                _ephemeral(fd).discard(name)
                created.discard(name)
                released.add(name)
            results.append(ReplayResult("applied", None, ", ".join(entry.names), entry))
            continue
        name = entry.name
        upstream = [item_name for item_name in entry.inputs() if item_name in skipped_outputs]
        if upstream:
            skipped_outputs.add(name)
            reason = _reason("upstream_skipped")
            if entry.kind == "multi_expression":
                reason += "（" + "、".join(b.var for b in entry.bindings if b.channel in upstream) + "）"
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        catalog = getattr(fd, "logical_channels", None)
        if name in _columns(fd.data) or (catalog is not None and name in catalog):
            skipped_outputs.add(name)
            # A loader column still occupying the name is not the same conflict
            # as a column this replay already deleted and then created.
            code = (
                "name_taken_loader"
                if name in original and name not in released and name not in created
                else "name_taken"
            )
            reason = _reason(code)
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        try:
            if entry.cross_clock is not None:
                raise RecipeError("cross_clock")
            independent = entry.fn == "time_shift" or any(
                name in (catalog or {}) for name in entry.inputs()
            )
            if entry.kind == "multi_expression":
                values, record = _evaluate_multi(fd, entry)
                independent = record is not None
            elif independent:
                record = evaluate_native_channel(fd, entry)
            else:
                values = evaluate_derive(entry, getattr(fd, "time_array", None), lambda key: _lookup(fd, key))
        except RecipeError as exc:
            skipped_outputs.add(name)
            reason = _reason(exc.code, str(exc))
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        if not independent and values.size != len(fd.data):
            skipped_outputs.add(name)
            reason = _reason("length_mismatch")
            logger.warning("channel edit skipped: %s (%s)", name, reason)
            results.append(ReplayResult("skipped", reason, name, entry))
            continue
        if independent:
            catalog[name] = record
            fd.channel_units[name] = entry.unit
        else:
            _assign(fd, name, values, entry.unit)
        _ephemeral(fd).discard(name)
        created.add(name)
        # A later generation of this name can recover independently of the
        # failed generation. Only subsequent consumers see the recovery.
        skipped_outputs.discard(name)
        results.append(ReplayResult("applied", None, name, entry))
    return results


def apply_unlogged(fd, new_channels, removed_channels):
    """Session-only channel writes that have no replayable recipe."""
    if _is_native(fd):
        if new_channels:
            # Values alone cannot establish a native time/quality identity.
            raise RecipeError("time_unavailable")
        for name in removed_channels or ():
            _hide_name(fd, name)
        return
    ephemeral = _ephemeral(fd)
    for name, payload in (new_channels or {}).items():
        values, unit = payload
        _assign(fd, name, values, unit)
        ephemeral.add(name)
    for name in removed_channels or ():
        _drop(fd, name)
        ephemeral.discard(name)


def fold_entries(log: ChannelEditLog, entries):
    """Merge one dialog session into the source log, compressing removes."""
    if isinstance(entries, ChannelEditLog):
        entries = entries.entries
    for entry in entries or ():
        parsed = entry if isinstance(entry, (DeriveEntry, RemoveEntry)) else entry_from_dict(entry)
        if isinstance(parsed, DeriveEntry):
            log.record_derive(parsed)
        else:
            log.record_remove(parsed.names)
    return log
