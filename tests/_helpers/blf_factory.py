"""Shared Vector BLF + DBC builders for tests.

Both python-can and cantools are optional (python-can is win32-gated in
requirements). Tests using these helpers should ``pytest.importorskip`` both
modules first; the builders assume they are importable.
"""
from __future__ import annotations

import struct
from collections.abc import Sequence
from pathlib import Path


def write_two_message_dbc(path: Path) -> Path:
    """Write a small DBC with two messages / three signals.

    EngineData (0x123): EngineSpeed [rpm, scale 0.25], Throttle [%, scale 0.4]
    VehicleSpeed (0x100): Speed [km/h, scale 0.01]
    """
    import cantools
    from cantools.database.can import Database, Message, Signal
    from cantools.database.conversion import BaseConversion

    def sig(name: str, start: int, length: int, scale: float, unit: str) -> Signal:
        return Signal(
            name=name, start=start, length=length, byte_order="little_endian",
            is_signed=False, unit=unit,
            conversion=BaseConversion.factory(scale=scale, offset=0.0),
        )

    db = Database(messages=[
        Message(
            frame_id=0x123, name="EngineData", length=8, is_extended_frame=False,
            signals=[sig("EngineSpeed", 0, 16, 0.25, "rpm"),
                     sig("Throttle", 16, 8, 0.4, "%")],
        ),
        Message(
            frame_id=0x100, name="VehicleSpeed", length=8, is_extended_frame=False,
            signals=[sig("Speed", 0, 16, 0.01, "km/h")],
        ),
    ])
    cantools.database.dump_file(db, str(path))
    return path


def write_engine_only_dbc(path: Path) -> Path:
    """Write a DBC that matches only the EngineData frames from sample BLFs."""
    import cantools
    from cantools.database.can import Database, Message, Signal
    from cantools.database.conversion import BaseConversion

    def sig(name: str, start: int, length: int, scale: float, unit: str) -> Signal:
        return Signal(
            name=name, start=start, length=length, byte_order="little_endian",
            is_signed=False, unit=unit,
            conversion=BaseConversion.factory(scale=scale, offset=0.0),
        )

    db = Database(messages=[
        Message(
            frame_id=0x123, name="EngineData", length=8, is_extended_frame=False,
            signals=[sig("EngineSpeed", 0, 16, 0.25, "rpm"),
                     sig("Throttle", 16, 8, 0.4, "%")],
        ),
    ])
    cantools.database.dump_file(db, str(path))
    return path


def write_time_named_signal_dbc(path: Path) -> Path:
    """Write a DBC whose 0x123 message carries a signal literally named ``Time``.

    Legal in a DBC and not rare in practice (bus-time / timestamp signals),
    but it collides with the shared time axis a CAN import assembles.
    """
    import cantools
    from cantools.database.can import Database, Message, Signal
    from cantools.database.conversion import BaseConversion

    db = Database(messages=[
        Message(
            frame_id=0x123, name="EngineData", length=8, is_extended_frame=False,
            signals=[
                Signal(
                    name="Time", start=0, length=16, byte_order="little_endian",
                    is_signed=False, unit="ms",
                    conversion=BaseConversion.factory(scale=0.25, offset=0.0),
                ),
                Signal(
                    name="Throttle", start=16, length=8,
                    byte_order="little_endian", is_signed=False, unit="%",
                    conversion=BaseConversion.factory(scale=0.4, offset=0.0),
                ),
            ],
        ),
    ])
    cantools.database.dump_file(db, str(path))
    return path


def write_sample_blf(
    path: Path,
    *,
    n: int = 5,
    dt: float = 0.1,
    t_start: float = 1.0,
) -> Path:
    """Write a BLF with ``n`` EngineData (0x123) + ``n`` VehicleSpeed (0x100)
    frames, matching :func:`write_two_message_dbc`.

    EngineSpeed ramps 800,900,…; Throttle 10,15,…; Speed 20,21,….
    """
    import can
    from can.io import BLFWriter

    enc16 = lambda v: struct.pack("<H", int(v))  # noqa: E731
    writer = BLFWriter(str(path))
    try:
        for i in range(n):
            eng = enc16((800 + i * 100) / 0.25) + bytes([int((10 + i * 5) / 0.4)]) + b"\x00" * 5
            writer.on_message_received(can.Message(
                arbitration_id=0x123, is_extended_id=False, data=eng,
                timestamp=t_start + i * dt))
            spd = enc16((20 + i) / 0.01) + b"\x00" * 6
            writer.on_message_received(can.Message(
                arbitration_id=0x100, is_extended_id=False, data=spd,
                timestamp=t_start + 0.05 + i * dt))
    finally:
        writer.stop()
    return path


def write_raw_blf(
    path: Path,
    *,
    frames: Sequence[tuple[int, bytes, float]] = (
        (0x1F3, b"\x01\x02\x03", 0.0),
        (0x1F3, b"\x04\x05\x06", 0.1),
        (0x200, b"\xAA\xBB", 0.05),
    ),
) -> Path:
    """Write an arbitrary BLF from ``(arbitration_id, data, timestamp)`` tuples
    — for exercising the database-free raw-byte fallback."""
    import can
    from can.io import BLFWriter

    writer = BLFWriter(str(path))
    try:
        for arb_id, data, ts in frames:
            writer.on_message_received(can.Message(
                arbitration_id=arb_id, is_extended_id=False,
                data=data, timestamp=ts))
    finally:
        writer.stop()
    return path


def engine_payload(i: int = 0) -> bytes:
    """One EngineData (0x123) payload matching :func:`write_two_message_dbc`."""
    return _sample_frame_payloads(i + 1)[i][0]


def speed_payload(i: int = 0) -> bytes:
    """One VehicleSpeed (0x100) payload matching :func:`write_two_message_dbc`."""
    return _sample_frame_payloads(i + 1)[i][1]


def make_can_frames(
    parts: Sequence[tuple[int, int, bytes]],
    *,
    t_start: float = 0.0,
    dt: float = 0.001,
):
    """Build an in-memory ``(timestamp, arbitration_id, payload)`` frame list.

    ``parts`` is a sequence of ``(count, arbitration_id, payload)`` runs
    concatenated in order. Tests use this instead of writing large BLFs or
    extra full-file DBC decodes.
    """
    frames = []
    t = float(t_start)
    for count, arbitration_id, payload in parts:
        for _ in range(int(count)):
            frames.append((t, int(arbitration_id), payload))
            t += dt
    return frames


def make_sampled_can_frames(
    *,
    extra: int = 1_000,
    bulk_id: int = 0x123,
    rare_id: int | None = None,
):
    """Frame list longer than the DBC probe's decode cap.

    Above ``_PROBE_DECODE_CAP`` the probe switches to stratified sampling —
    the path where "sampled" vs "complete" copy and the separate discovery
    budget actually differ from a full scan. ``rare_id`` puts a single frame
    of a second arbitration id at index 1, which the stratified sample never
    picks, modelling the low-frequency-signal case from P0-1.
    """
    from mf4_analyzer.io.blf_format import _PROBE_DECODE_CAP

    bulk = int(_PROBE_DECODE_CAP) + int(extra)
    if rare_id is None:
        return make_can_frames([(bulk, bulk_id, engine_payload())])
    return make_can_frames([
        (1, bulk_id, engine_payload()),
        (1, rare_id, engine_payload()),
        (bulk - 1, bulk_id, engine_payload()),
    ])


def _sample_frame_payloads(n: int = 5):
    """EngineData / VehicleSpeed payloads matching :func:`write_sample_blf`."""
    enc16 = lambda v: struct.pack("<H", int(v))  # noqa: E731
    payloads = []
    for i in range(n):
        eng = (
            enc16((800 + i * 100) / 0.25)
            + bytes([int((10 + i * 5) / 0.4)])
            + b"\x00" * 5
        )
        spd = enc16((20 + i) / 0.01) + b"\x00" * 6
        payloads.append((eng, spd))
    return payloads


def write_sample_asc(
    path: Path,
    *,
    n: int = 5,
    dt: float = 0.1,
    t_start: float = 1.0,
) -> Path:
    """Write a CANoe ASC with the same frame sequence as :func:`write_sample_blf`.

    Inserts two ``SV:`` system-variable lines mid-file so readers must skip
    non-CAN rows. Self-checks with ``ASCReader`` before returning.
    """
    from can.io import ASCReader

    date_line = "date Mon Jan 01 12:00:00 PM 2024"
    lines = [
        date_line,
        "base hex timestamps absolute",
        "no internal events logged",
        f"Begin Triggerblock {date_line}",
    ]
    payloads = _sample_frame_payloads(n)
    mid = max(1, n // 2)
    for i, (eng, spd) in enumerate(payloads):
        if i == mid:
            lines.append("   SV: 1 0 1 ::Test::Var = [01 02]")
            lines.append("   SV: 2 0 1 ::Test::Other = [03 04]")
        t_eng = t_start + i * dt
        t_spd = t_start + 0.05 + i * dt
        eng_hex = " ".join(f"{b:02x}" for b in eng)
        spd_hex = " ".join(f"{b:02x}" for b in spd)
        lines.append(
            f"   {t_eng:.6f} 1  {0x123:03X}             Rx   d 8  {eng_hex}"
        )
        lines.append(
            f"   {t_spd:.6f} 1  {0x100:03X}             Rx   d 8  {spd_hex}"
        )
    lines.append("End TriggerBlock")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")

    reader = ASCReader(str(path))
    try:
        messages = list(reader)
    finally:
        stop = getattr(reader, "stop", None)
        if callable(stop):
            stop()
    assert len(messages) == n * 2, (
        f"write_sample_asc self-check expected {n * 2} frames, got {len(messages)}"
    )
    return path


# ---------------------------------------------------------------------------
# Byte-level BLF builder (2026-12-10 CAN log open speed plan, T0)
#
# python-can's BLFWriter only writes CAN_MESSAGE2 / CAN_FD_MESSAGE with v1
# object headers in zlib containers. The columnar reader must also handle the
# shapes below, so they are assembled with ``struct`` directly. Field layouts
# follow python-can ``can/io/blf.py`` (FILE_HEADER_STRUCT, OBJ_HEADER_*_STRUCT,
# LOG_CONTAINER_STRUCT, CAN_MSG_STRUCT, CAN_FD_MSG_STRUCT,
# CAN_FD_MSG_64_STRUCT, CAN_ERROR_EXT_STRUCT).
# ---------------------------------------------------------------------------

BLF_CAN_MESSAGE = 1
BLF_LOG_CONTAINER = 10
BLF_LIN_MESSAGE = 11
BLF_CAN_ERROR_EXT = 73
BLF_CAN_MESSAGE2 = 86
BLF_GLOBAL_MARKER = 96
BLF_CAN_FD_MESSAGE = 100
BLF_CAN_FD_MESSAGE_64 = 101

_FILE_HEADER = struct.Struct("<4sLBBBBBBBBQQLL8H8H")
_OBJ_BASE = struct.Struct("<4sHHLL")
_OBJ_V1 = struct.Struct("<LHHQ")
_OBJ_V2 = struct.Struct("<LBxHQ8x")
_CONTAINER = struct.Struct("<H6xL4x")
_CAN_MSG = struct.Struct("<HBBL8s")
_CAN_FD_MSG = struct.Struct("<HBBLLBBB5x64s")
_CAN_FD_MSG_64 = struct.Struct("<BBBBLLLLLLLHBBL")
_CAN_ERROR_EXT = struct.Struct("<HHLBBBxLLH2x8s")
_FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


def blf_object(obj_type: int, payload: bytes, *, timestamp: int = 0,
               ten_micros: bool = False, header_version: int = 1,
               object_flags: int | None = None) -> bytes:
    """One ``LOBJ`` object. ``timestamp`` is the raw integer tick count."""
    flags = (1 if ten_micros else 2) if object_flags is None else object_flags
    if header_version == 2:
        header = _OBJ_V2.pack(flags, 0, 0, int(timestamp))
    else:
        header = _OBJ_V1.pack(flags, 0, 0, int(timestamp))
    header_size = _OBJ_BASE.size + len(header)
    size = header_size + len(payload)
    return _OBJ_BASE.pack(b"LOBJ", header_size, header_version, size, obj_type) + header + payload


def can_message_obj(can_id: int, data: bytes, *, channel: int = 1, dlc: int | None = None,
                    extended: bool = False, remote: bool = False, rx: bool = True,
                    message2: bool = False, **kw) -> bytes:
    flags = (0x80 if remote else 0) | (0 if rx else 1)
    payload = _CAN_MSG.pack(channel, flags, len(data) if dlc is None else dlc,
                            can_id | (0x80000000 if extended else 0),
                            bytes(data).ljust(8, b"\0")[:8])
    if message2:
        payload += struct.pack("<LBB2x", 0, 0, 0)
    return blf_object(BLF_CAN_MESSAGE2 if message2 else BLF_CAN_MESSAGE, payload, **kw)


def can_fd_obj(can_id: int, data: bytes, *, channel: int = 1, extended: bool = False,
               remote: bool = False, valid_bytes: int | None = None, **kw) -> bytes:
    length = len(data)
    dlc = next(i for i, n in enumerate(_FD_LENGTHS) if n >= length)
    payload = _CAN_FD_MSG.pack(channel, 0x80 if remote else 0, dlc,
                               can_id | (0x80000000 if extended else 0), 0, 0, 0x1,
                               length if valid_bytes is None else valid_bytes,
                               bytes(data).ljust(64, b"\0"))
    return blf_object(BLF_CAN_FD_MESSAGE, payload, **kw)


def can_fd64_obj(can_id: int, data: bytes, *, channel: int = 1, extended: bool = False,
                 remote: bool = False, valid_bytes: int | None = None,
                 stored_bytes: int | None = None, ext_data_offset: int = 0, **kw) -> bytes:
    """``valid_bytes`` may exceed what is stored (python-can issue 1905)."""
    valid = len(data) if valid_bytes is None else valid_bytes
    stored = bytes(data)[: len(data) if stored_bytes is None else stored_bytes]
    dlc = next((i for i, n in enumerate(_FD_LENGTHS) if n >= valid), 15)
    fd_flags = 0x1000 | (0x0010 if remote else 0)
    payload = _CAN_FD_MSG_64.pack(channel, dlc, valid, 0,
                                  can_id | (0x80000000 if extended else 0), 0, fd_flags,
                                  0, 0, 0, 0, 0, 0, ext_data_offset, 0) + stored
    return blf_object(BLF_CAN_FD_MESSAGE_64, payload, **kw)


def can_error_ext_obj(can_id: int = 0x10, *, channel: int = 1, **kw) -> bytes:
    payload = _CAN_ERROR_EXT.pack(channel, 0, 0, 0, 0, 0, 8, 0, can_id, 0, b"\0" * 8)
    return blf_object(BLF_CAN_ERROR_EXT, payload, **kw)


def other_obj(obj_type: int = BLF_GLOBAL_MARKER, payload: bytes = b"\0" * 24, **kw) -> bytes:
    return blf_object(obj_type, payload, **kw)


def write_blf_objects(path: Path, objects: Sequence[bytes], *, container_size: int = 128 * 1024,
                      compression: int = 2, start=(2024, 1, 1, 1, 12, 0, 0, 0),
                      truncate_tail: int = 0, pad_objects: bool = True) -> Path:
    """Write objects into log containers of ``container_size`` uncompressed bytes.

    Containers split the object stream at arbitrary byte positions, so a
    small ``container_size`` puts objects across container boundaries.
    ``pad_objects`` appends ``size % 4`` zero bytes after each object, as
    python-can's writer does. ``truncate_tail`` drops bytes from the end of
    the finished file.
    """
    import zlib

    stream = b"".join(
        obj + (b"\0" * (len(obj) % 4) if pad_objects else b"") for obj in objects
    )
    body = bytearray()
    for pos in range(0, len(stream), max(1, container_size)):
        chunk = stream[pos:pos + container_size]
        data = zlib.compress(chunk) if compression == 2 else chunk
        container = _CONTAINER.pack(compression, len(chunk)) + data
        size = _OBJ_BASE.size + len(container)
        body += _OBJ_BASE.pack(b"LOBJ", 16, 1, size, BLF_LOG_CONTAINER) + container
        body += b"\0" * (size % 4)
    header = _FILE_HEADER.pack(
        b"LOGG", 144, 5, 0, 0, 0, 4, 0, 0, 0, 144 + len(body), len(stream),
        len(objects), 0, *start, *start,
    ).ljust(144, b"\0")
    raw = bytes(header + body)
    if truncate_tail:
        raw = raw[:-truncate_tail]
    Path(path).write_bytes(raw)
    return Path(path)
