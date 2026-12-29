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
def test_constant_transport_stores_one_sample_and_checks_all(tmp_path, packed):
    n = 65536
    t = np.arange(n, dtype=np.float64)
    series = {f"s{i}": (t, _constant(n)) for i in range(38)}
    frame = LazyZohFrame(t, series, ["Time", *series])
    frame.get_column("s1")
    logical = 39 * t.nbytes
    # s1 is also a standalone array, written dense. The other 37 constants
    # cost one sample each; equal samples share one file but are all charged.
    # The extra copies of t only lift the numeric charge above the disk size.
    actual = 6 * t.nbytes + 37 * 8
    path = write_import_result((series["s1"][1], frame, *(t.copy() for _ in range(4))), tmp_path,
                               request_id="can", max_bytes=actual, packed_arrays=packed)
    manifest = json.loads(path.read_text())
    assert sorted(spec["nbytes"] for spec in manifest["files"]) == [8, t.nbytes, t.nbytes]
    with pytest.raises(ImportTransportLimitError, match="numeric budget"):
        read_import_result(tmp_path, request_id="can", max_bytes=actual - 1)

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
    first, out, *_ = read_import_result(tmp_path, request_id="can", max_bytes=logical)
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


# ---------------------------------------------------------------------------
# Raw integers plus their conversion (memory spec 2026-12-29 D1, D2)
# ---------------------------------------------------------------------------

def _scaled(n=4096, dtype=np.int16, conversion=("linear", .1, -3.)):
    from mf4_analyzer.io._can_values import ScaledEventValues

    return ScaledEventValues((np.arange(n) * 7 - 300).astype(dtype), *conversion)


def test_scaled_values_behave_as_a_readonly_float64_vector():
    values = _scaled()
    dense = (np.arange(4096) * 7 - 300).astype(np.int16).astype(np.float64) * .1 + -3.
    assert (values.dtype, values.shape, values.size, len(values), values.ndim) == (
        np.float64, (4096,), 4096, 4096, 1)
    assert values.nbytes == 2 * 4096
    np.testing.assert_array_equal(np.asarray(values), dense)
    assert np.asarray(values, dtype=np.float32).dtype == np.float32
    assert type(values[5]) is np.float64 and values[5] == dense[5] and values[-1] == dense[-1]
    np.testing.assert_array_equal(values[3:9], dense[3:9])
    rows = np.array([7, 7, 0])
    np.testing.assert_array_equal(values[rows], dense[rows])
    picked = values.take(rows)
    assert type(picked) is type(values) and picked.nbytes == 6
    np.testing.assert_array_equal(np.asarray(picked), dense[rows])
    with pytest.raises(ValueError):
        np.asarray(values, copy=False)
    with pytest.raises(ValueError):
        values.raw[0] = 1
    with pytest.raises(AttributeError):
        values.scale = 2.


@pytest.mark.parametrize("raw, conversion", [
    (np.zeros(3, np.int64), ("identity", 1, 0)), (np.zeros(3), ("identity", 1, 0)),
    (np.zeros(3, bool), ("identity", 1, 0)), (np.zeros((3, 1), np.uint8), ("identity", 1, 0)),
    ([1, 2], ("identity", 1, 0)),
    (np.zeros(3, np.uint8), ("identity", 2, 0)), (np.zeros(3, np.uint8), ("identity", 1., 0.)),
    (np.zeros(3, np.uint8), ("linear_int", 1., 0)), (np.zeros(3, np.uint8), ("linear_int", True, 0)),
    (np.zeros(3, np.uint32), ("linear_int", 1 << 30, 0)),
    (np.zeros(3, np.uint8), ("linear", 1, 0.)), (np.zeros(3, np.uint8), ("linear", np.inf, 0.)),
    (np.zeros(3, np.uint8), ("linear", 1., np.nan)),
    (np.zeros(3, np.uint8), ("linear_int_object", 1, 0)), (np.zeros(3, np.uint8), (None, 1, 0)),
])
def test_scaled_values_refuse_other_storage_or_conversions(raw, conversion):
    from mf4_analyzer.io._can_values import ScaledEventValues

    with pytest.raises(ValueError):
        ScaledEventValues(raw, *conversion)


@pytest.mark.parametrize("dtype", [np.uint8, np.int8])
def test_equal_ends_really_mean_a_constant_signal(dtype):
    """The constant test converts only the raw extremes; check it by brute force."""
    from mf4_analyzer.io._can_values import ScaledEventValues, compact_event_values

    info = np.iinfo(dtype)
    raw = np.resize(np.arange(info.min, info.max + 1), 4096)
    raws = (raw, raw[raw > 0], raw[raw >= 0], np.minimum(raw, 0))
    compacted = 0
    for part in raws:
        part = np.resize(part, 4096).astype(dtype)
        for scale in (0., -0., 5e-324, -5e-324, 1e-20, -1e-20, .5, 1e308, -1e308):
            for offset in (0., -0., 1., -1e30, 1e308, 5e-324):
                values = ScaledEventValues(part.copy(), "linear", scale, offset)
                bits = np.asarray(values).view(np.uint64)
                stored = compact_event_values(values)
                constant = bool(np.all(bits == bits[0]))
                assert (stored is not values) == constant, (scale, offset)
                np.testing.assert_array_equal(np.asarray(stored).view(np.uint64), bits)
                compacted += constant
    assert compacted


def test_zoh_and_sorting_keep_raw_storage_and_convert_only_what_is_read():
    slow_t = np.arange(4096.)[::-1] * 2 + 10.5
    ref = np.arange(10000.) + 10.
    slow, fast = _scaled(), _scaled(10000, np.uint8, ("identity", 1, 0))
    dense_slow, dense_fast = np.asarray(slow), np.asarray(fast)
    frame, _, _ = _assemble_blf_channels({"fast": (ref, fast), "slow": (slow_t, slow)}, {}, 10.)
    stored = frame._series["slow"][1]
    assert type(stored) is type(slow) and stored.nbytes == 2 * 4096
    np.testing.assert_array_equal(np.asarray(stored), dense_slow[::-1])
    assert frame._series["fast"][1] is fast

    expected, _, _ = _assemble_blf_channels(
        {"fast": (ref, dense_fast), "slow": (slow_t, dense_slow)}, {}, 10.)
    for name in ("slow", "fast"):
        column = frame.get_column(name)
        assert column.dtype == np.float64 and not column.flags.writeable
        np.testing.assert_array_equal(column, expected.get_column(name))
        assert np.shares_memory(frame.get_column(name), column)  # cached
    # The reference column is its own event series: only the dense copy stays.
    assert frame._series["fast"][1] is frame._cache["fast"]
    assert frame._series["slow"][1] is stored


def _can_frame():
    t = np.arange(4096.)
    t.setflags(write=False)
    # b repeats a's raw samples under another conversion.
    series = {"a": (t, _scaled()), "b": (t, _scaled(conversion=("linear_int", -2, 5))),
              "c": (t, _scaled(dtype=np.uint8, conversion=("identity", 1, 0))), "d": (t, _constant(4096))}
    return LazyZohFrame(t, series, ["Time", *series])


@pytest.mark.parametrize("packed", [False, True])
def test_scaled_transport_keeps_raw_storage_and_charges_it(tmp_path, packed):
    from mf4_analyzer.io._can_values import ScaledEventValues

    frame = _can_frame()
    path = write_import_result((frame, *(frame._ref_t.copy() for _ in range(3))), tmp_path,
                               request_id="can", max_bytes=2**20, packed_arrays=packed)
    manifest = json.loads(path.read_text())
    assert sorted(spec["nbytes"] for spec in manifest["files"]) == [8, 4096, 8192, 32768]
    actual = 4 * 32768 + 2 * 8192 + 4096 + 8
    assert read_import_result(tmp_path, request_id="can", max_bytes=actual)
    with pytest.raises(ImportTransportLimitError, match="numeric budget"):
        read_import_result(tmp_path, request_id="can", max_bytes=actual - 1)
    out, *_ = read_import_result(tmp_path, request_id="can", max_bytes=2**20)
    for name in "abc":
        sent, got = frame._series[name][1], out._series[name][1]
        assert type(got) is ScaledEventValues and got.raw.dtype == sent.raw.dtype
        assert (got.kind, got.scale, got.offset) == (sent.kind, sent.scale, sent.offset)
        assert not got.raw.flags.writeable and out._series[name][0] is out._ref_t
        np.testing.assert_array_equal(out.get_column(name), frame.get_column(name))
    _check_compact(out._series["d"][1], 4096)
    assert not np.shares_memory(out._series["a"][1], out._series["b"][1])


def test_scaled_values_are_refused_outside_a_can_frame(tmp_path):
    with pytest.raises(ImportTransportError, match="outside"):
        write_import_result(_scaled(), tmp_path, request_id="can", max_bytes=2**20)


def _retarget_series_to_cache(manifest, node):
    """Reference the event node from the dense cache as well."""
    lazy = next(n for n in manifest["nodes"] if n["kind"] == "lazy_zoh")
    cache = manifest["nodes"][lazy["cache"]["ref"]]
    cache["items"].append(["a", {"ref": manifest["nodes"].index(node)}])


def _shorten_time(manifest, node):
    manifest["nodes"][node["raw"]["ref"]]["file"] = next(
        k for k, spec in enumerate(manifest["files"]) if spec["nbytes"] == 32768)


@pytest.mark.parametrize("kind, change", [
    ("can_scaled", lambda m, n: n.update(conversion="linear_int")),
    ("can_scaled", lambda m, n: n.update(conversion="linear_int_object", scale=1, offset=0)),
    ("can_scaled", lambda m, n: n.update(conversion=None)),
    ("can_scaled", lambda m, n: n.update(scale=1)),
    ("can_scaled", lambda m, n: n.update(scale={"float": "inf"})),
    ("can_scaled", lambda m, n: n.update(offset="0")),
    ("can_scaled", lambda m, n: n.pop("offset")),
    ("can_scaled", lambda m, n: m["nodes"][n["raw"]["ref"]].update(writeable=True)),
    ("can_scaled", lambda m, n: n.update(raw=m["nodes"][m["root"]["ref"]]["time"])),
    ("can_scaled", _shorten_time),
    ("can_scaled", _retarget_series_to_cache),
    ("can_constant", lambda m, n: n.update(size=4095)),
    ("can_constant", lambda m, n: n.update(size=4097)),
    ("can_constant", lambda m, n: n.update(size=2.**12)),
    ("can_constant", lambda m, n: n.update(sample=m["nodes"][m["root"]["ref"]]["time"])),
])
def test_tampered_event_storage_is_rejected(tmp_path, kind, change):
    path = write_import_result(_can_frame(), tmp_path, request_id="can", max_bytes=2**20)
    manifest = json.loads(path.read_text())
    change(manifest, next(node for node in manifest["nodes"] if node["kind"] == kind))
    path.write_text(json.dumps(manifest))
    with pytest.raises(ImportTransportError):
        read_import_result(tmp_path, request_id="can", max_bytes=2**20)


@pytest.mark.parametrize("raw", [
    np.zeros(4096, np.int64), np.zeros(4096, ">i2"), np.zeros(4095, np.uint8),
    np.zeros((4096, 1), np.uint8), np.zeros(4096, np.float32),
])
def test_tampered_raw_samples_are_rejected(tmp_path, raw):
    """A consistent manifest whose raw array has another type, shape or length."""
    raw.setflags(write=False)
    path = write_import_result((raw, _can_frame()), tmp_path, request_id="can", max_bytes=2**20)
    manifest = json.loads(path.read_text())
    root = manifest["nodes"][manifest["root"]["ref"]]
    next(n for n in manifest["nodes"] if n["kind"] == "can_scaled")["raw"] = root["items"][0]
    path.write_text(json.dumps(manifest))
    with pytest.raises(ImportTransportError):
        read_import_result(tmp_path, request_id="can", max_bytes=2**20)


def test_damaged_raw_samples_fail_the_checksum(tmp_path):
    path = write_import_result(_can_frame(), tmp_path, request_id="can", max_bytes=2**20)
    spec = next(s for s in json.loads(path.read_text())["files"] if s["nbytes"] == 8192)
    with (tmp_path / spec["path"]).open("r+b") as stream:
        stream.seek(spec["size"] - 1)
        stream.write(b"\x55")
    with pytest.raises(ImportTransportError, match="checksum"):
        read_import_result(tmp_path, request_id="can", max_bytes=2**20)
