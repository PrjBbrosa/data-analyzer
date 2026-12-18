"""T0 single-compute baselines for multichannel heatmaps and FRF overlay.

Plan ``2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md`` T0.
These pin today's single-item numeric contract on the deterministic fixtures
in ``tests/_helpers/multichannel_fixtures.py``.  Expected values come from
the fixture construction (tone, shaft order, gain, delay), never from the
analyzer under test, so a later batch path that swaps sources, reuses another
signal's motor-speed alignment or another pair's frequency grid fails here.
"""
from __future__ import annotations

import numpy as np
import pytest

from mf4_analyzer.signal.frf import (
    FrfParams, FrfRequestValidationError, compute_frf, plan_frf_request,
)
from mf4_analyzer.signal.order_cot import COTOrderAnalyzer, COTParams
from mf4_analyzer.signal.spectrogram import SpectrogramAnalyzer, SpectrogramParams
from tests._helpers import multichannel_fixtures as fx


# -- time-frequency ---------------------------------------------------------


def _spectrogram(series, nfft=1024, overlap=0.5):
    params = SpectrogramParams(fs=series.fs, nfft=nfft, overlap=overlap)
    return SpectrogramAnalyzer.compute(series.values, series.time, params, series.name)


@pytest.mark.parametrize("source", ["src_a", "src_b"])
def test_same_name_sources_keep_their_own_rate_and_peak(source):
    series = fx.two_rate_acc_sources()[source]
    result = _spectrogram(series)

    # Orientation and dtype: (freq_bins, frames) float32.
    assert result.amplitude.dtype == np.float32
    assert result.amplitude.shape[0] == 1024 // 2 + 1
    assert result.amplitude.shape[1] == result.times.size
    np.testing.assert_array_equal(
        result.frequencies, np.fft.rfftfreq(1024, d=1.0 / series.fs),
    )
    # Every frame's peak sits on this source's tone, not the other source's.
    peaks = result.frequencies[np.argmax(result.amplitude, axis=0)]
    assert set(peaks.tolist()) == {fx.EXPECTED_ACC_PEAK_HZ[source]}
    assert float(result.amplitude.max()) == pytest.approx(fx.ACC_AMPLITUDE, rel=1e-4)
    # Frame centres stay inside the source's own clock.
    assert result.times[0] >= series.start
    assert result.times[-1] <= series.end
    assert np.all(np.diff(result.times) > 0)
    assert result.params.fs == series.fs


def test_two_sources_produce_distinct_frequency_grids():
    sources = fx.two_rate_acc_sources()
    a = _spectrogram(sources["src_a"])
    b = _spectrogram(sources["src_b"])
    assert a.frequencies[1] == pytest.approx(fx.SOURCE_A_FS / 1024)
    assert b.frequencies[1] == pytest.approx(fx.SOURCE_B_FS / 1024)
    # Same 12 s, half the rate -> roughly half the frames at the same nfft.
    assert a.times.size > b.times.size


def test_staggered_clock_shifts_time_axis_only():
    base = fx.two_rate_acc_sources()["src_a"]
    staggered = fx.acc_variants(base)["staggered"]
    a = _spectrogram(base)
    b = _spectrogram(staggered)
    np.testing.assert_array_equal(b.amplitude, a.amplitude)
    np.testing.assert_allclose(b.times - a.times, fx.STAGGER_OFFSET_S, atol=1e-12)


def test_truncated_source_reports_its_own_shorter_coverage():
    base = fx.two_rate_acc_sources()["src_b"]
    short = fx.acc_variants(base)["truncated"]
    full_result = _spectrogram(base)
    short_result = _spectrogram(short)
    assert short_result.times[-1] <= short.end
    assert short_result.times[-1] < full_result.times[-1] - (fx.TRUNCATE_BY_S - 0.5)


@pytest.mark.parametrize("variant", ["duplicate_timestamps", "nonfinite"])
def test_invalid_clock_or_samples_are_refused_not_repaired(variant):
    base = fx.two_rate_acc_sources()["src_a"]
    bad = fx.acc_variants(base)[variant]
    with pytest.raises(ValueError):
        _spectrogram(bad)


def test_invalid_bit_fixture_keeps_values_for_mask_aware_consumers():
    base = fx.two_rate_acc_sources()["src_a"]
    flagged = fx.acc_variants(base)["invalid_bits"]
    assert flagged.validity is not None
    assert int((~flagged.validity).sum()) == int(round(0.25 * base.fs))
    np.testing.assert_array_equal(flagged.values, base.values)


# -- order (COT) ------------------------------------------------------------


def _cot(series, rpm_on_signal_clock, *, time_res=0.5):
    params = COTParams(samples_per_rev=64, nfft=512, max_order=10.0,
                       order_res=0.05, time_res=time_res, fs=series.fs)
    return COTOrderAnalyzer.compute(series.values, rpm_on_signal_clock, series.time, params)


@pytest.mark.parametrize("name", ["vib_60hz", "vib_100hz"])
def test_constant_speed_main_orders_are_three_and_five(name):
    case = fx.constant_speed_order_case()
    series = case.signals[name]
    rpm = np.full(series.time.size, case.manual_rpm)
    result = _cot(series, rpm)

    peak = result.orders[int(np.argmax(result.amplitude.mean(axis=0)))]
    assert peak == pytest.approx(case.expected_orders[name], abs=1e-9)
    assert result.amplitude.shape == (result.times.size, result.orders.size)
    # ArtemiS step-size grid: support points are absolute multiples of time_res.
    np.testing.assert_allclose(result.times / 0.5, np.round(result.times / 0.5), atol=1e-9)


def test_constant_speed_rpm_channel_matches_manual_rpm_when_fully_covered():
    case = fx.constant_speed_order_case()
    series = case.signals["vib_60hz"]
    aligned = np.interp(series.time, case.rpm.time, case.rpm.values)
    np.testing.assert_array_equal(aligned, np.full(series.time.size, fx.MANUAL_RPM))
    manual = _cot(series, np.full(series.time.size, fx.MANUAL_RPM))
    channel = _cot(series, aligned)
    np.testing.assert_array_equal(channel.amplitude, manual.amplitude)


def test_short_rpm_channel_does_not_cover_signal_tail():
    case = fx.constant_speed_order_case(rpm_short_by_s=fx.RPM_SHORT_BY_S)
    series = case.signals["vib_60hz"]
    uncovered = series.time > case.rpm.end
    assert case.rpm.end == pytest.approx(fx.ORDER_DURATION_S - fx.RPM_SHORT_BY_S)
    assert uncovered.sum() / series.fs == pytest.approx(fx.RPM_SHORT_BY_S, abs=2.0 / series.fs)
    full = fx.constant_speed_order_case()
    assert full.rpm.end >= series.end


@pytest.mark.parametrize("name", ["vib_order3", "vib_order5"])
def test_variable_speed_aligns_rpm_per_signal_clock(name):
    case = fx.variable_speed_order_case()
    series = case.signals[name]
    rpm = np.interp(series.time, case.rpm.time, case.rpm.values)
    result = _cot(series, rpm)
    per_frame = result.orders[np.argmax(result.amplitude, axis=1)]
    np.testing.assert_allclose(per_frame, case.expected_orders[name], atol=1e-9)


def test_variable_speed_reusing_other_signal_alignment_is_detectable():
    case = fx.variable_speed_order_case()
    fast = case.signals["vib_order3"]
    slow = case.signals["vib_order5"]
    assert fast.fs != slow.fs
    wrong = np.interp(fast.time, case.rpm.time, case.rpm.values)
    # Reusing the 4096 Hz alignment for the 2048 Hz signal cannot even pass
    # the COT length check -- the failure is loud, not a silent misalignment.
    with pytest.raises(ValueError, match="length mismatch"):
        _cot(slow, wrong)


# -- FRF --------------------------------------------------------------------


def _frf(case_input, output, *, estimator="h1", fs=None):
    params = FrfParams(estimator=estimator, t_win_s=fx.FRF_T_WIN_S)
    return compute_frf(case_input.values, output.values, fs=fs or case_input.fs,
                       params=params, input_time=case_input.time, output_time=output.time)


@pytest.mark.parametrize("estimator", ["h1", "h2"])
@pytest.mark.parametrize("name", sorted(fx.FRF_GAINS))
def test_gain_pairs_have_exact_magnitude_zero_phase_unit_coherence(estimator, name):
    case = fx.frf_broadband_case()
    result = _frf(case.input, case.outputs[name], estimator=estimator)
    valid = np.isfinite(result.transfer)
    assert valid.all()
    assert result.transfer.dtype == np.complex128
    np.testing.assert_allclose(np.abs(result.transfer), fx.FRF_GAINS[name], rtol=1e-12)
    np.testing.assert_allclose(np.angle(result.transfer), 0.0, atol=1e-12)
    np.testing.assert_allclose(result.coherence, 1.0, atol=1e-12)
    np.testing.assert_array_equal(
        result.frequencies, np.fft.rfftfreq(int(fx.FRF_FS * fx.FRF_T_WIN_S), 1.0 / fx.FRF_FS),
    )
    assert result.effective.segments >= 2


@pytest.mark.parametrize("estimator", ["h1", "h2"])
def test_delayed_response_phase_lags_with_frequency(estimator):
    case = fx.frf_broadband_case()
    result = _frf(case.input, case.outputs["resp_delay"], estimator=estimator)
    band = (result.frequencies > 0) & (result.frequencies <= 100.0)
    phase = np.unwrap(np.angle(result.transfer[band]))
    slope_deg_per_hz = np.degrees(np.polyfit(result.frequencies[band], phase, 1)[0])
    expected = -360.0 * fx.FRF_DELAY_SAMPLES / fx.FRF_FS
    assert slope_deg_per_hz == pytest.approx(expected, rel=0.02)
    assert expected < 0  # output lags input: negative phase direction


def test_zero_energy_bins_are_masked_not_divided():
    case, expected_valid = fx.frf_tone_case()
    result = _frf(case.input, case.outputs["resp_2f"])
    np.testing.assert_array_equal(np.isfinite(result.transfer), expected_valid)
    np.testing.assert_allclose(np.abs(result.transfer[expected_valid]), 2.0, rtol=1e-9)
    assert np.isnan(result.coherence[~expected_valid]).all()


def test_other_grid_pair_keeps_its_own_resolution_and_coverage():
    case = fx.frf_other_grid_case()
    result = _frf(case.input, case.outputs["resp_2f"])
    assert result.effective.df == pytest.approx(1.0 / fx.FRF_T_WIN_S)
    assert result.frequencies[-1] == pytest.approx(fx.FRF_OTHER_FS / 2)
    assert result.effective.time_start == pytest.approx(fx.FRF_OTHER_RANGE[0])
    assert result.effective.time_end == pytest.approx(fx.FRF_OTHER_RANGE[1], abs=1.0 / fx.FRF_OTHER_FS)
    base = _frf(fx.frf_broadband_case().input, fx.frf_broadband_case().outputs["resp_2f"])
    assert result.frequencies.size != base.frequencies.size


def test_noncompliant_pairs_are_refused():
    case = fx.frf_broadband_case()
    bad = fx.frf_noncompliant_outputs(case)
    short = bad["short_by_100"]
    with pytest.raises(ValueError, match="same length"):
        compute_frf(case.input.values, short.values, fs=case.fs,
                    params=FrfParams(t_win_s=fx.FRF_T_WIN_S))
    one = bad["one_segment"]
    with pytest.raises(FrfRequestValidationError, match="2 complete segments"):
        plan_frf_request(n_samples=one.values.size, fs=case.fs,
                         params=FrfParams(t_win_s=fx.FRF_T_WIN_S))
