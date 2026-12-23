from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys

import pytest

from mf4_analyzer.io import asammdf_compat as compat


@pytest.fixture
def array_class(monkeypatch):
    from asammdf.blocks.v4_blocks import ChannelArrayBlock

    monkeypatch.setattr(compat, "_status", None)
    for name in ("get_byte_offset_factors", "get_bit_pos_inval_factors"):
        monkeypatch.setattr(ChannelArrayBlock, name, getattr(ChannelArrayBlock, name))
    return ChannelArrayBlock


def array_block(array_class, shape, inverse):
    from asammdf.blocks import v4_constants as c

    block = array_class(ca_type=c.CA_TYPE_ARRAY, dims=len(shape), byte_offset_base=4,
                        invalidation_bit_base=2,
                        **{f"dim_size_{i}": size for i, size in enumerate(shape)})
    if inverse:
        block.flags |= c.FLAG_CA_INVERSE_LAYOUT
    return block


@pytest.mark.parametrize("shape,inverse,strides", [
    ((2, 3), False, [3, 1]),
    ((800, 1), False, [1, 1]),
    ((8, 9), False, [9, 1]),
    ((2, 3, 4), False, [12, 4, 1]),
    ((2, 3), True, [1, 2]),
])
def test_array_factors_match_layout(array_class, shape, inverse, strides):
    assert compat.ensure_array_factors() in {"corrected", "upstream_ok"}
    block = array_block(array_class, shape, inverse)
    assert block.get_byte_offset_factors() == [4 * stride for stride in strides]
    assert block.get_bit_pos_inval_factors() == [2 * stride for stride in strides]


def test_correct_upstream_methods_are_left_in_place(array_class, monkeypatch):
    from math import prod
    from asammdf.blocks import v4_constants as c

    def factors(block, base):
        shape = [block[f"dim_size_{i}"] for i in range(block.dims)]
        return [base * prod(shape[:i] if block.flags & c.FLAG_CA_INVERSE_LAYOUT
                            else shape[i + 1:]) for i in range(block.dims)]

    def byte_offsets(block):
        return factors(block, block.byte_offset_base)

    def invalidation_bits(block):
        return factors(block, block.invalidation_bit_base)

    monkeypatch.setattr(array_class, "get_byte_offset_factors", byte_offsets)
    monkeypatch.setattr(array_class, "get_bit_pos_inval_factors", invalidation_bits)
    assert compat.ensure_array_factors() == "upstream_ok"
    assert array_class.get_byte_offset_factors is byte_offsets
    assert array_class.get_bit_pos_inval_factors is invalidation_bits


@pytest.mark.parametrize("change", ["missing", "signature", "failed_retest"])
def test_unavailable_keeps_original_methods(array_class, monkeypatch, change):
    if change == "missing":
        monkeypatch.delattr(array_class, "get_bit_pos_inval_factors")
    elif change == "signature":
        def invalidation_bits(block, layout):
            return []
        monkeypatch.setattr(array_class, "get_bit_pos_inval_factors", invalidation_bits)
    else:
        def wrong_factors(*args):
            return []
        monkeypatch.setattr(array_class, "get_byte_offset_factors", wrong_factors)
        monkeypatch.setattr(compat, "_factors", wrong_factors)
    byte_offsets = array_class.get_byte_offset_factors
    invalidation_bits = getattr(array_class, "get_bit_pos_inval_factors", None)
    assert compat.ensure_array_factors() == "unavailable"
    assert array_class.get_byte_offset_factors is byte_offsets
    assert getattr(array_class, "get_bit_pos_inval_factors", None) is invalidation_bits


def test_parallel_calls_patch_and_probe_once(array_class, monkeypatch):
    seen = []
    original = compat._probe

    def record(*args):
        seen.append(None)
        return original(*args)

    monkeypatch.setattr(compat, "_probe", record)
    monkeypatch.setattr(array_class, "get_byte_offset_factors", lambda block: [])
    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(lambda _: compat.ensure_array_factors(), range(24)))
    assert statuses == ["corrected"] * 24
    assert compat.ensure_array_factors() == "corrected"
    assert len(seen) == 2


def test_import_of_compat_does_not_load_asammdf():
    subprocess.run([sys.executable, "-c", """
import sys
from mf4_analyzer.io import asammdf_compat
assert not any(name == 'asammdf' or name.startswith('asammdf.') for name in sys.modules)
"""], check=True, timeout=15)


def test_reviewed_version_is_required_only_in_strict_mode(monkeypatch):
    import asammdf

    monkeypatch.setattr(asammdf, "__version__", "0.0.0")
    monkeypatch.setattr(compat, "ensure_array_factors", lambda: "corrected")
    assert compat.preflight() == {
        "version": "0.0.0", "asammdf_reviewed": False, "array_factor_fix": "corrected",
    }
    with pytest.raises(RuntimeError, match="absent from the TraceLab review list"):
        compat.preflight(strict=True)


def test_strict_preflight_rejects_unavailable_probe(monkeypatch):
    monkeypatch.setattr(compat, "is_reviewed", lambda version: True)
    monkeypatch.setattr(compat, "ensure_array_factors", lambda: "unavailable")
    with pytest.raises(RuntimeError, match="array stride API needs TraceLab review"):
        compat.preflight(strict=True)


def test_project_pin_matches_the_reviewed_reader():
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    pin, = (line for line in requirements.read_text(encoding="utf-8").splitlines()
            if line.startswith("asammdf=="))
    result = compat.preflight(strict=True)
    assert pin == f"asammdf=={result['version']}"


@pytest.fixture
def array_reader(array_class, monkeypatch):
    """Run the array check as the import child does; undo the patch afterwards."""
    from asammdf.blocks import mdf_v4

    monkeypatch.setenv("TRACELAB_IMPORT_CHILD", "1")
    monkeypatch.setattr(mdf_v4, "deepcopy", mdf_v4.deepcopy)
    return mdf_v4


def _write_array_with_metadata(path):
    import numpy as np
    from asammdf import MDF, Signal
    from asammdf.blocks import v4_blocks

    shape = (2, 3)
    values = np.arange(24, dtype="<i2").reshape((4, *shape))
    samples = np.zeros(4, dtype=[("矩阵", "<i2", shape)])
    samples["矩阵"] = values
    with MDF(version="4.10") as mdf:
        mdf.append([Signal(samples, timestamps=np.arange(4.), name="矩阵", unit="N·m")])
        channel = mdf.groups[0].channels[1]
        channel.conversion = v4_blocks.ChannelConversion(conversion_type=1, a=.5, b=-2.)
        channel.display_names = {"显示名": "display"}
        channel.source = v4_blocks.SourceInformation()
        channel.source.name, channel.source.path = "ECU", "XCP"
        channel.pos_invalidation_bit = 3
        mdf.groups[0].channel_dependencies[1][0].invalidation_bit_base = 2
        mdf.save(path, overwrite=True)
    return values


def _open_expanded(path):
    from asammdf import MDF

    return MDF(path, add_array_components=True, process_bus_logging=False)


def test_import_child_shares_blocks_with_unchanged_channels(array_reader, tmp_path):
    import numpy as np

    path = tmp_path / "array.mf4"
    values = _write_array_with_metadata(path)
    members = array_reader.Channel.__slots__

    def facts(mdf):
        rows = []
        for channel in mdf.groups[0].channels:
            row = {name: getattr(channel, name, "unset") for name in members}
            for name in ("conversion", "source"):
                block = row[name]
                row[name] = None if block is None else bytes(block)
            rows.append((row, channel.source and (channel.source.name, channel.source.path)))
        return rows

    compat._check_and_correct()  # Strides only, with asammdf's own copy.
    with _open_expanded(path) as mdf:
        expected = facts(mdf)
        assert mdf.groups[0].channels[2].conversion is not mdf.groups[0].channels[1].conversion

    assert compat.ensure_array_factors() in {"corrected", "upstream_ok"}
    with _open_expanded(path) as mdf:
        assert facts(mdf) == expected
        channels = mdf.groups[0].channels
        parent, elements = channels[1], channels[2:]
        assert [c.name for c in elements] == [f"矩阵[{i}][{j}]" for i in range(2) for j in range(3)]
        assert [c.byte_offset - parent.byte_offset for c in elements] == [0, 2, 4, 6, 8, 10]
        assert [c.pos_invalidation_bit for c in elements] == [3, 5, 7, 9, 11, 13]
        assert all(c.conversion is parent.conversion for c in elements)
        for index, element in enumerate(elements):
            signal = mdf.get(element.name)
            np.testing.assert_array_equal(signal.samples, values[:, index // 3, index % 3] * .5 - 2)
            assert signal.unit == "N·m"


def test_changing_one_shared_channel_leaves_the_others_alone(array_reader, tmp_path):
    path = tmp_path / "array.mf4"
    _write_array_with_metadata(path)
    compat.ensure_array_factors()
    with _open_expanded(path) as mdf:
        channels = mdf.groups[0].channels
        first, others = channels[2], [channels[1], *channels[3:]]
        members = array_reader.Channel.__slots__

        def snapshot():
            return [{name: (dict(value) if isinstance(value := getattr(c, name, None), dict) else value)
                     for name in members} for c in others]

        before = snapshot()
        first.display_names["另一个"] = "display"
        for name in members:
            if name != "display_names":
                setattr(first, name, None)
        assert snapshot() == before


def test_channel_copy_keeps_deepcopy_for_other_objects(array_reader):
    compat.ensure_array_factors()
    value = [["nested"]]
    duplicate = array_reader.deepcopy(value)
    assert duplicate == value and duplicate[0] is not value[0]


@pytest.mark.parametrize("change", ["main_process", "unreviewed", "new_member", "strides", "other_copy"])
def test_channel_copy_stays_with_asammdf_when_not_proven(array_reader, monkeypatch, change):
    import asammdf

    if change == "main_process":
        monkeypatch.delenv("TRACELAB_IMPORT_CHILD")
    elif change == "unreviewed":
        monkeypatch.setattr(asammdf, "__version__", "0.0.0")
    elif change == "new_member":
        class Channel(array_reader.Channel):
            __slots__ = ("new_cache",)
        monkeypatch.setattr(array_reader, "Channel", Channel)
    elif change == "strides":
        monkeypatch.setattr(compat, "_check_and_correct", lambda: "unavailable")
    else:
        monkeypatch.setattr(array_reader, "deepcopy", lambda value: value)
    original = array_reader.deepcopy
    compat.ensure_array_factors()
    assert array_reader.deepcopy is original


def test_import_broker_marks_the_child_that_may_share_channel_blocks(array_reader, tmp_path, monkeypatch):
    from mf4_analyzer.io import import_process

    monkeypatch.delenv("TRACELAB_IMPORT_CHILD")
    launched = {}
    monkeypatch.setattr(import_process.subprocess, "Popen",
                        lambda command, **options: launched.update(options["env"]))
    import_process._launch_worker(tmp_path / "request.json", None)
    monkeypatch.setenv("TRACELAB_IMPORT_CHILD", launched["TRACELAB_IMPORT_CHILD"])
    original = array_reader.deepcopy
    compat.ensure_array_factors()
    assert array_reader.deepcopy is not original
