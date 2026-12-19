"""Theme colors for Python-side paint, local stylesheets and inline HTML.

QSS fragments resolve ``{{KEY}}`` through the application sheet. Python code
that builds its own stylesheet or HTML string uses :func:`theme_text` with the
same keys, so one theme table serves both; painters use :func:`theme_qcolor`
for a theme hex plus the alpha the call site always had.
"""
from __future__ import annotations

import re

from PyQt5.QtGui import QColor

from .control_style import CONTROL_QSS_TOKENS

_TOKEN_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def theme_text(template: str) -> str:
    """Resolve ``{{KEY}}`` theme tokens in a Python-side QSS or HTML string.

    An unknown key raises ``KeyError`` at import or build time, the same way a
    mistyped QSS token fails ``render_application_qss``.
    """
    return _TOKEN_RE.sub(lambda match: CONTROL_QSS_TOKENS[match.group(1)], template)


def set_themed_style(widget, template):
    """Install a widget-owned template or a zero-argument style builder."""
    widget._tracelab_theme_style = template
    refresh_themed_style(widget)


def refresh_themed_style(widget) -> bool:
    template = getattr(widget, "_tracelab_theme_style", None)
    accent = getattr(widget, "_page_accent", None)
    if template is None and accent is None:
        return False
    stylesheet = template() if callable(template) else theme_text(template or "")
    if accent is not None:
        stylesheet = accent.apply(widget, stylesheet)
    if widget.styleSheet() != stylesheet:
        widget.setStyleSheet(stylesheet)
    return True


def theme_qcolor(color: str, alpha: int = 255) -> QColor:
    """Return ``QColor(color)`` with ``alpha`` (0–255) applied."""
    qcolor = QColor(color)
    qcolor.setAlpha(int(alpha))
    return qcolor


def preblend(color: str, background: str, alpha: int) -> str:
    """Return ``color`` at ``alpha`` (0–255) composited onto ``background``.

    An opaque pre-blended pen keeps pyqtgraph on its fast ``drawLines`` path
    where a translucent wide stroke would force ``drawPath``.
    """
    fg, bg = QColor(color), QColor(background)
    a = int(alpha) / 255.0
    return QColor(
        round(fg.red() * a + bg.red() * (1.0 - a)),
        round(fg.green() * a + bg.green() * (1.0 - a)),
        round(fg.blue() * a + bg.blue() * (1.0 - a)),
    ).name()


__all__ = ["preblend", "theme_qcolor", "theme_text"]
