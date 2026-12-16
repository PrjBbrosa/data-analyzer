"""CANoe ASC (Vector CAN text log) sniffing and frame reading.

``.asc`` is also used for generic tabular ASCII in this project. Evidence-based
sniffing keeps the two formats on separate paths: a hit here means the BLF/CAN
decode chain; a miss falls through to ``ascii_format`` / ``load_ascii``.

``can`` stays lazily imported so importing this module never requires the
optional CAN stack.
"""
from __future__ import annotations

import inspect
import logging
import re
from array import array
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from ..diagnostics import throttled
from .blf_format import _emit_progress, _sample_reader_byte_progress
from .can_frames import _CanFrameBudget
from .import_limits import ImportResourceError

_LOG = logging.getLogger(__name__)

_CANOE_BASE_RE = re.compile(
    r"^base\s+(hex|dec)\s+timestamps\s+(absolute|relative)\b",
    re.IGNORECASE,
)
_SNIFF_BYTES = 8192
_SNIFF_MAX_LINES = 64
_PREFLIGHT_BYTES = _SNIFF_BYTES
_PREFLIGHT_MAX_LINES = _SNIFF_MAX_LINES
# Real CANoe ASC mixes CAN frames with denser SV lines; ~128 B/msg is a
# conservative hint so synthetic progress stays behind EOF until the final emit.
_ASC_BYTES_PER_FRAME_HINT = 128

ASC_BACKEND_FAST = "fast"
ASC_BACKEND_PYTHON_CAN = "python-can"
ASC_PHASE_PREFLIGHT = "预检"
ASC_PHASE_FAST = "快速解析"
ASC_PHASE_FALLBACK = "兼容解析重试"
_WORK_PERCENT_MAX = 99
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
_PREFLIGHT_PERCENT_MAX = 2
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

    def tell(self):
        return self.stream.tell()

    def close(self):
        self.stream.close()


class AscFallbackReason(str, Enum):
    """Why the fast parser handed the file to python-can."""

    UNSUPPORTED_SYNTAX = "unsupported_syntax"
    FAST_READ_FAILED = "fast_read_failed"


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

    def finish(self, warnings=()):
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
            warnings=tuple(warnings),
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

    def finish(self, warnings=()):
        return self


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

    def finish(self, warnings=()):
        return self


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
        path, lambda percent, _total: _emit_progress(progress_callback, 100 + percent, 200),
        cancel_check=cancel_check,
        _builder_factory=lambda: _AscSummarySamples(budget, statistical, discovery),
    )
    samples = ends.columns
    if (starts.backend != ends.backend or len(counts) != len(samples)
            or len(samples.statistical) != len(statistical) or len(samples.discovery) != len(discovery)
            or file_fingerprint(path) != fingerprint):
        raise ValueError("CANoe ASC 日志在统计期间发生变化，请重新打开。")
    keys = sorted(counts.counts)
    overlap = tuple((key, tuple(sorted(counts.channels[key]))) for key in keys
                    if len(counts.channels[key]) > 1)
    warnings = tuple(warning for warning in (starts.warning, overlap_warning(overlap)) if warning)
    return CanLogSummary(
        len(counts), np.asarray(keys, dtype=np.uint32),
        np.asarray([counts.counts[key] for key in keys], dtype=np.int64),
        samples.statistical.finish(warnings[:1] if starts.warning else ()),
        samples.discovery.finish(warnings[:1] if starts.warning else ()), channel_id_overlap=overlap,
        warnings=warnings, fingerprint=fingerprint, payload_bytes=counts.payload_bytes,
        minimum_payload_bytes=counts.minimum_payload_bytes,
    )


@dataclass(frozen=True)
class AscParseOutcome:
    """Single result object shared by UI, Batch, and the ASC reader.

    ``columns`` holds the frames as :class:`~mf4_analyzer.io.can_columns.CanFrameColumns`
    with the fallback warning, if any, in ``columns.warnings``. Channels are
    0-based (python-can numbering: ASC channel ``1`` is ``0``, as in the BLF
    columns), so the cross-channel diagnostic works for ASC too, and the
    extended flag keeps a standard and an extended frame of one id apart
    (review R1). ``frames`` / ``channels`` / ``extended`` are derived views
    for tests and callers that only touch a few frames.
    """

    columns: object
    backend: str
    fallback_reason: AscFallbackReason | None
    bytes_consumed_before_fallback: int
    warning: str | None = None
    diagnostic_context: dict = field(default_factory=dict)
    cancelled: bool = False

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


@dataclass(frozen=True)
class _PreflightResult:
    supported: bool
    bytes_read: int
    reason: AscFallbackReason | None = None


@dataclass(frozen=True)
class _FastScanResult:
    """``columns is None`` hands the file to python-can; the partial columns are dropped."""

    columns: _AscColumnBuilder | None
    bytes_seen: int
    fallback_reason: AscFallbackReason | None = None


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
    try:
        text = raw.decode("ascii", errors="replace")
    except Exception:
        return False
    for index, line in enumerate(text.splitlines()):
        if index >= _SNIFF_MAX_LINES:
            break
        if _CANOE_BASE_RE.match(line.lstrip()):
            return True
    return False


# python-can ASC_MESSAGE_REGEX equivalent: a timestamped classic CAN or CAN FD
# line. Unparsed hits fall back to ASCReader so we never drop unknown frames.
# No trailing \b: python-can's own ASC_MESSAGE_REGEX (can/io/asc.py) has none
# either, and a `TxRq` direction field is a real prefix match for `Tx` there
# (re.match doesn't require consuming the rest of the token). A trailing \b
# here used to fail that boundary check between "Tx" and "Rq", so `TxRq`
# lines matched neither the data-line parser nor this hint and got silently
# dropped by the fast path instead of triggering the UNSUPPORTED_SYNTAX
# fallback that python-can itself can still decode (P1-1).
_ASC_MESSAGE_HINT_RE = re.compile(
    r"^\s*\d+\.\d+\s+(?:\d+\s+(?:\S+\s+(?:Tx|Rx)|ErrorFrame)|CANFD)",
    re.IGNORECASE,
)


def _parse_asc_can_id(token, base):
    """``(id, extended)``: CANoe writes extended ids with a trailing ``x``."""
    token = token.strip()
    if token.lower().endswith("x") and len(token) > 1:
        return int(token[:-1], base), True
    return int(token, base), False


def _parse_asc_bytes(tokens, base):
    if not tokens:
        return b""
    try:
        return bytes(int(tok, base) for tok in tokens)
    except ValueError:
        return None


def _parse_asc_canfd_tokens(tokens, timestamp, base):
    # [ts, CANFD, channel, dir|ErrorFrame, id, name_or_brs, ...]
    if len(tokens) < 5:
        return None
    if not tokens[2].isdigit():
        # python-can reads the channel with int(); let it decide.
        return None
    if tokens[3].lower() == "errorframe":
        return "skip"
    rest = tokens[5:]
    if not rest:
        return None
    idx = 0 if rest[0].isdigit() else 1
    if len(rest) < idx + 4:
        return None
    try:
        data_length = int(rest[idx + 3])
    except (TypeError, ValueError):
        return None
    if data_length == 0:
        return "skip"
    payload = _parse_asc_bytes(rest[idx + 4:idx + 4 + data_length], base)
    if payload is None:
        return None
    try:
        aid, extended = _parse_asc_can_id(tokens[4], base)
    except ValueError:
        return None
    return (timestamp, aid, payload, int(tokens[2]) - 1, extended)


def _parse_asc_data_line(tokens, base):
    """``(timestamp, id, payload, channel, extended)`` with a 0-based channel,
    ``"skip"`` for lines that are not data frames, or ``None`` for unsupported
    syntax."""
    if len(tokens) < 2:
        return None
    try:
        timestamp = float(tokens[0])
    except ValueError:
        return None
    channel = tokens[1]
    if channel.upper() == "CANFD":
        return _parse_asc_canfd_tokens(tokens, timestamp, base)
    if not channel.isdigit():
        return "skip"
    if len(tokens) < 3:
        return None
    if tokens[2].lower() == "errorframe":
        return "skip"
    if len(tokens) < 5:
        return None
    if tokens[3].lower() not in ("rx", "tx"):
        return None
    kind = tokens[4].lower()
    if kind == "r":
        return "skip"
    if kind != "d":
        return None
    if len(tokens) < 6:
        return None
    try:
        dlc = int(tokens[5], base)
    except ValueError:
        return None
    length = min(8, max(0, dlc), len(tokens) - 6)
    payload = _parse_asc_bytes(tokens[6:6 + length], base)
    if payload is None:
        return None
    try:
        aid, extended = _parse_asc_can_id(tokens[2], base)
    except ValueError:
        return None
    return (timestamp, aid, payload, int(channel) - 1, extended)


def _asc_file_size(fp) -> int:
    try:
        return max(1, int(Path(fp).stat().st_size))
    except (OSError, TypeError, ValueError):
        return 1


def _cancelled(cancel_check) -> bool:
    return callable(cancel_check) and bool(cancel_check())


def _raise_if_cancelled(cancel_check, *, outcome=None):
    if _cancelled(cancel_check):
        raise AscParseCancelled(outcome)


# A bounded prefix scan is only informative once it has actually examined
# CAN-log payload: a header/comment block that never reaches a data line
# used to exhaust the old "64 lines of any kind" budget and pass by default
# (§4.2: a genuinely unsupported file could go undetected until the fast
# path had already read ~99.5% of a large file before falling back). N
# reuses the historical window's magnitude — 64 — now counted in actual
# data lines instead of any line.
_PREFLIGHT_MIN_DATA_LINES = _PREFLIGHT_MAX_LINES
# Header/comment scanning before the first data line is bounded by a more
# generous ceiling than the normal budget, so a realistic long header does
# not exhaust the window before reaching real content. Once at least one
# data line has been seen, the normal _PREFLIGHT_BYTES budget applies again
# (matches the historical cost model for genuinely dense CAN logs).
_PREFLIGHT_HEADER_SAFETY_BYTES = _PREFLIGHT_BYTES * 4


def _preflight_asc_format(fp, *, bounded=False) -> _PreflightResult:
    """Judge whether the fast parser can handle a bounded file prefix.

    Reuses the line classifiers without accumulating frames or copying the
    full-file scanner. The verdict requires at least
    ``_PREFLIGHT_MIN_DATA_LINES`` actual data lines to have been examined
    (or the file to end first) before declaring "supported" — a scan that
    closes on nothing but header/comment noise cannot honestly reach that
    conclusion.

    Documented residual boundary: header-only scanning is itself bounded
    (``_PREFLIGHT_HEADER_SAFETY_BYTES``, 4x the normal 8 KiB budget) so a
    pathological header cannot scan indefinitely. A file whose header alone
    exceeds that ceiling with zero data lines seen still falls through to
    the historical optimistic default below — early rejection only covers
    prefixes where a decision is actually determinable within budget, not
    every possible file shape.
    """
    bytes_read = 0
    base = 16
    data_lines_seen = 0
    try:
        with open(fp, "r", encoding="ascii", errors="replace", newline="") as fh:
            for raw_line in (_AscStatisticsText(fh) if bounded else fh):
                bytes_read += len(raw_line)
                limit = (
                    _PREFLIGHT_BYTES if data_lines_seen else _PREFLIGHT_HEADER_SAFETY_BYTES
                )
                if bytes_read >= limit:
                    break
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("//"):
                    continue
                header = _CANOE_BASE_RE.match(stripped)
                if header is not None:
                    base = 16 if header.group(1).lower() == "hex" else 10
                    continue
                parsed = _parse_asc_data_line(stripped.split(), base)
                if parsed == "skip":
                    data_lines_seen += 1
                    continue
                if parsed is None:
                    if _ASC_MESSAGE_HINT_RE.match(stripped):
                        return _PreflightResult(
                            False,
                            bytes_read,
                            AscFallbackReason.UNSUPPORTED_SYNTAX,
                        )
                    continue
                data_lines_seen += 1
                if data_lines_seen >= _PREFLIGHT_MIN_DATA_LINES:
                    break
    except ImportResourceError:
        raise
    except (OSError, TypeError, ValueError):
        return _PreflightResult(
            False, bytes_read, AscFallbackReason.FAST_READ_FAILED,
        )
    return _PreflightResult(True, bytes_read, None)


class _AscProgressCoordinator:
    """Map preflight / fast / fallback / finalize onto monotonic 0–100 progress."""

    def __init__(self, progress_callback, *, cancel_check=None):
        self._callback = progress_callback
        self._cancel_check = cancel_check
        self._high_water = 0
        self._phase = ASC_PHASE_PREFLIGHT
        self._lo = 0
        self._hi = _PREFLIGHT_PERCENT_MAX
        self._complete = False
        self._emitted_phase = None
        self._emitted = False
        # Probed once from the callback's own signature (not by calling it)
        # so a bug *inside* a 3-arg callback that happens to raise TypeError
        # can never be misread as "wrong arity" and trigger a second,
        # duplicate invocation with side effects run twice.
        self._callback_accepts_phase = self._probe_accepts_phase(progress_callback)

    @staticmethod
    def _probe_accepts_phase(callback) -> bool:
        if not callable(callback):
            return False
        try:
            params = list(inspect.signature(callback).parameters.values())
        except (TypeError, ValueError):
            # Builtins / C callables without an introspectable signature:
            # keep the historical default of preferring the 3-arg form.
            return True
        if any(p.kind is p.VAR_POSITIONAL for p in params):
            return True
        positional = [
            p for p in params
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        return len(positional) >= 3

    def start(self):
        self._forward(0, ASC_PHASE_PREFLIGHT)

    def note_preflight(self, supported: bool):
        self._forward(_PREFLIGHT_PERCENT_MAX, ASC_PHASE_PREFLIGHT)
        if supported:
            self._phase = ASC_PHASE_FAST
            self._lo = _PREFLIGHT_PERCENT_MAX
            self._hi = _WORK_PERCENT_MAX
        else:
            self.enter_fallback()

    def enter_fallback(self):
        self._phase = ASC_PHASE_FALLBACK
        self._lo = self._high_water
        self._hi = _WORK_PERCENT_MAX
        self._forward(self._high_water, ASC_PHASE_FALLBACK)

    def as_callback(self):
        def _cb(current, total, *_args):
            _raise_if_cancelled(self._cancel_check)
            denom = max(1, int(total))
            frac = min(1.0, max(0.0, int(current) / denom))
            percent = self._lo + int(frac * (self._hi - self._lo))
            self._forward(percent, self._phase)

        return _cb

    def complete(self):
        if self._complete:
            return
        self._complete = True
        self._high_water = 100
        self._emit(100, 100, self._phase)

    def _forward(self, percent, phase):
        percent = int(percent)
        if not self._complete:
            percent = min(percent, _WORK_PERCENT_MAX)
        percent = max(self._high_water, percent)
        if (
            self._emitted
            and percent == self._high_water
            and phase == self._emitted_phase
        ):
            return
        self._high_water = percent
        self._emitted_phase = phase
        self._emitted = True
        self._emit(percent, 100, phase)

    def _emit(self, current, total, phase):
        if not callable(self._callback):
            return
        args = (int(current), max(1, int(total)))
        if self._callback_accepts_phase:
            args = (*args, phase)
        try:
            self._callback(*args)
        except Exception:
            # Progress reporting is informational-only for every caller of
            # read_asc_outcome; a broken UI callback must never fail a
            # valid parse. The call shape was already probed from the
            # callback's signature, so a raise here is a real bug inside
            # the callback, not an arity mismatch — log it once instead of
            # silently swallowing (and never retry with a different shape,
            # which used to run the callback's side effects twice).
            _LOG.debug("asc progress callback raised", exc_info=True)


def _fallback_warning(reason: AscFallbackReason | None) -> str:
    if reason is AscFallbackReason.UNSUPPORTED_SYNTAX:
        return "不支持的 ASC 语法，已切换到兼容解析重试"
    return "快速解析失败，已切换到兼容解析重试"


def _log_fallback(reason: AscFallbackReason | None, bytes_consumed: int):
    reason_value = (
        reason.value if isinstance(reason, AscFallbackReason) else "unknown"
    )
    throttled(
        _LOG,
        f"asc-fallback:{reason_value}",
        logging.WARNING,
        "CANoe ASC 快速解析无法继续（%s，已读 %d 字节），进入兼容解析重试",
        reason_value,
        int(bytes_consumed),
    )


def _outcome(
    columns: _AscColumnBuilder,
    *,
    backend: str,
    fallback_reason: AscFallbackReason | None = None,
    bytes_consumed_before_fallback: int = 0,
    cancelled: bool = False,
) -> AscParseOutcome:
    warning = None
    context = {"backend": backend, "cancelled": cancelled}
    if fallback_reason is not None:
        warning = _fallback_warning(fallback_reason)
        context["fallback_reason"] = fallback_reason.value
        context["bytes_consumed_before_fallback"] = int(
            bytes_consumed_before_fallback
        )
    return AscParseOutcome(
        columns=columns.finish(warnings=(warning,) if warning else ()),
        backend=backend,
        fallback_reason=fallback_reason,
        bytes_consumed_before_fallback=int(bytes_consumed_before_fallback),
        warning=warning,
        diagnostic_context=context,
        cancelled=cancelled,
    )


def _read_asc_frames_fast(fp, progress_callback=None, *, cancel_check=None, _frame_budget=None,
                          _builder_factory=None):
    """Parse classic / CAN FD data lines without constructing python-can Messages.

    Returns a :class:`_FastScanResult`. ``columns is None`` means the caller
    should fall back to ``ASCReader``. Empty-but-valid logs return no rows.
    """
    report_progress = callable(progress_callback)
    total_bytes = 1
    if report_progress:
        total_bytes = _asc_file_size(fp)
        _emit_progress(progress_callback, 0, total_bytes)

    base = 16
    frame_budget = _frame_budget if _frame_budget is not None else _CanFrameBudget()
    retained_bytes = 0
    columns = (_builder_factory or _AscColumnBuilder)()
    bytes_seen = 0
    last_reported = 0
    try:
        with open(fp, "r", encoding="ascii", errors="replace", newline="") as fh:
            for raw_line in (_AscStatisticsText(fh) if _builder_factory is not None else fh):
                _raise_if_cancelled(cancel_check)
                bytes_seen += len(raw_line)
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("//"):
                    continue
                header = _CANOE_BASE_RE.match(stripped)
                if header is not None:
                    base = 16 if header.group(1).lower() == "hex" else 10
                    continue
                tokens = stripped.split()
                parsed = _parse_asc_data_line(tokens, base)
                if parsed == "skip":
                    continue
                if parsed is None:
                    if _ASC_MESSAGE_HINT_RE.match(stripped):
                        # The discarded prefix was alive: its peak stays charged
                        # and the fallback reuses it (``_CanFrameBudget``).
                        frame_budget.flush()
                        return _FastScanResult(
                            None,
                            bytes_seen,
                            AscFallbackReason.UNSUPPORTED_SYNTAX,
                        )
                    continue
                if _builder_factory is None:
                    retained_bytes += _retained_frame_bytes(len(parsed[2]))
                    frame_budget.admit(retained_bytes)
                columns.append(*parsed)
                if report_progress and (
                    len(columns) == 1 or len(columns) % 512 == 0
                ):
                    pos = min(bytes_seen, max(0, total_bytes - 1))
                    if pos > last_reported:
                        _emit_progress(progress_callback, pos, total_bytes)
                        last_reported = pos
    except (AscParseCancelled, ImportResourceError):
        raise
    except (OSError, TypeError, ValueError):
        frame_budget.flush()
        return _FastScanResult(
            None, bytes_seen, AscFallbackReason.FAST_READ_FAILED,
        )
    frame_budget.flush()
    return _FastScanResult(columns, bytes_seen, None)


def _read_asc_frames_python_can(
    fp, progress_callback=None, *, cancel_check=None, _frame_budget=None, _builder_factory=None,
):
    try:
        from can.io import ASCReader
    except ImportError as exc:
        raise ImportError(
            "python-can 未安装，无法读取 CANoe ASC 文件。请先 pip install python-can"
        ) from exc

    frame_budget = _frame_budget if _frame_budget is not None else _CanFrameBudget()
    retained_bytes = 0
    columns = (_builder_factory or _AscColumnBuilder)()
    if _builder_factory is None:
        reader = ASCReader(str(fp))
    else:
        from locale import getpreferredencoding

        reader = ASCReader(_AscStatisticsText(open(fp, "r", encoding=getpreferredencoding(False))))
    report_progress = callable(progress_callback)
    total_bytes = 1
    if report_progress:
        total_bytes = _asc_file_size(fp)
        _emit_progress(progress_callback, 0, total_bytes)
    last_reported = 0
    try:
        for frame_index, msg in enumerate(reader, 1):
            _raise_if_cancelled(cancel_check)
            if report_progress and (
                frame_index == 1 or frame_index % 512 == 0
            ):
                # ASCReader iterates a text stream; ``tell()`` raises during
                # ``for`` iteration, so the shared helper falls back to a
                # frame-based byte estimate.
                last_reported = _sample_reader_byte_progress(
                    reader,
                    frame_index,
                    total_bytes,
                    last_reported,
                    progress_callback,
                    bytes_per_frame_hint=_ASC_BYTES_PER_FRAME_HINT,
                )
            if msg.is_error_frame or msg.is_remote_frame:
                continue
            payload = bytes(msg.data)
            if _builder_factory is None:
                retained_bytes += _retained_frame_bytes(len(payload))
                frame_budget.admit(retained_bytes)
            columns.append(float(msg.timestamp), int(msg.arbitration_id), payload,
                           int(msg.channel), bool(msg.is_extended_id))
    except AscParseCancelled:
        raise
    finally:
        stop = getattr(reader, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                pass
    frame_budget.flush()
    if report_progress:
        _emit_progress(progress_callback, total_bytes, total_bytes)
    return columns


def read_asc_outcome(fp, progress_callback=None, *, cancel_check=None, _builder_factory=None):
    """Parse a CANoe ASC and return a single :class:`AscParseOutcome`.

    External progress is 0–100, monotonically non-decreasing, and reaches
    100 only after the final frames are in hand. Format-incompatible input
    may fall back to python-can; programming errors still propagate.
    """
    frame_budget = _CanFrameBudget()
    coordinator = _AscProgressCoordinator(
        progress_callback, cancel_check=cancel_check,
    )
    coordinator.start()
    _raise_if_cancelled(cancel_check)
    preflight = (_preflight_asc_format(fp, bounded=True) if _builder_factory is not None
                 else _preflight_asc_format(fp))
    _raise_if_cancelled(cancel_check)
    coordinator.note_preflight(preflight.supported)
    builder_options = {} if _builder_factory is None else {"_builder_factory": _builder_factory}

    if not preflight.supported:
        _log_fallback(preflight.reason, preflight.bytes_read)
        columns = _read_asc_frames_python_can(
            fp,
            progress_callback=coordinator.as_callback(),
            cancel_check=cancel_check,
            _frame_budget=frame_budget,
            **builder_options,
        )
        outcome = _outcome(
            columns,
            backend=ASC_BACKEND_PYTHON_CAN,
            fallback_reason=preflight.reason,
            bytes_consumed_before_fallback=preflight.bytes_read,
        )
        coordinator.complete()
        return outcome

    fast = _read_asc_frames_fast(
        fp,
        progress_callback=coordinator.as_callback(),
        cancel_check=cancel_check,
        _frame_budget=frame_budget,
        **builder_options,
    )
    if fast.columns is not None:
        outcome = _outcome(fast.columns, backend=ASC_BACKEND_FAST)
        coordinator.complete()
        return outcome

    _log_fallback(fast.fallback_reason, fast.bytes_seen)
    coordinator.enter_fallback()
    columns = _read_asc_frames_python_can(
        fp,
        progress_callback=coordinator.as_callback(),
        cancel_check=cancel_check,
        _frame_budget=frame_budget,
        **builder_options,
    )
    outcome = _outcome(
        columns,
        backend=ASC_BACKEND_PYTHON_CAN,
        fallback_reason=fast.fallback_reason,
        bytes_consumed_before_fallback=fast.bytes_seen,
    )
    coordinator.complete()
    return outcome


def _read_asc_frames(
    fp, progress_callback=None, *, cancel_check=None, warning_callback=None,
):
    """Read a CANoe ASC into ``(timestamp, arbitration_id, data)`` tuples.

    Classic and CAN FD data lines are parsed in-process after a bounded
    preflight. Formats the fast path does not recognize fall back to
    python-can's ``ASCReader`` (default parameters; timestamps stay
    measurement-relative). Error/remote frames are dropped, matching the
    BLF reader (``can_columns.read_blf_columns``). ``SV:`` system-variable
    lines are skipped.

    ``warning_callback``, when given, receives ``outcome.warning`` (a single
    user-facing string) whenever the read fell back to python-can — the
    frame list alone drops that context, and callers that need it (P1-2:
    surfacing the fallback reason somewhere the user can actually see it)
    would otherwise have no way to reach it through this facade.
    """
    outcome = read_asc_outcome(
        fp,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    if callable(warning_callback) and outcome.warning:
        try:
            warning_callback(outcome.warning)
        except Exception:
            _LOG.debug("asc warning_callback raised", exc_info=True)
    return list(outcome.frames)
