"""CANoe ASC (Vector CAN text log) sniffing and frame reading.

``.asc`` is also used for generic tabular ASCII in this project. Evidence-based
sniffing keeps the two formats on separate paths: a hit here means the BLF/CAN
decode chain; a miss falls through to ``ascii_format`` / ``load_ascii``.
"""
from __future__ import annotations

import inspect
import logging
import re
from array import array
from dataclasses import dataclass
from pathlib import Path

from ._asc_records import AscFormatError, fd_direction_first, parse_record
from .blf_format import _emit_progress
from .can_frames import _CanFrameBudget
from .import_limits import ImportResourceError

_LOG = logging.getLogger(__name__)

_CANOE_BASE_RE = re.compile(
    r"^base\s+(hex|dec)\s+timestamps\s+(absolute|relative)\b",
    re.IGNORECASE,
)
_SNIFF_BYTES = 8192
_SNIFF_MAX_LINES = 64
_RELATIVE_WARNING = "文件声明为相对时间，当前按行内数值直接使用，时间轴可能不正确"
# Retained bytes per frame while the columns grow: time f8, id u4, channel
# i2, extended flag and u2 length (17 B) plus the payload. ``array`` and
# ``bytearray`` over-allocate by at most about 1/8 while growing, and the
# int64 offset column (8 B per frame) is built when the columns are handed
# over. An 8-byte classic frame costs 37 B (spec 2026-12-10 D5, 2026-12-11).
_COLUMN_FRAME_BYTES = 17
_OFFSET_FRAME_BYTES = 8


def _retained_frame_bytes(payload_length):
    grown = _COLUMN_FRAME_BYTES + payload_length
    return grown + (grown + 7) // 8 + _OFFSET_FRAME_BYTES


_ID_TYPECODE = "I" if array("I").itemsize == 4 else "L"
# A bounded retry must never let one physical text record consume the scan's
# memory. Real CANoe frame records are far shorter than this.
_MAX_STATISTICS_LINE = 1 << 20


class _AscStatisticsText:
    def __init__(self, stream):
        self.stream = stream

    def __iter__(self):
        return self

    def __next__(self):
        line = self.stream.readline(_MAX_STATISTICS_LINE + 1)
        if len(line) > _MAX_STATISTICS_LINE:
            raise ImportResourceError("ASC statistics record", len(line), _MAX_STATISTICS_LINE)
        if not line:
            raise StopIteration
        return line


class AscParseCancelled(RuntimeError):
    """Raised when ``cancel_check`` trips before an ASC result is delivered."""

    def __init__(self, outcome=None):
        super().__init__("CANoe ASC 解析已取消")
        self.outcome = outcome


class _AscColumnBuilder:
    """Growable parallel columns; ``finish`` hands their buffers to numpy without a copy.

    Frames go straight in here instead of a ``(timestamp, id, bytes)`` tuple
    list, which held several times the bytes of the finished columns.
    """

    __slots__ = ("times", "ids", "channels", "extended", "lengths", "payload")

    def __init__(self):
        self.times = array("d")
        self.ids = array(_ID_TYPECODE)
        self.channels = array("h")
        self.extended = bytearray()
        self.lengths = array("H")
        self.payload = bytearray()

    def __len__(self):
        return len(self.times)

    def append(self, timestamp, aid, payload, channel, extended):
        self.times.append(timestamp)
        self.ids.append(aid)
        self.channels.append(channel)
        self.extended.append(1 if extended else 0)
        self.lengths.append(len(payload))
        self.payload += payload

    def finish(self, warnings=(), *, scan_complete=True, asc_counts=None):
        import numpy as np

        from .can_columns import CanFrameColumns

        lengths = np.frombuffer(self.lengths, dtype=np.uint16)
        offsets = np.zeros(lengths.size + 1, dtype=np.int64)
        np.cumsum(lengths, out=offsets[1:])
        return CanFrameColumns(
            times=np.frombuffer(self.times, dtype=np.float64),
            channels=np.frombuffer(self.channels, dtype=np.int16),
            ids=np.frombuffer(self.ids, dtype=np.uint32),
            extended=np.frombuffer(self.extended, dtype=np.bool_),
            lengths=lengths,
            payload=np.frombuffer(self.payload, dtype=np.uint8),
            offsets=offsets,
            warnings=tuple(warnings), scan_complete=scan_complete, asc_counts=asc_counts,
        )


class _AscSummaryCounts:
    def __init__(self, budget, cap):
        from .dbc_set import frame_key

        self.budget = budget
        self.cap = cap
        self.frame_key = frame_key
        self.counts = {}
        self.channels = {}
        self.discovery = []
        self.frames = self.payload_bytes = 0
        self.minimum_payload_bytes = None

    def __len__(self):
        return self.frames

    def append(self, timestamp, aid, payload, channel, extended):
        key = self.frame_key(aid, extended)
        if key not in self.counts:
            # Two map entries, their numeric objects, a channel set, and
            # (for the first keys) a retained discovery row index.
            self.budget.reserve(512, label="ASC statistics frame keys")
            self.counts[key] = 0
            self.channels[key] = set()
            if len(self.discovery) < self.cap:
                self.discovery.append(self.frames)
        if channel not in self.channels[key]:
            self.budget.reserve(128, label="ASC statistics key/channel pairs")
            self.channels[key].add(channel)
        self.counts[key] += 1
        self.frames += 1
        length = len(payload)
        self.payload_bytes += length
        if self.minimum_payload_bytes is None or length < self.minimum_payload_bytes:
            self.minimum_payload_bytes = length


class _AscSummarySamples:
    def __init__(self, budget, statistical, discovery):
        self.budget = budget
        self.statistical = _AscColumnBuilder()
        self.discovery = _AscColumnBuilder()
        self._stat_rows = iter(statistical)
        self._discovery_rows = iter(discovery)
        self._next_stat = next(self._stat_rows, -1)
        self._next_discovery = next(self._discovery_rows, -1)
        self.frames = 0

    def __len__(self):
        return self.frames

    def append(self, timestamp, aid, payload, channel, extended):
        sample = None
        if self.frames == self._next_stat:
            sample = self.statistical
            self._next_stat = next(self._stat_rows, -1)
        elif self.frames == self._next_discovery:
            sample = self.discovery
            self._next_discovery = next(self._discovery_rows, -1)
        if sample is not None:
            self.budget.reserve(_retained_frame_bytes(len(payload)), label="ASC statistics sample bytes")
            sample.append(timestamp, aid, payload, channel, extended)
        self.frames += 1


def scan_asc_statistics(path, *, fingerprint, progress_callback=None, cancel_check=None):
    """Match the ordinary histogram and exact probe samples in bounded space.

    This retry does a count pass and then reads the exact positions chosen by
    the existing probe policy. The normal one-pass scan stays unchanged.
    """
    import numpy as np

    from .blf_format import _PROBE_DECODE_CAP, _statistical_probe_indices
    from .can_columns import CanLogSummary, file_fingerprint, overlap_warning
    from .import_limits import get_import_budget

    cap = _PROBE_DECODE_CAP
    budget = get_import_budget()
    starts = read_asc_outcome(
        path, lambda percent, _total: _emit_progress(progress_callback, percent, 200),
        cancel_check=cancel_check, _builder_factory=lambda: _AscSummaryCounts(budget, cap),
    )
    counts = starts.columns
    if not len(counts):
        return CanLogSummary(0, np.array([], np.uint32), np.array([], np.int64),
                             _AscColumnBuilder().finish(), _AscColumnBuilder().finish(),
                             fingerprint=fingerprint)
    budget.reserve(192 * min(cap, len(counts)), label="ASC statistics sample positions")
    statistical = _statistical_probe_indices(counts)
    in_statistical = set(statistical)
    discovery = tuple(row for row in counts.discovery if row not in in_statistical)
    del in_statistical
    ends = read_asc_outcome(
        path, lambda percent, _total: _emit_progress(progress_callback, 100 + min(percent, 99), 200),
        cancel_check=cancel_check,
        _builder_factory=lambda: _AscSummarySamples(budget, statistical, discovery),
    )
    samples = ends.columns
    if (starts.counts != ends.counts or starts.warnings != ends.warnings
            or starts.scan_complete != ends.scan_complete or len(counts) != len(samples)
            or len(samples.statistical) != len(statistical) or len(samples.discovery) != len(discovery)
            or file_fingerprint(path) != fingerprint):
        raise ValueError("CANoe ASC 日志在统计期间发生变化，请重新打开。")
    keys = sorted(counts.counts)
    overlap = tuple((key, tuple(sorted(counts.channels[key]))) for key in keys
                    if len(counts.channels[key]) > 1)
    overlap_note = overlap_warning(overlap)
    warnings = starts.warnings + ((overlap_note,) if overlap_note else ())
    summary = CanLogSummary(
        len(counts), np.asarray(keys, dtype=np.uint32),
        np.asarray([counts.counts[key] for key in keys], dtype=np.int64),
        samples.statistical.finish(starts.warnings, scan_complete=starts.scan_complete),
        samples.discovery.finish(starts.warnings, scan_complete=starts.scan_complete),
        channel_id_overlap=overlap, scan_complete=starts.scan_complete,
        warnings=warnings, fingerprint=fingerprint, payload_bytes=counts.payload_bytes,
        minimum_payload_bytes=counts.minimum_payload_bytes, asc_counts=starts.counts,
    )
    _raise_if_cancelled(cancel_check)
    _emit_progress(progress_callback, 200, 200)
    return summary


@dataclass(frozen=True)
class AscParseOutcome:
    """One pass over the log, keeping either columns or bounded statistics."""

    columns: object
    counts: dict[str, int]
    warnings: tuple[str, ...]
    scan_complete: bool

    @property
    def frames(self) -> tuple:
        return tuple(self.columns)

    @property
    def channels(self) -> tuple:
        return tuple(self.columns.channels.tolist())

    @property
    def extended(self) -> tuple:
        return tuple(self.columns.extended.tolist())

    @property
    def frame_count(self) -> int:
        return len(self.columns)


def sniff_canoe_asc(path) -> bool:
    """Return True when ``path`` looks like a CANoe CAN bus text log.

    Reads at most the first 8 KiB / ~64 lines and looks for the mandatory
    ``base hex|dec timestamps absolute|relative`` header line. Any IO or
    decode failure returns False so callers can fall back to tabular ASCII
    without introducing a new failure mode.
    """
    try:
        with open(path, "rb") as fh:
            raw = fh.read(_SNIFF_BYTES)
    except (OSError, TypeError, ValueError):
        return False
    if not raw:
        return False
    text = raw.decode("ascii", errors="replace")
    for index, line in enumerate(text.splitlines()):
        if index >= _SNIFF_MAX_LINES:
            break
        if _CANOE_BASE_RE.match(line.lstrip()):
            return True
    return False


def _raise_if_cancelled(cancel_check):
    if cancel_check is not None and cancel_check():
        raise AscParseCancelled()


def _progress_callback(callback):
    """Probe once, never retry an exception raised inside a callback."""
    if not callable(callback):
        return None
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        pass  # Opaque callable: retain the historical three-argument form.
    else:
        try:
            signature.bind(0, 100, "读取 CAN 帧")
        except TypeError:
            return callback
    return lambda current, total: callback(current, total, "读取 CAN 帧")


def read_asc_outcome(fp, progress_callback=None, *, cancel_check=None, _builder_factory=None):
    """Stream every source line once. Only a recoverable unfinished EOF may be dropped."""
    from .can_columns import ASC_RECORD_KINDS

    progress = _progress_callback(progress_callback)
    _emit_progress(progress, 0, 100)
    _raise_if_cancelled(cancel_check)
    total_bytes = max(Path(fp).stat().st_size, 1) if progress else 1
    bytes_seen = reported = retained_bytes = 0
    bounded = _builder_factory is not None
    builder = _builder_factory() if bounded else _AscColumnBuilder()
    budget = None if bounded else _CanFrameBudget()
    counts = dict.fromkeys(ASC_RECORD_KINDS, 0)
    base, time_mode = 16, None  # Headerless legacy reads cannot authorize ID-first FD.
    warnings = []
    complete = True
    with open(fp, "r", encoding="ascii", errors="replace", newline="") as stream:
        lines = _AscStatisticsText(stream) if bounded else stream
        for number, raw in enumerate(lines, 1):
            if cancel_check is not None:
                _raise_if_cancelled(cancel_check)
            if progress:
                bytes_seen += len(raw)
                if number % 512 == 0:
                    percent = min(99, bytes_seen * 100 // total_bytes)
                    if percent > reported:
                        _emit_progress(progress, percent, 100)
                        reported = percent
            if raw.lstrip().startswith("//"):
                continue
            tokens = raw.split()
            if not tokens:
                continue
            if tokens[0][0].isalpha():
                word = tokens[0].lower()
                if word == "base":
                    header = _CANOE_BASE_RE.match(raw.lstrip())
                    if header is None or (time_mode is None and len(builder)):
                        raise AscFormatError(
                            f"第 {number} 行 ASC 文件头无效。请在数据前声明 "
                            "base hex 或 dec，以及 timestamps absolute 或 relative。"
                        )
                    base = 16 if header[1].lower() == "hex" else 10
                    time_mode = header[2].lower()
                    if time_mode == "relative" and _RELATIVE_WARNING not in warnings:
                        warnings.append(_RELATIVE_WARNING)
                    continue
                if (word in ("date", "begin", "end", "internal", "no")
                        and len(tokens) > 1 and not tokens[1].isdecimal()
                        and tokens[1].lower() != "canfd"):
                    continue
            try:
                record = parse_record(tokens, base, time_mode, trailing_space=raw[-1].isspace())
            except AscFormatError as exc:
                # With newline="" only the final physical line can lack a terminator.
                if exc.incomplete and not raw.endswith(("\r", "\n")) and len(builder):
                    complete = False
                    warnings.append(f"文件尾有不完整的记录（第 {number} 行），已忽略")
                    break
                raise AscFormatError(
                    f"第 {number} 行 {exc}请检查 ASC 导出格式及文件是否完整。"
                ) from exc
            if isinstance(record, str):
                counts[record] += 1
                continue
            kind = "classic"
            if tokens[1].lower() == "canfd":
                kind = "fd_direction_first" if fd_direction_first(tokens[3]) else "fd_id_first"
            counts[kind] += 1
            if budget is not None:
                retained_bytes += _retained_frame_bytes(len(record[2]))
                budget.admit(retained_bytes)
            builder.append(*record)

    _raise_if_cancelled(cancel_check)
    if budget is not None:
        budget.flush()
        builder = builder.finish(warnings, scan_complete=complete, asc_counts=counts)
    outcome = AscParseOutcome(builder, counts, tuple(warnings), complete)
    _raise_if_cancelled(cancel_check)
    _emit_progress(progress, 100, 100)
    return outcome


def attach_asc_diagnostics(metadata, summary):
    """Carry final scan facts, without counting DBC samples as decoded frames."""
    from .can_columns import overlap_warning
    from .import_diagnostics import make_import_issue, set_import_diagnostics

    if summary.asc_counts is None:
        return
    overlap = overlap_warning(summary.channel_id_overlap)
    issues = []
    for index, message in enumerate(summary.warnings):
        if message == overlap:
            if metadata.get("can_decode_mode") == "raw":
                message = overlap_warning(summary.channel_id_overlap, raw=True)
                metadata["warnings"][index] = message
            issues.append(make_import_issue("asc_channel_overlap", message))
        elif message == _RELATIVE_WARNING:
            issues.append(make_import_issue("asc_relative_time", message))
        elif not summary.scan_complete:
            issues.append(make_import_issue("asc_incomplete_tail", message,
                                            severity="partial", action="skipped"))
    set_import_diagnostics(
        metadata, issues, asc_counts=summary.asc_counts,
        asc_frames=summary.total_frames, asc_overlaps=len(summary.channel_id_overlap),
        asc_truncated=not summary.scan_complete,
    )


def _read_asc_frames(
    fp, progress_callback=None, *, cancel_check=None, warning_callback=None,
):
    """Legacy tuple-list interface for callers that do not consume columns."""
    outcome = read_asc_outcome(fp, progress_callback, cancel_check=cancel_check)
    if callable(warning_callback):
        for warning in outcome.warnings:
            try:
                warning_callback(warning)
            except Exception:
                _LOG.debug("asc warning_callback raised", exc_info=True)
    return list(outcome.frames)
