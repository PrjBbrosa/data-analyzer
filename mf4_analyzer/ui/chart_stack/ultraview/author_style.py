"""Qt-free visual tokens for UltraView authoring objects.

The persistent Board schema stores palette *names*, never platform-specific
colour strings or installed font names.  Screen widgets and the PNG compositor
must both resolve those names through this module so a saved sticky, stroke, or
text box has the same semantic appearance everywhere.  Keeping the contract
Qt-free also lets state and export-adjacent tests run without a QApplication.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, TypeAlias

from mf4_analyzer.theme_choice import active_theme_name


RGB: TypeAlias = tuple[int, int, int]
RGBA: TypeAlias = tuple[int, int, int, int]
Theme: TypeAlias = Literal["light", "dark"]

LIGHT_THEME: Final = "light"
DARK_THEME: Final = "dark"
DEFAULT_THEME: Final[Theme] = LIGHT_THEME

TEXT_INSET_PX: Final = 7.0

INK_TOKEN: Final = "ink"
TRANSPARENT_TOKEN: Final = "transparent"
DEFAULT_STICKY_PALETTE: Final = "yellow"
DEFAULT_INK_PALETTE: Final = INK_TOKEN
DEFAULT_FILL_PALETTE: Final = "yellow"
HIGHLIGHTER_ALPHA: Final = 89  # round(255 × 0.35); the persisted contract is 35%.
SWATCH_ROLES: Final[tuple[str, ...]] = ("sticky", "ink", "fill", "stroke", "text")
SWATCH_ROLE_STICKY: Final = "sticky"
SWATCH_ROLE_INK: Final = "ink"
SWATCH_ROLE_FILL: Final = "fill"
SWATCH_ROLE_STROKE: Final = "stroke"
SWATCH_ROLE_TEXT: Final = "text"
TRANSPARENT_SWATCH_RGB: Final[RGB] = (255, 255, 255)
TRANSPARENT_SWATCH_BORDER: Final[RGB] = (32, 48, 56)
TRANSPARENT_SWATCH_HATCH: Final[RGB] = (220, 38, 38)

# Column-major order in the 8×2 Sticky popover.  The two yellow/lime neighbours
# intentionally remain separate tokens: a Board stores the author's choice,
# not a nearest-colour approximation.
STICKY_PALETTE_TOKENS: Final[tuple[str, ...]] = (
    "yellow",
    "gold",
    "orange",
    "red",
    "pink",
    "magenta",
    "periwinkle",
    "purple",
    "cyan",
    "blue",
    "teal",
    "green",
    "lime",
    "chartreuse",
    "gray",
    "black",
)

# Highlighters keep the original saturated RGB at 35% opacity. Less common
# saved pen names still use these same RGB values at full opacity.
_HIGHLIGHTER_INK: Final[dict[Theme, dict[str, RGB]]] = {
    LIGHT_THEME: {
        "ink": (24, 48, 57),
        "yellow": (183, 137, 0),
        "gold": (187, 131, 0),
        "orange": (204, 99, 32),
        "red": (197, 60, 73),
        "pink": (185, 74, 143),
        "magenta": (174, 55, 160),
        "periwinkle": (77, 105, 194),
        "purple": (116, 78, 194),
        "cyan": (0, 134, 170),
        "blue": (54, 112, 205),
        "teal": (14, 142, 126),
        "green": (36, 151, 75),
        "lime": (105, 150, 33),
        "chartreuse": (111, 157, 20),
        "gray": (92, 102, 109),
        "black": (36, 38, 40),
    },
    DARK_THEME: {
        "ink": (235, 241, 243),
        "yellow": (242, 195, 55),
        "gold": (245, 184, 48),
        "orange": (244, 146, 75),
        "red": (239, 112, 124),
        "pink": (234, 126, 185),
        "magenta": (224, 107, 208),
        "periwinkle": (137, 162, 239),
        "purple": (165, 132, 237),
        "cyan": (65, 184, 216),
        "blue": (108, 157, 235),
        "teal": (64, 186, 166),
        "green": (85, 191, 111),
        "lime": (164, 199, 79),
        "chartreuse": (172, 205, 70),
        "gray": (182, 191, 196),
        "black": (220, 225, 228),
    },
}

_INK_LIGHT: Final[dict[str, RGB]] = {
    **_HIGHLIGHTER_INK[LIGHT_THEME],
    "ink": (29, 42, 46),
    "gray": (105, 118, 123),
    "blue": (47, 106, 148),
    "teal": (36, 118, 111),
    "green": (68, 118, 74),
    "yellow": (143, 103, 16),
    "red": (180, 67, 58),
    "purple": (114, 90, 155),
}
_INK_DARK: Final[dict[str, RGB]] = {
    **_HIGHLIGHTER_INK[DARK_THEME],
    "ink": (227, 225, 220),
    "gray": (163, 161, 155),
    "blue": (143, 179, 217),
    "teal": (127, 189, 180),
    "green": (151, 191, 142),
    "yellow": (217, 190, 119),
    "red": (224, 143, 132),
    "purple": (179, 162, 209),
}
INK_COLORS = MappingProxyType({
    LIGHT_THEME: MappingProxyType(_INK_LIGHT),
    DARK_THEME: MappingProxyType(_INK_DARK),
})

# The seven new fills share their names with paper but have different RGB.
# Keep the other saved fill names at their previous values in each theme.
_FILL_COLORS: Final[dict[Theme, dict[str, RGB]]] = {
    LIGHT_THEME: {
        "gray": (238, 240, 240),
        "yellow": (248, 240, 208),
        "red": (247, 226, 221),
        "purple": (235, 229, 242),
        "blue": (226, 236, 243),
        "teal": (222, 239, 236),
        "green": (228, 239, 227),
        "gold": (255, 228, 92),
        "orange": (255, 180, 110),
        "pink": (248, 194, 231),
        "magenta": (239, 158, 225),
        "periwinkle": (169, 194, 244),
        "cyan": (138, 221, 242),
        "lime": (204, 240, 145),
        "chartreuse": (185, 236, 96),
        "black": (36, 38, 40),
    },
    DARK_THEME: {
        "gray": (54, 55, 59),
        "yellow": (64, 59, 41),
        "red": (69, 50, 47),
        "purple": (57, 53, 66),
        "blue": (47, 57, 67),
        "teal": (45, 59, 58),
        "green": (50, 60, 50),
        "gold": (99, 72, 16),
        "orange": (104, 57, 23),
        "pink": (103, 48, 84),
        "magenta": (100, 38, 93),
        "periwinkle": (49, 68, 117),
        "cyan": (19, 75, 93),
        "lime": (65, 88, 25),
        "chartreuse": (62, 90, 14),
        "black": (16, 19, 21),
    },
}

_STICKY_LIGHT: Final[dict[str, RGB]] = {
    "yellow": (247, 237, 181),
    "gold": (239, 217, 122),
    "orange": (233, 178, 124),
    "red": (222, 156, 141),
    "pink": (240, 207, 218),
    "magenta": (217, 169, 198),
    "periwinkle": (198, 207, 234),
    "purple": (181, 166, 214),
    "cyan": (196, 225, 232),
    "blue": (147, 177, 214),
    "teal": (134, 192, 183),
    "green": (159, 199, 156),
    "lime": (221, 232, 192),
    "chartreuse": (191, 207, 133),
    "gray": (236, 237, 235),
    "black": (58, 66, 70),
}


def _swatch_colors(fill: RGB, foreground: RGB) -> tuple[RGB, RGB, RGB]:
    """Blend 14% ink into the paper for a subtle edge."""
    border = tuple(round(bg * 0.86 + fg * 0.14) for bg, fg in zip(fill, foreground))
    return fill, border, foreground


def _sticky_colors(token: str, theme: Theme) -> tuple[RGB, RGB, RGB]:
    if token == "black":
        paper = (74, 83, 88) if theme == DARK_THEME else _STICKY_LIGHT[token]
        return _swatch_colors(paper, (255, 255, 255))
    paper = _STICKY_LIGHT[token]
    if theme == DARK_THEME:
        paper = tuple(round(channel * 0.88) for channel in paper)
    return _swatch_colors(paper, _INK_LIGHT[INK_TOKEN])


STICKY_PALETTES = MappingProxyType({
    theme: MappingProxyType({name: _sticky_colors(name, theme) for name in STICKY_PALETTE_TOKENS})
    for theme in (LIGHT_THEME, DARK_THEME)
})
TRANSPARENT_RGBA: Final[RGBA] = (0, 0, 0, 0)

FONT_ROLES: Final[tuple[str, ...]] = ("sans", "serif", "mono")
_FONT_CANDIDATES: Final[dict[str, tuple[str, ...]]] = {
    "sans": (
        "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei UI",
        "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "Segoe UI",
        "Arial", "sans-serif",
    ),
    "serif": (
        "Noto Serif CJK SC", "Songti SC", "STSong", "SimSun",
        "Times New Roman", "serif",
    ),
    "mono": (
        "Sarasa Mono SC", "Noto Sans Mono CJK SC", "Noto Sans Mono",
        "Microsoft YaHei UI", "PingFang SC", "Menlo", "Consolas",
        "Courier New", "monospace",
    ),
}
FONT_CANDIDATES = MappingProxyType(_FONT_CANDIDATES)


@dataclass(frozen=True)
class SwatchAppearance:
    """Qt-free visible colour for one toolbar/picker swatch."""

    role: str
    token: object
    rgb: RGB
    rgba: RGBA
    border: RGB
    foreground: RGB
    transparent: bool
    hatch: bool
    checker: bool
    tooltip: str
    fallback: bool


def active_author_theme() -> Theme:
    """Map the application theme to the palette shared by Board and export."""
    return DARK_THEME if active_theme_name() == "graphite" else LIGHT_THEME


def normalize_theme(theme: object) -> Theme:
    """Return a supported theme name; malformed input deterministically falls back."""
    return DARK_THEME if theme == DARK_THEME else LIGHT_THEME


def normalize_sticky_palette(token: object) -> str:
    """Return a saved Sticky token, falling back to the default yellow note."""
    if isinstance(token, str) and token in STICKY_PALETTE_TOKENS:
        return token
    return DEFAULT_STICKY_PALETTE


def normalize_ink_palette(token: object) -> str:
    """Return a valid opaque paint token; arbitrary/transparent paint is not valid."""
    return token if isinstance(token, str) and token in _INK_LIGHT else DEFAULT_INK_PALETTE


def sticky_font_px(size: str | int, width: float, height: float, scale: float) -> float:
    """Use already-projected dimensions, scaling only the size limits."""
    if size == "auto":
        return max(10.0 * scale, min(22.0 * scale, min(width, height) * 0.19))
    return float(size) * scale


def sticky_colors(token: object, theme: object = DEFAULT_THEME) -> tuple[RGB, RGB, RGB]:
    """Return ``(fill, border, foreground)`` for one Sticky palette token."""
    return STICKY_PALETTES[normalize_theme(theme)][normalize_sticky_palette(token)]


def fill_colors(token: object, theme: object = DEFAULT_THEME) -> tuple[RGB, RGB, RGB]:
    """Text and shape fills follow the ink theme. Sticky paper stays light."""
    checked = normalize_theme(theme)
    fill = _FILL_COLORS[checked][normalize_sticky_palette(token)]
    return _swatch_colors(fill, INK_COLORS[checked][INK_TOKEN])


def ink_color(token: object, theme: object = DEFAULT_THEME) -> RGB:
    """Resolve a semantic ink/shape/stroke colour to an opaque RGB tuple."""
    return INK_COLORS[normalize_theme(theme)][normalize_ink_palette(token)]


def pen_color(token: object, *, tool: object = "pen", theme: object = DEFAULT_THEME) -> RGBA:
    """Resolve Pen or Highlighter paint; Highlighter has the fixed 35% alpha."""
    if tool == "highlighter":
        rgb = _HIGHLIGHTER_INK[normalize_theme(theme)][normalize_ink_palette(token)]
        return (*rgb, HIGHLIGHTER_ALPHA)
    return (*ink_color(token, theme), 255)


def normalize_swatch_role(role: object) -> str:
    """Return a supported swatch role; unknown input is a programming error at the call site."""
    checked = str(role or "")
    if checked in SWATCH_ROLES:
        return checked
    raise ValueError(f"unknown swatch_role: {role!r}")


def is_transparent_token(token: object) -> bool:
    """True for the persisted empty/None fill token or the explicit transparent name."""
    if token is None:
        return True
    if isinstance(token, str) and token.strip().lower() in {TRANSPARENT_TOKEN, "", "none"}:
        return True
    return False


def resolve_swatch(
    role: object,
    token: object,
    theme: object = DEFAULT_THEME,
) -> SwatchAppearance:
    """Map ``(swatch_role, token)`` to a visible RGB/RGBA description.

    Callers must pass the role explicitly. Token strings are never used to
    guess Sticky vs ink vs fill. Unknown tokens use that role's stable
    fallback instead of crossing into another palette.
    """
    checked_role = normalize_swatch_role(role)
    checked_theme = normalize_theme(theme)
    if checked_role == SWATCH_ROLE_FILL and is_transparent_token(token):
        return SwatchAppearance(
            role=checked_role,
            token=token,
            rgb=TRANSPARENT_SWATCH_RGB,
            rgba=TRANSPARENT_RGBA,
            border=TRANSPARENT_SWATCH_BORDER,
            foreground=TRANSPARENT_SWATCH_HATCH,
            transparent=True,
            hatch=True,
            checker=True,
            tooltip="透明",
            fallback=False,
        )
    fallback = False
    if checked_role == SWATCH_ROLE_STICKY:
        normalized = normalize_sticky_palette(token)
        fallback = normalized != token
        fill, border, foreground = sticky_colors(normalized, checked_theme)
        tooltip = str(normalized)
    elif checked_role == SWATCH_ROLE_FILL:
        if isinstance(token, str) and token in STICKY_PALETTE_TOKENS:
            normalized = token
        else:
            normalized = DEFAULT_FILL_PALETTE
            fallback = True
        fill, border, foreground = fill_colors(normalized, checked_theme)
        tooltip = str(normalized)
    else:
        normalized = normalize_ink_palette(token)
        fallback = normalized != token
        fill = ink_color(normalized, checked_theme)
        border = fill
        _, _, foreground = sticky_colors("gray", checked_theme)
        tooltip = str(normalized)
    red, green, blue = fill
    return SwatchAppearance(
        role=checked_role,
        token=token,
        rgb=fill,
        rgba=(red, green, blue, 255),
        border=border,
        foreground=foreground,
        transparent=False,
        hatch=False,
        checker=False,
        tooltip=tooltip,
        fallback=fallback,
    )


def normalize_font_role(role: object) -> str:
    """Return one persisted cross-platform font role, defaulting to ``sans``."""
    return role if isinstance(role, str) and role in FONT_ROLES else "sans"


def font_candidates(role: object) -> tuple[str, ...]:
    """Return the ordered CJK-aware family candidate stack for a font role."""
    return FONT_CANDIDATES[normalize_font_role(role)]


def relative_luminance(color: RGB) -> float:
    """WCAG relative luminance for an RGB tuple, useful in Qt-free token tests."""
    channels = tuple(_linear_channel(component) for component in color)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first: RGB, second: RGB) -> float:
    """Return the WCAG contrast ratio between two opaque RGB colours."""
    light, dark = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _linear_channel(component: int) -> float:
    normalized = max(0, min(255, int(component))) / 255.0
    return normalized / 12.92 if normalized <= 0.04045 else ((normalized + 0.055) / 1.055) ** 2.4


__all__ = [
    "active_author_theme",
    "fill_colors",
    "DARK_THEME",
    "DEFAULT_FILL_PALETTE",
    "DEFAULT_INK_PALETTE",
    "DEFAULT_STICKY_PALETTE",
    "DEFAULT_THEME",
    "FONT_CANDIDATES",
    "FONT_ROLES",
    "HIGHLIGHTER_ALPHA",
    "INK_COLORS",
    "INK_TOKEN",
    "LIGHT_THEME",
    "RGB",
    "RGBA",
    "STICKY_PALETTES",
    "STICKY_PALETTE_TOKENS",
    "SWATCH_ROLES",
    "SWATCH_ROLE_FILL",
    "SWATCH_ROLE_INK",
    "SWATCH_ROLE_STICKY",
    "SWATCH_ROLE_STROKE",
    "SWATCH_ROLE_TEXT",
    "SwatchAppearance",
    "TRANSPARENT_RGBA",
    "TRANSPARENT_SWATCH_BORDER",
    "TRANSPARENT_SWATCH_HATCH",
    "TRANSPARENT_SWATCH_RGB",
    "TRANSPARENT_TOKEN",
    "contrast_ratio",
    "font_candidates",
    "ink_color",
    "is_transparent_token",
    "normalize_font_role",
    "normalize_ink_palette",
    "normalize_sticky_palette",
    "normalize_swatch_role",
    "normalize_theme",
    "pen_color",
    "relative_luminance",
    "resolve_swatch",
    "sticky_colors",
]
