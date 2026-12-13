"""Stored versus displayed data colors on plot items (graphite spec §3.4).

A curve has three colors: its source color (palette or project value), an
optional user override, and the color it is painted with. The first two are
stored; the third is derived at the paint boundary and never read back.
Every editor reads :func:`stored_curve_color`, every pen is built from
:func:`display_data_color`, so a dark theme can repaint curves without the
editor mistaking the painted color for a user edit.
"""
from __future__ import annotations

from mf4_analyzer.data_display_color import display_color
from mf4_analyzer.ui_kit.themes.active import THEME_ID

STORED_COLOR_ATTR = "_tracelab_stored_color"


def display_data_color(stored: str) -> str:
    """The color a stored data color is painted with in the active theme."""
    return display_color(THEME_ID, stored)


def remember_stored_color(item, color: str) -> str:
    """Record ``color`` as ``item``'s effective stored color and return it."""
    value = str(color or "")
    setattr(item, STORED_COLOR_ATTR, value)
    return value


def stored_curve_color(item) -> str | None:
    """``item``'s effective stored color, or ``None`` if it never recorded one."""
    value = getattr(item, STORED_COLOR_ATTR, None)
    return str(value) if value else None
