from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject

from mf4_analyzer.ui_kit.application_events import (
    install_application_event_filter,
    remove_application_event_filter,
)


def test_windows_routes_only_matching_events_in_install_order(qapp, monkeypatch):
    monkeypatch.setattr(qapp, "platformName", lambda: "windows")
    calls = []

    class Listener(QObject):
        def __init__(self, name, consumed=False):
            super().__init__()
            self.name = name
            self.consumed = consumed

        def eventFilter(self, watched, event):
            calls.append((self.name, event.type()))
            return self.consumed

    watched = QObject()
    first = Listener("first")
    second = Listener("second", consumed=True)
    install_application_event_filter(qapp, first, (QEvent.User, QEvent.StyleChange))
    install_application_event_filter(qapp, second, (QEvent.User,))
    try:
        qapp.sendEvent(watched, QEvent(QEvent.StyleChange))
        qapp.sendEvent(watched, QEvent(QEvent.User))
        assert calls == [("first", QEvent.StyleChange), ("second", QEvent.User)]
        calls.clear()

        remove_application_event_filter(qapp, second)
        install_application_event_filter(qapp, second, (QEvent.StyleChange,))
        sip.delete(first)
        qapp.sendEvent(watched, QEvent(QEvent.User))
        qapp.sendEvent(watched, QEvent(QEvent.StyleChange))
        assert calls == [("second", QEvent.StyleChange)]
    finally:
        if not sip.isdeleted(first):
            remove_application_event_filter(qapp, first)
        remove_application_event_filter(qapp, second)
        dispatch = qapp._tracelab_application_events
        qapp.removeEventFilter(dispatch)
        sip.delete(dispatch)
        del qapp._tracelab_application_events


def test_windows_dispatch_is_detached_before_late_menu_destruction():
    """Run a real quit without shutting down the shared pytest QApplication."""
    import os
    import subprocess
    import sys
    import textwrap

    script = textwrap.dedent("""
        from PyQt5 import sip
        from PyQt5.QtCore import QEvent, QObject, QTimer
        from PyQt5.QtWidgets import QApplication, QMenu
        from mf4_analyzer.ui_kit.application_events import (
            _ApplicationEvents, install_application_event_filter,
        )

        app = QApplication([])
        app.platformName = lambda: 'windows'
        events = []
        original = _ApplicationEvents.eventFilter

        def record(self, obj, event):
            events.append(int(event.type()))
            return original(self, obj, event)

        _ApplicationEvents.eventFilter = record
        listener = QObject(app)
        install_application_event_filter(app, listener, (QEvent.User,))
        menu = QMenu()
        menu.addMenu('axis').addAction('auto')
        app.sendEvent(menu, QEvent(QEvent.User))
        assert QEvent.User in events
        QTimer.singleShot(0, app.quit)
        assert app.exec_() == 0

        # Even events not routed to a listener create SIP wrappers when the
        # Python event filter is entered. Observe the dispatcher itself.
        events.clear()
        sip.delete(menu)
        assert not events, events
    """)
    subprocess.run(
        [sys.executable, "-c", script], check=True, timeout=30,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
    )
