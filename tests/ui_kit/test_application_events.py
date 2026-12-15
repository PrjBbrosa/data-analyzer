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
