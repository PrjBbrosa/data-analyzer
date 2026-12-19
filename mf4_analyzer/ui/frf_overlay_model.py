"""Qt-free model for one FRF pane drawing several directed pairs (plan T7).

The window hands the canvas an ordered tuple of :class:`FrfPairEntry` --
one per successful ``(input_key, output_key)`` of the applied request, in
the pane's selection order.  Everything here is pure data so the cursor,
pin and remark rules can be tested without a canvas.

Spec S6: each pair is drawn on its own frequency grid, keeps its invalid
mask, and a cursor reads every visible pair at the same *physical* Hz from
its own grid -- outside the pair's coverage, or on an invalid bin, the
reading is missing ("—"); it is never clamped to an end point and never
borrows a neighbour across an invalid run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Mapping
from functools import lru_cache

import numpy as np

# View palette slots that follow the response blue.  The palette's own blue,
# red and amber are skipped: too close to the response blue, the crimson and
# the orange once Graphite lifts them.
_VIEW_PALETTE_SLOTS = (1, 2, 3, 7, 5, 8, 11)


@lru_cache(maxsize=1)
def frf_pair_colors() -> tuple[str, ...]:
    """Stored pair colors: the historical single-pair blue, then View colors.

    Painting maps them through ``display_data_color``, so a theme switch
    recolors every pair.  The palettes live in Qt-side modules; importing
    them here on first use keeps this module itself free of Qt.
    """
    from ._color_utils import FRF_RESPONSE_COLOR
    from .view_state import default_view_tab_color

    return (FRF_RESPONSE_COLOR,
            *(default_view_tab_color(slot) for slot in _VIEW_PALETTE_SLOTS))


def frf_pair_color(selection_index: int) -> str:
    """Color of the output at ``selection_index`` in the pane's selection.

    Indexed by selection, not by completion order or by the successful
    subset, so a failed second output never shifts the third one's color.
    """
    colors = frf_pair_colors()
    return colors[max(0, int(selection_index)) % len(colors)]


def normalize_key(value):
    """``(fid, channel)`` as strings, or ``None``."""
    return _key(value)


def _key(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    fid, channel = value
    if fid is None or channel is None or not str(fid) or not str(channel):
        return None
    return (str(fid), str(channel))


def normalize_pair(value):
    """``((in_fid, in_ch), (out_fid, out_ch))`` or ``None``."""
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    left, right = _key(value[0]), _key(value[1])
    if left is None or right is None:
        return None
    return (left, right)


@dataclass(frozen=True)
class FrfPairEntry:
    """One accepted pair to draw.  ``context`` carries labels and units."""

    pair: tuple
    result: object
    context: Mapping = field(default_factory=dict)
    color: str = ""
    detail: str = ""

    @property
    def input_key(self):
        return self.pair[0]

    @property
    def output_key(self):
        return self.pair[1]

    @property
    def output_label(self) -> str:
        return str(self.context.get("output_label") or self.pair[1][1])

    @property
    def input_label(self) -> str:
        return str(self.context.get("input_label") or self.pair[0][1])

    @property
    def label(self) -> str:
        return f"{self.output_label}/{self.input_label}"


def validate_frf_result_arrays(result):
    """Return ``(frequencies, transfer, coherence)`` or raise ``ValueError``.

    Same rule as the historical single-pair ``set_result``: one-dimensional
    and equal length *within* the result.  Different pairs may have
    different lengths and grids.
    """
    frequencies = np.asarray(result.frequencies, dtype=np.float64)
    transfer = np.asarray(result.transfer, dtype=np.complex128)
    coherence = np.asarray(result.coherence, dtype=np.float64)
    if frequencies.ndim != 1 or transfer.ndim != 1 or coherence.ndim != 1:
        raise ValueError("FRF result arrays must be one-dimensional")
    if not (frequencies.size == transfer.size == coherence.size):
        raise ValueError("FRF result arrays must have equal length")
    return frequencies, transfer, coherence


def validate_frf_entries(entries) -> tuple[FrfPairEntry, ...]:
    """Check every entry before anything is painted (all or nothing)."""
    checked = []
    seen = set()
    for entry in tuple(entries or ()):
        if not isinstance(entry, FrfPairEntry):
            raise TypeError("FRF overlay entries must be FrfPairEntry")
        pair = normalize_pair(entry.pair)
        if pair is None:
            raise ValueError(f"FRF overlay entry has no valid pair: {entry.pair!r}")
        if pair[1] in seen:
            raise ValueError(f"FRF overlay output listed twice: {pair[1]!r}")
        seen.add(pair[1])
        validate_frf_result_arrays(entry.result)
        checked.append(entry if pair == entry.pair else FrfPairEntry(
            pair=pair, result=entry.result, context=entry.context,
            color=entry.color, detail=entry.detail,
        ))
    if not checked:
        raise ValueError("FRF overlay needs at least one pair")
    return tuple(checked)


def grid_half_step(frequencies) -> float:
    """Half the typical bin spacing; the coverage margin of a grid."""
    finite = np.asarray(frequencies, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size < 2:
        return 0.0
    steps = np.diff(np.sort(finite))
    steps = steps[steps > 0]
    if steps.size == 0:
        return 0.0
    return float(np.median(steps)) / 2.0


def nearest_valid_index(frequencies, valid, hz, *, ordered_margin=None):
    """Index of the bin nearest to ``hz`` on this grid, or ``None``.

    ``None`` when ``hz`` lies outside the grid's coverage (beyond half a bin
    past either end) or when the nearest bin itself is invalid -- the
    reading never walks across an invalid run to a farther neighbour.  An
    exact midpoint resolves to the lower bin. A drawing with a strictly
    increasing finite grid can cache its half-step as ``ordered_margin``
    when it changes, so mouse moves need only a binary search per pair.
    Pass ``valid=None`` for frequency-only lookup with per-metric validity
    checked by the consumer.
    """
    try:
        query = float(hz)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(query):
        return None
    freq = np.asarray(frequencies, dtype=np.float64)
    if ordered_margin is not None and freq.size:
        if query < freq[0] - ordered_margin or query > freq[-1] + ordered_margin:
            return None
        index = int(np.searchsorted(freq, query))
        if index and (index == freq.size or query - freq[index - 1] <= freq[index] - query):
            index -= 1
    else:
        indices = np.flatnonzero(np.isfinite(freq))
        if not indices.size:
            return None
        values = freq[indices]
        margin = grid_half_step(values)
        if query < float(values.min()) - margin or query > float(values.max()) + margin:
            return None
        errors = np.abs(values - query)
        ties = indices[errors == np.min(errors)]
        index = int(ties[np.argmin(freq[ties])])
    if valid is None:
        return index
    mask = np.asarray(valid, dtype=bool)
    if mask.shape != freq.shape or not bool(mask[index]):
        return None
    return index


__all__ = [
    "FrfPairEntry",
    "frf_pair_color",
    "frf_pair_colors",
    "grid_half_step",
    "nearest_valid_index",
    "normalize_key",
    "normalize_pair",
    "validate_frf_entries",
    "validate_frf_result_arrays",
]
