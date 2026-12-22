"""Analysis-section view state: Section → View → Pane → Source.

Per-section ``ViewManager(state_factory=AnalysisViewState)`` instances
manage these. Unlike the time-domain ``ViewState``, split lives INSIDE
the view as ``panes`` (spec §3) — the time-domain ``_split_pairs``
pairing is not used for analysis sections.

Serialization mirrors view_state.py conventions (JSON-safe dicts,
``(fid, ch)`` keys as 2-lists) so project_io can persist both shapes
with one code path.
"""
from __future__ import annotations

import copy
import logging
import math
from dataclasses import InitVar, dataclass, field
from typing import Any, Iterable, Mapping, Sequence
from uuid import uuid4

from ..db_reference import migrate_legacy_reference_params
from ..heatmap_color_policy import normalize_heatmap_color_basis
from .pinned_cursor_state import (
    PinnedCursorCollection,
    collection_from_dict,
    collection_to_dict,
    empty_collection,
)
from .analysis_result_state import AnalysisResultBinding
from .view_overlay_state import (
    normalize_cursor_placement,
    normalize_remarks,
)

logger = logging.getLogger(__name__)

ChannelKey = tuple[str, str]
MAX_PANES = 2  # spec §2: v1 caps split at 2; the model is list-shaped for later N
# dB reference defaults (Task 8, spec §13 S3) introduced nested schema 2;
# FRF role state adds schema 3, including separate requested/effective ranges;
# schema 4 added the pane-local FRF cursor flag; schema 5 replaces it with the
# shared frequency-domain off/single/dual cursor mode for FFT and FRF panes;
# schema 6 removes the obsolete FRF Time-View link from persisted output;
# schema 7 adds per-analysis-View ``attached_file_ids`` (Stage 1 source isolation).
# schema 8 adds per-pane point remarks and frequency dual-cursor placement.
# schema 10 adds per-axis viewport origin (auto/user/home/legacy).
# schema 9 adds optional per-View ``preset_baseline`` (preset source snapshot).
# Nested baseline version 2 adds ``source_payload``; the outer view schema
# stays 9. The additions are field-presence tolerant -- from_dict() keys the
# migration off "params has db_reference and no db_reference_mode", NOT this
# number, so schema-2 through schema-6 projects all apply the
# saved snapshot value manual-style instead of erroring or dropping it.
# schema 11 adds optional per-pane ``pinned_cursors`` (P-key pin intent).
# schema 12 adds optional pane-owned manual heatmap color reference intent.
# schema 13 adds the FRF ordered ``output_sources`` list (plus the pair
# display preferences ``frf_hidden_outputs`` / ``frf_focus_output``).  A View
# writes 13 only when a pane holds two or more outputs -- a single pair stays
# on the schema-12 ``output_source`` field.  Old readers never see a schema-13
# View: the project file is raised to ``FRF_MULTI_OUTPUT_SCHEMA_VERSION`` and
# rejected before any View is parsed (plan T5, spec S9).
_SCHEMA = 12
_SCHEMA_FRF_MULTI_OUTPUT = 13

# Facts re-read from the pane source or the last computation, not requests.
# A View never stores them; older projects may still carry them.
DERIVED_PARAMS = frozenset({"signal", "nfft_preview", "nfft_effective"})


def requested_params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Copy ``params`` without the derived values."""
    return {
        key: value for key, value in dict(params or {}).items()
        if key not in DERIVED_PARAMS
    }
_PRESET_BASELINE_VERSION = 2
_PRESET_BASELINE_SUPPORTED_VERSIONS = frozenset({1, 2})
_PRESET_BASELINE_KINDS = frozenset({"fft", "fft_time", "order", "frf"})


def _viewport_origins(data):
    origins = data.get("viewport_origin")
    result = {}
    for axis in ("x", "y"):
        if origins is None:
            value = data.get(axis + "lim")
            try:
                valid = len(value) == 2 and all(math.isfinite(float(v)) for v in value) and float(value[0]) < float(value[1])
            except (TypeError, ValueError, IndexError):
                valid = False
            result[axis] = "legacy" if valid else "auto"
        else:
            value = origins.get(axis, "auto") if isinstance(origins, dict) else None
            if not isinstance(value, str) or value not in {"auto", "user", "home", "legacy"}:
                logger.warning("Invalid viewport_origin for %s: %r; using auto", axis, value)
                value = "auto"
            result[axis] = value
    return result


def _coerce_key(value: Any) -> ChannelKey:
    fid, ch = value
    return (str(fid), str(ch))


def _coerce_enabled_time_range(value: Any) -> tuple[float, float] | None:
    """Restore an enabled span without collapsing invalid data to full/None."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 0:
        return None
    try:
        lo = float(value[0])
        hi = float(value[1])
    except (TypeError, ValueError, IndexError):
        return (0.0, 0.0)
    return (lo, hi)


def _cursor_mode_from_data(data: dict[str, Any]) -> str:
    """Read schema-5 mode, migrating the short-lived schema-4 FRF flag."""
    mode = str(data.get("cursor_mode") or "")
    if mode in {"off", "single", "dual"}:
        return mode
    return "single" if data.get("frf_cursor_enabled") else "off"


def normalize_analysis_attachments(values: Iterable[Any] | None) -> list[str]:
    """Deduplicate fids while preserving first-seen order."""
    out: list[str] = []
    seen: set[str] = set()
    for value in values or ():
        fid = str(value)
        if not fid or fid in seen:
            continue
        seen.add(fid)
        out.append(fid)
    return out


def _coerce_preset_baseline(value: Any) -> dict[str, Any] | None:
    """Validate a persisted preset baseline; missing/corrupt → None.

    Structural only: this layer must not import inspector_sections or
    preset_state. Old or damaged project files log a warning and continue
    as "no baseline" rather than failing to open.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        logger.warning(
            "dropping corrupt preset_baseline: expected dict, got %s",
            type(value).__name__,
        )
        return None
    version = value.get("version")
    kind = value.get("kind")
    slot = value.get("slot")
    display_name = value.get("display_name")
    params = value.get("params")
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version not in _PRESET_BASELINE_SUPPORTED_VERSIONS
    ):
        logger.warning(
            "dropping corrupt preset_baseline: invalid version %r", version
        )
        return None
    if kind not in _PRESET_BASELINE_KINDS:
        logger.warning(
            "dropping corrupt preset_baseline: unknown kind %r", kind
        )
        return None
    if (
        not isinstance(slot, int)
        or isinstance(slot, bool)
        or not 1 <= slot <= 4
    ):
        logger.warning(
            "dropping corrupt preset_baseline: illegal slot %r", slot
        )
        return None
    if not isinstance(display_name, str):
        logger.warning(
            "dropping corrupt preset_baseline: display_name must be str, got %s",
            type(display_name).__name__,
        )
        return None
    if not isinstance(params, dict):
        logger.warning(
            "dropping corrupt preset_baseline: params must be dict, got %s",
            type(params).__name__,
        )
        return None
    if version == 1:
        # Keep the historical snapshot. Do not invent source_payload.
        return {
            "version": 1,
            "kind": kind,
            "slot": slot,
            "display_name": display_name,
            "params": copy.deepcopy(params),
        }
    source_payload = value.get("source_payload")
    if not isinstance(source_payload, dict):
        logger.warning(
            "dropping corrupt preset_baseline: v2 source_payload must be dict, got %s",
            type(source_payload).__name__,
        )
        return None
    return {
        "version": 2,
        "kind": kind,
        "slot": slot,
        "display_name": display_name,
        "params": copy.deepcopy(params),
        "source_payload": copy.deepcopy(source_payload),
    }


CHART_APPEARANCE_ROLES = ("spectrum", "preview", "heatmap")
_CHART_APPEARANCE_COMMON = frozenset({
    "title", "x_label", "y_label", "grid", "line_colors",
})
# Spectrum and preview persist axis scale. A missing key means linear, so
# older projects stay linear without a migration.
_CHART_APPEARANCE_LINE = _CHART_APPEARANCE_COMMON | frozenset({
    "x_scale", "y_scale",
})
_CHART_APPEARANCE_HEATMAP = _CHART_APPEARANCE_COMMON | frozenset({
    "cmap", "z_auto", "z_min", "z_max",
})


def _appearance_text(value: Any) -> str | None:
    """Keep "" (explicit delete). None / non-text means the key is absent."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    return value


def _appearance_color_key(value: Any) -> str:
    from .chart_appearance_model import appearance_channel_key

    if isinstance(value, str) and value.strip():
        return value
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        fid = str(value[0] or "").strip()
        channel = str(value[1] or "").strip()
        if fid and channel:
            return appearance_channel_key(fid, channel)
    return ""


def _finite_appearance_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _normalize_appearance_spec(role: str, spec: Any) -> dict[str, Any]:
    if role not in CHART_APPEARANCE_ROLES or not isinstance(spec, dict):
        return {}
    allowed = (
        _CHART_APPEARANCE_HEATMAP if role == "heatmap" else _CHART_APPEARANCE_LINE
    )
    cleaned: dict[str, Any] = {}
    for key in ("title", "x_label", "y_label"):
        if key not in spec or key not in allowed:
            continue
        text = _appearance_text(spec.get(key))
        if text is not None:
            cleaned[key] = text
    if "grid" in spec and "grid" in allowed and isinstance(spec.get("grid"), bool):
        cleaned["grid"] = spec["grid"]
    if role != "heatmap":
        for key in ("x_scale", "y_scale"):
            # Only "log" is stored. Absent and "linear" both mean linear.
            if key in allowed and spec.get(key) == "log":
                cleaned[key] = "log"
    if role == "heatmap" and "cmap" in spec:
        cmap = spec.get("cmap")
        if isinstance(cmap, str) and cmap.strip():
            cleaned["cmap"] = cmap.strip()
    colors = spec.get("line_colors")
    if isinstance(colors, dict) and "line_colors" in allowed:
        line_colors: dict[str, str] = {}
        for raw_key, raw_color in colors.items():
            identity = _appearance_color_key(raw_key)
            color = raw_color if isinstance(raw_color, str) else ""
            if identity and color.strip():
                line_colors[identity] = color.strip()
        if line_colors:
            cleaned["line_colors"] = line_colors
    if role == "heatmap" and isinstance(spec.get("z_auto"), bool):
        cleaned["z_auto"] = spec["z_auto"]
        lo = _finite_appearance_number(spec.get("z_min"))
        hi = _finite_appearance_number(spec.get("z_max"))
        if lo is not None and hi is not None and lo < hi:
            cleaned["z_min"] = lo
            cleaned["z_max"] = hi
    return cleaned


def normalize_pane_chart_appearances(value: Any) -> dict[str, dict[str, Any]]:
    """Drop unknown roles/keys. An empty result means "follow system defaults"."""
    if not isinstance(value, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for role, spec in value.items():
        cleaned = _normalize_appearance_spec(str(role), spec)
        if cleaned:
            out[str(role)] = cleaned
    return out


def remap_pane_chart_appearances(
    value: Any, fid_map: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """Rewrite file ids inside pane line-color overrides.

    Title, labels, grid, colormap, and color-scale policy have no file id.
    A line color whose file is missing from ``fid_map`` is dropped. Other
    overrides on that role stay.
    """
    from .chart_appearance_model import (
        appearance_channel_key,
        parse_appearance_axis_key,
    )

    appearances = normalize_pane_chart_appearances(value)
    remapped: dict[str, dict[str, Any]] = {}
    for role, spec in appearances.items():
        cleaned = dict(spec)
        colors = spec.get("line_colors")
        if isinstance(colors, dict):
            mapped_colors: dict[str, str] = {}
            for raw_key, color in colors.items():
                parsed = parse_appearance_axis_key(raw_key)
                if (
                    parsed is None
                    or parsed[0] != "ch"
                    or len(parsed) < 3
                    or parsed[1] not in fid_map
                ):
                    continue
                mapped_colors[appearance_channel_key(fid_map[parsed[1]], parsed[2])] = color
            if mapped_colors:
                cleaned["line_colors"] = mapped_colors
            else:
                cleaned.pop("line_colors", None)
        if cleaned:
            remapped[role] = cleaned
    return remapped


def analysis_view_source_fids(
    state_or_payload: "AnalysisViewState | Mapping[str, Any] | None",
) -> list[str]:
    """First-seen union of pane role fids (sources / rpm / input / output)."""
    if state_or_payload is None:
        return []
    if isinstance(state_or_payload, AnalysisViewState):
        panes: Sequence[Any] = state_or_payload.panes
        role_fids: list[str] = []
        for pane in panes:
            for key in pane.sources:
                role_fids.append(str(key[0]))
            if pane.rpm_source is not None:
                role_fids.append(str(pane.rpm_source[0]))
            if pane.input_source is not None:
                role_fids.append(str(pane.input_source[0]))
            for output in pane.output_sources:
                role_fids.append(str(output[0]))
        return normalize_analysis_attachments(role_fids)

    role_fids = []
    for pane in (state_or_payload.get("panes") or []):
        if not isinstance(pane, Mapping):
            continue
        for source in pane.get("sources") or []:
            if isinstance(source, (list, tuple)) and source:
                role_fids.append(str(source[0]))
        for role in ("rpm_source", "input_source"):
            source = pane.get(role)
            if isinstance(source, (list, tuple)) and source:
                role_fids.append(str(source[0]))
        for source in payload_output_sources(pane):
            role_fids.append(str(source[0]))
    return normalize_analysis_attachments(role_fids)


def _payload_key(value) -> ChannelKey | None:
    """A ``[fid, channel]`` payload entry, or None when malformed."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    fid, channel = value
    if not isinstance(fid, str) or not isinstance(channel, str) or not fid or not channel:
        return None
    return (fid, channel)


def _payload_list(value) -> list:
    return value if isinstance(value, list) else []


def normalize_output_sources(values) -> tuple[ChannelKey, ...]:
    """Ordered, de-duplicated ``(fid, channel)`` outputs (first wins)."""
    out: list[ChannelKey] = []
    for value in values or ():
        if value is None:
            continue
        key = _coerce_key(value)
        if key not in out:
            out.append(key)
    return tuple(out)


def payload_output_sources(pane: Mapping[str, Any]) -> list[ChannelKey]:
    """Outputs named by one pane payload, list first, legacy field second.

    Read-only helper for reference scans (attachments, dropped refs); it
    never repairs the payload.  :meth:`PaneState.from_dict` owns the
    validation and the warnings.
    """
    raw = pane.get("output_sources")
    if isinstance(raw, list):
        return [key for key in (_payload_key(item) for item in raw) if key is not None]
    single = pane.get("output_source")
    if isinstance(single, (list, tuple)) and single:
        return [(str(single[0]), str(single[1]) if len(single) > 1 else "")]
    return []


def _output_sources_from_payload(data: Mapping[str, Any]) -> tuple[ChannelKey, ...]:
    """Read the ordered FRF outputs of one pane payload (plan T5).

    ``output_sources`` wins whenever present: malformed or duplicate
    entries are dropped with a warning, and a conflicting legacy
    ``output_source`` is reported instead of being used -- the list is never
    reduced to (or replaced by) a guessed first pair.  The legacy field is
    migrated only when the list is absent.
    """
    if "output_sources" not in data:
        single = data.get("output_source")
        return (_coerce_key(single),) if single else ()
    raw = data.get("output_sources")
    if not isinstance(raw, list):
        logger.warning(
            "dropping corrupt FRF output_sources: expected list, got %s",
            type(raw).__name__,
        )
        raw = []
    keys: list[ChannelKey] = []
    for item in raw:
        key = _payload_key(item)
        if key is None:
            logger.warning("dropping malformed FRF output entry %r", item)
            continue
        if key in keys:
            logger.warning("dropping duplicate FRF output %r", key)
            continue
        keys.append(key)
    legacy = data.get("output_source")
    if legacy:
        legacy_key = _payload_key(legacy)
        if legacy_key is None or tuple(keys) != (legacy_key,):
            logger.warning(
                "FRF output_sources %r conflicts with legacy output_source %r; "
                "using the list", keys, legacy,
            )
    return tuple(keys)


@dataclass
class PaneState:
    sources: list[ChannelKey] = field(default_factory=list)
    rpm_source: ChannelKey | None = None     # Order only
    input_source: ChannelKey | None = None   # FRF only
    # FRF only, single-pair constructor shim.  The one source of truth is
    # ``output_sources``; ``pane.output_source`` is a read/write adapter
    # property installed below the class (see ``_pane_output_source``).
    output_source: InitVar[ChannelKey | None] = None
    time_range: tuple[float, float] | None = None
    # Primary analysis X/Y viewport (FFT spectrum, FFT-vs-Time / Order heatmap).
    # FRF still stores per-panel ranges in ``ylims`` and copies magnitude into
    # ``ylim``. Capture/restore never mix Z levels or the FFT time preview.
    xlim: tuple[float, float] | None = None
    ylim: tuple[float, float] | None = None
    viewport_origin: dict[str, str] = field(default_factory=lambda: {"x": "auto", "y": "auto"})
    ylims: dict[str, tuple[float, float]] = field(default_factory=dict)
    source_time_view_id: str | None = None
    # FRF only: actual first/last selected sample. ``time_range`` remains the
    # user's manual/current-Time-View snapshot and must not be overwritten by
    # sample-grid rounding during candidate construction.
    effective_time_range: tuple[float, float] | None = None
    # FFT and FRF only.  ``frf_cursor_enabled`` was the schema-4 predecessor;
    # old project payloads migrate its true value to the single-cursor mode.
    cursor_mode: str = "off"
    # Point remarks and frequency A/B placement. Same Qt-free shapes as
    # time-domain ViewState; analysis canvases reproject after recompute.
    remarks: list[dict[str, Any]] = field(default_factory=list)
    cursor_placement: dict[str, Any] | None = None
    pinned_cursors: PinnedCursorCollection = field(default_factory=empty_collection)
    # User chart-option overrides only. A missing role follows the system
    # default; an explicit "" title is a user delete. The two are not the
    # same state. Roles: spectrum, preview, heatmap.
    chart_appearances: dict[str, dict[str, Any]] = field(default_factory=dict)

    # Request reference intent only; never stores a canvas's effective levels.
    heatmap_color_basis: dict[str, Any] | None = None

    # Appended for positional compatibility; deliberately absent from to_dict.
    result_binding: AnalysisResultBinding | None = field(default=None, repr=False, compare=False)
    request_revision: int = field(default=0, repr=False, compare=False)

    # FRF: ordered, de-duplicated outputs; each forms the directed pair
    # ``(input_source, output)``.  Selection order is the display order.
    output_sources: tuple[ChannelKey, ...] = ()
    # FRF pair display preferences, by output identity.  Saved only for a
    # multi-output pane.  A transient focus picked because of a partial
    # failure is display state and is never written here.
    frf_hidden_outputs: tuple[ChannelKey, ...] = ()
    frf_focus_output: ChannelKey | None = None

    def __post_init__(self, output_source):
        outputs = normalize_output_sources(self.output_sources)
        if output_source is not None:
            single = _coerce_key(output_source)
            if outputs and outputs != (single,):
                raise ValueError(
                    "PaneState got both output_source and a different output_sources"
                )
            outputs = (single,)
        self.output_sources = outputs
        self.normalize_frf_preferences()

    # -- FRF outputs -----------------------------------------------------
    @property
    def is_multi_output(self) -> bool:
        return len(self.output_sources) > 1

    def set_output_sources(self, values) -> None:
        """Replace the whole ordered output set (the only writer)."""
        self.output_sources = normalize_output_sources(values)
        self.normalize_frf_preferences()

    def normalize_frf_preferences(self) -> None:
        """Keep display preferences inside the current output set.

        Hidden outputs must name outputs that exist and leave at least one
        visible; when every output is hidden the first one is shown again.
        """
        outputs = tuple(self.output_sources)
        hidden = tuple(
            key for key in normalize_output_sources(self.frf_hidden_outputs)
            if key in outputs
        )
        if outputs and len(hidden) >= len(outputs):
            hidden = tuple(key for key in hidden if key != outputs[0])
        self.frf_hidden_outputs = hidden if len(outputs) > 1 else ()
        focus = self.frf_focus_output
        focus = _coerce_key(focus) if focus is not None else None
        self.frf_focus_output = focus if focus in outputs and len(outputs) > 1 else None

    def drop_frf_roles(self, lost) -> list[tuple[str, str]]:
        """Remove FRF roles for which ``lost(key)`` is true.

        Losing the input invalidates the whole group (no output is re-paired
        by name).  Losing an output removes only that output.  A pane whose
        last output is lost also clears its input -- the single-pair rule
        that predates multi-output.  Returns ``(role, channel)`` per cleared
        reference, input first, outputs in selection order.
        """
        cleared: list[tuple[str, str]] = []
        outputs = tuple(self.output_sources)
        if self.input_source is not None and lost(tuple(self.input_source)):
            cleared.append(("input", str(self.input_source[1])))
            cleared.extend(("output", str(key[1])) for key in outputs)
            self.input_source = None
            self.set_output_sources(())
            return cleared
        kept = tuple(key for key in outputs if not lost(key))
        if kept == outputs:
            return cleared
        cleared.extend(("output", str(key[1])) for key in outputs if key not in kept)
        if not kept and self.input_source is not None:
            cleared.insert(0, ("input", str(self.input_source[1])))
            self.input_source = None
        self.set_output_sources(kept)
        return cleared

    def to_dict(self) -> dict[str, Any]:
        multi = self.is_multi_output
        return {
            "sources": [list(k) for k in self.sources],
            "rpm_source": list(self.rpm_source) if self.rpm_source else None,
            "input_source": (
                list(self.input_source) if self.input_source else None
            ),
            "output_source": (
                list(self.output_sources[0])
                if len(self.output_sources) == 1 else None
            ),
            "time_range": (
                list(self.time_range) if self.time_range is not None else None
            ),
            "xlim": list(self.xlim) if self.xlim else None,
            "ylim": list(self.ylim) if self.ylim else None,
            "viewport_origin": _viewport_origins({"viewport_origin": self.viewport_origin}),
            "ylims": {key: list(value) for key, value in self.ylims.items()},
            "effective_time_range": (
                list(self.effective_time_range)
                if self.effective_time_range else None
            ),
            "cursor_mode": self.cursor_mode,
            "remarks": normalize_remarks(self.remarks),
            "cursor_placement": normalize_cursor_placement(
                self.cursor_placement, cursor_mode=self.cursor_mode,
            ),
            "pinned_cursors": collection_to_dict(self.pinned_cursors),
        } | (
            {"chart_appearances": copy.deepcopy(appearances)}
            if (appearances := normalize_pane_chart_appearances(self.chart_appearances))
            else {}
        ) | (
            {"heatmap_color_basis": basis}
            if (basis := normalize_heatmap_color_basis(self.heatmap_color_basis)) is not None
            else {}
        ) | (
            {
                "output_sources": [list(k) for k in self.output_sources],
                "frf_hidden_outputs": [list(k) for k in self.frf_hidden_outputs],
                "frf_focus_output": (
                    list(self.frf_focus_output) if self.frf_focus_output else None
                ),
            }
            if multi else {}
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PaneState":
        def pair(v):
            if v is None:
                return None
            try:
                return (float(v[0]), float(v[1])) if len(v) == 2 else None
            except (TypeError, ValueError, IndexError):
                return None
        basis = normalize_heatmap_color_basis(data.get("heatmap_color_basis"))
        if data.get("heatmap_color_basis") is not None and basis is None:
            logger.warning("dropping corrupt heatmap_color_basis; preserving pane request")
        return cls(
            heatmap_color_basis=basis,
            sources=[_coerce_key(k) for k in data.get("sources", [])],
            rpm_source=(_coerce_key(data["rpm_source"])
                        if data.get("rpm_source") else None),
            input_source=(_coerce_key(data["input_source"])
                          if data.get("input_source") else None),
            output_sources=_output_sources_from_payload(data),
            frf_hidden_outputs=tuple(
                key for key in map(_payload_key, _payload_list(data.get("frf_hidden_outputs")))
                if key is not None
            ),
            frf_focus_output=_payload_key(data.get("frf_focus_output")),
            time_range=_coerce_enabled_time_range(data.get("time_range")),
            xlim=pair(data.get("xlim")),
            ylim=pair(data.get("ylim")),
            viewport_origin=_viewport_origins(data),
            ylims={
                str(key): pair(value)
                for key, value in (data.get("ylims") or {}).items()
                if pair(value) is not None
            },
            source_time_view_id=(
                str(data["source_time_view_id"])
                if data.get("source_time_view_id") else None
            ),
            effective_time_range=pair(data.get("effective_time_range")),
            cursor_mode=_cursor_mode_from_data(data),
            remarks=normalize_remarks(data.get("remarks")),
            cursor_placement=normalize_cursor_placement(
                data.get("cursor_placement"),
                cursor_mode=_cursor_mode_from_data(data),
            ),
            pinned_cursors=collection_from_dict(data.get("pinned_cursors")),
            chart_appearances=normalize_pane_chart_appearances(
                data.get("chart_appearances")
            ),
        )


def _get_pane_output_source(pane: PaneState) -> ChannelKey | None:
    """Single-pair adapter: the output only when the pane has exactly one.

    A multi-output pane answers None so a single-pair caller can never
    silently compute, save or display just the first pair (spec S9).
    """
    outputs = pane.output_sources
    return outputs[0] if len(outputs) == 1 else None


def _set_pane_output_source(pane: PaneState, value) -> None:
    pane.set_output_sources(() if value is None else (value,))


# Installed after ``@dataclass`` so the ``output_source`` InitVar keeps its
# ``None`` constructor default while instances read/write through the
# adapter.  It is not a field: equality, ``to_dict`` and copies all follow
# ``output_sources``.
PaneState.output_source = property(_get_pane_output_source, _set_pane_output_source)


def pane_has_frf_pair(pane) -> bool:
    """An FRF pane with an input and at least one output."""
    return (
        getattr(pane, "input_source", None) is not None
        and bool(getattr(pane, "output_sources", ()))
    )


@dataclass
class AnalysisViewState:
    name: str
    tab_color: str
    panes: list[PaneState] = field(default_factory=lambda: [PaneState()])
    params: dict[str, Any] = field(default_factory=dict)
    compare: dict[str, bool] = field(
        default_factory=lambda: {"x_linked": True, "levels_locked": True})
    # Appended so the pre-FRF positional constructor stays compatible.
    view_id: str = field(default_factory=lambda: str(uuid4()))
    # Stage 1 source isolation: per-analysis-View file membership. Kept after
    # ``view_id`` so older positional callers remain valid.
    attached_file_ids: list[str] = field(default_factory=list)
    # Optional preset source snapshot. Appended after ``attached_file_ids``
    # so older positional constructors stay valid. None = no baseline.
    preset_baseline: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        baseline = (
            copy.deepcopy(self.preset_baseline)
            if isinstance(self.preset_baseline, dict)
            else None
        )
        return {
            "schema": (
                _SCHEMA_FRF_MULTI_OUTPUT
                if any(pane.is_multi_output for pane in self.panes)
                else _SCHEMA
            ),
            "name": self.name,
            "tab_color": self.tab_color,
            "view_id": self.view_id,
            "attached_file_ids": list(self.attached_file_ids),
            "panes": [p.to_dict() for p in self.panes],
            "params": dict(self.params),
            "compare": dict(self.compare),
            "preset_baseline": baseline,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AnalysisViewState":
        panes = [PaneState.from_dict(p) for p in data.get("panes", [])]
        if not panes:
            panes = [PaneState()]
        compare = {"x_linked": True, "levels_locked": True}
        compare.update(data.get("compare", {}))
        # dB reference defaults (Task 8, spec §13 S3/S5): a legacy blob with
        # db_reference but no db_reference_mode migrates to Manual -- the
        # bare number WAS the old authoritative display reference. Keyed off
        # field presence (migrate_legacy_reference_params), never off the
        # "schema" field itself (see _SCHEMA note above); a view with no
        # db_reference at all keeps the key absent so the live control's
        # current Auto/Manual state drives it instead of an injected default.
        params = migrate_legacy_reference_params(requested_params(data.get("params")))
        # Schema-5-and-earlier FRF views hid range origin and Time-View
        # identity beside the shared range inputs.  Read that historical
        # state once, then reduce it to the universal explicit pane range
        # contract.  A missing old range_mode meant "full"; schema 6 no
        # longer writes it, so do not erase a newly persisted explicit range.
        is_legacy_payload = int(data.get("schema") or 0) < 6
        is_frf = any(pane_has_frf_pair(pane) for pane in panes)
        if "range_mode" in params or (is_legacy_payload and is_frf):
            legacy_range_mode = str(params.pop("range_mode", "full") or "full")
            if legacy_range_mode not in {"manual", "current_time"}:
                for pane in panes:
                    pane.time_range = None
            for pane in panes:
                pane.source_time_view_id = None
        if "attached_file_ids" in data:
            attached = normalize_analysis_attachments(data.get("attached_file_ids"))
        else:
            attached = analysis_view_source_fids(
                {"panes": [p.to_dict() for p in panes]}
            )
        return cls(
            name=data["name"],
            tab_color=data["tab_color"],
            view_id=str(data.get("view_id") or uuid4()),
            panes=panes[:MAX_PANES],
            params=params,
            compare=compare,
            attached_file_ids=attached,
            preset_baseline=_coerce_preset_baseline(data.get("preset_baseline")),
        )

    # -- structure ops -------------------------------------------------
    def add_pane(self) -> bool:
        if len(self.panes) >= MAX_PANES:
            return False
        self.panes.append(PaneState())
        return True

    def remove_second_pane(self) -> None:
        del self.panes[1:]

    def validate(self, *, allow_overlay: bool) -> list[str]:
        """Heatmap sections pass allow_overlay=False (1 source per pane)."""
        errs = []
        attached = {str(fid) for fid in self.attached_file_ids}
        for i, p in enumerate(self.panes):
            if not allow_overlay and len(p.sources) > 1:
                errs.append(
                    f"pane {i}: overlay ({len(p.sources)} sources) "
                    "not allowed for heatmap sections")
            for key in p.sources:
                if str(key[0]) not in attached:
                    errs.append(
                        f"pane {i}: source fid {key[0]!r} not in "
                        "attached_file_ids"
                    )
            for role_name, role in (
                ("rpm_source", p.rpm_source),
                ("input_source", p.input_source),
                *(("output_source", key) for key in p.output_sources),
            ):
                if role is not None and str(role[0]) not in attached:
                    errs.append(
                        f"pane {i}: {role_name} fid {role[0]!r} "
                        "not in attached_file_ids"
                    )
        return errs


def analysis_view_has_sources(section: str, state: AnalysisViewState) -> bool:
    """Whether a restored analysis view has enough source intent to compute."""

    if str(section) == "frf":
        return any(pane_has_frf_pair(pane) for pane in state.panes)
    return any(pane.sources for pane in state.panes)


def analysis_payload_has_multi_output(analysis_views: Mapping[str, Any] | None) -> bool:
    """Whether a persisted ``analysis_views`` block needs the multi-output format.

    Content-based: a pane payload listing two or more outputs.  A single
    pair is expressible in the legacy field and never raises the format.
    """
    for block in (analysis_views or {}).values():
        if not isinstance(block, Mapping):
            continue
        for view in block.get("views") or ():
            if not isinstance(view, Mapping):
                continue
            for pane in view.get("panes") or ():
                if isinstance(pane, Mapping) and len(payload_output_sources(pane)) > 1:
                    return True
    return False
