"""JSON serialization for TraceLab project sessions (.tlproj).

Reference-only: stores file *paths* (+ per-file fs/time_source overrides) and
the full View list — never parsed data. Mirrors ``batch_preset_io.py``'s
versioned save/load shape. Pure (no Qt, no MainWindow) so it round-trips
through tests without a running app.

Canonical dirty digest (Task 5A) hashes :func:`project_document_to_payload`,
the same object :func:`save_project_to_json` writes. Do not maintain a
parallel "approximate" serializer for close/replace review.

Field inventory
---------------
Stable top-level keys (exactly :data:`PROJECT_PAYLOAD_KEYS`):

* ``schema_version`` — codec version. 4 is the default write version; 5 is
  written only when a file row carries channel-edit recipes. 6 is written
  when a row carries a native sampling policy, physical key, alignment
  intent, or suspended channel. 7 is used for cross-clock derive recipes.
  8 is used for time-shift recipes, 9 for multi-output FRF, 10 for a
  user-specified table layout, 11 for aligned time Views and 12 for
  expressions with explicit channel bindings beyond A/B.
* ``active_file`` — navigator active fid.
* ``current_mode`` — persisted chart mode (``time`` / analysis sections;
  UltraView is not a source workspace and falls back to ``time`` on load).
* ``files`` — ``ProjectFileRef`` rows: ``fid``, ``path_abs``, ``path_rel``,
  ``fs``, ``time_source``, optional ``time_axis_provenance`` (additive;
  absent in older v3 documents), ``dbc_refs[{path_abs, path_rel, sha256?}]``,
  optional ``can_decode_mode="raw"`` for explicit CAN payload-byte mode,
  ``channel_order`` (navigator order is semantic), optional
  ``channel_edits`` (ordered derive/remove recipes, omitted when empty).
  Native policy, cross-clock and time-shift recipes raise the write version
  only when used.
* ``views`` — TimeDomain ``ViewState.to_dict()`` rows (name, tab_color,
  view_id, attached_file_ids, checked, hidden_channels, colors, plot_mode,
  cursor_mode, xlim, ylims, overlay_primary, axis_opts, remarks,
  cursor_placement, curve_bindings, hidden_curve_binding_ids, time_filter,
  chart_appearance, optional pinned_cursors, optional time_alignment). Retired WWT display keys
  ``x_viewport_intent`` / ``native_ticks`` are stripped. ``time_filter`` is
  the authority for time-domain filter intent. ``chart_appearance`` holds
  View-local chart-options title / Y label / log / grid and filter-companion
  colors. ``pinned_cursors`` is optional P-key pin intent; missing → empty.
* ``view_manager`` — ``{active, split_pairs}``.
* ``analysis_views`` — per section ``{active, views: AnalysisViewState.to_dict()}``
  (schema, name, tab_color, view_id, attached_file_ids, panes, params,
  compare). Pane rows persist sources / rpm / FRF io / time_range / xlim /
  ylim / ylims / effective_time_range / cursor_mode / remarks /
  cursor_placement / optional pinned_cursors.
  ``PaneState.source_time_view_id`` is **not** written.
  Optional ``comparisons`` on the same section block is
  ``{host_view_id: {peer, axis_linked, levels_locked}}``. Absent or empty
  means no cross-view relation. It is not ``AnalysisViewState.compare``,
  and it does not store canvases, results, or process-local tokens.
* ``filter`` — compatibility input for schema 1–3 (project-level Inspector
  filter). Schema 4 writes ``null``; time-domain Views own ``time_filter``.
* ``ultraview`` — ``workspace_to_payload`` Board/workspace blob (schema,
  workspace.{active_board_id, show_card_actions, boards}, optional
  ``preview_sidecar`` descriptor). Preview **pixels** live in a sidecar
  file, not this JSON.

Runtime-only (never in the payload; must not mark dirty): selection, focus,
hover, popup, render/envelope cache, analysis numeric results, job progress,
toast, QWidget/QImage objects, restore/open guards, UltraView presentation
digest / captured preview buffers. User preferences (QSettings) are also
outside ``.tlproj``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
import tempfile
from types import SimpleNamespace
from collections.abc import Mapping, Sequence

from ..io.can_binding import normalize_excluded_keys, valid_dbc_sha256
from .pinned_cursor_state import (
    collection_from_dict,
    collection_to_dict,
    remap_collection_fids,
)
from .time_alignment import (
    drop_sources, normalize_alignment, rebase_coordinates, remap_alignment, shifts_for,
)
from .time_xaxis import CustomXAxisSpec, EXACT_SOURCE, PER_SOURCE_NAME
from .view_overlay_state import remap_remarks
from .view_state import (
    default_time_filter,
    normalize_time_filter,
    remap_chart_appearance,
)

SCHEMA_VERSION = 4
CHANNEL_EDIT_SCHEMA_VERSION = 5
NATIVE_POLICY_SCHEMA_VERSION = 6
CROSS_CLOCK_RECIPE_SCHEMA_VERSION = 7
TIME_SHIFT_RECIPE_SCHEMA_VERSION = 8
# An FRF pane with two or more outputs (analysis View inner schema 13).  The
# version is the gate that makes an older reader refuse the file outright
# instead of reading one ``output_source`` and silently dropping the rest.
# Written only when that content exists; 9 keeps every v6-v8 file field.
FRF_MULTI_OUTPUT_SCHEMA_VERSION = 9
# A table file read by rows the user stated. An older reader would ignore the
# layout and could read other rows as samples, so it must refuse the file.
TABLE_LAYOUT_SCHEMA_VERSION = 10
TIME_ALIGNMENT_SCHEMA_VERSION = 11
MULTI_EXPRESSION_SCHEMA_VERSION = 12
SUPPORTED_SCHEMA_VERSIONS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}
_PERSISTED_RUNTIME_KEYS = frozenset({
    "samples",
    "sample_cache",
    "cache",
    "process_token",
    "temp_path",
    "diagnostic_snapshot",
    "render_cache",
    "envelope_cache",
    "preview_pixels",
})
_SOURCE_MODES = frozenset({"time", "fft", "fft_time", "frf", "order"})

# Top-level keys of the object ``save_project_to_json`` writes. List order
# here is documentation; digest canonicalization sorts dict keys.
PROJECT_PAYLOAD_KEYS = (
    "schema_version",
    "active_file",
    "current_mode",
    "files",
    "views",
    "view_manager",
    "analysis_views",
    "filter",
    "ultraview",
)

# Keys that are session/runtime and must never appear in the canonical
# payload (top-level or nested). Top-level ``filter`` remains in the
# payload for codec compatibility (schema 4 writes null) and is
# intentionally absent from this set.
PROJECT_RUNTIME_ONLY_KEYS = frozenset({
    "selection",
    "selected",
    "focus",
    "hover",
    "popup",
    "render_cache",
    "envelope_cache",
    "job_progress",
    "toast",
    "preview_pixels",
    "qwidget",
    "qimage",
    "image",
    "presentation",
    "captured_digest",
    "runtime",
    "lru",
    "restore_pending",
    "opening_project",
    "restoring_project",
    "snapshot",
    "left_snapshot",
    "inspector_snapshot",
})


def _project_json_default(value):
    """Encode the small set of scalar-like values admitted by project state.

    The same fallback is deliberately shared by the on-disk and canonical
    encoders.  Unknown runtime objects remain errors instead of becoming a
    silently persisted representation.
    """
    if isinstance(value, Path):
        return str(value)
    item = getattr(value, "item", None)
    if callable(item):
        scalar = item()
        if scalar is not value:
            return scalar
    raise TypeError(
        f"Object of type {type(value).__name__} is not JSON serializable"
    )


def _json_object_key(key) -> str:
    """Mirror JSON's supported mapping-key spelling before canonical sorting."""
    if isinstance(key, str):
        return key
    if key is None:
        return "null"
    if isinstance(key, bool):
        return "true" if key else "false"
    if isinstance(key, float):
        if key != key:
            return "NaN"
        if key == float("inf"):
            return "Infinity"
        if key == float("-inf"):
            return "-Infinity"
    return str(key)


def _json_ready(value):
    """Normalize mapping keys using the same representation the disk uses.

    ``json.dumps(sort_keys=True)`` cannot compare an otherwise valid mixture
    such as ``{7: ..., "axis": ...}``.  The normal form keeps disk and digest
    semantics aligned while retaining list order as user intent.
    """
    if isinstance(value, Mapping):
        return {
            _json_object_key(key): _json_ready(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    return value


def _project_json_dumps(payload, *, sort_keys=False, indent=None) -> str:
    """Single JSON codec for project files and their canonical digest."""
    return json.dumps(
        _json_ready(payload),
        ensure_ascii=False,
        default=_project_json_default,
        allow_nan=True,
        sort_keys=sort_keys,
        indent=indent,
        separators=(",", ":") if indent is None else None,
    )


class UnsupportedProjectVersion(ValueError):
    """Raised when reading a .tlproj whose schema_version is unknown."""

    def __init__(self, schema_version):
        self.schema_version = schema_version
        super().__init__(
            f"project schema_version={schema_version} not supported "
            f"(this app reads v{SCHEMA_VERSION})"
        )


@dataclass
class ProjectPathRef:
    path_abs: str
    path_rel: str | None
    # None means the field was absent. An invalid present digest is retained
    # as an empty marker so legacy replay cannot authorize the member.
    sha256: str | None = None


@dataclass
class ProjectFileRef:
    fid: str
    path_abs: str
    path_rel: str | None
    fs: float
    time_source: str
    dbc_refs: list = field(default_factory=list)  # list[ProjectPathRef]
    # CAN frame keys the user chose to skip after a DBC conflict (review plan
    # 2026-12-11 T4). Written only when non-empty; an older reader ignores it
    # and meets the conflict again instead of misreading anything.
    dbc_excluded_keys: list = field(default_factory=list)
    channel_order: list[str] = field(default_factory=list)
    time_axis_provenance: dict | None = None
    channel_edits: list = field(default_factory=list)
    # Logical-source identity inside one physical file. Empty for a
    # single-source file (``root``) and for projects saved before the
    # field existed. Older readers ignore the key.
    source_group: str = ""
    sampling_policy: str = ""
    physical_keys: list = field(default_factory=list)
    alignment_intents: list = field(default_factory=list)
    suspended_channels: list = field(default_factory=list)
    can_decode_mode: str = ""
    # ``TableLayout.to_payload()`` when the user stated the rows, else None.
    table_layout: dict | None = None


@dataclass
class ProjectDocument:
    active_file: str | None
    current_mode: str
    files: list = field(default_factory=list)        # list[ProjectFileRef]
    views: list = field(default_factory=list)         # list[dict] (ViewState.to_dict)
    view_manager: dict = field(default_factory=dict)  # {"active": int, "split_pairs": {}}
    # {"fft"|"fft_time"|"order": {"active": int, "views": [AnalysisViewState.to_dict()]}}
    analysis_views: dict = field(default_factory=dict)
    filter: dict | None = None
    ultraview: dict | None = None
    # Runtime recovery hint; the save path computes its schema from content.
    recovery: str = ""


def _has_native_policy(doc: ProjectDocument) -> bool:
    for row in doc.files:
        if getattr(row, "sampling_policy", "") == "native":
            return True
        if getattr(row, "physical_keys", None):
            return True
        if getattr(row, "alignment_intents", None):
            return True
        if getattr(row, "suspended_channels", None):
            return True
    return False


def has_multi_expression(edits) -> bool:
    return any(isinstance(item, dict) and item.get("kind") == "multi_expression"
               for item in edits or ())


def _payload_schema(doc: ProjectDocument) -> int:
    from .analysis_view_state import analysis_payload_has_multi_output

    if any(has_multi_expression(row.channel_edits) for row in doc.files):
        return MULTI_EXPRESSION_SCHEMA_VERSION
    if any(normalize_alignment(view.get("time_alignment")) for view in doc.views):
        return TIME_ALIGNMENT_SCHEMA_VERSION
    if any(row.table_layout for row in doc.files):
        return TABLE_LAYOUT_SCHEMA_VERSION
    if analysis_payload_has_multi_output(doc.analysis_views):
        return FRF_MULTI_OUTPUT_SCHEMA_VERSION
    if any(
        isinstance(item, dict) and item.get("fn") == "time_shift"
        for row in doc.files
        for item in (row.channel_edits or ())
    ):
        return TIME_SHIFT_RECIPE_SCHEMA_VERSION
    if any(
        isinstance(item, dict) and "cross_clock" in item
        for row in doc.files
        for item in (row.channel_edits or ())
    ):
        return CROSS_CLOCK_RECIPE_SCHEMA_VERSION
    if _has_native_policy(doc):
        return NATIVE_POLICY_SCHEMA_VERSION
    if any(getattr(row, "channel_edits", None) for row in doc.files):
        return CHANNEL_EDIT_SCHEMA_VERSION
    return SCHEMA_VERSION


def read_project_schema_version(path) -> int | None:
    """Schema version of the project file already at ``path``, else ``None``.

    Used before a save to tell whether writing a higher format would change
    who can open that file.  A missing or unreadable file reads as ``None``
    (nothing an older program could open is being replaced).
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    version = raw.get("schema_version", 1)
    try:
        return int(version)
    except (TypeError, ValueError):
        return None


def project_document_to_payload(doc: ProjectDocument) -> dict:
    """Qt-free JSON object written by :func:`save_project_to_json`.

    This is the canonical persistable snapshot. Dirty digest and close/replace
    review must hash this object, not a second hand-built mapping.
    """
    schema = _payload_schema(doc)
    return {
        "schema_version": schema,
        "active_file": doc.active_file,
        "current_mode": doc.current_mode,
        "files": [_file_ref_to_json(r, schema) for r in doc.files],
        "views": [_retire_view_display_fields(view) for view in doc.views],
        "view_manager": doc.view_manager,
        "analysis_views": doc.analysis_views,
        "filter": doc.filter,
        "ultraview": doc.ultraview,
    }


def _file_ref_to_json(ref: ProjectFileRef, schema: int = SCHEMA_VERSION) -> dict:
    payload = {
        "fid": ref.fid,
        "path_abs": ref.path_abs,
        "path_rel": ref.path_rel,
        "fs": float(ref.fs),
        "time_source": ref.time_source,
        "time_axis_provenance": getattr(ref, "time_axis_provenance", None),
        "dbc_refs": [
            {
                "path_abs": d.path_abs,
                "path_rel": d.path_rel,
                **({"sha256": d.sha256} if d.sha256 is not None else {}),
            }
            for d in getattr(ref, "dbc_refs", [])
        ],
        **({"dbc_excluded_keys": list(normalize_excluded_keys(ref.dbc_excluded_keys))}
           if getattr(ref, "dbc_excluded_keys", None) else {}),
        "channel_order": [
            str(name) for name in (getattr(ref, "channel_order", None) or [])
            if str(name).strip()
        ],
    }
    if ref.can_decode_mode == "raw":
        payload["can_decode_mode"] = "raw"
    if ref.table_layout:
        payload["table_layout"] = dict(ref.table_layout)
    group = str(getattr(ref, "source_group", "") or "").strip()
    if group and group != "root":
        payload["source_group"] = group
    edits = getattr(ref, "channel_edits", None)
    if edits:
        payload["channel_edits"] = list(edits)
    if schema >= NATIVE_POLICY_SCHEMA_VERSION:
        policy = str(getattr(ref, "sampling_policy", "") or "")
        payload["sampling_policy"] = policy if policy in {"native", "legacy"} else "legacy"
        payload["physical_keys"] = list(getattr(ref, "physical_keys", None) or [])
        payload["alignment_intents"] = list(getattr(ref, "alignment_intents", None) or [])
        payload["suspended_channels"] = [
            str(name) for name in (getattr(ref, "suspended_channels", None) or [])
            if str(name).strip()
        ]
    return payload


def canonical_project_digest(source) -> str:
    """SHA-256 of the save-path payload with dict keys sorted.

    List order is semantic (file / View / channel order) and is preserved.
    ``source`` is a :class:`ProjectDocument` or an already-built payload dict.
    """
    if isinstance(source, ProjectDocument):
        payload = project_document_to_payload(source)
    elif isinstance(source, dict):
        payload = source
    else:
        raise TypeError(
            f"canonical digest expects ProjectDocument or dict, "
            f"not {type(source).__name__}"
        )
    blob = _project_json_dumps(payload, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def save_project_to_json(doc: ProjectDocument, path) -> None:
    path = Path(path)
    payload = project_document_to_payload(doc)
    _write_text_atomic(
        path,
        _project_json_dumps(payload, indent=2),
    )


def _write_text_atomic(path: Path, text: str) -> None:
    """Replace one project document only after its complete sibling is durable.

    ``.tlproj`` is the authoritative session state.  UltraView's optional
    preview sidecar can therefore safely be published before this call: an
    interrupted project save leaves an unreferenced sidecar generation, never
    a partially-written JSON document that points to it.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=target.parent,
        prefix=f".{target.stem}.",
        suffix=f"{target.suffix}.tmp",
        delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_project_from_json(path) -> ProjectDocument:
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid project JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("project JSON must be a JSON object")

    version = raw.get("schema_version")
    if version is None:
        version = 1
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise UnsupportedProjectVersion(version)
    if version >= NATIVE_POLICY_SCHEMA_VERSION:
        _reject_persisted_runtime(raw)

    files = [
        ProjectFileRef(
            fid=str(f["fid"]),
            path_abs=str(f["path_abs"]),
            path_rel=f.get("path_rel"),
            fs=float(f.get("fs", 1000.0)),
            time_source=str(f.get("time_source", "generated")),
            time_axis_provenance=(
                f.get("time_axis_provenance")
                if isinstance(f.get("time_axis_provenance"), dict)
                else None
            ),
            dbc_refs=[
                ProjectPathRef(
                    path_abs=str(d["path_abs"]),
                    path_rel=d.get("path_rel"),
                    sha256=(d["sha256"] if valid_dbc_sha256(d.get("sha256")) else "")
                    if "sha256" in d else None,
                )
                for d in f.get("dbc_refs", [])
            ],
            dbc_excluded_keys=list(normalize_excluded_keys(f.get("dbc_excluded_keys") or [])),
            channel_order=[
                str(name).strip()
                for name in (f.get("channel_order") or [])
                if str(name).strip()
            ],
            channel_edits=(
                list(f.get("channel_edits"))
                if isinstance(f.get("channel_edits"), list)
                else []
            ),
            source_group=str(f.get("source_group") or "").strip(),
            sampling_policy=_sampling_policy(f, version),
            physical_keys=_identity_rows(f.get("physical_keys"), version),
            alignment_intents=_dict_rows(f.get("alignment_intents"), version),
            suspended_channels=_name_rows(f.get("suspended_channels"), version),
            can_decode_mode="raw" if f.get("can_decode_mode") == "raw" else "",
            table_layout=(dict(f["table_layout"])
                          if isinstance(f.get("table_layout"), dict) else None),
        )
        for f in raw.get("files", [])
    ]
    mode = str(raw.get("current_mode", "time"))
    if mode not in _SOURCE_MODES:
        mode = "time"
    if version < MULTI_EXPRESSION_SCHEMA_VERSION and any(
        has_multi_expression(row.channel_edits) for row in files
    ):
        raise ValueError(f"多通道表达式需要工程格式 {MULTI_EXPRESSION_SCHEMA_VERSION}")
    uv_payload = raw.get("ultraview")
    if uv_payload is not None and not isinstance(uv_payload, dict):
        uv_payload = None
    legacy_filter = raw.get("filter") if version >= 2 else None
    views = _apply_time_filter_codec(
        [
            _retire_view_display_fields(view)
            for view in raw.get("views", [])
        ],
        legacy_filter,
        version,
    )
    return ProjectDocument(
        active_file=raw.get("active_file"),
        current_mode=mode,
        files=files,
        views=views,
        view_manager=dict(raw.get("view_manager", {})),
        analysis_views=dict(raw.get("analysis_views", {})),
        filter=legacy_filter,
        ultraview=uv_payload,
        recovery="legacy_shared_axis" if version < NATIVE_POLICY_SCHEMA_VERSION else "",
    )


def make_relative(path_abs: str, project_path) -> str | None:
    """Path of ``path_abs`` relative to the .tlproj dir; None across drives."""
    try:
        return os.path.relpath(path_abs, Path(project_path).parent)
    except ValueError:
        return None


def make_path_ref(path_abs: str, project_path, *, sha256=None) -> ProjectPathRef:
    absolute = os.path.abspath(path_abs) if sha256 is not None else str(Path(path_abs).resolve())
    return ProjectPathRef(
        path_abs=absolute,
        path_rel=make_relative(absolute, project_path),
        sha256=sha256,
    )


def resolve_path_ref(ref: ProjectPathRef, project_path) -> "Path | None":
    project_dir = Path(project_path).parent
    if ref.path_rel:
        cand = (project_dir / ref.path_rel).resolve()
        if cand.exists():
            return cand
    cand = Path(ref.path_abs)
    if cand.exists():
        return cand
    return None


def resolve_file_path(ref: ProjectFileRef, project_path) -> "Path | None":
    """Locate a referenced file: path_rel (relative to the .tlproj) first,
    then path_abs. Returns None when neither exists."""
    project_dir = Path(project_path).parent
    if ref.path_rel:
        cand = (project_dir / ref.path_rel).resolve()
        if cand.exists():
            return cand
    cand = Path(ref.path_abs)
    if cand.exists():
        return cand
    return None


def resolve_dbc_paths(ref: ProjectFileRef, project_path) -> list[str]:
    paths = []
    refs = list(getattr(ref, "dbc_refs", []) or [])
    if not refs:
        return []
    for dbc_ref in refs:
        resolved = resolve_path_ref(dbc_ref, project_path)
        if resolved is None:
            return []
        paths.append(str(resolved))
    return paths


@dataclass(frozen=True)
class DbcMemberResolution:
    """One declared DBC and the existing locations found for it."""

    declared_path: Path
    paths: tuple[Path, ...]
    sha256: str | None = None

    @property
    def state(self) -> str:
        if self.sha256 is not None and not valid_dbc_sha256(self.sha256):
            return "invalid_digest"
        if len(self.paths) > 1:
            return "ambiguous"
        return "resolved" if self.paths else "missing"

    @property
    def preferred_path(self) -> Path:
        return self.paths[0] if self.paths else self.declared_path


def resolve_dbc_members(ref: ProjectFileRef, project_path) -> tuple[DbcMemberResolution, ...]:
    """Keep declaration order and distinguish missing members from no binding."""
    project_dir = Path(project_path).parent
    members = []
    for dbc_ref in ref.dbc_refs:
        relative = project_dir / dbc_ref.path_rel if dbc_ref.path_rel else None
        absolute = Path(dbc_ref.path_abs) if dbc_ref.path_abs else None
        existing = {}
        for path in (relative, absolute):
            if path is not None:
                resolved = Path(os.path.realpath(path))
                try:
                    if resolved.is_file():
                        existing[resolved] = None
                except OSError:
                    # An inaccessible candidate still belongs to the saved set.
                    continue
        declared = absolute or relative or project_dir
        members.append(DbcMemberResolution(
            Path(os.path.realpath(declared)), tuple(existing), dbc_ref.sha256,
        ))
    return tuple(members)


def _encode_channel_key(fid: str, channel: str) -> str:
    # Matches ui.view_state._encode_channel_key exactly.
    return json.dumps([fid, channel], ensure_ascii=False, separators=(",", ":"))


def _apply_time_filter_codec(views, legacy_filter, version):
    """Attach View-owned time_filter; copy schema 1–3 top-level filter once."""
    out = []
    for view in views:
        if not isinstance(view, dict):
            out.append(view)
            continue
        row = dict(view)
        if "time_filter" in row and row["time_filter"] is not None:
            row["time_filter"] = normalize_time_filter(row.get("time_filter"))
        elif version < 4 and legacy_filter:
            row["time_filter"] = normalize_time_filter(legacy_filter)
        else:
            row["time_filter"] = default_time_filter()
        out.append(row)
    return out


def _retire_view_display_fields(view):
    """Drop retired WWT display policy from a serialized Time View payload."""
    if not isinstance(view, dict):
        return view
    result = dict(view)
    result.pop("x_viewport_intent", None)
    axis = result.get("axis_opts")
    if not isinstance(axis, dict):
        return result
    axis = dict(axis)
    axis.pop("native_ticks", None)
    axis.pop("x_viewport_intent", None)
    result["axis_opts"] = axis
    return result


def _remap_channel_axis_groups(value, fid_map: dict) -> dict[str, str]:
    """Remap valid persisted channel-axis memberships, dropping stale fids."""
    if not isinstance(value, dict):
        return {}
    groups: dict[str, str] = {}
    for raw_key, raw_axis_id in value.items():
        if not isinstance(raw_key, str):
            continue
        try:
            key = json.loads(raw_key)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(key, (list, tuple)) or len(key) != 2:
            continue
        old_fid = str(key[0] or "").strip()
        channel = str(key[1] or "").strip()
        axis_id = str(raw_axis_id or "").strip()
        if not old_fid or not channel or not axis_id or old_fid not in fid_map:
            continue
        groups[_encode_channel_key(fid_map[old_fid], channel)] = axis_id
    return groups


def _remap_pinned_cursors(raw, fid_map: dict):
    """Rewrite known pin fids; drop unknown fids. Missing payload stays missing."""
    if raw is None:
        return None
    return collection_to_dict(
        remap_collection_fids(collection_from_dict(raw), fid_map)
    )


def _restore_alignment(view, fid_map, file_refs, notices):
    """Rebase before renaming so a missing reference can still be identified."""
    raw = view.pop("time_alignment")
    alignment = normalize_alignment(raw)
    attached = view.get("attached_file_ids", list(fid_map))
    if raw == {}:
        return
    # A split reference may have lost just one source. Use saved paths and
    # source groups, including the missing rows, to identify its siblings.
    files = {
        ref.fid: SimpleNamespace(filepath=ref.path_abs, label_suffix=ref.source_group)
        for ref in file_refs
    } or None
    state = SimpleNamespace(attached_file_ids=attached, time_alignment=alignment)
    expanded = shifts_for(state, files)
    if (not alignment or alignment["reference"] not in attached
            or alignment["reference"] in expanded
            or not alignment["shifts"].items() <= expanded.items()):
        notice = f"时域 View「{view.get('name', '')}」的对齐信息损坏，已按原始时间恢复"
        logging.getLogger(__name__).warning(notice)
        if notices is not None:
            notices.append(notice)
        return
    surviving, delta = drop_sources(state, set(attached).difference(fid_map), files)
    mapped = remap_alignment(surviving, fid_map)
    if mapped:
        view["time_alignment"] = mapped
    if delta:
        axis, xlim, remarks = rebase_coordinates(
            view.get("axis_opts", {}), view.get("xlim"),
            view["remarks"], delta,
        )
        view["axis_opts"] = axis
        view["xlim"] = list(xlim) if xlim is not None else None
        view["remarks"] = remarks


def remap_view_fids(views: list, fid_map: dict, *, file_refs=(), notices=None) -> list:
    """Rewrite the fid of every channel reference in a list of
    ``ViewState.to_dict()`` payloads, dropping references whose fid is absent
    from ``fid_map`` (the file went missing on load)."""
    out = []
    for view in views:
        v = _retire_view_display_fields(view)
        v["remarks"] = remap_remarks(view.get("remarks"), fid_map)
        if "time_alignment" in v:
            _restore_alignment(v, fid_map, file_refs, notices)

        if "attached_file_ids" in view:
            v["attached_file_ids"] = [
                fid_map[fid]
                for fid in view.get("attached_file_ids", [])
                if fid in fid_map
            ]
        else:
            v["attached_file_ids"] = list(fid_map.values())

        v["checked"] = [
            [fid_map[fid], ch]
            for fid, ch in (tuple(x) for x in view.get("checked", []))
            if fid in fid_map
        ]
        v["hidden_channels"] = [
            [fid_map[fid], ch]
            for fid, ch in (tuple(x) for x in view.get("hidden_channels", []))
            if fid in fid_map
        ]

        new_colors = {}
        for key, color in (view.get("colors") or {}).items():
            fid, ch = json.loads(key)
            if fid in fid_map:
                new_colors[_encode_channel_key(fid_map[fid], ch)] = color
        v["colors"] = new_colors

        # ylims keys are the same composite encoding as colors
        # (``_view_state_channel_key`` / ``json.dumps([fid, name])``). Older
        # projects may omit the field entirely — treat that as empty.
        new_ylims = {}
        for key, ylim in (view.get("ylims") or {}).items():
            try:
                decoded = json.loads(key)
            except (TypeError, ValueError, json.JSONDecodeError):
                # Legacy display-name keys: keep as-is so restore can still
                # match ``legacy_lines.get(name)`` on the canvas.
                new_ylims[key] = ylim
                continue
            if not (isinstance(decoded, (list, tuple)) and len(decoded) == 2):
                new_ylims[key] = ylim
                continue
            fid, ch = decoded
            if fid in fid_map:
                new_ylims[_encode_channel_key(fid_map[fid], ch)] = ylim
        v["ylims"] = new_ylims

        op = view.get("overlay_primary")
        v["overlay_primary"] = (
            [fid_map[op[0]], op[1]] if op and op[0] in fid_map else None
        )

        axis = dict(v.get("axis_opts") or {})
        channel_axis_groups = _remap_channel_axis_groups(
            axis.get("channel_axis_groups"), fid_map,
        )
        if channel_axis_groups:
            axis["channel_axis_groups"] = channel_axis_groups
        else:
            axis.pop("channel_axis_groups", None)
        signature = axis.get("frf_source_signature")
        if isinstance(signature, dict):
            input_source = signature.get("input")
            output_source = signature.get("output")
            if (
                isinstance(input_source, (list, tuple))
                and len(input_source) == 2
                and isinstance(output_source, (list, tuple))
                and len(output_source) == 2
                and input_source[0] in fid_map
                and output_source[0] in fid_map
            ):
                mapped_signature = dict(signature)
                mapped_signature["input"] = [
                    fid_map[input_source[0]], input_source[1]
                ]
                mapped_signature["output"] = [
                    fid_map[output_source[0]], output_source[1]
                ]
                axis["frf_source_signature"] = mapped_signature
            else:
                axis.pop("frf_source_signature", None)
        if "x_axis" in axis:
            spec = CustomXAxisSpec.from_axis_opts(axis["x_axis"])
            if spec.resolver == PER_SOURCE_NAME:
                mapped_spec = spec
            elif spec.resolver == EXACT_SOURCE and spec.source_fid in fid_map:
                mapped_spec = replace(spec, source_fid=fid_map[spec.source_fid])
            else:
                mapped_spec = CustomXAxisSpec(label=spec.label)
            axis["x_axis"] = mapped_spec.to_axis_opts()
        if axis or "axis_opts" in view:
            v["axis_opts"] = axis

        # cursor_placement has no fid; keep the payload as copied above.
        v["pinned_cursors"] = _remap_pinned_cursors(
            view.get("pinned_cursors"), fid_map,
        )

        from .time_curve_bindings import (
            prune_hidden_curve_binding_ids,
            remap_curve_bindings,
        )
        bindings = remap_curve_bindings(
            view.get("curve_bindings") or [], fid_map
        )
        v["curve_bindings"] = [
            binding.to_dict()
            for binding in bindings
        ]
        v["hidden_curve_binding_ids"] = prune_hidden_curve_binding_ids(
            view.get("hidden_curve_binding_ids"), bindings,
        )
        v["chart_appearance"] = remap_chart_appearance(
            view.get("chart_appearance"), fid_map,
        )

        out.append(v)
    return out


def normalize_analysis_comparisons(raw, view_ids) -> tuple[dict, list]:
    """Keep host → peer rows whose ids still exist.

    Flags must be real bools (``bool("false")`` is true, so a non-bool is
    stored as off). Extra keys are dropped. A non-dict payload drops the
    whole block. Returns ``(payload, dropped_host_ids)``.
    """
    ids = {str(item) for item in view_ids if str(item or "")}
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, ["comparisons"]
    kept = {}
    dropped = []
    for host, row in raw.items():
        host_id = str(host or "")
        if not isinstance(row, dict):
            if host_id:
                dropped.append(host_id)
            continue
        peer = row.get("peer")
        peer_id = str(peer) if isinstance(peer, str) and peer else ""
        if (
            not host_id
            or host_id not in ids
            or not peer_id
            or peer_id not in ids
            or peer_id == host_id
        ):
            if host_id:
                dropped.append(host_id)
            continue
        kept[host_id] = {
            "peer": peer_id,
            "axis_linked": row.get("axis_linked") is True,
            "levels_locked": row.get("levels_locked") is True,
        }
    return kept, dropped


def remap_analysis_view_fids(analysis_views: dict, fid_map: dict) -> dict:
    """Rewrite fids inside analysis_views payloads; drop refs whose fid
    is absent from ``fid_map`` (same contract as remap_view_fids).

    Schema 7 ``attached_file_ids`` are remapped in order. Older payloads
    without the field derive attachments from remapped pane roles only —
    never from the full project file set.
    """
    from ..heatmap_color_policy import normalize_heatmap_color_basis
    from .analysis_view_state import (
        analysis_view_source_fids,
        normalize_analysis_attachments,
        payload_output_sources,
        remap_pane_chart_appearances,
    )

    out = {}
    for section, block in (analysis_views or {}).items():
        views = []
        for view in block.get("views", []):
            v = dict(view)
            panes = []
            for pane in view.get("panes", []):
                pn = dict(pane)
                pn["sources"] = [
                    [fid_map[fid], ch]
                    for fid, ch in (tuple(s) for s in pane.get("sources", []))
                    if fid in fid_map
                ]
                rpm = pane.get("rpm_source")
                pn["rpm_source"] = (
                    [fid_map[rpm[0]], rpm[1]]
                    if rpm and rpm[0] in fid_map else None
                )
                source = pane.get("input_source")
                pn["input_source"] = (
                    [fid_map[source[0]], source[1]]
                    if source and source[0] in fid_map else None
                )
                if "output_sources" in pane:
                    # Multi-output pane: remap every output, drop only the
                    # ones whose file is gone; preferences follow the list.
                    outputs = [
                        [fid_map[fid], ch]
                        for fid, ch in payload_output_sources(pane)
                        if fid in fid_map
                    ]
                    pn["output_sources"] = outputs
                    pn["output_source"] = None
                    pn["frf_hidden_outputs"] = [
                        [fid_map[item[0]], item[1]]
                        for item in (pane.get("frf_hidden_outputs") or [])
                        if isinstance(item, (list, tuple)) and len(item) == 2
                        and item[0] in fid_map
                    ]
                    focus = pane.get("frf_focus_output")
                    pn["frf_focus_output"] = (
                        [fid_map[focus[0]], focus[1]]
                        if isinstance(focus, (list, tuple)) and len(focus) == 2
                        and focus[0] in fid_map else None
                    )
                else:
                    source = pane.get("output_source")
                    pn["output_source"] = (
                        [fid_map[source[0]], source[1]]
                        if source and source[0] in fid_map else None
                    )
                pn["remarks"] = remap_remarks(pane.get("remarks"), fid_map)
                pn["pinned_cursors"] = _remap_pinned_cursors(
                    pane.get("pinned_cursors"), fid_map,
                )
                if "chart_appearances" in pane:
                    appearances = remap_pane_chart_appearances(
                        pane.get("chart_appearances"), fid_map,
                    )
                    if appearances:
                        pn["chart_appearances"] = appearances
                    else:
                        pn.pop("chart_appearances", None)
                if "heatmap_color_basis" in pane:
                    basis = normalize_heatmap_color_basis(pane["heatmap_color_basis"])
                    if basis is None and pane["heatmap_color_basis"] is not None:
                        import logging
                        logging.getLogger(__name__).warning(
                            "dropping corrupt heatmap_color_basis during source remap",
                        )
                    if basis is not None and basis["source"][0] in fid_map:
                        basis["source"][0] = fid_map[basis["source"][0]]
                        pn["heatmap_color_basis"] = basis
                    else:
                        pn.pop("heatmap_color_basis", None)
                panes.append(pn)
            v["panes"] = panes
            if "attached_file_ids" in view:
                v["attached_file_ids"] = normalize_analysis_attachments(
                    fid_map[fid]
                    for fid in view.get("attached_file_ids", [])
                    if fid in fid_map
                )
            else:
                v["attached_file_ids"] = analysis_view_source_fids(v)
            views.append(v)
        section_out = {"active": int(block.get("active", 0)), "views": views}
        comparisons = block.get("comparisons")
        if isinstance(comparisons, dict):
            import copy
            section_out["comparisons"] = copy.deepcopy(comparisons)
        out[section] = section_out
    return out


def collect_dropped_analysis_refs(analysis_views: dict, fid_map: dict) -> list[tuple]:
    """Pane roles whose source fid is absent from ``fid_map`` after restore.

    Returns ``(section, view_id, pane_idx, role)`` tuples. Roles are
    ``signal`` (overlay sources), ``rpm``, ``input``, ``output``, and
    ``pin`` (unknown-fid pinned-cursor identities).
    """
    from .analysis_view_state import payload_output_sources

    dropped: list[tuple] = []
    for section, block in (analysis_views or {}).items():
        for view in block.get("views", []) or []:
            view_id = str(view.get("view_id") or view.get("name") or "")
            for pane_idx, pane in enumerate(view.get("panes", []) or []):
                for source in pane.get("sources", []) or []:
                    if (
                        isinstance(source, (list, tuple))
                        and len(source) >= 1
                        and source[0] not in fid_map
                    ):
                        dropped.append((section, view_id, pane_idx, "signal"))
                rpm = pane.get("rpm_source")
                if (
                    isinstance(rpm, (list, tuple))
                    and len(rpm) >= 1
                    and rpm[0] not in fid_map
                ):
                    dropped.append((section, view_id, pane_idx, "rpm"))
                source = pane.get("input_source")
                if (
                    isinstance(source, (list, tuple))
                    and len(source) >= 1
                    and source[0] not in fid_map
                ):
                    dropped.append((section, view_id, pane_idx, "input"))
                # One entry per lost output; the other outputs stay.
                for fid, _channel in payload_output_sources(pane):
                    if fid not in fid_map:
                        dropped.append((section, view_id, pane_idx, "output"))
                for _fid, _channel in _dropped_pin_identities(
                    pane.get("pinned_cursors"), fid_map,
                ):
                    dropped.append((section, view_id, pane_idx, "pin"))
    return dropped


def collect_dropped_time_refs(views: list, fid_map: dict) -> list[tuple]:
    """Time-View channel refs whose fid is absent from ``fid_map``.

    Returns ``(view_id_or_name, fid, channel)`` tuples from ``checked``,
    curve bindings, and unknown-fid pinned-cursor identities.
    """
    dropped: list[tuple] = []
    for view in views or []:
        view_id = str(view.get("view_id") or view.get("name") or "")
        for item in view.get("checked", []) or []:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            fid, channel = item[0], item[1]
            if fid not in fid_map:
                dropped.append((view_id, fid, channel))
        from .time_curve_bindings import collect_dropped_binding_refs
        dropped.extend(
            collect_dropped_binding_refs(
                view.get("curve_bindings") or [], fid_map, view_id=view_id
            )
        )
        for fid, channel in _dropped_pin_identities(
            view.get("pinned_cursors"), fid_map,
        ):
            dropped.append((view_id, fid, channel))
    return dropped


def _dropped_pin_identities(raw, fid_map: dict) -> list[tuple[object, object]]:
    """Return ``(fid, channel)`` pairs that ``remap_collection_fids`` would drop."""
    if not isinstance(raw, Mapping):
        return []
    records = raw.get("records")
    if not isinstance(records, Sequence) or isinstance(
        records, (str, bytes, bytearray)
    ):
        return []
    mapping = fid_map if isinstance(fid_map, Mapping) else {}
    dropped: list[tuple[object, object]] = []
    seen: set[tuple[object, object]] = set()

    def _emit(fid, channel) -> None:
        key = (fid, channel)
        if key in seen:
            return
        seen.add(key)
        dropped.append(key)

    for item in records:
        if not isinstance(item, Mapping):
            continue
        axis = item.get("axis_identity")
        axis_fid = None
        axis_channel = ""
        axis_missing = False
        if isinstance(axis, (list, tuple)) and len(axis) >= 1:
            axis_fid = axis[0]
            if len(axis) > 1:
                axis_channel = axis[1]
            axis_missing = axis_fid not in mapping
        bindings_raw = item.get("bindings") or ()
        parsed: list[tuple[object, object]] = []
        if isinstance(bindings_raw, Sequence) and not isinstance(
            bindings_raw, (str, bytes, bytearray, Mapping)
        ):
            for binding in bindings_raw:
                if not isinstance(binding, Mapping):
                    continue
                fid = binding.get("fid")
                if not fid:
                    continue
                parsed.append((fid, binding.get("channel") or ""))
        kept = any(fid in mapping for fid, _channel in parsed)
        drop_whole = axis_missing or not kept
        if drop_whole:
            if axis_fid is not None:
                _emit(axis_fid, axis_channel)
            for fid, channel in parsed:
                _emit(fid, channel)
        else:
            for fid, channel in parsed:
                if fid not in mapping:
                    _emit(fid, channel)
    return dropped


class UpgradeCancelled(RuntimeError):
    """The user left the native-sampling upgrade before it was applied."""


class UpgradeRefused(ValueError):
    """An upgrade save would overwrite the original project or a source file."""


def legacy_shared_axis_notice(doc: ProjectDocument) -> str | None:
    """Text for a project restored with the old shared-axis policy."""
    if getattr(doc, "recovery", "") != "legacy_shared_axis":
        return None
    return "该工程按公共轴对齐恢复，不是原生采样。"


def _reject_persisted_runtime(value) -> None:
    if isinstance(value, Mapping):
        found = sorted(_PERSISTED_RUNTIME_KEYS.intersection(value))
        if found:
            raise ValueError(
                "项目不能保存样本或缓存: " + ", ".join(found)
            )
        for item in value.values():
            _reject_persisted_runtime(item)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (Mapping, list)):
                _reject_persisted_runtime(item)


def _sampling_policy(row, version) -> str:
    if version < NATIVE_POLICY_SCHEMA_VERSION:
        return ""
    policy = row.get("sampling_policy")
    if policy not in {"native", "legacy"}:
        raise ValueError("schema 6 文件行必须写明 sampling_policy")
    return str(policy)


def _identity_rows(raw, version) -> list:
    if version < NATIVE_POLICY_SCHEMA_VERSION or not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError("physical_keys 必须是列表")
    rows = []
    for item in raw:
        if not isinstance(item, Mapping) or "token" not in item:
            raise ValueError("物理键缺少 token")
        rows.append({
            "token": str(item["token"]),
            "group": int(item.get("group", 0)),
            "index": int(item.get("index", 0)),
            "parent": list(item.get("parent") or []),
            "coordinates": list(item.get("coordinates") or []),
        })
    return rows


def _dict_rows(raw, version) -> list:
    if version < NATIVE_POLICY_SCHEMA_VERSION or not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError("alignment_intents 必须是列表")
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _name_rows(raw, version) -> list:
    if version < NATIVE_POLICY_SCHEMA_VERSION or not raw:
        return []
    if isinstance(raw, str) or not isinstance(raw, list):
        raise ValueError("suspended_channels 必须是列表")
    return [str(name) for name in raw if str(name).strip()]


def _strip_runtime(value):
    if isinstance(value, Mapping):
        return {
            str(key): _strip_runtime(item)
            for key, item in value.items()
            if key not in PROJECT_RUNTIME_ONLY_KEYS and key not in _PERSISTED_RUNTIME_KEYS
        }
    if isinstance(value, list):
        return [_strip_runtime(item) for item in value]
    return value


def _derived_names(edits) -> set[str]:
    names = set()
    for item in edits or []:
        if isinstance(item, Mapping) and item.get("op") == "derive":
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                names.add(name.strip())
    return names


def _upgrade_formula(item) -> dict:
    from ..signal.channel_recipe import DeriveEntry, RecipeError, entry_from_dict

    try:
        entry = entry_from_dict(item)
    except RecipeError:
        return {"op": "derive", "name": "", "status": "unapplied", "apply_status": "unapplied"}
    if not isinstance(entry, DeriveEntry):
        return entry.to_dict()
    if entry.kind == "single":
        upgraded = replace(
            entry,
            axis=entry.axis or "inherit",
            representation=entry.representation or "physical",
            apply_status="derived_intent",
        )
    elif entry.axis and entry.method and entry.representation and entry.segment is not None:
        upgraded = replace(entry, apply_status="derived_intent")
    else:
        upgraded = replace(entry, apply_status="unapplied")
    return upgraded.to_dict()


def _fs_override(ref: ProjectFileRef):
    source = str(getattr(ref, "time_source", "") or "")
    provenance = getattr(ref, "time_axis_provenance", None)
    if source not in {"manual", "generated"} and not provenance:
        return None
    return {
        "kind": "legacy_fs_reinterpret",
        "status": "unapplied",
        "fs_hz": float(ref.fs),
        "time_source": source,
        "covers_other_channels": False,
        "note": "指定 Fs 重解释时间，不覆盖原轴",
    }


def _identity_catalog(identities, fid) -> dict:
    catalog = {}
    for item in (identities or {}).get(fid, ()) or ():
        if isinstance(item, Mapping):
            token = item.get("token")
            row = item
        else:
            token = getattr(item, "token", None)
            row = {
                "token": token,
                "group": getattr(item, "group", 0),
                "index": getattr(item, "index", 0),
                "parent": list(getattr(item, "parent", ()) or ()),
                "coordinates": list(getattr(item, "coordinates", ()) or ()),
            }
        if token:
            catalog[str(token)] = row
    return catalog


def _explicit_bindings(bindings) -> dict:
    mapped = {}
    for key, token in (bindings or {}).items():
        if not isinstance(key, tuple) or len(key) != 2:
            continue
        mapped[(str(key[0]), str(key[1]))] = str(token)
    return mapped


@dataclass
class NativeUpgradePreview:
    affected_channels: tuple
    ranges: tuple
    formulas: tuple
    fs_overrides: tuple
    unresolved: tuple
    notices: tuple
    can_apply: bool


def _upgrade_plan(doc: ProjectDocument, identities, bindings=None):
    """Pure plan. Does not mutate ``doc`` or any file."""
    chosen = _explicit_bindings(bindings)
    formulas = []
    overrides = []
    unresolved = []
    affected = []
    files = []
    for ref in doc.files:
        catalog = _identity_catalog(identities, ref.fid)
        derived = _derived_names(ref.channel_edits)
        names = [
            str(name).strip()
            for name in (ref.channel_order or [])
            if str(name).strip() and str(name).strip() not in derived
        ]
        physical = []
        suspended = []
        saved_tokens = {
            str(item.get("token"))
            for item in (getattr(ref, "physical_keys", None) or [])
            if isinstance(item, Mapping) and item.get("token")
        }
        for token in saved_tokens:
            row = catalog.get(token)
            if row is None:
                continue
            physical.append({
                "token": token,
                "group": int(row.get("group", 0)),
                "index": int(row.get("index", 0)),
                "parent": list(row.get("parent") or []),
                "coordinates": list(row.get("coordinates") or []),
            })
        bound_tokens = {item["token"] for item in physical}
        for name in names:
            token = chosen.get((str(ref.fid), name))
            if token and token in catalog and token not in bound_tokens:
                row = catalog[token]
                physical.append({
                    "token": token,
                    "group": int(row.get("group", 0)),
                    "index": int(row.get("index", 0)),
                    "parent": list(row.get("parent") or []),
                    "coordinates": list(row.get("coordinates") or []),
                })
                bound_tokens.add(token)
                affected.append(name)
                continue
            if token and token in bound_tokens:
                affected.append(name)
                continue
            suspended.append(name)
            unresolved.append(name)
            affected.append(name)
        upgraded_edits = [_upgrade_formula(item) for item in (ref.channel_edits or [])]
        for item in upgraded_edits:
            if item.get("op") != "derive":
                continue
            shown = dict(item)
            shown["status"] = item.get("apply_status")
            formulas.append(shown)
        override = _fs_override(ref)
        intents = [dict(item) for item in (getattr(ref, "alignment_intents", None) or [])]
        if override is not None:
            overrides.append(override)
            intents.append(dict(override))
        files.append((ref, physical, intents, suspended, upgraded_edits))
    ranges = []
    for view in doc.views or []:
        if isinstance(view, Mapping) and "xlim" in view:
            ranges.append({"where": "time", "xlim": view.get("xlim")})
    for section, block in (doc.analysis_views or {}).items():
        for view in (block or {}).get("views", []) or []:
            if isinstance(view, Mapping) and "xlim" in view:
                ranges.append({"where": str(section), "xlim": view.get("xlim")})
    preview = NativeUpgradePreview(
        affected_channels=tuple(affected),
        ranges=tuple(ranges),
        formulas=tuple(formulas),
        fs_overrides=tuple(overrides),
        unresolved=tuple(unresolved),
        notices=(
            "旧工程按公共轴对齐恢复。升级不按显示名猜测通道，未确认的通道保持悬挂。",
            "指定采样率和已有公式变成派生意图或未应用状态，依赖结果需要重新计算。",
        ),
        can_apply=True,
    )
    return preview, files


def preview_native_upgrade(doc: ProjectDocument, identities, bindings=None) -> NativeUpgradePreview:
    """Describe an upgrade. Does not mutate the document or write a file."""
    preview, _files = _upgrade_plan(doc, identities, bindings)
    return preview


def apply_native_upgrade(doc: ProjectDocument, identities, *, accept: bool, bindings=None) -> ProjectDocument:
    """Return a new native-policy document. ``accept=False`` cancels."""
    if not accept:
        raise UpgradeCancelled("已取消升级到原生采样")
    _preview, planned = _upgrade_plan(doc, identities, bindings)
    files = []
    for ref, physical, intents, suspended, edits in planned:
        files.append(replace(
            ref,
            sampling_policy="native",
            physical_keys=physical,
            alignment_intents=intents,
            suspended_channels=suspended,
            channel_edits=edits,
        ))
    return ProjectDocument(
        active_file=doc.active_file,
        current_mode=doc.current_mode,
        files=files,
        views=_strip_runtime(doc.views),
        view_manager=_strip_runtime(doc.view_manager),
        analysis_views=_strip_runtime(doc.analysis_views),
        filter=doc.filter,
        ultraview=_strip_runtime(doc.ultraview) if doc.ultraview is not None else None,
        recovery="",
    )


def save_upgraded_project(doc: ProjectDocument, dest, *, source_project, source_files=()) -> None:
    """Write an upgraded project somewhere that is not the original or a source."""
    dest_path = Path(dest).resolve()
    source_path = Path(source_project).resolve()
    if dest_path == source_path:
        raise UpgradeRefused("升级不能覆盖原项目")
    for item in source_files or ():
        if Path(item).resolve() == dest_path:
            raise UpgradeRefused("升级不能覆盖源文件")
    save_project_to_json(doc, dest_path)
