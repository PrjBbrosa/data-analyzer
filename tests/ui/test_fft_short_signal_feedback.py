"""GUI Welch clamping keeps visible facts without duplicate runtime warnings."""

import warnings

import numpy as np
import pytest

from mf4_analyzer.signal.fft import FFTAnalyzer
from mf4_analyzer.ui.main_window._fft_mixin import FFTMixin


PARAMS = {
    "window": "hanning",
    "nfft": 2048,
    "avg_mode": "线性平均",
    "avg_overlap": 50,
}


@pytest.mark.parametrize("n_samples", [0, 1, 1280, 1281, 4096])
def test_gui_welch_uses_real_segment_without_duplicate_warning(n_samples):
    fs = 1000.0
    sig = np.sin(2 * np.pi * 40 * np.arange(n_samples) / fs)
    if 0 < n_samples < PARAMS["nfft"]:
        with pytest.warns(UserWarning, match="frequency resolution clamped"):
            expected = FFTAnalyzer.compute_averaged_fft(sig, fs, nfft=2048)
    else:
        expected = FFTAnalyzer.compute_averaged_fft(sig, fs, nfft=2048)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = FFTMixin()._fft_compute_arrays(sig, fs, PARAMS)

    assert not caught
    for actual, reference in zip(result, expected):
        np.testing.assert_array_equal(actual, reference)
    if n_samples == 0:
        assert result.effective is None
        return
    facts = result.effective
    actual_nfft = min(2048, n_samples)
    assert facts.nfft_requested == 2048
    assert facts.nfft == actual_nfft
    assert facts.df == pytest.approx(fs / actual_nfft)
    assert facts.window_s == pytest.approx(actual_nfft / fs)
    assert facts.shortened == (n_samples < 2048)
    if len(result[0]) > 1:
        assert facts.df == pytest.approx(result[0][1] - result[0][0])


def test_gui_welch_does_not_hide_unrelated_analyzer_warning(monkeypatch):
    compute = FFTAnalyzer.compute_averaged_fft

    def warning_compute(*args, **kwargs):
        warnings.warn("unrelated analyzer warning", UserWarning)
        return compute(*args, **kwargs)

    monkeypatch.setattr(FFTAnalyzer, "compute_averaged_fft", warning_compute)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        FFTMixin()._fft_compute_arrays(np.ones(1281), 1000.0, PARAMS)
    assert [str(item.message) for item in caught] == ["unrelated analyzer warning"]


def test_real_short_signal_result_reaches_fft_facts_card(qtbot):
    from mf4_analyzer.ui.inspector_sections import FFTContextual

    result = FFTMixin()._fft_compute_arrays(np.ones(1281), 1000.0, PARAMS)
    ctx = FFTContextual()
    qtbot.addWidget(ctx)
    ctx.set_effective_facts(result.effective, ())

    assert "2048 → 1281" in ctx.effective_facts_text()
    assert f"{1000 / 1281:g} Hz" in ctx.effective_facts_text()
    assert "请求 NFFT 2048，仅能提供 1281" in ctx.effective_warnings_text()
    assert not ctx.lbl_effective_facts.isVisibleTo(ctx)
    assert ctx.lbl_effective_warnings.isVisibleTo(ctx)


def test_zero_padded_single_frame_facts_keep_real_window(qtbot):
    from mf4_analyzer.ui.inspector_sections import FFTContextual

    params = {
        "window": "hanning",
        "nfft": 4096,
        "avg_mode": "单帧",
        "avg_overlap": 0,
    }
    result = FFTMixin()._fft_compute_arrays(np.ones(1000), 1000.0, params)
    facts = result.effective
    assert facts.nfft == 4096
    assert facts.window_samples == 1000
    assert facts.window_s == pytest.approx(1.0)
    assert facts.df == pytest.approx(1000.0 / 4096.0)

    ctx = FFTContextual()
    qtbot.addWidget(ctx)
    ctx.set_effective_facts(facts, ())
    text = ctx.effective_facts_text()
    assert "频率 bin 间隔 Δf" in text
    assert "1 s" in text
    assert "4.096" not in text
    assert "1000 → 4096" in text


@pytest.mark.parametrize("preset", [False, True], ids=["view", "preset"])
@pytest.mark.parametrize("stored, percent", [(0.5, 50), (0.75, 75), (0.29, 29), (1, 1)])
def test_fft_restores_average_overlap_as_whole_percent(qtbot, preset, stored, percent):
    from mf4_analyzer.ui.inspector_sections import FFTContextual

    ctx = FFTContextual()
    qtbot.addWidget(ctx)
    ctx.spin_avg_overlap.setValue(10)
    restore = ctx._apply_preset if preset else ctx.apply_params
    restore({"avg_mode": "线性平均", "avg_overlap": stored})
    assert ctx.spin_avg_overlap.value() == percent
    assert ctx.compute_params()["avg_overlap"] == percent
    assert ctx._collect_preset()["avg_overlap"] == percent


@pytest.mark.parametrize("auto", [False, True])
@pytest.mark.parametrize("avg_mode", ["线性平均", "峰值保持"])
@pytest.mark.parametrize("percent", [0, 1, 2, 50, 75, 95])
def test_overlap_field_percent_is_the_overlap_computed(qtbot, percent, avg_mode, auto):
    """FFT-OVL-01: 1 % was read as the fraction 1.0 and clamped to 95 %."""
    from mf4_analyzer.batch_compute import compute_fft_dataframe, fft_effective_facts_from_compute
    from mf4_analyzer.ui.inspector_sections import FFTContextual

    fs, n = 1000.0, 1024
    sig = np.linspace(0, 2, n) * np.sin(2 * np.pi * 125 * np.arange(256, 256 + n) / fs)
    ctx = FFTContextual()
    qtbot.addWidget(ctx)
    ctx.apply_params({
        "window": "hanning", "nfft": None if auto else 512,
        "nfft_mode": "auto" if auto else "fixed", "t_win_s": 0.25,
        "avg_mode": avg_mode, "avg_overlap": percent,
    })
    params = ctx.compute_params()
    assert params["avg_overlap"] == percent
    result = FFTMixin()._fft_compute_arrays(sig, fs, params)
    facts = result.effective
    assert facts.overlap == pytest.approx(percent / 100)

    if avg_mode == "线性平均":
        expected = FFTAnalyzer.compute_averaged_fft(
            sig, fs, "hanning", facts.nfft, percent / 100)
    else:
        expected = FFTAnalyzer.compute_peak_hold_fft(
            sig, fs, win="hanning", nfft=facts.nfft, overlap=percent / 100)
    np.testing.assert_array_equal(result[1], expected[1])
    if not auto:
        assert facts.frames == {0: 2, 1: 2, 2: 2, 50: 3, 75: 5, 95: 21}[percent]

    frame = compute_fft_dataframe(sig, fs, params)
    batch = fft_effective_facts_from_compute(
        sig, fs, params, freq=frame["frequency_hz"].to_numpy())
    assert (batch.overlap, batch.frames, batch.nfft) == (facts.overlap, facts.frames, facts.nfft)
