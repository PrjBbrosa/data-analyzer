"""Discrete AA settles once, after a page-transition hold is released."""

import numpy as np
import pytest

from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas


@pytest.mark.parametrize("redirect", [False, True])
def test_retained_heatmap_hold_drops_existing_aa_and_settles_once(qapp, qtbot, redirect):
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
