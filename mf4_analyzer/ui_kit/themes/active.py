"""Stable, read-only views of the running theme's color groups."""
from types import MappingProxyType
from typing import NamedTuple

from ...theme_choice import DEFAULT_THEME, active_theme_name, set_current_theme
from . import batch, cockpit, dialogs, graphite, import_feedback, precision_light, quickref
from . import ultraview, view_chrome, workspace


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
    "QUICKREF_COLORS",
)
"""Hex groups every theme must provide with identical key sets."""

ALPHA_GROUP_NAMES = ("QSS_ALPHA_COLORS", "ULTRAVIEW_FRAME_ALPHA")
"""rgba() groups: QSS-only, never passed to hex helpers or ``QColor(str)``."""

_LIGHT_AREA_MODULES = {
    "BATCH_COLORS": batch,
    "COCKPIT_COLORS": cockpit,
    "DBC_COLORS": dialogs,
    "DIALOG_COLORS": dialogs,
    "EXPRESSION_COLORS": dialogs,
    "IMPORT_FEEDBACK_COLORS": import_feedback,
    "QUICKREF_COLORS": quickref,
    "ULTRAVIEW_COLORS": ultraview,
    "ULTRAVIEW_FRAME_ALPHA": ultraview,
    "ULTRAVIEW_FRAME_COLORS": ultraview,
    "VIEW_CHROME_COLORS": view_chrome,
    "WORKSPACE_COLORS": workspace,
}
_THEMES = {DEFAULT_THEME: precision_light, "graphite": graphite}
_GROUP_NAMES = COLOR_GROUP_NAMES + ALPHA_GROUP_NAMES
_LIGHT_GROUPS = {
    group: getattr(_LIGHT_AREA_MODULES.get(group, precision_light), group)
    for group in _GROUP_NAMES
}
_groups = {group: {} for group in _GROUP_NAMES}
# Bumped on every load so cached theme renderings (themed icons) can tell a
# rebuild is due without comparing colors.
_epoch = 0
globals().update({group: MappingProxyType(values) for group, values in _groups.items()})


def _load(name: str) -> None:
    """Validate the whole theme before replacing any live values."""
    global _epoch
    module = _THEMES[name]
    values = (_LIGHT_GROUPS if name == DEFAULT_THEME
              else {group: getattr(module, group) for group in _GROUP_NAMES})
    for group, colors in values.items():
        if colors.keys() != _LIGHT_GROUPS[group].keys():
            raise ValueError(f"{name}.{group} has incompatible keys: {colors.keys() ^ _LIGHT_GROUPS[group].keys()}")
    for group, colors in values.items():
        _groups[group].clear()
        _groups[group].update(colors)
    _epoch += 1


def theme_epoch() -> int:
    """Count of theme loads in this process; changes whenever colors do."""
    return _epoch


def theme_id() -> str:
    return active_theme_name()


def theme_name() -> str:
    return _THEMES[theme_id()].THEME_NAME


def app_palette():
    return _THEMES[theme_id()].APP_PALETTE


def decorative_effects() -> bool:
    return _THEMES[theme_id()].DECORATIVE_EFFECTS


class PageAccentColors(NamedTuple):
    ink: str
    base: str
    text: str
    quiet_text: str
    graphite_fill: str | None = None


def page_accent_colors(mode: str) -> PageAccentColors:
    if theme_id() == "graphite":
        fill, ink = graphite.PAGE_ACCENTS[mode]
        return PageAccentColors(ink, graphite.PAGE_ACCENT_BASE, graphite.PAGE_ACCENT_TEXT,
                                graphite.PAGE_QUIET_TEXT, fill)
    return PageAccentColors(precision_light.PAGE_ACCENTS[mode], CONTROL_COLORS["CONTROL_SURFACE_TOP"],
                            precision_light.PAGE_ACCENT_TEXT, precision_light.PAGE_QUIET_TEXT)


def native_frame():
    """How the OS should draw window title bars and borders for this theme."""
    return _THEMES[theme_id()].NATIVE_FRAME


_load(theme_id())
set_current_theme(theme_id())

__all__ = [
    "theme_id", "theme_epoch", "theme_name", "app_palette", "decorative_effects", "native_frame", "page_accent_colors",
    "COLOR_GROUP_NAMES", "ALPHA_GROUP_NAMES", *_GROUP_NAMES,
]
