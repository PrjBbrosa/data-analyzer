"""CANoe ASC CAN-log sniffing, frame reading, and BLF-facade dispatch."""
from __future__ import annotations

import pytest

pytest.importorskip("can", reason="python-can not installed (win32-gated)")
pytest.importorskip("cantools", reason="cantools not installed")

from mf4_analyzer.io.asc_can_format import (
    _read_asc_frames,
    read_asc_outcome,
    sniff_canoe_asc,
)
from mf4_analyzer.io.loader import NO_CAN_FRAMES_MESSAGE, DataLoader
from tests._helpers.asc import python_can_columns, write_truncated_asc
from tests._helpers.blf_factory import (
    write_sample_asc,
    write_sample_blf,
    write_two_message_dbc,
)

_ASC_HEADER = (
    "date Mon Jan 01 12:00:00 PM 2024\n"
    "base hex timestamps absolute\n"
    "no internal events logged\n"
    "Begin Triggerblock Mon Jan 01 12:00:00 PM 2024\n"
)


def _classic_line(timestamp, *, arb_id=0x123, dtype="d"):
    return (
        f"   {timestamp:.6f} 1  {arb_id:03X}             "
        f"Rx   {dtype} 8  01 02 03 04 05 06 07 08\n"
    )


def _write_asc(path, body_lines):
    path.write_text(
        _ASC_HEADER + "".join(body_lines) + "End TriggerBlock\n",
        encoding="ascii",
    )
    return path


def _progress_percents(progress):
    return [100.0 * current / max(1, total) for current, total, *_rest in progress]


def test_sniff_canoe_asc_true_for_sample(tmp_path):
    path = write_sample_asc(tmp_path / "log.asc", n=3)
    assert sniff_canoe_asc(path) is True


def test_sniff_canoe_asc_false_for_tabular_and_edge_cases(tmp_path):
    table = tmp_path / "table.asc"
    table.write_text("Time\tSpeed\n0.0\t10\n0.1\t11\n", encoding="utf-8")
    empty = tmp_path / "empty.asc"
    empty.write_text("", encoding="utf-8")

    assert sniff_canoe_asc(table) is False
    assert sniff_canoe_asc(empty) is False
    assert sniff_canoe_asc(tmp_path / "missing.asc") is False


def test_read_asc_frames_skips_sv_and_preserves_order(tmp_path):
    path = write_sample_asc(tmp_path / "log.asc", n=5, dt=0.1, t_start=1.0)
    frames = _read_asc_frames(path)

    assert len(frames) == 10
    assert frames[0][0] == pytest.approx(1.0)
    assert frames[0][1] == 0x123
    assert frames[1][0] == pytest.approx(1.05)
    assert frames[1][1] == 0x100
    assert len(frames[0][2]) == 8


def test_can_log_columns_dispatch_asc_and_match_blf_decode(tmp_path):
    n = 5
    asc = write_sample_asc(tmp_path / "log.asc", n=n, dt=0.1, t_start=1.0)
    blf = write_sample_blf(tmp_path / "log.blf", n=n, dt=0.1, t_start=1.0)
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")

    asc_frames = list(DataLoader.read_can_log_columns(asc))
    blf_frames = list(DataLoader.read_can_log_columns(blf))
    assert len(asc_frames) == len(blf_frames) == n * 2
    # BLF normalizes container time to the first frame; ASC keeps the
    # written absolute measurement time. Compare relative deltas + payload.
    asc_t0 = asc_frames[0][0]
    blf_t0 = blf_frames[0][0]
    for (at, aid, adata), (bt, bid, bdata) in zip(asc_frames, blf_frames):
        assert (at - asc_t0) == pytest.approx(bt - blf_t0)
        assert aid == bid
        assert adata == bdata

    asc_data, asc_chs, _asc_units = DataLoader.load_can_log(asc, dbc_paths=[str(dbc)])
    blf_data, blf_chs, _blf_units = DataLoader.load_can_log(blf, dbc_paths=[str(dbc)])
    assert set(asc_chs) >= {"Time", "EngineSpeed", "Throttle", "Speed"}
    assert set(asc_chs) == set(blf_chs)
    assert float(asc_data["Time"].iloc[0]) == pytest.approx(0.0)
    for name in ("EngineSpeed", "Throttle", "Speed"):
        assert list(asc_data[name]) == pytest.approx(list(blf_data[name]))


def test_empty_canoe_asc_raises_shared_sentinel(tmp_path):
    path = tmp_path / "empty_log.asc"
    path.write_text(
        "date Mon Jan 01 12:00:00 PM 2024\n"
        "base hex timestamps absolute\n"
        "no internal events logged\n"
        "Begin Triggerblock Mon Jan 01 12:00:00 PM 2024\n"
        "End TriggerBlock\n",
        encoding="ascii",
    )
    assert sniff_canoe_asc(path) is True
    with pytest.raises(ValueError, match=NO_CAN_FRAMES_MESSAGE):
        DataLoader.scan_can_log(path)


def test_read_asc_frames_classic_log_skips_python_can_reader(tmp_path, monkeypatch):
    path = write_sample_asc(tmp_path / "log.asc", n=5)

    def boom(*_args, **_kwargs):
        raise AssertionError("ASCReader should not run on classic CANoe ASC")

    monkeypatch.setattr("can.io.ASCReader", boom)
    frames = _read_asc_frames(path)
    assert len(frames) == 10
    assert frames[0][1] == 0x123


def test_classic_x_is_read_directly(tmp_path, monkeypatch):
    path = _write_asc(tmp_path / "odd.asc", [_classic_line(1.0, dtype="x")])
    expected = python_can_columns(path)
    monkeypatch.setattr("can.io.ASCReader", lambda *_a, **_kw: pytest.fail("unexpected ASCReader"))
    columns = DataLoader.read_can_log_columns(path)
    assert list(columns) == list(expected) == [(1.0, 0x123, bytes(range(1, 9)))]
    assert not columns.warnings


def test_read_asc_frames_matches_python_can_for_fd_and_extended(tmp_path):
    import can
    from can.io import ASCWriter

    path = tmp_path / "mix.asc"
    writer = ASCWriter(str(path))
    try:
        writer.on_message_received(can.Message(
            arbitration_id=0x123, is_extended_id=False, is_fd=False,
            data=bytes(range(8)), timestamp=1.0, is_rx=True,
        ))
        writer.on_message_received(can.Message(
            arbitration_id=0x1ABCDEF, is_extended_id=True, is_fd=True,
            data=bytes(range(16)), timestamp=1.1, is_rx=True,
        ))
    finally:
        writer.stop()

    columns = DataLoader.read_can_log_columns(path)
    expected = python_can_columns(path)
    assert len(columns) == len(expected) == 2
    for name in _COLUMN_NAMES:
        assert getattr(columns, name).tobytes() == getattr(expected, name).tobytes(), name


def test_read_asc_frames_matches_python_can_for_txrq(tmp_path, monkeypatch):
    """TxRq was once silently discarded by an Rx/Tx word-boundary check."""
    path = _write_asc(tmp_path / "txrq.asc", [
        _classic_line(1.0),
        "1.010000 1 456 TxRq d 8 11 12 13 14 15 16 17 18\n",
        "1.020000 CANFD 2 TxRq 457 1 0 2 2 12 34\n",
    ])
    expected = python_can_columns(path)
    monkeypatch.setattr("can.io.ASCReader", lambda *_a, **_kw: pytest.fail("unexpected ASCReader"))
    frames = _read_asc_frames(path)
    assert len(frames) == 3
    assert list(frames) == list(expected)


def test_mixed_asc_progress_advances_monotonically_to_completion(tmp_path):
    path = _write_asc(tmp_path / "late.asc", [
        _classic_line(1.0 + i * 0.01, dtype="x" if i == 800 else "d")
        for i in range(821)
    ])
    progress = []

    def capture(current, total, phase):
        progress.append((current, total, phase))

    frames = _read_asc_frames(path, progress_callback=capture)
    assert len(frames) == 821
    percents = _progress_percents(progress)
    assert percents == sorted(percents)
    assert percents[0] == 0 and percents[-1] == 100
    assert 10 < max(percents[:-1]) < 100
    assert {phase for _, _, phase in progress} == {"读取 CAN 帧"}


def test_asc_does_not_emit_100_if_column_assembly_fails(tmp_path, monkeypatch):
    from mf4_analyzer.io import asc_can_format

    path = write_sample_asc(tmp_path / "busy.asc", n=3)
    progress = []

    def broken(*args, **kwargs):
        raise TypeError("assembly failure")

    monkeypatch.setattr(asc_can_format._AscColumnBuilder, "finish", broken)
    with pytest.raises(TypeError, match="assembly failure"):
        read_asc_outcome(path, lambda current, total: progress.append((current, total)))
    assert progress and all(current < total for current, total in progress)


def test_asc_read_error_keeps_original_type(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_asc_outcome(tmp_path / "missing.asc")


def test_cancel_does_not_emit_success_100(tmp_path):
    from mf4_analyzer.io.asc_can_format import AscParseCancelled

    path = _write_asc(
        tmp_path / "busy.asc",
        [_classic_line(1.0 + index * 0.01) for index in range(200)],
    )
    progress = []
    polls = 0

    def cancel_check():
        nonlocal polls
        polls += 1
        return polls >= 3

    with pytest.raises(AscParseCancelled):
        _read_asc_frames(
            path,
            progress_callback=lambda current, total, phase=None: progress.append(
                (current, total)
            ),
            cancel_check=cancel_check,
        )
    assert polls >= 3
    # No escape hatch: an empty progress list would also pass "never reached
    # 100%" while hiding a reader that reports nothing at all.
    assert progress, "a cancelled read must still have reported real progress"
    assert all(current < total for current, total in progress)
    values = [current for current, _total in progress]
    assert values == sorted(values)


def test_progress_callback_internal_typeerror_is_not_retried_with_fewer_args(
    tmp_path,
):
    """§4.2: a bug *inside* a 3-arg callback must not be misdiagnosed as
    "wrong arity" and retried with two args.

    The coordinator used to probe call shape by actually invoking the
    callback and inspecting which exception came back; any ``TypeError``
    raised from inside a working 3-arg callback (unrelated to argument
    count) triggered a second, duplicate call with two args — running the
    callback's side effects twice for one logical progress tick. The fix
    probes the callback's signature once up front instead of by calling it.
    """
    path = write_sample_asc(tmp_path / "log.asc", n=5)

    reference_ticks = []
    _read_asc_frames(
        path,
        progress_callback=lambda current, total, phase=None: reference_ticks.append(1),
    )

    calls = []

    def flaky(current, total, phase=None):
        calls.append((current, total, phase))
        raise TypeError("boom: unrelated bug inside the callback, not an arity issue")

    frames = _read_asc_frames(path, progress_callback=flaky)
    assert len(frames) == 10
    assert len(calls) == len(reference_ticks), (
        "each progress tick must invoke the callback exactly once; a doubled "
        "count means an internal TypeError was misdiagnosed as wrong arity"
    )


def test_emit_progress_propagates_cancellation_not_swallowed():
    """§4.2: ``AscParseCancelled`` raised from inside a progress callback
    must propagate through the shared ``_emit_progress`` helper.

    The old bare ``except Exception: pass`` was a dead safety net that
    silently ate the cancellation (per-line ``cancel_check`` happened to
    cover for it elsewhere, but this path should not have swallowed it
    either — a lost cancellation signal here is not observable).
    """
    from mf4_analyzer.io.asc_can_format import AscParseCancelled
    from mf4_analyzer.io.blf_format import _emit_progress

    def cancelling_callback(current, total):
        raise AscParseCancelled()

    with pytest.raises(AscParseCancelled):
        _emit_progress(cancelling_callback, 1, 10)


def test_emit_progress_logs_other_callback_failures_instead_of_silence(
    caplog,
):
    """Non-cancellation callback failures stay non-fatal but must leave a
    debug trace instead of a bare ``pass`` (repo-wide "宽泛 except 必须留痕"
    discipline)."""
    import logging as _logging

    from mf4_analyzer.io.blf_format import _emit_progress

    def boom(current, total):
        raise ValueError("unrelated callback bug")

    caplog.set_level(_logging.DEBUG, logger="mf4_analyzer.io.blf_format")
    _emit_progress(boom, 1, 10)  # must not raise
    assert any(
        "progress callback raised" in record.getMessage()
        for record in caplog.records
    )


def test_multiple_asc_warnings_survive_facade_and_both_scans(tmp_path):
    path = write_truncated_asc(tmp_path / "warnings.asc")
    text = path.read_text(encoding="ascii").replace("absolute", "relative")
    text = text.replace("1.010000", "1.005000 3 123 Tx d 2 AB CD\n1.010000")
    path.write_text(text, encoding="ascii")
    warnings = []
    frames = _read_asc_frames(path, warning_callback=warnings.append)
    assert [f[0] for f in frames] == [1.0, 1.005]
    assert len(warnings) == 2
    assert any("相对时间" in w for w in warnings)
    assert any("第 7 行" in w for w in warnings)
    summary = DataLoader.scan_can_log(path)
    bounded = DataLoader.scan_can_log(path, stats_only=True)
    assert summary.scan_complete is bounded.scan_complete is False
    assert summary.warnings == bounded.warnings
    assert len(summary.warnings) == 3
    assert set(warnings).issubset(summary.warnings)
    assert any("通道 1、3" in w for w in summary.warnings)
    assert DataLoader.scan_can_log(write_sample_blf(tmp_path / "log.blf", n=3)).warnings == ()


def test_read_asc_frames_warning_callback_silent_for_complete_file(tmp_path):
    path = write_sample_asc(tmp_path / "log.asc", n=3)
    warnings = []
    _read_asc_frames(path, warning_callback=warnings.append)
    assert warnings == []


def test_bounded_asc_statistics_preserve_normal_scan_facts(tmp_path):
    import numpy as np

    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context

    path = tmp_path / "large.asc"
    lines = [f"{i / 1000:.6f} {i % 3 + 1} 123 Rx d 8 FF 00 AA 00 00 00 00 00\n"
             for i in range(100_000)]
    lines[-3] = lines[-3].replace("Rx", "TxRq")
    lines[-2] = "99.998000 CANFD 3 123 Rx 1 0 d 10 16 " + "AB " * 16 + "\n"
    lines[-1] = "99.999000 CANFD 1 Tx 123 1 0 4 4 01 02 03 04\n"
    _write_asc(path, lines)
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    original = DataLoader.scan_can_log(path, [[str(dbc)]])
    memory = 2560 * 1024
    with budget_context(ImportLimits(max_memory_bytes=memory, max_output_bytes=memory // 2)):
        with pytest.raises(ImportResourceError, match="CAN retained frames"):
            DataLoader.scan_can_log(path)
    with budget_context(ImportLimits(max_memory_bytes=memory, max_output_bytes=memory // 2)):
        bounded = DataLoader.scan_can_log(path, [[str(dbc)]], stats_only=True)
    got, expected = bounded["summary"].to_transport(), original["summary"].to_transport()
    for name in got:
        if name in {"statistical", "discovery"}:
            for column in got[name]:
                np.testing.assert_array_equal(got[name][column], expected[name][column])
        elif isinstance(got[name], np.ndarray):
            np.testing.assert_array_equal(got[name], expected[name])
        else:
            assert got[name] == expected[name], name
    assert bounded["probes"] == original["probes"]
    assert bounded["probes"][0].memory_estimate == original["probes"][0].memory_estimate


def test_bounded_asc_statistics_rejects_unbounded_record(tmp_path):
    from mf4_analyzer.io.import_limits import ImportResourceError

    path = _write_asc(tmp_path / "bad.asc", ["//" + "x" * (2 << 20)])
    with pytest.raises(ImportResourceError, match="ASC statistics record"):
        DataLoader.scan_can_log(path, stats_only=True)


def test_canoe_asc_sample_origin_excludes_initial_fill(tmp_path):
    from mf4_analyzer.io.file_data import FileData
    from tests._helpers.blf_factory import write_sample_asc, write_two_message_dbc

    path = write_sample_asc(tmp_path / "bus.asc")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    frame, channels, units = DataLoader.load_blf(str(path), dbc_paths=[str(dbc)])
    source = FileData(path, frame, channels, units)
    assert not source.sample_origin_for("Speed").is_measured(0)


def test_asc_keeps_zero_based_channels_for_the_cross_channel_diagnostic(tmp_path):
    """F8: ASC columns used to carry channel 0 for every frame, so the D4
    "same id on several channels" diagnostic could never fire for ASC."""
    import can
    from can.io import ASCWriter

    path = tmp_path / "two-channel.asc"
    writer = ASCWriter(str(path))
    try:
        for message in (
            can.Message(arbitration_id=0x123, data=bytes(8), timestamp=1.0, channel=0),
            can.Message(arbitration_id=0x123, data=bytes(8), timestamp=1.1, channel=1),
            can.Message(arbitration_id=0x200, is_fd=True, data=bytes(12), timestamp=1.2,
                        channel=1),
            can.Message(arbitration_id=0x1ABCDEF, is_extended_id=True, data=bytes(8),
                        timestamp=1.3, channel=0),
        ):
            writer.on_message_received(message)
    finally:
        writer.stop()
    oracle = python_can_columns(path).channels.tolist()
    columns = DataLoader.read_can_log_columns(path)
    summary = DataLoader.scan_can_log(path)

    assert oracle == [0, 1, 1, 0]
    assert columns.channels.tolist() == oracle
    # python-can writes these as extended frames (``123x``); the key says so.
    assert summary.channel_id_overlap == ((0x123 | 0x80000000, (0, 1)),)
    assert any("0x123x（通道 1、2）" in w for w in summary.warnings)


# ---------------------------------------------------------------------------
# Cross-format import plan 2026-12-11 T2c: ASC frames go straight into columns
# ---------------------------------------------------------------------------

_COLUMN_NAMES = ("times", "channels", "ids", "extended", "lengths", "payload", "offsets")


def _mixed_asc(path):
    lines = []
    for i in range(700):
        t = 1.0 + i * 0.001
        kind = i % 7
        if kind == 0:
            data = " ".join(f"{(i + j) % 256:02X}" for j in range(8))
            lines.append(f"   {t:.6f} 1  {0x100 + i % 50:03X}             Rx   d 8  {data}\n")
        elif kind == 1:
            lines.append(f"   {t:.6f} 2  {0x1ABC000 + i:X}x       Tx   d 4  01 02 03 {i % 256:02X}\n")
        elif kind == 2:
            lines.append(f"   {t:.6f} 1  200             Rx   r\n")
        elif kind == 3:
            lines.append(f"   {t:.6f} 1  ErrorFrame\n")
        elif kind == 4:
            lines.append(f"// comment {i}\n\n")
        elif kind == 5:
            lines.append(f"   {t:.6f} 3  7FF             Rx   d 0\n")
        else:
            lines.append(f"   {t:.6f} 1  321             Rx   d 2  AA {i % 256:02X}\n")
    return _write_asc(path, lines)


def test_asc_columns_equal_python_can_column_for_column(tmp_path):
    path = _mixed_asc(tmp_path / "mixed.asc")
    columns = DataLoader.read_can_log_columns(str(path))
    expected = python_can_columns(path)
    assert len(columns) == len(expected) == 400
    for name in _COLUMN_NAMES:
        got, want = getattr(columns, name), getattr(expected, name)
        assert got.dtype == want.dtype, name
        assert got.tobytes() == want.tobytes(), name


def test_asc_outcome_frames_remain_a_view_of_the_columns(tmp_path):
    path = _mixed_asc(tmp_path / "mixed.asc")
    outcome = read_asc_outcome(path)
    assert outcome.frame_count == len(outcome.columns) == 400
    assert list(outcome.frames) == list(outcome.columns)
    assert list(outcome.channels) == outcome.columns.channels.tolist()
    assert list(outcome.extended) == outcome.columns.extended.tolist()


# 8-byte payload: 17 B of fixed columns + 8 B payload, 1/8 growth headroom
# rounded up (4 B), and the 8 B offset written at the end.
_ASC_FRAME_COST_8B = 37


def test_asc_frame_budget_charges_column_bytes(tmp_path):
    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context

    frames = 50
    path = _write_asc(tmp_path / "budget.asc",
                      [_classic_line(1.0 + k * 0.01) for k in range(frames)])
    exact = frames * _ASC_FRAME_COST_8B
    with budget_context(ImportLimits(max_memory_bytes=exact, max_output_bytes=exact // 2)) as budget:
        assert len(DataLoader.read_can_log_columns(str(path))) == frames
    assert dict((label, amount) for label, amount, _unit in budget._components)[
        "CAN retained frames"] == exact
    with budget_context(ImportLimits(max_memory_bytes=exact - 1, max_output_bytes=exact // 2)):
        with pytest.raises(ImportResourceError) as caught:
            DataLoader.read_can_log_columns(str(path))
    assert caught.value.label == "CAN retained frames"
    assert caught.value.requested == exact


def test_asc_frame_budget_batches_charges_but_refuses_at_the_same_frame(
        tmp_path):
    """Plan 2026-12-11 T2b: inside the remaining headroom the frames are summed
    without a reserve call; the frame that would cross it flushes the sum and
    is refused exactly where the per-frame charge refused it."""
    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context

    frames = 50
    path = _write_asc(tmp_path / "budget.asc",
                      [_classic_line(1.0 + k * 0.01) for k in range(frames)])
    roomy = ImportLimits(max_memory_bytes=10**9, max_output_bytes=10**8)
    with budget_context(roomy) as budget:
        DataLoader.read_can_log_columns(str(path))
    assert budget.reserve_calls <= 3  # not one per frame
    limit = 30 * _ASC_FRAME_COST_8B + 5
    with budget_context(ImportLimits(max_memory_bytes=limit, max_output_bytes=limit // 2)) as budget:
        with pytest.raises(ImportResourceError) as caught:
            DataLoader.read_can_log_columns(str(path))
    assert budget.used_bytes == 30 * _ASC_FRAME_COST_8B
    assert caught.value.requested == 31 * _ASC_FRAME_COST_8B
    assert caught.value.label == "CAN retained frames"


@pytest.mark.parametrize("stats_only", [False, True])
def test_asc_truncated_last_record_retains_only_complete_frames(tmp_path, stats_only):
    path = write_truncated_asc(tmp_path / "partial.asc")
    summary = DataLoader.scan_can_log(path, stats_only=stats_only)
    assert summary.total_frames == 1
    assert summary.statistical.frame(0) == (1.0, 0x123, bytes(range(1, 9)))
    assert summary.scan_complete is False
    assert len(summary.warnings) == 1
    assert "第 6 行" in summary.warnings[0]


@pytest.mark.parametrize("partial", [
    "CANFD 1 R", "CANFD 1 TxR", "CANFD 1 121 T",
    "CANFD 1 Rx 18FE1234", "CANFD 1 18FE1234",
    "CANFD 1 121 Rx 1 0 d 10",                 # before N
    "CANFD 1 121 Rx 1 0 d 10 1",               # prefix of N=16
    "CANFD 1 121 Rx 1 0 d 10 16 01 02",        # missing payload bytes
    "CANFD 1 121 Rx 1 0 d 2 2 01 A",           # last byte only half-written
    "CANFD 1 Tx 121 1 0 a 16 01 A",
    "1 121 Rx d 2 01",
])
def test_partial_record_requires_unterminated_eof_after_valid_data(tmp_path, partial):
    from mf4_analyzer.io.asc_can_format import AscFormatError

    path = tmp_path / "partial.asc"
    line = "1.010000 " + partial
    prefix = _ASC_HEADER + _classic_line(1.0)
    path.write_text(prefix + line, encoding="ascii")
    columns = read_asc_outcome(path).columns
    assert columns.scan_complete is False
    assert list(columns) == [(1.0, 0x123, bytes(range(1, 9)))]
    assert len(columns.warnings) == 1 and "第 6 行" in columns.warnings[0]

    for text, number in (
        (prefix + line + "\n", 6),
        (prefix + line + "\r\n" + _classic_line(2.0), 6),
        (_ASC_HEADER + line, 5),
    ):
        path.write_bytes(text.encode("ascii"))
        with pytest.raises(AscFormatError, match=f"第 {number} 行"):
            read_asc_outcome(path)


@pytest.mark.parametrize("corrupt", [
    "CANFD 1 Rx 121 1 0 d 10 16 " + "00 " * 16,   # partially converted layout
    "CANFD 1 R ", "CANFD 1 121 T ", "CANFD 1 121 TxR",
    "CANFD 1 18FE1234 ", "CANFD 1 Rx 20000000", "CANFD 1 Rx 800 ",
    "CANFD 1 121 Rx 1 0 d 10 15",                 # cannot become N=16
    "CANFD 1 121 Rx 1 0 d 2 2 01 GG",             # impossible hex suffix
    "CANFD 1 121 Rx 1 0 d 4 4 GG 02",             # bad earlier byte and too few bytes
    "CANFD 1 121 Rx 1 0 d 2 2 AA BB CC",          # extra byte
    "1 121 Rx d 2 01 GG",
])
def test_unterminated_corruption_is_not_a_truncated_suffix(tmp_path, corrupt):
    from mf4_analyzer.io.asc_can_format import AscFormatError

    path = tmp_path / "corrupt.asc"
    path.write_text(_ASC_HEADER + _classic_line(1.0) + "1.010000 " + corrupt, encoding="ascii")
    for stats_only in (False, True):
        with pytest.raises(AscFormatError, match="第 6 行"):
            DataLoader.scan_can_log(path, stats_only=stats_only)
