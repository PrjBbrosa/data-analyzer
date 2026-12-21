"""Windows native resize transactions, including synthetic messages on CI."""
from types import SimpleNamespace

import pytest
from PyQt5.QtWidgets import QMainWindow, QWidget

from mf4_analyzer.ui_kit import live_resize, native_window


@pytest.fixture
def window(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window._live_resize_tracker = live_resize.LiveResizeTracker(window)
    return window


def send(window, code):
    msg = native_window.wintypes.MSG()
    msg.message = code
    native_window.track_live_resize(window, native_window.ctypes.addressof(msg))


@pytest.mark.parametrize("stop,cancelled", [
    (0x0232, False), (0x001F, True), (0x0215, True), (0x02E0, True),
])
def test_one_transaction_per_sizing_loop(window, stop, cancelled):
    tracker = window._live_resize_tracker
    events = []

    def started():
        events.append(("begin", tracker.active))

    def finished(cancel):
        events.append((cancel, tracker.active))

    tracker.started.connect(started)
    tracker.finished.connect(finished)
    send(window, 0x0231)
    send(window, 0x0232)
    assert events == []
    for _ in range(2):
        send(window, 0x0231)
        send(window, 0x0214)
        send(window, 0x0214)
        assert tracker.active and tracker._watchdog.isActive()
        send(window, stop)
        send(window, 0x0232)
        assert not tracker.active and not tracker._watchdog.isActive()
    assert events == [("begin", True), (cancelled, False)] * 2


@pytest.mark.parametrize("action", ["hide", "showMinimized", "close"])
def test_window_lifecycle_aborts_resize(window, action):
    window.show()
    events = []
    window._live_resize_tracker.finished.connect(events.append)
    send(window, 0x0214)
    getattr(window, action)()
    send(window, 0x0232)
    assert events == [True]


def test_watchdog_rechecks_elapsed_time_and_physical_button(window, monkeypatch):
    tracker = window._live_resize_tracker
    clock = SimpleNamespace(now=0., pressed=True)
    monkeypatch.setattr(live_resize, "monotonic", lambda: clock.now)
    monkeypatch.setattr(live_resize, "_left_button_down", lambda: clock.pressed)
    send(window, 0x0214)
    clock.now = 3.
    tracker._check_timeout()
    assert tracker.active and tracker._watchdog.isActive()
    send(window, 0x0232)
    send(window, 0x0214)
    clock.pressed = False
    clock.now = 4.9
    tracker._check_timeout()  # An old callback cannot release the new drag.
    assert tracker.active
    send(window, 0x0214)
    clock.now = 5.1
    tracker._check_timeout()
    assert tracker.active
    clock.now = 7.
    tracker._check_timeout()
    assert not tracker.active and not tracker._watchdog.isActive()


def test_late_child_uses_its_current_window(window, qtbot):
    other = QMainWindow()
    qtbot.addWidget(other)
    other._live_resize_tracker = live_resize.LiveResizeTracker(other)
    send(window, 0x0214)
    child = QWidget(window)
    assert native_window.in_live_resize(child)
    child.setParent(other)
    assert not native_window.in_live_resize(child)
    send(other, 0x0214)
    send(window, 0x0232)
    assert native_window.in_live_resize(child)
    send(other, 0x0232)


def test_no_native_tracker_on_other_platforms(qtbot, qapp):
    window = QMainWindow()
    qtbot.addWidget(window)
    if qapp.platformName() != "windows":
        assert live_resize.tracker_for_window(window) is None
    send(window, 0x0214)  # Even a message before installation is harmless.
    assert not native_window.in_live_resize(window)
