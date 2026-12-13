"""The color groups of the theme this process runs with.

Every consumer outside ``ui_kit/themes/`` reads colors from here, never from
a concrete theme module (``tests/ui_kit/test_theme_registry.py`` guards it).
The theme is resolved once by :mod:`mf4_analyzer.theme_choice` when this
module is first imported; entry points must call ``select_theme`` before
importing ``ui_kit``.
"""
from ...theme_choice import active_theme_name

THEME_ID = active_theme_name()

if THEME_ID == "graphite":
    from .graphite import (
        APP_PALETTE,
        BATCH_COLORS,
        COCKPIT_COLORS,
        CONTROL_COLORS,
        CONTROL_ICON_COLORS,
        CONTROL_ROLE_COLORS,
        DBC_COLORS,
        DECORATIVE_EFFECTS,
        DIALOG_COLORS,
        EXPRESSION_COLORS,
        IMPORT_FEEDBACK_COLORS,
        PLOT_COLORS,
        QSS_ALPHA_COLORS,
        SURFACE_COLORS,
        THEME_NAME,
        ULTRAVIEW_COLORS,
        ULTRAVIEW_FRAME_ALPHA,
        ULTRAVIEW_FRAME_COLORS,
        VIEW_CHROME_COLORS,
        WORKSPACE_COLORS,
    )
else:
    from .batch import BATCH_COLORS
    from .cockpit import COCKPIT_COLORS
    from .dialogs import DBC_COLORS, DIALOG_COLORS, EXPRESSION_COLORS
    from .import_feedback import IMPORT_FEEDBACK_COLORS
    from .precision_light import (
        APP_PALETTE,
        CONTROL_COLORS,
        CONTROL_ICON_COLORS,
        CONTROL_ROLE_COLORS,
        DECORATIVE_EFFECTS,
        PLOT_COLORS,
        QSS_ALPHA_COLORS,
        SURFACE_COLORS,
        THEME_NAME,
    )
    from .ultraview import ULTRAVIEW_COLORS, ULTRAVIEW_FRAME_ALPHA, ULTRAVIEW_FRAME_COLORS
    from .view_chrome import VIEW_CHROME_COLORS
    from .workspace import WORKSPACE_COLORS

COLOR_GROUP_NAMES = (
    "CONTROL_COLORS",
    "SURFACE_COLORS",
    "CONTROL_ICON_COLORS",
    "VIEW_CHROME_COLORS",
    "BATCH_COLORS",
    "DBC_COLORS",
    "EXPRESSION_COLORS",
    "IMPORT_FEEDBACK_COLORS",
    "CONTROL_ROLE_COLORS",
    "PLOT_COLORS",
    "WORKSPACE_COLORS",
    "DIALOG_COLORS",
    "ULTRAVIEW_COLORS",
    "ULTRAVIEW_FRAME_COLORS",
    "COCKPIT_COLORS",
)
"""Hex groups every theme must provide with identical key sets."""

ALPHA_GROUP_NAMES = ("QSS_ALPHA_COLORS", "ULTRAVIEW_FRAME_ALPHA")
"""rgba() groups: QSS-only, never passed to hex helpers or ``QColor(str)``."""

# ``APP_PALETTE`` is ``None`` for a theme that installs no application QPalette
# (Precision Light), else role -> hex for ``app_palette.build_app_palette``.

__all__ = [
    "THEME_ID", "THEME_NAME", "DECORATIVE_EFFECTS", "APP_PALETTE", "COLOR_GROUP_NAMES", "ALPHA_GROUP_NAMES",
    *COLOR_GROUP_NAMES, *ALPHA_GROUP_NAMES,
]
