"""Opt-in page colors for Analyzer controls. No window-wide current mode."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from PyQt5.QtGui import QColor, QIcon, QPainter

from .theme_paint import refresh_themed_style
from .themes.active import CONTROL_COLORS, page_accent_colors


def _mix(a, b, amount):
    channels = zip(QColor(a).getRgb()[:3], QColor(b).getRgb()[:3])
    return QColor(*(round(x * (1 - amount) + y * amount) for x, y in channels)).name()


@dataclass(frozen=True)
class _Face:
    fill: str
    edge: str
    text: str
    hover: str
    pressed: str


@lru_cache(maxsize=16)
def _face(colors, role):
    fill, ink, base, paper, quiet_text = colors
    if role in ("tab", "primary"):
        edge = _mix(fill, ink, .65)
        text = _mix(ink, paper, .30)
    elif role == "quiet":
        fill = CONTROL_COLORS["CONTROL_SURFACE_TOP"]
        edge = CONTROL_COLORS["CONTROL_LINE"]
        text = quiet_text
    else:
        fill = _mix(base, fill, .75)
        edge = _mix(base, ink, .54)
        text = _mix(ink, paper, .32)
    return _Face(fill, edge, text, _mix(fill, ink, .09), _mix(fill, base, .72))


def _mode_key(mode):
    return "order" if mode == "order_time" else mode


def page_ink(mode: str) -> str | None:
    colors = page_accent_colors(_mode_key(mode))
    return colors[1] if colors else None


def _rules(button, role, colors):
    _, ink, base, paper, _ = colors
    if role == "icon":
        return ""
    if role == "check":
        check = _mix(ink, base, .14)
        return (f"QCheckBox::indicator:checked:enabled {{background-color:{check};"
                f"border-color:{check};}}"
                f"QCheckBox::indicator:checked:enabled:hover {{border-color:{ink};}}")
    if role == "link":
        if button.property("role") == "preset-load":
            return f'QPushButton[applied="false"]:enabled {{color:{ink};}}'
        return f"QAbstractButton:enabled {{color:{_mix(ink, paper, .14)};}}"

    face = _face(colors, role)
    selector = "QAbstractButton:enabled"
    if role in ("choice", "tab", "selected"):
        selector += ':checked' if button.isCheckable() else '[navActive="true"]'
    elif role == "active":
        selector += '[active="true"]'
    elif role not in ("quiet", "primary"):
        raise ValueError(f"Unknown page accent role: {role}")

    # Leave the checked background entirely to the moving plate when present.
    if getattr(button, "_page_plate_motion", False) and role in ("tab", "choice"):
        return f"{selector} {{color:{face.text};}}"
    return (
        f"{selector} {{background-color:{face.fill};border-color:{face.edge};color:{face.text};}}"
        f"{selector}:hover {{background-color:{face.hover};border-color:{ink};}}"
        f"{selector}:pressed {{background-color:{face.pressed};border-color:{ink};}}"
        f"{selector}:focus {{border-color:{face.text};}}"
    )


def _tinted_icon(button, source, colors, role):
    _, ink, base, _, _ = colors
    icon = QIcon()
    size = button.iconSize() * 2
    for state in (QIcon.Off, QIcon.On) if button.isCheckable() else (QIcon.Off,):
        color = ink
        if role == "tab" and state == QIcon.Off:
            color = _mix(ink, base, .30)
        elif role in ("tab", "primary"):
            color = _face(colors, role).text
        pixmap = source.pixmap(size, QIcon.Normal, state)
        if pixmap.isNull():
            return source
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), QColor(color))
        painter.end()
        icon.addPixmap(pixmap, QIcon.Normal, state)
        icon.addPixmap(source.pixmap(size, QIcon.Disabled, state), QIcon.Disabled, state)
    return icon


@dataclass
class _PageAccent:
    mode: str
    role: str
    source: QIcon
    installed_key: int = 0

    def apply(self, button, stylesheet):
        colors = page_accent_colors(self.mode)
        current = button.icon()
        # Stateful controls may replace their glyph. Never tint a previous tint.
        if current.cacheKey() != self.installed_key:
            self.source = current
        if not self.source.isNull():
            icon = _tinted_icon(button, self.source, colors, self.role) if colors else self.source
            if icon.cacheKey() != current.cacheKey():
                button.setIcon(icon)
            self.installed_key = icon.cacheKey()
        if not colors:
            return stylesheet
        rules = _rules(button, self.role, colors)
        return stylesheet + "\n" + rules if rules else stylesheet


def set_page_accent(button, mode: str, role: str) -> None:
    """Bind a control to its owning page, preserving its original themed style."""
    mode = _mode_key(mode)
    binding = getattr(button, "_page_accent", None)
    if binding is None:
        if not hasattr(button, "_tracelab_theme_style") and button.styleSheet():
            button._tracelab_theme_style = button.styleSheet()
        button._page_accent = _PageAccent(mode, role, button.icon())
    else:
        if (binding.mode, binding.role, binding.installed_key) == (mode, role, button.icon().cacheKey()):
            return
        binding.mode, binding.role = mode, role
    refresh_themed_style(button)


def set_page_plate_motion(button, enabled: bool) -> None:
    if getattr(button, "_page_plate_motion", False) != enabled:
        button._page_plate_motion = enabled
        if hasattr(button, "_page_accent"):
            refresh_themed_style(button)


def page_plate_colors(button, hovered: bool) -> tuple[str, str] | None:
    binding = getattr(button, "_page_accent", None)
    if binding is None:
        return None
    colors = page_accent_colors(binding.mode)
    if colors is None:
        return None
    face = _face(colors, binding.role)
    fill = face.pressed if button.isDown() else face.hover if hovered else face.fill
    edge = face.text if button.hasFocus() else colors[1] if hovered else face.edge
    return fill, edge
