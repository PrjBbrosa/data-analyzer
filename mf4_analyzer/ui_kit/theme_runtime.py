"""Apply one theme to the current QApplication on its GUI thread."""

import gc
import logging
import math
from time import perf_counter

from PyQt5 import sip
from PyQt5.QtCore import QObject, QThread, Qt
from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication, QComboBox, QMenu, QToolTip

from .. import theme_choice, windows_shortcuts
from . import control_style, ultraview_style
from .app_icon import apply_app_icon
from .combo_popup_shell import prepare_combo_popup
from .native_window import apply_native_frame
from .stylesheet import apply_stylesheet, prepare_stylesheet
from .theme_paint import refresh_themed_style
from .themes import active

_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")
_switching = False

# Progress milestones: the stylesheet call is ~80% of a switch (plan H0).
_SHEET_START = 0.08
_SHEET_END = 0.85
_REPORT_INTERVAL_S = 0.05
# Estimate for the first switch's stylesheet phase; each switch replaces it.
_sheet_estimate_s = 1.4


class _Progress:
    """Monotonic, throttled progress reports to an optional callback."""

    def __init__(self, callback):
        self._callback = callback
        self._value = 0.0
        self._reported_at = None

    @property
    def enabled(self):
        return self._callback is not None

    def due(self):
        return self._callback is not None and (
            self._reported_at is None or perf_counter() - self._reported_at >= _REPORT_INTERVAL_S)

    def report(self, value, *, throttle=False):
        if self._callback is None or (throttle and not self.due()):
            return
        self._value = max(self._value, min(value, 1.0))
        self._reported_at = perf_counter()
        try:
            self._callback(self._value)
        except Exception:
            # Feedback is cosmetic. An exception must neither abort the switch
            # nor escape the event filter below (PyQt aborts the process on
            # an exception in a Qt virtual), so log it and stop reporting.
            _LOGGER.exception("theme switch progress callback failed; no further progress")
            self._callback = None


# Widgets sampled for the heartbeat. An application-wide Python filter would
# cross into Python for every one of the tens of thousands of events the
# repolish sends (about 90 ms on Cocoa); a sample keeps ~50 ms ticks for a
# fraction of that.
_HEARTBEAT_SAMPLES = 200


class _SheetHeartbeat(QObject):
    """Report progress while Qt clears and/or installs the stylesheet.

    Qt sends widget events synchronously during style changes. A filter
    on a sample of widgets reports periodically without consuming events.
    """

    def __init__(self, progress, expected_s):
        super().__init__()
        self._progress = progress
        self._expected_s = max(expected_s, 0.05)
        self._start = perf_counter()

    def eventFilter(self, _obj, _event):
        if self._progress.due():
            elapsed = perf_counter() - self._start
            # Approaches the phase end without reaching it: about 86% of the
            # phase at the expected time, so a slow switch still moves.
            fraction = 1.0 - math.exp(-2.0 * elapsed / self._expected_s)
            self._progress.report(_SHEET_START + (_SHEET_END - _SHEET_START) * fraction)
        return False


def _dismiss_transients(app):
    QToolTip.hideText()
    for widget in app.topLevelWidgets():
        if sip.isdeleted(widget) or not widget.isVisible():
            continue
        if isinstance(widget, QMenu) or widget.windowType() in (Qt.Popup, Qt.ToolTip):
            widget.hide()


def _is_window(widget):
    return widget.isWindow()


def _activate(name):
    active._load(name)
    theme_choice.set_current_theme(name)
    control_style._refresh_theme_tokens()
    ultraview_style._refresh_theme_tokens()


def _refresh_widgets(widgets, progress):
    refreshed = 0
    total = max(len(widgets), 1)
    for index, widget in enumerate(widgets):
        progress.report(_SHEET_END + (1.0 - _SHEET_END) * index / total, throttle=True)
        if sip.isdeleted(widget):
            continue
        combo_prepared = isinstance(widget, QComboBox) and widget.property("_tracelabPopupPrepared")
        if combo_prepared:
            prepare_combo_popup(widget)
        has_style = refresh_themed_style(widget)
        refresh = getattr(widget, "refresh_theme", None)
        if refresh is not None:
            refresh()
        if combo_prepared or has_style or refresh is not None:
            refreshed += 1
    return refreshed


def _apply_sheet(app, prepared, progress, *, reinstall):
    global _sheet_estimate_s
    # Hold a Python wrapper for every widget across the repolish. Python event
    # filters see the events it sends to each widget; for a widget with no
    # live wrapper sip builds one per event and drops it again. Holding them
    # took a Cocoa switch from ~1720 ms to ~1265 ms (plan §4).
    widgets = app.allWidgets()
    heartbeat = None
    sampled = []
    if progress.enabled:
        heartbeat = _SheetHeartbeat(progress, _sheet_estimate_s)
        sampled = widgets[::max(1, len(widgets) // _HEARTBEAT_SAMPLES)]
        for widget in sampled:
            widget.installEventFilter(heartbeat)
    start = perf_counter()
    try:
        phases = apply_stylesheet(app, prepared, restore_palette=True, reinstall=reinstall)
    finally:
        if heartbeat is not None:
            for widget in sampled:
                if not sip.isdeleted(widget):
                    widget.removeEventFilter(heartbeat)
            heartbeat.deleteLater()
        del widgets, sampled
    _sheet_estimate_s = perf_counter() - start
    return _sheet_estimate_s, phases


def switch_theme(app, name: str, *, progress=None, present=None) -> bool | None:
    """Apply the theme and return the preference write result.

    ``progress`` receives non-decreasing fractions in [0, 1] while the GUI
    thread is busy, ending with 1.0 on success; a caller can repaint a
    feedback surface from it but must not process events. A reentrant
    request or selecting the active theme returns None.
    ``present`` may publish the prepared client frame before the native
    frame changes, without dispatching input or timers.
    """
    global _switching
    if app is not QApplication.instance() or QThread.currentThread() != app.thread():
        raise RuntimeError("Theme changes require the QApplication GUI thread")
    if name not in theme_choice.THEME_IDS:
        raise ValueError(f"unknown theme {name!r}")
    previous = active.theme_id()
    if _switching or name == previous:
        return None

    start = perf_counter()
    reporter = _Progress(progress)
    _switching = True
    try:
        reporter.report(0.0)
        _dismiss_transients(app)
        previous_sheet = app.styleSheet() if app.platformName() == "windows" else ""
        previous_palette = QPalette(app.palette()) if previous_sheet else None
        prepare_start = perf_counter()
        try:
            _activate(name)
            prepared = prepare_stylesheet()
        except Exception:
            # No Qt state has been changed yet. Restore the same inputs that
            # the live widgets still use, then let the resource error surface.
            _activate(previous)
            raise
        prepare_s = perf_counter() - prepare_start
        try:
            reporter.report(_SHEET_START)
            sheet_s, (palette_s, clear_s, install_s) = _apply_sheet(
                app, prepared, reporter, reinstall=bool(previous_sheet),
            )
        except Exception:
            if previous_sheet:
                _activate(previous)
                app.setPalette(previous_palette)
                app.setStyleSheet(previous_sheet)
            raise
        reporter.report(_SHEET_END)
        # Parents can own child presentation, so finish those hooks before
        # notifying surfaces such as MainWindow that capture the final frame.
        # A cyclic GC pass during the walk can collect a Python-owned widget,
        # and sip then deletes its C++ children under wrappers this loop
        # already holds (seen as "QLineEdit has been deleted" mid-sort). Hold
        # collection for the walk; deletions the hooks cause themselves are
        # still caught by the isdeleted checks below.
        collecting = gc.isenabled()
        gc.disable()
        try:
            try:
                live = [widget for widget in app.allWidgets() if not sip.isdeleted(widget)]
                widgets = sorted(live, key=_is_window)
                walk_start = perf_counter()
                refreshed = _refresh_widgets(widgets, reporter)
                walk_s = perf_counter() - walk_start
            finally:
                if collecting:
                    gc.enable()
            if present is not None:
                reporter.report(1.0)
                present()
        finally:
            # The new sheet is installed even if a refresh hook raised.
            frame_start = perf_counter()
            apply_native_frame(app)
            apply_app_icon(app)
            frame_s = perf_counter() - frame_start
        save_start = perf_counter()
        saved = theme_choice.write_theme_preference(name)
        save_s = perf_counter() - save_start
        windows_shortcuts.request_sync(name)
        if present is None:
            reporter.report(1.0)
        _LOGGER.info("theme switched %s → %s in %.1f ms (sheet %.1f ms, hooks %.1f ms; "
                     "%d widgets, saved=%s) "
                     "[prepare %.1f ms, native frame %.1f ms, palette %.1f ms, "
                     "clear %.1f ms, install %.1f ms, save %.1f ms]",
                     previous, name, (perf_counter() - start) * 1000, sheet_s * 1000,
                     walk_s * 1000, refreshed, saved, prepare_s * 1000, frame_s * 1000,
                     palette_s * 1000, clear_s * 1000, install_s * 1000, save_s * 1000)
        return saved
    finally:
        _switching = False
