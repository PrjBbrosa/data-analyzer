"""DataLoader: reads MF4 / Excel / CSV-like inputs."""
from array import array
from collections import defaultdict
from collections.abc import Mapping
import importlib.util
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

# Public shared-axis column. A signal may also be named this; that collision
# is renamed and is never itself the time identity.
MF4_PUBLIC_TIME_COLUMN = "Time"

# Default shared-axis alignment for ``load_mf4``. ``"shared-rate-snap-v2"``
# keeps every kept value unchanged (spec 2026-12-04 value-preserving
# alignment); ``"shared-longest-axis-v1"`` is the previous longest-axis +
# linear-interpolation behaviour, kept for A/B comparison and a one-line
# rollback. Not exposed in the UI.
MF4_ALIGNMENT_POLICY_V1 = "shared-longest-axis-v1"
MF4_ALIGNMENT_POLICY_V2 = "shared-rate-snap-v2"
MF4_SHARED_ALIGNMENT_POLICY = MF4_ALIGNMENT_POLICY_V2

# Discoverability only — find_spec does not prove a native library is usable.
# Real format paths call ensure_* / import the engine and keep missing vs
# broken vs data-error outcomes distinct.
HAS_ASAMMDF = importlib.util.find_spec("asammdf") is not None
HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None
HAS_XLRD = importlib.util.find_spec("xlrd") is not None

# Populated by ensure_mdf(); tests may monkeypatch this attribute directly.
MDF = None


def _pandas():
    """Import pandas on first format path that needs a DataFrame."""
    import pandas as pd
    return pd


def ensure_mdf():
    """Load asammdf.MDF into this module, or raise a precise ImportError."""
    global MDF
    if MDF is not None:
        return MDF
    if importlib.util.find_spec("asammdf") is None:
        raise ImportError("asammdf not installed")
    try:
        from asammdf import MDF as _MDF
    except ImportError as exc:
        raise ImportError("asammdf not installed") from exc
    except Exception as exc:
        raise ImportError(
            f"asammdf is present but failed to import: {exc}"
        ) from exc
    MDF = _MDF
    return MDF


def __getattr__(name: str):
    # Keep ``mf4_analyzer.io.loader.BlfDbcProbe`` resolvable without pulling
    # blf_format (and its pandas import) into blank-startup import closure.
    if name == "BlfDbcProbe":
        from .blf_format import BlfDbcProbe
        return BlfDbcProbe
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _valid_mdf_channel_name(name):
    name = str(name)
    return bool(name.strip()) and not name.startswith('$')


def _channel_name_at(mdf, loc, fallback):
    group_idx, ch_idx = loc
    try:
        name = mdf.groups[group_idx].channels[ch_idx].name
    except Exception:
        name = fallback
    name = str(name or fallback)
    return name if _valid_mdf_channel_name(name) else str(fallback)


def _source_qualified_name_at(mdf, loc, base_name):
    group_idx, ch_idx = loc
    try:
        source = mdf.groups[group_idx].channels[ch_idx].source
        source_path = str(getattr(source, "path", "") or "")
    except Exception:
        source_path = ""
    return f"{source_path}.{base_name}" if source_path else ""


def _blank_time_facts():
    return {
        "input_count": None,
        "prepared_count": None,
        "nonfinite_time_removed": 0,
        "duplicate_time_removed": 0,
        "duplicate_time_count": 0,
        "time_regression_count": 0,
        "input_range": None,
        "skip_reason": None,
    }


def _prepare_mdf_time_series(timestamps, samples, *, keep_duplicates=False):
    """Prepare one numeric series for the shared axis and return ``(prepared, facts)``.

    ``prepared`` is ``(time, values)`` or ``None``. A backward step is
    ``time-regression`` and is not sorted back together. Exact duplicate
    timestamps keep the last sample unless ``keep_duplicates`` is set (the v2
    alignment), which only counts them in ``duplicate_time_count`` and hands
    every sample to the snapping step. Shape and length are checked before
    any numeric cast; nothing is flattened with ``reshape(-1)``.
    """
    facts = _blank_time_facts()
    time_axis = np.asarray(timestamps)
    values = np.asarray(samples)
    if (
        values.ndim != 1
        or time_axis.ndim != 1
        or getattr(values.dtype, "names", None)
        or getattr(values.dtype, "kind", "") == "c"
    ):
        facts["skip_reason"] = "non-1d"
        facts["input_count"] = int(values.size) if values.ndim > 0 else None
        return None, facts
    if values.size == 0 or time_axis.size == 0:
        facts["skip_reason"] = "empty"
        facts["input_count"] = int(values.size)
        return None, facts
    facts["input_count"] = int(values.size)
    if time_axis.size != values.size:
        facts["skip_reason"] = "length-mismatch"
        return None, facts
    if not np.issubdtype(values.dtype, np.number):
        facts["skip_reason"] = "non-numeric"
        return None, facts

    # select(copy_master=False) lends each signal the same group clock.
    # Keep it read-only here. The public Time column gets its own storage.
    time_f = np.asarray(time_axis, dtype=np.float64)
    finite_time = np.isfinite(time_f)
    facts["nonfinite_time_removed"] = int(np.count_nonzero(~finite_time))
    if facts["nonfinite_time_removed"]:
        time_f = time_f[finite_time]
        values_f = np.asarray(values, dtype=np.float64)[finite_time]
    else:
        # The DataFrame adopts each prepared value column without copying.
        values_f = np.array(values, dtype=np.float64, copy=True)
        if not keep_duplicates and time_f.size == 1:
            # The public helper's single point bypasses keep_last below.
            time_f = time_f.copy()
    if time_f.size == 0:
        facts["skip_reason"] = "unusable-time"
        return None, facts
    facts["input_range"] = [float(np.min(time_f)), float(np.max(time_f))]
    if time_f.size > 1:
        steps = np.diff(time_f)
        facts["time_regression_count"] = int(np.count_nonzero(steps < 0))
        if facts["time_regression_count"]:
            facts["skip_reason"] = "time-regression"
            return None, facts
        keep_last = np.empty(time_f.size, dtype=bool)
        keep_last[-1] = True
        keep_last[:-1] = time_f[:-1] != time_f[1:]
        duplicates = int(time_f.size - np.count_nonzero(keep_last))
        facts["duplicate_time_count"] = duplicates
        if not keep_duplicates or np.count_nonzero(keep_last) < 2:
            # A series with a single distinct time cannot be snapped; it is a
            # single-sample channel either way and keeps the last value.
            facts["duplicate_time_removed"] = duplicates
            time_f = time_f[keep_last]
            values_f = values_f[keep_last]
    facts["prepared_count"] = int(time_f.size)
    facts["input_range"] = [float(time_f[0]), float(time_f[-1])]
    return (time_f, values_f), facts


def prepare_shared_time_series(timestamps, samples):
    """Return ``(time, values)`` or ``None`` for shared-axis import.

    See :func:`_prepare_mdf_time_series` for the rejection rules. Duplicate
    timestamps keep the last sample. A backward step is rejected rather than
    sorted.
    """
    prepared, _facts = _prepare_mdf_time_series(timestamps, samples)
    return prepared


def _is_mdf_time_master(channel, version):
    """True for the group's time master, which is the X axis rather than a signal.

    MDF 2/3 masters are the time channel. MDF 4 time masters are
    ``MASTER`` / ``VIRTUAL_MASTER`` with ``sync_type == TIME``. An angle or
    distance master stays a signal.
    """
    if channel is None:
        return False
    kind = getattr(channel, "channel_type", None)
    text = str(version or "")
    if text.startswith("2") or text.startswith("3"):
        return kind == 1
    if kind not in (2, 3):
        return False
    return getattr(channel, "sync_type", None) == 1


def _mdf_channel_block(mdf, group_idx, ch_idx):
    try:
        return mdf.groups[group_idx].channels[ch_idx]
    except (AttributeError, IndexError, TypeError):
        return None


def _skip_mdf_channel(skipped, name, reason):
    skipped.append({"name": str(name), "reason": reason})


def _read_mdf_signal(mdf, ch_name, group_idx, ch_idx):
    """Read one physical ``(group, index)`` channel.

    Only file and asammdf parse failures become ``unreadable``. A display-name
    retry is intentionally absent: the same name can point at a different
    physical channel. ``ValueError`` and ``RuntimeError`` propagate.
    """
    del ch_name
    from asammdf.blocks.utils import MdfException

    try:
        return mdf.get(group=group_idx, index=ch_idx)
    except (OSError, MdfException):
        return None


def _can_batch_mdf_group(mdf, group_idx):
    """Only select simple fixed records sharing one physical time master."""
    from asammdf.blocks import v4_constants as c
    from asammdf.blocks.utils import validate_blocks

    group = mdf.groups[group_idx]
    cg = group.channel_group
    master = mdf.masters_db.get(group_idx)
    width = int(cg.samples_byte_nr)
    if (master is None or cg.cycles_nr < 2 or not width or cg.invalidation_bytes_nr
            or not group.sorted
            or cg.flags & c.FLAG_CG_REMOTE_MASTER or group.uses_ld
            or any(group.channel_dependencies) or any(group.signal_data)):
        return False
    # Large blocks bypass _load_data. At 100 value channels the fragment
    # path also allocates parallel raw buffers outside the allowance below.
    if (len(group.channels) - 1 >= 100
            or any(block.block_type or block.block_limit is not None for block in group.data_blocks)
            or validate_blocks(group.data_blocks, width)):
        return False

    # _reserve_mdf4_records charges three record widths per cycle, per
    # group. Leave one for the fragment and bound both the fragment's
    # extracted arrays and the assembled Signals by one width each.
    # Count aliases/overlapping fields separately and the shared clock once.
    decoded = 0
    for index, channel in enumerate(group.channels):
        if index == master:
            if channel.channel_type != c.CHANNEL_TYPE_MASTER or channel.sync_type != c.SYNC_TYPE_TIME:
                return False
        elif channel.channel_type != c.CHANNEL_TYPE_VALUE:
            return False
        if (channel.data_type not in range(6) or not channel.standard_C_size
                or channel.bit_offset or channel.bit_count not in (8, 16, 32, 64)
                or channel.flags & (c.FLAG_CN_ALL_INVALID | c.FLAG_CN_INVALIDATION_PRESENT)):
            return False
        conversion = channel.conversion
        size = channel.bit_count // 8
        if conversion is not None:
            if conversion.conversion_type not in (c.CONVERSION_TYPE_NON, c.CONVERSION_TYPE_LIN):
                return False
            # select prefers conversion.unit, while get prefers channel.unit.
            if channel.unit and conversion.unit and channel.unit != conversion.unit:
                return False
            if conversion.conversion_type == c.CONVERSION_TYPE_LIN:
                size = 8
        decoded += 8 if index == master else size
    return decoded <= width


def _select_mdf_group(mdf, group_idx, indexes):
    """Verify actual fragment coverage before trusting preallocated arrays."""
    core = mdf._mdf
    group = mdf.groups[group_idx]
    cg = group.channel_group
    load = core._load_data
    previous = vars(core).get("_load_data")
    width = int(cg.samples_byte_nr)
    received = 0
    read_errors = []

    def checked_fragments(*args, **kwargs):
        nonlocal received
        try:
            for fragment in load(*args, **kwargs):
                count, remainder = divmod(len(fragment.data), width)
                if remainder or fragment.record_offset != received:
                    raise RuntimeError(f"MDF select returned invalid fragment for group {group_idx}")
                received += count
                yield fragment
        except Exception as exc:
            # asammdf 8.8.35 _yield_selected_signals treats even a failed
            # next() as EOF, leaving the tail of np.empty(cycles) unfilled.
            read_errors.append(exc)
            raise

    core._load_data = checked_fragments
    try:
        signals = mdf.select([(None, group_idx, i) for i in indexes],
                             copy_master=False, validate=True)
    finally:
        if previous is None:
            del core._load_data
        else:
            core._load_data = previous
        # An interrupted select can leave the last fragment's clock active
        # for the next get(), even when that get belongs to a different group.
        core._set_temporary_master(None)
        group.read_split_count = 0
        core._invalidation_cache.clear()
        if read_errors:
            raise read_errors.pop()

    if len(signals) != len(indexes) or any(
        (sig.group_index, sig.channel_index) != (group_idx, i)
        for i, sig in zip(indexes, signals)
    ):
        raise RuntimeError(f"MDF select returned unexpected channel positions for group {group_idx}")
    if received != cg.cycles_nr or any(
        len(sig.samples) != received or len(sig.timestamps) != received for sig in signals
    ):
        raise RuntimeError(f"MDF select returned incomplete records for group {group_idx}")
    return {(group_idx, i): sig for i, sig in zip(indexes, signals)}


def _format_name_list(names):
    unique = []
    for name in names:
        text = str(name)
        if text not in unique:
            unique.append(text)
    if not unique:
        return ""
    shown = "、".join(unique[:3])
    if len(unique) > 3:
        return f"{shown} 等 {len(unique)} 个通道"
    return shown


def _ranges_overlap(left, right):
    return not (left[1] < right[0] or right[1] < left[0])


def _alignment_channel(name, occurrence, facts, **extra):
    item = {
        "name": str(name),
        "physical_occurrence": [int(occurrence[0]), int(occurrence[1])],
        "input_count": facts.get("input_count"),
        "prepared_count": facts.get("prepared_count"),
        "nonfinite_time_removed": int(facts.get("nonfinite_time_removed") or 0),
        "duplicate_time_removed": int(facts.get("duplicate_time_removed") or 0),
        "time_regression_count": int(facts.get("time_regression_count") or 0),
        "input_range": facts.get("input_range"),
        "outside_reference_count": None,
        "endpoint_fill_count": None,
        "alignment": "skipped",
        "skip_reason": facts.get("skip_reason"),
    }
    item.update(extra)
    return item


def _mf4_alignment_warnings(items):
    """At most three file-level sentences. Full counts stay in ``items``."""
    warnings = []
    dup_names = [
        item["name"] for item in items if item["duplicate_time_removed"]
    ]
    dup_points = sum(item["duplicate_time_removed"] for item in items)
    nonfinite = sum(item["nonfinite_time_removed"] for item in items)
    prep = []
    if dup_points:
        prep.append(
            f"重复时间戳保留最后值（{_format_name_list(dup_names)}，合并 {dup_points} 点）"
        )
    if nonfinite:
        prep.append(f"移除了 {nonfinite} 个非有限时间点")
    if prep:
        warnings.append("时间整理：" + "；".join(prep))

    linear = [item["name"] for item in items if item["alignment"] == "linear"]
    lost = [
        item["name"]
        for item in items
        if item["outside_reference_count"]
    ]
    filled = [
        item["name"]
        for item in items
        if item["endpoint_fill_count"]
    ]
    cover = []
    if linear:
        cover.append(f"已按公共时间轴重采样（{_format_name_list(linear)}）")
    if lost:
        cover.append(f"{_format_name_list(lost)} 的部分时间范围未保留")
    if filled:
        cover.append(
            f"{_format_name_list(filled)} 使用了端点填充，填充部分不是原始测量"
        )
    if cover:
        warnings.append("；".join(cover))

    reason_text = {
        "time-regression": "因时间回退未导入",
        "single-sample": "因只有单点未并入",
        "no-time-overlap": "与公共轴没有重叠而未导入",
    }
    skip_bits = []
    for reason, text in reason_text.items():
        names = [
            item["name"]
            for item in items
            if item["alignment"] == "skipped" and item["skip_reason"] == reason
        ]
        if names:
            skip_bits.append(f"{_format_name_list(names)} {text}")
    if skip_bits:
        warnings.append("无法对齐：" + "；".join(skip_bits))
    return warnings[:3]


def _format_shift_ms(seconds):
    ms = float(seconds) * 1000.0
    if ms >= 10:
        return f"{ms:.0f} ms"
    if ms >= 0.1:
        return f"{ms:.1f} ms"
    return f"{ms:.2f} ms"


def _mf4_alignment_warnings_v2(items):
    """At most three file-level sentences for the value-preserving alignment.

    Graded by severity (spec §7): dropped points first (with whether extremes
    survived and how to get every raw point), then pure time offsets, then
    range loss / endpoint hold, then channels that could not be aligned.
    """
    warnings = []
    aligned = [item for item in items if item["alignment"] in ("identity", "snap")]
    snapped = [item for item in aligned if item["alignment"] == "snap"]
    max_shift = max(
        (float(item.get("max_shift_s") or 0.0) for item in snapped), default=0.0,
    )
    dropped = [item for item in snapped if item.get("collision_dropped")]
    lost = [item["name"] for item in aligned if item["outside_reference_count"]]
    if dropped:
        points = sum(int(item["collision_dropped"]) for item in dropped)
        extremes = all(item.get("extremes_kept", True) for item in dropped)
        extreme_text = "极值已保留" if extremes else "部分极值未能保留"
        warnings.append(
            f"{_format_name_list(item['name'] for item in dropped)} 与公共时间轴对齐时"
            f"合并了 {points} 个点（{extreme_text}，最大时间偏移 "
            f"{_format_shift_ms(max_shift)}）。需要全部原始点请开启「多采样率（仅 MF4）」"
        )
    elif snapped and not lost:
        if max_shift > 0:
            warnings.append(
                "已按公共时间轴对齐，原始值全部保留；最大时间偏移 "
                f"{_format_shift_ms(max_shift)}（需要精确时间请开启「多采样率（仅 MF4）」）"
            )
        else:
            warnings.append("已按公共时间轴对齐，原始值全部保留")

    filled = [item["name"] for item in items if item["endpoint_fill_count"]]
    nonfinite = sum(item["nonfinite_time_removed"] for item in items)
    cover = []
    if lost:
        cover.append(
            f"{_format_name_list(lost)} 有样本超出对齐容差。"
            "需要全部原始点请开启「多采样率（仅 MF4）」"
        )
    if filled:
        cover.append(
            f"{_format_name_list(filled)} 使用了端点填充，填充部分不是原始测量"
        )
    if nonfinite:
        cover.append(f"移除了 {nonfinite} 个非有限时间点")
    if cover:
        warnings.append("；".join(cover))

    reason_text = {
        "time-regression": "因时间回退未导入",
        "single-sample": "因只有单点未并入",
        "no-time-overlap": "与公共轴没有重叠而未导入",
        "no-sample-in-reference": "与公共轴没有可对齐的样本而未导入",
    }
    skip_bits = []
    for reason, text in reason_text.items():
        names = [
            item["name"]
            for item in items
            if item["alignment"] == "skipped" and item["skip_reason"] == reason
        ]
        if names:
            skip_bits.append(f"{_format_name_list(names)} {text}")
    if skip_bits:
        warnings.append("无法对齐：" + "；".join(skip_bits))
    return warnings[:3]


def _raise_unusable_mf4(skipped):
    logger.warning("MF4 import skipped every channel: %s", skipped)
    shown = skipped[:3]
    detail = "；".join(
        f"{entry['name']}（{entry['reason']}）" for entry in shown
    )
    extra = f" 等 {len(skipped)} 个通道" if len(skipped) > 3 else ""
    raise ValueError(f"没有可导入的数值通道：{detail}{extra}")


def _load_mf4_channels(mdf, channel_locations, *, budget):
    policy = MF4_SHARED_ALIGNMENT_POLICY
    if policy not in (MF4_ALIGNMENT_POLICY_V1, MF4_ALIGNMENT_POLICY_V2):
        raise ValueError(f"unknown MF4 shared-axis alignment policy: {policy!r}")
    v2 = policy == MF4_ALIGNMENT_POLICY_V2
    version = getattr(mdf, "version", "")
    signal_names = []
    for ch_name, occurrence in channel_locations.items():
        group_idx, ch_idx = occurrence
        block = _mdf_channel_block(mdf, group_idx, ch_idx)
        if _is_mdf_time_master(block, version):
            continue
        signal_names.append((str(ch_name), (int(group_idx), int(ch_idx))))
    public_names, renamed = assign_mf4_public_signal_names(signal_names)
    batches = defaultdict(list)
    selected = {}
    if str(version).startswith("4") and type(mdf).__module__.startswith("asammdf."):
        import asammdf
        from asammdf.blocks.utils import MdfException
        from .asammdf_compat import is_reviewed

        if type(mdf) is asammdf.MDF and is_reviewed(asammdf.__version__):
            for _name, (group_idx, ch_idx) in signal_names:
                batches[group_idx].append(ch_idx)
    skipped = []
    pending = []
    channel_metadata = {}
    for ch_name, occurrence in channel_locations.items():
        group_idx, ch_idx = occurrence
        block = _mdf_channel_block(mdf, group_idx, ch_idx)
        if _is_mdf_time_master(block, version):
            continue
        occurrence_key = (int(group_idx), int(ch_idx))
        ch_name = public_names[occurrence_key]
        source = getattr(block, "source", None) if block is not None else None
        channel_metadata[ch_name] = {
            "physical_occurrence": occurrence_key,
            "unit": None,
            "source_path": str(getattr(source, "path", "") or ""),
        }
        indexes = batches.pop(group_idx, ())
        if len(indexes) >= 2 and _can_batch_mdf_group(mdf, group_idx):
            try:
                selected.update(_select_mdf_group(mdf, group_idx, indexes))
            except (OSError, MdfException) as exc:
                logger.warning("MDF group %d batch read failed, reading individually: %s", group_idx, exc)
        sig = selected.pop(occurrence_key, None)
        if sig is None:
            sig = _read_mdf_signal(mdf, ch_name, group_idx, ch_idx)
        if sig is None:
            _skip_mdf_channel(skipped, ch_name, "unreadable")
            continue
        samples = np.asarray([] if sig.samples is None else sig.samples)
        if samples.ndim != 1 or getattr(samples.dtype, "names", None):
            if samples.size == 0 and samples.ndim <= 1 and not getattr(samples.dtype, "names", None):
                _skip_mdf_channel(skipped, ch_name, "empty")
            else:
                _skip_mdf_channel(skipped, ch_name, "non-1d")
            continue
        if samples.size == 0:
            _skip_mdf_channel(skipped, ch_name, "empty")
            continue
        if getattr(samples.dtype, "kind", "") == "c":
            _skip_mdf_channel(skipped, ch_name, "non-1d")
            continue
        if not np.issubdtype(samples.dtype, np.number):
            _skip_mdf_channel(skipped, ch_name, "non-numeric")
            continue
        prepared, facts = _prepare_mdf_time_series(
            sig.timestamps, samples, keep_duplicates=v2,
        )
        record = {
            "name": ch_name,
            "occurrence": (int(group_idx), int(ch_idx)),
            "prepared": prepared,
            "facts": facts,
            "unit": _resolve_channel_unit(mdf, sig, group_idx, ch_idx),
        }
        pending.append(record)
        if prepared is None:
            _skip_mdf_channel(skipped, ch_name, facts["skip_reason"] or "unusable-time")

    usable = [record for record in pending if record["prepared"] is not None]
    if not usable:
        _raise_unusable_mf4(skipped)

    multi = [record for record in usable if record["prepared"][0].size >= 2]
    singles = [record for record in usable if record["prepared"][0].size < 2]
    choice = None
    if not multi:
        anchor = float(singles[0]["prepared"][0][0])
        if any(float(record["prepared"][0][0]) != anchor for record in singles[1:]):
            logger.warning(
                "MF4 single-sample channels disagree in time: %s",
                [(record["name"], float(record["prepared"][0][0])) for record in singles],
            )
            raise ValueError("单点通道时间不一致，无法在当前共享时间轴下合并")
        reference = singles[0]
        ref_t = reference["prepared"][0]
        reference_reason = None
    elif v2:
        from .mdf_reader import reserve_shared_gap_output
        from .shared_axis_alignment import select_reference

        def reserve_gap_rows(candidate_rows):
            reserve_shared_gap_output(
                budget, candidate_rows, (record["prepared"][0].size for record in multi),
            )

        choice = select_reference(
            [record["prepared"] for record in multi], reserve_gap_rows=reserve_gap_rows,
        )
        reference = multi[choice.index]
        ref_t = choice.axis
        reference_reason = dict(choice.reason)
    else:
        reference = multi[0]
        for record in multi[1:]:
            if record["prepared"][0].size > reference["prepared"][0].size:
                reference = record
        ref_t = reference["prepared"][0]
        reference_reason = None

    ref_range = (float(ref_t[0]), float(ref_t[-1]))
    data = {MF4_PUBLIC_TIME_COLUMN: ref_t.copy()}
    loaded_units = {}
    alignment_items = []
    origin_channels = {}
    if v2:
        from .sample_origin import SampleOrigin
        from .shared_axis_alignment import snap_to_axis
    for record in pending:
        facts = record["facts"]
        # usable/multi/singles reference these same records. Release each
        # input once consumed instead of retaining it alongside its output.
        prepared = record.pop("prepared")
        if prepared is None:
            alignment_items.append(
                _alignment_channel(record["name"], record["occurrence"], facts)
            )
            continue
        channel_time, values = prepared
        if multi and record is not reference and values.size < 2:
            facts = dict(facts)
            facts["skip_reason"] = "single-sample"
            _skip_mdf_channel(skipped, record["name"], "single-sample")
            alignment_items.append(
                _alignment_channel(record["name"], record["occurrence"], facts)
            )
            continue
        channel_range = (float(channel_time[0]), float(channel_time[-1]))
        skip_reason = None
        if record is not reference and not _ranges_overlap(channel_range, ref_range):
            skip_reason = "no-time-overlap"
        elif v2:
            snapped = snap_to_axis(choice if choice is not None else ref_t, channel_time, values)
            if snapped.kind == "no-sample":
                skip_reason = "no-sample-in-reference"
        if skip_reason:
            facts = dict(facts)
            facts["skip_reason"] = skip_reason
            _skip_mdf_channel(skipped, record["name"], skip_reason)
            alignment_items.append(_alignment_channel(
                record["name"],
                record["occurrence"],
                facts,
                outside_reference_count=int(channel_time.size),
            ))
            continue
        v2_fields = {}
        if v2:
            counts = snapped.counts
            aligned = snapped.values
            how = snapped.kind
            outside = int(counts["outside_reference_count"])
            endpoint_fill = int(counts["endpoint_fill_count"])
            origin_channels[record["name"]] = SampleOrigin(
                axis_length=int(ref_t.size),
                slots=snapped.slots,
                offset_s=snapped.offset_s,
            )
            facts = dict(facts)
            facts["duplicate_time_removed"] = int(
                facts.get("duplicate_time_removed") or 0
            ) + int(counts["duplicate_collision_dropped"])
            v2_fields = {
                "duplicate_time_count": int(facts.get("duplicate_time_count") or 0),
                "snapped_count": int(counts["snapped_count"]),
                "moved_count": int(counts["moved_count"]),
                "collision_dropped": int(counts["collision_dropped"]),
                "max_shift_s": float(counts["max_shift_s"]),
                "p99_shift_s": float(counts["p99_shift_s"]),
                "extreme_guard_count": int(counts["extreme_guard_count"]),
                "extremes_kept": bool(counts["extremes_kept"]),
            }
        else:
            outside = int(np.count_nonzero(
                (channel_time < ref_range[0]) | (channel_time > ref_range[1])
            ))
            endpoint_fill = int(np.count_nonzero(
                (ref_t < channel_range[0]) | (ref_t > channel_range[1])
            ))
            same_clock = (
                channel_time.shape == ref_t.shape
                and np.array_equal(channel_time, ref_t)
            )
            if same_clock:
                aligned = values
                how = "identity"
            else:
                aligned = np.interp(ref_t, channel_time, values)
                how = "linear"
        data[record["name"]] = aligned
        loaded_units[record["name"]] = record["unit"]
        channel_metadata[record["name"]]["unit"] = record["unit"]
        alignment_items.append(_alignment_channel(
            record["name"],
            record["occurrence"],
            facts,
            outside_reference_count=outside,
            endpoint_fill_count=endpoint_fill,
            alignment=how,
            skip_reason=None,
            **v2_fields,
        ))

    if len(data) == 1:
        _raise_unusable_mf4(skipped)

    pd = _pandas()
    frame = pd.DataFrame(data, copy=False)
    alignment_meta = {
        "policy": policy,
        "reference_occurrence": [
            int(reference["occurrence"][0]),
            int(reference["occurrence"][1]),
        ],
        "output_range": [ref_range[0], ref_range[1]],
        "channels": alignment_items,
    }
    if v2:
        alignment_meta["reference_reason"] = reference_reason
    frame.attrs["source_metadata"] = {
        "source_kind": "mdf",
        "time_column": MF4_PUBLIC_TIME_COLUMN,
        "skipped_channels": skipped,
        "warnings": (
            _mf4_alignment_warnings_v2(alignment_items)
            if v2 else _mf4_alignment_warnings(alignment_items)
        ),
        "renamed_channels": renamed,
        "channel_metadata": channel_metadata,
        "mf4_alignment": alignment_meta,
    }
    if v2:
        # Arrays live here, never in ``source_metadata`` (diagnostics stay
        # plain; spec §5.1). Keys are final public column names. The table is
        # immutable and deepcopy-free, so pandas' attrs propagation is cheap.
        from .sample_origin import SampleOriginTable

        frame.attrs["sample_origin"] = SampleOriginTable(
            policy=policy,
            axis_length=int(ref_t.size),
            channels=origin_channels,
        )
    return frame, list(data.keys()), loaded_units


def unique_mdf_channel_locations(mdf):
    """Return display names mapped to unique MDF physical channel locations.

    asammdf exposes a source-path display name (``A_side.sig``) and the raw
    channel name (``sig``) for the same ``(group, index)`` occurrence. Collapse
    those aliases, but keep source-qualified names when the raw name is truly
    ambiguous across multiple physical channels.
    """
    loc_keys = {}
    loc_order = []
    for name, occurrences in mdf.channels_db.items():
        name = str(name)
        if not _valid_mdf_channel_name(name):
            continue
        for loc in occurrences:
            loc = tuple(loc)
            if loc not in loc_keys:
                loc_keys[loc] = []
                loc_order.append(loc)
            loc_keys[loc].append(name)

    base_locations = defaultdict(list)
    for loc in loc_order:
        base_name = _channel_name_at(mdf, loc, loc_keys[loc][0])
        base_locations[base_name].append(loc)

    channel_locations = {}
    for loc in loc_order:
        base_name = _channel_name_at(mdf, loc, loc_keys[loc][0])
        if len(base_locations[base_name]) == 1:
            display_name = base_name
        else:
            display_name = (
                _source_qualified_name_at(mdf, loc, base_name)
                or next(
                    (name for name in loc_keys[loc] if name != base_name),
                    base_name,
                )
            )
        if display_name in channel_locations:
            display_name = f"{display_name} [{loc[0]}:{loc[1]}]"
        channel_locations[display_name] = loc
    return channel_locations


def assign_mf4_public_signal_names(named_occurrences):
    """Return ``(public_by_occurrence, renamed_channels)`` for MF4 signals.

    Only a display name that is exactly :data:`MF4_PUBLIC_TIME_COLUMN` is
    renamed. Every original signal name and that axis name are reserved
    first; a taken ``Time [group:channel]`` gains a stable `` [n]`` suffix.
    Input order does not change the result, and the map does not depend on
    which samples later load. Time masters are not entries.
    """
    entries = []
    for name, occurrence in named_occurrences:
        group, channel = occurrence
        entries.append((str(name), (int(group), int(channel))))
    reserved = {name for name, _occurrence in entries}
    reserved.add(MF4_PUBLIC_TIME_COLUMN)
    public = {}
    renamed = []
    for name, occurrence in sorted(entries, key=lambda item: (item[1], item[0])):
        if name != MF4_PUBLIC_TIME_COLUMN:
            public[occurrence] = name
            continue
        candidate = f"Time [{occurrence[0]}:{occurrence[1]}]"
        if candidate in reserved or candidate in public.values():
            suffix = 2
            while True:
                suffixed = f"{candidate} [{suffix}]"
                if suffixed not in reserved and suffixed not in public.values():
                    candidate = suffixed
                    break
                suffix += 1
        public[occurrence] = candidate
        reserved.add(candidate)
        renamed.append({
            "original": name,
            "renamed": candidate,
            "physical_occurrence": [occurrence[0], occurrence[1]],
        })
    renamed.sort(key=lambda item: (
        item["physical_occurrence"][0],
        item["physical_occurrence"][1],
        item["renamed"],
    ))
    return public, renamed


def format_dropped_channels_notice(dropped):
    """Human-facing notice for channels dropped during load (non-FLOAT32 /
    all-NaN, recorded in ``source_metadata['dropped_channels']``).

    Returns ``""`` when nothing was dropped so the caller can gate the toast;
    otherwise a ``"N 个通道未导入：a、b"`` summary. Keeps the drop visible to
    the user instead of only living in metadata."""
    dropped = dropped or []
    if not dropped:
        return ""
    names = "、".join(str(d.get("name", "?")) for d in dropped)
    return f"{len(dropped)} 个通道未导入：{names}"


def _notice_names(entries):
    """Normalize str / ``{name: ...}`` load-skip entries into display names."""
    names = []
    for entry in entries or []:
        if isinstance(entry, Mapping):
            names.append(str(entry.get("name", "?")))
        else:
            names.append(str(entry))
    return names


def format_skipped_channels_notice(skipped):
    """Human-facing notice for WWT/TDMS ``skipped_channels`` (names or
    ``{name, reason}`` dicts). Empty → ``""`` so callers can gate the toast."""
    names = _notice_names(skipped)
    if not names:
        return ""
    return f"{len(names)} 个通道未导入：" + "、".join(names)


def format_skipped_vars_notice(skipped):
    """Human-facing notice for MAT ``skipped_vars``. Empty → ``""``."""
    names = _notice_names(skipped)
    if not names:
        return ""
    return f"{len(names)} 个变量未导入：" + "、".join(names)


def format_fs_estimated_notice(fs_estimated):
    """ZFD ``fs_estimated`` toast. Must contain 「估算」 when True; else ``""``."""
    if not fs_estimated:
        return ""
    return "⚠️ ZFD 时基无效，按 1 kHz 估算显示"


def format_renamed_channels_notice(renamed):
    """Summary for collision renames recorded in ``renamed_channels``.

    Exact product copy: ``N 个通道重名，已加序号区分``. Empty → ``""``."""
    renamed = renamed or []
    if not renamed:
        return ""
    return f"{len(renamed)} 个通道重名，已加序号区分"


def _resolve_channel_unit(mdf, sig, group_idx, ch_idx):
    """Return a channel unit, falling back to the MDF conversion block."""
    unit = str(getattr(sig, 'unit', '') or '')
    if unit:
        return unit
    try:
        channel = mdf.groups[group_idx].channels[ch_idx]
    except Exception:
        return ''
    conversion = getattr(channel, 'conversion', None)
    conv_unit = (
        str(getattr(conversion, 'unit', '') or '')
        if conversion is not None
        else ''
    )
    if conv_unit:
        return conv_unit
    return str(getattr(channel, 'unit', '') or '')


AUDIO_VIDEO_EXTS = {
    '.mp4', '.mov', '.mkv', '.m4v',
    '.mp3', '.m4a', '.aac', '.wav', '.flac',
}

# Demuxer named by each media suffix. Used only as a fallback when FFmpeg's
# content probe rejects a file: FFmpeg 8 (PyAV 19) misreads some strictly
# periodic PCM WAVs (e.g. a 1 kHz @ 48 kHz calibrator tone) as another format
# and av.open raises EOFError. Probing stays first so a mislabelled suffix is
# still decoded by what the bytes say.
AUDIO_VIDEO_DEMUXERS = {
    '.mp4': 'mov', '.mov': 'mov', '.m4v': 'mov', '.m4a': 'mov',
    '.mkv': 'matroska', '.mp3': 'mp3', '.aac': 'aac',
    '.wav': 'wav', '.flac': 'flac',
}

# Product default for decoded audio/video tracks. PCM containers do not
# carry a sound-pressure calibration; this is an explicit NVH convention
# so the channel tree shows a unit and Auto dB reference can resolve to
# 20 µPa via ``is_audio_source`` (see ``db_reference`` R2). It is not a
# claim that sample values are already in pascals.
AUDIO_DEFAULT_UNIT = 'Pa'

CSV_LIKE_EXTS = {'.asc', '.csv', '.fdc'}

# Sentinel matched by ProjectIOMixin when re-raising empty CAN-log reads.
# Keep loader raises and mixin ``in str(exc)`` checks on the same constant.
NO_CAN_FRAMES_MESSAGE = "CAN 日志没有可读的数据帧"
CAN_LOG_CHANGED_MESSAGE = "文件在打开过程中被修改，请重新打开"


class _TableBudgetBatch:
    """Coalesce temporary table reservations without loosening line admission."""

    def __init__(self, budget, *, text_label, row_label, width):
        self.budget = budget
        self.text_label = text_label
        self.row_label = row_label
        self.object_label = f"{row_label} objects and row identity"
        self.width = width
        self.text_bytes = self.rows = self.pending_bytes = 0

    def add_line(self, nbytes):
        # Same decoded character storage allowance as the per-line ledger.
        self.text_bytes += nbytes
        self.pending_bytes += nbytes * 4
        if self.text_bytes >= 1024 * 1024:
            self.flush()

    def add_row(self):
        self.rows += 1
        # Four float64 buffers, each with room for a generated time value,
        # plus 64 bytes per cell and original source-row reference.
        self.pending_bytes += (self.width + 1) * (4 * 8 + 64)
        if self.rows == 4096:
            self.flush()

    def flush(self):
        if self.text_bytes:
            self.budget.reserve(self.text_bytes * 4, label=self.text_label)
        if self.rows:
            cells = (self.width + 1) * self.rows
            self.budget.reserve_array((cells,), np.float64, copies=4, label=self.row_label)
            self.budget.reserve(cells * 64, label=self.object_label)
        self.text_bytes = self.rows = self.pending_bytes = 0


def _budgeted_table_lines(handle, batch):
    """Bound even a single physical line, including multiline CSV fields."""
    budget = batch.budget
    limit = budget.limits.max_memory_bytes
    while True:
        remaining = limit - budget.used_bytes - batch.pending_bytes
        line = handle.readline(max(1, remaining // 4 + 1))
        if not line:
            break
        nbytes = len(line)
        batch.add_line(nbytes)
        if nbytes * 4 > remaining:
            # A capped readline may return part of an oversized record. Reject
            # before handing that fragment to csv.reader or the ASCII validator.
            batch.flush()
        yield line


class _TableMemoryScan:
    """Count layout and record costs without retaining source rows or cells."""

    def __init__(self, budget, *, width):
        self.width = width
        self.text_chars = self.rows = self.record_chars = 0
        # CSV can retain every physical line of one quoted record. Bound the
        # aggregate, leaving room for decoded strings and field objects.
        self.record_limit = max(1, min(256 * 1024, budget.limits.max_memory_bytes // 64))

    def lines(self, handle):
        while True:
            available = self.record_limit - self.record_chars
            line = handle.readline(available + 1)
            if not line:
                return
            if len(line) > available:
                raise ValueError("表格的单条记录过长，无法完成有界内存估算")
            self.record_chars += len(line)
            self.text_chars += len(line)
            yield line

    def end_record(self):
        self.record_chars = 0

    def add_row(self):
        self.rows += 1

    def estimate(self, basis):
        from .import_transport import float_frame_transfer_bounds

        if self.rows == 0 or not self.width:
            return None
        columns = self.width + 1  # The final table can include generated time.
        cells = columns * self.rows
        frame_bytes = cells * 8
        bounds = float_frame_transfer_bounds(frame_bytes, columns, self.rows * 8)
        if bounds is None:
            return None
        disk, numeric, write, manifest = bounds
        ledger = self.text_chars * 4 + cells * (4 * 8 + 64)
        # pandas retains raw string objects during conversion and materializes
        # a numeric frame. The fixed-width tokenizer can also retain the text
        # records; include both plus temporary masks, indices and frame copies.
        parser_peak = self.text_chars * 12 + cells * 160 + self.rows * 160
        prepare = self.rows * 64
        return dict(version=1, basis=basis, ledger_bytes=ledger,
                    worker_bytes=max(ledger, parser_peak, write + 4 * manifest),
                    output_bytes=max(disk, numeric), receive_bytes=max(disk, numeric) + 4 * manifest + prepare,
                    prepare_bytes=prepare)


class DataLoader:
    @staticmethod
    def read_can_log_columns(fp, progress_callback=None, *, cancel_check=None):
        """Read one CAN log (BLF / CANoe ASC) into :class:`CanFrameColumns`.

        BLF goes through the numpy reader (spec 2026-12-10 D1). ASC keeps its
        text parser and writes straight into columns (D5, revised 2026-12-11)
        with 0-based channels, so the D4 cross-channel diagnostic covers ASC
        as well; its timestamp and truncated-record warnings travel in ``warnings``.
        """
        from .can_columns import read_blf_columns

        if Path(fp).suffix.lower() == ".asc":
            from .asc_can_format import read_asc_outcome

            columns = read_asc_outcome(
                fp, progress_callback=progress_callback, cancel_check=cancel_check,
            ).columns
        else:
            columns = read_blf_columns(
                fp, progress_callback=progress_callback, cancel_check=cancel_check,
            )
        if not len(columns):
            raise ValueError(NO_CAN_FRAMES_MESSAGE)
        return columns

    @staticmethod
    def scan_can_log(fp, probe_dbc_sets=None, progress_callback=None, cancel_check=None, *,
                     stats_only=False):
        """First stage of a CAN log open: read once, return a small summary.

        The frames stay in this process (the resident reader keeps them for
        :meth:`load_can_log`, see ``can_scan_cache``); the returned
        :class:`~mf4_analyzer.io.can_columns.CanLogSummary` carries the id
        histogram, the probe samples, diagnostics and the file fingerprint
        (spec 2026-12-10 D2).

        ``probe_dbc_sets`` (at most ``AUTO_PROBE_LIMIT`` DBC path lists) asks
        this same child to probe each set on the summary it just built, which
        saves the GUI a probe child per open (follow-up plan T4 (a)). The
        result is then ``{"summary": summary, "probes": [BlfDbcProbe, ...]}``
        in the order of the sets, each probe exactly what
        :meth:`probe_can_summary` returns for that summary and set. A set
        whose DBC cannot be read or is ambiguous for this log gets
        :func:`~mf4_analyzer.io.dbc_set.dbc_probe_failure`'s dict in its
        place instead of failing the scan (multi-DBC plan T2).
        """
        from . import can_scan_cache
        from .blf_format import _emit_progress
        from .can_columns import file_fingerprint, summarize_columns
        from .dbc_set import DbcInputError, dbc_probe_failure
        from .import_limits import get_import_budget

        sets = DataLoader._can_probe_sets(probe_dbc_sets)
        read_end = 950 if sets is None else 800
        fingerprint = file_fingerprint(fp)
        def report_read(current, total):
            _emit_progress(progress_callback, (read_end * current) // max(1, total), 1000)

        if stats_only:
            from .asc_can_format import scan_asc_statistics, sniff_canoe_asc

            if Path(fp).suffix.lower() != ".asc" or not sniff_canoe_asc(fp):
                raise ValueError("仅 CANoe ASC 可使用有界帧统计扫描。")
            summary = scan_asc_statistics(fp, fingerprint=fingerprint,
                                          progress_callback=report_read, cancel_check=cancel_check)
            if not summary.total_frames:
                raise ValueError(NO_CAN_FRAMES_MESSAGE)
        else:
            budget = get_import_budget()
            charged = budget.used_bytes
            columns = DataLoader.read_can_log_columns(
                fp, progress_callback=report_read, cancel_check=cancel_check,
            )
            charged = budget.used_bytes - charged
            if file_fingerprint(fp) != fingerprint:
                raise ValueError(CAN_LOG_CHANGED_MESSAGE)
            summary = summarize_columns(columns, fingerprint=fingerprint)
            can_scan_cache.offer(fp, columns, charged)
            del columns  # the probes need only the summary
        if sets is None:
            _emit_progress(progress_callback, 1000, 1000)
            return summary
        probes = []
        span = (990 - read_end) / max(1, len(sets))
        for index, paths in enumerate(sets):
            start = read_end + index * span

            def report(current, total, start=start):
                fraction = min(1.0, current / max(1, total))
                _emit_progress(progress_callback, int(start + span * fraction), 1000)

            try:
                probes.append(DataLoader.probe_can_summary(
                    summary, paths, progress_callback=report, cancel_check=cancel_check,
                ))
            except DbcInputError as exc:
                # One unreadable or ambiguous candidate must not cost the
                # scan or the other candidates (multi-DBC plan T2).
                probes.append(dbc_probe_failure(exc))
        _emit_progress(progress_callback, 1000, 1000)
        return {"summary": summary, "probes": probes}

    @staticmethod
    def _can_probe_sets(probe_dbc_sets):
        """Validate ``scan_can_log``'s candidate sets; ``None`` means no probes."""
        from ..blf_dbc_candidates import AUTO_PROBE_LIMIT

        if probe_dbc_sets is None:
            return None
        if not isinstance(probe_dbc_sets, (list, tuple)):
            raise TypeError("probe_dbc_sets must be a list of DBC path lists")
        if len(probe_dbc_sets) > AUTO_PROBE_LIMIT:
            raise ValueError(
                f"scan_can_log probes at most {AUTO_PROBE_LIMIT} DBC sets, "
                f"got {len(probe_dbc_sets)}")
        sets = []
        for paths in probe_dbc_sets:
            if (not isinstance(paths, (list, tuple)) or not paths
                    or not all(isinstance(path, (str, Path)) for path in paths)):
                raise TypeError("each probe DBC set must be a non-empty list of paths")
            sets.append([str(path) for path in paths])
        return sets

    @staticmethod
    def read_dbc_digests(fp, dbc_paths, cancel_check=None):
        """Resolve saved member alternatives without parsing a log or DBC."""
        from hashlib import sha256

        from .dbc_set import DbcInputError, read_dbc_file

        digests = {}
        for path in dbc_paths:
            if cancel_check is not None and cancel_check():
                break
            path = str(path)
            if path in digests:
                continue
            try:
                digests[path] = sha256(read_dbc_file(path)).hexdigest()
            except DbcInputError:
                # The caller shows all missing/unreadable alternatives together.
                digests[path] = None
        return digests

    @staticmethod
    def probe_can_summary(summary, dbc_paths=None, progress_callback=None, cancel_check=None,
                          excluded_keys=None, *, dbc_binding=None):
        """Probe a DBC set against a scan summary; never rereads the file.

        ``excluded_keys``: frame keys to treat as undefined (conflicting
        messages the user chose to skip).
        """
        from .blf_format import _probe_blf_dbc_summary
        from .can_columns import CanLogSummary

        if not isinstance(summary, CanLogSummary):
            raise TypeError("probe_can_summary needs the CanLogSummary from scan_can_log")
        if summary.total_frames <= 0:
            raise ValueError(NO_CAN_FRAMES_MESSAGE)
        return _probe_blf_dbc_summary(
            summary,
            list(dbc_paths or []),
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            excluded_keys=tuple(excluded_keys or ()),
            dbc_binding=dbc_binding,
        )

    @staticmethod
    def load_can_log(fp, dbc_paths=None, fingerprint=None, progress_callback=None,
                     cancel_check=None, excluded_keys=None, *, dbc_binding=None):
        """Second stage: read the log again and decode it (same result as :meth:`load_blf`).

        ``fingerprint`` is the one :meth:`scan_can_log` recorded; a file that
        changed since then is refused instead of decoded. In the resident
        reader the frames of the scan replace the second read.
        """
        from . import can_scan_cache
        from .can_columns import file_fingerprint

        if fingerprint is not None and tuple(fingerprint) != file_fingerprint(fp):
            raise ValueError(CAN_LOG_CHANGED_MESSAGE)
        return DataLoader._load_can_columns(
            fp, dbc_paths, progress_callback=progress_callback, cancel_check=cancel_check,
            fingerprint=fingerprint, excluded_keys=excluded_keys, dbc_binding=dbc_binding,
            scanned=can_scan_cache.take(fp),
        )

    @staticmethod
    def _load_can_columns(fp, dbc_paths, *, progress_callback, cancel_check, fingerprint=None,
                          excluded_keys=None, dbc_binding=None, scanned=None):
        """``scanned``: ``(columns, charged_bytes)`` of a read this one may skip."""
        from .blf_format import _decode_blf_columns, _emit_progress, _raw_blf_columns
        from .can_binding import resolve_can_binding
        from .can_columns import file_fingerprint
        from .import_limits import get_import_budget

        binding = resolve_can_binding(dbc_paths, excluded_keys, dbc_binding=dbc_binding)
        if scanned is not None:
            columns, charged = scanned
            scanned = None
            # What the read itself charged, its assembly transient included:
            # the same file is admitted or refused as if it were read again.
            get_import_budget().reserve(charged, label="CAN retained frames")
            read_end = 0
        else:
            read_end = 400
            columns = DataLoader.read_can_log_columns(
                fp,
                progress_callback=lambda current, total: _emit_progress(
                    progress_callback, (read_end * current) // max(1, total), 1000,
                ),
                cancel_check=cancel_check,
            )
        if fingerprint is not None and tuple(fingerprint) != file_fingerprint(fp):
            raise ValueError(CAN_LOG_CHANGED_MESSAGE)

        def map_decode(current, total):
            _emit_progress(progress_callback,
                           read_end + ((1000 - read_end) * current) // max(1, total), 1000)

        t0 = float(columns.times.min())
        if binding is not None:
            return _decode_blf_columns(
                columns, binding.paths, t0,
                progress_callback=map_decode, cancel_check=cancel_check,
                dbc_binding=binding,
            )
        return _raw_blf_columns(columns, t0, progress_callback=map_decode)

    @staticmethod
    def _tdms_file_type():
        try:
            from nptdms import TdmsFile
        except ImportError as exc:
            raise ImportError(
                "nptdms is not installed; install the application's TDMS dependency"
            ) from exc
        return TdmsFile

    @staticmethod
    def _tdms_admission(metadata, file_bytes, budget, *, charge):
        """Use the same declared counts for admission and a metadata-only estimate."""
        ledger = 0

        def book(size, label):
            nonlocal ledger
            if charge:
                budget.reserve(size, label=label)
            ledger += size

        largest = numeric_count = numeric_points = declared_count = 0
        scaling_scratch = 0
        has_strings = False
        book(file_bytes, "TDMS input buffers")
        for group in metadata.groups():
            for channel in group.channels():
                declared_count += 1
                budget.check_channels(declared_count, label="TDMS channels")
                count, dtype = len(channel), np.dtype(channel.dtype)
                if dtype.hasobject:
                    has_strings = True
                    book(count * 72, "TDMS string objects")
                else:
                    book(count * dtype.itemsize, "TDMS native/scaled channel")
                if count and dtype.kind in "iuf":
                    numeric_count += 1
                    numeric_points += count
                    largest = max(largest, count)
                    copies = 1 if dtype == np.dtype(np.float64) else 2
                    book(count * 8 * copies, "TDMS numeric conversion and waveform time")
                if not charge:
                    from nptdms.scaling import LinearScaling, MultiScaling, NoOpScaling

                    # nptdms may allocate intermediate vectors for scaling.
                    # Only single-input linear/no-op chains have this bound.
                    if channel.scaler_data_types:
                        return None
                    scaling = channel._scaling
                    if scaling is not None:
                        if (type(scaling) is not MultiScaling
                                or any(type(item) not in {LinearScaling, NoOpScaling}
                                       for item in scaling.scalings)):
                            return None
                        bytes_per_point = max(8, dtype.itemsize)
                        scaling_scratch = max(
                            scaling_scratch, 2 * count * bytes_per_point * len(scaling.scalings),
                        )
        if has_strings:
            book(file_bytes * 4, "TDMS decoded string storage")
        frame_bytes = largest * (numeric_count + 1) * 8
        book(2 * frame_bytes, "TDMS shared-grid output and DataFrame")
        book(largest * 16, "TDMS time/interpolation scratch")
        return ledger, largest, numeric_count, numeric_points, frame_bytes, scaling_scratch

    @staticmethod
    def estimate_tdms_memory(fp):
        """Bound the ordinary waveform route without materializing any sample."""
        import sys

        from .import_limits import get_import_budget
        from .import_transport import numeric_transfer_bounds

        file = Path(fp)
        if file.suffix.lower() != ".tdms":
            return None
        metadata = DataLoader._tdms_file_type().read_metadata(str(file))
        if metadata.file_status.incomplete_final_segment:
            return None
        layout = DataLoader._tdms_admission(metadata, file.stat().st_size, get_import_budget(),
                                            charge=False)
        if layout is None:
            return None
        ledger, largest, numeric_count, numeric_points, frame_bytes, scaling_scratch = layout
        if largest < 1 or largest > np.iinfo(np.int32).max:
            return None
        # Each interpolated channel stores measured slot IDs and time offsets.
        # Both may survive until transport, including alongside the dense frame.
        origin_bytes = 8 * numeric_points
        bounds = numeric_transfer_bounds(frame_bytes + origin_bytes, 1 + 3 * numeric_count,
                                         frame_bytes=frame_bytes)
        if bounds is None:
            return None
        disk, numeric, manifest = bounds
        output = max(disk, numeric)
        # FileData estimates Fs using float64 diffs, sorting and Python gap
        # indexes after receive; reserve this increment while the frame lives.
        prepare = 96 * largest
        worker = (ledger + origin_bytes + scaling_scratch + 64 * largest
                  + 2 * manifest + min(16 * 1024**2, largest * 8))
        receive = output + 8 * manifest + prepare
        if max(worker, receive, 2 * output) > sys.maxsize:
            return None
        return {"version": 1, "basis": "tdms", "ledger_bytes": ledger,
                "worker_bytes": worker, "output_bytes": output,
                "receive_bytes": receive, "prepare_bytes": prepare}

    @staticmethod
    def load_tdms(fp):
        """Load waveform-based NI TDMS data into the shared time-axis contract.

        TDMS permits each channel to carry its own waveform timing properties.
        This loader requires those properties instead of guessing a sample rate;
        the longest timed numeric signal becomes the reference axis and other
        timed signals are linearly resampled just as ``load_mf4`` does.
        """
        from .import_diagnostics import make_import_issue, set_import_diagnostics
        from .import_limits import get_import_budget

        TdmsFile = DataLoader._tdms_file_type()
        budget = get_import_budget()

        def waveform_time(properties, sample_count):
            try:
                increment = float(properties["wf_increment"])
            except (KeyError, TypeError, ValueError):
                return None
            if not np.isfinite(increment) or increment <= 0:
                return None
            try:
                offset = float(properties.get("wf_start_offset", 0.0))
            except (TypeError, ValueError):
                return None
            if not np.isfinite(offset):
                return None
            with np.errstate(over="ignore", invalid="ignore"):
                time = offset + increment * np.arange(sample_count, dtype=np.float64)
                rate = 1.0 / increment
            if (not np.isfinite(time).all() or not np.isfinite(rate)
                    or (time.size > 1 and not np.all(np.diff(time) > 0))):
                return None
            return time, rate

        DataLoader._tdms_admission(TdmsFile.read_metadata(str(fp)), Path(fp).stat().st_size,
                                   budget, charge=True)
        tdms = TdmsFile.read(str(fp))
        raw_channels = []
        skipped = []
        issues = []
        name_counts = defaultdict(int)
        declared_channels = 0
        for group_index, group in enumerate(tdms.groups()):
            group_name = str(group.name or "Group")
            for channel_index, channel in enumerate(group.channels()):
                declared_channels += 1
                values = np.asarray(channel[:])
                ch_label = str(channel.name or "Channel")
                display_skip = (
                    f"{group_name}.{ch_label}"
                    if group_name and group_name != "Group"
                    else ch_label
                )
                reason = ("non-1d" if values.ndim != 1 else "empty" if values.size == 0
                          else "non-numeric" if not np.issubdtype(values.dtype, np.number)
                          or values.dtype.kind == "c" else None)
                if reason is not None:
                    skipped.append({"name": display_skip, "reason": reason,
                                    "group_index": group_index, "channel_index": channel_index})
                    explanation = {"non-1d": "不是一维数值序列", "empty": "为空",
                                   "non-numeric": "不是实数数值序列"}[reason]
                    issues.append(make_import_issue(
                        "unsupported_channel", f"通道 {display_skip} {explanation}，已跳过",
                        severity="partial" if reason == "non-1d" else "warning", action="skipped",
                        group=group_name, channel=ch_label, group_index=group_index,
                        channel_index=channel_index, reason=reason,
                    ))
                    continue
                base_name = ch_label
                name_counts[base_name] += 1
                raw_channels.append({
                    "group": group_name,
                    "base_name": base_name,
                    "values": values.astype(np.float64, copy=False),
                    "timing": waveform_time(channel.properties, values.size),
                    "unit": str(channel.properties.get("unit_string", "") or ""),
                    "group_index": group_index, "channel_index": channel_index,
                })

        if not raw_channels:
            raise ValueError("TDMS file has no non-empty numeric channels")

        def skip_entry(entry, code, reason):
            label = f"{entry['group']}.{entry['base_name']}"
            skipped.append({"name": label, "reason": reason,
                            "group_index": entry["group_index"], "channel_index": entry["channel_index"]})
            issues.append(make_import_issue(
                code, f"通道 {label} {reason}，已跳过", severity="partial", action="skipped",
                group=entry["group"], channel=entry["base_name"],
                group_index=entry["group_index"], channel_index=entry["channel_index"],
            ))

        timed = []
        for entry in raw_channels:
            if entry["timing"] is None:
                skip_entry(entry, "invalid_channel_time", "缺少或具有无效时间信息")
            else:
                timed.append(entry)
        if not timed:
            raise ValueError(
                "TDMS numeric channels have no valid waveform timing metadata: "
                + ", ".join(entry["base_name"] for entry in raw_channels)
            )

        reference = max(timed, key=lambda entry: entry["values"].size)
        reference_time, reference_rate = reference["timing"]
        from .sample_origin import SampleOrigin, SampleOriginTable

        data = {"Time": reference_time}
        sample_origins = {}
        units = {}
        used_names = {"Time"}
        renamed = []
        for index, entry in enumerate(timed, 1):
            channel_time, _rate = entry["timing"]
            values = entry["values"]
            if reference_time.size > 1 and values.size == 1:
                skip_entry(entry, "single_sample", "仅有单点，不能扩展到共享时间轴")
                continue
            if channel_time[-1] < reference_time[0] or channel_time[0] > reference_time[-1]:
                skip_entry(entry, "no_time_overlap", "与参考时间轴无重叠")
                continue
            base_name = entry["base_name"]
            preferred = (
                base_name
                if name_counts[base_name] == 1
                else f"{entry['group']}.{base_name}"
            )
            display_name = preferred
            if display_name in used_names:
                display_name = f"{display_name} [{index}]"
                while display_name in used_names:
                    display_name += "_"
            if display_name != base_name:
                renamed.append({"original": base_name, "renamed": display_name})
            used_names.add(display_name)

            if np.array_equal(channel_time, reference_time):
                data[display_name] = values
            else:
                data[display_name] = np.interp(reference_time, channel_time, values)
                slots = reference_time.searchsorted(channel_time)
                slots = slots[slots < reference_time.size]
                matches = reference_time[slots] == channel_time[:slots.size]
                measured = slots[matches].astype(np.int32)
                sample_origins[display_name] = SampleOrigin(
                    reference_time.size, measured, np.zeros(measured.size, dtype=np.float32),
                )
                endpoint_fill = int(np.count_nonzero(
                    (reference_time < channel_time[0]) | (reference_time > channel_time[-1])
                ))
                outside = int(np.count_nonzero(
                    (channel_time < reference_time[0]) | (channel_time > reference_time[-1])
                ))
                issues.append(make_import_issue(
                    "resampled_channel",
                    f"通道 {display_name} 已对齐到共享时间轴（端点填充 {endpoint_fill} 点，范围外 {outside} 点）",
                    severity="partial" if outside else "warning", action="resampled",
                    group=entry["group"], channel=entry["base_name"],
                    group_index=entry["group_index"], channel_index=entry["channel_index"],
                    endpoint_fill_count=endpoint_fill, outside_reference_count=outside,
                ))
            nonfinite = int(np.count_nonzero(~np.isfinite(data[display_name])))
            if nonfinite:
                issues.append(make_import_issue(
                    "nonfinite_samples", f"通道 {display_name} 含 {nonfinite} 个无效样本，已保留缺口",
                    severity="partial", action="gap_preserved", group=entry["group"],
                    channel=entry["base_name"], group_index=entry["group_index"],
                    channel_index=entry["channel_index"], sample_count=nonfinite,
                ))
            units[display_name] = entry["unit"]

        smeta = {
            "source_kind": "tdms",
            "source_filename": Path(fp).name,
            "skipped_channels": skipped,
            "renamed_channels": renamed,
            "time_column": "Time",
            "verified_sample_rate": reference_rate,
        }
        set_import_diagnostics(smeta, issues, imported_channels=len(data) - 1,
                               declared_channels=declared_channels,
                               skipped_channels=declared_channels - (len(data) - 1),
                               sample_count=len(reference_time))
        pd = _pandas()
        frame = pd.DataFrame(data)
        if sample_origins:
            frame.attrs["sample_origin"] = SampleOriginTable("tdms_exact_alignment", reference_time.size, sample_origins)
        return frame, list(data.keys()), units, None, smeta

    @staticmethod
    def load_mf4(fp):
        """Load numeric MF4/MDF channels onto one shared ``Time`` column.

        The default policy places measurements onto a rate-selected
        reference axis and interpolates between the retained measurements.
        Ineligible channels are skipped and recorded. Diagnostics live on
        ``DataFrame.attrs['source_metadata']``, including ``time_column``
        (exact axis identity) and ``renamed_channels`` when a signal occupied
        that name. Time masters are the X axis and are not signal columns.
        """
        from .import_limits import get_import_budget
        from .mdf_reader import add_mf4_source_labels, open_mdf

        budget = get_import_budget()
        mdf = open_mdf(fp, ensure_mdf(), budget=budget)
        try:
            channel_locations = unique_mdf_channel_locations(mdf)
            if not channel_locations:
                raise ValueError("No channels")
            frame, channels, units = _load_mf4_channels(mdf, channel_locations, budget=budget)
            metadata = frame.attrs["source_metadata"]
            published = (
                (name, metadata["channel_metadata"][name])
                for name in channels if name != metadata["time_column"]
            )
            add_mf4_source_labels(mdf, fp, metadata, published)
            return frame, channels, units
        finally:
            mdf.close()

    @staticmethod
    def load_mf4_native(fp):
        """Read MF4 samples on their own clocks.

        This is the explicit native entry. It does not call :meth:`load_mf4`
        and it is not a fallback when native admission or parsing fails.
        The returned ``FileData`` holds a ``NativeSignalStore`` and has no
        shared time column.
        """
        from .mdf_reader import load_native_mdf
        from .source_adapters import canonical_source_path, stable_source_id

        canonical = canonical_source_path(fp)
        source_id = stable_source_id("mdf", canonical, "root")
        return load_native_mdf(fp, ensure_mdf(), source_id)

    @staticmethod
    def estimate_mf4_memory(fp, *, native=False):
        from .mdf_reader import estimate_mf4_memory

        return estimate_mf4_memory(fp, ensure_mdf(), native=native)

    @staticmethod
    def load_blf(fp, dbc_paths=None, progress_callback=None, *, excluded_keys=None,
                 dbc_binding=None, cancel_check=None):
        """Load a Vector CAN log (BLF / CANoe ASC) as a ChannelFrame.

        Returns ``(frame, channels, units)`` where ``frame`` is a
        :class:`~mf4_analyzer.io.channel_frame.ChannelFrame` (currently a
        lazy ZOH implementation). It is not a pandas ``DataFrame``. Use
        :meth:`load_blf_dataframe` to opt in to full-table materialization.

        With ``dbc_paths`` (one or more ``.dbc``), frames are decoded into named
        physical signals via cantools. Without a DBC, payload bytes are exposed
        per CAN id (``0x1F3.byte0`` …) so traffic is still viewable. Signal
        columns zero-order-hold onto one shared ``Time`` axis when read.

        A2L is deliberately not involved: plain CAN signals decode from a DBC,
        which is a separate, lighter database than the XCP-measurement A2L.
        """
        return DataLoader._load_can_columns(
            fp, dbc_paths, progress_callback=progress_callback, cancel_check=cancel_check,
            excluded_keys=excluded_keys, dbc_binding=dbc_binding,
        )

    @staticmethod
    def load_blf_dataframe(fp, dbc_paths=None, progress_callback=None, *, excluded_keys=None,
                           dbc_binding=None, cancel_check=None):
        """Load a CAN log and materialize every column into a pandas DataFrame.

        Prefer :meth:`load_blf` when only some channels will be read. This
        entry point exists for callers that need pandas row semantics and
        accept the ZOH expansion cost.
        """
        data, channels, units = DataLoader.load_blf(
            fp,
            dbc_paths=dbc_paths,
            progress_callback=progress_callback,
            excluded_keys=excluded_keys,
            dbc_binding=dbc_binding,
            cancel_check=cancel_check,
        )
        pd = _pandas()
        if hasattr(data, "to_pandas"):
            data = data.to_pandas()
        elif not isinstance(data, pd.DataFrame):
            raise TypeError(
                "load_blf_dataframe expected a ChannelFrame or pandas DataFrame, "
                f"got {type(data)!r}"
            )
        return data, channels, units

    @staticmethod
    def probe_blf_dbc(fp, dbc_paths=None, progress_callback=None, cancel_check=None, *,
                      excluded_keys=None, dbc_binding=None):
        """Return a lightweight compatibility probe for a BLF and DBC path list."""
        from .blf_format import _emit_progress

        def map_read(current, total):
            _emit_progress(
                progress_callback,
                (500 * current) // max(1, total),
                1000,
            )

        def map_probe(current, total):
            _emit_progress(
                progress_callback,
                500 + (500 * current) // max(1, total),
                1000,
            )

        summary = DataLoader.scan_can_log(
            fp, progress_callback=map_read, cancel_check=cancel_check,
        )
        return DataLoader.probe_can_summary(
            summary,
            dbc_paths,
            progress_callback=map_probe,
            cancel_check=cancel_check,
            excluded_keys=excluded_keys,
            dbc_binding=dbc_binding,
        )

    @staticmethod
    def load_audio_video(fp):
        from .import_limits import get_import_budget

        budget = get_import_budget()
        try:
            import av
        except ImportError as exc:
            from .source_adapters import optional_native_import_message

            raise ImportError(
                optional_native_import_message("av", adapter_key="media")
            ) from exc

        try:
            container = av.open(str(fp))
        except av.error.FFmpegError as probe_error:
            demuxer = AUDIO_VIDEO_DEMUXERS.get(Path(fp).suffix.lower())
            if demuxer is None:
                raise
            # One retry with the suffix's demuxer; if that also fails, the
            # probe's original error is the one the user sees.
            try:
                container = av.open(str(fp), format=demuxer)
            except av.error.FFmpegError:
                raise probe_error from None
        stream = None
        container_name = ''
        codec_name = ''
        fs = None
        chunks = None
        scratch_bytes = 0
        decoded_samples = 0

        def channel_count_from(*objects):
            for obj in objects:
                if obj is None:
                    continue
                channels = getattr(obj, 'channels', None)
                if isinstance(channels, int) and channels > 0:
                    return int(channels)
                try:
                    count = len(channels)
                except TypeError:
                    count = 0
                if count > 0:
                    return int(count)
            return 0

        def resampled_frames(result):
            if result is None:
                return ()
            if isinstance(result, (list, tuple)):
                return result
            return (result,)

        def append_frame(frame):
            nonlocal chunks, fs, scratch_bytes, decoded_samples
            sample_rate = getattr(frame, 'sample_rate', None)
            if fs is None and sample_rate:
                fs = float(sample_rate)
            if fs is None or not np.isfinite(fs) or fs <= 0:
                raise ValueError("无法确定音频采样率（文件未提供有效的采样率）")
            if sample_rate and float(sample_rate) != fs:
                raise ValueError("音频帧采样率发生变化，无法确定统一时间轴")
            frame_channels = channel_count_from(getattr(frame, 'layout', None))
            n_ch = len(chunks) if chunks is not None else frame_channels
            if n_ch <= 0 or (frame_channels and frame_channels != n_ch):
                raise ValueError("音频帧通道数与音轨声明不一致")
            samples = getattr(frame, 'samples', None)
            if not isinstance(samples, int) or samples < 0:
                raise ValueError("音频帧缺少有效的样本数声明")
            budget.check_channels(n_ch, label="Audio channels")
            # The requested fltp output is planar float32: chunks, concat and
            # pandas copies coexist. Admit before to_ndarray, not afterwards.
            budget.reserve_array((n_ch, samples), np.float32, copies=3,
                                 label="Audio decoded chunks, concat and frame")
            budget.reserve(256 + n_ch * 128, label="Audio chunk/view objects")
            needed_scratch = n_ch * samples * 4 * 2
            budget.reserve(max(0, needed_scratch - scratch_bytes),
                           label="Audio native frame/resampler scratch")
            scratch_bytes = max(scratch_bytes, needed_scratch)
            arr = np.asarray(frame.to_ndarray())
            if arr.ndim != 2 or arr.shape != (n_ch, samples):
                raise ValueError(
                    f"音频帧维度/通道/样本数不一致：声明 {(n_ch, samples)}，实际 {arr.shape}"
                )
            if arr.dtype != np.dtype(np.float32):
                raise ValueError("音频重采样输出不是声明的 float32 平面样本")
            if chunks is None:
                chunks = [[] for _ in range(n_ch)]
            for ci in range(n_ch):
                chunks[ci].append(arr[ci])
            decoded_samples += samples

        try:
            streams = list(container.streams.audio)
            if not streams:
                raise ValueError("文件不含音轨")
            stream = streams[0]
            codec_context = getattr(stream, 'codec_context', None)
            layout = getattr(stream, 'layout', None) or getattr(codec_context, 'layout', None)
            fs = getattr(stream, 'rate', None) or getattr(codec_context, 'rate', None)
            fs = float(fs) if fs else None
            container_name = str(getattr(getattr(container, 'format', None), 'name', '') or '')
            codec_name = str(getattr(codec_context, 'name', '') or '')
            expected_channels = channel_count_from(stream, codec_context, layout)
            if expected_channels > 0:
                budget.check_channels(expected_channels, label="Audio channels")
                chunks = [[] for _ in range(expected_channels)]

            resampler_kwargs = {'format': 'fltp'}
            if layout is not None:
                resampler_kwargs['layout'] = layout
            resampler = av.AudioResampler(**resampler_kwargs)

            for frame in container.decode(stream):
                # Decoding itself is native and supervised by the broker.
                # Once a frame exposes metadata, bound the next native
                # resampling allocation before invoking it as well.
                if fs is None and not getattr(frame, 'sample_rate', None):
                    raise ValueError("无法确定音频采样率（文件未提供有效的采样率）")
                input_channels = channel_count_from(getattr(frame, 'layout', None)) or expected_channels
                if expected_channels and input_channels != expected_channels:
                    raise ValueError("音频帧通道数与音轨声明不一致")
                input_samples = getattr(frame, 'samples', None)
                if not isinstance(input_samples, int) or input_samples < 0:
                    raise ValueError("音频帧缺少有效的样本数声明")
                budget.check_channels(input_channels, label="Audio input channels")
                itemsize = getattr(getattr(frame, 'format', None), 'bytes', 4)
                needed_scratch = input_channels * input_samples * (max(4, itemsize) + 4)
                budget.reserve(max(0, needed_scratch - scratch_bytes),
                               label="Audio native frame/resampler scratch")
                scratch_bytes = max(scratch_bytes, needed_scratch)
                for out_frame in resampled_frames(resampler.resample(frame)):
                    append_frame(out_frame)
            for out_frame in resampled_frames(resampler.resample(None)):
                append_frame(out_frame)
        finally:
            container.close()

        if chunks is None:
            chunks = []
        cols = [
            np.concatenate(parts).astype(np.float32, copy=False)
            if parts else np.zeros(0, dtype=np.float32)
            for parts in chunks
        ]
        if any(len(col) != decoded_samples for col in cols):
            raise ValueError("音频各通道样本数不一致，不能截短数据")
        n_ch = len(cols)

        if n_ch == 1:
            names = ['audio']
        elif n_ch == 2:
            names = ['L', 'R']
        else:
            names = [f'ch{i}' for i in range(n_ch)]

        pd = _pandas()
        data = pd.DataFrame({name: col for name, col in zip(names, cols)})
        units = {name: AUDIO_DEFAULT_UNIT for name in names}
        fs = float(fs or 0.0)
        if not np.isfinite(fs) or fs <= 0.0:
            # No usable sample rate from the container/codec/frames. Returning
            # fs=0 would make FileData build a time axis as arange(n)/0 -> inf
            # and silently corrupt every downstream analysis. Fail loudly so
            # _load_one surfaces it instead.
            raise ValueError("无法确定音频采样率（文件未提供有效的采样率）")
        source_metadata = {
            'source_kind': 'audio',
            'container': container_name,
            'codec': codec_name,
            'fs': fs,
            'channels': n_ch,
        }
        return data, names, units, fs, source_metadata

    @staticmethod
    def load_csv(fp, *, sampling_rate=None, _estimate_memory=False):
        import io
        from mf4_analyzer.io.csv_format import CsvLayout, _read_sniff_lines, sniff_csv_layout

        layout = sniff_csv_layout(fp)
        if layout is not None:
            return DataLoader._load_csv_with_layout(
                fp, layout, sampling_rate=sampling_rate,
                estimate_basis="csv" if _estimate_memory else None,
            )
        if _estimate_memory:
            return None

        pd = _pandas()
        prefix = _read_sniff_lines(Path(fp), 10)
        if prefix is None:
            raise ValueError("Cannot parse CSV")
        lines, enc = prefix
        df = None
        for sep in [',', ';', '\t']:
            try:
                df = pd.read_csv(io.StringIO("\n".join(lines)), sep=sep, nrows=10)
                if len(df.columns) > 1:
                    break
            except (UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError):
                continue
        if df is None:
            raise ValueError("Cannot parse CSV")
        layout = CsvLayout(0, None, 1, sep, enc, ".", None)
        return DataLoader._load_csv_with_layout(fp, layout, sampling_rate=sampling_rate)

    @staticmethod
    def load_ascii(fp, *, _estimate_memory=False):
        """Load a tabular ASCII file, retaining detector evidence."""
        from mf4_analyzer.io.asc_can_format import sniff_canoe_asc
        from .ascii_format import sniff_fixed_width_ascii, validate_fixed_width_record
        from .csv_format import sniff_csv_layout
        from .import_limits import get_import_budget

        budget = get_import_budget()

        if sniff_canoe_asc(fp):
            raise ValueError(
                "该 .asc 是 CANoe CAN 总线日志：请配 DBC 按 CAN 日志流程解码"
                "（主窗口打开或批处理导入均可）"
            )

        delimited = sniff_csv_layout(fp, require_time_header=True)
        if delimited is not None:
            if _estimate_memory:
                return DataLoader._load_csv_with_layout(fp, delimited, estimate_basis="table_ascii")
            data, channels, units = DataLoader._load_csv_with_layout(fp, delimited)
            metadata = dict(data.attrs.get("source_metadata") or {})
            metadata.update(source_kind="ascii", ascii_kind="delimited", ascii_confidence="high")
            metadata["import_diagnostics"]["source_kind"] = "ascii"
            data.attrs["source_metadata"] = metadata
            return data, channels, units, None, metadata

        layout = sniff_fixed_width_ascii(fp)
        if layout is None:
            raise ValueError("Cannot detect a supported ASCII table layout")

        channels, seen = [], set()
        for index, raw in enumerate(layout.headers, 1):
            base = raw or f"Column{index}"
            name, suffix = base, 2
            while name in seen:
                name = f"{base}_{suffix}"; suffix += 1
            seen.add(name); channels.append(name)
        units = {name: unit for name, unit in zip(channels, layout.units) if unit}
        budget.check_channels(len(channels), label="ASCII columns")
        batch = (_TableMemoryScan(budget, width=len(channels)) if _estimate_memory else
                 _TableBudgetBatch(budget, text_label="ASCII text", row_label="ASCII table", width=len(channels)))
        with open(fp, encoding=layout.encoding, newline="") as handle:
            lines = batch.lines(handle) if _estimate_memory else _budgeted_table_lines(handle, batch)
            for line_number, line in enumerate(lines):
                if _estimate_memory:
                    batch.end_record()
                if line_number >= layout.data_row:
                    batch.add_row()
                    conflict = validate_fixed_width_record(line, layout.colspecs)
                    if conflict:
                        raise ValueError(f"ASCII 第 {line_number + 1} 行{conflict}，请检查原文件列宽")
        if _estimate_memory:
            return batch.estimate("table_ascii")
        batch.flush()
        pd = _pandas()
        data = pd.read_fwf(fp, colspecs=list(layout.colspecs), skiprows=layout.data_row,
                           header=None, names=channels, encoding=layout.encoding, skip_blank_lines=False)
        from .tabular_data import prepare_numeric_table

        fs = 1.0 / layout.sample_interval if layout.sample_interval else None
        data, channels, units = prepare_numeric_table(
            data, source_kind="ascii", source_filename=Path(fp).name, units=units,
            source_rows=range(layout.data_row + 1, layout.data_row + 1 + len(data)),
            sampling_rate=fs, generate_time=False,
        )
        metadata = data.attrs["source_metadata"]
        metadata.update(ascii_kind="fixed_width", ascii_confidence=layout.confidence,
                        ascii_data_row=layout.data_row)
        # A real time column wins over the header's sampling hint; passing fs
        # would make FileData reconstruct it and discard a nonzero start time.
        if metadata.get("time_column") is not None:
            fs = None
        return data, channels, units, fs, metadata

    @staticmethod
    def _load_csv_with_layout(fp, layout, *, sampling_rate=None, estimate_basis=None):
        import csv as _csv
        from .ascii_format import has_time_column
        from .tabular_data import prepare_numeric_table
        from .import_limits import get_import_budget

        budget = get_import_budget()
        source_rows = None if estimate_basis else array("q")
        width = None
        unit_cells = []
        batch = (_TableMemoryScan(budget, width=0) if estimate_basis else
                 _TableBudgetBatch(budget, text_label="CSV text", row_label="CSV table", width=0))
        try:
            with open(fp, encoding=layout.encoding, newline="") as handle:
                lines = batch.lines(handle) if estimate_basis else _budgeted_table_lines(handle, batch)
                reader = _csv.reader(lines, delimiter=layout.sep, strict=True)
                while True:
                    first_line = reader.line_num
                    try:
                        row = next(reader)
                    except StopIteration:
                        break
                    if estimate_basis:
                        batch.end_record()
                    if first_line < layout.header_row:
                        continue
                    if first_line == layout.header_row:
                        width = len(row)
                        budget.check_channels(width, label="CSV columns")
                        batch.width = width
                        if estimate_basis and not has_time_column(row):
                            try:
                                rate = float(sampling_rate)
                            except (TypeError, ValueError):
                                return None
                            if not np.isfinite(rate) or rate <= 0:
                                return None
                        continue
                    if first_line == layout.units_row:
                        unit_cells = row
                        continue
                    if row and len(row) != width:
                        raise ValueError(f"Cannot parse CSV: 第 {first_line + 1} 行列数不一致，无法可靠导入")
                    batch.add_row()
                    if source_rows is not None:
                        source_rows.append(first_line + 1)
        except _csv.Error as exc:
            raise ValueError("Cannot parse CSV: 引号或记录结构无效") from exc

        if estimate_basis:
            return batch.estimate(estimate_basis)
        batch.flush()
        pd = _pandas()
        skiprows = list(range(layout.header_row))
        if layout.units_row is not None:
            skiprows.append(layout.units_row)
        try:
            df = pd.read_csv(
                fp,
                encoding=layout.encoding,
                sep=layout.sep,
                skiprows=skiprows,
                header=0,
                decimal=layout.decimal,
                skip_blank_lines=False,
            )
        except (UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
            raise ValueError("Cannot parse CSV") from exc

        units = {
            column: unit.strip()
            for column, unit in zip(df.columns, unit_cells)
            if unit.strip()
        }

        try:
            return prepare_numeric_table(
                df, source_kind="csv", source_filename=Path(fp).name, units=units,
                source_rows=source_rows, sampling_rate=sampling_rate, decimal=layout.decimal,
            )
        except ValueError as exc:
            raise ValueError(f"Cannot parse CSV: {exc}") from exc

    @staticmethod
    def _excel_engine(fp, budget):
        """The reader engine of a workbook, with its expansion admitted."""
        extension = Path(fp).suffix.lower()
        if extension == '.xlsx':
            if not HAS_OPENPYXL:
                raise ImportError("openpyxl is required to read .xlsx files")
            try:
                import openpyxl  # noqa: F401 - verify + freeze-scan declaration
            except ImportError as exc:
                raise ImportError("openpyxl is required to read .xlsx files") from exc
            except Exception as exc:
                raise ImportError(
                    f"openpyxl is present but failed to import: {exc}"
                ) from exc
            engine = 'openpyxl'
        elif extension == '.xls':
            if not HAS_XLRD:
                raise ImportError("xlrd is required to read legacy .xls files")
            try:
                import xlrd  # noqa: F401 - verify + freeze-scan declaration
            except ImportError as exc:
                raise ImportError("xlrd is required to read legacy .xls files") from exc
            except Exception as exc:
                raise ImportError(
                    f"xlrd is present but failed to import: {exc}"
                ) from exc
            engine = 'xlrd'
        else:
            raise ValueError(f"unsupported Excel extension: {extension or '<none>'}")
        if extension == '.xlsx':
            from zipfile import ZipFile

            with ZipFile(fp) as archive:
                # Central-directory sizes precede XML/shared-string decoding.
                # Allow decoded text and workbook objects, not compressed size
                # or a compression-ratio cutoff.
                expanded = sum(info.file_size for info in archive.infolist())
                budget.reserve(expanded * 4, label="Excel ZIP expanded content")
        else:
            budget.reserve(Path(fp).stat().st_size * 4, label="Excel workbook buffers")
        return engine

    @staticmethod
    def _reserve_excel_frame(df, budget):
        budget.check_channels(len(df.columns), label="Excel columns")
        budget.reserve(int(df.memory_usage(index=True, deep=True).sum()), label="Excel parsed cells")
        budget.reserve_array((len(df), len(df.columns) + 1), np.float64,
                             copies=3, label="Excel numeric table and scratch")
        budget.reserve(len(df) * 64, label="Excel source row identity")

    @staticmethod
    def load_excel(fp, *, sampling_rate=None):
        from .import_limits import get_import_budget

        budget = get_import_budget()
        engine = DataLoader._excel_engine(fp, budget)
        pd = _pandas()
        df = pd.read_excel(fp, engine=engine)
        DataLoader._reserve_excel_frame(df, budget)
        from .tabular_data import prepare_numeric_table

        name = Path(fp).name
        try:
            return prepare_numeric_table(df, source_kind="excel", source_filename=name,
                                         sampling_rate=sampling_rate)
        except ValueError:
            # The first row is not the table header, or a unit row follows it.
            from .table_layout import evident_excel_layout

            layout = evident_excel_layout(df)
            if layout is None:
                raise

        def cells(row):
            if row is None:
                return ()
            return list(df.columns) if row == 0 else df.iloc[row - 1].tolist()

        return DataLoader._prepare_laid_out(
            fp, df.iloc[layout.data_row - 1:], layout,
            cells(layout.header_row), cells(layout.units_row), source_kind="excel")

    @staticmethod
    def _prepare_laid_out(fp, frame, layout, names, unit_cells, *, source_kind):
        from .table_layout import apply_layout
        from .tabular_data import prepare_numeric_table

        frame, units, source_rows, time_name = apply_layout(
            frame, layout, names=names, unit_cells=unit_cells)
        return prepare_numeric_table(
            frame, source_kind=source_kind, source_filename=Path(fp).name, units=units,
            source_rows=source_rows, sampling_rate=layout.sampling_rate,
            decimal=layout.decimal, time_column=time_name)

    @staticmethod
    def preview_table(fp):
        """The start of a table file, for the layout dialog (``TableHead``)."""
        from .import_limits import get_import_budget
        from .table_layout import EXCEL_SUFFIXES, read_head

        if Path(fp).suffix.lower() in EXCEL_SUFFIXES:
            DataLoader._excel_engine(fp, get_import_budget())
        return read_head(fp)

    @staticmethod
    def load_table(fp, *, layout, sampling_rate=None):
        """Read a table by the rows and columns the user chose."""
        from .import_limits import get_import_budget
        from .table_layout import EXCEL_SUFFIXES, TableLayout, with_sampling_rate

        layout = with_sampling_rate(TableLayout.from_payload(layout), sampling_rate)
        budget = get_import_budget()
        suffix = Path(fp).suffix.lower()
        if suffix in EXCEL_SUFFIXES:
            engine = DataLoader._excel_engine(fp, budget)
            raw = _pandas().read_excel(
                fp, sheet_name=0 if layout.sheet is None else layout.sheet,
                header=None, engine=engine)
            DataLoader._reserve_excel_frame(raw, budget)
            if layout.data_row >= len(raw):
                raise ValueError("数据起始行超出文件范围")
            frame = raw.iloc[layout.data_row:]
            filled = np.flatnonzero(frame.notna().any(axis=1).to_numpy())
            frame = frame.iloc[:int(filled[-1]) + 1 if filled.size else 0]
            names, unit_cells = (
                () if row is None else raw.iloc[row].tolist()
                for row in (layout.header_row, layout.units_row))
            kind = "excel"
        else:
            frame, names, unit_cells = DataLoader._read_laid_out_text(fp, layout, budget)
            kind = "ascii" if suffix == ".asc" else "csv"
        data, channels, units = DataLoader._prepare_laid_out(
            fp, frame, layout, names, unit_cells, source_kind=kind)
        # Kept with the source so a project or a later change starts from it.
        data.attrs["source_metadata"]["table_layout"] = layout.to_payload()
        return data, channels, units

    @staticmethod
    def _read_laid_out_text(fp, layout, budget):
        """Sample rows of a text table plus the cells of its two label rows.

        Rows before the data are read as plain lines: a banner may hold an
        unbalanced quote or any number of separators.
        """
        import csv as _csv
        from .table_layout import split_line

        def skip_banner(lines):
            head = []
            for _ in range(layout.data_row):
                line = next(lines, None)
                if line is None:
                    raise ValueError("数据起始行超出文件范围")
                head.append(line)
            return head

        batch = _TableBudgetBatch(budget, text_label="CSV text", row_label="CSV table", width=0)
        width, count, last_filled = None, 0, 0
        try:
            with open(fp, encoding=layout.encoding, newline=None) as handle:
                lines = _budgeted_table_lines(handle, batch)
                head = skip_banner(lines)
                reader = (map(str.split, lines) if layout.separator == " "
                          else _csv.reader(lines, delimiter=layout.separator, strict=True))
                for row in reader:
                    count += 1
                    if any(cell.strip() for cell in row):
                        last_filled = count
                        if width is None:
                            width = batch.width = len(row)
                            budget.check_channels(width, label="CSV columns")
                        elif len(row) != width:
                            raise ValueError(
                                f"从数据起始行数第 {count} 行有 {len(row)} 列，前面是 {width} 列，无法可靠导入")
                    batch.add_row()
            batch.flush()
            if width is None:
                raise ValueError("数据起始行之后没有数据")
            pd = _pandas()
            with open(fp, encoding=layout.encoding, newline=None) as handle:
                skip_banner(handle)
                frame = pd.read_csv(
                    handle, header=None, sep=r"\s+" if layout.separator == " " else layout.separator,
                    decimal=layout.decimal, skip_blank_lines=False, nrows=last_filled)
        except UnicodeError as exc:
            raise ValueError(f"无法按 {layout.encoding} 编码读取文件") from exc
        except _csv.Error as exc:
            raise ValueError("引号或记录结构无效，无法可靠导入") from exc
        names, unit_cells = (
            () if row is None else split_line(head[row].rstrip("\n"), layout.separator)
            for row in (layout.header_row, layout.units_row))
        return frame, names, unit_cells

    @staticmethod
    def load_wwt(fp):
        """WinWert .wwt：返回与 load_hdf 同形状的 groups 列表。"""
        from .wwt_format import load_wwt_groups
        return load_wwt_groups(fp)

    @staticmethod
    def load_wwt_document(fp):
        """WinWert .wwt：正文分组 + 显示块/公式文档，只读一次文件。"""
        from .wwt_document import load_wwt_document as _load_wwt_document
        return _load_wwt_document(fp)

    @staticmethod
    def load_zfd(fp):
        """ZFGE2 .zfd（ZwickRoell/TestRunPRO）：返回与 load_hdf 同形状的 groups。"""
        from .zfd_format import load_zfd_groups
        return load_zfd_groups(fp)

    @staticmethod
    def load_mat(fp):
        """MATLAB .mat：返回与 load_hdf 同形状的 groups 列表。"""
        from .mat_format import load_mat_groups
        return load_mat_groups(fp)

    @staticmethod
    def load_hdf(fp, *, progress_callback=None, _supervised=False):
        from .head_hdf import (
            HEAD_VALUE_BYTES,
            build_time_axis,
            full_channel_name as head_full_channel_name,
            parse_head_hdf,
        )
        from .import_limits import (
            HEAD_HDF_ESTIMATE_BASIS, HeadHdfMemoryEstimate, get_import_budget,
        )

        budget = get_import_budget()

        def is_rotation(channel):
            return "speed of rotation" in channel.quantity.lower()

        def is_acceleration(channel):
            return "acceleration" in channel.quantity.lower()

        def admit_layout(channels, read_peak, values_bytes):
            by_factor = {}
            rpm_axes = {}
            for channel in channels:
                by_factor.setdefault(channel.factor, []).append(channel)
                if is_rotation(channel):
                    rpm_axes[channel.factor] = channel.n_samples * HEAD_VALUE_BYTES

            largest_samples = max((ch.n_samples for ch in channels), default=0)
            build_peak = values_bytes + largest_samples  # NaN/rotation boolean check
            retained_tables = 0
            retained_rpm_axis = 0
            columns = 0
            for factor, group in sorted(by_factor.items(), reverse=True):
                axis = group[0].n_samples * HEAD_VALUE_BYTES
                rpm_axis = 0
                if any(map(is_acceleration, group)):
                    rpm_axis = max((size for f, size in rpm_axes.items() if f != factor), default=0)
                derived = int(rpm_axis > 0)
                group_columns = len(group) + 1 + derived  # samples, time, interpolated RPM
                columns += group_columns
                retained_rpm_axis = max(retained_rpm_axis, rpm_axis)
                # np.interp may hold a slope per source interval until the
                # interpolation returns. The frame copy is allocated after it.
                build_peak = max(
                    build_peak,
                    values_bytes + retained_tables + axis * (1 + derived)
                    + retained_rpm_axis + max(rpm_axis, axis * group_columns),
                )
                retained_tables += axis * group_columns

            peak, phase = (read_peak, "head_hdf_read") if read_peak >= build_peak else (
                build_peak, "head_hdf_build")
            estimate = None
            if _supervised and columns:
                from .import_transport import float_frame_transfer_bounds
                bounds = float_frame_transfer_bounds(
                    retained_tables, columns, largest_samples * HEAD_VALUE_BYTES,
                )
                if bounds is not None:
                    disk, numeric, write, manifest = bounds
                    # FileData can run diff/median on one Time column at a time.
                    # Allow decoded metadata and its graph to coexist with sample buffers.
                    metadata = 8 * manifest
                    estimate = HeadHdfMemoryEstimate(
                        read_peak, build_peak, write + metadata, disk, numeric,
                        2 * largest_samples * HEAD_VALUE_BYTES + metadata,
                    )
                    peak, phase = estimate.admission_bytes, estimate.phase
            budget.reserve(
                peak, label="HEAD HDF validated layout", phase=phase,
                estimate_basis=HEAD_HDF_ESTIMATE_BASIS, head_hdf_memory=estimate,
                components=(("解交织峰值", read_peak, "bytes"),
                            ("建表峰值", build_peak, "bytes")),
            )
            if progress_callback is not None:
                progress_callback(phase="解交织 HEAD HDF")

        hf = parse_head_hdf(fp, _budget=budget, _admit_layout=admit_layout)
        if hf.n_scans == 0:
            raise ValueError("HEAD .hdf: 0 个 scan，没有可分析的数据")
        if progress_callback is not None:
            progress_callback(phase="构建 HEAD HDF 采样组")
        max_factor = max((f for _, f in hf.ch_order), default=1)
        # 时间轴只使用 head_hdf 已经校验的 dt。synchronised multiple 的
        # dt = delta × 槽数 / factor（槽数含被跳过的 UINT32）；simultaneous 且
        # 全部 factor=1 时 dt = delta，通道数不参与。不要在这里再写一套公式。
        per_scan = hf.slot_count

        # 标定 + 丢全 NaN；收集被丢通道名+原因（不静默丢弃）。带 1-based 文件内
        # 序号 idx：HEAD 的 name str 截断到 16 字符会让物理不同的通道塌成同名，
        # 序号是最后的消歧兜底（moniker / physical_channel_nbr 实测常为同值）。
        # 正常路径已不靠它——full_channel_name 从 `ext name str` 取回了全名。
        live = []
        dropped = []
        for idx, c in enumerate(hf.channels, 1):
            if c.samples is None:
                # samples=None means non-FLOAT32 impl_type (skipped in demux)
                reason = (f"non-FLOAT32: {c.impl_type}"
                          if c.impl_type and c.impl_type != "FLOAT32"
                          else "no samples (unknown)")
                dropped.append(
                    {"name": head_full_channel_name(c), "reason": reason}
                )
                continue
            # HEAD FLOAT32 样本本身已是物理工程值；calibration 是元数据，
            # 不可当作对原始样本的乘法增益（旧 bug 会把转角/转速/扭矩放大到
            # 荒唐量级，且 calibration=0 的通道被 ×0 抹零）。仅保留原始 samples，
            # calibration 仍存入 channel_metadata 供显示/参考。
            s = c.samples
            if s.size and np.isnan(s).all():
                dropped.append(
                    {"name": head_full_channel_name(c), "reason": "all-NaN"}
                )
                continue
            live.append((idx, c, s))

        # RPM 源（speed of rotation 且非全 0）
        rpm_channel = next((c for _i, c, s in live if is_rotation(c) and np.any(s != 0)), None)

        def axis_for(channel, length):
            if channel.dt is None or channel.n_samples != length:
                raise ValueError(
                    f"通道 {channel.definition_index} 的采样事实与样本数不一致"
                )
            return build_time_axis(hf.first_value, channel.dt, length)

        groups = []
        by_factor = {}
        rpm_time = None
        for idx, c, s in live:
            by_factor.setdefault(c.factor, []).append((idx, c, s))

        for factor, items in sorted(by_factor.items(), reverse=True):
            lengths = {sample.size for _idx, _channel, sample in items}
            if len(lengths) != 1:
                raise ValueError(
                    f"HEAD .hdf factor {factor} 组内样本数不一致，不能按最短长度裁剪"
                )
            length = items[0][2].size
            anchor = items[0][1]
            if any(channel.dt != anchor.dt or channel.t0 != anchor.t0
                   for _idx, channel, _sample in items):
                raise ValueError(
                    f"HEAD .hdf factor {factor} 组内时间轴不一致，不能按显示频率合并"
                )
            t = axis_for(anchor, length)
            data = {"Time": t}
            units = {}
            cmeta = {}
            renamed = []
            for idx, c, s in items:
                # 组内去重：`name str` 截断出的同名（如 4 个 Com_Motor_Torque）
                # 不能用同一 dict 键——否则后者覆盖前者、真实数据被全 0 通道盖掉。
                # full_channel_name 走 `ext name str`，已经把这类碰撞在源头解开；
                # 下面两级兜底留给真同名（同一信号采两路）和无 ext 行的老文件：
                # 先退回带来源标记的完整 ext 名（天然唯一），再退回文件内序号。
                preferred = head_full_channel_name(c)
                name = preferred
                if name in data:
                    qualified = (c.ext_name or "").strip()
                    if qualified and qualified not in data:
                        name = qualified
                    else:
                        name = f"{name} [{idx}]"
                        while name in data:
                            name = f"{name}_"
                    renamed.append({"original": preferred, "renamed": name})
                data[name] = s
                units[name] = c.unit
                cmeta[name] = {
                    "quantity": c.quantity, "unit": c.unit,
                    "calibration": c.calibration,
                    "db_reference": c.db_reference, "moniker": c.moniker,
                    # 原始 `name str`（16 字符截断值）留档：老工程文件按它存过
                    # 通道键，排查「通道对不上」时要能查回去。
                    "head_name_str": c.name, "ext_name": c.ext_name,
                    "physical_channel_nbr": c.physical_channel_nbr,
                    "raster_factor": c.factor, "impl_type": c.impl_type,
                    "equalization": c.equalization, "emphasis": c.emphasis,
                    "dt": c.dt, "fs": c.fs, "t0": c.t0, "n_samples": c.n_samples,
                    "sampling_rule": hf.sampling_rule,
                    "rule_version": hf.rule_version,
                }
            # 转速注入：仅注入到含 acceleration 的组、且本组不是转速所在组
            has_acc = any(is_acceleration(c) for _i, c, _s in items)
            if rpm_channel is not None and has_acc and factor != rpm_channel.factor:
                rpm = rpm_channel.samples
                if rpm_time is None:
                    rpm_time = axis_for(rpm_channel, rpm.size)
                data["SP (rpm-injected)"] = np.interp(t, rpm_time, rpm)
                units["SP (rpm-injected)"] = "deg/s"
                # 插值到加速度组的时间网格上，不是原始高采样率通道。
                cmeta["SP (rpm-injected)"] = {
                    "quantity": "speed of rotation",
                    "raster_factor": factor,
                    "injected": True,
                    "derived": True,
                    "sampling_role": "derived",
                }
            smeta = {
                "recording_date": hf.recording_date, "timezone": hf.timezone,
                "version": hf.version, "release": hf.release,
                "kind": hf.kind, "scan_mode": hf.scan_mode,
                "code_page": hf.code_page, "delta": hf.delta,
                "t0": hf.first_value,
                "n_scans": hf.n_scans, "max_factor": max_factor,
                "per_scan": per_scan, "slot_count": per_scan,
                "factor": factor, "dt": anchor.dt, "fs": anchor.fs,
                "n_samples": length,
                "sampling_rule": hf.sampling_rule,
                "rule_version": hf.rule_version,
                "source_filename": Path(fp).name,
                "dropped_channels": dropped,
                "renamed_channels": renamed,
            }
            if hf.warnings:
                smeta["warnings"] = list(hf.warnings)
            pd = _pandas()
            groups.append({
                "data": pd.DataFrame(data), "channels": list(data.keys()),
                "units": units, "channel_metadata": cmeta,
                "source_metadata": smeta, "label_suffix": f"{factor}x",
            })
            del t, data  # only the frame owns this group's output buffers now
        if not groups:
            raise ValueError("HEAD .hdf: no live channels after NaN drop")
        return groups
