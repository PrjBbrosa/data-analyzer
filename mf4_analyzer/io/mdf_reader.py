"""MDF metadata admission and fixed-record safety, shared by probe and load.

The import worker owns process isolation. Before expanding MDF4 arrays, check
the official asammdf stride methods and correct them in memory when needed.
Independently validate every array's layout before reopening for expansion.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import math
from pathlib import Path
import sys

from . import asammdf_compat
from .import_limits import ImportBudget, get_import_budget


class MdfSafetyError(ValueError):
    """A declared MDF layout cannot safely produce measurement values."""


def runtime_identity():
    """Actual loaded paths/hashes for source and frozen acceptance reports."""
    from asammdf.blocks import cutils, v4_blocks

    facts = asammdf_compat.preflight()
    for name, module in (("python", v4_blocks), ("native", cutils)):
        path = Path(module.__file__)
        facts[name + "_path"] = str(path)
        facts[name + "_sha256"] = (
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        )
    return facts


def _require_array_factors() -> asammdf_compat.ArrayFactorStatus:
    return asammdf_compat.ensure_array_factors()


def _validate_array_strides(block, method, expected, status, label, channel_name):
    detail = f"MDF incorrect array {label}: {channel_name}"
    try:
        if getattr(block, method)() == expected:
            return
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        if status != "unavailable":
            raise
        raise MdfSafetyError(f"{detail}; {asammdf_compat.array_api_warning()}") from exc
    if status == "unavailable":
        detail += f"; {asammdf_compat.array_api_warning()}"
    raise MdfSafetyError(detail)


def _integer(value, label, *, minimum=0):
    value = int(value)
    if not minimum <= value <= sys.maxsize:
        raise MdfSafetyError(f"MDF {label}: invalid size {value}")
    return value


def _array_extent(channel, dependencies, budget):
    from asammdf.blocks import v4_constants as c
    from asammdf.blocks.v4_blocks import ChannelArrayBlock

    arrays = [dep for dep in (dependencies or ()) if isinstance(dep, ChannelArrayBlock)]
    if not arrays:
        return 1, 0, 0, False
    # Nested templates and dynamic axes need a separate proven layout contract.
    if len(arrays) != 1 or channel.data_type == c.DATA_TYPE_BYTEARRAY:
        raise MdfSafetyError(f"MDF unsupported nested/structure array: {channel.name}")
    ca = arrays[0]
    if ca.storage != c.CA_STORAGE_TYPE_CN_TEMPLATE or ca.flags & c.FLAG_CA_DYNAMIC_AXIS:
        raise MdfSafetyError(f"MDF unsupported array storage/dynamic axis: {channel.name}")
    dims = _integer(ca.dims, "array dimensions", minimum=1)
    if dims > 32:
        raise MdfSafetyError("MDF unsupported array rank >32")
    shape = [_integer(ca[f"dim_size_{i}"], "array dimension", minimum=1) for i in range(dims)]
    count = math.prod(shape)
    budget.check_channels(count, label=f"MDF array {channel.name}",
                          phase="mdf_admission", estimate_basis="declared_count")
    base = _integer(ca.byte_offset_base, "array byte stride", minimum=1)
    width = (int(channel.bit_offset) + int(channel.bit_count) + 7) // 8
    if base < width:
        raise MdfSafetyError(f"MDF overlapping array elements: {channel.name}")
    factors = [base * math.prod(shape[:i] if ca.flags & c.FLAG_CA_INVERSE_LAYOUT
                                 else shape[i + 1:]) for i in range(dims)]
    status = _require_array_factors()
    _validate_array_strides(ca, "get_byte_offset_factors", factors, status, "strides", channel.name)
    invalid_base = _integer(ca.invalidation_bit_base, "array invalidation stride")
    invalid_factors = [invalid_base * (factor // base) for factor in factors]
    _validate_array_strides(ca, "get_bit_pos_inval_factors", invalid_factors, status,
                            "invalidation strides", channel.name)
    if channel.flags & c.FLAG_INVALIDATION_BIT_VALID:
        last_bit = int(channel.pos_invalidation_bit) + sum((d - 1) * f for d, f in zip(shape, invalid_factors))
    else:
        last_bit = 0
    return count, sum((d - 1) * f for d, f in zip(shape, factors)), last_bit, True


def _validate_channel(group, channel, extra_offset=0, last_invalid_bit=0):
    from asammdf.blocks import v4_constants as c

    # Virtual values are generated from the record number, not fixed bytes.
    if channel.channel_type in (c.CHANNEL_TYPE_VIRTUAL, c.CHANNEL_TYPE_VIRTUAL_MASTER):
        return
    offset = _integer(channel.byte_offset, "channel byte offset")
    bit = _integer(channel.bit_offset, "channel bit offset")
    width = _integer(channel.bit_count, "channel bit count")
    record_size = int(group.channel_group.samples_byte_nr)
    if bit > 7 or offset + extra_offset + (bit + width + 7) // 8 > record_size:
        raise MdfSafetyError(f"MDF channel outside record: {channel.name} (offset={offset}, bits={width}, record={record_size})")
    if channel.channel_type == c.CHANNEL_TYPE_VLSD and (width != 64 or bit):
        raise MdfSafetyError(f"MDF unsupported VLSD pointer: {channel.name}")
    if channel.flags & c.FLAG_INVALIDATION_BIT_VALID:
        pos = _integer(channel.pos_invalidation_bit, "invalidation bit")
        if max(pos, last_invalid_bit) >= group.channel_group.invalidation_bytes_nr * 8:
            raise MdfSafetyError(f"MDF invalidation bit outside record: {channel.name}")


def _validate_blocks(mdf, group):
    """Check metadata coverage; do not decode blocks just to probe their directory."""
    from asammdf.blocks import v4_constants as c

    cg = group.channel_group
    cycles = _integer(cg.cycles_nr, "cycle count")
    size = _integer(cg.samples_byte_nr, "record size")
    invalid = _integer(cg.invalidation_bytes_nr, "invalidation bytes")
    if not group.sorted:
        raise MdfSafetyError("MDF unsupported unsorted record storage")
    required = cycles * (size + (0 if group.uses_ld else invalid))
    covered = 0
    for block in group.data_blocks:
        original = _integer(block.original_size, "block expanded bytes")
        stored = _integer(block.compressed_size, "block stored bytes")
        address = _integer(block.address, "block address")
        if block.location == c.LOCATION_ORIGINAL_FILE and address + stored > mdf._mdf.file_limit:
            raise MdfSafetyError("MDF truncated data block")
        limit = original if block.block_limit is None else _integer(block.block_limit, "block limit")
        if limit > original:
            raise MdfSafetyError("MDF block limit exceeds expanded bytes")
        covered += limit
        inv = block.invalidation_block
        if inv is not None and not inv.all_valid:
            if inv.address + inv.compressed_size > mdf._mdf.file_limit:
                raise MdfSafetyError("MDF truncated invalidation block")
    if covered < required:
        raise MdfSafetyError(f"MDF incomplete record coverage: {covered} < {required}")
    return cycles, size + invalid


def _validate_mdf4(mdf, budget, *, expanded=False, payload=False):
    count = 0
    has_arrays = False
    for group in mdf.groups:
        cycles, record_size = _validate_blocks(mdf, group)
        count += len(group.channels)
        for channel, dependencies in zip(group.channels, group.channel_dependencies, strict=True):
            if expanded:
                _validate_channel(group, channel)
                continue
            elements, offset, last_bit, is_array = _array_extent(channel, dependencies, budget)
            _validate_channel(group, channel, offset, last_bit)
            if is_array:
                has_arrays = True
                count += elements
        budget.check_channels(count, label="MDF expanded channels",
                              phase="mdf_admission", estimate_basis="declared_count")
        if payload:
            # Raw record/decompression and transient decoded storage, before get().
            _reserve_mdf4_records(budget, cycles, record_size)
    if not expanded:
        budget.reserve(count * 2048, label="MDF channel metadata/array expansion",
                       phase="mdf_admission", estimate_basis="cumulative_admission")
    return has_arrays


def _reserve_mdf4_records(budget, cycles, record_size):
    budget.reserve_array((cycles, record_size), "u1", copies=3, label="MDF record buffers",
                         phase="mdf_admission", estimate_basis="cumulative_admission")


_MDF4_TEXT_DATA_TYPES = range(6, 10)  # latin-1, UTF-8, UTF-16 LE, UTF-16 BE


def _shared_numeric_channels(group):
    from asammdf.blocks import v4_constants as c

    for channel, dependencies in zip(group.channels, group.channel_dependencies, strict=True):
        if (channel.data_type in range(6) and not dependencies
                and not (channel.channel_type in (c.CHANNEL_TYPE_MASTER, c.CHANNEL_TYPE_VIRTUAL_MASTER)
                         and channel.sync_type == c.SYNC_TYPE_TIME)):
            yield channel


def _source_label_candidates(group):
    """Channels whose physical values are numeric, including text switches.

    A text channel with a text-to-value table decodes to numbers, so the
    shared-axis read publishes it although its raw type is a string.
    """
    from asammdf.blocks import v4_constants as c

    numeric = {id(channel) for channel in _shared_numeric_channels(group)}
    for channel in group.channels:
        if id(channel) in numeric or (
            channel.data_type in _MDF4_TEXT_DATA_TYPES and channel.conversion is not None
            and channel.conversion.conversion_type == c.CONVERSION_TYPE_TTAB
        ):
            yield channel


def add_mf4_source_labels(mdf, path, metadata, published):
    """Number physical source paths before mode-specific skips, without reading samples."""
    if Path(path).suffix.lower() != ".mf4" or not str(getattr(mdf, "version", "")).startswith("4"):
        return

    # Enumerate physical blocks once, never channels_db aliases or UI names.
    # Include single points even when the shared axis will omit them.
    numbers = {}
    for group in mdf.groups:
        if getattr(group, "channel_group", None) is not None and group.channel_group.cycles_nr:
            for channel in _source_label_candidates(group):
                source = getattr(channel.source, "path", "") or ""
                if source.strip():
                    numbers.setdefault(source, len(numbers) + 1)

    channels = {}
    used = set()
    for public, facts in published:
        group, index = facts["physical_occurrence"]
        channel = mdf.groups[group].channels[index]
        source = getattr(channel.source, "path", "") or ""
        # Publishing follows the decoded dtype, the candidates above follow the
        # block layout. A published recording with a path must always get a
        # number: the parent process rejects the whole import otherwise.
        if source.strip() and mdf.groups[group].channel_group.cycles_nr:
            numbers.setdefault(source, len(numbers) + 1)
        number = numbers.get(source, 0)
        channels[public] = [channel.name, number]
        if number:
            used.add(number)
    metadata["mf4_source_labels"] = {
        "paths": list(numbers), "channels": channels, "enabled": len(used) > 1,
    }


def _reserve_shared_output(mdf, budget):
    """Bound float conversion, aligned columns and DataFrame copies before get."""
    counts = [int(group.channel_group.cycles_nr) for group in mdf.groups
              for _ in _shared_numeric_channels(group)]
    maximum = max(counts, default=0)
    usable = sum(n > 1 if maximum > 1 else n > 0 for n in counts)
    budget.reserve_array((maximum, usable + 1), "f8", copies=3,
                         label="MDF shared-axis conversion/alignment/frame",
                         phase="mdf_shared_axis", estimate_basis="cumulative_admission")
    from . import loader as _loader

    if _loader.MF4_SHARED_ALIGNMENT_POLICY == _loader.MF4_ALIGNMENT_POLICY_V2:
        # Sample origin (spec 2026-12-04 §5.1): at most one int32 slot and one
        # float32 offset per raw sample, never more than the axis length per
        # channel. Charged after the table so an over-budget file still
        # fails on the table term first.
        points = sum(min(n, maximum) for n in counts if n > 1)
        budget.reserve_array((points, 2), "i4",
                             label="MDF shared-axis sample origin",
                             phase="mdf_shared_axis",
                             estimate_basis="cumulative_admission")
    return counts


def reserve_shared_gap_output(budget, candidate_rows, channel_sizes):
    sizes = tuple(channel_sizes)
    budget.reserve_array((candidate_rows, len(sizes) + 1), "f8", copies=3,
                         label="MDF shared-axis recording gap rows", phase="mdf_shared_axis",
                         estimate_basis="cumulative_admission")
    budget.reserve_array((sum(min(candidate_rows, n) for n in sizes), 2), "i4",
                         label="MDF shared-axis recording gap sample origin",
                         phase="mdf_shared_axis", estimate_basis="cumulative_admission")


def _bounded_attempt_channels(mdf, *, native):
    """Only advertise attempts for conversions with known temporary storage."""
    from asammdf.blocks import v4_constants as c

    for group in mdf.groups:
        for channel, dependency in zip(group.channels, group.channel_dependencies, strict=True):
            if channel.channel_type == c.CHANNEL_TYPE_VLSD:
                return False
            if _is_array_parent(dependency):
                continue
            nonnumeric = _nonnumeric(channel, mdf.version)
            # The native reader skips these before get(). The shared reader
            # may construct a Python object per value even if it then skips.
            if dependency or (nonnumeric and not native) or (
                    not nonnumeric and _raw_itemsize(channel, mdf.version) is None):
                return False
            plan = _conversion_plan(channel, mdf.version)
            master = channel.channel_type in (c.CHANNEL_TYPE_MASTER, c.CHANNEL_TYPE_VIRTUAL_MASTER)
            if plan == "identity" or (plan == "enum" and native and not master):
                continue
            if plan != "library" or channel.conversion.conversion_type != c.CONVERSION_TYPE_LIN:
                return False
    return True


def _shared_attempt_dimensions(mdf, ledger):
    """Return numeric frame, origin and scratch sizing from checked declarations."""
    from asammdf.blocks import v4_constants as c
    from .loader import MF4_ALIGNMENT_POLICY_V2, MF4_SHARED_ALIGNMENT_POLICY

    counts = [n for n in _reserve_shared_output(mdf, ledger) if n]
    if not counts:
        return None
    largest = max(counts)
    active = [n for n in counts if n > 1] if largest > 1 else counts
    rows = largest
    origin_bytes = 0
    axis_scratch = 0
    origin_arrays = 0
    if MF4_SHARED_ALIGNMENT_POLICY == MF4_ALIGNMENT_POLICY_V2:
        clocks = []
        for group_index, group in enumerate(mdf.groups):
            n = int(group.channel_group.cycles_nr)
            if n < 2:
                continue
            try:
                master_index = _master_index(mdf, group_index, group)
            except MdfSafetyError:
                master_index = None
            shared_master = (master_index is not None and
                             not group.channels[master_index].flags & c.FLAG_INVALIDATION_BIT_VALID)
            has_shared_clock = False
            for channel in _shared_numeric_channels(group):
                # Invalidation can give distinct subsets of the same raw
                # clock to the alignment reader. Count them separately for
                # the pre-deduplication charge on gap candidates.
                if shared_master and not channel.flags & c.FLAG_INVALIDATION_BIT_VALID:
                    has_shared_clock = True
                else:
                    clocks.append(n)
            if has_shared_clock:
                clocks.append(n)
        if clocks:
            rows = sum(clocks)
            if len(clocks) > 1:
                reserve_shared_gap_output(ledger, rows - min(clocks), active)
        if rows > (1 << 31) - 1:
            return None  # SampleOrigin slot indices are int32.
        origin_bytes = 8 * sum(min(rows, n) for n in active)
        origin_arrays = 2 * len(active)
        # Account for unique clock arrays, gap-edge searches and the NumPy
        # slice views of at most one candidate per timestamp in each clock.
        axis_scratch = rows * 40 + sum(clocks) * 160
        # At most one channel's placement temporaries and contest lists are
        # live at a time.
        axis_scratch += largest * 320
    # If every potential multi-point channel ends up with just one usable
    # timestamp, the final table can also contain the declared singleton
    # channels. Keep that upper bound even if the estimate has multiple rows.
    columns = len(counts) + 1
    frame_bytes = rows * columns * 8
    # Pending converted timestamps and values survive channel alignment.
    prepare_bytes = 16 * sum(counts) + 64 * largest + axis_scratch
    return frame_bytes, origin_bytes, columns + origin_arrays, prepare_bytes, rows


def estimate_mf4_memory(path, factory, *, native=False):
    """Bound a full read from metadata in the budgeted importer subprocess."""
    from .import_transport import native_axis_construction_bytes, numeric_transfer_bounds

    if Path(path).suffix.lower() != ".mf4" or not getattr(factory, "__module__", "").startswith("asammdf."):
        return None
    probe_budget = get_import_budget()
    mdf = factory(path, add_array_components=False, process_bus_logging=False)
    try:
        if not str(mdf.version).startswith("4"):
            return None
        arrays = _validate_mdf4(mdf, probe_budget)
        metadata_bytes = probe_budget.used_bytes
        records = [(int(group.channel_group.cycles_nr),
                    int(group.channel_group.samples_byte_nr) + int(group.channel_group.invalidation_bytes_nr))
                   for group in mdf.groups]
        if arrays:
            mdf.close()
            mdf = factory(path, add_array_components=True, process_bus_logging=False)
            _validate_mdf4(mdf, probe_budget, expanded=True)
        if not records or not _bounded_attempt_channels(mdf, native=native):
            return None

        # The estimate ledger sums future charges and allocates no payload.
        # Actual catalog work above uses the probe's small budget.
        ledger = ImportBudget(replace(probe_budget.limits, max_memory_bytes=sys.maxsize))
        ledger.reserve(metadata_bytes, label="MDF channel metadata/array expansion")
        for cycles, size in records:
            _reserve_mdf4_records(ledger, cycles, size)
        if native:
            payload = _reserve_native_output(mdf, ledger)
            if not payload:
                return None
            count = len(records) + 3 * sum(len(group.channels) for group in mdf.groups)
            frame_bytes = 0
            # Native segmentation can create one Python segment record per
            # timestamp in each axis. The receiver rebuilds that catalog.
            parent_prepare = native_axis_construction_bytes(cycles for cycles, _ in records)
            transform_bytes = 0  # Native FileData is already built on receipt.
            # A fragment accumulator can grow while the old allocation and
            # asammdf's decompression workspace are still alive. Account for
            # that overlap per group, in addition to the ordinary ledger.
            fragment_growth = 2 * max(cycles * size for cycles, size in records)
            worker_extra = parent_prepare + 128 * max(cycles for cycles, _ in records) + fragment_growth
        else:
            dimensions = _shared_attempt_dimensions(mdf, ledger)
            if dimensions is None:
                return None
            frame_bytes, origin, count, worker_extra, rows = dimensions
            payload = frame_bytes + origin
            # Time Series, validation, sampling estimate and resulting metadata.
            transform_bytes = rows * 48 + 4 * metadata_bytes
            parent_prepare = transform_bytes

        transfer = numeric_transfer_bounds(payload, count, frame_bytes=frame_bytes)
        if transfer is None:
            return None
        disk, numeric, manifest = transfer
        # The detached reader admits at most twice the numeric allowance.
        # JSON graph objects and the reader's catalog also coexist.
        graph = 16 * manifest + 4 * metadata_bytes
        output = max(disk, numeric)
        receive = 2 * numeric + graph + parent_prepare
        worker = ledger.used_bytes + worker_extra + graph + min(payload, 16 * 1024**2)
        if max(worker, 2 * output, receive) > sys.maxsize:
            return None
        return {"version": 1, "basis": "mf4_native" if native else "mf4_shared",
                "ledger_bytes": ledger.used_bytes, "worker_bytes": worker,
                "output_bytes": output, "receive_bytes": receive, "prepare_bytes": transform_bytes}
    finally:
        mdf.close()


def open_mdf(path, factory, *, metadata_only=False, budget=None):
    """Open with shared admission, retaining loader.MDF as the injection seam."""
    if not getattr(factory, "__module__", "").startswith("asammdf."):
        return factory(path)
    if budget is None:
        budget = get_import_budget()
    mdf = factory(path, add_array_components=False, process_bus_logging=False)
    try:
        if str(mdf.version).startswith("4"):
            arrays = _validate_mdf4(mdf, budget, payload=not metadata_only)
            if arrays:
                mdf.close()
                mdf = factory(path, add_array_components=True, process_bus_logging=False)
                _validate_mdf4(mdf, budget, expanded=True)
            if not metadata_only:
                _reserve_shared_output(mdf, budget)
        return mdf
    except BaseException:
        mdf.close()
        raise


def open_native_mdf(path, factory):
    """Open for native sampling. Does not reserve the shared-axis table."""
    if not getattr(factory, "__module__", "").startswith("asammdf."):
        return factory(path)
    budget = get_import_budget()
    mdf = factory(path, add_array_components=False, process_bus_logging=False)
    try:
        if str(mdf.version).startswith("4"):
            arrays = _validate_mdf4(mdf, budget, payload=True)
            if arrays:
                mdf.close()
                mdf = factory(path, add_array_components=True, process_bus_logging=False)
                _validate_mdf4(mdf, budget, expanded=True)
        elif str(mdf.version).startswith(("2", "3")):
            _validate_native_mdf23(mdf, budget)
        else:
            raise MdfSafetyError(f"MDF native unsupported version: {mdf.version}")
        _reserve_native_output(mdf, budget)
        return mdf
    except BaseException:
        mdf.close()
        raise


def _validate_native_mdf23(mdf, budget):
    """Admit old fixed scalar records before decoding; arrays stay unsupported."""
    count = 0
    for group in mdf.groups:
        cycles = _integer(group.channel_group.cycles_nr, "cycle count")
        size = _integer(group.channel_group.samples_byte_nr, "record size")
        if not group.sorted:
            raise MdfSafetyError("MDF native unsupported unsorted record storage")
        covered = 0
        for block in group.data_blocks:
            original = _integer(block.original_size, "block expanded bytes")
            limit = original if block.block_limit is None else _integer(block.block_limit, "block limit")
            if limit > original:
                raise MdfSafetyError("MDF block limit exceeds expanded bytes")
            covered += limit
        if covered < cycles * size:
            raise MdfSafetyError("MDF incomplete record coverage")
        for channel in group.channels:
            bit = _integer(channel.start_offset, "channel bit offset")
            extra = _integer(getattr(channel, "additional_byte_offset", 0), "additional byte offset")
            width = _integer(channel.bit_count, "channel bit count")
            if extra * 8 + bit + width > size * 8:
                raise MdfSafetyError(f"MDF channel outside record: {channel.name}")
        count += len(group.channels)
        budget.check_channels(count, label="MDF native channels", phase="mdf_admission")
        budget.reserve_array((cycles, size), "u1", copies=3, label="MDF record buffers",
                             phase="mdf_admission", estimate_basis="declared_layout")
    budget.reserve(count * 2048, label="MDF channel metadata", phase="mdf_admission")


def _numeric_types(version):
    if str(version).startswith(("2", "3")):
        from asammdf.blocks import v2_v3_constants as c
        return ({c.DATA_TYPE_UNSIGNED, c.DATA_TYPE_SIGNED, c.DATA_TYPE_UNSIGNED_INTEL,
                 c.DATA_TYPE_SIGNED_INTEL, c.DATA_TYPE_UNSIGNED_MOTOROLA, c.DATA_TYPE_SIGNED_MOTOROLA},
                {c.DATA_TYPE_FLOAT, c.DATA_TYPE_DOUBLE, c.DATA_TYPE_FLOAT_INTEL,
                 c.DATA_TYPE_DOUBLE_INTEL, c.DATA_TYPE_FLOAT_MOTOROLA, c.DATA_TYPE_DOUBLE_MOTOROLA})
    from asammdf.blocks import v4_constants as c
    return ({c.DATA_TYPE_UNSIGNED_INTEL, c.DATA_TYPE_UNSIGNED_MOTOROLA,
             c.DATA_TYPE_SIGNED_INTEL, c.DATA_TYPE_SIGNED_MOTOROLA},
            {c.DATA_TYPE_REAL_INTEL, c.DATA_TYPE_REAL_MOTOROLA})


def _nonnumeric(channel, version):
    if str(version).startswith(("2", "3")):
        from asammdf.blocks import v2_v3_constants as c
        return channel.data_type in {c.DATA_TYPE_STRING, c.DATA_TYPE_BYTEARRAY}
    return 6 <= int(getattr(channel, "data_type", -1)) <= 16


def _raw_itemsize(channel, version="4.10"):
    """Byte width of one raw sample. Unknown layouts return None, never zero."""
    data_type = getattr(channel, "data_type", None)
    bit_count = getattr(channel, "bit_count", None)
    if data_type is None or bit_count is None:
        return None
    data_type = int(data_type)
    bits = int(bit_count)
    if bits <= 0 or bits > 64:
        return None
    integers, reals = _numeric_types(version)
    if data_type in reals:
        if bits <= 32:
            return 4
        return 8
    if data_type in integers:
        nbytes = (bits + 7) // 8
        if nbytes <= 1:
            return 1
        if nbytes <= 2:
            return 2
        if nbytes <= 4:
            return 4
        return 8
    return None


def _is_array_parent(dependency):
    if not dependency or not isinstance(dependency, (tuple, list)):
        return False
    from asammdf.blocks.v4_blocks import ChannelArrayBlock

    return any(isinstance(item, ChannelArrayBlock) for item in dependency)


def _conversion_plan(channel, version="4.10"):
    """Return identity, library, enum, or unknown. Unknown is not a zero-byte plan."""
    if str(version).startswith(("2", "3")):
        from asammdf.blocks import v2_v3_constants as c
        conversion = getattr(channel, "conversion", None)
        if conversion is None:
            return "identity"
        kind = getattr(conversion, "conversion_type", None)
        if kind == c.CONVERSION_TYPE_NONE:
            return "identity"
        if kind in {c.CONVERSION_TYPE_TABX, c.CONVERSION_TYPE_RTABX}:
            return "enum"
        if kind == c.CONVERSION_TYPE_LINEAR:
            a, b = getattr(conversion, "a", None), getattr(conversion, "b", None)
            if a is None or b is None:
                return "unknown"
            return "identity" if float(a) == 1 and float(b) == 0 else "library"
        if kind in {c.CONVERSION_TYPE_TABI, c.CONVERSION_TYPE_TAB, c.CONVERSION_TYPE_POLY,
                    c.CONVERSION_TYPE_EXPO, c.CONVERSION_TYPE_LOGH, c.CONVERSION_TYPE_RAT,
                    c.CONVERSION_TYPE_FORMULA}:
            return "library"
        return "unknown"
    from asammdf.blocks import v4_constants as c

    conversion = getattr(channel, "conversion", None)
    if conversion is None:
        return "identity"
    kind = getattr(conversion, "conversion_type", None)
    if kind is None:
        return "unknown"
    kind = int(kind)
    if kind in (c.CONVERSION_TYPE_TABX, c.CONVERSION_TYPE_RTABX, c.CONVERSION_TYPE_TTAB,
                c.CONVERSION_TYPE_BITFIELD, c.CONVERSION_TYPE_TRANS):
        return "enum"
    if kind == c.CONVERSION_TYPE_NON:
        return "identity"
    if kind == c.CONVERSION_TYPE_LIN:
        a = getattr(conversion, "a", None)
        b = getattr(conversion, "b", None)
        if a is None or b is None:
            return "unknown"
        if float(a) == 1.0 and float(b) == 0.0:
            return "identity"
        return "library"
    if kind in (c.CONVERSION_TYPE_RAT, c.CONVERSION_TYPE_ALG, c.CONVERSION_TYPE_TABI,
                c.CONVERSION_TYPE_TAB, c.CONVERSION_TYPE_RTAB):
        return "library"
    return "unknown"


def _invalidation_bytes(channel, cycles, version="4.10"):
    if str(version).startswith(("2", "3")):
        # MDF 2/3 fixed records have no MDF4 invalidation field.
        return 0
    flags = getattr(channel, "flags", None)
    if flags is None:
        return None
    if int(flags) & 2:
        return int(cycles)
    return 0


def _reserve_native_output(mdf, budget):
    """Charge native arrays before they are allocated.

    Record buffers stay on the existing copies=3 admission. This function adds
    time, raw, extra physical, validity, and one write copy of those arrays.
    A component whose size cannot be proven raises MdfSafetyError instead of
    being booked as zero. The shared-axis formula is not used here.
    """
    time_bytes = 0
    raw_bytes = 0
    physical_bytes = 0
    validity_bytes = 0
    handoff_bytes = 0
    version = str(getattr(mdf, "version", ""))
    for group_index, group in enumerate(mdf.groups):
        cycles = _integer(group.channel_group.cycles_nr, "cycle count")
        master_index = _master_index(mdf, group_index, group)
        master = group.channels[master_index]
        master_size = _raw_itemsize(master, version)
        if master_size is None:
            raise MdfSafetyError(f"MDF native time size is unknown: {getattr(master, 'name', master_index)}")
        described = _axis_description(master, version)
        if described[0] == "time":
            # Converted timestamps are float64 when the clock itself is scaled.
            if _conversion_plan(master, version) == "library" or master_size < 8:
                master_size = 8
        time_bytes += cycles * master_size
        dependencies = getattr(group, "channel_dependencies", None) or ()
        if len(dependencies) not in (0, len(group.channels)):
            raise MdfSafetyError("MDF native channel dependencies do not match the group")
        for channel_index, channel in enumerate(group.channels):
            if channel_index == master_index:
                continue
            dependency = dependencies[channel_index] if dependencies else None
            if _is_array_parent(dependency):
                # The parent record is already inside the record-buffer admission.
                # Elements are copied out; the parent ndarray is not kept.
                continue
            if dependency:
                raise MdfSafetyError(
                    f"MDF native unsupported channel dependency: {getattr(channel, 'name', channel_index)}"
                )
            plan = _conversion_plan(channel, version)
            if plan == "unknown":
                raise MdfSafetyError(
                    f"MDF native conversion size is unknown: {getattr(channel, 'name', channel_index)}"
                )
            itemsize = _raw_itemsize(channel, version)
            if itemsize is None:
                if _nonnumeric(channel, version):
                    continue
                raise MdfSafetyError(
                    f"MDF native raw size is unknown: {getattr(channel, 'name', channel_index)}"
                )
            if _nonnumeric(channel, version):
                continue
            raw_bytes += cycles * itemsize
            if plan == "library":
                physical_bytes += cycles * 8
            invalid = _invalidation_bytes(channel, cycles, version)
            if invalid is None:
                raise MdfSafetyError(
                    f"MDF native validity size is unknown: {getattr(channel, 'name', channel_index)}"
                )
            validity_bytes += invalid
    payload = time_bytes + raw_bytes + physical_bytes + validity_bytes
    # Parent/child handoff peak for expanded elements is the record fragment
    # (already reserved at copies=3) plus the element copies above. An extra
    # parent buffer is not allocated. Unknown sizes never arrive here as zero
    # substitutes; they raised above.
    del handoff_bytes
    if time_bytes:
        budget.reserve(time_bytes, label="MDF native time", phase="mdf_native",
                       estimate_basis="declared_layout")
    if raw_bytes:
        budget.reserve(raw_bytes, label="MDF native raw", phase="mdf_native",
                       estimate_basis="declared_layout")
    if physical_bytes:
        budget.reserve(physical_bytes, label="MDF native physical", phase="mdf_native",
                       estimate_basis="conversion_output")
    if validity_bytes:
        budget.reserve(validity_bytes, label="MDF native validity", phase="mdf_native",
                       estimate_basis="declared_layout")
    if payload:
        budget.reserve(payload, label="MDF native write temp", phase="mdf_native",
                       estimate_basis="transport_copy")
    return payload


def _master_index(mdf, group_index, group):
    from asammdf.blocks import v4_constants as c

    db = getattr(mdf, "masters_db", None)
    if isinstance(db, dict) and group_index in db and db[group_index] is not None:
        return int(db[group_index])
    version = str(getattr(mdf, "version", ""))
    found = []
    for index, channel in enumerate(group.channels):
        kind = int(getattr(channel, "channel_type", -1))
        if version.startswith("2") or version.startswith("3"):
            if kind == 1:
                found.append(index)
        elif kind in (c.CHANNEL_TYPE_MASTER, c.CHANNEL_TYPE_VIRTUAL_MASTER):
            found.append(index)
    if len(found) == 1:
        return found[0]
    raise MdfSafetyError("MDF native master is missing or ambiguous")


def _axis_description(channel, version):
    version = str(version or "")
    unit = str(getattr(channel, "unit", "") or "")
    if version.startswith("2") or version.startswith("3"):
        if int(getattr(channel, "channel_type", -1)) == 1:
            return "time", unit
        raise MdfSafetyError("MDF native master is not a time channel")
    sync = getattr(channel, "sync_type", None)
    if sync is None:
        raise MdfSafetyError("MDF native master sync is missing")
    kind = {1: "time", 2: "angle", 3: "distance", 4: "index"}.get(int(sync))
    if kind is None:
        raise MdfSafetyError(f"MDF native master sync {sync} is unsupported")
    return kind, unit


def _clock_source(channel, group_index, master_index):
    name = str(getattr(channel, "name", "") or "master")
    source = getattr(channel, "source", None)
    path = str(getattr(source, "path", "") or "")
    return f"g{group_index}:c{master_index}:{name}:{path}"


def _array_identity(name):
    if "[" not in str(name):
        return (), ()
    base, rest = str(name).split("[", 1)
    body = "[" + rest
    coords = []
    while body.startswith("["):
        end = body.find("]")
        if end < 1:
            return (), ()
        piece = body[1:end]
        if not piece.isdigit():
            return (), ()
        coords.append(int(piece))
        body = body[end + 1:]
    if body or not base:
        return (), ()
    return (base,), tuple(coords)


def _plain_array(values):
    """Owning numeric array with no dtype metadata and no borrowed base."""
    import numpy as np

    array = np.asarray(values)
    clean = np.empty(array.shape, dtype=np.dtype(array.dtype.str))
    if array.size:
        clean[...] = array
    clean.setflags(write=False)
    return clean


def _group_fragment(mdf, group):
    """Join one MDF4 group's records so each channel decodes without rereading.

    MDF2/3 yields plain tuples; ``None`` lets asammdf read those groups itself.
    """
    if not str(getattr(mdf, "version", "")).startswith("4"):
        return None
    core = getattr(mdf, "_mdf", mdf)
    loader = getattr(core, "_load_data", None)
    if loader is None:
        return None
    from asammdf.blocks.utils import Fragment

    data = bytearray()
    invalid = bytearray()
    offset = None
    count = 0
    for fragment in loader(group):
        if offset is None:
            offset = fragment.record_offset
        # asammdf may overwrite the same data buffer on its next yield.
        # Accumulate bytes while this fragment still owns its record contents.
        data.extend(fragment.data)
        record_count = int(getattr(fragment, "record_count", 0) or 0)
        if record_count > 0:
            count += record_count
        invalidation = getattr(fragment, "invalidation_data", None)
        if invalidation:
            invalid.extend(invalidation)
    if offset is None:
        return None
    if count <= 0:
        count = int(group.channel_group.cycles_nr)
    return Fragment(data, offset, count, invalid if invalid else None)


def load_native_mdf(path, factory, source_id):
    """Read supported channels into one native FileData. Never calls load_mf4."""
    mdf = open_native_mdf(path, factory)
    try:
        return _native_file(mdf, path, source_id)
    finally:
        mdf.close()


def _native_file(mdf, path, source_id):
    import numpy as np

    from .file_data import FileData
    from .native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    axes = []
    channels = []
    unsupported = []
    version = str(getattr(mdf, "version", ""))
    for group_index, group in enumerate(mdf.groups):
        data = _group_fragment(mdf, group)
        master_index = _master_index(mdf, group_index, group)
        master = group.channels[master_index]
        kind, unit = _axis_description(master, version)
        master_signal = mdf.get(
            group=group_index, index=master_index, raw=True,
            ignore_invalidation_bits=True, data=data,
        )
        # Time axes keep the master's converted timestamps. Raw clock counts
        # stay raw only for angle, distance, and index, which are not seconds.
        axis_source = master_signal.timestamps if kind == "time" else master_signal.samples
        axis_values = _plain_array(axis_source)
        if axis_values.ndim != 1:
            raise MdfSafetyError(f"MDF native master {master.name!r} is not one-dimensional")
        axis_id = f"g{group_index}:c{master_index}"
        axes.append(AxisSpec(
            axis_id,
            _clock_source(master, group_index, master_index),
            kind,
            unit,
            axis_values,
        ))
        dependencies = getattr(group, "channel_dependencies", None) or ()
        for channel_index, channel in enumerate(group.channels):
            if channel_index == master_index:
                continue
            name = str(getattr(channel, "name", "") or "").strip()
            dependency = dependencies[channel_index] if dependencies else None
            if not name:
                unsupported.append({
                    "name": "",
                    "group": group_index,
                    "index": channel_index,
                    "support_status": "unsupported",
                    "reason": "channel name is empty",
                })
                continue
            if _is_array_parent(dependency):
                unsupported.append({
                    "name": name,
                    "group": group_index,
                    "index": channel_index,
                    "support_status": "unsupported",
                    "reason": "array parent is a coordinate catalog, not a second measurement copy",
                })
                continue
            if dependency:
                raise MdfSafetyError(f"MDF native unsupported channel dependency: {name}")
            plan = _conversion_plan(channel, version)
            if plan == "unknown":
                raise MdfSafetyError(f"MDF native conversion size is unknown: {name}")
            if _nonnumeric(channel, version):
                unsupported.append({
                    "name": name,
                    "group": group_index,
                    "index": channel_index,
                    "support_status": "unsupported",
                    "reason": "non-numeric channel is not published as a measurement",
                })
                continue
            signal = mdf.get(
                group=group_index, index=channel_index, raw=True,
                ignore_invalidation_bits=True, data=data,
            )
            raw = _plain_array(signal.samples)
            if raw.ndim != 1 or raw.dtype.kind not in "biuf":
                unsupported.append({
                    "name": name,
                    "group": group_index,
                    "index": channel_index,
                    "support_status": "unsupported",
                    "reason": "channel samples are not a one-dimensional numeric array",
                })
                continue
            timestamps = np.asarray(signal.timestamps)
            if timestamps.shape != axis_values.shape or not np.array_equal(timestamps, axis_values):
                raise MdfSafetyError(
                    f"MDF native channel {name!r} timestamps do not match its master; "
                    "values were not interpolated or truncated"
                )
            if raw.shape[0] != axis_values.shape[0]:
                raise MdfSafetyError(
                    f"MDF native channel {name!r} length {raw.shape[0]} does not match "
                    f"its master length {axis_values.shape[0]}"
                )
            physical = None
            conversion = "identity"
            support = "numeric"
            if plan == "enum":
                conversion = "enum"
                support = "enum"
            elif plan == "library":
                converted = np.asarray(channel.conversion.convert(raw))
                if converted.shape != raw.shape or getattr(converted.dtype, "kind", "") not in "biuf":
                    unsupported.append({
                        "name": name,
                        "group": group_index,
                        "index": channel_index,
                        "support_status": "unsupported",
                        "reason": "library conversion did not return a same-length numeric array",
                    })
                    continue
                physical = _plain_array(converted)
                if physical.dtype == raw.dtype and np.array_equal(physical, raw):
                    physical = None
                    conversion = "identity"
                else:
                    conversion = "library"
            bits = signal.invalidation_bits
            validity = None if bits is None else _plain_array(np.asarray(bits, dtype=np.bool_))
            if validity is not None and validity.shape != raw.shape:
                raise MdfSafetyError(f"MDF native validity length does not match {name!r}")
            parent, coordinates = _array_identity(name)
            unit_text = str(getattr(signal, "unit", "") or "") or str(getattr(channel, "unit", "") or "")
            if not unit_text and channel.conversion is not None:
                unit_text = str(getattr(channel.conversion, "unit", "") or "")
            channels.append(ChannelSpec(
                group=group_index,
                index=channel_index,
                original_name=name,
                axis_id=axis_id,
                raw=raw,
                unit=unit_text,
                physical=physical,
                validity=validity,
                conversion=conversion,
                support_status=support,
                parent=parent,
                coordinates=coordinates,
            ))
    if not channels and not unsupported:
        raise MdfSafetyError("MDF native file has no channels")
    store = NativeSignalStore.build(source_id, axes, channels)
    budget = get_import_budget()
    store.report_lifecycle(budget)
    metadata = {
        "source_kind": "mdf",
        "layout": "native",
        "unsupported_channels": unsupported,
    }
    channel_metadata = store.channel_metadata()
    add_mf4_source_labels(mdf, path, metadata, channel_metadata.items())
    return FileData.from_native_store(
        path, store, source_metadata=metadata,
        channel_metadata=channel_metadata,
    )
