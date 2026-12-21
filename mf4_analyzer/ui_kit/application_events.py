"""Dispatch Windows application event filters by the events they handle."""

from functools import partial
from weakref import ref

from PyQt5 import sip
from PyQt5.QtCore import QObject


class _ApplicationEvents(QObject):
    def __init__(self, app):
        super().__init__(app)
        self._filters = {}
        self._by_type = {}
        app.aboutToQuit.connect(self._detach)

    def _detach(self):
        # Parentless menus can outlive exec_(). Even an ignored destruction
        # event creates wrappers on entry to Python, which can reorganize the
        # SIP object map while its exit visitor is walking it.
        self.parent().removeEventFilter(self)

    def add(self, listener, event_types):
        self.remove(listener)
        key = id(listener)
        destroyed = partial(self._drop, key)
        self._filters[key] = event_types, destroyed
        listener.destroyed.connect(destroyed)
        entry = key, ref(listener)
        for event_type in event_types:
            # Qt calls the most recently installed filter first.
            self._by_type[event_type] = (entry, *self._by_type.get(event_type, ()))

    def remove(self, listener):
        destroyed = self._drop(id(listener))
        if destroyed is not None:
            listener.destroyed.disconnect(destroyed)

    def _drop(self, key):
        registration = self._filters.pop(key, None)
        if registration is None:
            return None
        event_types, destroyed = registration
        for event_type in event_types:
            self._by_type[event_type] = tuple(
                entry for entry in self._by_type[event_type] if entry[0] != key
            )
        return destroyed

    def eventFilter(self, watched, event):  # noqa: N802
        for key, listener_ref in self._by_type.get(event.type(), ()):
            listener = listener_ref()
            if (key in self._filters and listener is not None and not sip.isdeleted(listener)
                    and listener.eventFilter(watched, event)):
                return True
        return False


def install_application_event_filter(app, listener, event_types):
    if app.platformName() != "windows":
        app.installEventFilter(listener)
        return
    dispatch = getattr(app, "_tracelab_application_events", None)
    if dispatch is None:
        dispatch = _ApplicationEvents(app)
        app.installEventFilter(dispatch)
        app._tracelab_application_events = dispatch
    dispatch.add(listener, event_types)


def remove_application_event_filter(app, listener):
    if app.platformName() != "windows":
        app.removeEventFilter(listener)
        return
    dispatch = getattr(app, "_tracelab_application_events", None)
    if dispatch is not None:
        dispatch.remove(listener)
