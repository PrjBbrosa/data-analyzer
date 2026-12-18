"""Plan 2026-12-18 multichannel T1: coordinator-side target ledger."""
from __future__ import annotations

import numpy as np
import pytest

from mf4_analyzer.ui import analysis_run_ledger as ledger_mod
from mf4_analyzer.ui.analysis_run_ledger import AnalysisRunLedger


def test_all_targets_are_registered_before_a_sync_cache_hit_can_close_progress():
    ledger = AnalysisRunLedger()
    run = ledger.begin([("v1", "Acc_X"), ("v2", "Acc_Y"), ("v3", "Acc_Z")])
    first = ledger.settle(run.run_id, ("v1", "Acc_X"), ledger_mod.HIT)
    assert first.accepted and not first.run_complete
    assert run.total == 3 and run.settled_count == 1


def test_each_target_settles_exactly_once_and_counts_sum_to_total():
    ledger = AnalysisRunLedger()
    keys = ["a", "b", "c", "d"]
    run = ledger.begin(keys)
    assert ledger.settle(run.run_id, "a", ledger_mod.HIT).accepted
    assert not ledger.settle(run.run_id, "a", ledger_mod.FAILED).accepted
    assert run.outcome("a") == ledger_mod.HIT
    ledger.settle(run.run_id, "b", ledger_mod.SKIPPED, "预算不足")
    ledger.settle(run.run_id, "c", ledger_mod.FAILED, "短")
    last = ledger.settle(run.run_id, "d", ledger_mod.COMPUTED)
    assert last.run_complete and last.owns_progress
    counts = run.counts()
    assert sum(counts.values()) == run.total
    assert run.reason("b") == "预算不足"
    assert ledger.latest is None


def test_phases_only_move_forward_and_stop_at_terminal():
    ledger = AnalysisRunLedger()
    run = ledger.begin(["x"])
    assert run.phase("x") == ledger_mod.WAITING
    assert run.advance("x", ledger_mod.PREPARING)
    assert not run.advance("x", ledger_mod.WAITING)
    assert run.advance("x", ledger_mod.COMPUTING)
    ledger.settle(run.run_id, "x", ledger_mod.COMPUTED)
    assert not run.advance("x", ledger_mod.COMPUTING)
    assert run.phase("x") == ledger_mod.COMPUTED


def test_old_run_finishing_late_does_not_close_the_new_runs_progress():
    ledger = AnalysisRunLedger()
    old = ledger.begin(["p1"])
    new = ledger.begin(["p1", "p2"])
    late = ledger.settle(old.run_id, "p1", ledger_mod.COMPUTED)
    assert late.run_complete and not late.owns_progress
    assert ledger.latest is new
    ledger.settle(new.run_id, "p1", ledger_mod.CANCELLED)
    done = ledger.settle(new.run_id, "p2", ledger_mod.COMPUTED)
    assert done.run_complete and done.owns_progress


def test_cancel_settles_only_pending_targets_of_that_run():
    ledger = AnalysisRunLedger()
    run = ledger.begin(["a", "b", "c"])
    ledger.settle(run.run_id, "a", ledger_mod.COMPUTED)
    result = ledger.settle_remaining(run.run_id, ledger_mod.CANCELLED, "用户取消")
    assert result.run_complete
    assert [run.outcome(k) for k in run.targets] == [
        ledger_mod.COMPUTED, ledger_mod.CANCELLED, ledger_mod.CANCELLED,
    ]
    assert not ledger.settle(run.run_id, "b", ledger_mod.COMPUTED).accepted


def test_request_snapshot_is_frozen_and_identity_must_be_stable():
    ledger = AnalysisRunLedger()
    params = {"nfft": 1024}
    run = ledger.begin(["a"], request=params)
    params["nfft"] = 4096
    assert run.request["nfft"] == 1024
    with pytest.raises(TypeError):
        run.request["nfft"] = 1
    with pytest.raises(TypeError):
        ledger.begin([np.arange(3)])
    with pytest.raises(ValueError, match="duplicate"):
        ledger.begin([("src", "Acc_X"), ("src", "Acc_X")])
    with pytest.raises(ValueError):
        ledger.begin([])


def test_ledger_module_stays_qt_free():
    import inspect

    source = inspect.getsource(ledger_mod)
    assert "PyQt5" not in source
