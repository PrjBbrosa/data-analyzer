"""DBC selection for interactive opens, Batch intake and project restoration.

The coordinator resumes these generators on the GUI thread. Only the supplied
dialog functions prompt. No window, task queue or decoded frame is kept here.
"""

from dataclasses import replace
from functools import partial
import logging
from pathlib import Path

from ...blf_dbc_candidates import AUTO_PROBE_LIMIT, candidate_match_facts, dbc_candidate_identity
from ...blf_dbc_choice import (
    SOURCE_COMBO, SOURCE_LIBRARY, SOURCE_NEARBY, SOURCE_NEW, SOURCE_PROJECT,
    candidate_state, coverage_of, folder_rule_refusal, rule_skip_reason,
)
from ...blf_dbc_discovery import DbcCandidateList, discover_dbc_selection, discover_dbc_sets
from ...io.can_binding import CanDecodeBinding, valid_dbc_sha256
from ...io.dbc_set import is_dbc_probe_failure


logger = logging.getLogger(__name__)
# Child error codes that mean "this DBC choice cannot be used" (multi-DBC
# plan T2): the user is offered another choice instead of a generic error.
_DBC_CHOICE_ERROR_CODES = frozenset({"dbc_input_error", "dbc_conflict", "dbc_changed"})


def discover_dbc_steps(path, supplied=None, *, library=None):
    from .import_coordinator import ImportCall

    # The supervisor sees a stable record tuple, never the live settings store.
    records = tuple(library.records) if library is not None else ()
    return (yield ImportCall(
        "discover_dbc_sets", path, phase="查找 DBC",
        local=partial(discover_dbc_sets, path, records, supplied=tuple(supplied or ())),
    ))


def discover_dbc_selection_steps(path, discovery, paths, *, refresh_missing=False):
    from .import_coordinator import ImportCall

    return (yield ImportCall(
        "discover_dbc_selection", path, phase="核对 DBC 位置",
        local=partial(discover_dbc_selection, discovery, tuple(paths),
                      refresh_missing=refresh_missing),
    ))


def scan_can_log_steps(fp, probe_sets, *, phase=None, discovery=None, bind_attempt=False):
    """Scan a CAN log, probing ``probe_sets`` in the same child.

    Returns ``(summary, probes)`` where ``probes`` maps each set's
    candidate identity to its ``BlfDbcProbe``.
    """
    from .import_coordinator import ImportCall
    from ...io.import_limits import import_memory_calibration
    from ...io.import_process import ImportProcessError, source_snapshot

    options = {} if phase is None else {"phase": phase}
    snapshot = None
    if bind_attempt:
        try:
            snapshot = tuple(source_snapshot(fp))
        except OSError:
            # The reader still reports errors on the ordinary path.
            pass

    def bind(summary):
        if snapshot is None or tuple(summary.fingerprint) != snapshot[2:]:
            return summary
        return replace(summary, source_snapshot=snapshot)

    def can_recover(error):
        resource = error.resource
        return (error.code == "resource_limit" and resource is not None
                and resource.resource_kind == "memory_estimate"
                and resource.label == "CAN retained frames")

    recover = (can_recover if snapshot is not None and Path(fp).suffix.lower() == ".asc"
               and import_memory_calibration("canoe_asc") is not None else None)
    arguments = {"probe_dbc_sets": [list(paths) for paths in probe_sets]} if probe_sets else {}
    try:
        result = yield ImportCall("scan_can_log", fp, arguments, **options, recover_resource=recover)
    except ImportProcessError as exc:
        if recover is None or not recover(exc):
            raise
        try:
            unchanged = tuple(source_snapshot(fp)) == snapshot
        except OSError:
            unchanged = False
        if not unchanged:
            raise ImportProcessError("source_changed", "CAN 日志已发生变化，请重新打开。") from exc
        result = yield ImportCall("scan_can_log", fp, dict(arguments, stats_only=True),
                                  phase="统计 CAN 帧")
    if not probe_sets:
        return bind(result), {}
    if (not isinstance(result, dict) or set(result) != {"summary", "probes"}
            or len(result["probes"]) != len(probe_sets)):
        raise TypeError("scan_can_log with probe_dbc_sets returned an unexpected result")
    return bind(result["summary"]), {
        (dbc_candidate_identity(paths) if discovery is None else discovery.set_for(paths).identity): probe
        for paths, probe in zip(probe_sets, result["probes"])
    }


def probe_dbc_steps(path, summary, dbc_paths, phase, excluded_keys=(), *, dbc_binding=None):
    """Probe one DBC set on ``summary``; a DBC choice problem comes back as data.

    Returns the ``BlfDbcProbe``, or the failure dict of
    :func:`~mf4_analyzer.io.dbc_set.dbc_probe_failure` when the child
    reports that a selected DBC cannot be read or is ambiguous for this
    log (multi-DBC plan T2). Every other failure propagates.
    """
    from ...io.dbc_set import DbcInputError
    from ...io.import_process import ImportProcessError
    from .import_coordinator import ImportCall

    args = {"summary": summary, "dbc_paths": list(dbc_paths)}
    if excluded_keys:
        args["excluded_keys"] = sorted(int(key) for key in excluded_keys)
    if dbc_binding is not None:
        args["dbc_binding"] = dbc_binding.to_payload()
    call = (ImportCall("probe_can_summary", str(path), args) if phase is None
            else ImportCall("probe_can_summary", str(path), args, phase))
    try:
        return (yield call)
    except (ImportProcessError, DbcInputError) as exc:
        # A child reports the DBC error by code; an in-process broker
        # raises the error itself.
        if getattr(exc, "code", "") not in _DBC_CHOICE_ERROR_CODES:
            raise
        from ...io.dbc_set import conflict_report

        failure = {"dbc_input_error": str(exc), "code": exc.code,
                   "path": str(getattr(exc, "path", None) or "")}
        if getattr(exc, "conflicts", None):
            failure.update(conflict_report(exc.conflicts))
        elif getattr(exc, "dbc_conflicts", None):
            failure.update(exc.dbc_conflicts)
        return failure


def read_project_dbc_digests(path, locations):
    from .import_coordinator import ImportCall

    return (yield ImportCall(
        "read_dbc_digests", str(path), {"dbc_paths": list(map(str, locations))},
        phase="核验工程 DBC",
    ))


def discovered_candidates(discovery, supplied=None, *, skip=None, excluded_keys=()):
    """Build editable cards from a request's immutable path and file facts."""
    if supplied:
        item = discovery.set_for(supplied)
        items = [item.candidate(SOURCE_PROJECT, recent_rank=1, excluded_keys=excluded_keys)]
    else:
        items = [
            item.candidate(recent_rank=len(discovery.candidates) - index)
            for index, item in enumerate(discovery.candidates) if item.identity != skip
        ]
    return DbcCandidateList(items, discovery)


def discovered_folder_rule(discovery, library):
    saved = discovery.rule
    live = None if saved is None or library is None else library.get(saved.id)
    if (live is not None and live.files == saved.files
            and any(map(discovery.matches_folder, live.folder_rules))):
        return live
    return None


def note_failed_dbc_candidate(path, dbc_paths, failure):
    """One locatable diagnostic for an automatic candidate that was dropped."""
    logger.warning("Skipped DBC candidate %s for %s (%s): %s",
                   list(dbc_paths), path, failure.get("code"), failure.get("dbc_input_error"))


def probe_dbc_candidate_steps(path, summary, candidate, scan_probes, probes_out,
                               phase, *, probe_steps):
    """Probe one candidate in place: sets ``probe`` or ``failure``."""
    candidate["probe_attempted"] = True
    excluded = candidate.get("excluded_keys") or ()
    binding = candidate.get("project_binding")
    probe = None if excluded or binding is not None else scan_probes.get(candidate["identity"])
    if probe is None:
        options = {} if binding is None else {"dbc_binding": binding}
        probe = yield from probe_steps(
            path, summary, candidate["paths"], phase, excluded, **options)
    if is_dbc_probe_failure(probe):
        # Shown on the card in the "不能直接使用" group, not dropped.
        note_failed_dbc_candidate(path, candidate["paths"], probe)
        candidate["failure"], candidate["probe"] = probe, None
        if (binding is not None and probe.get("code") in {"dbc_input_error", "dbc_changed"}
                and probe.get("path")):
            candidate["project_relocate"] = (probe["path"],)
        return
    candidate["failure"], candidate["probe"] = None, probe
    probes_out[candidate["identity"]] = probe


def conflict_keys_to_skip(candidate):
    """The keys a conflict failure names, only when the list is complete."""
    failure = candidate.get("failure") or {}
    if failure.get("code") != "dbc_conflict" or not failure.get("keys_complete"):
        return ()
    return tuple(int(key) for key in failure.get("conflict_keys") or ())


def add_nearby_combination_steps(path, summary, candidates, probes_out, *, probe_steps,
                                 new_candidate=None):
    """Offer the nearby DBCs together when each covers only part of the log (U5).

    Only when no candidate already matches completely, and at least two
    single nearby DBCs each decode something. The union is probed like
    any set; it is offered only when it covers clearly more than the best
    single one, and dropped quietly (with a log line) when it conflicts.
    """
    states = [candidate_state(item) for item in candidates]
    if "strong" in states:
        return
    singles = [item for item, state in zip(candidates, states)
               if state == "weak" and len(item["paths"]) == 1
               and SOURCE_NEARBY in item["sources"]]
    if len(singles) < 2:
        return
    union = [item["paths"][0] for item in singles]
    discovery = getattr(candidates, "discovery", None)
    # Legacy callers can supply a plain list and the original candidate factory.
    combo = (new_candidate(union, SOURCE_COMBO) if discovery is None
             else discovery.set_for(union).candidate(SOURCE_COMBO))
    if any(item["identity"] == combo["identity"] for item in candidates):
        return
    yield from probe_dbc_candidate_steps(
        path, summary, combo, {}, probes_out, "匹配 DBC", probe_steps=probe_steps)
    if combo["failure"] is not None:
        return
    best = max((coverage_of(item["probe"]) or 0.0) for item in singles)
    if (coverage_of(combo["probe"]) or 0.0) >= best + 0.1:
        candidates.insert(0, combo)


def import_dbc_choice_steps(
    path, summary, supplied=None, validated=False, *, is_valid, cancel, choose,
    confirm_exclusions, library=None, probe_steps=probe_dbc_steps,
    scan_probes=None, probes_out=None, choice_out=None, force_dialog=False,
    preselect=None, excluded_keys=(), project_members=None, discovery=None,
    require_complete_supplied_match=False,
):
    """Keep DBC dialogs on the GUI thread, yielding every decode probe.

    ``scan_probes`` holds the probes the scan child already ran (by
    candidate identity); only the automatic candidates it lacks get a
    ``probe_can_summary`` call here. Every probe run here is also put in
    ``probes_out`` (by candidate identity), so the caller has the chosen
    set's probe for the decode pre-check. ``choice_out`` receives what
    the user asked for besides the paths (``remember`` / ``name`` /
    ``rule``) and ``via_rule`` when a folder rule opened the log without
    asking (review plan 2026-12-11 T3).
    """
    probes_out = {} if probes_out is None else probes_out
    choice_out = {} if choice_out is None else choice_out
    if supplied and validated:
        return list(supplied)
    if discovery is None:
        discovery = yield from discover_dbc_steps(path, supplied, library=library)
    scan_probes = scan_probes or {}
    candidates = discovered_candidates(discovery, supplied, excluded_keys=excluded_keys)
    restoring = project_members is not None
    project_digests = tuple(member.sha256 for member in (project_members or ()))
    has_project_digests = any(digest is not None for digest in project_digests)
    complete_project_digests = bool(project_digests) and all(
        valid_dbc_sha256(digest) for digest in project_digests
    )
    unresolved = [
        member for member in (project_members or ())
        if member.state != "resolved" or (has_project_digests and member.sha256 is None)
    ]
    original = candidates[0] if restoring and supplied else None
    note = ""
    if unresolved:
        original["project_relocate"] = tuple(str(member.preferred_path) for member in unresolved)
        ambiguous = [member for member in unresolved if member.state == "ambiguous"]
        if ambiguous:
            locations = "\n".join(str(item) for member in ambiguous for item in member.paths)
            original["failure"] = {
                "code": "dbc_input_error",
                "dbc_input_error": f"工程相对位置与原位置都存在，请确认要使用的文件。\n{locations}",
            }
        note = "工程保存的 DBC 需要确认。更换组合可能改变解码结果。"
        if has_project_digests and not complete_project_digests:
            note = "工程的 DBC 内容摘要不完整或无效，请重新确认。更换组合可能改变解码结果。"
    elif original is not None and complete_project_digests:
        original["project_binding"] = CanDecodeBinding.from_paths(
            supplied, excluded_keys, sha256s=project_digests,
        )
    elif restoring and not supplied:
        note = "工程没有保存 DBC 组合。请选择此来源的解码配置。"
    probed = 0
    for candidate in candidates:
        if candidate["missing"] or candidate.get("project_relocate") or probed >= AUTO_PROBE_LIMIT:
            continue
        probed += 1
        yield from probe_dbc_candidate_steps(
            path, summary, candidate, scan_probes, probes_out, "匹配 DBC", probe_steps=probe_steps)
    if supplied:
        first = candidates[0]
        matched = first["probe"] is not None and first["probe"].is_match
        if matched and (not require_complete_supplied_match
                        or candidate_match_facts(first).auto_eligible):
            choice_out["excluded_keys"] = tuple(first["excluded_keys"])
            choice_out["candidate_identity"] = first["identity"]
            if restoring and not has_project_digests:
                choice_out["legacy_project_binding"] = True
            return list(supplied)
        if original is not None and not unresolved:
            failure = original["failure"] or {}
            location = failure.get("path")
            if failure.get("code") in {"dbc_input_error", "dbc_changed"} and location:
                original["project_relocate"] = (location,)
            note = failure.get("dbc_input_error") or "工程保存的 DBC 需要确认。"
            note += " 更换组合可能改变解码结果。"
        # The caller named this set (project, Batch): the dialog shows
        # it with its problem and offers the others unverified.
        candidates.extend(discovered_candidates(discovery, skip=first["identity"]))
    rule = None if (supplied or force_dialog or restoring) else discovered_folder_rule(discovery, library)
    if rule is not None:
        rule_identity = discovery.set_for(rule.files).identity
        candidate = next((item for item in candidates
                          if item["identity"] == rule_identity), None)
        refusal = folder_rule_refusal(candidate, rule, Path(path).parent, discovery=discovery)
        if not refusal:
            choice_out.update(via_rule=rule.id, name=rule.name, candidate_identity=rule_identity)
            return list(candidate["paths"])
        note = rule_skip_reason(refusal)
    if not force_dialog:
        yield from add_nearby_combination_steps(
            path, summary, candidates, probes_out, probe_steps=probe_steps)
    selected = None
    if preselect:
        item = discovery.set_for(preselect)
        if item is None:
            discovery, item = yield from discover_dbc_selection_steps(path, discovery, preselect)
            candidates.discovery = discovery
        selected = item.identity
    while is_valid():
        choice = choose(path, summary, candidates, note=note,
                        selected=selected, restoring=restoring)
        if not is_valid():
            return None
        if choice is None:
            if restoring:
                cancel()
            return None
        if not choice.paths:
            return None
        item = discovery.set_for(choice.paths)
        relocating = choice.action == "relocate" or choice.relocate_record_id is not None
        if item is None or relocating:
            discovery, item = yield from discover_dbc_selection_steps(
                path, discovery, choice.paths, refresh_missing=relocating,
            )
            candidates.discovery = discovery
        identity = item.identity
        candidate = next((item for item in candidates if item["identity"] == identity), None)
        action = choice.action
        if choice.relocate_record_id is not None:
            record = None if library is None else library.get(choice.relocate_record_id)
            if record is not None:
                library.relocate_resolved(record.id, item.paths)
                if candidate is None:
                    candidate = item.candidate(SOURCE_LIBRARY)
                    candidates.append(candidate)
                else:
                    candidate["missing"] = list(item.missing)
                    candidate["failure"] = candidate["probe"] = None
        if restoring and action == "relocate":
            pending = next((item["project_relocate"] for item in candidates
                            if item.get("project_relocate")), ())
            candidate = item.candidate(SOURCE_PROJECT, excluded_keys=excluded_keys)
            candidate["project_relocate"] = tuple(dict.fromkeys(
                (*pending[1:], *candidate["missing"])
            ))
            if not candidate["project_relocate"] and complete_project_digests:
                locations = candidate["paths"]
                observed = yield from read_project_dbc_digests(path, locations)
                if tuple(observed.get(item) for item in locations) == project_digests:
                    candidate["project_binding"] = CanDecodeBinding.from_paths(
                        locations, excluded_keys, sha256s=project_digests,
                    )
                else:
                    note = "重新定位的 DBC 内容与工程记录不一致，更换后可能改变解码结果。"
            candidates[:] = [item for item in candidates if item["identity"] != identity
                             and not item.get("project_relocate")]
            candidates.append(candidate)
            action = "probe"
        if candidate is None:
            candidate = item.candidate(SOURCE_NEW)
            candidates.append(candidate)
        selected = identity
        if (restoring and excluded_keys and candidate is not original
                and not candidate.get("project_binding")
                and not candidate.get("project_relocate")
                and not candidate.get("project_exclusions_confirmed")):
            keep = confirm_exclusions(excluded_keys)
            if keep is None:
                continue
            candidate["excluded_keys"] = tuple(excluded_keys) if keep else ()
            candidate["failure"] = candidate["probe"] = None
            candidate["project_exclusions_confirmed"] = True
        skip = conflict_keys_to_skip(candidate) if choice.skip_conflicts else ()
        if skip:
            # The user skips the conflicting messages: probe again
            # without them; the decode excludes the same keys.
            candidate["excluded_keys"] = tuple(sorted(set(candidate["excluded_keys"]) | set(skip)))
            if candidate.get("project_binding") is not None:
                candidate["project_binding"] = replace(
                    candidate["project_binding"], excluded_keys=candidate["excluded_keys"],
                )
            candidate["failure"] = candidate["probe"] = None
        if not candidate["missing"] and not candidate.get("project_relocate") and (
                action == "probe"
                or (candidate["probe"] is None and candidate["failure"] is None)):
            yield from probe_dbc_candidate_steps(
                path, summary, candidate, {}, probes_out, "校验 DBC", probe_steps=probe_steps)
        if action != "open" or candidate.get("project_relocate"):
            continue
        # "incomplete": the probe stopped early and proved nothing either
        # way; like "仍然打开" on a partial match, the user's choice decides.
        facts = candidate_match_facts(candidate)
        if (facts.state in ("strong", "weak", "incomplete")
                or (facts.state == "unverified"
                    and getattr(candidate.get("probe"), "is_match", False))):
            choice_out.update(remember=choice.remember, name=choice.name,
                              rule=choice.rule if facts.auto_eligible else None,
                              excluded_keys=tuple(candidate["excluded_keys"]),
                              candidate_identity=identity)
            return list(candidate["paths"])
        # Probing showed it cannot open: the card now says why.
    return None
