"""Verify official asammdf array strides and correct affected releases in memory.

The probe uses synthetic ChannelArrayBlocks before the MDF reader expands any
file array. The reader independently checks each declared layout.

In the import child, a reviewed release also stops deep-copying the conversion
and source of an array's channel for every element.
"""
from __future__ import annotations

import copy
from functools import cache
import json
import logging
import os
from pathlib import Path
from threading import Lock
from typing import Literal

ArrayFactorStatus = Literal["upstream_ok", "corrected", "unavailable"]

logger = logging.getLogger(__name__)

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


# Every member of asammdf's Channel, reviewed for 8.8.35. All hold immutable
# values except three: ``display_names`` is a dict filled in place, so each copy
# gets its own; ``conversion`` and ``source`` are blocks that reading never
# changes, and that asammdf itself already shares between ordinary channels. (A
# conversion's lookup cache is rebuilt only from its own table.) ``axes``,
# ``conversions`` and ``units`` stay None. A release that adds a member falls
# back to deepcopy until this list is reviewed again.
_CHANNEL_MEMBERS = frozenset("""
    address attachment attachment_addr attachment_nr axes bit_count bit_offset
    block_len byte_offset channel_type comment comment_addr component_addr
    conversion conversion_addr conversions data_block_addr data_type
    default_X_cg_addr default_X_ch_addr default_X_dg_addr display_names dtype_fmt
    fast_path flags id links_nr lower_ext_limit lower_limit max_raw_value
    min_raw_value name name_addr next_ch_addr pos_invalidation_bit precision
    reserved0 reserved1 source source_addr standard_C_size sync_type unit
    unit_addr units upper_ext_limit upper_limit
""".split())


def _share_channel_blocks():
    """Copy an array channel per element without duplicating what it refers to.

    asammdf calls ``deepcopy`` on a Channel in two places: expanding an array,
    and reading a channel whose offset is beyond the record. Both then assign
    only plain members of the copy (offset, invalidation bit, name).
    """
    import asammdf
    from asammdf.blocks import mdf_v4

    # Other users of asammdf in this program also write and edit files, which
    # this review does not cover. Only the broker's import child sets this.
    if os.environ.get("TRACELAB_IMPORT_CHILD") != "1" or not is_reviewed(asammdf.__version__):
        return
    try:
        channel_type = mdf_v4.Channel
        proven = (mdf_v4.deepcopy is copy.deepcopy
                  and frozenset(channel_type.__slots__) == _CHANNEL_MEMBERS
                  and not hasattr(channel_type(), "__dict__"))
    except _API_ERRORS:
        proven = False
    if not proven:
        logger.warning("asammdf %s Channel differs from the reviewed layout; "
                       "arrays are expanded with full copies", asammdf.__version__)
        return

    def copy_block(value):
        if type(value) is not channel_type:
            return copy.deepcopy(value)
        duplicate = copy.copy(value)
        duplicate.display_names = dict(value.display_names)
        return duplicate

    mdf_v4.deepcopy = copy_block


def ensure_array_factors() -> ArrayFactorStatus:
    """Return the process-wide result of probing the array stride API."""
    global _status
    with _lock:
        if _status is None:
            _status = _check_and_correct()
            if _status != "unavailable":
                _share_channel_blocks()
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
