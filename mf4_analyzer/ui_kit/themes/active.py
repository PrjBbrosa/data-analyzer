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
        BATCH_COLORS,
        CONTROL_COLORS,
        CONTROL_ICON_COLORS,
        DBC_COLORS,
        EXPRESSION_COLORS,
        IMPORT_FEEDBACK_COLORS,
        SURFACE_COLORS,
        THEME_NAME,
        VIEW_CHROME_COLORS,
    )
else:
    from .batch import BATCH_COLORS
    from .dialogs import DBC_COLORS, EXPRESSION_COLORS
    from .import_feedback import IMPORT_FEEDBACK_COLORS
    from .precision_light import CONTROL_COLORS, CONTROL_ICON_COLORS, SURFACE_COLORS, THEME_NAME
    from .view_chrome import VIEW_CHROME_COLORS

COLOR_GROUP_NAMES = (
    "CONTROL_COLORS",
    "SURFACE_COLORS",
    "CONTROL_ICON_COLORS",
    "VIEW_CHROME_COLORS",
    "BATCH_COLORS",
    "DBC_COLORS",
    "EXPRESSION_COLORS",
    "IMPORT_FEEDBACK_COLORS",
)
"""Groups every theme must provide with identical key sets."""

__all__ = ["THEME_ID", "THEME_NAME", "COLOR_GROUP_NAMES", *COLOR_GROUP_NAMES]
