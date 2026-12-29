"""Lossless compact storage for CAN event columns.

A decoded CAN signal is logically a float64 vector. Two layouts store less:

* a long constant keeps one sample behind an immutable broadcast
  (:func:`compact_event_values`);
* a long integer signal keeps its raw samples as the narrowest integer type
  plus the conversion that turns them into float64
  (:class:`ScaledEventValues`).

:func:`convert_raw_values` is the only implementation of the conversion, so
the decoder and the stored form cannot drift apart by a bit, and
:func:`stored_sample_bytes` is the only rule for what a sample costs: the
decode ledger and both probe estimates use it.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

_MIN_SAMPLES = 4096
_DENSE_SAMPLE_BYTES = 8

# Narrowest first; integer signals wider than the last one stay float64.
_RAW_DTYPES = {
    False: ((8, np.dtype(np.uint8)), (16, np.dtype(np.uint16)), (32, np.dtype(np.uint32))),
    True: ((8, np.dtype(np.int8)), (16, np.dtype(np.int16)), (32, np.dtype(np.int32))),
}
_RAW_DTYPE_SET = frozenset(dtype for column in _RAW_DTYPES.values() for _bits, dtype in column)


def convert_raw_values(raw, kind, scale, offset):
    """``raw`` as physical float64 values in cantools' order of operations.

    ``linear_int`` is exact int64 arithmetic with one final rounding, while
    ``linear`` rounds the raw value to float64 first; swapping them changes
    bits. ``raw`` is never modified. Python float arithmetic yields inf / nan
    without a warning, so numpy must stay silent too.
    """
    with np.errstate(all="ignore"):
        if kind == "identity":
            return raw.astype(np.float64)
        if kind == "linear_int":
            exact = raw.astype(np.int64)
            exact *= np.int64(scale)
            exact += np.int64(offset)
            return exact.astype(np.float64)
        if kind == "linear":
            values = raw.astype(np.float64)
            values *= float(scale)
            values += float(offset)
            return values
        if kind == "linear_int_object":
            exact = raw.astype(object) * int(scale) + int(offset)
            return np.fromiter((float(x) for x in exact), np.float64, count=raw.size)
    raise ValueError(f"unknown CAN conversion {kind!r}")


def _conversion_fits(dtype, kind, scale, offset):
    """Whether raw values of ``dtype`` may be stored with this conversion."""
    if kind == "identity":
        return type(scale) is int and type(offset) is int and (scale, offset) == (1, 0)
    if kind == "linear_int":
        # Every raw value of the type must convert without int64 overflow.
        return (type(scale) is int and type(offset) is int
                and (1 << (8 * dtype.itemsize)) * abs(scale) + abs(offset) < (1 << 62))
    if kind == "linear":
        return (type(scale) is float and type(offset) is float
                and math.isfinite(scale) and math.isfinite(offset))
    return False


def _stored_conversion(kind, scale, offset):
    """``(scale, offset)`` as the Python types :class:`ScaledEventValues` keeps."""
    if kind == "identity":
        return 1, 0
    if kind == "linear_int":
        return int(scale), int(offset)
    return float(scale), float(offset)


def raw_storage_dtype(length, signed, kind, scale, offset):
    """Raw type for an integer signal of ``length`` bits, or None to store float64."""
    if kind not in ("identity", "linear_int", "linear"):
        return None
    for bits, dtype in _RAW_DTYPES[bool(signed)]:
        if length <= bits:
            try:
                scale, offset = _stored_conversion(kind, scale, offset)
            except OverflowError:  # an integer factor beyond float64
                return None
            return dtype if _conversion_fits(dtype, kind, scale, offset) else None
    return None


def stored_sample_bytes(raw_dtype, samples):
    """Bytes one value of a decoded signal with ``samples`` samples is charged.

    ``raw_dtype`` is :func:`raw_storage_dtype`'s answer. Constants are charged
    like any other signal: they are only known once decoded.
    """
    if raw_dtype is None or samples < _MIN_SAMPLES:
        return _DENSE_SAMPLE_BYTES
    return raw_dtype.itemsize


def stored_values_bound(raw_dtype, frames):
    """Most bytes a signal can be charged when it decodes in at most ``frames`` frames.

    Multiplexing and truncation may leave fewer samples than frames. A signal
    that drops below ``_MIN_SAMPLES`` is stored as float64 and can then cost
    more than all ``frames`` samples would have cost as raw integers.
    """
    return max(stored_sample_bytes(raw_dtype, frames) * frames,
               _DENSE_SAMPLE_BYTES * min(frames, _MIN_SAMPLES - 1))


@dataclass(frozen=True, eq=False, slots=True)
class ScaledEventValues:
    """Read-only float64 vector stored as raw integers plus their conversion.

    Takes ownership of ``raw`` and makes it read-only. Indexing converts only
    the selected samples; ``np.asarray`` converts all of them. ``nbytes`` is
    what is stored, not the size of the float64 vector.
    """

    raw: np.ndarray
    kind: str
    scale: int | float
    offset: int | float

    def __post_init__(self):
        raw = self.raw
        if type(raw) is not np.ndarray or raw.ndim != 1 or raw.dtype not in _RAW_DTYPE_SET:
            raise ValueError("CAN raw samples must be a 1-D vector of 8/16/32-bit integers")
        if type(self.kind) is not str or not _conversion_fits(
                raw.dtype, self.kind, self.scale, self.offset):
            raise ValueError("invalid CAN raw value conversion")
        raw.setflags(write=False)

    @classmethod
    def from_integers(cls, values, dtype, kind, scale, offset):
        """Store integer ``values`` as ``dtype`` (see :func:`raw_storage_dtype`)."""
        return cls(values.astype(dtype), kind, *_stored_conversion(kind, scale, offset))

    @property
    def dtype(self):
        return np.dtype(np.float64)

    @property
    def ndim(self):
        return 1

    @property
    def shape(self):
        return self.raw.shape

    @property
    def size(self):
        return self.raw.size

    @property
    def nbytes(self):
        return self.raw.nbytes

    def __len__(self):
        return self.raw.size

    def __getitem__(self, index):
        """float64 value(s) at ``index``; only the selected samples are converted."""
        return convert_raw_values(self.raw[index], self.kind, self.scale, self.offset)

    def __array__(self, dtype=None, copy=None):
        if copy is False:
            raise ValueError("converting stored CAN samples always makes a copy")
        values = self[:]
        return values if dtype is None else values.astype(dtype, copy=False)

    def take(self, rows):
        """The samples at ``rows``, still stored as raw integers."""
        return ScaledEventValues(self.raw.take(rows), self.kind, self.scale, self.offset)


def is_compact_event_values(values):
    """Recognize our immutable broadcast, excluding views over mutable samples."""
    return (isinstance(values, np.ndarray)
            and values.strides == (0,) and values.size >= _MIN_SAMPLES
            and not values.flags.writeable and isinstance(values.base, np.ndarray)
            and isinstance(values.base.base, bytes))


def constant_event_values(sample, size):
    """``size`` copies of the one-element float64 array ``sample``, storing one."""
    # Immutable bytes prevent re-enabling writes through the broadcast's base.
    return np.broadcast_to(np.frombuffer(sample.tobytes(), dtype=np.float64), (size,))


def event_values(values):
    """``values`` unchanged if already float64 or stored raw, else as float64."""
    if type(values) is ScaledEventValues or (
            isinstance(values, np.ndarray) and values.dtype == np.float64):
        return values
    return np.asarray(values, dtype=np.float64)


def compact_event_values(values):
    """Keep the logical float64 vector, detaching a constant from its allocation."""
    if type(values) is ScaledEventValues:
        return _compact_scaled(values)
    if values.ndim != 1 or values.dtype != np.float64 or values.size < _MIN_SAMPLES:
        return values
    # Float equality would merge signed zeros and miss repeated NaN payloads.
    bits = values.view(np.uint64)
    if bits.strides != (0,) and not np.all(bits == bits[0]):
        return values
    return constant_event_values(values[:1], values.size)


def _compact_scaled(values):
    if values.size < _MIN_SAMPLES:
        return np.asarray(values)
    # The conversion is monotonic, signed zeros included, so equal bits at
    # both ends mean equal bits everywhere. That also catches a zero scale or
    # an offset that absorbs every step, not only a constant raw value.
    raw = values.raw
    ends = convert_raw_values(np.array([raw.min(), raw.max()], dtype=raw.dtype),
                              values.kind, values.scale, values.offset)
    bits = ends.view(np.uint64)
    if bits[0] != bits[1]:
        return values
    return constant_event_values(ends[:1], values.size)
