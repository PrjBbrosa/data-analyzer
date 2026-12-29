"""One reader process that stays ready and parses one file after another.

The process outlives a file only while nothing went wrong with it. Any failed,
cancelled or timed-out request replaces it, and so do memory growth, a fixed
number of requests, a changed extension runtime and a missing private
directory. Memory growth is not judged while the process keeps the frames of a
CAN log for its decode (``can_scan_cache``). A replaced process always stops
being available first and is told to exit second, so the next file can never
reach a process that is leaving.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time

from . import import_process as _broker
from .can_scan_cache import KEEP_SECONDS
from .import_limits import ImportLimits
from .import_workspace import DIRECTORY_PREFIX, private_directory, remove_abandoned_directories

logger = logging.getLogger(__name__)

# How long an import waits for a reader that is still preparing. Preparing is
# ahead of a new process, so waiting is quicker; past this bound the import
# drops the reader and starts cold. Dropping it at once instead meant slow
# machines hardly ever used a prepared reader (2026-12-23).
IDLE_READER_CLAIM_WAIT_SECONDS = 5.0
MAX_REQUESTS = 200
# Measured against the reader with its libraries loaded, not against launch.
MAX_MEMORY_GROWTH_BYTES = 128 * 1024**2
# Below the first value the reader does not idle for long; it stays again from
# the second one on. The gap keeps the memory that the reader itself takes and
# gives back from switching the two all the time.
LOW_MEMORY_BYTES = 1024**3
ENOUGH_MEMORY_BYTES = 1280 * 1024**2
LOW_MEMORY_IDLE_SECONDS = 30.0
# After a file it goes sooner, but not at once: a new process for each of several
# files opened together takes as much memory and far more time.
LOW_MEMORY_LINGER_SECONDS = 3.0
# An idle reader that dies this soon after it became ready, twice in a row, is
# not replaced again until the next open.
QUICK_EXIT_SECONDS = 10.0
_READY_TIMEOUT_SECONDS = 30.0
_IDLE_CHECK_SECONDS = 1.0
# The reader drops the previous file's data just after it published the result.
_SETTLE_SECONDS = .25
# Kept frames are gone by then, so what is still in use is growth.
_HELD_CHECK_SECONDS = KEEP_SECONDS + 5.0
_sweep_started = threading.Event()


def _working_set(proc, job):
    if sys.platform.startswith("linux"):
        return _broker._rss_bytes(proc.pid)
    return _broker._attempt_worker_rss(proc, job)


class _ReaderProcess:
    """One launched process, its private directory and what it has served."""

    def __init__(self, root, proc, job, runtime):
        self.root = root
        self.proc = proc
        self.job = job
        self.runtime = runtime
        self.methods = frozenset()
        self.ready_at = self.idle_since = time.monotonic()
        self.claimed = 0
        self.lease = None
        self.baseline = None
        self.settling = False
        # When to check the growth of a process that keeps a scan's frames.
        self.held_until = None
        self.retired = ""
        self._reap_lock = threading.Lock()
        self._reaped = False

    def reap(self, grace, request_root=None):
        """End the process tree once; a later caller waits for the first one."""
        with self._reap_lock:
            if self._reaped:
                return
            if request_root is not None:
                # Between requests the process watches its own directory only,
                # and while it parses it watches only the request's.
                _broker._request_stop(self.root)
            _broker._reap_worker(self.proc, request_root or self.root, grace, self.job)
            self._reaped = True


class ReaderLease:
    """One request's private directory in the resident process."""

    def __init__(self, reader, process, root, waited):
        self._reader = reader
        self._process = process
        self.root = root
        self.proc = process.proc
        self.job = process.job
        self.number = process.claimed
        self.waited_seconds = waited
        self.log_path = process.root / "stderr.log"
        self._log_start = self._log_size()

    def _log_size(self):
        try:
            return self.log_path.stat().st_size
        except FileNotFoundError:
            return 0

    def diagnostics_size(self):
        return self._log_size() - self._log_start

    def diagnostics_tail(self, limit):
        """What this request wrote, never the lines of an earlier file."""
        parts = []
        for path, start in ((self.log_path, self._log_start), (self.root / "stderr.log", 0)):
            try:
                with path.open("rb") as stream:
                    size = stream.seek(0, os.SEEK_END)
                    stream.seek(max(start, size - limit))
                    parts.append(stream.read(limit))
            except FileNotFoundError:
                continue
        return b"".join(parts)[-limit:]

    def finish(self, baseline, held_bytes=0):
        """The result is received: free the directory, keep the process.

        ``held_bytes`` is what the process keeps on purpose for the next request.
        """
        self._reader._finish(self, self._process, baseline, held_bytes)

    def abandon(self, grace):
        """The request did not complete: retire the process, then end it."""
        self._reader._abandon(self, self._process, grace)


class ResidentReader:
    """Own at most one reader process and replace it when it must not go on.

    ``claim_wait_seconds`` lets a claim wait for a process that is still
    preparing; the default 0 drops it at once. The wait blocks the calling
    thread, so only the import worker thread may claim.
    """

    def __init__(self, *, claim_wait_seconds=0.0):
        # Guards every field below and every _ReaderProcess field except the
        # reap state.
        self._changed = threading.Condition()
        self._claim_wait = float(claim_wait_seconds)
        self._thread = None
        self._thread_done = True
        self._closed = False
        # True from start() until the owner releases the reader or it is not
        # worth replacing. Without it a finished process is not replaced.
        self._wanted = False
        # Methods the process being prepared will accept; empty when none is.
        self._preparing = frozenset()
        # The claimable process. ``_process`` also covers one that is starting
        # or leaving and therefore still holds memory.
        self._ready = None
        self._process = None
        self._quick_exits = 0
        self._memory_low = False
        self.replaced_because = ""

    # ---- owner side -------------------------------------------------------

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive() and not self._thread_done

    def start(self):
        """Prepare a reader if there is none; an existing one is kept."""
        with self._changed:
            if self._closed:
                return
            if self.running:
                # A process that is leaving is followed by a new one.
                self._wanted = True
                return
            self._wanted = True
            self._thread_done = False
            self._quick_exits = 0
            self._preparing = _broker.IMPORT_METHODS
            self._thread = threading.Thread(target=self._run, name="import-reader", daemon=True)
            self._thread.start()

    def close(self):
        with self._changed:
            self._closed = True
        self.discard()

    def discard(self):
        """Release the reader now. One that is parsing goes after that file."""
        with self._changed:
            self._wanted = False
            if self._ready is not None:
                self._retire(self._ready, "released", replace=False)
            self._changed.notify_all()

    def release(self, timeout=10.0):
        """``discard`` and wait until its memory is free. Never on the GUI thread."""
        self.discard()
        with self._changed:
            if not self._changed.wait_for(lambda: self._process is None, timeout):
                logger.warning("Import reader still running %.0f s after its release", timeout)

    @property
    def alive(self):
        """True while a process holds memory, ready or not."""
        with self._changed:
            return self._process is not None

    def memory_is_low(self) -> bool:
        """An unknown amount counts as enough; the import budget has its own default."""
        available = _broker._available_memory_bytes()
        with self._changed:
            limit = ENOUGH_MEMORY_BYTES if self._memory_low else LOW_MEMORY_BYTES
            self._memory_low = available is not None and available < limit
            return self._memory_low

    def accepts(self, method) -> bool:
        """True when the idle process can parse ``method`` right now."""
        with self._changed:
            process = self._ready
            return (process is not None and process.lease is None
                    and process.proc.poll() is None and method in process.methods)

    # ---- import side ------------------------------------------------------

    def claim(self, method, runtime, *, cancel_check=None):
        """Return a ``ReaderLease``, or ``None`` when the import must start cold."""
        began = time.monotonic()
        with self._changed:
            self._wait_for_claim(method, began, cancel_check)
            process = self._ready
            if self._closed or process is None:
                if self._preparing:
                    # Not worth waiting for any longer. Two processes at once
                    # would only slow the import down.
                    self._wanted = False
                    self._changed.notify_all()
                return None
            if process.proc.poll() is not None:
                self._note_exit(process)
                return None
            if process.runtime != runtime:
                self._retire(process, "runtime_changed")
                return None
            if method not in process.methods:
                self._retire(process, "unsupported_method", replace=False)
                return None
            root = process.root / f"{DIRECTORY_PREFIX}{process.claimed + 1}"
            try:
                # A system cleaner may have emptied the directory over days.
                if not (process.root / "stderr.log").is_file():
                    raise FileNotFoundError(process.root / "stderr.log")
                root.mkdir()
            except OSError as exc:
                logger.warning("Import reader directory is unusable: %s", exc)
                self._retire(process, "directory_missing")
                return None
            process.claimed += 1
            process.lease = lease = ReaderLease(self, process, root, time.monotonic() - began)
            return lease

    def _wait_for_claim(self, method, began, cancel_check):
        while not self._closed:
            process = self._ready
            if process is not None:
                if not process.settling:
                    return
                limit = 4 * _SETTLE_SECONDS
            elif method in self._preparing and self._claim_wait > 0:
                limit = self._claim_wait
            else:
                return
            remaining = began + limit - time.monotonic()
            if remaining <= 0:
                logger.warning("Import reader not ready after %.1f s; %s starts a new process",
                               limit, method)
                if process is not None:
                    self._retire(process, "stalled")
                return
            if _broker._cancelled(cancel_check):
                return
            self._changed.wait(min(.025, remaining))

    def _finish(self, lease, process, baseline, held_bytes):
        try:
            shutil.rmtree(lease.root)
        except OSError as exc:
            # The whole private directory goes with the process.
            logger.warning("Cannot remove import request directory %s: %s", lease.root, exc)
        with self._changed:
            process.lease = None
            process.baseline = baseline
            process.idle_since = time.monotonic()
            process.held_until = None
            self._quick_exits = 0
            if not process.retired:
                if process.proc.poll() is not None:
                    self._note_exit(process)
                elif process.claimed >= MAX_REQUESTS:
                    self._retire(process, "request_limit")
                elif held_bytes > 0:
                    # Claimable at once: the frames are growth by intent, and
                    # freed read buffers return to the system late, so waiting
                    # would only retire the process the decode is about to use.
                    process.held_until = process.idle_since + _HELD_CHECK_SECONDS
                else:
                    process.settling = True
            self._changed.notify_all()

    def _abandon(self, lease, process, grace):
        with self._changed:
            self._retire(process, "request_failed")
        try:
            process.reap(grace, lease.root)
        finally:
            with self._changed:
                process.lease = None
                self._changed.notify_all()

    # ---- state changes; the caller holds the lock ---------------------------

    def _retire(self, process, reason, *, replace=True):
        """Make ``process`` unclaimable. Its thread ends it afterwards."""
        if process.retired:
            return
        process.retired = reason
        process.settling = False
        if self._ready is process:
            self._ready = None
        if not replace:
            self._wanted = False
        if reason != "released":
            self.replaced_because = reason
            logger.info("Import reader retired: reason=%s requests=%d", reason, process.claimed)
        self._changed.notify_all()

    def _note_exit(self, process):
        """The process is gone although nobody asked it to go."""
        quick = time.monotonic() - process.ready_at < QUICK_EXIT_SECONDS
        self._quick_exits = self._quick_exits + 1 if quick else 0
        logger.warning("Import reader exited on its own: exit=%s requests=%d",
                       process.proc.returncode, process.claimed)
        self._retire(process, "exited", replace=self._quick_exits < 2)

    # ---- the owning thread --------------------------------------------------

    def _run(self):
        while True:
            try:
                self._run_process()
            except (OSError, _broker.ImportProcessError, subprocess.SubprocessError):
                logger.warning("Import prewarm failed", exc_info=True)
                with self._changed:
                    self._wanted = False
            if not self._await_replacement():
                return

    def _await_replacement(self):
        """True when a new process may start.

        It waits for the running import to end, so that a cold start or a
        repeated read does not share the memory with a reader being prepared.
        Claims do not wait for a process that is not being prepared yet.
        """
        while True:
            with self._changed:
                self._preparing = frozenset()
                self._changed.notify_all()
                if self._closed or not self._wanted:
                    self._thread_done = True
                    return False
            if not _broker._SLOT.acquire(timeout=.05):
                continue
            try:
                with self._changed:
                    if self._closed or not self._wanted:
                        continue
                    self._preparing = _broker.IMPORT_METHODS
                    return True
            finally:
                _broker._SLOT.release()

    def _run_process(self):
        with ExitStack() as owner:
            root = owner.enter_context(private_directory())
            diagnostics = owner.enter_context((root / "stderr.log").open("wb"))
            runtime = _broker._runtime_identity()
            request_path = root / "warmup.json"
            request_path.write_text(json.dumps({"runtime": runtime, "parent_pid": os.getpid()}),
                                    encoding="utf-8")
            launched = time.monotonic()
            proc = _broker._launch_worker(request_path, diagnostics)
            try:
                job = _broker._admit_worker(proc, root)
            except OSError:
                _broker._reap_worker(proc, root, 0, None)
                raise
            process = _ReaderProcess(root, proc, job, runtime)
            with self._changed:
                self._process = process
            owner.callback(self._end_process, process)
            if self._await_ready(process, launched):
                _sweep_abandoned_once()
                self._watch(process)

    def _end_process(self, process):
        """No longer available, no longer in use, and only then told to exit."""
        with self._changed:
            self._preparing = frozenset()
            if self._ready is process:
                self._ready = None
            self._changed.notify_all()
            # An import that claimed it finishes, and ends it if it fails.
            self._changed.wait_for(lambda: process.lease is None)
        try:
            process.reap(ImportLimits().cancel_grace_seconds)
        finally:
            with self._changed:
                self._process = None
                self._changed.notify_all()

    def _await_ready(self, process, launched):
        # ready.json is published with os.replace too, so the same brief
        # access-denied race applies; a persistent one still raises and
        # _run logs it as a failed prewarm.
        reader = _broker._StatusSnapshotReader("prewarm")
        deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline and process.proc.poll() is None:
            facts = reader.read(process.root / "ready.json", 65536)
            with self._changed:
                if self._closed or not self._wanted:
                    return False
                if facts is not None and facts.get("runtime") == process.runtime:
                    process.methods = frozenset(facts.get("methods") or ()) & _broker.IMPORT_METHODS
                    process.ready_at = process.idle_since = time.monotonic()
                    self._ready = process
                    self._preparing = frozenset()
                    self._changed.notify_all()
                    break
                self._changed.wait(.025)
        else:
            tail = _log_tail(process.root / "stderr.log")
            with self._changed:
                self._wanted = False
            logger.warning("Import prewarm did not become ready (exit=%s): %s",
                           process.proc.poll(), tail)
            return False
        if os.environ.get(_broker.IMPORT_TIMINGS_ENV) == "1":
            logger.info("MF4 prewarm timing total_ms=%.1f bootstrap_ms=%s decoder_ms=%s",
                        (time.monotonic() - launched) * 1000, facts.get("bootstrap_ms"),
                        facts.get("mdf_dependency_ms"))
        return True

    def _watch(self, process):
        """Look after the idle process until it has to go."""
        loaded = _broker._StatusSnapshotReader("libraries")
        reported = False
        while True:
            with self._changed:
                if process.retired or self._closed:
                    return
                settling = process.settling
                if not settling:
                    self._changed.wait(_IDLE_CHECK_SECONDS)
                    if process.retired or process.settling or process.lease is not None:
                        continue
            if settling:
                self._settle(process)
                continue
            idle = time.monotonic() - process.idle_since
            allowed = LOW_MEMORY_LINGER_SECONDS if process.claimed else LOW_MEMORY_IDLE_SECONDS
            low = idle >= allowed and self.memory_is_low()
            missing = not process.root.is_dir()
            if not reported and not missing:
                facts = loaded.read(process.root / "loaded.json", 65536)
                if facts is not None:
                    reported = True
                    logger.info("Import reader libraries loaded_ms=%s missing=%s",
                                facts.get("loaded_ms"), facts.get("missing"))
            with self._changed:
                if process.lease is not None or process.retired:
                    continue
                if process.proc.poll() is not None:
                    self._note_exit(process)
                elif missing:
                    self._retire(process, "directory_missing")
                elif low:
                    self._retire(process, "low_memory", replace=False)
                elif process.held_until is not None and time.monotonic() >= process.held_until:
                    # No decode came. Check now what the scan left behind.
                    process.held_until = None
                    process.settling = True

    def _settle(self, process):
        """Keep the process only if it gave the previous file's memory back."""
        deadline = time.monotonic() + _SETTLE_SECONDS
        while True:
            growth = 0
            if process.baseline is not None:
                current = _working_set(process.proc, process.job)
                growth = 0 if current is None else current - process.baseline
            fits = growth <= MAX_MEMORY_GROWTH_BYTES
            if fits or time.monotonic() >= deadline:
                break
            time.sleep(.01)
        with self._changed:
            if not fits:
                logger.info("Import reader kept %d MiB more than when it was ready",
                            growth // 1024**2)
                self._retire(process, "memory_growth")
            process.settling = False
            self._changed.notify_all()


def _log_tail(path):
    try:
        with path.open("rb") as stream:
            stream.seek(max(stream.seek(0, os.SEEK_END) - 2048, 0))
            return stream.read(2048).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def _sweep_abandoned_once():
    """Clean up after killed sessions, well after the first frame and only once."""
    if not _sweep_started.is_set():
        _sweep_started.set()
        threading.Thread(target=remove_abandoned_directories, name="import-directory-sweep",
                         daemon=True).start()
