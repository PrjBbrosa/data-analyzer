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
