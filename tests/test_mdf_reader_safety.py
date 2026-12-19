"""Risky native calls always run in a timed, supervised child interpreter."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest


def run_child(code, *args):
    result = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", code, *map(str, args)],
        env={**os.environ, "PYTHONMALLOC": "debug"}, capture_output=True,
        text=True, timeout=45,
    )
    assert result.returncode == 0, f"child exit={result.returncode}\n{result.stdout}\n{result.stderr}"
    return result.stdout


@pytest.mark.parametrize("shape", [(800, 1), (7, 6), (6, 7), (3, 3), (2, 3, 4), (5,)])
@pytest.mark.parametrize("inverse,dtype,cycles,compression", [
    (False, "<f4", 3, 0), (True, "<u2", 1, 0), (False, "<i2", 7, 2),
])
def test_native_array_values_all_coordinates(tmp_path, shape, inverse, dtype, cycles, compression):
    run_child('''
import ast, sys
import numpy as np
from asammdf import MDF
from mf4_analyzer.io.mdf_reader import open_native_mdf
from tests._helpers.mf4_factory import write_array_mf4
path, expected = write_array_mf4(sys.argv[1], ast.literal_eval(sys.argv[2]),
    inverse=sys.argv[3] == 'True', dtype=sys.argv[4], cycles=int(sys.argv[5]),
    compression=int(sys.argv[6]), fragment_size=64)
with open_native_mdf(path, MDF) as mdf:
    group = mdf.groups[0]
    # Red on the old runtime before ANY potentially unsafe read. In-bounds
    # wrong layouts reach the value oracle instead of being missed by bounds.
    for channel in group.channels:
        assert channel.byte_offset + (channel.bit_count + 7)//8 <= group.channel_group.samples_byte_nr, channel.name
    for coord in np.ndindex(expected.shape[1:]):
        name = 'matrix' + ''.join(f'[{i}]' for i in coord)
        sig = mdf.get(name)
        np.testing.assert_array_equal(sig.samples, expected[(slice(None), *coord)], err_msg=name)
        assert sig.unit == 'V'
''', tmp_path / "array.mf4", repr(shape), inverse, dtype, cycles, compression)


def test_native_c_readers_inside_crossing_and_outside_record(tmp_path):
    from mf4_analyzer.io.asammdf_compat import preflight

    if not preflight()["asammdf_reviewed"]:
        pytest.skip("Native reader regression requires a reviewed asammdf release")
    run_child('''
import sys, zlib
from pathlib import Path
from asammdf.blocks import cutils, v4_constants as c
from asammdf.blocks.utils import DataBlockInfo
data = bytes(range(1, 9)); path = Path(sys.argv[1]); path.write_bytes(data)
block = DataBlockInfo(address=0, block_type=c.DT_BLOCK, original_size=8, compressed_size=8, param=0)
for offset, width, expected in [(1,2,b'\\2\\3\\6\\7'), (2,4,b'\\3\\4\\0\\0\\7\\10\\0\\0'), (6,2,b'\\0'*4), (1608,1,b'\\0'*2)]:
    assert cutils.get_channel_raw_bytes(data,4,offset,width) == expected
    (parallel,) = cutils.get_channel_raw_bytes_parallel(data,4,[(offset,width)],1)
    assert parallel == expected
    ((raw,_),) = cutils.get_channel_raw_bytes_complete([block], [(offset,width,-1)], str(path), 2,4,0,0)
    assert raw == expected
    # The complete path also decodes multiple compressed blocks; keep this tiny
    # instead of allocating the production fast-path threshold (200 MiB).
    packed = [zlib.compress(data[:4]), zlib.compress(data[4:])]
    path.write_bytes(b''.join(packed))
    blocks = [DataBlockInfo(address=0, block_type=c.DZ_BLOCK_DEFLATE, original_size=4, compressed_size=len(packed[0]), param=0),
              DataBlockInfo(address=len(packed[0]), block_type=c.DZ_BLOCK_DEFLATE, original_size=4, compressed_size=len(packed[1]), param=0)]
    ((raw,_),) = cutils.get_channel_raw_bytes_complete(blocks, [(offset,width,-1)], str(path), 2,4,0,0)
    assert raw == expected
    path.write_bytes(data)
''', tmp_path / "records.bin")


@pytest.mark.parametrize("field,value", [("byte_offset", -1), ("byte_offset", 9),
    ("bit_count", 65), ("bit_offset", 8), ("pos_invalidation_bit", 8)])
def test_invalid_fixed_channel_rejected_before_native_read(field, value):
    from types import SimpleNamespace
    from mf4_analyzer.io.mdf_reader import MdfSafetyError, _validate_channel
    channel = SimpleNamespace(channel_type=0, byte_offset=0, bit_offset=0,
        bit_count=8, flags=2, pos_invalidation_bit=0, name="bad")
    group = SimpleNamespace(channel_group=SimpleNamespace(samples_byte_nr=8, invalidation_bytes_nr=1))
    setattr(channel, field, value)
    with pytest.raises(MdfSafetyError):
        _validate_channel(group, channel)


def test_virtual_channel_has_no_fixed_record_offset():
    from types import SimpleNamespace
    from asammdf.blocks import v4_constants as c
    from mf4_analyzer.io.mdf_reader import _validate_channel
    _validate_channel(None, SimpleNamespace(channel_type=c.CHANNEL_TYPE_VIRTUAL))


@pytest.mark.parametrize("metadata_only", [True, False])
def test_array_budget_fails_before_expansion_or_get(tmp_path, metadata_only):
    from asammdf import MDF
    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context
    from mf4_analyzer.io.mdf_reader import open_mdf
    from tests._helpers.mf4_factory import write_array_mf4
    path, _ = write_array_mf4(tmp_path / "array.mf4", (7, 6))
    calls = []

    def factory(*args, **kwargs):
        calls.append(kwargs)
        return MDF(*args, **kwargs)

    factory.__module__ = "asammdf.mdf"
    with budget_context(ImportLimits(max_channels=10)):
        with pytest.raises(ImportResourceError):
            open_mdf(path, factory, metadata_only=metadata_only)
    assert calls == [{"add_array_components": False, "process_bus_logging": False}]


@pytest.mark.parametrize("native", [False, True])
def test_mf4_memory_estimate_is_metadata_only_and_bounds_full_result(tmp_path, monkeypatch, native):
    import numpy as np
    from asammdf import MDF
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context
    from mf4_analyzer.io.import_transport import read_import_result, write_import_result
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    # Same-clock channels share a catalog group, while the second group can
    # supply gap timestamps. Values exercise duplicate time and preservation.
    ref_t = [0., 1., 2., 2., 50., 51., 52., 53.]
    path = write_signal_groups_mf4(tmp_path / "estimate.mf4", [
        [("a", np.arange(len(ref_t), dtype=np.int16), ref_t),
         ("b", np.arange(len(ref_t), dtype=np.float64), ref_t)],
        [("c", np.arange(11, dtype=np.float32), np.arange(0., 55., 5.))],
    ])

    def unexpected(*args, **kwargs):
        pytest.fail("metadata estimate must not decode MDF measurement data")

    with monkeypatch.context() as patch, budget_context(ImportLimits(max_memory_bytes=10_500)):
        patch.setattr(MDF, "get", unexpected)
        estimate = DataLoader.estimate_mf4_memory(path, native=native)

    assert estimate["basis"] == ("mf4_native" if native else "mf4_shared")
    assert estimate["version"] == 1
    assert estimate["worker_bytes"] >= estimate["ledger_bytes"] > 10_500
    assert estimate["receive_bytes"] >= estimate["output_bytes"] > 0
    read = DataLoader.load_mf4_native if native else DataLoader.load_mf4
    with budget_context(ImportLimits(max_memory_bytes=estimate["ledger_bytes"])) as ledger:
        value = read(path)
        assert ledger.used_bytes <= estimate["ledger_bytes"]
    output = tmp_path / "transfer"
    output.mkdir()
    request_id = "a" * 32
    write_import_result(value, output, request_id=request_id, max_bytes=estimate["output_bytes"])
    result = read_import_result(output, request_id=request_id, max_bytes=estimate["output_bytes"])
    if native:
        for name in value.channels:
            np.testing.assert_array_equal(result.native_store.channel(name).raw,
                                          value.native_store.channel(name).raw)
    else:
        np.testing.assert_array_equal(result[0].to_numpy(), value[0].to_numpy())
        assert result[1:] == value[1:]


def test_mf4_memory_estimate_excludes_legacy_mdf_even_with_mf4_suffix(tmp_path):
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_single_channel_mdf

    path = write_single_channel_mdf(tmp_path / "legacy.mdf")
    assert DataLoader.estimate_mf4_memory(path) is None
    mislabeled = path.rename(tmp_path / "legacy.mf4")
    assert DataLoader.estimate_mf4_memory(mislabeled) is None
    assert DataLoader.estimate_mf4_memory(mislabeled, native=True) is None


@pytest.mark.parametrize("version,compression", [("4.10", 0), ("4.20", 2)])
def test_native_fragmented_read_keeps_each_record_before_buffer_reuse(tmp_path, version, compression):
    import numpy as np
    from asammdf import MDF, Signal
    from mf4_analyzer.io.mdf_reader import load_native_mdf

    time = np.arange(128, dtype=np.float64) / 1024
    samples = np.arange(time.size) * 3 - 17
    invalid = np.arange(time.size) % 11 == 3
    path = tmp_path / "split.mf4"
    with MDF(version=version) as mdf:
        mdf.append([Signal(samples, time, name="voltage", invalidation_bits=invalid)])
        mdf.save(path, compression=compression)

    def factory(*args, **kwargs):
        mdf = MDF(*args, **kwargs)
        mdf.configure(read_fragment_size=128)
        return mdf

    factory.__module__ = "asammdf.mdf"
    store = load_native_mdf(path, factory, "split-native").native_store
    (channel,) = store.channels()
    np.testing.assert_array_equal(store.axis(channel.axis_id).values, time)
    np.testing.assert_array_equal(channel.raw, samples)
    np.testing.assert_array_equal(channel.validity, invalid)


@pytest.mark.parametrize("open_mode", ["probe", "shared", "native"])
@pytest.mark.parametrize("shape", [(5,), (6, 7)])
def test_unavailable_runtime_checks_each_array_before_expansion(
    tmp_path, monkeypatch, open_mode, shape,
):
    import numpy as np
    from asammdf import MDF
    from asammdf.blocks.v4_blocks import ChannelArrayBlock
    from mf4_analyzer.io import asammdf_compat, mdf_reader
    from tests._helpers.mf4_factory import write_array_mf4

    path, expected = write_array_mf4(tmp_path / "array.mf4", shape)
    events = []

    def uncorrected_byte_factors(block):
        return [block.byte_offset_base * size for size in (block.dim_size_0, 1)] if block.dims == 2 else [block.byte_offset_base]

    def init_probe():
        events.append("probe")
        return "unavailable"

    def factory(*args, **kwargs):
        events.append(kwargs["add_array_components"])
        return MDF(*args, **kwargs)

    factory.__module__ = "asammdf.mdf"
    monkeypatch.setattr(asammdf_compat, "ensure_array_factors", init_probe)
    monkeypatch.setattr(ChannelArrayBlock, "get_byte_offset_factors", uncorrected_byte_factors)

    def open_file():
        if open_mode == "native":
            return mdf_reader.open_native_mdf(path, factory)
        return mdf_reader.open_mdf(path, factory, metadata_only=open_mode == "probe")

    if len(shape) == 2:
        with pytest.raises(mdf_reader.MdfSafetyError, match="incorrect array strides.*needs TraceLab review"):
            open_file()
        assert events == [False, "probe"]
    else:
        with open_file() as mdf:
            np.testing.assert_array_equal(mdf.get("matrix[4]").samples, expected[:, 4])
        assert events[:3] == [False, "probe", True]


@pytest.mark.parametrize("version", ["2.14", "3.30"])
def test_legacy_mdf_load_and_metadata_keep_identity(tmp_path, version):
    import numpy as np
    from asammdf import MDF, Signal
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
    path = tmp_path / "legacy.mdf"
    with MDF(version=version) as mdf:
        mdf.append([Signal(np.array([1., 2., 3.]), np.array([0., 1., 2.]), name="sig", unit="V")])
        mdf.save(path, overwrite=True)
    frame, channels, units = DataLoader.load_mf4(path)
    np.testing.assert_array_equal(frame["sig"], [1., 2., 3.])
    assert channels == ["Time", "sig"]
    assert units["sig"] == "V"
    adapter = SourceAdapterRegistry.default().adapter_for(str(path))
    probe, = adapter.probe_sources(str(path))
    loaded, = adapter.load_sources(str(path))
    assert probe.source_id == loaded.source_id


def test_array_metadata_and_loader_values_share_physical_identity(tmp_path):
    run_child('''
import sys
import numpy as np
from mf4_analyzer.io.loader import DataLoader
from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
from tests._helpers.mf4_factory import write_array_mf4
path, expected = write_array_mf4(sys.argv[1], (2,3,4))
adapter = SourceAdapterRegistry.default().adapter_for(str(path))
probe, = adapter.probe_sources(str(path))
frame, channels, units = DataLoader.load_mf4(path)
for coord in np.ndindex(expected.shape[1:]):
    name = 'matrix' + ''.join(f'[{i}]' for i in coord)
    np.testing.assert_array_equal(frame[name], expected[(slice(None), *coord)])
    assert units[name] == probe.units[name] == 'V'
    assert tuple(frame.attrs['source_metadata']['channel_metadata'][name]['physical_occurrence']) == tuple(probe.metadata['channel_metadata'][name]['physical_occurrence'])
''', tmp_path / "array.mf4")


def test_array_probe_never_reads_samples(tmp_path, monkeypatch):
    from asammdf import MDF
    from asammdf.blocks.mdf_v4 import MDF4
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
    from tests._helpers.mf4_factory import write_array_mf4
    path, _ = write_array_mf4(tmp_path / "metadata.mf4", (6, 7))

    def forbidden(*args, **kwargs):
        pytest.fail("metadata probe read sample data")

    monkeypatch.setattr(MDF, "get", forbidden)
    monkeypatch.setattr(MDF4, "get", forbidden)
    probe, = SourceAdapterRegistry.default().probe_sources(path)
    assert len([name for name in probe.channel_names if name.startswith("matrix[")]) == 42


@pytest.mark.parametrize("metadata_only", [True, False])
@pytest.mark.parametrize("defect", ["channel", "block", "coverage", "invalidation"])
def test_bad_metadata_fails_before_get_and_closes(tmp_path, monkeypatch, metadata_only, defect):
    from asammdf import MDF
    from mf4_analyzer.io.mdf_reader import MdfSafetyError, open_mdf
    from tests._helpers.mf4_factory import write_single_channel_mf4
    path = write_single_channel_mf4(tmp_path / "bad.mf4")
    opened = []
    closed = []
    original_close = MDF.close

    def factory(*args, **kwargs):
        mdf = MDF(*args, **kwargs)
        opened.append(mdf)
        group = mdf.groups[0]
        if defect == "channel":
            group.channels[1].byte_offset = 1608
        elif defect == "block":
            group.data_blocks[0].address = mdf._mdf.file_limit + 1
        elif defect == "coverage":
            group.channel_group.cycles_nr += 100
        else:
            group.channels[1].flags |= 2
            group.channels[1].pos_invalidation_bit = 100
        return mdf

    def close(mdf):
        # __del__ also calls close. Never resurrect an object being finalized.
        closed.append(id(mdf))
        original_close(mdf)

    def forbidden(*args, **kwargs):
        pytest.fail("native get entered before layout validation")

    factory.__module__ = "asammdf.mdf"
    monkeypatch.setattr(MDF, "get", forbidden)
    monkeypatch.setattr(MDF, "close", close)
    with pytest.raises(MdfSafetyError):
        open_mdf(path, factory, metadata_only=metadata_only)
    assert opened and id(opened[0]) in closed


def test_full_load_reserves_alignment_before_native_get(tmp_path, monkeypatch):
    from asammdf import MDF
    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context
    from mf4_analyzer.io.mdf_reader import open_mdf
    from tests._helpers.mf4_factory import write_single_channel_mf4
    path = write_single_channel_mf4(tmp_path / "budget.mf4", samples=range(1000), timestamps=range(1000))
    # Metadata and raw buffers fit; conversion/alignment/frame copies do not.
    with budget_context(ImportLimits(max_memory_bytes=60_000)):
        with pytest.raises(ImportResourceError, match="alignment"):
            open_mdf(path, MDF)


def test_text_to_value_switch_reserves_shared_column_and_sample_origin(tmp_path):
    from asammdf import MDF
    from mf4_analyzer.io.import_limits import ImportBudget, ImportLimits, ImportResourceError
    from mf4_analyzer.io.mdf_reader import _reserve_shared_output
    from tests._helpers.mf4_factory import write_text_to_value_mf4

    path = write_text_to_value_mf4(tmp_path / "switch.mf4")
    table = 4 * 3 * 8 * 3  # Four rows, Time + torque + gear, three float64 copies.
    origin = 4 * 2 * 8  # An int32 slot and float32 offset per signal sample.
    with MDF(path) as mdf:
        for required in (table, table + origin):
            tight = ImportBudget(ImportLimits(max_memory_bytes=required - 1))
            with pytest.raises(ImportResourceError) as caught:
                _reserve_shared_output(mdf, tight)
            assert caught.value.requested_bytes == required

        exact = ImportBudget(ImportLimits(max_memory_bytes=table + origin))
        _reserve_shared_output(mdf, exact)
        assert exact.used_bytes == table + origin


def test_first_envelope_uses_c_without_importing_reader_then_can_open_mf4(tmp_path):
    run_child('''
import sys
from pathlib import Path
import numpy as np
from mf4_analyzer.signal import _envelope_cutils as ec

t = np.arange(4096, dtype=float)
y = np.sin(t)
kw = dict(xlim=(0, 4095), pixel_width=100, is_monotonic=True)
calls = []
def observe(frame, event, fn):
    if event == 'c_call' and fn.__name__ == 'positions':
        calls.append(fn)
sys.setprofile(observe)
first = ec.positions_envelope(t, y, **kw)
sys.setprofile(None)
assert 'asammdf' not in sys.modules and 'pandas' not in sys.modules, 'heavy import'
assert calls == [ec._load_cutils().positions]

from asammdf import MDF
from asammdf.blocks import cutils
from mf4_analyzer.io.mdf_reader import open_native_mdf
from tests._helpers.mf4_factory import write_single_channel_mf4
assert ec._load_cutils() is cutils
np.testing.assert_array_equal(first, ec.positions_envelope(t, y, **kw))
np.testing.assert_array_equal(first, ec.build_envelope(t, y, **kw))
path = write_single_channel_mf4(Path(sys.argv[1]), timestamps=t, samples=y)
with open_native_mdf(path, MDF) as mdf:
    signal = mdf.get('sig')
    np.testing.assert_array_equal(signal.timestamps, t)
    np.testing.assert_array_equal(signal.samples, y)
''', tmp_path / 'after_envelope.mf4')


@pytest.mark.parametrize("broken", [False, True])
def test_missing_or_broken_envelope_extension_falls_back_once(tmp_path, broken):
    run_child('''
import io, logging, sys
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
import numpy as np
from mf4_analyzer.signal import _envelope_cutils as ec

# Broken binary or only a look-alike filename in a shadow package.
package = Path(sys.argv[1]) / 'asammdf'
blocks = package / 'blocks'
blocks.mkdir(parents=True)
(package / '__init__.py').write_text("raise AssertionError('imported package')")
name = 'cutils' if sys.argv[2] == 'True' else 'cutils_extra'
(blocks / (name + EXTENSION_SUFFIXES[0])).touch()
sys.path.insert(0, sys.argv[1])
stream = io.StringIO()
ec._log.addHandler(logging.StreamHandler(stream))
ec._log.setLevel(logging.INFO)
t = np.arange(4096, dtype=float)
kw = dict(xlim=(0, 4095), pixel_width=100, is_monotonic=True)
for _ in range(2):
    np.testing.assert_array_equal(ec.positions_envelope(t, t, **kw),
                                  ec.build_envelope(t, t, **kw))
assert stream.getvalue().count('c_unavailable') == 1
''', tmp_path, broken)
