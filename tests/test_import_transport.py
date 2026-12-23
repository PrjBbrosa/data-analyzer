"""Numeric IPC fidelity and hostile-result boundaries; no native crash injection."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import fields, is_dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.import_transport import (
    ImportTransportError,
    ImportTransportLimitError,
    read_import_result,
    write_import_result,
)
from mf4_analyzer.io.loader import DataLoader

BUDGET = 16 * 1024 * 1024


def roundtrip(value, directory, budget=BUDGET):
    manifest = write_import_result(value, directory, request_id="request-中文", max_bytes=budget)
    assert manifest == directory / "manifest.json"
    return read_import_result(directory, request_id="request-中文", max_bytes=budget)


def assert_same(left, right):
    assert type(left) is type(right)
    if isinstance(left, np.ndarray):
        assert left.dtype == right.dtype
        assert left.flags.writeable == right.flags.writeable
        np.testing.assert_array_equal(left, right)
    elif isinstance(left, pd.DataFrame):
        pd.testing.assert_frame_equal(left, right)
        assert_same(left.attrs, right.attrs)
    elif is_dataclass(left):
        for field in fields(left):
            assert_same(getattr(left, field.name), getattr(right, field.name))
    elif isinstance(left, dict):
        assert list(left) == list(right)
        for key in left:
            assert_same(left[key], right[key])
    elif isinstance(left, (tuple, list)):
        assert len(left) == len(right)
        for a, b in zip(left, right):
            assert_same(a, b)
    elif isinstance(left, float) and np.isnan(left):
        assert np.isnan(right)
    else:
        assert left == right


def test_real_csv_loader_tuple(tmp_path):
    source = tmp_path / "测量.csv"
    source.write_text("Time,Torque\n0,1\n0.01,2\n0.02,3\n", encoding="utf-8")
    value = DataLoader.load_csv(source)
    assert_same(value, roundtrip(value, tmp_path / "transport"))


def test_real_mat_group_list(tmp_path):
    from scipy.io import savemat

    source = tmp_path / "groups.mat"
    savemat(source, {"t": np.arange(100) * .01, "Torque": np.arange(100.)})
    value = DataLoader.load_mat(source)
    assert isinstance(value, list)
    assert_same(value, roundtrip(value, tmp_path / "transport"))


def test_real_mdf_metadata_probe_and_scalar_load(tmp_path):
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry, _probe_mdf
    from tests._helpers.mf4_factory import write_single_channel_mf4

    path = write_single_channel_mf4(tmp_path / "scalar.mf4")
    adapter = SourceAdapterRegistry.default().adapter_for(path)
    value = _probe_mdf(str(path), adapter)
    assert_same(value, roundtrip(value, tmp_path / "probe"))
    value = DataLoader.load_mf4(path)
    assert_same(value, roundtrip(value, tmp_path / "samples"))


def test_real_dbc_probe_dataclass(tmp_path):
    from tests._helpers.blf_factory import write_two_message_dbc

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    from mf4_analyzer.io import blf_format

    value = blf_format._probe_blf_dbc_frames([(0., 0x123, bytes(8))], [str(dbc)])
    assert_same(value, roundtrip(value, tmp_path / "probe"))


def test_dataframe_serialization_does_not_deepcopy_attrs(tmp_path, monkeypatch):
    frame = pd.DataFrame({"Time": np.arange(10.), "Signal": np.arange(10.)})
    samples = np.arange(100.)
    frame.attrs["record_arrays"] = [samples]

    def forbidden(*args, **kwargs):
        pytest.fail("creating Series may copy all record-store arrays")

    monkeypatch.setattr(pd.DataFrame, "_ixs", forbidden)
    out = roundtrip((frame, samples), tmp_path / "transport")
    assert out[0].attrs["record_arrays"][0] is out[1]


def test_real_wwt_document_keeps_catalog_references(tmp_path):
    from tests._helpers import wwt_factory as wwt

    value = DataLoader.load_wwt_document(wwt.channel_xy_with_auxiliaries(tmp_path / "layout.wwt"))
    result = roundtrip(value, tmp_path / "transport")
    assert_same(value, result)
    store = result.groups[0]["source_metadata"]["wwt_record_store"]
    assert store is result.document.records
    assert [r.index for r in result.document.records] == [r.index for r in value.document.records]


def test_actual_can_loader_stays_lazy_and_preserves_time_identity(tmp_path, monkeypatch):
    from mf4_analyzer.io import blf_format
    from mf4_analyzer.io.can_columns import CanFrameColumns

    frames = [(10. + i, 0x100, bytes([i])) for i in range(6)]
    frames += [(10., 0x200, b"\x04"), (13., 0x200, b"\x08")]
    value = blf_format._raw_blf_columns(CanFrameColumns.from_frames(frames), 10.)
    frame = value[0]
    original_zoh = blf_format._zoh_resample

    def forbidden(*args):
        pytest.fail("transport materialized a CAN channel")

    monkeypatch.setattr(blf_format, "_zoh_resample", forbidden)
    result = roundtrip(value, tmp_path / "transport")
    out = result[0]
    assert type(out) is type(frame)
    assert_same(value[1:], result[1:])
    assert out.is_lazy()
    assert out.zoh_materialization_count() == 0
    assert out.materialized_column_names() == ("Time",)
    assert any(t is out._ref_t for t, _ in out._series.values())
    monkeypatch.setattr(blf_format, "_zoh_resample", original_zoh)
    for name in frame.column_names():
        np.testing.assert_array_equal(frame.get_column(name), out.get_column(name))


def test_request_dictionary_bytes_and_composite_keys(tmp_path):
    value = {"kwargs": {"frames": [(1., 0x123, b"\0\xff\x01"), (2., 4, b"")]},
             ("source-a", "Torque"): {"unit": "N·m"},
             ("source-b", "Torque"): [None, True, float("nan"), float("inf")]}
    assert_same(value, roundtrip(value, tmp_path / "transport"))


def test_shared_arrays_detached_and_shapes_dtypes_gaps(tmp_path):
    axis = np.arange(9, dtype=">f8")[::2]
    axis.setflags(write=False)
    value = (axis, {("source", "Time"): axis},
             np.array([np.nan, np.inf, -np.inf, -1e300]),
             np.empty((0, 3), dtype=np.int16), np.array(3, dtype=np.uint64),
             np.asfortranarray(np.arange(12).reshape(3, 4)))
    directory = tmp_path / "transport"
    result = roundtrip(value, directory)
    assert result[0] is result[1][("source", "Time")]
    shutil.rmtree(directory)
    assert_same(value, result)
    assert all(not isinstance(x, np.memmap) for x in result if isinstance(x, np.ndarray))


def test_frame_columns_attrs_and_index_are_preserved(tmp_path):
    frame = pd.DataFrame({0: np.array([1, 2], dtype=np.int16), 1: [np.nan, 4.]})
    frame.columns = pd.Index([("source-a", "Time"), ("source-b", "Time")], tupleize_cols=False)
    frame.index = pd.Index(["sample-a", "sample-b"], name="row")
    frame.attrs = {"time_column": ("source-a", "Time"), "diagnostics": ("partial",)}
    assert_same(frame, roundtrip(frame, tmp_path / "transport"))


def alter_manifest(directory, edit):
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text())
    edit(manifest)
    path.write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.parametrize("change", [
    lambda m: m.update(version=999),
    lambda m: m.update(request_id="other"),
    lambda m: m["files"][0].update(path="../outside.npy"),
    lambda m: m["files"][0].update(path="/tmp/outside.npy"),
    lambda m: m["files"][0].update(shape=[2**62]),
    lambda m: m["files"][0].update(dtype="|O"),
    lambda m: m["files"][0].update(nbytes=1),
    lambda m: m["nodes"][0].update(kind="arbitrary-class"),
    lambda m: m.update(root={"ref": 999999}),
])
def test_corrupt_manifest_rejected(tmp_path, change):
    directory = tmp_path / "transport"
    roundtrip(np.arange(5.), directory)
    alter_manifest(directory, change)
    with pytest.raises(ImportTransportError):
        read_import_result(directory, request_id="request-中文", max_bytes=BUDGET)


@pytest.mark.parametrize("damage", ["missing", "truncated", "payload", "symlink"])
def test_payload_corruption(tmp_path, damage):
    directory = tmp_path / "transport"
    roundtrip(np.arange(5.), directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    payload = directory / manifest["files"][0]["path"]
    if damage == "missing":
        payload.unlink()
    elif damage == "symlink":
        outside = tmp_path / "outside.npy"
        payload.rename(outside)
        payload.symlink_to(outside)
    else:
        data = bytearray(payload.read_bytes())
        if damage == "truncated":
            del data[-1:]
        else:
            data[-1] ^= 1
        payload.write_bytes(data)
    with pytest.raises(ImportTransportError):
        read_import_result(directory, request_id="request-中文", max_bytes=BUDGET)


def test_result_directory_cannot_redirect_outside_task(tmp_path):
    outside = tmp_path / "outside"
    roundtrip(np.arange(5.), outside)
    directory = tmp_path / "redirected"
    directory.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ImportTransportError, match="symlink"):
        read_import_result(directory, request_id="request-中文", max_bytes=BUDGET)
    with pytest.raises(ImportTransportError, match="symlink"):
        write_import_result(None, directory, request_id="other", max_bytes=BUDGET)


def test_budget_is_checked_before_array_load(tmp_path, monkeypatch):
    directory = tmp_path / "transport"
    roundtrip(np.arange(10000.), directory)
    monkeypatch.setattr(np, "load", lambda *a, **k: pytest.fail("allocated before budget validation"))
    with pytest.raises(ImportTransportLimitError):
        read_import_result(directory, request_id="request-中文", max_bytes=1000)


def test_guarded_receive_rechecks_before_allocating_and_between_chunks(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_transport as transport

    values = np.arange(64, dtype=np.float64)
    directory = tmp_path / "guarded"
    write_import_result(values, directory, request_id="guarded", max_bytes=BUDGET)
    monkeypatch.setattr(transport, "_ARRAY_CHUNK", 32)
    checks = []

    def memory_check(increment):
        checks.append(increment)
        if values.nbytes in checks and increment == 0:
            raise RuntimeError("pressure during array receive")

    with pytest.raises(RuntimeError, match="pressure during array receive"):
        read_import_result(directory, request_id="guarded", max_bytes=BUDGET,
                           memory_check=memory_check)
    assert checks[-2:] == [values.nbytes, 0]


@pytest.mark.parametrize("value", [np.array([object()], dtype=object), object(), {1, 2}])
def test_unsupported_does_not_publish(tmp_path, value):
    directory = tmp_path / "transport"
    with pytest.raises(ImportTransportError):
        write_import_result(value, directory, request_id="a", max_bytes=BUDGET)
    assert not (directory / "manifest.json").exists()


def test_low_write_budget_no_success_prefix(tmp_path):
    directory = tmp_path / "transport"
    with pytest.raises(ImportTransportLimitError):
        write_import_result([np.arange(20.), np.arange(10000.)], directory,
                            request_id="a", max_bytes=1000)
    assert not (directory / "manifest.json").exists()
    assert not list(directory.iterdir())


def test_disk_failure_cleans_only_owned_files(tmp_path, monkeypatch):
    directory = tmp_path / "transport"
    directory.mkdir()
    existing = directory / "parent-owned.txt"
    existing.write_text("keep")

    open_file = Path.open

    class FailingPayload:
        def __init__(self, stream):
            self.stream = stream

        def tell(self):
            return self.stream.tell()

        def write(self, block):
            self.stream.write(block[:5])
            raise OSError("disk full")

        def close(self):
            self.stream.close()

    def disk_full(path, mode="r", *args, **kwargs):
        stream = open_file(path, mode, *args, **kwargs)
        return FailingPayload(stream) if path.suffix == ".npy" and mode == "wb" else stream

    monkeypatch.setattr(Path, "open", disk_full)
    with pytest.raises(OSError, match="disk full"):
        write_import_result(np.arange(5.), directory, request_id="a", max_bytes=BUDGET)
    assert list(directory.iterdir()) == [existing]
    assert existing.read_text() == "keep"


def test_manifest_published_last_and_existing_result_not_overwritten(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_transport as transport

    directory = tmp_path / "transport"
    replace = transport.os.replace
    calls = []

    def check_atomic(source, target):
        assert not target.exists()
        manifest = json.loads(source.read_text())
        assert all((directory / f["path"]).exists() for f in manifest["files"])
        calls.append(target)
        replace(source, target)

    monkeypatch.setattr(transport.os, "replace", check_atomic)
    value = np.arange(5.)
    roundtrip(value, directory)
    assert calls == [directory / "manifest.json"]
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    with pytest.raises(ImportTransportError, match="already published"):
        write_import_result(np.arange(10.), directory, request_id="other", max_bytes=BUDGET)
    assert before == {p.name: p.read_bytes() for p in directory.iterdir()}


def test_exact_disk_budget_boundary(tmp_path):
    value = b"x" * 4096
    directory = tmp_path / "transport"
    roundtrip(value, directory)
    exact = sum(p.stat().st_size for p in directory.iterdir())
    assert read_import_result(directory, request_id="request-中文", max_bytes=exact) == value
    with pytest.raises(ImportTransportLimitError):
        read_import_result(directory, request_id="request-中文", max_bytes=exact - 1)
    assert roundtrip(value, tmp_path / "exact", budget=exact) == value
    with pytest.raises(ImportTransportLimitError):
        roundtrip(value, tmp_path / "under", budget=exact - 1)


def test_cycle_and_deep_metadata_rejected(tmp_path):
    cycle = []
    cycle.append(cycle)
    with pytest.raises(ImportTransportError, match="cyclic"):
        roundtrip(cycle, tmp_path / "cycle")
    nested = []
    for _ in range(100):
        nested = [nested]
    with pytest.raises(ImportTransportLimitError, match="depth"):
        roundtrip(nested, tmp_path / "deep")


def test_oversized_missing_and_broken_manifest(tmp_path, monkeypatch):
    import mf4_analyzer.io.import_transport as transport

    directory = tmp_path / "transport"
    directory.mkdir()
    with pytest.raises(ImportTransportError):
        read_import_result(directory, request_id="a", max_bytes=BUDGET)
    manifest = directory / "manifest.json"
    manifest.write_text("{broken")
    with pytest.raises(ImportTransportError):
        read_import_result(directory, request_id="a", max_bytes=BUDGET)
    monkeypatch.setattr(transport, "_MAX_MANIFEST", 100)
    manifest.write_bytes(b" " * 101)
    with pytest.raises(ImportTransportLimitError):
        read_import_result(directory, request_id="a", max_bytes=BUDGET)


def test_bytes_use_one_sidecar_and_preserve_loaded_cache(tmp_path):
    from mf4_analyzer.io.blf_format import LazyZohFrame

    payloads = [bytes([n % 256]) for n in range(1000)]
    directory = tmp_path / "bytes"
    assert roundtrip(payloads, directory) == payloads
    assert len(list(directory.glob("*.bin"))) == 1
    time = np.arange(5.)
    frame = LazyZohFrame(time, {"slow": (time[::2], time[::2])}, ["Time", "slow"])
    frame.get_column("slow")
    frame["derived"] = time * 2
    out = roundtrip(frame, tmp_path / "cache")
    assert out.materialized_column_names() == frame.materialized_column_names()
    assert out.zoh_materialization_count() == frame.zoh_materialization_count()
    for name in frame.column_names():
        np.testing.assert_array_equal(frame.get_column(name), out.get_column(name))


def test_enum_channels_keep_shared_raw_and_reject_an_identity_lie(tmp_path):
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    time = np.arange(4, dtype=np.float64) / 100.0
    shared = np.array([0, 1, 0, 1], dtype=np.uint8)
    physical = np.array([0.0, 2.0, 0.0, 2.0])
    channels = [
        ChannelSpec(
            group=0, index=index, original_name=f"state{index}", axis_id="t",
            raw=shared, unit="", conversion="enum", support_status="enum",
        )
        for index in range(12)
    ]
    channels.append(ChannelSpec(
        group=0, index=20, original_name="scaled", axis_id="t",
        raw=shared.astype(np.float64), unit="Nm", physical=physical, conversion="library",
    ))
    store = NativeSignalStore.build(
        "enum-source",
        [AxisSpec("t", "clk", "time", "s", time)],
        channels,
    )
    source = FileData.from_native_store("enum.mf4", store)
    loaded = roundtrip(source, tmp_path / "enum")
    restored = loaded.native_store
    raws = [restored.channel(f"state{index}").raw for index in range(12)]
    assert all(array is raws[0] for array in raws)
    for index in range(12):
        channel = restored.channel(f"state{index}")
        assert channel.conversion == "enum"
        assert channel.support_status == "enum"
        assert channel.physical is channel.raw
        np.testing.assert_array_equal(channel.raw, shared)
    scaled = restored.channel("scaled")
    assert scaled.conversion == "library"
    assert scaled.physical is not scaled.raw
    assert restored.axis("t").sampling.status == "known"
    assert restored.axis("t").sampling.fs_hz == pytest.approx(100.0)

    directory = tmp_path / "tamper"
    write_import_result(source, directory, request_id="request-中文", max_bytes=BUDGET)
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    def _lie(node):
        if isinstance(node, dict):
            if node.get("conversion") == "enum" and node.get("physical_mode") == "shared":
                node["physical_mode"] = "identity"
                return True
            return any(_lie(value) for value in node.values())
        if isinstance(node, list):
            return any(_lie(value) for value in node)
        return False

    assert _lie(manifest)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ImportTransportError, match="identity physical must share raw"):
        read_import_result(directory, request_id="request-中文", max_bytes=BUDGET)


def test_module_does_not_import_qt_or_native_parsers():
    code = """
import sys
from mf4_analyzer.io.import_transport import write_import_result, read_import_result
for name in sys.modules:
    assert not name.startswith(('PyQt', 'PySide', 'mf4_analyzer.ui', 'asammdf', 'av.', 'h5py'))
"""
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)


@pytest.mark.parametrize("damage", [None, "overlap", "bad_checksum"])
def test_packed_arrays_share_one_file_and_validate_array_boundaries(tmp_path, damage):
    directory = tmp_path / "transport"
    first = np.asfortranarray(np.arange(12, dtype=">u8").reshape(3, 4))
    second = np.arange(10, dtype="<i2")[::-2]
    second.setflags(write=False)
    inputs = [first, second, first, np.empty(0)]
    path = write_import_result(inputs, directory, request_id="packed", max_bytes=BUDGET,
                               packed_arrays=True)
    manifest = json.loads(path.read_text())
    assert len(manifest["files"]) == 3
    assert len(list(directory.glob("*.bin"))) == 1
    if damage:
        if damage == "overlap":
            manifest["files"][1]["offset"] = manifest["files"][0]["size"] - 1
        else:
            manifest["files"][1]["sha256"] = "0" * 64
        path.write_text(json.dumps(manifest))
        with pytest.raises(ImportTransportError):
            read_import_result(directory, request_id="packed", max_bytes=BUDGET)
        return
    restored = read_import_result(directory, request_id="packed", max_bytes=BUDGET)
    shutil.rmtree(directory)
    assert restored[0] is restored[2]
    assert restored[0].flags.f_contiguous
    for expected, actual in zip(inputs, restored):
        assert_same(expected, actual)


def test_mf4_sample_origin_roundtrips_with_dtypes_and_readonly(tmp_path):
    """v2 MF4 sample origin crosses the process boundary intact (spec §5.2)."""
    from tests._helpers.mf4_factory import write_signal_groups_mf4
    from mf4_analyzer.io.sample_origin import SampleOriginTable

    path = write_signal_groups_mf4(tmp_path / "c2.mf4", [
        [("ref", np.cos(np.arange(0, 1.0001, 0.01)), np.arange(0, 1.0001, 0.01))],
        [("off", np.arange(100.0), np.arange(0, 1.0, 0.01) + 0.005)],
    ])
    loaded = DataLoader.load_mf4(str(path))
    out = roundtrip(loaded, tmp_path / "transport")
    table = out[0].attrs["sample_origin"]
    sent = loaded[0].attrs["sample_origin"]
    assert type(table) is SampleOriginTable
    assert table.policy == sent.policy == "shared-rate-snap-v2"
    assert table.axis_length == sent.axis_length == len(out[0])
    assert set(table.channels) == set(sent.channels) == {"ref", "off"}
    assert table.channels["ref"].slots is None
    got = table.channels["off"]
    want = sent.channels["off"]
    for name in ("slots", "offset_s"):
        left, right = getattr(want, name), getattr(got, name)
        assert right.dtype == left.dtype
        assert right.shape == left.shape
        assert not right.flags.writeable
        np.testing.assert_array_equal(left, right)


def test_mf4_sample_origin_budget_refuses_before_allocation(tmp_path):
    """The origin bytes are charged with the shared-axis table (spec §5.1)."""
    from types import SimpleNamespace

    from asammdf.blocks import v4_constants as c

    from mf4_analyzer.io.import_limits import (
        ImportBudget, ImportLimits, ImportResourceError,
    )
    from mf4_analyzer.io.mdf_reader import _reserve_shared_output

    def channel(*, master):
        return SimpleNamespace(
            data_type=0,
            channel_type=c.CHANNEL_TYPE_MASTER if master else 0,
            sync_type=c.SYNC_TYPE_TIME if master else 0,
        )

    def group(cycles, signals):
        return SimpleNamespace(
            channels=[channel(master=True), *[channel(master=False) for _ in range(signals)]],
            channel_dependencies=[None] * (signals + 1),
            channel_group=SimpleNamespace(cycles_nr=cycles),
        )

    mdf = SimpleNamespace(groups=[group(1000, 2), group(400, 3)])
    table = 1000 * (5 + 1) * 8 * 3
    origin = (2 * 1000 + 3 * 400) * 2 * 4
    budget = ImportBudget(ImportLimits(max_memory_bytes=table + origin))
    _reserve_shared_output(mdf, budget)
    assert budget.used_bytes == table + origin

    tight = ImportBudget(ImportLimits(max_memory_bytes=table + origin - 1))
    with pytest.raises(ImportResourceError) as caught:
        _reserve_shared_output(mdf, tight)
    assert tight.used_bytes == table
    assert caught.value.phase == "mdf_shared_axis"


def test_head_hdf_transfer_estimate_covers_disk_and_frame_reconstruction(tmp_path):
    from mf4_analyzer.io.import_transport import ImportTransportLimitError, float_frame_transfer_bounds
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.head_hdf_factory import write_head_hdf

    source = write_head_hdf(tmp_path / "split.hdf", n_scans=1024, channels=[
        dict(name="Ax", factor=4, samples=np.arange(4096.), quantity="acceleration",
             unit="m/s^2", calibration=1.0),
        dict(name="Speed", factor=1, samples=np.arange(1024.) + 1., quantity="speed of rotation",
             unit="deg/s", calibration=1.0),
    ])
    groups = DataLoader.load_hdf(source)
    arrays = [array for group in groups for array in group["data"]._iter_column_arrays()]
    nbytes = sum(array.nbytes for array in arrays)
    disk, numeric, _write, _manifest = float_frame_transfer_bounds(
        nbytes, len(arrays), max(array.nbytes for array in arrays),
    )
    assert numeric == 2 * nbytes
    store = tmp_path / "transport"
    request_id = "b" * 32
    write_import_result(groups, store, request_id=request_id, max_bytes=numeric)
    assert sum(path.stat().st_size for path in store.iterdir()) <= disk
    with pytest.raises(ImportTransportLimitError):
        read_import_result(store, request_id=request_id, max_bytes=numeric - 1)
    restored = read_import_result(store, request_id=request_id, max_bytes=numeric)
    np.testing.assert_array_equal(restored[0]["data"]["SP (rpm-injected)"],
                                  groups[0]["data"]["SP (rpm-injected)"])


def test_can_log_summary_round_trip(tmp_path):
    """The scan summary crosses the broker as dict + ndarray (plan T3)."""
    from mf4_analyzer.io.can_columns import CanFrameColumns, CanLogSummary, summarize_columns
    from tests._helpers.blf_factory import make_sampled_can_frames

    frames = make_sampled_can_frames(rare_id=0x100)
    columns = CanFrameColumns.from_frames(
        frames, channels=[k % 3 for k in range(len(frames))], warnings=("w1",))
    summary = summarize_columns(columns, fingerprint=(123, 456))
    back = CanLogSummary.from_transport(roundtrip(summary.to_transport(), tmp_path / "s"))
    assert back.total_frames == summary.total_frames
    assert back.fingerprint == (123, 456)
    assert back.payload_bytes == summary.payload_bytes > 0
    assert back.warnings == summary.warnings
    assert back.channel_id_overlap == summary.channel_id_overlap
    np.testing.assert_array_equal(back.id_values, summary.id_values)
    np.testing.assert_array_equal(back.id_counts, summary.id_counts)
    for name in ("statistical", "discovery"):
        assert list(getattr(back, name)) == list(getattr(summary, name))


def test_can_log_summary_rejects_malformed_transport():
    from mf4_analyzer.io.can_columns import CanLogSummary, summarize_columns
    from mf4_analyzer.io.can_columns import CanFrameColumns

    good = summarize_columns(CanFrameColumns.from_frames([(0.0, 1, b"\x01")]),
                             fingerprint=(1, 2)).to_transport()
    for broken in (
        {**good, "schema": 99},
        {**good, "total_frames": 5},
        {**good, "id_values": [1]},
        {**good, "statistical": {**good["statistical"], "payload": b"\x01"}},
        {**good, "fingerprint": [1]},
        {**good, "payload_bytes": "1"},
        "not a dict",
    ):
        with pytest.raises(ValueError):
            CanLogSummary.from_transport(broken)


def test_packed_result_handles_wwt_frames_records_and_bytes(tmp_path):
    from tests._helpers import wwt_factory

    source = wwt_factory.channel_xy_with_auxiliaries(tmp_path / "frames.wwt")
    document = DataLoader.load_wwt_document(source)
    readonly = np.arange(20, dtype=">i4")[::2]
    readonly.setflags(write=False)
    frames = [pd.DataFrame({"ax": [1., 2.]}), pd.DataFrame({"other": [3., 4., 5.]})]
    arrays = [np.array(42), np.asfortranarray(np.arange(12).reshape(3, 4)), readonly]
    value = (document, frames, arrays, b"\x00\xff")
    directory = tmp_path / "result"
    write_import_result(value, directory, request_id="packed", max_bytes=BUDGET, packed_arrays=True)
    assert sorted(path.name.split("-", 1)[-1] for path in directory.iterdir()) == [
        "arrays.bin", "bytes.bin", "manifest.json",
    ]
    result = read_import_result(directory, request_id="packed", max_bytes=BUDGET)
    assert_same(value, result)
    assert result[0].document.records is result[0].groups[0]["source_metadata"]["wwt_record_store"]
    assert result[2][1].flags.f_contiguous


def test_non_mdf_broker_packs_result_arrays(tmp_path, monkeypatch, caplog):
    import logging
    from mf4_analyzer.io.import_process import IMPORT_TIMINGS_ENV, run_import

    source = tmp_path / "result.csv"
    source.write_text("Time,A,B\n0,1,2\n1,3,4\n")
    monkeypatch.setenv(IMPORT_TIMINGS_ENV, "1")
    with caplog.at_level(logging.INFO, logger="mf4_analyzer.io.import_process"):
        frame, _, _ = run_import("load_csv", source)
    assert frame["B"].tolist() == [2., 4.]
    timing = next(record.message for record in caplog.records if record.message.startswith("Import timing"))
    assert "output_files=2 " in timing  # Manifest plus one array sidecar.


@pytest.mark.parametrize("packed", [False, True])
def test_array_payload_bytes_match_numpy_save(tmp_path, packed):
    import hashlib
    import io

    values = [np.array([[True, False]]), np.arange(18, dtype=np.uint8).reshape(3, 6)[:, ::-2],
              np.arange(12, dtype="<f4").reshape(3, 4),
              np.asfortranarray(np.arange(12, dtype=">f8").reshape(3, 4)),
              np.array(13, dtype=">i4"), np.empty((0, 3)), np.datetime64("2026-12-10")]
    directory = tmp_path / "written"
    path = write_import_result(values, directory, request_id="golden", max_bytes=BUDGET,
                               packed_arrays=packed)
    manifest = json.loads(path.read_text())
    for expected, spec in zip(values, manifest["files"], strict=True):
        original = io.BytesIO()
        np.save(original, np.asarray(expected), allow_pickle=False)
        size, offset = spec["size"], spec.get("offset", 0)
        with (directory / spec["path"]).open("rb") as stream:
            stream.seek(offset)
            actual = stream.read(size)
        assert actual == original.getvalue()
        assert spec["sha256"] == hashlib.sha256(actual).hexdigest()
    result = read_import_result(directory, request_id="golden", max_bytes=BUDGET)
    assert_same(values, result)


def test_writer_drains_oldest_checksum_before_queuing_over_budget(tmp_path, monkeypatch):
    from concurrent.futures import Future
    from mf4_analyzer.io import import_transport

    events = []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            events.append("wait")
            return super().result(timeout)

    class Pool:
        def submit(self, fn, *args):
            events.append("submit")
            future = ObservedFuture()
            future.set_result(fn(*args))
            return future

    monkeypatch.setattr(import_transport, "_HASH_IN_FLIGHT", 256)
    monkeypatch.setattr(import_transport, "_HASH_INLINE_LIMIT", 0)
    monkeypatch.setattr(import_transport, "_hash_pool", Pool)
    write_import_result([np.zeros(64, dtype=np.uint8), np.ones(64, dtype=np.uint8)], tmp_path,
                        request_id="limit", max_bytes=BUDGET, packed_arrays=True)
    assert events[:3] == ["submit", "wait", "submit"]


@pytest.mark.parametrize("packed", [False, True])
def test_equal_content_is_stored_once_but_copy_remains_independent(tmp_path, packed):
    owner = np.arange(36, dtype=">i4").reshape(3, 12)[:, ::3]
    duplicate = owner.copy()
    duplicate.setflags(write=False)
    data = [owner, duplicate, owner, np.asfortranarray(owner), np.int64(0), np.array(0)]
    path = write_import_result(data, tmp_path, request_id="copy", max_bytes=BUDGET,
                               packed_arrays=packed)
    manifest = json.loads(path.read_text())
    assert manifest["version"] == 3
    assert [node["kind"] for node in manifest["nodes"]] == [
        "list", "array", "array_copy", "array", "scalar", "array",
    ]
    assert len(manifest["files"]) == 4
    got = read_import_result(tmp_path, request_id="copy", max_bytes=BUDGET)
    assert_same(data, got)
    assert got[0] is got[2] and got[1] is not got[0]
    assert not np.shares_memory(got[0], got[1])
    got[0][0, 0] = -1
    assert got[1][0, 0] == 0 and not got[1].flags.writeable
    assert got[3].flags.f_contiguous


@pytest.mark.parametrize("edit,message", [
    ("duplicate", "duplicate array file reference"),
    ("no-original", "earlier original array"),
    ("unreachable-original", "unused original array"),
])
def test_array_copy_and_duplicate_reference_validation(tmp_path, edit, message):
    array = np.arange(4.)
    path = write_import_result([array, array.copy()], tmp_path, request_id="copy",
                               max_bytes=BUDGET, packed_arrays=True)
    manifest = json.loads(path.read_text())
    assert manifest["nodes"][2]["kind"] == "array_copy"
    if edit == "duplicate":
        manifest["nodes"][2]["kind"] = "array"
    elif edit == "no-original":
        manifest["nodes"][1] = {"kind": "list", "items": []}
    else:
        manifest["nodes"][0]["items"].pop(0)
    path.write_text(json.dumps(manifest))
    with pytest.raises(ImportTransportError, match=message):
        read_import_result(tmp_path, request_id="copy", max_bytes=BUDGET)


def test_matching_checksum_does_not_merge_distinct_wire_bytes(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_transport

    left = np.zeros(6, dtype=np.float64)
    right = np.full(6, -0., dtype=np.float64)
    monkeypatch.setattr(import_transport, "_array_digest", lambda *args: "f" * 64)
    path = write_import_result([left, right], tmp_path, request_id="collision",
                               max_bytes=BUDGET, packed_arrays=True)
    manifest = json.loads(path.read_text())
    assert len(manifest["files"]) == 2
    got = read_import_result(tmp_path, request_id="collision", max_bytes=BUDGET)
    assert not np.signbit(got[0]).any()
    assert np.signbit(got[1]).all()


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_array_manifests_remain_readable(tmp_path, version):
    import hashlib

    array = np.arange(4, dtype="<i2")
    name = "1" * 32 + ("-0.npy" if version == 1 else "-arrays.bin")
    payload = tmp_path / name
    with payload.open("wb") as stream:
        np.save(stream, array, allow_pickle=False)
    wire = payload.read_bytes()
    spec = {"path": name, "shape": [4], "dtype": "<i2", "kind": "array",
            "nbytes": 8, "size": len(wire), "sha256": hashlib.sha256(wire).hexdigest()}
    if version == 2:
        spec["offset"] = 0
    manifest = {"version": version, "request_id": "legacy", "root": {"ref": 0},
                "files": [spec], "nodes": [{"kind": "array", "file": 0, "writeable": False}]}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    got = read_import_result(tmp_path, request_id="legacy", max_bytes=BUDGET)
    np.testing.assert_array_equal(got, array)
    assert not got.flags.writeable


def test_array_copy_still_charges_the_logical_copy_budget(tmp_path):
    array = np.arange(1024, dtype=np.float64)
    tight_budget = 12_000  # One packed payload and manifest fit, two in memory do not.
    with pytest.raises(ImportTransportLimitError, match="transport byte budget"):
        write_import_result([array, array.copy()], tmp_path, request_id="tight",
                            max_bytes=tight_budget, packed_arrays=True)
    path = write_import_result([array, array.copy()], tmp_path, request_id="tight",
                               max_bytes=BUDGET, packed_arrays=True)
    assert path.is_file()
    with pytest.raises(ImportTransportLimitError, match="numeric budget"):
        read_import_result(tmp_path, request_id="tight", max_bytes=tight_budget)


def _token_by_token(manifest):
    """The manifest bytes as the former pure-Python encoder produced them."""
    return "".join(json.JSONEncoder(ensure_ascii=True, allow_nan=False,
                                    separators=(",", ":")).iterencode(manifest))


# What encode() can leave in a node: JSON scalars, escaped text, tagged floats.
_MANIFEST_VALUES = (
    None, True, False, 0, -1, 1 << 255, -(1 << 255), 0.0, -0.0, .1, 1e22, 1e-7, 5e-324,
    1.7976931348623157e308, {"float": "nan"}, {"float": "-inf"}, "", "方向盘扭矩 N·m °C",
    "\U0001f600 \u2028\x00\x1f\x7f\"\\/", "\ud800", {"path": "测量/文件.mf4"}, [], {}, {"ref": 3},
)


@pytest.mark.parametrize("count", [0, 1, 511, 512, 513])
def test_manifest_batches_match_the_token_encoder(count):
    from mf4_analyzer.io import import_transport as transport

    nodes = [{"kind": "dict", "items": [["通道" + str(i), _MANIFEST_VALUES[i % len(_MANIFEST_VALUES)]]]}
             for i in range(count)]
    files = [{"path": f"{i}.npy", "shape": [i, 2], "writeable": bool(i % 2)} for i in range(count)]
    for root in ({"ref": 0}, "文本", None, 1.5):
        manifest = {"version": 3, "request_id": "请求-1", "root": root, "nodes": nodes, "files": files}
        chunks = list(transport._manifest_chunks(manifest))
        assert "".join(chunks) == _token_by_token(manifest)
        assert all(chunks)


@pytest.mark.parametrize("count", [0, 1, 511, 512, 513])
def test_published_manifest_bytes_match_the_token_encoder(tmp_path, count):
    # The outer list is one node itself, so its children cross the batch edge.
    value = [{"名称": f"通道{i}", "值": [float("nan"), -0.0, 1e-7][i % 3]} for i in range(count - 1)]
    value = value if count else "无节点"
    assert_same(value, roundtrip(value, tmp_path))
    raw = (tmp_path / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    assert len(manifest["nodes"]) == count
    assert raw == _token_by_token(manifest).encode("ascii")


def test_manifest_limit_is_checked_before_the_next_batch(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_transport as transport

    produced = []
    original = transport._manifest_chunks

    def record(manifest):
        for chunk in original(manifest):
            produced.append(len(chunk))
            yield chunk

    monkeypatch.setattr(transport, "_manifest_chunks", record)
    monkeypatch.setattr(transport, "_MAX_MANIFEST", 60_000)
    value = [[i] for i in range(20_000)]
    with pytest.raises(ImportTransportLimitError, match="manifest too large"):
        write_import_result([value, value[:10]], tmp_path, request_id="a", max_bytes=BUDGET)
    assert sum(produced[:-1]) <= 60_000 < sum(produced)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("native", [False, True])
def test_repeated_long_text_is_refused_before_a_batch_is_encoded(tmp_path, monkeypatch, native):
    """One batch is encoded at once, so its text must already be bounded."""
    from mf4_analyzer.io import import_transport as transport
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    unit = "单" * 5000
    if native:
        value = FileData.from_native_store("units.mf4", NativeSignalStore.build(
            "units", [AxisSpec("t", "clk", "time", "s", np.arange(2.))],
            [ChannelSpec(group=0, index=i, original_name=f"通道{i}", axis_id="t",
                         raw=np.arange(2.), unit=unit) for i in range(40)]))
    else:
        value = [unit] * 40
    monkeypatch.setattr(transport, "_MAX_MANIFEST", 100_000)
    monkeypatch.setattr(transport, "_manifest_chunks",
                        lambda manifest: pytest.fail("encoded text that cannot fit"))
    with pytest.raises(ImportTransportLimitError, match="manifest too large"):
        write_import_result(value, tmp_path, request_id="a", max_bytes=BUDGET)
    assert not list(tmp_path.iterdir())


def test_manifest_many_fragments_billed_in_blocks_and_exact_limit_preserved(tmp_path, monkeypatch):
    from mf4_analyzer.io import import_transport as transport

    charges = []
    original = transport._Writer.charge

    def record(writer, **kwargs):
        charges.append(kwargs["disk"])
        return original(writer, **kwargs)

    monkeypatch.setattr(transport._Writer, "charge", record)
    value = [{"通道": i, "unit": "°C"} for i in range(2000)]
    assert roundtrip(value, tmp_path / "ordinary") == value
    payload = (tmp_path / "ordinary" / "manifest.json").read_bytes()
    assert sum(charges) == len(payload)
    assert len(charges) <= 1 + len(payload) // transport._CHUNK
    assert roundtrip(value, tmp_path / "exact", budget=len(payload)) == value
    with pytest.raises(ImportTransportLimitError):
        roundtrip(value, tmp_path / "short", budget=len(payload) - 1)
    assert not list((tmp_path / "short").iterdir())
    monkeypatch.setattr(transport, "_MAX_MANIFEST", len(payload) - 1)
    with pytest.raises(ImportTransportLimitError):
        roundtrip(value, tmp_path / "large")
    assert not list((tmp_path / "large").iterdir())
