"""Stored versus displayed data colors on plot items (graphite spec §3.4).

A curve has three colors: its source color (palette or project value), an
optional user override, and the color it is painted with. The first two are
stored; the third is derived at the paint boundary and never read back.
Every editor reads :func:`stored_curve_color`, every pen is built from
:func:`display_data_color`, so a dark theme can repaint curves without the
editor mistaking the painted color for a user edit.
"""
from __future__ import annotations

from mf4_analyzer.data_display_color import display_color, file_palette_pairs
from mf4_analyzer.ui_kit.themes.active import theme_id

STORED_COLOR_ATTR = "_tracelab_stored_color"


class FilePaletteColor(str):
    """A live file-default color, carried through the existing curve rows.

    Only the file palette projection creates this value. A project or chart
    override supplies an ordinary string even if it contains the same RGB.
    """

    __slots__ = ("graphite_color", "light_color")

    def __new__(cls, color: str, graphite_color: str | None = None, *, light_color: str | None = None):
        value = super().__new__(cls, color)
        value.graphite_color = graphite_color
        value.light_color = light_color
        return value


def file_palette_colors(palette) -> tuple[FilePaletteColor, ...]:
    """Use legacy source colors for the original slots and light colors for extensions."""
    original = tuple(palette)
    return tuple(
        FilePaletteColor(
            original[index] if index < len(original) else light,
            dark, light_color=light,
        )
        for index, (light, dark) in enumerate(file_palette_pairs(original))
    )


def display_data_color(stored: str) -> str:
    """The color a stored data color is painted with in the active theme."""
    theme = theme_id()
    from_palette = isinstance(stored, FilePaletteColor)
    if from_palette:
        if theme == "graphite" and stored.graphite_color is not None:
            return stored.graphite_color
        if theme == "precision_light" and stored.light_color is not None:
            return stored.light_color
    return display_color(theme, stored, file_palette_default=from_palette)


def remember_stored_color(item, color: str) -> str:
    """Record ``color`` as ``item``'s effective stored color and return it."""
    value = color if isinstance(color, str) else str(color or "")
    setattr(item, STORED_COLOR_ATTR, value)
    return value


def stored_curve_color(item) -> str | None:
    """``item``'s effective stored color, or ``None`` if it never recorded one."""
    value = getattr(item, STORED_COLOR_ATTR, None)
    return value if value else None
