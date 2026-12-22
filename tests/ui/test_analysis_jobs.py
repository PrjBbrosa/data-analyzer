"""Unit contracts for the Qt-free analysis-job orchestration service."""
from __future__ import annotations

import inspect
import threading

import pytest

from mf4_analyzer.ui.analysis_jobs import AnalysisJobService


@pytest.fixture
def service():
    instance = AnalysisJobService()
    yield instance
    instance.shutdown()
    instance.deleteLater()


def test_service_runs_jobs_fifo_one_active_per_section(qtbot, service):
    started = []
    finished = []
    first_started = threading.Event()
    release_first = threading.Event()

    def first(_worker):
        started.append("first")
        first_started.set()
        assert release_first.wait(2)
        return "first-result"

    def second(_worker):
        started.append("second")
        return "second-result"

    service.finished.connect(
        lambda section, ctx, result: finished.append((section, ctx, result))
    )
    service.submit("fft_time", first, "first-context")
    service.submit("fft_time", second, "second-context")

    qtbot.waitUntil(first_started.is_set, timeout=1000)
    assert started == ["first"]
    assert service.is_running("fft_time")

    release_first.set()
    qtbot.waitUntil(lambda: len(finished) == 2, timeout=2000)

    assert started == ["first", "second"]
    assert finished == [
        ("fft_time", "first-context", "first-result"),
        ("fft_time", "second-context", "second-result"),
    ]
    qtbot.waitUntil(lambda: not service.is_running("fft_time"), timeout=1000)


def test_service_parallel_sections_do_not_block_each_other(qtbot, service):
    fft_started = threading.Event()
    order_started = threading.Event()
    release = threading.Event()

    def fft_job(_worker):
        fft_started.set()
        assert release.wait(2)
        return "fft"

    def order_job(_worker):
        order_started.set()
        assert release.wait(2)
        return "order"

    finished = []
    service.finished.connect(
        lambda section, _ctx, result: finished.append((section, result))
    )
    service.submit("fft_time", fft_job, object())
    service.submit("order", order_job, object())

    qtbot.waitUntil(fft_started.is_set, timeout=1000)
    qtbot.waitUntil(order_started.is_set, timeout=1000)
    assert service.is_running("fft_time")
    assert service.is_running("order")

    release.set()
    qtbot.waitUntil(lambda: len(finished) == 2, timeout=2000)
    assert set(finished) == {("fft_time", "fft"), ("order", "order")}


def test_service_progress_counts_match_total_and_completed(qtbot, service):
    progress = []
    service.progress.connect(
        lambda section, done, total: progress.append((section, done, total))
    )

    def half_done(worker):
        worker.progress.emit(1, 2)
        return "done"

    service.submit("fft_time", half_done, "first")
    service.submit("fft_time", half_done, "second")

    qtbot.waitUntil(
        lambda: bool(progress) and progress[-1] == ("fft_time", 1000, 1000),
        timeout=2000,
    )

    assert progress == [
        ("fft_time", 250, 1000),
        ("fft_time", 500, 1000),
        ("fft_time", 750, 1000),
        ("fft_time", 1000, 1000),
    ]


def test_submit_batch_counts_skipped_items_without_starting_a_worker(qtbot, service):
    """A pane rejected during synchronous input preparation still consumes
    its original batch progress slot, but never creates a worker.

    This is the multi-pane contract formerly implemented by the two mixin
    queue pumps: skip reasons are collected by the UI adapter, while service
    owns the authoritative completed/total accounting.
    """
    started = []
    progress = []

    def runnable(_worker):
        started.append("runnable")
        return "result"

    service.progress.connect(
        lambda section, done, total: progress.append((section, done, total))
    )
    service.submit_batch(
        "fft_time",
        [
            (None, {"skip": "missing source"}),
            (runnable, {"pane_idx": 1}),
        ],
    )

    qtbot.waitUntil(
        lambda: bool(progress) and progress[-1] == ("fft_time", 1000, 1000),
        timeout=2000,
    )

    assert started == ["runnable"]
    assert progress[-1] == ("fft_time", 1000, 1000)
    assert service.progress_counts("fft_time") == (2, 2)


def test_cancel_clears_section_queue_and_suppresses_finished(qtbot, service):
    first_started = threading.Event()
    second_started = threading.Event()
    observed_cancel = threading.Event()
    finished = []

    def cancellable(worker):
        first_started.set()
        while not worker.cancelled():
            threading.Event().wait(0.005)
        observed_cancel.set()
        return "cancelled-result"

    def queued(_worker):
        second_started.set()
        return "queued-result"

    service.finished.connect(lambda *_args: finished.append(_args))
    service.submit("fft_time", cancellable, "active")
    service.submit("fft_time", queued, "queued")

    qtbot.waitUntil(first_started.is_set, timeout=1000)
    service.cancel("fft_time")
    qtbot.waitUntil(observed_cancel.is_set, timeout=1000)
    qtbot.waitUntil(lambda: not service.is_running("fft_time"), timeout=1000)
    qtbot.wait(30)

    assert not second_started.is_set()
    assert finished == []


def test_superseding_request_cancels_active_worker(qtbot, service):
    first_started = threading.Event()
    first_cancelled = threading.Event()
    second_started = threading.Event()
    finished = []

    def old_job(worker):
        first_started.set()
        while not worker.cancelled():
            threading.Event().wait(0.005)
        first_cancelled.set()
        return "old-result"

    def replacement(_worker):
        second_started.set()
        return "new-result"

    service.finished.connect(
        lambda section, ctx, result: finished.append((section, ctx, result))
    )
    service.submit("order", old_job, "old")
    qtbot.waitUntil(first_started.is_set, timeout=1000)
    service.submit("order", replacement, "new", replace=True)

    qtbot.waitUntil(first_cancelled.is_set, timeout=1000)
    qtbot.waitUntil(second_started.is_set, timeout=2000)
    qtbot.waitUntil(lambda: len(finished) == 1, timeout=2000)

    assert finished == [("order", "new", "new-result")]


class _FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot, _kind=None):
        self.slots.append(slot)


class _FakeWorker:
    instances = []

    def __init__(self, job):
        self.job = job
        self.progress = _FakeSignal()
        self.finished = _FakeSignal()
        self.failed = _FakeSignal()
        self.skipped = _FakeSignal()
        self.cancelled = False
        self.__class__.instances.append(self)

    def cancel(self):
        self.cancelled = True

    def run(self):
        pass

    def deleteLater(self):
        pass


class _FakeThread:
    instances = []

    def __init__(self, *_args, **_kwargs):
        self.started = _FakeSignal()
        self.finished = _FakeSignal()
        self.running = False
        self.quit_called = False
        self.terminate_called = False
        self.wait_calls = []
        self.__class__.instances.append(self)

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def quit(self):
        self.quit_called = True

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        return len(self.wait_calls) > 1

    def terminate(self):
        self.terminate_called = True
        self.running = False

    def deleteLater(self):
        pass


def test_section_stays_active_until_thread_finished_cleanup(monkeypatch):
    """A stopped QThread still owns the section until the service cleanup slot.

    Qt can report ``isRunning() == False`` before the queued
    ``thread.finished`` receiver runs on the service's thread.  A UI caller
    must remain busy through that window so a second request joins the current
    FIFO batch instead of being treated as a fresh batch.
    """
    import mf4_analyzer.ui.analysis_jobs as jobs_mod

    _FakeWorker.instances = []
    _FakeThread.instances = []
    monkeypatch.setattr(jobs_mod, "AnalysisComputeWorker", _FakeWorker)
    monkeypatch.setattr(jobs_mod, "QThread", _FakeThread)

    service = jobs_mod.AnalysisJobService()
    service.submit("fft_time", lambda _worker: "first", "first")
    thread = _FakeThread.instances[-1]
    thread.running = False  # thread finished physically; service slot not run

    assert service.is_running("fft_time")

    service.submit("fft_time", lambda _worker: "second", "second")

    state = service._sections["fft_time"]
    assert _FakeThread.instances == [thread]
    assert len(state.queue) == 1
    assert service.progress_counts("fft_time") == (0, 2)


def test_shutdown_joins_threads_with_terminate_fallback(monkeypatch):
    import mf4_analyzer.ui.analysis_jobs as jobs_mod

    _FakeWorker.instances = []
    _FakeThread.instances = []
    monkeypatch.setattr(jobs_mod, "AnalysisComputeWorker", _FakeWorker)
    monkeypatch.setattr(jobs_mod, "QThread", _FakeThread)

    service = jobs_mod.AnalysisJobService()
    service.submit("fft_time", lambda _worker: None, object())
    service.shutdown()

    worker = _FakeWorker.instances[-1]
    thread = _FakeThread.instances[-1]
    assert worker.cancelled
    assert thread.quit_called
    assert thread.wait_calls == [2000, 500]
    assert thread.terminate_called


def test_service_module_has_no_qtwidgets_import():
    import mf4_analyzer.ui.analysis_jobs as jobs_mod

    source = inspect.getsource(jobs_mod)
    assert "QtWidgets" not in source


def test_failed_job_emits_failed_not_finished(qtbot, service):
    finished = []
    failed = []
    service.finished.connect(lambda *_args: finished.append(_args))
    service.failed.connect(lambda *_args: failed.append(_args))

    def boom(_worker):
        raise RuntimeError("expected failure")

    service.submit("order", boom, "failure-context")
    qtbot.waitUntil(lambda: len(failed) == 1, timeout=1000)

    assert finished == []
    assert failed == [("order", "failure-context", "expected failure")]


_PARALLEL_SENDER_CHILD = r"""
import faulthandler, threading, time
faulthandler.enable()
from PyQt5.QtCore import QCoreApplication, QEvent, QObject
from PyQt5.QtWidgets import QApplication
app = QApplication([])
from mf4_analyzer.ui.analysis_jobs import AnalysisJobService

def pump(until, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not until():
        if time.monotonic() > deadline:
            raise SystemExit("timed out waiting for jobs")
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        time.sleep(0.002)

for round_no in range(8):
    service = AnalysisJobService()
    release = threading.Event()
    started = {"fft_time": threading.Event(), "order": threading.Event()}
    finished = []
    service.finished.connect(lambda section, _ctx, result: finished.append(section))

    def job_for(section):
        def job(_worker):
            started[section].set()
            release.wait(2)
            return section
        return job

    service.submit("fft_time", job_for("fft_time"), object())
    service.submit("order", job_for("order"), object())
    pump(lambda: all(e.is_set() for e in started.values()))
    release.set()
    pump(lambda: len(finished) == 2 and not service.is_busy("fft_time") and not service.is_busy("order"))
    service.shutdown()
    service.deleteLater()
    for _ in range(20):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    # Top level, outside any slot: PyQt's global last sender must be empty.
    leftover = QObject().sender()
    if leftover is not None:
        raise SystemExit(f"round {round_no}: stale global sender {type(leftover).__name__}")
print("parallel-sender-ok")
"""


def test_parallel_sections_leave_no_global_sender_in_bounded_child():
    """Two sections finishing in parallel must not leave a dangling sender.

    Runs in a fresh process: the failure mode is a segfault on the next
    ``sender()`` call, which would otherwise take down the whole session.
    Several rounds because the thread interleaving is not deterministic.
    """
    import os
    import subprocess
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(repo), env.get("PYTHONPATH")) if p)
    result = subprocess.run(
        [sys.executable, "-c", _PARALLEL_SENDER_CHILD],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "parallel-sender-ok" in result.stdout, out


def test_deferred_analysis_admission_follows_cancelled_generation(qtbot, service):
    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped, DeferredAnalysisJob

    entered = threading.Event()
    tick = threading.Event()
    prepared = []
    released = []
    results = []
    skipped = []

    def wait_until_cancelled(worker):
        entered.set()
        while not worker.cancelled():
            tick.wait(.005)
        return "stale"

    def prepare_live():
        prepared.append("live")
        return lambda worker: "live", lambda: released.append("live")

    def prepare_denied():
        assert released == ["cancelled"]
        raise AnalysisJobSkipped("memory")

    def prepare_cancelled():
        prepared.append("cancelled")
        return wait_until_cancelled, lambda: released.append("cancelled")

    def record_finished(_section, _ctx, result):
        results.append(result)

    def record_skipped(_section, ctx, reason):
        skipped.append((ctx, reason))

    service.finished.connect(record_finished)
    service.skipped.connect(record_skipped)
    service.submit_batch("fft_time", [
        (DeferredAnalysisJob(prepare_cancelled), "cancelled"),
        (DeferredAnalysisJob(prepare_live), "discarded"),
    ])
    qtbot.waitUntil(entered.is_set)
    service.submit_batch("fft_time", [
        (DeferredAnalysisJob(prepare_denied), "denied"),
        (DeferredAnalysisJob(prepare_live), "accepted"),
    ], replace=True)
    qtbot.waitUntil(lambda: not service.is_busy("fft_time"))

    assert prepared == ["cancelled", "live"]
    assert released == ["cancelled", "live"]
    assert results == ["live"]
    assert skipped == [("denied", "memory")]
    assert service.progress_counts("fft_time") == (2, 2)


def test_background_skip_uses_current_generation_and_completes_last_item(qtbot, service):
    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped, DeferredAnalysisJob

    entered = threading.Event()
    tick = threading.Event()
    skipped = []
    released = []

    def skip_in_worker(worker):
        entered.set()
        while not worker.cancelled():
            tick.wait(.01)
        raise AnalysisJobSkipped("ignored")

    def skip_replacement(_worker):
        raise AnalysisJobSkipped("budget")

    def capture_skip(_section, ctx, message):
        skipped.append((ctx, message))

    service.skipped.connect(capture_skip)
    service.submit("fft_time", DeferredAnalysisJob(
        lambda: (skip_in_worker, lambda: released.append("cancelled")),
    ), "cancelled")
    qtbot.waitUntil(entered.is_set)
    service.submit("fft_time", skip_replacement, "replacement", replace=True)
    qtbot.waitUntil(lambda: not service.is_busy("fft_time"))
    assert skipped == [("replacement", "budget")]
    assert released == ["cancelled"]
    assert service.progress_counts("fft_time") == (1, 1)


# ---------------------------------------------------------------------------
# Plan 2026-12-18 multichannel T1: run (batch) identity, targeted cancel and
# exactly-once settlement.  Completion order is driven by threading.Event
# gates and observed through signals -- never by sleeping.
# ---------------------------------------------------------------------------


class _Recorder:
    """Collect service signals keyed by the opaque ctx."""

    def __init__(self, service):
        self.settled = []
        self.finished = []
        self.failed = []
        self.skipped = []
        self.idle = []
        service.settled.connect(self.on_settled)
        service.finished.connect(self.on_finished)
        service.failed.connect(self.on_failed)
        service.skipped.connect(self.on_skipped)
        service.idle.connect(self.on_idle)

    def on_settled(self, section, ctx, outcome):
        self.settled.append((section, ctx, outcome))

    def on_finished(self, _section, ctx, result):
        self.finished.append((ctx, result))

    def on_failed(self, _section, ctx, error):
        self.failed.append((ctx, error))

    def on_skipped(self, _section, ctx, reason):
        self.skipped.append((ctx, reason))

    def on_idle(self, section):
        self.idle.append(section)

    def outcomes(self):
        return [(ctx, outcome) for _section, ctx, outcome in self.settled]


def _gated(started: threading.Event, release: threading.Event, value):
    def job(_worker):
        started.set()
        assert release.wait(2)
        return value
    return job


def _returning(value):
    def job(_worker):
        return value
    return job


def test_batches_get_distinct_ids_and_every_item_settles_once(qtbot, service):
    rec = _Recorder(service)
    started, release = threading.Event(), threading.Event()
    batch_a = service.submit_batch("fft_time", [
        (_gated(started, release, "a1"), "a1"), (_returning("a2"), "a2"),
    ])
    batch_b = service.submit_batch("fft_time", [
        (_returning("b1"), "b1"), (_returning("b2"), "b2"),
    ])
    assert isinstance(batch_a, int) and isinstance(batch_b, int)
    assert batch_a != batch_b
    qtbot.waitUntil(started.is_set, timeout=1000)
    assert service.outstanding("fft_time", batch_a) == 2
    assert service.outstanding("fft_time", batch_b) == 2

    release.set()
    qtbot.waitUntil(lambda: rec.idle == ["fft_time"], timeout=3000)
    assert rec.outcomes() == [
        ("a1", "finished"), ("a2", "finished"), ("b1", "finished"), ("b2", "finished"),
    ]
    assert service.outstanding("fft_time", batch_a) == 0
    assert service.outstanding("fft_time", batch_b) == 0
    assert service.progress_counts("fft_time") == (4, 4)


def test_batch_releases_prepared_arrays_before_last_item_finishes(qtbot, service):
    import gc
    from weakref import ref

    import numpy as np
    from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob

    started, release = threading.Event(), threading.Event()
    arrays = []

    def prepare():
        samples = np.ones(4096)
        arrays.append(ref(samples))

        def compute(worker):
            return samples.sum()

        return compute, None

    batch = service.submit_batch("order", [
        (DeferredAnalysisJob(prepare), "first"),
        (_gated(started, release, "second"), "second"),
    ])
    try:
        qtbot.waitUntil(started.is_set, timeout=1000)
        assert service.outstanding("order", batch) == 1
        gc.collect()
        assert arrays[0]() is None
    finally:
        release.set()
        qtbot.waitUntil(lambda: not service.is_busy("order"), timeout=2000)


def test_cancel_batch_drops_only_that_runs_queued_items(qtbot, service):
    from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob

    rec = _Recorder(service)
    started, release = threading.Event(), threading.Event()
    prepared = []

    def never_prepared():
        prepared.append("b")
        return _returning("b"), None

    batch_a = service.submit_batch("order", [
        (_gated(started, release, "a1"), "a1"), (_returning("a2"), "a2"),
    ])
    batch_b = service.submit_batch("order", [
        (DeferredAnalysisJob(never_prepared), "b1"), (_returning("b2"), "b2"),
    ])
    qtbot.waitUntil(started.is_set, timeout=1000)

    assert service.cancel_batch("order", batch_b) == 2
    # Business settlement is immediate; nothing of batch B ever prepares.
    assert rec.outcomes() == [("b1", "cancelled"), ("b2", "cancelled")]
    assert service.cancel_batch("order", batch_b) == 0

    release.set()
    qtbot.waitUntil(lambda: rec.idle == ["order"], timeout=3000)
    assert prepared == []
    assert [ctx for ctx, _ in rec.finished] == ["a1", "a2"]
    assert sorted(rec.outcomes()) == sorted([
        ("b1", "cancelled"), ("b2", "cancelled"), ("a1", "finished"), ("a2", "finished"),
    ])
    assert service.outstanding("order", batch_a) == 0
    assert service.progress_counts("order") == (4, 4)


def test_cancelling_the_active_run_settles_now_and_releases_after_thread(qtbot, service):
    from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob

    rec = _Recorder(service)
    entered, observed, gate = threading.Event(), threading.Event(), threading.Event()
    released = []
    tick = threading.Event()

    def stubborn(worker):
        entered.set()
        while not worker.cancelled():
            tick.wait(0.005)
        observed.set()
        assert gate.wait(2)
        return "stale"

    def prepare():
        return stubborn, lambda: released.append("a1")

    batch_a = service.submit_batch("frf", [
        (DeferredAnalysisJob(prepare), "a1"), (_returning("a2"), "a2"),
    ])
    service.submit_batch("frf", [(_returning("b1"), "b1")])
    qtbot.waitUntil(entered.is_set, timeout=1000)

    assert service.cancel_batch("frf", batch_a) == 2
    assert rec.outcomes() == [("a1", "cancelled"), ("a2", "cancelled")]
    assert service.outstanding("frf", batch_a) == 0
    qtbot.waitUntil(observed.is_set, timeout=1000)
    # Business items are over; the worker thread and its reservation are not.
    assert service.is_running("frf")
    assert released == []

    gate.set()
    qtbot.waitUntil(lambda: rec.idle == ["frf"], timeout=3000)
    assert released == ["a1"]
    assert rec.finished == [("b1", "b1")]
    assert ("a1", "finished") not in rec.outcomes()
    assert rec.outcomes().count(("a1", "cancelled")) == 1
    assert service.progress_counts("frf") == (3, 3)


def test_cancel_where_targets_one_closed_pane_while_queued(qtbot, service):
    from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob

    rec = _Recorder(service)
    started, release = threading.Event(), threading.Event()
    prepared = []

    def prepare_closed():
        prepared.append("closed")
        return _returning("closed"), None

    service.submit_batch("fft_time", [
        (_gated(started, release, "keep"), {"pane": 1}),
        (DeferredAnalysisJob(prepare_closed), {"pane": 2}),
        (_returning("other"), {"pane": 3}),
    ])
    qtbot.waitUntil(started.is_set, timeout=1000)

    def closed_pane(ctx):
        return ctx["pane"] == 2

    assert service.cancel_where("fft_time", closed_pane) == 1
    release.set()
    qtbot.waitUntil(lambda: rec.idle == ["fft_time"], timeout=3000)
    assert prepared == []
    assert [ctx["pane"] for ctx, _ in rec.finished] == [1, 3]
    assert [(ctx["pane"], outcome) for ctx, outcome in rec.outcomes()] == [
        (2, "cancelled"), (1, "finished"), (3, "finished"),
    ]


def test_section_cancel_still_settles_suppressed_items(qtbot, service):
    rec = _Recorder(service)
    entered = threading.Event()
    tick = threading.Event()

    def cancellable(worker):
        entered.set()
        while not worker.cancelled():
            tick.wait(0.005)
        return "late"

    batch = service.submit_batch("order", [
        (cancellable, "active"), (_returning("queued"), "queued"),
    ])
    qtbot.waitUntil(entered.is_set, timeout=1000)
    service.cancel("order")
    assert rec.outcomes() == [("active", "cancelled"), ("queued", "cancelled")]
    qtbot.waitUntil(lambda: rec.idle == ["order"], timeout=3000)
    assert rec.finished == []
    assert len(rec.settled) == 2
    assert service.outstanding("order", batch) == 0


def test_cache_hits_and_preflight_skips_settle_without_a_worker(qtbot, service):
    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped, DeferredAnalysisJob

    rec = _Recorder(service)

    def denied():
        raise AnalysisJobSkipped("budget")

    batch = service.submit_batch("fft_time", [
        (None, "hit-1"), (DeferredAnalysisJob(denied), "denied"), (None, "hit-2"),
    ])
    # Entirely synchronous: no thread was created, so idle has already fired.
    assert rec.outcomes() == [("hit-1", "empty"), ("denied", "skipped"), ("hit-2", "empty")]
    assert rec.skipped == [("denied", "budget")]
    assert rec.idle == ["fft_time"]
    assert not service.is_busy("fft_time")
    assert service.outstanding("fft_time", batch) == 0
    assert service.progress_counts("fft_time") == (3, 3)


def test_prepare_programming_error_fails_one_item_and_queue_continues(qtbot, service, caplog):
    from mf4_analyzer.ui.analysis_jobs import DeferredAnalysisJob

    rec = _Recorder(service)

    def broken():
        raise RuntimeError("builder bug")

    service.submit_batch("frf", [
        (DeferredAnalysisJob(broken), "broken"), (_returning("next"), "next"),
    ])
    qtbot.waitUntil(lambda: rec.idle == ["frf"], timeout=3000)
    assert rec.failed == [("broken", "builder bug")]
    assert rec.finished == [("next", "next")]
    assert rec.outcomes() == [("broken", "failed"), ("next", "finished")]
    assert "builder bug" in caplog.text


def test_submit_after_thread_release_starts_a_fresh_batch(qtbot, service):
    rec = _Recorder(service)
    first = service.submit_batch("order", [(_returning("first"), "first")])
    qtbot.waitUntil(lambda: rec.idle == ["order"], timeout=3000)
    assert not service.is_running("order")

    second = service.submit_batch("order", [(_returning("second"), "second")])
    assert service.progress_counts("order") == (0, 1)
    assert service.cancel_batch("order", first) == 0
    qtbot.waitUntil(lambda: rec.idle == ["order", "order"], timeout=3000)
    assert rec.outcomes() == [("first", "finished"), ("second", "finished")]
    assert service.outstanding("order", second) == 0


def test_shutdown_releases_reservation_even_if_thread_will_not_stop(monkeypatch):
    import mf4_analyzer.ui.analysis_jobs as jobs_mod

    class _StuckThread(_FakeThread):
        def wait(self, timeout=None):
            self.wait_calls.append(timeout)
            return False

        def terminate(self):
            self.terminate_called = True  # still running

    _FakeWorker.instances = []
    _StuckThread.instances = []
    monkeypatch.setattr(jobs_mod, "AnalysisComputeWorker", _FakeWorker)
    monkeypatch.setattr(jobs_mod, "QThread", _StuckThread)

    released = []
    settled = []
    service = jobs_mod.AnalysisJobService()
    service.settled.connect(lambda *args: settled.append(args))
    service.submit("fft_time", jobs_mod.DeferredAnalysisJob(
        lambda: ((lambda _worker: None), lambda: released.append("held")),
    ), "active")
    service.submit("fft_time", lambda _worker: None, "queued")
    service.shutdown()

    assert released == ["held"]
    # Owners are being torn down: settlement is recorded, not broadcast.
    assert settled == []
    assert service.outstanding("fft_time") == 0


def test_worker_is_destroyed_on_the_service_thread(qtbot, service, monkeypatch):
    """A worker destroyed on its own thread can freeze the whole window.

    ``~QObject`` holds Qt's signal lock there and waits for the GIL. The main
    thread may hold the GIL while painting a result and wait for that lock.
    """
    from PyQt5 import sip
    from PyQt5.QtCore import Qt

    import mf4_analyzer.ui.analysis_jobs as jobs_mod

    workers, destroyed, ran_on = [], [], []

    class _Worker(jobs_mod.AnalysisComputeWorker):
        def __init__(self, job):
            super().__init__(job)
            workers.append(self)
            self.destroyed.connect(
                lambda *_: destroyed.append(threading.get_ident()), Qt.DirectConnection,
            )

    monkeypatch.setattr(jobs_mod, "AnalysisComputeWorker", _Worker)
    service.finished.connect(lambda _section, _ctx, result: ran_on.append(result))
    for section in ("order", "frf"):
        service.submit(section, lambda _worker: threading.get_ident(), None)
    qtbot.waitUntil(
        lambda: len(workers) == 2 and all(map(sip.isdeleted, workers)), timeout=5000,
    )
    main = threading.get_ident()
    assert len(ran_on) == 2 and main not in ran_on
    assert destroyed == [main, main]
