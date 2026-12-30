"""The frames of a CAN log scan serve the decode that follows, and only that one.

The first half drives the cache in this process, the second half real reader
processes that record every read of a log.
"""
from __future__ import annotations

from functools import partial
import os
from pathlib import Path
import sys
import time

import numpy as np
import pytest

pytest.importorskip("can")
pytest.importorskip("cantools")

from mf4_analyzer.io import (  # noqa: E402
    can_columns, can_scan_cache, import_limits, import_process as process, resident_reader,
)
from mf4_analyzer.io.can_scan_cache import CanScanCache  # noqa: E402
from mf4_analyzer.io.import_limits import (  # noqa: E402
    ImportLimits, ImportResourceError, budget_context,
)
from mf4_analyzer.io.import_process import (  # noqa: E402
    ImportProcessError, run_import, source_snapshot,
)
from mf4_analyzer.io.loader import CAN_LOG_CHANGED_MESSAGE, DataLoader  # noqa: E402
from mf4_analyzer.io.resident_reader import ENOUGH_MEMORY_BYTES, ResidentReader  # noqa: E402
from tests._helpers.blf_factory import (  # noqa: E402
    write_raw_blf, write_sample_blf, write_two_message_dbc,
)

MIB = 1 << 20
LIMITS = ImportLimits(max_memory_bytes=1024 * MIB, max_output_bytes=256 * MIB)


def _write_asc(path, n=15, first=0x40):
    lines = ["date Sat Aug 10 09:49:55.123 am 2026", "base hex  timestamps absolute",
             "internal events logged"]
    for i in range(n):
        lines.append(f"   {i * .1:.6f} 1  123             Rx   d 8 "
                     f"{first + i:02X} 0C 19 00 00 00 00 00")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _log(tmp_path, kind="blf", name="log", **options):
    path = tmp_path / f"{name}.{kind}"
    if kind == "blf":
        return write_sample_blf(path, n=15, **options)
    return _write_asc(path, **options)


@pytest.fixture
def dbc(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "user-cache"))
    return str(write_two_message_dbc(tmp_path / "bus.dbc"))


def _same(left, right):
    assert list(left[1]) == list(right[1]) and dict(left[2]) == dict(right[2])
    assert list(left[0].columns) == list(right[0].columns)
    for channel in left[0].columns:
        a, b = np.asarray(left[0][channel]), np.asarray(right[0][channel])
        assert a.dtype == b.dtype and a.tobytes() == b.tobytes(), channel


# ---- the cache itself --------------------------------------------------------------

class _Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return _Clock()


@pytest.fixture
def available(monkeypatch):
    state = {"bytes": 8 << 30}
    monkeypatch.setattr(import_limits, "_available_memory_bytes", lambda: state["bytes"])
    return state


@pytest.fixture
def cache(clock, available):
    return CanScanCache(min_available_bytes=ENOUGH_MEMORY_BYTES, clock=clock)


@pytest.fixture
def reads(monkeypatch):
    seen = []
    read = DataLoader.read_can_log_columns

    def counted(fp, *args, **kwargs):
        seen.append(Path(fp).name)
        return read(fp, *args, **kwargs)

    monkeypatch.setattr(DataLoader, "read_can_log_columns", staticmethod(counted))
    return seen


def _scan(cache, path, **options):
    with cache.request("scan_can_log", path, source_snapshot(path)), budget_context(LIMITS):
        return DataLoader.scan_can_log(str(path), **options)


def _load(cache, path, dbc, limits=LIMITS, **options):
    with cache.request("load_can_log", path, source_snapshot(path)), \
            budget_context(limits) as budget:
        return DataLoader.load_can_log(str(path), [dbc] if dbc else None, **options), budget


@pytest.mark.parametrize("kind", ["blf", "asc"])
@pytest.mark.parametrize("raw", [False, True])
def test_decode_takes_the_scanned_frames_once(tmp_path, cache, reads, dbc, kind, raw):
    path = _log(tmp_path, kind)
    dbc = None if raw else dbc
    plain = DataLoader.load_can_log(str(path), [dbc] if dbc else None)
    reads.clear()
    summary = _scan(cache, path)
    assert cache.held_bytes == can_columns.column_bytes(
        summary.total_frames, summary.payload_bytes)
    reused, _ = _load(cache, path, dbc, fingerprint=summary.fingerprint)
    assert reads == [path.name]
    _same(reused, plain)
    assert cache.held_bytes == 0
    _load(cache, path, dbc)
    assert reads == [path.name] * 2


@pytest.mark.parametrize("kind", ["blf", "asc"])
def test_reused_frames_charge_what_a_read_charges(tmp_path, monkeypatch, cache, reads, dbc, kind):
    """The same budget admits, and one byte less refuses, with and without a read."""
    if kind == "blf":
        # Several batches, so that the read charges its assembly transient too.
        path = write_raw_blf(tmp_path / "log.blf", frames=[
            (0x123, bytes([i & 0x7F, 1, 2, 0, 0, 0, 0, 0]), i * .001) for i in range(9000)])
        monkeypatch.setattr(can_columns, "read_blf_columns",
                            partial(can_columns.read_blf_columns, batch_bytes=1))
    else:
        path = _log(tmp_path, kind)
    _, reread = _load(cache, path, dbc)
    summary = _scan(cache, path)
    held = cache.held_bytes
    _, reused = _load(cache, path, dbc)
    assert reads == [path.name] * 2
    assert reused.used_bytes == reread.used_bytes
    if kind == "blf":
        frames = sum(amount for label, amount, _unit in reused._components
                     if label.startswith("CAN retained frames"))
        assert frames > held == can_columns.column_bytes(summary.total_frames,
                                                         summary.payload_bytes)
    for scanned in (False, True):
        for short, fits in ((0, True), (1, False)):
            limits = ImportLimits(max_memory_bytes=reread.used_bytes - short,
                                  max_output_bytes=1)
            if scanned:
                _scan(cache, path)
            if fits:
                _load(cache, path, dbc, limits)
            else:
                with pytest.raises(ImportResourceError):
                    _load(cache, path, dbc, limits)
    # Too little for the frames alone: refused under the reader's own label.
    _scan(cache, path)
    with pytest.raises(ImportResourceError) as refused:
        _load(cache, path, dbc, ImportLimits(max_memory_bytes=16, max_output_bytes=1))
    assert refused.value.label == "CAN retained frames"
    assert cache.held_bytes == 0


@pytest.mark.parametrize("reason", [
    "other file", "changed file", "other method", "probe of another file", "another scan",
    "expired", "failed", "cancelled",
])
def test_frames_are_dropped(tmp_path, cache, clock, reads, dbc, reason):
    path, other = _log(tmp_path), _log(tmp_path, name="other", t_start=9.0)
    _scan(cache, path)
    assert cache.held_bytes
    if reason == "other file":
        _scan(cache, other)
        assert cache.held_bytes, "the newer scan is kept instead"
    elif reason == "changed file":
        os.utime(path, ns=(1, 1))
    elif reason == "expired":
        clock.now += can_scan_cache.KEEP_SECONDS - 1
        assert not cache.expire() and cache.held_bytes
        clock.now += 1
        assert cache.expire() and not cache.held_bytes
        assert not cache.expire(), "nothing was left to give back"
    elif reason in ("failed", "cancelled"):
        error = ValueError if reason == "failed" else KeyboardInterrupt
        with pytest.raises(error):
            with cache.request("probe_can_summary", path, source_snapshot(path)):
                raise error()
        assert not cache.held_bytes
    else:
        method, target = {"other method": ("load_blf", path),
                          "probe of another file": ("probe_can_summary", other),
                          "another scan": ("scan_can_log", path)}[reason]
        with cache.request(method, target, source_snapshot(target)):
            assert not cache.held_bytes, "freed before the request needs memory"
    reads.clear()
    reused, _ = _load(cache, path, dbc)
    assert reads == [path.name]
    _same(reused, DataLoader.load_can_log(str(path), [dbc]))


@pytest.mark.parametrize("method", ["probe_can_summary", "read_dbc_digests"])
def test_dbc_choice_requests_keep_the_frames(tmp_path, cache, clock, reads, dbc, method):
    path = _log(tmp_path)
    _scan(cache, path)
    held, clock.now = cache.held_bytes, can_scan_cache.KEEP_SECONDS - 1
    with cache.request(method, path, source_snapshot(path)):
        pass
    assert cache.held_bytes == held
    clock.now += 1
    assert cache.expire(), "a DBC check does not extend the time"


def test_frames_expire_when_the_decode_itself_comes_too_late(tmp_path, cache, clock, reads, dbc):
    path = _log(tmp_path)
    _scan(cache, path)
    clock.now = can_scan_cache.KEEP_SECONDS
    _load(cache, path, dbc)
    assert reads == [path.name] * 2


@pytest.mark.parametrize("bytes_available,kept", [
    (ENOUGH_MEMORY_BYTES, True), (ENOUGH_MEMORY_BYTES - 1, False), (None, False)])
def test_frames_are_kept_only_with_enough_memory(tmp_path, cache, available, reads, dbc,
                                                 bytes_available, kept):
    path = _log(tmp_path)
    available["bytes"] = bytes_available
    _scan(cache, path)
    assert bool(cache.held_bytes) is kept
    available["bytes"] = 8 << 30
    _scan(cache, path)
    available["bytes"] = bytes_available
    with cache.request("probe_can_summary", path, source_snapshot(path)):
        pass
    assert bool(cache.held_bytes) is kept, "memory is judged again after each request"


def test_large_logs_are_not_kept(tmp_path, monkeypatch, cache):
    path = _log(tmp_path)
    _scan(cache, path)
    monkeypatch.setattr(can_scan_cache, "MAX_KEPT_BYTES", cache.held_bytes)
    _scan(cache, path)
    assert cache.held_bytes
    monkeypatch.setattr(can_scan_cache, "MAX_KEPT_BYTES", cache.held_bytes - 1)
    _scan(cache, path)
    assert not cache.held_bytes


def test_statistics_only_scan_keeps_nothing(tmp_path, cache):
    _scan(cache, _log(tmp_path, "asc"), stats_only=True)
    assert cache.held_bytes == 0


@pytest.mark.parametrize("cancel", [False, True])
def test_asc_cancelled_or_failed_scan_never_leaves_a_cache(tmp_path, cache, cancel):
    from mf4_analyzer.io.asc_can_format import AscFormatError, AscParseCancelled

    path = _log(tmp_path, "asc")
    _scan(cache, path)
    assert cache.held_bytes
    if cancel:
        polls = 0

        def interrupted():
            nonlocal polls
            polls += 1
            return polls >= 10

        with pytest.raises(AscParseCancelled):
            _scan(cache, path, cancel_check=interrupted)
        assert polls >= 10
    else:
        with path.open("a", encoding="ascii") as stream:
            stream.write("2.000000 CANFD 1 123 Rx 1 0 d 8 8 FF\n")
        with pytest.raises(AscFormatError):
            _scan(cache, path)
    assert cache.held_bytes == 0


def test_other_entry_points_neither_keep_nor_take(tmp_path, cache, reads, dbc):
    """Without a resident request, or inside another one, every call reads the file."""
    path = _log(tmp_path)
    DataLoader.scan_can_log(str(path))
    DataLoader.load_can_log(str(path), [dbc])
    with cache.request("probe_blf_dbc", path, source_snapshot(path)):
        DataLoader.probe_blf_dbc(str(path), [dbc])
    assert cache.held_bytes == 0 and len(reads) == 3
    _scan(cache, path)
    DataLoader.load_can_log(str(path), [dbc])
    assert cache.held_bytes and len(reads) == 5


@pytest.mark.parametrize("kind", ["blf", "asc"])
def test_file_changed_since_the_scan_is_refused(tmp_path, monkeypatch, cache, dbc, kind):
    from mf4_analyzer.io import can_binding

    path = _log(tmp_path, kind)
    summary = _scan(cache, path)
    resolve = can_binding.resolve_can_binding

    def change(*args, **kwargs):
        os.utime(path, ns=(1, 1))
        return resolve(*args, **kwargs)

    # After the frames were taken: the check behind the skipped read.
    with monkeypatch.context() as patch:
        patch.setattr(can_binding, "resolve_can_binding", change)
        with pytest.raises(ValueError, match=CAN_LOG_CHANGED_MESSAGE):
            _load(cache, path, dbc, fingerprint=summary.fingerprint)
    # And before: the file is not the one that was scanned.
    with pytest.raises(ValueError, match=CAN_LOG_CHANGED_MESSAGE):
        _load(cache, path, dbc, fingerprint=summary.fingerprint)


@pytest.mark.parametrize("raw", [False, True])
def test_progress_covers_the_whole_range_without_a_read(tmp_path, cache, dbc, raw):
    path = _log(tmp_path)
    _scan(cache, path)
    seen = []
    _load(cache, path, None if raw else dbc,
          progress_callback=lambda current, total: seen.append(current / total))
    assert seen == sorted(seen) and seen[-1] == 1.0
    assert seen[0] < .4, "the share of the skipped read belongs to the decode"


# ---- real reader processes ------------------------------------------------------------

# A real reader that records each read of a log, each cache and each expiry.
_RECORDER = '''
import os, sys
from pathlib import Path
from mf4_analyzer.io import asc_can_format, can_columns, can_scan_cache, import_limits
from mf4_analyzer.io import import_worker as worker
folder = Path(os.environ["TEST_RECORDS"])
def note(name, text):
    with (folder / name).open("a") as stream:
        stream.write(text + "\\n")
def counted(read):
    def reading(path, *args, **kwargs):
        note("reads", Path(path).name)
        return read(path, *args, **kwargs)
    return reading
can_columns.read_blf_columns = counted(can_columns.read_blf_columns)
asc_can_format.read_asc_outcome = counted(asc_can_format.read_asc_outcome)
def available():
    value = os.environ.get("TEST_AVAILABLE", str(8 << 30))
    return None if value == "unknown" else int(value)
import_limits._available_memory_bytes = available
can_scan_cache.KEEP_SECONDS = float(os.environ.get("TEST_KEEP_SECONDS", "120"))
can_scan_cache.MAX_KEPT_BYTES = int(os.environ.get("TEST_MAX_KEPT", str(1 << 29)))
Cache = can_scan_cache.CanScanCache
create, expire = Cache.__init__, Cache.expire
def creating(self, **options):
    note("caches", str(os.getpid()))
    create(self, **options)
def expiring(self):
    dropped = expire(self)
    if dropped:
        note("expired", "yes")
    return dropped
Cache.__init__, Cache.expire = creating, expiring
publish = worker._publish
def publishing(path, value):
    if path.name == "outcome.json" and "TEST_HELD" in os.environ:
        value["reader_held_bytes"] = eval(os.environ["TEST_HELD"])
    publish(path, value)
worker._publish = publishing
worker.exit_after_publish(worker.main(sys.argv[1]))
'''


class _Records:
    def __init__(self, folder):
        self.folder = folder

    def __getattr__(self, name):
        path = self.folder / name
        return path.read_text().split("\n")[:-1] if path.exists() else []


@pytest.fixture
def records(tmp_path, monkeypatch):
    folder = tmp_path / "records"
    folder.mkdir()
    monkeypatch.setenv("TEST_RECORDS", str(folder))
    monkeypatch.setattr(process, "_worker_command",
                        lambda request: [sys.executable, "-c", _RECORDER, str(request)])
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: 8 << 30)
    monkeypatch.setattr(resident_reader, "_sweep_abandoned_once", lambda: None)
    return _Records(folder)


@pytest.fixture
def launches(monkeypatch):
    seen = []
    launch = process._launch_worker

    def observe(request_path, diagnostics):
        proc = launch(request_path, diagnostics)
        seen.append((Path(request_path).name, proc))
        return proc

    monkeypatch.setattr(process, "_launch_worker", observe)
    return seen


@pytest.fixture
def reader(records, launches):
    """Not started, so that a test can prepare the child's environment first."""
    reader = ResidentReader(claim_wait_seconds=60)
    yield reader
    reader.close()
    if reader._thread is not None:
        reader._thread.join(timeout=20)
    assert not reader.running and not reader.alive


def _until(condition, seconds=30):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(.005)


def _ask(reader, method, path, **kwargs):
    return run_import(method, path, kwargs=kwargs, limits=LIMITS, prewarm=reader)


def _decode(reader, path, dbc, **kwargs):
    return _ask(reader, "load_can_log", path, dbc_paths=[dbc], **kwargs)


def _large_growth(monkeypatch):
    checks = []

    def working_set(proc, job):
        checks.append(proc.pid)
        return 1 << 40

    monkeypatch.setattr(resident_reader, "_working_set", working_set)
    return checks


@pytest.mark.parametrize("kind", ["blf", "asc"])
def test_scan_and_decode_read_the_file_once(tmp_path, monkeypatch, records, launches, reader,
                                            dbc, kind):
    """Growth is not judged while the frames wait, and is judged after the decode."""
    path = _log(tmp_path, kind)
    checks = _large_growth(monkeypatch)
    reader.start()
    scan = _ask(reader, "scan_can_log", path, probe_dbc_sets=[[dbc]])
    assert not reader._process.settling and reader.accepts("load_can_log")
    summary = scan["summary"]
    # What the DBC dialog may ask in between; both answers leave the frames alone.
    _ask(reader, "probe_can_summary", path, summary=summary, dbc_paths=[dbc])
    _ask(reader, "read_dbc_digests", path, dbc_paths=[dbc])
    assert not checks and reader._process.claimed == 3
    decoded = _decode(reader, path, dbc, fingerprint=summary.fingerprint)
    assert records.reads == [path.name]
    assert [name for name, _proc in launches] == ["warmup.json"]
    _until(lambda: launches[0][1].poll() is not None)
    assert checks and reader.replaced_because == "memory_growth"
    _same(decoded, DataLoader.load_can_log(str(path), [dbc]))


@pytest.mark.parametrize("reason,environment", [
    ("other file", {}), ("other format", {}), ("changed", {}),
    ("expired", {"TEST_KEEP_SECONDS": "0"}), ("too large", {"TEST_MAX_KEPT": "1"}),
    ("low memory", {"TEST_AVAILABLE": str(ENOUGH_MEMORY_BYTES - 1)}),
    ("unknown memory", {"TEST_AVAILABLE": "unknown"}),
])
def test_dropped_frames_are_read_again(tmp_path, monkeypatch, records, launches, reader, dbc,
                                       reason, environment):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    path = _log(tmp_path)
    reader.start()
    _ask(reader, "scan_can_log", path)
    if reason == "other file":
        _ask(reader, "read_dbc_digests", _log(tmp_path, name="other"), dbc_paths=[dbc])
    elif reason == "other format":
        table = tmp_path / "table.csv"
        table.write_text("Time,signal\n0,1\n0.1,2\n")
        _ask(reader, "load_csv", table)
    elif reason == "changed":
        write_sample_blf(path, n=9, t_start=4.0)
    decoded = _decode(reader, path, dbc)
    assert records.reads == [path.name] * 2
    assert [name for name, _proc in launches] == ["warmup.json"]
    _same(decoded, DataLoader.load_can_log(str(path), [dbc]))


def test_changed_file_is_refused_after_a_scan(tmp_path, records, reader, dbc):
    path = _log(tmp_path)
    reader.start()
    summary = _ask(reader, "scan_can_log", path)
    write_sample_blf(path, n=9, t_start=4.0)
    with pytest.raises(ImportProcessError) as refused:
        _decode(reader, path, dbc, fingerprint=summary.fingerprint)
    assert refused.value.code == "data_error"
    assert CAN_LOG_CHANGED_MESSAGE in str(refused.value)
    assert records.reads == [path.name]


@pytest.mark.parametrize("ending", ["failed", "cancelled"])
def test_decode_after_a_failed_one_reads_again(tmp_path, records, launches, reader, dbc, ending):
    path = _log(tmp_path)
    reader.start()
    _ask(reader, "scan_can_log", path)
    first = launches[0][1]
    if ending == "failed":
        with pytest.raises(ImportProcessError):
            _decode(reader, path, str(tmp_path / "missing.dbc"))
    else:
        # Cancelled as soon as the process belongs to the decode.
        with pytest.raises(ImportProcessError) as cancelled:
            run_import("load_can_log", path, kwargs={"dbc_paths": [dbc]}, limits=LIMITS,
                       prewarm=reader, cancel_check=lambda: reader._process.claimed == 2)
        assert cancelled.value.code == "cancelled"
    decoded = _decode(reader, path, dbc)
    assert first.poll() is not None
    assert records.reads == [path.name] * 2
    _same(decoded, DataLoader.load_can_log(str(path), [dbc]))


def test_idle_reader_gives_expired_frames_back(tmp_path, monkeypatch, records, reader):
    monkeypatch.setenv("TEST_KEEP_SECONDS", ".05")
    reader.start()
    _ask(reader, "scan_can_log", _log(tmp_path))
    _until(lambda: records.expired)
    assert reader._process.claimed == 1, "no request was needed for it"


def test_growth_is_checked_once_the_frames_have_expired(tmp_path, monkeypatch, records, launches,
                                                        reader):
    monkeypatch.setattr(resident_reader, "_HELD_CHECK_SECONDS", .05)
    monkeypatch.setattr(resident_reader, "_IDLE_CHECK_SECONDS", .01)
    _large_growth(monkeypatch)
    reader.start()
    _ask(reader, "scan_can_log", _log(tmp_path))
    _until(lambda: launches[0][1].poll() is not None)
    assert reader.replaced_because == "memory_growth"


def test_low_memory_still_retires_a_reader_that_keeps_frames(tmp_path, monkeypatch, records,
                                                             launches, reader, dbc):
    path = _log(tmp_path)
    monkeypatch.setattr(resident_reader, "LOW_MEMORY_LINGER_SECONDS", .05)
    monkeypatch.setattr(resident_reader, "_IDLE_CHECK_SECONDS", .01)
    reader.start()
    _ask(reader, "scan_can_log", path)
    assert reader._process.held_until is not None
    monkeypatch.setattr(process, "_available_memory_bytes", lambda: 922 * MIB)
    reader._thread.join(timeout=20)
    assert not reader.alive and reader.replaced_because == "low_memory"
    decoded = _decode(reader, path, dbc)
    assert records.reads == [path.name] * 2
    assert [name for name, _proc in launches] == ["warmup.json", "request.json"]
    _same(decoded, DataLoader.load_can_log(str(path), [dbc]))


@pytest.mark.parametrize("value", ["'1'", "True", "-1", "1.5", "None", "[1]"])
def test_nonsense_about_held_frames_is_ignored(tmp_path, monkeypatch, records, launches, reader,
                                               value):
    monkeypatch.setenv("TEST_HELD", value)
    _large_growth(monkeypatch)
    reader.start()
    _ask(reader, "scan_can_log", _log(tmp_path))
    _until(lambda: launches[0][1].poll() is not None)
    assert reader.replaced_because == "memory_growth"


def test_processes_for_one_request_never_keep_frames(tmp_path, records, launches, dbc):
    path = _log(tmp_path)
    _ask(None, "scan_can_log", path)
    _decode(None, path, dbc)
    assert records.reads == [path.name] * 2 and not records.caches
    assert [name for name, _proc in launches] == ["request.json"] * 2
