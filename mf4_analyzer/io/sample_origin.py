"""Which shared-axis points of a channel are real measurements (sample origin).

Produced by the v2 value-preserving MF4 alignment
(``shared_axis_alignment.py``), carried on ``DataFrame.attrs["sample_origin"]``
across the import subprocess and bound to ``FileData``. Spec:
docs/analyzer/specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md §5.

Both classes are immutable and return themselves from ``copy``/``deepcopy``:
pandas deep-copies ``DataFrame.attrs`` on every column access, and copying
the slot arrays there would cost milliseconds per read.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def _readonly(array, dtype):
    out = np.asarray(array)
    if out.dtype != dtype:
        raise ValueError(f"sample origin array must be {np.dtype(dtype).name}")
    if out.ndim != 1:
        raise ValueError("sample origin arrays are one-dimensional")
    if out.flags.writeable:
        out = out.view()
        out.flags.writeable = False
    return out


@dataclass(frozen=True, eq=False)
class SampleOrigin:
    """Measured points of one channel on a shared axis of ``axis_length`` rows.

    ``slots is None`` means every row is a measured point with zero offset
    (identity). Otherwise ``slots`` (int32, strictly increasing) are the
    measured rows and ``offset_s`` (float32) is raw time minus axis time.
    ``offsets_valid`` is false once the host rebuilt its time axis.
    """

    axis_length: int
    slots: np.ndarray | None = None
    offset_s: np.ndarray | None = None
    offsets_valid: bool = True

    def __post_init__(self):
        length = int(self.axis_length)
        if length < 0:
            raise ValueError("axis_length must be non-negative")
        object.__setattr__(self, "axis_length", length)
        object.__setattr__(self, "offsets_valid", bool(self.offsets_valid))
        if self.slots is None:
            if self.offset_s is not None:
                raise ValueError("offset_s requires slots")
            return
        slots = _readonly(self.slots, np.int32)
        offsets = _readonly(self.offset_s, np.float32)
        if slots.shape != offsets.shape:
            raise ValueError("slots and offset_s differ in length")
        if slots.size:
            if int(slots[0]) < 0 or int(slots[-1]) >= length:
                raise ValueError("slot outside the axis")
            if slots.size > 1 and not np.all(slots[1:] > slots[:-1]):
                raise ValueError("slots must be strictly increasing")
        object.__setattr__(self, "slots", slots)
        object.__setattr__(self, "offset_s", offsets)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    @property
    def kind(self) -> str:
        return "all" if self.slots is None else "slots"

    @property
    def nbytes(self) -> int:
        if self.slots is None:
            return 0
        return int(self.slots.nbytes + self.offset_s.nbytes)

    def _position(self, idx):
        idx = int(idx)
        if idx < 0 or idx >= self.axis_length:
            return None
        if self.slots is None:
            return idx
        pos = int(np.searchsorted(self.slots, idx))
        if pos < self.slots.size and int(self.slots[pos]) == idx:
            return pos
        return None

    def is_measured(self, idx) -> bool:
        return self._position(idx) is not None

    def offset_at(self, idx):
        """Raw time minus axis time at a measured row, or ``None``.

        ``None`` for interpolated / endpoint-hold rows and for any row once
        the time axis was rebuilt.
        """
        if not self.offsets_valid:
            return None
        pos = self._position(idx)
        if pos is None:
            return None
        if self.slots is None:
            return 0.0
        return float(self.offset_s[pos])

    def measured_slots(self, i0=0, i1=None) -> np.ndarray:
        """Measured rows in ``[i0, i1)`` (int64)."""
        stop = self.axis_length if i1 is None else min(int(i1), self.axis_length)
        start = max(int(i0), 0)
        if stop <= start:
            return np.empty(0, dtype=np.int64)
        if self.slots is None:
            return np.arange(start, stop, dtype=np.int64)
        lo = int(np.searchsorted(self.slots, start, side="left"))
        hi = int(np.searchsorted(self.slots, stop, side="left"))
        return self.slots[lo:hi].astype(np.int64)

    def measured_mask(self) -> np.ndarray:
        mask = np.zeros(self.axis_length, dtype=bool)
        if self.slots is None:
            mask[:] = True
        else:
            mask[self.slots] = True
        return mask

    def without_offsets(self) -> "SampleOrigin":
        if not self.offsets_valid:
            return self
        return SampleOrigin(
            axis_length=self.axis_length,
            slots=self.slots,
            offset_s=self.offset_s,
            offsets_valid=False,
        )


@dataclass(frozen=True, eq=False)
class SampleOriginTable:
    """All channels of one shared-axis frame; keys are final column names."""

    policy: str
    axis_length: int
    channels: dict = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.policy, str):
            raise ValueError("policy must be a string")
        length = int(self.axis_length)
        object.__setattr__(self, "axis_length", length)
        channels = {}
        for name, origin in dict(self.channels).items():
            if not isinstance(origin, SampleOrigin):
                raise ValueError("channel origin must be a SampleOrigin")
            if origin.axis_length != length:
                raise ValueError("channel origin axis length differs from the table")
            channels[str(name)] = origin
        object.__setattr__(self, "channels", channels)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    @property
    def nbytes(self) -> int:
        return sum(origin.nbytes for origin in self.channels.values())

    def get(self, name):
        return self.channels.get(name)
