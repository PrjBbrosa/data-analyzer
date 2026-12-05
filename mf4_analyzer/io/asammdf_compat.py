"""Verify official asammdf array strides and correct affected releases in memory.

The probe uses synthetic ChannelArrayBlocks before the MDF reader expands any
file array. The reader independently checks each declared layout.
"""
from __future__ import annotations

from functools import cache
import json
from pathlib import Path
from threading import Lock
from typing import Literal

ArrayFactorStatus = Literal["upstream_ok", "corrected", "unavailable"]

_lock = Lock()
_status: ArrayFactorStatus | None = None
_PROBE_CASES = (
    ((2, 3), False, (3, 1)),
    ((800, 1), False, (1, 1)),
    ((8, 9), False, (9, 1)),
    ((2, 3, 4), False, (12, 4, 1)),
    ((2, 3), True, (1, 2)),
)
_METHOD_NAMES = ("get_byte_offset_factors", "get_bit_pos_inval_factors")
_API_ERRORS = (AttributeError, KeyError, TypeError, ValueError)


def _probe(blocks, constants) -> bool:
    correct = True
    for shape, inverse, strides in _PROBE_CASES:
        block = blocks(ca_type=constants.CA_TYPE_ARRAY, dims=len(shape),
                       byte_offset_base=4, invalidation_bit_base=2,
                       **{f"dim_size_{i}": size for i, size in enumerate(shape)})
        if inverse:
            block.flags |= constants.FLAG_CA_INVERSE_LAYOUT
        byte_factors = block.get_byte_offset_factors()
        bit_factors = block.get_bit_pos_inval_factors()
        if (byte_factors != [4 * stride for stride in strides]
                or bit_factors != [2 * stride for stride in strides]):
            correct = False
    return correct


def _factors(block, base, inverse_flag):
    # Adapted from asammdf (LGPL-3.0-or-later, Daniel Hrisca and contributors),
    # issue #1318, commit e79453d6650c9f5d716447bdeac363fe3bb9e9a0.
    if block.flags & inverse_flag:
        order = range(block.dims)
    else:
        order = range(block.dims - 1, -1, -1)
    factors = [0] * block.dims
    for i in order:
        factors[i] = base
        base *= block[f"dim_size_{i}"]
    return factors


def _check_and_correct() -> ArrayFactorStatus:
    from asammdf.blocks import v4_blocks, v4_constants

    try:
        blocks = v4_blocks.ChannelArrayBlock
        if _probe(blocks, v4_constants):
            return "upstream_ok"
        if not all(name in vars(blocks) for name in _METHOD_NAMES):
            return "unavailable"
        originals = {name: vars(blocks)[name] for name in _METHOD_NAMES}
        inverse_flag = v4_constants.FLAG_CA_INVERSE_LAYOUT
    except _API_ERRORS:
        return "unavailable"

    def get_byte_offset_factors(self):
        return _factors(self, self.byte_offset_base, inverse_flag)

    def get_bit_pos_inval_factors(self):
        return _factors(self, self.invalidation_bit_base, inverse_flag)

    verified = False
    installed = []
    try:
        for replacement in (get_byte_offset_factors, get_bit_pos_inval_factors):
            setattr(blocks, replacement.__name__, replacement)
            installed.append(replacement.__name__)
        verified = _probe(blocks, v4_constants)
    except _API_ERRORS:
        return "unavailable"
    finally:
        if not verified:
            for name in installed:
                setattr(blocks, name, originals[name])
    return "corrected" if verified else "unavailable"


def ensure_array_factors() -> ArrayFactorStatus:
    """Return the process-wide result of probing the array stride API."""
    global _status
    with _lock:
        if _status is None:
            _status = _check_and_correct()
        return _status


@cache
def _reviewed_releases():
    path = Path(__file__).with_name("asammdf_reviewed.json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        # Treat absent build data as unreviewed. Strict preflight still fails.
        return {}


def is_reviewed(version):
    return version in _reviewed_releases()


def array_api_warning():
    import asammdf

    return f"asammdf {asammdf.__version__} array stride API needs TraceLab review"


def array_factor_status() -> ArrayFactorStatus | None:
    """Report an already completed probe without triggering one for scalars."""
    with _lock:
        return _status


def preflight(*, strict=False):
    """Report the installed version and probe result, with a strict build mode."""
    import asammdf

    version = asammdf.__version__
    reviewed = is_reviewed(version)
    if strict and not reviewed:
        raise RuntimeError(f"asammdf {version} is absent from the TraceLab review list")
    status = ensure_array_factors()
    if strict and status == "unavailable":
        raise RuntimeError(array_api_warning())
    return {"version": version, "asammdf_reviewed": reviewed, "array_factor_fix": status}
