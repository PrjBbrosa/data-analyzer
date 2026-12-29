"""Opt-in page colors for Analyzer controls. No window-wide current mode."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from PyQt5.QtGui import QColor, QIcon, QPainter

from .theme_paint import refresh_themed_style
from .themes.active import CONTROL_COLORS, PageAccentColors, page_accent_colors


def _mix(a, b, amount):
    channels = zip(QColor(a).getRgb()[:3], QColor(b).getRgb()[:3])
    return QColor(*(round(x * (1 - amount) + y * amount) for x, y in channels)).name()


@dataclass(frozen=True)
class _Surface:
    top: str
    bottom: str | None = None

    def qss(self):
        if self.bottom is None:
            return self.top
        return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                f"stop:0 {self.top},stop:1 {self.bottom})")


@dataclass(frozen=True)
class _Face:
    fill: _Surface
    edge: str
    text: str
    hover: _Surface
    pressed: _Surface


def _porcelain_face(colors, role):
    # Keep the prototype color at mid-height. The two stops provide relief
    # without touching the existing border widths, padding or corner radii.
    ink, base = colors.ink, colors.base
    text = _mix(ink, colors.text, .23)
    if role == "primary":
        top, bottom, line = .09, .21, .88
    elif role == "secondary":
        top, bottom, line = 0, .08, .45
    elif role == "quiet":
        ink = text = colors.quiet_text
        top, bottom, line = 0, .065, .31
    elif role == "tab":
        top, bottom, line = .055, .145, .76
    else:
        top, bottom, line = .045, .125, .53

    def shade(a, b):
        return _Surface(_mix(base, ink, a), _mix(base, ink, b))

    return _Face(shade(top, bottom), _mix(base, ink, line), text,
                 shade(top + .025, bottom + .035), shade(bottom + .045, top + .055))


@lru_cache(maxsize=64)
def _face(colors: PageAccentColors, role: str):
    if role == "solid":
        ink, base = colors.ink, colors.base
        return _Face(_Surface(ink), ink, base, _Surface(_mix(ink, base, .12)),
                     _Surface(_mix(ink, colors.text, .16)))
    if role == "chip":
        ink, base = colors.ink, colors.base
        return _Face(_Surface(_mix(base, ink, .10)), _mix(base, ink, .42), ink,
                     _Surface(_mix(base, ink, .18)), _Surface(_mix(base, ink, .26)))
    fill = colors.graphite_fill
    if fill is None:
        return _porcelain_face(colors, role)
    ink, base, paper = colors.ink, colors.base, colors.text
    if role in ("tab", "primary"):
        edge = _mix(fill, ink, .65)
        text = _mix(ink, paper, .30)
    elif role in ("quiet", "secondary"):
        fill = CONTROL_COLORS["CONTROL_SURFACE_TOP"]
        edge = CONTROL_COLORS["CONTROL_LINE"]
        text = colors.quiet_text
    else:
        fill = _mix(base, fill, .75)
        edge = _mix(base, ink, .54)
        text = _mix(ink, paper, .32)
    return _Face(_Surface(fill), edge, text,
                 _Surface(_mix(fill, ink, .09)), _Surface(_mix(fill, base, .72)))


def _mode_key(mode):
    return "order" if mode == "order_time" else mode


def page_ink(mode: str) -> str:
    return page_accent_colors(_mode_key(mode)).ink


def _rules(button, role, colors):
    ink, base, paper = colors.ink, colors.base, colors.text
    light = colors.graphite_fill is None
    if light and role == "quiet":
        ink = colors.quiet_text
    if role == "icon":
        return ""
    if role == "check":
        check = ink if light else _mix(ink, base, .14)
        return (f"QCheckBox::indicator:checked:enabled {{background-color:{check};"
                f"border-color:{check};}}"
                f"QCheckBox::indicator:checked:enabled:hover {{border-color:{paper if light else ink};}}")
    if role == "link":
        if button.property("role") == "preset-load":
            if light:
                ink = _mix(ink, paper, .23)
            return f'QPushButton[applied="false"]:enabled {{color:{ink};}}'
        return f"QAbstractButton:enabled {{color:{_mix(ink, paper, .14)};}}"

    face = _face(colors, role)
    selector = "QAbstractButton:enabled"
    if role in ("choice", "tab", "selected"):
        selector += ':checked' if button.isCheckable() else '[navActive="true"]'
    elif role == "active":
        selector += '[active="true"]'
    elif role not in ("quiet", "secondary", "primary", "solid", "chip"):
        raise ValueError(f"Unknown page accent role: {role}")

    extra = ""
    if light and role == "tab":
        extra = (f"QFrame#modeActiveDot:enabled {{background-color:{ink};border-color:{ink};}}"
                 "QFrame#modeActiveDot:disabled {background-color:transparent;border-color:transparent;}")
    if role in ("tab", "choice"):
        moving = getattr(button, "_page_plate_motion", False)
        if light:
            # Static tabs otherwise fall through to the original blue checked fill.
            bg = "transparent" if moving else CONTROL_COLORS["CONTROL_DISABLED_BG"]
            line = "transparent" if moving else CONTROL_COLORS["CONTROL_DISABLED_LINE"]
            extra += (f"QAbstractButton:checked:disabled {{background-color:{bg};"
                      f"border-color:{line};color:{CONTROL_COLORS['CONTROL_TEXT_MUTED']};}}")
        if moving:
            # The plate handles the relief, including the pressed state.
            if light:
                extra += f"{selector}:pressed {{background-color:transparent;border-color:transparent;}}"
            return extra + f"{selector} {{color:{face.text};}}"
    return extra + (
        f"{selector} {{background-color:{face.fill.qss()};border-color:{face.edge};color:{face.text};}}"
        f"{selector}:hover {{background-color:{face.hover.qss()};border-color:{ink};}}"
        f"{selector}:pressed {{background-color:{face.pressed.qss()};border-color:{ink};}}"
        f"{selector}:focus {{border-color:{face.text};}}"
    )


def _tinted_icon(button, source, colors, role):
    ink, base = colors.ink, colors.base
    if colors.graphite_fill is None and role == "quiet":
        ink = colors.quiet_text
    icon = QIcon()
    # QIcon.pixmap takes a logical size and applies the screen DPR itself.
    # Oversized requests pad fixed-size glyphs, shrinking them on the button.
    size = button.iconSize()
    for state in (QIcon.Off, QIcon.On) if button.isCheckable() else (QIcon.Off,):
        color = ink
        if role == "tab" and state == QIcon.Off:
            if colors.graphite_fill is None:
                color = _mix(CONTROL_COLORS["CONTROL_TEXT_MUTED"], ink, .56)
            else:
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
            icon = _tinted_icon(button, self.source, colors, self.role)
            if icon.cacheKey() != current.cacheKey():
                button.setIcon(icon)
            self.installed_key = icon.cacheKey()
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


def set_page_accent_role(button, role: str) -> None:
    """Change the role of a control that already belongs to a page."""
    binding = getattr(button, "_page_accent", None)
    if binding is not None and binding.role != role:
        set_page_accent(button, binding.mode, role)


def set_page_plate_motion(button, enabled: bool) -> None:
    if getattr(button, "_page_plate_motion", False) != enabled:
        button._page_plate_motion = enabled
        if hasattr(button, "_page_accent"):
            refresh_themed_style(button)


def page_plate_colors(button, hovered: bool) -> tuple[str, str, str | None] | None:
    binding = getattr(button, "_page_accent", None)
    if binding is None:
        return None
    colors = page_accent_colors(binding.mode)
    face = _face(colors, binding.role)
    fill = face.pressed if button.isDown() else face.hover if hovered else face.fill
    edge = face.text if button.hasFocus() else colors.ink if hovered else face.edge
    return fill.top, edge, fill.bottom
