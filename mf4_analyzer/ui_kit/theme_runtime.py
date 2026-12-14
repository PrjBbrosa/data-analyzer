"""Apply one theme to the current QApplication on its GUI thread."""

import gc
import logging
from time import perf_counter

from PyQt5 import sip
from PyQt5.QtCore import QThread, Qt
from PyQt5.QtWidgets import QApplication, QComboBox, QMenu, QToolTip

from .. import theme_choice
from . import control_style, ultraview_style
from .combo_popup_shell import prepare_combo_popup
from .stylesheet import apply_stylesheet, prepare_stylesheet
from .theme_paint import refresh_themed_style
from .themes import active

_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")
_switching = False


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


def _refresh_widgets(widgets):
    refreshed = 0
    for widget in widgets:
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


def switch_theme(app, name: str) -> bool | None:
    """Apply the theme and return the preference write result.

    A reentrant request or selecting the active theme returns None.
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
    _switching = True
    try:
        _dismiss_transients(app)
        try:
            _activate(name)
            prepared = prepare_stylesheet()
        except Exception:
            # No Qt state has been changed yet. Restore the same inputs that
            # the live widgets still use, then let the resource error surface.
            _activate(previous)
            raise
        apply_stylesheet(app, prepared, restore_palette=True)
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
            live = [widget for widget in app.allWidgets() if not sip.isdeleted(widget)]
            widgets = sorted(live, key=_is_window)
            refreshed = _refresh_widgets(widgets)
        finally:
            if collecting:
                gc.enable()
        saved = theme_choice.write_theme_preference(name)
        _LOGGER.info("theme switched %s → %s in %.1f ms (%d widgets, saved=%s)",
                     previous, name, (perf_counter() - start) * 1000, refreshed, saved)
        return saved
    finally:
        _switching = False
