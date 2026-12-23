"""Real supervised children fail without killing or blocking their caller."""
from dataclasses import replace
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from types import ModuleType

import pytest

from mf4_analyzer.io.import_limits import default_limits
from mf4_analyzer.io.import_process import ImportProcessError, run_import


def _csv(tmp_path):
    path = tmp_path / "测量 data.csv"
    path.write_text("Time,signal\n0,1\n0.1,2\n0.2,3\n")
    return path


def test_real_csv_round_trip_and_source_unchanged(tmp_path):
    path = _csv(tmp_path)
    before = path.read_bytes()
    frame, channels, units = run_import("load_csv", path)
    assert frame["signal"].tolist() == [1, 2, 3]
    assert frame["Time"].tolist() == [0, .1, .2]
    assert path.read_bytes() == before


def test_windows_progress_sharing_conflict_keeps_import_result(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    script = '''
import sys
from mf4_analyzer.io import import_worker as worker
publish = worker._publish
def conflict(path, payload):
    if path.name == "status.json":
        error = PermissionError("Windows denied replacement of an open file")
        error.winerror = 5
        raise error
    return publish(path, payload)
worker._publish = conflict
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", script, str(request)])
    frame, channels, _ = run_import("load_csv", _csv(tmp_path))
    assert channels == ["Time", "signal"]
    assert frame["signal"].tolist() == [1, 2, 3]


def _windows_error(winerror):
    error = PermissionError(13, "injected Windows file conflict")
    error.winerror = winerror
    return error


def _lock_parent_status_reads(monkeypatch, decide):
    """Parent-side reads of status.json raise ``decide(n)`` (n counts from 1)."""
    from mf4_analyzer.io import import_process as process

    real_read = process._read_json
    reads = []

    def read(path, max_bytes):
        if Path(path).name == "status.json":
            reads.append(path)
            error = decide(len(reads))
            if error is not None:
                raise error
        return real_read(path, max_bytes)

    monkeypatch.setattr(process, "_read_json", read)
    return reads


def _slow_child(monkeypatch, delay):
    """The real worker, started after ``delay`` seconds; requests are recorded."""
    from mf4_analyzer.io import import_process as process

    requests = []
    script = ("import sys, time; time.sleep(float(sys.argv[2])); "
              "from mf4_analyzer.io import import_worker as w; raise SystemExit(w.main(sys.argv[1]))")

    def command(request):
        requests.append(request)
        return [sys.executable, "-c", script, str(request), str(delay)]

    monkeypatch.setattr(process, "_worker_command", command)
    return requests


@pytest.mark.parametrize("winerror", [32, 33])
@pytest.mark.parametrize("locked_reads", [1, None])
def test_parent_progress_read_conflict_keeps_import_result(tmp_path, monkeypatch, winerror, locked_reads):
    """A sharing conflict on the optional progress file never aborts the import."""
    _slow_child(monkeypatch, .2)
    reads = _lock_parent_status_reads(monkeypatch, lambda n: (
        _windows_error(winerror) if locked_reads is None or n <= locked_reads else None))
    frame, channels, _ = run_import("load_csv", _csv(tmp_path))
    assert channels == ["Time", "signal"]
    assert frame["signal"].tolist() == [1, 2, 3]
    assert frame["Time"].tolist() == [0, .1, .2]
    assert len(reads) >= (1 if locked_reads == 1 else 2)


def test_parent_progress_access_denied_is_absorbed_only_briefly(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    _slow_child(monkeypatch, .2)
    _lock_parent_status_reads(monkeypatch, lambda n: _windows_error(5) if n <= 3 else None)
    assert run_import("load_csv", _csv(tmp_path))[0]["signal"].tolist() == [1, 2, 3]

    monkeypatch.setattr(process, "_STATUS_DENIED_GRACE_SECONDS", .05)
    requests = _slow_child(monkeypatch, 60)
    _lock_parent_status_reads(monkeypatch, lambda n: _windows_error(5))
    started = time.monotonic()
    with pytest.raises(PermissionError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), cancel_grace_seconds=.1))
    assert caught.value.winerror == 5
    assert requests and not requests[0].parent.exists()
    assert time.monotonic() - started < 5


def _crt_access_denied():
    """What ``open()`` raises on Windows while the file is being replaced.

    The C runtime maps the failure to ``errno=EACCES`` and sets no
    ``winerror`` at all (measured 2026-12-10).
    """
    return PermissionError(13, "Permission denied")


def test_parent_progress_crt_access_denied_keeps_import_result(tmp_path, monkeypatch):
    """errno-only EACCES (no winerror) is the real Windows replace race."""
    from mf4_analyzer.io import import_process as process

    _slow_child(monkeypatch, .2)
    reads = _lock_parent_status_reads(
        monkeypatch, lambda n: _crt_access_denied() if n <= 3 else None)
    readers = []
    real_reader = process._StatusSnapshotReader

    def recording_reader(request_id):
        reader = real_reader(request_id)
        readers.append(reader)
        return reader

    monkeypatch.setattr(process, "_StatusSnapshotReader", recording_reader)
    frame, channels, _ = run_import("load_csv", _csv(tmp_path))
    assert channels == ["Time", "signal"]
    assert frame["signal"].tolist() == [1, 2, 3]
    assert frame["Time"].tolist() == [0, .1, .2]
    assert len(reads) >= 4
    assert [reader.conflicts for reader in readers] == [3]


def test_parent_progress_persistent_crt_access_denied_surfaces_after_grace(tmp_path, monkeypatch):
    """A genuine ACL fault looks the same, so it is absorbed only briefly."""
    from mf4_analyzer.io import import_process as process

    monkeypatch.setattr(process, "_STATUS_DENIED_GRACE_SECONDS", .05)
    requests = _slow_child(monkeypatch, 60)
    _lock_parent_status_reads(monkeypatch, lambda n: _crt_access_denied())
    started = time.monotonic()
    with pytest.raises(PermissionError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), cancel_grace_seconds=.1))
    assert caught.value.errno == 13
    assert getattr(caught.value, "winerror", None) is None
    assert requests and not requests[0].parent.exists()
    assert time.monotonic() - started < 5


def test_parent_progress_unrelated_permission_error_stays_visible(tmp_path, monkeypatch):
    requests = _slow_child(monkeypatch, 60)
    reads = _lock_parent_status_reads(monkeypatch, lambda n: PermissionError(1, "not permitted"))
    with pytest.raises(PermissionError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), cancel_grace_seconds=.1))
    assert getattr(caught.value, "winerror", None) is None
    assert caught.value.errno == 1
    assert len(reads) == 1
    assert requests and not requests[0].parent.exists()


def test_prewarm_ready_read_absorbs_crt_access_denied(tmp_path, monkeypatch):
    """ready.json is also published by os.replace; the race must not kill prewarm."""
    from mf4_analyzer.io import import_process as process

    real_read = process._read_json
    ready_reads = []

    def read(path, max_bytes):
        if Path(path).name == "ready.json":
            ready_reads.append(path)
            if len(ready_reads) <= 3:
                raise _crt_access_denied()
        return real_read(path, max_bytes)

    monkeypatch.setattr(process, "_read_json", read)
    prewarm = process.MdfImportPrewarm()
    try:
        prewarm.start(preload_mdf=False)
        deadline = time.monotonic() + 15
        while prewarm._ready is None and prewarm.running and time.monotonic() < deadline:
            time.sleep(.01)
        assert prewarm._ready is not None
        assert len(ready_reads) >= 4
        frame, _, _ = run_import("load_csv", _csv(tmp_path), prewarm=prewarm)
        assert frame["signal"].tolist() == [1, 2, 3]
    finally:
        prewarm.close()
        prewarm._thread.join(timeout=10)
        assert not prewarm.running


def test_cancel_during_progress_conflict_reaps_child(tmp_path, monkeypatch):
    requests = _slow_child(monkeypatch, 60)
    reads = _lock_parent_status_reads(monkeypatch, lambda n: _windows_error(32))
    started = time.monotonic()
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), cancel_grace_seconds=.1),
                   cancel_check=lambda: len(reads) >= 3)
    assert caught.value.code == "cancelled"
    assert requests and not requests[0].parent.exists()
    assert time.monotonic() - started < 5
    # The next file still opens normally after the cancelled one.
    monkeypatch.undo()
    assert run_import("load_csv", _csv(tmp_path))[0]["signal"].tolist() == [1, 2, 3]


def test_progress_conflict_tolerance_does_not_reach_final_outcome(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    _lock_parent_status_reads(monkeypatch, lambda n: _windows_error(32))
    real_read = process._read_json

    def read(path, max_bytes):
        if Path(path).name == "outcome.json":
            raise _windows_error(32)
        return real_read(path, max_bytes)

    monkeypatch.setattr(process, "_read_json", read)
    with pytest.raises(PermissionError):
        run_import("load_csv", _csv(tmp_path))


def test_corrupt_outcome_still_fails_after_progress_conflicts(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    script = '''
import sys
from pathlib import Path
from mf4_analyzer.io import import_worker as worker
code = worker.main(sys.argv[1])
Path(sys.argv[1]).with_name("outcome.json").write_text("{not json")
raise SystemExit(code)
'''
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", script, str(request)])
    _lock_parent_status_reads(monkeypatch, lambda n: _windows_error(32))
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path))
    assert caught.value.code == "internal_error"


@pytest.mark.parametrize("script,code", [
    ("import os; os._exit(17)", "internal_error"),
    ("import faulthandler, os; faulthandler.enable(); os.abort()", "native_crash"),
    ("pass", "internal_error"),
])
def test_child_failure_then_next_file_works(tmp_path, monkeypatch, script, code):
    import mf4_analyzer.io.import_process as process
    path = _csv(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(process, "_worker_command", lambda request: [sys.executable, "-c", script])
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_csv", path)
        assert caught.value.code == code
    assert run_import("load_csv", path)[0]["signal"].tolist() == [1, 2, 3]


def test_deadline_reaps_unresponsive_child(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_process as process
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", "import time; time.sleep(60)"])
    limits = replace(default_limits(), timeout_seconds=.2, cancel_grace_seconds=.1)
    started = time.monotonic()
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path), limits=limits)
    assert caught.value.code == "timeout"
    assert time.monotonic() - started < 3


def test_cancelled_before_spawn(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_process as process
    def forbidden(_request):
        pytest.fail("cancelled request spawned")
    monkeypatch.setattr(process, "_worker_command", forbidden)
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path), cancel_check=lambda: True)
    assert caught.value.code == "cancelled"


def test_custom_output_budget_must_leave_detached_copy_headroom(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_process as process
    def forbidden(_request):
        pytest.fail("inconsistent transport budget spawned a worker")
    monkeypatch.setattr(process, "_worker_command", forbidden)
    limits = replace(default_limits(), max_memory_bytes=1024, max_output_bytes=1024)
    with pytest.raises(ValueError, match="output.*half"):
        run_import("load_csv", _csv(tmp_path), limits=limits)


def test_invalid_csv_has_data_failure(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_bytes(b"broken")
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", path)
    assert caught.value.code == "data_error"
    assert caught.value.detail


@pytest.mark.parametrize("method", ["load_mf4", "probe_mdf"])
def test_invalid_mdf_is_data_error_not_programming_error(tmp_path, method):
    path = tmp_path / "bad.mf4"
    path.write_bytes(b"not an MDF file" * 8)
    with pytest.raises(ImportProcessError) as caught:
        run_import(method, path)
    assert caught.value.code == "data_error"
    assert "MdfException" in caught.value.detail


def test_queued_request_deadline_does_not_wait_forever(tmp_path, monkeypatch):
    import threading
    from mf4_analyzer.io import import_process as process
    occupied = threading.Semaphore(0)
    monkeypatch.setattr(process, "_SLOT", occupied)
    # Safety release bounds the red test; admission must time out before it.
    timer = threading.Timer(.5, occupied.release)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_csv", _csv(tmp_path),
                       limits=replace(default_limits(), timeout_seconds=.1))
        assert caught.value.code == "timeout"
        assert time.monotonic() - started < .45
    finally:
        timer.cancel()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process-group integration")
def test_cancellation_reaps_descendant_after_leader_cooperates(tmp_path, monkeypatch):
    import os
    import signal
    from mf4_analyzer.io import import_process as process
    pid_path = tmp_path / "descendant.pid"
    script = '''
import subprocess, sys, time
from pathlib import Path
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
Path(sys.argv[2]).write_text(str(child.pid))
while not Path(sys.argv[1]).with_name('cancel').exists(): time.sleep(.01)
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", script, str(request), str(pid_path)])
    try:
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_csv", _csv(tmp_path), cancel_check=pid_path.exists,
                       limits=replace(default_limits(), cancel_grace_seconds=.2))
        assert caught.value.code == "cancelled"
        pid = int(pid_path.read_text())
        # A reaped/orphan zombie has stopped and cannot retain file handles.
        for _ in range(50):
            state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                                   capture_output=True, text=True).stdout.strip()
            if not state or state.startswith("Z"):
                break
            time.sleep(.01)
        assert not state or state.startswith("Z"), f"orphan still alive: {pid} {state}"
    finally:
        if pid_path.exists():
            try:
                os.kill(int(pid_path.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_active_cancel_reaps_and_removes_private_directory(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_process as process
    requests = []
    def command(request):
        requests.append(request)
        return [sys.executable, "-c", "import time; time.sleep(60)"]
    monkeypatch.setattr(process, "_worker_command", command)
    started = time.monotonic()
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), cancel_grace_seconds=.1),
                   cancel_check=lambda: time.monotonic() - started > .2)
    assert caught.value.code == "cancelled"
    assert requests and not requests[0].parent.exists()
    assert time.monotonic() - started < 3


def test_changed_source_is_never_returned(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_process as process
    real_command = process._worker_command
    path = _csv(tmp_path)
    def command(request):
        path.write_text("Time,signal\n0,99\n1,98\n")
        return real_command(request)
    monkeypatch.setattr(process, "_worker_command", command)
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", path)
    assert caught.value.code == "data_error"
    assert "变化" in str(caught.value)


def test_output_budget_is_classified_as_resource_limit(tmp_path):
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), max_output_bytes=1000))
    assert caught.value.code == "resource_limit"


@pytest.mark.parametrize("exception,code", [("TypeError", "internal_error"),
    ("RuntimeError", "internal_error"), ("ImportError", "dependency_error"),
    ("MemoryError", "resource_limit")])
def test_worker_preserves_exception_taxonomy_and_cleans(tmp_path, monkeypatch, exception, code):
    from mf4_analyzer.io import import_process as process
    requests = []

    def command(request):
        requests.append(request)
        script = f'''\nimport sys
from mf4_analyzer.io import import_worker as worker
def broken(*args, **kwargs): raise {exception}("injected parser failure")
worker._dispatch = broken
raise SystemExit(worker.main(sys.argv[1]))
'''
        return [sys.executable, "-c", script, str(request)]

    monkeypatch.setattr(process, "_worker_command", command)
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path))
    assert caught.value.code == code
    assert exception in caught.value.detail
    assert not requests[0].parent.exists()


@pytest.mark.parametrize("method,statement", [
    ("load_blf", "struct.unpack('<I', b'')"),
    ("load_can_log", "struct.unpack('<I', b'')"),
    ("load_csv", "zipfile.ZipFile(io.BytesIO(b'not a zip'))"),
    ("load_excel", "raise zipfile.BadZipFile('programming injection outside zip reader')"),
])
def test_parser_exception_types_outside_known_reader_remain_internal(tmp_path, monkeypatch, method, statement):
    from mf4_analyzer.io import import_process as process
    script = f'''
import io, struct, sys, zipfile
from mf4_analyzer.io import import_worker as worker
def broken(*args, **kwargs):
    {statement}
worker._dispatch = broken
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [sys.executable, "-c", script, str(request)])
    with pytest.raises(ImportProcessError) as caught:
        run_import(method, _csv(tmp_path))
    assert caught.value.code == "internal_error"
    assert "Traceback" in caught.value.detail


def test_windowed_child_without_stderr_keeps_fatal_diagnostics(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    script = '''
import os, sys
from mf4_analyzer.io import import_worker as worker
sys.stderr = None
def abort(*args, **kwargs): os.abort()
worker._dispatch = abort
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [sys.executable, "-c", script, str(request)])
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path))
    assert caught.value.code == "native_crash"
    assert "Fatal Python error" in caught.value.detail


def test_windows_job_uses_pointer_sized_handles_and_owns_descendants(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from mf4_analyzer.io.import_process import _WindowsJob
    calls = []

    def function(name, fn):
        def call(*args):
            calls.append(name)
            return fn(*args)
        return call

    def set_info(handle, kind, pointer, size):
        assert handle == 2 ** 40
        assert kind == 9 and pointer._obj.basic.flags == 0x2000
        assert size == ctypes.sizeof(pointer._obj)
        return 1

    api = SimpleNamespace(
        CreateJobObjectW=function("create", lambda *args: 2 ** 40),
        SetInformationJobObject=function("limits", set_info),
        AssignProcessToJobObject=function("assign", lambda job, process: int(process == 2 ** 41)),
        TerminateJobObject=function("terminate", lambda *args: 1),
        QueryInformationJobObject=function("query", lambda *args: 1),
        CloseHandle=function("close", lambda *args: 1),
    )
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: api, raising=False)
    job = _WindowsJob(SimpleNamespace(_handle=2 ** 41))
    assert api.CreateJobObjectW.restype is ctypes.c_void_p
    assert api.AssignProcessToJobObject.argtypes == [ctypes.c_void_p, ctypes.c_void_p]
    job.close()
    job.close()
    assert calls == ["create", "limits", "assign", "terminate", "query", "close"]


@pytest.mark.parametrize("error,code", [("errno.ENOSPC", "resource_limit"),
                                       ("errno.EACCES", "internal_error")])
def test_result_storage_failure_is_not_bad_source(tmp_path, monkeypatch, error, code):
    from mf4_analyzer.io import import_process as process
    script = f'''
import errno, sys
from mf4_analyzer.io import import_worker as worker, import_transport as transport
def fail(*args, **kwargs): raise OSError({error}, 'injected result storage failure')
transport.write_import_result = fail
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [sys.executable, "-c", script, str(request)])
    path = _csv(tmp_path)
    before = path.read_bytes()
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", path)
    assert caught.value.code == code
    assert path.read_bytes() == before


def test_broker_and_worker_import_without_qt_or_native_decoders():
    script = """
import sys
import mf4_analyzer.io.import_process
import mf4_analyzer.io.import_worker
assert not any(n.startswith(('PyQt', 'pyqtgraph', 'asammdf', 'av', 'scipy', 'h5py')) for n in sys.modules)
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_hidden_entry_routes_before_gui(tmp_path, monkeypatch):
    calls = []
    worker = ModuleType("mf4_analyzer.io.import_worker")
    worker.main = lambda path: calls.append(path) or 7

    def exit_after_publish(code):
        raise SystemExit(code)

    worker.exit_after_publish = exit_after_publish
    monkeypatch.setitem(sys.modules, worker.__name__, worker)
    request = tmp_path / "request.json"
    monkeypatch.setattr(sys, "argv", ["TraceLab.exe", "--import-worker-request", str(request)])
    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(Path(__file__).parents[1] / "MF4 Data Analyzer V1.py"), run_name="__main__")
    assert caught.value.code == 7
    assert calls == [request]


@pytest.mark.parametrize("arguments", [
    ["--import-worker-req", "request.json"],
    ["--import-worker-request", "request.json", "--importer-runtime-smoke"],
    ["--import-worker-request", "request.json", "--startup-splash-child"],
])
def test_hidden_entry_rejects_ambiguous_modes(arguments, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["TraceLab.exe", *arguments])
    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(Path(__file__).parents[1] / "MF4 Data Analyzer V1.py"), run_name="__main__")
    assert caught.value.code == 2


BAIT_MESSAGE = "导入资源超过预算：bait，请求 638,740,162，上限 498,988,944"


def _publish_outcome_script(resource, *, code="resource_limit", detail="worker detail",
                            message=BAIT_MESSAGE):
    encoded = json.dumps(resource, ensure_ascii=False)
    return f'''
import json, sys
from pathlib import Path
request_path = Path(sys.argv[1])
request = json.loads(request_path.read_text(encoding="utf-8"))
outcome = {{
    "request_id": request["request_id"],
    "state": "failed",
    "code": {code!r},
    "message": {message!r},
    "detail": {detail!r},
    "resource": json.loads({encoded!r}),
}}
(request_path.parent / "outcome.json").write_text(
    json.dumps(outcome, ensure_ascii=False), encoding="utf-8")
raise SystemExit(1)
'''


def _run_scripted_child(tmp_path, monkeypatch, script):
    from mf4_analyzer.io import import_process as process
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", script, str(request)])
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path))
    return caught.value


def test_structured_resource_envelope_survives_real_child(tmp_path, monkeypatch):
    from mf4_analyzer.io.import_limits import resource_technical_detail, resource_user_text
    resource = {
        "schema": 1,
        "resource_kind": "memory_estimate",
        "unit": "bytes",
        "requested": 638_740_162,
        "limit": 498_988_944,
        "phase": "mdf_shared_axis",
        "estimate_basis": "cumulative_admission",
        "label": "MDF shared-axis conversion/alignment/frame",
        "components": [
            {"name": "record-buffer", "amount": 36_601_314, "unit": "bytes"},
            {"name": "channel-catalog", "amount": 2_197_504, "unit": "bytes"},
            {"name": "shared-axis", "amount": 599_941_344, "unit": "bytes"},
        ],
    }
    error = _run_scripted_child(tmp_path, monkeypatch, _publish_outcome_script(resource))
    assert error.code == "resource_limit"
    assert error.resource.resource_kind == "memory_estimate"
    assert error.resource.unit == "bytes"
    assert error.resource.requested == 638_740_162
    assert error.resource.limit == 498_988_944
    assert error.resource.phase == "mdf_shared_axis"
    assert error.resource.estimate_basis == "cumulative_admission"
    assert [(item.name, item.amount, item.unit) for item in error.resource.components] == [
        ("record-buffer", 36_601_314, "bytes"),
        ("channel-catalog", 2_197_504, "bytes"),
        ("shared-axis", 599_941_344, "bytes"),
    ]
    assert error.resource.recheck_allowed is True
    assert len(error.request_id) == 32
    text = resource_user_text(error)
    assert "约609 MiB" in text and "约476 MiB" in text
    assert "shared-axis" not in text
    detail = resource_technical_detail(error)
    assert "638,740,162" in detail
    assert error.request_id in detail
    assert BAIT_MESSAGE.split("：", 1)[0] in str(error) or "638,740,162" in str(error)


def test_worker_preserves_import_resource_error_fields(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import resource_user_text
    script = '''
import sys
from mf4_analyzer.io import import_worker as worker
from mf4_analyzer.io.import_limits import ImportResourceError
def broken(*args, **kwargs):
    raise ImportResourceError(
        "MDF shared-axis conversion/alignment/frame",
        638740162,
        498988944,
        phase="mdf_shared_axis",
        estimate_basis="cumulative_admission",
        components=(
            ("record-buffer", 36601314, "bytes"),
            ("channel-catalog", 2197504, "bytes"),
            ("shared-axis", 599941344, "bytes"),
        ),
    )
worker._dispatch = broken
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", script, str(request)])
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path))
    error = caught.value
    assert error.code == "resource_limit"
    assert error.resource.resource_kind == "memory_estimate"
    assert error.resource.requested == 638_740_162
    assert error.resource.limit == 498_988_944
    assert error.resource.phase == "mdf_shared_axis"
    assert error.resource.estimate_basis == "cumulative_admission"
    assert error.resource.components[-1].amount == 599_941_344
    assert "MDF shared-axis conversion/alignment/frame" in str(error)
    assert "shared-axis" not in resource_user_text(error)
    assert "约609 MiB" in resource_user_text(error)


def test_old_resource_envelope_parses_without_invented_numbers(tmp_path, monkeypatch):
    from mf4_analyzer.io.import_limits import resource_user_text
    script = '''
import json, sys
from pathlib import Path
request_path = Path(sys.argv[1])
request = json.loads(request_path.read_text(encoding="utf-8"))
outcome = {
    "request_id": request["request_id"],
    "state": "failed",
    "code": "resource_limit",
    "message": "导入资源超过预算：bait，请求 638,740,162，上限 498,988,944",
    "detail": "legacy detail",
}
(request_path.parent / "outcome.json").write_text(json.dumps(outcome), encoding="utf-8")
raise SystemExit(1)
'''
    error = _run_scripted_child(tmp_path, monkeypatch, script)
    assert error.code == "resource_limit"
    assert error.resource.requested is None
    assert error.resource.limit is None
    assert error.resource.numbers_available is False
    assert error.resource.recheck_allowed is False
    text = resource_user_text(error)
    assert "未提供估算" in text
    assert "609" not in text
    assert "476" not in text
    assert "MiB" not in text
    assert "638,740,162" in str(error)


def test_hostile_resource_envelope_is_contained(tmp_path, monkeypatch):
    from mf4_analyzer.io.import_limits import resource_action_ids, resource_user_text
    resource = {
        "schema": 1,
        "resource_kind": "gpu_memory",
        "unit": "bytes",
        "requested": -5,
        "limit": 498_988_944,
        "recheck_allowed": True,
        "phase": "p" * 5000,
        "not_a_field": {"nested": True},
    }
    detail = ("HEAD" + ("x" * 20_000) + "DETAIL-TAIL-MARKER")
    error = _run_scripted_child(
        tmp_path, monkeypatch,
        _publish_outcome_script(resource, detail=detail))
    assert error.code == "resource_limit"
    assert error.resource.supported is False
    assert error.resource.recheck_allowed is False
    assert error.resource.numbers_available is False
    assert error.resource.requested is None
    assert len(error.resource.phase) <= 120
    assert len(error.detail) <= 16_000
    assert "DETAIL-TAIL-MARKER" in error.detail
    text = resource_user_text(error)
    assert "未提供估算" in text
    assert "609" not in text
    assert "MiB" not in text
    assert "预计导入资源需求" not in text
    assert "recheck_retry" not in resource_action_ids(error)


def test_programming_error_is_not_reclassified_as_resource_limit(tmp_path, monkeypatch):
    from mf4_analyzer.io.import_limits import resource_action_ids, resource_user_text
    resource = {
        "schema": 1,
        "resource_kind": "memory_estimate",
        "unit": "bytes",
        "requested": 638_740_162,
        "limit": 498_988_944,
        "recheck_allowed": True,
    }
    detail = "Traceback (most recent call last):\nRuntimeError: programming\n"
    error = _run_scripted_child(
        tmp_path, monkeypatch,
        _publish_outcome_script(resource, code="internal_error", detail=detail,
                                message="RuntimeError: programming"))
    assert error.code == "internal_error"
    assert error.resource is None
    assert "Traceback" in error.detail
    assert "recheck_retry" not in resource_action_ids(error)
    assert "预计导入资源需求" not in resource_user_text(error)


def test_memory_error_across_child_does_not_invent_bytes(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import resource_user_text
    script = '''
import sys
from mf4_analyzer.io import import_worker as worker
def broken(*args, **kwargs):
    raise MemoryError("injected parser failure")
worker._dispatch = broken
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", script, str(request)])
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path))
    error = caught.value
    assert error.code == "resource_limit"
    assert "MemoryError" in error.detail
    assert error.resource.resource_kind == "memory_error"
    assert error.resource.requested is None
    assert error.resource.limit is None
    text = resource_user_text(error)
    assert "未提供估算" in text
    assert "MiB" not in text
    assert "预计导入资源需求" not in text
    assert error.resource.recheck_allowed is False


def test_disk_full_across_child_is_not_a_memory_estimate(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import resource_user_text
    script = '''
import errno, sys
from mf4_analyzer.io import import_worker as worker, import_transport as transport
def fail(*args, **kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")
transport.write_import_result = fail
raise SystemExit(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", script, str(request)])
    path = _csv(tmp_path)
    before = path.read_bytes()
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", path)
    error = caught.value
    assert error.code == "resource_limit"
    assert path.read_bytes() == before
    assert error.resource.resource_kind == "temp_disk"
    assert error.resource.requested is None
    assert error.resource.limit is None
    text = resource_user_text(error)
    assert "磁盘" in text
    assert "预计导入资源需求" not in text
    assert "MiB" not in text
    assert "未提供估算" in text


def test_output_budget_is_transfer_not_memory_estimate(tmp_path):
    from mf4_analyzer.io.import_limits import resource_action_ids, resource_user_text
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path),
                   limits=replace(default_limits(), max_output_bytes=1000))
    error = caught.value
    assert error.code == "resource_limit"
    assert error.resource.resource_kind == "output_transfer"
    assert error.resource.recheck_allowed is False
    text = resource_user_text(error)
    assert "预计导入资源需求" not in text
    assert "recheck_retry" not in resource_action_ids(error)


def test_preloaded_worker_accepts_one_mdf_and_leaves_no_task_directory(tmp_path, monkeypatch):
    pytest.importorskip("asammdf")
    from mf4_analyzer.io import import_process as process
    from tests._helpers.mf4_factory import write_single_channel_mf4

    source = write_single_channel_mf4(tmp_path / "one.mf4")
    original_launch = process._launch_worker
    launches = []

    def launch(request_path, diagnostics):
        proc = original_launch(request_path, diagnostics)
        launches.append((request_path, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", launch)
    prewarm = process.MdfImportPrewarm()
    try:
        prewarm.start()
        deadline = time.monotonic() + 15
        while prewarm._ready is None and prewarm.running and time.monotonic() < deadline:
            time.sleep(.01)
        assert prewarm._ready is not None
        frame, _, _ = run_import("load_mf4", source, prewarm=prewarm)
        assert frame["sig"].tolist() == [1, 2, 3, 4]
        assert len(launches) == 1
        assert launches[0][1].returncode == 0
        assert not launches[0][0].parent.exists()
        run_import("load_mf4", source, prewarm=prewarm)
        assert launches[1][0].name == "request.json"
    finally:
        prewarm.close()
        prewarm._thread.join(timeout=10)
        assert not prewarm.running


def test_preloaded_worker_accepts_one_csv_without_a_second_process(tmp_path, monkeypatch):
    """A generic idle child parses one ordinary file, then the next starts cold."""
    from mf4_analyzer.io import import_process as process

    source = _csv(tmp_path)
    original_launch = process._launch_worker
    launches = []

    def launch(request_path, diagnostics):
        proc = original_launch(request_path, diagnostics)
        launches.append((request_path, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", launch)
    prewarm = process.MdfImportPrewarm()
    try:
        prewarm.start(preload_mdf=False)
        deadline = time.monotonic() + 15
        while prewarm._ready is None and prewarm.running and time.monotonic() < deadline:
            time.sleep(.01)
        assert prewarm._ready is not None
        assert prewarm.accepts("load_csv")
        facts = process._read_json(launches[0][0].with_name("ready.json"), 65536)
        assert facts["mdf_dependency_ms"] is None
        frame, _, _ = run_import("load_csv", source, prewarm=prewarm)
        assert frame["signal"].tolist() == [1, 2, 3]
        assert len(launches) == 1
        assert launches[0][0].name == "warmup.json"
        assert launches[0][1].returncode == 0
        assert not launches[0][0].parent.exists()
        frame, _, _ = run_import("load_csv", source, prewarm=prewarm)
        assert frame["signal"].tolist() == [1, 2, 3]
        assert len(launches) == 2
        assert launches[1][0].name == "request.json"
    finally:
        prewarm.close()
        prewarm._thread.join(timeout=10)
        assert not prewarm.running


def test_discard_unclaimed_prewarm_reaps_worker(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    created = []
    launch = process._launch_worker

    def observe(request, diagnostics):
        proc = launch(request, diagnostics)
        created.append((request.parent, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", observe)
    prewarm = process.MdfImportPrewarm()
    prewarm.start()
    prewarm.close()
    prewarm._thread.join(timeout=10)
    assert not prewarm.running
    assert len(created) == 1
    root, proc = created[0]
    assert proc.poll() is not None
    assert not root.exists()


def _observed_prewarm(monkeypatch):
    from mf4_analyzer.io import import_process as process

    created = []
    launch = process._launch_worker

    def observe(request, diagnostics):
        proc = launch(request, diagnostics)
        created.append((request.parent, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", observe)
    prewarm = process.MdfImportPrewarm()
    prewarm.start(preload_mdf=False)
    deadline = time.monotonic() + 15
    while not prewarm.accepts("load_csv") and time.monotonic() < deadline:
        time.sleep(.01)
    assert prewarm.accepts("load_csv")
    return prewarm, created


def test_discard_ready_prewarm_reaps_promptly_and_allows_one_replacement(monkeypatch):
    prewarm, created = _observed_prewarm(monkeypatch)
    try:
        started = time.monotonic()
        prewarm.discard()
        prewarm._thread.join(timeout=10)
        assert not prewarm.running
        assert time.monotonic() - started < 5
        root, proc = created[0]
        assert proc.poll() is not None and not root.exists()
        prewarm.start(preload_mdf=False)
        prewarm.start(preload_mdf=False)
        deadline = time.monotonic() + 15
        while not prewarm.accepts("load_csv") and time.monotonic() < deadline:
            time.sleep(.01)
        assert len(created) == 2
    finally:
        prewarm.close()
        prewarm._thread.join(timeout=10)
    assert all(proc.poll() is not None and not root.exists() for root, proc in created)


def test_discard_after_claim_leaves_the_claimed_import_alone(tmp_path, monkeypatch):
    prewarm, created = _observed_prewarm(monkeypatch)
    claim = prewarm.claim

    def claim_then_discard(*args, **kwargs):
        ready = claim(*args, **kwargs)
        prewarm.discard()
        return ready

    monkeypatch.setattr(prewarm, "claim", claim_then_discard)
    try:
        frame, _, _ = run_import("load_csv", _csv(tmp_path), prewarm=prewarm)
        assert frame["signal"].tolist() == [1, 2, 3]
        assert len(created) == 1
        root, proc = created[0]
        assert proc.returncode == 0 and not root.exists()
    finally:
        prewarm.close()
        prewarm._thread.join(timeout=10)


@pytest.mark.parametrize("failure,expected", [
    ("pressure", "head_hdf_memory_pressure"),
    ("missing_working_set", "head_hdf_monitor_unavailable"),
    ("missing_available", "head_hdf_monitor_unavailable"),
    ("worker_budget", "worker_memory"),
    ("receive", "head_hdf_memory_pressure"),
    ("changed", None),
])
def test_head_hdf_attempt_failure_reaps_and_leaves_next_import_usable(
    tmp_path, monkeypatch, failure, expected,
):
    import numpy as np

    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import HeadHdfAttempt, ImportLimits
    from tests._helpers.head_hdf_factory import write_head_hdf

    MiB = 1 << 20
    path = write_head_hdf(tmp_path / "bounded.hdf", n_scans=8, channels=[
        dict(name="Ax", factor=1, samples=np.arange(8.), quantity="acceleration",
             unit="m/s^2", calibration=1.0),
    ])
    attempt = HeadHdfAttempt(ImportLimits(512 * MiB, 64 * MiB, cancel_grace_seconds=.1),
                             256 * MiB, 128 * MiB)
    snapshot = process.source_snapshot(path)
    if failure == "changed":
        path.rename(tmp_path / "older.hdf")
        path.write_bytes(b"replacement")

    with monkeypatch.context() as patch:
        requests = _slow_child(patch, 0 if failure == "receive" else 60)
        readings = []
        def available():
            readings.append(1)
            if len(readings) == 1:
                return 1024 * MiB
            if failure == "pressure":
                return 127 * MiB
            if failure == "missing_available":
                return None
            # Pass the in-flight 128 MiB reserve and fail the receive check.
            return 300 * MiB

        def working_set(_pid_or_handle):
            return {"worker_budget": 513 * MiB, "missing_working_set": None}.get(failure, 48 * MiB)

        patch.setattr(process, "_available_memory_bytes", available)
        patch.setattr(process, "_rss_bytes", working_set)
        patch.setattr(process, "_windows_working_set", working_set)
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_hdf", path, head_hdf_attempt=attempt, expected_snapshot=snapshot)
        if failure == "changed":
            assert caught.value.code == "data_error"
            assert not requests
        else:
            assert caught.value.resource.resource_kind == expected
            if failure == "receive":
                assert caught.value.stage == "校验并接收读取结果"
            assert requests and not requests[0].parent.exists()

    assert run_import("load_csv", _csv(tmp_path))[0]["signal"].tolist() == [1, 2, 3]


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows working-set API")
def test_windows_working_set_reads_a_live_owned_process():
    from mf4_analyzer.io.import_process import _windows_working_set

    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as proc:
        try:
            assert _windows_working_set(proc._handle) > 0
        finally:
            proc.terminate()


def test_head_hdf_attempt_honors_clean_exit_during_working_set_query(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import HeadHdfAttempt, ImportLimits
    from tests._helpers.head_hdf_factory import write_head_hdf

    path = write_head_hdf(tmp_path / "fast.hdf", n_scans=3, channels=[
        dict(name="Ax", factor=1, samples=[1., 2., 3.], quantity="acceleration",
             unit="m/s^2", calibration=1.0),
    ])
    launch = process._launch_worker
    children = []

    def track(*args):
        proc = launch(*args)
        children.append(proc)
        return proc

    def gone(_):
        children[0].wait(timeout=10)
        return None

    monkeypatch.setattr(process, "_launch_worker", track)
    monkeypatch.setattr(process, "_rss_bytes", gone)
    monkeypatch.setattr(process, "_windows_working_set", gone)
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: 1024 << 20)
    attempt = HeadHdfAttempt(ImportLimits(512 << 20, 64 << 20), 256 << 20, 128 << 20)
    groups = run_import("load_hdf", path, head_hdf_attempt=attempt,
                        expected_snapshot=process.source_snapshot(path))
    assert groups[0]["data"]["Ax"].to_list() == [1., 2., 3.]
    assert children[0].returncode == 0


# ---------------------------------------------------------------------------
# Two-stage CAN log open through real children (spec 2026-12-10 D2, plan T4)
# ---------------------------------------------------------------------------

def _can_log(tmp_path, n=15):
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    return (write_sample_blf(tmp_path / "总线 log.blf", n=n),
            write_two_message_dbc(tmp_path / "bus.dbc"))


@pytest.mark.parametrize("failure, expected", [
    ("start", "blf_memory_pressure"),
    ("pressure", "blf_memory_pressure"),
    ("receive", "blf_memory_pressure"),
    ("missing_available", "blf_monitor_unavailable"),
    ("missing_rss", "blf_monitor_unavailable"),
])
def test_guarded_blf_decode_pressure_reaps_child(tmp_path, monkeypatch, failure, expected):
    from mf4_analyzer.io import import_limits as policy, import_process as process

    blf, dbc = _can_log(tmp_path)
    gib = 1 << 30
    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: 5_744_119_808)
    limits = policy.BlfDecodeLimits.current(
        policy.ImportLimits(cancel_grace_seconds=.1), needed_bytes=1_844_601_600)
    requests = _slow_child(monkeypatch, 0 if failure == "receive" else 10)
    readings = iter([4 * gib - (failure == "start")])
    subsequent = {"pressure": 2 * gib - 1, "missing_available": None,
                  "receive": 3 * gib - 1}.get(failure, 4 * gib)
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: next(readings, subsequent))

    def rss(_pid):
        return None if failure == "missing_rss" else 48 << 20

    monkeypatch.setattr(process, "_rss_bytes", rss)
    monkeypatch.setattr(process, "_windows_working_set", rss)
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]}, limits=limits)
    assert caught.value.code == "resource_limit"
    assert caught.value.resource.resource_kind == expected
    assert "停止" in policy.resource_user_text(caught.value)
    if failure == "start":
        assert not requests
    else:
        assert requests and not requests[0].parent.exists()
    if failure == "receive":
        assert caught.value.stage == "校验并接收读取结果"


@pytest.mark.parametrize("rechecked", [False, True])
def test_guarded_attempt_starts_below_full_estimate(tmp_path, monkeypatch, rechecked):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import BlfDecodeLimits, ImportLimits, ImportMemoryAttempt

    blf, dbc = _can_log(tmp_path)
    mib = 1 << 20
    # Rechecking the automatic allowance can leave a BLF-specific limits
    # object on the call. The one-time grant owns all three pressure checks.
    limits = ImportLimits(512 * mib, 128 * mib)
    if rechecked:
        limits = BlfDecodeLimits(512 * mib, 128 * mib, reserve_bytes=64 * mib)
    attempt = ImportMemoryAttempt(limits, 256 * mib, 192 * mib, 64 * mib, "blf",
                                  start_required_bytes=256 * mib)
    requests = _slow_child(monkeypatch, 0)
    available = attempt.start_required_bytes
    sampled = False

    def worker_rss(proc, job):
        nonlocal available, sampled
        sampled = True
        available = attempt.reserve_bytes
        return attempt.worker_bytes

    def progress(_fraction, stage):
        nonlocal available
        if stage == "校验并接收读取结果":
            available = attempt.reserve_bytes + attempt.receive_bytes

    monkeypatch.setattr(process, "_attempt_monitor_ready", lambda: True)
    monkeypatch.setattr(process, "_attempt_worker_rss", worker_rss)
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: available)

    def transform(result):
        assert not process._SLOT.acquire(blocking=False)
        return result[1]

    channels = run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]},
                          import_attempt=attempt, expected_snapshot=process.source_snapshot(blf),
                          attempt_transform=transform, progress_callback=progress)
    assert sampled and "EngineSpeed" in channels
    assert len(requests) == 1 and not requests[0].parent.exists()


@pytest.mark.parametrize("start_mib,monitor_ready", [(None, True), (256, True), (256, False)])
def test_attempt_loses_headroom_waiting_for_slot(tmp_path, monkeypatch, start_mib, monitor_ready):
    import threading
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import ImportLimits, ImportMemoryAttempt

    source = _csv(tmp_path)
    mib = 1 << 20
    limits = ImportLimits(512 * mib, 128 * mib, timeout_seconds=5)
    start = None if start_mib is None else start_mib * mib
    attempt = ImportMemoryAttempt(limits, 256 * mib, 192 * mib, 64 * mib, "csv",
                                  start_required_bytes=start)
    expected = start if start is not None else limits.max_memory_bytes + attempt.reserve_bytes
    available = expected
    ready = True
    occupied = threading.Semaphore(0)

    def release_during_wait():
        nonlocal available, ready
        if ready and available == expected:
            ready = monitor_ready
            if ready:
                available -= 1
            occupied.release()
        return False

    monkeypatch.setattr(process, "_SLOT", occupied)
    monkeypatch.setattr(process, "_attempt_monitor_ready", lambda: ready)
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: available)
    requests = _slow_child(monkeypatch, 0)
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", source, import_attempt=attempt, cancel_check=release_during_wait,
                   expected_snapshot=process.source_snapshot(source))
    if monitor_ready:
        assert caught.value.resource.resource_kind == "import_memory_pressure"
        assert caught.value.resource.limit == expected
        assert caught.value.resource.requested == expected - 1
    else:
        assert caught.value.resource.resource_kind == "import_monitor_unavailable"
    assert not requests and occupied.acquire(blocking=False)


@pytest.mark.parametrize("start", [True, 0, -1, (64 << 20) - 1, 256.5 * (1 << 20)])
def test_guarded_attempt_rejects_invalid_start_floor(tmp_path, monkeypatch, start):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import ImportLimits, ImportMemoryAttempt

    source = _csv(tmp_path)
    requests = _slow_child(monkeypatch, 0)
    with pytest.raises(ValueError, match="start_required_bytes"):
        attempt = ImportMemoryAttempt(ImportLimits(512 << 20, 128 << 20), 256 << 20,
                                      192 << 20, 64 << 20, "csv", start_required_bytes=start)
        run_import("load_csv", source, import_attempt=attempt,
                   expected_snapshot=process.source_snapshot(source))
    assert not requests


def test_once_attempt_keeps_parent_transform_in_slot_and_revalidates(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import ImportLimits, ImportMemoryAttempt

    source = _csv(tmp_path)
    limits = ImportLimits(512 << 20, 128 << 20)
    attempt = ImportMemoryAttempt(limits=limits, worker_bytes=256 << 20,
                                  receive_bytes=192 << 20, reserve_bytes=64 << 20,
                                  format_key="csv")
    events = []
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: 1 << 30)
    monkeypatch.setattr(process, "_attempt_worker_rss", lambda proc, job: 128 << 20)

    def validate():
        events.append("validate")

    def transform(result):
        assert not process._SLOT.acquire(blocking=False)
        events.append("transform")
        return result[0]["signal"].tolist()

    result = run_import("load_csv", source, import_attempt=attempt,
                        expected_snapshot=process.source_snapshot(source),
                        attempt_validate=validate, attempt_transform=transform)
    assert result == [1, 2, 3]
    assert events == ["validate", "validate", "transform", "validate"]


def test_once_attempt_reaps_clean_exit_when_working_set_disappears_first(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import ImportLimits, ImportMemoryAttempt

    source = _csv(tmp_path)
    attempt = ImportMemoryAttempt(ImportLimits(512 << 20, 128 << 20), 256 << 20,
                                  192 << 20, 64 << 20, "csv")
    observed = []

    def missing_working_set(proc, _job):
        # The OS can drop the RSS information before poll sees the exit.
        assert proc.wait(timeout=10) == 0
        poll = proc.poll
        observed.append(proc.pid)
        delayed = iter((True,))
        monkeypatch.setattr(proc, "poll", lambda: None if next(delayed, False) else poll())
        return None

    monkeypatch.setattr(process, "_available_memory_bytes", lambda: 1 << 30)
    monkeypatch.setattr(process, "_attempt_worker_rss", missing_working_set)
    result = run_import("load_csv", source, import_attempt=attempt,
                        expected_snapshot=process.source_snapshot(source))
    assert len(observed) == 1
    assert result[0]["signal"].tolist() == [1, 2, 3]


@pytest.mark.parametrize("available,rss,kind", [
    ((64 << 20) - 1, 128 << 20, "import_memory_pressure"),
    (None, 128 << 20, "import_monitor_unavailable"),
    (1 << 30, None, "import_monitor_unavailable"),
    (1 << 30, (256 << 20) + 1, "worker_memory"),
])
def test_once_attempt_pressure_reaps_and_can_open_next(tmp_path, monkeypatch, available, rss, kind):
    from mf4_analyzer.io import import_process as process
    from mf4_analyzer.io.import_limits import ImportLimits, ImportMemoryAttempt

    source = _csv(tmp_path)
    limits = ImportLimits(512 << 20, 128 << 20, cancel_grace_seconds=.1)
    attempt = ImportMemoryAttempt(limits=limits, worker_bytes=256 << 20,
                                  receive_bytes=192 << 20, reserve_bytes=64 << 20,
                                  format_key="csv", start_required_bytes=256 << 20)
    with monkeypatch.context() as patch:
        requests = _slow_child(patch, 60)
        readings = iter([attempt.start_required_bytes])
        patch.setattr(process, "_available_memory_bytes", lambda: next(readings, available))
        patch.setattr(process, "_attempt_worker_rss", lambda proc, job: rss)
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_csv", source, import_attempt=attempt,
                       expected_snapshot=process.source_snapshot(source))
        assert caught.value.resource.resource_kind == kind
        assert requests and not requests[0].parent.exists()
    assert run_import("load_csv", source)[0]["signal"].tolist() == [1, 2, 3]


@pytest.mark.parametrize("failure", ["before_receive", "receive", "prepare", "before_publish"])
def test_once_attempt_checks_allocation_headroom_in_parent(tmp_path, monkeypatch, failure):
    from mf4_analyzer.io import import_process as process, import_transport
    from mf4_analyzer.io.import_limits import ImportLimits, ImportMemoryAttempt

    source = _csv(tmp_path)
    mib = 1 << 20
    attempt = ImportMemoryAttempt(limits=ImportLimits(512 * mib, 128 * mib),
                                  worker_bytes=256 * mib, receive_bytes=192 * mib,
                                  reserve_bytes=64 * mib, format_key="csv",
                                  prepare_bytes=32 * mib, start_required_bytes=160 * mib)
    reads = None
    prepared = False

    def progress(_fraction, stage):
        nonlocal reads
        if stage == "校验并接收读取结果":
            reads = 0

    def available():
        nonlocal reads
        if reads is None:
            return attempt.start_required_bytes
        reads += 1
        if failure == "before_receive":
            return attempt.reserve_bytes + attempt.receive_bytes - 1
        if reads == 1 or (failure == "before_publish" and not prepared):
            return attempt.reserve_bytes + attempt.receive_bytes
        if failure == "prepare":
            return attempt.reserve_bytes + attempt.prepare_bytes - 1
        return attempt.reserve_bytes - 1

    def transform(result):
        nonlocal prepared
        assert failure == "before_publish"
        prepared = True
        return result

    with monkeypatch.context() as patch:
        requests = _slow_child(patch, 0)
        if failure == "before_receive":
            patch.setattr(import_transport, "read_import_result",
                          lambda *a, **kw: pytest.fail("received without headroom"))
        patch.setattr(process, "_available_memory_bytes", available)
        patch.setattr(process, "_attempt_worker_rss", lambda proc, job: 128 * mib)
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_csv", source, import_attempt=attempt,
                       expected_snapshot=process.source_snapshot(source), progress_callback=progress,
                       attempt_transform=transform)
        assert caught.value.resource.resource_kind == "import_memory_pressure"
        receiving = failure in {"before_receive", "receive"}
        assert caught.value.stage == ("校验并接收读取结果" if receiving else "准备导入数据")
        assert prepared == (failure == "before_publish")
        assert requests and not requests[0].parent.exists()
    assert run_import("load_csv", source)[0]["signal"].tolist() == [1, 2, 3]


@pytest.mark.skipif(sys.platform != "darwin", reason="requires native macOS proc_pidinfo")
def test_darwin_working_set_observes_an_owned_reader():
    from mf4_analyzer.io.import_process import _darwin_working_set

    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                          stdin=subprocess.PIPE) as child:
        assert _darwin_working_set(os.getpid()) > 0
        assert _darwin_working_set(child.pid) > 0
        child.stdin.close()


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows job monitor")
def test_windows_job_working_set_includes_reader_descendant(tmp_path):
    from mf4_analyzer.io.import_process import _admit_worker

    script = """
import pathlib, subprocess, sys, time
root = pathlib.Path(sys.argv[1])
while not (root / 'admitted').exists():
    time.sleep(.01)
target = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
(root / 'descendant').write_text(str(target.pid))
target.wait()
"""
    with subprocess.Popen([sys.executable, "-c", script, str(tmp_path)]) as leader:
        job = _admit_worker(leader, tmp_path)
        try:
            path = tmp_path / "descendant"
            deadline = time.monotonic() + 5
            while not path.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            assert path.exists()
            from mf4_analyzer.io.import_process import _windows_working_set

            assert job.working_set(leader) > _windows_working_set(leader._handle)
        finally:
            job.close()


def test_blf_budget_avoids_unneeded_expansion_and_absorbs_small_startup_drift(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_limits as policy, import_process as process

    blf, dbc = _can_log(tmp_path)
    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: 3 << 30)
    small = policy.BlfDecodeLimits.current(default_limits(), needed_bytes=10 << 20)
    assert small.max_memory_bytes == 768 << 20 and small.reserve_bytes == 0
    large = policy.BlfDecodeLimits.current(default_limits(), needed_bytes=920 << 20)
    assert large.max_memory_bytes == 1 << 30 and large.reserve_bytes == 2 << 30
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: 3060 << 20)
    _, channels, _ = run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]},
                                limits=large)
    assert "EngineSpeed" in channels


def _same_channels(left, right):
    import numpy as np

    (frame_a, names_a, units_a), (frame_b, names_b, units_b) = left, right
    assert list(names_a) == list(names_b)
    assert dict(units_a) == dict(units_b)
    for name in names_a:
        np.testing.assert_array_equal(np.asarray(frame_a[name]), np.asarray(frame_b[name]))


def test_can_log_scan_probe_load_round_trip_matches_in_process(tmp_path):
    from dataclasses import asdict
    from mf4_analyzer.io.can_columns import CanLogSummary
    from mf4_analyzer.io.loader import DataLoader

    blf, dbc = _can_log(tmp_path)
    summary = run_import("scan_can_log", blf)
    assert isinstance(summary, CanLogSummary)
    assert summary.total_frames == 30
    assert summary.fingerprint == (blf.stat().st_size, blf.stat().st_mtime_ns)

    probe = run_import("probe_can_summary", blf,
                       kwargs={"summary": summary, "dbc_paths": [str(dbc)]})
    assert asdict(probe) == asdict(DataLoader.probe_blf_dbc(blf, [str(dbc)]))
    assert probe.strength == "strong"

    decoded = run_import("load_can_log", blf, kwargs={
        "dbc_paths": [str(dbc)], "fingerprint": summary.fingerprint})
    _same_channels(decoded, DataLoader.load_blf(blf, [str(dbc)]))
    raw = run_import("load_can_log", blf, kwargs={"fingerprint": summary.fingerprint})
    _same_channels(raw, DataLoader.load_blf(blf))


def test_can_log_scan_with_candidates_probes_like_separate_probe_calls(tmp_path, monkeypatch):
    """Follow-up T4 (a): the scan child probes the candidate sets it was sent.

    Each probe must be field-for-field what a separate ``probe_can_summary``
    child returns for the same summary and set; the summary itself must be
    the plain scan's.
    """
    from dataclasses import asdict
    from mf4_analyzer.io.can_columns import CanLogSummary
    from tests._helpers.blf_factory import write_engine_only_dbc

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, dbc = _can_log(tmp_path)
    engine = write_engine_only_dbc(tmp_path / "engine.dbc")
    other = tmp_path / "other.dbc"
    other.write_text('VERSION ""\n\nBU_:\n\nBO_ 1 Unrelated: 8 Vector__XXX\n'
                     ' SG_ X : 0|8@1+ (1,0) [0|255] "" Vector__XXX\n', encoding="utf-8")
    sets = [[str(dbc)], [str(engine), str(dbc)], [str(other)]]

    plain = run_import("scan_can_log", blf)
    scanned = run_import("scan_can_log", blf, kwargs={"probe_dbc_sets": sets})

    assert isinstance(scanned, dict) and set(scanned) == {"summary", "probes"}
    summary, probes = scanned["summary"], scanned["probes"]
    assert isinstance(summary, CanLogSummary)
    assert summary.to_transport().keys() == plain.to_transport().keys()
    assert summary.fingerprint == plain.fingerprint
    assert summary.total_frames == plain.total_frames
    assert summary.id_values.tolist() == plain.id_values.tolist()
    assert summary.id_counts.tolist() == plain.id_counts.tolist()
    assert len(probes) == len(sets)
    for paths, probe in zip(sets, probes):
        separate = run_import("probe_can_summary", blf,
                              kwargs={"summary": plain, "dbc_paths": paths})
        assert asdict(probe) == asdict(separate)
        assert probe.strength == separate.strength
    assert [probe.is_match for probe in probes] == [True, True, False]


@pytest.mark.parametrize("suffix", [".blf", ".asc"])
def test_can_binding_is_observed_in_child_and_verified_at_decode(tmp_path, suffix):
    from hashlib import sha256

    from tests._helpers.blf_factory import write_sample_asc, write_sample_blf, write_two_message_dbc

    pytest.importorskip("can")
    pytest.importorskip("cantools")
    write_log = write_sample_blf if suffix == ".blf" else write_sample_asc
    log = write_log(tmp_path / f"capture{suffix}")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    before = dbc.read_bytes()
    changed = before.replace(b"(0.01,0.0)", b"(0.02,0.0)")
    assert changed != before and len(changed) == len(before)

    scan = run_import("scan_can_log", log, kwargs={"probe_dbc_sets": [[str(dbc)]]})
    binding = scan["probes"][0].dbc_binding
    assert binding.members[0].sha256 == sha256(before).hexdigest()
    missing = str(tmp_path / "missing.dbc")
    assert run_import("read_dbc_digests", log, kwargs={"dbc_paths": [str(dbc), missing]}) == {
        str(dbc): binding.members[0].sha256, missing: None,
    }
    options = {"fingerprint": scan["summary"].fingerprint, "dbc_binding": binding.to_payload()}
    result, channels, units = run_import("load_can_log", log, kwargs=options)
    assert result.dbc_binding == binding
    assert result.get_column("Speed")[0] == 20.0
    assert "Speed" in channels and units["Speed"] == "km/h"

    stat = dbc.stat()
    dbc.write_bytes(changed)
    os.utime(dbc, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_can_log", log, kwargs=options)
    assert caught.value.code == "dbc_changed"
    assert caught.value.path == str(dbc)


def _multi_dbc_case(tmp_path):
    """Complementary DBCs whose ``GenSigStartValue`` types differ, a broken DBC,
    and a DBC that defines 0x123 differently (multi-DBC plan T1/T2)."""
    pytest.importorskip("cantools")
    from tests._helpers.blf_factory import can_message_obj, write_blf_objects

    head = 'VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: ECU\n\n'

    def dbc(name, body, kind):
        path = tmp_path / name
        path.write_text(head + body + f'\nBA_DEF_ SG_  "GenSigStartValue" {kind};\n'
                        'BA_DEF_DEF_  "GenSigStartValue" 0;\n', encoding="ascii")
        return str(path)

    vehicle = dbc("vehicle.dbc", 'BO_ 291 Eps: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n',
                  "INT 0 100")
    bench = dbc("bench.dbc", 'BO_ 1024 Bench: 8 ECU\n SG_ Travel : 0|8@1+ (10,0) [0|0] "mm" ECU\n',
                "FLOAT 0 100")
    rival = dbc("rival.dbc", 'BO_ 291 Rig: 8 ECU\n SG_ Pos : 0|8@1+ (10,0) [0|0] "mm" ECU\n',
                "INT 0 100")
    broken = tmp_path / "broken.dbc"
    broken.write_text('VERSION ""\nBO_ zz garbage\n', encoding="ascii")
    blf = write_blf_objects(tmp_path / "日志.blf", [
        can_message_obj(0x123, bytes([3] + [0] * 7), timestamp=0),
        can_message_obj(0x400, bytes([7] + [0] * 7), timestamp=1_000_000),
        can_message_obj(0x123, bytes([4] + [0] * 7), timestamp=2_000_000),
    ])
    return blf, vehicle, bench, rival, str(broken)


def test_can_log_complementary_dbcs_decode_through_real_children(tmp_path, monkeypatch):
    """The reported failure: two valid DBCs cantools refuses to merge (45.2+)."""
    import numpy as np

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, vehicle, bench, _rival, _broken = _multi_dbc_case(tmp_path)
    scanned = run_import("scan_can_log", blf, kwargs={"probe_dbc_sets": [[vehicle, bench]]})
    (probe,) = scanned["probes"]
    assert probe.is_match and probe.matched_frame_count == 3
    results = []
    for paths in ([vehicle, bench], [bench, vehicle]):
        frame, names, units = run_import("load_can_log", blf, kwargs={
            "dbc_paths": paths, "fingerprint": scanned["summary"].fingerprint})
        results.append({name: (units[name], np.asarray(frame[name]).tolist())
                        for name in names[1:]})
    assert results[0] == results[1]
    assert (results[0]["Torque"][0], results[0]["Travel"][0]) == ("Nm", "mm")


def test_can_log_scan_keeps_the_summary_when_a_candidate_dbc_fails(tmp_path, monkeypatch):
    """Plan T2: a broken or ambiguous candidate is reported in its slot only."""
    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, vehicle, bench, rival, broken = _multi_dbc_case(tmp_path)
    scanned = run_import("scan_can_log", blf, kwargs={
        "probe_dbc_sets": [[broken], [vehicle, rival], [vehicle, bench]]})
    assert scanned["summary"].total_frames == 3
    bad, ambiguous, good = scanned["probes"]
    assert bad["code"] == "dbc_input_error" and "broken.dbc" in bad["dbc_input_error"]
    assert ambiguous["code"] == "dbc_conflict" and "0x123" in ambiguous["dbc_input_error"]
    assert good.is_match


@pytest.mark.parametrize("which, code", [("broken", "dbc_input_error"),
                                         ("rival", "dbc_conflict")])
def test_can_log_dbc_choice_errors_reach_the_gui_by_code(tmp_path, monkeypatch, which, code):
    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, vehicle, _bench, rival, broken = _multi_dbc_case(tmp_path)
    paths = [broken] if which == "broken" else [vehicle, rival]
    summary = run_import("scan_can_log", blf)
    for method, kwargs in (("probe_can_summary", {"summary": summary, "dbc_paths": paths}),
                           ("load_can_log", {"dbc_paths": paths,
                                             "fingerprint": summary.fingerprint})):
        with pytest.raises(ImportProcessError) as caught:
            run_import(method, blf, kwargs=kwargs)
        assert caught.value.code == code
        assert ("broken.dbc" if which == "broken" else "rival.dbc") in str(caught.value)


def test_can_log_scan_refuses_more_candidate_sets_than_the_auto_probe_limit(tmp_path, monkeypatch):
    from mf4_analyzer.blf_dbc_candidates import AUTO_PROBE_LIMIT
    from mf4_analyzer.io.loader import DataLoader

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, dbc = _can_log(tmp_path)
    with pytest.raises(ValueError):
        DataLoader.scan_can_log(blf, probe_dbc_sets=[[str(dbc)]] * (AUTO_PROBE_LIMIT + 1))
    with pytest.raises(TypeError):
        DataLoader.scan_can_log(blf, probe_dbc_sets=[str(dbc)])

    seen = []
    DataLoader.scan_can_log(blf, probe_dbc_sets=[[str(dbc)], [str(dbc)]],
                            progress_callback=lambda current, total: seen.append(current / total))
    assert seen == sorted(seen)
    assert seen.count(1.0) == 1 and seen[-1] == 1.0


def test_can_log_changed_after_scan_is_refused(tmp_path):
    import os

    blf, dbc = _can_log(tmp_path)
    summary = run_import("scan_can_log", blf)
    stat = blf.stat()
    os.utime(blf, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_can_log", blf, kwargs={
            "dbc_paths": [str(dbc)], "fingerprint": summary.fingerprint})
    assert caught.value.code == "data_error"
    assert "文件在打开过程中被修改" in str(caught.value)


def test_can_log_scan_over_budget_is_a_resource_limit(tmp_path):
    from tests._helpers.blf_factory import can_message_obj, write_blf_objects

    blf = write_blf_objects(tmp_path / "many.blf", [
        can_message_obj(0x10 + k % 7, bytes(8), timestamp=k * 1000) for k in range(4000)])
    with pytest.raises(ImportProcessError) as caught:
        run_import("scan_can_log", blf, limits=replace(
            default_limits(), max_memory_bytes=1024, max_output_bytes=512))
    assert caught.value.code == "resource_limit"


def test_corrupt_can_log_is_a_data_error(tmp_path):
    from tests._helpers.blf_factory import can_message_obj, write_blf_objects

    path = write_blf_objects(tmp_path / "broken.blf", [can_message_obj(0x10, b"\x01")])
    data = bytearray(path.read_bytes())
    at = data.index(b"\x78\x9c")  # zlib header of the only container
    data[at:at + 2] = b"\x00\x00"
    path.write_bytes(bytes(data))
    with pytest.raises(ImportProcessError) as caught:
        run_import("scan_can_log", path)
    assert caught.value.code == "data_error"


def test_worker_hands_can_readers_a_cancel_check_that_stops_the_read(tmp_path):
    from mf4_analyzer.io import import_worker as worker

    blf, dbc = _can_log(tmp_path)

    class Stop(Exception):
        pass

    def cancel():
        raise Stop()

    for method, kwargs in (("scan_can_log", {}),
                           ("load_can_log", {"dbc_paths": [str(dbc)]})):
        with pytest.raises(Stop):
            worker._dispatch(method, blf, dict(kwargs), lambda *a, **k: None, cancel)


def test_can_child_decodes_without_loading_asammdf(tmp_path):
    """python-can's optional MF4 writer must not cost every CAN child an asammdf import."""
    blf, dbc = _can_log(tmp_path)
    script = (
        "import sys\n"
        "from mf4_analyzer.io import import_worker as worker\n"
        "result = worker._dispatch('load_can_log', sys.argv[1], {'dbc_paths': [sys.argv[2]]},\n"
        "                          lambda *a, **k: None)\n"
        "assert 'EngineSpeed' in result[1], result[1]\n"
        "assert sys.modules.get('asammdf') is None\n"
        "print('ok', 'cantools' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", script, str(blf), str(dbc)],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["ok", "True"]


# ---------------------------------------------------------------------------
# Follow-up plan T7: a CAN-preloaded idle child for the decode
# ---------------------------------------------------------------------------

def _observed_launches(monkeypatch):
    from mf4_analyzer.io import import_process as process

    launches = []
    launch = process._launch_worker

    def observe(request_path, diagnostics):
        proc = launch(request_path, diagnostics)
        launches.append((request_path, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", observe)
    return launches


def _wait_ready(prewarm, method, seconds=30):
    deadline = time.monotonic() + seconds
    while not prewarm.accepts(method) and prewarm.running and time.monotonic() < deadline:
        time.sleep(.01)
    assert prewarm.accepts(method)


def _close(prewarm):
    prewarm.close()
    if prewarm._thread is not None:
        prewarm._thread.join(timeout=10)
    assert not prewarm.running


def test_can_preloaded_worker_serves_scan_and_decode_like_a_cold_child(tmp_path, monkeypatch):
    from dataclasses import asdict
    from mf4_analyzer.io import import_process as process

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, dbc = _can_log(tmp_path)
    cold_scan = run_import("scan_can_log", blf, kwargs={"probe_dbc_sets": [[str(dbc)]]})
    cold_decode = run_import("load_can_log", blf, kwargs={
        "dbc_paths": [str(dbc)], "fingerprint": cold_scan["summary"].fingerprint})
    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm()
    try:
        prewarm.start(preload_mdf=False, preload_can=True)
        _wait_ready(prewarm, "load_can_log")
        assert prewarm.accepts("scan_can_log")
        # The child marked asammdf absent; nothing but CAN log methods may use it.
        assert not prewarm.accepts("load_mf4")
        assert not prewarm.accepts("load_csv")
        facts = process._read_json(launches[0][0].with_name("ready.json"), 65536)
        assert facts["mdf_dependency_ms"] is None
        assert facts["can_dependency_ms"] is not None
        assert facts["pandas_loaded"] is False
        warm_scan = run_import("scan_can_log", blf, kwargs={"probe_dbc_sets": [[str(dbc)]]},
                               prewarm=prewarm)
        assert len(launches) == 1 and launches[0][0].name == "warmup.json"
        assert launches[0][1].returncode == 0
        assert not launches[0][0].parent.exists()
        assert warm_scan["summary"].to_transport().keys() == cold_scan["summary"].to_transport().keys()
        assert warm_scan["summary"].id_counts.tolist() == cold_scan["summary"].id_counts.tolist()
        assert [asdict(p) for p in warm_scan["probes"]] == [asdict(p) for p in cold_scan["probes"]]

        prewarm._thread.join(timeout=10)
        prewarm.start(preload_mdf=False, preload_can=True)
        _wait_ready(prewarm, "load_can_log")
        warm_decode = run_import("load_can_log", blf, kwargs={
            "dbc_paths": [str(dbc)], "fingerprint": cold_scan["summary"].fingerprint},
            prewarm=prewarm)
        assert len(launches) == 2 and launches[1][0].name == "warmup.json"
        assert launches[1][1].returncode == 0
        assert not launches[1][0].parent.exists()
        _same_channels(warm_decode, cold_decode)
    finally:
        _close(prewarm)


def test_mdf_request_is_not_served_by_a_can_preloaded_child(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm()
    try:
        prewarm.start(preload_mdf=False, preload_can=True)
        _wait_ready(prewarm, "load_can_log")
        frame, _, _ = run_import("load_csv", _csv(tmp_path), prewarm=prewarm)
        assert frame["signal"].tolist() == [1, 2, 3]
        assert [path.name for path, _proc in launches] == ["warmup.json", "request.json"]
        prewarm._thread.join(timeout=10)
        assert all(proc.poll() is not None and not path.parent.exists()
                   for path, proc in launches)
    finally:
        _close(prewarm)


def test_decode_claim_waits_for_a_preparing_can_child(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, dbc = _can_log(tmp_path)
    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm(claim_wait_seconds=60)
    try:
        prewarm.start(preload_mdf=False, preload_can=True)
        assert not prewarm.accepts("load_can_log"), "claimed before the child was ready"
        decoded = run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]},
                             prewarm=prewarm)
        assert "EngineSpeed" in decoded[1]
        assert [path.name for path, _proc in launches] == ["warmup.json"]
        assert launches[0][1].returncode == 0 and not launches[0][0].parent.exists()
    finally:
        _close(prewarm)


def test_mdf_prewarm_claim_does_not_wait_for_a_preparing_child(tmp_path, monkeypatch):
    """MF4 behaviour is unchanged: an unready idle child is dropped, not awaited."""
    from mf4_analyzer.io import import_process as process

    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm()
    try:
        prewarm.start(preload_mdf=False)
        frame, _, _ = run_import("load_csv", _csv(tmp_path), prewarm=prewarm)
        assert frame["signal"].tolist() == [1, 2, 3]
        assert [path.name for path, _proc in launches] == ["warmup.json", "request.json"]
    finally:
        _close(prewarm)
    assert all(proc.poll() is not None and not path.parent.exists() for path, proc in launches)


def test_dead_can_prewarm_falls_back_to_a_cold_child(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, dbc = _can_log(tmp_path)
    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm(claim_wait_seconds=60)
    try:
        prewarm.start(preload_mdf=False, preload_can=True)
        _wait_ready(prewarm, "load_can_log")
        idle = launches[0][1]
        idle.kill()
        idle.wait(timeout=10)
        decoded = run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]},
                             prewarm=prewarm)
        assert "EngineSpeed" in decoded[1]
        assert [path.name for path, _proc in launches] == ["warmup.json", "request.json"]
    finally:
        _close(prewarm)
    assert all(proc.poll() is not None and not path.parent.exists() for path, proc in launches)


def test_failed_can_prewarm_is_logged_and_the_waiting_decode_runs_cold(tmp_path, monkeypatch, caplog):
    from mf4_analyzer.io import import_process as process

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    blf, dbc = _can_log(tmp_path)
    command = process._worker_command

    def broken_warmup(request):
        if Path(request).name == "warmup.json":
            return [sys.executable, "-c", "import sys; sys.stderr.write('no cantools'); sys.exit(1)"]
        return command(request)

    monkeypatch.setattr(process, "_worker_command", broken_warmup)
    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm(claim_wait_seconds=60)
    try:
        started = time.monotonic()
        prewarm.start(preload_mdf=False, preload_can=True)
        with caplog.at_level("WARNING", logger="mf4_analyzer.io.import_process"):
            decoded = run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]},
                                 prewarm=prewarm)
            prewarm._thread.join(timeout=10)
        assert "EngineSpeed" in decoded[1]
        # The dead child ends the wait; the 60 s ceiling is never reached.
        assert time.monotonic() - started < 30
        assert [path.name for path, _proc in launches] == ["warmup.json", "request.json"]
        assert any("prewarm did not become ready" in record.getMessage()
                   for record in caplog.records)
    finally:
        _close(prewarm)
    assert all(proc.poll() is not None and not path.parent.exists() for path, proc in launches)


@pytest.mark.parametrize("ending", ["expired", "failed"])
def test_claim_does_not_wait_for_an_idle_child_that_is_being_reaped(tmp_path, monkeypatch, ending):
    """Only a child still preparing is worth waiting for; a finished one cannot become ready."""
    from contextlib import ExitStack
    import threading
    from mf4_analyzer.io import import_process as process

    reaping, release = threading.Event(), threading.Event()
    reap = process._reap_worker

    def held_reap(*args):
        reaping.set()
        assert release.wait(60)
        reap(*args)

    monkeypatch.setattr(process, "_reap_worker", held_reap)
    if ending == "failed":
        monkeypatch.setattr(process, "_worker_command",
                            lambda request: [sys.executable, "-c", "raise SystemExit(1)"])
    prewarm = process.MdfImportPrewarm(claim_wait_seconds=60)
    if ending == "expired":
        class _ExpiredWake(threading.Event):
            """The 30 s idle wait ends at once; the 25 ms polls keep their pace."""

            def wait(self, timeout=None):
                return self.is_set() if timeout == 30 else super().wait(timeout)

        prewarm._wake = _ExpiredWake()
    claimed = []

    def claim():
        with ExitStack() as resources, ExitStack() as reaper:
            claimed.append(prewarm.claim("load_csv", process._runtime_identity(),
                                         resources, reaper, 0))

    waiting = threading.Thread(target=claim, daemon=True)
    try:
        prewarm.start(preload_mdf=False)
        assert reaping.wait(30)
        waiting.start()
        waiting.join(timeout=5)
        assert claimed == [None], "the claim waits for a child that is already on its way out"
    finally:
        release.set()
        _close(prewarm)
        waiting.join(timeout=10)


def test_cancel_while_waiting_for_a_preparing_child_returns_promptly(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process

    blf, dbc = _can_log(tmp_path)
    command = process._worker_command

    def stalled_warmup(request):
        if Path(request).name == "warmup.json":
            return [sys.executable, "-c", "import time; time.sleep(60)"]
        return command(request)

    monkeypatch.setattr(process, "_worker_command", stalled_warmup)
    launches = _observed_launches(monkeypatch)
    prewarm = process.MdfImportPrewarm(claim_wait_seconds=60)
    try:
        prewarm.start(preload_mdf=False, preload_can=True)
        deadline = time.monotonic() + 10
        while not launches and time.monotonic() < deadline:
            time.sleep(.01)
        started = time.monotonic()
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_can_log", blf, kwargs={"dbc_paths": [str(dbc)]}, prewarm=prewarm,
                       cancel_check=lambda: time.monotonic() - started > .3)
        assert caught.value.code == "cancelled"
        assert time.monotonic() - started < 5
        assert [path.name for path, _proc in launches] == ["warmup.json"]
    finally:
        _close(prewarm)
    assert all(proc.poll() is not None and not path.parent.exists() for path, proc in launches)


@pytest.mark.parametrize("config", [
    {"runtime": None, "preload_mdf": True, "preload_can": True},
    {"runtime": None, "preload_mdf": False, "preload_can": 1},
    {"runtime": None, "preload_mdf": False, "preload_family": "unknown"},
    {"runtime": None, "preload_mdf": False, "preload_family": []},
    {"runtime": None, "preload_mdf": False, "preload_can": True, "preload_family": "tdms"},
    {"runtime": None, "preload_can": True},
])
def test_worker_refuses_an_invalid_warmup_config(tmp_path, config):
    from mf4_analyzer.io import import_worker as worker

    root = tmp_path / "tracelab-import-config"
    root.mkdir()
    (root / "warmup.json").write_text(json.dumps(config), encoding="utf-8")
    assert worker.main(root / "warmup.json") == 2
    assert not (root / "ready.json").exists()


@pytest.mark.parametrize("family,broken", [(None, False), ("tdms", False), ("tdms", True)])
def test_ordinary_prewarm_loads_pandas_and_reports_optional_family(
    tmp_path, monkeypatch, family, broken,
):
    import numpy as np
    from pandas.testing import assert_frame_equal
    from mf4_analyzer.io import import_process as process

    method = "load_csv"
    path = _csv(tmp_path)
    if family == "tdms" and not broken:
        tdms = pytest.importorskip("nptdms")
        path = tmp_path / "samples.tdms"
        with tdms.TdmsWriter(path) as writer:
            writer.write_segment([tdms.ChannelObject(
                "A", "Signal", np.arange(4.), {"wf_increment": .25})])
        method = "load_tdms"
    cold = run_import(method, path)
    if broken:
        package = tmp_path / "nptdms"
        package.mkdir()
        (package / "__init__.py").write_text("raise ImportError('test optional family failure')")
        monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    launches = _observed_launches(monkeypatch)
    idle = process.MdfImportPrewarm()
    try:
        options = {"preload_family": family} if family is not None else {}
        idle.start(preload_mdf=False, **options)
        _wait_ready(idle, method)
        warmup, _ = launches[0]
        facts = process._read_json(warmup.with_name("ready.json"), 65536)
        assert facts["pandas_loaded"] is True
        assert facts["preload_family"] == family
        assert (facts["family_ms"] is None) == (family is None)
        assert (facts["family_error"] is not None) == broken
        if broken:
            assert "test optional family failure" in facts["family_error"]
            diagnostic = warmup.with_name("stderr.log").read_text(encoding="utf-8")
            assert "Traceback" in diagnostic and facts["family_error"] in diagnostic
        warm = run_import(method, path, prewarm=idle)
        assert len(launches) == 1
        assert_frame_equal(warm[0], cold[0])
        assert warm[1:] == cold[1:]
    finally:
        _close(idle)


def test_prewarm_rejects_combined_can_and_ordinary_family():
    from mf4_analyzer.io.import_process import MdfImportPrewarm

    with pytest.raises(ValueError, match="CAN"):
        MdfImportPrewarm().start(preload_mdf=False, preload_can=True, preload_family="tdms")



def test_exit_after_publish_flushes_before_exiting(monkeypatch):
    import io
    from mf4_analyzer.io import import_worker as worker

    events = []

    class Stream(io.StringIO):
        def flush(self):
            events.append("flush")

    with monkeypatch.context() as context:
        context.setattr(sys, "stdout", Stream())
        context.setattr(sys, "stderr", None)
        context.setattr(worker.logging, "shutdown", lambda: events.append("logging"))
        context.setattr(worker.faulthandler, "disable", lambda: events.append("faulthandler"))
        context.setattr(worker.os, "_exit", lambda code: events.append(code))
        worker.exit_after_publish(3)
    assert events == ["flush", "logging", "faulthandler", 3]


@pytest.mark.parametrize("terminal,code", [
    ("complete", None), ("failed", "data_error"), ("failed", "resource_limit"),
    ("failed", "cancelled"),
])
def test_quick_worker_exit_preserves_terminal_and_buffered_stderr(tmp_path, monkeypatch, terminal, code):
    from mf4_analyzer.io import import_process as process

    script = """
from pathlib import Path
import sys
from mf4_analyzer.io import import_worker as worker
sys.stderr.reconfigure(line_buffering=False)
sys.stderr.write("worker stderr before fast exit")
code = sys.argv[2]
if code == "data_error":
    def reject(*args, **kwargs):
        raise ValueError("bad source")
    worker._dispatch = reject
elif code == "resource_limit":
    def reject(*args, **kwargs):
        raise worker.ImportResourceError("test admission", 2, 1)
    worker._dispatch = reject
elif code == "cancelled":
    Path(sys.argv[1]).with_name("cancel").touch()
worker.exit_after_publish(worker.main(sys.argv[1]))
"""
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", script, str(request), str(code)])
    launches = _observed_launches(monkeypatch)
    read_json = process._read_json
    observed = []

    def observe(path, size):
        value = read_json(path, size)
        if path.name == "outcome.json":
            observed.append((value, path.with_name("stderr.log").read_bytes()))
        return value

    monkeypatch.setattr(process, "_read_json", observe)
    if code is None:
        frame, _, _ = run_import("load_csv", _csv(tmp_path))
        assert frame["signal"].tolist() == [1, 2, 3]
    else:
        with pytest.raises(ImportProcessError) as caught:
            run_import("load_csv", _csv(tmp_path))
        assert caught.value.code == code
    [(outcome, stderr)] = observed
    assert outcome["state"] == terminal and outcome.get("code") == code
    assert b"worker stderr before fast exit" in stderr
    assert launches[0][1].returncode == (0 if code is None else 1)


def test_import_child_modules_register_no_project_atexit_callbacks():
    script = """
import atexit
import sys
project = []
original = atexit.register
def register(function, *args, **kwargs):
    module = sys._getframe(1).f_globals["__name__"]
    if module.startswith("mf4_analyzer."):
        project.append(module)
    return original(function, *args, **kwargs)
atexit.register = register
from mf4_analyzer.io import import_worker, import_transport, loader
import pandas
import_worker._initialize_runtime(None)
assert not project, project
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_worker_reports_a_refusal_after_many_charges_as_resource_limit(tmp_path, monkeypatch):
    """Cross-format plan 2026-12-11 T1: 250k charges of one label used to put a
    ~15 MB ledger in outcome.json, over the 8 MiB read cap, so the parent saw
    internal_error instead of the refusal. The next import must still work."""
    from mf4_analyzer.io import import_process as process
    script = '''
import sys
from mf4_analyzer.io import import_worker as worker
from mf4_analyzer.io.import_limits import ImportBudget, ImportLimits
def many_charges(*args, **kwargs):
    budget = ImportBudget(ImportLimits(max_memory_bytes=52_000_000))
    for _ in range(250_000):
        budget.reserve(208, label="CAN retained frames")
    budget.reserve(4_096, label="CAN retained frames", phase="can_scan")
worker._dispatch = many_charges
raise SystemExit(worker.main(sys.argv[1]))
'''
    error = _run_scripted_child(tmp_path, monkeypatch, script)
    assert error.code == "resource_limit"
    assert error.resource.resource_kind == "memory_estimate"
    assert error.resource.unit == "bytes"
    assert error.resource.requested == 52_004_096
    assert error.resource.limit == 52_000_000
    assert error.resource.phase == "can_scan"
    assert error.resource.label == "CAN retained frames"
    assert len(error.request_id) == 32
    assert ("CAN retained frames", 4_096) in [
        (item.name, item.amount) for item in error.resource.components]
    monkeypatch.undo()
    frame, channels, _ = run_import("load_csv", _csv(tmp_path))
    assert frame["signal"].tolist() == [1, 2, 3]


# Cross-format plan 2026-12-11 T2a: the worker's cancel_check and progress
# closures used to stat the cancel file on every call (~3 us each, ~8 s over
# a 2.8M-line ASC). They now poll it at most once per CANCEL_POLL_SECONDS.

_HOT_LOOP_CHILD = '''
import pathlib, sys
from mf4_analyzer.io import import_worker as worker
from mf4_analyzer.io.loader import DataLoader
real_exists = pathlib.Path.exists
stats = [0]
def counting_exists(self, *args, **kwargs):
    if self.name == "cancel":
        stats[0] += 1
    return real_exists(self, *args, **kwargs)
pathlib.Path.exists = counting_exists
def hot_reader(method, path, kwargs, progress, cancel_check=None):
    calls = %(calls)d
    for index in range(calls):
        cancel_check()
        progress(index, calls)
    if stats[0] > calls // 100:
        raise RuntimeError(f"cancel file stat {stats[0]} times for {calls} calls")
    return DataLoader.load_csv(path)
worker._dispatch = hot_reader
raise SystemExit(worker.main(sys.argv[1]))
'''


def test_worker_cancel_poll_does_not_stat_per_call(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process as process
    script = _HOT_LOOP_CHILD % {"calls": 300_000}
    monkeypatch.setattr(process, "_worker_command", lambda request: [
        sys.executable, "-c", script, str(request)])
    frame, _channels, _units = run_import("load_csv", _csv(tmp_path))
    assert frame["signal"].tolist() == [1, 2, 3]


@pytest.mark.parametrize("poll", ["cancel_check", "progress"])
def test_worker_hot_loop_still_stops_promptly_on_cancel(tmp_path, monkeypatch, poll):
    from mf4_analyzer.io import import_process as process
    call = "cancel_check()" if poll == "cancel_check" else "progress(1, 2)"
    script = f'''
import sys
from pathlib import Path
from mf4_analyzer.io import import_worker as worker
def hot_reader(method, path, kwargs, progress, cancel_check=None):
    (Path(sys.argv[1]).parent / "looping").write_text("1")
    while True:
        {call}
worker._dispatch = hot_reader
raise SystemExit(worker.main(sys.argv[1]))
'''
    requests = []

    def command(request):
        requests.append(Path(request))
        return [sys.executable, "-c", script, str(request)]

    monkeypatch.setattr(process, "_worker_command", command)
    marks = {}

    def cancel_check():
        if requests and (requests[0].parent / "looping").exists():
            marks.setdefault("cancel", time.monotonic())
            return True
        return False

    # A long grace: only a cooperative stop returns quickly.
    with pytest.raises(ImportProcessError) as caught:
        run_import("load_csv", _csv(tmp_path), cancel_check=cancel_check,
                   limits=replace(default_limits(), cancel_grace_seconds=20.0))
    assert caught.value.code == "cancelled"
    assert time.monotonic() - marks["cancel"] < 3
    monkeypatch.undo()
    assert run_import("load_csv", _csv(tmp_path))[0]["signal"].tolist() == [1, 2, 3]
