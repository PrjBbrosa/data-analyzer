#!/usr/bin/env python3
"""Compare fixed-record MDF4 arrays with the supervised native import.

Run with the project Python and the W04/yaundi files as positional arguments.
Use asammdf for block metadata only. The expected values come from the original
uncompressed record bytes, independently of array expansion and channel reads.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def read_oracle(path):
    import numpy as np
    from asammdf import MDF
    from asammdf.blocks import v4_constants as c
    from asammdf.blocks.v4_blocks import ChannelArrayBlock

    byte_orders = {
        c.DATA_TYPE_UNSIGNED_INTEL: "<u", c.DATA_TYPE_UNSIGNED_MOTOROLA: ">u",
        c.DATA_TYPE_SIGNED_INTEL: "<i", c.DATA_TYPE_SIGNED_MOTOROLA: ">i",
        c.DATA_TYPE_REAL_INTEL: "<f", c.DATA_TYPE_REAL_MOTOROLA: ">f",
    }
    expected = {}
    with Path(path).open("rb") as stream, MDF(
        path, add_array_components=False, process_bus_logging=False,
    ) as mdf:
        if not str(mdf.version).startswith("4"):
            raise ValueError("The oracle requires an MDF4 file")
        for group_index, group in enumerate(mdf.groups):
            records = None
            for channel, dependencies in zip(group.channels, group.channel_dependencies, strict=True):
                arrays = [ca for ca in (dependencies or ())
                          if isinstance(ca, ChannelArrayBlock) and ca.dims > 1]
                for ca in arrays:
                    if records is None:
                        records, record_size = _fixed_records(stream, group, c)
                    if channel.bit_offset or channel.bit_count not in {8, 16, 32, 64}:
                        raise ValueError(f"Non-byte-aligned array element: {channel.name}")
                    dtype = np.dtype(byte_orders[channel.data_type] + str(channel.bit_count // 8))
                    shape = tuple(ca[f"dim_size_{axis}"] for axis in range(ca.dims))
                    order = "F" if ca.flags & c.FLAG_CA_INVERSE_LAYOUT else "C"
                    for coordinate in np.ndindex(shape):
                        element = np.ravel_multi_index(coordinate, shape, order=order)
                        offset = channel.byte_offset + int(element) * ca.byte_offset_base
                        if not 0 <= offset <= record_size - dtype.itemsize:
                            raise ValueError(f"Array element outside record: {channel.name}{coordinate}")
                        key = group_index, (channel.name,), coordinate
                        if key in expected:
                            raise ValueError(f"Ambiguous source coordinate: {key}")
                        expected[key] = np.ndarray(
                            (group.channel_group.cycles_nr,), dtype=dtype, buffer=records,
                            offset=offset, strides=(record_size,),
                        )
    if not expected:
        raise ValueError(f"No multidimensional array channels found in {path}")
    return expected


def _fixed_records(stream, group, constants):
    if not group.sorted or group.uses_ld:
        raise ValueError("The oracle supports sorted, row-stored MDF4 record blocks")
    record_size = group.channel_group.samples_byte_nr + group.channel_group.invalidation_bytes_nr
    chunks = []
    for block in group.data_blocks:
        if block.block_type != constants.DT_BLOCK or block.location != constants.LOCATION_ORIGINAL_FILE:
            raise ValueError("The oracle requires uncompressed DT blocks from the original file")
        size = block.original_size if block.block_limit is None else block.block_limit
        stream.seek(block.address)
        data = stream.read(size)
        if len(data) != size:
            raise ValueError("Truncated record block")
        chunks.append(data)
    records = b"".join(chunks)
    if len(records) < record_size * group.channel_group.cycles_nr:
        raise ValueError("Incomplete fixed records")
    return records, record_size


def compare_source(source, expected):
    import numpy as np

    arrays = {}
    for record in source.native_store.channels():
        physical = record.physical_key
        key = physical.group, physical.parent, physical.coordinates
        if key in expected:
            if key in arrays:
                raise ValueError(f"Ambiguous imported coordinate: {key}")
            arrays[key] = record.raw
    count = 0
    for key, values in expected.items():
        np.testing.assert_array_equal(arrays[key], values, err_msg=str(key))
        count += values.size
    return count


def main():
    from mf4_analyzer.io.import_process import run_import

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.paths:
        expected = read_oracle(path)
        source = run_import("load_mf4_native", path)
        try:
            count = compare_source(source, expected)
        finally:
            source.close_source()
        print(f"{path.name}: {len(expected)} coordinates, {count} raw values matched")


if __name__ == "__main__":
    main()
