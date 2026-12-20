from __future__ import annotations

import numpy as np
import pytest
from asammdf import MDF, Signal
from asammdf.blocks.utils import MdfException

from mf4_analyzer.io import loader as loader_module
from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.loader import (
    DataLoader,
    _prepare_mdf_time_series,
    assign_mf4_public_signal_names,
    prepare_shared_time_series,
)
from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
from mf4_analyzer.ui.drawers.batch.input_panel import _default_probe_signals_for
from tests._helpers.mf4_factory import (
    write_conversion_unit_mf4,
    write_signal_groups_mf4,
    write_single_channel_mf4,
    write_source_path_mf4,
    write_text_to_value_mf4,
)


@pytest.fixture
def v1_policy(monkeypatch):
    """Pin the previous longest-axis + interpolation alignment (rollback path)."""
    monkeypatch.setattr(
        loader_module, "MF4_SHARED_ALIGNMENT_POLICY", "shared-longest-axis-v1",
    )


def test_load_mf4_deduplicates_source_path_aliases(tmp_path):
    mf4 = write_source_path_mf4(
        tmp_path / "alias.mf4",
        channels=(("sig", "V", "A_side", (1.0, 2.0, 3.0, 4.0)),),
    )

    df, channels, units = DataLoader.load_mf4(str(mf4))

    assert "sig" in channels
    assert "A_side.sig" not in channels
    assert channels.count("sig") == 1
    assert "sig" in df.columns
    assert units["sig"] == "V"


def test_batch_probe_deduplicates_source_path_aliases(tmp_path):
    mf4 = write_source_path_mf4(
        tmp_path / "alias.mf4",
        channels=(("sig", "V", "A_side", (1.0, 2.0, 3.0, 4.0)),),
    )

    channels = _default_probe_signals_for(str(mf4))

    assert "sig" in channels
    assert "A_side.sig" not in channels


def test_load_mf4_keeps_source_path_when_short_name_is_ambiguous(tmp_path):
    mf4 = write_source_path_mf4(
        tmp_path / "ambiguous.mf4",
        channels=(
            ("sig", "V", "ECU1", (1.0, 2.0, 3.0, 4.0)),
            ("sig", "V", "ECU2", (5.0, 6.0, 7.0, 8.0)),
        ),
    )

    df, channels, units = DataLoader.load_mf4(str(mf4))

    assert "sig" not in channels
    assert "ECU1.sig" in channels
    assert "ECU2.sig" in channels
    assert df["ECU1.sig"].tolist() == pytest.approx([1.0, 2.0, 3.0, 4.0])
    assert df["ECU2.sig"].tolist() == pytest.approx([5.0, 6.0, 7.0, 8.0])
    assert units["ECU1.sig"] == "V"
    assert units["ECU2.sig"] == "V"


def test_load_mf4_reads_unit_from_conversion_block(tmp_path):
    mf4 = write_conversion_unit_mf4(
        tmp_path / "conv_unit.mf4", name="trq", unit="Nm"
    )

    df, channels, units = DataLoader.load_mf4(str(mf4))

    assert "trq" in channels
    assert units["trq"] == "Nm"
    assert df["trq"].tolist() == pytest.approx([1.0, 2.0, 3.0, 4.0])


@pytest.fixture
def simple_group(tmp_path):
    t = np.arange(256) * 0.01
    return write_signal_groups_mf4(tmp_path / "group.mf4", [
        [("a", t + 1, t), ("b", t + 2, t), ("c", t + 3, t)],
    ])


def test_batch_reads_each_group_once_in_interleaved_catalog_order(tmp_path, monkeypatch):
    t = np.arange(256) * 0.01
    path = write_signal_groups_mf4(tmp_path / "interleaved.mf4", [
        [("sig", t + 1, t, "V"), ("a", t + 2, t)],
        [("sig", t + 3, t, "A"), ("b", t + 4, t)],
    ])
    select = MDF.select
    calls = []

    def capture(self, channels, **kwargs):
        assert kwargs["copy_master"] is False and kwargs["validate"] is True
        calls.append(list(channels))
        return select(self, channels, **kwargs)

    monkeypatch.setattr(MDF, "select", capture)
    frame, names, units = DataLoader.load_mf4(str(path))
    assert calls == [[(None, 0, 1), (None, 0, 2)], [(None, 1, 1), (None, 1, 2)]]
    assert names == ["Time", "sig", "sig [1:1]", "a", "b"]
    assert units["sig"] == "V" and units["sig [1:1]"] == "A"
    np.testing.assert_array_equal(frame["sig"], t + 1)
    np.testing.assert_array_equal(frame["sig [1:1]"], t + 3)

    def force_individual_reads(*args, **kwargs):
        raise OSError("batch unavailable")

    monkeypatch.setattr(MDF, "select", force_individual_reads)
    reference, ref_names, ref_units = DataLoader.load_mf4(str(path))
    assert (names, units) == (ref_names, ref_units)
    assert frame.attrs["source_metadata"] == reference.attrs["source_metadata"]
    for output in (frame, reference):
        origin = output.attrs["sample_origin"]
        assert origin.axis_length == len(t)
        assert set(origin.channels) == set(names[1:])
        assert all(entry.kind == "all" for entry in origin.channels.values())
    for name in names:
        assert frame[name].dtype == reference[name].dtype
        assert frame[name].to_numpy().tobytes() == reference[name].to_numpy().tobytes()


@pytest.mark.parametrize("defect", ["missing", "wrong_group", "wrong_index"])
def test_batch_rejects_incomplete_or_misidentified_results(simple_group, monkeypatch, defect):
    select = MDF.select

    def corrupt(self, *args, **kwargs):
        signals = select(self, *args, **kwargs)
        if defect == "missing":
            signals.pop()
        elif defect == "wrong_group":
            signals[-1].group_index += 1
        else:
            signals[-1].channel_index -= 1
        return signals

    monkeypatch.setattr(MDF, "select", corrupt)
    with pytest.raises(RuntimeError):
        DataLoader.load_mf4(str(simple_group))


@pytest.mark.parametrize("error", [OSError, MdfException])
def test_batch_read_failure_retries_group_once_in_order(simple_group, monkeypatch, error):
    calls = []
    get = MDF.get

    def fail_batch(self, *args, **kwargs):
        calls.append("select")
        # A failed get inside asammdf's select can leave a partial master set.
        self._mdf._set_temporary_master(np.array([99.0]))
        raise error("broken group")

    def read_one(self, *, group, index):
        assert self._mdf._master is None
        calls.append((group, index))
        if index == 2:
            raise error("bad channel")
        return get(self, group=group, index=index)

    monkeypatch.setattr(MDF, "select", fail_batch)
    monkeypatch.setattr(MDF, "get", read_one)
    frame, names, _ = DataLoader.load_mf4(str(simple_group))
    assert calls == ["select", (0, 1), (0, 2), (0, 3)]
    assert names == ["Time", "a", "c"]
    np.testing.assert_array_equal(frame["c"], np.arange(256) * 0.01 + 3)
    assert frame.attrs["source_metadata"]["skipped_channels"] == [
        {"name": "b", "reason": "unreadable"},
    ]


def test_batch_programming_error_propagates(simple_group, monkeypatch):
    def fail_batch(*args, **kwargs):
        raise RuntimeError("select bug")

    monkeypatch.setattr(MDF, "select", fail_batch)
    with pytest.raises(RuntimeError, match="select bug"):
        DataLoader.load_mf4(str(simple_group))


@pytest.mark.parametrize("tail", ["complete", "overlap", "eof", OSError, RuntimeError])
def test_batch_checks_fragment_coverage(simple_group, monkeypatch, tail):
    """8.8.35 can suppress stream errors and return full-length np.empty tails."""
    from asammdf.blocks.mdf_v4 import MDF4
    from asammdf.blocks.utils import Fragment

    load = MDF4._load_data
    calls = []

    def split_once(self, group, *args, **kwargs):
        calls.append(group)
        stream = load(self, group, *args, **kwargs)
        if len(calls) == 1:
            first = next(stream)
            size = group.channel_group.samples_byte_nr
            yield Fragment(first.data[:size * 8], 0, 8, None)
            if tail in ("complete", "overlap"):
                offset = 8 if tail == "complete" else 7
                yield Fragment(first.data[size * 8:], offset, 248, None)
            elif tail != "eof":
                raise tail("lost second fragment")
            return
        yield from stream

    monkeypatch.setattr(MDF4, "_load_data", split_once)
    if tail in ("eof", "overlap"):
        message = "incomplete records" if tail == "eof" else "invalid fragment"
        with pytest.raises(RuntimeError, match=message):
            DataLoader.load_mf4(str(simple_group))
        return
    if tail is RuntimeError:
        with pytest.raises(RuntimeError, match="lost second fragment"):
            DataLoader.load_mf4(str(simple_group))
        return
    frame, names, _ = DataLoader.load_mf4(str(simple_group))
    # Only a recoverable read failure should trigger three independent reads.
    assert len(calls) == (4 if tail is OSError else 1)
    assert names == ["Time", "a", "b", "c"]
    for i, name in enumerate(names):
        np.testing.assert_array_equal(frame[name], np.arange(256) * 0.01 + i)


@pytest.mark.parametrize("kind", ["invalid", "array", "text_to_value"])
def test_complex_group_uses_individual_reads_even_for_plain_peers(tmp_path, monkeypatch, kind):
    t = np.arange(4) / 100.0
    if kind == "invalid":
        extra = Signal(np.arange(4.0), t, name="masked",
                       invalidation_bits=np.array([False, True, False, False]))
    elif kind == "array":
        samples = np.zeros(4, dtype=[("matrix", "<f4", (2, 2))])
        samples["matrix"] = np.arange(16).reshape(4, 2, 2)
        extra = Signal(samples, t, name="matrix")
    else:
        path = write_text_to_value_mf4(tmp_path / "text.mf4")
        with MDF(path) as source:
            extra = source.get("gear", raw=True)
    path = tmp_path / "mixed.mf4"
    with MDF(version="4.10") as mdf:
        mdf.append([Signal(t + 1, t, name="a"), Signal(t + 2, t, name="b"), extra],
                   common_timebase=True)
        mdf.save(path, overwrite=True)

    def forbidden(*args, **kwargs):
        pytest.fail("complex group reached select")

    monkeypatch.setattr(MDF, "select", forbidden)
    frame, names, _ = DataLoader.load_mf4(str(path))
    np.testing.assert_array_equal(frame["a"], t + 1)
    np.testing.assert_array_equal(frame["b"], t + 2)
    if kind == "text_to_value":
        np.testing.assert_array_equal(frame["gear"], [0, 1, 1, 0])
    elif kind == "invalid":
        assert not frame.attrs["sample_origin"].channels["masked"].is_measured(1)
    else:
        assert len(names) == 7  # Time, a, b and four array components


def test_batch_skips_linear_expansion_beyond_record_allowance(tmp_path, monkeypatch):
    t = np.arange(256, dtype=float)
    raw = np.arange(256, dtype=np.uint8)
    # A 16-byte record (time + 8 uint8s) accounts for 3 x 16 bytes.
    # The selected float64 arrays alone would require 9 x 8 bytes.
    path = tmp_path / "narrow.mf4"
    with MDF(version="4.10") as mdf:
        mdf.append([
            Signal(raw, t, name=f"s{i}", conversion={"a": 0.5, "b": 2.0})
            for i in range(8)
        ], common_timebase=True)
        mdf.save(path, overwrite=True)

    def forbidden(*args, **kwargs):
        pytest.fail("batch exceeds the record allowance")

    monkeypatch.setattr(MDF, "select", forbidden)
    frame, names, _ = DataLoader.load_mf4(str(path))
    assert len(names) == 9
    np.testing.assert_array_equal(frame["s7"], raw * 0.5 + 2.0)


def test_batch_output_owns_time_and_each_value_column(simple_group, monkeypatch):
    select = MDF.select
    signals = []

    def capture(self, *args, **kwargs):
        signals.extend(select(self, *args, **kwargs))
        return signals

    monkeypatch.setattr(MDF, "select", capture)
    frame, names, _ = DataLoader.load_mf4(str(simple_group))
    assert len(signals) == 3
    for signal in signals:
        assert not np.shares_memory(frame["Time"].to_numpy(), signal.timestamps)
        assert not np.shares_memory(frame[signal.name].to_numpy(), signal.samples)
    frame.loc[0, "a"] = -99.0
    assert frame.loc[0, names].tolist() == [0.0, -99.0, 2.0, 3.0]
    assert signals[0].samples[0] == 1.0


def test_prepare_shares_finite_clock_only_inside_loader_and_owns_values():
    clock = np.arange(5, dtype=np.float64)
    clock.flags.writeable = False
    samples = np.arange(5, dtype=np.float64)
    first, _ = _prepare_mdf_time_series(clock, samples, keep_duplicates=True)
    second, _ = _prepare_mdf_time_series(clock, samples, keep_duplicates=True)
    assert np.shares_memory(first[0], clock)
    assert np.shares_memory(second[0], clock)
    assert first[1].dtype == np.float64 and first[1].flags.owndata
    first[1][0] = -1
    assert samples[0] == second[1][0] == 0
    public_time, public_values = prepare_shared_time_series(clock, samples)
    assert not np.shares_memory(public_time, clock)
    assert not np.shares_memory(public_values, samples)


def test_load_mf4_prefers_signal_unit_over_conversion(tmp_path):
    mf4 = write_single_channel_mf4(tmp_path / "chan_unit.mf4", name="v", unit="V")

    _df, _channels, units = DataLoader.load_mf4(str(mf4))

    assert units["v"] == "V"


def test_prepare_shared_time_series_keeps_last_duplicate():
    tied = prepare_shared_time_series(
        [0.0, 0.01, 0.01, 0.03],
        [0.0, 1.0, 5.0, 9.0],
    )
    assert tied is not None
    assert tied[0].tolist() == pytest.approx([0.0, 0.01, 0.03])
    assert tied[1].tolist() == pytest.approx([0.0, 5.0, 9.0])
    _prepared, facts = _prepare_mdf_time_series(
        [0.0, 0.01, 0.01, 0.03],
        [0.0, 1.0, 5.0, 9.0],
    )
    assert facts["duplicate_time_removed"] == 1
    assert prepare_shared_time_series([0.0, 1.0], [1.0]) is None


def test_prepare_shared_time_series_rejects_clock_reset():
    result = prepare_shared_time_series(
        [0, 1, 2, 0, 1, 2], [10, 11, 12, 20, 21, 22],
    )
    assert result is None
    _prepared, facts = _prepare_mdf_time_series(
        [0, 1, 2, 0, 1, 2], [10, 11, 12, 20, 21, 22],
    )
    assert facts["skip_reason"] == "time-regression"
    assert facts["time_regression_count"] >= 1


@pytest.mark.parametrize("dtype", [np.int16, np.float32, np.float64])
def test_prepare_counts_adjacent_duplicates(dtype):
    samples = np.array([0, 1, 5, 9], dtype=dtype)
    prepared, facts = _prepare_mdf_time_series(
        [0.0, 0.01, 0.01, 0.03], samples,
    )
    assert prepared is not None
    assert prepared[1].tolist() == pytest.approx([0.0, 5.0, 9.0])
    assert facts["duplicate_time_removed"] == 1


def test_prepare_keeps_nan_sample_at_duplicate_time():
    prepared, facts = _prepare_mdf_time_series(
        [0.0, 1.0, 1.0], [1.0, 2.0, np.nan],
    )
    assert prepared is not None
    assert np.isnan(prepared[1][-1])
    assert facts["duplicate_time_removed"] == 1


def test_prepare_rejects_empty_nonfinite_mismatch_and_bad_shape():
    empty, empty_facts = _prepare_mdf_time_series([], [])
    assert empty is None and empty_facts["skip_reason"] == "empty"

    gone, gone_facts = _prepare_mdf_time_series([np.nan, np.inf], [1.0, 2.0])
    assert gone is None and gone_facts["skip_reason"] == "unusable-time"
    assert gone_facts["nonfinite_time_removed"] == 2

    trimmed, trimmed_facts = _prepare_mdf_time_series(
        [0.0, np.nan, 1.0], [1.0, 9.0, 2.0],
    )
    assert trimmed is not None
    assert trimmed[0].tolist() == pytest.approx([0.0, 1.0])
    assert trimmed[1].tolist() == pytest.approx([1.0, 2.0])
    assert trimmed_facts["nonfinite_time_removed"] == 1

    mismatch, mismatch_facts = _prepare_mdf_time_series([0.0, 1.0], [1.0])
    assert mismatch is None and mismatch_facts["skip_reason"] == "length-mismatch"

    grid, grid_facts = _prepare_mdf_time_series([0.0, 1.0], np.ones((2, 2)))
    assert grid is None and grid_facts["skip_reason"] == "non-1d"

    imag, imag_facts = _prepare_mdf_time_series(
        [0.0, 1.0], np.array([1 + 2j, 3 + 4j]),
    )
    assert imag is None and imag_facts["skip_reason"] == "non-1d"

    reset_after_gap, reset_facts = _prepare_mdf_time_series(
        [0.0, np.nan, 1.0, 0.5], [1.0, 2.0, 3.0, 4.0],
    )
    assert reset_after_gap is None
    assert reset_facts["skip_reason"] == "time-regression"


def test_load_mf4_keeps_duplicate_timestamps_for_int_and_float(tmp_path, v1_policy):
    mf4 = write_signal_groups_mf4(
        tmp_path / "duplicate-time.mf4",
        [
            [(
                "long",
                np.array([10, 10, 10, 10], dtype=np.float32),
                [0.0, 0.01, 0.02, 0.03],
                "V",
            )],
            [(
                "short",
                np.array([0, 1, 5, 9], dtype=np.int16),
                [0.0, 0.01, 0.01, 0.03],
                "Nm",
            )],
        ],
    )

    df, channels, units = DataLoader.load_mf4(str(mf4))

    assert channels == ["Time", "long", "short"]
    assert units["short"] == "Nm"
    row = df.loc[np.isclose(df["Time"], 0.02)].iloc[0]
    assert row["short"] == pytest.approx(7.0)
    assert df.attrs["source_metadata"]["skipped_channels"] == []


def test_load_mf4_rejects_a_backward_time_step(tmp_path):
    mf4 = write_signal_groups_mf4(
        tmp_path / "backward.mf4",
        [
            [("clock", [0.0, 0.0, 0.0, 0.0], [0.0, 1.0, 2.0, 3.0])],
            [("wound", [1.0, 4.0, 2.0, 3.0], [0.0, 3.0, 1.0, 2.0])],
        ],
    )

    df, channels, _units = DataLoader.load_mf4(str(mf4))

    assert "wound" not in channels
    assert df["clock"].tolist() == pytest.approx([0.0, 0.0, 0.0, 0.0])
    skipped = df.attrs["source_metadata"]["skipped_channels"]
    assert {"name": "wound", "reason": "time-regression"} in skipped


def test_load_mf4_interpolates_when_sample_counts_match(tmp_path, v1_policy):
    mf4 = write_signal_groups_mf4(
        tmp_path / "same-count.mf4",
        [
            [("anchor", [0.0, 0.0, 0.0], [0.0, 1.0, 2.0])],
            [("other", [0.0, 0.0, 30.0], [0.0, 1.0, 3.0])],
        ],
    )

    df, _channels, _units = DataLoader.load_mf4(str(mf4))

    row = df.loc[np.isclose(df["Time"], 2.0)].iloc[0]
    assert row["other"] == pytest.approx(15.0)


def test_load_mf4_reports_non_numeric_channels(tmp_path):
    mf4 = write_signal_groups_mf4(
        tmp_path / "mixed.mf4",
        [
            [("sig", [1.0, 2.0, 3.0], [0.0, 0.01, 0.02], "V")],
            [("Comment", np.array([b"a", b"b"]), [0.0, 0.01])],
        ],
    )

    df, channels, _units = DataLoader.load_mf4(str(mf4))

    assert "sig" in channels
    assert "Comment" not in channels
    skipped = df.attrs["source_metadata"]["skipped_channels"]
    assert skipped == [{"name": "Comment", "reason": "non-numeric"}]
    loaded = SourceAdapterRegistry.default().adapter_for("mixed.mf4").load_sources(
        str(mf4)
    )
    assert loaded[0].metadata["skipped_channels"] == skipped
    assert loaded[0].file_data.source_metadata["skipped_channels"] == skipped


def test_load_mf4_reports_reference_range_loss(tmp_path, v1_policy):
    path = write_signal_groups_mf4(tmp_path / "coverage.mf4", [
        [("fast", [0, 1, 2, 3, 4], [0, 0.25, 0.5, 0.75, 1])],
        [("slow", [10, 20, 30], [0, 5, 10])],
    ])
    frame, channels, _units = DataLoader.load_mf4(str(path))
    meta = frame.attrs["source_metadata"]
    assert frame["Time"].tolist() == pytest.approx([0, 0.25, 0.5, 0.75, 1])
    assert "slow" in channels
    item = next(
        entry for entry in meta["mf4_alignment"]["channels"]
        if entry["physical_occurrence"] == [1, 1]
    )
    assert item["name"] == "slow"
    assert item["input_range"] == [0, 10]
    assert item["outside_reference_count"] == 2
    assert item["alignment"] == "linear"
    assert meta["mf4_alignment"]["output_range"] == [0, 1]
    assert any("时间范围" in text for text in meta["warnings"])
    assert meta["mf4_alignment"]["policy"] == "shared-longest-axis-v1"
    assert "sample_origin" not in frame.attrs


def test_load_mf4_v2_reference_follows_rate_and_coverage(tmp_path):
    # Same file as the v1 range-loss anchor: the 4 Hz channel covers 10% of
    # the union, so the covering 0.2 Hz clock becomes the axis.
    path = write_signal_groups_mf4(tmp_path / "coverage.mf4", [
        [("fast", [0, 1, 2, 3, 4], [0, 0.25, 0.5, 0.75, 1])],
        [("slow", [10, 20, 30], [0, 5, 10])],
    ])
    frame, channels, _units = DataLoader.load_mf4(str(path))
    meta = frame.attrs["source_metadata"]
    alignment = meta["mf4_alignment"]
    assert alignment["policy"] == "shared-rate-snap-v2"
    assert alignment["reference_occurrence"] == [1, 1]
    assert alignment["reference_reason"]["eligible_count"] == 1
    assert alignment["reference_reason"]["coverage"] == pytest.approx(1.0)
    assert frame["Time"].tolist() == pytest.approx([0, 5, 10])
    items = {entry["name"]: entry for entry in alignment["channels"]}
    assert items["slow"]["alignment"] == "identity"
    assert items["fast"]["alignment"] == "snap"
    assert items["fast"]["collision_dropped"] > 0
    assert items["fast"]["extremes_kept"] is True
    # Both extremes of "fast" survive as measured points.
    fast = frame["fast"].to_numpy()
    assert 0 in fast and 4 in fast
    assert any("多采样率" in text for text in meta["warnings"])
    loaded = SourceAdapterRegistry.default().adapter_for(str(path)).load_sources(str(path))
    assert loaded[0].metadata["mf4_alignment"]["policy"] == "shared-rate-snap-v2"
    assert loaded[0].file_data.source_metadata["warnings"]
    _assert_plain_metadata(loaded[0].metadata["mf4_alignment"])
    assert "sample_origin" not in loaded[0].metadata


@pytest.mark.parametrize("with_aligned_channel", [False, True])
def test_load_mf4_v2_skips_overlapping_channel_without_any_landing(
    tmp_path, with_aligned_channel,
):
    axis = np.arange(200, 10001) / 1000
    groups = [[("fast", axis, axis)], [("marker", [1, 2], [0.0, 10.1])]]
    if with_aligned_channel:
        groups.append([("slow", [3, 4], [1.0, 9.0])])
    path = write_signal_groups_mf4(tmp_path / "markers.mf4", groups)

    frame, channels, _units = DataLoader.load_mf4(str(path))

    assert channels == ["Time", "fast"] + (["slow"] if with_aligned_channel else [])
    np.testing.assert_array_equal(frame["fast"].to_numpy(), axis)
    meta = frame.attrs["source_metadata"]
    assert meta["skipped_channels"] == [
        {"name": "marker", "reason": "no-sample-in-reference"},
    ]
    assert any("marker" in warning and "没有可对齐的样本" in warning
               for warning in meta["warnings"])
    assert "marker" not in frame.attrs["sample_origin"].channels


def test_load_mf4_v2_adds_only_measured_timestamps_inside_recording_gaps(tmp_path):
    fast = np.r_[np.arange(0, 4001), np.arange(6000, 10001)] / 1000
    slow = np.arange(200, 801) / 100
    path = write_signal_groups_mf4(tmp_path / "gap.mf4", [
        [("fast", fast, fast)], [("slow", slow, slow)],
    ])

    frame, _channels, _units = DataLoader.load_mf4(str(path))

    axis = frame["Time"].to_numpy()
    in_gap = (axis > 4) & (axis < 6)
    np.testing.assert_array_equal(axis[in_gap], slow[(slow > 4) & (slow < 6)])
    origins = frame.attrs["sample_origin"].channels
    assert not origins["fast"].measured_mask()[in_gap].any()
    assert origins["slow"].measured_mask()[in_gap].all()
    np.testing.assert_array_equal(frame["slow"].to_numpy()[in_gap], axis[in_gap])
    reason = frame.attrs["source_metadata"]["mf4_alignment"]["reference_reason"]
    assert reason["coverage"] == pytest.approx(0.8)
    assert reason["inserted_timestamp_count"] == 199


def _c_cases():
    t_a = np.arange(0, 10.0001, 0.01)
    t_b = np.arange(0, 0.5, 0.001)
    y_b = np.zeros_like(t_b)
    y_b[123] = 50.0
    t_r = np.arange(0, 10.0001, 0.01)
    t_c = t_r[:-1] + 0.005
    y_c = np.zeros_like(t_c)
    y_c[300] = 20.0
    t_f = np.arange(0, 10.0001, 0.001) + 0.0003
    t_s = np.arange(0, 10.0001, 0.01)
    y_s = np.zeros_like(t_s)
    y_s[400] = 30.0
    t_d = np.insert(np.arange(0, 1.0, 0.001), 501, 0.5)
    y_d = np.zeros_like(t_d)
    y_d[500] = 40.0
    return {
        "C1": ([[("Slow100Hz", np.sin(t_a), t_a)], [("Fast1k_spike", y_b, t_b)]],
               "Fast1k_spike", 50.0),
        "C2": ([[("Ref100Hz", np.cos(t_r), t_r)], [("CAN_offset_spike", y_c, t_c)]],
               "CAN_offset_spike", 20.0),
        "C3": ([[("Ref1k", np.sin(t_f), t_f)], [("Slow_spike", y_s, t_s)]],
               "Slow_spike", 30.0),
        "C4": ([[("Dup_spike", y_d, t_d)]], "Dup_spike", 40.0),
    }


@pytest.mark.parametrize("case", ["C1", "C2", "C3", "C4"])
def test_load_mf4_v2_keeps_spikes_as_measured_points(tmp_path, case, v1_policy, monkeypatch):
    groups, channel, peak = _c_cases()[case]
    path = write_signal_groups_mf4(tmp_path / f"{case}.mf4", groups)
    v1_frame, _c, _u = DataLoader.load_mf4(str(path))
    assert float(v1_frame[channel].max()) < peak  # the user-reported loss

    monkeypatch.setattr(
        loader_module, "MF4_SHARED_ALIGNMENT_POLICY", "shared-rate-snap-v2",
    )
    frame, channels, _units = DataLoader.load_mf4(str(path))
    assert len(frame) == len(v1_frame)  # same axis length as v1 on C1-C4
    origin = frame.attrs["sample_origin"]
    assert origin.policy == "shared-rate-snap-v2"
    assert origin.axis_length == len(frame)
    assert set(origin.channels) == set(channels) - {"Time"}
    entry = origin.channels[channel]
    assert entry.kind == "slots"
    assert entry.slots.dtype == np.int32
    assert entry.offset_s.dtype == np.float32
    assert entry.slots.shape == entry.offset_s.shape
    assert np.all(np.diff(entry.slots) > 0)
    measured = frame[channel].to_numpy()[entry.slots]
    assert peak in measured
    item = next(
        e for e in frame.attrs["source_metadata"]["mf4_alignment"]["channels"]
        if e["name"] == channel
    )
    assert item["alignment"] == "snap"
    assert item["extremes_kept"] is True
    assert item["snapped_count"] == entry.slots.size
    for key in ("moved_count", "collision_dropped", "duplicate_time_count",
                "max_shift_s", "p99_shift_s", "extreme_guard_count"):
        assert key in item
    _assert_plain_metadata(frame.attrs["source_metadata"]["mf4_alignment"])


def test_load_mf4_v2_duplicate_timestamp_keeps_both_values(tmp_path):
    groups, channel, _peak = _c_cases()["C4"]
    path = write_signal_groups_mf4(tmp_path / "dup.mf4", groups)
    frame, _channels, _units = DataLoader.load_mf4(str(path))
    item = frame.attrs["source_metadata"]["mf4_alignment"]["channels"][0]
    assert item["duplicate_time_count"] == 1
    values = frame[channel].to_numpy()
    assert 40.0 in values  # the earlier duplicate is no longer overwritten


def test_load_mf4_single_clock_v2_matches_v1_bit_for_bit(tmp_path, monkeypatch):
    path = write_signal_groups_mf4(tmp_path / "one-clock.mf4", [
        [
            ("a", [1.0, 2.5, -3.0, 4.0], [0.0, 0.01, 0.02, 0.03]),
            ("b", np.array([5, 6, 7, 8], dtype=np.int16), [0.0, 0.01, 0.02, 0.03]),
        ],
    ])
    v2_frame, v2_channels, _u = DataLoader.load_mf4(str(path))
    monkeypatch.setattr(
        loader_module, "MF4_SHARED_ALIGNMENT_POLICY", "shared-longest-axis-v1",
    )
    v1_frame, v1_channels, _u = DataLoader.load_mf4(str(path))
    assert v2_channels == v1_channels
    for column in v1_channels:
        left = v1_frame[column].to_numpy()
        right = v2_frame[column].to_numpy()
        assert left.dtype == right.dtype
        assert left.tobytes() == right.tobytes()
    origin = v2_frame.attrs["sample_origin"].channels
    assert set(origin) == {"a", "b"}
    assert all(entry.kind == "all" for entry in origin.values())
    assert v2_frame.attrs["source_metadata"]["warnings"] == []


def test_load_mf4_v2_sample_origin_follows_renamed_columns(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "renamed.mf4", [
        [("Time", [1.0, 2.0, 3.0], [0.0, 1.0, 2.0])],
        [("other", [4.0, 5.0], [0.4, 1.6])],
    ])
    frame, channels, _units = DataLoader.load_mf4(str(path))
    renamed = frame.attrs["source_metadata"]["renamed_channels"]
    assert renamed
    origin = frame.attrs["sample_origin"].channels
    assert set(origin) == set(channels) - {"Time"}
    assert "Time" not in origin
    # The renamed signal keeps its origin under the final public name.
    assert [entry["renamed"] for entry in renamed] == ["Time [0:1]"]
    assert "Time [0:1]" in origin
    fd = SourceAdapterRegistry.default().adapter_for(str(path)).load_sources(
        str(path)
    )[0].file_data
    assert fd.sample_origin_for("Time [0:1]") is not None
    assert fd.sample_origin_for("Time") is None


def test_load_mf4_counts_endpoint_fill_and_skips_no_overlap(tmp_path, v1_policy):
    path = write_signal_groups_mf4(tmp_path / "edges.mf4", [
        [("fast", [0, 1, 2, 3, 4], [0, 0.25, 0.5, 0.75, 1])],
        [("late", [7, 8, 9], [0.5, 0.75, 1])],
        [("far", [1, 2, 3], [20, 21, 22])],
        [("touch", [4, 5], [1, 2])],
    ])
    frame, channels, _units = DataLoader.load_mf4(str(path))
    items = {
        entry["name"]: entry
        for entry in frame.attrs["source_metadata"]["mf4_alignment"]["channels"]
    }
    assert "far" not in channels
    assert items["far"]["skip_reason"] == "no-time-overlap"
    assert items["late"]["endpoint_fill_count"] == 2
    assert frame.loc[np.isclose(frame["Time"], 0.0), "late"].iloc[0] == pytest.approx(7)
    assert "touch" in channels
    assert items["touch"]["alignment"] == "linear"


def test_load_mf4_identical_clock_has_no_resample_warning(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "same.mf4", [
        [("a", [1, 2, 3], [0, 1, 2])],
        [("b", [4, 5, 6], [0, 1, 2])],
    ])
    frame, _channels, _units = DataLoader.load_mf4(str(path))
    meta = frame.attrs["source_metadata"]
    assert frame["b"].tolist() == pytest.approx([4, 5, 6])
    assert meta["warnings"] == []
    kinds = {
        entry["name"]: entry["alignment"]
        for entry in meta["mf4_alignment"]["channels"]
    }
    assert kinds == {"a": "identity", "b": "identity"}


def test_load_mf4_single_samples_share_one_row_or_fail(tmp_path):
    same = write_signal_groups_mf4(tmp_path / "same-point.mf4", [
        [("a", [1.0], [0.0])],
        [("b", [2.0], [0.0])],
    ])
    frame, channels, _units = DataLoader.load_mf4(str(same))
    assert channels == ["Time", "a", "b"]
    assert frame["Time"].tolist() == pytest.approx([0.0])
    assert frame["a"].tolist() == pytest.approx([1.0])
    assert frame["b"].tolist() == pytest.approx([2.0])

    mixed = write_signal_groups_mf4(tmp_path / "mixed-point.mf4", [
        [("multi", [1, 2, 3], [0, 1, 2])],
        [("dot", [9], [1.0])],
    ])
    frame, channels, _units = DataLoader.load_mf4(str(mixed))
    assert "dot" not in channels
    assert {"name": "dot", "reason": "single-sample"} in (
        frame.attrs["source_metadata"]["skipped_channels"]
    )

    split = write_signal_groups_mf4(tmp_path / "split-point.mf4", [
        [("a", [1.0], [0.0])],
        [("b", [2.0], [10.0])],
    ])
    with pytest.raises(ValueError, match="单点通道时间不一致"):
        DataLoader.load_mf4(str(split))


def test_load_mf4_all_time_regressions_name_the_channels(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "reset.mf4", [
        [("wound", [1, 2, 3], [0, 2, 1])],
    ])
    with pytest.raises(ValueError, match="wound"):
        DataLoader.load_mf4(str(path))


def test_load_mf4_read_errors_stay_on_the_physical_channel(monkeypatch):
    from types import SimpleNamespace

    class _Channel:
        def __init__(self, name, kind=0, sync=0):
            self.name = name
            self.channel_type = kind
            self.sync_type = sync
            self.unit = ""
            self.conversion = None
            self.source = None

    class _Fake:
        def __init__(self):
            self.version = "4.10"
            self.closed = False
            self.calls = []
            self.groups = [
                SimpleNamespace(channels=[
                    _Channel("t", 2, 1), _Channel("bad"),
                ]),
                SimpleNamespace(channels=[
                    _Channel("t", 2, 1), _Channel("good"),
                ]),
            ]
            self.channels_db = {
                "t": [(0, 0), (1, 0)],
                "bad": [(0, 1)],
                "good": [(1, 1)],
            }

        def get(self, *args, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("group") == 0:
                raise MdfException("bad block")
            if kwargs.get("group") == 1:
                return SimpleNamespace(
                    samples=np.array([1.0, 2.0]),
                    timestamps=np.array([0.0, 1.0]),
                    unit="V",
                )
            raise AssertionError(f"unexpected read {args} {kwargs}")

        def close(self):
            self.closed = True

    fake = _Fake()
    monkeypatch.setattr(
        "mf4_analyzer.io.loader.ensure_mdf", lambda: (lambda _path: fake),
    )
    frame, channels, _units = DataLoader.load_mf4("physical.mf4")
    assert fake.closed
    assert "good" in channels
    assert "bad" not in channels
    assert all("group" in call for call in fake.calls)
    assert {"name": "bad", "reason": "unreadable"} in (
        frame.attrs["source_metadata"]["skipped_channels"]
    )

    class _Boom(_Fake):
        def get(self, *args, **kwargs):
            raise RuntimeError("programming error")

    boom = _Boom()
    monkeypatch.setattr(
        "mf4_analyzer.io.loader.ensure_mdf", lambda: (lambda _path: boom),
    )
    with pytest.raises(RuntimeError, match="programming error"):
        DataLoader.load_mf4("physical.mf4")
    assert boom.closed


_AXIS = [0.0, 0.1, 0.2, 0.3]


def _load_signals(path):
    frame, channels, units = DataLoader.load_mf4(str(path))
    loaded = SourceAdapterRegistry.default().adapter_for(str(path)).load_sources(
        str(path)
    )[0]
    probed = SourceAdapterRegistry.default().adapter_for(str(path)).probe_sources(
        str(path)
    )[0]
    fd = loaded.file_data
    return frame, channels, units, loaded, probed, fd


def test_assign_mf4_public_names_is_stable_across_enumeration_order():
    first = [
        ("Time", (0, 1)),
        ("Time [1:1]", (1, 1)),
        ("sig", (0, 2)),
    ]
    flipped = [
        ("Time [0:1]", (0, 1)),
        ("Time", (1, 1)),
        ("sig", (0, 2)),
    ]
    taken = [
        ("Time [0:1]", (2, 0)),
        ("sig", (0, 2)),
        ("Time", (0, 1)),
    ]
    taken_flipped = list(reversed(taken))

    left, left_renamed = assign_mf4_public_signal_names(first)
    right, right_renamed = assign_mf4_public_signal_names(flipped)
    assert left == right == {(0, 1): "Time [0:1]", (1, 1): "Time [1:1]", (0, 2): "sig"}
    for entry in (*left_renamed, *right_renamed):
        occurrence = tuple(entry["physical_occurrence"])
        assert left[occurrence] == entry["renamed"]

    suffix, suffix_renamed = assign_mf4_public_signal_names(taken)
    suffix_again, suffix_renamed_again = assign_mf4_public_signal_names(taken_flipped)
    assert suffix == suffix_again
    assert suffix[(0, 1)] == "Time [0:1] [2]"
    assert suffix[(2, 0)] == "Time [0:1]"
    assert suffix[(0, 2)] == "sig"
    assert suffix_renamed == suffix_renamed_again
    assert suffix_renamed == [{
        "original": "Time",
        "renamed": "Time [0:1] [2]",
        "physical_occurrence": [0, 1],
    }]


def test_load_mf4_keeps_real_time_when_a_signal_is_named_time(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "time-sig.mf4", [[
        ("Time", [10.0, 20.0, 30.0, 40.0], _AXIS, "Nm"),
        ("sig", [1.0, 2.0, 3.0, 4.0], _AXIS, "V"),
    ]])
    frame, channels, units, loaded, probed, fd = _load_signals(path)
    meta = frame.attrs["source_metadata"]
    renamed = meta["renamed_channels"]

    assert meta["time_column"] == "Time"
    assert frame["Time"].tolist() == pytest.approx(_AXIS)
    assert len(renamed) == 1
    public = renamed[0]["renamed"]
    assert renamed[0]["original"] == "Time"
    assert renamed[0]["physical_occurrence"] == [0, 1]
    assert public == "Time [0:1]"
    assert frame[public].tolist() == pytest.approx([10.0, 20.0, 30.0, 40.0])
    assert frame["sig"].tolist() == pytest.approx([1.0, 2.0, 3.0, 4.0])
    assert units[public] == "Nm"
    assert units["sig"] == "V"
    assert "Time" in channels and public in channels and "sig" in channels
    assert fd.fs == pytest.approx(10.0)
    assert fd.time_array.tolist() == pytest.approx(_AXIS)
    assert fd.get_signal_channels() == [public, "sig"]
    assert tuple(fd.get_signal_channels()) == probed.channel_names
    assert loaded.file_data.get_signal_channels() == list(probed.channel_names)
    assert probed.metadata["renamed_channels"] == renamed
    assert fd.channel_metadata[public]["physical_occurrence"] == (0, 1)
    assert fd.channel_metadata[public]["unit"] == "Nm"


def test_load_mf4_single_time_signal_is_selectable(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "only-time.mf4", [[
        ("Time", [10.0, 20.0, 30.0, 40.0], _AXIS),
    ]])
    frame, _channels, _units, _loaded, probed, fd = _load_signals(path)
    assert frame["Time"].tolist() == pytest.approx(_AXIS)
    assert fd.fs == pytest.approx(10.0)
    assert fd.get_signal_channels() == ["Time [0:1]"]
    assert frame["Time [0:1]"].tolist() == pytest.approx([10.0, 20.0, 30.0, 40.0])
    assert probed.channel_names == ("Time [0:1]",)
    assert probed.metadata["renamed_channels"][0]["original"] == "Time"


def test_load_mf4_keeps_time_like_signal_names(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "aliases.mf4", [
        [("t", [1.0, 2.0, 3.0, 4.0], _AXIS, "A")],
        [("zeit", [5.0, 6.0, 7.0, 8.0], _AXIS, "B")],
        [("time", [9.0, 9.0, 9.0, 9.0], _AXIS, "C")],
    ])
    frame, _channels, units, _loaded, probed, fd = _load_signals(path)
    signals = fd.get_signal_channels()
    assert frame["Time"].tolist() == pytest.approx(_AXIS)
    assert fd.fs == pytest.approx(10.0)
    assert "t" in signals and "zeit" in signals
    time_name = next(name for name in signals if name.startswith("time"))
    assert time_name != "Time"
    assert frame[time_name].tolist() == pytest.approx([9.0, 9.0, 9.0, 9.0])
    assert frame["t"].tolist() == pytest.approx([1.0, 2.0, 3.0, 4.0])
    assert frame["zeit"].tolist() == pytest.approx([5.0, 6.0, 7.0, 8.0])
    assert units["t"] == "A" and units["zeit"] == "B"
    assert frame.attrs["source_metadata"]["renamed_channels"] == []
    assert set(probed.channel_names) == set(signals)


def test_load_mf4_renames_duplicate_time_signals_by_occurrence(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "two-time.mf4", [
        [("Time", [10.0, 20.0, 30.0, 40.0], _AXIS)],
        [("Time", [5.0, 6.0, 7.0, 8.0], _AXIS)],
    ])
    frame, _channels, _units, _loaded, probed, fd = _load_signals(path)
    assert frame["Time"].tolist() == pytest.approx(_AXIS)
    assert set(fd.get_signal_channels()) == {"Time [0:1]", "Time [1:1]"}
    assert frame["Time [0:1]"].tolist() == pytest.approx([10.0, 20.0, 30.0, 40.0])
    assert frame["Time [1:1]"].tolist() == pytest.approx([5.0, 6.0, 7.0, 8.0])
    assert set(probed.channel_names) == set(fd.get_signal_channels())
    assert fd.fs == pytest.approx(10.0)


def test_load_mf4_suffixes_when_occurrence_name_is_taken(tmp_path):
    path = write_signal_groups_mf4(tmp_path / "taken.mf4", [
        [
            ("Time", [10.0, 20.0, 30.0, 40.0], _AXIS, "Nm"),
            ("sig", [1.0, 2.0, 3.0, 4.0], _AXIS),
        ],
        [("Time [0:1]", [7.0, 7.0, 7.0, 7.0], _AXIS)],
    ])
    frame, _channels, units, _loaded, probed, fd = _load_signals(path)
    public = "Time [0:1] [2]"
    assert frame["Time"].tolist() == pytest.approx(_AXIS)
    assert frame["Time [0:1]"].tolist() == pytest.approx([7.0, 7.0, 7.0, 7.0])
    assert frame[public].tolist() == pytest.approx([10.0, 20.0, 30.0, 40.0])
    assert frame["sig"].tolist() == pytest.approx([1.0, 2.0, 3.0, 4.0])
    assert units[public] == "Nm"
    assert public in fd.get_signal_channels()
    assert probed.metadata["renamed_channels"] == [{
        "original": "Time",
        "renamed": public,
        "physical_occurrence": [0, 1],
    }]


def test_load_mf4_excludes_time_master_with_a_non_time_name(monkeypatch):
    from types import SimpleNamespace

    class _Channel:
        def __init__(self, name, kind, sync=0, unit=""):
            self.name = name
            self.channel_type = kind
            self.sync_type = sync
            self.unit = unit
            self.conversion = None
            self.source = None

    class _Signal:
        def __init__(self, samples, timestamps, unit):
            self.samples = np.asarray(samples, dtype=float)
            self.timestamps = np.asarray(timestamps, dtype=float)
            self.unit = unit

    class _Fake:
        def __init__(self):
            self.version = "4.10"
            self.closed = False
            self.groups = [SimpleNamespace(channels=[
                _Channel("Clock", 2, 1, "s"),
                _Channel("time", 0, 0, "V"),
                _Channel("sig", 0, 0, "Nm"),
            ])]
            self.channels_db = {
                "Clock": [(0, 0)],
                "time": [(0, 1)],
                "sig": [(0, 2)],
            }

        def select(self, *args, **kwargs):
            pytest.fail("reader doubles must use get")

        def get(self, group, index):
            if (group, index) == (0, 0):
                raise AssertionError("time master was read as a signal")
            if index == 1:
                return _Signal([1.0, 2.0, 3.0, 4.0], _AXIS, "V")
            return _Signal([8.0, 8.0, 8.0, 8.0], _AXIS, "Nm")

        def close(self):
            self.closed = True

    fake = _Fake()
    monkeypatch.setattr(
        "mf4_analyzer.io.loader.ensure_mdf", lambda: (lambda _path: fake),
    )
    frame, channels, units = DataLoader.load_mf4("clock-master.mf4")
    fd = FileData(
        "clock-master.mf4",
        frame,
        channels,
        units,
        source_metadata=dict(frame.attrs["source_metadata"]),
        channel_metadata=dict(frame.attrs["source_metadata"]["channel_metadata"]),
    )
    assert fake.closed
    assert "Clock" not in channels
    assert frame["Time"].tolist() == pytest.approx(_AXIS)
    assert frame["time"].tolist() == pytest.approx([1.0, 2.0, 3.0, 4.0])
    assert fd.get_signal_channels() == ["time", "sig"]
    assert fd.fs == pytest.approx(10.0)
    assert frame.attrs["source_metadata"]["renamed_channels"] == []


def _assert_plain_metadata(value):
    if isinstance(value, dict):
        for item in value.values():
            _assert_plain_metadata(item)
        return
    if isinstance(value, list):
        for item in value:
            _assert_plain_metadata(item)
        return
    assert type(value) in {str, int, float, bool, type(None)}
