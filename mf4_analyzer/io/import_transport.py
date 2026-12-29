"""Bounded, Qt-neutral import IPC: a manifest graph and numeric sidecars.

Only explicitly supported data types cross this boundary. Object identity is
retained for repeated arrays, containers and WWT records (not arbitrary NumPy
view/base relationships). Numeric buffers never pass through JSON or pickle.

``max_bytes`` caps the manifest plus sidecars, and the unique numeric payload
plus DataFrame construction allowance, independently. Detached reads need at
most twice this allowance for numeric buffers; the broker must reserve that
headroom and supervise RSS. Python/JSON object overhead is additionally bounded
by manifest, item and depth limits, not claimed as an OS memory hard limit.
There are no surviving mmap/file handles: callers may delete the private task
directory immediately after a successful read. Source snapshots, cancellation,
directory lifetime and the application's aggregate resource policy belong to
the broker. One writer owns each private directory; it publishes exactly once.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import fields
import hashlib
import importlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import threading
from typing import Any
import uuid

import numpy as np

from ._can_values import (
    ScaledEventValues, compact_event_values, constant_event_values, is_compact_event_values,
    _MIN_SAMPLES,
)
from .blf_format import LazyZohFrame

__all__ = ["write_import_result", "read_import_result", "ImportTransportError",
           "ImportTransportLimitError"]

_VERSION = 1
_PACKED_VERSION = 2
_CONTENT_COPY_VERSION = 3
_MAX_MANIFEST = 8 * 1024 * 1024
_MAX_ITEMS = 500_000
_MAX_NODES = 100_000
_MAX_FILES = 10_000
_MAX_DEPTH = 64
_MAX_HEADER = 4096
_CHUNK = 64 * 1024
_ARRAY_CHUNK = _CHUNK * 16
_MANIFEST_BATCH = 512
_HASH_INLINE_LIMIT = 2047
_HASH_IN_FLIGHT = 256 * 1024 * 1024
_HASH_POOL_LOCK = threading.Lock()
_hash_executor = None
_FILE_NAME = re.compile(r"[a-f0-9]{32}-(?:[0-9]+\.npy|(?:arrays|bytes)\.bin)\Z")
_DATACLASSES = {
    "WwtRecord": "mf4_analyzer.io.wwt_document",
    "WwtDocument": "mf4_analyzer.io.wwt_document",
    "WwtLoadResult": "mf4_analyzer.io.wwt_document",
    "WwtIssue": "mf4_analyzer.io.wwt_document",
    "WwtWindowRectMm": "mf4_analyzer.io.wwt_display",
    "WwtCurveDisplay": "mf4_analyzer.io.wwt_display",
    "WwtDisplayWindow": "mf4_analyzer.io.wwt_display",
    "BlfDbcProbe": "mf4_analyzer.io.blf_format",
    "CanDecodeBinding": "mf4_analyzer.io.can_binding",
    "DbcMember": "mf4_analyzer.io.can_binding",
    "SourceDescriptor": "mf4_analyzer.io.source_adapters",
    "SampleOrigin": "mf4_analyzer.io.sample_origin",
    "SampleOriginTable": "mf4_analyzer.io.sample_origin",
}


def numeric_transfer_bounds(payload_bytes, array_count, *, frame_bytes=0):
    """Bound typed numeric sidecars and optional DataFrame construction.

    Include all logical array bytes even if the writer deduplicates identical
    payloads. String labels and other graph metadata fit in the manifest cap.
    """
    if array_count > _MAX_FILES:
        return None
    manifest = _MAX_MANIFEST
    # Magic, version and the encoded header length precede the bounded header.
    disk = payload_bytes + array_count * (_MAX_HEADER + 10) + manifest
    return disk, payload_bytes + frame_bytes, manifest


def native_axis_construction_bytes(axis_lengths):
    """Bound receiver segmentation objects and the largest axis scratch."""
    total = largest = 0
    for length in axis_lengths:
        total += length
        largest = max(largest, length)
    return 384 * total + 24 * largest


def float_frame_transfer_bounds(frame_bytes, columns, largest_column):
    """Bound HEAD frames with float64 columns, string labels and RangeIndex."""
    bounds = numeric_transfer_bounds(frame_bytes, columns, frame_bytes=frame_bytes)
    if bounds is None:
        return None
    disk, numeric, manifest = bounds
    # np.save on a stream buffers a chunk (up to 16 MiB for float64).
    write = frame_bytes + min(largest_column, 16 * 1024**2)
    return disk, numeric, write, manifest


class ImportTransportError(ValueError):
    """Unsupported value or malformed/incomplete import transport."""


class ImportTransportLimitError(ImportTransportError):
    """The transport exceeds an explicit resource bound (never partial)."""


def _require(condition, message):
    if not condition:
        raise ImportTransportError(message)


def _limit(condition, message):
    if not condition:
        raise ImportTransportLimitError(message)


def _integer(value, *, minimum=0):
    _require(type(value) is int and minimum <= value <= np.iinfo(np.intp).max,
             "invalid integer size/index")
    return value


def _arguments(request_id, max_bytes):
    _require(type(request_id) is str and 0 < len(request_id) <= 256, "invalid request ID")
    _integer(max_bytes, minimum=1)


def _numeric(dtype, shape):
    _require(type(dtype) is str and len(dtype) <= 32, "invalid dtype")
    try:
        parsed = np.dtype(dtype)
    except (TypeError, ValueError) as exc:
        raise ImportTransportError("invalid dtype") from exc
    _require(parsed.kind in "biufcmM" and not parsed.hasobject and parsed.fields is None
             and parsed.subdtype is None and 0 < parsed.itemsize <= 32,
             "unsupported non-numeric/object dtype")
    _require(type(shape) is list and len(shape) <= 32, "invalid array shape")
    # Bound even zero-length dimensions individually before NumPy sees them.
    for dimension in shape:
        _integer(dimension)
    size = math.prod(shape) * parsed.itemsize
    _integer(size)
    return parsed, size


def _class(name):
    _require(type(name) is str and name in _DATACLASSES, "unsupported dataclass")
    return getattr(importlib.import_module(_DATACLASSES[name]), name)


def _is_native_result(value):
    return (
        type(value).__name__ == "FileData"
        and type(value).__module__ == "mf4_analyzer.io.file_data"
        and bool(getattr(value, "is_native", False))
    )


def _validate_mf4_source_labels(metadata, *, store=None, columns=None):
    """Bind optional display references to the decoded, published signals."""
    if type(metadata) is not dict or "mf4_source_labels" not in metadata:
        return
    labels = metadata["mf4_source_labels"]
    _require(type(labels) is dict, "invalid MF4 source labels")
    paths = labels.get("paths")
    _require(type(paths) is list and all(type(p) is str and p.strip() for p in paths)
             and len(set(paths)) == len(paths), "invalid MF4 source paths")
    channels = labels.get("channels")
    if store is not None:
        published = set(store.public_names())
    else:
        published = set(columns) - {metadata.get("time_column")}
    _require(type(channels) is dict and channels.keys() == published,
             "MF4 source channels do not match published signals")
    used = set()
    seen = set()
    for name, pair in channels.items():
        _require(type(pair) is list and len(pair) == 2 and type(pair[0]) is str
                 and type(pair[1]) is int and 0 <= pair[1] <= len(paths),
                 "invalid MF4 source reference")
        original, number = pair
        if number:
            used.add(number)
        if store is not None:
            # Store construction already checks physical occurrence uniqueness.
            _require(store.channel(name).original_name == original,
                     "MF4 source original name mismatch")
        else:
            facts = metadata["channel_metadata"][name]
            location = facts["physical_occurrence"]
            _require(type(location) in (tuple, list) and len(location) == 2
                     and all(type(i) is int and i >= 0 for i in location)
                     and tuple(location) not in seen, "invalid MF4 source occurrence")
            seen.add(tuple(location))
            path = facts["source_path"]
            _require(type(path) is str and (path == paths[number - 1] if number else not path.strip()),
                     "MF4 source path mismatch")
    _require(labels.get("enabled") is (len(used) > 1), "invalid MF4 source display flag")


def _open_regular(path):
    # A private task directory is a prerequisite; reject symlinks/reparse
    # escapes and nonregular files rather than blocking on a FIFO/device.
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
             "transport path is not a private regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        _require(stat.S_ISREG(opened.st_mode) and opened.st_nlink == 1
                 and (info.st_dev, info.st_ino) == (opened.st_dev, opened.st_ino),
                 "transport file changed while opening")
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _digest(stream, memory_check=None):
    checksum = hashlib.sha256()
    while chunk := stream.read(_CHUNK):
        if memory_check is not None:
            memory_check(0)
        checksum.update(chunk)
    return checksum.hexdigest()


def _hash_pool():
    global _hash_executor
    with _HASH_POOL_LOCK:
        if _hash_executor is None:
            _hash_executor = ThreadPoolExecutor(
                max_workers=min(8, os.cpu_count() or 1), thread_name_prefix="import-sha256")
        return _hash_executor


def _array_blocks(array, fortran):
    if array.flags.c_contiguous or array.flags.f_contiguous:
        yield memoryview(array.ravel(order="F" if fortran else "C").view(np.uint8))
    else:
        with np.nditer(array, flags=["external_loop", "buffered", "zerosize_ok"], order="C",
                       buffersize=_ARRAY_CHUNK // array.itemsize) as iterator:
            for block in iterator:
                yield block.tobytes()


def _array_digest(header, array, fortran):
    checksum = hashlib.sha256(header)
    for block in _array_blocks(array, fortran):
        checksum.update(block)
    return checksum.hexdigest()


def _same_array_content(first, second, fortran):
    # A matching digest is a candidate only. Compare the actual wire bytes,
    # including NaN payload bits and signed zero.
    if (first.flags.c_contiguous or first.flags.f_contiguous) and (
            second.flags.c_contiguous or second.flags.f_contiguous):
        left = next(_array_blocks(first, fortran))
        right = next(_array_blocks(second, fortran))
        # Compare small byte slices in C. memoryview.__eq__ iterates over
        # individual elements and costs more than the duplicate disk write.
        for start in range(0, len(left), _CHUNK):
            stop = start + _CHUNK
            if left[start:stop].tobytes() != right[start:stop].tobytes():
                return False
        return True
    with np.nditer([first, second], flags=["external_loop", "buffered", "zerosize_ok"],
                   order="C", buffersize=_ARRAY_CHUNK // first.itemsize) as iterator:
        return all(a.tobytes() == b.tobytes() for a, b in iterator)


class _HashQueue:
    """Per-transfer backpressure for shared hash workers, in submission order."""

    def __init__(self):
        self.pending = deque()
        self.pending_bytes = 0

    def __enter__(self):
        return self

    def _finish_first(self):
        future, size, on_complete = self.pending.popleft()
        self.pending_bytes -= size
        digest = future.result()
        if on_complete is not None:
            on_complete(digest)

    def finish(self):
        while self.pending:
            self._finish_first()

    def submit(self, header, array, fortran, *, on_complete=None):
        size = len(header) + array.nbytes
        while self.pending and self.pending_bytes + size > _HASH_IN_FLIGHT:
            self._finish_first()
        if size <= _HASH_INLINE_LIMIT or size > _HASH_IN_FLIGHT:
            future = Future()
            future.set_result(_array_digest(header, array, fortran))
            if not self.pending:
                if on_complete is not None:
                    on_complete(future.result())
                return future
        else:
            future = _hash_pool().submit(_array_digest, header, array, fortran)
        self.pending.append((future, size, on_complete))
        self.pending_bytes += size
        return future

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.finish()
        finally:
            # A write/read failure may leave workers holding borrowed arrays.
            # Wait for them before releasing the transfer's inputs and files.
            if self.pending:
                wait([future for future, _, _ in self.pending])
                self.pending.clear()
                self.pending_bytes = 0


class _ArrayHeader:
    def __init__(self, stream):
        self.stream = stream
        self.data = bytearray()

    def read(self, size):
        block = self.stream.read(size)
        self.data.extend(block)
        return block


def _read_array(stream, spec, start, memory_check=None):
    reader = _ArrayHeader(stream)
    version = np.lib.format.read_magic(reader)
    _require(version == (1, 0), "unsupported NumPy file version")
    shape, fortran, dtype = np.lib.format.read_array_header_1_0(
        reader, max_header_size=_MAX_HEADER,
    )
    _require(list(shape) == spec["shape"] and dtype.str == spec["dtype"]
             and spec["size"] == stream.tell() - start + spec["nbytes"],
             "NumPy header disagrees with manifest")
    order = "F" if fortran else "C"
    if memory_check is not None:
        memory_check(spec["nbytes"])
    array = np.empty(shape, dtype=dtype, order=order)
    target = memoryview(array.ravel(order=order).view(np.uint8))
    for offset in range(0, len(target), _ARRAY_CHUNK):
        if memory_check is not None:
            memory_check(0)
        block = target[offset:offset + _ARRAY_CHUNK]
        _require(stream.readinto(block) == len(block), "truncated array payload")
    return bytes(reader.data), array, fortran


def _manifest_chunks(manifest):
    """Encode the manifest with the C encoder, at most 512 table entries at once.

    ``iterencode`` runs in pure Python and yields every punctuation mark, which
    takes longer than reading a small file with thousands of channels. The
    joined text is identical to it; the caller checks the size between batches.
    """
    encode = json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode
    opening = "{"
    for key, value in manifest.items():
        yield f"{opening}{encode(key)}:"
        opening = ","
        if type(value) is not list:
            yield encode(value)
            continue
        yield "["
        for start in range(0, len(value), _MANIFEST_BATCH):
            yield ("," if start else "") + encode(value[start:start + _MANIFEST_BATCH])[1:-1]
        yield "]"
    yield "}"


class _Writer:
    def __init__(self, directory, max_bytes, *, packed_arrays=False):
        self.directory = directory
        self.max_bytes = max_bytes
        self.prefix = uuid.uuid4().hex
        self.nodes = []
        self.files = []
        self.seen = {}
        self.keepalive = []
        self.active = set()
        self.created = []
        self.items = 0
        self.disk_bytes = 0
        self.numeric_bytes = 0
        self.text_size = 0
        self.blob = None
        self.packed_arrays = packed_arrays
        self.array_stream = None
        self.array_path = None
        self.hashes = _HashQueue()
        self.array_contents = {}
        self.can_events = set()

    def charge(self, *, disk=0, numeric=0):
        self.disk_bytes += disk
        self.numeric_bytes += numeric
        _limit(max(self.disk_bytes, self.numeric_bytes) <= self.max_bytes,
               "import transport byte budget exceeded")

    def charge_text(self, size):
        """Refuse text that cannot fit before a whole batch of it is encoded.

        One long string may be repeated by many entries. A character takes at
        least one manifest byte, so nothing that would have fit is refused.
        """
        self.text_size += size
        _limit(self.text_size <= _MAX_MANIFEST, "manifest too large")

    def new_file(self, suffix):
        _limit(len(self.files) < _MAX_FILES, "too many transport files")
        path = self.directory / f"{self.prefix}-{suffix}"
        with path.open("xb"):
            pass
        self.created.append(path)
        return path

    def encode(self, value, depth=0):
        self.items += 1
        _limit(depth <= _MAX_DEPTH and self.items <= _MAX_ITEMS, "metadata depth/item limit exceeded")
        if value is None or type(value) in (bool, int, str):
            if type(value) is str:
                _limit(len(value) <= min(_MAX_MANIFEST, self.max_bytes), "metadata string too large")
                self.charge_text(len(value))
            if type(value) is int:
                _limit(value.bit_length() <= 256, "metadata integer too large")
            return value
        if type(value) is float:
            return value if math.isfinite(value) else {"float": repr(value)}
        if isinstance(value, Path):
            return {"path": self.encode(str(value), depth + 1)}
        identity = id(value)
        _require(identity not in self.active, "cyclic import data is unsupported")
        if identity in self.seen:
            return {"ref": self.seen[identity]}
        _limit(len(self.nodes) < _MAX_NODES, "too many transport nodes")
        ref = len(self.nodes)
        self.seen[identity] = ref
        self.keepalive.append(value)  # temporary DataFrame column views must not reuse IDs
        self.nodes.append(None)
        self.active.add(identity)
        node = self.node(value, depth)
        self.nodes[ref] = node
        self.active.remove(identity)
        return {"ref": ref}

    def node(self, value, depth):
        encode = lambda item: self.encode(item, depth + 1)
        if type(value).__name__ == "CanLogSummary" and type(value).__module__ == "mf4_analyzer.io.can_columns":
            return {"kind": "can_summary", "value": encode(value.to_transport())}
        if type(value) in (list, tuple):
            return {"kind": type(value).__name__, "items": [encode(x) for x in value]}
        if type(value) is dict:
            return {"kind": "dict", "items": [[encode(k), encode(v)] for k, v in value.items()]}
        if type(value) is bytes:
            self.charge(disk=len(value), numeric=len(value))
            if self.blob is None:
                self.hashes.finish()  # Keep file indices in traversal order.
                path = self.new_file("bytes.bin")
                self.blob = {"path": path.name, "kind": "bytes", "size": 0}
                self.files.append(self.blob)
            offset = self.blob["size"]
            with (self.directory / self.blob["path"]).open("ab") as stream:
                stream.write(value)
            self.blob["size"] += len(value)
            return {"kind": "bytes", "file": self.files.index(self.blob),
                    "offset": offset, "size": len(value)}
        if type(value) is ScaledEventValues:
            _require(id(value) in self.can_events, "raw CAN samples outside a lazy CAN frame")
            return {"kind": "can_scaled", "raw": encode(value.raw), "conversion": value.kind,
                    "scale": value.scale, "offset": value.offset}
        if id(value) in self.can_events and is_compact_event_values(value):
            # One stored sample, as in memory; a dense copy could exceed the
            # probe's estimate, which charges integer signals by their raw type.
            return {"kind": "can_constant", "sample": encode(np.array(value[:1])),
                    "size": int(value.size)}
        if type(value) is np.ndarray or isinstance(value, np.generic):
            array = np.asarray(value)
            _, nbytes = _numeric(array.dtype.str, list(array.shape))
            self.charge(numeric=nbytes)
            fortran = bool(array.flags.f_contiguous and not array.flags.c_contiguous)
            header = io.BytesIO()
            np.lib.format.write_array_header_1_0(header, {
                "descr": array.dtype.str, "fortran_order": fortran, "shape": array.shape,
            })
            header = header.getvalue()
            node = {"kind": "scalar" if isinstance(value, np.generic) else "array",
                    "writeable": bool(array.flags.writeable)}

            def complete(digest):
                self._write_array(node, header, array, fortran, digest)

            self.hashes.submit(header, array, fortran, on_complete=complete)
            return node
        # pandas is imported lazily: a CAN or array result never needs it, and
        # no pandas object can exist before something imported pandas.
        pd = sys.modules.get("pandas")
        if pd is not None and type(value) is pd.DataFrame:
            # iloc/items construct Series and pandas may deepcopy attrs for
            # each column, including a WWT record store's entire sample arrays.
            # This pandas iterator exposes column buffers without finalization.
            arrays = list(value._iter_column_arrays())
            _require(all(type(a) is np.ndarray for a in arrays), "unsupported pandas extension dtype")
            self.charge(numeric=sum(a.nbytes for a in arrays))
            return {"kind": "frame", "columns": encode(value.columns), "index": encode(value.index),
                    "arrays": [encode(a) for a in arrays], "attrs": encode(value.attrs)}
        if pd is not None and type(value) is pd.RangeIndex:
            return {"kind": "range", "start": value.start, "stop": value.stop,
                    "step": value.step, "name": encode(value.name)}
        if pd is not None and type(value) in (pd.Index, pd.MultiIndex):
            numeric = not isinstance(value, pd.MultiIndex) and value.dtype.kind in "biufcmM"
            return {"kind": "multiindex" if isinstance(value, pd.MultiIndex) else "index",
                    "values": encode(value.to_numpy(copy=False) if numeric else value.tolist()),
                    "names": encode(list(value.names))}
        if type(value) is LazyZohFrame:
            # The public get_column/to_pandas APIs intentionally materialize.
            # Snapshot only this concrete owner's sparse state, including any
            # pre-existing derived columns/cache, without calling those APIs.
            self.can_events.update(id(events) for _time, events in value._series.values())
            return {"kind": "lazy_zoh", "time": encode(value._ref_t),
                    "series": encode(value._series), "columns": encode(value._column_names),
                    "cache": encode(value._cache), "count": value._zoh_materializations,
                    "dbc_binding": encode(value.dbc_binding)}
        if _is_native_result(value):
            return self._native_node(value, encode)
        name = type(value).__name__
        if name in _DATACLASSES and type(value) is _class(name):
            return {"kind": "dataclass", "class": name,
                    "fields": {f.name: encode(getattr(value, f.name)) for f in fields(value)}}
        raise ImportTransportError(f"unsupported transport type: {type(value).__module__}.{name}")

    def _write_array(self, node, header, array, fortran, digest):
        key = (array.dtype.str, array.shape, fortran, digest)
        prior = self.array_contents.get(key) if node["kind"] == "array" else None
        if prior is not None and _same_array_content(prior[1], array, fortran):
            node.update(kind="array_copy", file=prior[0])
            return

        size = len(header) + array.nbytes
        self.charge(disk=size)
        _limit(len(self.files) < _MAX_FILES, "too many transport files")
        if self.packed_arrays:
            if self.array_stream is None:
                self.array_path = self.new_file("arrays.bin")
                self.array_stream = self.array_path.open("wb")
            path = self.array_path
            stream = self.array_stream
        else:
            path = self.new_file(f"{len(self.files)}.npy")
            stream = path.open("wb")
        try:
            offset = stream.tell()
            if stream.write(header) != len(header):
                raise OSError("short import transport write")
            for block in _array_blocks(array, fortran):
                if stream.write(block) != len(block):
                    raise OSError("short import transport write")
            _require(stream.tell() - offset == size, "unexpected NumPy array size")
        finally:
            if not self.packed_arrays:
                stream.close()
        spec = {"path": path.name, "kind": "array", "size": size,
                "dtype": array.dtype.str, "shape": list(array.shape), "nbytes": array.nbytes,
                "sha256": digest}
        if self.packed_arrays:
            spec["offset"] = offset
        self.files.append(spec)
        ref = len(self.files) - 1
        node["file"] = ref
        if node["kind"] == "array":
            self.array_contents.setdefault(key, (ref, array))

    def _native_node(self, value, encode):
        store = value.native_store
        _require(store is not None and not store.closed, "native result has no open store")
        buffers = []
        axes = []
        for axis_id in store.axis_ids():
            axis = store.axis(axis_id)
            samples = axis.values
            _require(type(samples) is np.ndarray and samples.ndim == 1 and not samples.flags.writeable,
                     "native axis is not a readonly vector")
            buffers.append(id(samples))
            declared = axis.sampling.basis.startswith("declared")
            axes.append({
                "axis_id": axis.axis_id,
                "clock_source": axis.clock_source,
                "kind": axis.kind,
                "unit": axis.unit,
                "dtype": samples.dtype.str,
                "shape": [int(samples.shape[0])],
                "values": samples,
                "fs_status": axis.sampling.status if declared else None,
                "fs_hz": None if not declared or axis.sampling.fs_hz is None else float(axis.sampling.fs_hz),
            })
        channels = []
        for channel in store.channels():
            raw = channel.raw
            _require(type(raw) is np.ndarray and raw.ndim == 1 and not raw.flags.writeable,
                     "native raw is not a readonly vector")
            buffers.append(id(raw))
            key = channel.physical_key
            validity = channel.validity
            if validity is not None:
                _require(type(validity) is np.ndarray and validity.shape == raw.shape
                         and not validity.flags.writeable, "native validity length mismatch")
                buffers.append(id(validity))
            if channel.physical is raw:
                physical = None
                if channel.conversion == "identity":
                    physical_mode = "identity"
                elif channel.conversion in {"enum", "unsupported"}:
                    # Enum codes and unsupported samples stay on the raw buffer.
                    # That is not an identity conversion and not a second array.
                    physical_mode = "shared"
                else:
                    raise ImportTransportError(
                        "converted physical must not share the raw buffer"
                    )
            else:
                physical = channel.physical
                physical_mode = "buffer"
                _require(type(physical) is np.ndarray and physical.ndim == 1
                         and physical.shape[0] == raw.shape[0] and physical is not raw
                         and not physical.flags.writeable, "native physical buffer is invalid")
                buffers.append(id(physical))
            channels.append({
                "group": int(key.group),
                "index": int(key.index),
                "original_name": channel.original_name,
                "axis_id": channel.axis_id,
                "unit": channel.unit,
                "dtype": raw.dtype.str,
                "shape": [int(raw.shape[0])],
                "raw": raw,
                "physical_mode": physical_mode,
                "physical": physical,
                "physical_dtype": None if physical is None else physical.dtype.str,
                "physical_shape": None if physical is None else [int(physical.shape[0])],
                "validity": validity,
                "quality_length": None if validity is None else int(validity.shape[0]),
                "conversion": channel.conversion,
                "support_status": channel.support_status,
                "parent": list(key.parent),
                "coordinates": list(key.coordinates),
            })
        _limit(len(self.files) + len(set(buffers)) <= _MAX_FILES,
               "native transport file count exceeds 10000")
        encoded_axes = []
        for axis in axes:
            encoded_axes.append({
                "axis_id": axis["axis_id"],
                "clock_source": axis["clock_source"],
                "kind": axis["kind"],
                "unit": axis["unit"],
                "dtype": axis["dtype"],
                "shape": axis["shape"],
                "values": encode(axis["values"]),
                "fs_status": axis["fs_status"],
                "fs_hz": axis["fs_hz"],
            })
        encoded_channels = []
        for channel in channels:
            encoded_channels.append({
                "group": channel["group"],
                "index": channel["index"],
                "original_name": channel["original_name"],
                "axis_id": channel["axis_id"],
                "unit": channel["unit"],
                "dtype": channel["dtype"],
                "shape": channel["shape"],
                "raw": encode(channel["raw"]),
                "physical_mode": channel["physical_mode"],
                "physical": None if channel["physical"] is None else encode(channel["physical"]),
                "physical_dtype": channel["physical_dtype"],
                "physical_shape": channel["physical_shape"],
                "validity": None if channel["validity"] is None else encode(channel["validity"]),
                "quality_length": channel["quality_length"],
                "conversion": channel["conversion"],
                "support_status": channel["support_status"],
                "parent": channel["parent"],
                "coordinates": channel["coordinates"],
            })
            # These strings are written as they are, without passing encode().
            self.charge_text(len(channel["original_name"]) + len(channel["axis_id"]) + len(channel["unit"])
                             + sum(len(part) for part in channel["parent"] if type(part) is str))
        unsupported = value.source_metadata.get("unsupported_channels") or []
        metadata = {
            "source_kind": "mdf",
            "layout": "native",
            "unsupported_channels": list(unsupported),
        }
        if "mf4_source_labels" in value.source_metadata:
            metadata["mf4_source_labels"] = value.source_metadata["mf4_source_labels"]
        return {
            "kind": "native",
            "path": encode(str(value.filepath)),
            "source_id": store.source_id,
            "axis_count": len(encoded_axes),
            "channel_count": len(encoded_channels),
            "metadata": encode(metadata),
            "axes": encoded_axes,
            "channels": encoded_channels,
        }

    def publish(self, value, request_id):
        try:
            with self.hashes:
                root = self.encode(value)
        finally:
            if self.array_stream is not None:
                self.array_stream.close()
        if self.blob is not None:
            with _open_regular(self.directory / self.blob["path"]) as stream:
                self.blob["sha256"] = _digest(stream)
        manifest = {"version": _CONTENT_COPY_VERSION, "request_id": request_id,
                    "root": root, "nodes": self.nodes, "files": self.files}
        temporary = self.directory / f"{self.prefix}-manifest.tmp"
        size = 0
        with temporary.open("xb") as stream:
            self.created.append(temporary)
            # Check every batch before it is written, and group small ones into
            # one disk charge, without ever materializing an unbounded manifest.
            # ensure_ascii makes the character count the encoded byte count.
            remaining = self.max_bytes - self.disk_bytes
            pending = bytearray()

            def write_block(data):
                self.charge(disk=len(data))
                stream.write(data)

            for chunk in _manifest_chunks(manifest):
                size += len(chunk)
                if size > _MAX_MANIFEST:
                    raise ImportTransportLimitError("manifest too large")
                if size > remaining:
                    raise ImportTransportLimitError("import transport byte budget exceeded")
                # One native result is a single large entry: copy it in slices.
                for start in range(0, len(chunk), _CHUNK):
                    pending.extend(chunk[start:start + _CHUNK].encode("ascii"))
                    if len(pending) >= _CHUNK:
                        write_block(pending)
                        pending.clear()
            if pending:
                write_block(pending)
            stream.flush()
            os.fsync(stream.fileno())
        target = self.directory / "manifest.json"
        _require(not target.exists() and not target.is_symlink(), "manifest already published")
        os.replace(temporary, target)
        return target


def write_import_result(value: Any, directory, *, request_id: str, max_bytes: int,
                        packed_arrays: bool = False) -> Path:
    """Publish once in a broker-owned private directory; return manifest path.

    Failure removes only files created by this call. I/O failures propagate as
    OSError so the worker can distinguish disk/permission errors from bad data.
    Callers keep the input arrays stable until the write returns.
    """
    _arguments(request_id, max_bytes)
    directory = Path(directory)
    _require(not directory.is_symlink(), "transport directory must not be a symlink")
    directory.mkdir(parents=True, exist_ok=True)
    _require(not (directory / "manifest.json").exists()
             and not (directory / "manifest.json").is_symlink(), "manifest already published")
    writer = _Writer(directory, max_bytes, packed_arrays=packed_arrays)
    try:
        return writer.publish(value, request_id)
    finally:
        if not (directory / "manifest.json").exists():
            for path in writer.created:
                path.unlink(missing_ok=True)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


class _Reader:
    def __init__(self, directory, manifest, max_bytes, manifest_size, memory_check=None):
        self.directory = directory
        self.version = manifest["version"]
        self.nodes = manifest["nodes"]
        self.files = manifest["files"]
        _require(type(self.nodes) is list and type(self.files) is list, "invalid graph tables")
        _limit(len(self.nodes) <= _MAX_NODES and len(self.files) <= _MAX_FILES, "graph table limit exceeded")
        self.max_bytes = max_bytes
        self.memory_check = memory_check
        self.numeric_bytes = 0
        self.items = 0
        self.cache = {}
        self.arrays = {}
        self.array_mutability = {}
        self.copied_files = set()
        self.active = set()
        self.paths = []
        disk_bytes = manifest_size
        seen = set()
        packed = self.version == _PACKED_VERSION
        version_three_packed = None
        packed_path = None
        packed_size = 0
        root = directory.resolve()
        for spec in self.files:
            _require(type(spec) is dict, "invalid file descriptor")
            name = spec["path"]
            _require(type(name) is str and _FILE_NAME.fullmatch(name) is not None,
                     "invalid payload path")
            path = directory / name
            size = _integer(spec["size"])
            disk_bytes += size
            _limit(disk_bytes <= max_bytes, "import transport disk budget exceeded")
            if spec["kind"] == "array":
                _dtype, nbytes = _numeric(spec["dtype"], spec["shape"])
                _require(_integer(spec["nbytes"]) == nbytes, "array byte count mismatch")
                self.charge(nbytes)
                if self.version == _CONTENT_COPY_VERSION:
                    packed = "offset" in spec
                    if version_three_packed is None:
                        version_three_packed = packed
                    _require(packed == version_three_packed, "mixed packed and separate arrays")
            else:
                _require(spec["kind"] == "bytes", "invalid file kind")
            if packed and spec["kind"] == "array":
                _require(name.endswith("-arrays.bin")
                         and (packed_path is None or path == packed_path)
                         and _integer(spec["offset"]) == packed_size,
                         "invalid packed array path or offset")
                packed_path = path
                packed_size += size
            else:
                _require(name not in seen and "offset" not in spec
                         and not name.endswith("-arrays.bin"), "invalid/duplicate payload path")
                seen.add(name)
            self.paths.append(path)

        self.can_frame_refs = set()
        self.can_event_refs = set()
        if self.version == _CONTENT_COPY_VERSION:
            self._validate_array_references()
            self._index_can_event_refs()

        payloads = []
        with ExitStack() as stack:
            packed_stream = None
            if packed_path is not None:
                _require(packed_path.resolve().parent == root, "payload path escapes task directory")
                packed_stream = stack.enter_context(_open_regular(packed_path))
                _require(os.fstat(packed_stream.fileno()).st_size == packed_size,
                         "packed array file size mismatch")
            for ref, (spec, path) in enumerate(zip(self.files, self.paths)):
                if packed_stream is not None and path == packed_path:
                    _require(packed_stream.tell() == spec["offset"], "invalid packed array boundary")
                    payloads.append((ref, _read_array(packed_stream, spec, spec["offset"], memory_check)))
                    continue
                _require(path.resolve().parent == root, "payload path escapes task directory")
                with _open_regular(path) as stream:
                    _require(os.fstat(stream.fileno()).st_size == spec["size"], "payload file size mismatch")
                    if spec["kind"] == "array":
                        payloads.append((ref, _read_array(stream, spec, 0, memory_check)))
                    else:
                        _require(_digest(stream, memory_check) == spec["sha256"],
                                 "payload checksum mismatch")

        with _HashQueue() as hashes:
            checks = []
            for ref, (header, array, fortran) in payloads:
                self.arrays[ref] = array
                checks.append((ref, hashes.submit(header, array, fortran)))
            for ref, future in checks:
                if memory_check is not None:
                    memory_check(0)
                _require(future.result() == self.files[ref]["sha256"], "payload checksum mismatch")

    def _validate_array_references(self):
        references = set()
        arrays = set()
        for index, node in enumerate(self.nodes):
            _require(type(node) is dict, "invalid graph node")
            kind = node["kind"]
            if kind == "lazy_zoh":
                self.can_frame_refs.add(index)
            if kind in ("array", "scalar", "array_copy"):
                ref, _, _ = self.file(node, "array")
                if kind == "array_copy":
                    _require(ref in arrays, "array_copy requires an earlier original array node")
                else:
                    _require(ref not in references, "duplicate array file reference")
                    references.add(ref)
                    if kind == "array":
                        arrays.add(ref)

    def _index_can_event_refs(self):
        """Find event values by node, not file: unrelated arrays can share bytes.

        Index before decoding since another container can reference an event
        first. Normal graph, checksum and CAN state validation still apply.
        """
        def ref(value):
            _require(type(value) is dict and set(value) == {"ref"}, "invalid CAN reference")
            index = _integer(value["ref"])
            _require(index < len(self.nodes), "invalid CAN reference")
            return index

        series_refs = {ref(self.nodes[i]["series"]) for i in self.can_frame_refs}
        for index in series_refs:
            series = self.nodes[index]
            _require(series["kind"] == "dict" and type(series["items"]) is list,
                     "invalid lazy CAN state")
            for entry in series["items"]:
                _require(type(entry) is list and len(entry) == 2, "invalid mapping pair")
                pair = self.nodes[ref(entry[1])]
                _require(pair["kind"] == "tuple" and type(pair["items"]) is list
                         and len(pair["items"]) == 2, "invalid CAN event pair")
                self.can_event_refs.add(ref(pair["items"][1]))

    def charge(self, size):
        self.numeric_bytes += size
        _limit(self.numeric_bytes <= self.max_bytes, "import transport numeric budget exceeded")

    def decode(self, value, depth=0):
        self.items += 1
        if self.memory_check is not None and self.items % 128 == 1:
            self.memory_check(0)
        _limit(depth <= _MAX_DEPTH and self.items <= _MAX_ITEMS, "metadata depth/item limit exceeded")
        if value is None or type(value) in (str, bool, int, float):
            if type(value) is float:
                _require(math.isfinite(value), "nonfinite JSON number")
            if type(value) is int:
                _limit(value.bit_length() <= 256, "metadata integer too large")
            return value
        _require(type(value) is dict and len(value) == 1, "invalid value node")
        if "float" in value:
            _require(value["float"] in ("nan", "inf", "-inf"), "invalid nonfinite float")
            return float(value["float"])
        if "path" in value:
            _require(type(value["path"]) is str, "invalid metadata path")
            return Path(value["path"])
        _require("ref" in value, "unknown value tag")
        ref = _integer(value["ref"])
        _require(ref < len(self.nodes) and ref not in self.active, "invalid/cyclic graph reference")
        if ref in self.cache:
            return self.cache[ref]
        self.active.add(ref)
        result = self.node(self.nodes[ref], depth, can_event=ref in self.can_event_refs)
        self.cache[ref] = result
        self.active.remove(ref)
        return result

    def file(self, node, kind):
        ref = _integer(node["file"])
        _require(ref < len(self.files) and self.files[ref]["kind"] == kind, "invalid payload reference")
        return ref, self.files[ref], self.paths[ref]

    def node(self, node, depth, *, can_event=False):
        _require(type(node) is dict, "invalid graph node")
        decode = lambda item: self.decode(item, depth + 1)
        kind = node["kind"]
        if kind == "can_summary":
            from .can_columns import CanLogSummary

            raw = decode(node["value"])
            try:
                return CanLogSummary.from_transport(raw)
            except (TypeError, ValueError) as exc:
                _require(False, f"invalid CAN log summary: {exc}")
        if kind in ("tuple", "list", "dict"):
            items = node["items"]
            _require(type(items) is list, "invalid container")
            if kind == "dict":
                result = {}
                for pair in items:
                    _require(type(pair) is list and len(pair) == 2, "invalid mapping pair")
                    key, value = map(decode, pair)
                    _require(key not in result, "duplicate mapping key")
                    result[key] = value
                return result
            values = [decode(item) for item in items]
            return tuple(values) if kind == "tuple" else values
        if kind == "array_copy":
            _require(self.version == _CONTENT_COPY_VERSION, "array_copy requires transport version 3")
            ref, spec, _ = self.file(node, "array")
            writeable = node["writeable"]
            _require(type(writeable) is bool, "invalid array mutability")
            self.charge(spec["nbytes"])
            source = self.arrays[ref]
            # Detach equal constants directly, without allocating a dense copy.
            if self.memory_check is not None and can_event and not writeable:
                self.memory_check(source.size)
            result = compact_event_values(source) if can_event and not writeable else source
            if result is source:
                if self.memory_check is not None:
                    self.memory_check(spec["nbytes"])
                result = np.array(source, copy=True)
                result.setflags(write=writeable)
            self.copied_files.add(ref)
            return result
        if kind in ("array", "scalar"):
            ref, _spec, _path = self.file(node, "array")
            writeable = node["writeable"]
            _require(type(writeable) is bool, "invalid array mutability")
            array = self.arrays[ref]
            if ref not in self.array_mutability:
                if can_event and not writeable:
                    if self.memory_check is not None:
                        self.memory_check(array.size)
                    array = self.arrays[ref] = compact_event_values(array)
                array.setflags(write=writeable)
                self.array_mutability[ref] = writeable
            _require(array.flags.writeable == writeable, "conflicting array mutability")
            if kind == "scalar":
                _require(array.ndim == 0, "invalid NumPy scalar")
                return array[()]
            return array
        if kind == "can_scaled":
            _require(can_event, "raw CAN samples outside a lazy CAN frame")
            raw = decode(node["raw"])
            _require(type(raw) is np.ndarray and not raw.flags.writeable, "invalid raw CAN samples")
            # The constructor checks the type, shape and conversion.
            return ScaledEventValues(raw, node["conversion"], node["scale"], node["offset"])
        if kind == "can_constant":
            _require(can_event, "constant CAN samples outside a lazy CAN frame")
            sample = decode(node["sample"])
            _require(type(sample) is np.ndarray and sample.dtype == np.float64
                     and sample.shape == (1,), "invalid constant CAN sample")
            return constant_event_values(sample, _integer(node["size"], minimum=_MIN_SAMPLES))
        if kind == "bytes":
            _, spec, path = self.file(node, "bytes")
            size, offset = _integer(node["size"]), _integer(node["offset"])
            _require(offset + size <= spec["size"], "bytes outside payload")
            self.charge(size)
            if self.memory_check is not None:
                self.memory_check(size)
            with _open_regular(path) as stream:
                stream.seek(offset)
                value = stream.read(size)
            _require(len(value) == size, "truncated bytes payload")
            return value
        if kind == "dataclass":
            cls = _class(node["class"])
            values = node["fields"]
            _require(type(values) is dict and set(values) == {f.name for f in fields(cls)},
                     "dataclass field mismatch")
            return cls(**{name: decode(value) for name, value in values.items()})
        if kind in ("range", "index", "multiindex", "frame"):
            import pandas as pd
        if kind == "range":
            start, stop, step = node["start"], node["stop"], node["step"]
            _require(all(type(x) is int and abs(x) <= np.iinfo(np.intp).max
                         for x in (start, stop, step)) and step != 0, "invalid RangeIndex")
            _limit(len(range(start, stop, step)) <= self.max_bytes, "RangeIndex length exceeds budget")
            return pd.RangeIndex(start, stop, step, name=decode(node["name"]))
        if kind in ("index", "multiindex"):
            values, names = decode(node["values"]), decode(node["names"])
            if kind == "multiindex":
                return pd.MultiIndex.from_tuples(values, names=names)
            _require(type(names) is list and len(names) == 1, "invalid index names")
            return pd.Index(values, name=names[0], tupleize_cols=False)
        if kind == "frame":
            columns, index = decode(node["columns"]), decode(node["index"])
            _require(isinstance(columns, pd.Index) and isinstance(index, pd.Index)
                     and type(node["arrays"]) is list and len(columns) == len(node["arrays"]),
                     "invalid frame axes")
            arrays = [decode(a) for a in node["arrays"]]
            _require(all(type(a) is np.ndarray and a.ndim == 1 and len(a) == len(index)
                         for a in arrays), "frame column length/type mismatch")
            frame_bytes = sum(a.nbytes for a in arrays)
            self.charge(frame_bytes)
            if self.memory_check is not None:
                self.memory_check(frame_bytes)
            frame = pd.DataFrame(dict(enumerate(arrays)), index=index, copy=False)
            frame.columns = columns
            attrs = decode(node["attrs"])
            _require(type(attrs) is dict, "invalid frame attrs")
            _validate_mf4_source_labels(attrs.get("source_metadata"), columns=columns)
            # pandas' attrs setter deep-copies: retain explicit graph references.
            frame.attrs.update(attrs)
            return frame
        if kind == "lazy_zoh":
            time = decode(node["time"])
            series, columns, cache = decode(node["series"]), decode(node["columns"]), decode(node["cache"])
            _require(type(series) is dict and type(cache) is dict and type(columns) is list
                     and all(type(c) is str for c in columns), "invalid lazy CAN state")
            _require(type(time) is np.ndarray and time.ndim == 1 and time.dtype == np.float64,
                     "invalid lazy CAN reference time")
            for name, pair in series.items():
                _require(type(name) is str and type(pair) is tuple and len(pair) == 2,
                         "invalid CAN event pair")
                t, v = pair
                _require(all(type(a) is np.ndarray and a.ndim == 1 and a.dtype == np.float64
                             for a in pair if a is t or type(a) is not ScaledEventValues)
                         and len(t) == len(v), "invalid CAN event arrays")
            _require(all(type(a) is np.ndarray and a.ndim == 1 and a.dtype == np.float64
                         and len(a) == len(time) for a in cache.values()), "invalid CAN dense cache")
            _require(all(name == "Time" or name in series or name in cache for name in columns),
                     "missing CAN column data")
            _require("Time" not in cache or cache["Time"] is time, "CAN Time identity mismatch")
            from .can_binding import CanDecodeBinding

            binding = decode(node["dbc_binding"]) if "dbc_binding" in node else None
            _require(binding is None or type(binding) is CanDecodeBinding,
                     "invalid lazy CAN binding")
            frame = LazyZohFrame(time, series, columns, dbc_binding=binding)
            frame._cache = cache
            frame._zoh_materializations = _integer(node["count"])
            return frame
        if kind == "native":
            return self._native_result(node, decode)
        raise ImportTransportError(f"unsupported node kind: {kind!r}")

    def _readonly_vector(self, array, dtype, shape, label):
        _require(type(array) is np.ndarray and array.ndim == 1, f"native {label} is not a vector")
        _require(array.dtype.str == dtype and list(array.shape) == shape, f"native {label} shape/dtype mismatch")
        array.setflags(write=False)
        _require(not array.flags.writeable, f"native {label} stayed writable")
        return array

    def _native_result(self, node, decode):
        from .file_data import FileData
        from .native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

        path = decode(node["path"])
        source_id = node["source_id"]
        _require(type(path) is str and path and type(source_id) is str and source_id, "invalid native identity")
        axes = node["axes"]
        channels = node["channels"]
        _require(type(axes) is list and type(channels) is list, "invalid native tables")
        _require(node["axis_count"] == len(axes) and node["channel_count"] == len(channels),
                 "native axis/channel count mismatch")
        axis_specs = []
        axis_lengths = {}
        axis_ids = set()
        for spec in axes:
            _require(type(spec) is dict, "invalid native axis")
            values = self._readonly_vector(
                decode(spec["values"]), spec["dtype"], spec["shape"], "axis",
            )
            axis_id = spec["axis_id"]
            _require(type(axis_id) is str and axis_id and axis_id not in axis_ids, "invalid native axis id")
            axis_ids.add(axis_id)
            axis_lengths[axis_id] = int(values.shape[0])
            fs_status = spec["fs_status"]
            fs_hz = spec["fs_hz"]
            _require(fs_status is None or type(fs_status) is str, "invalid native fs status")
            _require(fs_hz is None or type(fs_hz) is float, "invalid native fs")
            axis_specs.append(AxisSpec(
                axis_id, spec["clock_source"], spec["kind"], spec["unit"], values,
                fs_status=fs_status, fs_hz=fs_hz,
            ))
        channel_specs = []
        seen = set()
        for spec in channels:
            _require(type(spec) is dict, "invalid native channel")
            group = spec["group"]
            index = spec["index"]
            _require(type(group) is int and type(index) is int and group >= 0 and index >= 0,
                     "invalid native physical key")
            _require((group, index) not in seen, "duplicate native physical key")
            seen.add((group, index))
            axis_id = spec["axis_id"]
            _require(type(axis_id) is str and axis_id in axis_lengths, "native channel axis is missing")
            raw = self._readonly_vector(decode(spec["raw"]), spec["dtype"], spec["shape"], "raw")
            _require(int(raw.shape[0]) == axis_lengths[axis_id], "native raw length does not match its axis")
            mode = spec["physical_mode"]
            if mode == "identity":
                _require(spec["physical"] is None and spec["conversion"] == "identity",
                         "identity physical must share raw")
                physical = None
            elif mode == "shared":
                _require(
                    spec["physical"] is None
                    and spec["conversion"] in {"enum", "unsupported"},
                    "shared raw physical is only valid for enum or unsupported channels",
                )
                physical = None
            elif mode == "buffer":
                physical = self._readonly_vector(
                    decode(spec["physical"]), spec["physical_dtype"], spec["physical_shape"], "physical",
                )
                _require(physical is not raw and int(physical.shape[0]) == int(raw.shape[0]),
                         "native physical buffer is not an independent same-length array")
            else:
                raise ImportTransportError("invalid native physical mode")
            quality = spec["quality_length"]
            if quality is None:
                _require(spec["validity"] is None, "native validity was not declared")
                validity = None
            else:
                _require(type(quality) is int and quality == int(raw.shape[0]), "native quality length mismatch")
                validity = decode(spec["validity"])
                validity = self._readonly_vector(
                    validity, validity.dtype.str, [quality], "validity",
                )
            parent = spec["parent"]
            coordinates = spec["coordinates"]
            _require(type(parent) is list and type(coordinates) is list, "invalid native coordinates")
            channel_specs.append(ChannelSpec(
                group=group,
                index=index,
                original_name=spec["original_name"],
                axis_id=axis_id,
                raw=raw,
                unit=spec["unit"] if type(spec["unit"]) is str else "",
                physical=physical,
                validity=validity,
                conversion=spec["conversion"],
                support_status=spec["support_status"],
                parent=tuple(parent),
                coordinates=tuple(coordinates),
            ))
        metadata = decode(node["metadata"])
        _require(type(metadata) is dict, "invalid native metadata")
        if self.memory_check is not None:
            self.memory_check(native_axis_construction_bytes(axis_lengths.values()))
        store = NativeSignalStore.build(source_id, axis_specs, channel_specs)
        _validate_mf4_source_labels(metadata, store=store)
        self._check_native_sharing(store)
        return FileData.from_native_store(
            path, store, source_metadata=metadata, channel_metadata=store.channel_metadata(),
        )

    def _check_native_sharing(self, store):
        seen = {}
        for channel in store.channels():
            axis = store.axis(channel.axis_id)
            previous = seen.setdefault(channel.axis_id, axis.values)
            _require(axis.values is previous, "native axis was copied during transport")
            _require(not axis.values.flags.writeable and not channel.raw.flags.writeable,
                     "native transport returned a writable array")
            if channel.conversion == "library":
                _require(channel.physical is not channel.raw,
                         "converted physical shares the raw buffer")
            else:
                _require(channel.physical is channel.raw,
                         "raw-backed physical was copied during transport")
            if channel.validity is not None:
                _require(int(channel.validity.shape[0]) == channel.sample_count,
                         "native quality length mismatch")


def read_import_result(directory, *, request_id: str, max_bytes: int, memory_check=None) -> Any:
    """Validate identity, all payload headers/checksums and budgets, then detach.

    Raises ImportTransportLimitError for resource rejection, otherwise
    ImportTransportError for missing/corrupt/unsupported result data. Optional
    memory_check receives incremental allocation sizes, or zero at checkpoints.
    """
    _arguments(request_id, max_bytes)
    directory = Path(directory)
    _require(not directory.is_symlink(), "transport directory must not be a symlink")
    try:
        with _open_regular(directory / "manifest.json") as stream:
            size = os.fstat(stream.fileno()).st_size
            _limit(size <= min(_MAX_MANIFEST, max_bytes), "manifest exceeds byte budget")
            if memory_check is not None:
                memory_check(size)
            raw = stream.read(size + 1)
        _require(len(raw) == size, "manifest changed during read")
        manifest = json.loads(raw, object_pairs_hook=_unique_object)
        _require(type(manifest) is dict and type(manifest["version"]) is int
                 and manifest["version"] in (_VERSION, _PACKED_VERSION, _CONTENT_COPY_VERSION),
                 "unsupported manifest version")
        _require(manifest["request_id"] == request_id, "request ID mismatch")
        reader = _Reader(directory, manifest, max_bytes, len(raw), memory_check)
        value = reader.decode(manifest["root"])
        if memory_check is not None:
            memory_check(0)
        _require(reader.copied_files <= reader.array_mutability.keys(), "unused original array node")
        _require(reader.can_frame_refs <= reader.cache.keys(), "unused lazy CAN node")
        return value
    except ImportTransportError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as exc:
        raise ImportTransportError(f"invalid import transport: {exc}") from exc
