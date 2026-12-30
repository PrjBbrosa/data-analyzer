"""Classify one ASC record without retaining it or reading ahead.

The caller owns line numbers and the EOF policy.  An incomplete prefix may
only be ignored when the caller has confirmed an unterminated final line.
"""
from __future__ import annotations

import math
import re

_DLC_BYTES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)
_HEX = re.compile(r"[0-9a-fA-F]+").fullmatch
_DIRECTIONS = ("rx", "tx", "txrq")


class AscFormatError(ValueError):
    def __init__(self, message, *, incomplete=False):
        super().__init__(message)
        self.incomplete = incomplete


def fd_direction_first(token: str) -> bool:
    return token.lower() in _DIRECTIONS


def _unsigned(token, base, limit, kind, field):
    # int alone accepts signs, underscores and prefixes not present in ASC.
    if len(token) <= 16 and (token.isdecimal() if base == 10 else _HEX(token)):
        value = int(token, base)
        if value <= limit:
            return value
    raise AscFormatError(f"{kind} 的{field}无效，应为 0～{limit} 范围内的无符号整数。")


def _timestamp(timestamp, kind):
    try:
        time = float(timestamp)
    except ValueError:
        raise AscFormatError(f"{kind} 时间戳无效。") from None
    if "_" in timestamp or not math.isfinite(time):
        raise AscFormatError(f"{kind} 时间戳必须是有限值。")
    return time


def _channel(channel, kind):
    if not channel.isdecimal() or len(channel) > 16 or not 1 <= (number := int(channel)) <= 32768:
        raise AscFormatError(f"{kind} 通道号无效，应为 1～32768。")
    return number - 1


def _identifier(can_id, base, kind, *, unfinished=False):
    extended = can_id.endswith(("x", "X"))
    aid = _unsigned(can_id[:-1] if extended else can_id, base, 0x1fffffff, kind, "报文 ID")
    if not extended and aid > 0x7ff:
        # An extended ID can be interrupted immediately before its suffix.
        raise AscFormatError(f"{kind} 的标准报文 ID 超出范围，扩展 ID 需带 x。",
                             incomplete=unfinished)
    return aid, extended


def _payload(tokens, start, size, base, kind, dlc, trailing_space):
    fields = tokens[start:start + size]
    if base == 16:
        # Spaces stop adjacent odd-width tokens from joining into valid bytes.
        # Check both counts so one four-digit token cannot replace two bytes.
        try:
            data = bytes.fromhex(" ".join(fields))
        except ValueError:
            data = None
        if data is None or len(data) != len(fields):
            for index, token in enumerate(fields, start):
                if not _HEX(token) or len(token) > 2:
                    raise AscFormatError(f"{kind} 数据字节无效。")
                if kind == "CAN FD" and len(token) != 2:
                    raise AscFormatError(
                        "CAN FD 数据字节应为两位十六进制字符。",
                        incomplete=index == len(tokens) - 1 and not trailing_space)
            # Classic CAN also permits single-digit hex bytes.
            data = bytes(int(token, 16) for token in fields)
    else:
        data = bytes(_unsigned(token, 10, 255, kind, "数据字节") for token in fields)
    if len(data) < size:
        raise AscFormatError(
            f"{kind} 数据不完整。DLC {dlc} 对应 {size} 字节，实际仅 {len(data)} 字节。",
            incomplete=True)
    return data


def _classic(tokens, base, trailing_space):
    channel, can_id = tokens[1], tokens[2]
    event = can_id.lower()
    if event == "errorframe":
        return "error"
    if event in ("statistic:", "j1939tp"):
        return "other"
    if len(tokens) < 4:
        return "unknown"
    direction = tokens[3].lower()
    if direction not in _DIRECTIONS:
        markers = ("d", "x", "r")
        if direction in markers and event in _DIRECTIONS:
            raise AscFormatError("CAN 缺少报文 ID。")
        if (direction in markers or (len(tokens) >= 5 and tokens[4].lower() in markers)) and _HEX(
                event.removesuffix("x")):
            raise AscFormatError("CAN 方向缺失或无效，应为 Rx、Tx 或 TxRq。")
        return "unknown"
    time = _timestamp(tokens[0], "CAN")
    channel = _channel(channel, "CAN")
    aid, extended = _identifier(can_id, base, "CAN")
    if len(tokens) < 5:
        raise AscFormatError("CAN 缺少报文类型。", incomplete=True)
    marker = tokens[4].lower()
    if marker == "r":
        return "remote"
    if marker not in ("d", "x"):
        raise AscFormatError("CAN 报文类型无效，应为 d、x 或 r。")
    if len(tokens) < 6:
        raise AscFormatError("CAN 缺少 DLC。", incomplete=True)
    dlc = _unsigned(tokens[5], base, 15, "CAN", "DLC")
    size = min(8, dlc)
    data = _payload(tokens, 6, size, base, "CAN", dlc, trailing_space)
    if len(tokens) > 6 + size and tokens[6 + size].lower() != "length":
        raise AscFormatError(f"CAN 在 {size} 字节数据后存在额外字段。")
    return time, aid, data, channel, extended


def _fd(tokens, base, time_mode, trailing_space):
    direction_first = len(tokens) > 3 and fd_direction_first(tokens[3])
    if (len(tokens) > 3 and tokens[3].lower() == "errorframe") or (
            direction_first and len(tokens) > 4 and tokens[4].lower() == "errorframe"):
        return "error"
    time = _timestamp(tokens[0], "CAN FD")
    if len(tokens) < 3:
        raise AscFormatError("CAN FD 缺少通道。", incomplete=True)
    channel = _channel(tokens[2], "CAN FD")
    if len(tokens) < 4 or (direction_first and len(tokens) < 5):
        raise AscFormatError("CAN FD 缺少方向或报文 ID。", incomplete=True)

    if direction_first:
        aid, extended = _identifier(tokens[4], base, "CAN FD",
                                    unfinished=len(tokens) == 5 and not trailing_space)
        # Vector may put one symbolic name before the two flags.
        flag = 6 if len(tokens) > 5 and not tokens[5].isdecimal() else 5
        dlc_index = flag + 2
        dlc_base = base
    else:
        # A partial direction in this slot belongs to the direction-first layout.
        if len(tokens) == 4 and not trailing_space and tokens[3].lower() in ("r", "t", "txr"):
            raise AscFormatError("CAN FD 方向不完整。", incomplete=True)
        if base != 16 or time_mode != "absolute":
            raise AscFormatError("CAN FD 的 ID 前置格式只支持 base hex timestamps absolute。")
        aid, extended = _identifier(tokens[3], base, "CAN FD",
                                    unfinished=len(tokens) == 4 and not trailing_space)
        if len(tokens) < 5:
            raise AscFormatError("CAN FD 缺少报文方向。", incomplete=True)
        if tokens[4].lower() not in ("rx", "tx"):
            raise AscFormatError(
                "CAN FD 的 ID 前置格式只支持 Rx 或 Tx 方向。",
                incomplete=len(tokens) == 5 and not trailing_space and tokens[4].lower() in ("r", "t"))
        flag, dlc_index, dlc_base = 5, 8, 10

    if len(tokens) > flag and tokens[flag] not in ("0", "1"):
        raise AscFormatError("CAN FD 的 BRS 必须为 0 或 1。")
    if len(tokens) > flag + 1 and tokens[flag + 1] not in ("0", "1"):
        raise AscFormatError("CAN FD 的 ESI 必须为 0 或 1。")
    if not direction_first and len(tokens) > 7 and tokens[7].lower() != "d":
        raise AscFormatError("CAN FD 的 ID 前置格式缺少数据标记 d。")
    if len(tokens) <= dlc_index:
        raise AscFormatError("CAN FD 缺少标志位、数据标记或 DLC。", incomplete=True)
    dlc = _unsigned(tokens[dlc_index], dlc_base, 15, "CAN FD", "DLC")
    size = _DLC_BYTES[dlc]
    start = dlc_index + 2
    if len(tokens) < start:
        raise AscFormatError("CAN FD 缺少数据长度。", incomplete=True)
    declared = tokens[start - 1]
    length = _unsigned(declared, 10, 64, "CAN FD", "数据长度")
    if direction_first and length == 0 and dlc <= 8:
        return "remote"
    if length != size:
        raise AscFormatError(
            f"CAN FD 的 DLC {dlc} 对应 {size} 字节，声明长度为 {length} 字节。",
            incomplete=len(tokens) == start and not trailing_space and str(size).startswith(declared))
    data = _payload(tokens, start, size, base, "CAN FD", dlc, trailing_space)
    # Vector timing/CRC metadata after the declared bytes varies by recorder.
    if not direction_first and len(tokens) > start + size:
        raise AscFormatError(f"CAN FD 的 ID 前置格式在 {size} 字节数据后存在额外字段。")
    return time, aid, data, channel, extended


def parse_record(tokens: list[str], base: int, time_mode: str | None, *, trailing_space=False):
    """Return (time, ID, data, zero-based channel, extended) or an event category."""
    if len(tokens) < 2:
        return "unknown"
    category = tokens[1].lower()
    if category == "canfd":
        return _fd(tokens, base, time_mode, trailing_space)
    if tokens[0].lower() == "canfd" or (
            len(tokens) >= 4 and tokens[0].isdecimal() and tokens[2].lower() in _DIRECTIONS
            and tokens[3].lower() in ("d", "x", "r")):
        raise AscFormatError("CAN 报文缺少时间戳。")
    if category.isdecimal() and len(tokens) >= 3:
        return _classic(tokens, base, trailing_space)
    if category.startswith("l") and category[1:].isdecimal():
        return "lin"
    return "other"
