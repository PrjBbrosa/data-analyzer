"""The period two independently clocked channels both recorded."""
import numpy as np
import pytest

from mf4_analyzer.analysis_signal_prepare import common_time_span


def test_sampling_phase_at_both_ends_is_trimmed_quietly():
    signal = np.arange(5, 5001) * 0.002
    speed = 0.026 + np.arange(99) * 0.1
    common = common_time_span(signal, speed)
    kept = signal[common.start:common.stop]
    assert kept[0] >= speed[0] and kept[-1] <= speed[-1]
    assert signal[common.start - 1] < speed[0] and signal[common.stop] > speed[-1]
    assert common.span == (kept[0], kept[-1])
    assert common.trimmed and not common.notable


def test_full_coverage_keeps_every_sample():
    signal = np.linspace(0.0, 1.0, 101)
    common = common_time_span(signal, np.array([0.0, 0.5, 1.0]))
    assert (common.start, common.stop, common.trimmed, common.notable) == (0, 101, False, False)


@pytest.mark.parametrize("speed", [np.arange(3.0, 10.1, 0.1), np.arange(0.0, 7.0, 0.1)])
def test_a_loss_beyond_two_slow_samples_is_notable(speed):
    common = common_time_span(np.arange(0.0, 10.0, 0.01), speed)
    assert common.trimmed and common.notable


def test_loss_is_measured_inside_the_requested_range():
    signal, speed = np.arange(0.0, 10.0, 0.01), np.arange(3.0, 10.1, 0.1)
    common = common_time_span(signal, speed, requested_range=(4.0, 6.0))
    assert not common.trimmed and not common.notable
    assert common.span == common.requested == pytest.approx((4.0, 6.0))


def test_disjoint_clocks_have_no_common_span():
    assert common_time_span(np.arange(0.0, 1.0, 0.01), np.arange(5.0, 6.0, 0.1)) is None
    assert common_time_span(
        np.arange(0.0, 9.0, 0.01), np.arange(5.0, 6.0, 0.1), requested_range=(0.0, 2.0)) is None


@pytest.mark.parametrize("bad", [[0.0, 1.0, 1.0], [0.0, np.nan, 2.0], [0.0], [2.0, 1.0]])
def test_an_invalid_clock_is_not_reported_as_missing_overlap(bad):
    with pytest.raises(ValueError):
        common_time_span(np.arange(0.0, 3.0, 0.1), bad)


def test_float_noise_on_one_clock_does_not_drop_an_end_sample():
    signal = np.arange(1000) * 0.002
    common = common_time_span(signal, signal + 1e-10)
    assert (common.start, common.stop, common.trimmed) == (0, 1000, False)
