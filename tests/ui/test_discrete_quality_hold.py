"""Discrete AA settles once, after a page-transition hold is released."""

import numpy as np
import pytest

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


def _settled_slice(qtbot):
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas

    canvas = PgHeatmapCanvas(with_slice=True)
    qtbot.addWidget(canvas)
    canvas.resize(800, 600)
    canvas.show()
    canvas.plot_or_update_heatmap(
        matrix=np.tile(np.linspace(0.0, 1.0, 128)[:, None], (1, 8)),
        x_extent=(0.0, 7.0), y_extent=(0.0, 127.0),
        x_label="Time", y_label="Frequency", amplitude_mode="amplitude",
    )
    canvas._seed_slice()
    qtbot.waitUntil(lambda: canvas._slice_aa_on)
    return canvas


@pytest.mark.parametrize("redirect", [False, True])
def test_retained_heatmap_hold_drops_existing_aa_and_settles_once(qapp, qtbot, redirect):
    canvas = _settled_slice(qtbot)
    first, second = object(), object()
    canvas.hold_discrete_quality(first)
    assert not canvas._slice_aa_on
    assert not canvas._slice_curve.opts["antialias"]
    assert not canvas._slice_curve.curve.opts["antialias"]
    canvas.schedule_idle_quality()
    canvas.try_enable_idle_quality()
    qapp.processEvents()
    assert not canvas._slice_aa_on
    assert not canvas._slice_aa_idle_timer.isActive()
    assert canvas._slice_aa_idle_timer.interval() == 150
    token = first
    if redirect:
        canvas.hold_discrete_quality(second)
        canvas.release_discrete_quality(first)
        qapp.processEvents()
        assert not canvas._slice_aa_on
        token = second
    timer = canvas._slice._slice_discrete_aa_timer
    with qtbot.waitSignal(timer.timeout):
        canvas.release_discrete_quality(token)
    assert canvas._slice_aa_on
    assert canvas._slice_curve.curve.opts["antialias"]
    canvas.release_discrete_quality(token)
    assert not timer.isActive()


def _entry():
    freq = np.linspace(0, 500, 256)
    amp = np.exp(-((freq - 120) / 15.0) ** 2)
    time = np.linspace(0, 1.0, 1000)
    signal = np.sin(2 * np.pi * 12.0 * time)
    return {
        "label": "f1",
        "color": "#2563eb",
        "freq": freq,
        "amp": amp,
        "time": time,
        "signal": signal,
    }


def test_time_domain_hold_defers_discrete_settle_until_release(qapp):
    canvas = TimeDomainCanvasPG()
    try:
        token = object()
        canvas.hold_discrete_quality(token)
        canvas._quality.settle_after_discrete_render()
        assert canvas._quality.discrete_timer.isActive() is False
        assert canvas._quality.timer.interval() == 150
        assert canvas._quality._discrete_quality_deferred is True
        qapp.processEvents()
        assert canvas._quality.aa_on is False

        canvas.release_discrete_quality(token)
        assert canvas._quality.discrete_timer.isActive() is True
        canvas.release_discrete_quality(token)
        assert canvas._quality._discrete_quality_hold is None
    finally:
        canvas.deleteLater()
        qapp.processEvents()


def test_line_canvas_hold_keeps_aa_off_until_release(qapp):
    canvas = PgLineCanvas()
    try:
        canvas.resize(640, 480)
        canvas.show()
        qapp.processEvents()
        token = object()
        canvas.hold_discrete_quality(token)
        canvas.plot_spectra(
            [_entry()], xlim=(0.0, 500.0), amp_label="Amplitude", title="FFT",
        )
        qapp.processEvents()
        assert canvas._aa_on is False
        assert canvas._discrete_aa_timer.isActive() is False
        assert canvas._aa_idle_timer.interval() == 150
        assert canvas._discrete_quality_deferred is True

        canvas.release_discrete_quality(token)
        assert canvas._discrete_aa_timer.isActive() is True
        qapp.processEvents()
        assert canvas._aa_on is True
        assert canvas._discrete_aa_timer.isActive() is False
    finally:
        canvas.deleteLater()
        qapp.processEvents()


def test_redirect_keeps_only_the_latest_hold(qapp):
    canvas = PgLineCanvas()
    try:
        canvas.resize(640, 480)
        canvas.show()
        qapp.processEvents()
        first = object()
        second = object()
        canvas.hold_discrete_quality(first)
        canvas.plot_spectra(
            [_entry()], xlim=(0.0, 500.0), amp_label="Amplitude", title="FFT",
        )
        canvas.release_discrete_quality(first)
        canvas.hold_discrete_quality(second)
        qapp.processEvents()
        assert canvas._aa_on is False
        assert canvas._discrete_aa_timer.isActive() is False
        canvas.release_discrete_quality(second)
        assert canvas._discrete_aa_timer.isActive() is True
    finally:
        canvas.deleteLater()
        qapp.processEvents()


def test_motion_off_still_arms_discrete_timer_immediately(qapp):
    canvas = PgLineCanvas()
    try:
        canvas.resize(640, 480)
        canvas.show()
        qapp.processEvents()
        canvas.plot_spectra(
            [_entry()], xlim=(0.0, 500.0), amp_label="Amplitude", title="FFT",
        )
        assert canvas._discrete_aa_timer.isActive() is True
        assert canvas._aa_on is False
    finally:
        canvas.deleteLater()
        qapp.processEvents()


def test_chart_stack_hold_follows_transition_token(qapp):
    from mf4_analyzer.ui.chart_stack.stack import ChartStack

    stack = ChartStack()
    try:
        calls = []

        class _Canvas:
            def hold_discrete_quality(self, token):
                calls.append(("hold", token))

            def release_discrete_quality(self, token):
                calls.append(("release", token))

        fake = _Canvas()
        stack._transition_target_canvases = lambda section: (fake,)
        token = object()
        stack._hold_discrete_quality(token, "fft")
        assert calls == [("hold", token)]
        stack._release_discrete_quality_hold()
        assert calls == [("hold", token), ("release", token)]
        stack._release_discrete_quality_hold()
        assert calls == [("hold", token), ("release", token)]
    finally:
        stack.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize("case", ["error", "redirect", "return", "same", "off"])
def test_departure_capture_respects_existing_slice_hold(qtbot, qapp, monkeypatch, case):
    from mf4_analyzer.ui.chart_stack.stack import ChartStack
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_OFF

    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.set_page_transition_enabled_sections(("time", "fft_time", "fft"))
    stack.set_page_transition_motion_policy(POLICY_OFF if case == "off" else POLICY_LIGHT)
    stack.resize(1200, 700)
    stack.show()
    page = stack.ensure_analysis_page_ready("fft_time")
    # MainWindow normally bypasses fades for a split. Exercise both panes at
    # the stack boundary to prove an exception cannot strand a partial hold.
    if case == "error":
        page.enter_split()
    stack.set_mode("fft_time")
    canvases = [page.pane_canvas(i) for i in range(page.pane_count())]
    for canvas in canvases:
        canvas.plot_or_update_heatmap(
            matrix=np.tile(np.linspace(0.0, 1.0, 128)[:, None], (1, 8)),
            x_extent=(0.0, 7.0), y_extent=(0.0, 127.0),
            x_label="Time", y_label="Frequency", amplitude_mode="amplitude",
        )
        canvas._seed_slice()

    def settled():
        return all(c._slice_curve.curve.opts["antialias"] for c in canvases)

    qtbot.waitUntil(settled, timeout=2000)
    prior = None
    timer = canvases[0]._slice._slice_discrete_aa_timer
    fired = []

    def on_settle():
        fired.append(True)

    timer.timeout.connect(on_settle)
    if case in ("redirect", "return"):
        prior = stack.begin_page_transition(
            source_section="time", target_section="fft_time",
            source_view_id="a", target_view_id="b",
        )
        assert prior is not None
        assert not settled()
    controller = stack.page_transition()
    original = controller.capture_local_endpoint
    captures = []

    def capture(widget):
        captures.append([c._slice._slice_discrete_quality_hold for c in canvases])
        if case == "error":
            assert all(not c._slice_curve.curve.opts["antialias"] for c in canvases)
            raise RuntimeError("failed capture")
        return original(widget)

    monkeypatch.setattr(controller, "capture_local_endpoint", capture)
    target = {"same": "fft_time", "redirect": "fft"}.get(case, "time")

    def depart():
        return stack.begin_page_transition(
            source_section="fft_time", target_section=target,
            source_view_id="b", target_view_id="c",
        )

    if case == "error":
        with pytest.raises(RuntimeError, match="failed capture"):
            depart()
        assert len(captures) == 1
    else:
        token = depart()
        if case == "off":
            assert token is None and not captures
        else:
            assert token is not None and captures == [[prior]]
        stack.cancel_page_transition("test-cleanup")
    qtbot.waitUntil(settled, timeout=2000)
    qapp.processEvents()
    assert all(c._slice._slice_discrete_quality_hold is None for c in canvases)
    assert len(fired) == (0 if case == "off" else 1)


def _retained_canvas(qtbot, section):
    if section == 'frf':
        from .test_frf_canvas import _settled_frf_canvas
        canvas = _settled_frf_canvas(qtbot, 2049, "clean")
    else:
        canvas = PgLineCanvas() if section == 'fft' else TimeDomainCanvasPG()
        qtbot.addWidget(canvas)
        canvas.resize(800, 600)
        canvas.show()
        entry = _entry()
        if section == "fft":
            canvas.plot_spectra([entry], xlim=(0., 500.), amp_label="A", title="FFT")
        else:
            canvas.plot_channels([("a", True, entry["time"], entry["signal"],
                                   "#1769e0", "u", "fid-1")])
            canvas.settle_view_restore()
            quality = canvas._quality
            qtbot.waitUntil(lambda: quality.aa_on)
            quality.disable_interactive_quality()
            quality.try_enable_idle_quality()
            curve = canvas._channel_lines["a"][1].plot_data_item.curve
            return canvas, quality.latch, curve, quality.timer, quality.discrete_timer
    qtbot.waitUntil(lambda: canvas._aa_on)
    curve = next(iter(canvas._interactive_curves()))
    return canvas, canvas._aa_latch, curve, canvas._aa_idle_timer, canvas._discrete_aa_timer


@pytest.mark.parametrize("section", ["time", "fft", "frf"])
def test_held_canvas_cannot_upgrade_before_release_or_shorten_idle(qtbot, section):
    canvas, latch, curve, idle, discrete = _retained_canvas(qtbot, section)
    token = object()
    canvas.hold_discrete_quality(token)
    canvas.disable_interactive_quality()
    with qtbot.waitSignal(idle.timeout):
        canvas.schedule_idle_quality()
    assert not curve.opts["antialias"]
    assert not discrete.isActive()
    canvas.release_discrete_quality(object())
    assert not discrete.isActive()
    assert canvas.section_quality_pending()
    with qtbot.waitSignal(discrete.timeout):
        canvas.release_discrete_quality(token)
        assert canvas.section_quality_pending()
    assert not canvas.section_quality_pending()
    assert curve.opts["antialias"]
    canvas.hold_discrete_quality(token)
    canvas.disable_interactive_quality()
    canvas.schedule_idle_quality()
    canvas.release_discrete_quality(token)
    assert idle.interval() == 150 and idle.isActive()
    assert discrete.interval() == 0 and not discrete.isActive()
    assert canvas.section_quality_pending()
    with qtbot.waitSignal(idle.timeout):
        pass
    assert not canvas.section_quality_pending()


@pytest.mark.parametrize("section", ["time", "fft", "frf"])
@pytest.mark.parametrize("measured_ms", [4., 180.])
def test_hold_of_retained_page_respects_first_paint_cost(qtbot, section, measured_ms):
    canvas, latch, curve, idle, discrete = _retained_canvas(qtbot, section)
    assert curve.opts["antialias"]
    assert latch.memo_key is not None
    latch.open(latch.signature, latch.memo_key)
    latch.note_frame(measured_ms)
    token = object()
    canvas.hold_discrete_quality(token)
    canvas.hold_discrete_quality(token)
    assert bool(curve.opts["antialias"]) == (measured_ms == 4.)
    canvas.release_discrete_quality(token)
    assert discrete.isActive() == (measured_ms == 180.)
    qtbot.waitUntil(lambda: bool(curve.opts["antialias"]))


@pytest.mark.parametrize("during_hold", [True, False])
def test_slice_hold_does_not_shorten_a_real_gesture(qtbot, during_hold):
    canvas = _settled_slice(qtbot)
    token = object()
    if during_hold:
        canvas.hold_discrete_quality(token)
    view = canvas._slice_plot.vb
    view.sigRangeChangedManually.emit(view.state["mouseEnabled"])
    if not during_hold:
        canvas.hold_discrete_quality(token)
    canvas.release_discrete_quality(token)
    assert not canvas._slice._slice_discrete_aa_timer.isActive()
    assert canvas._slice_aa_idle_timer.isActive()
    assert canvas._slice_aa_idle_timer.interval() == 150
    assert canvas.section_quality_pending()
    qtbot.waitUntil(lambda: canvas._slice_curve.curve.opts["antialias"])
    assert not canvas.section_quality_pending()


def test_retained_split_fft_does_not_reset_first_frame_allowance(qtbot):
    canvas, latch, curve, idle, discrete = _retained_canvas(qtbot, 'fft')
    canvas.remember_fft_picture(object(), reveal=object())
    epoch = latch.open(latch.signature, latch.memo_key)
    canvas._note_aa_frame(650.)
    assert latch.session_open
    token = object()
    canvas.hold_discrete_quality(token)
    canvas.begin_section_reveal()
    canvas._section_reveal_painted(canvas._section_reveal_paint_token())
    canvas.release_discrete_quality(token)
    # Simulate the next timer decision without allowing incidental paint.
    canvas._enable_idle_quality()
    assert curve.opts["antialias"]
    canvas._note_aa_frame(650.)
    assert latch.reason == ("steady-aa-ema", 650.)
    assert latch.blocked(canvas._spectrum_view_signature())
    assert latch.epoch == epoch
