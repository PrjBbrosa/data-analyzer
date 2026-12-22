"""One resize session per window: every way in has a way back to idle."""
import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QMainWindow, QStackedWidget, QWidget

from mf4_analyzer.ui_kit import resize_session
from mf4_analyzer.ui_kit.live_resize import LiveResizeTracker
from mf4_analyzer.ui_kit.pane_splitter import PaneSplitter
from mf4_analyzer.ui_kit.resize_session import (
    DRAGGING, IDLE, SETTLING, ResizeSession, resize_session_for,
)


@pytest.fixture
def buttons(monkeypatch):
    held = {"left": True, "border": False}
    monkeypatch.setattr(resize_session, "_left_button_down", lambda: held["left"])
    monkeypatch.setattr(
        resize_session, "in_native_resize", lambda window: held["border"])
    return held


@pytest.fixture
def window(qtbot, qapp, buttons):
    window = QMainWindow()
    qtbot.addWidget(window)
    pages = QStackedWidget()
    window.setCentralWidget(pages)
    window.splitter = PaneSplitter(Qt.Horizontal)
    window.splitter.addWidget(QWidget())
    window.splitter.addWidget(QWidget())
    pages.addWidget(window.splitter)
    pages.addWidget(QWidget())
    window.pages = pages
    window.resize(640, 400)
    window.show()
    qapp.processEvents()
    return window


def _watch(session):
    events = []
    session.started.connect(lambda: events.append(("start", session.state)))
    session.finished.connect(lambda cancelled: events.append((cancelled, session.state)))
    return events


def _mouse(qapp, handle, kind, dx=0):
    point = handle.mapToGlobal(handle.rect().center() + QPoint(dx, 0))
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    held = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
    qapp.sendEvent(handle, QMouseEvent(
        kind, QPointF(handle.mapFromGlobal(point)), QPointF(point),
        button, held, Qt.NoModifier,
    ))


START = ("start", DRAGGING)


def test_divider_press_and_release_bracket_each_drag(qapp, window):
    session = ResizeSession(window)
    events = _watch(session)
    handle = window.splitter.handle(1)
    assert resize_session_for(handle) is session
    for _ in range(2):
        _mouse(qapp, handle, QEvent.MouseButtonPress)
        _mouse(qapp, handle, QEvent.MouseMove, dx=20)
        assert session.dragging
        _mouse(qapp, handle, QEvent.MouseButtonRelease)
        assert session.state == IDLE and not session._quiet.isActive()
    assert events == [START, (False, SETTLING)] * 2


def test_held_divider_stays_open_and_a_lost_release_ends_it(
    qapp, qtbot, window, buttons,
):
    session = ResizeSession(window)
    events = _watch(session)
    handle = window.splitter.handle(1)
    _mouse(qapp, handle, QEvent.MouseButtonPress)
    qtbot.wait(350)  # A pause with the button down is still the same drag.
    assert session.dragging and events == [START]
    buttons["left"] = False
    qtbot.waitUntil(lambda: session.state == IDLE, timeout=1000)
    _mouse(qapp, handle, QEvent.MouseButtonRelease)  # Late: nothing left to end.
    assert events == [START, (True, SETTLING)]


@pytest.mark.parametrize("leave", [
    lambda window: window.hide(),
    lambda window: window.close(),
    lambda window: window.showMinimized(),
    lambda window: window.pages.setCurrentIndex(1),
], ids=["hide", "close", "minimize", "page"])
def test_leaving_the_divider_cancels(qapp, window, leave):
    session = ResizeSession(window)
    events = _watch(session)
    _mouse(qapp, window.splitter.handle(1), QEvent.MouseButtonPress)
    leave(window)
    assert events == [START, (True, SETTLING)]
    assert session.state == IDLE and not session._quiet.isActive()


def test_repeated_border_steps_open_one_session_until_they_stop(
    qapp, qtbot, window,
):
    session = ResizeSession(window)
    events = _watch(session)
    window.resize(620, 400)
    qapp.processEvents()
    assert session.state == IDLE  # Maximize and restore are single steps.
    for width in (600, 580, 560):
        window.resize(width, 400)
        qapp.processEvents()
        assert session.dragging
    qtbot.waitUntil(lambda: session.state == IDLE, timeout=1000)
    assert events == [START, (False, SETTLING)]
    qtbot.wait(200)
    window.resize(640, 400)
    qapp.processEvents()
    assert session.state == IDLE and len(events) == 2


def test_native_border_state_decides_both_ends(qapp, qtbot, window, buttons):
    session = ResizeSession(window)
    events = _watch(session)
    buttons["border"] = True
    window.resize(620, 400)
    qapp.processEvents()
    assert session.dragging  # The very first step already belongs to the drag.
    qtbot.wait(350)
    assert session.dragging  # Holding the border still is not a release.
    buttons["border"] = False
    qtbot.waitUntil(lambda: session.state == IDLE, timeout=1000)
    assert events == [START, (False, SETTLING)]


def test_losing_focus_ends_a_divider_drag_but_not_a_border_drag(qapp, window, buttons):
    session = ResizeSession(window)
    events = _watch(session)
    _mouse(qapp, window.splitter.handle(1), QEvent.MouseButtonPress)
    qapp.sendEvent(window, QEvent(QEvent.WindowDeactivate))
    assert events == [START, (True, SETTLING)]
    buttons["border"] = True
    window.resize(620, 400)
    qapp.processEvents()
    qapp.sendEvent(window, QEvent(QEvent.WindowDeactivate))
    assert session.dragging and len(events) == 3


@pytest.mark.parametrize("leave", ["hide", "close", "showMinimized"])
def test_window_lifecycle_ends_a_border_drag(qapp, window, leave):
    session = ResizeSession(window)
    events = _watch(session)
    for width in (620, 600):
        window.resize(width, 400)
        qapp.processEvents()
    assert session.dragging
    getattr(window, leave)()
    assert events == [START, (True, SETTLING)]
    assert session.state == IDLE


@pytest.mark.parametrize("cancelled", [False, True])
def test_windows_tracker_owns_both_ends(qapp, qtbot, window, cancelled):
    tracker = LiveResizeTracker(window)
    session = ResizeSession(window, tracker)
    events = _watch(session)
    for width in (620, 600):  # Without a sizing loop these are programmatic.
        window.resize(width, 400)
        qapp.processEvents()
    assert events == []
    for _ in range(2):
        tracker.sizing()
        window.resize(window.width() - 20, 400)
        qapp.processEvents()
        qtbot.wait(200)
        assert session.dragging  # No quiet-time guess while Windows knows.
        tracker.finish(cancelled=cancelled)
        assert session.state == IDLE
    assert events == [START, (cancelled, SETTLING)] * 2


def test_cancelled_tracker_drag_reopens_on_its_next_step(qapp, window):
    tracker = LiveResizeTracker(window)
    session = ResizeSession(window, tracker)
    tracker.sizing()
    session.cancel()  # Page switch while the border is still held.
    assert session.state == IDLE
    window.resize(600, 400)
    qapp.processEvents()
    assert session.dragging
    tracker.finish(cancelled=False)
    assert session.state == IDLE


def test_a_splitter_outside_any_session_still_works(qapp, qtbot):
    splitter = PaneSplitter(Qt.Horizontal)
    qtbot.addWidget(splitter)
    splitter.addWidget(QWidget())
    splitter.addWidget(QWidget())
    splitter.resize(400, 200)
    splitter.show()
    handle = splitter.handle(1)
    assert resize_session_for(handle) is None
    _mouse(qapp, handle, QEvent.MouseButtonPress)
    _mouse(qapp, handle, QEvent.MouseButtonRelease)
