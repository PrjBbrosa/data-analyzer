"""Columnar CAN frame storage and a numpy Vector BLF reader.

Spec: docs/analyzer/specs/2026-12-10-can-log-open-speed-spec.md (D1).

``read_blf_columns`` returns the same frames as python-can's ``BLFReader``
followed by the legacy filter (error and remote frames dropped), bit for bit:
timestamps, 0-based channels, 29-bit ids, extended flags, lengths and payload
bytes. Instead of one Python ``Message`` per frame it decodes whole batches of
objects with numpy, which is what makes 200 MiB logs fit the import budget
(41 instead of ~256 bytes per retained frame) and read several times faster.

Only numpy, zlib, struct and the standard library are used here; python-can
stays the test oracle. Behaviour that python-can leaves silent is reported:
skipped object types, zero-padded CAN FD payloads and an incomplete file tail
land in ``CanFrameColumns.warnings``. Malformed structure (bad signatures,
undersized or implausibly large objects, unknown container compression) raises
:class:`BlfFormatError` instead of guessing.
"""
from __future__ import annotations

import logging
import mmap
import os
import struct
import zlib
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np

_LOG = logging.getLogger(__name__)

__all__ = [
    "BlfFormatError",
    "CanFrameColumns",
    "CanReadCancelled",
    "column_bytes",
    "read_blf_columns",
]

# Object types (python-can ``can/io/blf.py``).
_CAN_MESSAGE = 1
_LOG_CONTAINER = 10
_CAN_ERROR_EXT = 73
_CAN_MESSAGE2 = 86
_CAN_FD_MESSAGE = 100
_CAN_FD_MESSAGE_64 = 101

_FILE_HEADER = struct.Struct("<4sLBBBBBBBBQQLL8H8H")
_OBJ_BASE = struct.Struct("<4sHHLL")
_CONTAINER = struct.Struct("<H6xL4x")
_LOBJ = int.from_bytes(b"LOBJ", "little")

# Bytes python-can unpacks after the object header for each type; an object
# whose struct runs past the available data stops parsing (struct.error).
_STRUCT_SIZE = {
    _CAN_MESSAGE: 16,
    _CAN_MESSAGE2: 16,
    _CAN_ERROR_EXT: 32,
    _CAN_FD_MESSAGE: 84,
    _CAN_FD_MESSAGE_64: 40,
}
_HEADER_EXTRA = {1: 16, 2: 24}

# Decompressed bytes walked per numpy batch. Bounds the temporaries; the
# cancellation check runs at least once per batch and once per container.
# Batches are decoded on the pool, several at a time (``_DECODE_BYTES``).
_BATCH_BYTES = 4 << 20
# Threads that inflate containers and decode batches, next to the calling
# thread, which reads the file and walks the batches. Measured 2026-12-29 on
# a 10-core Mac with a 162 MB log (python 3.12, medians): 1.25 s before, then
# 1.02 / 0.67 / 0.78 / 0.92 s with 1 / 2 / 3 / 4 threads. Past two the short
# numpy calls contend more than they gain, with one pool or with two.
_MAX_WORKERS = 2
# Bytes of the batches (tail plus containers) that are being decoded, or are
# decoded but not collected yet, including the one being walked. At least one
# batch is always allowed. A single batch used to be this large, so with
# ``d`` = decode temporaries and columns per batch byte the working set is
#   before: 16 MiB x (2 + d)          containers, joined copy, decode
#   now:    16 MiB x (1 + d) + 4 MiB  joined copies, decode, next containers
# d was measured at 1.3-2.0 for logs of one frame type and up to 3.7 when
# 64-byte FD frames are mixed into classic ones; the walk takes 1.1-1.2.
# An oversized batch (the tail may hold one object of ``4 *
# _MAX_CONTAINER_BYTES``) is alone in here and costs what it did before.
_DECODE_BYTES = 16 << 20
_EXACT_TICKS = 1 << 53
# Zero bytes appended after each batch so fixed-width windows never run off
# the end: v2 header 40 + FD64 struct 40 + the largest FD64 length (255).
_PAD = 336
_PAD_BYTES = bytes(_PAD)
# Largest object size field the reader honours: ``max(this, 4 x the largest
# inflated container so far)``. Measured 2026-12-10 over the 34 X13 logs
# (~285 M objects): the largest object is 2,048 bytes (type 115) and every
# container inflates to at most 128 KiB, so the floor is ~8000x what real
# files use. A larger size field is corruption: python-can would keep the
# rest of the file as a pending tail, and here that tail would be held
# outside the budget and walked again on every batch (O(n^2), plan F7).
_MAX_OBJECT_BYTES = 16 << 20
# Largest declared uncompressed size of one log container. Writers fill
# containers to 128 KiB (python-can's ``max_container_size``, CANoe), and
# across the 50 BLFs in testdoc (10,411 containers, 2026-12-11) the inflated
# size always equals the declared one. Inflation stops at the declared size,
# so a corrupt or hostile container cannot expand beyond this before any
# check (zlib had no output limit).
_MAX_CONTAINER_BYTES = 16 << 20
# Read-ahead bound in bytes: compressed bodies plus declared inflated sizes
# of containers submitted but not yet consumed (at least one is always
# allowed). On top of it come the batches (see ``_DECODE_BYTES``): 50-80 MiB
# in ordinary logs, whatever the file size. Like the summary chunks below,
# this transient working set is bounded rather than charged; a batch's columns
# are charged when they are collected, at most ``_DECODE_BYTES`` of batches
# after they were cut. ``blf_format._guarded_decode_estimate`` allows
# ``2 * _INFLIGHT_BYTES + 4 * (_BATCH_BYTES + 5 * _MAX_CONTAINER_BYTES)`` for
# all of it. That is sized for one batch with the largest tail, and covers
# several ordinary ones because ``_DECODE_BYTES`` is far below that batch.
_INFLIGHT_BYTES = 32 << 20


class BlfFormatError(ValueError):
    """The file is not a BLF this reader can interpret without guessing."""


class CanReadCancelled(Exception):
    """``cancel_check`` asked the reader to stop."""


def column_bytes(frame_count: int, payload_bytes: int) -> int:
    """Retained bytes of a :class:`CanFrameColumns` with these totals."""
    per_frame = 8 + 2 + 4 + 1 + 2 + 8  # times, channels, ids, extended, lengths, offsets
    return int(frame_count) * per_frame + 8 + int(payload_bytes)


def _readonly(array):
    array = np.ascontiguousarray(array)
    array.setflags(write=False)
    return array


ASC_FRAME_KINDS = ("classic", "fd_direction_first", "fd_id_first")
ASC_RECORD_KINDS = (*ASC_FRAME_KINDS, "lin", "error", "remote", "unknown", "other")


@dataclass(frozen=True, eq=False)
class CanFrameColumns:
    """CAN frames as parallel arrays; frame ``k`` is row ``k`` of every column.

    ``payload[offsets[k]:offsets[k + 1]]`` are the data bytes of frame ``k``.
    Index access and iteration yield the legacy ``(timestamp, id, bytes)``
    tuples for callers that only touch a few frames (probe samples, tests).
    Arrays are read-only views.
    """

    times: np.ndarray
    channels: np.ndarray
    ids: np.ndarray
    extended: np.ndarray
    lengths: np.ndarray
    payload: np.ndarray
    offsets: np.ndarray
    warnings: tuple[str, ...] = field(default=())
    scan_complete: bool = True
    # File-level only. take() must not repeat these totals on probe samples.
    asc_counts: dict[str, int] | None = None

    def __post_init__(self):
        n = int(np.asarray(self.times).size)
        typed = {
            "times": np.float64, "channels": np.int16, "ids": np.uint32,
            "extended": np.bool_, "lengths": np.uint16, "payload": np.uint8,
            "offsets": np.int64,
        }
        for name, dtype in typed.items():
            value = np.asarray(getattr(self, name))
            if value.dtype != dtype or value.ndim != 1:
                value = np.asarray(value, dtype=dtype).reshape(-1)
            object.__setattr__(self, name, _readonly(value))
        for name in ("channels", "ids", "extended", "lengths"):
            if getattr(self, name).size != n:
                raise ValueError(f"CAN column {name} has {getattr(self, name).size} rows, expected {n}")
        if self.offsets.size != n + 1 or (n and int(self.offsets[-1]) != self.payload.size):
            raise ValueError("CAN payload offsets do not match the payload")
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    @classmethod
    def from_frames(cls, frames, *, channels=None, extended=None, warnings=()):
        """Columns from legacy ``(timestamp, id, bytes)`` tuples."""
        frames = list(frames)
        n = len(frames)
        lengths = np.fromiter((len(f[2]) for f in frames), dtype=np.uint16, count=n)
        offsets = np.zeros(n + 1, dtype=np.int64)
        np.cumsum(lengths, out=offsets[1:])
        return cls(
            times=np.fromiter((f[0] for f in frames), dtype=np.float64, count=n),
            channels=(np.zeros(n, np.int16) if channels is None
                      else np.asarray(channels, dtype=np.int16)),
            ids=np.fromiter((f[1] for f in frames), dtype=np.uint32, count=n),
            extended=(np.zeros(n, bool) if extended is None
                      else np.asarray(extended, dtype=bool)),
            lengths=lengths,
            payload=np.frombuffer(b"".join(bytes(f[2]) for f in frames), dtype=np.uint8),
            offsets=offsets,
            warnings=tuple(warnings),
        )

    @classmethod
    def empty(cls, warnings=()):
        return cls(np.empty(0), np.empty(0), np.empty(0), np.empty(0), np.empty(0),
                   np.empty(0), np.zeros(1), warnings=tuple(warnings))

    def __len__(self):
        return int(self.times.size)

    def __bool__(self):
        return len(self) > 0

    @property
    def nbytes(self) -> int:
        return int(sum(getattr(self, name).nbytes for name in (
            "times", "channels", "ids", "extended", "lengths", "payload", "offsets")))

    @property
    def keys(self) -> np.ndarray:
        """Frame keys (:func:`~mf4_analyzer.io.dbc_set.frame_keys`): id plus the extended bit.

        DBC lookup, the summary histogram and the decode grouping use these,
        so a standard and an extended frame of the same id never share a
        definition (correctness review R1).
        """
        from .dbc_set import frame_keys

        return frame_keys(self.ids, self.extended)

    def frame(self, index):
        index = int(index)
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError("CAN frame index out of range")
        start, end = int(self.offsets[index]), int(self.offsets[index + 1])
        return (float(self.times[index]), int(self.ids[index]),
                self.payload[start:end].tobytes())

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self.frame(k) for k in range(*index.indices(len(self)))]
        return self.frame(index)

    def __iter__(self):
        payload = self.payload.tobytes()
        offsets = self.offsets.tolist()
        for k, (t, aid) in enumerate(zip(self.times.tolist(), self.ids.tolist())):
            yield (t, aid, payload[offsets[k]:offsets[k + 1]])

    def take(self, indices) -> "CanFrameColumns":
        """Rows ``indices`` (in the given order) as new columns."""
        idx = np.asarray(indices, dtype=np.int64).reshape(-1)
        lengths = self.lengths[idx]
        offsets = np.zeros(idx.size + 1, dtype=np.int64)
        np.cumsum(lengths, out=offsets[1:])
        starts = self.offsets[idx]
        total = int(offsets[-1])
        if total:
            gather = np.repeat(starts - offsets[:-1], lengths.astype(np.int64)) + np.arange(total)
            payload = self.payload[gather]
        else:
            payload = np.empty(0, np.uint8)
        return CanFrameColumns(self.times[idx], self.channels[idx], self.ids[idx],
                               self.extended[idx], lengths, payload, offsets,
                               warnings=self.warnings, scan_complete=self.scan_complete)


# ---------------------------------------------------------------------------
# Reader
# ---------------------------------------------------------------------------

def _systemtime_to_timestamp(values) -> float:
    """python-can ``systemtime_to_timestamp`` (SYSTEMTIME, UTC)."""
    year, month, _dow, day, hour, minute, second, millis = values
    try:
        return datetime(year, month, day, hour, minute, second, millis * 1000,
                        tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0


class _Report:
    """Collects what python-can would have skipped silently."""

    def __init__(self):
        self.skipped_types = {}
        self.unknown_header_versions = 0
        self.fd64_padded = 0
        self.tail_bytes = 0

    def merge(self, other):
        """Add the counts of a later batch."""
        for kind, count in other.skipped_types.items():
            self.skipped_types[kind] = self.skipped_types.get(kind, 0) + count
        self.unknown_header_versions += other.unknown_header_versions
        self.fd64_padded += other.fd64_padded
        self.tail_bytes += other.tail_bytes

    def warnings(self):
        out = []
        if self.skipped_types:
            listed = "，".join(
                f"类型 {kind} × {count:,}" for kind, count in sorted(self.skipped_types.items()))
            out.append(f"已跳过非 CAN 对象：{listed}")
        if self.unknown_header_versions:
            out.append(f"已跳过 {self.unknown_header_versions:,} 个头版本未知的对象")
        if self.fd64_padded:
            out.append(f"{self.fd64_padded:,} 帧 CAN FD 数据短于声明长度，已按 CANoe 行为补零")
        if self.tail_bytes:
            out.append(f"文件尾有不完整的对象（{self.tail_bytes:,} 字节），已忽略")
        return tuple(out)


class _Views:
    """Unaligned little-endian views at *every* byte offset of one batch.

    ``u32[k]`` is the uint32 starting at byte ``k``. Gathering a field for
    all objects is then one 1-D fancy index instead of a per-byte copy.
    """

    def __init__(self, b):
        self.b = b
        self.u8 = b
        self.u16 = self._view("<u2", 2)
        self.u32 = self._view("<u4", 4)
        self.u64 = self._view("<u8", 8)

    def _view(self, dtype, width):
        return np.ndarray((self.b.size - width + 1,), dtype=dtype, buffer=self.b, strides=(1,))

    def rows(self, at, width):
        records = np.ndarray((self.b.size - width + 1,), dtype=np.dtype((np.void, width)),
                             buffer=self.b, strides=(1,))
        return records[at].view(np.uint8).reshape(-1, width)


def _walk(buf, views, n, max_object=_MAX_OBJECT_BYTES):
    """Object starts that python-can would parse from ``buf[:n]``.

    Returns ``(starts, stop)``: ``stop`` is where python-can's next search
    begins (the tail kept for the next batch). Every ``LOBJ`` occurrence is a
    candidate; the true chain is object -> first candidate in
    ``[end, end + 4]`` (python-can searches ``data.index(b"LOBJ", pos, pos+8)``).
    Signature bytes inside payloads are candidates too, which is why the
    chain is followed rather than assumed.

    An object on the chain whose size field exceeds ``max_object`` raises
    :class:`BlfFormatError` (see ``_MAX_OBJECT_BYTES`` for the measured
    basis). This is the one place the reader departs from python-can, which
    would keep everything after it as tail. Candidates off the chain (``LOBJ``
    bytes inside payloads) are never checked, so their garbage sizes are
    harmless.
    """
    if n < 16:
        if n >= 8 and buf.find(b"LOBJ", 0, 8) < 0:
            raise BlfFormatError("BLF 数据中找不到下一个对象（LOBJ 签名错位）")
        return np.empty(0, np.int64), 0
    first = np.flatnonzero(views.u8[: n - 3] == 0x4C)
    cand = first[views.u32[first] == _LOBJ]
    if cand.size == 0 or cand[0] > 4:
        if n >= 8:
            raise BlfFormatError("BLF 数据中找不到下一个对象（LOBJ 签名错位）")
        return np.empty(0, np.int64), 0
    sizes = views.u32[cand + 8].astype(np.int64)
    # A header cut off by the end of the data is the tail, not an object:
    # give it an end past the data so it neither fits nor chains onward.
    sizes[cand + 16 > n] = n + 16
    ends = cand + sizes
    succ = np.searchsorted(cand, ends, side="left")
    in_range = succ < cand.size
    gap_ok = np.zeros(cand.size, bool)
    gap_ok[in_range] = cand[succ[in_range]] - ends[in_range] <= 4
    simple = gap_ok & (succ == np.arange(1, cand.size + 1))
    breaks = np.flatnonzero(~simple)
    runs = []
    s = 0
    while True:
        j = int(breaks[np.searchsorted(breaks, s)])  # the last candidate is never simple
        runs.append((s, j + 1))
        if not gap_ok[j]:
            break
        if succ[j] <= j:
            raise BlfFormatError(f"BLF 对象尺寸无效（{int(sizes[j])} 字节）")
        s = int(succ[j])
    if len(runs) == 1 and runs[0][0] == 0:
        chain = slice(0, runs[0][1])
    else:
        chain = np.concatenate([np.arange(a, z) for a, z in runs])
    starts = cand[chain]
    ch_sizes = sizes[chain]
    ch_ends = ends[chain]
    # Headers cut off by the end of the data carry the placeholder size above.
    huge = np.flatnonzero((ch_sizes > max_object) & (starts + 16 <= n))
    if huge.size:
        raise BlfFormatError(
            f"BLF 对象尺寸无效（{int(ch_sizes[huge[0]]):,} 字节，超过上限 {int(max_object):,} 字节）")
    fits = ch_ends <= n
    nfit = int(np.argmin(fits)) if not fits.all() else fits.size
    small = np.flatnonzero(ch_sizes[:nfit] < 16)
    if small.size:
        raise BlfFormatError(f"BLF 对象尺寸无效（{int(ch_sizes[small[0]])} 字节）")
    starts = starts[:nfit]
    stop = int(ch_ends[nfit - 1]) if nfit else 0
    if nfit == fits.size and stop + 8 <= n and buf.find(b"LOBJ", stop, stop + 8) < 0:
        # Chain ended on its own and python-can's next search fails.
        raise BlfFormatError("BLF 数据中找不到下一个对象（LOBJ 签名错位）")
    return starts, stop


# The most a header plus fixed struct can need from an object's start.
_MAX_FIXED_BYTES = 40 + max(_STRUCT_SIZE.values())


def _cut_overrun(views, n, starts):
    """Drop the objects python-can would not parse yet; returns (starts, stop_at).

    ``stop_at`` is ``None`` when every object can be parsed; otherwise the
    start of the first object whose fixed struct runs past the data, where
    python-can stops (struct.error) and keeps the rest as tail. The next
    batch begins with that tail, so this is settled before the batch is
    decoded. Every object fits into the data (:func:`_walk`), so only those
    within ``_MAX_FIXED_BYTES`` of its end can be cut off.
    """
    first = int(np.searchsorted(starts, n - _MAX_FIXED_BYTES, side="right"))
    near = starts[first:]
    if near.size == 0:
        return starts, None
    hver = views.u16[near + 6]
    otype = views.u32[near + 12]
    needed = near + np.where(hver == 2, 40, 32)
    for kind, size in _STRUCT_SIZE.items():
        needed[otype == kind] += size
    known_header = (hver == 1) | (hver == 2)
    overrun = np.flatnonzero(known_header & (needed > n))
    if overrun.size == 0:
        return starts, None
    cut = first + int(overrun[0])
    return starts[:cut], int(starts[cut])


def _decode_objects(views, n, starts, start_ts, report):
    """Frames from the objects at ``starts`` (after :func:`_cut_overrun`), or ``None``.

    Runs on a pool thread: it touches nothing but its arguments, and
    ``report`` belongs to this batch alone.
    """
    if starts.size == 0:
        return None
    u8, u16, u32, u64 = views.u8, views.u16, views.u32, views.u64
    hver = u16[starts + 6]
    otype = u32[starts + 12]
    known_header = (hver == 1) | (hver == 2)
    payload_at = starts + np.where(hver == 2, 40, 32)
    unknown = int(np.count_nonzero(~known_header))
    report.unknown_header_versions += unknown
    classic = (otype == _CAN_MESSAGE) | (otype == _CAN_MESSAGE2)
    fd = otype == _CAN_FD_MESSAGE
    fd64 = otype == _CAN_FD_MESSAGE_64
    can = classic | fd | fd64
    if unknown:
        can &= known_header
    other = ~can & (otype != _CAN_ERROR_EXT)
    if unknown:
        other &= known_header
    if other.any():
        kinds, counts = np.unique(otype[other], return_counts=True)
        for kind, count in zip(kinds.tolist(), counts.tolist()):
            report.skipped_types[kind] = report.skipped_types.get(kind, 0) + count
    if not can.all():
        if not can.any():
            return None
        starts, payload_at = starts[can], payload_at[can]
        classic, fd, fd64 = classic[can], fd[can], fd64[can]
    any_classic, any_fd, any_fd64 = bool(classic.any()), bool(fd.any()), bool(fd64.any())
    only_fd64 = any_fd64 and not (any_classic or any_fd)

    flags = u32[starts + 16]
    ticks = u64[starts + 24]
    times = ticks.astype(np.float64) / np.where(flags == 1, 1e5, 1e9)
    wide = np.flatnonzero(ticks >= _EXACT_TICKS)
    for k in wide.tolist():
        factor = Decimal("1e-5") if flags[k] == 1 else Decimal("1e-9")
        times[k] = float(Decimal(int(ticks[k])) * factor)
    times += start_ts

    can_id = u32[payload_at + 4]
    if only_fd64:
        raw_channel = u8[payload_at].astype(np.int32)
        remote = (u32[payload_at + 12] & 0x0010) != 0
        lengths = u8[payload_at + 2].astype(np.int64)
        data_at = payload_at + 40
    else:
        raw_channel = np.where(fd64, u8[payload_at], u16[payload_at]).astype(np.int32)
        flag8 = u8[payload_at + 2]
        remote = (flag8 & 0x80) != 0
        if any_fd64:
            remote = np.where(fd64, (u32[payload_at + 12] & 0x0010) != 0, remote)
        lengths = np.where(classic, np.minimum(u8[payload_at + 3], 8), flag8).astype(np.int64)
        if any_fd:
            lengths = np.where(fd, np.minimum(u8[payload_at + 14], 64), lengths)
        data_at = payload_at + np.where(classic, 8, np.where(fd, 20, 40))
    stored = None  # bytes actually present, when an FD64 frame needs zero padding
    if any_fd64:
        sel = np.flatnonzero(fd64) if not only_fd64 else slice(None)
        f_start = starts[sel]
        ext_offset = u8[payload_at[sel] + 35].astype(np.int64)
        field_len = (np.where(ext_offset > 0, ext_offset, u32[f_start + 8].astype(np.int64))
                     - u16[f_start + 4].astype(np.int64) - 40)
        avail = np.clip(np.minimum(lengths[sel], field_len), 0, None)
        avail = np.minimum(avail, np.clip(n - data_at[sel], 0, None))
        if np.any(avail < lengths[sel]):
            stored = lengths.copy()
            stored[sel] = avail
    if remote.any():
        keep = ~remote
        times, raw_channel, can_id = times[keep], raw_channel[keep], can_id[keep]
        lengths, data_at = lengths[keep], data_at[keep]
        if stored is not None:
            stored = stored[keep]
    count = int(times.size)
    if count == 0:
        return None
    channel = raw_channel - 1
    if channel.max() > 32767 or channel.min() < -32768:
        raise BlfFormatError("BLF 通道号超出范围")
    width = int(lengths.max())
    lo = int(lengths.min())
    if width == 0:
        payload = np.empty(0, np.uint8)
    else:
        rows = views.rows(data_at, width)
        if stored is not None:
            report.fd64_padded += int(np.count_nonzero(stored < lengths))
            rows[np.arange(width) >= stored[:, None]] = 0
        payload = rows.reshape(-1) if lo == width else rows[np.arange(width) < lengths[:, None]]
    offsets = np.empty(count + 1, np.int64)
    offsets[0] = 0
    np.cumsum(lengths, out=offsets[1:])
    return CanFrameColumns(
        times=times,
        channels=channel.astype(np.int16),
        ids=can_id & np.uint32(0x1FFFFFFF),
        extended=(can_id & np.uint32(0x80000000)) != 0,
        lengths=lengths.astype(np.uint16),
        payload=payload,
        offsets=offsets,
    )


def _inflate(method, data, declared):
    if method == 2:
        try:
            # One byte past the declared size is enough to tell it was exceeded.
            inflated = zlib.decompressobj().decompress(data, declared + 1)
        except zlib.error as exc:
            raise BlfFormatError(f"BLF 容器数据损坏，无法解压（{exc}）") from exc
    elif method == 0:
        inflated = bytes(data)
    else:
        raise BlfFormatError(f"BLF 容器使用了未知的压缩方式（{method}）")
    if len(inflated) > declared:
        raise BlfFormatError(f"BLF 容器解压后超过声明大小（声明 {declared} 字节），文件已损坏")
    return inflated


def _emit(progress_callback, current, total):
    """Best-effort progress, same contract as ``blf_format._emit_progress``."""
    if not callable(progress_callback):
        return
    try:
        progress_callback(int(current), max(1, int(total)))
    except CanReadCancelled:
        raise
    except Exception:
        _LOG.debug("progress callback raised", exc_info=True)


def _containers(stream, report):
    """Top-level objects as python-can reads them; yields ``(method, data, position, declared)``."""
    while True:
        base = stream.read(_OBJ_BASE.size)
        if not base:
            return
        if len(base) < _OBJ_BASE.size:
            report.tail_bytes += len(base)
            return
        signature, _hsize, _hver, size, kind = _OBJ_BASE.unpack(base)
        if signature != b"LOBJ":
            raise BlfFormatError("BLF 对象签名错位（缺少 LOBJ）")
        if size < _OBJ_BASE.size:
            raise BlfFormatError(f"BLF 对象尺寸无效（{size} 字节）")
        body = stream.read(size - _OBJ_BASE.size)
        stream.read(size % 4)
        if kind != _LOG_CONTAINER:
            report.skipped_types[kind] = report.skipped_types.get(kind, 0) + 1
            continue
        if len(body) < _CONTAINER.size:
            report.tail_bytes += len(body) + _OBJ_BASE.size
            return
        method, declared = _CONTAINER.unpack_from(body)
        if method not in (0, 2):
            raise BlfFormatError(f"BLF 容器使用了未知的压缩方式（{method}）")
        if declared > _MAX_CONTAINER_BYTES:
            raise BlfFormatError(f"BLF 容器声明的解压大小无效（{declared} 字节），文件已损坏")
        yield method, memoryview(body)[_CONTAINER.size:], stream.tell(), declared


def _worker_threads():
    return max(1, min(_MAX_WORKERS, os.cpu_count() or 1))


def _failed(exc):
    """``exc`` as a result, so it is raised in its turn and not before.

    Reading runs ahead of decoding: an error found there waits in the queue
    behind the work for everything that precedes it in the file.
    """
    future = Future()
    future.set_exception(exc)
    return future


def _inflated(source, pool, cancelled):
    """Inflated containers of ``source`` in file order, as ``(future, position)``.

    Bounded read-ahead: enough containers to keep every thread busy, never
    the whole file, and never more than ``_INFLIGHT_BYTES`` of compressed
    plus declared inflated bytes.
    """
    max_inflight = 64 * _worker_threads()
    inflight = deque()
    inflight_bytes = 0
    held = None
    position = 0
    exhausted = False
    while True:
        while not exhausted and len(inflight) < max_inflight:
            if held is None:
                try:
                    held = next(source, None)
                except (BlfFormatError, OSError) as exc:
                    inflight.append((_failed(exc), position, 0))
                    exhausted = True
                    break
                if held is None:
                    exhausted = True
                    break
            method, data, position, declared = held
            cost = len(data) + declared
            if inflight and inflight_bytes + cost > _INFLIGHT_BYTES:
                break
            held = None
            inflight.append((pool.submit(_inflate, method, data, declared), position, cost))
            inflight_bytes += cost
        if not inflight:
            return
        cancelled()
        future, at, cost = inflight.popleft()
        inflight_bytes -= cost
        yield future, at


def _decode_batch(views, n, starts, start_ts):
    """Pool task: ``([(field, array), ...], report)`` of one batch.

    The batch's offsets are left out: the final offsets are rebuilt from the
    lengths, so only the kept columns stay alive.
    """
    report = _Report()
    columns = _decode_objects(views, n, starts, start_ts, report)
    kept = [] if columns is None else [(name, getattr(columns, name)) for name in _CHUNK_FIELDS]
    return kept, report


# Chunks from this size get pages of their own; below it a map costs more
# than it gives back.
_OWN_PAGES_BYTES = 64 << 10


def _own_pages(array):
    """``array`` copied to pages that go back to the system when it is dropped.

    A log's columns pass through hundreds of chunks. Freed to the allocator,
    those stay in the process: after :func:`_assemble_chunks` a 162 MB log
    was resident twice (587 instead of 437 MiB after the read, 779 instead of
    629 MiB at the decode's peak; macOS, 2026-12-29), and the resident size
    is what an import budget is enforced on. The copy costs about 27 ms.
    """
    if array.nbytes < _OWN_PAGES_BYTES:
        return array
    own = np.frombuffer(mmap.mmap(-1, array.nbytes), dtype=array.dtype)
    own[:] = array
    return own


class _BatchDecoder:
    """Cuts batches on the calling thread, decodes them on ``pool``, collects in file order.

    A batch starts with the tail of the one before, so :meth:`submit` finds
    the objects and the tail itself and only hands out the field decode.
    Charging the budget (a ContextVar), merging reports and raising errors
    all happen in :meth:`_collect`, on the calling thread, oldest batch first.
    """

    def __init__(self, pool, start_ts, report, budget, cancelled):
        # Per-batch column chunks, joined only at the end by ``_assemble_chunks``.
        self.chunks = {name: [] for name in _CHUNK_FIELDS}
        self.tail = b""
        self._pool = pool
        self._start_ts = start_ts
        self._report = report
        self._budget = budget
        self._cancelled = cancelled
        self._batches = deque()
        self._bytes = 0
        # One waiting batch keeps the threads busy while the next is walked.
        self._max_batches = _worker_threads() + 1

    def submit(self, pending, max_object):
        """Take the containers in ``pending`` (emptied); ``False`` when they are corrupt."""
        n = len(self.tail) + sum(map(len, pending))
        while self._batches and (len(self._batches) >= self._max_batches
                                 or self._bytes + n > _DECODE_BYTES):
            self._collect()
        joined = b"".join([self.tail, *pending, _PAD_BYTES])
        pending.clear()
        views = _Views(np.frombuffer(joined, dtype=np.uint8))
        try:
            starts, stop = _walk(joined, views, n, max_object)
        except BlfFormatError as exc:
            self.fail(exc)
            return False
        starts, stop_at = _cut_overrun(views, n, starts)
        if stop_at is not None:
            stop = stop_at
        self.tail = joined[stop:n]
        self._bytes += n
        self._batches.append(
            (self._pool.submit(_decode_batch, views, n, starts, self._start_ts), n))
        return True

    def fail(self, exc):
        """Queue an error found in the file behind the batches before it."""
        self._batches.append((_failed(exc), 0))

    def finish(self):
        while self._batches:
            self._collect()

    def _collect(self):
        self._cancelled()
        future, n = self._batches.popleft()
        kept, report = future.result()
        self._bytes -= n
        self._report.merge(report)
        if kept:
            self._budget.reserve(sum(array.nbytes for _name, array in kept),
                                 label="CAN retained frames")
            for name, array in kept:
                self.chunks[name].append(_own_pages(array))


def read_blf_columns(path, *, progress_callback=None, cancel_check=None,
                     batch_bytes=_BATCH_BYTES) -> CanFrameColumns:
    """Read a Vector BLF into :class:`CanFrameColumns` (python-can semantics).

    One small thread pool inflates the containers (zlib releases the GIL)
    and decodes the batches cut from them (numpy releases it for most of the
    work), while the calling thread reads the file and walks each batch.
    Results are consumed strictly in file order, and so are errors: of
    several, the one earliest in the file is raised.
    """
    from .import_limits import get_import_budget

    budget = get_import_budget()
    report = _Report()
    path = Path(path)
    total_bytes = max(1, path.stat().st_size)

    def cancelled():
        if callable(cancel_check) and cancel_check():
            raise CanReadCancelled("已取消读取 CAN 日志")

    with path.open("rb") as stream:
        raw_header = stream.read(_FILE_HEADER.size)
        if len(raw_header) < _FILE_HEADER.size:
            raise BlfFormatError("不是有效的 BLF 文件（文件头不完整）")
        header = _FILE_HEADER.unpack(raw_header)
        if header[0] != b"LOGG":
            raise BlfFormatError("不是有效的 BLF 文件（缺少 LOGG 签名）")
        start_ts = _systemtime_to_timestamp(header[14:22])
        stream.read(max(0, header[1] - _FILE_HEADER.size))
        _emit(progress_callback, 0, total_bytes)
        cancelled()
        last_progress = 0
        pending, pending_bytes = [], 0
        max_object = _MAX_OBJECT_BYTES
        pool = ThreadPoolExecutor(max_workers=_worker_threads(),
                                  thread_name_prefix="blf-read")
        try:
            decoder = _BatchDecoder(pool, start_ts, report, budget, cancelled)
            for future, position in _inflated(_containers(stream, report), pool, cancelled):
                try:
                    data = future.result()
                except (BlfFormatError, OSError) as exc:
                    # Corrupt from here on. What was read before it comes first.
                    if decoder.submit(pending, max_object):
                        decoder.fail(exc)
                    break
                max_object = max(max_object, 4 * len(data))
                pending.append(data)
                pending_bytes += len(data)
                if pending_bytes >= batch_bytes:
                    pending_bytes = 0
                    if not decoder.submit(pending, max_object):
                        break
                if position - last_progress >= (1 << 20):
                    last_progress = position
                    _emit(progress_callback, min(position, total_bytes - 1), total_bytes)
            else:
                cancelled()
                decoder.submit(pending, max_object)
            decoder.finish()
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    if b"LOBJ" in decoder.tail[:8]:
        report.tail_bytes += len(decoder.tail)
    scan_complete = not (report.tail_bytes or report.unknown_header_versions)
    columns = _assemble_chunks(decoder.chunks, report.warnings(), budget,
                               scan_complete=scan_complete)
    _emit(progress_callback, total_bytes, total_bytes)
    return columns


_CHUNK_FIELDS = ("times", "channels", "ids", "extended", "lengths", "payload")


def _assemble_chunks(chunks, warnings, budget, *, scan_complete):
    """Join per-batch column chunks without holding the columns twice.

    The ledger only grows, and the chunks are already charged batch by
    batch. Each final column is allocated once and filled chunk by chunk;
    every chunk is dropped as soon as it is copied, so each frame lives in
    its chunk or in the final column, never both, except the one chunk
    being copied. What is alive beyond the charged chunks is therefore the
    new offsets column plus, at most, the largest single chunk, and that is
    what is charged here. (The old ``concatenate(parts)`` kept every part
    until the whole result existed and charged the full total a second time.)
    """
    count = sum(array.size for array in chunks["times"])
    if count == 0:
        return CanFrameColumns.empty(warnings)
    several = len(chunks["times"]) > 1
    copy_transient = max(array.nbytes for arrays in chunks.values() for array in arrays) \
        if several else 0
    budget.reserve(8 * (count + 1) + copy_transient, label="CAN retained frames (assembly)")
    final = {}
    for name in _CHUNK_FIELDS:
        arrays = chunks[name]
        if len(arrays) == 1:
            final[name] = arrays.pop()
            continue
        out = np.empty(sum(array.size for array in arrays), dtype=arrays[0].dtype)
        arrays.reverse()
        at = 0
        while arrays:
            array = arrays.pop()
            out[at:at + array.size] = array
            at += array.size
            del array
        final[name] = out
    offsets = np.empty(count + 1, np.int64)
    offsets[0] = 0
    np.cumsum(final["lengths"], out=offsets[1:])
    return CanFrameColumns(**final, offsets=offsets, warnings=tuple(warnings),
                           scan_complete=scan_complete)


# ---------------------------------------------------------------------------
# Scan summary (spec D2 / plan T3)
# ---------------------------------------------------------------------------

# 2: the id histogram, overlap and samples are keyed by frame key (id plus
# the extended bit, multi-DBC plan T1), not by bare arbitration id.
_SUMMARY_SCHEMA = 2
_COLUMN_FIELDS = ("times", "channels", "ids", "extended", "lengths", "payload", "offsets")


@dataclass(frozen=True, eq=False)
class CanLogSummary:
    """Everything the DBC probe needs from one CAN log, a few hundred KB.

    ``_probe_blf_dbc_frames`` only reads the full id histogram and two
    bounded samples (statistical and discovery), so probing a summary gives
    the same :class:`~mf4_analyzer.io.blf_format.BlfDbcProbe` without moving
    the frames between processes. ``discovery`` already excludes rows that
    are in ``statistical``, as the probe does. ``fingerprint`` is
    ``(size, st_mtime_ns)`` of the file that was scanned. ``payload_bytes``
    is the payload column's size, so the probe can estimate what the decode
    read will retain (:func:`column_bytes`, follow-up plan T5).

    ``id_values`` / ``id_counts`` are the histogram of **frame keys**
    (arbitration id plus the extended bit,
    :func:`~mf4_analyzer.io.dbc_set.frame_keys`), and ``channel_id_overlap``
    is keyed the same way (multi-DBC plan T1).
    """

    total_frames: int
    id_values: np.ndarray
    id_counts: np.ndarray
    statistical: CanFrameColumns
    discovery: CanFrameColumns
    channel_id_overlap: tuple = ()
    warnings: tuple[str, ...] = ()
    fingerprint: tuple[int, int] = (0, 0)
    payload_bytes: int = 0
    scan_complete: bool = True
    minimum_payload_bytes: int | None = None
    # The interactive parent binds this to the scan it started. A child-side
    # summary never supplies it across the wire.
    source_snapshot: tuple[int, int, int, int] | None = None
    asc_counts: dict[str, int] | None = None

    def __post_init__(self):
        object.__setattr__(self, "total_frames", int(self.total_frames))
        object.__setattr__(self, "payload_bytes", int(self.payload_bytes))
        counts = self.asc_counts
        if counts is not None:
            if (not isinstance(counts, dict) or counts.keys() != set(ASC_RECORD_KINDS)
                    or any(type(n) is not int or n < 0 for n in counts.values())
                    or sum(counts[key] for key in ASC_FRAME_KINDS) != self.total_frames):
                raise ValueError("ASC 记录分类与帧数不一致")
            object.__setattr__(self, "asc_counts", counts.copy())
        if self.payload_bytes < 0:
            raise ValueError("CAN payload size is negative")
        if (self.minimum_payload_bytes is not None
                and (type(self.minimum_payload_bytes) is not int
                     or not 0 <= self.minimum_payload_bytes <= np.iinfo(np.uint16).max)):
            raise ValueError("CAN minimum payload size is invalid")
        object.__setattr__(self, "id_values", _readonly(np.asarray(self.id_values, np.uint32)))
        object.__setattr__(self, "id_counts", _readonly(np.asarray(self.id_counts, np.int64)))
        if self.id_values.shape != self.id_counts.shape or self.id_values.ndim != 1:
            raise ValueError("CAN id histogram is inconsistent")
        if int(self.id_counts.sum()) != self.total_frames:
            raise ValueError("CAN id histogram does not add up to the frame count")
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))
        object.__setattr__(self, "fingerprint", tuple(int(x) for x in self.fingerprint))
        object.__setattr__(self, "channel_id_overlap", tuple(
            (int(aid), tuple(int(c) for c in chans)) for aid, chans in self.channel_id_overlap))

    def channels_for(self, key) -> tuple:
        """0-based channels ``key`` was seen on, for diagnostics.

        Exact for keys on several channels (``channel_id_overlap``);
        otherwise the channel of the key's sampled frames (every key's first
        frame is in the samples up to the discovery cap), or ``()``.
        """
        key = int(key)
        for overlap_key, channels in self.channel_id_overlap:
            if overlap_key == key:
                return channels
        found = set()
        for sample in (self.statistical, self.discovery):
            if len(sample):
                found.update(sample.channels[sample.keys == key].tolist())
        return tuple(sorted(int(c) for c in found))

    def to_transport(self) -> dict:
        """Plain dict / tuple / ndarray tree for the import transport."""
        def cols(c):
            return {name: np.asarray(getattr(c, name)) for name in _COLUMN_FIELDS}

        return {
            "schema": _SUMMARY_SCHEMA,
            "total_frames": self.total_frames,
            "id_values": np.asarray(self.id_values),
            "id_counts": np.asarray(self.id_counts),
            "statistical": cols(self.statistical),
            "discovery": cols(self.discovery),
            "channel_id_overlap": [[aid, list(chans)] for aid, chans in self.channel_id_overlap],
            "warnings": list(self.warnings),
            "fingerprint": list(self.fingerprint),
            "payload_bytes": self.payload_bytes,
            "scan_complete": self.scan_complete,
            "minimum_payload_bytes": self.minimum_payload_bytes,
            **({"asc_counts": self.asc_counts.copy()} if self.asc_counts is not None else {}),
        }

    @classmethod
    def from_transport(cls, value) -> "CanLogSummary":
        """Rebuild and validate a summary that crossed a process boundary."""
        if not isinstance(value, dict) or value.get("schema") != _SUMMARY_SCHEMA:
            raise ValueError("CAN 日志扫描结果格式无效")

        def cols(raw):
            if not isinstance(raw, dict) or set(raw) != set(_COLUMN_FIELDS):
                raise ValueError("CAN 日志扫描样本格式无效")
            for name in _COLUMN_FIELDS:
                if type(raw[name]) is not np.ndarray:
                    raise ValueError(f"CAN 日志扫描样本字段 {name} 不是数组")
            return CanFrameColumns(**{name: raw[name] for name in _COLUMN_FIELDS})

        def ints(raw, name):
            if type(raw) is not np.ndarray or raw.dtype.kind not in "iu":
                raise ValueError(f"CAN 日志扫描字段 {name} 无效")
            return raw

        overlap = value.get("channel_id_overlap", [])
        warnings = value.get("warnings", [])
        fingerprint = value.get("fingerprint")
        if (type(value.get("total_frames")) is not int
                or not isinstance(overlap, (list, tuple))
                or not all(isinstance(w, str) for w in warnings)
                or not isinstance(fingerprint, (list, tuple)) or len(fingerprint) != 2
                or not all(type(x) is int for x in fingerprint)
                or type(value.get("payload_bytes")) is not int
                or type(value.get("scan_complete", False)) is not bool):
            raise ValueError("CAN 日志扫描结果字段无效")
        return cls(
            total_frames=value["total_frames"],
            id_values=ints(value["id_values"], "id_values"),
            id_counts=ints(value["id_counts"], "id_counts"),
            statistical=cols(value["statistical"]),
            discovery=cols(value["discovery"]),
            channel_id_overlap=tuple((aid, tuple(chans)) for aid, chans in overlap),
            warnings=tuple(warnings),
            fingerprint=tuple(fingerprint),
            payload_bytes=value["payload_bytes"],
            scan_complete=value.get("scan_complete", False),
            minimum_payload_bytes=value.get("minimum_payload_bytes"),
            asc_counts=value.get("asc_counts"),
        )


def file_fingerprint(path) -> tuple[int, int]:
    stat = Path(path).stat()
    return int(stat.st_size), int(stat.st_mtime_ns)


# Rows per chunk for the summary's id tables and discovery rows. Whole-array
# ``np.unique`` on int64 (id, channel) keys and ``return_index`` sorts cost
# ~24 bytes per frame of temporaries: the 8.7 M-frame L036 scan peaked at
# 609 MB working set against 361 MB reserved (474 MB with chunks). Per chunk
# the temporaries stay at a few MB; only the small per-chunk uniques are kept.
_SCAN_CHUNK_ROWS = 1 << 16
# Ids listed by name in the one cross-channel warning line; the rest are counted.
_OVERLAP_LISTED = 10


def _chunks(size):
    step = max(1, int(_SCAN_CHUNK_ROWS))
    for lo in range(0, int(size), step):
        yield lo, lo + step


def first_rows_per_id(ids, cap, extended=None) -> tuple:
    """Row of the first frame of every id, in row order, at most ``cap``.

    Same result as ``np.sort(np.unique(ids, return_index=True)[1])[:cap]``.
    Chunks are visited in row order, so an id's first chunk holds its first
    row, and once ``cap`` rows are known no later chunk can displace them.
    With ``extended`` the ids are turned into frame keys chunk by chunk, so
    standard and extended frames of one id count separately.
    """
    from .dbc_set import frame_keys

    seen = set()
    rows = []
    for lo, hi in _chunks(ids.size):
        chunk = ids[lo:hi] if extended is None else frame_keys(ids[lo:hi], extended[lo:hi])
        values, first = np.unique(chunk, return_index=True)
        for value, row in zip(values.tolist(), first.tolist()):
            if value not in seen:
                seen.add(value)
                rows.append(lo + row)
        if len(rows) >= cap:
            break
    rows.sort()
    return tuple(rows[:cap])


def _merge_unique(parts):
    return np.unique(np.concatenate(parts)) if len(parts) > 1 else parts[0]


def _id_tables(columns):
    """``(key_values, key_counts, pairs)`` of ``columns``, built chunk by chunk.

    Values are frame keys (:func:`~mf4_analyzer.io.dbc_set.frame_keys`).
    ``pairs`` are the sorted unique ``key << 16 | (channel & 0xFFFF)``
    values, or ``None`` when every frame is on one channel (no overlap
    possible).
    """
    from .dbc_set import frame_keys

    n = len(columns)
    if n == 0:
        return np.empty(0, np.uint32), np.empty(0, np.int64), None
    with_pairs = int(columns.channels.min()) != int(columns.channels.max())
    values, counts, pairs = [], [], []
    bound = 4 * max(1, int(_SCAN_CHUNK_ROWS))
    for lo, hi in _chunks(n):
        ids = frame_keys(columns.ids[lo:hi], columns.extended[lo:hi])
        chunk_values, chunk_counts = np.unique(ids, return_counts=True)
        values.append(chunk_values)
        counts.append(chunk_counts.astype(np.int64))
        if with_pairs:
            key = ids.astype(np.int64)
            key <<= 16
            key |= columns.channels[lo:hi].astype(np.int64) & 0xFFFF
            pairs.append(np.unique(key))
            del key
            if sum(part.size for part in pairs) > bound:
                pairs = [_merge_unique(pairs)]
        if sum(part.size for part in values) > bound:
            merged_values, merged_counts = _merge_counts(values, counts)
            values, counts = [merged_values], [merged_counts]
    id_values, id_counts = _merge_counts(values, counts)
    return id_values, id_counts, (_merge_unique(pairs) if with_pairs else None)


def _merge_counts(values, counts):
    if len(values) == 1:
        return values[0], counts[0]
    merged, inverse = np.unique(np.concatenate(values), return_inverse=True)
    total = np.zeros(merged.size, np.int64)
    np.add.at(total, inverse.reshape(-1), np.concatenate(counts))
    return merged, total


def _overlap_from_pairs(pairs) -> tuple:
    if pairs is None or not pairs.size:
        return ()
    ids = pairs >> 16
    chans = (pairs & 0xFFFF).astype(np.int16)
    out = []
    unique_ids, starts, counts = np.unique(ids, return_index=True, return_counts=True)
    for aid, start, count in zip(unique_ids.tolist(), starts.tolist(), counts.tolist()):
        if count > 1:
            out.append((int(aid), tuple(int(c) for c in chans[start:start + count])))
    return tuple(out)


def channel_id_overlap(columns) -> tuple:
    """Arbitration ids seen on more than one channel (spec D4)."""
    return _overlap_from_pairs(_id_tables(columns)[2])


def overlap_warning(overlap, *, raw=False) -> str | None:
    """One diagnostic line for every frame key seen on several channels (spec D4).

    Lists the first ``_OVERLAP_LISTED`` ids with their 1-based channels and
    states the total, so a log with hundreds of shared ids stays one line.
    """
    if not overlap:
        return None
    from .dbc_set import format_key

    listed = "、".join(
        f"{format_key(aid)}（通道 {'、'.join(str(c + 1) for c in chans)}）"
        for aid, chans in overlap[:_OVERLAP_LISTED])
    more = len(overlap) - _OVERLAP_LISTED
    suffix = f" 等，另有 {more} 个未列出" if more > 0 else ""
    mode = "报文 ID 合并显示原始字节" if raw else "同一 DBC 合并解码"
    return (f"{len(overlap)} 个 ID 出现在多个通道，当前按{mode}："
            f"{listed}{suffix}")


def summarize_columns(columns, path=None, *, fingerprint=None) -> CanLogSummary:
    """Scan summary with exactly the samples ``_probe_blf_dbc_frames`` would take."""
    from .blf_format import _discovery_probe_indices, _statistical_probe_indices

    statistical = np.asarray(_statistical_probe_indices(columns), dtype=np.int64)
    in_statistical = set(statistical.tolist())
    discovery = np.asarray(
        [i for i in _discovery_probe_indices(columns) if i not in in_statistical], dtype=np.int64)
    id_values, id_counts, pairs = _id_tables(columns)
    overlap = _overlap_from_pairs(pairs)
    warnings = list(columns.warnings)
    line = overlap_warning(overlap)
    if line:
        warnings.append(line)
    if fingerprint is None:
        fingerprint = file_fingerprint(path) if path is not None else (0, 0)
    return CanLogSummary(
        total_frames=len(columns),
        id_values=id_values,
        id_counts=id_counts,
        statistical=columns.take(statistical),
        discovery=columns.take(discovery),
        channel_id_overlap=overlap,
        warnings=tuple(warnings),
        fingerprint=fingerprint,
        payload_bytes=int(columns.payload.size),
        scan_complete=columns.scan_complete,
        asc_counts=columns.asc_counts,
        minimum_payload_bytes=int(columns.lengths.min()) if len(columns) else None,
    )
