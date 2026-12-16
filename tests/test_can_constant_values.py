"""Bit-exact CAN constants in the decoder, lazy frame and detached IPC result."""

import json
import os
import subprocess
import sys

import numpy as np
import pytest

from mf4_analyzer.io.blf_format import LazyZohFrame, _assemble_blf_channels
from mf4_analyzer.io.import_transport import (
    ImportTransportError,
    ImportTransportLimitError,
    read_import_result,
    write_import_result,
)


def _constant(n):
    return np.broadcast_to(np.frombuffer(np.float64(-0.).tobytes(), np.float64), (n,))


def _check_compact(values, n):
    assert values.shape == (n,) and values.dtype == np.float64
    assert values.strides == (0,) and values.base.nbytes == 8
    assert np.all(values.view(np.uint64) == 0x8000000000000000)
    for arr in (values, values.base):
        assert not arr.flags.writeable
        with pytest.raises(ValueError):
            arr.setflags(write=True)


@pytest.mark.parametrize("bits", [0, 1 << 63, 0x7FF0000000000000, 0xFFF0000000000000,
                                  0x7FF8000000000007])
def test_constant_bits_survive_and_original_can_be_released(bits):
    from mf4_analyzer.io._can_values import compact_event_values

    raw = np.full(4096, bits, np.uint64)
    stored = compact_event_values(raw.view(np.float64))
    assert not np.shares_memory(raw, stored)
    assert stored.strides == (0,) and stored.base.nbytes == 8
    assert np.all(stored.view(np.uint64) == bits)


@pytest.mark.parametrize("left,right", [(0, 1 << 63), (1, 2),
                                        (0x7FF8000000000001, 0x7FF8000000000002)])
def test_different_final_bits_preserve_entire_vector(left, right):
    from mf4_analyzer.io._can_values import compact_event_values

    raw = np.full(8192, left, np.uint64)
    raw[-1] = right
    values = raw.view(np.float64)
    assert compact_event_values(values) is values
    assert raw[-1] == right and np.all(raw[:-1] == left)


@pytest.mark.parametrize("values", [np.empty(0), np.zeros(4095), np.zeros((4096, 1)),
                                    np.zeros(4096, np.float32), np.zeros(4096, np.int64)])
def test_unsupported_event_arrays_unchanged(values):
    from mf4_analyzer.io._can_values import compact_event_values

    assert compact_event_values(values) is values


def test_constant_sort_and_cross_axis_zoh_preserve_samples_and_derived_replacement():
    t = np.arange(4096.)[::-1] * 2 + 10.5
    ref = np.arange(8193.) + 10.
    values = _constant(t.size)
    frame, names, _ = _assemble_blf_channels(
        {"fast": (ref, ref), "slow": (t, values)}, {}, 10.,
    )
    assert names == ["Time", "fast", "slow"]
    assert frame.materialized_column_names() == ("Time",)
    np.testing.assert_array_equal(frame.get_column("Time"), np.arange(8193.))
    np.testing.assert_array_equal(frame._series["slow"][0], np.arange(.5, 8192., 2.))
    _check_compact(frame._series["slow"][1], 4096)
    _check_compact(frame.get_column("slow"), 8193)
    assert frame.zoh_materialization_count() == 1
    origin = frame.sample_origin_for("slow")
    np.testing.assert_array_equal(origin.slots, np.arange(1, 8192, 2))
    assert np.all(origin.offset_s == -.5)
    kept = frame.drop_columns(["fast"])
    assert kept._cache["slow"] is frame._cache["slow"]
    kept["slow"] = np.arange(8193.)
    assert kept.sample_origin_for("slow") is None
    np.testing.assert_array_equal(kept.get_column("slow"), np.arange(8193.))
    _check_compact(frame.get_column("slow"), 8193)


@pytest.mark.parametrize("packed", [False, True])
def test_constant_transport_avoids_expanding_copies_but_charges_and_checks_all(tmp_path, packed):
    n = 65536
    t = np.arange(n, dtype=np.float64)
    series = {f"s{i}": (t, _constant(n)) for i in range(38)}
    frame = LazyZohFrame(t, series, ["Time", *series])
    frame.get_column("s1")
    logical = 39 * t.nbytes
    path = write_import_result((series["s1"][1], frame), tmp_path, request_id="can",
                               max_bytes=logical, packed_arrays=packed)
    manifest = json.loads(path.read_text())
    assert len(manifest["files"]) == 2
    with pytest.raises(ImportTransportLimitError, match="numeric budget"):
        read_import_result(tmp_path, request_id="can", max_bytes=logical - 1)

    # Measure only the receiver. Pytest or a developer may already be
    # tracing the parent process, including the fixture's dense buffers.
    probe = """
import sys, tracemalloc
from pathlib import Path
from mf4_analyzer.io.import_transport import read_import_result
tracemalloc.start()
result = read_import_result(Path(sys.argv[1]), request_id="can", max_bytes=int(sys.argv[2]))
print(tracemalloc.get_traced_memory()[1])
"""
    env = os.environ.copy()
    env.pop("PYTHONTRACEMALLOC", None)
    peak = subprocess.check_output(
        [sys.executable, "-c", probe, str(tmp_path), str(logical)], env=env, timeout=30,
    )
    assert int(peak) < logical // 2
    first, out = read_import_result(tmp_path, request_id="can", max_bytes=logical)
    assert first is out._series["s1"][1] is out._cache["s1"]
    assert out.materialized_column_names() == ("Time", "s1")
    assert len({id(v) for _, v in out._series.values()}) == 38
    for time, values in out._series.values():
        assert time is out._ref_t
        _check_compact(values, n)
    assert not np.shares_memory(first, out._series["s0"][1])

    spec = manifest["files"][0]
    with (tmp_path / spec["path"]).open("r+b") as stream:
        stream.seek(spec.get("offset", 0) + spec["size"] - 1)
        stream.write(b"\xff")
    with pytest.raises(ImportTransportError, match="checksum"):
        read_import_result(tmp_path, request_id="can", max_bytes=logical)


@pytest.mark.parametrize("original_is_can", [False, True])
def test_transport_only_compacts_readonly_event_values(original_is_can, tmp_path):
    t = np.arange(4096.)
    c = _constant(t.size)
    writable = c.copy()
    standalone = c.copy()
    standalone.flags.writeable = False
    frame = LazyZohFrame(t, {"a": (t, c), "b": (t, writable)}, ["Time", "a", "b"])
    frame["derived"] = standalone
    standalone = frame._cache["derived"]  # __setitem__ stores a reshaped view.
    args = (frame, standalone) if original_is_can else (standalone, frame)
    write_import_result(args, tmp_path, request_id="mix", max_bytes=2**20)
    result = read_import_result(tmp_path, request_id="mix", max_bytes=2**20)
    out, extra = result if original_is_can else result[::-1]
    _check_compact(out.get_column("a"), 4096)
    assert extra is out._cache["derived"]
    assert extra.flags.c_contiguous and not extra.flags.writeable
    assert out._series["b"][1].flags.writeable
    out._series["b"][1][-1] = 42
    _check_compact(out.get_column("a"), 4096)
    assert extra[-1] == 0.


def test_unreachable_can_metadata_cannot_reclassify_standalone_array(tmp_path):
    t = np.arange(4096.)
    values = _constant(t.size)
    frame = LazyZohFrame(t, {"a": (t, values)}, ["Time", "a"])
    path = write_import_result((values, frame), tmp_path, request_id="can", max_bytes=2**20)
    manifest = json.loads(path.read_text())
    manifest["nodes"][0]["items"].pop()
    path.write_text(json.dumps(manifest))
    with pytest.raises(ImportTransportError):
        read_import_result(tmp_path, request_id="can", max_bytes=2**20)


def test_zoh_does_not_alias_broadcast_backed_by_mutable_input():
    from mf4_analyzer.io.blf_format import _zoh_resample

    sample = np.array([1.])
    values = np.broadcast_to(sample, (4096,))
    held = _zoh_resample(np.arange(8192.), np.arange(4096.), values)
    sample[0] = 2.
    assert np.all(held == 1.)
