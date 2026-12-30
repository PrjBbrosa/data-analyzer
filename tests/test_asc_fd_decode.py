"""End-to-end byte-boundary checks independent of the ASC parser."""
import numpy as np
import pytest

from mf4_analyzer.io.loader import DataLoader


def test_both_asc_layouts_and_blf_decode_same_fd_signals(tmp_path):
    can = pytest.importorskip("can")
    pytest.importorskip("cantools")
    dbc = tmp_path / "marker.dbc"
    dbc.write_text('''VERSION ""

NS_ :

BS_:

BU_: Bench

BO_ 289 Marker: 16 Bench
 SG_ First : 0|8@1+ (1,0) [0|255] "V" Bench
 SG_ Crossing : 60|12@1+ (1,0) [0|4095] "rpm" Bench
 SG_ Last : 120|8@1+ (0.5,-10) [-10|117.5] "deg" Bench
''', encoding="ascii")
    payloads = (bytes(range(16)), bytes(range(16, 32)), bytes(range(32, 48)))
    blf = tmp_path / "markers.blf"
    with can.BLFWriter(str(blf)) as writer:
        for i, data in enumerate(payloads):
            writer.on_message_received(can.Message(
                timestamp=1 + i / 4, channel=0, arbitration_id=0x121,
                is_extended_id=False, is_fd=True, bitrate_switch=True, data=data,
            ))
    paths = [blf]
    for name, layout in (("direction", "Rx 121 1 0 a"), ("id", "121 Rx 1 0 d 10")):
        path = tmp_path / f"{name}.asc"
        path.write_text("base hex timestamps absolute\n" + "".join(
            f"{1 + i / 4:.6f} CANFD 1 {layout} 16 {data.hex(' ')}\n"
            for i, data in enumerate(payloads)), encoding="ascii")
        paths.append(path)

    for path in paths:
        summary = DataLoader.scan_can_log(path)
        assert summary.total_frames == 3
        assert DataLoader.probe_can_summary(summary, [str(dbc)]).is_match
        frame, names, units = DataLoader.load_can_log(
            path, dbc_paths=[str(dbc)], fingerprint=summary.fingerprint)
        np.testing.assert_allclose(frame["Time"], [0, 0.25, 0.5], atol=1e-9)
        for signal, unit, expected in (
            ("First", "V", [0, 16, 32]),
            ("Crossing", "rpm", [0x080, 0x181, 0x282]),
            ("Last", "deg", [-2.5, 5.5, 13.5]),
        ):
            assert signal in names and units[signal] == unit
            np.testing.assert_array_equal(frame[signal], expected)
            # All three signals share the raw event axis, so no ZOH map is needed.
            assert frame.sample_origin_for(signal) is None


def test_asc_record_counts_are_per_file_and_checked_on_transport(tmp_path):
    from mf4_analyzer.io.can_columns import CanLogSummary

    path = tmp_path / "mixed.asc"
    path.write_text(
        "base hex timestamps absolute\n// comment\nBegin TriggerBlock\n"
        "0.1 CANFD 3 Rx 123 1 0 1 1 00\n"
        "0.1 CANFD 1 123 Tx 1 0 d 1 1 01\n"
        "0.2 1 123x Rx d 1 02\n"
        "0.3 L28 10 TransmErr\n0.4 1 ErrorFrame\n0.5 1 123 Rx r\n"
        "0.6 1 Statistic: 1\n0.7 1 something\n"
        "0.8 1 123 Rx d 2 01", encoding="ascii")
    for bounded in (False, True):
        summary = DataLoader.scan_can_log(path, stats_only=bounded)
        expected = dict(classic=1, fd_direction_first=1, fd_id_first=1, lin=1,
                        error=1, remote=1, other=1, unknown=1)
        assert summary.asc_counts == expected
        assert summary.total_frames == 3 and not summary.scan_complete
        assert summary.channel_id_overlap == ((0x123, (0, 2)),)
        raw = summary.to_transport()
        assert CanLogSummary.from_transport(raw).asc_counts == expected
        assert raw.pop("asc_counts") == expected
        assert CanLogSummary.from_transport(raw).asc_counts is None
        for broken in (dict(expected, classic=2), dict(expected, error=-1),
                       dict(expected, lin=True), dict(expected, extra=0), {}, []):
            with pytest.raises(ValueError):
                CanLogSummary.from_transport(dict(raw, asc_counts=broken))
