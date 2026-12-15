"""Process-local admission for interactive FFT-vs-Time and Batch.

Result and display buffers already resident are reflected in the OS snapshot.
Only work admitted but still in flight occupies the ledger.
"""
from __future__ import annotations

from dataclasses import replace
import logging
from threading import Lock

from .signal.spectrogram import (
    DEFAULT_MAX_AMPLITUDE_BYTES, SpectrogramBudgetError, estimate_spectrogram,
)
from .system_memory import available_memory_bytes

logger = logging.getLogger(__name__)

MIB = 1024 ** 2
MAX_AMPLITUDE_BYTES = 128 * MIB
# Headroom for float64 display, masks, percentiles, pixel conversion and
# reference changes. The result itself is included in the compute allowance.
GUI_PEAK_MULTIPLE = 7
BATCH_IMAGE_PEAK_MULTIPLE = 8
# x/y vectors, optional flattening copy, three DataFrame columns and matrix.
BATCH_TABLE_PEAK_MULTIPLE = 16


class SpectrogramDisplayBudgetError(ValueError):
    pass


class _Reservation:
    def __init__(self, owner, peak):
        self._owner = owner
        self.peak = peak

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()

    def release(self):
        self._owner.release(self)


class SpectrogramResources:
    def __init__(self):
        self._lock = Lock()
        self._active = set()
        self._opening_peak = None
        self._logged_fallback = False

    def _remaining(self, fallback):
        available = available_memory_bytes()
        if available is None and not self._logged_fallback:
            logger.warning("Available memory probe failed; using FFT-vs-Time 64 MiB fallback")
            self._logged_fallback = True
        peak = fallback if available is None else max(0, int(available) // 5)
        if self._active:
            # The opening snapshot precedes these jobs' allocations. Also
            # honor fresher pressure without subtracting the same in-flight
            # bytes from a later OS snapshot after they become resident.
            peak = min(peak, self._opening_peak - sum(r.peak for r in self._active))
        return max(0, peak), available is None

    def _reserve(self, peak, remaining):
        if not self._active:
            self._opening_peak = remaining
        hold = _Reservation(self, peak)
        self._active.add(hold)
        return hold

    def release(self, hold):
        with self._lock:
            self._active.discard(hold)
            if not self._active:
                self._opening_peak = None

    def admit_compute(self, n_samples, params, *, auto_window=None,
                      peak_multiple=GUI_PEAK_MULTIPLE, output_bytes=0):
        estimate = estimate_spectrogram(n_samples, params.nfft, params.overlap)
        # Keep headroom for admitted source conversion and clock rebuilding,
        # along with coordinates, frame starts and one FFT's working arrays.
        scratch = n_samples * 24 + (estimate.frames + estimate.nfft) * 64
        fallback_peak = max(scratch + DEFAULT_MAX_AMPLITUDE_BYTES,
                            output_bytes + peak_multiple * DEFAULT_MAX_AMPLITUDE_BYTES)
        with self._lock:
            remaining, fallback = self._remaining(fallback_peak)
            cap = DEFAULT_MAX_AMPLITUDE_BYTES if fallback else MAX_AMPLITUDE_BYTES
            limit = max(0, min(cap, remaining - scratch,
                               (remaining - output_bytes) // peak_multiple))
            estimate = replace(estimate, max_amplitude_bytes=limit)
            if not estimate.fits:
                raise SpectrogramBudgetError(estimate, fs=params.fs, auto_window=auto_window)
            peak = max(scratch + estimate.amplitude_bytes,
                       output_bytes + peak_multiple * estimate.amplitude_bytes)
            hold = self._reserve(peak, remaining)
        return estimate, hold

    def admit_display(self, amplitude_bytes, *, db, db_cache_hit, z_auto):
        # Cached dB needs no second float64 matrix. Every replot can replace a
        # boolean mask and rebuild the image, and auto dB has percentile work.
        multiple = 3 if db and db_cache_hit else 5
        if db and z_auto:
            multiple += 1
        needed = int(amplitude_bytes) * multiple
        with self._lock:
            remaining, _ = self._remaining(GUI_PEAK_MULTIPLE * DEFAULT_MAX_AMPLITUDE_BYTES)
            if needed > remaining:
                raise SpectrogramDisplayBudgetError(
                    f'重绘预计新增 {needed / MIB:.2f} MiB，'
                    f'当前余量 {remaining / MIB:.2f} MiB。请释放内存后重试。')
            return self._reserve(needed, remaining)


spectrogram_resources = SpectrogramResources()
