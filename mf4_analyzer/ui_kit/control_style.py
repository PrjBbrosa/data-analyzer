"""Semantic roles and shared visual tokens for ordinary Qt controls.

This is deliberately a low-level module: it knows only how a Qt widget
exposes dynamic properties and style repolishing.  Product pages remain the
owners of action semantics, layouts, icons, and business state.
"""
from __future__ import annotations

from collections.abc import Mapping
import re
from types import MappingProxyType
from typing import Protocol

from .qss_source import merge_qss_values
from .themes.active import (
    BATCH_COLORS,
    COCKPIT_COLORS,
    CONTROL_COLORS,
    CONTROL_ICON_COLORS,
    CONTROL_ROLE_COLORS,
    DBC_COLORS,
    DIALOG_COLORS,
    EXPRESSION_COLORS,
    IMPORT_FEEDBACK_COLORS,
    QSS_ALPHA_COLORS,
    QUICKREF_COLORS,
    SURFACE_COLORS,
    ULTRAVIEW_COLORS,
    VIEW_CHROME_COLORS,
    WORKSPACE_COLORS,
)


CONTROL_ROLES = (
    "primary",
    "secondary",
    "quiet",
    "icon",
    "danger",
    "choice",
)
"""The only standard semantic roles for generic action controls."""

CONTROL_HEIGHTS: Mapping[str, int] = MappingProxyType({
    "compact": 24,
    "base": 32,
    "cta": 36,
})
"""The three outer-height tracks shared by ordinary controls."""

CONTROL_HEIGHT_EXCEPTIONS: Mapping[str, str] = MappingProxyType({
    "QToolButton#inspectorCollapser": "section header chrome, not an action button",
    'QPushButton[role="preset-load"]': "preset-slot interaction has applied and filled states",
    "Toolbar QPushButton[segment]": "global analysis-mode selector retains its mode-zone geometry",
    "QWidget#BatchMethodGroup QPushButton[batchMethod]": "Batch analysis-mode selector",
    "QWidget#cockpitModeSegment QPushButton[cockpitMode]": "Cockpit global-mode selector",
    'QWidget#sliceDirToggle QPushButton[role="slice-seg"]': "in-plot slice-axis control",
    'QFrame#TickDensitySurface QPushButton[role="tick-density-preset"]': "chart-toolbar popout control",
    'QWidget#chartToolbar QPushButton[role="chart-choice"]': "chart-toolbar mode control",
    "QPushButton#channelConfigSave": "TimeDomain navigator rail matches the 28px ViewTabBar, not the 32px base track",
    "QPushButton#channelConfigApply": "TimeDomain navigator rail matches the 28px ViewTabBar, not the 32px base track",
    "QComboBox#channelConfigCombo": "TimeDomain navigator rail matches the 28px ViewTabBar, not the 32px base track",
})
"""Narrow, documented control geometries deliberately outside the three tracks."""


def control_content_min_height(
    size: str,
    *,
    vertical_padding: int,
    border_width: int = 1,
) -> int:
    """Return the QSS ``min-height`` content value for an outer height track.

    Qt applies QSS ``min-height`` to the content box, then adds top/bottom
    padding and borders.  Keeping that conversion here prevents every QSS
    selector from growing a hand-maintained copy of the height arithmetic.
    """
    if size not in CONTROL_HEIGHTS:
        choices = ", ".join(CONTROL_HEIGHTS)
        raise ValueError(f"Unknown control size {size!r}; expected one of: {choices}")
    if vertical_padding < 0 or border_width < 0:
        raise ValueError("vertical_padding and border_width must be non-negative")
    content_height = CONTROL_HEIGHTS[size] - 2 * (vertical_padding + border_width)
    if content_height <= 0:
        raise ValueError("padding and border leave no usable control content height")
    return content_height


_CONTROL_HEIGHT_QSS_TOKENS = {
    "CONTROL_H_COMPACT": f"{CONTROL_HEIGHTS['compact']}px",
    "CONTROL_H_BASE": f"{CONTROL_HEIGHTS['base']}px",
    "CONTROL_H_CTA": f"{CONTROL_HEIGHTS['cta']}px",
    # Existing control geometries use these padding families.  The names make
    # their chrome explicit while the values continue to derive solely from
    # CONTROL_HEIGHTS via ``control_content_min_height``.
    "CONTROL_H_COMPACT_BUTTON_CONTENT": (
        f"{control_content_min_height('compact', vertical_padding=2)}px"
    ),
    "CONTROL_H_COMPACT_STANDARD_BUTTON_CONTENT": (
        f"{control_content_min_height('compact', vertical_padding=4)}px"
    ),
    "CONTROL_H_COMPACT_FLAT_CONTENT": (
        f"{control_content_min_height('compact', vertical_padding=0)}px"
    ),
    # Qt's icon-only QToolButton size-hint algorithm adds its own icon chrome.
    # The calibrated 19px content floor keeps a 16px glyph within a fixed
    # 24px compact caller without inflating its outer box.
    "CONTROL_H_ICON_HINT_CONTENT": f"{CONTROL_HEIGHTS['compact'] - 5}px",
    "CONTROL_H_BASE_BUTTON_CONTENT": (
        f"{control_content_min_height('base', vertical_padding=4)}px"
    ),
    "CONTROL_H_BASE_INPUT_CONTENT": (
        f"{control_content_min_height('base', vertical_padding=3)}px"
    ),
    "CONTROL_H_BASE_FLAT_CONTENT": (
        f"{control_content_min_height('base', vertical_padding=0)}px"
    ),
    "CONTROL_H_CTA_BUTTON_CONTENT": (
        f"{control_content_min_height('cta', vertical_padding=4)}px"
    ),
    "CONTROL_H_CTA_FLAT_CONTENT": (
        f"{control_content_min_height('cta', vertical_padding=0)}px"
    ),
}

_theme_colors: dict[str, str] = {}
CONTROL_THEME_COLORS: Mapping[str, str] = MappingProxyType(_theme_colors)
"""Every themed hex value, safe for hex helpers and QColor(str)."""

_QSS_RGBA = re.compile(
    r"rgba\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3}|\d*\.\d+)\s*\)"
)


def parse_qss_rgba(value: str) -> tuple[int, int, int, int]:
    """Return (r, g, b, alpha 0–255) for a QSS ``rgba()`` value, or raise.

    QSS reads a decimal alpha as 0–1 and an integer alpha as 0–255; both
    spellings stay verbatim in the sheet. Hand-painted code that needs a
    translucent color composes RGB and alpha itself instead of parsing QSS.
    """
    match = _QSS_RGBA.fullmatch(str(value))
    if match is None:
        raise ValueError(f"expected QSS rgba(r, g, b, a), got {value!r}")
    rgb = tuple(int(channel) for channel in match.group(1, 2, 3))
    alpha_text = match.group(4)
    if "." in alpha_text:
        alpha = float(alpha_text)
        if alpha > 1.0:
            raise ValueError(f"decimal alpha must be 0–1: {value!r}")
        alpha_255 = round(alpha * 255)
    else:
        alpha_255 = int(alpha_text)
    if any(channel > 255 for channel in (*rgb, alpha_255)):
        raise ValueError(f"rgba channel out of range: {value!r}")
    return (*rgb, alpha_255)


def _checked_alpha_group(group: Mapping[str, str]) -> Mapping[str, str]:
    for key, value in group.items():
        try:
            parse_qss_rgba(value)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from None
    return group


_qss_tokens: dict[str, str] = {}
CONTROL_QSS_TOKENS: Mapping[str, str] = MappingProxyType(_qss_tokens)


def _refresh_theme_tokens() -> None:
    colors = merge_qss_values(
        CONTROL_COLORS, SURFACE_COLORS, BATCH_COLORS, VIEW_CHROME_COLORS,
        DBC_COLORS, EXPRESSION_COLORS, IMPORT_FEEDBACK_COLORS, CONTROL_ICON_COLORS,
        CONTROL_ROLE_COLORS, WORKSPACE_COLORS, DIALOG_COLORS, ULTRAVIEW_COLORS,
        COCKPIT_COLORS, QUICKREF_COLORS,
    )
    qss = merge_qss_values(colors, _checked_alpha_group(QSS_ALPHA_COLORS),
                           _CONTROL_HEIGHT_QSS_TOKENS)
    _theme_colors.clear()
    _theme_colors.update(colors)
    _qss_tokens.clear()
    _qss_tokens.update(qss)


_refresh_theme_tokens()

# Exact accents consumed by Batch's hand-painted previews.
def painted_card_accent() -> str:
    return SURFACE_COLORS["SURFACE_APPLIED_ACCENT"]

def painted_grouping_radio() -> str:
    return CONTROL_COLORS["CONTROL_ACCENT"]

def painted_grouping_title() -> str:
    return BATCH_COLORS["BATCH_PAINTED_GROUPING_TITLE"]



def _parse_hex_rgb(color: str) -> tuple[int, int, int]:
    text = str(color).strip().lstrip("#")
    if len(text) != 6:
        raise ValueError(f"expected #RRGGBB, got {color!r}")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def mix_hex_colors(color: str, toward: str, amount: float) -> str:
    """Blend ``color`` toward ``toward``. ``amount`` is the toward weight."""
    weight = min(1.0, max(0.0, float(amount)))
    src = _parse_hex_rgb(color)
    dst = _parse_hex_rgb(toward)
    mixed = tuple(round(a + (b - a) * weight) for a, b in zip(src, dst))
    return f"#{mixed[0]:02x}{mixed[1]:02x}{mixed[2]:02x}"


def painted_state_hex(
    *,
    enabled: bool,
    checked: bool,
    accent: str,
    idle: str,
    disabled_checked: str | None = None,
    disabled_idle: str | None = None,
) -> str:
    """Resolve hand-painted ink from effective enabled × checked."""
    if enabled:
        return accent if checked else idle
    if checked:
        return disabled_checked or CONTROL_COLORS["CONTROL_TEXT_ON_SELECT"]
    return disabled_idle or CONTROL_COLORS["CONTROL_TEXT_MUTED"]


def painted_semantic_hex(color: str, *, enabled: bool) -> str:
    """Keep category hue when enabled; lower contrast when disabled."""
    if enabled:
        return color
    return mix_hex_colors(color, CONTROL_COLORS["CONTROL_TEXT_MUTED"], 0.62)


class _QtStyle(Protocol):
    def unpolish(self, widget: object) -> None: ...

    def polish(self, widget: object) -> None: ...


class _ControlWidget(Protocol):
    def setProperty(self, name: str, value: object) -> bool: ...

    def style(self) -> _QtStyle: ...

    def update(self) -> None: ...


def _require_member(value: str, allowed: tuple[str, ...], label: str) -> None:
    if value not in allowed:
        choices = ", ".join(allowed)
        raise ValueError(f"Unknown control {label} {value!r}; expected one of: {choices}")


def set_control_role(
    widget: _ControlWidget,
    role: str,
    *,
    size: str | None = None,
) -> None:
    """Set validated semantic properties and refresh the widget's QSS state.

    This helper deliberately does not write geometry, text, icons, or business
    state.  It only marks semantics and causes Qt to re-evaluate QSS.
    """
    _require_member(role, CONTROL_ROLES, "role")
    if size is not None:
        _require_member(size, tuple(CONTROL_HEIGHTS), "size")

    widget.setProperty("role", role)
    if size is not None:
        widget.setProperty("controlSize", size)

    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()
