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

from collections import ChainMap
from types import MappingProxyType

from mf4_analyzer.data_display_color import display_color, parse_hex, to_hex

from .themes.active import theme_id, ULTRAVIEW_FRAME_ALPHA, ULTRAVIEW_FRAME_COLORS


# Frame roles follow the active theme; the analysis category colors (time /
# fft / fft_time / frf / order and their wash/line) are data colors and stay
# literal here, so a theme cannot repaint an analysis family by accident.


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


def _category_colors(frame) -> dict[str, str]:
    out = {}
    surface = frame["ULTRAVIEW_FRAME_SURFACE_SOLID"]
    for role, (main, wash, line) in _CATEGORY_COLORS.items():
        if theme_id() != "precision_light":
            main = display_color(theme_id(), main).upper()
            wash = _mix(main, surface, _CATEGORY_WASH_WEIGHT).upper()
            line = _mix(main, surface, _CATEGORY_LINE_WEIGHT).upper()
        out[role] = main
        out[f"{role}_wash"] = wash
        out[f"{role}_line"] = line
    return out

_palette: dict[str, str] = {}
_qss_tokens: dict[str, str] = {}
ULTRAVIEW_PALETTE = MappingProxyType(_palette)
ULTRAVIEW_TITANIUM = ULTRAVIEW_PALETTE
ULTRAVIEW_QSS_TOKENS = MappingProxyType(_qss_tokens)


def _refresh_theme_tokens() -> None:
    frame = ChainMap(ULTRAVIEW_FRAME_COLORS, ULTRAVIEW_FRAME_ALPHA)
    palette = {
        "canvas": frame["ULTRAVIEW_FRAME_CANVAS"],
        "canvas_deep": frame["ULTRAVIEW_FRAME_CANVAS_DEEP"],
        "canvas_dot": frame["ULTRAVIEW_FRAME_CANVAS_DOT"],
        "canvas_line": frame["ULTRAVIEW_FRAME_CANVAS_LINE"],
        "glow_teal": frame["ULTRAVIEW_FRAME_GLOW_BRAND"],
        "glow_selected": frame["ULTRAVIEW_FRAME_GLOW_SELECTED"],
        "glow_mist": frame["ULTRAVIEW_FRAME_GLOW_MIST"],
        "surface": frame["ULTRAVIEW_FRAME_SURFACE"],
        "surface_frost": frame["ULTRAVIEW_FRAME_SURFACE_FROST"],
        "surface_frost_edge": frame["ULTRAVIEW_FRAME_SURFACE_FROST_EDGE"],
        "surface_solid": frame["ULTRAVIEW_FRAME_SURFACE_SOLID"],
        "surface_soft": frame["ULTRAVIEW_FRAME_SURFACE_SOFT"],
        "surface_tint": frame["ULTRAVIEW_FRAME_SURFACE_TINT"],
        "ink": frame["ULTRAVIEW_FRAME_INK"],
        "muted": frame["ULTRAVIEW_FRAME_MUTED"],
        "quiet": frame["ULTRAVIEW_FRAME_QUIET"],
        "line": frame["ULTRAVIEW_FRAME_LINE"],
        "line_strong": frame["ULTRAVIEW_FRAME_LINE_STRONG"],
        "brand": frame["ULTRAVIEW_FRAME_BRAND"],
        "brand_deep": frame["ULTRAVIEW_FRAME_BRAND_DEEP"],
        "selected": frame["ULTRAVIEW_FRAME_SELECTED"],
        "selected_ink": frame["ULTRAVIEW_FRAME_SELECTED_INK"],
        "selected_wash": frame["ULTRAVIEW_FRAME_SELECTED_WASH"],
        "selected_hover": frame["ULTRAVIEW_FRAME_SELECTED_HOVER"],
        "selected_line": frame["ULTRAVIEW_FRAME_SELECTED_LINE"],
        "success": frame["ULTRAVIEW_FRAME_SUCCESS"],
        "warning": frame["ULTRAVIEW_FRAME_WARNING"],
        "danger": frame["ULTRAVIEW_FRAME_DANGER"],
        "danger_wash": frame["ULTRAVIEW_FRAME_DANGER_WASH"],
        **_category_colors(frame),
        # Safety / collision wall. Not a regular selected-state colour.
        "copper": frame["ULTRAVIEW_FRAME_COLLISION_WALL"],
        # Legacy name kept so older call sites and warning-adjacent paint
        # still resolve. Regular chrome must not use this as a selected fill.
        "amber": frame["ULTRAVIEW_FRAME_LEGACY_ATTENTION"],
    }
    tokens = {
        "UV_CANVAS": palette["canvas"],
        "UV_CANVAS_DEEP": palette["canvas_deep"],
        "UV_SURFACE": palette["surface"],
        "UV_FROST": palette["surface_frost"],
        "UV_FROST_EDGE": palette["surface_frost_edge"],
        "UV_SURFACE_SOLID": palette["surface_solid"],
        "UV_SURFACE_SOFT": palette["surface_soft"],
        "UV_SURFACE_TINT": palette["surface_tint"],
        "UV_INK": palette["ink"],
        "UV_MUTED": palette["muted"],
        "UV_QUIET": palette["quiet"],
        "UV_LINE": palette["line"],
        "UV_LINE_STRONG": palette["line_strong"],
        "UV_BRAND": palette["brand"],
        "UV_BRAND_DEEP": palette["brand_deep"],
        "UV_SELECTED": palette["selected"],
        "UV_SELECTED_INK": palette["selected_ink"],
        "UV_SELECTED_WASH": palette["selected_wash"],
        "UV_SELECTED_HOVER": palette["selected_hover"],
        "UV_SELECTED_LINE": palette["selected_line"],
        "UV_SUCCESS": palette["success"],
        "UV_WARNING": palette["warning"],
        "UV_DANGER": palette["danger"],
        "UV_DANGER_WASH": palette["danger_wash"],
        "UV_TIME": palette["time"],
        "UV_TIME_WASH": palette["time_wash"],
        "UV_TIME_LINE": palette["time_line"],
        "UV_FFT": palette["fft"],
        "UV_FFT_WASH": palette["fft_wash"],
        "UV_FFT_LINE": palette["fft_line"],
        "UV_FFT_TIME": palette["fft_time"],
        "UV_FFT_TIME_WASH": palette["fft_time_wash"],
        "UV_FFT_TIME_LINE": palette["fft_time_line"],
        "UV_FRF": palette["frf"],
        "UV_FRF_WASH": palette["frf_wash"],
        "UV_FRF_LINE": palette["frf_line"],
        "UV_ORDER": palette["order"],
        "UV_ORDER_WASH": palette["order_wash"],
        "UV_ORDER_LINE": palette["order_line"],
    }
    _palette.clear()
    _palette.update(palette)
    _qss_tokens.clear()
    _qss_tokens.update(tokens)


_refresh_theme_tokens()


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
