"""Vectorised DBC decode of :class:`~mf4_analyzer.io.can_columns.CanFrameColumns`.

Spec: docs/analyzer/specs/2026-12-10-can-log-open-speed-spec.md (D3).

The reference is cantools' per-frame ``Message.decode(payload,
decode_choices=False, allow_truncated=True)`` as used by
``blf_format._decode_blf_with_dbc``. This module reproduces it per arbitration
id with whole-column numpy work:

* payload trimmed to the message length, short frames padded with ``0xFF``
  and signals not fully inside the real bytes removed (``decode_data``);
* Intel / Motorola bit extraction, two's complement, IEEE float32/float64;
* ``raw * scale + offset`` in the same float64 order, integer conversions in
  exact integer arithmetic before the single rounding to float
  (``_can_values.convert_raw_values``); long integer signals keep the raw
  integers and convert when read (memory spec 2026-12-29 D1);
* the multiplexer codec tree walked as cantools walks it: an undefined
  multiplexer value drops the whole frame (cantools raises, the caller skips).

Anything outside that (container messages, integer signals wider than 52
bits, unaligned 64-bit floats, non-integer multiplexer scaling, codec shapes
not seen before) is decoded with cantools frame by frame for that message
only and listed in ``CanDecodeResult.fallback_messages``. Nothing degrades
silently.

The output keeps one time per value. The legacy path could pair a signal's
values with a shorter time list when a plain message had both full and
truncated frames; that defect is not reproduced (see test_can_decode).

Frames are grouped by frame key (arbitration id plus the extended bit), so a
standard and an extended frame of one id never share a definition. A key the
selected DBCs define in two different ways, or two messages that would
publish one output name, are refused with ``DbcConflictError`` before any
decode (multi-DBC plan T1): the legacy per-frame merge put two measurements
into one column (correctness review R3) and is gone.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from ._can_values import (
    ScaledEventValues, compact_event_values, convert_raw_values, event_values,
    raw_storage_dtype, stored_sample_bytes, _MIN_SAMPLES,
)

_LOG = logging.getLogger(__name__)

# Integer signals up to this width convert to float64 exactly; wider ones
# (with an arbitrary bit offset) also stop fitting one uint64 window.
_MAX_INT_BITS = 52


@dataclass
class CanDecodeResult:
    """Decoded signals in the legacy insertion order.

    ``series`` maps display name -> ``(absolute times, values)``, the values
    a float64 array or :class:`~._can_values.ScaledEventValues`; ``order``
    keys give the first frame each signal decoded in, which is the order the
    per-frame path inserted them.
    """

    series: dict
    units: dict
    fallback_messages: tuple = field(default=())


class _Fallback(Exception):
    """This message needs the per-frame cantools decode."""


# ---------------------------------------------------------------------------
# Signal plans
# ---------------------------------------------------------------------------

def _inner_conversion(signal):
    conversion = signal.conversion
    if type(conversion).__name__ == "NamedSignalConversion":
        conversion = getattr(conversion, "_conversion", None)
        if conversion is None:
            raise _Fallback("value table without a numeric conversion")
    return conversion


@dataclass(frozen=True)
class _SignalPlan:
    name: str
    little: bool
    bit: int           # LSB bit for little endian, network MSB bit for big endian
    length: int
    signed: bool
    is_float: bool
    kind: str          # identity | linear_int | linear_int_object | linear
    scale: object
    offset: object
    msb_sequential: int  # cantools' truncation test position

    @property
    def raw_dtype(self):
        """Integer type a long run of this signal is stored as; None for float64."""
        if self.is_float:
            return None
        return raw_storage_dtype(self.length, self.signed, self.kind, self.scale, self.offset)

    @property
    def byte_span(self):
        if self.little:
            return self.bit // 8, (self.bit + self.length - 1) // 8
        return self.bit // 8, (self.bit + self.length - 1) // 8


def _plan_signal(signal):
    conversion = _inner_conversion(signal)
    kind_name = type(conversion).__name__
    is_float = bool(getattr(conversion, "is_float", False))
    length = int(signal.length)
    little = signal.byte_order == "little_endian"
    if little:
        bit = int(signal.start)
        msb_sequential = bit
    else:
        bit = 8 * (signal.start // 8) + (7 - (signal.start % 8))
        msb_sequential = bit
    if is_float:
        if length not in (32, 64):
            raise _Fallback(f"signal {signal.name}: {length}-bit float")
        if (bit % 8) != 0 and length == 64:
            raise _Fallback(f"signal {signal.name}: unaligned 64-bit float")
    elif length > _MAX_INT_BITS:
        raise _Fallback(f"signal {signal.name}: {length}-bit integer")
    if length <= 0:
        raise _Fallback(f"signal {signal.name}: empty")
    scale = conversion.scale
    offset = conversion.offset
    if kind_name == "IdentityConversion":
        kind = "identity"
    elif kind_name == "LinearIntegerConversion":
        bound = (1 << length) * abs(int(scale)) + abs(int(offset))
        kind = "linear_int" if bound < (1 << 62) else "linear_int_object"
    elif kind_name == "LinearConversion":
        kind = "linear"
    else:
        raise _Fallback(f"signal {signal.name}: conversion {kind_name}")
    return _SignalPlan(signal.name, little, bit, length, bool(signal.is_signed),
                       is_float, kind, scale, offset, msb_sequential)


def _plan_node(node, plans):
    """Validate one codec node and its children; collect signal plans by name."""
    for signal in node["signals"]:
        plan = _plan_signal(signal)
        known = plans.get(signal.name)
        if known is not None and known != plan:
            raise _Fallback(f"signal {signal.name} defined twice differently")
        plans[signal.name] = plan
    for mux_name, children in node["multiplexers"].items():
        mux_plan = plans.get(mux_name)
        if mux_plan is None:
            raise _Fallback(f"multiplexer {mux_name} is not a signal of its node")
        if mux_plan.is_float or mux_plan.kind not in ("identity", "linear_int"):
            raise _Fallback(f"multiplexer {mux_name}: non-integer scaling")
        for child in children.values():
            _plan_node(child, plans)


def _message_plan(msg):
    if getattr(msg, "is_container", False):
        raise _Fallback("container message")
    codecs = getattr(msg, "_codecs", None)
    if not isinstance(codecs, dict) or not {"signals", "multiplexers"} <= set(codecs):
        raise _Fallback("unexpected cantools codec layout")
    plans = {}
    _plan_node(codecs, plans)
    return codecs, plans


# ---------------------------------------------------------------------------
# Vectorised evaluation of one message
# ---------------------------------------------------------------------------

class _PayloadWindows:
    """Fixed-width byte windows into the payload; bytes past its end read 0xFF.

    Only the last ``pad`` bytes are copied (with ``pad`` bytes of 0xFF after
    them) for windows that would run off the end, instead of a padded copy
    of the whole payload. ``pad`` must exceed every window width.
    """

    def __init__(self, payload, pad):
        self.payload = payload
        self.tail_start = max(0, int(payload.size) - int(pad))
        self.tail = np.concatenate([payload[self.tail_start:], np.full(pad, 0xFF, np.uint8)])

    @staticmethod
    def _gather(buffer, starts, width):
        records = np.ndarray((buffer.size - width + 1,), dtype=np.dtype((np.void, width)),
                             buffer=buffer, strides=(1,))
        return records[starts].view(np.uint8).reshape(-1, width)

    def rows(self, starts, width):
        """Writable ``(len(starts), width)`` copy of the windows at ``starts``."""
        inside = starts <= self.payload.size - width
        if inside.all() and starts.size:
            return self._gather(self.payload, starts, width)
        matrix = np.empty((starts.size, width), np.uint8)
        if inside.any():
            matrix[inside] = self._gather(self.payload, starts[inside], width)
        matrix[~inside] = self._gather(self.tail, starts[~inside] - self.tail_start, width)
        return matrix


class _MessageFrames:
    """Rows of one arbitration id as a padded byte matrix.

    Signals are produced one at a time: only multiplexer raw values are
    cached (the codec walk and the multiplexer's own output both read them);
    every other signal's full-length temporaries are dropped once its
    selected values exist.
    """

    def __init__(self, columns, rows, length, windows):
        self.rows = rows
        self.count = int(rows.size)
        self.length = int(length)
        self.actual = columns.lengths[rows].astype(np.int64)
        if self.length:
            matrix = windows.rows(columns.offsets[rows], self.length)
            short = self.actual < self.length
            if short.any():
                # cantools pads short data with 0xFF before unpacking.
                matrix[short[:, None] & (np.arange(self.length) >= self.actual[:, None])] = 0xFF
        else:
            matrix = np.zeros((self.count, 0), np.uint8)
        self.matrix = matrix
        self.truncated = self.actual < self.length
        self.any_truncated = bool(self.truncated.any())
        self._mux_raw = {}

    def present(self, active, plan):
        """Rows of ``active`` where cantools keeps ``plan``; ``active`` itself if all.

        cantools keeps a signal only if it lies inside the real bytes.
        """
        if not self.any_truncated:
            return active
        inside = plan.msb_sequential + plan.length <= self.actual * 8
        return active & (~self.truncated | inside)

    def raw(self, plan, *, cache=False):
        cached = self._mux_raw.get(plan.name)
        if cached is not None:
            return cached
        lo, hi = plan.byte_span
        acc = np.zeros(self.count, np.uint64)
        if plan.little:
            for k, byte in enumerate(range(lo, hi + 1)):
                part = self.matrix[:, byte].astype(np.uint64)
                part <<= np.uint64(8 * k)
                acc |= part
            shift = plan.bit - 8 * lo
        else:
            for byte in range(lo, hi + 1):
                acc <<= np.uint64(8)
                acc |= self.matrix[:, byte].astype(np.uint64)
            shift = 8 * (hi + 1) - (plan.bit + plan.length)
        if shift:
            acc >>= np.uint64(shift)
        if plan.length < 64:
            acc &= np.uint64((1 << plan.length) - 1)
        if cache:
            self._mux_raw[plan.name] = acc
        return acc

    def integer(self, plan, *, cache=False):
        """Raw value as int64 with two's complement applied."""
        raw = self.raw(plan, cache=cache).astype(np.int64)
        if plan.signed:
            # In place: flipping the sign bit and subtracting its weight.
            sign = np.int64(1 << (plan.length - 1))
            raw ^= sign
            raw -= sign
        return raw

    def scaled(self, plan):
        """Full-length physical values of ``plan``; computed afresh, not cached.

        A long integer signal comes back as :class:`ScaledEventValues`,
        everything else as a float64 array.
        """
        if plan.is_float:
            raw = self.raw(plan)
            raw = (raw.astype(np.uint32).view(np.float32) if plan.length == 32
                   else raw.view(np.float64))
            # Any scaled float signal is float arithmetic, whatever its factor type.
            kind = plan.kind if plan.kind == "identity" else "linear"
            return convert_raw_values(raw, kind, plan.scale, plan.offset)
        raw = self.integer(plan)
        dtype = plan.raw_dtype
        if dtype is not None and self.count >= _MIN_SAMPLES:
            return ScaledEventValues.from_integers(raw, dtype, plan.kind, plan.scale, plan.offset)
        return convert_raw_values(raw, plan.kind, plan.scale, plan.offset)

    def mux_value(self, plan):
        raw = self.integer(plan, cache=True)
        if plan.kind == "identity":
            return raw
        return raw * np.int64(plan.scale) + np.int64(plan.offset)


def _evaluate(node, active, frames, plans, present, failed):
    for signal in node["signals"]:
        name = signal.name
        here = frames.present(active, plans[name])
        previous = present.get(name)
        present[name] = here if previous is None else (previous | here)
    for mux_name, children in node["multiplexers"].items():
        mux_rows = frames.present(active, plans[mux_name])
        if not mux_rows.any():
            continue
        values = frames.mux_value(plans[mux_name])
        known = np.zeros(frames.count, bool)
        for key, child in children.items():
            hit = mux_rows & (values == int(key))
            known |= hit
            if hit.any():
                _evaluate(child, hit, frames, plans, present, failed)
        failed |= mux_rows & ~known


# Budget of the decoded output: every value as it is stored
# (``_can_values.stored_sample_bytes``), plus one float64 per sample of every
# distinct time array (``decode_can_columns`` gives signals with equal rows
# one shared time array, so a plain message has one; follow-up plan T5).
_DECODED_TIME_BYTES = 8


def _decoded_output_bytes(signals, *, contents_may_repeat=False):
    """Output bytes of one message: its values plus each distinct time array.

    ``signals`` are ``(row index array, raw storage type or None)`` pairs.
    Equal arrays become one shared time array in ``decode_can_columns``, so
    each is charged once, exactly as it is built. The vectorised path already
    gives equal rows one object; ``contents_may_repeat`` also compares the
    contents (the cantools fallback builds one array per signal).
    """
    signals = list(signals)
    distinct = []
    seen_ids = set()
    for rows, _dtype in signals:
        if id(rows) in seen_ids:
            continue
        seen_ids.add(id(rows))
        if contents_may_repeat and any(
                seen.size == rows.size and np.array_equal(seen, rows) for seen in distinct):
            continue
        distinct.append(rows)
    return (sum(stored_sample_bytes(dtype, rows.size) * int(rows.size) for rows, dtype in signals)
            + _DECODED_TIME_BYTES * sum(int(rows.size) for rows in distinct))


# Alive for the whole decode, per frame of the log: the frame keys (uint32),
# their sort order (int64) and the sorted keys it is grouped by (uint32,
# briefly).
_FRAME_INDEX_BYTES = 4 + 8 + 4
# Working memory per frame of the message being decoded, on top of its
# ``msg.length``-byte payload matrix: frame lengths (int64), the truncation
# and presence masks (a few bools), one shared row index and its global rows
# (int64 each), one cached multiplexer raw (uint64) and at most three
# full-length 8-byte temporaries of the one signal being decoded: its uint64
# raw with the byte being merged or its int64 copy, then the values built
# from that copy (float64, or the raw integers before their rows are picked).
_MESSAGE_ROW_BYTES = 8 + 4 + 8 + 8 + 8 + 3 * 8


def _decode_message_vectorised(msg, frames, reserve=None, cancel_check=None):
    """``{signal: (row indices, values)}``; signals with equal rows share one index array.

    ``cancel_check`` is polled before every signal: one id of a 200 MiB log
    holds ~2 M frames and takes about a second, too long to stay deaf to a
    cancel (A9).
    """
    codecs, plans = _message_plan(msg)
    present = {}
    failed = np.zeros(frames.count, bool)
    _evaluate(codecs, np.ones(frames.count, bool), frames, plans, present, failed)
    ok = ~failed
    decoded_any = np.zeros(frames.count, bool)
    for mask in present.values():
        decoded_any |= mask
    ok &= decoded_any
    # Most signals of a message share one mask (the same object when no frame
    # is truncated); one row array per distinct mask, not one per signal.
    by_mask = {}
    distinct = []
    selected = {}
    for name, mask in present.items():
        rows = by_mask.get(id(mask))
        if rows is None:
            keep = mask & ok
            hits = int(np.count_nonzero(keep))
            for seen_keep, seen_rows in distinct:
                if seen_rows.size == hits and np.array_equal(seen_keep, keep):
                    rows = seen_rows
                    break
            if rows is None:
                rows = np.flatnonzero(keep)
                distinct.append((keep, rows))
            by_mask[id(mask)] = rows
        if rows.size:
            selected[name] = rows
    del by_mask, distinct
    if reserve is not None:
        # Admit this message's output before materializing its values.
        reserve(_decoded_output_bytes(
            (rows, plans[name].raw_dtype) for name, rows in selected.items()))
    out = {}
    for name, rows in selected.items():
        _raise_if_cancelled(cancel_check)
        values = frames.scaled(plans[name])
        # The full-length array is dropped here, before the next signal.
        if rows.size != frames.count:
            values = values.take(rows)
        out[name] = (rows, compact_event_values(values))
        del values
    return out


# Frames between two ``cancel_check`` calls in the per-frame loops; one
# stride of cantools decodes is a few tens of milliseconds.
_CANCEL_STRIDE = 4096


def _raise_if_cancelled(cancel_check):
    if callable(cancel_check) and cancel_check():
        from .can_columns import CanReadCancelled

        raise CanReadCancelled("已取消解码 CAN 日志")


def _decode_message_cantools(msg, columns, rows, cancel_check=None):
    """Per-frame cantools decode for one message (fallback path)."""
    from .blf_format import _decode_can_payload, _numeric_decoded_values

    payload = columns.payload
    offsets = columns.offsets
    index = defaultdict(list)
    values = defaultdict(list)
    for k, row in enumerate(rows.tolist()):
        if k % _CANCEL_STRIDE == 0:
            _raise_if_cancelled(cancel_check)
        data = payload[offsets[row]:offsets[row + 1]].tobytes()
        decoded = _decode_can_payload(msg, data)
        if not decoded:
            continue
        for sig_name, value in _numeric_decoded_values(decoded):
            index[sig_name].append(row)
            values[sig_name].append(value)
    return {
        name: (np.asarray(index[name], dtype=np.int64), np.asarray(values[name], dtype=np.float64))
        for name in index
    }


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------

def _emit(progress_callback, current, total):
    from .blf_format import _emit_progress

    _emit_progress(progress_callback, current, total)


def decode_can_columns(columns, dbc, *, progress_callback=None, cancel_check=None,
                       progress_total=1000):
    """Decode every frame whose frame key ``dbc`` defines; see the module docstring.

    ``dbc`` is a :class:`~mf4_analyzer.io.dbc_set.DbcSet`. Returns
    :class:`CanDecodeResult`. Frames are grouped by frame key (id plus the
    extended bit). Keys with several different definitions, and messages
    that would publish the same output name, raise
    :class:`~mf4_analyzer.io.dbc_set.DbcConflictError` before any decode.
    ``cancel_check`` is polled after the grouping sort, between keys, before
    every signal of a vectorised message and every ``_CANCEL_STRIDE`` frames
    of the per-frame cantools fallback.
    """
    from .blf_format import (
        _cached_message_lookup, _decode_can_payload, _signal_display_meta,
    )

    sig_owners = dbc.signal_owners()
    from .import_limits import get_import_budget

    budget = get_import_budget()

    def reserve(nbytes):
        budget.reserve(nbytes, label="CAN decoded signals")

    n = len(columns)
    times = columns.times
    budget.reserve(_FRAME_INDEX_BYTES * n, label="CAN decode working set (frame index)")
    keys = columns.keys
    order = np.argsort(keys, kind="stable")
    _raise_if_cancelled(cancel_check)
    unique_ids, group_starts = np.unique(keys[order], return_index=True)
    group_ends = np.r_[group_starts[1:], n]

    def channels_for(key):
        index = int(np.searchsorted(unique_ids, key))
        rows = order[group_starts[index]:group_ends[index]]
        return tuple(int(c) for c in np.unique(columns.channels[rows]).tolist())

    # Refuse before decoding anything: a key with two meanings, or two
    # messages publishing one name, would otherwise be decoded by file order
    # or merged into one column (correctness review R1-R3).
    dbc.raise_for_conflicts(unique_ids.tolist(), channels_for=channels_for)
    del keys
    lookup = _cached_message_lookup(dbc)
    present = [(aid, msg) for aid in unique_ids.tolist() if (msg := lookup(aid)) is not None]
    widest = int(columns.lengths.max()) if n else 0
    # Each message's window spans msg.length bytes from any frame start, so
    # the pad must cover the longest DBC length too, not only the frames.
    longest = max((int(msg.length) for _aid, msg in present), default=0)
    windows = _PayloadWindows(columns.payload, max(64, widest, longest) + 8)

    entries = []       # (first_row, rank_key, disp, unit, t, v)
    owners = {}        # disp -> message name
    fallback = []
    done_rows = 0
    _emit(progress_callback, 0, progress_total)
    # Messages are decoded one after another and each one's working memory
    # is dropped before the next, so the largest one bounds the peak.
    group_size = dict(zip(unique_ids.tolist(), (group_ends - group_starts).tolist()))
    largest_message = max(
        (group_size[aid] * (int(msg.length) + _MESSAGE_ROW_BYTES) for aid, msg in present),
        default=0)
    budget.reserve(largest_message, label="CAN decode working set (largest message)")
    for aid, start, end in zip(unique_ids.tolist(), group_starts.tolist(), group_ends.tolist()):
        _raise_if_cancelled(cancel_check)
        msg = lookup(aid)
        rows = order[start:end]
        done_rows += end - start
        if msg is not None:
            try:
                frames = _MessageFrames(columns, rows, msg.length, windows)
                decoded = _decode_message_vectorised(msg, frames, reserve, cancel_check)
                del frames
                # Signals that share a row index share its global rows too.
                global_rows = {}
                for idx, _values in decoded.values():
                    if id(idx) not in global_rows:
                        global_rows[id(idx)] = rows[idx]
                decoded = {name: (global_rows[id(idx)], values)
                           for name, (idx, values) in decoded.items()}
                del global_rows
            except _Fallback as reason:
                fallback.append((msg.name, str(reason)))
                _LOG.info("CAN decode falls back to cantools for %s (0x%X): %s",
                          msg.name, aid, reason)
                decoded = _decode_message_cantools(msg, columns, rows, cancel_check)
                reserve(_decoded_output_bytes(
                    ((sample_rows, None) for sample_rows, _values in decoded.values()),
                    contents_may_repeat=True))
            if decoded:
                layout = _signal_display_meta(msg, sig_owners)
                firsts = {}
                for name, (sample_rows, _values) in decoded.items():
                    firsts.setdefault(int(sample_rows[0]), []).append(name)
                rank = {}
                for first_row, names in firsts.items():
                    if len(names) == 1:
                        rank[names[0]] = 0
                        continue
                    # Several signals first decode in the same frame: their
                    # legacy order is that frame's decode dict order.
                    data = columns.payload[columns.offsets[first_row]:columns.offsets[first_row + 1]].tobytes()
                    frame_order = list((_decode_can_payload(msg, data) or {}).keys())
                    for name in names:
                        rank[name] = frame_order.index(name) if name in frame_order else len(frame_order)
                shared = []
                for name, (sample_rows, values) in decoded.items():
                    meta = layout.get(name)
                    if meta is None:
                        from .blf_format import _display_signal_name
                        disp, unit = _display_signal_name(msg.name, name, sig_owners), ""
                    else:
                        disp, unit = meta
                    if owners.setdefault(disp, msg.name) != msg.name or any(
                            e[2] == disp for e in entries):
                        raise _DisplayNameCollision(disp)
                    t = None
                    for other_rows, other_t in shared:
                        if other_rows is sample_rows or (
                                other_rows.size == sample_rows.size
                                and np.array_equal(other_rows, sample_rows)):
                            t = other_t
                            break
                    if t is None:
                        t = times[sample_rows]
                        shared.append((sample_rows, t))
                    entries.append((int(sample_rows[0]), rank[name], disp, unit, t,
                                    event_values(values)))
        _emit(progress_callback, (progress_total * done_rows) // max(1, n), progress_total)
    entries.sort(key=lambda e: (e[0], e[1]))
    series = {}
    units = {}
    for _first, _rank, disp, unit, t, v in entries:
        series[disp] = (t, v)
        units[disp] = unit
    return CanDecodeResult(series, units, tuple(fallback))


class _DisplayNameCollision(Exception):
    """A message published a name another message also produced.

    ``DbcSet.raise_for_conflicts`` refuses such logs before this loop runs,
    so reaching this is a programming error and is not turned into a
    fallback.
    """
