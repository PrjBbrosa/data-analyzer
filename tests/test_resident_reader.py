"""One reader process parses file after file and is replaced when it must not go on.

Order is fixed with events or by the reader's own state, never by waiting long
enough.
"""
from __future__ import annotations

from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from mf4_analyzer.io import import_process as process
from mf4_analyzer.io import import_workspace, resident_reader
from mf4_analyzer.io.import_limits import (
    BlfDecodeLimits, ImportLimits, ImportMemoryAttempt, default_limits,
)
from mf4_analyzer.io.import_process import ImportProcessError, run_import
from mf4_analyzer.io.resident_reader import ResidentReader

MIB = 1 << 20
LIMITS = ImportLimits(max_memory_bytes=1024 * MIB, max_output_bytes=256 * MIB)

# A real reader whose parser misbehaves for files with these names.
_MISCHIEF = '''
import os, sys, time
from mf4_analyzer.io import import_worker as worker
from mf4_analyzer.io.import_limits import get_import_budget
worker.get_import_budget = get_import_budget
real_dispatch = worker._dispatch
kept = []
def dispatch(method, path, kwargs, progress, cancel_check=None):
    name = path.stem.split("-")[0]
    if name == "noisy":
        print("noise of the first file", file=sys.stderr, flush=True)
    elif name == "crash":
        os.abort()
    elif name == "quit":
        os._exit(17)
    elif name == "hang":
        time.sleep(120)
    elif name == "wait":
        while True:
            cancel_check()
            time.sleep(.005)
    elif name == "large" and len(kept) >= int(os.environ.get("TEST_EARLIER_FILES", "0")):
        with open(os.environ["TEST_LIMIT_LOG"], "a") as stream:
            stream.write(str(os.getpid()) + "\\n")
        raise worker.ImportResourceError("test ledger", 2, 1)
    elif name == "tight":
        # Needs a budget between the one with a resident process and without.
        with open(os.environ["TEST_LIMIT_LOG"], "a") as stream:
            stream.write(str(os.getpid()) + "\\n")
        worker.get_import_budget().reserve(int(os.environ["TEST_NEEDED_BYTES"]), label="test")
    kept.append(name)
    return real_dispatch(method, path, kwargs, progress, cancel_check)
worker._dispatch = dispatch
worker.exit_after_publish(worker.main(sys.argv[1]))
'''


def _available(monkeypatch, mib):
    """What the reader's own memory check sees; budgets have their own."""
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: int(mib * MIB))


@pytest.fixture(autouse=True)
def _enough_memory(monkeypatch):
    """How much memory this machine has free right now is not under test."""
    _available(monkeypatch, 8192)
    monkeypatch.setattr(resident_reader, "_sweep_abandoned_once", lambda: None)


@pytest.fixture
def launches(monkeypatch):
    seen = []
    launch = process._launch_worker

    def observe(request_path, diagnostics):
        proc = launch(request_path, diagnostics)
        seen.append((Path(request_path), proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", observe)
    return seen


@pytest.fixture
def make_reader():
    readers = []

    def make(**options):
        reader = ResidentReader(**options)
        readers.append(reader)
        reader.start()
        return reader

    yield make
    for reader in readers:
        reader.close()
        if reader._thread is not None:
            reader._thread.join(timeout=20)
        assert not reader.running and not reader.alive


def _mischief(monkeypatch):
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", _MISCHIEF, str(request)])


def _until(condition, seconds=30):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(.005)


def _ready(reader, method="load_csv"):
    _until(lambda: reader.accepts(method) or not reader.running)
    assert reader.accepts(method), "the reader gave up before it was ready"


def _csv(tmp_path, name="good", first=1):
    path = tmp_path / f"{name}.csv"
    path.write_text(f"Time,signal\n0,{first}\n0.1,2\n0.2,3\n")
    return path


def _read(reader, path, method="load_csv", **options):
    options.setdefault("limits", LIMITS)
    return run_import(method, path, prewarm=reader, **options)


def _values(result):
    return result[0]["signal"].tolist()


def _names(launches):
    return [path.name for path, _proc in launches]


def _error(callback):
    with pytest.raises(ImportProcessError) as caught:
        callback()
    return caught.value


# ---- failures stay with their own file ---------------------------------------

def test_bad_file_between_two_good_ones_uses_a_new_process_for_the_next(
    tmp_path, launches, make_reader,
):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"PKnope")
    cold = _error(lambda: run_import("load_excel", bad, limits=LIMITS))
    launches.clear()
    reader = make_reader()
    _ready(reader)
    assert _values(_read(reader, _csv(tmp_path, "one"))) == [1, 2, 3]

    warm = _error(lambda: _read(reader, bad, "load_excel"))

    assert (warm.code, str(warm), warm.returncode) == (cold.code, str(cold), cold.returncode)
    first = launches[0][1]
    assert first.poll() is not None, "the failed import returned before its process was gone"
    _ready(reader)
    assert _values(_read(reader, _csv(tmp_path, "two", first=5))) == [5, 2, 3]
    assert _names(launches) == ["warmup.json", "warmup.json"]
    _until(lambda: not launches[0][0].parent.exists())


@pytest.mark.parametrize("name,code,returncode", [
    ("crash", "native_crash", None), ("quit", "internal_error", 17),
    ("hang", "timeout", None), ("wait", "cancelled", None), ("large", "resource_limit", None),
])
def test_each_failure_only_affects_its_own_file(
    tmp_path, monkeypatch, launches, make_reader, name, code, returncode,
):
    _mischief(monkeypatch)
    monkeypatch.setenv("TEST_LIMIT_LOG", str(tmp_path / "attempts"))
    reader = make_reader()
    _ready(reader)
    limits, cancel = LIMITS, None
    if name == "hang":
        limits = replace(LIMITS, timeout_seconds=1.0, cancel_grace_seconds=.1)
    elif name == "wait":
        # The request is out once its status arrives; cancel only then.
        seen = threading.Event()
        cancel = seen.is_set
    error = _error(lambda: _read(
        reader, _csv(tmp_path, name), limits=limits, cancel_check=cancel,
        progress_callback=(lambda *_args: seen.set()) if name == "wait" else None))
    assert error.code == code
    if returncode is not None:
        assert error.returncode == returncode
    if name == "crash":
        assert "Fatal Python error" in error.detail
    assert launches[0][1].poll() is not None
    if name == "large":
        # Its memory is kept free until the next open asks for a reader.
        _until(lambda: not reader.running)
        reader.start()
    _ready(reader)
    assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    assert _names(launches) == ["warmup.json", "warmup.json"]


def test_outcome_of_another_request_is_never_used(tmp_path, monkeypatch, launches, make_reader):
    script = '''
import sys
from mf4_analyzer.io import import_worker as worker
publish = worker._publish
def stale(path, payload):
    if path.name == "outcome.json":
        payload = dict(payload, request_id="0" * 32)
    publish(path, payload)
worker._publish = stale
worker.exit_after_publish(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", script, str(request)])
    reader = make_reader()
    _ready(reader)
    error = _error(lambda: _read(reader, _csv(tmp_path)))
    assert error.code == "internal_error" and "身份不匹配" in str(error)
    assert launches[0][1].poll() is not None


def test_diagnostics_of_one_file_do_not_reach_the_next(
    tmp_path, monkeypatch, launches, make_reader,
):
    _mischief(monkeypatch)
    reader = make_reader()
    _ready(reader)
    assert _values(_read(reader, _csv(tmp_path, "noisy"))) == [1, 2, 3]
    log = launches[0][0].with_name("stderr.log").read_text(encoding="utf-8")
    assert "noise of the first file" in log, "the shared log must hold it for this test to mean anything"
    error = _error(lambda: _read(reader, _csv(tmp_path, "quit")))
    assert error.returncode == 17
    assert "noise of the first file" not in error.detail


def test_request_log_is_closed_before_the_outcome_is_published(
    tmp_path, monkeypatch, launches, make_reader,
):
    """The parent deletes the directory at once; Windows refuses that for an open file."""
    log = tmp_path / "published"
    monkeypatch.setenv("TEST_PUBLISH_LOG", str(log))
    monkeypatch.setattr(process, "_worker_command", lambda path: [
        sys.executable, "-c", """
import faulthandler, os, sys
from mf4_analyzer.io import import_worker as worker
publish = worker._publish
def spy(path, value):
    if path.name == "outcome.json":
        with open(os.environ["TEST_PUBLISH_LOG"], "a") as stream:
            stream.write(str(faulthandler.is_enabled()) + "\\n")
    publish(path, value)
worker._publish = spy
worker.exit_after_publish(worker.main(sys.argv[1]))
""", str(path)])
    reader = make_reader()
    _ready(reader)
    for _ in range(2):
        assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    assert log.read_text().split() == ["False", "False"]


# ---- resource limits -----------------------------------------------------------

def _limit_case(tmp_path, monkeypatch, *, earlier):
    _mischief(monkeypatch)
    log = tmp_path / "attempts"
    monkeypatch.setenv("TEST_LIMIT_LOG", str(log))
    monkeypatch.setenv("TEST_EARLIER_FILES", str(earlier))
    return log


def test_used_reader_over_the_limit_reads_once_more_in_a_new_process(
    tmp_path, monkeypatch, launches, make_reader,
):
    log = _limit_case(tmp_path, monkeypatch, earlier=1)
    reader = make_reader()
    _ready(reader)
    _read(reader, _csv(tmp_path))
    fresh = replace(LIMITS, max_memory_bytes=1100 * MIB)
    asked = []

    def refresh():
        # The used process is gone, so the new budget sees its memory.
        asked.append(launches[0][1].poll() is not None)
        return fresh

    result = _read(reader, _csv(tmp_path, "large", first=7), refresh_limits=refresh)

    assert _values(result) == [7, 2, 3]
    assert asked == [True]
    assert _names(launches) == ["warmup.json", "request.json"]
    assert len(log.read_text().splitlines()) == 1


def test_file_too_large_for_a_new_process_is_refused_after_one_more_read(
    tmp_path, monkeypatch, launches, make_reader,
):
    log = _limit_case(tmp_path, monkeypatch, earlier=0)
    reader = make_reader()
    _ready(reader)
    _read(reader, _csv(tmp_path))
    requests = []
    launch = process._launch_worker

    def record(request_path, diagnostics):
        requests.append(json.loads(Path(request_path).read_text()))
        return launch(request_path, diagnostics)

    monkeypatch.setattr(process, "_launch_worker", record)
    error = _error(lambda: _read(reader, _csv(tmp_path, "large")))
    assert error.code == "resource_limit"
    assert len(log.read_text().splitlines()) == 2
    # The caller's own limits are kept when it offers no way to refresh them.
    assert [item["limits"]["max_memory_bytes"] for item in requests] == [LIMITS.max_memory_bytes]


@pytest.mark.parametrize("resident", [True, False])
def test_a_new_process_over_the_limit_is_not_read_again(
    tmp_path, monkeypatch, launches, make_reader, resident,
):
    log = _limit_case(tmp_path, monkeypatch, earlier=0)
    reader = None
    if resident:
        reader = make_reader()
        _ready(reader)
    error = _error(lambda: _read(reader, _csv(tmp_path, "large")))
    assert error.code == "resource_limit"
    assert len(log.read_text().splitlines()) == 1
    assert len(launches) == 1


@pytest.mark.parametrize("earlier", [0, 1])
@pytest.mark.parametrize("released_mib,fits", [(160, True), (0, False)])
def test_default_budget_refusal_is_retried_only_with_a_larger_budget(
    tmp_path, monkeypatch, launches, make_reader, earlier, released_mib, fits,
):
    """The reader's own memory lowers the budget; its release may make the file fit."""
    from mf4_analyzer.io import import_limits

    _mischief(monkeypatch)
    log = tmp_path / "attempts"
    monkeypatch.setenv("TEST_LIMIT_LOG", str(log))
    with_reader = 1640 * MIB
    monkeypatch.setenv("TEST_NEEDED_BYTES", str(with_reader // 4 + 20 * MIB))
    reader = make_reader()
    _ready(reader)
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: with_reader + (
        released_mib * MIB if launches[0][1].poll() is not None else 0))
    for _ in range(earlier):
        _read(reader, _csv(tmp_path), limits=None)
    tight = _csv(tmp_path, "tight", first=8)
    if fits:
        assert _values(_read(reader, tight, limits=None)) == [8, 2, 3]
        assert _names(launches) == ["warmup.json", "request.json"]
        assert len(log.read_text().splitlines()) == 2
        return
    error = _error(lambda: _read(reader, tight, limits=None))
    assert error.code == "resource_limit"
    assert error.resource.limit == with_reader // 4
    assert _names(launches) == ["warmup.json"]
    assert len(log.read_text().splitlines()) == 1


@pytest.mark.parametrize("budget", ["fixed", "refreshed_but_equal"])
def test_working_set_limit_on_a_first_request_is_checked_in_a_new_process(
    tmp_path, monkeypatch, launches, make_reader, budget,
):
    """Libraries loaded for other formats must not cost a file its budget.

    With plenty of free memory the default budget sits at its cap, so releasing
    the reader does not raise it. The reader's own memory still counted.
    """
    _mischief(monkeypatch)
    reader = make_reader()
    _ready(reader)
    resident = launches[0][1].pid
    monkeypatch.setattr(process, "_rss_bytes",
                        lambda pid: LIMITS.max_memory_bytes + 1 if pid == resident else 10 * MIB)
    # Parses for as long as nobody stops it, so the first check is always met.
    limits = replace(LIMITS, timeout_seconds=3.0)
    refresh = {} if budget == "fixed" else {"refresh_limits": lambda: limits}
    error = _error(lambda: _read(reader, _csv(tmp_path, "wait"), limits=limits, **refresh))
    assert error.code == "timeout", "the second read got its own time and met no memory limit"
    assert _names(launches) == ["warmup.json", "request.json"]


def test_one_time_attempt_gets_a_new_process_after_the_reader_is_gone(
    tmp_path, monkeypatch, launches, make_reader,
):
    from mf4_analyzer.io import import_limits

    source = _csv(tmp_path)
    reader = make_reader()
    _ready(reader)
    _read(reader, source)
    resident = launches[0][1]
    checked = []
    monkeypatch.setattr(process, "_available_memory_bytes",
                        lambda: checked.append(resident.poll() is not None) or 8 << 30)
    attempt = ImportMemoryAttempt(LIMITS, 512 * MIB, 64 * MIB, 128 * MIB,
                                  import_limits.import_memory_format("load_csv", source))
    if not process._attempt_monitor_ready():
        pytest.skip("this platform cannot monitor one-time attempts")
    result = run_import("load_csv", source, prewarm=reader, import_attempt=attempt,
                        expected_snapshot=process.source_snapshot(source))
    assert _values(result) == [1, 2, 3]
    assert _names(launches) == ["warmup.json", "request.json"]
    assert checked and all(checked), "free memory was judged while the reader still held some"


# ---- replacing a healthy process -------------------------------------------------

def test_memory_growth_replaces_the_process_and_the_next_file_opens(
    tmp_path, monkeypatch, launches, make_reader,
):
    monkeypatch.setattr(resident_reader, "_working_set", lambda proc, job: 1 << 40)
    reader = make_reader()
    _ready(reader)
    assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    _until(lambda: launches[0][1].poll() is not None)
    assert _values(_read(reader, _csv(tmp_path, first=4))) == [4, 2, 3]
    assert len(launches) > 1 and launches[1][1].pid != launches[0][1].pid


def test_growth_is_measured_against_the_loaded_reader(tmp_path, launches, make_reader):
    """The reader reports its size with libraries loaded; small files stay below the limit."""
    reader = make_reader()
    _ready(reader)
    for _ in range(3):
        _read(reader, _csv(tmp_path))
    baseline = reader._process.baseline
    assert baseline > 20 * MIB
    assert _names(launches) == ["warmup.json"]


def test_request_limit_replaces_the_process(tmp_path, monkeypatch, launches, make_reader):
    monkeypatch.setattr(resident_reader, "MAX_REQUESTS", 2)
    reader = make_reader()
    for number in range(1, 5):
        _ready(reader)
        assert _values(_read(reader, _csv(tmp_path, first=number))) == [number, 2, 3]
    assert _names(launches)[:2] == ["warmup.json", "warmup.json"]
    assert "request.json" not in _names(launches)


def test_changed_extension_runtime_replaces_the_process(
    tmp_path, monkeypatch, launches, make_reader,
):
    reader = make_reader()
    _ready(reader)
    _read(reader, _csv(tmp_path))
    identity = process._runtime_identity()
    changed = {"mode": "source", "app_root": str(Path(process.__file__).resolve().parents[2]),
               "generation": 7, "components": {}}
    assert changed != identity
    lease = reader.claim("load_csv", changed)
    assert lease is None and reader.replaced_because == "runtime_changed"
    _until(lambda: launches[0][1].poll() is not None)
    _ready(reader)
    assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]


@pytest.mark.parametrize("part", ["root", "log"])
def test_missing_private_directory_replaces_the_process(tmp_path, launches, make_reader, part):
    import shutil

    reader = make_reader()
    _ready(reader)
    _read(reader, _csv(tmp_path))
    root = launches[0][0].parent
    if os.name == "nt":
        pytest.skip("Windows does not let a cleaner delete files that are open")
    shutil.rmtree(root) if part == "root" else (root / "stderr.log").unlink()
    assert _values(_read(reader, _csv(tmp_path, first=9))) == [9, 2, 3]
    _until(lambda: launches[0][1].poll() is not None)
    _ready(reader)


# ---- order of retiring and claiming ------------------------------------------------

def _hold_first_reap(monkeypatch):
    reaping, release = threading.Event(), threading.Event()
    reap, calls = process._reap_worker, []

    def held(*args):
        calls.append(1)
        if len(calls) == 1:
            reaping.set()
            assert release.wait(30)
        reap(*args)

    monkeypatch.setattr(process, "_reap_worker", held)
    return reaping, release


def test_failed_reader_is_unavailable_before_it_is_told_to_exit(
    tmp_path, monkeypatch, launches, make_reader,
):
    """The next file must never be handed to the process that is leaving."""
    reaping, release = _hold_first_reap(monkeypatch)
    reader = make_reader()
    _ready(reader)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"\x00\x01")
    errors = []
    failing = threading.Thread(target=lambda: errors.append(_error(lambda: _read(reader, bad))),
                               daemon=True)
    failing.start()
    try:
        assert reaping.wait(30)
        assert reader.alive and not reader.accepts("load_csv")
        assert reader.claim("load_csv", process._runtime_identity()) is None
    finally:
        release.set()
        failing.join(timeout=30)
    assert [error.code for error in errors] == ["data_error"]
    assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]


def test_good_file_opens_while_the_retired_process_is_still_leaving(
    tmp_path, monkeypatch, launches, make_reader,
):
    reaping, release = _hold_first_reap(monkeypatch)
    monkeypatch.setattr(resident_reader, "MAX_REQUESTS", 1)
    reader = make_reader(claim_wait_seconds=60)
    _ready(reader)
    _read(reader, _csv(tmp_path))
    try:
        assert reaping.wait(30)
        old = launches[0][1]
        assert _values(_read(reader, _csv(tmp_path, first=6))) == [6, 2, 3]
        assert old.poll() is None, "the old process was gone too early to prove anything"
        assert launches[1][1] is not old
    finally:
        release.set()


# ---- published files that Windows briefly refuses to open -----------------------------

def _denied():
    # The C runtime sets no winerror (lesson windows-open-access-denied-has-no-winerror).
    return PermissionError(13, "Permission denied")


@pytest.mark.parametrize("name", ["outcome.json", "manifest.json"])
def test_parent_waits_out_a_short_refusal_of_a_published_file(
    tmp_path, monkeypatch, launches, make_reader, name,
):
    from mf4_analyzer.io import import_transport

    reader = make_reader()
    _ready(reader)
    refused = []

    def flaky(real, wanted):
        def read(path, *args, **kwargs):
            if wanted(Path(path)) and len(refused) < 3:
                refused.append(path)
                raise _denied()
            return real(path, *args, **kwargs)
        return read

    if name == "outcome.json":
        monkeypatch.setattr(process, "_read_json",
                            flaky(process._read_json, lambda path: path.name == name))
    else:
        monkeypatch.setattr(import_transport, "read_import_result",
                            flaky(import_transport.read_import_result, lambda path: True))
    assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    assert len(refused) == 3 and _names(launches) == ["warmup.json"]


def test_parent_reports_a_lasting_refusal_within_a_bound(
    tmp_path, monkeypatch, launches, make_reader,
):
    monkeypatch.setattr(process, "_STATUS_DENIED_GRACE_SECONDS", .2)
    reader = make_reader()
    _ready(reader)
    real = process._read_json

    def refuse(path, limit):
        if Path(path).name == "outcome.json":
            raise _denied()
        return real(path, limit)

    monkeypatch.setattr(process, "_read_json", refuse)
    error = _error(lambda: _read(reader, _csv(tmp_path)))
    assert error.code == "internal_error" and "无法打开" in str(error)
    assert launches[0][1].poll() is not None


@pytest.mark.parametrize("refusals", [3, 10**9])
def test_reader_waits_out_or_gives_up_on_a_refused_request(
    tmp_path, monkeypatch, launches, make_reader, refusals,
):
    """It must never skip a request silently: the parent would wait for its timeout."""
    script = f'''
import sys
from pathlib import Path
from mf4_analyzer.io import import_process, import_worker as worker
import_process._STATUS_DENIED_GRACE_SECONDS = .3
real, left = worker._read_json, [{refusals}]
def read(path, limit):
    if Path(path).name == "request.json" and left[0] > 0:
        left[0] -= 1
        raise PermissionError(13, "Permission denied")
    return real(path, limit)
worker._read_json = read
worker.exit_after_publish(worker.main(sys.argv[1]))
'''
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", script, str(request)])
    reader = make_reader()
    _ready(reader)
    if refusals == 3:
        assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
        return
    error = _error(lambda: _read(reader, _csv(tmp_path)))
    assert error.code == "internal_error" and error.returncode == 2


# ---- libraries of the other formats -----------------------------------------------------

def _loaded(reader):
    path = reader._process.root / "loaded.json"
    _until(path.exists)
    return json.loads(path.read_text(encoding="utf-8"))


def _fake_packages(tmp_path, monkeypatch, *names):
    """Packages that fail to import, found ahead of the installed ones."""
    for name in names:
        package = tmp_path / "broken" / name
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f"raise ImportError('no {name} here')\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "broken"))


def test_reader_loads_every_format_after_it_is_ready(launches, make_reader):
    pytest.importorskip("asammdf")
    pytest.importorskip("cantools")
    from mf4_analyzer.io import import_worker

    reader = make_reader()
    _ready(reader)
    assert reader.accepts("load_mf4") and reader.accepts("load_can_log")
    facts = _loaded(reader)
    assert {*facts["loaded_ms"], *facts["missing"]} == {
        name for name, _modules in import_worker._LATER_LIBRARIES}
    assert "can" in facts["loaded_ms"]
    # CAN came last and left the already loaded asammdf in place.
    assert reader.accepts("load_mf4")


def test_missing_optional_libraries_keep_the_reader_useful(
    tmp_path, monkeypatch, launches, make_reader,
):
    _fake_packages(tmp_path, monkeypatch, "av", "scipy")
    reader = make_reader()
    _ready(reader)
    facts = _loaded(reader)
    assert {"av", "scipy"} <= {text.split()[-2] for text in facts["missing"].values()}
    assert "excel" in facts["loaded_ms"], "one missing library stopped the rest"
    # The failed import is not quoted by a later file's own error.
    assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    assert "no av here" not in launches[0][0].with_name("stderr.log").read_text()
    assert _names(launches) == ["warmup.json"]


def test_reader_without_asammdf_serves_can_logs_and_refuses_mdf(
    tmp_path, monkeypatch, launches, make_reader,
):
    pytest.importorskip("cantools")
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    _fake_packages(tmp_path, monkeypatch, "asammdf")
    reader = make_reader()
    _ready(reader)
    assert not reader.accepts("load_mf4") and not reader.accepts("probe_mdf")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    decoded = _read(reader, blf, "load_can_log", kwargs={"dbc_paths": [str(dbc)]})
    assert "EngineSpeed" in decoded[1]
    assert _names(launches) == ["warmup.json"]


def test_request_goes_ahead_of_the_libraries_still_to_load(
    tmp_path, monkeypatch, launches, make_reader,
):
    """The second library waits for a file that only this test writes."""
    gate, reached = tmp_path / "go-on", tmp_path / "reached"
    script = f"""
import os, sys, time
from mf4_analyzer.io import import_worker as worker
dispatch, load_one = worker._dispatch, worker._LaterLibraries.load_one
order = []
def loading(self):
    if self._pending:
        if len(order) == 1:
            # Loading the first library takes until the request has been sent.
            open({str(reached)!r}, "w").close()
            while not os.path.exists({str(gate)!r}):
                time.sleep(.002)
        order.append(self._pending[0][0])
    return load_one(self)
def parsing(*args):
    with open({str(tmp_path / 'order')!r}, "w") as stream:
        stream.write(" ".join(order))
    return dispatch(*args)
worker._LaterLibraries.load_one, worker._dispatch = loading, parsing
worker.exit_after_publish(worker.main(sys.argv[1]))
"""
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", script, str(request)])
    reader = make_reader()
    _ready(reader)
    _until(reached.exists)
    results = []

    def read():
        results.append(_read(reader, _csv(tmp_path)))

    reading = threading.Thread(target=read, daemon=True)
    reading.start()
    request = reader._process.root / "tracelab-import-1" / "request.json"
    _until(request.exists)
    gate.touch()
    reading.join(timeout=30)
    assert _values(results[0]) == [1, 2, 3]
    # Only the library that was already loading came before the request.
    assert len((tmp_path / "order").read_text().split()) == 2
    assert len(_loaded(reader)["loaded_ms"]) > 2, "loading went on after the request"


# ---- results ------------------------------------------------------------------------

def test_mixed_formats_match_a_new_process_for_each_file(
    tmp_path, monkeypatch, launches, make_reader,
):
    pytest.importorskip("asammdf")
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    import numpy as np
    from pandas.testing import assert_frame_equal
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc
    from tests._helpers.mf4_factory import write_single_channel_mf4

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    mf4 = write_single_channel_mf4(tmp_path / "one.mf4")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=15)
    jobs = [("load_mf4", mf4, {}), ("load_can_log", blf, {"dbc_paths": [str(dbc)]}),
            ("load_mf4", mf4, {}), ("load_csv", _csv(tmp_path), {}),
            ("load_can_log", blf, {"dbc_paths": [str(dbc)]})]
    cold = [run_import(method, path, kwargs=dict(kwargs), limits=LIMITS)
            for method, path, kwargs in jobs]
    launches.clear()
    reader = make_reader()
    _ready(reader, "load_mf4")
    warm = [_read(reader, path, method, kwargs=dict(kwargs)) for method, path, kwargs in jobs]
    assert _names(launches) == ["warmup.json"]
    for (method, _path, _kwargs), left, right in zip(jobs, warm, cold, strict=True):
        assert list(left[1]) == list(right[1]) and dict(left[2]) == dict(right[2])
        if method == "load_can_log":
            for channel in left[1]:
                np.testing.assert_array_equal(np.asarray(left[0][channel]), np.asarray(right[0][channel]))
        else:
            assert_frame_equal(left[0], right[0])


def test_timing_log_names_the_reader_and_keeps_the_worker_timings_last(
    tmp_path, monkeypatch, caplog, launches, make_reader,
):
    monkeypatch.setenv(process.IMPORT_TIMINGS_ENV, "1")
    monkeypatch.setattr(resident_reader, "MAX_REQUESTS", 2)
    reader = make_reader()
    _ready(reader)
    with caplog.at_level(logging.INFO, logger="mf4_analyzer.io"):
        _read(reader, _csv(tmp_path))
        _read(reader, _csv(tmp_path))
        _read(reader, _csv(tmp_path))
    rows = [record.getMessage() for record in caplog.records
            if record.getMessage().startswith("Import timing")]
    assert len(rows) == 3
    assert "warm=True" in rows[0] and "reader_request=1 " in rows[0]
    assert "reader_request=2 reader_replaced=none " in rows[1]
    assert "reader_replaced=request_limit " in rows[2]
    for row in rows:
        assert "reader_wait_ms=" in row.partition(" worker_timings_ms=")[0]


# ---- lifetime -----------------------------------------------------------------------

@pytest.mark.parametrize("mib", [1536, 1126])
def test_reader_stays_with_the_memory_of_a_small_machine(
    tmp_path, monkeypatch, launches, make_reader, mib,
):
    _available(monkeypatch, mib)
    reader = make_reader()
    _ready(reader)
    for _ in range(3):
        assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    assert _names(launches) == ["warmup.json"] and launches[0][1].poll() is None


def test_low_memory_state_does_not_switch_between_its_two_limits(monkeypatch):
    reader = ResidentReader()
    seen = []
    for mib in (1536, 1126, 1025, 1023, 1126, 1279, 1280, 1126, 922, 1126):
        _available(monkeypatch, mib)
        seen.append(reader.memory_is_low())
    assert seen == [False, False, False, True, True, True, False, False, True, True]
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: None)
    assert reader.memory_is_low() is False


def test_low_memory_reader_serves_files_that_follow_at_once_and_then_leaves(
    tmp_path, monkeypatch, launches, make_reader,
):
    reader = make_reader()
    _ready(reader)
    _available(monkeypatch, 922)
    # Five files dropped together must not cost four cold starts.
    monkeypatch.setattr(resident_reader, "LOW_MEMORY_LINGER_SECONDS", 60.0)
    for _ in range(5):
        assert _values(_read(reader, _csv(tmp_path))) == [1, 2, 3]
    assert _names(launches) == ["warmup.json"] and reader.alive

    monkeypatch.setattr(resident_reader, "LOW_MEMORY_LINGER_SECONDS", .1)
    reader._thread.join(timeout=20)
    assert not reader.running and not reader.alive
    assert _names(launches) == ["warmup.json"]
    assert not launches[0][0].parent.exists()


@pytest.mark.parametrize("low", [True, False])
def test_idle_reader_leaves_after_a_while_only_when_memory_is_low(
    monkeypatch, launches, make_reader, low,
):
    checked = threading.Event()

    def memory():
        checked.set()
        return (922 if low else 1536) * MIB

    monkeypatch.setattr(process, "_available_memory_bytes", memory)
    monkeypatch.setattr(resident_reader, "LOW_MEMORY_IDLE_SECONDS", 0.0)
    monkeypatch.setattr(resident_reader, "_IDLE_CHECK_SECONDS", .01)
    reader = make_reader()
    assert checked.wait(30)
    if low:
        reader._thread.join(timeout=20)
        assert not reader.alive
    else:
        checked.clear()
        assert checked.wait(30)
        assert reader.accepts("load_csv")


def test_reader_that_keeps_dying_is_replaced_once_and_retried_by_the_next_open(
    monkeypatch, launches, make_reader,
):
    monkeypatch.setattr(resident_reader, "_IDLE_CHECK_SECONDS", .01)
    reader = make_reader()
    for number in (1, 2):
        _until(lambda: len(launches) == number and reader.accepts("load_csv"))
        launches[-1][1].kill()
        launches[-1][1].wait(timeout=10)
    reader._thread.join(timeout=20)
    assert not reader.running and len(launches) == 2
    reader.start()
    _ready(reader)
    assert len(launches) == 3


def test_start_while_a_reader_is_leaving_is_not_lost(monkeypatch, launches, make_reader):
    reaping, release = _hold_first_reap(monkeypatch)
    reader = make_reader()
    _ready(reader)
    reader.discard()
    assert reaping.wait(30)
    reader.start()
    release.set()
    _ready(reader)
    assert len(launches) == 2


def _alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes
    handle = ctypes.windll.kernel32.OpenProcess(0x100000, False, pid)
    if not handle:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) != 0
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def test_reader_exits_when_its_parent_is_killed():
    script = '''
import sys, time
from mf4_analyzer.io.resident_reader import ResidentReader
reader = ResidentReader()
reader.start()
while not reader.accepts("load_csv"):
    time.sleep(.01)
print(reader._process.proc.pid, reader._process.root, flush=True)
time.sleep(120)
'''
    parent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        pid, root = parent.stdout.readline().strip().split(" ", 1)
        assert _alive(int(pid))
    finally:
        parent.kill()
        parent.wait(timeout=10)
        parent.stdout.close()
    _until(lambda: not _alive(int(pid)), 10)
    # Nobody could clean up, but the next session can tell that it is unused.
    assert import_workspace._abandoned(Path(root), now=time.time() + 3600)
    import shutil
    shutil.rmtree(root)


# ---- directories left by a dead session ---------------------------------------------------

def test_only_directories_without_a_living_owner_are_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(import_workspace.tempfile, "gettempdir", lambda: str(tmp_path))
    prefix = import_workspace.DIRECTORY_PREFIX

    def directory(name, *, lock=True):
        path = tmp_path / f"{prefix}{name}"
        path.mkdir()
        (path / "ready.json").write_text("{}")
        if lock:
            (path / "owner.lock").touch()
            os.utime(path / "owner.lock", (1, 1))
        return path

    dead = directory("dead")
    held = directory("held")
    older = directory("older", lock=False)
    young = directory("young")
    os.utime(young / "owner.lock")
    unrelated = tmp_path / "other"
    unrelated.mkdir()
    (unrelated / "owner.lock").touch()
    os.utime(unrelated / "owner.lock", (1, 1))
    with (held / "owner.lock").open("r+b") as stream:
        import_workspace._lock(stream, exclusive=False)
        assert import_workspace.remove_abandoned_directories() == 1
    assert not dead.exists()
    assert held.exists() and older.exists() and young.exists() and unrelated.exists()


def _refuse_removal(monkeypatch, *, times):
    """Windows keeps the files of a process that just crashed in use for a moment."""
    refused = []
    rmtree = import_workspace.shutil.rmtree

    def refuse(path, *args, **kwargs):
        if len(refused) < times:
            refused.append(Path(path))
            raise PermissionError(13, "in use", str(path))
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(import_workspace.shutil, "rmtree", refuse)
    return refused


def test_directory_refused_for_a_moment_is_still_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(import_workspace.tempfile, "tempdir", str(tmp_path))
    with import_workspace.private_directory() as root:
        (root / "request").mkdir()
        refused = _refuse_removal(monkeypatch, times=3)
    assert refused and not root.exists()


def test_directory_that_stays_in_use_is_left_for_a_later_sweep(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(import_workspace.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(import_workspace, "_REMOVE_SECONDS", .05)
    with caplog.at_level(logging.WARNING), import_workspace.private_directory() as root:
        (root / "request").mkdir()
        _refuse_removal(monkeypatch, times=10**6)
    assert "Cannot remove import directory" in caplog.text
    # Without its lock file no later sweep would recognise it.
    assert import_workspace._abandoned(root, now=time.time() + 3600)


def test_a_directory_that_cannot_be_removed_does_not_stop_the_replacement(
    tmp_path, monkeypatch, launches, make_reader,
):
    _mischief(monkeypatch)
    monkeypatch.setattr(import_workspace, "_REMOVE_SECONDS", .05)
    reader = make_reader()
    _ready(reader)
    _refuse_removal(monkeypatch, times=10**6)
    _error(lambda: _read(reader, _csv(tmp_path, "quit")))
    _ready(reader)
    assert _names(launches) == ["warmup.json", "warmup.json"]


def test_private_directory_is_held_while_in_use_and_gone_afterwards(tmp_path, monkeypatch):
    with import_workspace.private_directory() as root:
        os.utime(root / "owner.lock", (1, 1))
        assert not import_workspace._abandoned(root, now=time.time())
    assert not root.exists()


@pytest.mark.skipif(os.name == "nt", reason="the Job ends the Windows reader with its parent")
def test_directory_stays_while_only_the_reader_process_is_left(tmp_path):
    root = tmp_path / "tracelab-import-x"
    root.mkdir()
    (root / "owner.lock").touch()
    os.utime(root / "owner.lock", (1, 1))
    shared = import_workspace.share_directory(root)
    assert not import_workspace._abandoned(root, now=time.time())
    shared.close()
    assert import_workspace._abandoned(root, now=time.time())


def test_blf_budget_is_refreshed_for_the_second_read(monkeypatch):
    """Window side: the automatic BLF allowance is planned again, the timeout is kept."""
    from types import SimpleNamespace
    from mf4_analyzer.io import import_limits
    from mf4_analyzer.ui.main_window.import_coordinator import ImportCall, _Supervisor

    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: 4096 * MIB)
    base = replace(default_limits(), timeout_seconds=77.0)
    blf = BlfDecodeLimits.current(base, needed_bytes=1200 * MIB)
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: 4400 * MIB)
    request = SimpleNamespace(limits=base)
    thread = _Supervisor(None, ImportCall("load_can_log", "x.blf", blf_limits=blf), request)
    fresh = thread.refreshed_limits()
    assert isinstance(fresh, BlfDecodeLimits) and fresh.needed_bytes == 1200 * MIB
    assert fresh.max_memory_bytes > blf.max_memory_bytes and fresh.timeout_seconds == 77.0
    assert thread.limits is base
    plain = _Supervisor(None, ImportCall("load_csv", "x.csv"), request)
    assert plain.refreshed_limits().max_memory_bytes == 1100 * MIB
    assert plain.limits.max_memory_bytes == 1100 * MIB and plain.limits.timeout_seconds == 77.0
    # A budget that did not grow is not used, so it must not explain the refusal.
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: 4000 * MIB)
    plain.refreshed_limits()
    assert plain.limits.max_memory_bytes == 1100 * MIB
