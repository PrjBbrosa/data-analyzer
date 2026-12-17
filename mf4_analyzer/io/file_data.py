"""FileData: per-file in-memory channel container."""
from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .._palette import FILE_PALETTES
from .channel_edit_log import ChannelEditLog
from .channel_frame import frame_column_names, frame_get_column, frame_row_count
from .native_signal_store import NativeSignalStore, SourceClosedError
from .sample_origin import SampleOriginTable
from ..sampling_estimate import estimate_sampling

logger = logging.getLogger(__name__)


# Authoritative set of channel names treated as the time master.
# Compared case-insensitively. Used both internally by FileData and by
# UI probe paths (e.g. mf4_analyzer.ui.drawers.batch.input_panel) so the
# filter stays consistent across loaded-file and disk-probe code paths.
_TIME_NAMES = frozenset({
    'time', 't', 'zeit', 'timestamp', 'time_s', 'time(s)', 't(s)',
})

# Display budgets for the file's short label (``short_name``). The plain
# (no-suffix) base fits within ``_SHORT_NAME_BUDGET``; when a ``label_suffix``
# is appended the elided base is held within ``_SHORT_NAME_BUDGET_WITH_SUFFIX``
# so the total ``"<base> ·<suffix>"`` stays compact. These match the historical
# ``stem[:18]`` / ``stem[:14]`` head-truncation widths so existing layouts keep
# the same overall label length.
_SHORT_NAME_BUDGET = 18
_SHORT_NAME_BUDGET_WITH_SUFFIX = 14

# Single code-point ellipsis used as the middle marker (NOT three dots) so the
# elided label stays exactly ``budget`` code points wide.
_MIDDLE_ELLIPSIS = "…"  # …

TIME_AXIS_REBUILD_REASONS = frozenset({
    "auto_nonuniform",
    "manual",
    "project_restore",
})
# Provenance written before 2026-12-05 has no other method: the rebuild used
# the median interval. Keep it as the read default for those payloads.
TIME_AXIS_PROVENANCE_METHOD = "median_dt"
# What a rebuild records now (spec 2026-12-05 sampling-rate estimate D2/D3):
# automatic rebuilds use the segment-mean rate, every other reason a rate
# somebody specified (the Fs field, a manual rebuild, a saved project rate).
TIME_AXIS_REBUILD_METHODS = {"auto_nonuniform": "segment_mean"}
TIME_AXIS_SPECIFIED_METHOD = "specified_fs"


def middle_ellipsis(text, budget):
    """Shorten ``text`` to at most ``budget`` code points, eliding the MIDDLE.

    Unlike head-truncation (``text[:budget]``), this keeps BOTH a leading and a
    trailing segment joined by a single ``…`` so the differentiating tail of an
    over-long, common-prefixed filename survives (the multi-file same-name root
    cause was head-truncation collapsing two distinct files to one label).

    Contract:
        * ``len(text) <= budget`` (or a too-small budget) -> ``text`` is returned
          BYTE-IDENTICAL (no ellipsis is ever introduced when not needed).
        * otherwise the result is exactly ``budget`` code points: a leading
          segment, ``…``, and a trailing segment, with the trailing segment
          given the extra code point when ``budget - 1`` is odd so the
          differentiating tail is favored.
        * code-point based (``str`` slicing), so multi-byte / CJK names are
          counted by character, never split mid-codepoint.

    ``budget`` below 3 cannot hold ``head + … + tail`` meaningfully, so the
    function degrades to plain head-truncation (``text[:budget]``) there.
    """
    s = str(text)
    if budget is None or budget < 0:
        return s
    if len(s) <= budget:
        return s
    if budget < 3:
        # Not enough room for head + ellipsis + tail; fall back to head cut.
        return s[:budget]
    keep = budget - 1  # code points kept around the single-char ellipsis
    head = keep // 2
    tail = keep - head  # favors the differentiating tail when keep is odd
    return f"{s[:head]}{_MIDDLE_ELLIPSIS}{s[-tail:] if tail else ''}"


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z",
    )


def _optional_float(value):
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(number):
        return None
    return number


def time_axis_spacing_stats(time_array, fs, *, cancel_token=None):
    """Return ``(relative_jitter, dt_min, dt_max)`` or ``None``.

    ``relative_jitter`` is ``max|dt - 1/fs| / (1/fs)``, the same quantity
    ``FileData.is_time_axis_uniform`` compares to the spectrogram tolerance.
    """
    if time_array is None:
        return None
    from ..signal.validation import SelectedSamples, sample_spacing_stats
    arr = time_array if isinstance(time_array, SelectedSamples) else np.asarray(time_array)
    if arr.ndim != 1 or arr.size < 2:
        return None
    sample_rate = _optional_float(fs)
    if sample_rate is None or sample_rate <= 0:
        return None
    return sample_spacing_stats(arr, sample_rate, cancel_token=cancel_token)


@dataclass(frozen=True)
class TimeAxisProvenance:
    """Frozen snapshot of the axis that was replaced by a rebuild."""

    reason: str
    method: str
    original_fs: float | None
    original_time_source: str
    estimated_fs: float | None
    relative_jitter: float | None
    dt_min: float | None
    dt_max: float | None
    n_samples: int
    applied_at: str

    def to_dict(self):
        return {
            "reason": self.reason,
            "method": self.method,
            "original_fs": self.original_fs,
            "original_time_source": self.original_time_source,
            "estimated_fs": self.estimated_fs,
            "relative_jitter": self.relative_jitter,
            "dt_min": self.dt_min,
            "dt_max": self.dt_max,
            "n_samples": int(self.n_samples),
            "applied_at": self.applied_at,
        }

    @classmethod
    def from_dict(cls, payload):
        if payload is None:
            return None
        if not isinstance(payload, Mapping):
            return None
        try:
            n_samples = int(payload.get("n_samples") or 0)
        except (TypeError, ValueError):
            n_samples = 0
        return cls(
            reason=str(payload.get("reason") or ""),
            method=str(payload.get("method") or TIME_AXIS_PROVENANCE_METHOD),
            original_fs=_optional_float(payload.get("original_fs")),
            original_time_source=str(payload.get("original_time_source") or ""),
            estimated_fs=_optional_float(payload.get("estimated_fs")),
            relative_jitter=_optional_float(payload.get("relative_jitter")),
            dt_min=_optional_float(payload.get("dt_min")),
            dt_max=_optional_float(payload.get("dt_max")),
            n_samples=n_samples,
            applied_at=str(payload.get("applied_at") or ""),
        )


def build_time_axis_provenance(
    time_array,
    original_fs,
    estimated_fs,
    *,
    reason,
    original_time_source,
    n_samples=None,
    applied_at=None,
    method=None,
):
    """Snapshot the current axis before ``fs`` / ``time_array`` are overwritten."""
    stats = time_axis_spacing_stats(time_array, original_fs)
    if stats is None:
        relative_jitter = dt_min = dt_max = None
    else:
        relative_jitter, dt_min, dt_max = stats
    if n_samples is None:
        if time_array is None:
            n_samples = 0
        else:
            n_samples = int(np.asarray(time_array).size)
    return TimeAxisProvenance(
        reason=str(reason),
        method=str(method or TIME_AXIS_REBUILD_METHODS.get(str(reason), TIME_AXIS_SPECIFIED_METHOD)),
        original_fs=_optional_float(original_fs),
        original_time_source=str(original_time_source or ""),
        estimated_fs=_optional_float(estimated_fs),
        relative_jitter=relative_jitter,
        dt_min=dt_min,
        dt_max=dt_max,
        n_samples=int(n_samples),
        applied_at=str(applied_at or _utc_now_iso()),
    )


def apply_verified_hdf_sampling(fd):
    """Write a verified HEAD HDF interval onto an existing Time column.

    ``FileData(..., fs=...)`` rebuilds ``arange(n)/fs`` and drops a non-zero
    t0. HDF groups already carry the parser's time axis. One-point records
    have no diff, so Fs has to come from the verified ``dt`` rather than the
    1000 Hz default.
    """
    meta = fd.source_metadata
    if not isinstance(meta, Mapping) or not meta.get("sampling_rule"):
        return fd
    try:
        dt = float(meta.get("dt"))
    except (TypeError, ValueError):
        return fd
    if not math.isfinite(dt) or dt <= 0:
        return fd
    fd.fs = 1.0 / dt
    if fd.time_array is not None:
        fd._time_source = "column"
    return fd


def apply_verified_zfd_sampling(fd):
    """Write verified ZFD Fs onto an existing Time column. Does not rebuild Time.

    ``FileData(..., fs=...)`` rebuilds ``arange(n)/fs`` and drops a non-zero
    t0. ZFD groups already carry the file time axis; consumers only need the
    declared interval as Fs, including one-point records that have no diff.
    """
    meta = fd.source_metadata.get("zfd_import")
    if not isinstance(meta, Mapping):
        return fd
    try:
        dt = float(meta.get("time_step_s"))
    except (TypeError, ValueError):
        return fd
    if not math.isfinite(dt) or dt <= 0:
        return fd
    fd.fs = 1.0 / dt
    if fd.time_array is not None:
        fd._time_source = "column"
    return fd


class LegacyAxisUnavailable(RuntimeError):
    """A native FileData was asked for the shared-axis table.

    The attribute name stays in the message so the caller can be found.
    The first axis is never substituted.
    """

    def __init__(self, source_id, attribute):
        self.source_id = str(source_id or "")
        self.attribute = str(attribute)
        super().__init__(
            f"FileData.{self.attribute} 是 legacy-only，native 来源 {self.source_id} "
            "没有公共轴；请使用 read_signal。未选择第一轴作为回退。"
        )


class FileData:
    def __init__(self, fp, df, chs, units, idx=0, *, fs=None,
                 source_metadata=None, channel_metadata=None, label_suffix="",
                 native_store=None, sample_origin=None):
        self.filepath = Path(fp)
        self.filename = self.filepath.name
        self.source_metadata = dict(source_metadata or {})
        self.channel_metadata = dict(channel_metadata or {})
        self.label_suffix = str(label_suffix or "")
        # Middle-ellipsis (NOT head-truncation) so two long filenames that share
        # a long common prefix keep their DIFFERENTIATING tail in the label. The
        # tail matters for human disambiguation; channel IDENTITY is the
        # composite (data_id, name) key on the canvas, so the label is display
        # only and a collision here is now cosmetic, not a data-loss bug.
        stem = self.filepath.stem
        if self.label_suffix:
            base = middle_ellipsis(stem, _SHORT_NAME_BUDGET_WITH_SUFFIX)
            self.short_name = f"{base} ·{self.label_suffix}"
        else:
            self.short_name = middle_ellipsis(stem, _SHORT_NAME_BUDGET)
        self._native_store = None
        self._source_closed = False
        self._data = None
        self._fs = None
        self.channels = chs
        self.channel_units = units
        self.file_index = idx
        self._time_array = None
        self._time_axis_revision = 0
        self._time_source = 'auto'  # 'auto', 'column', 'generated'
        self.time_axis_provenance = None
        # ``SamplingEstimate`` of the imported time column; ``None`` for
        # declared, generated or rebuilt axes.
        self.sampling_estimate = None
        # Editor recipes for this logical source. Empty until the user creates
        # or deletes a channel; closed with the source, never a second copy.
        self.channel_edits = ChannelEditLog()
        self.logical_channels = {}
        self.logical_hidden = set()
        self.session_ephemeral_channels = set()
        # Table columns written by the channel editor rather than the loader.
        self.computed_columns = set()
        # Shared-axis sample origin (v2 MF4 alignment). Empty for every other
        # source; see ``sample_origin_for``.
        self._sample_origins = {}
        self._sample_origin_time_revision = 0
        if native_store is not None:
            if df is not None:
                raise TypeError("native FileData 不接收表格")
            self._bind_native(native_store)
            return
        if df is None:
            raise TypeError("FileData 需要表格或 native_store")
        self.data = df
        self.fs = 1000.0

        if fs is not None:
            self.fs = float(fs)
            self.time_array = np.arange(frame_row_count(df), dtype=float) / self.fs
            self._time_source = 'audio'
        else:
            if "time_column" in self.source_metadata:
                # Exact column identity. Never scan other names or invent 1 kHz.
                self._bind_explicit_time_column(df)
            else:
                # 尝试从列名识别时间列
                for ch in chs:
                    if ch.lower() in _TIME_NAMES:
                        self.time_array = np.asarray(
                            frame_get_column(df, ch), dtype=float,
                        )
                        self._adopt_time_column_rate(self.time_array)
                        break

            apply_verified_zfd_sampling(self)
            apply_verified_hdf_sampling(self)

            if (self.source_metadata.get("source_kind") in {"csv", "excel", "ascii", "tdms"}
                    and "verified_sample_rate" in self.source_metadata):
                rate = self.source_metadata["verified_sample_rate"]
                # A single table timestamp is viewable, but does not imply a
                # rate. The verified formats explicitly mark that as unknown.
                self.fs = 0.0 if rate is None else float(rate)
                if self.time_array is not None:
                    self._time_source = "column"

            # 如果没有时间列，根据采样率生成
            if self.time_array is None:
                self.time_array = np.arange(frame_row_count(df), dtype=float) / self.fs
                self._time_source = 'generated'
        self._sample_origin_time_revision = self._time_axis_revision
        if sample_origin is not None:
            self._bind_sample_origin(sample_origin)

    def _bind_sample_origin(self, table):
        """Keep the per-channel origin of a v2 shared-axis import.

        A table that does not describe this frame (wrong type or row count)
        is a programming error upstream, so it is logged and ignored rather
        than guessed onto the data.
        """
        if not isinstance(table, SampleOriginTable):
            logger.warning("ignoring sample origin of type %s", type(table).__name__)
            return
        rows = frame_row_count(self.data)
        if table.axis_length != rows:
            logger.warning(
                "ignoring sample origin for %s: axis %d rows, frame %d rows",
                self.filename, table.axis_length, rows,
            )
            return
        names = set(self.channels)
        self._sample_origins = {
            name: origin for name, origin in table.channels.items() if name in names
        }

    def sample_origin_for(self, name):
        """Measured-point origin of a loaded channel, or ``None``.

        Pure time translations keep their input's measured-row provenance.
        ``None`` when the source has no origin (other formats, v1 policy,
        native layout), for computed or deleted channels, and when the frame
        no longer has the imported row count. After a time-axis rebuild the
        measured rows stay valid but offsets are withdrawn
        (``offset_at`` returns ``None``). Spec §5.3.
        """
        if self._source_closed:
            return None
        if name in self.logical_channels:
            return self.logical_channels[name].get("sample_origin")
        if (self._native_store is not None or name not in self.channels
                or self.channel_edits.active_derive(name) is not None):
            return None
        origin = self._sample_origins.get(name)
        if origin is None:
            frame_origin = getattr(self.data, "sample_origin_for", None)
            origin = frame_origin(name) if callable(frame_origin) else None
        if origin is None or frame_row_count(self.data) != origin.axis_length:
            return None
        if self._time_axis_revision != self._sample_origin_time_revision:
            return origin.without_offsets()
        return origin

    def _bind_explicit_time_column(self, df):
        column_name = self.source_metadata.get("time_column")
        names = frame_column_names(df)
        if not isinstance(column_name, str) or column_name not in names:
            shown = column_name if isinstance(column_name, str) else repr(column_name)
            raise ValueError(f"时间列 {shown} 不存在，无法建立时间轴")
        values = np.asarray(frame_get_column(df, column_name), dtype=float)
        if values.ndim != 1:
            raise ValueError(f"时间列 {column_name} 不是一维数据，无法建立时间轴")
        self.time_array = values
        self._adopt_time_column_rate(values)

    def _adopt_time_column_rate(self, values):
        """Take Fs from an imported time column: the segment-mean rate.

        Receive-stamped clocks (CAN/XCP) spread around a periodic source;
        their median interval is not the period (spec 2026-12-05 §1.1).
        Only a column ``estimate_sampling`` cannot read (fewer than two
        stamps, a reset, non-finite stamps) keeps the old median rule.
        """
        values = np.asarray(values, dtype=float)
        if values.size < 2:
            return
        estimate = estimate_sampling(values)
        fs = estimate.fs
        if fs is None:
            dt = float(np.median(np.diff(values)))
            fs = 1.0 / dt if dt > 0 else None
        else:
            self.sampling_estimate = estimate
        if fs is not None:
            self.fs = fs
            self._time_source = "column"

    @classmethod
    def from_native_store(cls, fp, store, idx=0, *, source_metadata=None,
                          channel_metadata=None, label_suffix=""):
        """Bind one immutable native store. Does not build a shared table."""
        return cls(
            fp, None, [], {}, idx,
            source_metadata=source_metadata,
            channel_metadata=channel_metadata,
            label_suffix=label_suffix,
            native_store=store,
        )

    def _legacy_blocked(self, attribute):
        source_id = ""
        if self._native_store is not None:
            source_id = self._native_store.source_id
        raise LegacyAxisUnavailable(source_id, attribute)

    def _bind_native(self, store):
        if not isinstance(store, NativeSignalStore):
            raise TypeError("native_store 必须是 NativeSignalStore")
        if store.closed:
            raise SourceClosedError("已关闭的 native store 不能绑定到 FileData")
        self._native_store = store
        self._data = None
        self._fs = None
        self._time_array = None
        self._time_source = "native"
        self.channels = list(store.public_names())
        self.channel_units = dict(store.units())
        merged = dict(self.channel_metadata)
        merged.update(store.channel_metadata())
        self.channel_metadata = merged
        self.source_metadata = dict(self.source_metadata)
        self.source_metadata["layout"] = "native"
        self.source_metadata["renamed_channels"] = list(store.renamed_channels())
        self.source_metadata.setdefault("source_root", "root")

    @property
    def native_store(self):
        return self._native_store

    @property
    def is_native(self):
        return self._native_store is not None

    @property
    def source_closed(self):
        return bool(self._source_closed)

    def close_source(self):
        """Drop this source. A job hold keeps the same store, not a sample copy."""
        self._source_closed = True
        self.logical_channels.clear()
        self.logical_hidden.clear()
        self.session_ephemeral_channels.clear()
        if self._native_store is not None:
            self._native_store.close()

    def job_hold(self):
        return JobSourceHold(self)

    @property
    def data(self):
        if self._native_store is not None:
            self._legacy_blocked("data")
        return self._data

    @data.setter
    def data(self, value):
        if getattr(self, "_native_store", None) is not None:
            self._legacy_blocked("data")
        self._data = value

    @property
    def fs(self):
        if self._native_store is not None:
            self._legacy_blocked("fs")
        return self._fs

    @fs.setter
    def fs(self, value):
        if getattr(self, "_native_store", None) is not None:
            self._legacy_blocked("fs")
        self._fs = value

    @property
    def time_array(self):
        if self._native_store is not None:
            self._legacy_blocked("time_array")
        return self._time_array

    @time_array.setter
    def time_array(self, value):
        if getattr(self, "_native_store", None) is not None:
            self._legacy_blocked("time_array")
        self._time_array = value
        self._time_axis_revision = int(getattr(self, "_time_axis_revision", 0)) + 1

    @property
    def time_axis_revision(self):
        if self._native_store is not None:
            self._legacy_blocked("time_axis_revision")
        return int(self._time_axis_revision)

    @property
    def source_instance_token(self):
        return id(self)

    def rebuild_time_axis(self, fs, *, reason='manual'):
        """Rebuild ``time_array`` as ``arange(n) / fs``.

        ``reason`` is keyword-only so duck-typed fakes that only accept
        ``(self, new_fs)`` keep working at call sites that inspect the
        signature or catch ``TypeError``. Snapshot provenance from the
        current axis *before* overwrite so two consecutive rebuilds record
        the immediate neighbor, not the original original.
        """
        if self._native_store is not None:
            self._legacy_blocked("rebuild_time_axis")
        n = len(self.data)
        snapshot = build_time_axis_provenance(
            self.time_array,
            self.fs,
            fs,
            reason=reason,
            original_time_source=str(self._time_source or ""),
            n_samples=n,
        )
        self.fs = fs
        self.time_array = np.arange(n, dtype=float) / fs
        self.sampling_estimate = None
        if reason == 'manual':
            self._time_source = 'manual'
        elif reason == 'auto_nonuniform':
            self._time_source = 'auto_rebuilt'
        self.time_axis_provenance = snapshot

    def is_audio_source(self):
        """True iff this file was imported from an audio/video track."""
        return self.source_metadata.get('source_kind') == 'audio'

    def is_time_axis_uniform(self, tolerance=None):
        """Pre-flight predicate matching SpectrogramAnalyzer._validate_time_axis.

        Returns ``True`` iff the analyzer's compute step would NOT raise
        ``non-uniform time axis: ...`` for the current ``time_array`` at
        the current ``self.fs``. The decision rule mirrors
        :func:`mf4_analyzer.signal.spectrogram.SpectrogramAnalyzer._validate_time_axis`
        exactly:

          * length < 2  -> ``True`` (degenerate, defer to caller's
            ``len(sig) < 2`` guard).
          * any ``dt <= 0`` -> ``False`` (non-monotonic, the extreme
            non-uniform case).
          * ``max|dt - 1/fs| / (1/fs) > tolerance`` -> ``False``.
          * otherwise ``True`` (the analyzer would accept).

        ``tolerance`` defaults to
        :data:`mf4_analyzer.signal.spectrogram.DEFAULT_TIME_JITTER_TOLERANCE`
        (the analyzer's own kwarg default). Do NOT hardcode a different
        threshold here -- the whole point of this predicate is that the
        UI pre-flight and the worker's validator agree.

        Analysis entry points use this predicate for diagnostics; valid
        non-uniform axes are reconstructed locally by
        :func:`mf4_analyzer.analysis_time_axis.prepare_analysis_time_axis`
        before dispatching their worker.  The source time axis is preserved.
        """
        if tolerance is None:
            # Imported here to avoid a hard dep at import-time / cycle risk.
            from ..signal.spectrogram import DEFAULT_TIME_JITTER_TOLERANCE
            tolerance = DEFAULT_TIME_JITTER_TOLERANCE
        t = self.time_array
        if t is None:
            return True
        arr = np.asarray(t, dtype=float)
        if arr.ndim != 1 or arr.size < 2:
            return True
        fs = _optional_float(self.fs)
        if fs is None or fs <= 0:
            # No nominal_dt is meaningful; defer rebuild to the caller.
            return False
        stats = time_axis_spacing_stats(arr, fs)
        if stats is None:
            return True
        relative_jitter, dt_min, _dt_max = stats
        if dt_min <= 0:
            return False
        return relative_jitter <= float(tolerance)

    def time_axis_relative_jitter(self):
        """Return ``max|dt-1/fs|/(1/fs)`` for the current axis, or ``None``."""
        stats = time_axis_spacing_stats(self.time_array, self.fs)
        if stats is None:
            return None
        return stats[0]

    def suggested_fs_from_time_axis(self):
        """Best-effort Fs estimate from the existing ``time_array``.

        The segment-mean rate of ``sampling_estimate.estimate_sampling``:
        recording gaps are cut out of the span, so they do not pull the
        rate down, and receive-stamp spread averages out (the median
        interval does not: spec 2026-12-05 §1.1). A reset or non-finite
        axis falls back to the median positive interval, then ``self.fs``.
        The rebuild popover uses it as the seed value.
        """
        t = self.time_array
        if t is None:
            return float(self.fs)
        arr = np.asarray(t, dtype=float)
        if arr.size < 2:
            return float(self.fs)
        estimated = estimate_sampling(arr).fs
        if estimated is not None:
            return float(estimated)
        dt = np.diff(arr)
        # A reset or non-finite axis: fall back to the median of the
        # well-ordered majority, as before.
        positive = dt[dt > 0]
        if positive.size == 0:
            return float(self.fs)
        median_dt = float(np.median(positive))
        if not np.isfinite(median_dt) or median_dt <= 0:
            return float(self.fs)
        return 1.0 / median_dt

    def get_signal_channels(self):
        if self._native_store is not None:
            if self._native_store.closed or self._source_closed:
                raise SourceClosedError("来源已关闭")
            return [name for name in dict.fromkeys((*self._native_store.public_names(),
                                                    *self.logical_channels))
                    if name not in self.logical_hidden or name in self.logical_channels]
        names = self.channels
        if self.logical_channels:
            names = dict.fromkeys((*names, *self.logical_channels))
        if "time_column" in self.source_metadata:
            explicit = self.source_metadata.get("time_column")
            return [c for c in names if c != explicit]
        return [c for c in names if c.lower() not in _TIME_NAMES]

    def get_prefixed_channel(self, ch):
        return f"[{self.short_name}] {ch}"

    def get_color_palette(self):
        return FILE_PALETTES[self.file_index % len(FILE_PALETTES)]


class JobSourceHold:
    """A job owner holds the FileData, which holds the store. No sample copy."""

    def __init__(self, file_data):
        self.file_data = file_data

    @property
    def native_store(self):
        return self.file_data.native_store


def _occurrence_key(value):
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return (int(value[0]), int(value[1]))
        except (TypeError, ValueError):
            return None
    return None


def resolve_saved_signal_name(file_data, name, occurrence=None):
    """Match a saved signal name without guessing.

    A current signal name wins. Otherwise a same-source physical occurrence
    or a unique ``renamed_channels`` original→renamed entry may match. Two
    candidates, a disagreement, or no candidate returns ``None`` so the
    caller keeps its existing missing-channel path.
    """
    signals = [str(channel) for channel in file_data.get_signal_channels()]
    signal_set = set(signals)
    wanted = str(name)
    metadata = getattr(file_data, "source_metadata", {}) or {}
    channel_metadata = getattr(file_data, "channel_metadata", {}) or {}
    renamed = metadata.get("renamed_channels") or []
    occ = _occurrence_key(occurrence)

    by_occ = []
    if occ is not None:
        if isinstance(channel_metadata, Mapping):
            for channel, facts in channel_metadata.items():
                if str(channel) not in signal_set or not isinstance(facts, Mapping):
                    continue
                if _occurrence_key(facts.get("physical_occurrence")) == occ:
                    by_occ.append(str(channel))
        for entry in renamed:
            if not isinstance(entry, Mapping):
                continue
            renamed_name = str(entry.get("renamed") or "")
            if renamed_name not in signal_set:
                continue
            if _occurrence_key(entry.get("physical_occurrence")) == occ:
                by_occ.append(renamed_name)
        by_occ = list(dict.fromkeys(by_occ))

    old_hits = []
    for entry in renamed:
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("original")) != wanted:
            continue
        renamed_name = str(entry.get("renamed") or "")
        if renamed_name in signal_set:
            old_hits.append(renamed_name)
    old_hits = list(dict.fromkeys(old_hits))

    if occ is not None:
        if len(by_occ) != 1:
            return None
        chosen = by_occ[0]
        if wanted in signal_set and chosen != wanted:
            return None
        if old_hits and chosen not in old_hits:
            return None
        return chosen
    if wanted in signal_set:
        return wanted
    if len(old_hits) == 1:
        return old_hits[0]
    return None
