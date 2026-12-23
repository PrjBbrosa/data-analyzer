"""Five rules that the four main canvases share, checked in one place.

Plan: docs/analyzer/plans/2026-12-22-stability-consolidation-plan.md, T5. The
canvases keep separate implementations on purpose, so only the outside is
checked here. Every rule has a counter-example that breaks it and must be seen.
"""
import copy
from functools import partial
from types import SimpleNamespace

import numpy as np
import pyqtgraph as pg
import pytest
from PyQt5.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt, QTimer
from PyQt5.QtGui import QImage, QMouseEvent, QWheelEvent
from PyQt5.QtWidgets import QApplication

from tests.ui.test_multisource_operations import _compute, _csv, _select
from tests.ui.test_pinned_cursor_geometry import (
    _assert_captions_follow, _CaptionSyncTrace, _make_stack, _sync_chart,
    production_style,  # noqa: F401 - fixture
)

KINDS = ("time", "line", "heatmap", "frf")
LINKED = ("time", "line", "frf")  # Canvases with cursors and pinned captions.


# -- charts and input ---------------------------------------------------------

def _new_canvas(kind):
    from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
    from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    if kind == "heatmap":
        return PgHeatmapCanvas(with_slice=True)
    return dict(time=TimeDomainCanvasPG, line=PgLineCanvas, frf=PgFrfCanvas)[kind]()


def _fill(canvas, kind, *, flip=False):
    """Draw one source. ``flip`` draws another one with the same ranges."""
    order = slice(None, None, -1 if flip else 1)
    t = np.linspace(0.0, 1.0, 400)
    wave = np.sin(6 * t)[order]
    if kind == "time":
        canvas.plot_channels(
            [("speed", True, t, wave, "#1769e0", "rpm", "fid-a")], mode="overlay")
    elif kind == "line":
        freq = np.linspace(0.0, 200.0, 400)
        canvas.plot_spectra([dict(
            freq=freq, amp=(2 + np.sin(freq / 20))[order], label="speed",
            channel="speed", fid="fid-a", color="#2563eb", time=t, signal=wave,
        )], xlim=(0.0, 200.0), amp_label="Amplitude", title="FFT")
    elif kind == "heatmap":
        matrix = np.add.outer(np.arange(40.0), np.arange(60.0))[order]
        canvas.plot_or_update_heatmap(
            matrix, (0.0, 6.0), (0.0, 400.0), x_label="Time (s)", y_label="Frequency (Hz)")
    else:
        freq = np.linspace(0.0, 400.0, 401)
        gain = 1 / (1 + 1j * freq / 50.0)
        canvas.set_result(SimpleNamespace(
            frequencies=freq, transfer=gain[order],
            coherence=np.linspace(0.9, 0.4, freq.size)[order],
            effective=SimpleNamespace(fs=1000.0, df=1.0, segments=4), warnings=(),
        ), {"frequency_scale": "linear", "magnitude_scale": "linear"}, {
            "input_source": ("fid-a", "in"), "output_source": ("fid-a", "out")})


def _show(qtbot, kind, *, flip=False, owned=True):
    canvas = _new_canvas(kind)
    if owned:
        qtbot.addWidget(canvas)
    canvas.resize(900, 640)
    canvas.show()
    qtbot.wait(20)
    _fill(canvas, kind, flip=flip)
    qtbot.wait(250)
    return canvas


def _viewbox(canvas, kind):
    if kind == "time":
        return canvas._primary_xaxis_ax.view_box
    return getattr(canvas, dict(line="_plot_amp", heatmap="_plot", frf="_plot_magnitude")[kind]).vb


def _at(canvas, kind, fx, fy):
    rect = _viewbox(canvas, kind).sceneBoundingRect()
    return canvas._glw.mapFromScene(
        QPointF(rect.left() + fx * rect.width(), rect.top() + fy * rect.height()))


def _mouse(canvas, event_type, pos, button=Qt.NoButton, buttons=Qt.NoButton):
    viewport = canvas._glw.viewport()
    QApplication.sendEvent(viewport, QMouseEvent(
        event_type, QPointF(pos), QPointF(viewport.mapToGlobal(pos)), button, buttons,
        Qt.NoModifier))


def _drag(qtbot, canvas, path):
    """Press at the first point, visit the others, release at the last one."""
    _mouse(canvas, QEvent.MouseMove, path[0])
    qtbot.wait(15)  # pyqtgraph ignores moves that follow each other too closely.
    _mouse(canvas, QEvent.MouseButtonPress, path[0], Qt.LeftButton, Qt.LeftButton)
    for pos in path[1:]:
        qtbot.wait(15)
        _mouse(canvas, QEvent.MouseMove, pos, buttons=Qt.LeftButton)
    _mouse(canvas, QEvent.MouseButtonRelease, path[-1], Qt.LeftButton)


def _pan(qtbot, canvas, kind, pixels=60, steps=6):
    # Away from the slice marker, which a press would drag instead.
    start = _at(canvas, kind, 0.75, 0.6)
    _drag(qtbot, canvas, [start + QPoint(pixels * i // steps, 0) for i in range(steps + 1)])


def _wheel(canvas, pos, modifiers=Qt.ControlModifier):
    viewport = canvas._glw.viewport()
    QApplication.sendEvent(viewport, QWheelEvent(
        QPointF(pos), QPointF(viewport.mapToGlobal(pos)), QPoint(), QPoint(0, 120),
        Qt.NoButton, modifiers, Qt.NoScrollPhase, False))


def _spy(canvas, names):
    log = {}
    for name in names:
        signal = getattr(canvas, name, None)
        if signal is not None:
            log[name] = []
            signal.connect(partial(_note, log[name]))
    return log


def _note(entries, *args):
    entries.append(args)


# -- 1. Widgets that follow the plot move in the frame that moves the plot ----

class _SliceReadoutTrace(QObject):
    """The heatmap has no pinned captions. Its slice readout follows the plot."""

    def __init__(self, canvas):
        super().__init__()
        self._canvas, self._panel = canvas, canvas._slice_panel
        self._rest = self._offsets()
        self.moves_after_paint, self.painted = 0, []
        self.begin_step()
        for widget in (canvas._glw.viewport(), self._panel):
            widget.installEventFilter(self)

    def _offsets(self):
        plot, box = self._canvas._slice_plot, self._panel.geometry()
        return (box.left() - plot.vb.sceneBoundingRect().right(),
                box.top() - plot.sceneBoundingRect().top())

    def begin_step(self):
        self._plot_painted = False

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Move and self._plot_painted:
            self.moves_after_paint += widget is self._panel
        elif event.type() == QEvent.Paint:
            self._plot_painted |= widget is not self._panel
            self.painted.append(tuple(
                now - rest for now, rest in zip(self._offsets(), self._rest)))
        return False

    def assert_follows(self):
        assert len(self.painted) >= 8
        # The panel sits on whole pixels, the plot does not.
        assert max(abs(d) for pair in self.painted for d in pair) <= 1.0, self.painted
        assert self.moves_after_paint == 0


def _resize_trace(kind, qtbot, qapp, *, late=False, monkeypatch=None):
    if kind == "heatmap":
        canvas = host = _show(qtbot, kind)
        trace, place = _SliceReadoutTrace(canvas), "_position_slice_panel"
    else:
        host = _make_stack(qtbot, qapp, height=820)
        canvas = _sync_chart(host, qtbot, qapp, dict(line="frequency").get(kind, kind))
        trace, place = _CaptionSyncTrace(host, canvas), "on_plot_layout_settled"
    if late:
        real = getattr(canvas, place)
        monkeypatch.setattr(canvas, place, partial(QTimer.singleShot, 0, real))
    width, height = host.width(), host.height()
    for index in (1, 2, 3, 4, 3, 2, 1, 0):
        trace.begin_step()
        host.resize(width - 13 * index, height - 9 * index)
        qapp.processEvents()
        qapp.processEvents()
    return trace


def _assert_follows(trace):
    if isinstance(trace, _SliceReadoutTrace):
        trace.assert_follows()
    else:
        _assert_captions_follow(trace)


@pytest.mark.parametrize("kind", KINDS)
def test_followers_move_in_the_same_frame(kind, qapp, qtbot, production_style):  # noqa: F811
    _assert_follows(_resize_trace(kind, qtbot, qapp))


@pytest.mark.parametrize("kind", KINDS)
def test_followers_check_sees_a_zero_timer(
    kind, qapp, qtbot, production_style, monkeypatch,  # noqa: F811
):
    trace = _resize_trace(kind, qtbot, qapp, late=True, monkeypatch=monkeypatch)
    with pytest.raises(AssertionError):
        _assert_follows(trace)


# -- 2. A withdrawn source leaves the plot, preview, readout and exports ------

_READOUTS = (
    "cursor_info", "dual_cursor_info", "single_cursor_rows", "dual_cursor_rows",
    "frequency_cursor_rows", "frequency_cursor_channels",
)
_EXPORTS = ("grab_pixmap", "grab_full_view", "grab_main_chart")


def _exports(canvas):
    out = {}
    for name in _EXPORTS:
        if hasattr(canvas, name):
            image = getattr(canvas, name)().toImage().convertToFormat(QImage.Format_RGB32)
            assert not image.isNull()
            out[name] = image
    return out


def _use_everything(qtbot, canvas, kind, *, flip):
    """Leave a remark and a cursor, at another place for the other source."""
    at = partial(_at, canvas, kind)
    canvas.set_remark_enabled(True)
    _drag(qtbot, canvas, [at(0.2, 0.7 if flip else 0.3)])
    canvas.set_remark_enabled(False)
    assert canvas.remark_count() == 1
    if kind == "time":
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
    elif kind in LINKED:
        canvas.set_cursor_mode("dual")
    for fx in (0.35, 0.8) if flip else (0.25, 0.65):
        _drag(qtbot, canvas, [at(fx, 0.5)])
        qtbot.wait(45)


def _withdraw(qtbot, kind, *, flip):
    canvas = _show(qtbot, kind, flip=flip)
    readouts = _spy(canvas, _READOUTS)
    _use_everything(qtbot, canvas, kind, flip=flip)
    before = _exports(canvas)
    if kind in LINKED:
        assert any(args[0] for calls in readouts.values() for args in calls)
    canvas.full_reset()
    after = [_exports(canvas)]  # An export may follow at once ...
    qtbot.wait(250)
    after.append(_exports(canvas))  # ... or once every timer has run.
    return canvas, readouts, before, after


def _assert_withdrawn(qtbot, kind):
    """What is left must not tell which of two sources was shown before."""
    one, other = (_withdraw(qtbot, kind, flip=flip) for flip in (False, True))
    for name in one[2]:
        assert one[2][name] != other[2][name], "the two sources must look different"
        for mine, theirs in zip(one[3], other[3]):
            assert mine[name] == theirs[name], f"{name} still depends on the source"
    for canvas, readouts, _before, _after in (one, other):
        assert not canvas.has_plotted_result()
        assert not canvas.remark_count() and not canvas.snapshot_remarks()
        if kind == "line":
            assert not canvas.has_time_preview()
        for name, calls in readouts.items():
            assert not calls or not calls[-1][0], (name, calls[-1])


@pytest.mark.parametrize("kind", KINDS)
def test_withdrawn_source_leaves_nothing(kind, qapp, qtbot):
    _assert_withdrawn(qtbot, kind)


@pytest.mark.parametrize("kind", KINDS)
def test_withdrawal_check_sees_a_leftover(kind, qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.pg_canvas.annotations import AnnotationManager
    from mf4_analyzer.ui.pg_canvas.frf_canvas import _FrfCurveSlot
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    owner, name = dict(
        time=(AnnotationManager, "clear_remarks"),
        line=(PgLineCanvas, "_clear_frequency_cursor_readout"),
        heatmap=(PgHeatmapCanvas, "clear_remarks"),
        frf=(_FrfCurveSlot, "clear"),
    )[kind]
    monkeypatch.setattr(owner, name, lambda self, *args, **kwargs: None)
    with pytest.raises(AssertionError):
        _assert_withdrawn(qtbot, kind)


def test_empty_heatmap_does_not_restore_the_old_colour_window(qapp, qtbot):
    """A double-click on the colour bar restores the levels of the last map."""
    canvas = _show(qtbot, "heatmap")
    assert canvas.reset_colorbar_levels()
    restored = _spy(canvas, ("colorbar_restored", "levels_rebased"))
    canvas.full_reset()
    assert not canvas.reset_colorbar_levels()
    assert restored == {"colorbar_restored": [], "levels_rebased": []}


# -- 3. Restoring a View refreshes data once and settles quality once ---------

def _count_calls(monkeypatch, owner, name, *, only=None):
    """Patch the class before the canvas exists, so its timers use the count."""
    calls, real = [], getattr(owner, name)

    def counted(self, *args, **kwargs):
        if only is None or only(*args, **kwargs):
            calls.append(name)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(owner, name, counted)
    return calls


def _restore_counters(monkeypatch, kind):
    from mf4_analyzer.ui.pg_canvas import frf_canvas
    from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import _SmoothImageItem
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas
    from mf4_analyzer.ui.pg_canvas.quality import QualityManager
    from mf4_analyzer.ui.pg_canvas.renderer import Renderer
    from mf4_analyzer.ui.pg_canvas.slice_panel import _SliceStrip

    count = partial(_count_calls, monkeypatch)
    monkeypatch.setattr(
        QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton))
    if kind == "time":
        return (count(Renderer, "_refresh_visible_data"),
                count(QualityManager, "try_enable_idle_quality"))
    if kind == "line":
        return (count(PgLineCanvas, "_run_spectrum_display_transaction"),
                count(PgLineCanvas, "_enable_idle_quality"))
    if kind == "heatmap":
        # Without an image, setImage only applies new colour levels.
        return (count(_SmoothImageItem, "setImage",
                      only=lambda image=None, *args, **kwargs: image is not None),
                count(_SliceStrip, "try_enable_idle_quality"))
    assert frf_canvas.QApplication is QApplication
    return (count(PgFrfCanvas, "_render_result"),
            count(PgFrfCanvas, "_enable_idle_quality"))


def _restore_view(canvas, kind, refreshes, *, between=None):
    """The product order: draw the bound data, then restore the saved ranges.

    The time and spectrum canvases thin their curves for the visible range.
    For them the restore itself is counted, as in TestViewRestoreSettlement.
    The other two draw everything, so moving the ranges must not redraw.
    """
    between = between or (lambda: None)
    if kind == "time":
        t = np.linspace(0.0, 1.0, 400)
        canvas.plot_channels(
            [("speed", True, t, np.sin(6 * t), "#1769e0", "rpm", "fid-a")],
            mode="overlay", defer_first_frame=True, render_context_key=("back", "A"))
        refreshes.clear()
        canvas.restore_visible_xlim((0.2, 0.5), flush=False)
        between()
        canvas.restore_visible_ylims({"speed": (-1.0, 1.0)})
        canvas.settle_view_restore()
        return
    _fill(canvas, kind)
    if kind == "line":
        refreshes.clear()
        canvas.restore_xy_viewport((20.0, 80.0), (1.0, 3.0))
    elif kind == "heatmap":
        canvas.restore_xy_viewport((1.0, 4.0), (50.0, 200.0))
    else:
        canvas.set_xlim(20.0, 200.0)
        for panel, limits in dict(
            magnitude=(0.1, 0.9), phase=(-80.0, 0.0), coherence=(0.2, 1.0)).items():
            canvas.set_ylim(panel, *limits)
    between()


def _assert_one_settlement(qtbot, refreshes, settlements):
    assert len(refreshes) == 1, refreshes
    qtbot.wait(300)
    assert len(refreshes) == 1, "a late callback refreshed the data again"
    assert len(settlements) == 1, settlements


@pytest.mark.parametrize("kind", KINDS)
def test_restore_refreshes_and_settles_once(kind, qapp, qtbot, monkeypatch):
    refreshes, settlements = _restore_counters(monkeypatch, kind)
    canvas = _show(qtbot, kind)
    refreshes.clear()
    settlements.clear()
    _restore_view(canvas, kind, refreshes)
    _assert_one_settlement(qtbot, refreshes, settlements)


@pytest.mark.parametrize("fault", ("refresh", "settle"))
@pytest.mark.parametrize("kind", KINDS)
def test_restore_check_sees_a_second_pass(kind, fault, qapp, qtbot, monkeypatch):
    refreshes, settlements = _restore_counters(monkeypatch, kind)
    canvas = _show(qtbot, kind)
    refreshes.clear()
    settlements.clear()

    def twice():
        if fault == "settle":
            settle = getattr(canvas, "try_enable_idle_quality", None)
            QTimer.singleShot(100, settle or canvas._enable_idle_quality)
        elif kind == "time":
            canvas.restore_visible_xlim((0.3, 0.6))
            canvas.restore_visible_xlim((0.2, 0.5), flush=False)
        elif kind == "line":
            canvas.restore_xy_viewport((30.0, 60.0), (1.0, 3.0))
        else:
            _fill(canvas, kind)

    _restore_view(canvas, kind, refreshes, between=twice)
    with pytest.raises(AssertionError):
        _assert_one_settlement(qtbot, refreshes, settlements)


# -- 4. After hide or destroy, late callbacks write no state ------------------

# Ranges are published again when a hidden canvas finishes its last refresh.
# That repeats the current value. These signals announce something new.
_ANNOUNCEMENTS = _READOUTS + (
    "cursor_step_text_changed", "frf_cursor_facts", "slice_picked",
    "viewport_intent_committed", "viewport_action_committed", "manual_zoom_changed",
    "markup_revision_changed", "levels_changed", "colorbar_restored", "levels_rebased",
)


def _hover(qtbot, canvas, kind):
    if kind == "time":
        canvas.set_cursor_visible(True)
    elif kind in LINKED:
        canvas.set_cursor_mode("single")
    qtbot.wait(45)
    for fx in (0.3, 0.35, 0.4, 0.45):
        _mouse(canvas, QEvent.MouseMove, _at(canvas, kind, fx, 0.5))


def _step_cursor(qtbot, canvas, kind):
    _hover(qtbot, canvas, kind)
    for _ in range(5):
        assert canvas.step_single_cursor(1)


# Each leaves timers running. The window is closed or hidden right after it.
_UNFINISHED = dict(
    draw=lambda qtbot, canvas, kind: _fill(canvas, kind),
    wheel=lambda qtbot, canvas, kind: _wheel(canvas, _at(canvas, kind, 0.5, 0.5)),
    drag=_pan,
    resize=lambda qtbot, canvas, kind: canvas.resize(860, 600),
    hover=_hover,
    step=_step_cursor,
)
_LATE_CASES = [
    (kind, action) for kind in KINDS for action in _UNFINISHED
    if action != "step" or kind == "time"  # Only time has a keyboard cursor.
]


def _state(canvas):
    placement = getattr(canvas, "snapshot_cursor_placement", None)  # Not on heatmaps.
    ranges = [
        np.round(item.viewRange(), 6).tolist() for item in canvas._glw.scene().items()
        if isinstance(item, pg.ViewBox)
    ]
    return copy.deepcopy((
        sorted(ranges), canvas.snapshot_remarks(), placement and placement(),
        canvas.has_plotted_result(),
    ))


def _assert_no_late_write(qtbot, kind, action, end, *, fault=None):
    canvas = _show(qtbot, kind, owned=end == "hide")
    _UNFINISHED[action](qtbot, canvas, kind)
    log = _spy(canvas, _ANNOUNCEMENTS)
    if fault is not None:
        late = QTimer()  # Not a child of the canvas, like a forgotten callback.
        late.setSingleShot(True)
        late.timeout.connect(partial(fault, canvas))
        late.start(50)
    with qtbot.capture_exceptions() as errors:
        if end == "hide":
            canvas.hide()
            state = _state(canvas)
        else:
            canvas.deleteLater()
            QCoreApplication.sendPostedEvents(canvas, QEvent.DeferredDelete)
        for calls in log.values():
            calls.clear()  # Hiding may end a readout itself. Only later ones count.
        qtbot.wait(250)
    assert not errors
    assert not any(log.values()), log
    if end == "hide":
        assert _state(canvas) == state


@pytest.mark.parametrize("end", ("hide", "destroy"))
@pytest.mark.parametrize("kind, action", _LATE_CASES)
def test_no_late_write(kind, action, end, qapp, qtbot):
    _assert_no_late_write(qtbot, kind, action, end)


@pytest.mark.parametrize("end", ("hide", "destroy"))
@pytest.mark.parametrize("kind", KINDS)
def test_late_write_check_sees_a_forgotten_callback(kind, end, qapp, qtbot):
    def move(canvas):
        _viewbox(canvas, kind).setXRange(0.1, 0.2, padding=0)

    with pytest.raises(AssertionError):
        _assert_no_late_write(qtbot, kind, "draw", end, fault=move)


def test_cursor_step_is_read_out_after_the_plot_returns(qapp, qtbot):
    """Hiding stops the pending readout, so showing must publish it."""
    canvas = _show(qtbot, "time")
    _step_cursor(qtbot, canvas, "time")
    canvas.hide()
    rows = _spy(canvas, ("single_cursor_rows",))["single_cursor_rows"]
    canvas.show()
    qtbot.waitUntil(lambda: bool(rows), timeout=1000)
    assert canvas._cursor._keyboard.rendered_x == canvas.keyboard_cursor_x()


# -- 5. Zooming and panning do not change the parameters of a View ------------

_VIEWPORT_FIELDS = {"xlim", "ylim", "ylims", "viewport_origin"}


def _open_section(section, qapp, qtbot, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.import_tasks import wait_for_imports

    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1500, 900)
    window.show()
    qtbot.waitExposed(window)
    window.load_file(_csv(tmp_path, "A"))
    wait_for_imports(window)
    (fid,) = window.files
    if section == "time":
        window.toolbar._set_mode(section)
        window._attach_files_to_focused_view([fid])
        window.navigator.set_checked_channels([(fid, "speed")])
        window.channel_list.channels_changed.emit()
        qapp.processEvents()
        return window, window.canvas_time
    window.toolbar._set_mode(section)
    window._attach_files_to_active_context([fid])
    ctx = window._analysis_ctx(section)
    if section == "fft":
        window.navigator.set_checked_channels([(fid, "speed")])
        window.navigator.channels_changed.emit()
    elif section == "frf":
        assert ctx.set_input_source((fid, "speed"))
        assert ctx.set_output_source((fid, "torque"))
        ctx.spin_t_win.setValue(0.25)
    else:
        if section == "order":
            _select(ctx.combo_rpm, (fid, "rpm"))
        else:
            ctx.combo_nfft.setCurrentText("512")
        _select(ctx.combo_sig, (fid, "speed"))
    _compute(window, section, qapp, qtbot)
    return window, window._analysis_page(section).pane_canvas(0)


def _finish(qapp, qtbot, window, section, canvas):
    """Let the drawing settle and every queued callback run."""
    qtbot.wait(300)
    if section != "time":
        assert not window._analysis_jobs.is_busy(section)
    if canvas.isVisible():
        qtbot.waitUntil(canvas.capture_quality_settled, timeout=5000)


def _parameters(value):
    """The saved Views without the fields that hold a viewport."""
    if isinstance(value, dict):
        return {k: _parameters(v) for k, v in value.items() if k not in _VIEWPORT_FIELDS}
    return [_parameters(v) for v in value] if isinstance(value, list) else value


def _saved_parameters(window, section):
    manager = window.view_manager if section == "time" else window.analysis_managers[section]
    saved = _parameters([copy.deepcopy(view.to_dict()) for view in manager.views])
    if section == "time":
        # The time section shows its visible window as the range on purpose:
        # docs/analyzer/specs/2026-09-09-analysis-time-range-intent-spec.md.
        for view in saved:
            for bound in ("start", "end"):
                view["axis_opts"]["range_filter"].pop(bound)
    return saved


_SECTIONS = dict(time="time", fft="line", fft_time="heatmap", order="heatmap", frf="frf")


def _assert_viewport_only(section, qapp, qtbot, tmp_path, *, fault=None):
    kind = _SECTIONS[section]
    window, canvas = _open_section(section, qapp, qtbot, tmp_path)
    assert canvas.has_plotted_result()
    # Leaving a section saves what the controls show, now and at the end.
    away = "fft" if section == "time" else "time"
    for mode in (away, section):
        window.toolbar._set_mode(mode)
        _finish(qapp, qtbot, window, section, canvas)
    before = _saved_parameters(window, section)
    if fault is not None:
        fault(window, _viewbox(canvas, kind))
    shown = _viewbox(canvas, kind).viewRange()
    for modifiers in (Qt.ControlModifier, Qt.ShiftModifier, Qt.NoModifier):
        _wheel(canvas, _at(canvas, kind, 0.4, 0.5), modifiers)
        qtbot.wait(20)
    _finish(qapp, qtbot, window, section, canvas)
    zoomed = _viewbox(canvas, kind).viewRange()
    assert zoomed != shown, "the wheel did not zoom"
    _pan(qtbot, canvas, kind)
    _finish(qapp, qtbot, window, section, canvas)
    assert _viewbox(canvas, kind).viewRange() != zoomed, "the drag did not pan"
    assert _saved_parameters(window, section) == before, "parameters changed"
    window.toolbar._set_mode(away)
    _finish(qapp, qtbot, window, section, canvas)
    assert _saved_parameters(window, section) == before, "parameters changed"


@pytest.mark.parametrize("section", _SECTIONS)
def test_zoom_and_pan_keep_the_parameters(section, qapp, qtbot, tmp_path):
    _assert_viewport_only(section, qapp, qtbot, tmp_path)


@pytest.mark.parametrize("section", _SECTIONS)
def test_parameter_check_sees_a_write_from_the_viewport(section, qapp, qtbot, tmp_path):
    def follow_the_range(window, viewbox):
        if section == "time":
            target, name = window.view_manager.get(0).time_filter, "enabled"
        else:
            target, name = window.analysis_managers[section].get(0).params, "window"
        viewbox.sigXRangeChanged.connect(partial(_write_parameter, target, name))

    with pytest.raises(AssertionError, match="parameters changed"):
        _assert_viewport_only(section, qapp, qtbot, tmp_path, fault=follow_the_range)


def _write_parameter(target, name, *_signal_args):
    target[name] = True


# -- The first drag after a remark --------------------------------------------

def _pixels_moved(canvas, kind, start):
    return round((start - _viewbox(canvas, kind).viewRange()[0][0])
                 / _viewbox(canvas, kind).viewPixelSize()[0], 1)


@pytest.mark.parametrize("wiggle", (0, 7))
@pytest.mark.parametrize("kind", KINDS)
def test_first_drag_after_a_remark_follows_the_pointer(
    kind, wiggle, qapp, qtbot, monkeypatch,
):
    """7 px starts a drag in pyqtgraph and is still a click for a remark."""
    from mf4_analyzer.ui.pg_canvas.annotations import AnnotationManager
    from mf4_analyzer.ui.pg_canvas.remarks import RemarkInteraction

    monkeypatch.setattr(RemarkInteraction, "drag_threshold", staticmethod(lambda: 10))
    monkeypatch.setattr(AnnotationManager, "_annotation_drag_threshold", lambda self: 10)
    canvas = _show(qtbot, kind)
    canvas.set_remark_enabled(True)
    press = _at(canvas, kind, 0.2, 0.4)
    _drag(qtbot, canvas, [press, press + QPoint(wiggle, 0)] if wiggle else [press])
    assert canvas.remark_count() == 1
    qtbot.waitUntil(canvas.capture_quality_settled, timeout=3000)
    for _ in range(2):
        start = _viewbox(canvas, kind).viewRange()[0][0]
        _pan(qtbot, canvas, kind, pixels=40)
        assert _pixels_moved(canvas, kind, start) == pytest.approx(40, abs=1)
    assert canvas.remark_count() == 1


@pytest.mark.parametrize("kind", KINDS)
def test_remark_click_does_not_leave_a_box_zoom_open(kind, qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.pg_canvas.annotations import AnnotationManager
    from mf4_analyzer.ui.pg_canvas.remarks import RemarkInteraction

    monkeypatch.setattr(RemarkInteraction, "drag_threshold", staticmethod(lambda: 10))
    monkeypatch.setattr(AnnotationManager, "_annotation_drag_threshold", lambda self: 10)
    canvas = _show(qtbot, kind)
    box = _viewbox(canvas, kind)
    box.setMouseMode(pg.ViewBox.RectMode)
    canvas.set_remark_enabled(True)
    shown = box.viewRange()
    press = _at(canvas, kind, 0.2, 0.4)
    _drag(qtbot, canvas, [press, press + QPoint(5, 4)])
    assert canvas.remark_count() == 1
    assert not box.rbScaleBox.isVisible()
    assert box.viewRange() == shown
    qtbot.waitUntil(canvas.capture_quality_settled, timeout=3000)
