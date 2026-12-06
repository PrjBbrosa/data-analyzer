from __future__ import annotations

import numpy as np
import pytest

from mf4_analyzer.batch_preprocess import preprocess_batch_signal


def test_preserve_policy_keeps_gap_and_time_alignment_for_original_export():
    result = preprocess_batch_signal(
        [1., np.nan, 3.], [0., 1., 2.], 1., {}, nonfinite_policy="preserve",
    )
    np.testing.assert_array_equal(result.time, [0., 1., 2.])
    np.testing.assert_array_equal(result.signal, [1., np.nan, 3.])
    assert result.effective["finite_samples_dropped"] == 0


def test_reject_policy_checks_after_requested_range_before_cleanup():
    with pytest.raises(ValueError, match="non-finite"):
        preprocess_batch_signal([1., 2., np.nan], [0., 1., 2.], 1., {},
                                nonfinite_policy="reject")
    result = preprocess_batch_signal(
        [1., 2., np.nan], [0., 1., 2.], 1., {"time_range": [0., 1.]},
        nonfinite_policy="reject",
    )
    np.testing.assert_array_equal(result.signal, [1., 2.])


def _tone_amplitude(values, fs, frequency):
    values = np.asarray(values, dtype=float)
    spectrum = np.fft.rfft(values)
    freqs = np.fft.rfftfreq(len(values), d=1.0 / float(fs))
    return float(np.abs(spectrum[np.argmin(np.abs(freqs - frequency))]))


def test_preprocess_locks_range_finite_scale_offset_then_remove_mean_order():
    time = np.arange(8, dtype=float) / 8.0
    signal = np.array([100.0, 1.0, np.nan, 3.0, 5.0, 7.0, 9.0, 200.0])
    rpm = np.array([900.0, 1000.0, 1100.0, 1200.0, 1300.0,
                    np.inf, 1500.0, 1600.0])

    result = preprocess_batch_signal(
        signal,
        time,
        8.0,
        {
            "time_range": [0.125, 0.75],
            "time_preprocess": {
                "scale": 2.0,
                "offset": 10.0,
                "remove_mean": True,
                "sample_mode": "original",
                "target_fs": None,
                "decimation_factor": 1,
            },
        },
        rpm=rpm,
    )

    # Range first selects indices 1..6. Finite cleanup then drops index 2
    # (signal NaN) and index 5 (RPM inf), preserving triplet alignment.
    np.testing.assert_allclose(result.time, [0.125, 0.375, 0.5, 0.75])
    np.testing.assert_allclose(result.rpm, [1000.0, 1200.0, 1300.0, 1500.0])
    # scale/offset -> [12, 16, 20, 28], then remove mean -> [-7, -3, 1, 9].
    np.testing.assert_allclose(result.signal, [-7.0, -3.0, 1.0, 9.0])
    np.testing.assert_allclose(result.pre_filter_signal, result.signal)
    assert result.effective["after_time_range_samples"] == 6
    assert result.effective["finite_samples_dropped"] == 2
    assert result.effective["output_samples"] == 4


def test_target_fs_downsampling_is_antialiased_and_reports_actual_fs():
    fs = 1000.0
    target_fs = 200.0
    time = np.arange(4000, dtype=float) / fs
    signal = (
        np.sin(2.0 * np.pi * 40.0 * time)
        + np.sin(2.0 * np.pi * 350.0 * time)
    )

    result = preprocess_batch_signal(
        signal,
        time,
        fs,
        {
            "time_preprocess": {
                "sample_mode": "target_fs",
                "target_fs": target_fs,
            }
        },
    )

    naive = np.interp(result.time, time, signal)
    preserved = _tone_amplitude(result.signal, result.effective_fs, 40.0)
    aliased = _tone_amplitude(result.signal, result.effective_fs, 50.0)
    naive_alias = _tone_amplitude(naive, result.effective_fs, 50.0)

    assert result.effective_fs == pytest.approx(target_fs)
    assert result.effective["sampling"]["anti_alias"]["enabled"] is True
    assert result.effective["sampling"]["anti_alias"]["method"] == "fft_butterworth"
    assert preserved > 10.0 * aliased
    assert aliased < 0.15 * naive_alias


def test_decimate_uses_antialias_path_and_keeps_rpm_on_returned_time_axis():
    fs = 600.0
    time = np.arange(1200, dtype=float) / fs
    signal = np.sin(2.0 * np.pi * 30.0 * time)
    rpm = np.full_like(time, 1800.0)

    result = preprocess_batch_signal(
        signal,
        time,
        fs,
        {
            "time_preprocess": {
                "sample_mode": "decimate",
                "decimation_factor": 3,
            }
        },
        rpm=rpm,
    )

    assert result.effective_fs == pytest.approx(200.0)
    assert result.effective["sampling"]["decimation_factor"] == 3
    assert result.effective["sampling"]["anti_alias"]["enabled"] is True
    assert len(result.signal) == len(result.time) == len(result.rpm)
    np.testing.assert_allclose(result.rpm, 1800.0, atol=1e-9)
    np.testing.assert_allclose(np.diff(result.time), 1.0 / 200.0, atol=1e-12)


def test_user_filter_clamps_after_sampling_and_records_requested_effective_facts():
    fs = 200.0
    time = np.arange(400, dtype=float) / fs
    signal = np.sin(2.0 * np.pi * 10.0 * time)
    requested_spec = {"kind": "low", "order": 4, "cutoff": 9999.0}

    result = preprocess_batch_signal(
        signal,
        time,
        fs,
        {
            "time_preprocess": {
                "sample_mode": "decimate",
                "decimation_factor": 2,
            },
            "filter": {
                "enabled": True,
                "spec": requested_spec,
                "show_original": True,
                "show_filtered": True,
            },
        },
    )

    assert result.effective_fs == pytest.approx(100.0)
    assert result.requested["filter"]["spec"] == requested_spec
    assert result.effective["filter"]["spec"]["cutoff"] == pytest.approx(
        50.0 * (1.0 - 1e-6)
    )
    assert any("钳制" in warning for warning in result.warnings)
    assert not np.array_equal(result.signal, result.pre_filter_signal)


def test_target_user_filter_does_not_scale_or_filter_rpm():
    fs = 200.0
    time = np.arange(400, dtype=float) / fs
    signal = 3.0 + np.sin(2.0 * np.pi * 10.0 * time)
    rpm = np.full_like(time, 1500.0)

    result = preprocess_batch_signal(
        signal,
        time,
        fs,
        {
            "time_preprocess": {
                "scale": 4.0,
                "offset": 20.0,
                "remove_mean": True,
                "sample_mode": "original",
            },
            "filter": {
                "enabled": True,
                "spec": {"kind": "high", "order": 4, "cutoff": 20.0},
            },
        },
        rpm=rpm,
    )

    np.testing.assert_allclose(result.rpm, rpm)
    assert abs(float(np.mean(result.pre_filter_signal))) < 1e-12
    assert not np.array_equal(result.signal, result.pre_filter_signal)


@pytest.mark.parametrize(
    ("time_preprocess", "match"),
    [
        ({"sample_mode": "target_fs", "target_fs": 200.0}, "upsampling"),
        ({"sample_mode": "target_fs", "target_fs": 0.0}, "target_fs"),
        ({"sample_mode": "decimate", "decimation_factor": 0}, "decimation_factor"),
        ({"sample_mode": "decimate", "decimation_factor": 1.5}, "decimation_factor"),
        ({"sample_mode": "mystery"}, "sample_mode"),
    ],
)
def test_invalid_sampling_request_fails_closed(time_preprocess, match):
    fs = 100.0
    time = np.arange(100, dtype=float) / fs

    with pytest.raises(ValueError, match=match):
        preprocess_batch_signal(
            np.ones_like(time),
            time,
            fs,
            {"time_preprocess": time_preprocess},
        )


def test_sampling_requires_strictly_increasing_finite_aligned_time():
    with pytest.raises(ValueError, match="strictly increasing"):
        preprocess_batch_signal(
            [1.0, 2.0, 3.0, 4.0],
            [0.0, 0.1, 0.1, 0.3],
            10.0,
            {
                "time_preprocess": {
                    "sample_mode": "decimate",
                    "decimation_factor": 2,
                }
            },
        )


def test_finite_cleanup_fails_when_fewer_than_two_aligned_samples_remain():
    with pytest.raises(ValueError, match="fewer than 2 finite aligned samples"):
        preprocess_batch_signal(
            [np.nan, 2.0, np.inf],
            [0.0, 0.1, 0.2],
            10.0,
            {},
            rpm=[1000.0, np.nan, 1200.0],
        )


def test_x_values_follow_time_range_and_joint_finite_mask():
    result = preprocess_batch_signal(
        [0.0, 10.0, 20.0, 30.0, np.nan, 50.0, 60.0],
        [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        1.0,
        {"time_range": [1.0, 5.0]},
        x_values=[100.0, 101.0, np.nan, 103.0, 104.0, 105.0, 106.0],
    )

    np.testing.assert_allclose(result.time, [1.0, 3.0, 5.0])
    np.testing.assert_allclose(result.signal, [10.0, 30.0, 50.0])
    np.testing.assert_allclose(result.x_values, [101.0, 103.0, 105.0])
    assert result.effective["after_time_range_samples"] == 5
    assert result.effective["finite_samples_dropped"] == 2
    assert result.effective["x_channel_aligned"] is True


def test_x_values_follow_regularization_and_downsampling():
    fs = 100.0
    target_fs = 20.0
    time = np.arange(400, dtype=float) / fs
    signal = np.sin(2.0 * np.pi * 3.0 * time)
    signal[201] = np.nan
    x_values = (
        100.0
        + np.sin(2.0 * np.pi * 3.0 * time)
        + np.sin(2.0 * np.pi * 35.0 * time)
    )

    result = preprocess_batch_signal(
        signal,
        time,
        fs,
        {
            "time_preprocess": {
                "sample_mode": "target_fs",
                "target_fs": target_fs,
            }
        },
        x_values=x_values,
    )

    # The comparison path is derived directly from the literal input and
    # returned output coordinates.  It intentionally does not call either
    # preprocessing helper under test.
    kept = np.isfinite(signal)
    naive_x = np.interp(result.time, time[kept], x_values[kept])
    preserved = _tone_amplitude(result.x_values, target_fs, 3.0)
    aliased = _tone_amplitude(result.x_values, target_fs, 5.0)
    naive_alias = _tone_amplitude(naive_x, target_fs, 5.0)

    np.testing.assert_allclose(
        result.time,
        np.arange(80, dtype=float) / target_fs,
        atol=1e-12,
    )
    assert len(result.x_values) == len(result.time) == len(result.signal)
    assert result.effective["sampling"]["anti_alias"]["regularized_input"] is True
    assert preserved > 10.0 * aliased
    assert aliased < 0.15 * naive_alias


def test_x_values_do_not_receive_target_gain_mean_or_user_filter():
    fs = 200.0
    time = np.arange(400, dtype=float) / fs
    signal = 3.0 + np.sin(2.0 * np.pi * 10.0 * time)
    x_values = 50.0 + np.cos(2.0 * np.pi * 2.0 * time)

    result = preprocess_batch_signal(
        signal,
        time,
        fs,
        {
            "time_preprocess": {
                "scale": 4.0,
                "offset": 20.0,
                "remove_mean": True,
                "sample_mode": "original",
            },
            "filter": {
                "enabled": True,
                "spec": {"kind": "high", "order": 4, "cutoff": 20.0},
            },
        },
        x_values=x_values,
    )

    np.testing.assert_allclose(result.x_values, x_values)
    assert abs(float(np.mean(result.pre_filter_signal))) < 1e-12
    assert not np.array_equal(result.signal, result.pre_filter_signal)


def test_x_values_length_mismatch_fails_before_preprocessing():
    with pytest.raises(ValueError, match="x_values.*same length"):
        preprocess_batch_signal(
            [1.0, 2.0, 3.0, 4.0],
            [0.0, 0.1, 0.2, 0.3],
            10.0,
            {"time_range": [2.0, 1.0]},
            x_values=[10.0, 20.0, 30.0],
        )


def test_default_preprocess_effective_facts_do_not_gain_x_key():
    result = preprocess_batch_signal(
        [1.0, 2.0, 3.0, 4.0],
        [0.0, 0.1, 0.2, 0.3],
        10.0,
        {},
    )

    assert result.x_values is None
    assert "x_channel_aligned" not in result.effective


def test_original_time_export_keeps_an_unknown_rate_and_a_single_sample():
    result = preprocess_batch_signal(
        [7.5], [1.25], None, {}, nonfinite_policy="preserve",
    )
    np.testing.assert_array_equal(result.signal, [7.5])
    np.testing.assert_array_equal(result.time, [1.25])
    assert result.effective_fs is None


def test_unknown_rate_still_rejects_resampling_and_filtering():
    with pytest.raises(ValueError, match="fs must be finite"):
        preprocess_batch_signal(
            [1.0, 2.0], [0.0, 1.0], None,
            {"time_preprocess": {"sample_mode": "decimate", "decimation_factor": 2}},
            nonfinite_policy="preserve",
        )
    with pytest.raises(ValueError, match="fs must be finite"):
        preprocess_batch_signal(
            [1.0, 2.0], [0.0, 1.0], None,
            {"filter": {"enabled": True}},
            nonfinite_policy="preserve",
        )


# --- clock admission parity with the GUI time filter
# (plan 2026-12-05-mf4-time-filter-clock-admission T3) ---

def _burst_receive_stamps(count=6000):
    """A 500 Hz source received in bursts: 1, 1, 4 ms; median Fs reads 1000 Hz."""
    dt = np.resize(np.array([0.001, 0.001, 0.004]), count - 1)
    return np.concatenate([[0.0], np.cumsum(dt)])


def _low_pass(cutoff):
    return {
        "enabled": True,
        "spec": {"kind": "low", "order": 6, "cutoff": cutoff},
        "show_original": True,
        "show_filtered": True,
    }


def test_batch_filter_uses_the_mean_rate_of_receive_jittered_stamps():
    time = _burst_receive_stamps()
    k = np.arange(time.size, dtype=float) / 500.0
    signal = np.sin(2 * np.pi * 5.0 * k) + np.sin(2 * np.pi * 120.0 * k)
    median_fs = 1.0 / float(np.median(np.diff(time)))
    assert median_fs == pytest.approx(1000.0)

    result = preprocess_batch_signal(
        signal, time, median_fs, {"filter": _low_pass(30.0)},
        nonfinite_policy="preserve",
    )

    clock = result.effective["filter"]["clock"]
    assert clock["clock"] == "jittered"
    assert clock["effective_fs"] == pytest.approx(500.0, rel=1e-3)
    core = slice(500, -500)
    reference = np.sin(2 * np.pi * 5.0 * k)
    assert np.max(np.abs(result.signal[core] - reference[core])) < 0.05
    np.testing.assert_array_equal(result.time, time)
    assert any("平均采样率" in warning for warning in result.warnings)


def test_batch_filter_filters_a_wandering_clock_like_the_gui():
    """Spec 2026-12-05 §0/D4: no rate-drift refusal; mean rate, like the GUI."""
    first = np.arange(1000, dtype=float) * 0.002
    second = first[-1] + np.arange(1, 1001, dtype=float) * 0.003
    time = np.concatenate([first, second])
    result = preprocess_batch_signal(
        np.zeros(time.size), time, 500.0, {"filter": _low_pass(30.0)},
        nonfinite_policy="preserve",
    )
    clock = result.effective["filter"]["clock"]
    assert clock["clock"] == "jittered"
    expected = (time.size - 1) / (time[-1] - time[0])
    assert clock["effective_fs"] == pytest.approx(expected)
    assert result.signal.size == time.size


def test_batch_filter_refuses_a_recording_gap():
    time = np.arange(1000, dtype=float) / 1000.0
    time[500:] += 0.050
    with pytest.raises(ValueError, match="断档"):
        preprocess_batch_signal(
            np.zeros(1000), time, 1000.0, {"filter": _low_pass(30.0)},
            nonfinite_policy="preserve",
        )


def test_batch_filter_on_a_uniform_clock_keeps_the_given_rate():
    time = np.arange(400, dtype=float) / 200.0
    result = preprocess_batch_signal(
        np.sin(2 * np.pi * 10.0 * time), time, 200.0, {"filter": _low_pass(30.0)},
    )
    assert result.effective["filter"]["clock"]["clock"] == "uniform"
    assert result.effective["filter"]["clock"]["effective_fs"] == 200.0


@pytest.mark.parametrize("sampling", [
    {"sample_mode": "original"},
    {"sample_mode": "decimate", "decimation_factor": 2},
    {"sample_mode": "target_fs", "target_fs": 500.0},
])
def test_batch_filter_checks_acquisition_gap_before_sampling(sampling):
    time = np.arange(1000) / 1000.0
    time[500:] += 1
    signal = np.sin(time)
    params = {"time_preprocess": sampling, "filter": _low_pass(30)}
    with pytest.raises(ValueError, match="断档"):
        preprocess_batch_signal(signal, time, 1000, params)
    params["time_range"] = [0.0, 0.499]
    assert preprocess_batch_signal(signal, time, 1000, params).signal.size > 0


def test_batch_sampling_without_user_filter_discloses_gap():
    time = np.arange(1000) / 1000.0
    time[500:] += 1
    result = preprocess_batch_signal(np.sin(time), time, 1000, {
        "time_preprocess": {"sample_mode": "decimate", "decimation_factor": 2},
    })
    assert result.effective["sampling"]["gap_count"] == 1
    assert result.effective["sampling"]["max_gap_s"] == pytest.approx(1.001)
    assert any("断档内为插值点" in message for message in result.warnings)


def test_batch_filter_uses_target_rate_after_admitting_raw_clock():
    time = _burst_receive_stamps()
    result = preprocess_batch_signal(np.sin(time), time, 500, {
        "time_preprocess": {"sample_mode": "target_fs", "target_fs": 200},
        "filter": _low_pass(30),
    })
    facts = result.effective["filter"]
    assert facts["clock"]["clock"] == "jittered"
    assert facts["clock"]["effective_fs"] == pytest.approx(500, rel=1e-3)
    assert facts["effective_fs"] == 200
    np.testing.assert_allclose(np.diff(result.time), 1 / 200)
