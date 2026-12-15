"""Theme display colors for data (curves, channels, Views, axis groups).

GUI-neutral and pure: no Qt, no preferences. The caller passes the theme id
and the *stored* color; the result is only for painting and is never written
back (graphite spec §3.4).

Precision Light is the identity. Graphite keeps each color's hue and its
lightness order, lifts lightness into a band readable on the ``#202124``
plot (a monotone OKLab L curve into 0.50-0.97, so ``#000 < #555 < #888`` stay ordered and
distinct), compresses chroma only as far as sRGB needs, and leaves near-greys
neutral. There is no hard clip: the old cut-off mapped ``#8B5CF6`` and
``#6D28D9`` to the same ``#AD9EEA``.

Default palette colors may be hand-calibrated after review on real images
(``_GRAPHITE_CALIBRATED``); ``scripts/report_graphite_data_colors.py`` lists
the near pairs to review.
"""
from __future__ import annotations

from functools import lru_cache
import math
import re

from ._channel_palette import CHANNEL_PALETTE_EXTENSION
from ._palette import FILE_PALETTES

THEMES = ("precision_light", "graphite")

_HEX = re.compile(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})")
# Monotone lightness curve (OKLab L in -> out). The steep middle keeps the
# default palettes' lightness steps apart; the ends keep black, grey and white
# ordered and distinct while every default color clears ~5:1 on #202124.
_GRAPHITE_LIGHTNESS = ((0.0, 0.50), (0.35, 0.64), (0.80, 0.93), (1.0, 0.97))
_NEUTRAL_CHROMA = 0.02

# File palette colors that need more separation in curves and swatches.
# This table is used only when the caller knows the color came from a file
# palette slot. The same hex entered by a user follows the continuous map.
_GRAPHITE_CALIBRATED = {
    "#334155": "#919694",
    "#6d28d9": "#aa91ff",
    "#8b5cf6": "#d0adff",
    "#9f1239": "#fb5f9d",
    "#a78bfa": "#ddc7ff",
    "#b91c1c": "#ff7364",
    "#be123c": "#f276aa",
    "#c2410c": "#f39b4e",
    "#dc2626": "#ff8c79",
    "#ea580c": "#ffc469",
    "#ef4444": "#ffaf9d",
    "#f43f5e": "#ffacda",
    "#f87171": "#ffceca",
    "#f97316": "#ffd585",
    "#fb7185": "#ffc6ef",
    "#fb923c": "#ffe6aa",
}
_LIGHT_CALIBRATED = {
    "#f43f5e": "#c02672",
    "#fb7185": "#d93994",
}


def _to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _to_srgb(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def parse_hex(color: str) -> tuple[float, float, float] | None:
    """``#rgb`` / ``#rrggbb`` (``#`` optional) as 0-1 floats, else ``None``."""
    match = _HEX.fullmatch(str(color or "").strip())
    if match is None:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return tuple(int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4))


def to_hex(rgb) -> str:
    return "#" + "".join(f"{round(min(1.0, max(0.0, c)) * 255):02x}" for c in rgb)


def oklab(rgb) -> tuple[float, float, float]:
    r, g, b = (_to_linear(c) for c in rgb)
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = (math.copysign(abs(x) ** (1 / 3), x) for x in (l, m, s))
    return (
        0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
    )


def _from_oklab(L: float, a: float, b: float) -> tuple[float, float, float]:
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        _to_srgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
        _to_srgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
        _to_srgb(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s),
    )


def _in_gamut(rgb) -> bool:
    return all(-1e-6 <= c <= 1 + 1e-6 for c in rgb)


def _lightness(L: float) -> float:
    L = min(1.0, max(0.0, L))
    for (x0, y0), (x1, y1) in zip(_GRAPHITE_LIGHTNESS, _GRAPHITE_LIGHTNESS[1:]):
        if L <= x1:
            return y0 + (y1 - y0) * (L - x0) / (x1 - x0)
    return _GRAPHITE_LIGHTNESS[-1][1]


def _graphite(rgb) -> str:
    L, a, b = oklab(rgb)
    chroma, hue = math.hypot(a, b), math.atan2(b, a)
    lightness = _lightness(L)
    if chroma < _NEUTRAL_CHROMA:
        return to_hex(_from_oklab(lightness, 0.0, 0.0))

    def at(c):
        return _from_oklab(lightness, c * math.cos(hue), c * math.sin(hue))

    if _in_gamut(at(chroma)):
        return to_hex(at(chroma))
    low, high = 0.0, chroma
    for _ in range(32):
        mid = (low + high) / 2
        if _in_gamut(at(mid)):
            low = mid
        else:
            high = mid
    return to_hex(at(low))


def display_color(theme_id: str, color: str, *, file_palette_default: bool = False) -> str:
    """The color to paint stored ``color`` with under ``theme_id``.

    Precision Light returns ``color`` itself (the same object, never a cached
    equal one). An input that is not a ``#rgb`` / ``#rrggbb`` hex string is
    returned untouched too, so the caller's existing parsing and error
    feedback still apply.
    """
    if theme_id not in THEMES:
        raise ValueError(f"unknown theme {theme_id!r}")
    if theme_id == "precision_light":
        return color
    return _graphite_display(color, file_palette_default)


@lru_cache(maxsize=64)
def file_palette_pairs(palette: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    """Return the ordered (light, dark) display slots for a source palette."""
    shown = tuple((c, display_color("graphite", c, file_palette_default=True)) for c in palette)
    for index, original in enumerate(FILE_PALETTES):
        if palette == tuple(original):
            # Rotate each group independently to retain its position in the
            # sequence while keeping equal channel ranks distinct across files.
            group_size = len(FILE_PALETTES)
            extension = tuple(
                CHANNEL_PALETTE_EXTENSION[start + (slot + index) % group_size]
                for start in range(0, len(CHANNEL_PALETTE_EXTENSION), group_size)
                for slot in range(group_size)
            )
            calibrated = tuple((_LIGHT_CALIBRATED.get(light, light), dark) for light, dark in shown)
            return calibrated + extension
    return shown


def graphite_file_palette(palette: tuple[str, ...]) -> tuple[str, ...]:
    """Return the ordered dark display slots for a source palette."""
    return tuple(dark for _, dark in file_palette_pairs(palette))


@lru_cache(maxsize=4096)
def _graphite_display(color: str, file_palette_default: bool) -> str:
    rgb = parse_hex(color)
    if rgb is None:
        return color
    if file_palette_default:
        calibrated = _GRAPHITE_CALIBRATED.get(to_hex(rgb))
        if calibrated is not None:
            return calibrated
    return _graphite(rgb)
