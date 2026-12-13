"""The isolated UltraView visual contract.

UltraView has a deliberately richer surface hierarchy than the rest of the
Analyzer, so these values do not belong in :mod:`control_style`.  This is the
single source for both QSS placeholders and QPainter consumers; it prevents
the canvas and its floating chrome drifting into two near-identical palettes.

Regular selected / current-tool / open-panel chrome uses the blue system.
Amber is reserved for true attention (unplaced, stale, sync, risk). Analysis
category washes stay on their own roles and are not a selected-state.
"""
from __future__ import annotations

from types import MappingProxyType

from mf4_analyzer.data_display_color import display_color, parse_hex, to_hex

from .themes.active import THEME_ID, ULTRAVIEW_FRAME_ALPHA, ULTRAVIEW_FRAME_COLORS


# Frame roles follow the active theme; the analysis category colors (time /
# fft / fft_time / frf / order and their wash/line) are data colors and stay
# literal here, so a theme cannot repaint an analysis family by accident.
_FRAME = {**ULTRAVIEW_FRAME_COLORS, **ULTRAVIEW_FRAME_ALPHA}

# Analysis category colours identify the analysis kind (data, spec §3.4).
# Precision Light keeps these values; other themes map the main colour like
# any data colour and derive the wash and line from it on their own surface.
_CATEGORY_COLORS = {
    "time": ("#3D79EF", "#F5F8FF", "#A6C0F5"),
    "fft": ("#8B5FD5", "#F8F5FD", "#BBA5E3"),
    "fft_time": ("#00A998", "#F2FAF8", "#8BCDC3"),
    "frf": ("#E28735", "#FFF9F2", "#EFC494"),
    "order": ("#B75B4D", "#FCF6F4", "#D9ABA3"),
}
_CATEGORY_WASH_WEIGHT = 0.14
_CATEGORY_LINE_WEIGHT = 0.45


def _mix(color: str, base: str, weight: float) -> str:
    """``weight`` of ``color`` over ``base`` (both ``#RRGGBB``)."""
    fg, bg = parse_hex(color), parse_hex(base)
    return to_hex(tuple(f * weight + b * (1.0 - weight) for f, b in zip(fg, bg)))


def _category_colors() -> dict[str, str]:
    out = {}
    surface = _FRAME["ULTRAVIEW_FRAME_SURFACE_SOLID"]
    for role, (main, wash, line) in _CATEGORY_COLORS.items():
        if THEME_ID != "precision_light":
            main = display_color(THEME_ID, main).upper()
            wash = _mix(main, surface, _CATEGORY_WASH_WEIGHT).upper()
            line = _mix(main, surface, _CATEGORY_LINE_WEIGHT).upper()
        out[role] = main
        out[f"{role}_wash"] = wash
        out[f"{role}_line"] = line
    return out

ULTRAVIEW_PALETTE = MappingProxyType(
    {
        "canvas": _FRAME["ULTRAVIEW_FRAME_CANVAS"],
        "canvas_deep": _FRAME["ULTRAVIEW_FRAME_CANVAS_DEEP"],
        "canvas_dot": _FRAME["ULTRAVIEW_FRAME_CANVAS_DOT"],
        "canvas_line": _FRAME["ULTRAVIEW_FRAME_CANVAS_LINE"],
        "glow_teal": _FRAME["ULTRAVIEW_FRAME_GLOW_BRAND"],
        "glow_selected": _FRAME["ULTRAVIEW_FRAME_GLOW_SELECTED"],
        "glow_mist": _FRAME["ULTRAVIEW_FRAME_GLOW_MIST"],
        "surface": _FRAME["ULTRAVIEW_FRAME_SURFACE"],
        "surface_frost": _FRAME["ULTRAVIEW_FRAME_SURFACE_FROST"],
        "surface_frost_edge": _FRAME["ULTRAVIEW_FRAME_SURFACE_FROST_EDGE"],
        "surface_solid": _FRAME["ULTRAVIEW_FRAME_SURFACE_SOLID"],
        "surface_soft": _FRAME["ULTRAVIEW_FRAME_SURFACE_SOFT"],
        "surface_tint": _FRAME["ULTRAVIEW_FRAME_SURFACE_TINT"],
        "ink": _FRAME["ULTRAVIEW_FRAME_INK"],
        "muted": _FRAME["ULTRAVIEW_FRAME_MUTED"],
        "quiet": _FRAME["ULTRAVIEW_FRAME_QUIET"],
        "line": _FRAME["ULTRAVIEW_FRAME_LINE"],
        "line_strong": _FRAME["ULTRAVIEW_FRAME_LINE_STRONG"],
        "brand": _FRAME["ULTRAVIEW_FRAME_BRAND"],
        "brand_deep": _FRAME["ULTRAVIEW_FRAME_BRAND_DEEP"],
        "selected": _FRAME["ULTRAVIEW_FRAME_SELECTED"],
        "selected_ink": _FRAME["ULTRAVIEW_FRAME_SELECTED_INK"],
        "selected_wash": _FRAME["ULTRAVIEW_FRAME_SELECTED_WASH"],
        "selected_hover": _FRAME["ULTRAVIEW_FRAME_SELECTED_HOVER"],
        "selected_line": _FRAME["ULTRAVIEW_FRAME_SELECTED_LINE"],
        "success": _FRAME["ULTRAVIEW_FRAME_SUCCESS"],
        "warning": _FRAME["ULTRAVIEW_FRAME_WARNING"],
        "danger": _FRAME["ULTRAVIEW_FRAME_DANGER"],
        "danger_wash": _FRAME["ULTRAVIEW_FRAME_DANGER_WASH"],
        **_category_colors(),
        # Safety / collision wall. Not a regular selected-state colour.
        "copper": _FRAME["ULTRAVIEW_FRAME_COLLISION_WALL"],
        # Legacy name kept so older call sites and warning-adjacent paint
        # still resolve. Regular chrome must not use this as a selected fill.
        "amber": _FRAME["ULTRAVIEW_FRAME_LEGACY_ATTENTION"],
    }
)

# Compatibility alias. New code should use ULTRAVIEW_PALETTE / ultraview_color.
ULTRAVIEW_TITANIUM = ULTRAVIEW_PALETTE


ULTRAVIEW_QSS_TOKENS = MappingProxyType(
    {
        "UV_CANVAS": ULTRAVIEW_PALETTE["canvas"],
        "UV_CANVAS_DEEP": ULTRAVIEW_PALETTE["canvas_deep"],
        "UV_SURFACE": ULTRAVIEW_PALETTE["surface"],
        "UV_FROST": ULTRAVIEW_PALETTE["surface_frost"],
        "UV_FROST_EDGE": ULTRAVIEW_PALETTE["surface_frost_edge"],
        "UV_SURFACE_SOLID": ULTRAVIEW_PALETTE["surface_solid"],
        "UV_SURFACE_SOFT": ULTRAVIEW_PALETTE["surface_soft"],
        "UV_SURFACE_TINT": ULTRAVIEW_PALETTE["surface_tint"],
        "UV_INK": ULTRAVIEW_PALETTE["ink"],
        "UV_MUTED": ULTRAVIEW_PALETTE["muted"],
        "UV_QUIET": ULTRAVIEW_PALETTE["quiet"],
        "UV_LINE": ULTRAVIEW_PALETTE["line"],
        "UV_LINE_STRONG": ULTRAVIEW_PALETTE["line_strong"],
        "UV_BRAND": ULTRAVIEW_PALETTE["brand"],
        "UV_BRAND_DEEP": ULTRAVIEW_PALETTE["brand_deep"],
        "UV_SELECTED": ULTRAVIEW_PALETTE["selected"],
        "UV_SELECTED_INK": ULTRAVIEW_PALETTE["selected_ink"],
        "UV_SELECTED_WASH": ULTRAVIEW_PALETTE["selected_wash"],
        "UV_SELECTED_HOVER": ULTRAVIEW_PALETTE["selected_hover"],
        "UV_SELECTED_LINE": ULTRAVIEW_PALETTE["selected_line"],
        "UV_SUCCESS": ULTRAVIEW_PALETTE["success"],
        "UV_WARNING": ULTRAVIEW_PALETTE["warning"],
        "UV_DANGER": ULTRAVIEW_PALETTE["danger"],
        "UV_DANGER_WASH": ULTRAVIEW_PALETTE["danger_wash"],
        "UV_TIME": ULTRAVIEW_PALETTE["time"],
        "UV_TIME_WASH": ULTRAVIEW_PALETTE["time_wash"],
        "UV_TIME_LINE": ULTRAVIEW_PALETTE["time_line"],
        "UV_FFT": ULTRAVIEW_PALETTE["fft"],
        "UV_FFT_WASH": ULTRAVIEW_PALETTE["fft_wash"],
        "UV_FFT_LINE": ULTRAVIEW_PALETTE["fft_line"],
        "UV_FFT_TIME": ULTRAVIEW_PALETTE["fft_time"],
        "UV_FFT_TIME_WASH": ULTRAVIEW_PALETTE["fft_time_wash"],
        "UV_FFT_TIME_LINE": ULTRAVIEW_PALETTE["fft_time_line"],
        "UV_FRF": ULTRAVIEW_PALETTE["frf"],
        "UV_FRF_WASH": ULTRAVIEW_PALETTE["frf_wash"],
        "UV_FRF_LINE": ULTRAVIEW_PALETTE["frf_line"],
        "UV_ORDER": ULTRAVIEW_PALETTE["order"],
        "UV_ORDER_WASH": ULTRAVIEW_PALETTE["order_wash"],
        "UV_ORDER_LINE": ULTRAVIEW_PALETTE["order_line"],
    }
)


def ultraview_color(role: str) -> str:
    """Return one named UltraView paint/QSS color, failing loudly if mistyped."""
    return ULTRAVIEW_PALETTE[str(role)]


def titanium_color(role: str) -> str:
    """Compatibility alias for :func:`ultraview_color`."""
    return ultraview_color(role)


__all__ = [
    "ULTRAVIEW_PALETTE",
    "ULTRAVIEW_QSS_TOKENS",
    "ULTRAVIEW_TITANIUM",
    "titanium_color",
    "ultraview_color",
]
