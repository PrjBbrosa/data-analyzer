"""Central QComboBox popup chrome and sizing.

QComboBox popups are rendered in a top-level private container
(``QComboBoxPrivateContainer``). Styling only the inner item view is not
enough: the native popup window can draw an opaque square frame or shadow for
one frame before the rounded list paints. This module prepares the popup
window, list view, viewport background, and width from one application-level
event filter so individual combo call sites do not carry popup policy.
"""
from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtGui import QColor, QPalette
from PyQt5.QtWidgets import QComboBox, QFrame

from .application_events import install_application_event_filter
from .popup_shell import apply_popup_shell
from .themes.active import CONTROL_ROLE_COLORS, SURFACE_COLORS
from .theme_paint import theme_text


_MAX_QWIDGET_SIZE = 16777215
_POPUP_PREPARE_EVENTS = (QEvent.Polish, QEvent.Show, QEvent.MouseButtonPress, QEvent.FocusIn)

def _popup_view_qss():
    return f"""
QAbstractItemView {{
    padding: 4px;
    border: 1px solid {SURFACE_COLORS["SURFACE_STRONG_HAIRLINE"]};
    border-radius: 8px;
    background-color: {SURFACE_COLORS["SURFACE_PANEL_BG"]};
    outline: none;
    selection-background-color: transparent;
    selection-color: {SURFACE_COLORS["SURFACE_BODY_TEXT"]};
}}
QAbstractItemView::item {{
    min-height: 24px;
    padding: 4px 8px;
    border: none;
    border-radius: 6px;
    background-color: {SURFACE_COLORS["SURFACE_PANEL_BG"]};
    color: {SURFACE_COLORS["SURFACE_BODY_TEXT"]};
}}
QAbstractItemView::item:hover,
QAbstractItemView::item:selected {{
    border: none;
    border-radius: 6px;
    background-color: {CONTROL_ROLE_COLORS["CONTROL_ITEM_SELECTED_BG"]};
    color: {CONTROL_ROLE_COLORS["CONTROL_ITEM_SELECTED_TEXT"]};
}}
"""


def _channel_config_popup_view_qss():
    return theme_text("""
    QAbstractItemView {
        padding: 6px;
        border: 1px solid {{SURFACE_STRONG_HAIRLINE}};
        border-radius: 10px;
        background-color: {{SURFACE_PANEL_BG}};
        outline: none;
        selection-background-color: transparent;
        selection-color: {{WORKSPACE_CHANNEL_CONFIG_POPUP_SELECTION_TEXT}};
    }
    QAbstractItemView::item {
        min-height: 30px;
        padding: 5px 10px;
        border: none;
        border-radius: 7px;
        background-color: {{SURFACE_PANEL_BG}};
        color: {{SURFACE_BODY_TEXT}};
    }
    QAbstractItemView::item:hover,
    QAbstractItemView::item:selected {
        border: none;
        border-radius: 7px;
        background-color: {{WORKSPACE_CHANNEL_CONFIG_POPUP_ITEM_HOVER_BG}};
        color: {{WORKSPACE_CHANNEL_CONFIG_POPUP_ITEM_HOVER_TEXT}};
    }
    """)



def _apply_shell(window):
    """Apply a transparent, frameless shell to a popup window once."""
    changed = apply_popup_shell(window)
    if changed:
        # QComboBoxPrivateContainer paints its own square frame.  This is
        # deliberately combo-specific, not a generic popup-shell concern.
        window.setStyleSheet(
            "QComboBoxPrivateContainer, QFrame { "
            "border: none; background: transparent; }"
        )
    return changed


def _int_property(widget, name):
    value = widget.property(name)
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _apply_view_chrome(view, *, popup_qss=None):
    if view is None:
        return
    view.setFrameShape(QFrame.NoFrame)
    view.setLineWidth(0)
    view.setMidLineWidth(0)
    view.setAttribute(Qt.WA_StyledBackground, True)
    stylesheet = _popup_view_qss() if popup_qss is None else popup_qss
    if view.styleSheet() != stylesheet:
        view.setStyleSheet(stylesheet)
    # Item delegates paint the selected row with the palette Highlight, which
    # the combo inherits from its text-selection color; dropdown rows use the
    # item-selection role instead (the two differ in graphite, spec §3.3).
    view_palette = QPalette()
    view_palette.setColor(QPalette.Highlight, QColor(CONTROL_ROLE_COLORS["CONTROL_ITEM_SELECTED_BG"]))
    view_palette.setColor(
        QPalette.HighlightedText, QColor(CONTROL_ROLE_COLORS["CONTROL_ITEM_SELECTED_TEXT"])
    )
    view.setPalette(view_palette)

    viewport = view.viewport()
    if viewport is not None:
        palette = QPalette()
        surface = SURFACE_COLORS["SURFACE_PANEL_BG"]
        palette.setColor(QPalette.Base, QColor(surface))
        palette.setColor(QPalette.Window, QColor(surface))
        viewport.setPalette(palette)
        viewport.setAutoFillBackground(True)
        viewport.setStyleSheet(f"background-color: {surface};")


def _sync_popup_width(combo, view):
    if combo is None or view is None:
        return
    fixed = _int_property(combo, "popupWidth")
    if fixed is not None:
        view.setMinimumWidth(fixed)
        view.setMaximumWidth(fixed)
        return

    minimum = _int_property(combo, "popupMinWidth")
    maximum = _int_property(combo, "popupMaxWidth")
    width = max(1, combo.width())
    if minimum is None and maximum is None:
        view.setMinimumWidth(width)
        view.setMaximumWidth(width)
        return
    if minimum is not None:
        width = max(width, minimum)
    view.setMinimumWidth(width)
    if maximum is not None:
        view.setMaximumWidth(max(width, maximum))
    else:
        view.setMaximumWidth(_MAX_QWIDGET_SIZE)


def _popup_views(combo):
    views = []
    view = combo.view()
    if view is not None:
        views.append(view)
    completer = combo.completer()
    if completer is not None:
        popup = completer.popup()
        if popup is not None and popup not in views:
            views.append(popup)
    return views


def prepare_combo_popup(combo):
    """Prepare popup shell, first-frame background, and width.

    Dynamic properties:
    - ``popupWidth`` fixes the popup width.
    - ``popupMinWidth`` and ``popupMaxWidth`` bound the popup width.
    """
    if not isinstance(combo, QComboBox):
        return combo
    combo.setProperty("_tracelabPopupPrepared", True)
    popup_qss = (
        _channel_config_popup_view_qss()
        if combo.property("popupStyle") == "channel-config"
        else _popup_view_qss()
    )
    for view in _popup_views(combo):
        _apply_view_chrome(view, popup_qss=popup_qss)
        _apply_shell(view.window())
        _sync_popup_width(combo, view)
    return combo


class _ComboPopupShellFilter(QObject):
    """Application event filter that prepares every combo dropdown."""

    def eventFilter(self, obj, event):
        event_type = event.type()
        if event_type in _POPUP_PREPARE_EVENTS:
            if isinstance(obj, QComboBox):
                # A hidden state holder behind a segmented editor has no
                # dropdown. Keep Show/Focus/press intact if it ever becomes
                # a real editor, including after a method or theme switch.
                if event_type == QEvent.Polish and obj.property("popupValueOnly"):
                    return False
                prepare_combo_popup(obj)
        if event_type == QEvent.Show:
            if obj.metaObject().className() == "QComboBoxPrivateContainer":
                if _apply_shell(obj):
                    obj.show()
        return False


_filter_ref = []


def install_combo_popup_shell(app):
    """Install the combo-popup shell filter on ``app`` idempotently."""
    if _filter_ref:
        return _filter_ref[0]
    filt = _ComboPopupShellFilter(app)
    install_application_event_filter(app, filt, _POPUP_PREPARE_EVENTS)
    _filter_ref.append(filt)
    return filt
