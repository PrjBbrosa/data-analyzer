from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.file_data import (
    FileData,
    TimeAxisProvenance,
    resolve_saved_signal_name,
)
from mf4_analyzer.signal.spectrogram import DEFAULT_TIME_JITTER_TOLERANCE


def _jittered_file(*, n=64, fs=500.0, name="jitter.csv"):
    nominal_dt = 1.0 / fs
    dts = np.resize(np.array([1.2 * nominal_dt, 0.8 * nominal_dt]), n - 1)
    time = np.concatenate(([0.0], np.cumsum(dts)))
    frame = pd.DataFrame({"time": time, "sig": np.arange(n, dtype=float)})
    return FileData(name, frame, list(frame.columns), {"sig": ""})


def test_auto_nonuniform_rebuild_stamps_auto_rebuilt_provenance():
    fd = _jittered_file()
    original_fs = float(fd.fs)
    original_source = fd._time_source
    jitter = fd.time_axis_relative_jitter()
    arr = np.asarray(fd.time_array, dtype=float)
    nominal_dt = 1.0 / original_fs
    expected_jitter = float(
        np.max(np.abs(np.diff(arr) - nominal_dt)) / nominal_dt
    )

    assert jitter == pytest.approx(expected_jitter)
    assert jitter > DEFAULT_TIME_JITTER_TOLERANCE
    assert fd.is_time_axis_uniform() is False
    assert fd.time_axis_provenance is None

    suggested = fd.suggested_fs_from_time_axis()
    fd.rebuild_time_axis(suggested, reason="auto_nonuniform")

    assert fd._time_source == "auto_rebuilt"
    assert fd.is_time_axis_uniform() is True
    provenance = fd.time_axis_provenance
    assert isinstance(provenance, TimeAxisProvenance)
    assert provenance.reason == "auto_nonuniform"
    assert provenance.method == "segment_mean"
    assert provenance.original_fs == pytest.approx(original_fs)
    assert provenance.original_time_source == original_source
    assert provenance.estimated_fs == pytest.approx(float(suggested))
    assert provenance.relative_jitter == pytest.approx(expected_jitter)
    assert provenance.dt_min == pytest.approx(float(np.min(np.diff(arr))))
    assert provenance.dt_max == pytest.approx(float(np.max(np.diff(arr))))
    assert provenance.n_samples == len(arr)
    assert provenance.applied_at


def test_manual_rebuild_keeps_manual_time_source():
    fd = _jittered_file()
    fd.rebuild_time_axis(250.0, reason="manual")
    assert fd._time_source == "manual"
    assert fd.time_axis_provenance.reason == "manual"
    assert fd.time_axis_provenance.estimated_fs == pytest.approx(250.0)


def test_consecutive_rebuilds_record_the_immediate_previous_axis():
    fd = _jittered_file()
    first_fs = float(fd.fs)
    fd.rebuild_time_axis(200.0, reason="auto_nonuniform")
    assert fd.time_axis_provenance.original_fs == pytest.approx(first_fs)
    fd.rebuild_time_axis(400.0, reason="manual")
    assert fd._time_source == "manual"
    assert fd.time_axis_provenance.reason == "manual"
    assert fd.time_axis_provenance.original_fs == pytest.approx(200.0)
    assert fd.time_axis_provenance.original_time_source == "auto_rebuilt"


def test_project_restore_reason_does_not_force_manual_time_source():
    fd = _jittered_file()
    fd._time_source = "auto_rebuilt"
    fd.rebuild_time_axis(1000.0, reason="project_restore")
    assert fd._time_source == "auto_rebuilt"
    assert fd.time_axis_provenance.reason == "project_restore"


def test_provenance_round_trips_through_dict():
    fd = _jittered_file()
    fd.rebuild_time_axis(fd.suggested_fs_from_time_axis(), reason="auto_nonuniform")
    restored = TimeAxisProvenance.from_dict(fd.time_axis_provenance.to_dict())
    assert restored == fd.time_axis_provenance
    assert TimeAxisProvenance.from_dict(None) is None


def test_verified_zfd_fs_keeps_existing_time_and_nonzero_t0():
    t0, dt, n = 1.5, 2.0, 3
    time = t0 + np.arange(n, dtype=float) * dt
    frame = pd.DataFrame({"Time": time, "sig": [1.0, 2.0, 3.0]})
    fd = FileData(
        "x.zfd",
        frame,
        list(frame.columns),
        {"sig": ""},
        source_metadata={"zfd_import": {"time_step_s": dt}},
    )
    assert fd.time_array[0] == pytest.approx(1.5)
    assert fd.time_array[-1] == pytest.approx(5.5)
    assert fd.fs == pytest.approx(0.5)
    assert fd._time_source == "column"


def test_time_array_assignment_and_rebuild_bump_revision():
    frame = pd.DataFrame({"sig": np.arange(8, dtype=float)})
    fd = FileData("rev.csv", frame, ["sig"], {}, fs=1000.0)
    assert fd.time_axis_revision >= 1
    first = fd.time_axis_revision
    token = fd.source_instance_token
    assert token == id(fd)

    same_extent = np.arange(8, dtype=float) / 1000.0
    same_extent[1] += 1e-6
    fd.time_array = same_extent
    assert fd.time_axis_revision == first + 1
    assert float(fd.time_array[0]) == pytest.approx(0.0)
    assert float(fd.time_array[-1]) == pytest.approx(same_extent[-1])

    reused = fd.time_array
    reused[2] += 1e-6
    fd.time_array = reused
    assert fd.time_axis_revision == first + 2

    fd.rebuild_time_axis(500.0, reason="manual")
    assert fd.time_axis_revision == first + 3
    assert fd.source_instance_token == token

    other = FileData("other.csv", frame.copy(), ["sig"], {}, fs=1000.0)
    assert other.source_instance_token != token


def test_verified_zfd_fs_applies_to_one_point_time_column():
    frame = pd.DataFrame({"Time": [3.0], "sig": [7.0]})
    fd = FileData(
        "one.zfd",
        frame,
        list(frame.columns),
        {"sig": ""},
        source_metadata={"zfd_import": {"time_step_s": 0.004}},
    )
    assert fd.fs == pytest.approx(250.0)
    assert fd.time_array[0] == pytest.approx(3.0)
    assert fd._time_source == "column"


def test_explicit_time_column_keeps_time_like_signals_and_rejects_a_missing_column():
    axis = [0.0, 0.1, 0.2, 0.3]
    frame = pd.DataFrame({
        "Time": axis,
        "time": [10.0, 20.0, 30.0, 40.0],
        "t": [1.0, 2.0, 3.0, 4.0],
        "zeit": [5.0, 6.0, 7.0, 8.0],
        "sig": [9.0, 8.0, 7.0, 6.0],
    })
    explicit = FileData(
        "explicit.mf4",
        frame,
        list(frame.columns),
        {},
        source_metadata={"time_column": "Time"},
    )
    assert explicit.time_array.tolist() == pytest.approx(axis)
    assert explicit.fs == pytest.approx(10.0)
    assert explicit._time_source == "column"
    assert explicit.get_signal_channels() == ["time", "t", "zeit", "sig"]

    legacy = FileData("legacy.csv", frame, list(frame.columns), {})
    assert legacy.get_signal_channels() == ["sig"]
    assert legacy.time_array.tolist() == pytest.approx(axis)
    assert legacy.fs == pytest.approx(10.0)

    missing = pd.DataFrame({"sig": [1.0, 2.0, 3.0], "other": [4.0, 5.0, 6.0]})
    with pytest.raises(ValueError, match="时间列 Time 不存在"):
        FileData(
            "missing.csv",
            missing,
            list(missing.columns),
            {},
            source_metadata={"time_column": "Time"},
        )


def test_saved_signal_name_uses_only_a_unique_old_name_or_occurrence():
    frame = pd.DataFrame({
        "Time": [0.0, 0.1, 0.2],
        "Time [0:1]": [10.0, 20.0, 30.0],
        "sig": [1.0, 2.0, 3.0],
    })
    renamed = [{
        "original": "Time",
        "renamed": "Time [0:1]",
        "physical_occurrence": [0, 1],
    }]
    metadata = {
        "time_column": "Time",
        "renamed_channels": renamed,
    }
    channel_metadata = {
        "Time [0:1]": {"physical_occurrence": (0, 1), "unit": "Nm"},
        "sig": {"physical_occurrence": (0, 2), "unit": ""},
    }
    fd = FileData(
        "named.mf4",
        frame,
        list(frame.columns),
        {"Time [0:1]": "Nm", "sig": ""},
        source_metadata=metadata,
        channel_metadata=channel_metadata,
    )
    assert resolve_saved_signal_name(fd, "sig") == "sig"
    assert resolve_saved_signal_name(fd, "Time [0:1]") == "Time [0:1]"
    assert resolve_saved_signal_name(fd, "Time") == "Time [0:1]"
    assert resolve_saved_signal_name(fd, "Time", occurrence=(0, 1)) == "Time [0:1]"
    assert resolve_saved_signal_name(fd, "absent") is None
    assert resolve_saved_signal_name(fd, "Time", occurrence=(9, 9)) is None
    assert resolve_saved_signal_name(fd, "sig", occurrence=(0, 1)) is None

    ambiguous = FileData(
        "ambiguous.mf4",
        pd.DataFrame({
            "Time": [0.0, 1.0],
            "Time [0:1]": [10.0, 20.0],
            "Time [1:1]": [30.0, 40.0],
        }),
        ["Time", "Time [0:1]", "Time [1:1]"],
        {},
        source_metadata={
            "time_column": "Time",
            "renamed_channels": [
                {"original": "Time", "renamed": "Time [0:1]", "physical_occurrence": [0, 1]},
                {"original": "Time", "renamed": "Time [1:1]", "physical_occurrence": [1, 1]},
            ],
        },
    )
    assert resolve_saved_signal_name(ambiguous, "Time") is None
    assert resolve_saved_signal_name(ambiguous, "Time [1:1]") == "Time [1:1]"


# --- Spec 2026-12-05 sampling-rate estimate: D2, A1, A3 -------------------

_TESTDOC = __import__("pathlib").Path(__file__).resolve().parents[1] / "testdoc"


def _burst_time(n=3001):
    """Receive stamps at 1/1/4 ms around a 2 ms source: median 1 ms, mean 2 ms."""
    dt = np.resize(np.array([0.001, 0.001, 0.004]), n - 1)
    return np.concatenate([[0.0], np.cumsum(dt)])


def _column_file(time, name="burst.csv"):
    frame = pd.DataFrame({"time": time, "sig": np.arange(time.size, dtype=float)})
    return FileData(name, frame, list(frame.columns), {"sig": ""})


def test_file_fs_is_the_mean_rate_on_a_receive_stamped_clock():
    fd = _column_file(_burst_time())
    assert fd._time_source == "column"
    assert fd.fs == pytest.approx(500.0, rel=1e-9)
    assert fd.sampling_estimate.kind == "jittered"
    assert fd.sampling_estimate.median_fs == pytest.approx(1000.0, rel=1e-9)
    assert fd.suggested_fs_from_time_axis() == pytest.approx(500.0, rel=1e-9)


def test_file_fs_does_not_move_on_a_strictly_uniform_clock():
    time = 3.0 + np.arange(5000) / 1234.5
    fd = _column_file(time)
    median_fs = 1.0 / float(np.median(np.diff(time)))
    assert abs(fd.fs / median_fs - 1.0) < 1e-6
    assert fd.sampling_estimate.kind == "uniform"


def _load_first_source(path):
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY

    adapter = DEFAULT_SOURCE_ADAPTER_REGISTRY.adapter_for(path)
    return adapter.load_sources(path)[0].file_data


@pytest.mark.parametrize(
    ("relpath", "expected"),
    [
        ("mf4/2.W04_360_1s_rt_11201724.mf4", 499.976),
        ("mf4/5.W04_180_10s_rt_11210854.mf4", 499.977),
    ],
)
def test_real_receive_stamped_mf4_reads_the_mean_rate(relpath, expected):
    path = _TESTDOC / relpath
    if not path.exists():
        pytest.skip(f"本机样本缺失：{relpath}")
    fd = _load_first_source(path)
    assert fd.fs == pytest.approx(expected, abs=0.01)
    assert f"{fd.fs:.1f}" == "500.0"


def test_real_symmetric_jitter_mf4_barely_moves():
    path = _TESTDOC / "LPD02T08_0526" / "whole ±90deg_LowFri.MF4"
    if not path.exists():
        pytest.skip("本机样本缺失：whole ±90deg_LowFri.MF4")
    fd = _load_first_source(path)
    time = np.asarray(fd.time_array, dtype=float)
    median_fs = 1.0 / float(np.median(np.diff(time)))
    assert abs(fd.fs / median_fs - 1.0) < 1e-4


def test_saved_provenance_without_a_method_still_reads_as_median():
    """Payloads written before 2026-12-05 were median rebuilds."""
    provenance = TimeAxisProvenance.from_dict({"reason": "auto_nonuniform", "n_samples": 4})
    assert provenance.method == "median_dt"


def test_manual_rebuild_records_a_specified_rate():
    fd = _column_file(_burst_time())
    fd.rebuild_time_axis(250.0, reason="manual")
    assert fd.time_axis_provenance.method == "specified_fs"
    assert fd.sampling_estimate is None


def test_csv_time_column_reads_the_mean_rate_end_to_end(tmp_path):
    """tabular_data's verified rate overrides fd.fs, so it must agree (D2)."""
    from mf4_analyzer.io.loader import DataLoader

    time = _burst_time(n=601)
    path = tmp_path / "burst.csv"
    path.write_text("Time,Signal\n" + "".join(f"{t:.6f},{i}\n" for i, t in enumerate(time)))
    data, channels, units = DataLoader.load_csv(path)
    metadata = data.attrs["source_metadata"]
    assert metadata["verified_sample_rate"] == pytest.approx(500.0, rel=1e-6)
    fd = FileData(str(path), data, channels, units, source_metadata=metadata)
    assert fd.fs == pytest.approx(500.0, rel=1e-6)
