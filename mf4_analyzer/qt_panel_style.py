"""Fonts for the startup splash.

Import-safe: module import uses stdlib only. PyQt5 is imported lazily inside
functions so the splash child closure stays free of numpy / ui_kit /
MainWindow.
"""
from __future__ import annotations

import sys
from typing import Optional, Tuple

# Font roles. ``body`` covers mixed CJK/ASCII sentences
# (Home / Pn / digits) with one family + Regular weight; emphasis roles opt in
# to Bold explicitly.
FONT_ROLE_TITLE = "title"
FONT_ROLE_EMPHASIS = "emphasis"
FONT_ROLE_BODY = "body"
FONT_ROLE_CAPTION = "caption"
FONT_ROLE_CREDIT = "credit"
FONT_ROLE_WORDMARK = "wordmark"
WORDMARK_FAMILY = "Trebuchet MS"
# Windows panel text uses one family for every role. Do not stitch a second
# face in to cover a missing glyph.
WINDOWS_FONT_CANDIDATES: Tuple[str, ...] = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "微软雅黑",
    "Segoe UI",
)

_CJK_PROBE = "启动面板操作速查"
_ASCII_PROBE = "Home Pn 12"

_font_family_cache: Optional[str] = None


# --- Font resolution --------------------------------------------------------


def _installed_families() -> set:
    from PyQt5.QtGui import QFontDatabase

    try:
        return set(QFontDatabase().families())
    except (RuntimeError, TypeError, ValueError):
        return set()


def _font_supports_text(font, text: str) -> bool:
    from PyQt5.QtGui import QFontMetrics, QRawFont

    raw = QRawFont.fromFont(font)
    if raw.isValid():
        return all(bool(raw.supportsCharacter(ch)) for ch in text)
    metrics = QFontMetrics(font)
    return all(bool(metrics.inFontUcs4(ord(ch))) for ch in text)


def _candidate_families() -> Tuple[str, ...]:
    if sys.platform == "win32":
        return WINDOWS_FONT_CANDIDATES
    if sys.platform == "darwin":
        return (
            "PingFang SC",
            "Hiragino Sans GB",
            "Heiti SC",
            "STHeiti",
            ".AppleSystemUIFont",
            "Helvetica Neue",
        )
    return (
        "Noto Sans CJK SC",
        "Noto Sans SC",
        "Source Han Sans SC",
        "WenQuanYi Micro Hei",
        "DejaVu Sans",
    )


def resolve_panel_font_family() -> str:
    """Pick a real CJK-capable sans for panel body text (process-local cache)."""
    global _font_family_cache
    if _font_family_cache is not None:
        return _font_family_cache

    from PyQt5.QtGui import QFont

    installed = _installed_families()
    for family in _candidate_families():
        if family not in installed and not family.startswith("."):
            # Still try exactMatch families that may not list under the short name.
            probe = QFont(family)
            if not probe.exactMatch() and family not in installed:
                continue
        font = QFont(family)
        font.setStyleHint(font.SansSerif)
        font.setPixelSize(14)
        font.setWeight(QFont.Normal)
        if not _font_supports_text(font, _CJK_PROBE):
            continue
        if not _font_supports_text(font, _ASCII_PROBE):
            continue
        _font_family_cache = family
        return family

    # Last resort: application / system default, still PreferDefault.
    fallback = QFont()
    fallback.setStyleHint(fallback.SansSerif)
    _font_family_cache = fallback.family() or "Sans Serif"
    return _font_family_cache


def reset_panel_font_family_cache() -> None:
    """Test helper: clear the process-local family cache."""
    global _font_family_cache
    _font_family_cache = None


def panel_font(
    role: str,
    *,
    pixel_size: int,
    bold: bool = False,
):
    """Build a panel ``QFont`` for ``role``.

    Pixel sizes are logical pixels; callers must not multiply by DPR again.
    Drawing and measurement must share this same font object/family.
    """
    from PyQt5.QtGui import QFont

    size = max(1, int(pixel_size))
    if role == FONT_ROLE_WORDMARK:
        # Latin wordmark prefers a geometric display face; falls back to panel.
        font = QFont(WORDMARK_FAMILY)
        if not font.exactMatch():
            font = QFont(resolve_panel_font_family())
        font.setPixelSize(size)
        font.setBold(True)
        font.setStyleStrategy(QFont.PreferDefault)
        return font

    family = resolve_panel_font_family()
    font = QFont(family)
    font.setStyleHint(font.SansSerif)
    font.setPixelSize(size)
    # Real Regular vs Bold — do not "fix" Chinese by stripping all bold.
    wants_bold = bold or role in {FONT_ROLE_TITLE, FONT_ROLE_EMPHASIS}
    if wants_bold:
        font.setWeight(QFont.Bold)
        font.setBold(True)
    else:
        font.setWeight(QFont.Normal)
        font.setBold(False)
    font.setStyleStrategy(QFont.PreferDefault)
    return font


def panel_font_metrics(role: str, *, pixel_size: int, bold: bool = False):
    from PyQt5.QtGui import QFontMetrics

    return QFontMetrics(panel_font(role, pixel_size=pixel_size, bold=bold))


def panel_font_family_css() -> str:
    """Quoted family name for scoped QSS ``font-family``."""
    family = resolve_panel_font_family()
    escaped = family.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


__all__ = [
    "FONT_ROLE_BODY",
    "FONT_ROLE_CAPTION",
    "FONT_ROLE_CREDIT",
    "FONT_ROLE_EMPHASIS",
    "FONT_ROLE_TITLE",
    "FONT_ROLE_WORDMARK",
    "WORDMARK_FAMILY",
    "WINDOWS_FONT_CANDIDATES",
    "panel_font",
    "panel_font_family_css",
    "panel_font_metrics",
    "reset_panel_font_family_cache",
    "resolve_panel_font_family",
]
