"""Qt-free cursor-result DTOs and option snapshots.

Presentation HTML, the settings popover, and QSettings persistence stay in
``chart_stack.cursor_display``; ``pg_canvas`` imports this module only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields
from math import isfinite

from .pinned_cursor_state import PinnedCursorBinding


_MARKER_ROLES = {
    "max": "PLOT_CURSOR_MAX_MARKER",
    "min": "PLOT_CURSOR_MIN_MARKER",
}


def cursor_marker_color(kind: str) -> str:
    """Extremum marker color (``"max"`` or ``"min"``) in the running theme.

    Read at draw time: the theme can change while the window is open. The UI
    kit is imported here, not at module import, so consumers that need only
    the cursor facts or identities stay free of Qt.
    """
    from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS

    return PLOT_COLORS[_MARKER_ROLES[kind]]


def _cursor_identity_parts(identity):
    """Return ``(source_id, channel)`` from a composite identity, else ``(None, None)``."""
    parsed = identity
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except (TypeError, ValueError):
            return None, None
    if isinstance(parsed, (tuple, list)) and len(parsed) == 2:
        source_id, channel = parsed[0], parsed[1]
        source_s = "" if source_id is None else str(source_id)
        channel_s = "" if channel is None else str(channel)
        return source_s, channel_s
    return None, None


@dataclass(frozen=True)
class CursorDisplayOptions:
    show_max_point: bool = True
    show_min_point: bool = True
    show_max_value: bool = True
    show_min_value: bool = True
    show_avg_value: bool = True
    show_delta_value: bool = True


_OPTION_NAMES = tuple(item.name for item in fields(CursorDisplayOptions))


@dataclass(frozen=True)
class FftCursorDisplayOptions:
    """Window-local preferences for live spectrum readings only."""

    show_dots: bool = True
    show_frequency: bool = True
    show_bin: bool = False
    show_delta_frequency: bool = True
    show_delta_amplitude: bool = True
    show_max_point: bool = False


@dataclass(frozen=True)
class FrfCursorDisplayOptions:
    """Window-local display choices for live FRF measurements."""

    show_rings: bool = True
    show_magnitude: bool = True
    show_phase: bool = True
    show_coherence: bool = True
    show_delta_frequency: bool = True
    show_delta_magnitude: bool = True
    show_delta_phase: bool = True
    show_delta_coherence: bool = True
    show_max_point: bool = False
    show_min_point: bool = False


@dataclass(frozen=True)
class CursorDisplayBranch:
    label: str
    current_value: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    avg_value: float | None = None
    delta_value: float | None = None


@dataclass(frozen=True)
class CursorDisplayChannel:
    identity: object
    source_label: str
    channel_label: str
    color: str = "#111827"
    unit_suffix: str = ""
    current_value: float | None = None
    delta: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    avg_value: float | None = None
    branches: tuple[CursorDisplayBranch, ...] = ()
    diagnostic: str = ""
    sample_time: float | None = None
    sample_delta_s: float | None = None
    record_indices: tuple = ()
    read_mode: str = ""
    content_revision: str = ""
    # Display-only formatted number texts without the unit (R2). Empty when
    # the value is missing or the caller did not provide the display layer.
    min_text: str = ""
    max_text: str = ""
    avg_text: str = ""
    delta_text: str = ""

    @property
    def sample_offset_s(self) -> float | None:
        delta = self.sample_delta_s
        return delta if delta is not None and isfinite(delta) and delta != 0 else None

    @property
    def single_value_approximate(self) -> bool:
        return self.current_value is not None and (
            self.read_mode in {"endpoint-hold", "interpolated", "zero-order-hold"}
            or self.sample_offset_s is not None
        )

    @property
    def qualified_label(self) -> str:
        source = str(self.source_label or "").strip()
        channel = str(self.channel_label or "").strip()
        return f"{source} / {channel}" if source else channel


@dataclass(frozen=True)
class CursorDisplayRow:
    label: str
    value: str
    role: str = "value"


@dataclass(frozen=True)
class CursorTableRow:
    """One display row within a channel; values carry no unit or HTML."""

    branch_label: str = ""
    metric_texts: tuple[str, ...] = ()
    diagnostic: str = ""
    # Secondary small-print line (native full mode: record · time · Δt).
    detail: str = ""


@dataclass(frozen=True)
class CursorDisplayBlock:
    identity: object
    qualified_label: str
    channel_label: str
    color: str
    visible_rows: tuple[CursorDisplayRow, ...]
    tooltip_rows: tuple[CursorDisplayRow, ...]
    diagnostic: str = ""
    # Display-only extras for the shared table (R1/R2): unit-less formatted
    # values in enabled-field order plus the channel's own unit text.
    metric_texts: tuple[str, ...] = ()
    unit_text: str = ""
    table_rows: tuple[CursorTableRow, ...] = ()
    frequency_note: str = ""
    is_current_output: bool = False


@dataclass(frozen=True)
class FrequencyCursorChannel:
    """Neutral FFT cursor readout. A/B are independent of time-domain stats."""

    identity: object
    source_label: str
    channel_label: str
    color: str = "#111827"
    unit_suffix: str = ""
    value: float | None = None
    delta_to_primary: float | None = None
    a_value: float | None = None
    b_value: float | None = None
    delta_ab: float | None = None

    @property
    def qualified_label(self) -> str:
        source = str(self.source_label or "").strip()
        channel = str(self.channel_label or "").strip()
        return f"{source} / {channel}" if source else channel


@dataclass(frozen=True)
class FrfCursorPoint:
    """One FRF sample at a snapped physical frequency. Never log10(view-x)."""

    frequency_hz: float
    magnitude: float | None = None
    phase_deg: float | None = None
    coherence: float | None = None


@dataclass(frozen=True)
class FrfCursorSample:
    """FRF cursor facts. Frequencies are always Hz, never log10.

    Single mode fills the top-level frequency/magnitude/phase/coherence
    fields. Dual mode fills ``a`` / ``b`` plus signed B−A deltas using the
    current owner definition (no extra angle wrap).
    """

    frequency_hz: float | None = None
    magnitude: float | None = None
    phase_deg: float | None = None
    coherence: float | None = None
    magnitude_unit: str = ""
    a: FrfCursorPoint | None = None
    b: FrfCursorPoint | None = None
    delta_frequency_hz: float | None = None
    delta_magnitude: float | None = None
    delta_phase_deg: float | None = None
    delta_coherence: float | None = None


@dataclass(frozen=True)
class FrfPairCursorReading:
    """One visible pair's reading in a multi-output FRF overlay (spec S6.3).

    The reference is the current output's snapped Hz, or the requested Hz
    outside its coverage. Each visible pair uses the closest bin on its own
    grid. An uncovered endpoint is None. Missing metrics never shift the
    lookup to another bin or remove a finite reading on another panel.
    """

    output_key: tuple
    label: str
    color: str = ""
    focus: bool = False
    magnitude_unit: str = ""
    point: FrfCursorPoint | None = None
    b: FrfCursorPoint | None = None

    @staticmethod
    def _delta(a_value, b_value):
        if a_value is None or b_value is None:
            return None
        return b_value - a_value

    def _pair_delta(self, attr):
        if self.point is None or self.b is None:
            return None
        return self._delta(getattr(self.point, attr), getattr(self.b, attr))

    @property
    def delta_frequency_hz(self):
        return self._pair_delta("frequency_hz")

    @property
    def delta_magnitude(self):
        return self._pair_delta("magnitude")

    @property
    def delta_phase_deg(self):
        return self._pair_delta("phase_deg")

    @property
    def delta_coherence(self):
        return self._pair_delta("coherence")


@dataclass(frozen=True)
class FrfLiveCursorFacts:
    """One live FRF cursor publication. Qt-free; no ChartStack dependency.

    ``mode`` is ``single``, ``dual``, or ``off``. A complete reading carries
    ``sample``. Dual placement that has only A sets ``awaiting_b`` and
    ``a_frequency_hz`` with ``sample is None``, so a later full/mini toggle
    cannot rebuild the previous B or Δ. ``off`` clears the live cache.
    """

    mode: str = "off"
    sample: FrfCursorSample | None = None
    awaiting_b: bool = False
    a_frequency_hz: float | None = None
    # Multi-output overlay only: every VISIBLE pair in selection order, the
    # current output included.  Full and compact readouts both project from
    # this one tuple; empty for a single-pair canvas.
    pairs: tuple = ()


@dataclass(frozen=True)
class CursorExtremaFact:
    """Time-domain dual-cursor min/max marker fact already computed by the owner."""

    identity: object
    min_x: float
    min_y: float
    max_x: float
    max_y: float


@dataclass(frozen=True)
class PinnedCursorSample:
    """Runtime cache of pin facts. Not persisted.

    Carries owner identity, binding generation, data revision, the actual
    sampled coordinates, structured channel or FRF facts, and extrema when
    the time-domain owner already computed them for markers.
    """

    owner_identity: object = None
    binding_generation: int | None = None
    data_revision: int | None = None
    domain: str = ""
    mode: str = ""
    x: float | None = None
    ax: float | None = None
    bx: float | None = None
    channels: tuple[CursorDisplayChannel | FrequencyCursorChannel, ...] = ()
    frf_sample: FrfCursorSample | None = None
    extrema: tuple[CursorExtremaFact, ...] = ()
    diagnostic: str = ""
    # FRF source roles are identities, separate from its three metric rows.
    bindings: tuple[PinnedCursorBinding, ...] = ()
    # WinWert record units follow the current visible rows, not the saved pin.
    binding_x_unit: str | None = None


@dataclass(frozen=True)
class CursorPresentation:
    blocks: tuple[CursorDisplayBlock, ...]
    html: str
    tooltip: str
    layout_category: str
    cursor_mode: str
    x_mode: str
    mini: bool
    omit_visible_source_prefix: bool = False
    # Actual displayed columns: Value for single, enabled stats for dual,
    # one priority stat for dual mini, or empty for identity-only display.
    metric_labels: tuple[str, ...] = ()
    # FFT/time mini hides names and keeps the color dot. FRF metrics are
    # different quantities, so mini keeps the short label on each row.
    retain_mini_labels: bool = False
    # Overflow summary noun. Time/FFT stay "channels"; FRF passes "项指标".
    overflow_noun: str = "channels"
    # Header over the branch-label column of the shared table.
    branch_header: str = "方向"

    @property
    def sample_tooltip(self) -> str:
        return "\n".join(
            f"{block.qualified_label}：{row.value}"
            for block in self.blocks
            for row in block.tooltip_rows
            if row.role == "sample-note"
        )


def enabled_value_fields(options: CursorDisplayOptions | None):
    """Return enabled value fields in the product order Min, Max, Avg, Δ.

    Δ maps to time-X channel field ``delta``; custom-X branch rows remap
    that token to ``delta_value``.  ``None`` keeps the legacy compatibility
    formatter's historical Min/Max/Avg-only result.
    """
    if options is None:
        return (
            ("Min", "min_value"),
            ("Max", "max_value"),
            ("Avg", "avg_value"),
        )
    return tuple(
        item for item, enabled in (
            (("Min", "min_value"), options.show_min_value),
            (("Max", "max_value"), options.show_max_value),
            (("Avg", "avg_value"), options.show_avg_value),
            (("Δ", "delta"), options.show_delta_value),
        )
        if enabled
    )


def cursor_display_channel_from_dual_row(row, *, source_label_resolver=None):
    """Map a DualCursorRow / 7-tuple / existing channel to CursorDisplayChannel.

    Qt-free shared mapping used by both ``pg_canvas.cursor`` and
    ``chart_stack.stack``. Label resolution is imported lazily so this module
    does not cycle with ``plot_helpers`` at import time.
    """
    if isinstance(row, CursorDisplayChannel):
        return row
    if not hasattr(row, "channel_name"):
        name, minimum, maximum, average, delta, unit_suffix, color = row[:7]
        return CursorDisplayChannel(
            identity=name,
            source_label="",
            channel_label=str(name),
            color=color or "#111827",
            unit_suffix=str(unit_suffix or ""),
            delta=delta,
            min_value=minimum,
            max_value=maximum,
            avg_value=average,
        )
    from mf4_analyzer.ui.plot_helpers import resolve_cursor_source_label

    name = str(getattr(row, "label", "") or getattr(row, "channel_name", ""))
    identity = getattr(row, "identity", None)
    source_label, channel_label = resolve_cursor_source_label(
        name, identity, source_label_resolver
    )
    branches = tuple(
        CursorDisplayBranch(
            branch.branch_label,
            min_value=branch.min_value,
            max_value=branch.max_value,
            avg_value=branch.avg,
            delta_value=getattr(branch, "delta", None),
        )
        for branch in getattr(row, "branches", ())
    )
    return CursorDisplayChannel(
        identity=identity,
        source_label=source_label,
        channel_label=channel_label,
        color=getattr(row, "color", None) or "#111827",
        unit_suffix=str(getattr(row, "unit_suffix", "") or ""),
        delta=getattr(row, "delta", None),
        min_value=getattr(row, "min_value", None),
        max_value=getattr(row, "max_value", None),
        avg_value=getattr(row, "avg", None),
        branches=branches,
        diagnostic=str(getattr(row, "status", "") or ""),
        read_mode=str(getattr(row, "read_mode", "") or ""),
    )


__all__ = [
    "cursor_marker_color",
    "CursorDisplayBlock",
    "CursorDisplayBranch",
    "CursorDisplayChannel",
    "CursorDisplayOptions",
    "CursorDisplayRow",
    "CursorExtremaFact",
    "CursorTableRow",
    "CursorPresentation",
    "FrequencyCursorChannel",
    "FrfCursorPoint",
    "FrfCursorDisplayOptions",
    "FrfCursorSample",
    "FrfLiveCursorFacts",
    "FrfPairCursorReading",
    "PinnedCursorSample",
    "_OPTION_NAMES",
    "cursor_display_channel_from_dual_row",
    "enabled_value_fields",
]
