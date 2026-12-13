"""Which UI theme this process uses, chosen once before ``ui_kit`` loads.

Import-safe: stdlib only at module import (``PyQt5.QtCore`` is imported inside
the preference helpers), so entry points can call it before any GUI module.

Theme colors are bound into module constants when ``ui_kit`` is imported, so
the choice is frozen the first time :func:`active_theme_name` runs. A later
:func:`select_theme` with a different name is a programming error, not a
silent switch. Switching themes therefore takes a restart (spec D1).

Priority: ``TRACELAB_THEME`` (tests and probes) > :func:`select_theme`
(entry points pass the saved preference) > :data:`DEFAULT_THEME`.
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

_selected: str | None = None
_frozen: str | None = None


def _validated(name: object, source: str) -> str | None:
    if name is None or name == "":
        return None
    text = str(name)
    if text in THEME_IDS:
        return text
    logger.warning("ignoring unknown theme %r from %s", text, source)
    return None


def select_theme(name: object) -> None:
    """Record the entry point's choice; ``None`` or unknown keeps the default."""
    global _selected
    chosen = _validated(name, "select_theme")
    if _frozen is not None:
        if (environment_theme_override() or chosen or DEFAULT_THEME) != _frozen:
            raise RuntimeError(
                f"theme already frozen as {_frozen!r}; select_theme must run before ui_kit is imported"
            )
        return
    _selected = chosen


def active_theme_name() -> str:
    """Resolve and freeze the theme for this process."""
    global _frozen
    if _frozen is None:
        _frozen = _validated(os.environ.get(ENV_VAR), ENV_VAR) or _selected or DEFAULT_THEME
    return _frozen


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
        # sync. Restore its previous value before the menu reads it again.
        if before is None:
            settings.remove(SETTINGS_KEY)
        else:
            settings.setValue(SETTINGS_KEY, before)
        return False
    return True
