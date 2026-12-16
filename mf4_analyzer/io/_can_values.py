"""Lossless storage for long, constant CAN event columns."""

import numpy as np

_MIN_SAMPLES = 4096


def is_compact_event_values(values):
    """Recognize our immutable broadcast, excluding views over mutable samples."""
    return (values.strides == (0,) and values.size >= _MIN_SAMPLES
            and not values.flags.writeable and isinstance(values.base, np.ndarray)
            and isinstance(values.base.base, bytes))


def compact_event_values(values):
    """Keep the logical float64 vector, detaching a constant from its allocation."""
    if values.ndim != 1 or values.dtype != np.float64 or values.size < _MIN_SAMPLES:
        return values
    # Float equality would merge signed zeros and miss repeated NaN payloads.
    bits = values.view(np.uint64)
    if bits.strides != (0,) and not np.all(bits == bits[0]):
        return values
    # Immutable bytes prevent re-enabling writes through the broadcast's base.
    sample = np.frombuffer(values[:1].tobytes(), dtype=np.float64)
    return np.broadcast_to(sample, values.shape)
