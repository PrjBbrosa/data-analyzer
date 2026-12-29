"""BLF/DBC reading and decoding for :class:`~mf4_analyzer.io.loader.DataLoader`.

``DataLoader`` keeps the public facade (``scan_can_log`` / ``probe_can_summary``
/ ``load_can_log`` for the two-stage GUI open, ``load_blf`` /
``load_blf_dataframe`` / ``probe_blf_dbc`` for batch and project restore) and
delegates the work down here. Frames are read into columns by
:mod:`~mf4_analyzer.io.can_columns` and decoded by
:mod:`~mf4_analyzer.io.can_decode`. ``_probe_blf_dbc_frames``,
``_decode_blf_with_dbc`` and ``_raw_blf_channels`` are the per-frame reference
implementations the columnar path is checked against (spec 2026-12-10).
``load_blf`` returns a :class:`~mf4_analyzer.io.channel_frame.ChannelFrame`.

``can`` and ``cantools`` stay lazily imported inside the functions that need
them, so importing this module never requires the optional CAN stack.
"""
import logging
from collections import defaultdict
import dataclasses
from dataclasses import dataclass
import functools
import hashlib

import numpy as np

from ._can_values import (
    ScaledEventValues, event_values, is_compact_event_values, stored_sample_bytes,
    stored_values_bound, _MIN_SAMPLES,
)
from .can_binding import CanDecodeBinding, DbcMember, resolve_can_binding
from .channel_frame import ChannelFrame, UnsupportedChannelFrameOperation
from .dbc_set import frame_key


def _pandas():
    """pandas only for the explicit DataFrame views of a LazyZohFrame.

    Importing it costs about 0.5 s per import child; scanning, probing and
    decoding a CAN log never needs it.
    """
    import pandas

    return pandas

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class BlfDbcProbe:
    """DBC compatibility summary with exact facts, sample facts, and estimates.

    Exact fields come from a full ID scan (no payload decode). Sample fields
    come from a bounded statistical decode. Estimates are optional and must
    not be presented as exact frame counts.

    ``discovery_decoded_count`` is a *separate* budget: the first frame of
    each arbitration id, decoded only to learn which signal names this DBC
    can produce. It deliberately stays out of every ratio — a coverage
    sample is not a statistical one.

    ``estimated_decoded_bytes`` / ``estimated_decode_memory_bytes`` say what
    decoding the whole log with this DBC would cost (follow-up plan T5):
    the decoded output that crosses the transport, and the decode child's
    whole ledger (the reread columns, its working set and that output).
    They come from the exact id histogram, are only a pre-check for the GUI
    and never enter ``is_match`` / ``strength``; the child's real ledger
    still decides. ``None`` when the probe did not get that far.
    ``estimated_process_bytes`` is what the decode child occupies while it
    does so; the budget is enforced on that as well.

    ``merged_definitions`` are the import-details lines of
    :meth:`~mf4_analyzer.io.dbc_set.DbcSet.compatible_duplicates` for the
    keys of this log: definitions that differ between the selected files
    but agree on every shared signal, decoded with the fullest one.
    """

    dbc_paths: tuple[str, ...]
    total_frame_count: int
    total_frame_id_count: int
    matched_frame_count: int | None
    matched_frame_id_count: int
    decode_sample_count: int
    sampled_matched_frame_count: int
    decoded_sample_count: int
    signal_names: tuple[str, ...]
    sampling_strategy: str
    sampling_complete: bool
    estimate_unavailable_reason: str | None = None
    discovery_decoded_count: int = 0
    estimated_decoded_bytes: int | None = None
    estimated_decode_memory_bytes: int | None = None
    merged_definitions: tuple[str, ...] = ()
    dbc_binding: CanDecodeBinding | None = None
    scan_complete: bool = True
    # Extra phase bounds for guarded retries. The older GUI estimate and
    # probe identity keep their original meanings.
    memory_estimate: dict[str, int] | None = dataclasses.field(default=None, compare=False)
    estimated_process_bytes: int | None = dataclasses.field(default=None, compare=False)

    @property
    def sample_match_ratio(self) -> float:
        if self.decode_sample_count <= 0:
            return 0.0
        return self.sampled_matched_frame_count / self.decode_sample_count

    @property
    def sample_decode_success_ratio(self) -> float:
        if self.decode_sample_count <= 0:
            return 0.0
        return self.decoded_sample_count / self.decode_sample_count

    @property
    def estimated_decoded_frame_ratio(self) -> float | None:
        if (
            not self.sampling_complete
            or self.estimate_unavailable_reason
            or self.decode_sample_count <= 0
        ):
            return None
        return self.sample_decode_success_ratio

    @property
    def is_match(self) -> bool:
        """True when either sample proved this DBC decodes real signals.

        The statistical sample answers "how much of the log decodes"; the
        discovery sample answers "does anything decode at all". A DBC that
        only defines a low-frequency id never lands in the statistical
        sample of a large log, so requiring it there rejected valid DBCs.
        """
        decoded = self.decoded_sample_count + self.discovery_decoded_count
        return decoded > 0 and bool(self.signal_names)

    @property
    def matched_frame_id_ratio(self) -> float:
        if self.total_frame_id_count <= 0:
            return 0.0
        return self.matched_frame_id_count / self.total_frame_id_count

    @property
    def strength(self) -> str:
        if not self.is_match:
            return "none"
        if (
            self.matched_frame_id_ratio >= 0.8
            and self.sample_decode_success_ratio >= 0.8
        ):
            return "strong"
        return "weak"

    @property
    def decoded_frame_count(self) -> int:
        """Deprecated estimate. Do not use for UI display or candidate ranking."""
        ratio = self.estimated_decoded_frame_ratio
        if ratio is None:
            return 0
        if self.decode_sample_count >= self.total_frame_count:
            return int(self.decoded_sample_count)
        return int(round(ratio * self.total_frame_count))

    @property
    def decoded_frame_ratio(self) -> float:
        """Deprecated. Use ``sample_decode_success_ratio`` or the estimate."""
        ratio = self.estimated_decoded_frame_ratio
        return 0.0 if ratio is None else float(ratio)

    @property
    def decoded_signal_count(self) -> int:
        """Deprecated. Unique discovered signal names, not a scaled event count."""
        return len(self.signal_names)


def _emit_progress(progress_callback, current, total):
    """Best-effort progress reporting for long-running loaders.

    Loader callbacks are informational only: a delayed or failed status-bar
    repaint must never make a valid data import fail. The one exception is
    cooperative cancellation: the ASC coordinator's wrapped callback
    (asc_can_format._AscProgressCoordinator.as_callback) raises
    ``AscParseCancelled`` from inside this same call, and that must
    propagate — a bare ``except Exception`` here used to be a dead safety
    net that silently ate it (§4.2; per-line ``cancel_check`` happened to
    cover for it, but this path should not have swallowed it either).
    """
    if not callable(progress_callback):
        return
    # Local import: asc_can_format imports _emit_progress from this module
    # at module scope, so importing AscParseCancelled from asc_can_format at
    # this module's top level would be a circular import.
    from .asc_can_format import AscParseCancelled
    try:
        progress_callback(int(current), max(1, int(total)))
    except AscParseCancelled:
        raise
    except Exception:
        _LOG.debug("progress callback raised", exc_info=True)


def _estimate_byte_progress(
    frame_index: int,
    total_bytes: int,
    *,
    bytes_per_frame_hint: int = 128,
) -> int:
    """Synthetic byte position when ``reader.file.tell()`` is unavailable.

    Caps below ``total_bytes`` so the final emit can still mark completion.
    """
    total_bytes = max(1, int(total_bytes))
    hint = max(1, int(bytes_per_frame_hint))
    est_frames = max(1, total_bytes // hint)
    if frame_index <= 0:
        return 0
    if frame_index >= est_frames:
        return max(0, total_bytes - 1)
    return max(1, (int(frame_index) * (total_bytes - 1)) // est_frames)


def _sample_reader_byte_progress(
    reader,
    frame_index: int,
    total_bytes: int,
    last_reported: int,
    progress_callback,
    *,
    bytes_per_frame_hint: int = 128,
) -> int:
    """Prefer ``tell()``; fall back to a frame-based byte estimate.

    Text-mode readers (CANoe ASC) disable ``tell()`` during ``for`` iteration
    (``OSError: telling position disabled by next() call``). Without a
    fallback the status bar stays frozen for the entire read.
    """
    byte_pos = None
    file_obj = getattr(reader, "file", None)
    if file_obj is not None:
        try:
            byte_pos = int(file_obj.tell())
        except (AttributeError, OSError, TypeError, ValueError):
            byte_pos = None
    if byte_pos is None:
        byte_pos = _estimate_byte_progress(
            frame_index,
            total_bytes,
            bytes_per_frame_hint=bytes_per_frame_hint,
        )
    byte_pos = min(max(0, byte_pos), max(1, int(total_bytes)))
    if byte_pos > last_reported:
        _emit_progress(progress_callback, byte_pos, total_bytes)
        return byte_pos
    return last_reported


# Payload decode during DBC probe is only a match-strength sample. ID overlap
# still scans every frame. Keep this a count of frames, not a wall-time knob.
# The cap is charged *per sample*: the statistical sample and the discovery
# sample each get their own budget, so a large log cannot starve discovery
# (P0-1 — sharing one budget silently dropped every low-frequency signal).
_PROBE_DECODE_CAP = 8192


# Name of the shared time axis every assembled CAN frame carries. Reserved:
# a DBC signal of the same name must be qualified before it reaches the frame.
_TIME_AXIS_NAME = "Time"


def _zoh_resample(ref_t, t, v):
    """Zero-order-hold (previous-sample) resample of ``(t, v)`` onto ``ref_t``.

    CAN signals are event-based and piecewise-constant: a signal holds its last
    transmitted value until the next frame updates it. Linear interpolation
    (what ``load_mf4`` uses) would invent ramps between frames and corrupt
    status/enum signals, so we hold instead. ``ref_t`` before the first sample
    flat-holds the first value — matching MF4's end-extrapolation rather than
    emitting NaN. ``t`` must be sorted ascending. Values stored as raw
    integers are picked first and converted once, without a float64 copy of
    the whole event series.
    """
    t = np.asarray(t, dtype=np.float64)
    v = event_values(v)
    if t.size == 0:
        return np.full(np.shape(ref_t), np.nan, dtype=np.float64)
    if is_compact_event_values(v) and v.shape == t.shape and np.ndim(ref_t) == 1:
        # Endpoint holds and duplicate timestamps all select the same bits.
        return np.broadcast_to(v[:1], np.shape(ref_t))
    # LazyZohFrame.sample_origin_for maps the same transitions back to source records.
    idx = np.clip(np.searchsorted(t, ref_t, side="right") - 1, 0, t.size - 1)
    return v[idx]


def _timestamp_fingerprint(t):
    n = t.size
    if n == 0:
        return (0, 0.0, 0.0, 0.0)
    mid = n // 2
    return (n, float(t[0]), float(t[-1]), float(t[mid]))


def _intern_series_timestamps(series):
    """Reuse equal timestamp arrays so later ZOH can skip identical axes."""
    interned = {}
    by_fp = {}
    for name, (t, v) in series.items():
        t_arr = t if isinstance(t, np.ndarray) and t.dtype == np.float64 else np.asarray(
            t, dtype=np.float64,
        )
        v_arr = event_values(v)
        fp = _timestamp_fingerprint(t_arr)
        existing = by_fp.get(fp)
        if existing is None:
            by_fp[fp] = t_arr
            match = t_arr
        elif existing is t_arr or np.array_equal(existing, t_arr):
            match = existing
        else:
            match = t_arr
        interned[name] = (match, v_arr)
    return interned


def _sorted_time_values(t, v, t0, cache):
    """Shift by ``t0`` and sort if needed, caching the permutation per ``t``."""
    cached = cache.get(id(t))
    if cached is None:
        rel = np.asarray(t, dtype=np.float64) - t0
        if rel.size > 1 and np.any(np.diff(rel) < 0):
            order = np.argsort(rel, kind="stable")
            cached = (rel[order], order)
        else:
            cached = (rel, None)
        cache[id(t)] = cached
    rel_sorted, order = cached
    v_arr = event_values(v)
    if order is None or (is_compact_event_values(v_arr) and v_arr.shape == rel_sorted.shape):
        return rel_sorted, v_arr
    return rel_sorted, v_arr.take(order)


def _can_skip_zoh(ref_t, t):
    """Identity mapping is safe when ``t`` is the reference axis without ties."""
    if t is not ref_t:
        return False
    if t.size <= 1:
        return True
    return not bool(np.any(np.diff(t) == 0))


class LazyZohFrame(ChannelFrame):
    """Column-frame view over sparse CAN series with on-demand ZOH.

    ``Time`` is materialized at construction. Other columns stay as
    ``(t, v)`` event series until first read, then ZOH onto ``Time`` and
    cache; ``v`` is a float64 array or, for long integer signals,
    :class:`~mf4_analyzer.io._can_values.ScaledEventValues`. Derived-channel
    writes (``frame[name] = arr``) store already-aligned arrays. FileData /
    plot access patterns (``columns``, ``len``, ``[name].to_numpy()``) stay
    available; unimplemented pandas row operations raise instead of silently
    succeeding.

    Columns are addressed by name, so names must be unique and none may
    shadow the ``Time`` axis. Both are rejected at construction rather than
    silently collapsing two series into one column; ``_decode_blf_with_dbc``
    is responsible for qualifying ambiguous DBC signal names before they
    reach here.
    """

    is_channel_frame = True

    def __init__(self, ref_t, series, column_names, *, dbc_binding=None):
        self._ref_t = np.asarray(ref_t, dtype=np.float64)
        self._series = dict(series)
        self._column_names = list(column_names)
        self._reject_ambiguous_columns()
        self._cache = {_TIME_AXIS_NAME: self._ref_t}
        self._zoh_materializations = 0
        self._sample_origins = {}
        self.dbc_binding = dbc_binding

    def _reject_ambiguous_columns(self):
        seen = set()
        duplicates = []
        for name in self._column_names:
            if name in seen and name not in duplicates:
                duplicates.append(name)
            seen.add(name)
        if duplicates:
            raise ValueError(
                "ChannelFrame 不支持重复列名（按名字取列会静默丢弃其中一份）: "
                + ", ".join(repr(name) for name in duplicates)
            )
        if _TIME_AXIS_NAME in self._series:
            raise ValueError(
                f"信号名 {_TIME_AXIS_NAME!r} 与共享时间轴冲突；"
                "请在解码时消歧为 <Message>.<Signal>"
            )

    def column_names(self):
        return tuple(self._column_names)

    def has_column(self, name):
        return name in self._column_names

    def get_column(self, name):
        values = np.asarray(self._materialize(name), dtype=np.float64)
        # The cache is shared with every other reader (and with the Time
        # axis itself), so hand out a read-only view — same guarantee the
        # ``frame[name]`` Series path already gave. Copy before mutating.
        view = values.view()
        view.setflags(write=False)
        return view

    def drop_columns(self, names):
        if isinstance(names, str):
            names = (names,)
        drop_set = set(names)
        kept = [name for name in self._column_names if name not in drop_set]
        kept_series = {
            name: pair for name, pair in self._series.items() if name in kept
        }
        out = LazyZohFrame(self._ref_t, kept_series, kept, dbc_binding=self.dbc_binding)
        out._cache = {
            name: arr for name, arr in self._cache.items() if name in kept
        }
        return out

    def row_count(self):
        return int(self._ref_t.size)

    def to_pandas(self):
        arrays = [self._materialize(name) for name in self._column_names]
        if not arrays:
            return _pandas().DataFrame(columns=self._column_names)
        stacked = np.column_stack([np.asarray(arr, dtype=np.float64) for arr in arrays])
        return _pandas().DataFrame(stacked, columns=list(self._column_names))

    def is_lazy(self):
        """True only while some column is still an unmaterialized series.

        This reports *this frame's* state, not the class's capability: once
        every column has been read the frame is as dense as a DataFrame and
        callers deciding whether to pay for materialization must see that.
        """
        return any(name not in self._cache for name in self._column_names)

    def materialized_column_names(self):
        return tuple(name for name in self._column_names if name in self._cache)

    def zoh_materialization_count(self):
        return int(self._zoh_materializations)

    @property
    def columns(self):
        return _pandas().Index(self._column_names)

    def __len__(self):
        return self.row_count()

    def __bool__(self):
        return True

    @property
    def empty(self):
        return self._ref_t.size == 0

    def keys(self):
        return self.columns

    def __iter__(self):
        return iter(self._column_names)

    def __getitem__(self, key):
        if isinstance(key, list):
            return _pandas().DataFrame({name: self._materialize(name) for name in key})
        return _pandas().Series(self._materialize(key), name=key)

    def __setitem__(self, key, value):
        arr = np.asarray(value, dtype=np.float64).reshape(-1)
        if arr.size != self._ref_t.size:
            raise ValueError(
                f"column {key!r} length {arr.size} does not match Time "
                f"({self._ref_t.size})"
            )
        self._cache[key] = arr
        self._sample_origins[key] = None
        if key not in self._column_names:
            self._column_names.append(key)

    def drop(self, labels=None, axis=0, *, columns=None, **kwargs):
        if kwargs:
            unknown = ", ".join(sorted(kwargs))
            raise UnsupportedChannelFrameOperation(
                f"ChannelFrame.drop does not support pandas keyword {unknown!r}; "
                "use drop_columns() for column removals"
            )
        if columns is not None:
            return self.drop_columns(columns)
        if axis == 1:
            return self.drop_columns(labels)
        raise UnsupportedChannelFrameOperation(
            "ChannelFrame.drop only supports column drops; use drop_columns() "
            "or drop(columns=...). Row drop is not supported"
        )

    def sample_origin_for(self, name):
        """Map a displayed ZOH transition to the last source record at that slot."""
        from .sample_origin import SampleOrigin

        pair = self._series.get(name)
        if pair is None:
            return None
        if name not in self._sample_origins:
            time, _ = pair
            # Inverse of _zoh_resample's right search. Several events can first
            # appear at one grid time, and the right search picks the last.
            if _can_skip_zoh(self._ref_t, time) or not time.size:
                self._sample_origins[name] = None
            else:
                slots = self._ref_t.searchsorted(time, side="left")
                keep = np.r_[slots[:-1] != slots[1:], True] & (slots < self._ref_t.size)
                kept_slots = slots[keep]
                self._sample_origins[name] = SampleOrigin(
                    self._ref_t.size,
                    kept_slots.astype(np.int32),
                    (time[keep] - self._ref_t[kept_slots]).astype(np.float32),
                )
        return self._sample_origins[name]

    def _materialize(self, name):
        cached = self._cache.get(name)
        if cached is not None:
            return cached
        if name == _TIME_AXIS_NAME:
            self._cache[name] = self._ref_t
            return self._ref_t
        pair = self._series.get(name)
        if pair is None:
            raise KeyError(name)
        t, v = pair
        if _can_skip_zoh(self._ref_t, t):
            arr = v
            if type(v) is ScaledEventValues:
                arr = np.asarray(v)
                # The column is the event series itself: keep one copy of it.
                self._series[name] = (t, arr)
        else:
            arr = _zoh_resample(self._ref_t, t, v)
            self._zoh_materializations += 1
        self._cache[name] = arr
        return arr


def _assemble_blf_channels(series, units, t0, progress_callback=None, *, dbc_binding=None):
    """Fold per-signal ``{name: (abs_t, v)}`` into a shared-time-axis frame.

    Mirrors ``load_mf4``: the longest series (most samples) defines the common
    ``Time`` axis and every other signal is ZOH-resampled onto it. All
    timestamps are shifted to start at zero via ``t0``. ZOH itself is deferred
    until a column is read so import does not allocate the dense table.
    """
    interned = _intern_series_timestamps(series)
    ref_name = max(interned, key=lambda k: interned[k][0].size)
    sort_cache = {}
    prepared = {}
    total_series = max(1, len(interned))
    report_step = max(1, total_series // 80)
    _emit_progress(progress_callback, 0, total_series)
    for index, (name, (t, v)) in enumerate(interned.items(), 1):
        prepared[name] = _sorted_time_values(t, v, t0, sort_cache)
        if index % report_step == 0 or index == total_series:
            _emit_progress(progress_callback, index, total_series)
    ref_t = prepared[ref_name][0]
    column_names = [_TIME_AXIS_NAME, *prepared.keys()]
    frame = LazyZohFrame(ref_t, prepared, column_names, dbc_binding=dbc_binding)
    return frame, column_names, units


def _load_dbc_database(dbc_paths, *, dbc_binding=None):
    """The selected DBC files as one :class:`~mf4_analyzer.io.dbc_set.DbcSet`.

    Each file is parsed into its own cantools database (multi-DBC plan T1:
    cantools >= 45.2 refuses to merge files whose shared attribute
    definitions differ) and served through the per-user cache
    (:mod:`.dbc_cache`), one entry per file, so every combination reuses the
    same parses. A file that cannot be read raises
    :class:`~mf4_analyzer.io.dbc_set.DbcInputError` naming it.
    """
    try:
        import cantools
    except ImportError as exc:
        raise ImportError(
            "cantools 未安装，无法用 DBC 解码 BLF。请先 pip install cantools"
        ) from exc
    from .dbc_cache import load_database
    from .dbc_set import DbcChangedError, DbcSet, read_dbc_file

    version = getattr(cantools, "__version__", None)
    binding = resolve_can_binding(dbc_paths, dbc_binding=dbc_binding)
    if binding is None:
        return DbcSet.build((), ())
    databases = []
    members = []
    for member in binding.members:
        path = member.path
        content = read_dbc_file(path)
        digest = hashlib.sha256(content).hexdigest()
        if member.sha256 is not None and member.sha256 != digest:
            raise DbcChangedError(path)
        members.append(DbcMember(path, digest))
        parse = functools.partial(_parse_dbc_database, path, content=content)
        if not version:
            # Without a version a cached pickle could outlive a cantools upgrade.
            databases.append(parse())
            continue
        databases.append(load_database(
            path, digest, parse,
            cantools_version=version, database_type=cantools.database.Database,
        ))
    observed = CanDecodeBinding(tuple(members), binding.excluded_keys)
    return DbcSet.build(observed.paths, databases, binding=observed)


def _parse_dbc_database(path, *, content=None):
    from .dbc_set import parse_dbc_file

    return parse_dbc_file(path, content=content)


def _decode_can_payload(msg, payload):
    try:
        return msg.decode(payload, decode_choices=False, allow_truncated=True)
    except TypeError:
        # older cantools without allow_truncated
        try:
            return msg.decode(payload, decode_choices=False)
        except Exception:
            return None
    except Exception:
        return None


def _numeric_decoded_values(decoded):
    values = []
    for sig_name, value in decoded.items():
        try:
            fval = float(value)
        except (TypeError, ValueError):
            continue
        values.append((sig_name, fval))
    return values


def _frame_key_column(frames):
    """Frame keys of :class:`CanFrameColumns`, or ``None`` for legacy tuples."""
    ids = getattr(frames, "ids", None)
    if isinstance(ids, np.ndarray):
        return frames.keys
    return None


def _cached_message_lookup(dbc):
    """Resolve each frame key (:func:`~mf4_analyzer.io.dbc_set.frame_key`) once.

    ``dbc`` is a :class:`~mf4_analyzer.io.dbc_set.DbcSet`. Standard and
    extended frames of the same id are different keys. Callers run
    :meth:`DbcSet.raise_for_conflicts` on the log's keys first, so a key
    with several definitions is never resolved by file order.
    """
    resolve = dbc.message_for_key
    cache = {}
    missing = object()

    def lookup(key):
        key = int(key)
        hit = cache.get(key, missing)
        if hit is not missing:
            return hit
        msg = resolve(key)
        cache[key] = msg
        return msg

    return lookup


def _display_signal_name(msg_name, sig_name, sig_owners):
    """Qualify a DBC signal name only when the bare name would be ambiguous.

    Ambiguous means either "defined by more than one message" or "collides
    with the shared time axis" — an unqualified ``Time`` signal would be
    silently replaced by the axis when the frame is assembled.
    """
    if sig_name == _TIME_AXIS_NAME or len(sig_owners.get(sig_name, ())) > 1:
        return f"{msg_name}.{sig_name}"
    return sig_name


def _signal_display_meta(msg, sig_owners):
    meta = {}
    for sig in msg.signals:
        name = sig.name
        disp = _display_signal_name(msg.name, name, sig_owners)
        meta[name] = (disp, str(getattr(sig, "unit", "") or ""))
    return meta


def _display_namer(dbc):
    """``names(msg, raw signal names)`` -> the channel names the decode publishes.

    Same rule as :func:`~mf4_analyzer.io.can_decode.decode_can_columns`
    (:func:`_signal_display_meta` over every selected file's messages): a
    signal named by more than one message, or named like the time axis, is
    published as ``Message.Signal``. Probes report these names so Batch
    discovery and the loaded source agree (review plan 2026-12-11 T2).
    """
    owners = dbc.signal_owners()
    per_message = {}

    def names(msg, raw):
        meta = per_message.get(id(msg))
        if meta is None:
            meta = per_message[id(msg)] = (msg, _signal_display_meta(msg, owners))
        mapping = meta[1]
        return (mapping[name][0] if name in mapping else name for name in raw)

    return names


def _message_is_multiplexed(msg):
    checker = getattr(msg, "is_multiplexed", None)
    if not callable(checker):
        return bool(checker)
    try:
        return bool(checker())
    except ValueError:
        return True


def _discovery_probe_indices(frames, cap=_PROBE_DECODE_CAP):
    """First frame of each frame key (id + standard/extended). Not a statistical sample.

    Answers "which signal names can this DBC produce at all", which is why
    it carries its own ``cap`` and never contributes to a decode ratio.
    """
    ids = getattr(frames, "ids", None)
    if isinstance(ids, np.ndarray):
        # CanFrameColumns: first row of every id, in row order, found in
        # bounded chunks (a whole-array ``np.unique(return_index=True)`` held
        # ~13 bytes per frame of sort temporaries).
        from .can_columns import first_rows_per_id

        return first_rows_per_id(ids, cap, frames.extended)
    chosen = []
    seen_ids = set()
    for index, (_timestamp, arbitration_id, _payload) in enumerate(frames):
        key = frame_key(arbitration_id)
        if key in seen_ids:
            continue
        seen_ids.add(key)
        chosen.append(index)
        if len(chosen) >= cap:
            break
    return tuple(chosen)


def _statistical_probe_indices(frames, cap=_PROBE_DECODE_CAP):
    """Deterministic front/mid/tail sample used for match and decode ratios."""
    n = len(frames)
    if n <= 0:
        return ()
    if n <= cap:
        return tuple(range(n))
    bounds = (0, n // 3, (2 * n) // 3, n)
    per_region = cap // 3
    remainder = cap - (3 * per_region)
    chosen = []
    seen = set()
    for region_index, (start, end) in enumerate(zip(bounds, bounds[1:])):
        span = end - start
        if span <= 0:
            continue
        count = min(span, per_region + (1 if region_index < remainder else 0))
        if count <= 0:
            continue
        if count == 1:
            index = start + span // 2
            if index not in seen:
                seen.add(index)
                chosen.append(index)
            continue
        for step in range(count):
            index = start + (step * (span - 1)) // (count - 1)
            if index in seen:
                continue
            seen.add(index)
            chosen.append(index)
    if len(chosen) < cap:
        extras = np.linspace(0, n - 1, cap, dtype=np.int64)
        for raw in extras:
            index = int(raw)
            if index in seen:
                continue
            seen.add(index)
            chosen.append(index)
            if len(chosen) >= cap:
                break
    return tuple(sorted(chosen))


def _probe_decode_indices(frames, cap=_PROBE_DECODE_CAP):
    """Deprecated alias for the statistical sample. Discovery is separate."""
    return _statistical_probe_indices(frames, cap=cap)


# Probe progress runs on a fixed 0..1000 scale split into real sub-intervals:
# the full ID scan, then the bounded statistical decode, then discovery.
# 1000 is emitted exactly once, after the BlfDbcProbe exists — an early 100%
# is indistinguishable from "done" to every caller (same rule the ASC reader
# follows).
_PROBE_PROGRESS_TOTAL = 1000
_PROBE_SCAN_PROGRESS_END = 500
_PROBE_SAMPLE_PROGRESS_END = 900
_PROBE_DECODE_PROGRESS_END = 990


def _heaviest_frame(node, weight):
    """Largest sum of ``weight(signal)`` one frame can decode through a codec node."""
    total = sum(weight(signal) for signal in node["signals"])
    for children in node["multiplexers"].values():
        total += max((_heaviest_frame(child, weight) for child in children.values()), default=0)
    return total


def _raw_dtypes(msg):
    """``{signal: raw storage type or None}`` as ``can_decode`` will store ``msg``."""
    from .can_decode import _Fallback, _message_plan

    try:
        _codecs, plans = _message_plan(msg)
    except _Fallback:
        return {}  # cantools decodes the message; every value is float64
    return {name: plan.raw_dtype for name, plan in plans.items()}


def _decoded_bytes_bound(msg, count):
    """Upper-bound output bytes of ``count`` frames of ``msg``, as ``can_decode`` charges it.

    Values follow ``_can_values.stored_sample_bytes``. Which signals turn out
    constant, and how many frames each one is present in, is unknown before
    decoding, so neither is discounted. A plain message's signals share one
    time array. A multiplexed message is charged as if every signal one frame
    can decode had its own time array. (Truncated frames of a plain message
    can also split its time array; they are rare and not counted.)
    """
    signals = len(msg.signals)
    if not signals:
        return 0
    dtypes = _raw_dtypes(msg)
    signal_dtypes = [dtypes.get(signal.name) for signal in msg.signals]
    values = sum(stored_values_bound(dtype, count) for dtype in signal_dtypes)
    if not _message_is_multiplexed(msg):
        return values + 8 * count
    every_signal = values + 8 * count * signals
    codecs = getattr(msg, "_codecs", None)
    if not (isinstance(codecs, dict) and {"signals", "multiplexers"} <= set(codecs)):
        return every_signal

    def long_run_bytes(dtype):
        return stored_sample_bytes(dtype, _MIN_SAMPLES)

    # Per frame at the long-run rate, plus what each branch signal costs more
    # if it stays below ``_MIN_SAMPLES`` and is therefore stored as float64.
    per_frame = _heaviest_frame(
        codecs, lambda signal: 8 + long_run_bytes(dtypes.get(signal.name)))
    short_runs = sum(8 - long_run_bytes(dtype) for dtype in signal_dtypes)
    return min(every_signal,
               16 * count * _heaviest_frame(codecs, lambda _signal: 1),
               count * per_frame + min(count, _MIN_SAMPLES - 1) * short_runs)


def _decode_cost_estimate(lookup, id_counts, total_frames, payload_bytes):
    """``(decoded output, decode child ledger)`` bytes for the whole log.

    Mirrors the decode child: the reread columns (:func:`column_bytes`),
    the frame index and the largest message's working set that
    ``decode_can_columns`` reserves, and the decoded output. Messages whose
    display names collide go through the legacy merge and cost more; they
    are not modelled here.
    """
    from .can_columns import column_bytes
    from .can_decode import _FRAME_INDEX_BYTES, _MESSAGE_ROW_BYTES

    decoded = 0
    largest = 0
    for aid, count in id_counts:
        msg = lookup(aid)
        if msg is None:
            continue
        decoded += _decoded_bytes_bound(msg, int(count))
        largest = max(largest, int(count) * (int(msg.length) + _MESSAGE_ROW_BYTES))
    memory = (column_bytes(total_frames, payload_bytes) + _FRAME_INDEX_BYTES * int(total_frames)
              + largest + decoded)
    return decoded, memory


# What a decode child occupies beside its ledger: the interpreter with its
# libraries, and the read's buffers, which the ledger bounds but does not
# charge (``can_columns._DECODE_BYTES``, ``_INFLIGHT_BYTES``) and which grow
# with the log only up to a limit. Resident peaks on macOS, 2026-12-29:
# 152 / 187 / 629 MiB for ledgers of 9 / 53 / 421 MiB (4, 27, 162 MB logs).
_DECODE_PROCESS_BYTES = 128 << 20
_READ_BUFFER_BYTES = 96 << 20


def _decode_process_bytes(memory, columns):
    """Resident size to expect of a decode child charging ``memory`` bytes."""
    return memory + _DECODE_PROCESS_BYTES + min(columns, _READ_BUFFER_BYTES)


def _guarded_decode_estimate(summary, dbc, lookup):
    """Bound known vectorised decode, sort, sparse transport, and parent prepare.

    Per-frame Python fallbacks and names that could merge are deliberately
    outside this model. Unknown and incomplete scans keep ordinary limits.
    Process baseline and allocator margin are calibrated separately.
    """
    from .can_columns import _BATCH_BYTES, _INFLIGHT_BYTES, _MAX_CONTAINER_BYTES, column_bytes
    from .can_decode import _FRAME_INDEX_BYTES, _MESSAGE_ROW_BYTES, _Fallback, _message_plan
    from .import_transport import numeric_transfer_bounds

    frames = summary.total_frames
    if not summary.scan_complete or frames <= 0:
        return None
    names = set()
    owners = dbc.signal_owners()
    event_bytes = time_rows = largest_ledger = largest_work = longest = 0
    for frame_key, count in zip(summary.id_values.tolist(), summary.id_counts.tolist()):
        if count <= 0:
            return None
        message = lookup(frame_key)
        if message is None or not message.signals:
            continue
        try:
            _codecs, plans = _message_plan(message)
        except _Fallback:
            return None
        if any(plan.kind == "linear_int_object" for plan in plans.values()):
            return None
        display = [name for name, _unit in _signal_display_meta(message, owners).values()]
        if len(display) != len(message.signals) or len(set(display)) != len(display):
            return None
        if names.intersection(display):
            return None
        names.update(display)

        # Truncated frames and multiplexed branches may give each signal a
        # different row mask and timestamp buffer. Count all signals here.
        signals = len(display)
        min_payload = summary.minimum_payload_bytes
        shared_time = (min_payload is not None and min_payload >= message.length
                       and not _message_is_multiplexed(message))
        times = 1 if shared_time else signals
        event_bytes += 8 * count * times + sum(
            stored_values_bound(plans[signal.name].raw_dtype, count) for signal in message.signals)
        time_rows += count * times
        longest = max(longest, count)
        largest_ledger = max(largest_ledger, count * (message.length + _MESSAGE_ROW_BYTES))
        # Padded payload matrix/gather plus retained masks, local/global row
        # arrays, and active/cached multiplexer values in the codec walk.
        row_scratch = 8 if shared_time else 32 * signals
        largest_work = max(largest_work, count * (2 * message.length + _MESSAGE_ROW_BYTES
                                                 + row_scratch))
    if not event_bytes:
        return None
    transfer = numeric_transfer_bounds(event_bytes, 2 * len(names) + 1)
    if transfer is None:
        return None
    disk, numeric, manifest = transfer
    # The assembly ledger charges the offset buffer plus its largest copied
    # chunk. No individual chunk exceeds the largest field in the full log.
    resident = column_bytes(frames, summary.payload_bytes)
    read_ledger = resident + max(8 * frames, summary.payload_bytes)
    index = _FRAME_INDEX_BYTES * frames
    ledger = read_ledger + index + largest_ledger + event_bytes
    # Upper estimate for the BLF bounded prefetch, object tail and batches.
    # Use this larger read allowance for CANoe too until calibrated per reader.
    container = _MAX_CONTAINER_BYTES
    read_peak = read_ledger + 2 * _INFLIGHT_BYTES + 4 * (_BATCH_BYTES + 5 * container)
    decode_peak = resident + index + 32 * frames + largest_work + event_bytes
    # Original and reordered event arrays can coexist. Cached permutations
    # track distinct time arrays; one sort's temporary vectors are active.
    sort_peak = resident + 2 * event_bytes + 8 * time_rows + 32 * longest
    write_peak = event_bytes + 8 * longest + manifest
    output = max(disk, numeric)
    # Source time survives transfer. FileData estimates Fs using full diffs,
    # percentile work arrays, gap indices and a Python list of gap boundaries.
    prepare = 96 * longest
    receive = output + prepare + manifest
    return {
        "ledger_bytes": ledger,
        "worker_bytes": max(ledger, read_peak, decode_peak, sort_peak, write_peak),
        "output_bytes": output,
        "receive_bytes": receive,
        "prepare_bytes": prepare,
    }


def _empty_blf_dbc_probe(dbc_paths, total_frames, *, reason, **overrides):
    values = {
        "dbc_paths": tuple(str(path) for path in dbc_paths),
        "total_frame_count": int(total_frames),
        "total_frame_id_count": 0,
        "matched_frame_count": None,
        "matched_frame_id_count": 0,
        "decode_sample_count": 0,
        "sampled_matched_frame_count": 0,
        "decoded_sample_count": 0,
        "signal_names": (),
        "sampling_strategy": "incomplete",
        "sampling_complete": False,
        "estimate_unavailable_reason": reason,
    }
    values.update(overrides)
    return BlfDbcProbe(**values)


def _probe_blf_dbc_frames(frames, dbc_paths, progress_callback=None, cancel_check=None):
    total_frames = len(frames)
    dbc_paths = tuple(str(path) for path in dbc_paths)

    def cancelled():
        return callable(cancel_check) and bool(cancel_check())

    if cancelled():
        return _empty_blf_dbc_probe(
            dbc_paths, total_frames, reason="cancelled",
        )
    if total_frames <= 0:
        # Nothing to conclude from, in either direction. Say so rather than
        # returning a "complete" probe whose every number is zero.
        return _empty_blf_dbc_probe(
            dbc_paths, total_frames, reason="no_frames",
        )

    dbc = _load_dbc_database(dbc_paths)
    keys = _frame_key_column(frames)

    def key_at(position, arbitration_id):
        return int(keys[position]) if keys is not None else frame_key(arbitration_id)

    try:
        seen_keys = ({int(k) for k in np.unique(keys).tolist()} if keys is not None
                     else {frame_key(aid) for _t, aid, _payload in frames})
    except IndexError:
        return _empty_blf_dbc_probe(
            dbc_paths, total_frames, reason="truncated_sample",
        )
    dbc.raise_for_conflicts(seen_keys)
    lookup = _cached_message_lookup(dbc)
    frame_ids = set()
    matched_frame_ids = set()
    matched_frame_count = 0
    id_counts = defaultdict(int)
    payload_bytes = 0

    step = max(1, total_frames // 80)
    _emit_progress(progress_callback, 0, _PROBE_PROGRESS_TOTAL)
    try:
        for index, (_timestamp, arbitration_id, payload) in enumerate(frames, 1):
            if cancelled():
                return _empty_blf_dbc_probe(
                    dbc_paths, total_frames, reason="cancelled",
                )
            key = key_at(index - 1, arbitration_id)
            frame_ids.add(key)
            id_counts[key] += 1
            if isinstance(payload, (bytes, bytearray)):
                payload_bytes += len(payload)  # a corrupt sample is refused below
            if lookup(key) is not None:
                matched_frame_count += 1
                matched_frame_ids.add(key)
            if index % step == 0 or index == total_frames:
                _emit_progress(
                    progress_callback,
                    (_PROBE_SCAN_PROGRESS_END * index) // total_frames,
                    _PROBE_PROGRESS_TOTAL,
                )
    except IndexError:
        return _empty_blf_dbc_probe(
            dbc_paths, total_frames, reason="truncated_sample",
        )

    statistical = _statistical_probe_indices(frames)

    def statistical_sample(position):
        row = statistical[position]
        _timestamp, arbitration_id, payload = frames[row]
        return key_at(row, arbitration_id), payload

    def discovery_sample():
        statistical_set = set(statistical)
        for frame_index in _discovery_probe_indices(frames):
            if frame_index in statistical_set:
                continue
            _timestamp, arbitration_id, payload = frames[frame_index]
            yield key_at(frame_index, arbitration_id), payload

    probe = _probe_blf_dbc_samples(
        dbc_paths,
        lookup,
        total_frames=total_frames,
        frame_id_count=len(frame_ids),
        matched_frame_count=matched_frame_count,
        matched_frame_id_count=len(matched_frame_ids),
        statistical_count=len(statistical),
        statistical_sample=statistical_sample,
        discovery_sample=discovery_sample,
        progress_callback=progress_callback,
        cancelled=cancelled,
        cost_estimate=_decode_cost_estimate(
            lookup, id_counts.items(), total_frames, payload_bytes),
        display_names=_display_namer(dbc),
    )
    return _with_merged_definitions(probe, dbc, seen_keys)


def _probe_blf_dbc_summary(summary, dbc_paths, progress_callback=None, cancel_check=None,
                           excluded_keys=(), *, dbc_binding=None):
    """``_probe_blf_dbc_frames`` on a :class:`~mf4_analyzer.io.can_columns.CanLogSummary`.

    The frame probe reads only the full id histogram and the two bounded
    samples a summary carries, so the result is field-for-field the same
    (spec 2026-12-10 A7) without the frames crossing processes.
    """
    from .can_columns import column_bytes
    total_frames = int(summary.total_frames)
    binding = resolve_can_binding(dbc_paths, excluded_keys, dbc_binding=dbc_binding)
    dbc_paths = () if binding is None else binding.paths

    def cancelled():
        return callable(cancel_check) and bool(cancel_check())

    if cancelled():
        return _empty_blf_dbc_probe(dbc_paths, total_frames, reason="cancelled")
    if total_frames <= 0:
        return _empty_blf_dbc_probe(dbc_paths, total_frames, reason="no_frames")

    dbc = _load_dbc_database(dbc_paths, dbc_binding=binding)
    if binding is not None:
        dbc = dbc.excluding(binding.excluded_keys)
    dbc.raise_for_conflicts(summary.id_values.tolist(), channels_for=summary.channels_for)
    lookup = _cached_message_lookup(dbc)
    _emit_progress(progress_callback, 0, _PROBE_PROGRESS_TOTAL)
    matched_frame_count = 0
    matched_frame_ids = 0
    for aid, count in zip(summary.id_values.tolist(), summary.id_counts.tolist()):
        if lookup(aid) is not None:
            matched_frame_count += int(count)
            matched_frame_ids += 1
    if cancelled():
        return _empty_blf_dbc_probe(dbc_paths, total_frames, reason="cancelled")
    _emit_progress(progress_callback, _PROBE_SCAN_PROGRESS_END, _PROBE_PROGRESS_TOTAL)
    statistical = summary.statistical
    discovery = summary.discovery
    statistical_keys = statistical.keys
    discovery_keys = discovery.keys

    def statistical_sample(position):
        _timestamp, _arbitration_id, payload = statistical.frame(position)
        return int(statistical_keys[position]), payload

    def discovery_sample():
        for position in range(len(discovery)):
            _timestamp, _arbitration_id, payload = discovery.frame(position)
            yield int(discovery_keys[position]), payload

    probe = _probe_blf_dbc_samples(
        dbc_paths,
        lookup,
        total_frames=total_frames,
        frame_id_count=int(summary.id_values.size),
        matched_frame_count=matched_frame_count,
        matched_frame_id_count=matched_frame_ids,
        statistical_count=len(statistical),
        statistical_sample=statistical_sample,
        discovery_sample=discovery_sample,
        progress_callback=progress_callback,
        cancelled=cancelled,
        cost_estimate=_decode_cost_estimate(
            lookup, zip(summary.id_values.tolist(), summary.id_counts.tolist()),
            total_frames, summary.payload_bytes),
        display_names=_display_namer(dbc),
    )
    probe = _with_merged_definitions(
        probe, dbc, summary.id_values.tolist(), scan_complete=summary.scan_complete,
    )
    if probe.estimated_decode_memory_bytes is not None:
        probe = dataclasses.replace(probe, estimated_process_bytes=_decode_process_bytes(
            probe.estimated_decode_memory_bytes,
            column_bytes(total_frames, summary.payload_bytes)))
    if probe.is_match and probe.sampling_complete and probe.dbc_binding.configuration_digest:
        probe = dataclasses.replace(probe, memory_estimate=_guarded_decode_estimate(summary, dbc, lookup))
    return probe


def _with_merged_definitions(probe, dbc, keys, *, scan_complete=True):
    """Attach the compatible-duplicate lines and observed members to the probe."""
    return dataclasses.replace(
        probe, merged_definitions=dbc.compatible_duplicates(keys), dbc_binding=dbc.binding,
        scan_complete=scan_complete,
    )


def _probe_blf_dbc_samples(dbc_paths, lookup, *, total_frames, frame_id_count,
                           matched_frame_count, matched_frame_id_count,
                           statistical_count, statistical_sample, discovery_sample,
                           progress_callback, cancelled, cost_estimate=(None, None),
                           display_names=None):
    """Decision layer shared by the frame-list and summary probes.

    Decodes the statistical sample, then (only when that sample was not the
    whole log) the discovery sample, and builds the ``BlfDbcProbe``.
    ``statistical_sample(position)`` returns ``(id, payload)`` and may raise
    ``IndexError``; ``discovery_sample()`` yields ``(id, payload)`` lazily.
    ``cost_estimate`` is ``_decode_cost_estimate``'s pair; it is copied onto
    the probe and decides nothing here.
    ``display_names(msg, raw names)`` maps cantools signal names to the
    channel names the decode publishes (:func:`_display_namer`), so
    ``BlfDbcProbe.signal_names`` lists real, loadable channels.
    """
    if display_names is None:
        def display_names(_msg, names):
            return names
    estimated_decoded, estimated_memory = cost_estimate
    complete_scan = total_frames <= _PROBE_DECODE_CAP
    sampling_strategy = (
        "complete" if complete_scan else "stratified_front_mid_tail"
    )
    sample_matched = 0
    sample_decoded = 0
    signal_names = set()
    sampling_complete = True
    reason = None
    decode_total = max(1, statistical_count)
    decode_step = max(1, decode_total // 80)

    for decode_index in range(1, statistical_count + 1):
        if cancelled():
            sampling_complete = False
            reason = "cancelled"
            break
        try:
            arbitration_id, payload = statistical_sample(decode_index - 1)
        except IndexError:
            sampling_complete = False
            reason = "truncated_sample"
            break
        if not isinstance(payload, (bytes, bytearray)):
            sampling_complete = False
            reason = "corrupt_sample"
            break
        msg = lookup(arbitration_id)
        if msg is not None:
            sample_matched += 1
            decoded = _decode_can_payload(msg, payload)
            if decoded:
                numeric_values = _numeric_decoded_values(decoded)
                if numeric_values:
                    sample_decoded += 1
                    signal_names.update(display_names(
                        msg, (sig_name for sig_name, _value in numeric_values)))
        if decode_index % decode_step == 0 or decode_index == decode_total:
            _emit_progress(
                progress_callback,
                _PROBE_SCAN_PROGRESS_END + (
                    (_PROBE_SAMPLE_PROGRESS_END - _PROBE_SCAN_PROGRESS_END)
                    * decode_index
                ) // decode_total,
                _PROBE_PROGRESS_TOTAL,
            )

    # Discovery pass: independent budget, own cap, names only.  Skipped when
    # the statistical sample already covered every frame — that is the only
    # case where discovery can add nothing, and it keeps the O(n) scan inside
    # the branch that actually consumes it instead of running per candidate.
    discovery_decoded = 0
    if sampling_complete and not complete_scan:
        discovery = []
        samples = iter(discovery_sample())
        while True:
            try:
                discovery.append(next(samples))
            except (StopIteration, IndexError):
                # A truncated frame list ends discovery where it broke,
                # keeping what was found before (legacy behaviour).
                break
        discovery_total = max(1, len(discovery))
        discovery_step = max(1, discovery_total // 40)
        for position, (arbitration_id, payload) in enumerate(discovery, 1):
            if cancelled():
                break
            if position % discovery_step == 0 or position == discovery_total:
                _emit_progress(
                    progress_callback,
                    _PROBE_SAMPLE_PROGRESS_END + (
                        (_PROBE_DECODE_PROGRESS_END - _PROBE_SAMPLE_PROGRESS_END)
                        * position
                    ) // discovery_total,
                    _PROBE_PROGRESS_TOTAL,
                )
            if not isinstance(payload, (bytes, bytearray)):
                continue
            msg = lookup(arbitration_id)
            if msg is None:
                continue
            decoded = _decode_can_payload(msg, payload)
            if not decoded:
                continue
            numeric_values = _numeric_decoded_values(decoded)
            if numeric_values:
                discovery_decoded += 1
                signal_names.update(display_names(
                    msg, (sig_name for sig_name, _value in numeric_values)))

    if not sampling_complete:
        return BlfDbcProbe(
            dbc_paths=dbc_paths,
            total_frame_count=total_frames,
            total_frame_id_count=frame_id_count,
            matched_frame_count=matched_frame_count,
            matched_frame_id_count=matched_frame_id_count,
            decode_sample_count=0,
            sampled_matched_frame_count=0,
            decoded_sample_count=0,
            signal_names=tuple(sorted(signal_names)),
            sampling_strategy="incomplete",
            sampling_complete=False,
            estimate_unavailable_reason=reason,
            estimated_decoded_bytes=estimated_decoded,
            estimated_decode_memory_bytes=estimated_memory,
        )

    probe = BlfDbcProbe(
        dbc_paths=dbc_paths,
        total_frame_count=total_frames,
        total_frame_id_count=frame_id_count,
        matched_frame_count=matched_frame_count,
        matched_frame_id_count=matched_frame_id_count,
        decode_sample_count=statistical_count,
        sampled_matched_frame_count=sample_matched,
        decoded_sample_count=sample_decoded,
        signal_names=tuple(sorted(signal_names)),
        sampling_strategy=sampling_strategy,
        sampling_complete=True,
        estimate_unavailable_reason=None,
        discovery_decoded_count=discovery_decoded,
        estimated_decoded_bytes=estimated_decoded,
        estimated_decode_memory_bytes=estimated_memory,
    )
    # 100% means "the result exists", not "a phase finished".
    _emit_progress(
        progress_callback, _PROBE_PROGRESS_TOTAL, _PROBE_PROGRESS_TOTAL,
    )
    return probe


def _decode_blf_with_dbc(frames, dbc_paths, t0, progress_callback=None, cancel_check=None):
    """Decode raw CAN frames into named physical signals using one or more DBCs.

    ``cancel_check`` is polled every ``can_decode._CANCEL_STRIDE`` frames and
    raises ``CanReadCancelled``; it does not change the decoded output.
    """
    from .can_decode import _CANCEL_STRIDE, _raise_if_cancelled

    dbc = _load_dbc_database(dbc_paths)
    keys = _frame_key_column(frames)
    if keys is None:
        keys = [frame_key(aid) for _t, aid, _payload in frames]
    dbc.raise_for_conflicts(set(np.unique(np.asarray(keys, dtype=np.uint32)).tolist()))
    lookup = _cached_message_lookup(dbc)

    # A signal name in more than one message is ambiguous; qualify only those
    # as ``<Message>.<Signal>`` so the common-case unique names stay short.
    sig_owners = dbc.signal_owners()

    meta_cache = {}
    mux_cache = {}
    times_shared = {}
    shared_key_for = {}
    t_lists = defaultdict(list)
    v_lists = defaultdict(list)
    units = {}
    total_frames = max(1, len(frames))
    step = max(1, total_frames // 80)
    _emit_progress(progress_callback, 0, 1000)
    for index, (t, _aid, payload) in enumerate(frames, 1):
        if index % _CANCEL_STRIDE == 1:
            _raise_if_cancelled(cancel_check)
        msg = lookup(keys[index - 1])
        if msg is None:
            if index % step == 0 or index == total_frames:
                _emit_progress(progress_callback, index * 850 // total_frames, 1000)
            continue  # frame id not in this DBC
        decoded = _decode_can_payload(msg, payload)
        if not decoded:
            if index % step == 0 or index == total_frames:
                _emit_progress(progress_callback, index * 850 // total_frames, 1000)
            continue  # CRC/length/multiplex mismatch on this frame
        numeric_values = _numeric_decoded_values(decoded)
        if not numeric_values:
            if index % step == 0 or index == total_frames:
                _emit_progress(progress_callback, index * 850 // total_frames, 1000)
            continue
        msg_id = id(msg)
        layout = meta_cache.get(msg_id)
        if layout is None:
            layout = _signal_display_meta(msg, sig_owners)
            meta_cache[msg_id] = layout
        multiplexed = mux_cache.get(msg_id)
        if multiplexed is None:
            multiplexed = _message_is_multiplexed(msg)
            mux_cache[msg_id] = multiplexed
        share_times = (not multiplexed) and (len(numeric_values) == len(layout))
        if share_times:
            t_shared = times_shared.get(msg_id)
            if t_shared is None:
                t_shared = []
                times_shared[msg_id] = t_shared
            t_shared.append(t)
        for sig_name, fval in numeric_values:
            meta = layout.get(sig_name)
            if meta is None:
                disp = _display_signal_name(msg.name, sig_name, sig_owners)
                unit = ""
            else:
                disp, unit = meta
            v_lists[disp].append(fval)
            if share_times:
                shared_key_for[disp] = msg_id
            else:
                t_lists[disp].append(t)
            if disp not in units:
                units[disp] = unit
        if index % step == 0 or index == total_frames:
            _emit_progress(progress_callback, index * 850 // total_frames, 1000)

    if not v_lists:
        raise ValueError(
            "选中的 DBC 与该 BLF 不匹配：没有任何帧被解码成功。\n"
            "请确认 DBC 是否对应这条总线，或重新打开时跳过 DBC、以原始字节查看。"
        )
    shared_arrays = {
        msg_id: np.asarray(ts, dtype=np.float64)
        for msg_id, ts in times_shared.items()
    }
    series = {}
    for name, vals in v_lists.items():
        msg_id = shared_key_for.get(name)
        if msg_id is not None and shared_arrays[msg_id].size == len(vals):
            t_arr = shared_arrays[msg_id]
        else:
            t_arr = np.asarray(t_lists[name], dtype=np.float64)
        series[name] = (t_arr, np.asarray(vals, dtype=np.float64))
    return _assemble_blf_channels(
        series,
        units,
        t0,
        progress_callback=lambda current, total: _emit_progress(
            progress_callback,
            850 + (150 * current) // max(1, total),
            1000,
        ),
    )


def _decode_blf_columns(columns, dbc_paths, t0, progress_callback=None, cancel_check=None,
                        excluded_keys=(), *, dbc_binding=None):
    """Vectorised counterpart of :func:`_decode_blf_with_dbc` for frame columns.

    Same channel names, units, column order, ``Time`` axis and values
    (spec 2026-12-10 D3; ``tests/test_can_decode.py``). Messages the numpy
    path cannot reproduce exactly are decoded per frame by cantools and
    logged. Selected DBCs that would give a frame key two meanings, or two
    messages one output name, raise
    :class:`~mf4_analyzer.io.dbc_set.DbcConflictError` before any decode.
    """
    from .can_decode import decode_can_columns

    # ``excluded_keys``: messages the user chose to skip after a conflict.
    binding = resolve_can_binding(dbc_paths, excluded_keys, dbc_binding=dbc_binding)
    dbc = _load_dbc_database(dbc_paths, dbc_binding=binding)
    if binding is not None:
        dbc = dbc.excluding(binding.excluded_keys)
    _emit_progress(progress_callback, 0, 1000)
    result = decode_can_columns(
        columns,
        dbc,
        cancel_check=cancel_check,
        progress_callback=lambda current, total: _emit_progress(
            progress_callback, (850 * current) // max(1, total), 1000,
        ),
    )
    if not result.series:
        raise ValueError(
            "选中的 DBC 与该 BLF 不匹配：没有任何帧被解码成功。\n"
            "请确认 DBC 是否对应这条总线，或重新打开时跳过 DBC、以原始字节查看。"
        )
    return _assemble_blf_channels(
        result.series,
        result.units,
        t0,
        dbc_binding=dbc.binding,
        progress_callback=lambda current, total: _emit_progress(
            progress_callback,
            850 + (150 * current) // max(1, total),
            1000,
        ),
    )


def _raw_blf_columns(columns, t0, progress_callback=None):
    """Columnar counterpart of :func:`_raw_blf_channels` (same channels and values)."""
    n = len(columns)
    _emit_progress(progress_callback, 0, 1000)
    if n == 0:
        raise ValueError("BLF 帧不含可解析的数据字节")
    from .import_limits import get_import_budget

    budget = get_import_budget()
    order = np.argsort(columns.ids, kind="stable")
    unique_ids, group_starts = np.unique(columns.ids[order], return_index=True)
    group_ends = np.r_[group_starts[1:], n]
    first_rows = order[group_starts]
    series = {}
    units = {}
    total_ids = max(1, unique_ids.size)
    id_step = max(1, total_ids // 80)
    by_first = np.argsort(first_rows, kind="stable")
    for index, group in enumerate(by_first.tolist(), 1):
        aid = int(unique_ids[group])
        rows = order[group_starts[group]:group_ends[group]]
        lengths = columns.lengths[rows].astype(np.int64)
        width = int(lengths.max()) if rows.size else 0
        if width:
            # One float64 column per payload byte plus the id's time array.
            budget.reserve(8 * rows.size * (width + 1), label="CAN raw byte channels")
            ts = columns.times[rows]
            gather = columns.offsets[rows][:, None] + np.arange(width)
            inside = np.arange(width) < lengths[:, None]
            values = np.full((rows.size, width), np.nan, dtype=np.float64)
            values[inside] = columns.payload[gather[inside]]
            prefix = f"0x{aid:X}"
            for b in range(width):
                name = f"{prefix}.byte{b}"
                series[name] = (ts, np.ascontiguousarray(values[:, b]))
                units[name] = ""
        if index % id_step == 0 or index == total_ids:
            _emit_progress(progress_callback, 500 + (250 * index) // total_ids, 1000)
    if not series:
        raise ValueError("BLF 帧不含可解析的数据字节")

    def map_assembly(current, total):
        if current > 0:
            _emit_progress(progress_callback, 750 + (200 * current) // max(1, total), 1000)

    result = _assemble_blf_channels(series, units, t0, progress_callback=map_assembly)
    _emit_progress(progress_callback, 1000, 1000)
    return result


def _raw_blf_channels(frames, t0, progress_callback=None):
    """Database-free fallback: expose each CAN id's payload bytes as channels
    (``0x1F3.byte0`` …). Values are raw bytes (0–255), not engineering units —
    enough to eyeball traffic when no DBC is supplied."""
    by_id_t = defaultdict(list)
    by_id_d = defaultdict(list)
    total_frames = max(1, len(frames))
    frame_step = max(1, total_frames // 80)
    _emit_progress(progress_callback, 0, 1000)
    for index, (t, aid, payload) in enumerate(frames, 1):
        by_id_t[aid].append(t)
        by_id_d[aid].append(payload)
        if index % frame_step == 0 or index == total_frames:
            _emit_progress(
                progress_callback,
                (500 * index) // total_frames,
                1000,
            )

    series = {}
    units = {}
    total_ids = max(1, len(by_id_d))
    id_step = max(1, total_ids // 80)
    for index, (aid, payloads) in enumerate(by_id_d.items(), 1):
        ts = np.asarray(by_id_t[aid], dtype=np.float64)
        width = max((len(d) for d in payloads), default=0)
        prefix = f"0x{aid:X}"
        for b in range(width):
            name = f"{prefix}.byte{b}"
            vals = np.fromiter(
                (d[b] if b < len(d) else np.nan for d in payloads),
                dtype=np.float64, count=len(payloads),
            )
            series[name] = (ts, vals)
            units[name] = ""
        if index % id_step == 0 or index == total_ids:
            _emit_progress(
                progress_callback,
                500 + (250 * index) // total_ids,
                1000,
            )
    if not series:
        raise ValueError("BLF 帧不含可解析的数据字节")

    def map_assembly(current, total):
        if current > 0:
            _emit_progress(
                progress_callback,
                750 + (200 * current) // max(1, total),
                1000,
            )

    result = _assemble_blf_channels(
        series,
        units,
        t0,
        progress_callback=map_assembly,
    )
    _emit_progress(progress_callback, 1000, 1000)
    return result
