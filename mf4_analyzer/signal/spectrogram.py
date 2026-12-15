"""2D FFT-vs-time spectrogram analysis without GUI dependencies.

This module is the GUI-free signal-processing core of the FFT vs Time
mode. It owns:

  * the ``SpectrogramParams`` cache key (fs, nfft, window, overlap,
    remove_mean, weighting) — the single authority for the COMPUTE
    parameter set; ``db_reference`` is display-only and lives render-side
    (the canvas ``plot_result`` kwarg), NOT here, so changing it never
    triggers a recompute;
  * the ``SpectrogramResult`` payload returned to the canvas;
  * frame construction (uniform-time validation, hop computation,
    frame center times);
  * the default 64 MiB float32 amplitude memory ceiling;
  * the ``amplitude_to_db`` conversion helper.

Display-only state lives on the canvas, never on params or result —
``amplitude_mode`` (Amplitude vs Amplitude dB), ``cmap``, dynamic range,
and frequency range never trigger a recompute. ``time_jitter_tolerance``
is a kwarg on :meth:`SpectrogramAnalyzer.compute`, NOT a
``SpectrogramParams`` field, so the cache key stays stable across
UI-only display changes.

The dB matrix is NOT cached on the result. The canvas computes it
lazily through :meth:`SpectrogramAnalyzer.amplitude_to_db` (passing the
render-side ``db_reference``) and keeps its own internal cache keyed by
``(epoch_token(result), db_reference)`` (Task 4
in the FFT-vs-Time plan; see lesson
``signal-processing/2026-04-25-cache-consumer-must-be-grepped-not-just-surface``
for the consumer-side grep discipline). Adding caching here would
duplicate state and break the consumer-end contract.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from .fft import one_sided_amplitude
from .weighting import _validate_weighting, a_weighting_gain_linear
from .validation import SelectedSamples, require_finite_samples, sample_spacing_stats


# Hard ceiling on the rendered float32 amplitude matrix size.
# 64 MB ~ 16 M cells, e.g. 4097-bin x 4096-frame.
DEFAULT_MAX_AMPLITUDE_BYTES = 64 * 1024 * 1024

# Default relative-jitter tolerance for the time-axis uniformity check.
# Hoisted to module scope (T2, 2026-04-26) so the FileData pre-flight in
# mf4_analyzer.io.file_data.is_time_axis_uniform can reuse the SAME
# threshold the analyzer's _validate_time_axis would apply -- otherwise
# the pre-flight could pass input the worker would then reject, leaving
# the user in the exact loop the fix was meant to remove.
# Kept as a public module attribute (no leading underscore) precisely so
# downstream pre-flights may import it; do NOT inline this constant
# elsewhere.
DEFAULT_TIME_JITTER_TOLERANCE: float = 1e-3


@dataclass(frozen=True)
class SpectrogramParams:
    """Compute-relevant parameters for ``SpectrogramAnalyzer.compute``.

    These fields form the cache key. Display-only knobs (amplitude
    mode, colormap, dynamic range, frequency range) are NOT here — they
    live on the canvas and never trigger a recompute.
    """

    fs: float
    nfft: int
    window: str = 'hanning'
    overlap: float = 0.5
    remove_mean: bool = True
    weighting: str = 'None'

    def __post_init__(self):
        _validate_weighting(self.weighting)


@dataclass(frozen=True)
class SpectrogramAllocation:
    n_samples: int
    nfft: int
    overlap: float
    hop: int
    freq_bins: int
    frames: int
    amplitude_bytes: int
    max_amplitude_bytes: int

    @property
    def fits(self) -> bool:
        return self.frames > 0 and self.amplitude_bytes <= self.max_amplitude_bytes


def estimate_spectrogram(n_samples: int, nfft: int, overlap: float, *,
                         max_amplitude_bytes: int = DEFAULT_MAX_AMPLITUDE_BYTES
                         ) -> SpectrogramAllocation:
    """Exact O(1) shape including the final, non-duplicate tail frame."""
    from .adaptive import spectrogram_analysis_hop, spectrogram_frame_count_from_hop

    n_samples, nfft = int(n_samples), int(nfft)
    if nfft <= 1:
        raise ValueError('nfft must be > 1')
    if not (0 <= float(overlap) < 1):
        raise ValueError('overlap must be >= 0 and < 1')
    hop = spectrogram_analysis_hop(nfft, overlap)
    frames = spectrogram_frame_count_from_hop(n_samples, nfft, hop)
    bins = nfft // 2 + 1
    return SpectrogramAllocation(n_samples, nfft, float(overlap), hop, bins,
                                 frames, bins * frames * 4, int(max_amplitude_bytes))


def spectrogram_budget_advice(estimate: SpectrogramAllocation, *,
                              fs=None, auto_window=None) -> str:
    """Advise on changing the actual compute settings. Never changes them."""
    from .adaptive import AUTO_MIN_NFFT, requested_auto_nfft, resolve_auto_nfft

    mib = 1024 ** 2
    msg = (f'预计 {estimate.amplitude_bytes / mib:.2f} MiB，'
           f'当前幅值额度 {estimate.max_amplitude_bytes / mib:.2f} MiB。')
    if not estimate.frames:
        return '样本不足，请扩大计算选区。'
    budget = estimate.max_amplitude_bytes
    has_fs = fs is not None and np.isfinite(fs) and fs > 0
    if auto_window is not None and not has_fs:
        return msg + '缺少有效采样率，无法复算自动 NFFT。'

    def candidate(samples, overlap):
        nfft = estimate.nfft
        if auto_window is not None:
            decision = resolve_auto_nfft(fs, samples, auto_window, overlap,
                                         purpose='fft_time')
            if decision.effective_nfft is None:
                return None
            nfft = int(decision.effective_nfft)
        try:
            return estimate_spectrogram(samples, nfft, overlap, max_amplitude_bytes=budget)
        except ValueError:  # A tiny fixed window may have no hop at a UI overlap.
            return None

    if budget < (estimate.nfft // 2 + 1) * 4 and auto_window is None:
        return msg + f'NFFT {estimate.nfft} 连一帧也放不下，请释放内存或调整窗长。'
    if budget < (AUTO_MIN_NFFT // 2 + 1) * 4 and auto_window is not None:
        return msg + '自动 NFFT 的最短窗也放不下一帧，请释放内存。'
    current_percent = estimate.overlap * 100
    for percent in range(min(95, int(current_percent + 1e-9)), -1, -1):
        other = candidate(estimate.n_samples, percent / 100)
        if other is not None and other.fits:
            nfft_text = (f'保持 NFFT {estimate.nfft}' if other.nfft == estimate.nfft
                         else f'复算后自动 NFFT 为 {other.nfft}')
            return (msg + f'可将重叠率从 {current_percent:g}% 调至 {percent}%，'
                    f'{nfft_text}。')

    if auto_window is None:
        frames = budget // ((estimate.nfft // 2 + 1) * 4)
        limit = estimate.nfft + (frames - 1) * estimate.hop
    else:
        # A shorter selection can move into another auto-NFFT window band.
        # Search one upper candidate per possible window, then resolve the
        # actual choice again with the proposed selection and overlap.
        limit = 0
        nfft = requested_auto_nfft(fs, auto_window, purpose='fft_time')
        while nfft >= AUTO_MIN_NFFT:
            frames = budget // ((nfft // 2 + 1) * 4)
            hop = estimate_spectrogram(nfft, nfft, estimate.overlap).hop
            samples = min(estimate.n_samples - 1, nfft + (frames - 1) * hop)
            if frames > 0 and samples >= nfft:
                other = candidate(samples, estimate.overlap)
                if other is not None and other.fits:
                    limit = max(limit, samples)
            nfft //= 2
        if not limit:
            return msg + '当前额度下没有可建议的自动 NFFT 选区，请释放内存或调整重叠率和选区。'
    duration = (f'（均匀采样时约 {(limit - 1) / fs:.3f} s）' if has_fs else
                '（采样率未知，按有效样本数选择）')
    return msg + f'重叠率降至 0% 仍不够，请将当前计算选区缩至 {limit:,} 个样本{duration}。'


class SpectrogramBudgetError(ValueError):
    def __init__(self, estimate: SpectrogramAllocation, *, fs=None, auto_window=None):
        self.estimate = estimate
        self.user_text = spectrogram_budget_advice(estimate, fs=fs, auto_window=auto_window)
        super().__init__(f'memory ceiling exceeded: {estimate.freq_bins} bins x '
                         f'{estimate.frames} frames. {self.user_text}')


@dataclass
class SpectrogramResult:
    """Computed spectrogram payload returned by :meth:`SpectrogramAnalyzer.compute`.

    Attributes
    ----------
    times : numpy.ndarray
        Frame center times in seconds, shape ``(frames,)``.
    frequencies : numpy.ndarray
        One-sided FFT bin frequencies in Hz, shape ``(freq_bins,)``
        where ``freq_bins = nfft // 2 + 1``.
    amplitude : numpy.ndarray
        Linear amplitude matrix, ``float32``, shape
        ``(freq_bins, frames)``. dB conversion happens on the canvas
        via :meth:`SpectrogramAnalyzer.amplitude_to_db`.
    params : SpectrogramParams
        The compute-relevant parameter set used to produce this result.
    channel_name : str
        Source channel name for plot titles and exports.
    unit : str
        Source channel unit (``''`` if unknown).
    metadata : dict
        Implementation-defined extras, e.g. ``frames``, ``hop``,
        ``freq_bins``.
    """

    times: np.ndarray
    frequencies: np.ndarray
    amplitude: np.ndarray
    params: SpectrogramParams
    channel_name: str
    unit: str = ''
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SpectrogramEffectiveFacts:
    """Numerical parameters and measured facts for one completed spectrogram."""

    fs: float
    nfft_requested: int
    nfft: int
    df: float
    window: str
    window_s: float
    hop_s: float
    frames: int
    overlap: float
    n_samples: int
    shortened: bool
    nan_count: int = 0
    is_constant: bool = False
    time_axis: dict | None = None
    fs_conflict: bool = False
    nfft_policy_version: int | None = None
    nfft_mode: str | None = None
    nfft_preferred: int | None = None
    nfft_duration_target: int | None = None
    nfft_status: str | None = None
    nfft_degraded: bool | None = None
    nfft_reason_codes: tuple[str, ...] = ()

    @property
    def nfft_effective(self) -> int:
        return self.nfft

    @property
    def df_hz(self) -> float:
        return self.df

    def to_canonical_dict(self) -> dict:
        nfft = int(self.nfft)
        df = float(self.df)
        payload = {
            "nfft_policy_version": self.nfft_policy_version,
            "nfft_mode": self.nfft_mode,
            "nfft_preferred": self.nfft_preferred,
            "nfft_duration_target": self.nfft_duration_target,
            "nfft_requested": int(self.nfft_requested),
            "nfft_effective": nfft,
            "nfft": nfft,
            "nfft_status": self.nfft_status,
            "nfft_degraded": self.nfft_degraded,
            "nfft_reason_codes": tuple(self.nfft_reason_codes or ()),
            "fs": float(self.fs),
            "df_hz": df,
            "df": df,
            "window": self.window,
            "window_s": float(self.window_s),
            "hop_s": float(self.hop_s),
            "frames": int(self.frames),
            "overlap": float(self.overlap),
            "n_samples": int(self.n_samples),
            "shortened": bool(self.shortened),
            "nan_count": int(self.nan_count),
            "is_constant": bool(self.is_constant),
            "fs_conflict": bool(self.fs_conflict),
        }
        if self.time_axis is not None:
            payload["time_axis"] = self.time_axis
        return payload


def _finite_positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(number) or number <= 0:
        return None
    return number


def spectrogram_facts_from_result(
    result,
    *,
    nfft_requested=None,
    n_samples=None,
    nan_count=0,
    is_constant=False,
    time_axis=None,
    fs_conflict=False,
    nfft_mode=None,
    decision=None,
    nfft_policy_version=None,
    nfft_preferred=None,
    nfft_duration_target=None,
    nfft_status=None,
    nfft_degraded=None,
    nfft_reason_codes=(),
):
    """Build :class:`SpectrogramEffectiveFacts` from a completed result.

    Reads ``result.params`` and ``result.metadata`` only — does not copy
    the analyzer's frame/hop clamp. Empty or non-finite ``fs`` returns
    ``None``.
    """
    if result is None:
        return None
    params = getattr(result, "params", None)
    if params is None:
        return None
    fs_val = _finite_positive(getattr(params, "fs", None))
    if fs_val is None:
        return None
    nfft = int(getattr(params, "nfft", 0) or 0)
    if nfft <= 1:
        return None
    metadata = dict(getattr(result, "metadata", None) or {})
    try:
        n_samples = int(n_samples or 0)
    except (TypeError, ValueError):
        n_samples = 0
    if n_samples <= 0:
        return None
    if nfft_requested is None:
        requested = nfft
    else:
        try:
            requested = int(nfft_requested)
        except (TypeError, ValueError):
            requested = nfft
        if requested <= 0:
            requested = nfft
    overlap = float(getattr(params, "overlap", 0.0) or 0.0)
    hop = metadata.get("hop")
    if hop is None:
        hop = int(nfft * (1.0 - overlap))
    hop_s = float(hop) / fs_val
    frames = metadata.get("frames")
    if frames is None:
        amplitude = getattr(result, "amplitude", None)
        frames = int(np.asarray(amplitude).shape[1]) if amplitude is not None else 0
    axis = time_axis if time_axis is not None else metadata.get("time_axis")
    from .fft import _segmented_auto_policy_fields

    policy = _segmented_auto_policy_fields(
        avg_mode="线性平均",
        nfft_mode=nfft_mode,
        decision=decision,
        nfft_policy_version=nfft_policy_version,
        nfft_preferred=nfft_preferred,
        nfft_duration_target=nfft_duration_target,
        nfft_status=nfft_status,
        nfft_degraded=nfft_degraded,
        nfft_reason_codes=nfft_reason_codes,
    )
    return SpectrogramEffectiveFacts(
        fs=fs_val,
        nfft_requested=int(requested),
        nfft=nfft,
        df=fs_val / float(nfft),
        window=str(getattr(params, "window", "hanning") or "hanning"),
        window_s=float(nfft) / fs_val,
        hop_s=hop_s,
        frames=int(frames),
        overlap=overlap,
        n_samples=n_samples,
        shortened=nfft < int(requested),
        nan_count=int(nan_count or 0),
        is_constant=bool(is_constant),
        time_axis=axis,
        fs_conflict=bool(fs_conflict),
        **policy,
    )


@dataclass(frozen=True)
class _SpectrogramClock:
    size: int
    fs: float
    origin: float

    def __getitem__(self, item):
        start, stop, step = item.indices(self.size)
        return self.origin + np.arange(start, stop, step, dtype=float) / self.fs


class SpectrogramAnalyzer:
    """GUI-free analyzer for the FFT vs Time 2D mode.

    All public methods are static so the class can be imported and
    exercised without instantiation. ``compute`` does the heavy work;
    ``amplitude_to_db`` is the canvas-facing dB helper.
    """

    @staticmethod
    def _frame_starts(n_samples: int, nfft: int, hop: int) -> np.ndarray:
        from .adaptive import spectrogram_frame_starts_from_hop

        return spectrogram_frame_starts_from_hop(n_samples, nfft, hop)

    @staticmethod
    def amplitude_to_db(amplitude, reference: float = 1.0) -> np.ndarray:
        """Linear amplitude -> dB using ``20 * log10(max(amp, eps) / ref)``.

        Floors the input at ``np.finfo(float).tiny`` so log of zero
        does not appear in the result. The canvas-side dB cache (Task 4
        of the FFT-vs-Time plan) is the consumer of this helper —
        callers there are expected to memoize the returned matrix
        keyed by ``(epoch_token(result), db_reference)`` where
        ``epoch_token`` is a monotonic integer assigned at result-store
        time (not ``id(result)``, which is reused once an LRU evicts the
        old object).

        Parameters
        ----------
        amplitude : array_like
            Linear amplitude matrix or scalar.
        reference : float, optional
            dB reference (must be ``> 0``). Default ``1.0`` (the
            "dB re 1 unit" first-version reference).

        Returns
        -------
        numpy.ndarray
            ``float64`` dB values with the same shape as ``amplitude``.
        """
        ref = float(reference)
        if ref <= 0:
            raise ValueError('db_reference must be > 0')
        out = np.array(amplitude, dtype=float, copy=True)
        np.maximum(out, np.finfo(float).tiny, out=out)
        np.divide(out, ref, out=out)
        np.log10(out, out=out)
        np.multiply(out, 20.0, out=out)
        return out[()] if out.ndim == 0 else out

    @staticmethod
    def _validate_time_axis(t, fs: float, tolerance: float, *,
                            materialize=True, cancel_token=None) -> np.ndarray:
        arr = t if isinstance(t, SelectedSamples) else np.asarray(t)
        if arr.ndim != 1:
            raise ValueError('time axis must be one-dimensional')
        SpectrogramAnalyzer._check_time_blocks(arr, fs, tolerance, cancel_token)
        return np.asarray(arr, dtype=float) if materialize else arr

    @staticmethod
    def _check_time_blocks(arr, fs, tolerance, cancel_token):
        if arr.size < 2:
            raise ValueError('time axis is too short')
        require_finite_samples(arr, "time", bounded=True, cancel_token=cancel_token)
        relative_jitter, minimum_step, _maximum_step = sample_spacing_stats(
            arr, fs, cancel_token=cancel_token)
        if minimum_step <= 0:
            # A non-monotonic axis is the extreme case of non-uniform —
            # we surface it under the same "non-uniform" banner so the
            # UI can give one consistent rebuild-time-axis prompt.
            raise ValueError(
                'non-uniform time axis: time samples must be strictly '
                'increasing'
            )
        if relative_jitter > tolerance:
            raise ValueError(
                f'non-uniform time axis: relative_jitter={relative_jitter:.3g} '
                f'exceeds tolerance={tolerance:.3g}'
            )
    @staticmethod
    def _validate_parameters(params):
        weighting = _validate_weighting(params.weighting)
        fs = float(params.fs)
        if fs <= 0:
            raise ValueError('fs must be > 0')
        nfft = int(params.nfft)
        if nfft <= 1:
            raise ValueError('nfft must be > 1')
        if not (0 <= float(params.overlap) < 1):
            raise ValueError('overlap must be >= 0 and < 1')
        return fs, nfft, weighting

    @staticmethod
    def validate_inputs(signal, time, params, time_jitter_tolerance=DEFAULT_TIME_JITTER_TOLERANCE,
                        *, materialize=True, cancel_token=None, rebuild_origin=None):
        fs, nfft, weighting = SpectrogramAnalyzer._validate_parameters(params)
        sig = signal if isinstance(signal, SelectedSamples) else np.asarray(signal)
        if sig.ndim != 1:
            raise ValueError('signal must be one-dimensional')
        require_finite_samples(sig, bounded=True, cancel_token=cancel_token)
        if rebuild_origin is None:
            t = SpectrogramAnalyzer._validate_time_axis(
                time, fs, time_jitter_tolerance, materialize=materialize, cancel_token=cancel_token)
        else:
            # The rejected operation would have rebuilt this axis. Validate
            # that same synthetic clock in blocks, including origin rounding.
            t = _SpectrogramClock(len(sig) if time is None else len(time), fs, rebuild_origin)
            SpectrogramAnalyzer._check_time_blocks(t, fs, time_jitter_tolerance, cancel_token)
            if materialize:
                t = t[:]
        if sig.size != t.size:
            raise ValueError('signal and time must have the same length')
        if sig.size < nfft:
            raise ValueError('signal is shorter than nfft')
        return np.asarray(sig, dtype=float) if materialize else sig, t, fs, nfft, weighting

    @staticmethod
    def compute(
        signal,
        time,
        params: SpectrogramParams,
        channel_name,
        unit: str = '',
        progress_callback: Optional[Callable[[int, int], None]] = None,
        cancel_token: Optional[Callable[[], bool]] = None,
        time_jitter_tolerance: float = DEFAULT_TIME_JITTER_TOLERANCE,
        max_amplitude_bytes: int = DEFAULT_MAX_AMPLITUDE_BYTES,
        *,
        auto_window: float | None = None,
    ) -> SpectrogramResult:
        """Compute the 2D spectrogram for ``signal`` on uniform ``time``.

        Parameters
        ----------
        signal : array_like
            One-dimensional time-domain samples, length ``N``.
        time : array_like
            One-dimensional sample times in seconds, length ``N``.
            Must be strictly increasing and effectively uniform —
            ``max|dt - 1/fs| / (1/fs) <= time_jitter_tolerance``,
            otherwise the call rejects.
        params : SpectrogramParams
            Compute-relevant parameter set (cache key).
        channel_name : str
            Source channel name (for the result payload).
        unit : str, optional
            Source channel unit; ``''`` if unknown.
        progress_callback : callable, optional
            ``(current_frame, total_frames) -> None``. Throttled to
            ~50 emissions per run, plus the final
            ``(total, total)`` emission. Called from the worker thread
            in production; analyzer never touches Qt.
        cancel_token : callable, optional
            ``() -> bool``. Polled at the top of each frame; if it
            returns truthy, the call raises ``RuntimeError``. The
            FFT-vs-Time plan wires this through the worker but does
            NOT add a UI cancel button in Phase 1.
        time_jitter_tolerance : float, optional
            Maximum allowed relative jitter on the time axis. Default
            ``1e-3``. Kept as a kwarg (NOT a ``SpectrogramParams``
            field) so the cache key is stable across UI-only display
            changes.
        max_amplitude_bytes : int, optional
            Pre-flight ceiling on the float32 amplitude matrix size.
            Default 64 MiB. Oversized requests raise ``SpectrogramBudgetError``.
        auto_window : float, optional
            Original automatic window duration for budget advice only.

        Returns
        -------
        SpectrogramResult

        Raises
        ------
        ValueError
            For ``fs <= 0``, ``nfft <= 1``, invalid overlap, length
            mismatch, signal shorter than ``nfft``, non-positive hop,
            non-uniform time axis, or memory ceiling exceeded.
        RuntimeError
            If ``cancel_token`` returns truthy mid-compute.
        """
        fs, nfft, _weighting = SpectrogramAnalyzer._validate_parameters(params)
        signal = np.asarray(signal)
        try:
            estimate = estimate_spectrogram(
                signal.size, nfft, params.overlap, max_amplitude_bytes=max_amplitude_bytes)
        except ValueError:
            # Keep a malformed sample or axis ahead of a hop error.
            SpectrogramAnalyzer.validate_inputs(
                signal, time, params, time_jitter_tolerance,
                materialize=False, cancel_token=cancel_token)
            raise
        sig, t, fs, nfft, weighting = SpectrogramAnalyzer.validate_inputs(
            signal, time, params, time_jitter_tolerance,
            materialize=estimate.fits, cancel_token=cancel_token)
        if not estimate.fits:
            raise SpectrogramBudgetError(estimate, fs=fs, auto_window=auto_window)
        hop, total, freq_bins = estimate.hop, estimate.frames, estimate.freq_bins
        starts = SpectrogramAnalyzer._frame_starts(sig.size, nfft, hop)

        amplitude = np.empty((freq_bins, total), dtype=np.float32)
        times = np.empty(total, dtype=float)
        freq = None
        # Throttle progress callbacks to ~50 emissions over the run,
        # plus a final (total, total) emission for the worker UI.
        progress_step = max(1, total // 50)
        for i, start in enumerate(starts):
            if cancel_token is not None and cancel_token():
                raise RuntimeError('spectrogram computation cancelled')
            frame = sig[start:start + nfft]
            f, amp = one_sided_amplitude(
                frame,
                fs,
                win=params.window,
                nfft=nfft,
                remove_mean=params.remove_mean,
            )
            if freq is None:
                freq = f
            amplitude[:, i] = amp.astype(np.float32, copy=False)
            times[i] = t[start] + (nfft - 1) / (2.0 * fs)
            if progress_callback is not None and (
                (i + 1) % progress_step == 0 or (i + 1) == total
            ):
                progress_callback(i + 1, total)

        if weighting == 'A':
            gain = a_weighting_gain_linear(freq).astype(np.float32, copy=False)
            amplitude *= gain[:, np.newaxis]

        return SpectrogramResult(
            times=times,
            frequencies=np.asarray(freq, dtype=float),
            amplitude=amplitude,
            params=params,
            channel_name=str(channel_name),
            unit=str(unit or ''),
            metadata={
                'frames': total,
                'hop': hop,
                'freq_bins': freq_bins,
                'coverage_start': float(t[int(starts[0])]),
                'coverage_end': float(t[int(starts[-1]) + nfft - 1]),
                'time_start': float(t[0]),
                'time_end': float(t[-1]),
                'window_samples': nfft,
            },
        )
