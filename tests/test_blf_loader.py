"""DataLoader.load_blf — Vector BLF (raw CAN) import.

With a DBC, frames decode into named physical signals; without one, payload
bytes surface per CAN id. A2L is never involved (plain CAN → DBC).
"""
import numpy as np
import pytest
from pathlib import Path

can = pytest.importorskip("can", reason="python-can not installed (win32-gated)")
cantools = pytest.importorskip("cantools", reason="cantools not installed")

from mf4_analyzer.io.loader import NO_CAN_FRAMES_MESSAGE, DataLoader  # noqa: E402
from mf4_analyzer.io import blf_format  # noqa: E402
from tests._helpers.blf_factory import (  # noqa: E402
    _sample_frame_payloads,
    engine_payload,
    make_can_frames,
    make_sampled_can_frames,
    write_engine_only_dbc,
    write_raw_blf,
    write_sample_blf,
    write_two_message_dbc,
)


def test_load_blf_with_dbc_decodes_named_signals(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)

    data, channels, units = DataLoader.load_blf(str(blf), dbc_paths=[str(dbc)])

    assert "EngineSpeed" in channels
    assert "Throttle" in channels
    assert "Speed" in channels
    assert "Time" in channels
    # physical scaling applied: EngineSpeed ramps 800,900,1000,1100,1200
    assert data["EngineSpeed"].iloc[0] == pytest.approx(800.0)
    assert data["EngineSpeed"].max() == pytest.approx(1200.0)
    # units carried from the DBC signals
    assert units["EngineSpeed"] == "rpm"
    assert units["Speed"] == "km/h"
    # shared time axis starts at zero (t0-shifted) and is non-decreasing
    t = data["Time"].to_numpy()
    assert t[0] == pytest.approx(0.0)
    assert np.all(np.diff(t) >= 0)


def test_probe_blf_dbc_reports_strong_match(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)

    probe = DataLoader.probe_blf_dbc(str(blf), [str(dbc)])

    assert probe.is_match is True
    assert probe.strength == "strong"
    assert probe.matched_frame_id_count == 2
    assert probe.total_frame_id_count == 2
    assert probe.decoded_sample_count == 10
    assert probe.decode_sample_count == 10
    assert probe.matched_frame_count == 10
    assert set(probe.signal_names) == {"EngineSpeed", "Throttle", "Speed"}


def test_probe_blf_dbc_reports_partial_match_as_weak(tmp_path):
    dbc = write_engine_only_dbc(tmp_path / "engine.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)

    probe = DataLoader.probe_blf_dbc(str(blf), [str(dbc)])

    assert probe.is_match is True
    assert probe.strength == "weak"
    assert probe.matched_frame_id_count == 1
    assert probe.total_frame_id_count == 2
    assert probe.decoded_sample_count == 5
    assert probe.decode_sample_count == 10
    assert probe.matched_frame_count == 5


def test_probe_blf_dbc_reports_no_match_without_raising(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_raw_blf(tmp_path / "raw.blf")

    probe = DataLoader.probe_blf_dbc(str(blf), [str(dbc)])

    assert probe.is_match is False
    assert probe.strength == "none"
    assert probe.decoded_sample_count == 0


def test_load_blf_zoh_holds_between_can_frames(tmp_path):
    """A slower signal (VehicleSpeed) ZOH-holds its last value across the
    higher-rate reference timeline — never linearly ramps."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)

    data, _channels, _units = DataLoader.load_blf(str(blf), dbc_paths=[str(dbc)])

    speed = data["Speed"].to_numpy()
    # every resampled value must equal one of the transmitted Speed values
    transmitted = {20.0, 21.0, 22.0, 23.0, 24.0}
    assert set(np.unique(np.round(speed, 6))).issubset(transmitted)


def test_load_blf_without_dbc_exposes_raw_bytes(tmp_path):
    blf = write_raw_blf(tmp_path / "raw.blf")

    data, channels, units = DataLoader.load_blf(str(blf), dbc_paths=None)

    assert "0x1F3.byte0" in channels
    assert "0x1F3.byte2" in channels
    assert "0x200.byte1" in channels
    assert all(units[c] == "" for c in channels if c != "Time")
    # 0x1F3 byte0 transmitted 0x01 then 0x04
    b0 = data["0x1F3.byte0"].to_numpy()
    assert set(np.unique(b0[~np.isnan(b0)])).issubset({1.0, 4.0})


def test_raw_columns_report_id_and_channel_assembly_progress(tmp_path):
    from mf4_analyzer.io.can_columns import read_blf_columns

    blf = write_raw_blf(tmp_path / "raw.blf")
    columns = read_blf_columns(blf)
    progress = []

    blf_format._raw_blf_columns(
        columns,
        float(columns.times.min()),
        progress_callback=lambda current, total: progress.append((current, total)),
    )

    assert progress[0] == (0, 1000)
    assert progress[-1] == (1000, 1000)
    assert all(total == 1000 for _current, total in progress)
    assert all(
        earlier <= later
        for (earlier, _), (later, _) in zip(progress, progress[1:])
    )

    # The raw fixture has two arbitration IDs and five byte channels. The
    # columnar path has no per-frame phase; each ID and each assembled
    # channel advances its own band.
    values = [current for current, _total in progress]
    assert len([value for value in values if 500 < value <= 750]) == 2
    assert len([value for value in values if 750 < value <= 950]) == 5
    assert values.count(1000) == 1


def test_load_raw_blf_progress_continues_after_read_phase(tmp_path):
    blf = write_raw_blf(tmp_path / "raw.blf")
    progress = []

    DataLoader.load_blf(
        str(blf),
        dbc_paths=None,
        progress_callback=lambda current, total: progress.append((current, total)),
    )

    values = [current for current, total in progress if total == 1000]
    assert values == sorted(values)
    assert values[-1] == 1000
    assert any(400 < value < 1000 for value in values)


def test_load_blf_dbc_mismatch_raises(tmp_path):
    """A DBC whose ids don't appear in the BLF decodes nothing -> clear error."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    # only ids 0x1F3 / 0x200 — neither is in the DBC (0x123 / 0x100)
    blf = write_raw_blf(tmp_path / "raw.blf")

    with pytest.raises(ValueError, match="没有任何帧被解码"):
        DataLoader.load_blf(str(blf), dbc_paths=[str(dbc)])


def test_load_blf_empty_raises(tmp_path):
    blf = write_raw_blf(tmp_path / "empty.blf", frames=())
    with pytest.raises(ValueError, match=NO_CAN_FRAMES_MESSAGE):
        DataLoader.load_blf(str(blf), dbc_paths=None)


def test_probe_large_frame_list_does_not_decode_every_frame(tmp_path, monkeypatch):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    eng, spd = _sample_frame_payloads(1)[0]
    frames = []
    for i in range(10_000):
        frames.append((i * 0.001, 0x123, eng))
        frames.append((i * 0.001 + 0.0005, 0x100, spd))
    calls = []
    real = blf_format._decode_can_payload

    def spy(msg, payload):
        calls.append(1)
        return real(msg, payload)

    monkeypatch.setattr(blf_format, "_decode_can_payload", spy)
    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    # Two independent budgets (P0-1): the statistical sample and the
    # discovery sample are each capped at _PROBE_DECODE_CAP.
    assert len(calls) <= 2 * blf_format._PROBE_DECODE_CAP
    assert len(calls) < len(frames)
    assert probe.discovery_decoded_count <= blf_format._PROBE_DECODE_CAP
    assert probe.strength == "strong"
    assert probe.total_frame_count == 20_000
    assert probe.matched_frame_id_count == 2
    assert probe.decode_sample_count <= blf_format._PROBE_DECODE_CAP
    assert probe.decoded_sample_count == probe.decode_sample_count
    assert probe.decoded_sample_count < probe.total_frame_count
    assert probe.sample_decode_success_ratio == pytest.approx(1.0)
    assert set(probe.signal_names) == {"EngineSpeed", "Throttle", "Speed"}


def test_probe_large_partial_match_stays_weak_without_full_decode(
    tmp_path, monkeypatch,
):
    dbc = write_engine_only_dbc(tmp_path / "engine.dbc")
    eng, spd = _sample_frame_payloads(1)[0]
    frames = []
    for i in range(10_000):
        frames.append((i * 0.001, 0x123, eng))
        frames.append((i * 0.001 + 0.0005, 0x100, spd))
    calls = []
    real = blf_format._decode_can_payload

    def spy(msg, payload):
        calls.append(1)
        return real(msg, payload)

    monkeypatch.setattr(blf_format, "_decode_can_payload", spy)
    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    assert len(calls) <= blf_format._PROBE_DECODE_CAP
    assert probe.strength == "weak"
    assert probe.matched_frame_id_count == 1
    assert probe.matched_frame_count == 10_000
    assert probe.decode_sample_count <= blf_format._PROBE_DECODE_CAP
    assert 0.4 <= probe.sample_decode_success_ratio <= 0.6
    assert probe.decoded_sample_count <= probe.decode_sample_count


def test_load_blf_defers_zoh_until_column_access(tmp_path, monkeypatch):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    calls = []
    real = blf_format._zoh_resample

    def spy(ref_t, t, v):
        calls.append(1)
        return real(ref_t, t, v)

    monkeypatch.setattr(blf_format, "_zoh_resample", spy)
    data, channels, _units = DataLoader.load_blf(str(blf), dbc_paths=[str(dbc)])

    assert isinstance(data, blf_format.LazyZohFrame)
    from mf4_analyzer.io.channel_frame import ChannelFrame
    assert isinstance(data, ChannelFrame)
    assert calls == []
    speed = data["Speed"].to_numpy()
    assert len(calls) == 1
    data["Speed"].to_numpy()
    assert len(calls) == 1
    transmitted = {20.0, 21.0, 22.0, 23.0, 24.0}
    assert set(np.unique(np.round(speed, 6))).issubset(transmitted)
    # Same-message Throttle shares EngineSpeed's axis (the longest / Time).
    throttle = data["Throttle"].to_numpy()
    assert len(calls) == 1
    assert throttle[0] == pytest.approx(10.0)
    assert "EngineSpeed" in channels


def test_assemble_sorts_unsorted_timestamps():
    t = np.array([3.0, 1.0, 2.0])
    v = np.array([30.0, 10.0, 20.0])
    data, channels, _units = blf_format._assemble_blf_channels(
        {"A": (t, v)}, {"A": "u"}, t0=1.0,
    )
    assert channels == ["Time", "A"]
    assert list(data["Time"]) == pytest.approx([0.0, 1.0, 2.0])
    assert list(data["A"]) == pytest.approx([10.0, 20.0, 30.0])


def test_probe_does_not_present_linear_scale_as_exact_decoded_count(tmp_path):
    """V8H-A01: front-all-hit / tail-all-miss must not look like an exact count."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    eng = engine_payload()
    front = blf_format._PROBE_DECODE_CAP
    tail = 8_192
    frames = make_can_frames([
        (front, 0x123, eng),
        (tail, 0x123, b""),
    ])

    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    assert probe.total_frame_count == front + tail
    assert probe.decode_sample_count <= blf_format._PROBE_DECODE_CAP
    assert probe.decoded_sample_count <= probe.decode_sample_count
    assert probe.decoded_sample_count < probe.total_frame_count
    # Sample stays in the sample domain; do not claim a file-wide exact decode.
    assert probe.decoded_sample_count != probe.total_frame_count
    if probe.estimated_decoded_frame_ratio is not None:
        assert 0.0 <= probe.estimated_decoded_frame_ratio <= 1.0
        assert probe.estimated_decoded_frame_ratio < 0.999


def test_statistical_sample_covers_front_mid_and_tail(tmp_path, monkeypatch):
    """V8H-A02: bursty hit rates must not be estimated from the front cap only."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    eng = engine_payload()
    unique_front = blf_format._PROBE_DECODE_CAP
    region = 6_000
    frames = make_can_frames(
        [(1, 0x1000 + i, b"\x00") for i in range(unique_front)]
        + [
            (region, 0x123, eng),
            (region, 0x999, b"\x00"),
            (region, 0x123, eng),
        ],
    )

    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])
    statistical = blf_format._statistical_probe_indices(frames)
    n = len(frames)
    front_end, mid_end = n // 3, 2 * n // 3

    assert statistical
    assert min(statistical) < front_end
    assert any(front_end <= index < mid_end for index in statistical)
    assert max(statistical) >= mid_end
    assert probe.decoded_sample_count > 0
    assert "front" in probe.sampling_strategy
    assert "mid" in probe.sampling_strategy
    assert "tail" in probe.sampling_strategy


def test_discovery_first_per_id_is_not_in_statistical_denominator(tmp_path):
    """V8H-A02: first-of-each-ID discovery frames are not the ratio denominator."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    unique = 200
    body = 12_000
    frames = make_can_frames(
        [(1, 0x2000 + i, b"\x00") for i in range(unique)]
        + [(body, 0x123, engine_payload())],
    )

    discovery = blf_format._discovery_probe_indices(frames)
    statistical = blf_format._statistical_probe_indices(frames)
    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    assert discovery != statistical
    assert probe.decode_sample_count == len(statistical)
    assert probe.decode_sample_count != len(discovery)


def test_rare_matched_id_keeps_its_signal_names_on_a_large_log(tmp_path):
    """P0-1: discovery owns its own budget, so a low-frequency ID still matches.

    30000 frames where the only DBC-defined ID (0x123) is transmitted once,
    at index 1 — outside the stratified statistical sample. Before the fix
    the discovery pass was funded from ``cap - len(statistical)`` (always 0
    on a log above the cap), so ``signal_names`` came back empty and the
    whole DBC was reported as a mismatch even though it decodes fine.
    """
    dbc = write_engine_only_dbc(tmp_path / "engine.dbc")
    frames = make_can_frames([
        (1, 0x777, b"\x00"),
        (1, 0x123, engine_payload()),
        (29_998, 0x777, b"\x00"),
    ])
    statistical = blf_format._statistical_probe_indices(frames)
    assert 1 not in set(statistical), "fixture must keep 0x123 out of the sample"

    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    assert probe.total_frame_count == 30_000
    assert probe.is_match is True
    assert set(probe.signal_names) == {"EngineSpeed", "Throttle"}
    assert probe.discovery_decoded_count >= 1
    # Discovery feeds names only: it must stay out of the statistical ratio.
    assert probe.decoded_sample_count == 0
    assert probe.decode_sample_count == len(statistical)
    assert probe.sample_decode_success_ratio == 0.0
    assert probe.strength == "weak"


def test_discovery_scan_runs_only_when_the_sample_is_incomplete(
    tmp_path, monkeypatch,
):
    """P0-1: the O(n) discovery scan lives in the branch that consumes it."""
    dbc = write_engine_only_dbc(tmp_path / "engine.dbc")
    scans = []
    real = blf_format._discovery_probe_indices

    def spy(frames, *args, **kwargs):
        scans.append(len(frames))
        return real(frames, *args, **kwargs)

    monkeypatch.setattr(blf_format, "_discovery_probe_indices", spy)

    small = make_can_frames([(5, 0x123, engine_payload())])
    blf_format._probe_blf_dbc_frames(small, [str(dbc)])
    assert scans == [], "a complete scan already decoded every frame"

    large = make_can_frames([
        (1, 0x123, engine_payload()),
        (blf_format._PROBE_DECODE_CAP + 1, 0x777, b"\x00"),
    ])
    blf_format._probe_blf_dbc_frames(large, [str(dbc)])
    assert scans == [len(large)], "discovery must scan exactly once, when used"


def test_probe_progress_uses_two_sub_intervals_and_hits_100_only_at_the_end(
    tmp_path,
):
    """§4.1: the ID scan reported 100% before any decoding had happened.

    Same rule the ASC reader already follows — 100% means "the result
    exists", not "one phase finished".
    """
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = make_sampled_can_frames(rare_id=0x100)
    progress = []

    blf_format._probe_blf_dbc_frames(
        frames,
        [str(dbc)],
        progress_callback=lambda current, total: progress.append((current, total)),
    )

    assert progress
    totals = {total for _current, total in progress}
    assert len(totals) == 1
    total = totals.pop()
    values = [current for current, _total in progress]
    assert values == sorted(values), "progress must stay monotonic"
    assert values.count(total) == 1, "100% must be emitted exactly once"
    assert values[-1] == total, "100% must be the last thing emitted"
    # Both phases have to move the bar, in their own halves of the scale.
    assert any(0 < value <= total // 2 for value in values)
    assert any(total // 2 < value < total for value in values)


def test_cancelled_probe_never_reports_100_percent(tmp_path):
    """§4.1: a probe that never produced a result must not claim completion."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = make_can_frames([(20_000, 0x123, engine_payload())])
    progress = []
    polls = 0

    def cancel_check():
        # Cancel *after* the ID scan, inside the decode phase — that is
        # where the old code re-emitted 100% on every decode step.
        nonlocal polls
        polls += 1
        return polls >= 20_300

    probe = blf_format._probe_blf_dbc_frames(
        frames,
        [str(dbc)],
        progress_callback=lambda current, total: progress.append((current, total)),
        cancel_check=cancel_check,
    )

    assert probe.sampling_complete is False
    assert progress, "the scan phase must still report real progress"
    assert all(current < total for current, total in progress)


def test_zero_frame_probe_states_why_it_could_not_conclude(tmp_path):
    """§4.1 / D1: an empty frame list is a reason, not a silent success."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")

    probe = blf_format._probe_blf_dbc_frames([], [str(dbc)])

    assert probe.total_frame_count == 0
    assert probe.is_match is False
    assert probe.sampling_complete is False
    assert probe.estimate_unavailable_reason == "no_frames"
    assert probe.estimated_decoded_frame_ratio is None


def test_cancelled_probe_leaves_estimates_empty_with_reason(tmp_path):
    """V8H-A04: user cancel must not invent a scaled exact decode count."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = make_can_frames([(20_000, 0x123, engine_payload())])

    probe = blf_format._probe_blf_dbc_frames(
        frames, [str(dbc)], cancel_check=lambda: True,
    )

    assert probe.sampling_complete is False
    assert probe.estimated_decoded_frame_ratio is None
    assert probe.estimate_unavailable_reason
    assert "cancel" in probe.estimate_unavailable_reason.lower()


def test_truncated_probe_leaves_estimates_empty_with_reason(tmp_path):
    """V8H-A04: a truncated tail must not fill estimate fields."""

    class TruncatedFrames(list):
        def __getitem__(self, index):
            if isinstance(index, int) and index >= 12_000:
                raise IndexError("truncated BLF tail")
            return super().__getitem__(index)

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = TruncatedFrames(make_can_frames([(16_000, 0x123, engine_payload())]))

    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    assert probe.estimated_decoded_frame_ratio is None
    assert probe.sampling_complete is False
    assert probe.estimate_unavailable_reason
    assert "truncat" in probe.estimate_unavailable_reason.lower()


def test_corrupt_tail_leaves_estimates_empty_with_reason(tmp_path):
    """V8H-A04: corrupt statistical samples empty estimates with a reason."""
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = make_can_frames([(12_000, 0x123, engine_payload())])
    start = 2 * len(frames) // 3
    for index in range(start, len(frames)):
        timestamp, arbitration_id, _payload = frames[index]
        frames[index] = (timestamp, arbitration_id, object())

    probe = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])

    assert probe.estimated_decoded_frame_ratio is None
    assert probe.sampling_complete is False
    assert probe.estimate_unavailable_reason
    assert "corrupt" in probe.estimate_unavailable_reason.lower()


def test_blf_sample_origin_excludes_initial_fill_and_intermediate_holds(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    path = write_sample_blf(tmp_path / "bus.blf")
    frame, channels, units = DataLoader.load_blf(str(path), dbc_paths=[str(dbc)])
    from mf4_analyzer.io.file_data import FileData

    source = FileData(path, frame, channels, units)
    before = frame.zoh_materialization_count
    origin = source.sample_origin_for("Speed")
    assert origin.measured_mask().tolist() == [False, True, True, True, True]
    assert origin.offset_at(1) == pytest.approx(-0.05, abs=1e-6)
    assert frame.zoh_materialization_count == before


def test_zoh_sample_origin_keeps_the_record_that_the_grid_displays():
    from mf4_analyzer.io.blf_format import LazyZohFrame

    reference = np.arange(4.0)
    frame = LazyZohFrame(reference, {
        "lagged": (np.array([0.2, 0.5, 0.5, 2.0, 4.0]), np.array([1., 2., 3., 4., 5.])),
    }, ["Time", "lagged"])
    origin = frame.sample_origin_for("lagged")
    np.testing.assert_array_equal(origin.slots, [1, 2])
    np.testing.assert_allclose(origin.offset_s, [-0.5, 0.0])
    np.testing.assert_allclose(frame.get_column("lagged"), [1., 3., 4., 4.])


# ---------------------------------------------------------------------------
# Probe on a scan summary equals the frame-list probe (spec 2026-12-10 A7)
# ---------------------------------------------------------------------------

def _summary_of(frames, **kw):
    from mf4_analyzer.io.can_columns import CanFrameColumns, summarize_columns

    return summarize_columns(CanFrameColumns.from_frames(frames), fingerprint=(1, 2), **kw)


def _summary_cases():
    from tests._helpers.blf_factory import engine_payload, make_can_frames, speed_payload

    eng, spd = _sample_frame_payloads(1)[0]
    alternating = []
    for i in range(10_000):
        alternating.append((i * 0.001, 0x123, eng))
        alternating.append((i * 0.001 + 0.0005, 0x100, spd))
    return {
        "small_complete": make_can_frames([(5, 0x123, engine_payload()), (3, 0x100, speed_payload())]),
        "sampled_rare_id": make_sampled_can_frames(rare_id=0x100),
        "sampled_plain": make_sampled_can_frames(),
        "alternating_large": alternating,
        "partial_match": make_can_frames([(9_000, 0x123, engine_payload()), (4_000, 0x777, b"\x01\x02")]),
        "no_match": make_can_frames([(9_500, 0x555, b"\x00" * 8)]),
        "short_payloads": make_can_frames([(9_000, 0x123, b"\x01"), (100, 0x100, speed_payload())]),
    }


@pytest.mark.parametrize("case", sorted(_summary_cases()))
@pytest.mark.parametrize("dbc_writer", ["two_message", "engine_only"])
def test_summary_probe_equals_frame_probe_synthetic(tmp_path, case, dbc_writer):
    from tests._helpers.blf_factory import write_engine_only_dbc, write_two_message_dbc

    writer = write_two_message_dbc if dbc_writer == "two_message" else write_engine_only_dbc
    dbc = writer(tmp_path / "bus.dbc")
    frames = _summary_cases()[case]
    expected = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])
    got = blf_format._probe_blf_dbc_summary(_summary_of(frames), [str(dbc)])
    assert got == expected


def test_summary_probe_progress_and_cancel(tmp_path):
    from tests._helpers.blf_factory import write_two_message_dbc

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    summary = _summary_of(make_sampled_can_frames(rare_id=0x100))
    progress = []
    blf_format._probe_blf_dbc_summary(
        summary, [str(dbc)], progress_callback=lambda c, t: progress.append((c, t)))
    values = [c for c, _t in progress]
    assert values == sorted(values) and values.count(1000) == 1 and values[-1] == 1000
    cancelled = blf_format._probe_blf_dbc_summary(summary, [str(dbc)], cancel_check=lambda: True)
    assert cancelled.sampling_complete is False
    assert cancelled.estimate_unavailable_reason == "cancelled"
    empty = blf_format._probe_blf_dbc_summary(_summary_of([]), [str(dbc)])
    assert empty.estimate_unavailable_reason == "no_frames"


def test_summary_is_small_and_flags_ids_on_several_channels():
    from mf4_analyzer.io.can_columns import CanFrameColumns, summarize_columns

    frames = make_sampled_can_frames(extra=200_000, rare_id=0x100)
    channels = [k % 2 for k in range(len(frames))]
    columns = CanFrameColumns.from_frames(frames, channels=channels)
    summary = summarize_columns(columns, fingerprint=(1, 2))
    assert summary.total_frames == len(frames)
    assert len(summary.statistical) == blf_format._PROBE_DECODE_CAP
    assert summary.statistical.nbytes + summary.discovery.nbytes < 512 * 1024
    assert (0x123, (0, 1)) in summary.channel_id_overlap
    assert any("0x123" in w and "通道 1、2" in w for w in summary.warnings)


def test_ids_on_several_channels_are_one_bounded_warning_line():
    """F8: 200 ids shared by two channels used to emit 200 warning lines."""
    from mf4_analyzer.io.can_columns import CanFrameColumns, summarize_columns

    frames = [(k * 0.001, 0x100 + k // 2, b"\x00") for k in range(400)]
    channels = [k % 2 for k in range(400)]
    summary = summarize_columns(
        CanFrameColumns.from_frames(frames, channels=channels), fingerprint=(1, 2))
    assert len(summary.channel_id_overlap) == 200  # the diagnostic data stays complete
    lines = [w for w in summary.warnings if "多个通道" in w or "出现在通道" in w]
    assert len(lines) == 1
    line = lines[0]
    assert "200" in line
    for aid in range(0x100, 0x10A):
        assert f"0x{aid:X}（通道 1、2）" in line
    assert "0x10A" not in line


def test_summary_peak_memory_is_bounded_by_chunks_not_frames():
    """The id histogram, channel overlap and discovery rows used full-length
    int64 copies and whole-array sorts: ~24 bytes per frame on top of the
    columns (an L036 scan peaked 250 MB above its reservation). They now
    work in bounded row chunks."""
    import tracemalloc

    from mf4_analyzer.io.can_columns import CanFrameColumns, summarize_columns

    n = 2_000_000
    rng = np.random.default_rng(7)
    ids = rng.integers(0, 600, n).astype(np.uint32) * 7
    columns = CanFrameColumns(
        np.arange(n, dtype=np.float64), rng.integers(0, 4, n).astype(np.int16), ids,
        np.zeros(n, bool), np.full(n, 8, np.uint16), np.zeros(8 * n, np.uint8),
        np.arange(n + 1, dtype=np.int64) * 8)
    tracemalloc.start()
    try:
        summary = summarize_columns(columns, fingerprint=(1, 2))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert summary.total_frames == n
    assert len(summary.channel_id_overlap) == 600
    # Order of magnitude: below the 4 bytes/frame of the ids column itself.
    assert peak < columns.ids.nbytes, f"summary peak {peak:,} B for {n:,} frames"


@pytest.mark.parametrize("chunk_rows", [1, 7, 64, 1 << 20])
def test_chunked_summary_tables_equal_whole_array_reference(monkeypatch, chunk_rows):
    from mf4_analyzer.io import can_columns
    from mf4_analyzer.io.can_columns import CanFrameColumns, channel_id_overlap, summarize_columns

    monkeypatch.setattr(can_columns, "_SCAN_CHUNK_ROWS", chunk_rows)
    rng = np.random.default_rng(3)
    n = 500
    ids = rng.integers(0, 40, n).astype(np.uint32) * 0x101
    channels = rng.choice(np.array([-1, 0, 1, 5, 300], np.int16), n)
    frames = [(k * 0.01, int(i), bytes([k % 256])) for k, i in enumerate(ids.tolist())]
    columns = CanFrameColumns.from_frames(frames, channels=channels)
    from mf4_analyzer.io.dbc_set import frame_keys

    # Ids above 0x7FF can only be extended frames, so they are keyed as such.
    ids = frame_keys(ids, np.zeros(n, bool))

    pairs = np.unique((ids.astype(np.int64) << 16) | (channels.astype(np.int64) & 0xFFFF))
    expected_overlap = []
    for aid in np.unique(pairs >> 16).tolist():
        chans = tuple((pairs[(pairs >> 16) == aid] & 0xFFFF).astype(np.int16).tolist())
        if len(chans) > 1:
            expected_overlap.append((aid, chans))
    _u, first_rows = np.unique(ids, return_index=True)
    values, counts = np.unique(ids, return_counts=True)

    assert channel_id_overlap(columns) == tuple(expected_overlap)
    assert blf_format._discovery_probe_indices(columns) == tuple(np.sort(first_rows).tolist())
    assert blf_format._discovery_probe_indices(columns, cap=5) == tuple(np.sort(first_rows)[:5].tolist())
    assert blf_format._discovery_probe_indices(columns) == blf_format._discovery_probe_indices(frames)
    summary = summarize_columns(columns, fingerprint=(1, 2))
    assert summary.id_values.tolist() == values.tolist()
    assert summary.id_counts.tolist() == counts.tolist()
    assert summary.channel_id_overlap == tuple(expected_overlap)


X13 = Path(__file__).resolve().parents[1] / "testdoc" / "X13"
X13_DBC = Path(__file__).resolve().parents[1] / "testdoc" / "X13 dbc"


@pytest.mark.parametrize("name", [
    "{4x-CAN X13_SRA 12-step_LoggingBlock}_L031.blf",
    "{4x-CAN X13_SRA 12-step_LoggingBlock}_L030.blf",
    "{4x-CAN X13_SRA GW_LoggingBlock}_L014.blf",
])
def test_summary_probe_equals_frame_probe_x13(name):
    from mf4_analyzer.io.can_columns import read_blf_columns, summarize_columns

    path = X13 / name
    dbcs = sorted(p for p in X13_DBC.glob("*.dbc") if "_Filled" not in p.name)
    if not path.exists() or len(dbcs) != 3:
        pytest.skip(f"real sample not present: {path} / {X13_DBC}")
    columns = read_blf_columns(path)
    frames = list(columns)
    summary = summarize_columns(columns, path)
    for dbc in dbcs:
        expected = blf_format._probe_blf_dbc_frames(frames, [str(dbc)])
        got = blf_format._probe_blf_dbc_summary(summary, [str(dbc)])
        assert got == expected, dbc.name


# ---------------------------------------------------------------------------
# Decode cost estimate on the probe (follow-up plan T5)
# ---------------------------------------------------------------------------

_MUX_DBC = '''VERSION ""

NS_ :

BS_:

BU_: ECU

BO_ 259 Mux: 8 ECU
 SG_ Sel M : 0|8@1+ (1,0) [0|0] "" ECU
 SG_ A m0 : 8|16@1+ (0.5,0) [0|0] "" ECU
 SG_ B m1 : 8|16@1- (1,0) [0|0] "" ECU
 SG_ C : 24|8@1+ (1,0) [0|0] "" ECU
 SG_ D m1 : 40|8@1+ (1,0) [0|0] "" ECU
'''


def _estimate_frames():
    from tests._helpers.blf_factory import speed_payload

    return make_can_frames([
        (900, 0x123, engine_payload()),
        (300, 0x100, speed_payload()),
        (50, 0x777, b"\x01\x02"),
    ])


def _decoded_charge(frames, dbc_paths):
    from mf4_analyzer.io.can_columns import CanFrameColumns
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    limits = ImportLimits(max_memory_bytes=1 << 40, max_output_bytes=1 << 39)
    with budget_context(limits) as budget:
        blf_format._decode_blf_columns(CanFrameColumns.from_frames(frames), dbc_paths, 0.0)
    return sum(amount for label, amount, _unit in budget._components
               if label == "CAN decoded signals")


def test_probe_estimates_the_decode_cost_from_the_full_histogram(tmp_path):
    from tests._helpers.blf_factory import speed_payload

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frames = _estimate_frames()
    probe = blf_format._probe_blf_dbc_summary(_summary_of(frames), [str(dbc)])

    # EngineData: 2 signals + 1 shared time; VehicleSpeed: 1 signal + 1 time;
    # 0x777 is not in the DBC.
    decoded = 900 * (2 + 1) * 8 + 300 * (1 + 1) * 8
    payload = 900 * len(engine_payload()) + 300 * len(speed_payload()) + 50 * 2
    columns = 1250 * (8 + 2 + 4 + 1 + 2 + 8) + 8 + payload   # column_bytes
    frame_index = 16 * 1250   # keys, their sort order, sorted keys
    largest_message = 900 * (8 + 60)                           # msg.length + per-row bytes
    assert probe.estimated_decoded_bytes == decoded
    assert probe.estimated_decode_memory_bytes == columns + frame_index + largest_message + decoded
    # Resident: that ledger, the interpreter, and read buffers up to their bound.
    ledger = probe.estimated_decode_memory_bytes
    assert probe.estimated_process_bytes == ledger + (128 << 20) + columns
    assert blf_format._decode_process_bytes(ledger, 1 << 40) == ledger + (224 << 20)
    # The decode child charges exactly this output for plain messages.
    assert _decoded_charge(frames, [str(dbc)]) == decoded


def test_probe_estimate_bounds_a_multiplexed_message_from_above(tmp_path):
    dbc = tmp_path / "mux.dbc"
    dbc.write_text(_MUX_DBC, encoding="ascii")
    frames = [(k * 0.001, 0x103, bytes([k % 2, 1, 2, 3, 4, 5, 6, 7])) for k in range(1000)]
    probe = blf_format._probe_blf_dbc_summary(_summary_of(frames), [str(dbc)])

    # One frame decodes at most Sel, C and the larger branch (B, D): 4 signals,
    # each charged as if it had its own time array.
    assert probe.estimated_decoded_bytes == 1000 * 4 * 16
    assert probe.estimated_decoded_bytes >= _decoded_charge(frames, [str(dbc)])


def test_decode_estimate_never_changes_the_probe_decision(tmp_path):
    from dataclasses import asdict, replace

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    probe = blf_format._probe_blf_dbc_summary(_summary_of(_estimate_frames()), [str(dbc)])
    assert probe.estimated_decoded_bytes is not None
    decision = ("is_match", "strength", "sample_match_ratio", "sample_decode_success_ratio",
                "estimated_decoded_frame_ratio", "matched_frame_id_ratio")
    for estimate in (None, 0, 1 << 60):
        other = replace(probe, estimated_decoded_bytes=estimate,
                        estimated_decode_memory_bytes=estimate)
        assert {name: getattr(other, name) for name in decision} == {
            name: getattr(probe, name) for name in decision}
    # Every earlier field is untouched by the estimate.
    earlier = {k: v for k, v in asdict(probe).items() if not k.startswith("estimated_decode")}
    without = blf_format.BlfDbcProbe(**earlier)
    assert {k: v for k, v in asdict(without).items() if not k.startswith("estimated_decode")} == earlier


def test_can_attempt_estimate_requires_a_complete_scan_and_bounds_truncation(tmp_path):
    from dataclasses import replace

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    full_payload = engine_payload()
    frames = [(0.003, 0x123, full_payload), (0.001, 0x123, full_payload[:2]),
              (0.002, 0x123, full_payload)]
    summary = _summary_of(frames)
    probe = blf_format._probe_blf_dbc_summary(summary, [str(dbc)])
    estimate = probe.memory_estimate

    assert estimate is not None
    assert estimate["output_bytes"] > _decoded_charge(frames, [str(dbc)])
    assert estimate["ledger_bytes"] >= probe.estimated_decode_memory_bytes
    assert estimate["worker_bytes"] >= estimate["ledger_bytes"]
    assert estimate["receive_bytes"] > estimate["output_bytes"]
    assert probe.dbc_binding.configuration_digest
    complete_frames = [(time, key, full_payload) for time, key, _payload in frames]
    complete_probe = blf_format._probe_blf_dbc_summary(_summary_of(complete_frames), [str(dbc)])
    assert estimate["output_bytes"] - complete_probe.memory_estimate["output_bytes"] == 8 * len(frames)
    incomplete = blf_format._probe_blf_dbc_summary(
        replace(summary, scan_complete=False), [str(dbc)],
    )
    assert incomplete.memory_estimate is None
    assert incomplete.estimated_decoded_bytes == probe.estimated_decoded_bytes


def test_can_attempt_estimate_excludes_unbounded_object_decode(tmp_path):
    dbc = tmp_path / "bus.dbc"
    dbc.write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\n'
        'BO_ 291 Wide: 8 ECU\n'
        ' SG_ Wide : 0|64@1+ (1,0) [0|0] "" ECU\n',
        encoding="ascii",
    )
    probe = blf_format._probe_blf_dbc_summary(
        _summary_of([(0.0, 0x123, b"\x01" * 8)]), [str(dbc)],
    )

    assert probe.is_match
    assert probe.memory_estimate is None


# ---------------------------------------------------------------------------
# The estimate follows the stored width and stays an upper bound
# (memory spec 2026-12-29 D2)
# ---------------------------------------------------------------------------

_BOUND_DBC = _MUX_DBC + '''
BO_ 256 Plain: 8 ECU
 SG_ P8 : 0|8@1+ (1,0) [0|0] "" ECU
 SG_ P12 : 8|12@1- (0.1,0) [0|0] "" ECU
 SG_ P32 : 32|32@1+ (1,-5) [0|0] "" ECU

BO_ 257 Wide: 8 ECU
 SG_ W40 : 0|40@1+ (1,0) [0|0] "" ECU
 SG_ W4 : 40|4@1+ (1,0) [0|0] "" ECU

BO_ 258 Fallback: 8 ECU
 SG_ F60 : 0|60@1+ (1,0) [0|0] "" ECU
 SG_ F4 : 60|4@1+ (1,0) [0|0] "" ECU
'''


def _ledger_and_wire(frames, dbc, tmp_path):
    """``(decoded charge, all decode charges, transport numeric bytes)``."""
    from mf4_analyzer.io import import_transport
    from mf4_analyzer.io.can_columns import CanFrameColumns, column_bytes
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    columns = CanFrameColumns.from_frames(frames)
    limits = ImportLimits(max_memory_bytes=1 << 40, max_output_bytes=1 << 39)
    with budget_context(limits) as budget:
        result = blf_format._decode_blf_columns(columns, [str(dbc)], 0.0)
    decoded = sum(amount for label, amount, _unit in budget._components
                  if label == "CAN decoded signals")
    retained = column_bytes(len(columns), columns.payload.size)
    directory = tmp_path / "wire"
    directory.mkdir()
    writer = import_transport._Writer(directory, 1 << 39)
    writer.publish(result, "bound")
    return decoded, retained + budget.used_bytes, writer.numeric_bytes


def _bound_frames(case):
    rng = np.random.default_rng(9)

    def random_bytes():
        return rng.integers(0, 256, 8, dtype=np.uint8).tobytes()

    if case == "plain":
        ids = [(0x100, random_bytes()) for _ in range(6000)]
    elif case == "constant":
        ids = [(0x100, bytes(range(8)))] * 6000
    elif case == "just_short":
        ids = [(0x100, random_bytes()) for _ in range(4095)]
    elif case == "short_and_wide":
        ids = [(0x101, random_bytes()) for _ in range(5000)] + [(0x100, random_bytes())] * 100
    elif case == "fallback":
        ids = [(0x102, random_bytes()) for _ in range(4500)]
    elif case == "mux_even":  # both branches stay below 4096 samples
        ids = [(0x103, bytes([k % 2]) + random_bytes()[1:]) for k in range(8190)]
    elif case == "mux_long":
        ids = [(0x103, bytes([k % 3 == 0]) + random_bytes()[1:]) for k in range(20000)]
    elif case == "mux_dropped":  # an undefined multiplexer value drops the frame
        ids = [(0x103, bytes([k % 2 * 2]) + random_bytes()[1:]) for k in range(8190)]
    elif case == "truncated":  # P32 decodes in fewer than 4096 frames
        ids = [(0x100, random_bytes()[:8 if k % 3 == 0 else 3]) for k in range(9000)]
    return [(k * .001, aid, data) for k, (aid, data) in enumerate(ids)]


@pytest.mark.parametrize("case", [
    "plain", "constant", "just_short", "short_and_wide", "fallback", "mux_even", "mux_long",
    "mux_dropped", "truncated",
])
def test_decode_estimate_is_never_below_the_actual_ledger(tmp_path, case):
    dbc = tmp_path / "bound.dbc"
    dbc.write_text(_BOUND_DBC, encoding="ascii")
    frames = _bound_frames(case)
    probe = blf_format._probe_blf_dbc_summary(_summary_of(frames), [str(dbc)])
    decoded, ledger, wire = _ledger_and_wire(frames, dbc, tmp_path)

    # The transport moves no more than what was charged.
    assert wire <= decoded
    guarded = probe.memory_estimate
    assert (guarded is None) == (case == "fallback")
    if guarded is not None:
        assert guarded["output_bytes"] >= wire
        assert guarded["ledger_bytes"] >= ledger
        assert guarded["ledger_bytes"] >= probe.estimated_decode_memory_bytes
    if case == "truncated":
        return  # split time arrays: only the guarded estimate counts them
    assert probe.estimated_decoded_bytes >= decoded
    assert probe.estimated_decode_memory_bytes >= ledger


def test_decode_estimate_uses_the_stored_width_of_long_messages(tmp_path):
    dbc = tmp_path / "bound.dbc"
    dbc.write_text(_BOUND_DBC, encoding="ascii")
    summary = _summary_of(_bound_frames("plain"))
    lookup = blf_format._cached_message_lookup(blf_format._load_dbc_database([str(dbc)]))
    message = lookup(0x100)
    probe = blf_format._probe_blf_dbc_summary(summary, [str(dbc)])
    # At 6000 frames one signal may still fall below 4096 samples and be
    # stored as float64, so its byte-wide raws are not enough of a bound.
    p8, p12, p32 = 8 * 4095, 8 * 4095, 8 * 4095
    assert probe.estimated_decoded_bytes == p8 + p12 + p32 + 8 * 6000
    assert blf_format._decoded_bytes_bound(message, 1_000_000) == (1 + 2 + 4 + 8) * 1_000_000
    assert blf_format._decoded_bytes_bound(message, 4095) == (3 + 1) * 8 * 4095
