from tests._helpers.analysis_views import set_view_params
from tests._helpers.import_tasks import wait_for_imports
import pytest

from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.ui.main_window import MainWindow


def _assert_subplot_materially_fills_viewport(canvas, expected_rows):
    assert len(canvas.axes_list) == expected_rows
    viewport = canvas._glw.viewport().rect()
    rects = [handle.view_box.sceneBoundingRect() for handle in canvas.axes_list]
    assert all(
        rect.width() >= max(1.0, viewport.width() * 0.25)
        for rect in rects
    )
    assert all(
        rect.height() >= max(1.0, viewport.height() * 0.10 / expected_rows)
        for rect in rects
    )
    combined_height = max(rect.bottom() for rect in rects) - min(
        rect.top() for rect in rects
    )
    assert combined_height >= max(1.0, viewport.height() * 0.25)


def test_main_window_constructs(qtbot, qapp):
    w = MainWindow()
    qtbot.addWidget(w)
    assert w.toolbar is not None
    assert w.navigator is not None
    assert w.chart_stack is not None
    assert w.inspector is not None


def test_fft_time_effective_auto_nfft_resolves_before_cache_key(qapp, qtbot):
    import json

    w = MainWindow()
    qtbot.addWidget(w)

    p = {
        "fid": "f1",
        "channel": "speed",
        "time_range": (0.0, 52.1),
        "fs": 96.0,
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "overlap": 0.75,
        "window": "hanning",
        "remove_mean": True,
        "db_reference": 1.0,
    }
    effective = w._resolve_fft_time_effective_params(p, 5002)

    assert effective["nfft"] == 256
    assert effective["nfft_effective"] == 256
    assert effective["nfft_mode"] == "auto"
    key = w._fft_time_analysis_cache_key("f1", "speed", effective, 0)
    assert isinstance(json.loads(key[2])["nfft"], int)
    assert json.loads(key[2])["nfft"] == 256
    assert json.loads(key[2]).get("nfft_facts_signature") is not None

    m4 = w._resolve_fft_time_effective_params(
        dict(p, fs=1000.0, t_win_s=1.5, overlap=0.5), 10000
    )
    assert m4["nfft_effective"] == 4096
    assert m4["nfft_decision"].frames == 4
    assert m4["nfft_decision"].status == "notice"

    m5 = w._resolve_fft_time_effective_params(
        dict(p, fs=1000.0, t_win_s=1.5, overlap=0.5), 8000
    )
    assert m5["nfft_effective"] == 2048
    assert m5["nfft_decision"].requested_nfft == 4096
    assert "fft_time_frame_guard" in m5["nfft_decision"].reasons

    same_nfft_short = w._resolve_fft_time_effective_params(
        dict(p, fs=1000.0, t_win_s=1.5, overlap=0.5), 3000
    )
    same_nfft_long = w._resolve_fft_time_effective_params(
        dict(p, fs=1000.0, t_win_s=8.0, overlap=0.5), 3000
    )
    assert same_nfft_short["nfft_effective"] == same_nfft_long["nfft_effective"]
    assert (
        same_nfft_short["nfft_facts_signature"]
        != same_nfft_long["nfft_facts_signature"]
    )

    fixed = w._resolve_fft_time_effective_params(
        dict(p, nfft=1024, nfft_mode="fixed"), 5002
    )
    assert fixed["nfft"] == 1024
    assert fixed["nfft_effective"] == 1024
    assert fixed["nfft_mode"] == "fixed"


def test_fft_time_analysis_cache_key_auto_uses_effective_nfft(
    qapp, qtbot, monkeypatch
):
    import json
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.arange(5002, dtype=float) / 96.0
    sig = np.sin(2.0 * np.pi * 3.0 * t)
    w.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"speed": sig}),
        time_array=t,
        channel_units={"speed": "rpm"},
    )
    params = {
        "fs": 96.0,
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "nfft_preview": 256,
        "overlap": 0.75,
        "window": "hanning",
        "remove_mean": True,
        "db_reference": 1.0,
    }
    monkeypatch.setattr(w.inspector.fft_time_ctx, "get_params", lambda: params)
    monkeypatch.setattr(w.inspector.fft_time_ctx, "compute_params", lambda: params)

    generic_key = w._analysis_cache_key("fft_time", "f1", "speed", pane_idx=0)
    effective = w._resolve_fft_time_effective_params(params, len(sig))
    effective_key = w._fft_time_analysis_cache_key("f1", "speed", effective, 0)
    key_params = json.loads(generic_key[2])

    assert generic_key == effective_key
    assert key_params["nfft"] == 256


def test_fft_time_dispatch_uses_effective_auto_nfft(qapp, qtbot, monkeypatch):
    import json
    import numpy as np
    import pandas as pd
    from types import SimpleNamespace

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.arange(5002, dtype=float) / 96.0
    sig = np.sin(2.0 * np.pi * 3.0 * t)
    w.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"speed": sig}),
        time_array=t,
        channel_units={"speed": "rpm"},
    )
    monkeypatch.setattr(w, "_check_uniform_or_prompt", lambda *_args: True)
    monkeypatch.setattr(
        w.inspector.fft_time_ctx,
        "get_params",
        lambda: {
            "fs": 96.0,
            "nfft": None,
            "nfft_mode": "auto",
            "t_win_s": 1.5,
            "overlap": 0.75,
            "window": "hanning",
            "remove_mean": True,
            "db_reference": 1.0,
            "amplitude_mode": "amplitude_db",
            "cmap": "turbo",
        },
    )

    seen = {}

    from mf4_analyzer.signal import spectrogram as spectrogram_mod

    def fake_compute(
        _sig,
        _time,
        params,
        channel_name="",
        unit="",
        progress_callback=None,
        cancel_token=None,
        max_amplitude_bytes=None,
    ):
        seen["nfft"] = params.nfft
        seen["ctx_nfft"] = ctx["render_params"]["nfft"]
        seen["factory_params_nfft"] = ctx["params"]["nfft"]
        return SimpleNamespace(params=params, metadata={"frames": 1, "hop": 1})

    class DummyProgress:
        def emit(self, *args):
            pass

    class DummyWorker:
        progress = DummyProgress()
        @staticmethod
        def cancelled():
            return False

    monkeypatch.setattr(
        spectrogram_mod.SpectrogramAnalyzer,
        "compute",
        staticmethod(fake_compute),
    )
    job, ctx = w._build_fft_time_job(
        0, "f1", "speed", w.inspector.fft_time_ctx.get_params(), time_range=None,
    )
    assert job(DummyWorker()) is not None
    assert seen == {
        "nfft": 256,
        "ctx_nfft": 256,
        "factory_params_nfft": 256,
    }


def test_fft_time_render_auto_frequency_range_uses_full_result(qapp, qtbot):
    from types import SimpleNamespace

    import numpy as np

    w = MainWindow()
    qtbot.addWidget(w)

    class Canvas:
        def __init__(self):
            self.kwargs = None

        def plot_result(self, result, **kwargs):
            self.kwargs = kwargs

        def set_tick_density(self, xt, yt):
            pass

    freq = np.arange(0.0, 51.0, 1.0)
    amp = np.zeros((freq.size, 4), dtype=float)
    amp[1, :] = [0.2, 1.0, 0.5, 0.1]
    result = SimpleNamespace(
        times=np.arange(4, dtype=float),
        frequencies=freq,
        amplitude=amp,
        params=SimpleNamespace(db_reference=1.0),
        channel_name="speed",
        unit="rpm",
    )
    p = {
        "amplitude_mode": "amplitude",
        "cmap": "turbo",
        "freq_auto": True,
        "x_auto": True,
        "y_auto": True,
        "z_auto": True,
    }
    canvas = Canvas()

    w._render_fft_time_on(canvas, result, p)

    assert canvas.kwargs["freq_range"] is None  # Canvas uses all result bins.


def test_fft_time_render_manual_frequency_range_is_preserved(qapp, qtbot):
    from types import SimpleNamespace

    import numpy as np

    w = MainWindow()
    qtbot.addWidget(w)

    class Canvas:
        def __init__(self):
            self.kwargs = None

        def plot_result(self, result, **kwargs):
            self.kwargs = kwargs

        def set_tick_density(self, xt, yt):
            pass

    freq = np.arange(0.0, 51.0, 1.0)
    amp = np.zeros((freq.size, 2), dtype=float)
    amp[1, :] = 1.0
    result = SimpleNamespace(
        times=np.arange(2, dtype=float),
        frequencies=freq,
        amplitude=amp,
        params=SimpleNamespace(db_reference=1.0),
        channel_name="speed",
        unit="rpm",
    )
    p = {
        "amplitude_mode": "amplitude",
        "cmap": "turbo",
        "freq_auto": False,
        "freq_min": 2.0,
        "freq_max": 12.0,
        "x_auto": True,
        "y_auto": False,
        "z_auto": True,
    }
    canvas = Canvas()

    w._render_fft_time_on(canvas, result, p)

    assert canvas.kwargs["freq_range"] == (2.0, 12.0)


def test_fft_effective_auto_nfft_resolves_for_average_modes(qapp, qtbot):
    w = MainWindow()
    qtbot.addWidget(w)

    base = {
        "window": "hanning",
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "avg_mode": "线性平均",
        "avg_overlap": 75,
    }

    linear = w._resolve_fft_effective_params(base, 5002, 96.0)
    assert linear["nfft"] == 256
    assert linear["nfft_effective"] == 256
    assert linear["nfft_mode"] == "auto"

    peak_hold = w._resolve_fft_effective_params(
        dict(base, avg_mode="峰值保持"), 5002, 96.0
    )
    assert peak_hold["nfft"] == 256
    assert peak_hold["nfft_effective"] == 256

    high_fs = w._resolve_fft_effective_params(base, 60000, 1000.0)
    assert high_fs["nfft"] == 4096
    assert high_fs["nfft_effective"] == 4096
    assert high_fs["nfft_status"] == "normal"

    m3 = w._resolve_fft_effective_params(
        dict(base, avg_overlap=50), 10000, 1000.0
    )
    assert m3["nfft"] == 4096
    assert m3["nfft_effective"] == 4096
    assert m3["nfft_status"] == "warning"
    assert m3["nfft_decision"].requested_nfft == 4096
    assert "limited_statistics" in m3["nfft_decision"].reasons
    assert m3["nfft_decision"].degraded is False

    m8 = w._resolve_fft_effective_params(
        dict(base, avg_overlap=50), 3000, 1000.0
    )
    assert m8["nfft"] == 2048
    assert m8["nfft_effective"] == 2048
    assert m8["nfft_decision"].requested_nfft == 4096
    assert m8["nfft_status"] == "warning"

    single_frame = w._resolve_fft_effective_params(
        dict(base, avg_mode="单帧"), 3552, 1000.0
    )
    assert single_frame["nfft"] is None
    assert single_frame["nfft_effective"] is None
    assert single_frame["nfft_mode"] == "auto"
    assert single_frame["nfft_facts_signature"][4] == 3552
    assert single_frame["nfft_facts_signature"][5] == 3552


def test_fft_compute_arrays_uses_effective_nfft_for_auto_average(
    qapp, qtbot, monkeypatch
):
    import numpy as np

    from mf4_analyzer.ui import main_window as main_window_mod

    w = MainWindow()
    qtbot.addWidget(w)
    sig = np.ones(5002, dtype=float)
    seen = {}

    def fake_averaged(_sig, _fs, _win, nfft, _overlap):
        seen["averaged"] = nfft
        freq = np.arange(4, dtype=float)
        amp = np.ones(4, dtype=float)
        return freq, amp, amp ** 2

    def fake_peak_hold(_sig, _fs, win, nfft, overlap):
        seen["peak"] = nfft
        return np.arange(4, dtype=float), np.ones(4, dtype=float)

    monkeypatch.setattr(
        main_window_mod.FFTAnalyzer,
        "compute_averaged_fft",
        staticmethod(fake_averaged),
    )
    monkeypatch.setattr(
        main_window_mod.FFTAnalyzer,
        "compute_peak_hold_fft",
        staticmethod(fake_peak_hold),
    )

    params = {
        "window": "hanning",
        "nfft": None,
        "nfft_effective": 256,
        "avg_mode": "线性平均",
        "avg_overlap": 75,
    }
    w._fft_compute_arrays(sig, 96.0, params)
    w._fft_compute_arrays(sig, 96.0, dict(params, avg_mode="峰值保持"))

    assert seen == {"averaged": 256, "peak": 256}


def test_fft_compute_arrays_blocked_auto_raises_user_data_error(qapp, qtbot):
    import numpy as np
    import pytest

    from mf4_analyzer.signal import AutoNfftBlockedError

    w = MainWindow()
    qtbot.addWidget(w)
    sig = np.ones(32, dtype=float)
    params = {
        "window": "hanning",
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "avg_mode": "线性平均",
        "avg_overlap": 50,
    }
    resolved = w._resolve_fft_effective_params(params, 32, 1000.0)
    assert resolved["nfft"] is None
    assert resolved["nfft_effective"] is None
    assert resolved["nfft_status"] == "blocked"
    with pytest.raises(AutoNfftBlockedError):
        w._fft_compute_arrays(sig, 1000.0, params)


def test_fft_compute_arrays_m3_facts_keep_4096_and_are_not_shortened(qapp, qtbot):
    import numpy as np

    w = MainWindow()
    qtbot.addWidget(w)
    fs = 1000.0
    sig = np.sin(2.0 * np.pi * 40.0 * np.arange(10000, dtype=float) / fs)
    params = {
        "window": "hanning",
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "avg_mode": "线性平均",
        "avg_overlap": 50,
        "weighting": "None",
    }
    result = w._fft_compute_arrays(sig, fs, params)
    facts = result.effective
    assert facts.nfft_effective == 4096
    assert facts.nfft_requested == 4096
    assert facts.shortened is False
    assert facts.nfft_status == "warning"
    assert "limited_statistics" in facts.nfft_reason_codes
    assert facts.frames == 3


def test_fft_cache_key_separates_same_effective_nfft_different_intent(qapp, qtbot):
    from mf4_analyzer.ui.main_window._fft_mixin import FFTMixin

    base = {
        "window": "hanning",
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "avg_mode": "线性平均",
        "avg_overlap": 50,
        "weighting": "None",
    }
    short = FFTMixin._resolve_fft_effective_params(dict(base), 3000, 1000.0)
    long = FFTMixin._resolve_fft_effective_params(
        dict(base, t_win_s=8.0), 3000, 1000.0
    )
    assert short["nfft_effective"] == long["nfft_effective"] == 2048
    assert short["nfft_decision"].requested_nfft == 4096
    assert long["nfft_decision"].requested_nfft == 8192
    k_short = FFTMixin._fft_compute_cache_params(short)
    k_long = FFTMixin._fft_compute_cache_params(long)
    assert k_short != k_long
    assert k_short["nfft"] == k_long["nfft"] == 2048

    auto_4096 = FFTMixin._resolve_fft_effective_params(
        dict(base), 60000, 1000.0
    )
    fixed_4096 = FFTMixin._resolve_fft_effective_params(
        dict(base, nfft=4096, nfft_mode="fixed"), 60000, 1000.0
    )
    assert auto_4096["nfft_effective"] == fixed_4096["nfft_effective"] == 4096
    assert FFTMixin._fft_compute_cache_params(auto_4096) != \
        FFTMixin._fft_compute_cache_params(fixed_4096)


def test_plot_fft_entries_auto_xlim_uses_full_result_and_manual_stays_fixed(
    qapp, qtbot, monkeypatch
):
    import numpy as np

    class _Canvas:
        def __init__(self):
            self.plot_kwargs = None

        def plot_spectra(self, entries, **kwargs):
            self.plot_kwargs = kwargs

        def set_tick_density(self, _xt, _yt):
            pass

    w = MainWindow()
    qtbot.addWidget(w)
    freq = np.linspace(0.0, 50.0, 501)
    amp = np.zeros_like(freq)
    amp[np.argmin(np.abs(freq - 1.0))] = 10.0
    amp[np.argmin(np.abs(freq - 1.6))] = 4.0
    entry = {
        "label": "narrow",
        "color": "#2563eb",
        "freq": freq,
        "amp": amp,
        "time": [],
        "signal": [],
    }

    auto_canvas = _Canvas()
    w._plot_fft_entries([entry], auto_canvas)

    auto_xmax = auto_canvas.plot_kwargs["xlim"][1]
    assert auto_xmax == freq[-1]

    params = w.inspector.fft_ctx.current_params()
    monkeypatch.setattr(
        w.inspector.fft_ctx,
        "current_params",
        lambda: dict(params, x_auto=False, autoscale=False, x_min=0.0, x_max=80.0),
    )
    manual_canvas = _Canvas()
    w._plot_fft_entries([entry], manual_canvas)

    assert manual_canvas.plot_kwargs["xlim"] == (0.0, 80.0)


def test_fft_auto_xlim_keeps_broadband_spectrum_near_nyquist(qapp, qtbot):
    import numpy as np

    from mf4_analyzer.signal import energy_band_fmax

    w = MainWindow()
    qtbot.addWidget(w)
    freq = np.linspace(0.0, 50.0, 501)
    amp = np.ones_like(freq)

    assert w._fft_auto_xlim(freq, amp) == energy_band_fmax(freq, amp)
    assert w._fft_auto_xlim(freq, amp) == freq[-1]


def test_fft_analysis_cache_key_auto_uses_effective_nfft(qapp, qtbot, monkeypatch):
    import json
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    w = MainWindow()
    qtbot.addWidget(w)
    t_96 = np.arange(5002, dtype=float) / 96.0
    t_1000 = np.arange(60000, dtype=float) / 1000.0
    w.files["f96"] = SimpleNamespace(
        data=pd.DataFrame({"sig": np.sin(2.0 * np.pi * 3.0 * t_96)}),
        time_array=t_96,
        fs=96.0,
    )
    w.files["f1000"] = SimpleNamespace(
        data=pd.DataFrame({"sig": np.sin(2.0 * np.pi * 3.0 * t_1000)}),
        time_array=t_1000,
        fs=1000.0,
    )
    params = {
        "window": "hanning",
        "nfft": None,
        "nfft_mode": "auto",
        "t_win_s": 1.5,
        "avg_mode": "线性平均",
        "avg_overlap": 75,
    }
    monkeypatch.setattr(w.inspector.fft_ctx, "get_params", lambda: params)
    monkeypatch.setattr(w.inspector.fft_ctx, "current_params", lambda: params)
    monkeypatch.setattr(w.inspector.fft_ctx, "compute_params", lambda: params)

    key_96 = w._analysis_cache_key("fft", "f96", "sig", pane_idx=0)
    key_1000 = w._analysis_cache_key("fft", "f1000", "sig", pane_idx=0)

    params_96 = json.loads(key_96[2])
    params_1000 = json.loads(key_1000[2])
    assert params_96["nfft"] == 256
    assert params_1000["nfft"] == 4096
    assert "nfft_facts_signature" in params_96
    assert "nfft_facts_signature" in params_1000
    assert key_96 != key_1000


def test_order_effective_auto_nfft_resolves_from_angle_domain(qapp, qtbot):
    import numpy as np

    from mf4_analyzer.signal import resolve_order_nfft

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.arange(1000, dtype=float) / 100.0
    rpm = np.full_like(t, 1200.0)
    p = {
        "nfft": None,
        "nfft_mode": "auto",
        "samples_per_rev": 256,
        "order_res": 0.05,
    }

    effective = w._resolve_order_effective_params(p, rpm, t)
    n_angle = int(round(256 * np.trapezoid(np.abs(rpm) / 60.0, t)))
    expected = resolve_order_nfft(256, 0.05, n_angle)

    assert effective["nfft"] == expected
    assert effective["nfft_effective"] == expected
    assert effective["nfft_mode"] == "auto"
    assert effective["n_angle_samples"] == n_angle

    reverse = w._resolve_order_effective_params(p, -rpm, t)
    assert reverse["nfft"] == expected

    fixed = w._resolve_order_effective_params(
        dict(p, nfft=2048, nfft_mode="fixed"), rpm, t
    )
    assert fixed["nfft"] == 2048
    assert fixed["nfft_effective"] == 2048
    assert fixed["nfft_mode"] == "fixed"


def test_order_analysis_cache_key_auto_uses_effective_nfft(
    qapp, qtbot, monkeypatch
):
    import json
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.arange(1000, dtype=float) / 100.0
    sig = np.sin(2.0 * np.pi * 12.0 * t)
    rpm = np.full_like(t, 1200.0)
    w.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"sig": sig, "rpm": rpm}),
        time_array=t,
        fs=100.0,
        channel_units={"sig": "g", "rpm": "rpm"},
    )
    params = {
        "nfft": None,
        "nfft_mode": "auto",
        "nfft_preview": 8192,
        "window": "hanning",
        "max_order": 20.0,
        "order_res": 0.05,
        "time_res": 0.05,
    }
    current = dict(params, samples_per_rev=256)
    monkeypatch.setattr(w, "_pane_time_range_for", lambda *_args, **_kw: None)
    monkeypatch.setattr(w.inspector.order_ctx, "rpm_factor", lambda: 1.0)
    monkeypatch.setattr(w.inspector.order_ctx, "get_params", lambda: params)
    monkeypatch.setattr(w.inspector.order_ctx, "current_params", lambda: current)
    monkeypatch.setattr(w.inspector.order_ctx, "compute_params", lambda: current)

    generic_key = w._analysis_cache_key(
        "order", "f1", "sig", rpm_source=("f1", "rpm"), pane_idx=0
    )
    effective = w._resolve_order_effective_params(current, rpm, t)
    key_params = json.loads(generic_key[2])

    assert key_params["nfft"] == effective["nfft_effective"]
    assert key_params["nfft_mode"] == "auto"
    assert key_params["rpm_source"] == ["f1", "rpm"]


def test_order_dispatch_uses_effective_auto_nfft(qtbot, monkeypatch):
    import numpy as np
    import pandas as pd
    from types import SimpleNamespace

    from mf4_analyzer.signal import order_cot

    win = MainWindow()
    qtbot.addWidget(win)

    t = np.arange(1000, dtype=float) / 100.0
    sig = np.sin(2.0 * np.pi * 12.0 * t)
    rpm = np.full_like(t, 1200.0)
    win.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"sig": sig, "rpm": rpm}),
        time_array=t,
        fs=100.0,
        channel_units={"sig": "g", "rpm": "rpm"},
    )

    params = {
        "nfft": None,
        "nfft_mode": "auto",
        "nfft_preview": 8192,
        "window": "hanning",
        "max_order": 20.0,
        "order_res": 0.05,
        "time_res": 0.05,
    }
    current = dict(params, samples_per_rev=256, amplitude_mode="Amplitude dB")
    monkeypatch.setattr(win, "_pane_time_range_for", lambda *_args, **_kw: None)
    monkeypatch.setattr(win.inspector.order_ctx, "rpm_factor", lambda: 1.0)
    monkeypatch.setattr(win.inspector.order_ctx, "fs", lambda: 100.0)
    monkeypatch.setattr(win.inspector.order_ctx, "current_params", lambda: current)
    monkeypatch.setattr(win.inspector.order_ctx, "get_params", lambda: params)
    set_view_params(win, "order", dict(current, fs=100.0))

    real_cot_params = order_cot.COTParams
    seen = {}

    def recording_cot_params(**kwargs):
        seen["nfft"] = kwargs["nfft"]
        return real_cot_params(**kwargs)

    monkeypatch.setattr(order_cot, "COTParams", recording_cot_params)

    job, ctx = win._build_order_job(0, "f1", "sig", ("f1", "rpm"))
    expected = win._resolve_order_effective_params(current, rpm, t)["nfft_effective"]
    assert seen["nfft"] == expected
    assert callable(job)
    assert ctx["source"] == ("f1", "sig")


def test_main_window_moves_time_hints_to_status_line(qapp, qtbot):
    w = MainWindow()
    qtbot.addWidget(w)

    hint_bar = w.chart_stack._time_hint_bar
    dock_layout = w.chart_stack._time_bottom_dock.layout()
    rail = w.chart_stack.findChild(type(w.chart_stack._time_bottom_dock), "timeViewRail")

    assert getattr(w, "_status_hint_bar") is hint_bar
    assert hint_bar.parentWidget() is w.statusBar
    assert dock_layout.indexOf(hint_bar) == -1
    assert rail is not None
    assert dock_layout.indexOf(rail) >= 0
    assert w.view_tabbar.parentWidget() is rail
    assert dock_layout.count() == 1


def test_main_window_keeps_single_active_hint_bar_in_status_line(qapp, qtbot):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QFrame, QToolButton

    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qapp.processEvents()

    cards = {
        "time": w.chart_stack._time_card,
        "fft": w.chart_stack._fft_card,
        "fft_time": w.chart_stack._fft_time_card,
        "order": w.chart_stack._order_card,
    }
    for mode, card in cards.items():
        w.chart_stack.set_mode(mode)
        qapp.processEvents()

        active_bar = card._hint_bar
        assert getattr(w, "_status_hint_bar") is active_bar
        assert active_bar.parentWidget() is w.statusBar
        assert card.layout().indexOf(active_bar) == -1

        status_bars = [
            child
            for child in w.statusBar.findChildren(
                QFrame, "chartHintBar", Qt.FindDirectChildrenOnly
            )
            if not child.isHidden()
        ]
        assert status_bars == [active_bar]

        help_buttons = active_bar.findChildren(
            QToolButton, "chartHintQuickrefButton", Qt.FindDirectChildrenOnly
        )
        assert len(help_buttons) == 1
        assert active_bar.layout().indexOf(help_buttons[0]) == 0
        assert active_bar.layout().indexOf(card._hint_context) > 0

    active_bar = getattr(w, "_status_hint_bar")
    button = active_bar.findChild(
        QToolButton, "chartHintQuickrefButton", Qt.FindDirectChildrenOnly
    )
    qtbot.mouseClick(button, Qt.LeftButton)
    qapp.processEvents()
    assert w._quickref_panel is not None
    assert w._quickref_panel.isVisible()


def test_status_hint_quickref_button_stays_inside_bar_under_qss(qapp, qtbot):
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QLabel, QPushButton, QToolButton, QWidget

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        w = MainWindow()
        qtbot.addWidget(w)
        w.resize(1920, 1080)
        w.show()
        qtbot.waitExposed(w)
        qapp.processEvents()

        bar = w._status_hint_bar
        assert w.statusBar.height() == 32
        assert bar.height() == 26
        button = bar.findChild(QToolButton, "chartHintQuickrefButton")
        assert button is not None

        bar_rect = bar.rect()
        for child in (
            button,
            bar.findChild(QWidget, "chartHintContext"),
            bar.findChild(QWidget, "chartHintDiscovery"),
        ):
            assert child is not None
            child_rect = child.geometry()
            assert child_rect.top() >= bar_rect.top(), (
                f"{child.objectName()} {child_rect.getRect()} clips the top of "
                f"hint bar {bar_rect.getRect()}"
            )
            assert child_rect.bottom() <= bar_rect.bottom(), (
                f"{child.objectName()} {child_rect.getRect()} must fit inside "
                f"hint bar {bar_rect.getRect()} so it is not clipped"
            )

        status_rect = w.statusBar.rect()
        for name in ("surfaceHelpButton", "surfaceVersionButton"):
            chrome = w.statusBar.findChild(QToolButton, name)
            assert chrome is not None
            chrome_rect = chrome.geometry()
            assert chrome_rect.top() >= status_rect.top()
            assert chrome_rect.bottom() <= status_rect.bottom(), (
                f"{name} {chrome_rect.getRect()} must fit inside "
                f"status bar {status_rect.getRect()}"
            )

        # A 28px opaque hint used to paint over the 32px pill's 1px bottom
        # hairline, so the gray frame vanished under the ``?`` / hint copy.
        status_img = w.statusBar.grab().toImage()
        y_bottom = status_img.height() - 1
        border = QColor("#dbe2eb")
        sampled = []
        for x in (40, status_img.width() // 2, status_img.width() - 80):
            color = QColor(status_img.pixel(x, y_bottom))
            sampled.append((x, color.red(), color.green(), color.blue()))
            assert abs(color.red() - border.red()) <= 12, sampled
            assert abs(color.green() - border.green()) <= 12, sampled
            assert abs(color.blue() - border.blue()) <= 12, sampled

        glyph = button.grab().toImage()
        ink = [
            (x, y)
            for y in range(glyph.height())
            for x in range(glyph.width())
            if QColor(glyph.pixel(x, y)).blue() > 100
            and QColor(glyph.pixel(x, y)).red() < 100
        ]
        assert ink, "quickref '?' glyph must be visible"
        cx = sum(p[0] for p in ink) / len(ink)
        cy = sum(p[1] for p in ink) / len(ink)
        assert abs(cx - (glyph.width() - 1) / 2) <= 2.0, (cx, cy, glyph.width(), glyph.height())
        assert abs(cy - (glyph.height() - 1) / 2) <= 2.0, (cx, cy, glyph.width(), glyph.height())

        help_link = w.inspector.findChild(QPushButton, "inspectorHelpLink")
        mark = help_link.findChild(QLabel, "inspectorHelpMark")
        text = help_link.findChild(QLabel, "inspectorHelpText")
        assert mark is not None and text is not None
        assert abs(mark.geometry().center().y() - text.geometry().center().y()) <= 3
        assert text.text() == "使用说明"
        assert text.geometry().right() <= help_link.rect().right(), (
            f"「使用说明」 clipped by help button "
            f"(text.right={text.geometry().right()} "
            f"button.right={help_link.rect().right()})"
        )
        link_in_inspector = help_link.mapTo(
            w.inspector, help_link.rect().topLeft()
        )
        from PyQt5.QtCore import QRect
        from PyQt5.QtGui import QFontMetrics

        mapped = QRect(link_in_inspector, help_link.size())
        # 7px Inspector radius plus a 1px stroke; the trailing CJK must stay
        # inside the card, not in the rounded corner / window edge.
        inner = w.inspector.rect().adjusted(0, 0, -7, -1)
        assert inner.contains(mapped), (
            f"help link {mapped.getRect()} escapes inspector inner "
            f"{inner.getRect()} (inspector={w.inspector.rect().getRect()})"
        )
        metrics = QFontMetrics(text.font())
        assert text.width() >= metrics.horizontalAdvance("使用说明") - 1

        w.statusBar.showMessage("1%")
        qapp.processEvents()
        assert w.statusBar.currentMessage() == "1%"
        remnant_img = w.statusBar.grab().toImage()
        hint_left = max(2, bar.x())
        y_mid = remnant_img.height() // 2
        leftover = []
        for x in range(2, hint_left):
            color = QColor(remnant_img.pixel(x, y_mid))
            if color.red() < 200 or color.green() < 200 or color.blue() < 200:
                leftover.append((x, color.red(), color.green(), color.blue()))
        assert leftover == [], (
            f"status-bar showMessage remnant left of QuickRef: {leftover}"
        )
    finally:
        qapp.setStyleSheet(old_sheet)


def test_fft_quality_indicator_repositions_after_first_mode_layout(qapp, qtbot):
    """First FFT entry moves its hint bar to the status line, changing the
    child canvas height after the card has already shown.

    The quality indicator is card chrome positioned from the current canvas
    geometry, so it must follow that late child-layout pass.
    """
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1450, 850)
    w.show()
    qtbot.waitExposed(w)
    qapp.processEvents()

    w._on_mode_changed("fft")
    qapp.processEvents()
    qapp.processEvents()

    card = w.chart_stack._fft_card
    canvas_rect = card.canvas.geometry()
    dot_rect = card._quality_indicator.geometry()

    assert canvas_rect.contains(dot_rect.center())
    assert canvas_rect.right() - dot_rect.right() <= 12
    assert canvas_rect.bottom() - dot_rect.bottom() <= 12


def test_main_window_has_splitter_with_three_panes(qtbot, qapp):
    w = MainWindow()
    qtbot.addWidget(w)
    # The central widget contains a QSplitter with 3 widgets
    from PyQt5.QtWidgets import QSplitter
    splitter = w.findChild(QSplitter)
    assert splitter is not None
    assert splitter.count() == 3


def test_main_window_splitter_default_sizes_align_with_inspector_cap(qapp, qtbot):
    """fix-5 — the inspector's default splitter slot must match the
    Inspector's content max-width (~288) so the user does not see a
    visible empty band the moment the app opens.

    We resize the window before reading splitter sizes because QSplitter
    does not honor setSizes() until it has geometry to distribute.
    """
    from PyQt5.QtWidgets import QSplitter
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    splitter = w.findChild(QSplitter)
    sizes = splitter.sizes()
    assert len(sizes) == 3
    # Inspector pane is the third slot (narrowed 360 → 288 to match the left
    # file column). >= 270 keeps content within cap; > 320 would mean the
    # splitter assigned more space than the content can ever fill.
    assert 270 <= sizes[2] <= 320, (
        f"inspector default splitter size {sizes[2]} should be ~288 to "
        "match Inspector._scroll_body.maximumWidth (R3 紧凑化 fix-5)."
    )
    # Inspector minimumWidth must remain <= the default sized slot.
    assert w.inspector.minimumWidth() <= sizes[2], (
        f"inspector.minimumWidth {w.inspector.minimumWidth()} > splitter "
        f"default sizes[2] {sizes[2]} (mismatch)."
    )


def test_main_window_inspector_slot_fixed_at_288_under_qss(qapp, qtbot):
    """Default app styling keeps the right Inspector slot at 288px.

    This covers the real startup path more closely than the smoke test
    above because it applies ``style.qss``. The bug report screenshots came
    from the styled app, where the Inspector body could shrink inside the
    splitter slot and leave an empty band.
    """
    from pathlib import Path
    from PyQt5.QtWidgets import QSplitter

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        w = MainWindow()
        qtbot.addWidget(w)
        w.resize(2048, 1228)
        w.show()
        qtbot.waitExposed(w)
        qtbot.wait(50)

        splitter = w.findChild(QSplitter)
        sizes = splitter.sizes()
        assert sizes[2] == 288, (
            f"Inspector splitter slot should stay fixed at 288px; got {sizes}"
        )
        assert w.inspector.width() == 288
        assert w.inspector.minimumWidth() == 288
        assert w.inspector.maximumWidth() == 288
        assert 280 <= sizes[0] <= 310, (
            f"navigator should lock near the 288px Inspector rail; got {sizes}"
        )
        assert abs(sizes[0] - sizes[2]) <= 16, (
            f"left/right rails should match under production QSS; sizes={sizes}"
        )
    finally:
        qapp.setStyleSheet(old_sheet)


def test_main_window_collapsing_inspector_expands_chart_then_repin_restores(qtbot):
    from mf4_analyzer.ui.side_panels import Side, PanelState

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    qtbot.wait(50)

    splitter = w.splitter
    before = splitter.sizes()
    assert w.inspector.isVisible()
    assert w._strip_right.isVisible() is False
    assert w._panel_ctrl_right.state == PanelState.PINNED

    # Simulate dragging the inspector handle to the right edge (collapse).
    splitter.setSizes([before[0], before[1] + before[2], 0])
    w._panel_ctrl_right.on_splitter_moved()
    qtbot.wait(20)

    hidden = splitter.sizes()
    assert not w.inspector.isVisible()
    assert w._strip_right.isVisible() is True
    assert w._panel_ctrl_right.state == PanelState.HIDDEN
    assert hidden[2] == 0
    assert hidden[1] > before[1]

    # Click the strip to re-pin: inspector re-docks, chart shrinks back.
    w._strip_right.pin_requested.emit(Side.RIGHT)
    qtbot.wait(20)

    restored = splitter.sizes()
    assert w.inspector.isVisible()
    assert w._strip_right.isVisible() is False
    assert w._panel_ctrl_right.state == PanelState.PINNED
    assert 270 <= restored[2] <= 320
    assert restored[1] < hidden[1]


def test_load_csv_flows_through_navigator(qapp, qtbot, loaded_csv):
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow
    w = MainWindow()
    qtbot.addWidget(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    assert len(w.files) == 1
    assert w.navigator.channel_list.tree.topLevelItemCount() == 1


def test_mode_change_routes_to_chart_stack(qapp, qtbot):
    from mf4_analyzer.ui.main_window import MainWindow
    w = MainWindow()
    qtbot.addWidget(w)
    w.toolbar.btn_mode_fft.click()
    assert w.chart_stack.current_mode() == 'fft'
    assert w.inspector.contextual_widget_name() == 'fft'


def test_signal_change_handlers_update_unit_recommendation(qapp, qtbot):
    from types import SimpleNamespace
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.files['f1'] = SimpleNamespace(
        fs=1000.0,
        channel_units={'torque': 'Nm', 'vib': 'g', 'empty': ''},
    )

    w._on_inspector_signal_changed('fft', ('f1', 'torque'))
    assert w.inspector.fft_ctx.preset_bar._load_btns[1].property(
        'recommended'
    ) == 'true'
    assert w.inspector.order_ctx.preset_bar._load_btns[1].property(
        'recommended'
    ) == 'true'
    assert not w.inspector.fft_ctx.preset_bar._recommend_badges[1].isHidden()

    w._on_inspector_signal_changed('fft', ('f1', 'empty'))
    for ctx in (w.inspector.fft_ctx, w.inspector.order_ctx):
        for n in (1, 2, 3):
            assert ctx.preset_bar._load_btns[n].property('recommended') == 'false'
            assert ctx.preset_bar._recommend_badges[n].isHidden()

    w._on_inspector_signal_changed('order', ('f1', 'vib'))
    assert w.inspector.fft_ctx.preset_bar._load_btns[2].property(
        'recommended'
    ) == 'true'
    assert w.inspector.order_ctx.preset_bar._load_btns[2].property(
        'recommended'
    ) == 'true'

    w._on_inspector_signal_changed('fft', None)
    for ctx in (w.inspector.fft_ctx, w.inspector.order_ctx):
        for n in (1, 2, 3):
            assert ctx.preset_bar._load_btns[n].property('recommended') == 'false'

    w._on_fft_time_signal_changed(('f1', 'empty'))
    for n in (1, 2, 3):
        assert w.inspector.fft_time_ctx.preset_bar._load_btns[n].property(
            'recommended'
        ) == 'false'
        assert w.inspector.fft_time_ctx.preset_bar._recommend_badges[n].isHidden()

    w._on_fft_time_signal_changed(None)
    for n in (1, 2, 3):
        assert w.inspector.fft_time_ctx.preset_bar._load_btns[n].property(
            'recommended'
        ) == 'false'


def _combo_texts(combo):
    return [combo.itemText(i) for i in range(combo.count())]


def test_custom_xaxis_time_range_filters_by_file_time_axis(qapp, qtbot, tmp_path):
    """The persistent range controls are always a time-domain filter.

    When X is a custom channel, the displayed x values come from that
    channel, but the selected range must still slice by FileData.time_array.
    """
    import numpy as np
    import pandas as pd
    from PyQt5.QtCore import Qt
    from unittest.mock import patch

    p = tmp_path / "custom_x_range.csv"
    pd.DataFrame({
        "time": np.arange(10, dtype=float),
        "angle": np.arange(100, 110, dtype=float),
        "force": np.arange(10, 20, dtype=float),
    }).to_csv(p, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([str(p)], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    fi = w.channel_list._file_items[fid]
    force_idx = next(
        i for i in range(fi.childCount())
        if fi.child(i).data(0, Qt.UserRole) == ('channel', fid, 'force')
    )
    w.channel_list._updating = True
    fi.child(force_idx).setCheckState(0, Qt.Checked)
    w.channel_list._updating = False
    w.channel_list.channels_changed.emit()
    qapp.processEvents()

    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')
    combo = w.inspector.top._combo_xaxis_ch
    angle_idx = next(
        i for i in range(combo.count())
        if combo.itemData(i) == ('per_source_name', None, 'angle')
    )
    combo.setCurrentIndex(angle_idx)
    w.inspector.top.set_range_from_span(2.0, 4.0)
    w._apply_xaxis()

    assert w.canvas_time.channel_data
    xdata, ydata, _color, _unit = next(iter(w.canvas_time.channel_data.values()))
    np.testing.assert_allclose(xdata, [102.0, 103.0, 104.0])
    np.testing.assert_allclose(ydata, [12.0, 13.0, 14.0])


def test_custom_xaxis_source_change_autoscales_new_x_extent(qapp, qtbot, tmp_path):
    """Changing the X source is semantic, so it must not restore time zoom.

    The old time extent ``0..9`` deliberately overlaps the new X source's
    positive half.  That overlap used to make the generic preservation path
    keep ``0..9``, clipping the negative half and leaving empty space.
    """
    import numpy as np
    import pandas as pd
    import pytest
    from PyQt5.QtCore import Qt
    from unittest.mock import patch

    p = tmp_path / "custom_x_autoscale.csv"
    pd.DataFrame({
        "time": np.arange(10, dtype=float),
        "angle": np.linspace(-5.0, 5.0, 10),
        "force": np.arange(10, 20, dtype=float),
    }).to_csv(p, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([str(p)], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    file_item = w.channel_list._file_items[fid]
    force_item = next(
        file_item.child(i) for i in range(file_item.childCount())
        if file_item.child(i).data(0, Qt.UserRole) == ('channel', fid, 'force')
    )
    w.channel_list._updating = True
    force_item.setCheckState(0, Qt.Checked)
    w.channel_list._updating = False
    w.channel_list.channels_changed.emit()
    qapp.processEvents()

    assert w.canvas_time.get_visible_xlim() == pytest.approx((0.0, 9.0))
    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')
    combo = w.inspector.top._combo_xaxis_ch
    combo.setCurrentIndex(next(
        i for i in range(combo.count())
        if combo.itemData(i) == ('per_source_name', None, 'angle')
    ))

    w._apply_xaxis()
    qapp.processEvents()

    assert w.canvas_time.get_visible_xlim() == pytest.approx((-5.0, 5.0))

    # The source is now unchanged. Applying a display-only label edit must
    # retain the user's deliberate custom-X zoom rather than re-autoscaling.
    w.canvas_time.restore_visible_xlim((-2.0, 2.0))
    qapp.processEvents()
    w.inspector.top.edit_xlabel.setText('Angle display')
    w._apply_xaxis()
    qapp.processEvents()

    assert w.canvas_time.get_visible_xlim() == pytest.approx((-2.0, 2.0))


def test_custom_xaxis_axis_title_includes_source_unit(qapp, qtbot, tmp_path):
    """A channel-backed X axis must carry that channel's unit in its title."""
    import numpy as np
    import pandas as pd
    from PyQt5.QtCore import Qt
    from unittest.mock import patch

    p = tmp_path / "custom_x_unit.csv"
    pd.DataFrame({
        "time": np.arange(10, dtype=float),
        "angle": np.linspace(-5.0, 5.0, 10),
        "force": np.arange(10, 20, dtype=float),
    }).to_csv(p, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([str(p)], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    # CSV has no native unit column; mirror the metadata that an MF4/WWT load
    # already supplies for the selected channel.
    w.files[fid].channel_units["angle"] = "deg"
    file_item = w.channel_list._file_items[fid]
    force_item = next(
        file_item.child(i) for i in range(file_item.childCount())
        if file_item.child(i).data(0, Qt.UserRole) == ('channel', fid, 'force')
    )
    w.channel_list._updating = True
    force_item.setCheckState(0, Qt.Checked)
    w.channel_list._updating = False
    w.channel_list.channels_changed.emit()
    qapp.processEvents()

    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')
    combo = w.inspector.top._combo_xaxis_ch
    combo.setCurrentIndex(next(
        i for i in range(combo.count())
        if combo.itemData(i) == ('per_source_name', None, 'angle')
    ))
    w._apply_xaxis()
    qapp.processEvents()

    axis_titles = [
        handle.x_axis_item().labelText
        for handle in w.canvas_time.axes_list
        if handle.x_axis_item() is not None
    ]
    assert "angle (deg)" in axis_titles

    # A user-entered label that already names the unit remains literal; do not
    # add a duplicate suffix on the next apply/replot.
    w.inspector.top.edit_xlabel.setText("Rotor angle (deg)")
    w._apply_xaxis()
    qapp.processEvents()
    axis_titles = [
        handle.x_axis_item().labelText
        for handle in w.canvas_time.axes_list
        if handle.x_axis_item() is not None
    ]
    assert "Rotor angle (deg)" in axis_titles


def test_custom_xaxis_uses_each_sources_unequal_length_x(qapp, qtbot, tmp_path):
    """Different source lengths are valid when each source owns its X/Y pair."""
    import pandas as pd
    import numpy as np
    import pytest
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    p1 = tmp_path / "long.csv"
    p2 = tmp_path / "short.csv"
    pd.DataFrame({
        "time": np.arange(5, dtype=float),
        "angle": np.array([-20.0, -10.0, 0.0, 10.0, 20.0]),
        "force": np.arange(100.0, 105.0),
    }).to_csv(p1, index=False)
    pd.DataFrame({
        "time": np.arange(3, dtype=float),
        "angle": np.array([-30.0, 0.0, 30.0]),
        "force": np.arange(200.0, 203.0),
    }).to_csv(p2, index=False)

    w = MainWindow(); qtbot.addWidget(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([str(p1), str(p2)], "")):
        w.load_files()
        wait_for_imports(w)
    fids = list(w.files)
    w.navigator.set_checked_channels([(fid, "force") for fid in fids])
    qapp.processEvents()

    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')
    combo = w.inspector.top._combo_xaxis_ch
    idx = next(
        i for i in range(combo.count())
        if combo.itemData(i) == ('per_source_name', None, 'angle')
    )
    combo.setCurrentIndex(idx)
    qapp.processEvents()

    with patch.object(MainWindow, 'toast') as toast:
        w._apply_xaxis()
    assert not any(
        (call.args[1] if len(call.args) > 1 else call.kwargs.get('level'))
        == 'warning'
        for call in toast.call_args_list
    )

    result = w._build_time_plot_data()
    assert result.attempted_channel_keys == {
        (fids[0], "force"), (fids[1], "force"),
    }
    assert result.successful_channel_keys == result.attempted_channel_keys
    assert result.issues == []
    assert len(result.rows) == 2
    x_by_fid = {row[6]: row[2] for row in result.rows}
    np.testing.assert_allclose(x_by_fid[fids[0]], [-20, -10, 0, 10, 20])
    np.testing.assert_allclose(x_by_fid[fids[1]], [-30, 0, 30])

    w.chart_stack.set_plot_mode('subplot')
    w.plot_time()
    qapp.processEvents()
    assert w.canvas_time._overlay_mode is False
    assert len(w.canvas_time.axes_list) == 2
    subplot_x_by_fid = {
        fid: values[0]
        for name, values in w.canvas_time.channel_data.items()
        for fid in fids
        if name == w.files[fid].get_prefixed_channel('force')
    }
    np.testing.assert_allclose(subplot_x_by_fid[fids[0]], [-20, -10, 0, 10, 20])
    np.testing.assert_allclose(subplot_x_by_fid[fids[1]], [-30, 0, 30])

    w.chart_stack.set_plot_mode('overlay')
    w.plot_time()
    qapp.processEvents()
    canvas_x_by_fid = {
        fid: values[0]
        for name, values in w.canvas_time.channel_data.items()
        for fid in fids
        if name == w.files[fid].get_prefixed_channel('force')
    }
    np.testing.assert_allclose(canvas_x_by_fid[fids[0]], [-20, -10, 0, 10, 20])
    np.testing.assert_allclose(canvas_x_by_fid[fids[1]], [-30, 0, 30])
    assert w.canvas_time.get_visible_xlim() == pytest.approx((-30.0, 30.0))

    angle_text = combo.itemText(idx)
    assert "2/2" in angle_text


def test_custom_xaxis_filters_each_source_by_its_acquisition_time(
    qapp, qtbot, tmp_path
):
    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    paths = []
    for name, offset in (("a", 100.0), ("b", 200.0)):
        path = tmp_path / f"{name}.csv"
        pd.DataFrame({
            "time": np.arange(6, dtype=float),
            "angle": offset + np.arange(6, dtype=float),
            "force": (offset * 10) + np.arange(6, dtype=float),
        }).to_csv(path, index=False)
        paths.append(path)

    w = MainWindow(); qtbot.addWidget(w)
    for path in paths:
        w._load_one(str(path))
        wait_for_imports(w)
    fids = list(w.files)
    w.navigator.set_checked_channels([(fid, "force") for fid in fids])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="per_source_name", channel="angle",
        label="Angle",
    )

    result = w._build_time_plot_data(
        range_enabled=True, range_lo=2.0, range_hi=4.0,
    )

    assert result.successful_channel_keys == {
        (fids[0], "force"), (fids[1], "force"),
    }
    x_by_fid = {row[6]: row[2] for row in result.rows}
    np.testing.assert_allclose(x_by_fid[fids[0]], [102, 103, 104])
    np.testing.assert_allclose(x_by_fid[fids[1]], [202, 203, 204])


def test_custom_xaxis_finite_mask_is_applied_after_time_filter_and_filtering(
    qapp, qtbot, tmp_path
):
    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    path = tmp_path / "finite-x.csv"
    pd.DataFrame({
        "time": np.arange(6, dtype=float),
        "angle": [0.0, np.nan, 2.0, np.inf, 4.0, 5.0],
        "force": np.arange(10.0, 16.0),
    }).to_csv(path, index=False)
    w = MainWindow(); qtbot.addWidget(w); w._load_one(str(path)); wait_for_imports(w)
    fid = next(iter(w.files))
    # CSV import interpolates NaNs by design; inject raw display-X edge values
    # after load so this regression exercises the TimeDomain finite-X mask.
    w.files[fid].data["angle"] = [0.0, np.nan, 2.0, np.inf, 4.0, 5.0]
    w.navigator.set_checked_channels([(fid, "force")])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="per_source_name", channel="angle",
    )

    result = w._build_time_plot_data(
        range_enabled=True, range_lo=1.0, range_hi=4.0,
    )

    assert result.issues == []
    row = result.rows[0]
    np.testing.assert_allclose(row[2], [2.0, 4.0])
    np.testing.assert_allclose(row[3], [12.0, 14.0])


def test_custom_xaxis_uses_largest_normalized_unit_cohort(qapp, qtbot, tmp_path):
    import numpy as np
    import pandas as pd
    from PyQt5.QtWidgets import QToolButton

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    paths = []
    for index in range(3):
        path = tmp_path / f"unit-{index}.csv"
        pd.DataFrame({
            "time": np.arange(4, dtype=float),
            "angle": np.arange(4, dtype=float) + index,
            "force": np.arange(4, dtype=float),
        }).to_csv(path, index=False)
        paths.append(path)
    w = MainWindow(); qtbot.addWidget(w)
    for path in paths:
        w._load_one(str(path))
        wait_for_imports(w)
    fids = list(w.files)
    for fid, unit in zip(fids, ("m/s²", "m/s^2", "g")):
        w.files[fid].channel_units["angle"] = unit
    w.navigator.set_checked_channels([(fid, "force") for fid in fids])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="per_source_name", channel="angle",
    )

    result = w._build_time_plot_data()

    assert result.successful_channel_keys == {
        (fids[0], "force"), (fids[1], "force"),
    }
    assert [issue.code for issue in result.issues] == ["x_unit_incompatible"]
    assert result.issues[0].source_fid == fids[2]
    assert result.x_unit == "m/s²"
    assert [slot.kind for slot in result.slots] == [
        "success", "success", "placeholder",
    ]
    assert result.slots[2].issue.code == "x_unit_incompatible"

    w.chart_stack.set_plot_mode("overlay")
    w.plot_time()
    qapp.processEvents()
    delta_results = []
    original_delta = w.canvas_time.try_apply_selection_delta

    def record_delta(*args, **kwargs):
        value = original_delta(*args, **kwargs)
        delta_results.append(value)
        return value

    w.canvas_time.try_apply_selection_delta = record_delta
    w.plot_time()
    qapp.processEvents()

    assert any(item.get("applied") for item in delta_results)
    assert w.statusBar.currentMessage().startswith("绘制: 2/3 通道")
    pill = w.chart_stack._time_card.findChild(
        QToolButton, "timePlotDiagnosticsButton"
    )
    assert pill.text() == "⚠ 已绘制 2/3 · 1 条未绘制"


def test_custom_xaxis_slots_keep_workspace_order_and_overlay_skips_placeholders(
    qapp, qtbot, tmp_path
):
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    with_x = tmp_path / "with-x.csv"
    missing_x = tmp_path / "missing-x.csv"
    pd.DataFrame({
        "time": [0.0, 1.0, 2.0],
        "angle": [10.0, 20.0, 30.0],
        "force": [1.0, 2.0, 3.0],
    }).to_csv(with_x, index=False)
    pd.DataFrame({
        "time": [0.0, 1.0, 2.0],
        "force": [4.0, 5.0, 6.0],
    }).to_csv(missing_x, index=False)

    w = MainWindow(); qtbot.addWidget(w)
    w._load_one(str(with_x))
    wait_for_imports(w)
    w._load_one(str(missing_x))
    wait_for_imports(w)
    fids = list(w.files)
    ok_fid, miss_fid = fids
    w.navigator.set_checked_channels([(ok_fid, "force"), (miss_fid, "force")])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="per_source_name", channel="angle",
    )

    result = w._build_time_plot_data()
    assert [slot.kind for slot in result.slots] == ["success", "placeholder"]
    assert [slot.key for slot in result.slots] == [
        (ok_fid, "force"), (miss_fid, "force"),
    ]
    assert result.slots[1].issue.code == "missing_x_channel"
    subplot_rows = result.render_rows("subplot")
    overlay_rows = result.render_rows("overlay")
    assert len(subplot_rows) == 2
    assert subplot_rows[1][7]["placeholder"] is True
    assert len(overlay_rows) == 1
    assert overlay_rows[0][6] == ok_fid

    assert w.navigator_order.move_file_block([ok_fid], miss_fid, "after")
    w.navigator.project_file_order(w.navigator_order.file_fids())
    reordered = w._build_time_plot_data()
    assert [slot.key for slot in reordered.slots] == [
        (miss_fid, "force"), (ok_fid, "force"),
    ]
    assert [slot.kind for slot in reordered.slots] == ["placeholder", "success"]

    w.navigator.set_checked_channels([(miss_fid, "force")])
    unchecked = w._build_time_plot_data()
    assert [slot.key for slot in unchecked.slots] == [(miss_fid, "force")]
    assert unchecked.slots[0].kind == "placeholder"
    assert not unchecked.render_rows("overlay")
    assert w._custom_xaxis_spec.channel == "angle"


def test_custom_xaxis_unit_cohort_uses_only_range_finite_sources(
    qapp, qtbot, tmp_path
):
    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    paths = []
    for index in range(3):
        path = tmp_path / f"range-unit-{index}.csv"
        pd.DataFrame({
            "time": np.arange(4, dtype=float),
            "angle": np.arange(4, dtype=float) + index,
            "force": np.arange(10.0, 14.0) + index,
        }).to_csv(path, index=False)
        paths.append(path)
    w = MainWindow(); qtbot.addWidget(w)
    for path in paths:
        w._load_one(str(path))
        wait_for_imports(w)
    fids = list(w.files)
    for fid, unit in zip(fids, ("rpm", "rpm", "deg")):
        w.files[fid].channel_units["angle"] = unit
    # The two rpm sources are finite outside the chosen acquisition-time
    # window, but have no finite display X inside it. The deg source is the
    # only actually drawable unit cohort.
    for fid in fids[:2]:
        w.files[fid].data["angle"] = [0.0, np.nan, np.inf, 3.0]
    w.navigator.set_checked_channels([(fid, "force") for fid in fids])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="per_source_name", channel="angle",
    )

    result = w._build_time_plot_data(
        range_enabled=True, range_lo=1.0, range_hi=2.0,
    )

    assert result.successful_channel_keys == {(fids[2], "force")}
    assert [issue.code for issue in result.issues] == [
        "non_finite_x", "non_finite_x",
    ]
    assert result.x_unit == "deg"
    assert len(result.rows) == 1


def test_custom_xaxis_empty_unit_cohort_does_not_fall_back_to_first_provider(
    qapp, qtbot, tmp_path
):
    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    paths = []
    for index in range(3):
        path = tmp_path / f"empty-unit-{index}.csv"
        pd.DataFrame({
            "time": np.arange(4, dtype=float),
            "angle": np.arange(4, dtype=float) + index,
            "force": np.arange(20.0, 24.0) + index,
        }).to_csv(path, index=False)
        paths.append(path)
    w = MainWindow(); qtbot.addWidget(w)
    for path in paths:
        w._load_one(str(path))
        wait_for_imports(w)
    fids = list(w.files)
    for fid, unit in zip(fids, ("rpm", "", "")):
        w.files[fid].channel_units["angle"] = unit
    w.navigator.set_checked_channels([(fid, "force") for fid in fids])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="per_source_name", channel="angle",
    )

    result = w._build_time_plot_data()
    assert result.x_unit == ""
    assert result.successful_channel_keys == {
        (fids[1], "force"), (fids[2], "force"),
    }

    w.plot_time()
    qapp.processEvents()
    axis_titles = [
        handle.x_axis_item().labelText
        for handle in w.canvas_time.axes_list
        if handle.x_axis_item() is not None
    ]
    assert "angle" in axis_titles
    assert all("rpm" not in title for title in axis_titles)


def test_exact_source_custom_x_never_substitutes_same_name_provider(
    qapp, qtbot, tmp_path
):
    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    long_path = tmp_path / "legacy-source.csv"
    short_path = tmp_path / "other-source.csv"
    pd.DataFrame({
        "time": np.arange(5, dtype=float),
        "angle": np.arange(10.0, 15.0),
        "force": np.arange(20.0, 25.0),
    }).to_csv(long_path, index=False)
    pd.DataFrame({
        "time": np.arange(3, dtype=float),
        "angle": np.arange(100.0, 103.0),
        "force": np.arange(200.0, 203.0),
    }).to_csv(short_path, index=False)
    w = MainWindow(); qtbot.addWidget(w)
    w._load_one(str(long_path)); wait_for_imports(w); w._load_one(str(short_path)); wait_for_imports(w)
    source_fid, other_fid = list(w.files)
    w.navigator.set_checked_channels([
        (source_fid, "force"), (other_fid, "force"),
    ])
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel", resolver="exact_source", channel="angle",
        source_fid=source_fid,
    )

    result = w._build_time_plot_data()

    assert result.successful_channel_keys == {(source_fid, "force")}
    assert [issue.code for issue in result.issues] == ["unaligned"]
    assert result.issues[0].source_fid == other_fid


def test_xaxis_candidates_do_not_inject_unlocatable_legacy_exact_source(
    qapp, qtbot, loaded_csv
):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    w = MainWindow(); qtbot.addWidget(w); w._load_one(loaded_csv); wait_for_imports(w)
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel",
        resolver="exact_source",
        channel="speed",
        source_fid="missing-fid",
    )

    payloads = [payload for _text, payload in w._build_xaxis_candidates()]

    assert ("exact_source", "missing-fid", "speed") not in payloads


def test_all_custom_x_failures_use_empty_hint_and_card_diagnostic(
    qapp, qtbot, tmp_path
):
    import numpy as np
    import pandas as pd
    from PyQt5.QtWidgets import QLabel, QToolButton

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    path = tmp_path / "missing-x.csv"
    pd.DataFrame({
        "time": np.arange(4, dtype=float),
        "force": np.arange(10.0, 14.0),
    }).to_csv(path, index=False)
    w = MainWindow(); qtbot.addWidget(w); w._load_one(str(path)); wait_for_imports(w)
    fid = next(iter(w.files))
    w._attach_files_to_focused_view([fid])
    w.navigator.set_checked_channels([(fid, "force")])
    w.inspector.top.set_xaxis_mode("channel")
    w.inspector.top.set_xaxis_candidates([
        (
            "angle · 0/1 个数据可用",
            ("per_source_name", None, "angle"),
        ),
    ])
    toast_calls = []
    w.toast = lambda message, level="info": toast_calls.append((message, level))

    w._apply_xaxis()
    qapp.processEvents()

    # Subplot all-fail keeps one placeholder row instead of an empty-chart
    # overlay; overlay still uses the 0/N empty hint.
    assert w.chart_stack.plot_mode_for_canvas(w.canvas_time) == "subplot"
    assert w.canvas_time._empty_hint_text == ""
    assert len(w.canvas_time.axes_list) == 1
    assert getattr(w.canvas_time.axes_list[0], "placeholder", False) is True
    pill = w.chart_stack._time_card.findChild(
        QToolButton, "timePlotDiagnosticsButton"
    )
    assert pill.isVisibleTo(w.chart_stack._time_card)
    assert pill.text() == "⚠ 已绘制 0/1 · 1 条未绘制"
    details = w.chart_stack._time_card.findChild(
        QLabel, "timePlotDiagnosticsDetails"
    )
    assert "缺少横坐标通道 angle" in details.text()
    assert ("横坐标已更新", "success") not in toast_calls
    assert w.statusBar.currentMessage().startswith("绘制: 0/1 通道")

    w.chart_stack.set_plot_mode("overlay")
    w.plot_time()
    qapp.processEvents()
    assert w.canvas_time._empty_hint_text == "自定义横坐标无法绘制 · 0/1"
    assert not any(
        getattr(handle, "placeholder", False) for handle in w.canvas_time.axes_list
    )


def test_channel_edit_refreshes_custom_xaxis_candidates(qapp, qtbot, loaded_csv):
    """A channel created by the editor must be immediately selectable as X."""
    import numpy as np
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')
    combo = w.inspector.top._combo_xaxis_ch
    before_data = combo.currentData()

    arr = np.arange(len(w.files[fid].data), dtype=float)
    w._apply_channel_edits(fid, {'d_dt_speed': (arr, 'unit/s')}, set())
    qapp.processEvents()

    texts = _combo_texts(combo)
    assert any(text.startswith('d_dt_speed') for text in texts)
    assert combo.currentData() == before_data


def test_file_load_refreshes_custom_xaxis_candidates_when_channel_mode(
    qapp, qtbot, loaded_csv, tmp_path
):
    """Loading another file while X source is channel mode must add it."""
    import numpy as np
    import pandas as pd
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    second = tmp_path / 'second.csv'
    pd.DataFrame({
        'time': np.linspace(0, 1, 128),
        'pressure': np.linspace(10, 20, 128),
    }).to_csv(second, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')

    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([str(second)], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    texts = _combo_texts(w.inspector.top._combo_xaxis_ch)
    assert any(text.startswith('pressure') for text in texts)


def test_channel_edit_removing_per_source_x_provider_keeps_logical_spec(
    qapp, qtbot, loaded_csv
):
    """A logical X selection survives a temporary zero-provider state."""
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    w.inspector.top.set_xaxis_mode('channel')
    w._on_xaxis_mode_changed('channel')
    combo = w.inspector.top._combo_xaxis_ch
    idx = next(
        i for i in range(combo.count())
        if combo.itemData(i) == ('per_source_name', None, 'speed')
    )
    combo.setCurrentIndex(idx)
    w._apply_xaxis()
    assert w._custom_xaxis_spec.channel == 'speed'

    w._apply_channel_edits(fid, {}, {'speed'})
    qapp.processEvents()

    assert w._custom_xaxis_spec.resolver == 'per_source_name'
    assert w._custom_xaxis_spec.channel == 'speed'
    assert w.inspector.top.xaxis_mode() == 'channel'
    assert any(
        combo.itemData(i) == ('per_source_name', None, 'speed')
        and '0/1' in combo.itemText(i)
        for i in range(combo.count())
    )


def test_file_activation_updates_inspector_fs_and_range(qapp, qtbot, loaded_csv):
    from unittest.mock import patch
    import pytest
    from mf4_analyzer.ui.main_window import MainWindow
    w = MainWindow(); qtbot.addWidget(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    fid = next(iter(w.files))
    fd = w.files[fid]
    # activation should have pushed fs + range-limit to inspector
    # (QDoubleSpinBox default decimals=2 rounds fs, so compare with tolerance)
    assert w.inspector.fft_ctx.fs() == pytest.approx(fd.fs, abs=0.01)
    assert w.inspector.order_ctx.fs() == pytest.approx(fd.fs, abs=0.01)
    # range limit upper bound should match time_array tail
    assert w.inspector.top.spin_end.maximum() >= fd.time_array[-1]


def test_order_speed_suitability_helper_stable_rpm_does_not_warn(qtbot, monkeypatch):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )
    win.statusBar.clearMessage()

    assert win._warn_if_order_speed_unsuitable(np.full(64, 1200.0)) is True
    assert captured == []
    assert "转速" not in win.statusBar.currentMessage()


def test_order_speed_suitability_helper_warns_for_bad_rpm(qtbot, monkeypatch):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    cases = [
        np.array([1000.0, -1000.0, 1000.0, -1000.0, 1000.0, -1000.0]),
        np.array([900.0, 0.0, 10.0, 20.0, 30.0, 900.0]),
    ]

    for rpm in cases:
        captured = []
        monkeypatch.setattr(
            win, 'toast',
            lambda msg, level='info', bucket=captured: bucket.append((msg, level)),
        )
        win.statusBar.clearMessage()

        assert win._warn_if_order_speed_unsuitable(rpm) is False
        assert any(level == 'warning' and "转速" in msg for msg, level in captured)
        assert "转速" in win.statusBar.currentMessage()


def test_order_dispatch_unsuitable_rpm_warns_but_starts_worker(
    qtbot, monkeypatch
):
    import numpy as np
    import pandas as pd
    from types import SimpleNamespace
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    n = 512
    t = np.arange(n, dtype=float) / 1000.0
    sig = np.sin(2.0 * np.pi * 12.0 * t)
    rpm = np.tile([1000.0, -1000.0], n // 2)
    win.files['f1'] = SimpleNamespace(
        data=pd.DataFrame({'sig': sig, 'rpm': rpm}),
        time_array=t,
        channel_units={'sig': 'g', 'rpm': 'rpm'},
    )

    monkeypatch.setattr(win, '_pane_time_range_for', lambda *_args, **_kw: None)
    monkeypatch.setattr(win.inspector.order_ctx, 'rpm_factor', lambda: 1.0)
    monkeypatch.setattr(win.inspector.order_ctx, 'fs', lambda: 1000.0)
    monkeypatch.setattr(
        win.inspector.order_ctx,
        'current_params',
        lambda: {'samples_per_rev': 256, 'amplitude_mode': 'Amplitude dB'},
    )
    monkeypatch.setattr(
        win.inspector.order_ctx,
        'get_params',
        lambda: {
            'nfft': 256,
            'window': 'hanning',
            'max_order': 20.0,
            'order_res': 0.05,
            'time_res': 0.05,
        },
    )

    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )

    button = win.inspector.order_ctx.btn_ot
    enabled_before = button.isEnabled()
    job, ctx = win._build_order_job(0, 'f1', 'sig', ('f1', 'rpm'))
    assert callable(job)
    assert ctx['source'] == ('f1', 'sig')
    assert any(level == 'warning' and "转速" in msg for msg, level in captured)
    assert "转速" in win.statusBar.currentMessage()
    # Job preparation must not override the tree-derived action state.
    assert button.isEnabled() == enabled_before


# P1-5 regression guards: SurfaceStatusBar.showMessage() is a pure logic API
# (window.py's SurfaceStatusBar always calls super().showMessage("", 0), see
# docs/lessons-learned/codex-status-hint-button-geometry.md) — it never paints
# text. The error toast is the ONLY user-visible channel for these compute-
# failure handlers. Each already routes through ``self.toast(..., "error")``;
# these tests exist so a future edit that drops the toast call (while leaving
# the statusBar-only line intact) fails loudly instead of silently
# reintroducing the P1-5 pattern for that one path.
def test_order_job_failed_routes_to_toast_and_status_bar(qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )
    win.statusBar.clearMessage()

    win.toolbar._set_mode("order")
    state = win.analysis_managers["order"].get(0)
    win._on_order_job_failed({"view_id": state.view_id, "pane_idx": 0}, "boom")

    assert any(level == 'error' and "boom" in msg for msg, level in captured)
    assert "阶次分析错误" in win.statusBar.currentMessage()


def test_frf_failed_routes_to_toast_and_status_bar(qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )
    win.statusBar.clearMessage()

    win.toolbar._set_mode("frf")
    state = win.analysis_managers["frf"].get(0)
    win._on_frf_failed({"view_id": state.view_id, "pane_idx": 0}, "boom")

    assert any(level == 'error' and "boom" in msg for msg, level in captured)
    assert "频响错误" in win.statusBar.currentMessage()


@pytest.mark.parametrize("stale", [None, "token", "revision"])
def test_fft_time_failure_uses_dispatch_generation_and_retains_binding(qtbot, monkeypatch, stale):
    import pandas as pd
    from mf4_analyzer.ui.analysis_result_state import bind_result, snapshot_request

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode("fft_time")
    state = win.analysis_managers["fft_time"].get(0)
    pane = state.panes[0]
    frame = pd.DataFrame({"Time": [0., .01, .02], "Signal": [1., 2., 3.]})
    win._register_file_data("failure-source.csv", frame, list(frame), {})
    fid = next(iter(win.files))
    state.attached_file_ids = [fid]
    pane.sources = [(fid, "Signal")]
    state.params.update(win.inspector.fft_time_ctx.current_params())
    request = snapshot_request(state, pane)
    assert bind_result(pane, request, ("last-good",))
    ctx = {"view_id": state.view_id, "pane_idx": 0,
           "pane_token": win._fft_time_pane_token(pane), "request_snapshot": request}
    if stale == "token":
        ctx["pane_token"] += 1
    elif stale == "revision":
        pane.request_revision += 1
    captured = []
    monkeypatch.setattr(win, "toast", lambda message, level="info": captured.append((message, level)))
    win.statusBar.clearMessage()

    win._on_fft_time_failed(ctx, "generation failure")

    assert pane.result_binding.keys == ("last-good",)
    assert bool(captured) is (stale is None)
    assert ("generation failure" in win.statusBar.currentMessage()) is (stale is None)
    assert pane.result_binding.stale is (stale is None)


def test_fft_time_failed_routes_to_toast_and_status_bar(qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )
    win.statusBar.clearMessage()

    win.toolbar._set_mode("fft_time")
    state = win.analysis_managers["fft_time"].get(0)
    win._on_fft_time_failed({"view_id": state.view_id, "pane_idx": 0}, "boom")

    assert any(level == 'error' and "boom" in msg for msg, level in captured)
    assert "FFT vs Time 错误" in win.statusBar.currentMessage()


def test_close_file_resets_inspector(qapp, qtbot, loaded_csv):
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow
    w = MainWindow(); qtbot.addWidget(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    assert w.files
    w._close(next(iter(w.files)), force=True)
    # No crash; stats strip shows placeholder
    assert '—' in w.chart_stack.stats_strip._lbl_summary.text()


def test_file_load_does_not_autoplot_first_channel(qapp, qtbot, loaded_csv):
    """User-request 2026-05-20 (fix 1): loading a file must NOT
    auto-check channel[0] or call plot_time. The canvas opens empty
    and the channel list shows all channels unchecked until the user
    explicitly picks one.
    """
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    # File loaded.
    assert len(w.files) == 1
    # No channels checked.
    assert w.channel_list.get_checked_channels() == []
    # Canvas has nothing to draw — no axes (plot_time was not called,
    # or was called with no checks and cleared).
    assert w.canvas_time.axes_list == []
    assert w.canvas_time._channel_lines == {}


def test_file_load_reload_with_prior_checks_still_opens_empty(qapp, qtbot, loaded_csv):
    """fix 1 edge (a): re-loading the same file (a fresh fid) does not
    inherit any auto-check, even if a previous load had a channel
    selected by the user."""
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)

    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    fid_first = next(iter(w.files))
    # Simulate user checking a channel manually.
    w.channel_list.check_first_channel(fid_first)
    qapp.processEvents()
    assert len(w.channel_list.get_checked_channels()) == 1

    # Close that file and reload — the fresh fid must come up unchecked.
    w._close(fid_first, force=True)
    qapp.processEvents()
    assert w.channel_list.get_checked_channels() == []
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()
    assert w.channel_list.get_checked_channels() == []


def test_file_load_multi_file_no_autocheck_per_file(qapp, qtbot, loaded_csv, tmp_path):
    """fix 1 edge (b): drag-drop / multi-file load: NONE of the loaded
    files auto-checks channel[0]."""
    import pandas as pd
    import numpy as np
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    df2 = pd.DataFrame({
        "time": np.linspace(0, 1, 256),
        "extra": np.cos(np.linspace(0, 6.28, 256)),
    })
    p2 = tmp_path / "second.csv"
    df2.to_csv(p2, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv, str(p2)], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()
    assert len(w.files) == 2
    assert w.channel_list.get_checked_channels() == []


def test_time_plot_button_warns_when_no_file_loaded(qapp, qtbot, monkeypatch):
    w = MainWindow()
    qtbot.addWidget(w)
    seen = []
    monkeypatch.setattr(w, "toast", lambda msg, level="info": seen.append((msg, level)))

    w.inspector.time_ctx.btn_plot.click()
    qapp.processEvents()

    assert seen == [("请先打开数据文件", "warning")]


def test_explicit_time_plot_warns_when_no_channel_checked(
    qapp, qtbot, loaded_csv, monkeypatch
):
    from unittest.mock import patch

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        "mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames",
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()
    assert w.channel_list.get_checked_channels() == []

    seen = []
    monkeypatch.setattr(w, "toast", lambda msg, level="info": seen.append((msg, level)))

    w.plot_time(user_initiated=True)
    qapp.processEvents()

    assert seen == [("请在左侧勾选至少一个通道", "warning")]


def test_time_plot_uses_inline_diagnostic_when_checked_data_is_empty(
    qapp, qtbot, loaded_csv, monkeypatch
):
    w, _fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    from mf4_analyzer.ui.main_window.window import TimePlotBuildResult

    seen = []
    monkeypatch.setattr(w, "toast", lambda msg, level="info": seen.append((msg, level)))
    monkeypatch.setattr(
        w,
        "_build_time_plot_data",
        lambda *args, **kwargs: TimePlotBuildResult(
            attempted_channel_keys={(_fid, "speed")},
        ),
    )

    w.plot_time(user_initiated=True)
    qapp.processEvents()

    assert seen == []
    assert "0/1" in w.statusBar.currentMessage()


def test_automatic_time_replot_does_not_warn_for_empty_selection(
    qapp, qtbot, loaded_csv, monkeypatch
):
    from unittest.mock import patch

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        "mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames",
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()
    seen = []
    monkeypatch.setattr(w, "toast", lambda msg, level="info": seen.append((msg, level)))

    w.plot_time()
    qapp.processEvents()

    assert seen == []


def test_user_initiated_non_primary_time_plot_still_warns(
    qapp, qtbot, loaded_csv, monkeypatch
):
    from unittest.mock import patch

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        "mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames",
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()
    seen = []
    monkeypatch.setattr(w, "toast", lambda msg, level="info": seen.append((msg, level)))

    w._plot_time_on_canvas(
        w.canvas_time,
        update_primary_ui=False,
        user_initiated=True,
    )
    qapp.processEvents()

    assert seen == [("请在左侧勾选至少一个通道", "warning")]


def _load_time_window_with_checked(qapp, qtbot, loaded_csv, checked_names=("speed",)):
    from PyQt5.QtCore import Qt
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    fi = w.channel_list._file_items[fid]
    checked = set(checked_names)
    w.channel_list._updating = True
    for i in range(fi.childCount()):
        item = fi.child(i)
        _, _fid, ch = item.data(0, Qt.UserRole)
        item.setCheckState(0, Qt.Checked if ch in checked else Qt.Unchecked)
    w.channel_list._updating = False
    w.channel_list.channels_changed.emit()
    qapp.processEvents()
    assert w.canvas_time._primary_xaxis_ax is not None
    return w, fid


def test_channel_eye_column_is_only_available_in_time_mode(qapp, qtbot):
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)

    # Column 2 stays for file detach in every mode; only the eye action is
    # gated by the time projection role.
    assert not w.channel_list.tree.isColumnHidden(2)
    assert w.navigator.projection_role() == "time"
    assert w.channel_list._time_channel_visibility_available
    w._on_mode_changed("fft")
    assert not w.channel_list.tree.isColumnHidden(2)
    assert w.navigator.projection_role() == "fft_sources"
    assert not w.channel_list._time_channel_visibility_available
    for section in ("fft_time", "order"):
        w._on_mode_changed(section)
        assert w.navigator.projection_role() == "heatmap_sources"
        assert not w.channel_list._time_channel_visibility_available
        assert w.channel_list.tree.headerItem().text(2) == "移出"
    w._on_mode_changed("frf")
    assert w.navigator.projection_role() == "analysis_candidates"
    assert not w.channel_list._time_channel_visibility_available
    w._on_mode_changed("time")
    assert not w.channel_list.tree.isColumnHidden(2)
    assert w.navigator.projection_role() == "time"
    assert w.channel_list._time_channel_visibility_available


def test_hiding_checked_channel_collapses_subplot_and_restores_y_range(
    qapp, qtbot, loaded_csv,
):
    w, fid = _load_time_window_with_checked(
        qapp, qtbot, loaded_csv, ("speed", "torque")
    )
    w.chart_stack.set_plot_mode("subplot")
    w.plot_time()
    qapp.processEvents()
    speed_key = next(
        key for key in w.canvas_time.get_visible_ylims() if "speed" in key
    )
    saved_ylim = (-12.5, 17.5)
    w.canvas_time.restore_visible_ylims({speed_key: saved_ylim})
    w._capture_canvas_ranges_for_bound_view(w.canvas_time)
    speed_name = next(
        name for name in w.canvas_time._channel_lines if "speed" in name
    )
    speed_handle, speed_line = w.canvas_time._channel_lines[speed_name]

    assert w.navigator.set_channel_visible(fid, "speed", False)
    qapp.processEvents()

    assert {(f, ch) for f, ch, _ in w.navigator.get_checked_channels()} == {
        (fid, "speed"), (fid, "torque")
    }
    assert w.navigator.get_hidden_channels() == [(fid, "speed")]
    assert len(w.canvas_time.axes_list) == 1
    retained_handle, retained_line = w.canvas_time._channel_lines[speed_name]
    assert retained_handle is speed_handle
    assert retained_line is speed_line
    assert retained_handle not in w.canvas_time.axes_list
    assert not retained_handle.plot_item.isVisible()
    assert not retained_line.plot_data_item.isVisible()
    state = w.view_manager.get(w._focused_view_idx)
    assert state.hidden_channels == [(fid, "speed")]
    assert state.ylims[speed_key] == pytest.approx(saved_ylim)

    assert w.navigator.set_channel_visible(fid, "speed", True)
    qapp.processEvents()

    assert len(w.canvas_time.axes_list) == 2
    assert any("speed" in name for name in w.canvas_time._channel_lines)
    assert w.canvas_time.get_visible_ylims()[speed_key] == pytest.approx(saved_ylim)


@pytest.mark.parametrize("checked_names", [("speed",), ("speed", "torque")])
def test_all_subplot_eyes_hidden_then_reopened_rebuilds_full_geometry(
    qapp, qtbot, loaded_csv, checked_names,
):
    w, fid = _load_time_window_with_checked(
        qapp, qtbot, loaded_csv, checked_names
    )
    w.chart_stack.set_plot_mode("subplot")
    w.plot_time()
    qapp.processEvents()
    w.canvas_time.set_xlim(0.20, 0.65)
    saved_xlim = w.canvas_time.get_visible_xlim()
    current_ylims = w.canvas_time.get_visible_ylims()
    saved_ylims = {}
    for key, (lo, hi) in current_ylims.items():
        span = float(hi) - float(lo)
        if span <= 0.0:
            span = 1.0
        saved_ylims[key] = (
            float(lo) + span * 0.10,
            float(hi) - span * 0.10,
        )
    w.canvas_time.restore_visible_ylims(saved_ylims)
    w._capture_canvas_ranges_for_bound_view(w.canvas_time)
    # Keep the mode in ViewState so every owner-driven render re-creates
    # dual-cursor graphics rather than silently applying cursor_mode="off".
    w.chart_stack.set_cursor_mode("dual")
    w.canvas_time._cursor.ax = 0.40
    w.canvas_time._cursor.bx = 0.55
    old_view_boxes = [handle.view_box for handle in w.canvas_time.axes_list]
    outer_size = w.size()

    for channel in checked_names:
        assert w.navigator.set_channel_visible(fid, channel, False)
        qapp.processEvents()

    assert w.canvas_time.axes_list == []
    assert w.canvas_time._selection_bound_keys == set()
    assert w.canvas_time._empty_hint_item is not None

    for channel in checked_names:
        assert w.navigator.set_channel_visible(fid, channel, True)
        qapp.processEvents()

    assert w.size() == outer_size
    assert w.canvas_time._last_full_rebuild_reason == "no-render-model"
    assert all(
        all(handle.view_box is not old for old in old_view_boxes)
        for handle in w.canvas_time.axes_list
    )
    assert w.canvas_time.get_visible_xlim() == pytest.approx(saved_xlim)
    restored_ylims = w.canvas_time.get_visible_ylims()
    assert set(restored_ylims) == set(saved_ylims)
    for key, expected in saved_ylims.items():
        assert restored_ylims[key] == pytest.approx(expected)
    assert w.canvas_time._cursor.ax == pytest.approx(0.40)
    assert w.canvas_time._cursor.bx == pytest.approx(0.55)
    assert w.canvas_time._cursor._cursor_a_items
    assert len(w.canvas_time._cursor._cursor_a_items) == len(checked_names)
    assert w.canvas_time._cursor._cursor_b_items
    assert len(w.canvas_time._cursor._cursor_b_items) == len(checked_names)
    assert all(item.isVisible() for item in w.canvas_time._cursor._cursor_a_items)
    assert all(item.isVisible() for item in w.canvas_time._cursor._cursor_b_items)
    _assert_subplot_materially_fills_viewport(
        w.canvas_time, len(checked_names)
    )


def test_all_subplots_unchecked_then_rechecked_rebuilds_full_geometry(
    qapp, qtbot, loaded_csv,
):
    from PyQt5.QtCore import Qt

    w, fid = _load_time_window_with_checked(
        qapp, qtbot, loaded_csv, ("speed", "torque")
    )
    w.chart_stack.set_plot_mode("subplot")
    w.plot_time()
    qapp.processEvents()
    w.canvas_time.set_xlim(0.20, 0.65)
    saved_xlim = w.canvas_time.get_visible_xlim()
    outer_size = w.size()
    file_item = w.channel_list._file_items[fid]
    items = {}

    def collect_channel_items(parent):
        for index in range(parent.childCount()):
            item = parent.child(index)
            data = item.data(0, Qt.UserRole)
            if data and data[0] == "channel":
                items[data[2]] = item
            collect_channel_items(item)

    collect_channel_items(file_item)
    assert {"speed", "torque"}.issubset(items)
    old_view_boxes = [handle.view_box for handle in w.canvas_time.axes_list]
    w.canvas_time._last_full_rebuild_reason = "owner-trigger-sentinel"

    for channel in ("speed", "torque"):
        items[channel].setCheckState(0, Qt.Unchecked)
        qapp.processEvents()

    assert w.canvas_time.axes_list == []
    assert w.canvas_time._selection_bound_keys == set()
    assert w.canvas_time._empty_hint_item is None

    for channel in ("speed", "torque"):
        items[channel].setCheckState(0, Qt.Checked)
        qapp.processEvents()

    assert w.size() == outer_size
    assert w.canvas_time._last_full_rebuild_reason == "no-render-model"
    assert w.canvas_time._last_full_rebuild_reason != "owner-trigger-sentinel"
    assert all(
        all(handle.view_box is not old for old in old_view_boxes)
        for handle in w.canvas_time.axes_list
    )
    assert w.canvas_time.get_visible_xlim() == pytest.approx(saved_xlim)
    _assert_subplot_materially_fills_viewport(w.canvas_time, 2)


def test_all_checked_channels_hidden_shows_hint_but_keeps_statistics(
    qapp, qtbot, loaded_csv, monkeypatch,
):
    import mf4_analyzer.ui.chart_stack as chart_stack_module

    w, fid = _load_time_window_with_checked(
        qapp, qtbot, loaded_csv, ("speed", "torque")
    )
    monkeypatch.setattr(chart_stack_module, "_STATS_STRIP_ENABLED", True)
    captured = []
    monkeypatch.setattr(
        w.chart_stack.stats_strip,
        "update_stats",
        lambda stats: captured.append(dict(stats)),
    )

    w.navigator.set_channel_visible(fid, "speed", False)
    w.navigator.set_channel_visible(fid, "torque", False)
    qapp.processEvents()

    assert len(w.navigator.get_checked_channels()) == 2
    assert set(w.navigator.get_hidden_channels()) == {
        (fid, "speed"), (fid, "torque")
    }
    assert w.canvas_time.axes_list == []
    assert w.canvas_time._empty_hint_text == "已选择 2 个通道，当前均已隐藏"
    assert "当前均已隐藏" in w.statusBar.currentMessage()
    assert captured
    assert any("speed" in name for name in captured[-1])
    assert any("torque" in name for name in captured[-1])


def test_hiding_overlay_primary_uses_visible_fallback_without_forgetting_choice(
    qapp, qtbot, loaded_csv,
):
    w, fid = _load_time_window_with_checked(
        qapp, qtbot, loaded_csv, ("speed", "torque")
    )
    w.chart_stack.set_plot_mode("overlay")
    w._overlay_primary = (fid, "speed")
    w.plot_time()
    qapp.processEvents()

    w.navigator.set_channel_visible(fid, "speed", False)
    qapp.processEvents()

    assert w._overlay_primary == (fid, "speed")
    assert _left_axis_channel_name(w.canvas_time).endswith("torque")


def test_reopening_eye_rolls_back_when_overlay_risk_is_cancelled(
    qapp, qtbot, loaded_csv, monkeypatch,
):
    w, fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    w.navigator.set_channel_visible(fid, "speed", False)
    qapp.processEvents()
    calls = []
    monkeypatch.setattr(
        w,
        "_replot_canvas_for_view",
        lambda *args, **kwargs: calls.append((args, kwargs)) or False,
    )

    assert w.navigator.set_channel_visible(fid, "speed", True)

    assert w.navigator.get_hidden_channels() == [(fid, "speed")]
    assert w.view_manager.get(w._focused_view_idx).hidden_channels == [
        (fid, "speed")
    ]
    assert len(calls) == 2


def test_plot_mode_toggle_preserves_xlim_overlay_to_subplot(qapp, qtbot, loaded_csv):
    """User-request 2026-05-20 (fix 2): toggling 分↔叠 must keep the
    user's current x-zoom window. Toolbar Back/Forward history need
    not be preserved; only the visible x-axis range."""
    import pytest
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    # Check two channels so the overlay/subplot distinction is meaningful.
    fid = next(iter(w.files))
    w.channel_list._updating = True
    fi = w.channel_list._file_items[fid]
    for i in range(min(2, fi.childCount())):
        from PyQt5.QtCore import Qt
        fi.child(i).setCheckState(0, Qt.Checked)
    w.channel_list._updating = False
    w.channel_list.channels_changed.emit()
    qapp.processEvents()

    # Start in subplot mode, render once.
    w.chart_stack.set_plot_mode('subplot')
    qapp.processEvents()
    w.plot_time()
    qapp.processEvents()
    assert w.canvas_time.axes_list

    # Zoom in to a sub-range.
    t0, t1 = 0.2, 0.6
    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(t0, t1)
    qapp.processEvents()
    captured = primary.get_xlim()
    assert captured[0] == pytest.approx(t0, abs=1e-6)
    assert captured[1] == pytest.approx(t1, abs=1e-6)

    # Toggle 分→叠. Listener fires → _on_plot_mode_changed → plot_time
    # → axes rebuilt. The new primary axis must keep the captured window.
    w.chart_stack.set_plot_mode('overlay')
    qapp.processEvents()
    new_primary = w.canvas_time._primary_xaxis_ax
    assert new_primary is not None
    nlo, nhi = new_primary.get_xlim()
    assert nlo == pytest.approx(t0, abs=1e-6)
    assert nhi == pytest.approx(t1, abs=1e-6)

    # Toggle 叠→分. Window is again preserved.
    w.chart_stack.set_plot_mode('subplot')
    qapp.processEvents()
    final_primary = w.canvas_time._primary_xaxis_ax
    assert final_primary is not None
    flo, fhi = final_primary.get_xlim()
    assert flo == pytest.approx(t0, abs=1e-6)
    assert fhi == pytest.approx(t1, abs=1e-6)


def test_multi_selected_channel_checkbox_plots_all_selected(qapp, qtbot, loaded_csv):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([loaded_csv], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    file_item = w.channel_list._file_items[fid]
    items = {
        file_item.child(i).data(0, Qt.UserRole)[2]: file_item.child(i)
        for i in range(file_item.childCount())
        if file_item.child(i).data(0, Qt.UserRole)[0] == "channel"
    }
    speed = items["speed"]
    torque = items["torque"]
    file_item.setExpanded(True)
    w.channel_list.tree.clearSelection()
    speed.setSelected(True)
    torque.setSelected(True)
    w.channel_list.tree.scrollToItem(speed)
    qapp.processEvents()

    hit = w.channel_list.tree._check_hit_rect(
        speed, w.channel_list.tree.indexFromItem(speed, 0)
    )
    assert hit is not None
    assert w.channel_list.tree.itemAt(hit.center()) is speed
    with patch.object(
        w.channel_list,
        "_confirm_selected_channel_checks",
        return_value=True,
    ) as confirm:
        QTest.mouseClick(
            w.channel_list.tree.viewport(),
            Qt.LeftButton,
            Qt.NoModifier,
            hit.center(),
        )
    confirm.assert_called_once_with(2, Qt.Checked)
    qapp.processEvents()

    checked = {
        ch for _fid, ch, _color in w.channel_list.get_checked_channels()
    }
    assert {"speed", "torque"} <= checked
    assert len(w.canvas_time._channel_lines) >= 2


def test_channel_selection_change_preserves_xlim(qapp, qtbot, loaded_csv):
    import pytest
    from PyQt5.QtCore import Qt

    w, fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    t0, t1 = 0.2, 0.6
    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(t0, t1)
    qapp.processEvents()

    fi = w.channel_list._file_items[fid]
    torque_item = next(
        fi.child(i) for i in range(fi.childCount())
        if fi.child(i).data(0, Qt.UserRole) == ('channel', fid, 'torque')
    )
    torque_item.setCheckState(0, Qt.Checked)
    qapp.processEvents()

    new_primary = w.canvas_time._primary_xaxis_ax
    assert new_primary is not None
    nlo, nhi = new_primary.get_xlim()
    assert nlo == pytest.approx(t0, abs=1e-6)
    assert nhi == pytest.approx(t1, abs=1e-6)


def test_max_range_button_sets_full_extent_without_arming_time_mode(
    qapp, qtbot, loaded_csv
):
    """Time-domain Home still frames plotted extent and leaves the filter off.

    The product no longer shows a dedicated 「全部」 control on the range row.
    ``max_range_requested`` / ``_on_time_range_max_requested`` remain Home;
    the dual selector must not bind this command.
    """
    import pytest

    w, fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    w.chart_stack.set_mode('time')
    w.inspector.set_mode('time')
    qapp.processEvents()

    top = w.inspector.top
    # Start from a partial, unchecked selection inside the data extent.
    top.set_range_values(0.2, 0.6)
    top.chk_range.setChecked(False)
    qapp.processEvents()
    assert top.range_enabled() is False

    data_lo = 0.0
    data_hi = float(w.files[fid].time_array[-1])
    assert data_hi > data_lo  # data extent is available after load

    # Simulate stale/narrow spinbox limits. Home must fill the data
    # extent directly, not merely echo whatever limits happen to be installed.
    stale_hi = data_hi / 2.0
    top.set_range_limits(data_lo, stale_hi)
    top.set_range_values(0.1, stale_hi)
    assert top.spin_end.maximum() == pytest.approx(stale_hi, abs=1e-6)

    # Drive the handler the old button used to emit. Do not require the
    # control to stay visible.
    w._on_time_range_max_requested()
    qapp.processEvents()

    rlo, rhi = top.range_values()
    assert rlo == pytest.approx(data_lo, abs=1e-6)
    assert rhi == pytest.approx(data_hi, abs=1e-6)
    assert top.spin_end.maximum() == pytest.approx(data_hi, abs=1e-6)
    assert top.range_enabled() is False
    # Home must have produced a live primary axis (no exception raised).
    assert w.canvas_time._primary_xaxis_ax is not None
    xlim = w.canvas_time._primary_xaxis_ax.get_xlim()
    assert xlim[0] == pytest.approx(data_lo, abs=1e-3)
    assert xlim[1] == pytest.approx(data_hi, abs=1e-3)


def test_max_range_button_noops_without_data_extent(qapp, qtbot):
    """With no file loaded, the spinbox extent is degenerate; invoking
    time-domain Home must be a safe no-op (no replot, no exception)."""
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.chart_stack.set_mode('time')
    w.inspector.set_mode('time')

    top = w.inspector.top
    top.set_range_limits(0, 0)  # degenerate extent (mirrors close-file reset)
    top.chk_range.setChecked(False)
    # Should not raise and should not enable the range filter.
    w._on_time_range_max_requested()
    assert top.range_enabled() is False


def test_time_range_fields_track_current_visible_xlim_when_unchecked(
    qapp, qtbot, loaded_csv
):
    import pytest

    w, _fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    w.inspector.top.chk_range.setChecked(False)

    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(0.2, 0.6)
    w.canvas_time._flush_pending_refresh()
    qapp.processEvents()

    lo, hi = w.inspector.top.range_values()
    assert lo == pytest.approx(0.2, abs=1e-6)
    assert hi == pytest.approx(0.6, abs=1e-6)


def test_checking_time_range_uses_current_visible_xlim_without_manual_entry(
    qapp, qtbot, loaded_csv
):
    """Arming 指定范围 adopts the visible window; ``plot_time`` applies it.

    Switching the range intent must not crop ``channel_data`` or Home. The
    existing plot entry is the execution gate.
    """
    import pytest

    w, fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    w.inspector.top.chk_range.setChecked(False)
    source = w.files[fid].time_array
    name = next(
        name for name in w.canvas_time.channel_data if name.endswith("speed")
    )

    def _plotted_time():
        t, _sig, _color, _unit = w.canvas_time.channel_data[name]
        return t

    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(0.2, 0.6)
    w.canvas_time._flush_pending_refresh()
    qapp.processEvents()

    w.inspector.top.chk_range.setChecked(True)
    qapp.processEvents()

    assert w.inspector.top.range_enabled() is True
    rlo, rhi = w.inspector.top.range_values()
    assert rlo == pytest.approx(0.2, abs=1e-6)
    assert rhi == pytest.approx(0.6, abs=1e-6)

    t = _plotted_time()
    assert len(t) == len(source)
    assert float(t.min()) == pytest.approx(float(source.min()), abs=1e-6)
    assert float(t.max()) == pytest.approx(float(source.max()), abs=1e-6)

    nlo, nhi = w.canvas_time._primary_xaxis_ax.get_xlim()
    assert nlo == pytest.approx(0.2, abs=1e-6)
    assert nhi == pytest.approx(0.6, abs=1e-6)

    w.plot_time()
    qapp.processEvents()

    t = _plotted_time()
    assert float(t.min()) >= 0.2 - 1e-6
    assert float(t.max()) <= 0.6 + 1e-6
    assert len(t) < len(source)

    w.inspector.top.chk_range.setChecked(False)
    qapp.processEvents()

    assert w.inspector.top.range_enabled() is False
    t = _plotted_time()
    assert float(t.min()) >= 0.2 - 1e-6
    assert float(t.max()) <= 0.6 + 1e-6
    assert len(t) < len(source)
    nlo, nhi = w.canvas_time._primary_xaxis_ax.get_xlim()
    full_lo = float(source.min())
    full_hi = float(source.max())
    assert not (
        nlo == pytest.approx(full_lo, abs=1e-3)
        and nhi == pytest.approx(full_hi, abs=1e-3)
    )

    w.plot_time()
    qapp.processEvents()

    t = _plotted_time()
    assert len(t) == len(source)
    assert float(t.min()) == pytest.approx(float(source.min()), abs=1e-6)
    assert float(t.max()) == pytest.approx(float(source.max()), abs=1e-6)


def test_time_range_toggle_preserves_unapplied_xaxis_channel_draft(
    qapp, qtbot, loaded_csv
):
    """Range-intent changes must not submit an unapplied Custom-X draft.

    Switching 全时段/指定范围 is configuration only: it must keep the
    channel-X dropdown draft and must not execute ``plot_time`` or
    ``_replot_canvas_for_view``.
    """
    from unittest.mock import patch

    w, fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    top = w.inspector.top

    top.set_xaxis_mode("channel")
    w._on_xaxis_mode_changed("channel")
    combo = top._combo_xaxis_ch
    target = next(
        i for i in range(combo.count())
        if combo.itemData(i) == ('per_source_name', None, "torque")
    )
    combo.setCurrentIndex(target)

    assert top.xaxis_mode() == "channel"
    assert combo.currentData() == ('per_source_name', None, "torque")
    assert w._custom_xaxis_fid is None
    assert w._custom_xaxis_ch is None

    with patch.object(w, "_replot_canvas_for_view") as replot, patch.object(
        w, "plot_time"
    ) as plot:
        top.chk_range.setChecked(True)
        qapp.processEvents()
        replot.assert_not_called()
        plot.assert_not_called()

    assert top.xaxis_mode() == "channel"
    assert combo.currentData() == ('per_source_name', None, "torque")
    assert w._custom_xaxis_fid is None
    assert w._custom_xaxis_ch is None
    assert w.view_manager.get(0).axis_opts["x_axis"]["mode"] == "time"


def test_channel_editor_apply_preserves_checked_xlim(qapp, qtbot, loaded_csv):
    import numpy as np
    import pytest

    w, fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    t0, t1 = 0.2, 0.6
    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(t0, t1)
    qapp.processEvents()

    arr = np.arange(len(w.files[fid].data), dtype=float)
    w._apply_channel_edits(fid, {'d_dt_speed': (arr, 'unit/s')}, set())
    qapp.processEvents()

    checked_names = {ch for _fid, ch, _color in w.channel_list.get_checked_channels()}
    assert "speed" in checked_names
    new_primary = w.canvas_time._primary_xaxis_ax
    assert new_primary is not None
    nlo, nhi = new_primary.get_xlim()
    assert nlo == pytest.approx(t0, abs=1e-6)
    assert nhi == pytest.approx(t1, abs=1e-6)


def test_channel_editor_apply_keeps_attached_tree_display_state(
    qapp, qtbot, loaded_csv,
):
    import numpy as np
    from PyQt5.QtCore import Qt

    w, fid = _load_time_window_with_checked(
        qapp, qtbot, loaded_csv, ("speed", "torque")
    )
    w.navigator.set_hidden_channels([(fid, "speed")])
    w.navigator.set_channel_colors({(fid, "speed"): "#abcdef"})
    w.channel_list.merge_axis_group([(fid, "speed"), (fid, "torque")])
    old_file_item = w.channel_list._file_items[fid]
    speed = old_file_item.child(0)
    speed.setSelected(True)
    w.channel_list.tree.setCurrentItem(speed)
    old_file_item.setExpanded(False)

    arr = np.arange(len(w.files[fid].data), dtype=float)
    w._apply_channel_edits(fid, {"d_dt_speed": (arr, "unit/s")}, set())
    qapp.processEvents()

    assert w.view_manager.get(0).attached_file_ids == [fid]
    assert w.navigator.get_attached_file_ids() == [fid]
    assert {channel for _fid, channel, _color in w.navigator.get_checked_channels()} == {
        "speed", "torque",
    }
    assert w.navigator.get_hidden_channels() == [(fid, "speed")]
    assert w.navigator.get_channel_colors()[(fid, "speed")] == "#abcdef"
    assert w.channel_list.axis_group_for(fid, "speed") == 1
    assert w.channel_list.axis_group_for(fid, "torque") == 1
    refreshed = w.channel_list._file_items[fid]
    assert not refreshed.isExpanded()
    assert w.channel_list.tree.currentItem().data(0, Qt.UserRole) == (
        "channel", fid, "speed"
    )
    assert any(
        refreshed.child(index).text(0) == "d_dt_speed"
        for index in range(refreshed.childCount())
    )


def test_returning_to_time_mode_preserves_xlim(qapp, qtbot, loaded_csv):
    import pytest

    w, _fid = _load_time_window_with_checked(qapp, qtbot, loaded_csv, ("speed",))
    t0, t1 = 0.2, 0.6
    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(t0, t1)
    qapp.processEvents()

    w._on_mode_changed('fft')
    qapp.processEvents()
    w._on_mode_changed('time')
    qapp.processEvents()

    new_primary = w.canvas_time._primary_xaxis_ax
    assert new_primary is not None
    nlo, nhi = new_primary.get_xlim()
    assert nlo == pytest.approx(t0, abs=1e-6)
    assert nhi == pytest.approx(t1, abs=1e-6)


def test_main_window_promotes_fft_time_canvas(qtbot):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas

    win = MainWindow()
    qtbot.addWidget(win)

    # M9: FFT-vs-Time moved from the matplotlib SpectrogramCanvas to
    # PgHeatmapCanvas(with_slice=True). The slice row must be present.
    assert isinstance(win.canvas_fft_time, PgHeatmapCanvas)
    assert win.canvas_fft_time._with_slice is True
    assert win.canvas_fft_time is win.chart_stack.canvas_fft_time


# ---------------------------------------------------------------------------
# FFT vs Time synchronous compute path (Plan Task 6)
# ---------------------------------------------------------------------------


def _fft_time_base_params():
    """Shared param dict for cache-key tests."""
    return dict(
        fid='f1', channel='ch', time_range=(0.0, 1.0),
        fs=1000.0, nfft=2048, window='hanning', overlap=0.75,
        remove_mean=True, db_reference=1.0,
        amplitude_mode='amplitude_db', cmap='turbo', dynamic='80 dB',
        freq_auto=True, freq_min=0.0, freq_max=0.0,
    )


def test_fft_time_analysis_cache_key_ignores_display_only_options(qtbot):
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    base = _fft_time_base_params()
    changed = dict(
        base,
        amplitude_mode='amplitude',
        cmap='gray',
        dynamic='60 dB',
        freq_auto=False,
        freq_min=10.0,
        freq_max=2000.0,
    )

    assert win._fft_time_analysis_cache_key(
        "f1", "ch", base, 0
    ) == win._fft_time_analysis_cache_key("f1", "ch", changed, 0)


def test_render_fft_time_on_requests_smooth_heatmap_interpolation(qtbot):
    from mf4_analyzer.ui.main_window import MainWindow

    class _CaptureCanvas:
        def __init__(self):
            self.kwargs = None
            self.tick_density = None

        def plot_result(self, result, **kwargs):
            self.kwargs = dict(kwargs)

        # Real FFT-time canvases (PgHeatmapCanvas) expose set_tick_density;
        # _render_fft_time_on calls it after plot_result, so the fake double
        # must carry it too (capture for an optional assertion).
        def set_tick_density(self, x, y):
            self.tick_density = (x, y)

    win = MainWindow()
    qtbot.addWidget(win)
    canvas = _CaptureCanvas()

    win._render_fft_time_on(canvas, result=object(), p=_fft_time_base_params())

    assert canvas.kwargs["interp"] == "bilinear"
    from mf4_analyzer.colormaps.registry import DEFAULT_HEATMAP_CMAP
    assert canvas.kwargs["cmap"] == DEFAULT_HEATMAP_CMAP
    canvas._cmap_name = "plasma"
    win._render_fft_time_on(canvas, result=object(), p=_fft_time_base_params())
    assert canvas.kwargs["cmap"] == "plasma"


def test_render_order_on_uses_time_coverage_extent(qtbot):
    from types import SimpleNamespace

    import numpy as np

    from mf4_analyzer.ui.main_window import MainWindow

    class _CaptureCanvas:
        def __init__(self):
            self.kwargs = None
            self.tick_density = None
            self._slice_curve = None

        def plot_or_update_heatmap(self, **kwargs):
            self.kwargs = dict(kwargs)

        def set_tick_density(self, x, y):
            self.tick_density = (x, y)

    win = MainWindow()
    qtbot.addWidget(win)
    canvas = _CaptureCanvas()
    result = SimpleNamespace(
        times=np.array([5.0, 7.0]),
        orders=np.array([1.0, 2.0, 3.0]),
        amplitude=np.ones((2, 3), dtype=float),
        params=SimpleNamespace(order_res=0.1),
        metadata={'coverage_start': 0.0, 'coverage_end': 12.0},
    )

    win._render_order_on(canvas, result)

    assert canvas.kwargs["x_extent"] == (0.0, 12.0)
    from mf4_analyzer.colormaps.registry import DEFAULT_HEATMAP_CMAP
    assert canvas.kwargs["cmap"] == DEFAULT_HEATMAP_CMAP
    canvas._cmap_name = "plasma"
    win._render_order_on(canvas, result)
    assert canvas.kwargs["cmap"] == "plasma"


def test_render_fft_time_on_auto_freq_range_uses_full_result(qtbot):
    import numpy as np

    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    class _CaptureCanvas:
        def __init__(self):
            self.kwargs = None

        def plot_result(self, result, **kwargs):
            self.kwargs = dict(kwargs)

        def set_tick_density(self, _x, _y):
            pass

    win = MainWindow()
    qtbot.addWidget(win)
    freq = np.linspace(0.0, 50.0, 501)
    amp = np.zeros((freq.size, 3), dtype=np.float32)
    amp[np.argmin(np.abs(freq - 1.0)), :] = (2.0, 8.0, 3.0)
    amp[np.argmin(np.abs(freq - 1.8)), :] = (1.0, 4.0, 0.5)
    result = SpectrogramResult(
        times=np.array([0.0, 0.5, 1.0]),
        frequencies=freq,
        amplitude=amp,
        params=SpectrogramParams(fs=100.0, nfft=100),
        channel_name="narrow",
        metadata={"frames": 3, "freq_bins": freq.size},
    )

    canvas = _CaptureCanvas()
    win._render_fft_time_on(canvas, result, _fft_time_base_params())

    assert canvas.kwargs["freq_range"] is None  # Full result, no energy crop.


def test_render_fft_time_on_manual_freq_range_is_preserved(qtbot):
    import numpy as np

    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    class _CaptureCanvas:
        def __init__(self):
            self.kwargs = None

        def plot_result(self, result, **kwargs):
            self.kwargs = dict(kwargs)

        def set_tick_density(self, _x, _y):
            pass

    win = MainWindow()
    qtbot.addWidget(win)
    freq = np.linspace(0.0, 50.0, 51)
    result = SpectrogramResult(
        times=np.array([0.0, 1.0]),
        frequencies=freq,
        amplitude=np.ones((freq.size, 2), dtype=np.float32),
        params=SpectrogramParams(fs=100.0, nfft=100),
        channel_name="manual",
    )
    p = dict(
        _fft_time_base_params(),
        freq_auto=False,
        freq_min=3.0,
        freq_max=17.0,
    )

    canvas = _CaptureCanvas()
    win._render_fft_time_on(canvas, result, p)

    assert canvas.kwargs["freq_range"] == (3.0, 17.0)


def _seed_fft_time_cache_request(win, monkeypatch, params):
    """Register a real source and pane intent before testing cache publication."""
    import numpy as np
    import pandas as pd
    from mf4_analyzer.io import FileData

    fd = FileData("cache-source.csv", pd.DataFrame({
        "Time": np.arange(16) / 100.0, "ch": np.ones(16),
    }), ["Time", "ch"], {}, idx=0)
    win.files["f1"] = fd
    state = win.analysis_managers["fft_time"].get(0)
    state.panes[0].sources = [("f1", "ch")]
    state.params.update(params)
    monkeypatch.setattr(win, "_capture_active_analysis_view", lambda _section: None)
    effective, _ = win._fft_time_effective_params_for_source(params, "f1", "ch", None)
    return fd, win._fft_time_analysis_cache_key("f1", "ch", effective, None)


def test_fft_time_analysis_cache_hit_status(qtbot, monkeypatch):
    import numpy as np
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode("fft_time")

    fake = SpectrogramResult(
        times=np.array([0.0, 0.1]),
        frequencies=np.array([0.0, 50.0]),
        amplitude=np.ones((2, 2), dtype=np.float32),
        params=SpectrogramParams(fs=100.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 2, 'hop': 4, 'freq_bins': 2},
    )
    p = dict(
        fid='f1', channel='ch', fs=100.0, nfft=8, window='hanning',
        overlap=0.5, remove_mean=True, db_reference=1.0,
        amplitude_mode='amplitude', cmap='turbo', dynamic='80 dB',
        freq_auto=True, freq_min=0.0, freq_max=0.0,
        time_range=(0.0, 0.1),
    )
    fd, key = _seed_fft_time_cache_request(win, monkeypatch, p)
    win.analysis_caches['fft_time'].put(key, fake)

    # Use the captured pane request and the unchanged compute parameters.
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'get_params', lambda: p)
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'compute_params', lambda: p)
    set_view_params(win, 'fft_time', p)
    monkeypatch.setattr(win.inspector.top, 'range_enabled', lambda: False)

    win.do_fft_time(force=False)

    # statusBar in this codebase is an attribute (a QStatusBar instance),
    # not the QMainWindow accessor method. The plan example used
    # ``statusBar()`` which is incorrect here; the codebase convention
    # (verified in T5 report) is attribute access.
    assert "缓存结果" in win.statusBar.currentMessage()


def test_fft_time_primary_hit_skips_nonuniform_preflight_and_service(
    qtbot, monkeypatch
):
    """A reusable result must not rebuild a non-uniform axis on its way out."""
    import numpy as np
    from types import SimpleNamespace
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode("fft_time")
    p = {
        "fs": 100.0,
        "nfft": 8,
        "window": "hanning",
        "overlap": 0.5,
        "remove_mean": True,
        "weighting": "None",
        "amplitude_mode": "amplitude",
        "cmap": "turbo",
    }
    result = SimpleNamespace(
        metadata={"frames": 2}, params=SimpleNamespace(nfft=8),
    )
    fd, key = _seed_fft_time_cache_request(win, monkeypatch, p)
    win.analysis_caches["fft_time"].put(key, result)
    rendered = []
    submitted = []
    monkeypatch.setattr(fd, "is_time_axis_uniform", lambda: False)
    monkeypatch.setattr(fd, "rebuild_time_axis", lambda _fs: (_ for _ in ()).throw(
        AssertionError("cache hit must not rebuild")
    ))

    monkeypatch.setattr(win.inspector.fft_time_ctx, "get_params", lambda: p)
    monkeypatch.setattr(win.inspector.fft_time_ctx, "compute_params", lambda: p)
    monkeypatch.setattr(win.inspector.top, "range_enabled", lambda: False)
    monkeypatch.setattr(
        win,
        "_check_uniform_or_prompt",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("cache hit must not preflight")
        ),
    )
    monkeypatch.setattr(
        win,
        "_render_fft_time_on",
        lambda _canvas, got, _params, source=None: rendered.append((got, source)),
    )
    monkeypatch.setattr(
        win._analysis_jobs,
        "submit_batch",
        lambda *args, **kwargs: submitted.append((args, kwargs)),
    )

    win.do_fft_time()

    assert rendered == [(result, ("f1", "ch"))]
    assert submitted == []


def test_fft_time_force_bypasses_cache(qtbot, monkeypatch):
    """force=True must skip the cache and call the analyzer.

    Plan Task 7 moved compute to a worker thread; we wait on
    ``thread.finished`` (via ``qtbot.waitUntil``) so the cache PUT and
    status-bar update fired by ``_on_fft_time_finished`` are visible
    to the asserts.
    """
    import numpy as np
    from mf4_analyzer.signal import spectrogram as spectrogram_mod
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    cached = SpectrogramResult(
        times=np.array([0.0, 0.1]),
        frequencies=np.array([0.0, 50.0]),
        amplitude=np.zeros((2, 2), dtype=np.float32),
        params=SpectrogramParams(fs=100.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 2},
    )
    p = dict(
        fid='f1', channel='ch', fs=100.0, nfft=8, window='hanning',
        overlap=0.5, remove_mean=True, db_reference=1.0,
        amplitude_mode='amplitude', cmap='turbo', dynamic='80 dB',
        freq_auto=True, freq_min=0.0, freq_max=0.0,
        time_range=(0.0, 0.1),
    )
    key = win._fft_time_analysis_cache_key('f1', 'ch', p, 0)
    win.analysis_caches['fft_time'].put(key, cached)

    fresh = SpectrogramResult(
        times=np.array([0.0, 0.1]),
        frequencies=np.array([0.0, 50.0]),
        amplitude=np.ones((2, 2), dtype=np.float32),
        params=SpectrogramParams(fs=100.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 2, 'hop': 4, 'freq_bins': 2},
    )
    calls = {'n': 0}

    def fake_compute(*a, **kw):
        calls['n'] += 1
        return fresh

    monkeypatch.setattr(spectrogram_mod.SpectrogramAnalyzer, 'compute', staticmethod(fake_compute))
    monkeypatch.setattr(
        win, '_get_fft_time_signal',
        lambda: ('f1', 'ch', np.arange(12) / 100.0, np.ones(12), object()),
    )
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'get_params', lambda: p)
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'compute_params', lambda: p)
    set_view_params(win, 'fft_time', p)
    monkeypatch.setattr(win.inspector.top, 'range_enabled', lambda: False)

    win.do_fft_time(force=True)
    # Wait until the shared section service has drained the worker.
    qtbot.waitUntil(
        lambda: not win._analysis_jobs.is_running('fft_time'), timeout=5000
    )
    assert calls['n'] == 1
    # Status bar should NOT mention cache when force-recomputing.
    assert "使用缓存结果" not in win.statusBar.currentMessage()


def test_fft_time_failed_compute_keeps_old_chart(qtbot, monkeypatch):
    """If SpectrogramAnalyzer.compute raises, the previously plotted
    image must remain visible — do_fft_time MUST NOT call canvas.clear()."""
    import numpy as np
    from mf4_analyzer.signal import spectrogram as spectrogram_mod
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    win.toolbar._set_mode("fft_time")
    # Plot a known result first so the canvas has an image.
    seed = SpectrogramResult(
        times=np.linspace(0.0, 1.0, 8),
        frequencies=np.linspace(0.0, 50.0, 4),
        amplitude=np.linspace(0, 1, 32, dtype=np.float32).reshape(4, 8),
        params=SpectrogramParams(fs=100.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 8, 'hop': 4, 'freq_bins': 4},
    )
    win.canvas_fft_time.plot_result(
        seed, amplitude_mode='amplitude', cmap='turbo', z_auto=True,
        freq_range=None,
    )
    # M9: pg canvas exposes has_result() + _result instead of mpl
    # ``_ax_spec.images`` — the behaviour under test is "a failed recompute
    # leaves the previously rendered result on screen".
    assert win.canvas_fft_time.has_result()

    # Force the analyzer to fail. Use force=True to skip the cache.
    def boom(*a, **kw):
        raise ValueError("boom")

    monkeypatch.setattr(spectrogram_mod.SpectrogramAnalyzer, 'compute', staticmethod(boom))
    monkeypatch.setattr(
        win, '_get_fft_time_signal',
        lambda: ('f1', 'ch', np.linspace(0, 1, 32), np.ones(32), object()),
    )
    p = dict(
        fid='f1', channel='ch', fs=100.0, nfft=8, window='hanning',
        overlap=0.5, remove_mean=True, db_reference=1.0,
        amplitude_mode='amplitude', cmap='turbo', dynamic='80 dB',
        freq_auto=True, freq_min=0.0, freq_max=0.0,
    )
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'get_params', lambda: p)
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'compute_params', lambda: p)
    set_view_params(win, 'fft_time', p)
    monkeypatch.setattr(win.inspector.top, 'range_enabled', lambda: False)

    # Toasts should not raise; capture invocations.
    captured = []
    monkeypatch.setattr(win, 'toast', lambda msg, level='info': captured.append((msg, level)))

    win.do_fft_time(force=True)
    # Wait until the shared section service has drained the worker.
    qtbot.waitUntil(
        lambda: not win._analysis_jobs.is_running('fft_time'), timeout=5000
    )

    # The old chart is still on the canvas (no clear() on failure).
    assert win.canvas_fft_time.has_result()
    # The original SpectrogramResult object is still the canvas's
    # ``_result`` (clear() would have set it to None).
    assert win.canvas_fft_time._result is seed
    # Status bar reports the error.
    assert "FFT vs Time 错误" in win.statusBar.currentMessage()
    # An error toast was emitted.
    assert any(level == 'error' for _msg, level in captured)


def test_fft_time_cursor_info_does_not_propagate_to_status_bar(qtbot):
    """Passive FFT-vs-Time hover XYZ readout is retired."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    win.statusBar.showMessage("ready")
    win.canvas_fft_time.cursor_info.emit("t=0.123 s · f=50.0 Hz · 1.234 (V)")
    assert win.statusBar.currentMessage() == "ready"


def test_fft_time_normalize_freq_range_clamps_inverted_pair(qtbot):
    """Reviewer Important #3: contradictory (lo>0, hi>0, hi<=lo) must
    fall back to auto rather than passing the silent inverted range
    down to the canvas."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    # auto path — None.
    assert win._normalize_freq_range({'freq_auto': True, 'freq_min': 0, 'freq_max': 0}) is None
    # manual + freq_max == 0 (Nyquist sentinel) — pass through.
    assert win._normalize_freq_range(
        {'freq_auto': False, 'freq_min': 10.0, 'freq_max': 0.0}
    ) == (10.0, 0.0)
    # manual + valid range — pass through.
    assert win._normalize_freq_range(
        {'freq_auto': False, 'freq_min': 10.0, 'freq_max': 2000.0}
    ) == (10.0, 2000.0)
    # manual + inverted (hi <= lo, hi > 0) — auto fallback.
    assert win._normalize_freq_range(
        {'freq_auto': False, 'freq_min': 100.0, 'freq_max': 50.0}
    ) is None
    assert win._normalize_freq_range(
        {'freq_auto': False, 'freq_min': 100.0, 'freq_max': 100.0}
    ) is None


def test_fft_time_analysis_cache_lru_eviction(qtbot):
    """Capacity is 12 — older entries should evict in insertion order."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    base = _fft_time_base_params()
    cache = win.analysis_caches['fft_time']
    # Insert 13 distinct entries (vary nfft to make distinct keys).
    for i in range(13):
        p = dict(base, nfft=512 * (i + 1))
        key = win._fft_time_analysis_cache_key('f1', 'ch', p, 0)
        cache.put(key, object())

    assert len(cache._store) == 12
    # The first inserted (nfft=512) should have evicted.
    first = dict(base, nfft=512)
    first_key = win._fft_time_analysis_cache_key('f1', 'ch', first, 0)
    assert cache.get(first_key) is None
    # The second (nfft=1024) should still be present.
    second = dict(base, nfft=1024)
    second_key = win._fft_time_analysis_cache_key('f1', 'ch', second, 0)
    assert cache.get(second_key) is not None




# ---------------------------------------------------------------------------
# FFT vs Time cache invalidation hooks (Plan Task 8)
# ---------------------------------------------------------------------------


def test_fft_time_analysis_cache_clears_on_close_all(qtbot):
    """``close_all`` is the wholesale cache-wipe site (T5 flag site #2,
    close-all variant)."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    cache = win.analysis_caches['fft_time']
    key = win._fft_time_analysis_cache_key(
        'f1', 'ch', dict(_fft_time_base_params(), nfft=8), 0
    )
    cache.put(key, object())
    # close_all early-returns when self.files is empty, so prime a
    # placeholder file entry so the body actually runs and exercises
    # the new cache-clear line.
    win.files['f1'] = object()
    win.navigator.add_file = lambda *a, **kw: None  # silence side effects
    win.navigator.remove_file = lambda *a, **kw: None
    win.close_all(force=True)
    assert len(cache._store) == 0


def test_fft_time_analysis_cache_clears_for_fid_on_rebuild(qtbot):
    """Per-fid targeted clear: rebuild_time_axis on file f1 must drop
    only f1's entries, leaving f2's entries intact."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    cache = win.analysis_caches['fft_time']
    params = dict(_fft_time_base_params(), nfft=8)
    f1_key = win._fft_time_analysis_cache_key('f1', 'ch', params, 0)
    f2_key = win._fft_time_analysis_cache_key('f2', 'ch', params, 0)
    cache.put(f1_key, object())
    cache.put(f2_key, object())
    win._invalidate_all_analysis_caches_for_fid('f1')
    assert cache.get(f1_key) is None
    assert cache.get(f2_key) is not None




# ---------------------------------------------------------------------------
# FFT vs Time worker thread (Plan Task 7)
# ---------------------------------------------------------------------------


def _fft_time_spectrogram_job(sig, t, params, ch='ch', unit='V'):
    """Build the same spectrogram closure ``do_fft_time`` now hands to
    ``AnalysisComputeWorker`` (M9). The job receives the worker so it can
    relay progress and poll ``worker.cancelled`` as its cancel token —
    identical wiring to production.
    """
    def job(worker, _sig=sig, _t=t, _params=params, _ch=ch, _unit=unit):
        from mf4_analyzer.signal import SpectrogramAnalyzer
        return SpectrogramAnalyzer.compute(
            _sig, _t, _params, channel_name=_ch, unit=_unit,
            progress_callback=worker.progress.emit,
            cancel_token=worker.cancelled,
        )
    return job


def test_fft_time_compute_job_emits_finished(qtbot):
    """Happy-path smoke: the M9 FFT-vs-Time spectrogram job, run on an
    ``AnalysisComputeWorker`` + QThread, must emit ``finished`` with a
    SpectrogramResult payload.

    ``thread.quit`` is thread-safe (per Qt docs); we wire it with a
    DirectConnection so it fires on the worker thread without going
    through the main event loop. Without that, ``thread.wait(5000)``
    blocks the main thread, the queued ``finished -> thread.quit`` slot
    cannot drain, and the wait deadlocks (see
    pyqt-ui/2026-04-25-qthread-wait-deadlocks-queued-quit).
    """
    import numpy as np
    from PyQt5.QtCore import Qt, QThread
    from mf4_analyzer.signal.spectrogram import SpectrogramParams
    from mf4_analyzer.ui.analysis_worker import AnalysisComputeWorker

    fs = 1000.0
    nfft = 256
    t = np.arange(2048) / fs
    sig = np.sin(2 * np.pi * 100 * t)
    worker = AnalysisComputeWorker(
        _fft_time_spectrogram_job(sig, t, SpectrogramParams(fs=fs, nfft=nfft))
    )
    thread = QThread()
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    results = []
    worker.finished.connect(lambda r: results.append(r), Qt.DirectConnection)
    worker.finished.connect(thread.quit, Qt.DirectConnection)

    thread.start()
    assert thread.wait(5000)

    assert len(results) == 1
    # SpectrogramResult.amplitude is (freq_bins, frames); at least one
    # frame must be present.
    assert results[0].amplitude.shape[1] > 0


def test_fft_time_compute_job_cancels(qtbot):
    """``worker.cancel()`` flips the cancel token the spectrogram job
    polls via ``worker.cancelled``; the analyzer raises
    ``RuntimeError('spectrogram computation cancelled')`` mid-loop and
    the worker re-emits the message via ``failed``.

    overlap=0.9 + 200k samples gives ~thousands of frames so cancel
    has time to fire before the loop finishes.
    """
    import numpy as np
    from PyQt5.QtCore import Qt, QThread
    from mf4_analyzer.signal.spectrogram import SpectrogramParams
    from mf4_analyzer.ui.analysis_worker import AnalysisComputeWorker

    fs = 1000.0
    nfft = 64
    n = 200_000  # many frames so cancel has time to fire
    t = np.arange(n) / fs
    sig = np.sin(2 * np.pi * 100 * t)
    worker = AnalysisComputeWorker(
        _fft_time_spectrogram_job(
            sig, t, SpectrogramParams(fs=fs, nfft=nfft, overlap=0.9)
        )
    )
    thread = QThread()
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    failures = []
    # DirectConnection (thread-safe slots) so thread.wait(5000) does not
    # deadlock waiting on a queued main-thread event drain.
    worker.failed.connect(lambda m: failures.append(m), Qt.DirectConnection)
    worker.failed.connect(thread.quit, Qt.DirectConnection)

    thread.start()
    worker.cancel()
    assert thread.wait(5000)

    assert any('cancel' in f.lower() for f in failures)


# ---------------------------------------------------------------------------
# FFT vs Time export to clipboard (Plan Task 9)
# ---------------------------------------------------------------------------


def test_publish_copied_pixmap_sets_clipboard_toast_and_thumbnail(qtbot, monkeypatch):
    """Chart-card publish path writes the plain pixmap immediately, shows the
    mandatory success toast, and presents the optional thumbnail."""
    from PyQt5.QtCore import QMimeData
    from PyQt5.QtGui import QPixmap
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    pix = QPixmap(40, 24)
    pix.fill()

    pushed = []
    clipboard = QApplication.clipboard()
    monkeypatch.setattr(clipboard, 'setPixmap', lambda p: pushed.append(p))
    data = QMimeData()
    data.setImageData(pix.toImage())
    monkeypatch.setattr(clipboard, 'mimeData', lambda: data)
    toasts = []
    monkeypatch.setattr(win, 'toast', lambda msg, level='info': toasts.append((msg, level)))

    class ThumbSpy:
        def __init__(self):
            self.presented = []

        def present(self, pixmap):
            self.presented.append(pixmap)

    thumb = ThumbSpy()
    win._copy_thumbnail = thumb

    card = win.chart_stack._time_card
    button = card._copy_btn
    original = button.icon().pixmap(button.iconSize()).toImage()
    monkeypatch.setattr(win.chart_stack, "capture_explicit_export_pixmap", lambda: pix)
    button.click()

    assert [p.cacheKey() for p in pushed] == [pix.cacheKey()]
    assert toasts == [("已复制到剪贴板 · 可直接粘贴", "success")]
    assert thumb.presented == pushed[:1]
    assert "已复制到剪贴板" in win.statusBar.currentMessage()
    assert button.property("copied") == "true"
    assert button.icon().pixmap(button.iconSize()).toImage() != original
    qtbot.waitUntil(lambda: button.property("copied") == "false", timeout=1600)
    assert button.icon().pixmap(button.iconSize()).toImage() == original

    data.clear()
    button.click()
    assert button.property("copied") == "false"
    assert toasts[-1][1] == "warning"
    assert thumb.presented == pushed[:1]


def test_publish_copied_pixmap_ignores_null_pixmap(qtbot, monkeypatch):
    """Null captures should not mutate clipboard, toast, or thumbnail."""
    from PyQt5.QtGui import QPixmap
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    pushed = []
    monkeypatch.setattr(QApplication.clipboard(), 'setPixmap', lambda p: pushed.append(p))
    toasts = []
    monkeypatch.setattr(win, 'toast', lambda msg, level='info': toasts.append((msg, level)))

    class ThumbSpy:
        def __init__(self):
            self.presented = []

        def present(self, pixmap):
            self.presented.append(pixmap)

    thumb = ThumbSpy()
    win._copy_thumbnail = thumb

    win._publish_copied_pixmap(QPixmap())

    assert pushed == []
    assert toasts == []
    assert thumb.presented == []


def test_chart_stack_image_captured_routes_to_publish_pipeline(qtbot, monkeypatch):
    """MainWindow wiring routes the four chart-card copy captures into the
    publish pipeline, not the legacy status-string signal."""
    from PyQt5.QtGui import QPixmap
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    routed = []
    monkeypatch.setattr(win, '_publish_copied_pixmap', lambda pix: routed.append(pix))
    pix = QPixmap(12, 12)
    pix.fill()

    win.chart_stack.image_captured.emit(pix)

    assert len(routed) == 1
    assert routed[0].size() == pix.size()
    assert routed[0].cacheKey() == pix.cacheKey()


def test_thumbnail_click_opens_markup_editor_with_full_pixmap(qtbot, monkeypatch):
    """Thumbnail click opens a non-modal editor with the full-resolution pixmap."""
    from PyQt5.QtGui import QPixmap
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    pix = QPixmap(80, 40)
    pix.fill()
    created = []

    class FakeEditor:
        def __init__(self, source, on_done=None, parent=None):
            self.source = source
            self.on_done = on_done
            self.parent = parent
            self.shown = False

        def show(self):
            self.shown = True

        def raise_(self):
            pass

        def activateWindow(self):
            pass

    monkeypatch.setattr(win, '_create_markup_editor', lambda source, on_done: created.append(FakeEditor(source, on_done, win)) or created[-1])

    win._open_markup_editor(pix)

    assert created and created[0].source is pix
    assert created[0].shown
    assert win._markup_editor is created[0]


def test_editor_done_republishes_annotated_pixmap_without_thumbnail_loop(qtbot, monkeypatch):
    """Completing the editor overwrites the clipboard and toast but does not
    re-present the optional thumbnail."""
    from PyQt5.QtGui import QPixmap
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    pix = QPixmap(32, 20)
    pix.fill()
    pushed = []
    monkeypatch.setattr(QApplication.clipboard(), 'setPixmap', lambda p: pushed.append(p))
    toasts = []
    monkeypatch.setattr(win, 'toast', lambda msg, level='info': toasts.append((msg, level)))

    class ThumbSpy:
        def __init__(self):
            self.presented = []

        def present(self, pixmap):
            self.presented.append(pixmap)

    thumb = ThumbSpy()
    win._copy_thumbnail = thumb

    win._publish_annotated_pixmap(pix)

    assert pushed == [pix]
    assert toasts == [("已复制(含标注)", "success")]
    assert thumb.presented == []
    assert "已复制(含标注)" in win.statusBar.currentMessage()


def test_copy_fft_time_image_warns_when_no_result(qtbot, monkeypatch):
    """No SpectrogramResult on the canvas → warning toast and the
    clipboard MUST NOT receive a pixmap. Guards against pushing a
    blank/garbage image to the system clipboard."""
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    # Sanity: the canvas starts with no result.
    assert not win.canvas_fft_time.has_result()

    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )

    # Spy on clipboard.setPixmap so we can assert it was NOT called.
    cb = QApplication.clipboard()
    set_calls = []
    orig_set = cb.setPixmap
    monkeypatch.setattr(cb, 'setPixmap', lambda pix: set_calls.append(pix))

    win._copy_fft_time_image(mode='full')
    win._copy_fft_time_image(mode='main')

    # Two warning toasts (one per call); no clipboard mutation.
    assert any(level == 'warning' for _msg, level in captured)
    assert set_calls == []
    # Restore (defensive — qtbot teardown also handles this).
    monkeypatch.setattr(cb, 'setPixmap', orig_set)


def test_copy_fft_time_image_pushes_pixmap_when_has_result(qtbot, monkeypatch):
    """With a SpectrogramResult plotted, both modes must succeed:
    clipboard receives a non-null QPixmap, status bar shows the
    Chinese success message, and a success toast fires."""
    import numpy as np
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    result = SpectrogramResult(
        times=np.array([0.0, 0.1, 0.2]),
        frequencies=np.array([0.0, 50.0, 100.0]),
        amplitude=np.ones((3, 3), dtype=np.float32),
        params=SpectrogramParams(fs=200.0, nfft=8),
        channel_name='demo',
    )
    win.canvas_fft_time.plot_result(result, amplitude_mode='amplitude')
    assert win.canvas_fft_time.has_result()

    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )

    cb = QApplication.clipboard()
    pushed = []
    monkeypatch.setattr(cb, 'setPixmap', lambda pix: pushed.append(pix))

    # Mode='full' first.
    win._copy_fft_time_image(mode='full')
    assert pushed, "clipboard.setPixmap should have been called"
    assert not pushed[-1].isNull()
    assert "完整视图" in win.statusBar.currentMessage()
    assert any(level == 'success' and '完整视图' in msg for msg, level in captured)

    # Mode='main' next — clipboard receives a fresh pixmap.
    win._copy_fft_time_image(mode='main')
    assert len(pushed) == 2
    assert not pushed[-1].isNull()
    assert "主图" in win.statusBar.currentMessage()
    assert any(level == 'success' and '主图' in msg for msg, level in captured)


# ---------------------------------------------------------------------------
# FFT vs Time non-uniform UX (Plan Task 11)
# ---------------------------------------------------------------------------


def _stub_fft_time_signal(win, monkeypatch):
    """Wire ``_get_fft_time_signal`` + inspector params so do_fft_time
    can dispatch a worker without a real loaded file. Mirrors the
    pattern used by ``test_fft_time_failed_compute_keeps_old_chart``.
    """
    import numpy as np
    monkeypatch.setattr(
        win, '_get_fft_time_signal',
        lambda: ('f1', 'ch', np.linspace(0, 1, 32), np.ones(32), object()),
    )
    p = dict(
        fid='f1', channel='ch', fs=100.0, nfft=8, window='hanning',
        overlap=0.5, remove_mean=True, db_reference=1.0,
        amplitude_mode='amplitude', cmap='turbo', dynamic='80 dB',
        freq_auto=True, freq_min=0.0, freq_max=0.0,
    )
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'get_params', lambda: p)
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'compute_params', lambda: p)
    set_view_params(win, 'fft_time', p)
    monkeypatch.setattr(win.inspector.top, 'range_enabled', lambda: False)
    return p


class _NonUniformFakeFD:
    """Duck-typed FileData stand-in whose pre-flight predicate returns
    False until ``rebuild_time_axis`` is called.

    The 2026-04-30 UX contract auto-rebuilds the time axis (at the Fs field,
    segment-mean since 2026-12-05) instead of opening a blocking rebuild popover.
    """

    def __init__(self):
        import numpy as _np
        self.fs = 100.0
        nominal_dt = 1.0 / self.fs
        dts = _np.resize(_np.array([1.2 * nominal_dt, 0.8 * nominal_dt]), 31)
        self.time_array = _np.concatenate(([0.0], _np.cumsum(dts)))
        self.channel_units = {'ch': ''}
        self._uniform = False
        self.rebuilt_with = None

    def is_time_axis_uniform(self, tolerance=None):
        return self._uniform

    def suggested_fs_from_time_axis(self):
        return 100.0

    def rebuild_time_axis(self, new_fs):
        import numpy as _np
        self.fs = float(new_fs)
        self.rebuilt_with = float(new_fs)
        self.time_array = _np.arange(len(self.time_array), dtype=float) / self.fs
        self._uniform = True


def _stub_fft_time_signal_nonuniform(win, monkeypatch):
    """Variant of ``_stub_fft_time_signal`` that swaps the opaque
    ``object()`` fd for a duck-typed fake whose
    ``is_time_axis_uniform()`` returns False, so the new pre-flight
    path actually fires."""
    import numpy as np
    fake_fd = _NonUniformFakeFD()
    monkeypatch.setattr(
        win, '_get_fft_time_signal',
        lambda: (
            'f1', 'ch',
            np.asarray(fake_fd.time_array, dtype=float),
            np.ones(32),
            fake_fd,
        ),
    )
    p = dict(
        fid='f1', channel='ch', fs=100.0, nfft=8, window='hanning',
        overlap=0.5, remove_mean=True, db_reference=1.0,
        amplitude_mode='amplitude', cmap='turbo', dynamic='80 dB',
        freq_auto=True, freq_min=0.0, freq_max=0.0,
    )
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'get_params',
                        lambda: dict(p, fs=fake_fd.fs))
    monkeypatch.setattr(win.inspector.fft_time_ctx, 'compute_params',
                        lambda: dict(p, fs=fake_fd.fs))
    set_view_params(win, 'fft_time', dict(p, fs=fake_fd.fs))
    monkeypatch.setattr(win.inspector.top, 'range_enabled', lambda: False)
    return p, fake_fd


def test_fft_time_non_uniform_auto_rebuilds_locally(qtbot, monkeypatch):
    """Non-uniform single-file FFT-vs-Time should auto-rebuild and compute."""
    import numpy as np
    from mf4_analyzer.signal import spectrogram as spectrogram_mod
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)

    _, fake_fd = _stub_fft_time_signal_nonuniform(win, monkeypatch)

    good = SpectrogramResult(
        times=np.linspace(0.0, 1.0, 4),
        frequencies=np.linspace(0.0, 50.0, 3),
        amplitude=np.ones((3, 4), dtype=np.float32),
        params=SpectrogramParams(fs=100.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 4, 'hop': 4, 'freq_bins': 3},
    )
    compute_calls = {'n': 0}

    def fake_compute(*a, **kw):
        compute_calls['n'] += 1
        return good

    monkeypatch.setattr(
        spectrogram_mod.SpectrogramAnalyzer,
        'compute',
        staticmethod(fake_compute),
    )

    captured = []
    monkeypatch.setattr(
        win, 'toast',
        lambda msg, level='info': captured.append((msg, level)),
    )

    win.do_fft_time(force=True)
    qtbot.waitUntil(
        lambda: not win._analysis_jobs.is_running('fft_time'), timeout=10000
    )

    assert fake_fd.rebuilt_with is None
    assert fake_fd.is_time_axis_uniform() is False
    assert compute_calls['n'] == 1
    assert len(win.analysis_caches['fft_time']._store) == 1
    assert not any(level == 'warning' and '请重建' in msg for msg, level in captured)
    assert 'FFT vs Time 错误' not in win.statusBar.currentMessage()


def test_fft_time_non_uniform_auto_dispatches_worker_once(qtbot, monkeypatch):
    """Auto rebuild proceeds inline; there is no retry round-trip."""
    import numpy as np
    from mf4_analyzer.signal import spectrogram as spectrogram_mod
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    _, fake_fd = _stub_fft_time_signal_nonuniform(win, monkeypatch)

    good = SpectrogramResult(
        times=np.linspace(0.0, 1.0, 4),
        frequencies=np.linspace(0.0, 50.0, 3),
        amplitude=np.ones((3, 4), dtype=np.float32),
        params=SpectrogramParams(fs=100.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 4, 'hop': 4, 'freq_bins': 3},
    )
    call_state = {'compute_calls': 0}

    def fake_compute(*a, **kw):
        call_state['compute_calls'] += 1
        return good

    monkeypatch.setattr(
        spectrogram_mod.SpectrogramAnalyzer, 'compute', staticmethod(fake_compute)
    )

    monkeypatch.setattr(win, 'toast', lambda *a, **kw: None)

    invocations = {'count': 0}
    real_do = win.do_fft_time

    def counted_do(force=False):
        invocations['count'] += 1
        return real_do(force=force)

    monkeypatch.setattr(win, 'do_fft_time', counted_do)

    win.do_fft_time(force=False)
    qtbot.waitUntil(
        lambda: not win._analysis_jobs.is_running('fft_time'), timeout=10000
    )

    # Exactly one invocation (no retry in the T2 model).
    assert invocations['count'] == 1, \
        f'T2 contract: pre-flight proceeds in-line, no retry. got {invocations["count"]}'
    # Analyzer ran exactly once on the now-uniform axis.
    assert call_state['compute_calls'] == 1
    # Successful compute pushed exactly one result into the LRU.
    assert len(win.analysis_caches['fft_time']._store) == 1
    assert fake_fd.rebuilt_with is None


def test_fft_time_non_uniform_auto_rebuilds_at_the_fs_field_not_median_spacing(qtbot, monkeypatch):
    """The automatic rebuild analyses at the Fs field (seeded with the file's
    segment-mean estimate) and never re-estimates from the median interval
    (user decision 2026-12-05; spec 2026-12-05 sampling-rate estimate D3)."""
    import numpy as np
    from mf4_analyzer.signal import spectrogram as spectrogram_mod
    from mf4_analyzer.signal.spectrogram import SpectrogramParams, SpectrogramResult
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    _, fake_fd = _stub_fft_time_signal_nonuniform(win, monkeypatch)
    good = SpectrogramResult(
        times=np.linspace(0.0, 1.0, 4),
        frequencies=np.linspace(0.0, 50.0, 3),
        amplitude=np.ones((3, 4), dtype=np.float32),
        params=SpectrogramParams(fs=250.0, nfft=8),
        channel_name='ch',
        metadata={'frames': 4, 'hop': 4, 'freq_bins': 3},
    )
    seen = {}

    def fake_compute(signal, time, params, **kw):
        seen['fs'] = params.fs
        seen['dt'] = float(np.median(np.diff(time)))
        return good

    monkeypatch.setattr(
        spectrogram_mod.SpectrogramAnalyzer,
        'compute',
        staticmethod(fake_compute),
    )
    monkeypatch.setattr(win, 'toast', lambda *a, **kw: None)

    win.do_fft_time(force=True)
    qtbot.waitUntil(
        lambda: not win._analysis_jobs.is_running('fft_time'), timeout=10000
    )

    expected_fs = fake_fd.fs  # what the stubbed Fs field shows
    median_fs = 1.0 / np.median(np.diff(fake_fd.time_array))
    assert median_fs == pytest.approx(100.0 / 1.2)  # the retired rule
    assert fake_fd.rebuilt_with is None
    assert seen['fs'] == pytest.approx(expected_fs)
    assert seen['fs'] != pytest.approx(median_fs)
    assert seen['dt'] == pytest.approx(1.0 / expected_fs)


def _write_time_csv(path, time, values, *, extra=None):
    import csv

    channels = ["time", "sig"]
    rows = list(zip(time, values))
    if extra is not None:
        channels.append("out")
        rows = [
            (stamp, value, other)
            for (stamp, value), other in zip(rows, extra)
        ]
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(channels)
        for row in rows:
            writer.writerow([float(item) for item in row])


def test_nonuniform_analysis_keeps_plot_provenance_chip_hidden(qtbot, tmp_path):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    n = 64
    fs = 500.0
    nominal_dt = 1.0 / fs
    dts = np.resize(np.array([1.2 * nominal_dt, 0.8 * nominal_dt]), n - 1)
    jittered_time = np.concatenate(([0.0], np.cumsum(dts)))
    jittered = tmp_path / "jittered.csv"
    _write_time_csv(jittered, jittered_time, np.arange(n, dtype=float))
    uniform = tmp_path / "uniform.csv"
    _write_time_csv(
        uniform,
        np.arange(n, dtype=float) / fs,
        np.arange(n, dtype=float),
    )

    win = MainWindow()
    qtbot.addWidget(win)
    win._load_one(str(jittered))
    wait_for_imports(win)
    fd = next(iter(win.files.values()))
    assert fd.is_time_axis_uniform() is False
    assert win._check_uniform_or_prompt(fd, "fft") is True
    assert fd._time_source == "column"
    assert not fd.is_time_axis_uniform()
    chip = win.chart_stack._time_card._time_axis_chip
    assert chip.isHidden()

    win.close_all(force=True)
    win._load_one(str(uniform))
    wait_for_imports(win)
    fd2 = next(iter(win.files.values()))
    assert fd2.is_time_axis_uniform() is True
    win._check_uniform_or_prompt(fd2, "fft")
    assert win.chart_stack._time_card._time_axis_chip.isHidden()


def test_frf_analysis_keeps_plot_provenance_chip_hidden(qtbot, tmp_path):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    n = 2000
    fs = 1000.0
    time = np.arange(n, dtype=float) / fs
    jittered = time.copy()
    jittered[500:] += 0.1
    path = tmp_path / "frf_jitter.csv"
    _write_time_csv(
        path,
        jittered,
        np.sin(2 * np.pi * 20.0 * time),
        extra=2.0 * np.sin(2 * np.pi * 20.0 * time - 0.2),
    )

    win = MainWindow()
    qtbot.addWidget(win)
    win._load_one(str(path))
    wait_for_imports(win)
    fid = next(iter(win.files))
    fd = win.files[fid]
    fd._time_source = "column"
    original = fd.time_array.copy()
    manager = win.analysis_managers['frf']
    state = manager.get(manager.active)
    state.panes[0].input_source = (fid, 'sig')
    state.panes[0].output_source = (fid, 'out')
    prepared = win._frf_prepare_pair_samples(state, state.panes[0])
    assert prepared['time_axis']['scope'] == 'analysis'
    assert fd._time_source == "column"
    np.testing.assert_array_equal(fd.time_array, original)
    win._refresh_time_axis_provenance_chips()
    assert win.chart_stack._time_card._time_axis_chip.isHidden()


def test_fft_panel_keeps_signal_selection_across_channel_edit(
    qapp, qtbot, loaded_csv, tmp_path
):
    """B1: editing channels on one file must NOT reset the FFT panel's
    currently-selected signal back to index 0 (regression from
    commit 0132253 which patched xaxis + fft_time but missed FFT/Order)."""
    import numpy as np
    import pandas as pd
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    t2 = np.linspace(0, 1, 128)
    second = tmp_path / 'second.csv'
    pd.DataFrame({
        'time': t2,
        'pressure': 12.0 + 3.0 * np.sin(2 * np.pi * 4 * t2),
    }).to_csv(second, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([loaded_csv], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()
    with patch(
        'mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
        return_value=([str(second)], ""),
    ):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    # Resolve targets from the actual combo content — different builds
    # may apply different "signal vs metadata" filters; what matters is
    # that whatever the user picked from file B is preserved when an
    # unrelated file A is edited.
    fid_first = next(iter(w.files))
    fid_second = list(w.files.keys())[1]
    # Stage 1: analysis pickers use each section's own View attachments, not
    # the time View. Seed both analysis Views so file B is a candidate.
    for section in ("fft", "order"):
        w.analysis_managers[section].get(0).attached_file_ids = list(w.files)
    w._refresh_analysis_candidates()
    fft_combo = w.inspector.fft_ctx.combo_sig
    order_combo = w.inspector.order_ctx.combo_sig

    def _first_data_for_fid(combo, fid):
        for i in range(combo.count()):
            data = combo.itemData(i)
            if data is not None and data[0] == fid:
                return i, data
        return -1, None

    idx_fft, target_fft = _first_data_for_fid(fft_combo, fid_second)
    idx_order, target_order = _first_data_for_fid(order_combo, fid_second)
    assert idx_fft >= 0, "file B has no FFT signal candidate"
    assert idx_order >= 0, "file B has no Order signal candidate"
    w.toolbar._set_mode("fft")
    fft_combo.setCurrentIndex(idx_fft)
    w.toolbar._set_mode("order")
    order_combo.setCurrentIndex(idx_order)

    # Edit channels on file 1 — would have reset the dropdowns prior to fix.
    arr = np.arange(len(w.files[fid_first].data), dtype=float)
    w._apply_channel_edits(fid_first, {'derived': (arr, 'unit')}, set())
    qapp.processEvents()

    assert fft_combo.currentData() == target_fft, (
        "FFT panel signal selection was reset after editing an unrelated file"
    )
    assert order_combo.currentData() == target_order, (
        "Order panel signal selection was reset after editing an unrelated file"
    )


def test_safe_restore_primary_xlim_skips_when_only_tangent_overlap(qapp, qtbot):
    """B2: a captured window that only touches the new ax extent at a
    single point must fall back to autoscale, not lock onto a one-pixel
    slice. Strict ``<`` would let (5, 10) restore against an ax with
    autoscale extent (0, 5); ``<=`` correctly drops it."""
    from mf4_analyzer.ui.main_window import MainWindow

    class _FakeAx:
        def __init__(self, lo, hi):
            self._lo, self._hi = lo, hi
            self.applied = None

        def get_xlim(self):
            return (self._lo, self._hi)

        def set_xlim(self, lo, hi):
            self.applied = (lo, hi)

    w = MainWindow()
    qtbot.addWidget(w)

    ax = _FakeAx(0.0, 5.0)
    w.canvas_time._primary_xaxis_ax = ax  # type: ignore[attr-defined]
    # Captured window touches ax extent only at (5.0, 5.0) — zero
    # measure intersection; must skip restoration.
    w._safe_restore_primary_xlim((5.0, 10.0))
    assert ax.applied is None
    # Sanity: a real overlap still restores.
    ax.applied = None
    w._safe_restore_primary_xlim((1.0, 3.0))
    assert ax.applied == (1.0, 3.0)


def _left_axis_channel_name(canvas):
    """Return the channel NAME currently bound to the overlay left axis,
    i.e. the channel whose axis handle is axes_list[0]."""
    if not canvas.axes_list:
        return None
    left_handle = canvas.axes_list[0]
    for name, (handle, _line) in canvas._channel_lines.items():
        if handle is left_handle:
            return name
    return None


def test_overlay_set_primary_left_axis_reorders_and_preserves_xlim(
    qapp, qtbot, tmp_path
):
    """Task 3: right-click 设为左轴 on a channel makes it the overlay LEFT-axis
    channel. The chosen channel must end up bound to axes_list[0] and the
    current x-zoom window must be preserved across the rebuild."""
    import pytest
    import numpy as np
    import pandas as pd
    from PyQt5.QtCore import Qt
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    t = np.linspace(0.0, 1.0, 500)
    p = tmp_path / "three_ch.csv"
    pd.DataFrame({
        "time": t,
        "speed": 1000.0 * np.sin(2 * np.pi * 5 * t),
        "torque": 50.0 + 5.0 * np.cos(2 * np.pi * 3 * t),
        "pressure": 0.2 + 0.1 * np.sin(2 * np.pi * 7 * t),
    }).to_csv(p, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([str(p)], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    fi = w.channel_list._file_items[fid]
    w.channel_list._updating = True
    for i in range(fi.childCount()):
        fi.child(i).setCheckState(0, Qt.Checked)
    w.channel_list._updating = False
    w.channel_list.channels_changed.emit()
    qapp.processEvents()

    w.chart_stack.set_plot_mode('overlay')
    qapp.processEvents()
    w.plot_time()
    qapp.processEvents()
    assert w.canvas_time._overlay_mode is True

    # Default: the FIRST checked channel (speed) holds the left axis.
    assert _left_axis_channel_name(w.canvas_time).endswith("speed")

    # Zoom to a sub-window so we can assert it survives the reorder rebuild.
    t0, t1 = 0.2, 0.6
    primary = w.canvas_time._primary_xaxis_ax
    primary.set_xlim(t0, t1)
    qapp.processEvents()

    # User right-clicks 'pressure' and picks 设为左轴. The navigator emits
    # primary_channel_requested(fid, 'pressure'); main_window reorders and
    # replots preserving xlim.
    w.navigator.primary_channel_requested.emit(fid, 'pressure')
    qapp.processEvents()

    # pressure now owns the left axis.
    left_name = _left_axis_channel_name(w.canvas_time)
    assert left_name is not None and left_name.endswith("pressure"), (
        f"expected pressure on the left axis, got {left_name!r}"
    )
    # X window preserved across the reorder rebuild.
    new_primary = w.canvas_time._primary_xaxis_ax
    nlo, nhi = new_primary.get_xlim()
    assert nlo == pytest.approx(t0, abs=1e-6)
    assert nhi == pytest.approx(t1, abs=1e-6)


def test_overlay_primary_cleared_when_channel_unchecked(qapp, qtbot, tmp_path):
    """Task 3: an _overlay_primary that is no longer checked must be ignored
    so it does not force a hidden channel onto the left axis."""
    import numpy as np
    import pandas as pd
    from PyQt5.QtCore import Qt
    from unittest.mock import patch
    from mf4_analyzer.ui.main_window import MainWindow

    t = np.linspace(0.0, 1.0, 400)
    p = tmp_path / "three_ch2.csv"
    pd.DataFrame({
        "time": t,
        "speed": np.sin(2 * np.pi * 5 * t),
        "torque": np.cos(2 * np.pi * 3 * t),
        "pressure": 0.5 * t,
    }).to_csv(p, index=False)

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 800)
    w.show()
    qtbot.waitExposed(w)
    with patch('mf4_analyzer.ui.main_window.QFileDialog.getOpenFileNames',
               return_value=([str(p)], "")):
        w.load_files()
        wait_for_imports(w)
    qapp.processEvents()

    fid = next(iter(w.files))
    fi = w.channel_list._file_items[fid]

    def _set_checked(names):
        w.channel_list._updating = True
        for i in range(fi.childCount()):
            _, _fid, ch = fi.child(i).data(0, Qt.UserRole)
            fi.child(i).setCheckState(0, Qt.Checked if ch in names else Qt.Unchecked)
        w.channel_list._updating = False
        w.channel_list.channels_changed.emit()
        qapp.processEvents()

    _set_checked({"speed", "torque", "pressure"})
    w.chart_stack.set_plot_mode('overlay')
    qapp.processEvents()
    w.plot_time()
    qapp.processEvents()

    w.navigator.primary_channel_requested.emit(fid, 'pressure')
    qapp.processEvents()
    assert _left_axis_channel_name(w.canvas_time).endswith("pressure")

    # Uncheck pressure → it must not be forced onto the left axis. The
    # left axis falls back to the first remaining checked channel.
    _set_checked({"speed", "torque"})
    left_name = _left_axis_channel_name(w.canvas_time)
    assert left_name is not None and not left_name.endswith("pressure"), (
        f"unchecked primary must be ignored; got {left_name!r}"
    )


def test_alt_view_shortcut_switches_active_section(qapp, qtbot):
    """Alt+i view switching must drive the CURRENTLY shown section's view
    manager (fft/fft_time/order), not only the time section."""
    from mf4_analyzer.ui_kit import load_stylesheet
    # Installing the app QSS here is safe: conftest's _isolate_app_style
    # restores the application style/stylesheet after every test.
    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1400, 850)
    w.show()
    qtbot.waitExposed(w)
    qapp.processEvents()

    w._on_mode_changed("fft")
    qapp.processEvents()
    mgr = w.analysis_managers['fft']
    while len(mgr.views) < 2:
        mgr.new_view()
    mgr.set_active(0)
    qapp.processEvents()

    captured = []
    orig = w._on_analysis_switch

    def _spy(section, idx):
        captured.append((section, idx))
        return orig(section, idx)

    w._on_analysis_switch = _spy
    w._switch_view_for_active_section(1)   # what Alt+2 invokes
    assert ('fft', 1) in captured
    assert mgr.active == 1


# ---- Task 4: FFT dB reference render tests ----

def test_fft_amplitude_to_db_uses_reference():
    import numpy as np
    from mf4_analyzer.ui.main_window._fft_mixin import FFTMixin

    out = FFTMixin._amplitude_to_db(np.array([1.0, 10.0]), 1.0)
    np.testing.assert_allclose(out, np.array([0.0, 20.0]), atol=1e-6)


def test_fft_entry_from_cache_uses_db_reference(qtbot, monkeypatch, qapp):
    """dB-reference-defaults Task 6: the reference converting an entry now
    comes from the resolved ``db_reference_control`` (View mode + facts/
    catalog snapshot) -- NOT a monkeypatched ``current_params()`` dict value
    (that mechanism is what Task 6 replaces with per-entry resolution).
    Uses a Manual value DISTINCT from ``current_params()``'s stale
    ``db_reference`` key so a false pass (both happening to equal 1.0)
    cannot mask whether the new wiring is actually live."""
    import numpy as np
    import pytest
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    freq = np.array([10.0, 20.0])
    amp = np.array([1.0, 10.0])

    win.inspector.fft_ctx.db_reference_control.set_mode("manual")
    win.inspector.fft_ctx.db_reference_control.editor.setValue(2.0)

    monkeypatch.setattr(
        win.inspector.fft_ctx,
        "current_params",
        lambda: {"amp_y": "dB", "db_reference": 1.0},
    )
    monkeypatch.setattr(win, "_file_display_name", lambda fid: str(fid))
    monkeypatch.setattr(
        win,
        "_fft_trace_for_source",
        lambda fid, ch, time_range=None: (None, None),
    )

    entry = win._fft_entry_from_cache((freq, amp, None), "f1", "sig", "#2563eb")

    expected = 20 * np.log10(np.array([1.0, 10.0]) / 2.0)
    np.testing.assert_allclose(entry["amp"], expected, atol=1e-6)
    np.testing.assert_allclose(entry["amp_for_xlim"], amp)
    assert entry["db_reference_resolution"].value == pytest.approx(2.0)


def test_fft_cache_key_excludes_db_reference_display_only():
    """db_reference is display-only and must NOT affect the FFT compute cache key."""
    from mf4_analyzer.ui.main_window._fft_mixin import FFTMixin

    base = {
        "window": "hanning",
        "nfft_effective": 1024,
        "avg_mode": "单帧",
        "avg_overlap": 50,
        "weighting": "A",
    }
    k1 = FFTMixin._fft_compute_cache_params(dict(base, db_reference=1.0))
    k2 = FFTMixin._fft_compute_cache_params(dict(base, db_reference=2.0))
    assert k1 == k2


def test_fft_cache_key_includes_fs_single_frame():
    """Regression (问题①): the FFT line-chart compute key MUST include fs.

    In single-frame mode the resolved nfft is None (whole-segment), so a Fs
    change after a 重建时间轴 left every other keyed field identical and the
    key never changed → the chart hit the stale result computed at the OLD fs
    (wrong frequency axis + PSD scaling). fs is a real compute input
    (FFTAnalyzer.compute_fft(sig, fs, ...)), sourced from fd.fs, so it belongs
    in the key.
    """
    from mf4_analyzer.ui.main_window._fft_mixin import FFTMixin

    base = {
        "window": "hanning",
        "nfft": None,          # single-frame / whole-segment auto
        "nfft_mode": "auto",
        "avg_mode": "单帧",
        "avg_overlap": 50,
        "weighting": "None",
    }
    # Resolve at two different sample rates (same n_samples, same nfft=None).
    p_lo = FFTMixin._resolve_fft_effective_params(dict(base), 4096, 1000.0)
    p_hi = FFTMixin._resolve_fft_effective_params(dict(base), 4096, 2000.0)
    assert p_lo.get("nfft_effective") is None
    assert p_hi.get("nfft_effective") is None
    k_lo = FFTMixin._fft_compute_cache_params(p_lo)
    k_hi = FFTMixin._fft_compute_cache_params(p_hi)
    assert k_lo != k_hi, "single-frame FFT key did not change with fs"
    assert k_lo["fs"] == 1000.0
    assert k_hi["fs"] == 2000.0


def test_fft_cache_key_includes_fs_fixed_nfft():
    """fs also distinguishes fixed-NFFT keys (defensive: a fixed nfft + new fs
    still changes the frequency axis)."""
    from mf4_analyzer.ui.main_window._fft_mixin import FFTMixin

    base = {
        "window": "hanning",
        "nfft": 1024,
        "nfft_mode": "fixed",
        "avg_mode": "单帧",
        "avg_overlap": 50,
        "weighting": "None",
    }
    p_lo = FFTMixin._resolve_fft_effective_params(dict(base), 4096, 1000.0)
    p_hi = FFTMixin._resolve_fft_effective_params(dict(base), 4096, 2000.0)
    assert FFTMixin._fft_compute_cache_params(p_lo) != \
        FFTMixin._fft_compute_cache_params(p_hi)


# ---- Task 5: Order dB reference render tests ----

def test_order_db_display_uses_db_reference(qtbot, monkeypatch, qapp):
    import numpy as np
    from types import SimpleNamespace
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    captured = {}

    class Canvas:
        _amplitude_mode = None

        def plot_or_update_heatmap(self, **kwargs):
            captured.update(kwargs)

        def set_tick_density(self, *_args):
            pass

    result = SimpleNamespace(
        amplitude=np.array([[1.0, 10.0]], dtype=float),  # frames x orders
        times=np.array([0.5]),
        orders=np.array([1.0, 2.0]),
        params=SimpleNamespace(order_res=0.1),
        metadata={"coverage_start": 0.0, "coverage_end": 1.0},
    )
    monkeypatch.setattr(
        win.inspector.order_ctx,
        "current_params",
        lambda: {
            "amplitude_mode": "Amplitude dB",
            "db_reference": 1.0,
            "z_auto": False,
            "z_floor": -40.0,
            "z_ceiling": 20.0,
            "x_auto": True,
            "y_auto": True,
        },
    )
    monkeypatch.setattr(win.inspector.top, "tick_density", lambda: (10, 10))

    win._render_order_on(Canvas(), result)

    # Matrix should be pre-converted to dB: 20*log10([1,10]/1) = [0, 20]
    # The matrix is result.amplitude.T shape=(orders, frames)=(2, 1)
    np.testing.assert_allclose(
        captured["matrix"],
        np.array([[0.0], [20.0]]),
        atol=1e-6,
    )
    # Canvas receives amplitude_mode='amplitude' (canvas must NOT re-normalize)
    assert captured["amplitude_mode"] == "amplitude"
    # cbar_label must include dB reference
    assert "dB re 1" in captured["cbar_label"]


def test_order_cache_key_excludes_db_reference_display_only():
    """db_reference is display-only and must NOT affect the Order compute cache key."""
    from mf4_analyzer.ui.main_window._order_mixin import OrderMixin

    base = {
        "nfft": 1024,
        "max_order": 20,
        "order_res": 0.1,
        "time_res": 0.05,
        "samples_per_rev": 256,
        "rpm_factor": 1.0,
        "fs": 1000.0,
        "weighting": "A",
    }
    k1 = OrderMixin._order_compute_cache_params(dict(base, db_reference=1.0), ("f", "rpm"), None)
    k2 = OrderMixin._order_compute_cache_params(dict(base, db_reference=2.0), ("f", "rpm"), None)
    assert k1 == k2


def test_order_cache_key_includes_window():
    """问题⑨ (preventive): window IS a COTParams field consumed by compute
    (COTOrderAnalyzer builds the analysis window from it), so changing it must
    invalidate the Order compute cache key — otherwise a window change silently
    reuses a result built with the old window."""
    from mf4_analyzer.ui.main_window._order_mixin import OrderMixin

    base = {
        "nfft": 1024,
        "max_order": 20,
        "order_res": 0.1,
        "time_res": 0.05,
        "samples_per_rev": 256,
        "rpm_factor": 1.0,
        "fs": 1000.0,
        "weighting": "None",
    }
    k_hann = OrderMixin._order_compute_cache_params(
        dict(base, window="hanning"), ("f", "rpm"), None)
    k_flat = OrderMixin._order_compute_cache_params(
        dict(base, window="flattop"), ("f", "rpm"), None)
    assert k_hann != k_flat, "Order cache key did not change with window"
    assert k_hann["window"] == "hanning"
    assert k_flat["window"] == "flattop"


def test_fft_time_db_reference_change_triggers_cached_rerender(qapp, qtbot, monkeypatch):
    """FFT-vs-Time dB reference is display-only, but changing it must still
    re-render the current result from cache without forcing a recompute.

    The MainWindow wiring should redraw the accepted result with the new
    render-time reference without entering the compute command.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode("fft_time")
    calls = []

    state = win.analysis_managers["fft_time"].get(0)

    def record_redraw(section, target):
        calls.append((section, target.view_id))

    monkeypatch.setattr(win, "_render_analysis_view_from_cache", record_redraw)
    monkeypatch.setattr(win, "do_fft_time", lambda **kwargs: pytest.fail("display edit submitted compute"))

    win.inspector.fft_time_ctx.spin_db_ref.setValue(2.0)

    qtbot.waitUntil(lambda: bool(calls), timeout=1000)
    assert calls == [("fft_time", state.view_id)]


def test_fft_time_builtin_preset_does_not_schedule_dB_reference_rerender(
    qapp, qtbot, monkeypatch,
):
    """Preset application changes analysis controls but not the View-level
    dB reference, so it must not schedule the editor's display rerender path.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    calls = []
    monkeypatch.setattr(
        win, "do_fft_time", lambda force=False: calls.append(force),
    )
    ctx = win.inspector.fft_time_ctx
    ctx.db_reference_control.set_mode("manual")
    ctx.spin_db_ref.setValue(2.5e-6)
    qapp.processEvents()
    calls.clear()

    ctx.apply_builtin_preset("transient")
    qtbot.wait(50)

    assert calls == []


def test_fft_time_analysis_cache_key_excludes_db_reference_display_only(qapp, qtbot):
    """db_reference is display-only and must not affect the primary cache key."""

    win = MainWindow()
    qtbot.addWidget(win)

    base = {
        "fid": "f1",
        "channel": "sig",
        "time_range": (0.0, 1.0),
        "fs": 1000.0,
        "nfft_effective": 512,
        "window": "hanning",
        "overlap": 0.5,
        "remove_mean": True,
        "weighting": "A",
    }
    k1 = win._fft_time_analysis_cache_key(
        "f1", "sig", dict(base, db_reference=1.0), 0
    )
    k2 = win._fft_time_analysis_cache_key(
        "f1", "sig", dict(base, db_reference=2.0), 0
    )
    assert k1 == k2


def test_order_nfft_preview_wired_to_loaded_data(qapp, qtbot):
    """End-to-end: the order auto-NFFT header reflects loaded data, not 8192.

    Reproduces the reported trap — Fs=50 Hz, ~71 s, slow speed → only a few
    dozen revolutions. The naive blind preview shows 自动(8192); once the main
    window wires the revolution-count provider, the header (and the value COT
    actually computes) shrinks via the shared resolve_order_nfft.
    """
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    from mf4_analyzer.signal import resolve_order_nfft
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)

    fs = 50.0
    t = np.arange(3552, dtype=float) / fs        # ~71.0 s
    rpm = np.full(t.shape, 30.0)                  # 0.5 rev/s → ~35 revolutions
    sig = np.sin(2.0 * np.pi * 2.0 * t)
    w.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"torque": sig, "speed": rpm}),
        time_array=t,
        channel_units={"torque": "Nm", "speed": "rpm"},
        fs=fs,
    )
    octx = w.inspector.order_ctx
    octx.current_signal = lambda: ("f1", "torque")
    octx.current_rpm = lambda: ("f1", "speed")
    octx.set_fs(fs)
    octx.spin_samples_per_rev.setValue(512)
    octx.spin_order_res.setValue(0.10)

    # The main window must have installed a revolution-count provider.
    assert octx._auto_nfft_provider is not None

    revs = w._order_preview_revs()
    assert revs is not None
    assert 34.0 < revs < 36.0     # 0.5 rev/s over ~71 s

    n_angle = max(1, int(round(512 * revs)))
    expected = int(resolve_order_nfft(512, 0.10, n_angle, overlap=0.75))
    preview = octx._order_nfft_preview()
    assert preview == expected
    assert preview < 8192          # data-aware shrink vs the naive blind value
    assert f"{octx._AUTO_NFFT_LABEL}({expected})" in octx._order_summary_text()


def test_fft_time_nfft_preview_wired_to_loaded_data(qapp, qtbot):
    """End-to-end: FFT-vs-Time auto header tracks the loaded sample count."""
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    from mf4_analyzer.signal import resolve_auto_nfft
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)

    fs = 1000.0
    t = np.arange(3000, dtype=float) / fs
    sig = np.sin(2.0 * np.pi * 50.0 * t)
    w.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"sig": sig}),
        time_array=t,
        channel_units={"sig": ""},
        fs=fs,
    )
    ftx = w.inspector.fft_time_ctx
    ftx.current_signal = lambda: ("f1", "sig")
    ftx.combo_nfft.setCurrentText(ftx._AUTO_NFFT_LABEL)
    ftx.set_fs(fs)
    ftx._t_win_s = 1.5
    ftx.spin_overlap.setValue(50)

    assert ftx._auto_nfft_provider is not None
    assert w._fft_time_preview_n_samples() == 3000

    expected = resolve_auto_nfft(
        1000.0, 3000, 1.5, 0.5, purpose="fft_time",
    ).effective_nfft
    assert expected == 1024
    assert ftx._nfft_preview() == expected
    assert ftx._nfft_preview() != 4096
    assert f"{ftx._AUTO_NFFT_LABEL}({expected})" in ftx._tf_summary_text()


def test_fft_nfft_preview_wired_to_loaded_data(qapp, qtbot):
    """End-to-end: FFT single-frame auto header shows the whole-signal length."""
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)

    fs = 1000.0
    t = np.arange(3552, dtype=float) / fs
    sig = np.sin(2.0 * np.pi * 50.0 * t)
    w.files["f1"] = SimpleNamespace(
        data=pd.DataFrame({"sig": sig}),
        time_array=t,
        channel_units={"sig": ""},
        fs=fs,
    )
    fx = w.inspector.fft_ctx
    fx.current_signal = lambda: ("f1", "sig")
    fx.combo_nfft.setCurrentText(fx._AUTO_NFFT_LABEL)
    fx.combo_avg_mode.setCurrentText('单帧')
    fx.set_fs(fs)

    assert fx._auto_nfft_provider is not None
    assert w._fft_preview_n_samples() == 3552
    # 单帧 auto = whole-signal FFT → effective length is the data length.
    assert fx._fft_nfft_preview() == 3552
    assert f"{fx._AUTO_NFFT_LABEL}(3552)" in fx._fft_summary_text()


def test_fft_checked_channel_change_refreshes_auto_db_reference(qapp, qtbot):
    """回归：FFT 焦点源来自 navigator 勾选，但勾选走 ``_ch_changed``，其 FFT
    分支过去不触发 dB reference auto 重解析（代码自注 'Auto-resolve-on-
    selection-change is NOT yet wired'）。勾选一个 m/s² 通道后，Auto 模式的
    db_reference 控件应解析为 acceleration 1e-6，而不是停在勾选前被人为设定的
    哨兵值——证明勾选变化确实驱动了自动识别。"""
    import numpy as np
    import pandas as pd
    import pytest
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.linspace(0, 1.0, 256)
    df = pd.DataFrame({"Time": t, "ACC": np.sin(2 * np.pi * 10 * t)})
    w._register_file_data("acc.mf4", df, ["Time", "ACC"], {"ACC": "m/s^2"})
    fid = next(iter(w.files))
    # _register_file_data is only half of a load; _load_one runs the auto-attach
    # hook afterwards. Without it the file belongs to no View and no channel can
    # be checked, so the sentinel below would never be overwritten.
    w._on_source_load_finished([fid])

    w.toolbar.btn_mode_fft.click()
    # FFT View owns its own attachments; seed so the checked channel is in scope.
    w._attach_files_to_active_context([fid])
    ctx = w._analysis_ctx("fft")
    ctx.db_reference_control.set_mode("auto")
    # 哨兵：假装控件停在一个「旧」值，勾选若真触发 auto 会覆盖它
    editor = ctx.db_reference_control.editor
    editor.blockSignals(True)
    editor.setValue(0.5)
    editor.blockSignals(False)

    w.navigator.check_first_channel(fid)

    assert ctx.db_reference_control.mode() == "auto"
    assert editor.value() == pytest.approx(1e-6)


def test_entering_fft_mode_resolves_auto_db_reference_for_checked_channel(qapp, qtbot):
    """切入 FFT 并勾选通道后，Auto 的 dB reference 应按该通道解析。

    Stage 1：频谱 View 不继承时域勾选；进入 FFT 后需先加入文件再勾选。
    这条走真实事件链：navigator 勾选变化经 ``channels_changed`` ->
    ``window._ch_changed``（role == 'fft_sources' 分支，window.py 约 2735
    行）直接调用 ``_resolve_and_apply_db_reference('fft')`` —— 不手动重放
    ``_enter_fft_mode()``，勾选本身就该触发 Auto 解析。
    """
    import numpy as np
    import pandas as pd
    import pytest
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.linspace(0, 1.0, 256)
    df = pd.DataFrame({"Time": t, "ACC": np.sin(2 * np.pi * 10 * t)})
    w._register_file_data("acc.mf4", df, ["Time", "ACC"], {"ACC": "m/s^2"})
    fid = next(iter(w.files))
    w._on_source_load_finished([fid])

    ctx = w._analysis_ctx("fft")
    ctx.db_reference_control.set_mode("auto")
    editor = ctx.db_reference_control.editor
    editor.blockSignals(True)
    editor.setValue(0.5)
    editor.blockSignals(False)

    w.toolbar.btn_mode_fft.click()
    qtbot.wait(20)  # _enter_fft_mode 经 QTimer.singleShot(0) 延后一个事件循环
    w._attach_files_to_active_context([fid])
    w.navigator.check_first_channel(fid)

    assert ctx.db_reference_control.mode() == "auto"
    assert editor.value() == pytest.approx(1e-6)


def test_channel_reference_facts_canonicalizes_toolchain_unit(qapp, qtbot):
    """回归：工具链改写单位 U_Nm / U_degYsec 直接进 facts 会落 generic 且标签
    印乱码。facts 边界应还原为干净单位（Nm / deg/sec）用于匹配与显示。"""
    import numpy as np
    import pandas as pd
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    t = np.linspace(0, 1.0, 32)
    df = pd.DataFrame({"Time": t, "TQ": np.sin(t), "SPD": np.cos(t)})
    w._register_file_data(
        "x.mf4", df, ["Time", "TQ", "SPD"], {"TQ": "U_Nm", "SPD": "U_degYsec"})
    fid = next(iter(w.files))
    assert w._channel_reference_facts(fid, "TQ").unit == "Nm"
    assert w._channel_reference_facts(fid, "SPD").unit == "deg/sec"


def test_f8_view_split_skips_time_projection_outside_time_mode(qapp, qtbot):
    """F8: analysis-mode split must not project time View controls."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode("fft")
    qtbot.wait(10)
    calls = []
    orig = win._project_view_controls

    def _spy(idx):
        calls.append((idx, win.chart_stack.current_mode()))
        return orig(idx)

    win._project_view_controls = _spy
    win._on_view_split(None)
    assert calls == []

    win.view_manager.new_view()
    win._on_view_split(1)
    assert calls == []


def test_f8_render_view_finally_skips_projection_outside_time_mode(
    qapp, qtbot, monkeypatch
):
    """F8: `_render_view_to_canvas` finally must not project in analysis mode."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode("fft")
    qtbot.wait(10)
    calls = []
    orig = win._project_view_controls

    def _spy(idx):
        calls.append(idx)
        return orig(idx)

    win._project_view_controls = _spy
    monkeypatch.setattr(
        win._view_bridge,
        "apply_controls_from_state",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        win,
        "_plot_time_on_canvas",
        lambda *a, **k: True,
    )
    win._view_focus.focused = 0
    win._render_view_to_canvas(0, win.canvas_time, update_primary_ui=False)
    assert calls == []


def test_f10_view_rename_refreshes_navigator_empty_state(qapp, qtbot):
    """F10: renaming the active View updates empty-state copy immediately."""
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    cl = win.navigator.channel_list

    win.toolbar._set_mode("time")
    qtbot.wait(10)
    win._on_time_view_rename(0, "巡航工况")
    qtbot.wait(10)
    assert "时域 · 巡航工况" in cl.empty_state.text()
    assert cl._empty_view_name == "巡航工况"

    win.toolbar._set_mode("fft")
    qtbot.wait(10)
    win._on_analysis_view_rename("fft", 0, "噪声谱")
    qtbot.wait(10)
    assert "频谱 · 噪声谱" in cl.empty_state.text()
    assert cl._empty_view_name == "噪声谱"


def test_close_all_clears_wwt_record_tree_without_waiting_for_plot(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests._helpers import wwt_factory as wwt
    from tests._helpers.wwt_record_tree import record_binding_count

    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(win._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    path = wwt.measurement_plus_record_only_tolerance(path=tmp_path / "tol.wwt")
    win._load_one(str(path))
    wait_for_imports(win)
    qapp.processEvents()
    sync = getattr(win, "_sync_record_curve_tree", None)
    if callable(sync):
        sync()
        qapp.processEvents()
    rows_before = record_binding_count(win.navigator)
    assert rows_before == 1
    state = win.view_manager.get(win.view_manager.active)
    assert any(b.y_ref.kind == "wwt_record" for b in state.curve_bindings)
    win.close_all(force=True)
    qapp.processEvents()
    assert win.files == {}
    for view in win.view_manager.views:
        assert list(view.curve_bindings) == []
        assert list(getattr(view, "hidden_curve_binding_ids", []) or []) == []
    assert record_binding_count(win.navigator) == 0
    assert win.canvas_time.axes_list == []
    assert win.canvas_time._channel_lines == {}


def test_close_single_wwt_source_filters_all_time_views_and_keeps_sibling(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from tests._helpers import wwt_factory as wwt
    from tests._helpers.wwt_record_tree import record_binding_count, record_binding_roles

    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(win._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    monkeypatch.setattr(win, "plot_time", lambda *_a, **_k: None)
    path = wwt.two_zeit_cohorts_record_only_on_owner_a(tmp_path / "split.wwt")
    win._load_one(str(path))
    wait_for_imports(win)
    qapp.processEvents()
    fids = list(win.files)
    assert len(fids) == 2
    view_ids_before = [view.view_id for view in win.view_manager.views]
    owner_fid = None
    for state in win.view_manager.views:
        for binding in state.curve_bindings:
            if binding.y_ref.kind == "wwt_record":
                owner_fid = binding.y_ref.fid
                break
    assert owner_fid in fids
    sibling = next(fid for fid in fids if fid != owner_fid)
    win.view_manager.duplicate(win.view_manager.active)
    qapp.processEvents()
    sync = getattr(win, "_sync_record_curve_tree", None)
    if callable(sync):
        sync()
        qapp.processEvents()
    assert record_binding_count(win.navigator) == 1
    win._close(owner_fid, force=True)
    qapp.processEvents()
    assert owner_fid not in win.files
    assert sibling in win.files
    remaining_ids = [view.view_id for view in win.view_manager.views]
    assert set(view_ids_before).issubset(set(remaining_ids))
    for state in win.view_manager.views:
        assert all(b.y_ref.fid != owner_fid for b in state.curve_bindings)
        assert owner_fid not in state.attached_file_ids
    if callable(sync):
        sync()
        qapp.processEvents()
    assert record_binding_count(win.navigator) == 0
    assert all(role[3] != owner_fid for role in record_binding_roles(win.navigator))


def test_fft_time_budget_skip_validates_in_worker_and_keeps_picture(qtbot, monkeypatch):
    import threading
    import numpy as np
    import mf4_analyzer.spectrogram_resources as resources
    from mf4_analyzer.signal.spectrogram import SpectrogramAnalyzer, SpectrogramParams

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode('fft_time')
    fs = 100.0
    time = np.arange(32) / fs
    signal = np.sin(12 * time)
    params = dict(_fft_time_base_params(), fs=fs, nfft=8, nfft_mode='fixed', overlap=.5)
    seed = SpectrogramAnalyzer.compute(signal, time, SpectrogramParams(fs, 8, overlap=.5), 'ch')
    win.canvas_fft_time.plot_result(seed, amplitude_mode='amplitude')
    monkeypatch.setattr(win, '_get_fft_time_signal',
                        lambda **_: ('f1', 'ch', time, signal, object()))
    set_view_params(win, 'fft_time', params)
    monkeypatch.setattr(win.inspector.top, 'range_enabled', lambda: False)
    notices = []
    monkeypatch.setattr(win, 'toast', lambda message, level: notices.append((message, level)))
    calls = []
    validation_threads = []
    compute = SpectrogramAnalyzer.compute
    validate = SpectrogramAnalyzer.validate_inputs

    def counted(*args, **kwargs):
        calls.append(kwargs['max_amplitude_bytes'])
        return compute(*args, **kwargs)

    def counted_validation(*args, **kwargs):
        validation_threads.append(threading.get_ident())
        return validate(*args, **kwargs)

    monkeypatch.setattr(SpectrogramAnalyzer, 'compute', staticmethod(counted))
    monkeypatch.setattr(SpectrogramAnalyzer, 'validate_inputs', staticmethod(counted_validation))
    monkeypatch.setattr(resources, 'available_memory_bytes', lambda: 0)

    win.do_fft_time(force=True)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy('fft_time'), timeout=5000)

    assert calls == []
    assert len(validation_threads) == 1
    assert validation_threads[0] != threading.get_ident()
    assert len(resources.spectrogram_resources._active) == 0
    assert win._analysis_jobs.progress_token('fft_time') is None
    assert win.canvas_fft_time._result is seed
    assert 'MiB' in win.inspector.fft_time_ctx.lbl_budget.text()
    assert any(level == 'warning' and 'Inspector' in message for message, level in notices)

    monkeypatch.setattr(resources, 'available_memory_bytes', lambda: 8 * 1024**3)
    win.do_fft_time(force=True)
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy('fft_time'), timeout=5000)
    assert calls == [128 * 1024**2]
    assert win._analysis_jobs.progress_token('fft_time') is None


def test_fft_time_display_budget_keeps_existing_matrix(qtbot, monkeypatch):
    import numpy as np
    import mf4_analyzer.spectrogram_resources as resources
    from mf4_analyzer.signal.spectrogram import SpectrogramAnalyzer, SpectrogramParams

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode('fft_time')
    time = np.arange(32) / 100
    params = SpectrogramParams(100, 8, overlap=.5)
    result = SpectrogramAnalyzer.compute(np.sin(12 * time), time, params, 'ch')
    canvas = win.canvas_fft_time
    canvas.plot_result(result, amplitude_mode='amplitude')
    original = canvas._matrix_disp
    monkeypatch.setattr(resources, 'available_memory_bytes', lambda: 0)
    display = dict(win.inspector.fft_time_ctx.get_params(), amplitude_mode='amplitude_db')
    win._analysis_state_for_dispatch('fft_time').params = display

    rendered = win._render_fft_time_on(canvas, result, display)

    assert rendered is False
    assert canvas._matrix_disp is original
    assert canvas._db_cache is None
    assert '重绘预计新增' in win.inspector.fft_time_ctx.lbl_budget.text()
