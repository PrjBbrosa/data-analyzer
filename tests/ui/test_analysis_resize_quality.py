"""Resizing a populated analysis canvas is a continuous interaction."""
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QCoreApplication, QSize
from PyQt5.QtGui import QResizeEvent
from PyQt5.QtTest import QSignalSpy

from mf4_analyzer.ui.pg_canvas import quality
from .test_discrete_quality_hold import _entry, _retained_canvas, _settled_slice


@pytest.fixture(params=("fft", "fft_time", "frf"))
def populated(qtbot, request):
    if request.param == "fft_time":
        c = _settled_slice(qtbot)
        return c, c._slice_curve, c._slice_aa_idle_timer, c._slice._slice_discrete_aa_timer
    c, _, curve, idle, discrete = _retained_canvas(qtbot, request.param)
    return c, curve, idle, discrete


def _aa(curve):
    return bool(getattr(curve, "curve", curve).opts["antialias"])


def test_resize_only_restores_aa_once_after_quiet(populated, qapp, qtbot):
    canvas, curve, idle, discrete = populated
    assert _aa(curve)
    idle_fires, discrete_fires = QSignalSpy(idle.timeout), QSignalSpy(discrete.timeout)
    for delta in (QSize(84, 0), QSize(0, 16), QSize(127, 10)):
        canvas.resize(canvas.size() + delta)
        assert not _aa(curve)
        qapp.processEvents()
        qapp.processEvents()
        assert not _aa(curve)
        assert idle.isActive() and not discrete.isActive()
        assert not canvas.presentation_capture_facts().is_stable
    qtbot.waitUntil(lambda: _aa(curve))
    assert len(idle_fires) == 1 and not len(discrete_fires)
    assert not idle.isActive() and not discrete.isActive()
    assert idle.interval() == 150 and discrete.interval() == 0
    assert canvas.presentation_capture_facts().is_stable


def test_single_resize_and_windows_border_pause(populated, monkeypatch, qtbot):
    canvas, curve, idle, discrete = populated
    monkeypatch.setattr(quality, "_WINDOWS", True)
    tracker = SimpleNamespace(active=True)
    monkeypatch.setattr(canvas.window(), "_live_resize_tracker", tracker, raising=False)
    with qtbot.waitSignal(idle.timeout, timeout=600):
        canvas.resize(canvas.size() + QSize(0, 30))
    assert idle.isActive() and not discrete.isActive() and not _aa(curve)
    assert not canvas.presentation_capture_facts().is_stable
    tracker.active = False
    qtbot.waitUntil(lambda: _aa(curve))
    assert not idle.isActive() and canvas.presentation_capture_facts().is_stable


def test_initial_unchanged_or_hidden_resize_does_not_arm_quality(populated):
    c, curve, idle, discrete = populated
    for old_size in (QSize(), c.size()):
        QCoreApplication.sendEvent(c, QResizeEvent(c.size(), old_size))
        assert not idle.isActive() and not discrete.isActive() and _aa(curve)
    c.hide()
    QCoreApplication.sendEvent(c, QResizeEvent(c.size(), c.size() + QSize(5, 2)))
    assert not idle.isActive() and not discrete.isActive() and _aa(curve)


def test_new_fft_result_supersedes_pending_resize(qtbot):
    c, _, _, idle, discrete = _retained_canvas(qtbot, "fft")
    c.resize(c.size() + QSize(0, 30))
    assert idle.isActive()
    c.plot_spectra([_entry()], xlim=(0., 500.), amp_label="A", title="FFT")
    assert discrete.isActive() and discrete.interval() == 0
    qtbot.waitUntil(lambda: c._aa_on)
    assert not idle.isActive()


def test_slice_capture_waits_for_resize_then_resumes(qtbot, monkeypatch):
    from .test_ultraview_capture import _make_coord, _ref

    canvas = _settled_slice(qtbot)
    host, coord = _make_coord()
    ref = _ref(section="fft_time")
    coord.bind_canvas(canvas, ref)
    grabs = []

    def grab(widget, target):
        grabs.append((target, _aa(widget._slice_curve)))
        return widget.grab().toImage()

    monkeypatch.setattr(coord._capture, "_capture_digest", lambda *args: "digest")
    monkeypatch.setattr(coord._capture, "_grab_image", grab)
    try:
        canvas.resize(canvas.size() + QSize(0, 30))
        coord.offer_capture_bound_canvas(canvas)
        assert not grabs
        coord.request_capture(ref, canvas, "test")
        assert coord._capture.has_pending_capture(ref)
        qtbot.waitUntil(lambda: bool(grabs), timeout=1200)
        assert grabs == [(ref, True)]
    finally:
        coord.clear()
        host.deleteLater()


def test_resize_during_transition_does_not_discard_held_quality(populated, qtbot):
    canvas, curve, idle, discrete = populated
    token = object()
    canvas.disable_interactive_quality()
    canvas.hold_discrete_quality(token)
    # Enter the held state via the real timer, before the page changes size.
    with qtbot.waitSignal(idle.timeout):
        canvas.schedule_idle_quality()
    canvas.resize(canvas.size() + QSize(0, 12))
    assert not _aa(curve)
    assert not idle.isActive() and not discrete.isActive()
    canvas.release_discrete_quality(token)
    assert discrete.isActive() and not idle.isActive()
    qtbot.waitUntil(lambda: _aa(curve))


def test_slice_settle_callback_after_teardown_is_safe(qapp):
    from PyQt5 import sip
    from PyQt5.QtWidgets import QWidget
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas

    owner = QWidget()
    canvas = PgHeatmapCanvas(owner, with_slice=True)
    settle = canvas.try_enable_idle_quality
    sip.delete(owner)
    assert sip.isdeleted(canvas)
    settle()
