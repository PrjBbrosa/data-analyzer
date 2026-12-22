"""Section-serial Qt job orchestration for analysis compute work.

This module deliberately owns only worker lifecycle and queueing.  It has no
knowledge of result caches, canvases, or widgets; callers receive opaque job
contexts back through its signals and perform those UI-facing actions there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Callable

from PyQt5.QtCore import QObject, Qt, QThread, pyqtSignal, pyqtSlot

from .analysis_worker import AnalysisComputeWorker, AnalysisJobSkipped


Job = Callable[[AnalysisComputeWorker], object]

logger = logging.getLogger(__name__)

# Terminal outcomes carried by ``AnalysisJobService.settled``.  Every
# submitted item reaches exactly one of them, including items whose
# finished/failed/skipped callback is suppressed by a cancel or a newer
# generation.
SETTLED_FINISHED = "finished"
SETTLED_FAILED = "failed"
SETTLED_SKIPPED = "skipped"
SETTLED_CANCELLED = "cancelled"
SETTLED_EMPTY = "empty"  # ``job=None`` placeholder: the caller already settled it


@dataclass(frozen=True)
class DeferredAnalysisJob:
    """Preflight on the service thread when previous work has drained."""

    prepare: Callable[[], tuple[Job, Callable[[], None] | None]]

    def __call__(self, worker):
        work, release = self.prepare()
        try:
            return work(worker)
        finally:
            if release is not None:
                release()


@dataclass(eq=False)
class _QueuedJob:
    job: Job | None
    ctx: object
    generation: int
    batch_id: int = 0
    # Business outcome recorded (``settled`` emitted at most once).
    settled: bool = False
    # Targeted cancel: suppress this item's terminal callbacks.
    cancelled: bool = False


@dataclass
class _ActiveRun:
    section: str
    ctx: object
    generation: int
    run_id: int
    worker: AnalysisComputeWorker
    thread: QThread
    release: Callable[[], None] | None = None
    relay: "_RunRelay | None" = None
    item: _QueuedJob | None = None


@dataclass
class _SectionState:
    queue: list[_QueuedJob] = field(default_factory=list)
    worker: AnalysisComputeWorker | None = None
    thread: QThread | None = None
    generation: int = 0
    next_run_id: int = 0
    active_run_id: int | None = None
    active_item: _QueuedJob | None = None
    total_jobs: int = 0
    completed_jobs: int = 0


class _RunRelay(QObject):
    """Deliver one worker run's signals on the service thread.

    A queued callback cannot safely recover its worker with ``QObject.sender``:
    the worker may already have been deleted after its thread has stopped.
    Retain the run context explicitly instead.
    """

    def __init__(self, service, run: _ActiveRun):
        super().__init__(service)
        self._service = service
        self._run = run

    @pyqtSlot(object)
    def on_worker_finished(self, result) -> None:
        self._service._on_worker_finished(self._run, result)

    @pyqtSlot(str)
    def on_worker_failed(self, error: str) -> None:
        self._service._on_worker_failed(self._run, error)

    @pyqtSlot(str)
    def on_worker_skipped(self, reason: str) -> None:
        self._service._on_worker_skipped(self._run, reason)

    @pyqtSlot(int, int)
    def on_worker_progress(self, current: int, total: int) -> None:
        self._service._on_worker_progress(self._run, current, total)

    @pyqtSlot()
    def on_thread_finished(self) -> None:
        self._service._on_thread_finished(self._run)
        self.deleteLater()


class AnalysisJobService(QObject):
    """Run analysis jobs one at a time per section and in parallel by section.

    ``submit`` normally appends to the section's current FIFO batch.  Callers
    that deliberately replace a section request use ``replace=True``; this
    cancels the active cooperative worker, drops queued work, and suppresses
    all stale callbacks before starting the replacement when the old thread
    has drained.
    """

    finished = pyqtSignal(str, object, object)
    failed = pyqtSignal(str, object, object)
    skipped = pyqtSignal(str, object, str)
    progress = pyqtSignal(str, int, int)
    # (section, ctx, outcome): exactly once per submitted item, emitted when
    # its *business* outcome is known.  A cancelled running item settles at
    # cancel time; its thread and reservation are released later.
    settled = pyqtSignal(str, object, str)
    # (section): the section has no thread and no queued work.
    idle = pyqtSignal(str)

    _PROGRESS_TOTAL = 1000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sections: dict[str, _SectionState] = {}
        self._worker_runs: dict[int, _ActiveRun] = {}
        self._thread_runs: dict[int, _ActiveRun] = {}
        self._shutting_down = False
        self._next_batch_id = 0
        # batch_id -> (section, items); pruned once every item has settled.
        self._batches: dict[int, tuple[str, list[_QueuedJob]]] = {}
        # The UI progress token for each section's in-flight batch. Owned here
        # rather than on MainWindow because its lifetime is exactly a batch's
        # lifetime, which this service already governs -- previously the two
        # analysis mixins each reached into a dict on the window (spec D-E2).
        self._progress_tokens: dict[str, object] = {}

    # -- per-section UI progress tokens -------------------------------------

    @property
    def progress_tokens(self) -> dict[str, object]:
        """Live section -> token mapping (mutating it is supported)."""
        return self._progress_tokens

    @progress_tokens.setter
    def progress_tokens(self, value) -> None:
        self._progress_tokens = dict(value or {})

    def set_progress_token(self, section: str, token):
        """Record ``section``'s progress token and return it."""
        self._progress_tokens[section] = token
        return token

    def progress_token(self, section: str):
        return self._progress_tokens.get(section)

    def clear_progress_token(self, section: str):
        """Drop ``section``'s token, returning whatever was there."""
        return self._progress_tokens.pop(section, None)

    def submit(self, section: str, job: Job, ctx=None, *, replace: bool = False) -> int:
        """Queue ``job`` under ``section`` and return after starting if idle.

        ``ctx`` is opaque to the service and is passed through unchanged in
        terminal signals.  This lets subscribers associate a result with its
        cache key and render target without giving the service cache/canvas
        knowledge.  Returns the batch id (see :meth:`submit_batch`).
        """
        return self.submit_batch(section, [(job, ctx)], replace=replace)

    def submit_batch(self, section: str, jobs, *, replace: bool = False) -> int:
        """Atomically append one logical batch of jobs for ``section``.

        Each item is a ``(job, ctx)`` pair.  ``job=None`` is a synchronous
        skip that still advances the batch's completed/total progress slot;
        callers have already recorded the user-facing skip reason.  Building
        the full queue before starting the first worker preserves split-pane
        batch totals even when the first worker finishes immediately.

        Returns a service-unique batch id (the submission's run identity) for
        :meth:`cancel_batch` and :meth:`outstanding`; ``0`` for an empty
        submission, which queues nothing.
        """
        if self._shutting_down:
            raise RuntimeError("analysis job service is shut down")
        section = self._validate_section(section)
        jobs = list(jobs)
        for job, _ctx in jobs:
            if job is not None and not callable(job):
                raise TypeError("analysis job must be callable or None")
        if not jobs:
            return 0
        if replace:
            self.cancel(section)
        state = self._state_for(section)
        if state.thread is None and not state.queue and state.completed_jobs >= state.total_jobs:
            state.total_jobs = 0
            state.completed_jobs = 0
        self._next_batch_id += 1
        batch_id = self._next_batch_id
        items = [
            _QueuedJob(job, ctx, state.generation, batch_id) for job, ctx in jobs
        ]
        self._batches[batch_id] = (section, items)
        state.queue.extend(items)
        state.total_jobs += len(items)
        self._start_next(section)
        return batch_id

    def cancel(self, section: str) -> None:
        """Cancel active work and discard queued work for one section.

        Section-wide: callers that own only part of the section's work use
        :meth:`cancel_batch` or :meth:`cancel_where` instead.  Every discarded
        item is still settled as ``cancelled``.
        """
        section = self._validate_section(section)
        state = self._state_for(section)
        state.generation += 1
        dropped = list(state.queue)
        state.queue.clear()
        state.total_jobs = 0
        state.completed_jobs = 0
        worker = state.worker
        if worker is not None:
            worker.cancel()
        active = state.active_item
        if active is not None:
            active.cancelled = True
            self._settle(section, active, SETTLED_CANCELLED)
        for item in dropped:
            item.cancelled = True
            self._settle(section, item, SETTLED_CANCELLED)

    def cancel_batch(self, section: str, batch_id: int) -> int:
        """Cancel one submission's queued and running items only.

        Other batches in the section keep their place, generation and
        callbacks.  Returns how many items this call settled as cancelled
        (``0`` for an unknown or already completed batch).
        """
        batch_id = int(batch_id)
        return self._cancel_items(
            section, lambda item: item.batch_id == batch_id,
        )

    def cancel_where(self, section: str, predicate: Callable[[object], bool]) -> int:
        """Cancel the section's items whose opaque ``ctx`` matches ``predicate``.

        For target-scoped cancellation (a closed pane, a removed View) when
        the batch also carries other targets.  Same settlement rules as
        :meth:`cancel_batch`.
        """
        if not callable(predicate):
            raise TypeError("cancel_where predicate must be callable")
        return self._cancel_items(section, lambda item: bool(predicate(item.ctx)))

    def outstanding(self, section: str, batch_id: int | None = None) -> int:
        """Unsettled items of ``batch_id`` (or of every batch in ``section``)."""
        section = self._validate_section(section)
        count = 0
        for key, (owner, items) in self._batches.items():
            if owner != section or (batch_id is not None and key != int(batch_id)):
                continue
            count += sum(1 for item in items if not item.settled)
        return count

    def is_running(self, section: str) -> bool:
        """Whether ``section`` remains active through service cleanup.

        A QThread can clear its own running bit before the queued
        ``thread.finished`` slot has released this section's worker/context.
        Treat the section as busy until that slot clears ``state.thread`` so a
        caller cannot begin a fresh request in the teardown window.
        """
        section = self._validate_section(section)
        return self._state_for(section).thread is not None

    def is_busy(self, section: str) -> bool:
        """True while ``section`` has an in-flight thread or queued jobs."""
        section = self._validate_section(section)
        state = self._state_for(section)
        return state.thread is not None or bool(state.queue)

    def shutdown(self) -> None:
        """Cancel every section and synchronously drain active worker threads.

        Items are settled silently: their owners are being torn down, so no
        terminal signal is broadcast.  Reservations are released even when a
        thread refuses to stop -- the process-wide resource ledger must not
        keep a dead window's in-flight bytes.
        """
        if self._shutting_down:
            return
        self._shutting_down = True
        for section, state in self._sections.items():
            state.generation += 1
            for item in state.queue:
                self._settle(section, item, SETTLED_CANCELLED)
            if state.active_item is not None:
                self._settle(section, state.active_item, SETTLED_CANCELLED)
            state.queue.clear()
            state.total_jobs = 0
            state.completed_jobs = 0
            worker = state.worker
            thread = state.thread
            if worker is not None:
                worker.cancel()
            if thread is None:
                continue
            if thread.isRunning():
                thread.quit()
                if not thread.wait(2000):
                    thread.terminate()
                    thread.wait(500)
            run = self._thread_runs.get(id(thread))
            if run is not None:
                self._release_run(run)

    def _state_for(self, section: str) -> _SectionState:
        return self._sections.setdefault(section, _SectionState())

    @staticmethod
    def _validate_section(section: str) -> str:
        section = str(section)
        if not section:
            raise ValueError("analysis section must be non-empty")
        return section

    def _start_next(self, section: str) -> None:
        if self._shutting_down:
            return
        state = self._state_for(section)
        if state.thread is not None:
            return
        while state.queue:
            queued = state.queue.pop(0)
            if queued.generation != state.generation:
                self._settle(section, queued, SETTLED_CANCELLED)
                continue
            release = None
            outcome = SETTLED_EMPTY
            if isinstance(queued.job, DeferredAnalysisJob):
                try:
                    queued.job, release = queued.job.prepare()
                except AnalysisJobSkipped as skip:
                    self.skipped.emit(section, queued.ctx, str(skip))
                    queued.job = None
                    outcome = SETTLED_SKIPPED
                except Exception as exc:
                    # Same policy as ``AnalysisComputeWorker.run``: a builder
                    # defect fails this item loudly (traceback in the log,
                    # ``failed`` to its owner) instead of stalling every item
                    # queued behind it in the section.
                    logger.exception("analysis job preparation failed")
                    self.failed.emit(section, queued.ctx, str(exc))
                    queued.job = None
                    outcome = SETTLED_FAILED
            if queued.job is None:
                state.completed_jobs = min(state.completed_jobs + 1, state.total_jobs)
                self._settle(section, queued, outcome)
                self._emit_progress(section, state, 0.0)
                continue
            try:
                self._start_run(section, state, queued, release=release)
            except BaseException:
                if release is not None:
                    release()
                self._settle(section, queued, SETTLED_FAILED)
                raise
            return
        self.idle.emit(section)

    def _start_run(
        self, section: str, state: _SectionState, queued: _QueuedJob, *, release=None
    ) -> None:
        worker = AnalysisComputeWorker(queued.job)
        thread = QThread(self)

        state.next_run_id += 1
        run = _ActiveRun(
            section=section,
            ctx=queued.ctx,
            generation=queued.generation,
            run_id=state.next_run_id,
            worker=worker,
            thread=thread,
            release=release,
            item=queued,
        )
        state.worker = worker
        state.thread = thread
        state.active_run_id = run.run_id
        state.active_item = queued
        self._worker_runs[id(worker)] = run
        self._thread_runs[id(thread)] = run
        relay = _RunRelay(self, run)
        run.relay = relay

        # The worker keeps living on this thread; only ``run`` executes on the
        # new one (``started`` is emitted there). Moving the worker would also
        # destroy it there, where ~QObject holds Qt's signal lock and waits
        # for the GIL while this thread may hold the GIL and wait for the lock.
        thread.started.connect(worker.run, Qt.DirectConnection)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.skipped.connect(thread.quit)
        worker.finished.connect(relay.on_worker_finished)
        worker.failed.connect(relay.on_worker_failed)
        worker.skipped.connect(relay.on_worker_skipped)
        worker.progress.connect(relay.on_worker_progress)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(relay.on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_worker_finished(self, run: _ActiveRun, result) -> None:
        self._release_run(run)
        if not self._delivers(run):
            return
        self.finished.emit(run.section, run.ctx, result)
        self._settle(run.section, run.item, SETTLED_FINISHED)

    def _on_worker_failed(self, run: _ActiveRun, error: str) -> None:
        if not self._delivers(run):
            return
        self.failed.emit(run.section, run.ctx, str(error))
        self._settle(run.section, run.item, SETTLED_FAILED)

    def _on_worker_skipped(self, run: _ActiveRun, reason: str) -> None:
        if not self._delivers(run):
            return
        self.skipped.emit(run.section, run.ctx, reason)
        self._settle(run.section, run.item, SETTLED_SKIPPED)

    def _on_worker_progress(
        self, run: _ActiveRun, current: int, total: int
    ) -> None:
        if not self._is_current_generation(run):
            return
        state = self._state_for(run.section)
        fraction = 0.0
        if total > 0:
            fraction = max(0.0, min(1.0, current / total))
        self._emit_progress(run.section, state, fraction)

    def _on_thread_finished(self, run: _ActiveRun) -> None:
        self._release_run(run)
        self._thread_runs.pop(id(run.thread), None)
        self._worker_runs.pop(id(run.worker), None)
        state = self._state_for(run.section)
        if state.active_run_id == run.run_id:
            state.worker = None
            state.thread = None
            state.active_run_id = None
            state.active_item = None
        if run.item is not None and not run.item.settled and not self._shutting_down:
            # A worker always reports one terminal signal before its thread
            # quits; reaching here unsettled means that contract broke.
            logger.warning(
                "analysis job in section %r ended without a terminal signal",
                run.section,
            )
            self._settle(run.section, run.item, SETTLED_FAILED)
        if self._is_current_generation(run):
            state.completed_jobs = min(state.completed_jobs + 1, state.total_jobs)
            self._emit_progress(run.section, state, 0.0)
        # ``thread.finished`` means the event loop has stopped.  Waiting here
        # completes the normal quit()+wait() ownership path before a section's
        # next worker is launched; shutdown retains the terminate fallback.
        try:
            run.thread.wait()
        except RuntimeError:
            pass
        self._start_next(run.section)

    def _delivers(self, run: _ActiveRun) -> bool:
        """Whether ``run``'s terminal callback still reaches its owner."""
        if not self._is_current_generation(run):
            return False
        return run.item is None or not run.item.cancelled

    def _settle(self, section: str, item: _QueuedJob | None, outcome: str) -> None:
        if item is None or item.settled:
            return
        item.settled = True
        # Batch tracking needs only identity and outcome. The worker owns
        # any still-running closure until its thread exits after cancellation.
        item.job = None
        entry = self._batches.get(item.batch_id)
        if entry is not None and all(other.settled for other in entry[1]):
            self._batches.pop(item.batch_id, None)
        if not self._shutting_down:
            self.settled.emit(section, item.ctx, outcome)

    def _cancel_items(self, section: str, match) -> int:
        section = self._validate_section(section)
        state = self._state_for(section)
        cancelled = 0
        kept = []
        dropped = []
        for item in state.queue:
            (dropped if match(item) else kept).append(item)
        state.queue[:] = kept
        active = state.active_item
        if active is not None and not active.settled and match(active):
            active.cancelled = True
            if state.worker is not None:
                state.worker.cancel()
            self._settle(section, active, SETTLED_CANCELLED)
            cancelled += 1
        for item in dropped:
            item.cancelled = True
            # A dropped queued item consumes its progress slot now; the
            # active one does so when its thread is released.
            state.completed_jobs = min(state.completed_jobs + 1, state.total_jobs)
            self._settle(section, item, SETTLED_CANCELLED)
            cancelled += 1
        if dropped:
            self._emit_progress(section, state, 0.0)
        return cancelled

    @staticmethod
    def _release_run(run: _ActiveRun) -> None:
        if run.release is not None:
            release, run.release = run.release, None
            release()

    def progress_counts(self, section: str) -> tuple[int, int]:
        """Return ``(completed_jobs, total_jobs)`` for the active batch."""
        state = self._state_for(self._validate_section(section))
        return state.completed_jobs, state.total_jobs

    def _is_current_generation(self, run: _ActiveRun | None) -> bool:
        if run is None or self._shutting_down:
            return False
        return self._state_for(run.section).generation == run.generation

    def _emit_progress(
        self, section: str, state: _SectionState, job_fraction: float
    ) -> None:
        if state.total_jobs <= 0:
            return
        overall = (state.completed_jobs + job_fraction) / state.total_jobs
        done = int(round(max(0.0, min(1.0, overall)) * self._PROGRESS_TOTAL))
        self.progress.emit(section, done, self._PROGRESS_TOTAL)
