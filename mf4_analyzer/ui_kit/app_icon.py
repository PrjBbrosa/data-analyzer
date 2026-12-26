"""The application icon, which follows the active theme.

``QApplication.setWindowIcon`` covers title bars, dialogs, the Windows taskbar
and Alt-Tab, and the macOS Dock. Windows shortcuts hold their own icon; see
``mf4_analyzer.windows_shortcuts``.
"""
from __future__ import annotations

import logging

from PyQt5.QtCore import QSize
from PyQt5.QtGui import QIcon

from .. import theme_choice
from ..app_meta import APP_ICON_SIZES, app_icon_path

_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")


def load_app_icon(theme: str | None = None) -> QIcon | None:
    """Multi-resolution icon for a theme, or ``None`` when its files are missing.

    Uses pre-rendered PNGs (not .ico/.icns), so it does not depend on which
    Qt image-format plugins are installed.
    """
    theme = theme or theme_choice.active_theme_name()
    icon = QIcon()
    for size in APP_ICON_SIZES:
        png = app_icon_path(theme, size)
        if png.exists():
            icon.addFile(str(png), QSize(size, size))
    return None if icon.isNull() else icon


def apply_app_icon(app) -> bool:
    """Give the running application the active theme's icon."""
    theme = theme_choice.active_theme_name()
    icon = load_app_icon(theme)
    if icon is None:
        _LOGGER.warning("application icon files for theme %r are missing", theme)
        return False
    app.setWindowIcon(icon)
    return True
