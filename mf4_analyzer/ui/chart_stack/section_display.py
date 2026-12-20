"""Coalesce a chart section change without starting a screenshot transition."""
from PyQt5 import sip
from PyQt5.QtCore import QElapsedTimer, QObject, QEvent, QTimer, Qt


class SectionDisplay(QObject):
    """One owner for short layout holds and post-paint quality release.

    Each navigation retires the previous lease. Restore updates and input
    before waiting for paint, so missed paints only delay quality.
    """

    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self.generation = 0
        self.pending = False
        self._updates_owner = None
        self._mouse = False
        self._held = []
        self._waiting = set()
        self._release = QTimer(self)
        self._release.setSingleShot(True)
        self._release.timeout.connect(self._release_next)
        self._previous = None
        self._elapsed = QElapsedTimer()
        self._token = None
        host.installEventFilter(self)

    def reset(self):
        self._restore_updates()
        self._release_quality()
        self.generation += 1
        return self.generation

    def begin(self, canvases, *, update_root=None):
        self.pending = True
        self._token = object()
        # A deferred mount can span a backing-store flush. Include the
        # controls that identify the incoming picture in that case.
        root = self._host if update_root is None else update_root
        self._updates_owner = root if root.updatesEnabled() else None
        self._mouse = not self._host.testAttribute(Qt.WA_TransparentForMouseEvents)
        if self._updates_owner is not None:
            root.setUpdatesEnabled(False)
        if self._mouse:
            self._host.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.include(canvases)

    def include(self, canvases):
        if not self.pending:
            return
        for canvas in canvases:
            if canvas not in self._held and not sip.isdeleted(canvas):
                self._held.append(canvas)
                canvas.hold_discrete_quality(self._token)

    def _restore_updates(self):
        if not self.pending:
            return
        self.pending = False
        if self._mouse:
            self._host.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        owner, self._updates_owner = self._updates_owner, None
        if owner is not None and not sip.isdeleted(owner):
            owner.setUpdatesEnabled(True)

    def commit(self, generation):
        if generation != self.generation or not self.pending:
            return
        self._restore_updates()
        for canvas in self._held:
            if sip.isdeleted(canvas) or not canvas.isVisible():
                continue
            view = canvas._glw.viewport()
            if view.isVisible() and view.updatesEnabled() and not view.size().isEmpty():
                self._waiting.add(view)
                view.installEventFilter(self)
                view.update()
        if not self._waiting:
            self._release_quality()
        else:
            # An occluded/destroyed viewport need not get a paint. Bound the
            # *quality* lease only, independently of updates and input.
            self._elapsed.start()
            self._release.start(300)

    def _release_next(self):
        # Let a pending 150 ms idle decision and its resulting paint finish
        # before offering another pane the same GUI thread. Never wait on a
        # continuous gesture indefinitely, or drain the event loop manually.
        if self._waiting:
            self._release_quality()
            return
        previous = self._previous
        if (previous is not None and not sip.isdeleted(previous)
                and previous.isVisible() and previous.section_quality_pending()
                and self._elapsed.elapsed() < 300):
            self._release.start(self._frame_ms())
            return
        self._previous = None
        while self._held:
            canvas = self._held.pop(0)
            if sip.isdeleted(canvas):
                continue
            canvas.release_discrete_quality(self._token)
            if self._held and canvas.isVisible() and canvas.section_quality_pending():
                self._previous = canvas
                self._elapsed.restart()
                self._release.start(self._frame_ms())
                return
        self._token = None

    def _frame_ms(self):
        screen = self._host.screen()
        hz = screen.refreshRate() if screen is not None else 0
        return max(1, round(1000 / (hz or 60)))

    def _release_quality(self):
        self._release.stop()
        self._previous = None
        for view in self._waiting:
            if not sip.isdeleted(view):
                view.removeEventFilter(self)
        self._waiting.clear()
        held, self._held = self._held, []
        for canvas in held:
            if not sip.isdeleted(canvas):
                canvas.release_discrete_quality(self._token)
        self._token = None

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self._host:
            if kind == QEvent.Hide:
                self._restore_updates()
                self._release_quality()
        elif kind in (QEvent.Paint, QEvent.Hide, QEvent.DeferredDelete) and obj in self._waiting:
            obj.removeEventFilter(self)
            self._waiting.remove(obj)
            if not self._waiting:
                # Run after the actual viewport paint, never inside its filter.
                self._release.start(0)
        return False
