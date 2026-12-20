"""Replay DBC selection with prepared scan facts and no dialog or reader."""
from pathlib import Path
from threading import Event

import pytest

from mf4_analyzer.blf_dbc_candidates import dbc_candidate_identity
from mf4_analyzer.blf_dbc_choice import DbcChoice, candidate_state
from mf4_analyzer.blf_dbc_discovery import discover_dbc_sets
from mf4_analyzer.io.blf_format import BlfDbcProbe
from mf4_analyzer.ui.main_window.dbc_selection import import_dbc_choice_steps, scan_can_log_steps
from mf4_analyzer.ui.project_io import DbcMemberResolution


@pytest.fixture
def discovered_pair(tmp_path):
    log = tmp_path / "a" / "b" / "c" / "d" / "test.blf"
    log.parent.mkdir(parents=True)
    paths = (tmp_path / "z.dbc", tmp_path / "a.dbc")
    for member in paths:
        member.touch()
    supplied = tuple(str(path.resolve()) for path in paths)
    snapshot = discover_dbc_sets(log, (), supplied=supplied, cancel_check=lambda: False)
    return log, supplied, snapshot


def test_conflict_reuses_scan_then_probes_only_with_explicit_exclusions(discovered_pair):
    log, paths, snapshot = discovered_pair
    identity = dbc_candidate_identity(paths)
    failure = dict(code="dbc_conflict", dbc_input_error="conflict",
                   keys_complete=True, conflict_keys=[0x123, 0x111, 0x123])
    choices, probes, selected = [], {}, {}
    summary = object()

    def choose(path, scan, candidates, **kwargs):
        assert path == log and scan is summary
        (blocked,) = candidates
        choices.append(candidate_state(blocked))
        return DbcChoice("open", paths, skip_conflicts=True, remember=False, name="Bus", rule=True)

    steps = import_dbc_choice_steps(
        log, summary, paths, discovery=snapshot, choose=choose, confirm_exclusions=pytest.fail,
        is_valid=lambda: True, cancel=pytest.fail, scan_probes={identity: failure},
        choice_out=selected, probes_out=probes,
    )
    call = next(steps)
    assert choices == ["conflict"] and not selected and not probes
    assert call.method == "probe_can_summary" and call.path == str(log)
    assert call.kwargs == dict(summary=summary, dbc_paths=list(paths), excluded_keys=[0x111, 0x123])
    probe = BlfDbcProbe(paths, 5, 3, 3, 1, 5, 3, 3, ("Speed",), "sample", True)
    with pytest.raises(StopIteration) as done:
        steps.send(probe)
    assert done.value.value == list(paths)
    assert choices == ["conflict"] and probes[identity] is probe
    assert selected == dict(remember=False, name="Bus", rule=None,
                            excluded_keys=(0x111, 0x123), candidate_identity=identity)


@pytest.mark.parametrize("mode", ["cancel", "cancel_project", "skip_project", "stale"])
def test_no_decision_after_cancellation_or_stale_dialog(discovered_pair, mode):
    log, paths, snapshot = discovered_pair
    identity = dbc_candidate_identity(paths)
    failure = dict(code="dbc_conflict", dbc_input_error="conflict",
                   keys_complete=True, conflict_keys=[0x123])
    calls, selected, cancelled = [], {}, Event()
    project = (tuple(DbcMemberResolution(Path(p), (Path(p),)) for p in paths)
               if mode.endswith("_project") else None)

    def choose(path, scan, candidates, **kwargs):
        calls.append((candidate_state(candidates[0]), kwargs["restoring"]))
        if mode == "stale":
            return DbcChoice("open", paths, skip_conflicts=True)
        if mode == "skip_project":
            return DbcChoice("skip_source", ())
        return None

    steps = import_dbc_choice_steps(
        log, object(), paths, discovery=snapshot, choose=choose, confirm_exclusions=pytest.fail,
        is_valid=lambda: mode != "stale" or not calls, cancel=cancelled.set,
        project_members=project, scan_probes={identity: failure},
        choice_out=selected,
    )
    with pytest.raises(StopIteration) as done:
        next(steps)
    assert done.value.value is None and not selected
    assert calls == [("conflict", project is not None)]
    assert cancelled.is_set() == (mode == "cancel_project")


def test_incomplete_conflict_list_cannot_force_skip_or_decode(discovered_pair):
    log, paths, snapshot = discovered_pair
    identity = dbc_candidate_identity(paths)
    failure = dict(code="dbc_conflict", dbc_input_error="conflict",
                   keys_complete=False, conflict_keys=[0x123])
    answers = iter((DbcChoice("open", paths, skip_conflicts=True), None))
    calls, selected = [], {}

    def choose(path, scan, candidates, **kwargs):
        calls.append((candidate_state(candidates[0]), candidates[0]["excluded_keys"]))
        return next(answers)

    steps = import_dbc_choice_steps(
        log, object(), paths, discovery=snapshot, choose=choose, confirm_exclusions=pytest.fail,
        is_valid=lambda: True, cancel=pytest.fail, scan_probes={identity: failure},
        choice_out=selected,
    )
    with pytest.raises(StopIteration) as done:
        next(steps)
    assert done.value.value is None and not selected
    assert calls == [("conflict", ()), ("conflict", ())]


def test_child_failure_is_retryable_only_for_a_dbc_error(discovered_pair):
    from mf4_analyzer.io.import_process import ImportProcessError

    log, paths, snapshot = discovered_pair
    selected, calls = {}, []

    def choose(path, scan, candidates, **kwargs):
        calls.append(candidate_state(candidates[0]))
        return DbcChoice("probe", paths)

    steps = import_dbc_choice_steps(
        log, object(), paths, discovery=snapshot, choose=choose, confirm_exclusions=pytest.fail,
        is_valid=lambda: True, cancel=pytest.fail, choice_out=selected,
    )
    assert next(steps).method == "probe_can_summary"
    retry = steps.throw(ImportProcessError("dbc_changed", "changed", path=paths[0]))
    assert calls == ["changed"]
    assert retry.method == "probe_can_summary" and retry.kwargs["dbc_paths"] == list(paths)
    with pytest.raises(ImportProcessError, match="source changed"):
        steps.throw(ImportProcessError("source_changed", "source changed"))
    assert not selected and calls == ["changed"]


def test_asc_scan_budget_retry_refuses_changed_log_and_does_not_leak(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mf4_analyzer.io import import_limits
    from mf4_analyzer.io.import_process import ImportProcessError

    log = tmp_path / "capture.asc"
    log.write_bytes(b"first")
    monkeypatch.setattr(import_limits, "import_memory_calibration", lambda _kind: object())
    refusal = ImportProcessError(
        "resource_limit", "memory",
        resource=SimpleNamespace(resource_kind="memory_estimate", label="CAN retained frames"),
    )
    steps = scan_can_log_steps(log, [], bind_attempt=True)
    first = next(steps)
    assert first.method == "scan_can_log" and first.recover_resource(refusal)
    log.write_bytes(b"changed log")
    with pytest.raises(ImportProcessError) as error:
        steps.throw(refusal)
    assert error.value.code == "source_changed"

    fresh = scan_can_log_steps(log, [])
    call = next(fresh)
    assert call.recover_resource is None and not call.kwargs.get("stats_only")
    summary = object()
    with pytest.raises(StopIteration) as done:
        fresh.send(summary)
    assert done.value.value == (summary, {})
