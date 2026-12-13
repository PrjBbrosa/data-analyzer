"""Application-level QPalette for themes that ask for one (spec §3.5).

QSS styles the widgets it names; Fusion paints everything else from the
application palette (bare item views, rich-text links, grooves, bevels). A
dark theme therefore installs one palette, built from its own tokens, before
the stylesheet. Precision Light installs none, so its rendering is unchanged.
"""
from __future__ import annotations

from collections.abc import Mapping

from PyQt5.QtGui import QColor, QPalette

_DISABLED = "Disabled."
_SHARED_GROUPS = (QPalette.Active, QPalette.Inactive, QPalette.Disabled)


def _role(name: str) -> QPalette.ColorRole:
    role = getattr(QPalette, name, None)
    if not isinstance(role, QPalette.ColorRole):
        raise KeyError(f"unknown QPalette role {name!r}")
    return role


def _color(name: str, value: str) -> QColor:
    color = QColor(value)
    if not color.isValid():
        raise ValueError(f"QPalette role {name!r} has invalid color {value!r}")
    return color


def build_app_palette(spec: Mapping[str, str]) -> QPalette:
    """Build a palette from ``role -> hex``.

    A plain role name sets that role in every color group; ``Disabled.<Role>``
    then overrides it in the Disabled group. Unknown roles and invalid colors
    raise instead of being skipped, so a typo cannot leave a light role behind.
    """
    palette = QPalette()
    disabled = {}
    for name, value in spec.items():
        if name.startswith(_DISABLED):
            disabled[name[len(_DISABLED):]] = value
            continue
        role, color = _role(name), _color(name, value)
        for group in _SHARED_GROUPS:
            palette.setColor(group, role, color)
    for name, value in disabled.items():
        palette.setColor(QPalette.Disabled, _role(name), _color(name, value))
    return palette


def install_app_palette(app, spec: Mapping[str, str] | None) -> bool:
    """Install the theme's palette once; ``None`` (Precision Light) is a no-op."""
    if spec is None:
        return False
    app.setPalette(build_app_palette(spec))
    return True
