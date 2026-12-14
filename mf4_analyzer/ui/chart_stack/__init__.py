"""chart_stack package — same-named package replacing chart_stack.py.

Re-exports the full public surface so all import paths are zero-change.
"""
# Monkeypatch anchor: tests patch "mf4_analyzer.ui.chart_stack.QFileDialog".
# Importing QFileDialog here so the name exists in THIS namespace, making it
# the target monkeypatch expects. The actual call in toolbar.save_figure()
# uses a sys.modules lookup so it picks up this namespace's binding.
from PyQt5.QtWidgets import QFileDialog  # noqa: F401 — monkeypatch anchor
# Sub-module re-exports (all public names used by application code + tests)
from ._helpers import (
    _apply_mdi_icons,
    _MDI_NAV_ICONS,
    _BOTTOM_HINT_PERSISTENT,
    _STATS_STRIP_ENABLED,
    CHART_HINT_BAR_HEIGHT,
    STATUS_HINT_BAR_HEIGHT,
    ULTRAVIEW_HINT_BAR_HEIGHT,
    _HIDPI_EXPORT_SCALE,
    _grab_pixmap_hidpi,
    _pixmap_as_device_pixels,
    _format_mini_html,
    _strip_subplots_action,
    _find_action,
    _install_nav_shortcuts,
    _install_button_shortcut,
    _vline,
    _icon_color,
    _icon_active,
    _TOOLBAR_COMPACT_WIDTH,
    _QT_WIDGETSIZE_MAX,
    _NAV_SHORTCUTS,
    _TIME_CARD_SHORTCUTS,
    _MODE_TO_INDEX,
    _INDEX_TO_MODE,
)
from .cursor_pill import (
    CursorPill,
    _QualityStatusIndicator,
    _cursor_html_sep,
)
from .toolbar import (
    DEFAULT_CHART_TICK_DENSITY,
    PgNavigationToolbar,
    _TickDensityPopover,
)
from .cards import (
    _ChartCard,
    TimeChartCard,
)
from .stack import ChartStack

def __getattr__(name):
    # The old re-exports remain readable for third-party callers. Internal
    # consumers use the live accessors, without a module-level color snapshot.
    if name == "_CURSOR_HTML_SEP":
        return _cursor_html_sep()
    if name == "_ICON_COLOR":
        return _icon_color()
    if name == "_ICON_ACTIVE":
        return _icon_active()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    # Application-level public names
    "ChartStack",
    # Test-imported names
    "CursorPill",
    "TimeChartCard",
    "_ChartCard",
    "_CURSOR_HTML_SEP",
    "_apply_mdi_icons",
    "_MDI_NAV_ICONS",
    "_BOTTOM_HINT_PERSISTENT",
    "_STATS_STRIP_ENABLED",
    "CHART_HINT_BAR_HEIGHT",
    "STATUS_HINT_BAR_HEIGHT",
    "ULTRAVIEW_HINT_BAR_HEIGHT",
    # Additional helpers (re-exported for completeness)
    "PgNavigationToolbar",
    "DEFAULT_CHART_TICK_DENSITY",
    "_TickDensityPopover",
    "_QualityStatusIndicator",
    "_grab_pixmap_hidpi",
    "_pixmap_as_device_pixels",
    "_format_mini_html",
    "_strip_subplots_action",
    "_find_action",
    "_install_nav_shortcuts",
    "_install_button_shortcut",
    "_vline",
    "_HIDPI_EXPORT_SCALE",
    "_ICON_COLOR",
    "_ICON_ACTIVE",
    "_TOOLBAR_COMPACT_WIDTH",
    "_QT_WIDGETSIZE_MAX",
    "_NAV_SHORTCUTS",
    "_TIME_CARD_SHORTCUTS",
    "_MODE_TO_INDEX",
    "_INDEX_TO_MODE",
]
