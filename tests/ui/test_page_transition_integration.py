"""ChartStack's local page-transition bridge contracts.

The compositor itself is covered by ``test_page_transition.py``.  These tests
exercise the explicitly requested compositor. Its target snapshot must follow
a natural paint, outside the paint callback. Ordinary View navigation must
leave the compositor idle.
"""
from __future__ import annotations
from tests._helpers.import_tasks import wait_for_imports

import pytest

from PyQt5.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

from mf4_analyzer.ui.chart_stack import ChartStack
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_OFF, duration_ms


class _NaturalPaintFence(QObject):
    """A deterministic canvas-side natural-paint acknowledgement seam."""

    presentation_paint_acknowledged = pyqtSignal(object)
    presentation_content_invalidated = pyqtSignal()

    def __init__(self, *, accepts_request=True) -> None:
        super().__init__()
        self.accepts_request = accepts_request
        self.requests = []

    def request_presentation_paint_ack(self, request_id) -> bool:
        self.requests.append(request_id)
        return self.accepts_request

    def acknowledge(self, request_id=None) -> None:
        self.presentation_paint_acknowledged.emit(
            self.requests[-1] if request_id is None else request_id,
        )


class _LiveTarget(QWidget):
    """A real QWidget target: natural paint admits the fade, later paints must not cancel it."""

    presentation_paint_acknowledged = pyqtSignal(object)
    presentation_content_invalidated = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.requests = []
        self.paints = 0
        self._pending = None
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

    def request_presentation_paint_ack(self, request_id) -> bool:
        self.requests.append(request_id)
        self._pending = request_id
        self.update()
        return True

    def paintEvent(self, event):  # noqa: N802 - Qt callback spelling
        self.paints += 1
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor("#20a060"))
        finally:
            painter.end()
        pending = self._pending
        if pending is not None:
            self._pending = None
            self.presentation_paint_acknowledged.emit(pending)


def _stack(qtbot) -> ChartStack:
    chart_stack = ChartStack()
    qtbot.addWidget(chart_stack)
    chart_stack.resize(900, 560)
    chart_stack.show()
    qtbot.waitExposed(chart_stack)
    return chart_stack


def _frame(widget, color: str) -> QPixmap:
    pixmap = QPixmap(max(1, widget.width()), max(1, widget.height()))
    pixmap.fill(QColor(color))
    return pixmap


def _install_endpoint_spy(monkeypatch, chart_stack):
    controller = chart_stack.page_transition()
    calls = []

    def _capture(widget, *, exclude_overlay=False):
        calls.append((widget, exclude_overlay, controller._overlay.isVisible()))
        return _frame(widget, "#204080" if not exclude_overlay else "#d08020")

    monkeypatch.setattr(controller, "capture_local_endpoint", _capture)
    return calls


def _begin_light_transition(chart_stack, monkeypatch):
    chart_stack.set_page_transition_motion_policy(POLICY_LIGHT)
    chart_stack.set_page_transition_enabled_sections(("time", "fft"))
    calls = _install_endpoint_spy(monkeypatch, chart_stack)
    token = chart_stack.begin_page_transition(
        source_section="time",
        source_view_id="view-A",
        target_section="fft",
        target_view_id="view-B",
        pane_signature=("single",),
    )
    assert token is not None
    return token, calls


def _plot_surface_image_bytes(chart_stack) -> int:
    rect = chart_stack.page_transition_plot_surface_rect()
    return max(0, rect.width()) * max(0, rect.height()) * 4


def test_policy_off_does_not_capture_or_open_a_transition_session(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    chart_stack.set_page_transition_motion_policy(POLICY_OFF)
    calls = _install_endpoint_spy(monkeypatch, chart_stack)

    token = chart_stack.begin_page_transition(
        source_section="time",
        source_view_id="view-A",
        target_section="fft",
        target_view_id="view-B",
    )

    assert token is None
    assert calls == []
    assert not chart_stack.page_transition().is_pending()
    assert chart_stack.page_transition().image_bytes() == 0


def test_measured_policy_does_not_enable_an_unadmitted_section(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    chart_stack.set_page_transition_motion_policy(POLICY_LIGHT)
    chart_stack.set_page_transition_enabled_sections(("time",))
    calls = _install_endpoint_spy(monkeypatch, chart_stack)

    token = chart_stack.begin_page_transition(
        source_section="fft",
        source_view_id="view-A",
        target_section="fft",
        target_view_id="view-B",
    )

    assert token is None
    assert calls == []
    assert chart_stack.page_transition().image_bytes() == 0


@pytest.mark.parametrize("source,target", [("time", "fft"), ("fft_time", "order"), ("order", "fft_time")])
def test_section_switch_keeps_outgoing_cover_above_new_stacked_page(qtbot, monkeypatch, source, target):
    chart_stack = _stack(qtbot)
    chart_stack.set_mode(source)
    QApplication.processEvents()
    chart_stack.set_page_transition_motion_policy(POLICY_LIGHT)
    chart_stack.set_page_transition_enabled_sections((source, target))
    _install_endpoint_spy(monkeypatch, chart_stack)
    token = chart_stack.begin_page_transition(
        source_section=source, source_view_id="view-A",
        target_section=target, target_view_id="view-B",
    )
    assert token is not None
    controller = chart_stack.page_transition()
    chart_stack.set_mode(target)
    # QStackedLayout raises the incoming page. It must not expose B before
    # the target paint fence/capture have admitted the A -> B animation. Check
    # BEFORE pumping events: deferred pin reflow used to conceal this defect.
    for process_events in (False, True):
        if process_events:
            QApplication.processEvents()
        center = controller._overlay.geometry().center()
        visible = chart_stack.stack.grab().toImage()
        dpr = visible.devicePixelRatio()
        assert visible.pixelColor(round(center.x() * dpr), round(center.y() * dpr)) == QColor("#204080")
    assert not controller.is_active()
    assert token == chart_stack._page_transition_target
    controller.cancel("stacking-probe-complete")


def test_light_transition_waits_for_natural_paint_then_fades_to_live_target(
    qtbot, monkeypatch,
):
    chart_stack = _stack(qtbot)
    token, calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()

    duration = duration_ms("page_transition", POLICY_LIGHT)
    assert duration == 240
    assert calls == [(chart_stack.stack, False, False)]
    assert chart_stack.request_page_transition_target(token, [fence])
    assert fence.requests == [token]
    # ``is_pending`` means "departure copied but target not armed".  Once the
    # fence is armed the one-frame source is retained, but no blend may run.
    assert not chart_stack.page_transition().is_pending()
    assert not chart_stack.page_transition().is_active()
    assert chart_stack.page_transition().image_bytes() == (
        _plot_surface_image_bytes(chart_stack)
    )
    assert len(calls) == 1

    # This replaces the former fixed-delay readiness assumption: only the
    # canvas's natural paint acknowledgement admits the crossfade.
    fence.acknowledge()

    # A GraphicsView paint callback must never synchronously grab another
    # QWidget. The target snapshot is queued until this callback unwinds.
    assert calls == [(chart_stack.stack, False, False)]
    assert not chart_stack.page_transition().is_active()
    assert chart_stack.page_transition().image_bytes() == (
        _plot_surface_image_bytes(chart_stack)
    )

    QApplication.processEvents()
    assert chart_stack.page_transition().is_active()
    assert calls == [
        (chart_stack.stack, False, False),
        (chart_stack.stack, True, True),
    ]
    assert chart_stack.page_transition().image_bytes() == (
        2 * _plot_surface_image_bytes(chart_stack)
    )

    chart_stack.page_transition()._driver.clock().setCurrentTime(duration)
    qtbot.waitUntil(lambda: not chart_stack.page_transition().is_active())
    assert chart_stack.page_transition().image_bytes() == 0


def test_paint_ack_waits_for_pin_restore_commit_then_fades(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    token, calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()
    pins = chart_stack._pinned_cursors
    hold = pins.begin_restore_presentation(fence, "view-B")

    assert chart_stack.request_page_transition_target(token, [fence])
    fence.acknowledge()
    assert not chart_stack.page_transition().is_active()
    assert calls == [(chart_stack.stack, False, False)]

    assert pins.commit_restore_presentation(fence, hold)
    qtbot.waitUntil(chart_stack.page_transition().is_active)


def test_pin_restore_committed_before_paint_still_fades_on_ack(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    token, calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()
    pins = chart_stack._pinned_cursors
    hold = pins.begin_restore_presentation(fence, "view-B")
    assert chart_stack.request_page_transition_target(token, [fence])
    assert pins.commit_restore_presentation(fence, hold)
    assert not chart_stack.page_transition().is_active()

    fence.acknowledge()
    assert not chart_stack.page_transition().is_active()
    assert calls == [(chart_stack.stack, False, False)]
    qtbot.waitUntil(chart_stack.page_transition().is_active)


def test_explicit_presentation_capture_cancels_active_transition(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    token, _calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token, [fence])
    fence.acknowledge()
    qtbot.waitUntil(chart_stack.page_transition().is_active)

    # Copy/export must show the settled live page, never an old blend.  The
    # return value is intentionally incidental to this lifecycle contract.
    chart_stack.grab_presentation_pixmap(chart_stack.canvas_time, scale=1.0)

    assert not chart_stack.page_transition().is_active()
    assert not chart_stack.page_transition().is_pending()
    assert chart_stack.page_transition().image_bytes() == 0


def test_rapid_redirect_keeps_bridge_captured_visible_source_on_single_image_path(
    qtbot, monkeypatch,
):
    """The real bridge must feed a complete A/B capture into B -> C."""
    chart_stack = _stack(qtbot)
    chart_stack.set_page_transition_motion_policy(POLICY_LIGHT)
    chart_stack.set_page_transition_enabled_sections(("time",))
    controller = chart_stack.page_transition()
    captures = iter(("#ff0000", "#0000ff", "#7f0080", "#00a040"))

    def _capture(widget, *, exclude_overlay=False):
        return _frame(widget, next(captures))

    monkeypatch.setattr(controller, "capture_local_endpoint", _capture)
    token_b = chart_stack.begin_page_transition(
        source_section="time",
        source_view_id="view-A",
        target_section="time",
        target_view_id="view-B",
    )
    assert token_b is not None
    fence_b = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token_b, (fence_b,))
    fence_b.acknowledge()
    qtbot.waitUntil(controller.is_active)
    duration = duration_ms("page_transition", POLICY_LIGHT)
    controller._driver.clock().setCurrentTime(duration // 2)

    token_c = chart_stack.begin_page_transition(
        source_section="time",
        source_view_id="view-B",
        target_section="time",
        target_view_id="view-C",
    )

    assert token_c is not None
    assert controller._overlay._source.toImage().pixelColor(8, 8) == QColor("#7f0080")
    fence_c = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token_c, (fence_c,))
    fence_c.acknowledge()
    qtbot.waitUntil(controller.is_active)
    controller._driver.clock().setCurrentTime(duration)
    qtbot.waitUntil(lambda: not controller.is_active())


def test_split_entry_cancels_a_single_pane_transition_and_its_paint_fence(
    qtbot, monkeypatch,
):
    chart_stack = _stack(qtbot)
    token, _calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token, (fence,))
    assert chart_stack._page_transition_ready_slots

    chart_stack.enter_split()

    assert chart_stack.page_transition().image_bytes() == 0
    assert chart_stack._page_transition_target is None
    assert chart_stack._page_transition_ready_slots == []
    fence.acknowledge(token)
    assert not chart_stack.page_transition().is_active()


def test_stale_ack_cannot_start_live_target_fade_and_rejected_ack_request_cancels(
    qtbot, monkeypatch,
):
    chart_stack = _stack(qtbot)
    token, calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token, [fence])

    # A signal from an obsolete render must not start a blend for the live
    # request.
    fence.acknowledge(object())
    assert len(calls) == 1
    assert not chart_stack.page_transition().is_pending()
    assert not chart_stack.page_transition().is_active()

    chart_stack.cancel_page_transition("new-selection")
    next_token, next_calls = _begin_light_transition(chart_stack, monkeypatch)
    rejected = _NaturalPaintFence(accepts_request=False)
    assert not chart_stack.request_page_transition_target(next_token, [rejected])
    assert next_calls == [(chart_stack.stack, False, False)]
    assert not chart_stack.page_transition().is_pending()
    assert not chart_stack.page_transition().is_active()
    assert chart_stack.page_transition().image_bytes() == 0


class _PaintAckOnlyFence(QObject):
    """Managed-canvas paint-ack without a content-invalidation contract."""

    presentation_paint_acknowledged = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self.requests = []

    def request_presentation_paint_ack(self, request_id) -> bool:
        self.requests.append(request_id)
        return True

    def acknowledge(self, request_id=None) -> None:
        self.presentation_paint_acknowledged.emit(
            self.requests[-1] if request_id is None else request_id,
        )


def test_paint_ack_without_content_signal_does_not_start_fade(
    qtbot, monkeypatch,
):
    """E1: missing content fence is direct-terminal, not an optional listen."""
    chart_stack = _stack(qtbot)
    token, calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _PaintAckOnlyFence()
    cancelled = []
    chart_stack.page_transition().transition_cancelled.connect(cancelled.append)

    assert not chart_stack.request_page_transition_target(token, [fence])
    assert cancelled == ["target-has-no-content-fence"]
    assert fence.requests == []
    assert not chart_stack.page_transition().is_pending()
    assert not chart_stack.page_transition().is_active()
    assert chart_stack.page_transition().image_bytes() == 0
    assert calls == [(chart_stack.stack, False, False)]
    fence.acknowledge(token)
    assert not chart_stack.page_transition().is_active()


def _arm_live_target(qtbot, chart_stack, monkeypatch):
    token, _calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _LiveTarget(chart_stack)
    fence.setGeometry(8, 8, 160, 100)
    fence.show()
    qtbot.waitExposed(fence)
    assert chart_stack.request_page_transition_target(token, [fence])
    qtbot.waitUntil(chart_stack.page_transition().is_active, timeout=1000)
    return token, fence


def test_live_widget_natural_paint_completes_fade_without_manual_clock(
    qtbot, monkeypatch,
):
    chart_stack = _stack(qtbot)
    cancelled = []
    finished = []
    controller = chart_stack.page_transition()
    controller.transition_cancelled.connect(cancelled.append)
    controller.transition_finished.connect(finished.append)
    _token, fence = _arm_live_target(qtbot, chart_stack, monkeypatch)

    fence.update()
    QApplication.processEvents()
    QApplication.processEvents()

    assert controller.is_active()
    assert cancelled == []

    qtbot.waitUntil(lambda: not controller.is_active(), timeout=1500)
    assert cancelled == []
    assert finished
    assert controller.image_bytes() == 0
    assert chart_stack._page_transition_content_slots == []
    assert fence.updatesEnabled()


def test_ready_content_replacement_cancels_live_fade(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    cancelled = []
    chart_stack.page_transition().transition_cancelled.connect(cancelled.append)
    _token, fence = _arm_live_target(qtbot, chart_stack, monkeypatch)
    assert chart_stack._page_transition_content_slots

    fence.presentation_content_invalidated.emit()

    assert cancelled == ["target-content-invalidated"]
    assert chart_stack.page_transition().image_bytes() == 0
    assert chart_stack._page_transition_target is None
    assert chart_stack._page_transition_content_slots == []


def test_pending_content_replacement_drops_cover_before_ack(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    token, _calls = _begin_light_transition(chart_stack, monkeypatch)
    fence = _NaturalPaintFence()
    cancelled = []
    chart_stack.page_transition().transition_cancelled.connect(cancelled.append)
    assert chart_stack.request_page_transition_target(token, [fence])
    assert not chart_stack.page_transition().is_active()

    fence.presentation_content_invalidated.emit()

    assert cancelled == ["target-content-invalidated"]
    assert chart_stack.page_transition().image_bytes() == 0
    fence.acknowledge(token)
    assert not chart_stack.page_transition().is_active()


def test_rapid_live_redirect_cleans_up_and_finishes_on_c(qtbot, monkeypatch):
    chart_stack = _stack(qtbot)
    chart_stack.set_page_transition_motion_policy(POLICY_LIGHT)
    chart_stack.set_page_transition_enabled_sections(("time",))
    controller = chart_stack.page_transition()
    captures = iter(("#ff0000", "#7f0080"))

    def _capture(widget, *, exclude_overlay=False):
        if exclude_overlay:
            return _frame(widget, "#20a060")
        return _frame(widget, next(captures))

    monkeypatch.setattr(controller, "capture_local_endpoint", _capture)
    cancelled = []
    finished = []
    controller.transition_cancelled.connect(cancelled.append)
    controller.transition_finished.connect(finished.append)

    token_b = chart_stack.begin_page_transition(
        source_section="time",
        source_view_id="view-A",
        target_section="time",
        target_view_id="view-B",
    )
    fence_b = _LiveTarget(chart_stack)
    fence_b.setGeometry(8, 8, 160, 100)
    fence_b.show()
    assert chart_stack.request_page_transition_target(token_b, (fence_b,))
    qtbot.waitUntil(controller.is_active, timeout=1000)

    token_c = chart_stack.begin_page_transition(
        source_section="time",
        source_view_id="view-B",
        target_section="time",
        target_view_id="view-C",
    )
    assert token_c is not None
    fence_c = _LiveTarget(chart_stack)
    fence_c.setGeometry(8, 8, 160, 100)
    fence_c.show()
    assert chart_stack.request_page_transition_target(token_c, (fence_c,))
    qtbot.waitUntil(controller.is_active, timeout=1000)
    qtbot.waitUntil(lambda: not controller.is_active(), timeout=1500)

    assert cancelled == []
    assert finished
    assert controller.image_bytes() == 0


def test_time_tab_switch_paints_only_the_selected_view(
    qtbot, qapp, loaded_csv, monkeypatch,
):
    """A tab click and the shortcut handler must each reveal the selected plot."""
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1400, 820)
    window.show()
    qtbot.waitExposed(window)
    window.load_file(loaded_csv)
    wait_for_imports(window)
    qapp.processEvents()
    fid = next(iter(window.files))
    window.navigator.set_checked_channels([(fid, "speed")])
    window.plot_time()
    assert window.canvas_time.has_plotted_result()
    manager = window.view_manager
    manager.new_view(activate=False)
    qapp.processEvents()

    controller = window.chart_stack.page_transition()
    captures = _install_endpoint_spy(monkeypatch, window.chart_stack)
    started = []
    controller.transition_started.connect(started.append)
    viewport = window.canvas_time._glw.viewport()
    paints = []

    class _PaintCounter(QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt callback spelling
            if event.type() == QEvent.Paint:
                paints.append((
                    manager.active, window.canvas_time.has_plotted_result(),
                    controller._overlay.isVisible(),
                ))
            return False

    counter = _PaintCounter(viewport)
    viewport.installEventFilter(counter)
    tabs = window.view_tabbar.tabBar()
    for idx in (1, 0):
        paints.clear()
        if idx == 1:
            qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(idx).center())
        else:
            window._switch_view_for_active_section(idx)
        assert manager.active == tabs.currentIndex() == idx
        assert captures == []
        assert not controller._overlay.isVisible()
        qtbot.waitUntil(lambda: bool(paints))
        assert all(paint == (idx, idx == 0, False) for paint in paints)
        assert len(paints) <= 8, paints
    viewport.removeEventFilter(counter)
    assert started == []
    assert controller.input_state() == "idle"
    assert controller.image_bytes() == 0


def test_multichannel_heatmap_tabs_reveal_the_bound_result_without_a_cover(
    qtbot, qapp, monkeypatch,
):
    """Same channel name in two sources must show the selected matrix on return."""
    from tests.ui.test_heatmap_multichannel_views import (
        _bound_result, _register_tf_sources, _set_tf_params, _wait_run,
    )

    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1400, 820)
    window.show()
    qtbot.waitExposed(window)
    manager, host = _register_tf_sources(window)
    targets = [("src_a", "Acc_X"), ("src_b", "Acc_X")]
    host.panes[0].sources = [targets[0]]
    _set_tf_params(window, 1024)
    multi = window._heatmap_multi
    plan = multi.plan_new("fft_time", targets, None)
    submitted = multi.submit_new("fft_time", plan)
    assert submitted.accepted, submitted.message
    _wait_run(qtbot, window, "fft_time")
    expected = [_bound_result(window, "fft_time", vid) for vid in submitted.created]
    assert expected[0] is not expected[1]
    qapp.processEvents()

    page = window.chart_stack.page_fft_time
    canvas = page.pane_canvas(0)
    tabs = page.tabbar.tabBar()
    captures = _install_endpoint_spy(monkeypatch, window.chart_stack)
    assert manager.active == 1
    for idx in (2, 1):
        qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(idx).center())
        assert manager.active == tabs.currentIndex() == idx
        assert manager.get(idx).panes[0].sources == [targets[idx - 1]]
        assert canvas._result is expected[idx - 1]
        assert not window.chart_stack.page_transition()._overlay.isVisible()
        qapp.processEvents()
        assert canvas._result is expected[idx - 1]
        assert captures == []


@pytest.mark.parametrize("section", ["time", "fft_time"])
def test_direct_activation_drops_prior_cover_and_ignores_late_ack(
    qtbot, qapp, section,
):
    """A programmatic activation can bypass the tab switch intent handler."""
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    if section != "time":
        window.toolbar._set_mode(section)
    manager = window.view_manager if section == "time" else window.analysis_managers[section]
    manager.new_view(activate=False)
    qapp.processEvents()

    stack = window.chart_stack
    token = stack.begin_page_transition(
        source_section=section, source_view_id="previous",
        target_section=section, target_view_id=manager.get(0).view_id,
    )
    assert token is not None
    fence = _NaturalPaintFence()
    assert stack.request_page_transition_target(token, (fence,))
    assert stack.page_transition().input_state() == "pending"

    manager.set_active(1)
    assert manager.active == 1
    assert stack.page_transition().input_state() == "idle"
    assert stack.page_transition().image_bytes() == 0
    assert stack._discrete_quality_hold_token is None
    assert not stack._page_transition_ready_slots
    fence.acknowledge(token)
    qapp.processEvents()
    assert not stack.page_transition().is_active()
    assert not stack.page_transition()._overlay.isVisible()


def test_real_heatmap_repeat_fade_keeps_dark_plot_pixels(qtbot):
    """Exercise the actual GraphicsView + slice input surfaces, not paint counts."""
    import numpy as np
    from PyQt5.QtGui import QImage
    from PyQt5.QtWidgets import QVBoxLayout
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
    from tests.ui.test_pg_heatmap_canvas import _spec_result

    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    canvas = PgHeatmapCanvas(with_slice=True)
    layout.addWidget(canvas)
    host.resize(900, 560)
    host.show()
    canvas.plot_result(_spec_result())
    qtbot.waitExposed(host)
    qtbot.wait(50)  # Drain the heatmap's existing first-show layout/AA settle.
    from mf4_analyzer.ui.chart_stack.page_transition import PageTransitionController
    controller = PageTransitionController(host, policy=POLICY_LIGHT)
    canvas.presentation_paint_acknowledged.connect(controller.accept_target)

    def rgb(pixmap):
        image = pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
        data = image.bits()
        data.setsize(image.byteCount())
        return np.frombuffer(data, np.uint8).reshape(
            image.height(), image.bytesPerLine() // 4, 4,
        )[:, :image.width(), :3].copy()

    for index in range(3):
        source = host.grab()
        dark = rgb(source).max(axis=2) < 30
        assert dark.sum() > 100
        token = controller.begin_transition(
            source_section="fft_time", source_view_id=f"A-{index}",
            target_section="fft_time", target_view_id=f"B-{index}",
            source_pixmap=source,
        )
        assert token is not None
        assert controller.watch_input_targets(token, canvas.page_transition_input_widgets())
        assert canvas.request_presentation_paint_ack(token)
        qtbot.waitUntil(controller._overlay.has_target, timeout=1500)
        controller._driver.clock().pause()
        for progress in (0.25, 0.5, 0.75, 0.99):
            controller._overlay.set_progress(progress)
            assert float(rgb(host.grab())[dark].mean()) < 30
        controller.cancel("heatmap-pixel-probe-complete")
        QApplication.processEvents()


@pytest.mark.parametrize("late_phase", ["restore", "snapshot"])
def test_late_target_hands_off_live_after_ack_without_extra_fade(
    qtbot, monkeypatch, late_phase,
):
    """A slow restore saves the target grab; a slow grab saves the fade."""
    from mf4_analyzer.ui.chart_stack import page_transition

    now = [10.0]
    monkeypatch.setattr(page_transition, "monotonic", lambda: now[0])
    chart_stack = _stack(qtbot)
    token, calls = _begin_light_transition(chart_stack, monkeypatch)
    controller = chart_stack.page_transition()
    finished = []
    controller.transition_finished.connect(finished.append)
    fence = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token, [fence])
    if late_phase == "restore":
        now[0] += 0.300
    else:
        capture = controller.capture_local_endpoint

        def slow_capture(widget, *, exclude_overlay=False):
            now[0] += 0.300
            return capture(widget, exclude_overlay=exclude_overlay)

        monkeypatch.setattr(controller, "capture_local_endpoint", slow_capture)

    assert controller.input_state() == "pending"
    fence.acknowledge()
    assert controller._overlay.isVisible()
    assert not finished  # Never drop the cover inside the paint callback.
    QApplication.processEvents()
    assert finished == [token]
    assert len(calls) == (1 if late_phase == "restore" else 2)
    assert controller.image_bytes() == 0
    assert not controller._overlay.isVisible()
    assert controller.input_state() == "idle"
    assert chart_stack._page_transition_target is None
    assert chart_stack._discrete_quality_hold_token is None
    assert chart_stack._page_transition_content_slots == []


def test_navigation_fade_charges_both_captures_against_budget(qtbot, monkeypatch):
    from mf4_analyzer.ui.chart_stack import page_transition

    now = [10.0]
    monkeypatch.setattr(page_transition, "monotonic", lambda: now[0])
    chart_stack = _stack(qtbot)
    chart_stack.set_page_transition_motion_policy(POLICY_LIGHT)
    chart_stack.set_page_transition_enabled_sections(("time",))
    controller = chart_stack.page_transition()

    def capture(widget, *, exclude_overlay=False):
        now[0] += 0.020
        return _frame(widget, "#204080" if not exclude_overlay else "#d08020")

    monkeypatch.setattr(controller, "capture_local_endpoint", capture)
    token = chart_stack.begin_page_transition(
        source_section="time", source_view_id="A",
        target_section="time", target_view_id="B",
    )
    fence = _NaturalPaintFence()
    assert chart_stack.request_page_transition_target(token, [fence])
    now[0] += 0.050
    fence.acknowledge()
    QApplication.processEvents()
    assert controller.is_active()
    assert controller._driver.clock().duration() == 70
    assert controller._overlay._progress == 0.0
    controller.cancel("test-complete")
