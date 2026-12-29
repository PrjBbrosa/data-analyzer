"""Time View alignment in display seconds. No canvas or control state."""
from __future__ import annotations

from copy import deepcopy
from math import isfinite

from .time_xaxis import CHANNEL_MODE, CustomXAxisSpec


def _valid_fid(fid):
    return isinstance(fid, str) and bool(fid.strip())


def normalize_alignment(raw):
    """Keep only nonzero offsets. Never restore half a damaged alignment."""
    if not isinstance(raw, dict) or not _valid_fid(raw.get("reference")):
        return {}
    reference = raw["reference"]
    values = raw.get("shifts")
    if not isinstance(values, dict):
        return {}
    shifts = {}
    for fid, value in values.items():
        if not _valid_fid(fid) or isinstance(value, bool) or not isinstance(value, (int, float)):
            return {}
        try:
            value = float(value)
        except OverflowError:
            return {}
        if not isfinite(value) or (fid == reference and value):
            return {}
        if value:
            shifts[fid] = value
    return {"reference": reference, "shifts": shifts} if shifts else {}


def _groups(state, files):
    # view_template imports ViewState, which uses normalize_alignment.
    from .view_template import physical_groups

    if files is None:
        return [(fid,) for fid in state.attached_file_ids]
    return physical_groups(state.attached_file_ids, files).values()


def shifts_for(state, files):
    """Expand a shift to every attached sibling, including later attachments."""
    if not state.time_alignment:
        return {}
    shifts = state.time_alignment["shifts"]
    result = {}
    for group in _groups(state, files):
        value = next((shifts[fid] for fid in group if fid in shifts), 0.0)
        if value:
            result.update(dict.fromkeys(group, value))
    return result


def expanded_alignment(state, files):
    """Include new logical sources of files already shifted in this View."""
    shifts = shifts_for(state, files)
    if shifts == state.time_alignment.get("shifts", {}):
        # An unrelated attachment must not expire an alignment undo.
        return state.time_alignment
    return dict(state.time_alignment, shifts=shifts) if shifts else {}


def with_shift(state, files, fid, value, *, reference=None):
    """Return new alignment intent, leaving the fixed file and View untouched."""
    reference = state.time_alignment.get("reference", reference)
    if reference is None:
        reference = state.attached_file_ids[0]
    group = next((row for row in _groups(state, files) if fid in row), ())
    if not group or reference not in state.attached_file_ids or reference in group:
        raise ValueError("对齐需要两份不同的文件")
    if not isfinite(value):
        raise ValueError("平移量必须是有限值")
    shifts = shifts_for(state, files)
    shifts.update(dict.fromkeys(group, value))
    return normalize_alignment({"reference": reference, "shifts": shifts})


def drop_sources(state, removed, files=None):
    """Return (surviving alignment, common change of time origin in seconds)."""
    if not state.time_alignment:
        return {}, 0.0
    kept = [fid for fid in state.attached_file_ids if fid not in removed]
    if not kept:
        return {}, 0.0
    old = state.time_alignment["reference"]
    siblings = next((group for group in _groups(state, files) if old in group), ())
    reference = old if old in kept else next((fid for fid in siblings if fid in kept), kept[0])
    shifts = shifts_for(state, files)
    delta = -shifts.get(reference, 0.0)
    return normalize_alignment({
        "reference": reference,
        "shifts": {fid: shifts.get(fid, 0.0) + delta for fid in kept},
    }), delta


def remap_alignment(raw, fid_map):
    """Rename surviving fids after drop_sources has handled missing files."""
    if not raw:
        return {}
    return normalize_alignment({
        "reference": fid_map.get(raw["reference"]),
        "shifts": {fid_map[fid]: value for fid, value in raw["shifts"].items() if fid in fid_map},
    })


def move_remarks(remarks, deltas):
    """Move only the anchor of each affected curve. Label offsets are pixels."""
    result = deepcopy(remarks)
    for row in result:
        delta = deltas.get(row["source"][0])
        if delta:
            row["x"] += delta
    return result


def rebase_coordinates(axis_opts, xlim, remarks, delta):
    """Re-express a View in the new reference frame, retaining custom-X units."""
    if not delta:
        return axis_opts, xlim, remarks
    opts = dict(axis_opts)
    span = opts.get("range_filter")
    if span and span.get("enabled"):
        opts["range_filter"] = dict(span, start=span["start"] + delta, end=span["end"] + delta)
    if CustomXAxisSpec.from_axis_opts(opts.get("x_axis")).mode != CHANNEL_MODE:
        if xlim is not None:
            xlim = tuple(x + delta for x in xlim)
        remarks = move_remarks(remarks, {r["source"][0]: delta for r in remarks})
    return opts, xlim, remarks


def shift_text(value, decimals=3):
    direction = "左移" if value < 0 else "右移"
    if value and not round(value, decimals):
        decimals = 6
    return f"{direction} {abs(value):.{decimals}f} s"


def alignment_caption(state, files):
    """Compact caption shared by the axis and the completion message."""
    shifts = shifts_for(state, files)
    if not shifts:
        return ""
    groups = [group for group in _groups(state, files) if group[0] in shifts]
    fid = groups[0][0]
    caption = f"{files[fid].short_name} {shift_text(shifts[fid])}"
    if len(groups) > 1:
        caption += f"，另 {len(groups) - 1} 份"
    return caption
