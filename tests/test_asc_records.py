"""ASC data layouts have hand-written expectations independent of the reader."""

import pytest

from mf4_analyzer.io._asc_records import AscFormatError, parse_record
from mf4_analyzer.io.asc_can_format import read_asc_outcome


def parse(line, base=16, mode="absolute"):
    return parse_record(line.split(), base, mode, trailing_space=line[-1:].isspace())


_PAYLOAD = "00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f"
_HEADER = "base hex timestamps absolute\r\n// known payload\n"


@pytest.mark.parametrize("fields", ["Rx 121 1 0 a 16", "121 Rx 1 0 d 10 16"])
def test_fd_order_preserves_exact_payload(tmp_path, fields):
    path = tmp_path / "complete.asc"
    path.write_bytes(f"{_HEADER}  0.000400\tCANFD 1 {fields} {_PAYLOAD}".encode("ascii"))
    cols = read_asc_outcome(path).columns
    assert cols.scan_complete
    assert cols.times.tolist() == [0.0004]
    assert cols.channels.tolist() == [0]
    assert cols.ids.tolist() == [0x121]
    assert cols.extended.tolist() == [False]
    assert cols.lengths.tolist() == [16]
    assert cols.payload.tobytes() == bytes(range(16))
    assert cols.offsets.tolist() == [0, 16]


def test_swapping_id_and_direction_alone_is_not_a_conversion(tmp_path):
    path = tmp_path / "partial.asc"
    path.write_bytes(f"{_HEADER}0.000400 CANFD 1 Rx 121 1 0 d 10 16 {_PAYLOAD}".encode("ascii"))
    with pytest.raises(AscFormatError, match=r"第 3 行.*DLC"):
        read_asc_outcome(path)


def test_missing_last_data_byte_cannot_borrow_ascwriter_metadata(tmp_path):
    can = pytest.importorskip("can")
    from can.io import ASCWriter

    path = tmp_path / "fd.asc"
    with ASCWriter(str(path)) as writer:
        writer.on_message_received(can.Message(
            arbitration_id=0x121, is_extended_id=False, is_fd=True, data=bytes(range(16)),
            timestamp=1.0, channel=0))
    line = next(line for line in path.read_text().splitlines() if "CANFD" in line)
    assert parse(line)[2] == bytes(range(16))
    tokens = line.split()
    del tokens[9 + 15]
    with pytest.raises(AscFormatError, match="字节"):
        parse(" ".join(tokens))


@pytest.mark.parametrize("dlc,size", list(enumerate(
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64))))
def test_fd_dlc_and_direction_fields(dlc, size):
    data = bytes(range(size))
    direction = "Rx" if dlc % 2 else "Tx"
    flags = f"{dlc % 2} {(dlc // 2) % 2}"
    expected = (1.0, 0x121, data, 45, True)
    vector = f"1.0 CANFD 46 {direction} 121x {flags} {dlc:x} {size} {data.hex(' ')}"
    alternate = f"1.0 CANFD 46 121x {direction} {flags} d {dlc} {size} {data.hex(' ')}"
    assert parse(vector) == (expected if size else "remote")
    assert parse(alternate) == expected


@pytest.mark.parametrize("direction", ["Rx", "Tx", "TxRq"])
@pytest.mark.parametrize("tail", ["0 0 0 0 0 0 0", "0 0 1000 0 0 0 0 0"])
def test_vector_symbolic_name_and_optional_metadata(direction, tail):
    data = bytes(range(64))
    line = f"1.0 CANFD 3 {direction} 1FFFFFFFX Throttle 1 0 f 64 {data.hex(' ')} {tail}"
    assert parse(line) == (1.0, 0x1fffffff, data, 2, True)


@pytest.mark.parametrize("direction", ["Rx", "Tx", "TxRq"])
@pytest.mark.parametrize("kind", ["d", "x"])
def test_classic_can_accepts_single_digit_bytes_and_length_suffix(direction, kind):
    line = f"0.1 1 7FF {direction} {kind} f 0 1 2 3 4 5 6 f Length = 999 BitCount = 12"
    assert parse(line) == (0.1, 0x7ff, bytes([0, 1, 2, 3, 4, 5, 6, 15]), 0, False)


def test_decimal_and_relative_existing_layouts():
    expected = (2.5, 121, bytes([0, 255, 33]), 2, False)
    assert parse("2.5 3 121 Rx d 3 0 255 33", 10, "relative") == expected
    assert parse("2.5 CANFD 3 Rx 121 1 0 3 3 0 255 33", 10, "relative") == expected
    assert parse("2.5 32768 121x Rx d 0") == (2.5, 0x121, b"", 32767, True)


@pytest.mark.parametrize("record,category", [
    ("CANFD 5 Tx ErrorFrame ID 123", "error"),
    ("CANFD 5 ErrorFrame Rx", "error"),
    ("1 ErrorFrame", "error"),
    ("1 123 Tx r", "remote"),
    ("1 123 Rx r 8", "remote"),
    ("CANFD 5 Rx 123 0 0 8 0 0 0 0 0 0 0 0", "remote"),
    ("1 J1939TP FEE3p Rx d 23", "other"),
    ("1 Statistic: Rx d", "other"),
    ("CAN 1 Status:chip", "other"),
    ("SV: x 1", "other"),
    ("L28 22 TransmErr", "lin"),
    ("L25 22 Rx 8", "lin"),
    ("Start of measurement", "other"),
    ("1 Unmapped 42 123 Rx d 8", "unknown"),
])
def test_non_data_records_do_not_match_later_directions(record, category):
    assert parse(f"0.0 {record}") == category


@pytest.mark.parametrize("record", [
    "nan 1 121 Rx d 0", "inf CANFD 1 Rx 121 0 0 1 1 11",
    "0.1 0 123 Rx d 0", "0.1 CANFD 32769 121 Tx 1 1 d 0 0",
    "CANFD 1 121 Rx 1 0 d 1 1 00", "1 123 Rx d 1 00",
    "0.1 1 800 Tx d 0", "0.1 1 20000000x Tx d 0", "0.1 1 GG Rx d 0",
    "0.1 1 123 Yy d 0", "0.1 1 123 Zz x 0", "0.1 1 123 Rx unknown 0",
    "0.1 1 123 Rx d 1 11 22", "0.1 1 123 Rx d 2 11 Length = 70",
    "0.1 1 123 Rx d 10 00 01 02 03 04 05 06 07",
    "0.1 CANFD 1 Tx 121 2 0 1 1 00", "0.1 CANFD 1 121 Rx 0 2 d 1 1 00",
    "0.1 CANFD 1 121 TxRq 1 0 d 0 0", "0.1 CANFD 1 121 Rx 1 0 1 1 00",
    "0.1 CANFD 1 121 Rx 1 0 d 16 1 00", "0.1 CANFD 1 121 Rx 1 0 d 1 1 00 ff",
    "0.1 CANFD 1 Rx 121 1 0 2 2 0102", "0.1 CANFD 1 Rx 121 1 0 2 2 0 102",
    "0.1 CANFD 1 Rx 121 1 0 1 1 GG", "0.1 CANFD 1 Rx 121 1 0 3 3 GG 00",
    "0.1 CANFD 1 Rx 121 1 0 d 0 0", "0.1 CANFD 1 Rx GG 1 0 0 0",
    "0.1 CANFD 1 121 Rx 1 0 d 10 15", "0.1 CANFD 1 121 Rx 1 0 d 10 1 ",
    "inf CANFD 1 Rx", "0.1 CANFD 0 Rx", "0.1 CANFD 1 Zz",
    "0.1 CANFD 1 121 Rx 1 0 d 1 1 A ",
])
def test_invalid_field_must_not_be_mistaken_for_truncation(record):
    with pytest.raises(AscFormatError) as err:
        parse(record)
    assert not err.value.incomplete
    assert "CAN" in str(err.value)


@pytest.mark.parametrize("base,mode", [(10, "absolute"), (16, "relative")])
def test_id_first_declines_unverified_header_modes(base, mode):
    with pytest.raises(AscFormatError):
        parse("0.1 CANFD 1 121 Rx 1 0 d 1 1 01", base, mode)


@pytest.mark.parametrize("line", ["0.1 1 121 Rx d 1 256", "0.1 CANFD 1 Rx 121 1 0 1 1 -1"])
def test_decimal_bytes_must_be_unsigned_octets(line):
    with pytest.raises(AscFormatError):
        parse(line, 10)


def test_new_layout_after_long_classic_prefix_and_bad_timestamp(tmp_path):
    path = tmp_path / "late.asc"
    prefix = _HEADER + ("0.100 1 123 Rx d 2 aa bb\n" * 500)
    path.write_text(prefix + "0.200 CANFD 1 121 Rx 1 0 d 1 1 42\n", encoding="ascii")
    result = read_asc_outcome(path)
    assert result.frame_count == 501 and result.columns.payload[-1] == 0x42
    assert result.counts["fd_id_first"] == 1
    path.write_text(prefix + "no CANFD 1 121 Rx 1 0 d 1 1 42\n", encoding="ascii")
    with pytest.raises(AscFormatError, match="第 503 行.*时间戳"):
        read_asc_outcome(path)


@pytest.mark.parametrize("broken", [
    "1 121 d 1 AA", "1 121x x 1 AA", "1 121 r", "1 Rx d 1 AA", "1 TxRq x 1 AA",
])
def test_missing_classic_column_is_not_an_unknown_event(tmp_path, broken):
    path = tmp_path / "missing.asc"
    path.write_text(_HEADER + "0.0 1 123 Rx d 1 00\n0.1 " + broken + "\n", encoding="ascii")
    with pytest.raises(AscFormatError, match="第 4 行.*(方向|ID)"):
        read_asc_outcome(path)


@pytest.mark.parametrize("body, line", [
    ("base hex timestamps absolute\n0.2 1 123 Rx d 1 11\nbase dec\n0.3 1 123 Rx d 1 11", 3),
    ("0.2 1 123 Rx d 1 11\nbase dec timestamps absolute", 2),
    ("0.2 CANFD 1 123 Rx 1 0 d 1 1 11\nbase dec timestamps absolute", 1),
    ("base hex timestamps absolute\n1_0.2 1 123 Rx d 1 11", 2),
])
def test_no_guessed_time_or_radix(tmp_path, body, line):
    from mf4_analyzer.io.loader import DataLoader

    path = tmp_path / "header.asc"
    path.write_text(body, encoding="ascii")
    for stats_only in (False, True):
        with pytest.raises(AscFormatError, match=f"第 {line} 行.*(base|时间戳)"):
            DataLoader.scan_can_log(path, stats_only=stats_only)
