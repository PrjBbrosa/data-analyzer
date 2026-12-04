"""Measured-point statistics for shared-axis curves with a sample origin.

The v2 MF4 alignment marks which shared-axis rows are real measurements
(``FileData.sample_origin_for``). Statistics on such a curve use only those
rows; interpolated and endpoint-hold rows never enter min/max/mean.
Spec: docs/analyzer/specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md §6.

UI-neutral (NumPy only). The six figures come from
``time_xaxis.native_sample_statistics`` so legacy measured points and native
samples share one formula.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

NO_MEASURED_POINTS = "无测量点"


def plotted_sample_origin(file_data, channel, *, row_mask=None):
    """Project sparse MF4 provenance onto the rows delivered to a time plot."""
    from mf4_analyzer.io.sample_origin import SampleOrigin

    origin_for = getattr(file_data, "sample_origin_for", None)
    origin = origin_for(channel) if callable(origin_for) else None
    if origin is None or origin.kind == "all":
        return None
    if row_mask is None:
        return origin
    rows = np.flatnonzero(row_mask)
    keep = row_mask[origin.slots]
    return SampleOrigin(
        axis_length=rows.size,
        slots=np.searchsorted(rows, origin.slots[keep]).astype(np.int32),
        offset_s=origin.offset_s[keep],
        offsets_valid=origin.offsets_valid,
    )


def measured_row_mask(file_data, channel, *, row_mask=None, finite_mask=None):
    """Bool mask of the plotted rows that are measured points, or ``None``.

    ``row_mask`` is the time-range selection and ``finite_mask`` the custom-X
    finite selection, applied in that order exactly as the plot rows were
    sliced. ``None`` when the channel has no origin or is fully measured
    (identity), so consumers keep their current path.
    """
    origin_for = getattr(file_data, "sample_origin_for", None)
    if not callable(origin_for):
        return None
    origin = origin_for(channel)
    if origin is None or origin.kind == "all":
        return None
    mask = origin.measured_mask()
    if row_mask is not None:
        mask = mask[np.asarray(row_mask, dtype=bool)]
    if finite_mask is not None:
        mask = mask[np.asarray(finite_mask, dtype=bool)]
    return mask


def measured_statistics(time, values, mask, time_range=None) -> dict:
    """``native_sample_statistics`` over the measured rows only.

    Returns the same keys (``min`` … ``p2p``, ``valid_count``, ``coverage``)
    with ``weighting = "测量点"``; ``valid_count == 0`` means no measured
    point in range.
    """
    from .time_xaxis import native_sample_statistics

    time = np.asarray(time)
    values = np.asarray(values)
    mask = np.asarray(mask, dtype=bool)
    if mask.shape != values.shape or time.shape != values.shape:
        raise ValueError("measured mask does not match the curve")
    series = SimpleNamespace(time=time[mask], values=values[mask])
    result = native_sample_statistics(series, time_range)
    result["weighting"] = "测量点"
    return result
