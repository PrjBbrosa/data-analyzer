"""Hidden, non-GUI parser child. A completed result is published exactly once.

Started with ``request.json`` it parses one file and exits. Started with
``warmup.json`` it loads pandas and asammdf, reports ready, and then parses one
request after another, each in its own numbered directory. While nothing is
requested it loads the libraries of the other formats. It exits after any
request that did not complete, when told to stop, and when its parent is gone.
Between the scan and the decode of a CAN log it keeps the frames
(``can_scan_cache``); a process started for one request never does.
"""
from __future__ import annotations

import faulthandler
from contextlib import nullcontext
import errno
import gc
import importlib
import inspect
import json
import logging
import os
from pathlib import Path
import sys
import time
import traceback
from typing import NoReturn

from .import_limits import (
    MAX_RESOURCE_DETAIL_CHARS, MAX_RESOURCE_MESSAGE_CHARS, ImportLimits,
    ImportResourceError, budget_context, envelope_for_known_resource,
    output_transfer_envelope,
)
from .import_process import (CAN_LOG_METHODS, IMPORT_METHODS, IMPORT_TIMINGS_ENV,
                             MDF_IMPORT_METHODS, _darwin_working_set, _read_json, _rss_bytes,
                             _runtime_identity, _windows_working_set, read_published,
                             source_snapshot)
from .import_workspace import DIRECTORY_PREFIX, share_directory

# Readers call cancel_check / progress per line or frame (millions of times
# for a large ASC). A stat of the cancel file costs microseconds, so polling
# it on every call dominated the read; a cooperative stop within this
# interval is far inside the broker's forced-reap grace.
CANCEL_POLL_SECONDS = .02

# What the resident reader loads after it reported ready, one entry at a time.
# A request that needs an entry earlier loads it itself.
_LATER_LIBRARIES = (
    ("tabular", ("mf4_analyzer.io.csv_format", "mf4_analyzer.io.ascii_format",
                 "mf4_analyzer.io.tabular_data")),
    ("wwt", ("mf4_analyzer.io.wwt_document",)),
    ("zfd", ("mf4_analyzer.io.zfd_format",)),
    ("mat", ("scipy.io", "mf4_analyzer.io.mat_format")),
    ("hdf", ("h5py", "mf4_analyzer.io.head_hdf")),
    ("tdms", ("nptdms",)),
    ("excel", ("openpyxl",)),
    ("audio_video", ("av",)),
    ("can", ("mf4_analyzer.io.blf_format", "mf4_analyzer.io.can_columns",
             "mf4_analyzer.io.can_decode", "cantools")),
)
# How often an idle reader looks for the next request: often while the person is
# still opening files, less often once the window has been left alone.
_BUSY_POLL_SECONDS = .005
_BUSY_SECONDS = 30.0
_IDLE_POLL_SECONDS = .025
# Collect cyclic garbage only after a file that visibly left something behind.
_COLLECT_GROWTH_BYTES = 64 * 1024**2


class _Cancelled(Exception):
    pass


def _is_reader_data_error(exc, method):
    """Only known parser-domain failures; never import a decoder for diagnosis."""
    if isinstance(exc, (ValueError, OSError, EOFError)):
        return True
    origin = exc.__traceback__
    while origin is not None and origin.tb_next is not None:
        origin = origin.tb_next
    frame = origin.tb_frame if origin is not None else None
    origin_module = frame.f_globals.get("__name__") if frame is not None else None
    zip_module = sys.modules.get("zipfile")
    bad_zip = getattr(zip_module, "BadZipFile", None)
    if (method in {"load_excel", "preview_table", "load_table"} and bad_zip is not None
            and isinstance(exc, bad_zip) and origin_module == "zipfile"):
        return True
    module = sys.modules.get("asammdf.blocks.utils")
    mdf_error = getattr(module, "MdfException", None)
    if mdf_error is not None and isinstance(exc, mdf_error):
        return True
    adapters = sys.modules.get("mf4_analyzer.io.source_adapters")
    unavailable = getattr(adapters, "SourceUnavailableError", None)
    return bool(unavailable is not None and isinstance(exc, unavailable)
                and exc.__cause__ is not None and _is_reader_data_error(exc.__cause__, method))


def _dbc_input_error_code(exc):
    """Return the specific code for a DBC choice problem, else ``None``.

    Reads the class from ``sys.modules`` only: a child that never loaded
    the DBC layer cannot have raised it.
    """
    module = sys.modules.get("mf4_analyzer.io.dbc_set")
    error = getattr(module, "DbcInputError", None)
    if error is not None and isinstance(exc, error):
        return exc.code
    return None


def _reader_runtime():
    """Report already-loaded decoders only; diagnostics never import another one."""
    facts = {"python": sys.version.split()[0], "executable": sys.executable}
    for name in ("asammdf", "numpy", "scipy", "h5py", "av", "nptdms", "pandas"):
        module = sys.modules.get(name)
        if module is not None:
            facts[name] = {"version": str(getattr(module, "__version__", "unknown")),
                           "path": str(getattr(module, "__file__", "unknown"))}
    if "asammdf" in facts:
        from .asammdf_compat import array_factor_status, is_reviewed

        mdf = facts["asammdf"]
        mdf["asammdf_reviewed"] = is_reviewed(mdf["version"])
        mdf["array_factor_fix"] = array_factor_status()
    return facts


def _publish(path, payload):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def _skip_python_can_mf4_writer():
    """Keep ``import cantools`` from loading asammdf in a CAN import child.

    cantools always imports its ``tester``, which imports python-can, whose
    ``can.io.mf4`` writer imports asammdf if it is installed: about 1.3 s
    per child on Windows, for a writer nothing here uses. python-can treats
    asammdf as optional (``ImportError`` disables only its MF4 IO). A child
    started for this one request exits after it, so marking asammdf absent is
    confined to it. The resident reader loads asammdf before anything else and
    is left alone; if that failed, it does not accept MDF files anyway.
    """
    if "asammdf" not in sys.modules and "can" not in sys.modules:
        sys.modules["asammdf"] = None


def _dispatch(method, path, kwargs, progress, cancel_check=None):
    if method in CAN_LOG_METHODS:
        _skip_python_can_mf4_writer()
    from .loader import DataLoader
    if method == "probe_mdf":
        from .source_adapters import SourceAdapterRegistry, _probe_mdf
        adapter = SourceAdapterRegistry.default().adapter_for(path)
        return _probe_mdf(str(path), adapter)
    if method == "estimate_import_memory":
        read_method = kwargs.pop("read_method", None)
        if read_method in {"load_mf4", "load_mf4_native"} and not kwargs:
            return DataLoader.estimate_mf4_memory(str(path), native=read_method == "load_mf4_native")
        if read_method == "load_csv" and set(kwargs) <= {"sampling_rate"}:
            return DataLoader.load_csv(str(path), _estimate_memory=True, **kwargs)
        if read_method == "load_ascii" and not kwargs:
            return DataLoader.load_ascii(str(path), _estimate_memory=True)
        if read_method == "load_tdms" and not kwargs:
            return DataLoader.estimate_tdms_memory(str(path))
        raise ValueError("unsupported import memory estimate")
    function = getattr(DataLoader, method)
    params = inspect.signature(function).parameters
    if "progress_callback" in params:
        kwargs["progress_callback"] = progress
    if "cancel_check" in params and cancel_check is not None:
        # Readers that poll cancel_check stop between batches; progress
        # callbacks are best-effort and may swallow the cancel signal.
        kwargs["cancel_check"] = cancel_check
    if method == "load_hdf":
        kwargs["_supervised"] = True
    if method == "probe_can_summary":
        if "summary" not in kwargs:
            raise ValueError("CAN log summary missing from import request")
        return function(kwargs.pop("summary"), **kwargs)
    return function(str(path), **kwargs)


def _initialize_runtime(runtime):
    # Bootstrap remains Qt-free and retains modular DLL/search-path leases.
    from mf4_analyzer.app import bootstrap_extension_runtime
    if runtime is None:
        bootstrap_extension_runtime()
    else:
        bootstrap_extension_runtime(app_root=Path(runtime["app_root"]),
                                    use_extensions=runtime["mode"] == "modular")
        if _runtime_identity() != runtime:
            raise ImportError("读取进程的依赖组件与主程序不一致")


def _own_working_set():
    if sys.platform == "win32":
        return _windows_working_set(-1)
    if sys.platform == "darwin":
        return _darwin_working_set(os.getpid())
    return _rss_bytes(os.getpid())


def _parent_watch(parent_pid):
    """Return a check for a dead parent. On Windows the Job ends this process."""
    if os.name == "nt":
        return lambda: False
    parent = os.getppid()
    # A parent that died before this line has already been replaced by init.
    lost = parent == 1 and parent_pid != 1
    return lambda: lost or os.getppid() != parent


def _warm(root, runtime, parent_pid):
    """Load pandas and asammdf, report ready, then serve requests."""
    started = time.monotonic()
    parent_gone = _parent_watch(parent_pid)
    for name in ("ready.json", "ready.tmp"):
        if (root / name).exists() or (root / name).is_symlink():
            return 2
    if sys.platform == "win32" and not _wait_for_file(root, "admitted", 30):
        return 2
    try:
        from . import import_transport  # noqa: F401 - preload NumPy transport
        from .loader import ensure_mdf

        _initialize_runtime(runtime)
        import pandas  # noqa: F401 - preload a parser dependency
        imports_finished = time.monotonic()
    except (ImportError, OSError):
        with (root / "stderr.log").open("a", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
        return 1
    methods = set(IMPORT_METHODS)
    decoder_ms = None
    try:
        ensure_mdf()
        decoder_ms = round((time.monotonic() - imports_finished) * 1000, 1)
    except (ImportError, OSError):
        # The other formats still use this process when MDF is unavailable.
        methods -= MDF_IMPORT_METHODS
        methods.discard("probe_mdf")
        with (root / "stderr.log").open("a", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
    baseline = _own_working_set()
    _publish(root / "ready.json", {
        "runtime": runtime,
        "bootstrap_ms": round((imports_finished - started) * 1000, 1),
        "mdf_dependency_ms": decoder_ms,
        "pandas_loaded": "pandas" in sys.modules,
        "methods": sorted(methods),
    })
    return _serve(root, runtime, methods, baseline, parent_gone)


class _LaterLibraries:
    """The other formats' libraries, loaded one at a time between requests."""

    def __init__(self, root):
        self._root = root
        self._pending = list(_LATER_LIBRARIES)
        self._loaded_ms = {}
        self._missing = {}

    def load_one(self):
        """Load the next entry; return its growth in bytes, or ``None`` when done."""
        if not self._pending:
            return None
        name, modules = self._pending.pop(0)
        before, started = _own_working_set(), time.monotonic()
        try:
            if name == "can":
                _skip_python_can_mf4_writer()
            for module in modules:
                importlib.import_module(module)
            self._loaded_ms[name] = round((time.monotonic() - started) * 1000, 1)
        except (ImportError, OSError, AttributeError, RuntimeError, ValueError) as exc:
            # An optional library: missing, or built for another version of its
            # own dependencies. A file that needs it gets the real error. Not
            # in stderr.log: a request sent meanwhile would quote it.
            self._missing[name] = f"{type(exc).__name__}: {exc}"[:500]
        if not self._pending:
            _publish(self._root / "loaded.json",
                     {"loaded_ms": self._loaded_ms, "missing": self._missing})
            # The libraries stay for good. Collections while a file is parsed
            # need not walk their objects again.
            gc.collect()
            gc.freeze()
        after = _own_working_set()
        return max(0, after - before) if before and after else 0


def _serve(root, runtime, methods, baseline, parent_gone):
    """Parse requests in order. Any request that did not complete ends the process."""
    from .can_scan_cache import CanScanCache
    from .resident_reader import ENOUGH_MEMORY_BYTES

    number = 1
    scan_cache = CanScanCache(min_available_bytes=ENOUGH_MEMORY_BYTES)
    libraries = _LaterLibraries(root)
    busy_until = time.monotonic() + _BUSY_SECONDS
    while not os.path.exists(root / "cancel") and not parent_gone():
        request_path = root / f"{DIRECTORY_PREFIX}{number}" / "request.json"
        if os.path.exists(request_path):
            code = _parse_request(request_path, warmed=True, runtime=runtime, methods=methods,
                                  baseline=baseline, scan_cache=scan_cache)
            if code:
                # Also without an outcome, for an unreadable or invalid
                # request: the parent sees the exit instead of waiting.
                return code
            number += 1
            current = _own_working_set()
            if baseline and current and current - baseline > _COLLECT_GROWTH_BYTES:
                gc.collect()
            busy_until = time.monotonic() + _BUSY_SECONDS
            continue
        if scan_cache.expire():
            gc.collect()
        grown = libraries.load_one()
        if grown is not None:
            # Libraries belong to the baseline, whatever a file leaves does not.
            baseline = baseline + grown if baseline else baseline
            continue
        time.sleep(_BUSY_POLL_SECONDS if time.monotonic() < busy_until else _IDLE_POLL_SECONDS)
    return 0


def _wait_for_file(root, name, seconds):
    deadline = time.monotonic() + seconds
    while not (root / "cancel").exists() and time.monotonic() < deadline:
        if (root / name).is_file():
            return True
        time.sleep(.01)
    return False


def main(request_path):
    request_path = Path(request_path)
    in_use = share_directory(request_path.parent)
    try:
        if request_path.name != "warmup.json":
            return _parse_request(request_path)
        return _warm_main(request_path)
    finally:
        if in_use is not None:
            in_use.close()


def _warm_main(request_path):
    if request_path.is_symlink() or request_path.parent.is_symlink():
        return 2
    root = request_path.resolve().parent
    if not root.name.startswith(DIRECTORY_PREFIX):
        return 2
    config = _read_json(request_path, 65536)
    if (config is None or set(config) != {"runtime", "parent_pid"}
            or type(config["parent_pid"]) is not int):
        return 2
    return _warm(root, config["runtime"], config["parent_pid"])


def _parse_request(request_path, *, warmed=False, runtime=None, methods=None, baseline=None,
                   scan_cache=None):
    request_path = Path(request_path)
    if request_path.is_symlink() or request_path.parent.is_symlink():
        return 2
    request_path = request_path.resolve()
    root = request_path.parent
    # The broker creates a private directory; the worker only writes fixed
    # children, never an arbitrary output path supplied in JSON.
    if request_path.name != "request.json" or not root.name.startswith(DIRECTORY_PREFIX):
        return 2
    try:
        # A new process is started after its request was written; a waiting one
        # can be a moment too early for Windows.
        request = (read_published(lambda: _read_json(request_path, 1024 * 1024)) if warmed
                   else _read_json(request_path, 1024 * 1024))
    except (OSError, RuntimeError):
        return 2
    if request is None or request.get("schema") != 1:
        return 2
    request_id = request.get("request_id")
    if (not isinstance(request_id, str) or len(request_id) != 32
            or any(char not in "0123456789abcdef" for char in request_id)):
        return 2
    if request.get("method") not in IMPORT_METHODS:
        return 2
    try:
        limits = ImportLimits(**request["limits"])
        path = Path(request["path"])
    except (KeyError, TypeError, ValueError):
        return 2
    if any((root / name).is_symlink() for name in
           ("status.json", "status.tmp", "outcome.json", "outcome.tmp", "arguments", "result")):
        return 2
    if path.resolve().is_relative_to(root):
        return 2
    outcome = {"request_id": request_id, "state": "failed"}
    timing_enabled = os.environ.get(IMPORT_TIMINGS_ENV) == "1"
    timings = {}
    previous = time.monotonic()

    def mark(name):
        nonlocal previous
        if timing_enabled:
            now = time.monotonic()
            timings[name] = round((now - previous) * 1000, 1)
            previous = now

    last_progress = [0.0]

    cancel_polled = [float("-inf")]

    def cancel_requested():
        now = time.monotonic()
        if now - cancel_polled[0] < CANCEL_POLL_SECONDS:
            return False
        cancel_polled[0] = now
        return (root / "cancel").exists()

    def progress(current=0, total=0, phase="读取数据"):
        if cancel_requested():
            raise _Cancelled()
        now = time.monotonic()
        if now - last_progress[0] < .1:
            return
        last_progress[0] = now
        fraction = min(.99, max(0.0, float(current) / total)) if total else -1.0
        try:
            _publish(root / "status.json", {"request_id": request_id,
                     "stage": str(phase), "fraction": fraction})
        except PermissionError as exc:
            # A Windows reader can momentarily hold status.json without
            # delete sharing. The next snapshot can replace this optional
            # update. Arguments, outcome and payload still fail on I/O errors.
            if getattr(exc, "winerror", None) not in {5, 32, 33}:
                raise
            if timing_enabled:
                timings["status_publish_conflicts"] = timings.get("status_publish_conflicts", 0) + 1

    def cancelled():
        if cancel_requested():
            raise _Cancelled()
        return False

    from .import_transport import ImportTransportLimitError, read_import_result, write_import_result
    diagnostics = None
    operation = "initialization"
    try:
        # The resident process keeps one log for its lifetime, so a crash
        # report goes to the request it belongs to.
        diagnostics = ((root / "stderr.log").open("ab") if warmed or sys.stderr is None
                       else None)
        faulthandler.enable(file=diagnostics if diagnostics is not None else sys.stderr)
        if request.get("wait_for_admission"):
            deadline = time.monotonic() + limits.timeout_seconds
            while not (root / "admitted").exists():
                if (root / "cancel").exists():
                    raise _Cancelled()
                if time.monotonic() >= deadline:
                    raise TimeoutError("读取进程未获监督授权")
                time.sleep(.01)
        progress(phase="初始化读取器")
        mark("transport_and_admission")
        if warmed:
            if request["method"] not in methods or request.get("runtime") != runtime:
                raise ImportError("候命读取进程与导入请求不匹配")
        else:
            _initialize_runtime(request.get("runtime"))
        mark("runtime")
        operation = "source"
        if source_snapshot(path) != request["snapshot"]:
            raise ValueError("读取开始前源文件发生变化")
        operation = "arguments"
        kwargs = read_published(lambda: read_import_result(
            root / "arguments", request_id=request_id, max_bytes=limits.max_output_bytes))
        if not isinstance(kwargs, dict):
            raise ValueError("invalid importer arguments")
        serving = (nullcontext() if scan_cache is None
                   else scan_cache.request(request["method"], path, request["snapshot"]))
        with budget_context(limits), serving:
            progress(phase="读取数据")
            operation = "parse"
            mark("arguments_and_snapshot")
            if timing_enabled and request["method"] in MDF_IMPORT_METHODS:
                from .loader import ensure_mdf
                ensure_mdf()
                mark("mdf_dependency")
            result = _dispatch(request["method"], path, kwargs, progress, cancelled)
            mark("parse_and_alignment")
            if (root / "cancel").exists():
                raise _Cancelled()
            operation = "source"
            if source_snapshot(path) != request["snapshot"]:
                raise ValueError("读取期间源文件发生变化")
            progress(phase="交接读取结果")
            operation = "transfer"
            write_import_result(result, root / "result", request_id=request_id,
                                max_bytes=limits.max_output_bytes,
                                packed_arrays=True)
            mark("write_result_and_snapshot")
        outcome["state"] = "complete"
        code = 0
    except _Cancelled:
        outcome.update(code="cancelled", message="已取消导入", detail="")
        code = 1
    except Exception as exc:
        # This is the process boundary, not a per-channel recovery blanket.
        # Unexpected failures remain internal_error with their full traceback.
        envelope = None
        if isinstance(exc, ImportResourceError):
            kind = "resource_limit"
            envelope = envelope_for_known_resource(exc, phase=operation)
        elif isinstance(exc, ImportTransportLimitError):
            kind = "resource_limit"
            envelope = output_transfer_envelope(phase=operation or "transfer")
        elif isinstance(exc, MemoryError):
            kind = "resource_limit"
            envelope = envelope_for_known_resource(exc, phase=operation)
        elif isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            kind = "resource_limit"
            envelope = envelope_for_known_resource(exc, phase=operation)
        elif isinstance(exc, ImportError):
            kind = "dependency_error"
        elif isinstance(exc, TimeoutError):
            kind = "timeout"
        elif (dbc_code := _dbc_input_error_code(exc)) is not None:
            # A DBC the user chose cannot be read or is ambiguous for this
            # log: the GUI offers another choice (multi-DBC plan T2).
            kind = dbc_code
        elif operation in {"parse", "source"} and _is_reader_data_error(exc, request["method"]):
            kind = "data_error"
        else:
            kind = "internal_error"
        detail = traceback.format_exc()
        if len(detail) > MAX_RESOURCE_DETAIL_CHARS:
            detail = detail[-MAX_RESOURCE_DETAIL_CHARS:]
        outcome.update(code=kind, message=str(exc)[:MAX_RESOURCE_MESSAGE_CHARS], detail=detail)
        if kind in ("dbc_input_error", "dbc_conflict", "dbc_changed") and getattr(exc, "path", None):
            # The DBC file at fault, so the choice dialog marks its row.
            outcome["dbc_path"] = str(exc.path)[:4096]
        if kind == "dbc_conflict" and getattr(exc, "conflicts", None):
            # Bounded list for the dialog and its "skip these messages" offer.
            from mf4_analyzer.io.dbc_set import conflict_report
            outcome["dbc_conflicts"] = conflict_report(exc.conflicts)
        if kind == "resource_limit" and envelope is not None:
            outcome["resource"] = envelope
        code = 1
    if timing_enabled:
        outcome["timings_ms"] = timings
    outcome["reader_runtime"] = _reader_runtime()
    if baseline is not None:
        outcome["reader_baseline_bytes"] = baseline
    if scan_cache is not None:
        outcome["reader_held_bytes"] = scan_cache.held_bytes
    if diagnostics is not None:
        # Before the outcome: the parent deletes this directory as soon as it
        # has the result, and Windows does not delete a file that is open.
        faulthandler.disable()
        diagnostics.close()
    _publish(root / "outcome.json", outcome)
    return code


def exit_after_publish(code: int) -> NoReturn:
    """Exit at the entry point after main has returned and closed task files.

    The OS releases runtime LockFileEx leases. The child does not configure
    project diagnostics, and the standard streams and logging are flushed here.
    Keep this out of main: tests and probes also call main in their own process.
    """
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.flush()
    logging.shutdown()
    faulthandler.disable()
    os._exit(int(code))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(2)
    exit_after_publish(main(sys.argv[1]))
