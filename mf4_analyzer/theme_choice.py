"""Resolve the startup theme and track the current GUI theme.

Import-safe: preference helpers import QtCore on demand.
Startup priority is TRACELAB_THEME, the saved selection, then the default.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

DEFAULT_THEME = "precision_light"
THEME_IDS = ("precision_light", "graphite")
THEME_LABELS = {"precision_light": "Precision Light", "graphite": "石墨"}
ENV_VAR = "TRACELAB_THEME"
SETTINGS_KEY = "appearance/theme"
# Same store as ``mf4_analyzer.ui.recent_files.SETTINGS_ORG/SETTINGS_APP``;
# duplicated here because importing ``ui`` would load the GUI.
SETTINGS_ORG = "MF4Analyzer"
SETTINGS_APP = "DataAnalyzer"

_startup: str | None = None
_current: str | None = None


def _validated(name: object, source: str) -> str | None:
    if name is None or name == "":
        return None
    text = str(name)
    if text in THEME_IDS:
        return text
    logger.warning("ignoring unknown theme %r from %s", text, source)
    return None


def select_theme(name: object) -> None:
    """Record the entry point's startup preference before importing the UI."""
    global _startup
    _startup = _validated(name, "select_theme")


def startup_theme_name() -> str:
    return _validated(os.environ.get(ENV_VAR), ENV_VAR) or _startup or DEFAULT_THEME


def active_theme_name() -> str:
    return _current or startup_theme_name()


def set_current_theme(name: str) -> None:
    """Record the running theme after its groups have been loaded."""
    if name not in THEME_IDS:
        raise ValueError(f"unknown theme {name!r}")
    global _current
    _current = name


def environment_theme_override() -> str | None:
    name = os.environ.get(ENV_VAR)
    return name if name in THEME_IDS else None


def _settings():
    from PyQt5.QtCore import QSettings

    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def read_theme_preference() -> str | None:
    """Saved theme id, or ``None`` when unset or unreadable."""
    value = _settings().value(SETTINGS_KEY)
    return _validated(value, f"QSettings {SETTINGS_KEY}")


def write_theme_preference(name: str) -> bool:
    """Persist a theme id for the next start and report the backend result."""
    if name not in THEME_IDS:
        raise ValueError(f"unknown theme {name!r}")
    settings = _settings()
    before = settings.value(SETTINGS_KEY)
    settings.setValue(SETTINGS_KEY, name)
    settings.sync()
    if settings.status() != settings.NoError:
        logger.warning("could not write theme preference %r: QSettings status %s",
                       name, settings.status())
        # Qt settings objects can share an in-process cache even after a failed
        # sync. Restore its previous value before it is read again.
        if before is None:
            settings.remove(SETTINGS_KEY)
        else:
            settings.setValue(SETTINGS_KEY, before)
        return False
    return True
