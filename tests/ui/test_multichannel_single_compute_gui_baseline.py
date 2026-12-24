"""T0: the GUI single-compute job path on the multichannel fixtures.

Plan ``2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md`` T0
"保留当前真实按钮单算结果作对照".  The compute buttons end in exactly these
builders (``_build_fft_time_job`` / ``_build_order_job`` /
``_build_frf_candidate``) whose job runs on the analysis worker.  Running the
built job synchronously here records what one single compute produces, so
the later multi-target paths (T3/T6) can be compared value-by-value against
:func:`single_compute_fft_time` & co. instead of against themselves.
"""
from __future__ import annotations

from types import SimpleNamespace

from dataclasses import replace

import numpy as np
import pytest

from mf4_analyzer.signal.frf import FrfParams, compute_frf
from mf4_analyzer.signal.order_cot import COTOrderAnalyzer, COTParams
from mf4_analyzer.signal.spectrogram import SpectrogramAnalyzer, SpectrogramParams
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx
from tests._helpers.analysis_views import edit_params


def _worker():
    return SimpleNamespace(
        cancelled=lambda: False,
        progress=SimpleNamespace(emit=lambda *_args: None),
    )


@pytest.fixture
def win(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.files.clear()
    return window


def _attach(win, section, fids):
    win.view_manager.get(win.view_manager.active).attached_file_ids = list(fids)
    manager = win.analysis_managers[section]
    state = manager.get(manager.active)
    state.attached_file_ids = list(fids)
    win._refresh_analysis_candidates(section)
    win._update_combos()
    return state


# -- reusable single-compute references (T3/T6 compare against these) ------


def single_compute_fft_time(win, fid, channel, *, nfft):
    """Run the production single-item FFT-vs-Time job; ``nfft=None`` = auto."""
    params = dict(win.inspector.fft_time_ctx.get_params())
    if nfft is None:
        params.update(nfft=None, nfft_mode="auto", nfft_effective=None)
    else:
        params.update(nfft=int(nfft), nfft_mode="fixed", nfft_effective=int(nfft))
    params["overlap"] = 0.5
    built = win._build_fft_time_job(0, fid, channel, params, time_range=None)
    assert built is not None
    job, ctx = built
    return job(_worker()), ctx


def single_compute_order(win, fid, channel, rpm_source):
    # The Order Inspector carries ONE Fs field, re-seeded from the selected
    # signal's file when the user picks it, and stores it in the View.
    # Mirror that selection here.  T0 finding for T3: a multi-target batch
    # must resolve Fs per target from its own source, not reuse this field.
    edit_params(win, "order", {"fs": float(win.files[fid].fs)})
    built = win._build_order_job(0, fid, channel, rpm_source, warn=False)
    if built is None:
        return None, None
    job, ctx = built
    return job(_worker()), ctx


def single_compute_frf(win, state, output_key, input_key):
    pane = state.panes[0]
    pane.input_source = tuple(input_key)
    pane.output_source = tuple(output_key)
    candidate = win._build_frf_candidate(state, 0)
    return candidate["job"](_worker()), candidate


# -- FFT-vs-Time ---------------------------------------------------------------


def _register_two_rate_sources(win):
    for fid, series in fx.two_rate_acc_sources().items():
        fx.register_series_file(win, fid, [series])
    win.toolbar._set_mode("fft_time")
    return _attach(win, "fft_time", ["src_a", "src_b"])


def test_fft_time_single_compute_explicit_nfft_matches_direct_analyzer(win):
    _register_two_rate_sources(win)
    sources = fx.two_rate_acc_sources()
    for fid, series in sources.items():
        result, ctx = single_compute_fft_time(win, fid, "Acc_X", nfft=1024)
        assert ctx["source"] == (fid, "Acc_X")
        direct = SpectrogramAnalyzer.compute(
            series.values, series.time,
            SpectrogramParams(fs=series.fs, nfft=1024, overlap=0.5),
            "Acc_X",
        )
        # Same algorithm, same input: value-for-value identical.
        assert result.amplitude.dtype == direct.amplitude.dtype == np.float32
        np.testing.assert_array_equal(result.amplitude, direct.amplitude)
        np.testing.assert_array_equal(result.times, direct.times)
        np.testing.assert_array_equal(result.frequencies, direct.frequencies)
        assert result.params.fs == series.fs
        assert result.params.nfft == 1024
        peaks = result.frequencies[np.argmax(result.amplitude, axis=0)]
        assert set(peaks.tolist()) == {fx.EXPECTED_ACC_PEAK_HZ[fid]}
        assert result.effective is not None


def test_fft_time_single_compute_auto_window_resolves_per_source_rate(win):
    _register_two_rate_sources(win)
    resolved = {}
    for fid in ("src_a", "src_b"):
        result, ctx = single_compute_fft_time(win, fid, "Acc_X", nfft=None)
        resolved[fid] = (result.params.fs, result.params.nfft, ctx["params"]["nfft_effective"])
        assert result.params.nfft == ctx["params"]["nfft_effective"]
        # The nearest bin to this source's tone carries the peak in every frame.
        peaks = result.frequencies[np.argmax(result.amplitude, axis=0)]
        df = result.frequencies[1] - result.frequencies[0]
        np.testing.assert_allclose(peaks, fx.EXPECTED_ACC_PEAK_HZ[fid], atol=df / 2 + 1e-9)
    assert resolved["src_a"][0] == fx.SOURCE_A_FS
    assert resolved["src_b"][0] == fx.SOURCE_B_FS


# -- Order ---------------------------------------------------------------------


def _register_order_sources(win, case):
    signals = list(case.signals.values())
    by_fs = {}
    for item in signals:
        by_fs.setdefault(item.fs, []).append(item)
    fids = []
    for index, (_fs, group) in enumerate(sorted(by_fs.items(), reverse=True)):
        fid = f"drive{index}"
        fx.register_series_file(win, fid, group)
        fids.append(fid)
    fx.register_series_file(win, "speed", [case.rpm])
    win.toolbar._set_mode("order")
    ctx = win.inspector.order_ctx
    ctx.apply_params({
        "samples_per_rev": 64, "nfft": 512, "max_order": 10.0,
        "order_res": 0.05, "time_res": 0.5, "rpm_factor": 1.0,
        "rpm_mode": "channel",
    })
    _attach(win, "order", fids + ["speed"])
    # signal name -> owning logical source (one clock per source)
    return {
        name: next(fid for fid in fids if name in win.files[fid].data.columns)
        for name in case.signals
    }


def _expected_cot(series, rpm_on_clock):
    params = COTParams(samples_per_rev=64, nfft=512, max_order=10.0,
                       order_res=0.05, time_res=0.5, fs=series.fs)
    return COTOrderAnalyzer.compute(series.values, rpm_on_clock, series.time, params)


def test_order_single_compute_cross_source_rpm_matches_independent_alignment(win):
    case = fx.constant_speed_order_case()
    owner = _register_order_sources(win, case)
    for name, series in case.signals.items():
        result, ctx = single_compute_order(win, owner[name], name, ("speed", "n_motor"))
        assert result is not None, name
        assert ctx["source"] == (owner[name], name)
        direct = _expected_cot(series, np.full(series.time.size, fx.MANUAL_RPM))
        np.testing.assert_array_equal(result.amplitude, direct.amplitude)
        np.testing.assert_array_equal(result.times, direct.times)
        peak = result.orders[int(np.argmax(result.amplitude.mean(axis=0)))]
        assert peak == pytest.approx(case.expected_orders[name], abs=1e-9)


def test_order_single_compute_manual_rpm_needs_no_channel(win):
    case = fx.constant_speed_order_case()
    owner = _register_order_sources(win, case)
    edit_params(win, "order", {"rpm_mode": "manual", "manual_rpm": fx.MANUAL_RPM})
    series = case.signals["vib_100hz"]
    result, _ctx = single_compute_order(win, owner["vib_100hz"], "vib_100hz", None)
    assert result is not None
    direct = _expected_cot(series, np.full(series.time.size, fx.MANUAL_RPM))
    np.testing.assert_array_equal(result.amplitude, direct.amplitude)


def test_order_single_compute_variable_speed_aligns_each_signal_clock(win):
    case = fx.variable_speed_order_case()
    owner = _register_order_sources(win, case)
    for name, series in case.signals.items():
        result, _ctx = single_compute_order(win, owner[name], name, ("speed", "n_motor"))
        assert result is not None, name
        expected = _expected_cot(series, np.interp(series.time, case.rpm.time, case.rpm.values))
        np.testing.assert_allclose(result.amplitude, expected.amplitude, rtol=0, atol=1e-12)
        np.testing.assert_array_equal(result.times, expected.times)
        per_frame = result.orders[np.argmax(result.amplitude, axis=1)]
        np.testing.assert_allclose(per_frame, case.expected_orders[name], atol=1e-9)


def test_order_single_compute_short_rpm_channel_is_cut_not_held(win):
    """No endpoint hold: only samples inside the motor-speed coverage are used."""
    case = fx.constant_speed_order_case(rpm_short_by_s=fx.RPM_SHORT_BY_S)
    owner = _register_order_sources(win, case)
    result, _ctx = single_compute_order(win, owner["vib_60hz"], "vib_60hz", ("speed", "n_motor"))
    vib = case.signals["vib_60hz"]
    keep = vib.time <= case.rpm.time[-1]
    covered = replace(vib, time=vib.time[keep], values=vib.values[keep])
    expected = _expected_cot(
        covered, np.interp(covered.time, case.rpm.time, case.rpm.values))
    np.testing.assert_array_equal(result.amplitude, expected.amplitude)
    np.testing.assert_array_equal(result.times, expected.times)
    assert result.effective.n_samples == int(keep.sum())


# -- FRF -----------------------------------------------------------------------


def _register_frf_source(win, case):
    fx.register_series_file(win, "hammer", [case.input, *case.outputs.values()])
    win.inspector.frf_ctx.spin_t_win.setValue(fx.FRF_T_WIN_S)
    return _attach(win, "frf", ["hammer"])


@pytest.mark.parametrize("output", ["resp_2f", "resp_half", "resp_delay"])
def test_frf_single_compute_matches_direct_estimate(win, output):
    case = fx.frf_broadband_case()
    state = _register_frf_source(win, case)
    result, candidate = single_compute_frf(
        win, state, ("hammer", output), ("hammer", "Hammer_Force"),
    )
    assert candidate["input_source"] == ("hammer", "Hammer_Force")
    assert candidate["output_source"] == ("hammer", output)
    direct = compute_frf(
        case.input.values, case.outputs[output].values, fs=case.fs,
        params=FrfParams(t_win_s=fx.FRF_T_WIN_S),
        input_time=case.input.time, output_time=case.outputs[output].time,
    )
    np.testing.assert_array_equal(result.frequencies, direct.frequencies)
    np.testing.assert_array_equal(result.transfer, direct.transfer)
    np.testing.assert_array_equal(result.coherence, direct.coherence)
    assert result.effective.segments == direct.effective.segments
    if output in fx.FRF_GAINS:
        np.testing.assert_allclose(np.abs(result.transfer), fx.FRF_GAINS[output], rtol=1e-12)
