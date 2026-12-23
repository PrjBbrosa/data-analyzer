"""Map saved file rows onto one reload's facts. No window or live files mapping."""

import json
import math
import os
from pathlib import Path

from ..project_source_match import (
    LEVEL_EVIDENCE, LEVEL_IDENTITY, LEVEL_SOLE, SourceAssignment,
    SourceCandidateFact, SourceRefFact, loader_channel_names, match_project_sources,
)
from ._state_holders import ProjectFileRestoreResult


def source_key(resolved, options):
    """Never share one reload across different saved decode or layout intent."""
    members = tuple(sorted(
        (tuple(os.path.normcase(str(item)) for item in member.paths
               or (member.declared_path,)), member.sha256 is not None, member.sha256 or "")
        for member in options["project_dbc_members"]
    ))
    return (
        str(resolved), members, tuple(sorted(set(options["blf_dbc_excluded_keys"]))),
        options["project_can_raw"],
        json.dumps(options.get("table_layout"), sort_keys=True),
    )


def dbc_binding_changed(metadata, restore_kwargs) -> bool:
    """Compare the decoder's actual binding with the saved selection."""
    dbc_paths = metadata.get("dbc_paths")
    saved_members = restore_kwargs["project_dbc_members"]
    saved_digests = tuple(member.sha256 for member in saved_members)
    current_members = (metadata.get("dbc_binding") or {}).get("members", ())
    return bool(dbc_paths) and (
        any(member.state != "resolved" for member in saved_members)
        or list(dbc_paths) != restore_kwargs["blf_dbc_paths"]
        or tuple(metadata.get("dbc_excluded_keys") or ())
        != restore_kwargs["blf_dbc_excluded_keys"]
        or (any(digest is not None for digest in saved_digests)
            and tuple(member["sha256"] for member in current_members)
            != saved_digests)
    )


def _measured_rate(fd):
    """File-level Fs for legacy matching. Native sources have no shared rate."""
    if getattr(fd, "is_native", False):
        return None
    from ...io.file_data import LegacyAxisUnavailable

    try:
        return fd.fs
    except LegacyAxisUnavailable:
        return None


def _optional_rate(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _signal_name_set(fd) -> frozenset:
    getter = getattr(fd, "get_signal_channels", None)
    raw = getter() if callable(getter) else getattr(fd, "channels", ())
    return frozenset(
        str(name).strip() for name in (raw or ()) if str(name).strip()
    )


def _missing_source_label(ref) -> str:
    name = Path(str(getattr(ref, "path_abs", "") or "")).name
    group = str(getattr(ref, "source_group", "") or "").strip()
    if group and group != "root":
        return f"{name} ({group})"
    channels = [
        str(item).strip()
        for item in (getattr(ref, "channel_order", ()) or ())
        if str(item).strip()
    ][:3]
    if channels:
        return f"{name} [{', '.join(channels)}]"
    return name


def candidate_fact(fid, fd) -> SourceCandidateFact:
    metadata = getattr(fd, "source_metadata", None) or {}
    return SourceCandidateFact(
        key=str(fid),
        group_id=str(metadata.get("group_id") or ""),
        channels=_signal_name_set(fd),
        measured_fs=_optional_rate(_measured_rate(fd)),
    )


def is_verified(assignment: SourceAssignment) -> bool:
    return assignment.level in {LEVEL_IDENTITY, LEVEL_EVIDENCE, LEVEL_SOLE}


def resolve_group(refs, candidates: list[SourceCandidateFact], result: ProjectFileRestoreResult):
    """Record missing files separately from missing groups, in saved row order.

    Return matched references with their evidence level. An unverified pairing
    can restore layout but must never authorize replay or sampling changes.
    """
    if not candidates:
        for ref in refs:
            result.missing_paths.append(ref.path_abs)
            result.missing_old_fids.append(ref.fid)
        return []
    facts = [
        SourceRefFact(
            key=str(ref.fid),
            group_id=str(getattr(ref, "source_group", "") or ""),
            loader_channels=loader_channel_names(
                getattr(ref, "channel_order", ()),
                getattr(ref, "channel_edits", ()),
            ),
            fs=_optional_rate(getattr(ref, "fs", None)),
            time_source=str(getattr(ref, "time_source", "") or ""),
        )
        for ref in refs
    ]
    pairs = []
    for ref, assignment in zip(refs, match_project_sources(facts, candidates), strict=True):
        if assignment.candidate_key is None:
            result.missing_old_fids.append(ref.fid)
            result.missing_sources.append(_missing_source_label(ref))
            continue
        result.fid_map[ref.fid] = assignment.candidate_key
        pairs.append((ref, assignment))
    return pairs
