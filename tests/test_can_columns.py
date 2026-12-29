"""Columnar BLF reader matches python-can bit for bit (spec 2026-12-10 A3 / A5).

python-can's ``BLFReader`` is the oracle: same frames, same order, same
timestamps, channels, ids, extended flags, lengths and payload bytes, with
error and remote frames dropped exactly as the removed python-can
path (``_read_blf_frames``) did.
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("can")

from tests._helpers import blf_factory as bf  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
X13 = ROOT / "testdoc" / "X13"


def _oracle(path):
    from can.io import BLFReader

    rows = []
    reader = BLFReader(str(path))
    try:
        for msg in reader:
            if msg.is_error_frame or msg.is_remote_frame:
                continue
            rows.append((float(msg.timestamp), int(msg.channel), int(msg.arbitration_id),
                         bool(msg.is_extended_id), bytes(msg.data)))
    except struct.error:
        # python-can raises on a top-level object cut off by the end of the
        # file; the frames it yielded before that are the reference.
        pass
    finally:
        reader.stop()
    return rows


def _rows(columns):
    payload = columns.payload.tobytes()
    off = columns.offsets.tolist()
    return [
        (t, ch, i, e, payload[off[k]:off[k + 1]])
        for k, (t, ch, i, e) in enumerate(zip(
            columns.times.tolist(), columns.channels.tolist(),
            columns.ids.tolist(), columns.extended.tolist()))
    ]


def _assert_matches_python_can(path):
    from mf4_analyzer.io.can_columns import read_blf_columns

    columns = read_blf_columns(path)
    expected = _oracle(path)
    got = _rows(columns)
    assert len(got) == len(expected)
    # Bit-exact timestamps: compare the float64 bit patterns, not values.
    assert np.array_equal(
        np.asarray([r[0] for r in got], np.float64).view(np.uint64),
        np.asarray([r[0] for r in expected], np.float64).view(np.uint64),
    )
    assert [r[1:] for r in got] == [r[1:] for r in expected]
    assert columns.times.dtype == np.float64
    assert columns.channels.dtype == np.int16
    assert columns.ids.dtype == np.uint32
    assert columns.extended.dtype == np.bool_
    assert columns.lengths.dtype == np.uint16
    assert columns.payload.dtype == np.uint8
    assert columns.offsets.dtype == np.int64
    assert columns.offsets.size == len(columns) + 1
    assert np.array_equal(np.diff(columns.offsets), columns.lengths)
    return columns


def _mixed_objects(count=40, *, header_version=1, ten_micros=False, base=1_000):
    objects = []
    for k in range(count):
        ts = base + 137 * k
        kw = {"timestamp": ts, "header_version": header_version, "ten_micros": ten_micros}
        kind = k % 4
        if kind == 0:
            objects.append(bf.can_message_obj(0x123, bytes([k % 256, 1, 2, 3, 4, 5, 6, 7]),
                                              channel=1, **kw))
        elif kind == 1:
            objects.append(bf.can_message_obj(0x18FEF100, bytes([k % 256, 9]), channel=2,
                                              extended=True, message2=True, **kw))
        elif kind == 2:
            objects.append(bf.can_fd_obj(0x200, bytes(range(k % 7, k % 7 + 12)),
                                         channel=3, **kw))
        else:
            objects.append(bf.can_fd64_obj(0x300, bytes(range(64))[: 8 + (k % 5) * 8],
                                           channel=4, **kw))
    return objects


@pytest.mark.parametrize("header_version", [1, 2])
@pytest.mark.parametrize("ten_micros", [True, False])
def test_every_can_object_type_and_header_and_tick(tmp_path, header_version, ten_micros):
    path = bf.write_blf_objects(
        tmp_path / "mixed.blf",
        _mixed_objects(header_version=header_version, ten_micros=ten_micros))
    columns = _assert_matches_python_can(path)
    assert len(columns) == 40
    assert sorted(set(columns.channels.tolist())) == [0, 1, 2, 3]
    assert columns.warnings == ()


def test_python_can_writer_output(tmp_path):
    path = bf.write_sample_blf(tmp_path / "writer.blf", n=15)
    _assert_matches_python_can(path)


def test_uncompressed_containers(tmp_path):
    path = bf.write_blf_objects(tmp_path / "plain.blf", _mixed_objects(), compression=0)
    _assert_matches_python_can(path)


@pytest.mark.parametrize("container_size", [7, 64, 333])
def test_objects_spanning_containers(tmp_path, container_size):
    path = bf.write_blf_objects(tmp_path / "split.blf", _mixed_objects(120),
                                container_size=container_size)
    columns = _assert_matches_python_can(path)
    assert len(columns) == 120


def test_payload_containing_object_signature(tmp_path):
    """``LOBJ`` bytes inside data must not be mistaken for the next object."""
    objects = []
    for k in range(30):
        data = b"LOBJ" + bytes([k]) + b"LOBJ"[: k % 4]
        objects.append(bf.can_message_obj(0x7, data[:8], timestamp=10 * k))
        objects.append(bf.can_fd_obj(0x8, (b"xxLOBJ" * 3)[: 12 + k % 4], timestamp=10 * k + 5))
    path = bf.write_blf_objects(tmp_path / "sig.blf", objects, container_size=97)
    assert len(_assert_matches_python_can(path)) == 60


def test_objects_without_padding(tmp_path):
    path = bf.write_blf_objects(tmp_path / "nopad.blf", _mixed_objects(), pad_objects=False)
    _assert_matches_python_can(path)


def test_fd64_short_payload_is_zero_padded_and_reported(tmp_path):
    objects = [
        bf.can_fd64_obj(0x300, bytes(range(1, 65)), valid_bytes=64, stored_bytes=20, timestamp=1),
        bf.can_fd64_obj(0x300, bytes(range(1, 9)), timestamp=2),
    ]
    path = bf.write_blf_objects(tmp_path / "fd64.blf", objects)
    columns = _assert_matches_python_can(path)
    assert columns.lengths.tolist() == [64, 8]
    assert columns.payload[20:64].tolist() == [0] * 44
    assert any("补零" in text for text in columns.warnings)


def test_remote_and_error_frames_are_dropped(tmp_path):
    objects = [
        bf.can_message_obj(0x1, b"\x01", timestamp=1),
        bf.can_message_obj(0x2, b"", remote=True, timestamp=2),
        bf.can_fd_obj(0x3, b"\x03" * 12, remote=True, timestamp=3),
        bf.can_fd64_obj(0x4, b"\x04" * 8, remote=True, timestamp=4),
        bf.can_error_ext_obj(0x5, timestamp=5),
        bf.can_message_obj(0x6, b"\x06", timestamp=6),
    ]
    path = bf.write_blf_objects(tmp_path / "drop.blf", objects)
    columns = _assert_matches_python_can(path)
    assert columns.ids.tolist() == [0x1, 0x6]


def test_other_object_types_are_skipped_and_counted(tmp_path):
    objects = [
        bf.can_message_obj(0x1, b"\x01", timestamp=1),
        bf.other_obj(bf.BLF_GLOBAL_MARKER, b"\0" * 40, timestamp=2),
        bf.other_obj(bf.BLF_LIN_MESSAGE, b"\0" * 20, timestamp=3),
        bf.other_obj(bf.BLF_LIN_MESSAGE, b"\0" * 20, timestamp=4),
        bf.can_message_obj(0x2, b"\x02", timestamp=5),
    ]
    path = bf.write_blf_objects(tmp_path / "other.blf", objects)
    columns = _assert_matches_python_can(path)
    text = "\n".join(columns.warnings)
    assert "11" in text and "2" in text
    assert "96" in text


def test_classic_dlc_above_eight_keeps_eight_bytes(tmp_path):
    objects = [bf.can_message_obj(0x10, bytes(range(8)), dlc=15, timestamp=1)]
    path = bf.write_blf_objects(tmp_path / "dlc.blf", objects)
    assert _assert_matches_python_can(path).lengths.tolist() == [8]


def test_fd_valid_bytes_above_sixty_four_keeps_sixty_four(tmp_path):
    objects = [bf.can_fd_obj(0x10, bytes(range(64)), valid_bytes=200, timestamp=1)]
    path = bf.write_blf_objects(tmp_path / "fdlen.blf", objects)
    assert _assert_matches_python_can(path).lengths.tolist() == [64]


def test_truncated_file_tail_keeps_complete_frames(tmp_path):
    full = bf.write_blf_objects(tmp_path / "full.blf", _mixed_objects(200), container_size=500)
    cut = tmp_path / "cut.blf"
    cut.write_bytes(full.read_bytes()[:-150])
    columns = _assert_matches_python_can(cut)
    assert 0 < len(columns) < 200


def test_header_version_unknown_is_skipped_and_reported(tmp_path):
    good = bf.can_message_obj(0x1, b"\x01", timestamp=1)
    odd = bytearray(bf.can_message_obj(0x2, b"\x02", timestamp=2))
    odd[6:8] = struct.pack("<H", 3)
    path = bf.write_blf_objects(tmp_path / "hv.blf", [good, bytes(odd), good])
    columns = _assert_matches_python_can(path)
    assert columns.ids.tolist() == [0x1, 0x1]
    assert columns.warnings


def test_timestamps_beyond_double_precision_match(tmp_path):
    big = (1 << 60) + 12345
    objects = [bf.can_message_obj(0x1, b"\x01", timestamp=big + k) for k in range(5)]
    objects.append(bf.can_message_obj(0x1, b"\x01", timestamp=big, ten_micros=True))
    path = bf.write_blf_objects(tmp_path / "bigts.blf", objects)
    _assert_matches_python_can(path)


def test_unknown_compression_is_an_explicit_error(tmp_path):
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    path = bf.write_blf_objects(tmp_path / "zip.blf", _mixed_objects(4), compression=7)
    with pytest.raises(BlfFormatError, match="压缩"):
        read_blf_columns(path)


def test_bad_signature_is_an_explicit_error(tmp_path):
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    path = bf.write_blf_objects(tmp_path / "bad.blf", _mixed_objects(4))
    raw = bytearray(path.read_bytes())
    raw[144:148] = b"XXXX"
    path.write_bytes(bytes(raw))
    with pytest.raises(BlfFormatError):
        read_blf_columns(path)
    not_blf = tmp_path / "not.blf"
    not_blf.write_bytes(b"hello world" * 20)
    with pytest.raises(BlfFormatError):
        read_blf_columns(not_blf)


def test_undersized_object_is_an_explicit_error(tmp_path):
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    obj = bytearray(bf.can_message_obj(0x1, b"\x01", timestamp=1))
    obj[8:12] = struct.pack("<L", 8)
    path = bf.write_blf_objects(tmp_path / "small.blf", [bytes(obj)])
    with pytest.raises(BlfFormatError):
        read_blf_columns(path)


def test_corrupt_object_size_is_an_explicit_error_not_an_unbounded_tail(tmp_path, monkeypatch):
    """F7: a size field of ~2 GiB used to turn the rest of the file into the tail.

    The reader then kept every later byte in memory, unbudgeted, and walked
    the growing tail again on each batch (O(n^2)). It must stop at the
    corrupt object instead.
    """
    from mf4_analyzer.io import can_columns
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    objects = _mixed_objects(3000)
    bad = bytearray(objects[50])
    bad[8:12] = struct.pack("<L", 0x7FFFFFF0)
    objects[50] = bytes(bad)
    path = bf.write_blf_objects(tmp_path / "huge.blf", objects, container_size=2048)
    walked = []
    real_walk = can_columns._walk

    def counting_walk(buf, views, n, *args):
        walked.append(n)
        return real_walk(buf, views, n, *args)

    monkeypatch.setattr(can_columns, "_walk", counting_walk)
    with pytest.raises(BlfFormatError, match="尺寸"):
        read_blf_columns(path, batch_bytes=4096)
    # Stopped on the batch that holds the corrupt object (offset ~4 KiB of a
    # ~240 KiB stream): no later batch re-walked a retained tail.
    assert len(walked) <= 2
    assert sum(walked) < 4 * 4096


def test_large_non_can_object_across_containers_still_matches(tmp_path):
    """The size bound leaves real large objects alone (python-can skips them)."""
    objects = _mixed_objects(20)
    objects.insert(10, bf.other_obj(payload=bytes(300_000)))
    path = bf.write_blf_objects(tmp_path / "big-other.blf", objects)
    columns = _assert_matches_python_can(path)
    assert len(columns) == 20
    assert any("已跳过非 CAN 对象" in w for w in columns.warnings)


def test_progress_is_monotonic_and_completes_once(tmp_path):
    from mf4_analyzer.io.can_columns import read_blf_columns

    path = bf.write_blf_objects(tmp_path / "p.blf", _mixed_objects(400), container_size=300)
    seen = []
    read_blf_columns(path, progress_callback=lambda cur, total: seen.append((cur, total)))
    assert seen
    values = [cur for cur, _ in seen]
    assert values == sorted(values)
    total = seen[-1][1]
    assert values.count(total) == 1 and values[-1] == total


def test_cancel_stops_the_read(tmp_path):
    from mf4_analyzer.io.can_columns import CanReadCancelled, read_blf_columns

    path = bf.write_blf_objects(tmp_path / "c.blf", _mixed_objects(400), container_size=300)
    with pytest.raises(CanReadCancelled):
        read_blf_columns(path, cancel_check=lambda: True)


def test_compatibility_access_yields_legacy_tuples(tmp_path):
    from mf4_analyzer.io.can_columns import read_blf_columns

    path = bf.write_blf_objects(tmp_path / "compat.blf", _mixed_objects(40))
    columns = read_blf_columns(path)
    # The (timestamp, arbitration_id, payload) shape the per-frame reference
    # functions (_probe_blf_dbc_frames, _decode_blf_with_dbc) consume.
    legacy = [(t, aid, data) for t, _ch, aid, _ext, data in _oracle(path)]
    assert len(columns) == len(legacy)
    assert [columns[k] for k in range(len(columns))] == legacy
    assert list(columns) == legacy
    assert columns[-1] == legacy[-1]


def test_budget_is_charged_with_real_column_bytes(tmp_path):
    from mf4_analyzer.io.can_columns import read_blf_columns
    from mf4_analyzer.io.import_limits import budget_context

    path = bf.write_blf_objects(tmp_path / "b.blf", _mixed_objects(400), container_size=300)
    with budget_context() as budget:
        columns = read_blf_columns(path)
    charged = sum(n for label, n, _unit in budget._components
                  if label.startswith("CAN retained frames"))
    assert charged >= columns.nbytes
    assert charged <= 2 * columns.nbytes + 64


def test_multi_batch_read_charges_the_columns_once(tmp_path):
    """Batches are charged as they arrive; assembling them must not charge them again.

    The budget only grows, so the old ``concatenate(parts)`` charge counted
    every column twice. What is really alive at the peak is the final
    columns plus the one batch chunk being copied into them.
    """
    from mf4_analyzer.io.can_columns import column_bytes, read_blf_columns
    from mf4_analyzer.io.import_limits import budget_context

    frames = 6000
    objects = [bf.can_message_obj(0x100 + k % 7, bytes([k % 256] * 8), timestamp=1_000 * k)
               for k in range(frames)]
    container_size = 8 * 1024
    batch_bytes = 16 * 1024
    path = bf.write_blf_objects(tmp_path / "many.blf", objects, container_size=container_size)
    with budget_context() as budget:
        # The ledger keeps one total per label, so count the batch charges here.
        batch_charges = []
        real_reserve = budget.reserve

        def counting_reserve(nbytes, *, label, **kwargs):
            if label == "CAN retained frames":
                batch_charges.append(nbytes)
            return real_reserve(nbytes, label=label, **kwargs)

        budget.reserve = counting_reserve
        columns = read_blf_columns(path, batch_bytes=batch_bytes)
    assert len(columns) == frames
    _assert_matches_python_can(path)
    charged = sum(n for label, n, _unit in budget._components
                  if label.startswith("CAN retained frames"))
    batches = len(batch_charges)
    assert batches > 4  # the read really was split
    # A batch holds at most batch_bytes plus one container of 48-byte objects.
    largest_batch = column_bytes((batch_bytes + container_size) // 48 + 1,
                                 8 * ((batch_bytes + container_size) // 48 + 1))
    assert columns.nbytes <= charged <= columns.nbytes + largest_batch


def test_large_log_fits_the_default_budget():
    """A 200 MiB X13 log: 8,743,589 frames, 342 MiB of columns (spec 1.3/1.4).

    The tuple accounting asked for 1,465,109,568 bytes and failed; the
    column accounting must leave room for the decode under the same cap.
    """
    from mf4_analyzer.io.can_columns import column_bytes

    frames = 8_743_589
    payload = 342 * (1 << 20) - frames * (8 + 2 + 4 + 1 + 2 + 8)
    assert column_bytes(frames, payload) < 400 * (1 << 20)
    assert column_bytes(frames, payload) * 2 < 1_465_109_504


@pytest.mark.parametrize("name", [
    "{4x-CAN X13_SRA 12-step_LoggingBlock}_L031.blf",
    "{4x-CAN X13_SRA 12-step_LoggingBlock}_L030.blf",
    "{4x-CAN X13_SRA GW_LoggingBlock}_L014.blf",
])
def test_real_x13_logs_match_python_can(name):
    path = X13 / name
    if not path.exists():
        pytest.skip(f"real sample not present: {path}")
    _assert_matches_python_can(path)


# ---------------------------------------------------------------------------
# Cross-format import plan 2026-12-11 T3b: inflation is capped by the
# container's declared size and read-ahead is bounded in bytes. Across the 50
# BLFs in testdoc (10,411 containers) the inflated size always equals the
# declared one, as python-can's and CANoe's writers produce.
# ---------------------------------------------------------------------------

def _declared_offset(index=0, raw=None):
    """Byte offset of container ``index``'s declared uncompressed size."""
    position = 144
    for _ in range(index):
        size = struct.unpack_from("<L", raw, position + 8)[0]
        position += size + size % 4
    return position + bf._OBJ_BASE.size + 8


def test_container_inflating_past_its_declared_size_is_corrupt(tmp_path):
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    path = bf.write_blf_objects(tmp_path / "bomb.blf", _mixed_objects(400), container_size=4096)
    raw = bytearray(path.read_bytes())
    struct.pack_into("<L", raw, _declared_offset(1, raw), 1024)
    path.write_bytes(bytes(raw))
    with pytest.raises(BlfFormatError, match="声明"):
        read_blf_columns(path)


def test_container_declaring_more_than_the_cap_is_refused_before_inflating(tmp_path, monkeypatch):
    from mf4_analyzer.io import can_columns
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    path = bf.write_blf_objects(tmp_path / "huge.blf", _mixed_objects(40))
    raw = bytearray(path.read_bytes())
    struct.pack_into("<L", raw, _declared_offset(0, raw), 0x7FFFFFF0)
    path.write_bytes(bytes(raw))
    inflated = []
    real_inflate = can_columns._inflate
    monkeypatch.setattr(can_columns, "_inflate",
                        lambda *args: inflated.append(1) or real_inflate(*args))
    with pytest.raises(BlfFormatError, match="声明"):
        read_blf_columns(path)
    assert inflated == []


def test_container_shorter_than_declared_still_matches_python_can(tmp_path):
    path = bf.write_blf_objects(tmp_path / "short.blf", _mixed_objects(300), container_size=4096)
    raw = bytearray(path.read_bytes())
    struct.pack_into("<L", raw, _declared_offset(0, raw), 8192)
    path.write_bytes(bytes(raw))
    _assert_matches_python_can(path)


def test_read_ahead_is_bounded_in_declared_bytes(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from mf4_analyzer.io import can_columns

    container = 1000
    path = bf.write_blf_objects(tmp_path / "many.blf", _mixed_objects(2000), container_size=container)
    state = {"out": 0, "max": 0}

    class CountingPool(ThreadPoolExecutor):
        def submit(self, fn, *args):
            future = super().submit(fn, *args)
            state["out"] += 1
            state["max"] = max(state["max"], state["out"])
            real_result = future.result

            def result(timeout=None):
                state["out"] -= 1
                return real_result(timeout)

            future.result = result
            return future

    monkeypatch.setattr(can_columns, "ThreadPoolExecutor", CountingPool)
    # Three containers' declared bytes; their compressed bodies count too, so
    # at most three are ever in flight (unbounded by bytes it was up to 256).
    monkeypatch.setattr(can_columns, "_INFLIGHT_BYTES", 3 * container)
    _assert_matches_python_can(path)
    assert 1 <= state["max"] <= 3
    monkeypatch.setattr(can_columns, "_INFLIGHT_BYTES", 1)  # one at a time still reads
    state["max"] = 0
    _assert_matches_python_can(path)
    assert state["max"] == 1


# ---------------------------------------------------------------------------
# Spec 2026-12-29 D4: batches are walked in order on the calling thread and
# their fields decoded on the pool. Batch size, thread count and timing must
# not show in the columns, the warnings or the error that is raised.
# ---------------------------------------------------------------------------

MIB = 1 << 20
_ALL_COLUMNS = ("times", "channels", "ids", "extended", "lengths", "payload", "offsets")


def _snapshot(columns):
    return ({name: (getattr(columns, name).dtype.str, getattr(columns, name).tobytes())
             for name in _ALL_COLUMNS},
            columns.warnings, columns.scan_complete)


def _reader_threads():
    import threading

    return [t.name for t in threading.enumerate() if t.name.startswith("blf-")]


def _bad_header(obj, version=3):
    odd = bytearray(obj)
    odd[6:8] = struct.pack("<H", version)
    return bytes(odd)


def _eventful_objects(rounds=30):
    """Every branch of the field decode, repeated so it lands in many batches."""
    objects = []
    for k in range(rounds):
        ts = 1_000 * k
        objects += _mixed_objects(5, base=ts, header_version=1 + k % 2, ten_micros=k % 3 == 0)
        objects += [
            _bad_header(bf.can_message_obj(0x2, b"\x02", timestamp=ts)),
            bf.can_fd64_obj(0x301, bytes(range(1, 65)), valid_bytes=64,
                            stored_bytes=20 + k % 9, timestamp=ts + 1),
            bf.other_obj(bf.BLF_LIN_MESSAGE, b"\0" * 20, timestamp=ts + 2),
            bf.other_obj(bf.BLF_GLOBAL_MARKER, bytes(40 + k), timestamp=ts + 3),
            bf.can_error_ext_obj(0x5, timestamp=ts + 4),
            bf.can_message_obj(0x6, b"", remote=True, timestamp=ts + 5),
            bf.can_message_obj(0x7, b"LOBJ" + bytes([k]), timestamp=ts + 6),
            # Ticks past 2**53 take the Decimal path.
            bf.can_message_obj(0x8, b"\x08", timestamp=(1 << 60) + 12345 * k,
                               ten_micros=k % 2 == 0),
        ]
    return objects


@pytest.mark.parametrize("cpus", [1, 2, 8])
@pytest.mark.parametrize("container_size", [97, 1000, 128 * 1024])
def test_batch_size_and_thread_count_never_show_in_the_result(
        tmp_path, monkeypatch, container_size, cpus):
    from mf4_analyzer.io import can_columns

    monkeypatch.setattr(can_columns.os, "cpu_count", lambda: cpus)
    path = bf.write_blf_objects(tmp_path / "e.blf", _eventful_objects(),
                                container_size=container_size)
    expected = _snapshot(_assert_matches_python_can(path))
    assert len(expected[1]) == 3  # skipped types, unknown headers, zero padding
    assert "30 帧 CAN FD" in expected[1][2] and expected[2] is False
    for batch_bytes in (1, 500, 4 * MIB, 16 * MIB):
        assert _snapshot(can_columns.read_blf_columns(path, batch_bytes=batch_bytes)) == expected
    assert _reader_threads() == []


def test_batches_larger_than_the_file_match_the_default_and_tiny_ones(tmp_path):
    """Enough bytes that 4 MiB and 16 MiB batches both split the stream."""
    from mf4_analyzer.io.can_columns import read_blf_columns

    objects = _eventful_objects(10)
    size = sum(len(obj) + len(obj) % 4 for obj in objects)
    path = bf.write_blf_objects(tmp_path / "large.blf", objects * (18 * MIB // size),
                                container_size=128 * 1024 - 40)
    expected = _snapshot(read_blf_columns(path, batch_bytes=16 * MIB))
    assert len(expected[0]["times"][1]) > 8 * 100_000
    for batch_bytes in (1, 4 * MIB):
        assert _snapshot(read_blf_columns(path, batch_bytes=batch_bytes)) == expected
    assert _snapshot(read_blf_columns(path)) == expected


def _short_object(obj, size):
    """``obj`` declaring (and holding) only ``size`` bytes: its struct runs past it."""
    short = bytearray(obj[:size])
    short[8:12] = struct.pack("<L", size)
    return bytes(short)


@pytest.mark.parametrize("make", [
    lambda: bf.can_message_obj(0x11, bytes(8), timestamp=5),
    lambda: bf.can_fd_obj(0x12, bytes(64), timestamp=5),
    lambda: bf.can_fd64_obj(0x13, bytes(64), timestamp=5),
    lambda: bf.can_fd_obj(0x14, bytes(64), timestamp=5, header_version=2),
])
@pytest.mark.parametrize("size", [32, 36, 44])
def test_fixed_struct_cut_off_at_a_batch_edge_waits_for_the_next_batch(tmp_path, make, size):
    from mf4_analyzer.io.can_columns import read_blf_columns

    lead = [bf.can_message_obj(0x1, bytes(8), timestamp=k) for k in range(3)]
    rest = [bf.can_message_obj(0x2, bytes(8), timestamp=10 + k) for k in range(9)]
    objects = [*lead, _short_object(make(), size), *rest]
    # Containers of the leading objects plus the short one: with one batch per
    # container the first batch ends exactly where the short object ends.
    edge = sum(len(obj) for obj in objects[:4])
    path = bf.write_blf_objects(tmp_path / "edge.blf", objects, container_size=edge)
    expected = _snapshot(_assert_matches_python_can(path))
    for batch_bytes in (1, edge + 1, 16 * MIB):
        assert _snapshot(read_blf_columns(path, batch_bytes=batch_bytes)) == expected


def test_stream_cut_at_every_byte_of_its_last_objects(tmp_path):
    """The end of the data moves through headers, fixed structs and payloads."""
    from mf4_analyzer.io.can_columns import read_blf_columns

    objects = [bf.can_message_obj(0x1, bytes(8), timestamp=1),
               bf.can_fd_obj(0x2, bytes(12), timestamp=2, header_version=2),
               _short_object(bf.can_fd_obj(0x3, bytes(64), timestamp=3), 36),
               _short_object(bf.can_fd64_obj(0x4, bytes(64), timestamp=4), 32)]
    stream = b"".join(objects)
    incomplete = 0
    for end in range(len(objects[0]), len(stream) + 1):
        path = bf.write_blf_objects(tmp_path / "cut.blf", [stream[:end]],
                                    container_size=50, pad_objects=False)
        expected = _snapshot(_assert_matches_python_can(path))
        incomplete += expected[2] is False
        assert _snapshot(read_blf_columns(path, batch_bytes=1)) == expected
    assert incomplete > 100


def test_overrun_cut_matches_a_check_of_every_object(tmp_path):
    """Only objects near the end are checked; the answer is as if all were."""
    from mf4_analyzer.io import can_columns

    objects = _eventful_objects(4)
    objects += [_short_object(bf.can_fd_obj(0x3, bytes(64)), 32) for _ in range(6)]
    joined = b"".join(objects) + bytes(can_columns._PAD)
    starts = np.cumsum([0, *(len(obj) for obj in objects[:-1])])
    ends = starts + [len(obj) for obj in objects]
    views = can_columns._Views(np.frombuffer(joined, np.uint8))
    cuts = set()
    for count in range(len(objects) + 1):
        here, n = starts[:count], int(ends[count - 1]) if count else 0
        expected = None
        for at in here.tolist():
            version, = struct.unpack_from("<H", joined, at + 6)
            kind, = struct.unpack_from("<L", joined, at + 12)
            need = {1: 32, 2: 40}.get(version)
            need = 16 if need is None else need + can_columns._STRUCT_SIZE.get(kind, 0)
            if at + need > n:
                expected = at
                break
        kept, stop_at = can_columns._cut_overrun(views, n, here)
        assert stop_at == expected
        assert kept.tolist() == [at for at in here.tolist() if expected is None or at < expected]
        cuts.add(expected is None)
    assert cuts == {True, False}


# --- threads, bounds and errors --------------------------------------------

_FRAME = 48  # one classic v1 object: 32 header + 16 struct


def _frames(count, first=0):
    return [bf.can_message_obj(0x100, bytes(8), timestamp=100 * k)
            for k in range(first, first + count)]


def _batched_blf(path, batches, *, frames=20):
    """``batches`` lists of objects, one container (= one batch at size 1) each."""
    streams = [b"".join(objects) for objects in batches]
    size = frames * _FRAME
    assert all(len(stream) == size for stream in streams)
    return bf.write_blf_objects(path, streams, container_size=size, pad_objects=False)


def _bad_channel():
    """A frame only the field decode can refuse."""
    return bf.can_message_obj(0x100, bytes(8), channel=40_000)


def _bad_size():
    bad = bytearray(bf.can_message_obj(0x100, bytes(8)))
    bad[8:12] = struct.pack("<L", 0x7FFFFFF0)
    return bytes(bad)


def _spoil(path, index, kind):
    """Damage container ``index`` of ``path`` at the file level."""
    raw = bytearray(path.read_bytes())
    declared = _declared_offset(index, raw)
    if kind == "inflate":
        struct.pack_into("<L", raw, declared, 100)
    elif kind == "signature":
        at = declared - 8 - bf._OBJ_BASE.size
        raw[at:at + 4] = b"XXXX"
    elif kind == "method":
        struct.pack_into("<H", raw, declared - 8, 9)
    path.write_bytes(bytes(raw))


def test_fields_are_decoded_in_parallel_off_the_calling_thread(tmp_path, monkeypatch):
    import threading
    from mf4_analyzer.io import can_columns
    from mf4_analyzer.io.import_limits import budget_context

    monkeypatch.setattr(can_columns.os, "cpu_count", lambda: 4)
    path = _batched_blf(tmp_path / "p.blf", [_frames(20, 20 * k) for k in range(8)])
    expected = _snapshot(_assert_matches_python_can(path))
    me = threading.get_ident()
    meet = threading.Barrier(2)
    decode_threads, reserve_threads = [], []
    real = can_columns._decode_objects

    def decode(views, n, starts, *args):
        decode_threads.append(threading.get_ident())
        if starts.size:  # not the empty batch the read ends on
            meet.wait(timeout=10)  # breaks unless two batches are decoded at once
        return real(views, n, starts, *args)

    monkeypatch.setattr(can_columns, "_decode_objects", decode)
    with budget_context() as budget:
        real_reserve = budget.reserve
        budget.reserve = lambda *a, **k: (reserve_threads.append(threading.get_ident()),
                                          real_reserve(*a, **k))[1]
        columns = can_columns.read_blf_columns(path, batch_bytes=1)
    assert _snapshot(columns) == expected
    assert len(decode_threads) >= 8 and me not in decode_threads
    # The budget lives in a ContextVar: a pool thread would charge another one.
    assert reserve_threads and set(reserve_threads) == {me}


def test_results_keep_file_order_when_early_batches_finish_last(tmp_path, monkeypatch):
    import time
    from mf4_analyzer.io import can_columns

    monkeypatch.setattr(can_columns.os, "cpu_count", lambda: 4)
    path = _batched_blf(tmp_path / "o.blf", [_frames(20, 20 * k) for k in range(12)])
    expected = _snapshot(_assert_matches_python_can(path))
    calls = []
    real = can_columns._decode_objects

    def decode(*args):
        calls.append(1)
        time.sleep(0.02 if len(calls) % 4 == 1 else 0)
        return real(*args)

    monkeypatch.setattr(can_columns, "_decode_objects", decode)
    assert _snapshot(can_columns.read_blf_columns(path, batch_bytes=1)) == expected


@pytest.mark.parametrize("limit_batches", [1, 2, 100])
def test_batches_in_flight_are_bounded_in_count_and_bytes(tmp_path, monkeypatch, limit_batches):
    import time
    from mf4_analyzer.io import can_columns
    from mf4_analyzer.io.import_limits import budget_context

    monkeypatch.setattr(can_columns.os, "cpu_count", lambda: 4)
    path = _batched_blf(tmp_path / "b.blf", [_frames(20, 20 * k) for k in range(30)])
    size = 20 * _FRAME
    monkeypatch.setattr(can_columns, "_DECODE_BYTES", limit_batches * size)
    state = {"walked": 0, "collected": 0, "most": 0}
    real_walk, real_decode = can_columns._walk, can_columns._decode_objects

    def walk(buf, views, n, *args):
        state["walked"] += n > 0  # the read ends on an empty batch
        state["most"] = max(state["most"], state["walked"] - state["collected"])
        return real_walk(buf, views, n, *args)

    def decode(*args):
        time.sleep(0.002)  # the walk alone would run far ahead
        return real_decode(*args)

    monkeypatch.setattr(can_columns, "_walk", walk)
    monkeypatch.setattr(can_columns, "_decode_objects", decode)
    with budget_context() as budget:
        real_reserve = budget.reserve

        def reserve(nbytes, *, label, **kwargs):
            state["collected"] += label == "CAN retained frames"
            return real_reserve(nbytes, label=label, **kwargs)

        budget.reserve = reserve
        columns = can_columns.read_blf_columns(path, batch_bytes=1)
    assert len(columns) == 600
    # ``walked`` counts the batch being cut as well: it needs room first.
    assert state["most"] == min(limit_batches, can_columns._worker_threads() + 1)


def test_one_batch_over_the_decode_bound_is_still_read(tmp_path, monkeypatch):
    from mf4_analyzer.io import can_columns

    path = _batched_blf(tmp_path / "one.blf", [_frames(20, 20 * k) for k in range(6)])
    expected = _snapshot(_assert_matches_python_can(path))
    monkeypatch.setattr(can_columns, "_DECODE_BYTES", 1)
    for batch_bytes in (1, 16 * MIB):
        assert _snapshot(can_columns.read_blf_columns(path, batch_bytes=batch_bytes)) == expected


def test_decode_bound_stays_inside_the_preflight_read_estimate():
    """``_guarded_decode_estimate`` allows ``4 * (_BATCH_BYTES + 5 * container)``.

    That is four times one batch with the largest tail; the batches out for
    decoding are bounded by ``max(_DECODE_BYTES, one batch)``, so the same
    allowance covers them only while ``_DECODE_BYTES`` is the smaller.
    """
    from mf4_analyzer.io import can_columns as cc

    assert cc._BATCH_BYTES == 4 * MIB
    assert cc._DECODE_BYTES <= cc._BATCH_BYTES + 5 * cc._MAX_CONTAINER_BYTES
    assert cc._MAX_OBJECT_BYTES <= 4 * cc._MAX_CONTAINER_BYTES


@pytest.mark.parametrize("cpus", [1, 4])
@pytest.mark.parametrize("later", ["walk", "decode", "inflate", "signature", "method"])
def test_the_error_earliest_in_the_file_is_raised(tmp_path, monkeypatch, later, cpus):
    """A quick error in a later batch must not mask a slow one before it."""
    import time
    from mf4_analyzer.io import can_columns

    monkeypatch.setattr(can_columns.os, "cpu_count", lambda: cpus)
    batches = [_frames(20, 20 * k) for k in range(8)]
    batches[2][3] = _bad_channel()
    if later == "walk":
        batches[3][3] = _bad_size()
    elif later == "decode":
        batches[3][3] = bf.can_message_obj(0x100, bytes(8), channel=50_000)
    path = _batched_blf(tmp_path / "err.blf", batches)
    if later in ("inflate", "signature", "method"):
        _spoil(path, 3, later)
    failed = []
    real = can_columns._decode_objects

    def decode(views, n, starts, *rest):
        bad = int(views.u16[starts + 32].max())
        try:
            if bad == 40_000:
                time.sleep(0.05)
            return real(views, n, starts, *rest)
        except can_columns.BlfFormatError:
            failed.append(bad)
            raise

    monkeypatch.setattr(can_columns, "_decode_objects", decode)
    # At 16 MiB the damaged container ends the read while batch 2 is still
    # waiting to be walked; it has to be decoded before the later error counts.
    for batch_bytes in (1, 16 * MIB) if later not in ("walk", "decode") else (1,):
        failed.clear()
        with pytest.raises(can_columns.BlfFormatError, match="通道号"):
            can_columns.read_blf_columns(path, batch_bytes=batch_bytes)
        assert 40_000 in failed
        assert _reader_threads() == []


@pytest.mark.parametrize("first,text", [
    ("walk", "尺寸"), ("inflate", "声明大小"), ("signature", "签名"), ("method", "压缩方式")])
def test_an_error_before_a_decode_error_wins(tmp_path, first, text):
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    batches = [_frames(20, 20 * k) for k in range(8)]
    batches[4][0] = _bad_channel()
    if first == "walk":
        batches[2][3] = _bad_size()
    path = _batched_blf(tmp_path / "first.blf", batches)
    if first != "walk":
        _spoil(path, 2, first)
    with pytest.raises(BlfFormatError, match=text):
        read_blf_columns(path, batch_bytes=1)
    assert _reader_threads() == []


def test_a_walk_error_before_a_damaged_container_wins(tmp_path):
    from mf4_analyzer.io.can_columns import BlfFormatError, read_blf_columns

    batches = [_frames(20, 20 * k) for k in range(8)]
    batches[1][3] = _bad_size()
    path = _batched_blf(tmp_path / "walk.blf", batches)
    _spoil(path, 3, "inflate")
    for batch_bytes in (1, 16 * MIB):
        with pytest.raises(BlfFormatError, match="尺寸"):
            read_blf_columns(path, batch_bytes=batch_bytes)


def test_an_unexpected_worker_error_surfaces_unchanged(tmp_path, monkeypatch):
    from mf4_analyzer.io import can_columns

    path = _batched_blf(tmp_path / "bug.blf", [_frames(20, 20 * k) for k in range(10)])
    boom = IndexError("boom")

    def decode(*_args):
        raise boom

    monkeypatch.setattr(can_columns, "_decode_objects", decode)
    with pytest.raises(IndexError) as caught:
        can_columns.read_blf_columns(path, batch_bytes=1)
    assert caught.value is boom
    assert _reader_threads() == []


def test_cancel_mid_file_ends_every_thread_and_pending_batch(tmp_path, monkeypatch):
    import threading
    import time
    from mf4_analyzer.io import can_columns

    monkeypatch.setattr(can_columns.os, "cpu_count", lambda: 4)
    path = _batched_blf(tmp_path / "c.blf", [_frames(20, 20 * k) for k in range(60)])
    started = threading.Event()
    futures, decoded = [], []
    real = can_columns._decode_objects

    class RecordingPool(can_columns.ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            future = super().submit(*args, **kwargs)
            futures.append(future)
            return future

    def decode(*args):
        decoded.append(1)
        started.set()
        time.sleep(0.01)
        return real(*args)

    monkeypatch.setattr(can_columns, "ThreadPoolExecutor", RecordingPool)
    monkeypatch.setattr(can_columns, "_decode_objects", decode)
    with pytest.raises(can_columns.CanReadCancelled):
        can_columns.read_blf_columns(path, batch_bytes=1, cancel_check=started.is_set)
    assert 1 <= len(decoded) < 20
    assert futures and all(future.done() for future in futures)
    assert _reader_threads() == []


def test_cancel_wins_while_waiting_on_the_last_batches(tmp_path, monkeypatch):
    """The end of the file is no longer the end of the work."""
    from mf4_analyzer.io import can_columns

    path = _batched_blf(tmp_path / "last.blf", [_frames(20)])
    decoded = []
    real = can_columns._decode_objects
    monkeypatch.setattr(can_columns, "_decode_objects",
                        lambda *args: decoded.append(1) or real(*args))
    submitted = []
    real_cut = can_columns._cut_overrun
    monkeypatch.setattr(can_columns, "_cut_overrun",
                        lambda *args: submitted.append(1) or real_cut(*args))
    with pytest.raises(can_columns.CanReadCancelled):
        can_columns.read_blf_columns(path, cancel_check=lambda: bool(submitted))
    assert _reader_threads() == []


def test_budget_refusal_mid_file_ends_every_thread(tmp_path):
    from mf4_analyzer.io.can_columns import read_blf_columns
    from mf4_analyzer.io.import_limits import ImportResourceError, budget_context

    path = _batched_blf(tmp_path / "r.blf", [_frames(20, 20 * k) for k in range(40)])
    with budget_context() as budget:
        real_reserve = budget.reserve

        def reserve(nbytes, **kwargs):
            if budget.reserve_calls == 5:
                raise ImportResourceError("CAN retained frames", 2, 1,
                                          resource_kind="memory_estimate", unit="bytes")
            return real_reserve(nbytes, **kwargs)

        budget.reserve = reserve
        with pytest.raises(ImportResourceError):
            read_blf_columns(path, batch_bytes=1)
    assert _reader_threads() == []


def test_joined_chunks_give_their_pages_back_to_the_system():
    """A chunk freed to the allocator stays resident; the log would count twice."""
    import gc
    import mmap
    import weakref

    from mf4_analyzer.io import can_columns

    samples = np.arange(can_columns._OWN_PAGES_BYTES // 8, dtype=np.float64)
    own = can_columns._own_pages(samples)
    assert own.dtype == samples.dtype and np.array_equal(own, samples)
    owner = own
    while isinstance(owner, np.ndarray):
        owner = owner.base
    pages = owner.obj if isinstance(owner, memoryview) else owner
    assert isinstance(pages, mmap.mmap)
    # Nothing but the array keeps the map, so dropping the array unmaps it.
    alive = weakref.ref(pages)
    del own, owner, pages
    gc.collect()
    assert alive() is None
    # Small chunks are not worth a map each.
    assert can_columns._own_pages(samples[:-1]).base is samples


def test_read_columns_do_not_depend_on_mapped_chunks(tmp_path, monkeypatch):
    from mf4_analyzer.io import can_columns

    path = _batched_blf(tmp_path / "log.blf", [_frames(20, 20 * k) for k in range(6)])
    plain = can_columns.read_blf_columns(path, batch_bytes=1)
    monkeypatch.setattr(can_columns, "_OWN_PAGES_BYTES", 1)
    mapped = can_columns.read_blf_columns(path, batch_bytes=1)
    for name in can_columns._COLUMN_FIELDS:
        assert getattr(mapped, name).tobytes() == getattr(plain, name).tobytes()
