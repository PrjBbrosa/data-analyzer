"""Native MF4 measurements on periodic clocks with noisy acquisition stamps."""
import numpy as np
import pytest

from mf4_analyzer.io.signal_access import read_signal
from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers.mf4_factory import write_signal_groups_mf4
from tests.ui.test_multichannel_single_compute_gui_baseline import _worker


@pytest.fixture
def measurement(qtbot, tmp_path, monkeypatch):
    k = np.arange(16001)
    times = 3.25 + k / 500
    tone = np.sin(2 * np.pi * 40 * k / 500)
    jitter = times + (k % 2) * 0.0003
    burst = times + np.choose(k % 3, [0., -.001, -.002])
    path = write_signal_groups_mf4(tmp_path / "periodic.mf4", [
        [("tone", tone, jitter, "Nm")],
        [("ideal", tone, times, "Nm")],
        [("burst", tone[:-1], burst[:-1], "Nm")],
        [("slow", tone[::2], times[::2] + (k[:8001] % 2) * .0003, "Nm")],
    ])
    win = MainWindow()
    qtbot.addWidget(win)
    notices = []
    monkeypatch.setattr(win, "toast", lambda *args, **kw: notices.append(args))
    win.request_explicit_native_import(path)
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=20000)
    fid, = win.files
    assert win.files[fid].is_native
    return win, fid, notices


def _compute(measurement, qtbot, section, name, span=None):
    win, fid, notices = measurement
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    win._attach_files_to_active_context([fid])
    ctx = win._analysis_ctx(section)
    if section == "order":
        ctx.set_rpm_mode("manual")
        ctx.apply_params({"manual_rpm": 1200., "samples_per_rev": 64, "max_order": 10.})
        button = ctx.btn_ot
    else:
        if ctx.combo_nfft.findText("1000") < 0:
            ctx.combo_nfft.addItem("1000")
        ctx.apply_params({"nfft": 1000, "nfft_mode": "fixed", "avg_mode": "线性平均",
                          "overlap": .5})
        button = ctx.btn_fft if section == "fft" else ctx.btn_compute
    win._sync_active_analysis_params(section)
    win.navigator.set_checked_channels([(fid, name)])
    win.navigator.channels_changed.emit()
    if span is not None:
        win._on_time_range_enabled_changed(True)
        win._apply_user_range_commit(span)
    assert button.isEnabled(), notices
    button.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section), timeout=10000)
    manager = win.analysis_managers[section]
    state = manager.get(manager.active)
    pane = state.panes[0]
    binding = pane.result_binding
    assert binding and not binding.stale, notices
    assert binding.request.sources == ((fid, name),)
    assert binding.request.time_range == span
    key, = binding.keys
    assert win._analysis_cache_key_for_view_source(section, state, pane, 0, fid, name) == key
    return win.analysis_caches[section].get(key)


@pytest.mark.parametrize("section", ["fft", "fft_time", "order"])
def test_native_clock_button_keeps_samples_and_uses_mean(measurement, qtbot, section, monkeypatch):
    from mf4_analyzer import analysis_signal_prepare as preparation
    rebuild = preparation.rebuild_native_time_axis
    calls = []

    def counted(*args, **kwargs):
        calls.append(len(args[0]))
        return rebuild(*args, **kwargs)

    monkeypatch.setattr(preparation, "rebuild_native_time_axis", counted)
    win, fid, _ = measurement
    fd = win.files[fid]
    signal = read_signal(fd, "tone")
    t, y = signal.time.copy(), signal.values.copy()
    result = _compute(measurement, qtbot, section, "tone")
    assert _compute(measurement, qtbot, section, "tone") is result
    assert calls == [len(t)]
    assert result.effective.fs == pytest.approx(500.)
    assert result.effective.time_axis["method"] == "record_mean_rebuild"
    if section == "fft":
        freq, amp, psd = result
        assert freq[amp.argmax()] == pytest.approx(40., abs=.25)
        ideal = _compute(measurement, qtbot, section, "ideal")
        for observed, expected in zip(result, ideal):
            np.testing.assert_array_equal(observed, expected)
        burst = _compute(measurement, qtbot, section, "burst")
        assert burst[0][burst[1].argmax()] == pytest.approx(40., abs=.25)
    elif section == "fft_time":
        np.testing.assert_allclose(result.frequencies[result.amplitude.argmax(axis=0)], 40.)
        starts = np.r_[np.arange(0, 15001, 500), 15001]
        np.testing.assert_allclose(result.times, 3.25 + (starts + 499.5) / 500)
    else:
        step = result.orders[1] - result.orders[0]
        assert result.orders[result.amplitude.mean(axis=0).argmax()] == pytest.approx(2., abs=step)
    original = read_signal(fd, "tone")
    np.testing.assert_array_equal(original.time, t)
    np.testing.assert_array_equal(original.values, y)
    assert original.sampling.status == "unknown"


def test_fft_overlay_uses_each_clock_and_previews_recorded_stamps(measurement, monkeypatch):
    win, fid, notices = measurement
    win.toolbar._set_mode("fft")
    win.chart_stack.ensure_analysis_page_ready("fft")
    win._attach_files_to_active_context([fid])
    ctx = win.inspector.fft_ctx
    rates = {"tone": 500, "slow": 250}
    win.navigator.set_checked_channels([(fid, name) for name in rates])
    win.navigator.channels_changed.emit()
    entries = []
    plot = win._plot_fft_entries

    def capture(rows, canvas):
        entries.extend(rows)
        return plot(rows, canvas)

    monkeypatch.setattr(win, "_plot_fft_entries", capture)
    ctx.btn_fft.click()
    assert len(entries) == 2, notices
    rows = "\n".join(ctx._effective_facts_rows)
    for entry in entries:
        name = entry["channel"]
        fs = rates[name]
        np.testing.assert_array_equal(entry["time"], read_signal(win.files[fid], name).time)
        assert entry["freq"][-1] == pytest.approx(fs / 2, abs=.1)
        assert entry["freq"][entry["amp"].argmax()] == pytest.approx(40., abs=.1)
        assert f"约 {fs} Hz · 原值保留" in rows
    assert "Fs 冲突" not in rows + str(ctx._effective_warnings)


def test_order_drift_aligns_speed_before_rebuilding_the_integration_grid(qtbot, tmp_path, monkeypatch):
    k = np.arange(16001)
    measured = np.where(k < 8000, k * .002, 16 + (k - 8000) * .003)
    rpm_times = np.arange(2001) / 50
    rpm = 600 + 18 * measured
    # Cumulative angle on the periodic grid, with RPM sampled at the
    # recorded instants. Using the rebuilt grid to look up RPM adds 24 revs.
    revolutions = np.r_[0., np.cumsum((rpm[:-1] + rpm[1:]) / (120 * 400))]
    tone = np.sin(2 * np.pi * 2 * revolutions)
    path = write_signal_groups_mf4(tmp_path / "drift.mf4", [
        [("drift", tone, measured, "Nm")],
        [("motor", 600 + 18 * rpm_times, rpm_times, "rpm")],
    ])
    win = MainWindow()
    qtbot.addWidget(win)
    win.request_explicit_native_import(path)
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=20000)
    fid, = win.files
    win.toolbar._set_mode("order")
    win.chart_stack.ensure_analysis_page_ready("order")
    win._attach_files_to_active_context([fid])
    ctx = win.inspector.order_ctx
    ctx.set_rpm_mode("channel")
    ctx.apply_params({"rpm_factor": 1., "samples_per_rev": 64, "max_order": 10.})
    win._sync_active_analysis_params("order")
    source = (fid, "motor")
    params = ctx.compute_params()
    estimate = win._order_effective_params_for_source(params, fid, "drift", source, None)
    assert estimate["n_angle_samples"] == round(64 * revolutions[-1])
    doubled = win._order_effective_params_for_source(
        dict(params, rpm_factor=2.), fid, "drift", source, None,
    )
    assert doubled["n_angle_samples"] == round(128 * revolutions[-1])
    built = win._build_order_job(0, fid, "drift", source, warn=False)
    assert built is not None
    job, context = built
    result = job(_worker())
    assert result.effective.revolutions == pytest.approx(revolutions[-1], abs=1e-7)
    assert result.effective.fs == pytest.approx(400.)
    assert result.orders[result.amplitude.mean(axis=0).argmax()] == pytest.approx(2., abs=.05)
    monkeypatch.setattr(win, "_order_inputs", lambda *a, **kw: pytest.fail("reuse the integrated count"))
    key = win._analysis_cache_key("order", fid, "drift", rpm_source=source, time_range=None)
    assert key == context["analysis_key"]


def test_fft_time_rejects_budget_without_building_the_grid(measurement, monkeypatch):
    from mf4_analyzer import analysis_signal_prepare, spectrogram_resources
    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped

    win, fid, _ = measurement
    win.toolbar._set_mode("fft_time")
    win.chart_stack.ensure_analysis_page_ready("fft_time")
    params = dict(win.inspector.fft_time_ctx.compute_params(), nfft=1000, nfft_mode="fixed")
    job, _ = win._build_fft_time_job(0, fid, "tone", params, time_range=None)
    monkeypatch.setattr(spectrogram_resources, "available_memory_bytes", lambda: 0)
    monkeypatch.setattr(analysis_signal_prepare, "rebuild_native_time_axis",
                        lambda *a, **kw: pytest.fail("budget refused the grid"))
    with pytest.raises(AnalysisJobSkipped, match="MiB"):
        job(_worker())
    assert not spectrogram_resources.spectrogram_resources._active


@pytest.mark.parametrize("section", ["fft", "fft_time", "order"])
def test_shifted_shared_jitter_uses_selected_clock(qtbot, section):
    import pandas as pd
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.signal.channel_recipe import make_single

    k = np.arange(16001)
    recorded = np.where(k < 8000, k * .002, 16 + (k - 8000) * .003)
    frame = pd.DataFrame({"time": recorded, "signal": np.sin(2 * np.pi * 40 * k / 500)})
    fd = FileData("shared.mf4", frame, list(frame.columns), {"signal": "Nm"})
    entry = make_single("shifted", "Nm", "time_shift", "signal", .02)
    applied, = replay(fd, [entry.to_dict()])
    assert applied.applied
    original = read_signal(fd, "shifted")
    assert original.sampling.status == "known"
    win = MainWindow()
    qtbot.addWidget(win)
    win.files["shared"] = fd
    win.navigator.add_file("shared", fd)
    result = _compute((win, "shared", []), qtbot, section, "shifted")
    assert result.effective.fs == pytest.approx(400.)
    assert result.effective.time_axis["method"] == "record_mean_rebuild"
    selected = _compute((win, "shared", []), qtbot, section, "shifted", (1., 12.))
    assert selected.effective.fs == pytest.approx(500.)
    np.testing.assert_array_equal(read_signal(fd, "shifted").time, recorded + .02)
