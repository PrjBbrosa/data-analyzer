"""Supervise complete file parsing outside the application process.

No GUI or parser import occurs here. GUI callers run this synchronous broker
in their coordinator's worker thread; batch callers keep a synchronous API.
"""
from __future__ import annotations

from dataclasses import fields
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import lru_cache
import errno
import json
import logging
import os
from pathlib import Path
from types import MappingProxyType
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from .import_limits import (
    BlfDecodeLimits, HeadHdfAttempt, ImportLimits, ImportResourceError, _available_memory_bytes,
    clamp_resource_detail, default_limits,
    diagnostic_output_envelope, output_transfer_envelope, parse_resource_envelope,
    plan_head_hdf_attempt, worker_memory_envelope,
)


logger = logging.getLogger(__name__)
_SLOT = threading.Semaphore(1)
_CANCEL_CHECK = ContextVar("import_cancel_check", default=None)
IMPORT_TIMINGS_ENV = "TRACELAB_IMPORT_TIMINGS"
MDF_IMPORT_METHODS = frozenset({"load_mf4", "load_mf4_native"})
PRELOAD_FAMILY_BY_METHOD = MappingProxyType({
    "load_tdms": "tdms", "load_hdf": "hdf", "load_mat": "mat",
    "load_wwt": "wwt", "load_wwt_document": "wwt", "load_zfd": "zfd",
    "load_csv": "tabular", "load_ascii": "tabular", "load_excel": "excel",
})
IMPORT_METHODS = frozenset({
    "load_mf4", "load_mf4_native", "load_csv", "load_excel", "load_ascii", "load_tdms",
    "load_wwt", "load_wwt_document", "load_zfd", "load_mat", "load_hdf",
    "load_audio_video", "load_blf", "load_blf_dataframe", "probe_blf_dbc", "probe_mdf",
    "scan_can_log", "probe_can_summary", "load_can_log", "read_dbc_digests",
})
# Requests a CAN-preloaded idle child may serve. That child marked asammdf
# absent (import_worker._skip_python_can_mf4_writer), so nothing else fits.
CAN_LOG_METHODS = frozenset({
    "scan_can_log", "probe_can_summary", "load_can_log", "read_dbc_digests",
    "load_blf", "load_blf_dataframe", "probe_blf_dbc",
})
# How long a CAN decode waits for the CAN child the coordinator armed when the
# scan started (follow-up plan T7). That child preloads only what the decode
# child imports anyway, so waiting for it is never slower than a cold spawn
# (about 1.5 s on the reference Windows machine) unless it stalls; past this
# bound the decode drops it and starts cold.
CAN_DECODE_CLAIM_WAIT_SECONDS = 5.0


class ImportProcessError(RuntimeError):
    def __init__(self, code, message, *, stage="", detail="", returncode=None,
                 resource=None, request_id="", detail_truncated=False, source=None,
                 path=None, dbc_conflicts=None):
        self.code = str(code)
        #: The DBC file a ``dbc_input_error`` / ``dbc_conflict`` is about, if known.
        self.path = path
        #: :func:`~mf4_analyzer.io.dbc_set.conflict_report` of a ``dbc_conflict``.
        self.dbc_conflicts = dict(dbc_conflicts) if isinstance(dbc_conflicts, dict) else None
        self.stage = str(stage)
        self.detail = str(detail)
        self.returncode = returncode
        self.resource = resource
        self.request_id = str(request_id or "")
        self.detail_truncated = bool(detail_truncated)
        self.source = source
        super().__init__(str(message))


def _resource_error(envelope, message, *, stage="", detail="", returncode=None, request_id=""):
    text, truncated = clamp_resource_detail(detail)
    return ImportProcessError(
        "resource_limit", message, stage=stage, detail=text, returncode=returncode,
        resource=parse_resource_envelope(envelope), request_id=request_id,
        detail_truncated=truncated,
    )


def source_snapshot(path):
    stat = Path(path).stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _worker_command(request):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--import-worker-request", str(request)]
    return [sys.executable, "-m", "mf4_analyzer.io.import_worker", str(request)]


def _runtime_identity():
    # Importing the registry is neutral; it does not load any native decoder.
    from .source_adapters import current_extension_runtime
    snapshot = current_extension_runtime()
    if snapshot is None:
        return None
    return {
        "mode": snapshot.mode,
        "app_root": str(snapshot.app_root),
        "generation": getattr(getattr(snapshot, "active", None), "generation", None),
        "components": {key: [value.status, value.package_sha256]
                       for key, value in snapshot.components.items()},
    }


def _read_json(path, max_bytes):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(max_bytes + 1)
    except FileNotFoundError:
        return None
    if len(raw) > max_bytes:
        raise ImportProcessError("internal_error", "导入结果描述超过上限")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ImportProcessError("internal_error", "导入进程返回了无效结果", detail=str(exc)) from exc
    if not isinstance(value, dict):
        raise ImportProcessError("internal_error", "导入结果描述类型无效")
    return value


# ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION: the child holds status.json
# open or is replacing it. Always transient while the child lives.
_STATUS_SHARING_WINERRORS = frozenset({32, 33})
# ERROR_ACCESS_DENIED is also what Windows returns while the replaced file is
# delete-pending, but it is the code of a real ACL fault too. Only a short
# run of it is absorbed; a persistent one surfaces as before.
_STATUS_DENIED_WINERROR = 5
_STATUS_DENIED_GRACE_SECONDS = 2.0


def _is_transient_denial(exc):
    """Access denied that a concurrent ``os.replace`` can cause.

    ``open()`` goes through the C runtime on Windows, so the delete-pending
    replacement surfaces as ``PermissionError(errno=EACCES)`` with *no*
    ``winerror`` at all. Matching only ``winerror == 5`` let that race fail
    whole imports (2026-12-10 CAN log open speed spec, R4). A genuine ACL
    fault looks identical, which is why it is still only absorbed briefly.
    """
    winerror = getattr(exc, "winerror", None)
    if winerror is None:
        return exc.errno == errno.EACCES
    return winerror == _STATUS_DENIED_WINERROR


class _StatusSnapshotReader:
    """Read the optional progress snapshot; a transient lock keeps the last one.

    Only the progress file goes through here. Arguments, outcome and result
    are read strictly by the caller.
    """

    def __init__(self, request_id):
        self.request_id = request_id
        self.conflicts = 0
        self._denied_since = None

    def read(self, path, max_bytes):
        try:
            value = _read_json(path, max_bytes)
        except PermissionError as exc:
            winerror = getattr(exc, "winerror", None)
            now = time.monotonic()
            if _is_transient_denial(exc):
                if self._denied_since is None:
                    self._denied_since = now
                elif now - self._denied_since > _STATUS_DENIED_GRACE_SECONDS:
                    raise
            elif winerror not in _STATUS_SHARING_WINERRORS:
                raise
            self.conflicts += 1
            if self.conflicts == 1:
                # One line per import; the final count goes into the timing log.
                logger.warning("Import %s progress snapshot temporarily locked "
                               "(winerror=%s errno=%s); keeping the last status",
                               self.request_id, winerror, exc.errno)
            return None
        self._denied_since = None
        return value


def _stop_process(proc, root, grace, job=None):
    (root / "cancel").touch()
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    if job is not None:
        job.close()
    elif os.name == "nt" and proc.poll() is None:
        # Only the tree rooted at our own Popen handle is terminated.
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW,
                           timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("Unable to stop import process tree %s; killing owned process", proc.pid)
            proc.kill()
    elif os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _kill_owned_group(proc):
    """The leader may have exited while a decoder descendant still holds files."""
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class _WindowsJob:
    """Own the worker tree even if its leader exits first (Windows 8+).

    No memory-limit claim: the job only owns process lifetime. The child waits
    for admission before loading decoders, closing the spawn/assignment race.
    """

    def __init__(self, proc):
        import ctypes
        class BasicLimits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", ctypes.c_uint32), ("min_working", ctypes.c_size_t),
                        ("max_working", ctypes.c_size_t), ("active_limit", ctypes.c_uint32),
                        ("affinity", ctypes.c_size_t), ("priority", ctypes.c_uint32),
                        ("scheduling", ctypes.c_uint32)]
        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", ctypes.c_uint64 * 6),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]
        class Accounting(ctypes.Structure):
            _fields_ = [("times", ctypes.c_int64 * 4), ("page_faults", ctypes.c_uint32),
                        ("total_processes", ctypes.c_uint32), ("active_processes", ctypes.c_uint32),
                        ("terminated_processes", ctypes.c_uint32)]
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        api.CreateJobObjectW.restype = ctypes.c_void_p
        api.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                               ctypes.c_void_p, ctypes.c_uint32]
        api.SetInformationJobObject.restype = ctypes.c_int
        api.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        api.AssignProcessToJobObject.restype = ctypes.c_int
        api.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        api.TerminateJobObject.restype = ctypes.c_int
        api.QueryInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                 ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
        api.QueryInformationJobObject.restype = ctypes.c_int
        api.CloseHandle.argtypes = [ctypes.c_void_p]
        api.CloseHandle.restype = ctypes.c_int
        self.api = api
        self.accounting_type = Accounting
        self.handle = api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not api.AssignProcessToJobObject(self.handle, int(proc._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            api.CloseHandle(self.handle)
            self.handle = None
            raise

    def close(self):
        if self.handle is not None:
            import ctypes
            # Explicit terminate plus kill-on-close covers cooperative leader
            # exit, parser crash, and normal completion with leftover children.
            if not self.api.TerminateJobObject(self.handle, 1):
                logger.warning("Unable to terminate import job explicitly; closing kill-on-close job")
            deadline = time.monotonic() + 5
            while True:
                info = self.accounting_type()
                if not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
                    logger.warning("Unable to query import job termination; closing kill-on-close job")
                    break
                if not info.active_processes:
                    break
                if time.monotonic() >= deadline:
                    logger.error("Import job descendants did not exit within cleanup deadline")
                    break
                time.sleep(.01)
            if not self.api.CloseHandle(self.handle):
                logger.error("Unable to close owned import job handle")
            self.handle = None


def _rss_bytes(pid):
    """Best-effort observation, not a hard OS memory limit."""
    if sys.platform.startswith("linux"):
        try:
            values = Path(f"/proc/{pid}/statm").read_text().split()
            return int(values[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            return None
    if sys.platform == "darwin":
        try:
            result = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(pid)],
                                    capture_output=True, text=True, timeout=1)
            return int(result.stdout.strip()) * 1024 if result.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return None


@lru_cache(maxsize=1)
def _windows_working_set_api():
    import ctypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_uint32), ("page_faults", ctypes.c_uint32),
            ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
            ("quota_peak_paged", ctypes.c_size_t), ("quota_paged", ctypes.c_size_t),
            ("quota_peak_nonpaged", ctypes.c_size_t), ("quota_nonpaged", ctypes.c_size_t),
            ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
        ]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    query = api.K32GetProcessMemoryInfo
    query.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_uint32]
    query.restype = ctypes.c_int
    return query, Counters


def _windows_working_set(handle):
    import ctypes

    try:
        query, counters_type = _windows_working_set_api()
    except (AttributeError, OSError):
        return None
    counters = counters_type()
    counters.size = ctypes.sizeof(counters)
    if query(int(handle), ctypes.byref(counters), counters.size) and counters.working_set:
        return int(counters.working_set)
    return None


def assess_head_hdf_attempt(facts, limits):
    available = _available_memory_bytes()
    if sys.platform == "win32":
        monitoring_ready = _windows_working_set(-1) is not None  # current process pseudo-handle
    else:
        monitoring_ready = sys.platform == "darwin" and _rss_bytes(os.getpid()) is not None
    return plan_head_hdf_attempt(facts, limits, available=available,
                                 platform=sys.platform, monitoring_ready=monitoring_ready)


def _require_headroom(required, *, stage, request_id, available, guard, rss=None):
    if available is not None and available >= required:
        return
    kind = f"{guard}_monitor_unavailable" if available is None else f"{guard}_memory_pressure"
    message = ("无法读取系统可用内存，已停止本次尝试" if available is None
               else "系统可用内存低于本次尝试所需余量，已停止")
    raise _resource_error(
        ImportResourceError(guard, resource_kind=kind, requested=available, limit=required,
                            phase=stage, estimate_basis="live_memory").to_envelope(),
        message, stage=stage, request_id=request_id,
        detail=f"available={available} required={required} direct_process_working_set={rss}",
    )


def _launch_worker(request_path, diagnostics):
    env = os.environ.copy()
    package_root = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [package_root, env.get("PYTHONPATH")]))
    env["TRACELAB_IMPORT_CHILD"] = "1"
    env["TRACELAB_STARTUP_SPLASH"] = "0"
    options = {"start_new_session": True} if os.name != "nt" else {
        "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return subprocess.Popen(_worker_command(request_path), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=diagnostics, **options)


def _admit_worker(proc, root):
    if os.name != "nt" or proc.poll() is not None:
        return None
    try:
        job = _WindowsJob(proc)
    except OSError:
        if proc.poll() is not None:
            return None
        raise
    try:
        (root / "admitted").touch()
    except BaseException:
        job.close()
        raise
    return job


def _reap_worker(proc, root, grace, job):
    if proc.poll() is None:
        # The stop path already terminates the group. Signalling it again
        # can raise EPERM on macOS while a killed descendant is exiting.
        _stop_process(proc, root, grace, job)
    elif job is not None:
        job.close()
    else:
        _kill_owned_group(proc)


class MdfImportPrewarm:
    """Own one idle child until the broker atomically claims its cleanup.

    ``preload_mdf`` warms asammdf for MF4 opens; ``preload_can`` instead warms
    the CAN log readers and cantools for the decode child (follow-up plan T7).
    ``claim_wait_seconds`` lets a claim wait for a child that is still
    preparing and will accept the method; 0 (the MF4 slot) drops it at once.
    """

    def __init__(self, *, claim_wait_seconds=0.0):
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._wake = threading.Event()
        self._thread = None
        self._ready = None
        self._closed = False
        self._claim_wait = float(claim_wait_seconds)
        # Methods the child being prepared will accept; empty when none is.
        self._preparing = frozenset()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, *, preload_mdf=True, preload_can=False, preload_family=None):
        if preload_can and (preload_mdf or preload_family is not None):
            raise ValueError("an idle child preloads either CAN or ordinary readers")
        if preload_family is not None and (type(preload_family) is not str
                                           or preload_family not in PRELOAD_FAMILY_BY_METHOD.values()):
            raise ValueError(f"unknown import preload family: {preload_family!r}")
        with self._lock:
            if self._closed or self.running:
                return
            self._wake.clear()
            self._preparing = CAN_LOG_METHODS if preload_can else IMPORT_METHODS
            self._thread = threading.Thread(
                target=self._prepare, args=(preload_mdf, preload_can, preload_family),
                name="mf4-import-prewarm", daemon=True,
            )
            self._thread.start()

    def close(self):
        with self._lock:
            self._closed = True
            self._wake.set()

    def discard(self):
        """Release an idle or initializing child before an unrelated import."""
        with self._lock:
            self._wake.set()
            self._ready = None

    def accepts(self, method) -> bool:
        """True when the idle child can parse ``method`` without a new process."""
        with self._lock:
            ready = self._ready
            if ready is None:
                return False
            proc, methods = ready[1], ready[6]
            return proc.poll() is None and method in methods

    def claim(self, method, runtime, resources, reaper, grace, *, cancel_check=None):
        with self._lock:
            if self._claim_wait > 0 and method in self._preparing:
                deadline = time.monotonic() + self._claim_wait
                while (self._ready is None and method in self._preparing
                       and not self._closed and not self._wake.is_set()):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        logger.warning("Idle import child not ready after %.1f s; "
                                       "%s starts a new one", self._claim_wait, method)
                        break
                    if _cancelled(cancel_check):
                        break
                    self._changed.wait(min(.025, remaining))
            ready = self._ready
            self._wake.set()
            if self._closed or ready is None:
                return None
            root, proc, child_runtime, owner, worker, job, methods = ready
            if (child_runtime != runtime or proc.poll() is not None
                    or method not in methods):
                self._ready = None
                return None
            resources.enter_context(owner.pop_all())
            # The active attempt owns process cleanup with its current limits.
            worker.pop_all()
            reaper.callback(_reap_worker, proc, root, grace, job)
            self._ready = None
            return root, proc

    def _prepare(self, preload_mdf, preload_can, preload_family):
        try:
            self._prepare_worker(preload_mdf, preload_can, preload_family)
        except (OSError, ImportProcessError, subprocess.SubprocessError):
            logger.warning("Import prewarm failed (preload_can=%s)", preload_can, exc_info=True)
        finally:
            # A claim waiting for this child stops waiting and starts cold.
            with self._lock:
                self._preparing = frozenset()
                self._changed.notify_all()

    def _prepare_worker(self, preload_mdf, preload_can, preload_family):
        with ExitStack() as owner, ExitStack() as worker:
            root = Path(owner.enter_context(tempfile.TemporaryDirectory(prefix="tracelab-import-")))
            diagnostics = owner.enter_context((root / "stderr.log").open("wb"))
            runtime = _runtime_identity()
            request_path = root / "warmup.json"
            config = {"runtime": runtime, "preload_mdf": preload_mdf}
            if preload_can:
                config["preload_can"] = True
            if preload_family is not None:
                config["preload_family"] = preload_family
            request_path.write_text(json.dumps(config), encoding="utf-8")
            launched = time.monotonic()
            proc = _launch_worker(request_path, diagnostics)
            try:
                job = _admit_worker(proc, root)
            except OSError:
                _reap_worker(proc, root, 0, None)
                raise
            worker.callback(_reap_worker, proc, root, ImportLimits().cancel_grace_seconds, job)
            ready_path = root / "ready.json"
            # ready.json is published with os.replace too, so the same brief
            # access-denied race applies; a persistent one still raises and
            # _prepare logs it as a failed prewarm.
            ready_reader = _StatusSnapshotReader("prewarm")
            deadline = time.monotonic() + 30
            while not self._wake.is_set() and time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                ready = ready_reader.read(ready_path, 65536)
                if ready is not None and ready.get("runtime") == runtime:
                    if os.environ.get(IMPORT_TIMINGS_ENV) == "1":
                        logger.info("MF4 prewarm timing total_ms=%.1f bootstrap_ms=%s decoder_ms=%s "
                                    "can_ms=%s family_ms=%s family_error=%r",
                                    (time.monotonic() - launched) * 1000,
                                    ready.get("bootstrap_ms"), ready.get("mdf_dependency_ms"),
                                    ready.get("can_dependency_ms"), ready.get("family_ms"),
                                    ready.get("family_error"))
                    raw_methods = ready.get("methods")
                    if isinstance(raw_methods, list):
                        methods = frozenset(
                            item for item in raw_methods if item in IMPORT_METHODS
                        )
                    else:
                        methods = MDF_IMPORT_METHODS
                    if not methods:
                        continue
                    with self._lock:
                        if self._wake.is_set():
                            return
                        self._ready = (root, proc, runtime, owner, worker, job, methods)
                        self._changed.notify_all()
                    try:
                        self._wake.wait(30)
                    finally:
                        with self._lock:
                            self._ready = None
                    return
                self._wake.wait(.025)
            if not self._wake.is_set():
                with (root / "stderr.log").open("rb") as stream:
                    stream.seek(max(stream.seek(0, os.SEEK_END) - 2048, 0))
                    detail = stream.read(2048).decode("utf-8", errors="replace")
                logger.warning("Import prewarm did not become ready (preload_can=%s exit=%s): %s",
                               preload_can, proc.poll(), detail)


def _cancelled(cancel_check):
    return cancel_check is not None and bool(cancel_check())


@contextmanager
def import_context(*, cancel_check=None):
    """Scope cancellation across synchronous consumers without persisting it."""
    token = _CANCEL_CHECK.set(cancel_check)
    try:
        yield
    finally:
        _CANCEL_CHECK.reset(token)


def run_import(method, path, *, kwargs=None, cancel_check=None,
               progress_callback=None, limits=None, prewarm=None, diagnostic_id=None,
               head_hdf_attempt=None, expected_snapshot=None):
    """Parse once in a disposable child and return the loader's original shape."""
    if method not in IMPORT_METHODS:
        raise ValueError(f"unsupported importer operation: {method}")
    if cancel_check is None:
        cancel_check = _CANCEL_CHECK.get()
    if head_hdf_attempt is not None:
        if (method != "load_hdf" or limits is not None or expected_snapshot is None
                or not isinstance(head_hdf_attempt, HeadHdfAttempt)):
            raise ValueError("HEAD HDF attempt requires one source snapshot and its own limits")
        limits = head_hdf_attempt.limits
    limits = limits if limits is not None else default_limits()
    if not isinstance(limits, ImportLimits):
        raise TypeError("limits must be ImportLimits")
    if limits.max_output_bytes > limits.max_memory_bytes // 2:
        raise ValueError("import output budget must be at most half the memory budget")
    admitted_at = time.monotonic()
    while not _SLOT.acquire(timeout=.05):
        if _cancelled(cancel_check):
            raise ImportProcessError("cancelled", "已取消导入")
        if time.monotonic() - admitted_at >= limits.timeout_seconds:
            raise ImportProcessError("timeout", "等待导入资源超过时间预算", stage="等待读取资源")
    try:
        if _cancelled(cancel_check):
            raise ImportProcessError("cancelled", "已取消导入")
        return _run_import(method, path, dict(kwargs or {}), cancel_check,
                           progress_callback, limits, admitted_at, prewarm, diagnostic_id,
                           head_hdf_attempt, expected_snapshot)
    finally:
        _SLOT.release()


def _run_import(method, path, kwargs, cancel_check, progress_callback, limits, started,
                prewarm, diagnostic_id, head_hdf_attempt, expected_snapshot):
    setup_started = time.monotonic()
    from .import_transport import ImportTransportLimitError, read_import_result, write_import_result
    path = Path(path).expanduser().resolve()
    try:
        snapshot = source_snapshot(path)
    except OSError as exc:
        raise ImportProcessError("data_error", f"无法读取文件：{path.name}", detail=str(exc)) from exc
    request_id = uuid.uuid4().hex
    if head_hdf_attempt is not None and tuple(snapshot) != tuple(expected_snapshot):
        raise ImportProcessError("data_error", "源文件已更改，请重新打开", request_id=request_id)
    timing_enabled = os.environ.get(IMPORT_TIMINGS_ENV) == "1"
    with ExitStack() as resources, ExitStack() as worker:
        runtime = _runtime_identity()
        ready = (prewarm.claim(
            method, runtime, resources, worker, limits.cancel_grace_seconds,
            cancel_check=cancel_check,
        ) if prewarm is not None else None)
        if ready is None:
            root = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="tracelab-import-")))
        else:
            root, proc = ready
        try:
            write_import_result(kwargs, root / "arguments", request_id=request_id,
                                max_bytes=limits.max_output_bytes)
        except ImportTransportLimitError as exc:
            raise _resource_error(output_transfer_envelope(phase="arguments", label="arguments"),
                                  str(exc), detail=str(exc), stage="准备读取参数",
                                  request_id=request_id) from exc
        blf_guard = (method == "load_can_log" and isinstance(limits, BlfDecodeLimits)
                     and limits.reserve_bytes > 0)
        guard = None
        if blf_guard:
            guard, reserve = "blf", limits.reserve_bytes
        elif head_hdf_attempt is not None:
            guard, reserve = "head_hdf", head_hdf_attempt.reserve_bytes
        request_path = root / "request.json"
        stage = "启动读取进程"
        last_status = None
        status_reader = _StatusSnapshotReader(request_id)
        last_memory_check = float("-inf") if guard else started
        peak_rss = 0
        lowest_available = None
        stderr_path = root / "stderr.log"
        if _cancelled(cancel_check):
            raise ImportProcessError("cancelled", "已取消导入", stage=stage)
        if time.monotonic() - started >= limits.timeout_seconds:
            raise ImportProcessError("timeout", "等待或准备导入超过时间预算", stage=stage)
        process_started = time.monotonic()
        if guard:
            available = _available_memory_bytes()
            if blf_guard:
                limits = limits.before_start(available)
            receive = limits.max_output_bytes if blf_guard else head_hdf_attempt.receive_bytes
            _require_headroom(max(limits.max_memory_bytes, receive) + reserve,
                              stage=stage, request_id=request_id, available=available, guard=guard)
        # Parent-side monitoring metadata is not part of the worker wire protocol.
        request = {"schema": 1, "request_id": request_id, "method": method,
                   "path": str(path), "snapshot": snapshot,
                   "wait_for_admission": os.name == "nt",
                   "limits": {f.name: getattr(limits, f.name) for f in fields(ImportLimits)},
                   "runtime": runtime}
        if ready is None:
            request_path.write_text(json.dumps(request), encoding="utf-8")
            diagnostics = resources.enter_context(stderr_path.open("wb"))
            try:
                proc = _launch_worker(request_path, diagnostics)
            except OSError as exc:
                raise ImportProcessError("dependency_error", "无法启动读取进程", detail=str(exc)) from exc
            try:
                job = _admit_worker(proc, root)
            except OSError as exc:
                _reap_worker(proc, root, 0, None)
                raise ImportProcessError("dependency_error", "无法监督读取进程组", detail=str(exc)) from exc
            worker.callback(_reap_worker, proc, root, limits.cancel_grace_seconds, job)
        else:
            pending = request_path.with_suffix(".tmp")
            pending.write_text(json.dumps(request), encoding="utf-8")
            pending.replace(request_path)
        while proc.poll() is None:
            if _cancelled(cancel_check):
                raise ImportProcessError("cancelled", "已取消导入", stage=stage)
            now = time.monotonic()
            if now - started > limits.timeout_seconds:
                raise ImportProcessError("timeout", "文件读取超过时间预算，已停止", stage=stage)
            status = status_reader.read(root / "status.json", limits.max_manifest_bytes)
            if status is not None and status != last_status:
                if status.get("request_id") != request_id:
                    raise ImportProcessError("internal_error", "读取进程状态身份不匹配")
                stage = str(status.get("stage") or stage)
                if progress_callback is not None:
                    progress_callback(float(status.get("fraction", -1)), stage)
                last_status = status
            if now - last_memory_check >= .25:
                last_memory_check = now
                rss = (_windows_working_set(proc._handle)
                       if sys.platform == "win32" and guard
                       else _rss_bytes(proc.pid))
                if guard:
                    available = _available_memory_bytes()
                    if proc.poll() is not None:
                        break  # exit and outcome win over a failed working-set lookup
                    if rss is None:
                        raise _resource_error(
                            ImportResourceError(
                                f"{guard} working set", resource_kind=f"{guard}_monitor_unavailable",
                                phase=stage, estimate_basis="live_memory",
                            ).to_envelope(),
                            "无法读取进程工作集，已停止本次尝试", stage=stage,
                            detail=f"working_set=None available={available}", request_id=request_id,
                        )
                    _require_headroom(reserve, stage=stage, request_id=request_id,
                                      available=available, guard=guard, rss=rss)
                    lowest_available = (available if lowest_available is None
                                        else min(lowest_available, available))
                peak_rss = max(peak_rss, rss or 0)
                if rss is not None and rss > limits.max_memory_bytes:
                    raise _resource_error(
                        worker_memory_envelope(requested=rss, limit=limits.max_memory_bytes, phase=stage),
                        "文件读取超过内存预算，已停止", stage=stage,
                        detail=f"RSS {rss} > {limits.max_memory_bytes}",
                        request_id=request_id,
                    )
                stderr_size = stderr_path.stat().st_size
                if stderr_size > limits.max_manifest_bytes:
                    raise _resource_error(
                        diagnostic_output_envelope(
                            requested=stderr_size, limit=limits.max_manifest_bytes, phase=stage),
                        "读取进程诊断输出超过预算", stage=stage,
                        detail=f"stderr {stderr_size} > {limits.max_manifest_bytes}",
                        request_id=request_id,
                    )
            # Wait returns as soon as the child exits. Cancel and memory checks
            # still run at least every 25 ms; a fixed sleep would add that
            # whole slice after a fast file had already finished.
            try:
                proc.wait(timeout=0.025)
            except subprocess.TimeoutExpired:
                pass
        proc.wait()
        child_exited = time.monotonic()
        worker.close()
        if _cancelled(cancel_check):
            raise ImportProcessError("cancelled", "已取消导入", stage=stage)
        outcome = _read_json(root / "outcome.json", limits.max_manifest_bytes)
        if outcome is not None and outcome.get("request_id") != request_id:
            raise ImportProcessError("internal_error", "导入结果身份不匹配", stage=stage)
        if proc.returncode != 0 or outcome is None or outcome.get("state") != "complete":
            with stderr_path.open("rb") as stream:
                stream.seek(max(0, stderr_path.stat().st_size - 8192))
                tail = stream.read(8192).decode("utf-8", errors="replace")
            native_exit = proc.returncode < 0 or "Fatal Python error:" in tail or (
                os.name == "nt" and proc.returncode & 0xC0000000 == 0xC0000000
            )
            code = "native_crash" if native_exit else (outcome or {}).get("code", "internal_error")
            detail, truncated = clamp_resource_detail(str((outcome or {}).get("detail") or tail))
            message = str((outcome or {}).get("message") or
                          f"读取进程异常结束（退出码 {proc.returncode}），此文件未导入")
            facts = None
            if code == "resource_limit":
                raw_resource = outcome.get("resource") if isinstance(outcome, dict) else None
                facts = parse_resource_envelope(raw_resource)
            logger.error("Import %s failed: method=%s path=%s code=%s exit=%s stage=%s runtime=%s %s",
                         request_id, method, path, code, proc.returncode, stage,
                         (outcome or {}).get("reader_runtime", request["runtime"]), detail)
            if peak_rss:
                # A Windows venv launcher can delegate decoding to a descendant.
                scope = ("直接子进程工作集采样峰值（不含后代进程）" if blf_guard
                         else "已采样的工作集峰值")
                detail = f"{detail}\n{scope}：{peak_rss:,} bytes"
            raise ImportProcessError(code, message, stage=stage, detail=detail,
                                     returncode=proc.returncode, resource=facts,
                                     request_id=request_id, detail_truncated=truncated,
                                     source=tuple(snapshot),
                                     path=(outcome or {}).get("dbc_path") or None,
                                     dbc_conflicts=(outcome or {}).get("dbc_conflicts"))
        mdf_runtime = outcome.get("reader_runtime", {}).get("asammdf", {})
        if mdf_runtime.get("asammdf_reviewed") is False:
            logger.warning("Import %s used unreviewed asammdf %s; array_factor_fix=%s",
                           request_id, mdf_runtime["version"], mdf_runtime.get("array_factor_fix"))
        if mdf_runtime.get("array_factor_fix") == "unavailable":
            logger.warning("Import %s: asammdf %s array stride API needs TraceLab review",
                           request_id, mdf_runtime["version"])
        try:
            current_snapshot = source_snapshot(path)
        except OSError as exc:
            raise ImportProcessError("data_error", "读取期间源文件已不可用", detail=str(exc), stage=stage) from exc
        if current_snapshot != snapshot:
            raise ImportProcessError("data_error", "读取期间源文件发生变化，请重新打开", stage=stage)
        receive_started = time.monotonic()
        if progress_callback is not None:
            progress_callback(-1, "校验并接收读取结果")
        if guard:
            _require_headroom(receive + reserve, stage="校验并接收读取结果",
                              request_id=request_id, available=_available_memory_bytes(), guard=guard)
        try:
            value = read_import_result(root / "result", request_id=request_id,
                                       max_bytes=limits.max_output_bytes)
        except ImportResourceError as exc:
            raise _resource_error(exc.to_envelope(), str(exc), detail=str(exc), stage=stage,
                                  request_id=request_id) from exc
        except ImportTransportLimitError as exc:
            raise _resource_error(output_transfer_envelope(phase="result", label="result"),
                                  str(exc), detail=str(exc), stage=stage,
                                  request_id=request_id) from exc
        except (OSError, ValueError) as exc:
            raise ImportProcessError("internal_error", "读取结果不完整或超过预算", detail=str(exc)) from exc
        if head_hdf_attempt is not None:
            if _cancelled(cancel_check):
                raise ImportProcessError("cancelled", "已取消导入", stage=stage, request_id=request_id)
            logger.info("Import %s HEAD HDF attempt worker_peak=%d min_available=%s memory=%d "
                        "output=%d receive=%d reserve=%d", request_id, peak_rss, lowest_available,
                        limits.max_memory_bytes, limits.max_output_bytes,
                        head_hdf_attempt.receive_bytes, head_hdf_attempt.reserve_bytes)
        if timing_enabled:
            received = time.monotonic()
            try:
                sizes = [entry.stat().st_size for entry in (root / "result").iterdir()]
            except OSError:
                sizes = []
            logger.info(
                "Import timing gui_request=%s worker_request=%s method=%s warm=%s "
                "queue_ms=%.1f setup_ms=%.1f child_ms=%.1f close_ms=%.1f receive_ms=%.1f "
                "output_bytes=%d output_files=%d status_read_conflicts=%d worker_timings_ms=%s",
                diagnostic_id, request_id, method, ready is not None,
                (setup_started - started) * 1000, (process_started - setup_started) * 1000,
                (child_exited - process_started) * 1000,
                (receive_started - child_exited) * 1000, (received - receive_started) * 1000,
                sum(sizes), len(sizes), status_reader.conflicts, outcome.get("timings_ms", {}),
            )
        if progress_callback is not None:
            progress_callback(1.0, "读取完成")
        return value
